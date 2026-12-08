"""Unit tests for main.py and config.py. No network and no keyring: get_token,
get_enrolled_courses and download_course are mocked; input() is a fake function."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import main
from config import load_config, save_config
from downloader import DownloadResult
from moodle_api import MoodleError, TokenExpiredError

FAKE_TOKEN = "FAKE_TOKEN_123"
FAKE_INFO = {"userid": 42, "fullname": "Test Student"}
VISIBLE = [
    {"id": 11, "fullname": "Statistik"},
    {"id": 22, "fullname": "Konsumentenverhalten"},
    {"id": 33, "fullname": "Mikroökonomik"},
]
HIDDEN = [{"id": 44, "fullname": "Alter Kurs"}]


def fake_enrolled(token, classification="all"):
    assert token == FAKE_TOKEN
    return [dict(c) for c in {"all": VISIBLE, "allincludinghidden": VISIBLE + HIDDEN}[classification]]


def answers(*replies):
    """A fake input(): returns the replies in order and fails if asked once too often."""
    remaining = list(replies)

    def fake_input(prompt):
        assert remaining, f"unexpected question: {prompt}"
        return remaining.pop(0)
    return fake_input


def no_input(prompt):
    raise AssertionError(f"should not ask: {prompt}")


@pytest.fixture
def mocked(tmp_path):
    """Mock everything that would talk to Moodle; download_course returns 1 new file."""
    with patch("main.get_token", return_value=(FAKE_TOKEN, FAKE_INFO)), \
         patch("main.get_enrolled_courses", side_effect=fake_enrolled), \
         patch("main.download_course", return_value=DownloadResult(new=1, bytes=1024)) as download:
        yield download, tmp_path / "config.json", tmp_path / "out"


def run(argv, config_path, input_func=no_input):
    main.main(argv, config_path=config_path, input_func=input_func)


# --- parse_selection -------------------------------------------------------

def test_parse_selection_numbers_and_all():
    assert main.parse_selection(" 3, 1,3 ", 3) == [2, 0]  # duplicates once, order kept
    assert main.parse_selection("ALL", 3) == [0, 1, 2]


@pytest.mark.parametrize("text", ["", " , ", "0", "4", "1,x", "-1"])
def test_parse_selection_bad_input(text):
    with pytest.raises(ValueError):
        main.parse_selection(text, 3)


# --- resolve_save_html / parse_args ---------------------------------------

def test_flags_override_saved_setting():
    assert main.resolve_save_html(None, {"save_html": True}) is True
    assert main.resolve_save_html(False, {"save_html": True}) is False
    assert main.resolve_save_html(True, {"save_html": False}) is True


def test_parse_args():
    args = main.parse_args(["--no-html", "--out", "X"])
    assert args.html is False and args.out == Path("X")
    assert main.parse_args([]).html is None
    with pytest.raises(SystemExit):
        main.parse_args(["--html", "--no-html"])


# --- config ----------------------------------------------------------------

def test_config_roundtrip_keeps_umlauts(tmp_path):
    path = tmp_path / "config.json"
    assert load_config(path) is None
    config = {"courses": [{"id": 33, "name": "Mikroökonomik"}], "save_html": False}
    save_config(config, path)
    assert "Mikroökonomik" in path.read_text(encoding="utf-8")
    assert load_config(path) == config


@pytest.mark.parametrize("text", ["{not json", '{"courses": []}', '{"courses": [{"id": "x"}], "save_html": false}',
                                  '{"courses": [], "save_html": false, "docs_only": "yes"}'])
def test_damaged_config_gives_friendly_error(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(MoodleError, match="--choose"):
        load_config(path)


def test_example_config_is_valid():
    assert load_config(Path(main.__file__).parent / "config.example.json") is not None


# --- main: first run, later runs ------------------------------------------

def test_first_run_asks_saves_and_syncs(mocked, capsys):
    download, config_path, out = mocked
    # list is sorted: 1 Konsumentenverhalten, 2 Mikroökonomik, 3 Statistik
    run(["--out", str(out)], config_path, answers("5", "1, 3", "y", "n"))

    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert config == {"courses": [{"id": 22, "name": "Konsumentenverhalten"},
                                  {"id": 11, "name": "Statistik"}],
                      "save_html": True, "docs_only": False}
    synced = [(call.args[1]["id"], call.args[2], call.args[3], call.args[4])
              for call in download.call_args_list]
    assert synced == [(22, out, True, False), (11, out, True, False)]
    output = capsys.readouterr().out
    assert "1. Konsumentenverhalten  (id 22)" in output
    assert "5 is not in the list" in output
    assert FAKE_TOKEN not in output


def test_second_run_asks_nothing(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False}, config_path)
    run(["--out", str(out)], config_path)  # no_input fails if anything is asked
    assert download.call_args.args[1]["fullname"] == "Mikroökonomik"  # fresh name from Moodle
    assert download.call_args.args[3] is False


def test_html_flag_overrides_config_for_one_run(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False}, config_path)
    run(["--html", "--out", str(out)], config_path)
    assert download.call_args.args[3] is True
    assert load_config(config_path)["save_html"] is False  # not saved


def test_choose_asks_again(mocked):
    _, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False}, config_path)
    run(["--choose", "--out", str(out)], config_path, answers("all", "", ""))
    config = load_config(config_path)
    assert [c["id"] for c in config["courses"]] == [22, 33, 11]
    assert config["save_html"] is False  # empty answer = default No
    assert config["docs_only"] is False  # on the PC the default is: every file type


def test_all_lists_hidden_courses_too(mocked):
    _, config_path, out = mocked
    # sorted: Alter Kurs, Konsumentenverhalten, Mikroökonomik, Statistik
    run(["--all", "--out", str(out)], config_path, answers("1", "n", "y"))
    assert load_config(config_path)["courses"] == [{"id": 44, "name": "Alter Kurs"}]
    assert load_config(config_path)["docs_only"] is True


# --- step 2.2a: documents only -------------------------------------------

def test_parse_args_docs_flags():
    assert main.parse_args([]).docs_only is None
    assert main.parse_args(["--docs-only"]).docs_only is True
    assert main.parse_args(["--all-files"]).docs_only is False
    with pytest.raises(SystemExit):
        main.parse_args(["--docs-only", "--all-files"])


def test_old_config_without_docs_only_still_downloads_everything(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False}, config_path)
    run(["--out", str(out)], config_path)  # asks nothing
    assert download.call_args.args[4] is False


def test_docs_flags_override_config_for_one_run(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False,
                 "docs_only": True}, config_path)
    run(["--out", str(out)], config_path)
    assert download.call_args.args[4] is True
    run(["--all-files", "--out", str(out)], config_path)
    assert download.call_args.args[4] is False
    assert load_config(config_path)["docs_only"] is True  # not saved


def test_hidden_course_still_syncs_without_all(mocked):
    """A course chosen earlier must sync even after it was hidden on the Dashboard."""
    download, config_path, out = mocked
    save_config({"courses": [{"id": 44, "name": "Alter Kurs"}], "save_html": False}, config_path)
    run(["--out", str(out)], config_path)
    assert download.call_args.args[1]["id"] == 44


def test_unknown_course_is_reported_and_others_continue(mocked, capsys):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 999, "name": "Weg"}, {"id": 11, "name": "Statistik"}],
                 "save_html": False}, config_path)
    run(["--out", str(out)], config_path)
    assert download.call_count == 1
    output = capsys.readouterr().out
    assert "Skipping 'Weg' (id 999)" in output
    assert "Total" in output


def test_error_in_one_course_does_not_stop_the_others(mocked, capsys):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 11, "name": "a"}, {"id": 22, "name": "b"}],
                 "save_html": False}, config_path)
    download.side_effect = [MoodleError("Moodle error (accessexception)"), DownloadResult(skipped=4)]
    run(["--out", str(out)], config_path)
    assert download.call_count == 2
    assert "Could not sync this course" in capsys.readouterr().out


def test_network_error_in_one_course_contents_does_not_stop_the_others(tmp_path, capsys):
    """Real download_course; only the API calls are mocked. Course 11's contents fail
    (after call_api's retry), course 22 is synced, and the run ends with a summary."""
    config_path = tmp_path / "config.json"
    save_config({"courses": [{"id": 11, "name": "a"}, {"id": 22, "name": "b"}],
                 "save_html": False}, config_path)

    def fake_contents(token, course_id):
        if course_id == 11:
            raise MoodleError("Could not reach Moodle (core_course_get_contents). "
                              "Check your internet connection.")
        return []

    with patch("main.get_token", return_value=(FAKE_TOKEN, FAKE_INFO)), \
         patch("main.get_enrolled_courses", side_effect=fake_enrolled), \
         patch("downloader.get_course_contents", side_effect=fake_contents) as contents, \
         patch("downloader.get_assignments", return_value=[]):
        run(["--out", str(tmp_path / "out")], config_path)

    assert [call.args[1] for call in contents.call_args_list] == [11, 22]
    output = capsys.readouterr().out
    assert "Could not sync this course: Could not reach Moodle (core_course_get_contents)" in output
    assert "Total" in output
    statistik_row = next(line for line in output.splitlines() if line.startswith("Statistik"))
    assert statistik_row.split()[-1] == "1"  # 1 error for this course
    assert FAKE_TOKEN not in output


def test_expired_token_stops_everything(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 11, "name": "a"}, {"id": 22, "name": "b"}],
                 "save_html": False}, config_path)
    download.side_effect = TokenExpiredError("expired")
    with pytest.raises(TokenExpiredError):
        run(["--out", str(out)], config_path)
    assert download.call_count == 1


def test_no_courses_suggests_all(mocked):
    _, config_path, out = mocked
    with patch("main.get_enrolled_courses", return_value=[]):
        with pytest.raises(MoodleError, match="--all"):
            run(["--out", str(out)], config_path)
    assert not config_path.exists()


# --- summary ---------------------------------------------------------------

def test_print_summary_totals(capsys):
    total = main.print_summary([
        ("Statistik", DownloadResult(new=2, skipped=5, bytes=1024 * 1024)),
        ("Ein sehr langer Kursname " * 4, DownloadResult(updated=1, errors=1, bytes=1024 * 1024)),
    ])
    assert (total.new, total.updated, total.skipped, total.errors) == (2, 1, 5, 1)
    output = capsys.readouterr().out
    assert "2.0 MB downloaded" in output
    assert "..." in output  # long name shortened


def test_print_summary_lists_skipped_file_types(capsys):
    from collections import Counter
    main.print_summary([
        ("Ökonometrie", DownloadResult(new=1, filtered=Counter({"dta": 8, "csv": 3}))),
        ("Statistik", DownloadResult(new=1, filtered=Counter({"dta": 1}))),
    ])
    output = capsys.readouterr().out
    assert "Not downloaded (not a document): 12 (dta 9, csv 3)" in output
    assert "--all-files" in output


def test_print_summary_without_filtered_files_says_nothing_about_it(capsys):
    main.print_summary([("Statistik", DownloadResult(new=1))])
    assert "not a document" not in capsys.readouterr().out



# --- step 2.2b: --redownload ---------------------------------------------

def test_redownload_flag_is_passed_for_one_run(mocked):
    download, config_path, out = mocked
    save_config({"courses": [{"id": 33, "name": "Mikro"}], "save_html": False}, config_path)
    run(["--out", str(out)], config_path)
    assert download.call_args.args[5] is False
    run(["--redownload", "--out", str(out)], config_path)
    assert download.call_args.args[5] is True
