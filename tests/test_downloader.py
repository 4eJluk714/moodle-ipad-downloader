"""Unit tests for downloader on fake course data. No network: requests.get is mocked."""
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from collections import Counter

from downloader import (
    DownloadError,
    build_links_page,
    describe_types,
    download_course,
    download_file,
    is_document,
    is_up_to_date,
    load_manifest,
    manifest_line,
    mask_token,
    plan_assignments,
    plan_downloads,
    remove_leftover_parts,
    write_description,
    sanitize_name,
    section_folder_name,
    unique_path,
)
from moodle_api import MoodleError, TokenExpiredError

FAKE_TOKEN = "FAKE_TOKEN_123"
URL = "https://moodle.example/webservice/pluginfile.php/1/mod_resource/content/1/"


@pytest.fixture(autouse=True)
def no_retry_pause():
    """Tests must not really wait RETRY_DELAY_SECONDS; the mock records the pauses."""
    with patch("downloader.time.sleep") as sleep:
        yield sleep


FAKE_MTIME = 1_760_000_000  # Moodle's timemodified (Unix seconds), Oct 2025


def fake_file(filename, filepath="/", size=11, timemodified=FAKE_MTIME):
    # size 11 = len(b"hello world"), what fake_get_response sends
    return {"type": "file", "filename": filename, "filepath": filepath,
            "filesize": size, "timemodified": timemodified, "fileurl": URL + filename}


FAKE_SECTIONS = [
    {"id": 1, "section": 0, "name": "General", "modules": [
        {"modname": "resource", "name": "Slides", "contents": [
            fake_file("folie1.pdf"), fake_file("folie1_notes.pdf"),
        ]},
        {"modname": "url", "name": "Zoom", "contents": [
            {"type": "url", "filename": "Zoom", "fileurl": "https://zoom.example"},
        ]},
        {"modname": "label", "name": "Willkommen!"},
        {"modname": "forum", "name": "Ankündigungen"},
    ]},
    {"id": 2, "section": 1, "name": "Übungen: Blätter", "modules": [
        {"modname": "folder", "name": "Blätter", "contents": [
            fake_file("blatt1.pdf"), fake_file("lösung.pdf", filepath="/Sub/"),
        ]},
        {"modname": "resource", "name": "Not published yet"},  # no contents
        {"modname": "resource", "name": "Copy", "contents": [fake_file("Folie1.pdf")]},
        {"modname": "resource", "name": "Copy 2", "contents": [fake_file("blatt.pdf")]},
        {"modname": "resource", "name": "Copy 3", "contents": [fake_file("blatt.pdf")]},
    ]},
    {"id": 3, "section": 2, "name": "Empty", "modules": []},
]


# --- sanitize_name ---------------------------------------------------------

def test_sanitize_replaces_invalid_characters():
    assert sanitize_name('a\\b/c:d*e?f"g<h>i|j') == "a_b_c_d_e_f_g_h_i_j"


def test_sanitize_strips_edges_and_collapses_spaces():
    assert sanitize_name("  . Woche   1 \t Folien .. ") == "Woche 1 Folien"


def test_sanitize_keeps_umlauts_and_emoji():
    assert sanitize_name("Übung für Ökonomen 📚.pdf") == "Übung für Ökonomen 📚.pdf"


def test_sanitize_shortens_long_name_but_keeps_extension():
    result = sanitize_name("x" * 200 + ".pdf")
    assert len(result) <= 80
    assert result.endswith("xxx.pdf")


def test_sanitize_shortens_long_name_without_extension():
    assert len(sanitize_name("Woche " * 30)) <= 80


def test_sanitize_empty_name():
    assert sanitize_name("  ...  ") == "_"
    assert sanitize_name("") == "_"


# --- section_folder_name / unique_path ------------------------------------

def test_section_folder_name():
    assert section_folder_name({"section": 0, "name": "General"}) == "00 General"
    assert section_folder_name({"section": 12, "name": "Woche 12: Test"}) == "12 Woche 12_ Test"
    assert section_folder_name({"section": 3, "name": ""}) == "03 Section"


def test_unique_path_adds_numbers_case_insensitively():
    used: set[str] = set()
    assert unique_path(Path("a/file.pdf"), used) == Path("a/file.pdf")
    assert unique_path(Path("a/FILE.pdf"), used) == Path("a/FILE (2).pdf")
    assert unique_path(Path("a/file.pdf"), used) == Path("a/file (3).pdf")
    assert unique_path(Path("b/file.pdf"), used) == Path("b/file.pdf")  # other folder


# --- plan_downloads --------------------------------------------------------

def test_plan_downloads_structure():
    paths = [path.as_posix() for _, path in plan_downloads(FAKE_SECTIONS)]
    assert paths == [
        "00 General/folie1.pdf",
        "00 General/folie1_notes.pdf",
        "01 Übungen_ Blätter/Blätter/blatt1.pdf",
        "01 Übungen_ Blätter/Blätter/Sub/lösung.pdf",
        "01 Übungen_ Blätter/Folie1.pdf",  # different folder than 00's folie1.pdf
        "01 Übungen_ Blätter/blatt.pdf",
        "01 Übungen_ Blätter/blatt (2).pdf",
    ]


def test_plan_downloads_keeps_file_items():
    item, _ = plan_downloads(FAKE_SECTIONS)[0]
    assert item["fileurl"] == URL + "folie1.pdf"


# --- mask_token / download_file -------------------------------------------

def test_mask_token():
    assert mask_token(f"GET {URL}?token={FAKE_TOKEN} failed", FAKE_TOKEN) == f"GET {URL}?token=*** failed"


def fake_get_response(chunks=(b"hello ", b"world"), content_type="application/pdf", json_body=None):
    response = MagicMock()
    response.headers = {"Content-Type": content_type}
    response.iter_content.return_value = list(chunks)
    response.json.return_value = json_body
    return response


@patch("downloader.requests.get")
def test_download_file_writes_file_and_sends_token_as_param(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    dest = tmp_path / "folie1.pdf"

    assert download_file(URL, FAKE_TOKEN, dest) == 11
    assert dest.read_bytes() == b"hello world"
    assert not (tmp_path / "folie1.pdf.part").exists()
    args, kwargs = mock_get.call_args
    assert FAKE_TOKEN not in args[0]
    assert kwargs["params"] == {"token": FAKE_TOKEN}
    assert kwargs["stream"] is True


@patch("downloader.requests.get")
def test_download_file_overwrites_existing_file(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    dest = tmp_path / "folie1.pdf"
    dest.write_bytes(b"old")
    download_file(URL, FAKE_TOKEN, dest)
    assert dest.read_bytes() == b"hello world"


@patch("downloader.requests.get")
def test_download_file_error_hides_token_and_removes_part(mock_get, tmp_path):
    response = fake_get_response()

    def broken_stream(_size):
        yield b"half"
        raise requests.ConnectionError(f"Connection broken: {URL}?token={FAKE_TOKEN}")

    response.iter_content.side_effect = broken_stream
    mock_get.return_value = response
    dest = tmp_path / "folie1.pdf"

    with pytest.raises(DownloadError) as info:
        download_file(URL, FAKE_TOKEN, dest)
    assert str(info.value) == "connection lost, will retry next run"  # no raw requests text
    assert mock_get.call_count == 2  # one retry
    assert not dest.exists()
    assert not (tmp_path / "folie1.pdf.part").exists()


@patch("downloader.requests.get")
def test_download_file_retries_once_after_timeout(mock_get, tmp_path, no_retry_pause):
    mock_get.side_effect = [requests.ReadTimeout(f"{URL}?token={FAKE_TOKEN}"), fake_get_response()]
    dest = tmp_path / "folie1.pdf"
    assert download_file(URL, FAKE_TOKEN, dest) == 11
    assert dest.read_bytes() == b"hello world"
    no_retry_pause.assert_called_once_with(2.5)


@patch("downloader.requests.get")
def test_download_file_two_timeouts_give_short_error(mock_get, tmp_path, no_retry_pause):
    mock_get.side_effect = requests.ConnectTimeout(f"{URL}?token={FAKE_TOKEN}")
    with pytest.raises(DownloadError) as info:
        download_file(URL, FAKE_TOKEN, tmp_path / "folie1.pdf")
    assert str(info.value) == "timeout, will retry next run"
    assert mock_get.call_count == 2
    assert no_retry_pause.call_count == 1


@patch("downloader.requests.get")
def test_download_file_http_error_is_not_retried(mock_get, tmp_path, no_retry_pause):
    response = fake_get_response()
    response.status_code = 404
    response.raise_for_status.side_effect = requests.HTTPError(
        f"404 Not Found for url: {URL}?token={FAKE_TOKEN}", response=response)
    mock_get.return_value = response
    with pytest.raises(DownloadError, match=r"^HTTP 404$"):
        download_file(URL, FAKE_TOKEN, tmp_path / "folie1.pdf")
    assert mock_get.call_count == 1
    no_retry_pause.assert_not_called()


@patch("downloader.requests.get")
def test_download_file_expired_token(mock_get, tmp_path):
    mock_get.return_value = fake_get_response(
        content_type="application/json; charset=utf-8",
        json_body={"error": "Invalid token", "errorcode": "invalidtoken"},
    )
    with pytest.raises(TokenExpiredError):
        download_file(URL, FAKE_TOKEN, tmp_path / "folie1.pdf")
    assert not (tmp_path / "folie1.pdf").exists()


# --- download_course -------------------------------------------------------

FAKE_COURSE = {"id": 99, "shortname": "MIKRO", "fullname": "Mikroökonomik: WiSe 26/27"}


@patch("downloader.requests.get")
@patch("downloader.get_assignments", return_value=[])
@patch("downloader.get_course_contents", return_value=FAKE_SECTIONS[:1] + [{
    "id": 5, "section": 1, "name": "Week 1", "modules": [
        {"modname": "resource", "name": "Broken", "contents": [fake_file("broken.pdf")]},
    ]}])
def test_download_course_continues_after_error(_contents, _assign, mock_get, tmp_path, capsys):
    def fake_get(url, **kwargs):
        if url.endswith("broken.pdf"):
            raise requests.ReadTimeout(f"failed {url}?token={kwargs['params']['token']}")
        return fake_get_response()

    mock_get.side_effect = fake_get

    result = download_course(FAKE_TOKEN, FAKE_COURSE, tmp_path)

    assert (result.new, result.updated, result.skipped, result.errors) == (3, 0, 0, 1)  # + Links.html
    assert result.bytes == 22
    course_dir = tmp_path / "Mikroökonomik_ WiSe 26_27"
    assert (course_dir / "00 General" / "folie1.pdf").read_bytes() == b"hello world"
    assert (course_dir / "00 General" / "folie1_notes.pdf").exists()
    out = capsys.readouterr().out
    assert "Failed (timeout, will retry next run): 01 Week 1/broken.pdf" in out
    assert FAKE_TOKEN not in out


# --- step 1.5: re-runs download only new and changed files -----------------

def write_local(path: Path, data: bytes = b"hello world", mtime: int = FAKE_MTIME) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


def test_is_up_to_date_same_size_and_mtime(tmp_path):
    dest = write_local(tmp_path / "a.pdf")
    assert is_up_to_date(dest, fake_file("a.pdf")) is True


def test_is_up_to_date_false_cases(tmp_path):
    dest = write_local(tmp_path / "a.pdf")
    assert is_up_to_date(dest, fake_file("a.pdf", size=12)) is False
    assert is_up_to_date(dest, fake_file("a.pdf", timemodified=FAKE_MTIME + 60)) is False
    assert is_up_to_date(tmp_path / "missing.pdf", fake_file("missing.pdf")) is False


def test_is_up_to_date_without_moodle_metadata_downloads_again(tmp_path):
    dest = write_local(tmp_path / "a.pdf")
    item = fake_file("a.pdf")
    del item["timemodified"]
    assert is_up_to_date(dest, item) is False
    item = fake_file("a.pdf")
    del item["filesize"]
    assert is_up_to_date(dest, item) is False


@patch("downloader.requests.get")
def test_download_file_sets_mtime(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    dest = tmp_path / "a.pdf"
    download_file(URL, FAKE_TOKEN, dest, FAKE_MTIME)
    assert int(dest.stat().st_mtime) == FAKE_MTIME


def test_remove_leftover_parts_keeps_real_moodle_part_files(tmp_path):
    leftover = write_local(tmp_path / "00 General" / "folie1.pdf.part", b"half")
    real = write_local(tmp_path / "00 General" / "archive.part")  # Moodle's own name
    assert remove_leftover_parts(tmp_path, {real}) == 1
    assert not leftover.exists()
    assert real.exists()


def test_remove_leftover_parts_missing_course_dir(tmp_path):
    assert remove_leftover_parts(tmp_path / "not yet", set()) == 0


ONE_SECTION = [{"id": 1, "section": 0, "name": "General", "modules": [
    {"modname": "resource", "name": "Slides", "contents": [
        fake_file("folie1.pdf"), fake_file("folie2.pdf"),
    ]},
]}]
COURSE_DIR_NAME = "Mikroökonomik_ WiSe 26_27"


def run_course(mock_get, sections, tmp_path, assignments=None, save_html=True, redownload=False):
    """Run download_course with mocked Moodle API calls (none of them reach the network)."""
    assign_mock = (
        patch("downloader.get_assignments", side_effect=assignments)
        if isinstance(assignments, Exception)
        else patch("downloader.get_assignments", return_value=assignments or [])
    )
    with patch("downloader.get_course_contents", return_value=sections), assign_mock:
        return download_course(FAKE_TOKEN, FAKE_COURSE, tmp_path, save_html, redownload=redownload)


@patch("downloader.requests.get")
def test_second_run_skips_everything(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    first = run_course(mock_get, ONE_SECTION, tmp_path)
    assert (first.new, first.updated, first.skipped, first.errors) == (2, 0, 0, 0)

    mock_get.reset_mock()
    second = run_course(mock_get, ONE_SECTION, tmp_path)
    assert (second.new, second.updated, second.skipped, second.errors) == (0, 0, 2, 0)
    assert second.bytes == 0
    mock_get.assert_not_called()
    assert "Skipped (downloaded before): 00 General/folie1.pdf" in capsys.readouterr().out


@pytest.mark.parametrize("changed", [
    {"timemodified": FAKE_MTIME + 3600},  # re-uploaded on Moodle
    {"size": 999},                        # different size
])
@patch("downloader.requests.get")
def test_changed_file_is_downloaded_again(mock_get, tmp_path, changed):
    course_dir = tmp_path / COURSE_DIR_NAME / "00 General"
    write_local(course_dir / "folie1.pdf")  # up to date
    write_local(course_dir / "folie2.pdf", b"old version")
    sections = [{"id": 1, "section": 0, "name": "General", "modules": [
        {"modname": "resource", "name": "Slides", "contents": [
            fake_file("folie1.pdf"), fake_file("folie2.pdf", **changed),
        ]},
    ]}]
    mock_get.return_value = fake_get_response()

    result = run_course(mock_get, sections, tmp_path)

    assert (result.new, result.updated, result.skipped, result.errors) == (0, 1, 1, 0)
    assert (course_dir / "folie2.pdf").read_bytes() == b"hello world"
    expected_mtime = changed.get("timemodified", FAKE_MTIME)
    assert int((course_dir / "folie2.pdf").stat().st_mtime) == expected_mtime
    assert mock_get.call_count == 1


@patch("downloader.requests.get")
def test_leftover_part_is_removed_before_download(mock_get, tmp_path, capsys):
    course_dir = tmp_path / COURSE_DIR_NAME / "00 General"
    leftover = write_local(course_dir / "folie1.pdf.part", b"half")
    mock_get.return_value = fake_get_response()

    result = run_course(mock_get, ONE_SECTION, tmp_path)

    assert not leftover.exists()
    assert result.new == 2
    assert "Removed 1 unfinished .part file(s)" in capsys.readouterr().out


# --- step 1.6: pages and assignments ----------------------------------------

def page(name, *contents, cmid=10):
    return {"id": cmid, "modname": "page", "name": name, "contents": list(contents)}


def assign_module(cmid, name="Blatt"):
    return {"id": cmid, "modname": "assign", "name": name}  # no contents, like on Moodle


def assignment(cmid, name, attachments=(), intro="<p>Abgabe bis Freitag</p>"):
    return {"id": cmid + 1000, "cmid": cmid, "name": name, "intro": intro,
            "introattachments": list(attachments)}


def test_plan_page_html_and_images():
    sections = [{"section": 0, "name": "General", "modules": [
        page("Skript: Kapitel 1", fake_file("index.html"), fake_file("img.png"),
             fake_file("deep.png", filepath="/pics/")),
    ]}]
    paths = [path.as_posix() for _, path in plan_downloads(sections)]
    assert paths == [
        "00 General/Skript_ Kapitel 1.html",
        "00 General/Skript_ Kapitel 1_files/img.png",
        "00 General/Skript_ Kapitel 1_files/pics/deep.png",
    ]


def test_plan_pages_with_same_name_get_matching_files_folder():
    sections = [{"section": 0, "name": "General", "modules": [
        page("Skript", fake_file("index.html"), cmid=1),
        page("Skript", fake_file("index.html"), fake_file("img.png"), cmid=2),
        page("Not published", cmid=3),  # no contents
    ]}]
    paths = [path.as_posix() for _, path in plan_downloads(sections)]
    assert paths == [
        "00 General/Skript.html",
        "00 General/Skript (2).html",
        "00 General/Skript (2)_files/img.png",
    ]


ASSIGN_SECTIONS = [
    {"section": 0, "name": "General", "modules": [assign_module(7, "Ohne Anhang")]},
    {"section": 3, "name": "Woche 3", "modules": [assign_module(8)]},
]


def test_plan_assignments_uses_section_of_cmid():
    assignments = [
        assignment(7, "Ohne Anhang"),                                      # skipped: no files
        assignment(8, "Blatt 3: Lösung?", [fake_file("aufgabe.pdf"),
                                            fake_file("daten.csv", filepath="/data/")]),
        assignment(99, "Hidden", [fake_file("x.pdf")]),                   # skipped: cmid unknown
    ]
    downloads, descriptions = plan_assignments(assignments, ASSIGN_SECTIONS, set())
    assert [path.as_posix() for _, path in downloads] == [
        "03 Woche 3/Blatt 3_ Lösung_/aufgabe.pdf",
        "03 Woche 3/Blatt 3_ Lösung_/data/daten.csv",
    ]
    assert [(path.as_posix(), text) for path, text in descriptions] == [
        ("03 Woche 3/Blatt 3_ Lösung_/description.html", "<p>Abgabe bis Freitag</p>"),
    ]


def test_write_description_new_skipped_updated(tmp_path):
    dest = tmp_path / "Blatt" / "description.html"
    assert write_description(dest, "<p>Übung</p>") == "new"
    assert dest.read_bytes().startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Safari
    assert dest.read_text(encoding="utf-8-sig") == "<p>Übung</p>"
    assert write_description(dest, "<p>Übung</p>") == "skipped"
    assert write_description(dest, "<p>Übung, neu</p>") == "updated"
    assert not (tmp_path / "Blatt" / "description.html.part").exists()


COURSE_WITH_PAGE_AND_ASSIGN = [
    {"section": 0, "name": "General", "modules": [page("Skript", fake_file("index.html"))]},
    {"section": 3, "name": "Woche 3", "modules": [assign_module(8)]},
]
ASSIGNMENTS = [assignment(8, "Blatt", [fake_file("aufgabe.pdf")])]


@patch("downloader.requests.get")
def test_page_and_assignment_download_and_second_run_skips(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    first = run_course(mock_get, COURSE_WITH_PAGE_AND_ASSIGN, tmp_path, ASSIGNMENTS)
    assert (first.new, first.updated, first.skipped, first.errors) == (3, 0, 0, 0)
    course_dir = tmp_path / COURSE_DIR_NAME
    assert (course_dir / "00 General" / "Skript.html").read_bytes() == b"hello world"
    assert (course_dir / "03 Woche 3" / "Blatt" / "aufgabe.pdf").exists()
    assert (course_dir / "03 Woche 3" / "Blatt" / "description.html").exists()
    assert "[3/3] New: 03 Woche 3/Blatt/description.html" in capsys.readouterr().out

    mock_get.reset_mock()
    second = run_course(mock_get, COURSE_WITH_PAGE_AND_ASSIGN, tmp_path, ASSIGNMENTS)
    assert (second.new, second.updated, second.skipped, second.errors) == (0, 0, 3, 0)
    mock_get.assert_not_called()


@patch("downloader.requests.get")
def test_without_html_pages_and_descriptions_are_skipped_but_attachments_kept(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    result = run_course(mock_get, COURSE_WITH_PAGE_AND_ASSIGN, tmp_path, ASSIGNMENTS, save_html=False)
    assert (result.new, result.updated, result.skipped, result.errors) == (1, 0, 0, 0)
    course_dir = tmp_path / COURSE_DIR_NAME
    assert (course_dir / "03 Woche 3" / "Blatt" / "aufgabe.pdf").exists()
    assert not (course_dir / "00 General" / "Skript.html").exists()
    assert not (course_dir / "03 Woche 3" / "Blatt" / "description.html").exists()


def test_plan_downloads_without_html_skips_pages():
    sections = [{"section": 0, "name": "General", "modules": [
        page("Skript", fake_file("index.html"), fake_file("img.png")),
        {"modname": "resource", "name": "Slides", "contents": [fake_file("folie1.pdf")]},
    ]}]
    paths = [path.as_posix() for _, path in plan_downloads(sections, save_html=False)]
    assert paths == ["00 General/folie1.pdf"]


@patch("downloader.requests.get")
def test_assignment_error_does_not_stop_course(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    result = run_course(mock_get, ONE_SECTION, tmp_path, MoodleError("Moodle error (accessexception)"))
    assert result.new == 2
    out = capsys.readouterr().out
    assert "Could not load assignments" in out
    assert FAKE_TOKEN not in out


@patch("downloader.requests.get")
def test_expired_token_while_loading_assignments_stops(mock_get, tmp_path):
    with pytest.raises(TokenExpiredError):
        run_course(mock_get, ONE_SECTION, tmp_path, TokenExpiredError("expired"))
    mock_get.assert_not_called()


# --- bugfix: Moodle sends filesize 0 for a page's index.html ----------------

def test_is_up_to_date_unknown_size_compares_only_mtime(tmp_path):
    dest = write_local(tmp_path / "Skript.html", b"x" * 681)  # real size, Moodle says 0
    assert is_up_to_date(dest, fake_file("index.html", size=0)) is True
    assert is_up_to_date(dest, fake_file("index.html", size=0, timemodified=FAKE_MTIME + 60)) is False
    assert is_up_to_date(tmp_path / "missing.html", fake_file("index.html", size=0)) is False


@patch("downloader.requests.get")
def test_page_with_zero_filesize_is_skipped_on_second_run(mock_get, tmp_path):
    sections = [{"section": 0, "name": "General", "modules": [
        page("Skript", fake_file("index.html", size=0)),
    ]}]
    mock_get.return_value = fake_get_response()  # sends 11 bytes, not 0
    first = run_course(mock_get, sections, tmp_path)
    assert first.new == 1

    mock_get.reset_mock()
    second = run_course(mock_get, sections, tmp_path)
    assert (second.new, second.updated, second.skipped) == (0, 0, 1)
    mock_get.assert_not_called()



# --- step 2.2a: documents only ----------------------------------------------

def test_is_document_ignores_case_and_rejects_data_files():
    assert is_document("Folie 1.PDF") and is_document("blatt.docx") and is_document("x.pptx")
    assert not is_document("daten.dta") and not is_document("code.do")
    assert not is_document("archive.zip") and not is_document("README")


def test_describe_types_most_common_first():
    assert describe_types(Counter({"csv": 3, "dta": 8, "": 1})) == "12 (dta 8, csv 3, no extension 1)"


MIXED_SECTIONS = [{"id": 1, "section": 0, "name": "General", "modules": [
    {"modname": "resource", "name": "Data", "contents": [
        fake_file("folie.pdf"), fake_file("daten.dta"), fake_file("daten2.dta"),
    ]},
    {"modname": "folder", "name": "Material", "contents": [
        fake_file("Blatt.DOCX"), fake_file("code.zip", filepath="/Sub/"),
    ]},
    page("Infos", fake_file("index.html"), fake_file("bild.png")),
]}]


def test_plan_downloads_docs_only_skips_and_counts_non_documents():
    filtered = Counter()
    planned = plan_downloads(MIXED_SECTIONS, docs_only=True, filtered=filtered)
    paths = [p.as_posix() for _, p in planned]
    assert paths == ["00 General/folie.pdf", "00 General/Material/Blatt.DOCX",
                     "00 General/Infos.html", "00 General/Infos_files/bild.png"]  # pages untouched
    assert filtered == Counter({"dta": 2, "zip": 1})


def test_plan_downloads_without_docs_only_keeps_everything():
    filtered = Counter()
    planned = plan_downloads(MIXED_SECTIONS, filtered=filtered)
    assert len(planned) == 7
    assert not filtered


def test_docs_only_does_not_change_names_of_kept_files():
    """Filtered files still reserve their path, so kept files get the same names either way."""
    sections = [{"id": 1, "section": 0, "name": "G", "modules": [
        {"modname": "resource", "name": "A", "contents": [fake_file("blatt.pdf")]},
        {"modname": "resource", "name": "B", "contents": [fake_file("Blatt.pdf")]},
        {"modname": "resource", "name": "C", "contents": [fake_file("x.dta")]},
    ]}]
    with_filter = [p for _, p in plan_downloads(sections, docs_only=True)]
    without = [p for _, p in plan_downloads(sections)]
    assert with_filter == without[:2]


def test_plan_assignments_docs_only_filters_attachments():
    sections = [{"id": 1, "section": 3, "name": "Abgaben", "modules": [assign_module(7)]}]
    assignments = [assignment(7, "Blatt 1", [fake_file("aufgabe.pdf"), fake_file("daten.csv")])]
    filtered = Counter()
    downloads, descriptions = plan_assignments(assignments, sections, set(), True, filtered)
    assert [p.name for _, p in downloads] == ["aufgabe.pdf"]
    assert len(descriptions) == 1
    assert filtered == Counter({"csv": 1})


@patch("downloader.requests.get")
def test_download_course_docs_only_reports_what_was_left_out(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    with patch("downloader.get_course_contents", return_value=MIXED_SECTIONS), \
         patch("downloader.get_assignments", return_value=[]):
        result = download_course(FAKE_TOKEN, FAKE_COURSE, tmp_path, save_html=False, docs_only=True)
    assert (result.new, result.errors) == (2, 0)
    assert result.filtered == Counter({"dta": 2, "zip": 1})
    assert "Not downloaded (not a document): 3 (dta 2, zip 1)" in capsys.readouterr().out
    assert not (tmp_path / COURSE_DIR_NAME / "00 General" / "daten.dta").exists()



# --- step 2.2b: manifest of downloaded files ---------------------------------

MANIFEST = Path("_settings") / "manifest.txt"


def test_manifest_line_format_and_missing_metadata():
    assert manifest_line(fake_file("a.pdf")) == f"{FAKE_MTIME} {URL}a.pdf"
    item = fake_file("a.pdf")
    del item["timemodified"]
    assert manifest_line(item) is None


def test_manifest_line_never_contains_a_token():
    item = fake_file("a.pdf")
    item["fileurl"] += f"?forcedownload=1&token={FAKE_TOKEN}"
    line = manifest_line(item)
    assert FAKE_TOKEN not in line and line.endswith("a.pdf?forcedownload=1")


def test_load_manifest_missing_file_and_comments(tmp_path):
    assert load_manifest(tmp_path / "missing.txt") == set()
    path = tmp_path / "m.txt"
    path.write_text("# header\n1 https://x/a.pdf\n\n", encoding="utf-8")
    assert load_manifest(path) == {"1 https://x/a.pdf"}


@patch("downloader.requests.get")
def test_first_run_writes_manifest_without_token(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    run_course(mock_get, ONE_SECTION, tmp_path)
    text = (tmp_path / MANIFEST).read_text(encoding="utf-8")
    assert text.startswith("# ")
    assert f"{FAKE_MTIME} {URL}folie1.pdf" in text.splitlines()
    assert FAKE_TOKEN not in text


@patch("downloader.requests.get")
def test_deleted_file_is_not_downloaded_again(mock_get, tmp_path, capsys):
    """The GoodNotes case: imported, then deleted from the downloads folder."""
    mock_get.return_value = fake_get_response()
    run_course(mock_get, ONE_SECTION, tmp_path)
    (tmp_path / COURSE_DIR_NAME / "00 General" / "folie1.pdf").unlink()

    mock_get.reset_mock()
    result = run_course(mock_get, ONE_SECTION, tmp_path)

    assert (result.new, result.skipped) == (0, 2)
    mock_get.assert_not_called()
    assert not (tmp_path / COURSE_DIR_NAME / "00 General" / "folie1.pdf").exists()


@patch("downloader.requests.get")
def test_redownload_brings_deleted_file_back_and_skips_the_rest(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    run_course(mock_get, ONE_SECTION, tmp_path)
    (tmp_path / COURSE_DIR_NAME / "00 General" / "folie1.pdf").unlink()
    lines_before = (tmp_path / MANIFEST).read_text(encoding="utf-8").splitlines()

    mock_get.reset_mock()
    result = run_course(mock_get, ONE_SECTION, tmp_path, redownload=True)

    assert (result.new, result.skipped) == (1, 1)  # folie2 is still up to date on disk
    assert mock_get.call_count == 1
    assert (tmp_path / MANIFEST).read_text(encoding="utf-8").splitlines() == lines_before  # no duplicates


@patch("downloader.requests.get")
def test_file_changed_on_moodle_is_downloaded_although_in_manifest(mock_get, tmp_path):
    mock_get.return_value = fake_get_response()
    run_course(mock_get, ONE_SECTION, tmp_path)
    changed = [{"id": 1, "section": 0, "name": "General", "modules": [
        {"modname": "resource", "name": "Slides", "contents": [
            fake_file("folie1.pdf", timemodified=FAKE_MTIME + 3600), fake_file("folie2.pdf"),
        ]},
    ]}]
    mock_get.reset_mock()
    result = run_course(mock_get, changed, tmp_path)
    assert (result.updated, result.skipped) == (1, 1)
    assert f"{FAKE_MTIME + 3600} {URL}folie1.pdf" in load_manifest(tmp_path / MANIFEST)


@patch("downloader.requests.get")
def test_old_downloads_without_manifest_are_adopted_without_downloading(mock_get, tmp_path, capsys):
    """Folders synced before stage 2 have no manifest: up-to-date files are just recorded."""
    course_dir = tmp_path / COURSE_DIR_NAME / "00 General"
    write_local(course_dir / "folie1.pdf")
    write_local(course_dir / "folie2.pdf")

    result = run_course(mock_get, ONE_SECTION, tmp_path)

    assert (result.new, result.skipped) == (0, 2)
    mock_get.assert_not_called()
    assert len(load_manifest(tmp_path / MANIFEST)) == 2
    assert "Skipped (up to date): 00 General/folie1.pdf" in capsys.readouterr().out


@patch("downloader.requests.get")
def test_failed_download_is_not_added_to_manifest(mock_get, tmp_path):
    mock_get.side_effect = requests.HTTPError(response=MagicMock(status_code=404))
    result = run_course(mock_get, ONE_SECTION, tmp_path)
    assert result.errors == 2
    assert load_manifest(tmp_path / MANIFEST) == set()



# --- step 2.2c: Links.html ---------------------------------------------------

def url_module(name, url):
    return {"modname": "url", "name": name, "contents": [
        {"type": "url", "filename": name, "fileurl": url}]}


LINK_SECTIONS = [
    {"id": 1, "section": 0, "name": "General", "modules": [
        url_module("Zoom <Vorlesung>", "https://zoom.example/j/1?pwd=a&b=c"),
        {"modname": "resource", "name": "Slides", "contents": [fake_file("folie1.pdf")]},
    ]},
    {"id": 2, "section": 1, "name": "", "modules": [url_module("PINGO", "https://pingo.example")]},
    {"id": 3, "section": 2, "name": "No links", "modules": []},
]


def test_build_links_page_groups_by_section_and_escapes():
    page_html = build_links_page("Mikro & Makro", LINK_SECTIONS)
    assert "<title>Links: Mikro &amp; Makro</title>" in page_html
    assert "<h2>General</h2>" in page_html and "<h2>Section 1</h2>" in page_html
    assert "No links" not in page_html
    assert '<a href="https://zoom.example/j/1?pwd=a&amp;b=c">Zoom &lt;Vorlesung&gt;</a>' in page_html
    assert page_html.index("Zoom") < page_html.index("PINGO")  # course order


def test_build_links_page_none_without_links_and_strips_tokens():
    assert build_links_page("Kurs", ONE_SECTION) is None
    sections = [{"id": 1, "section": 0, "name": "G", "modules": [
        url_module("Moodle", f"https://moodle.example/x.php?id=5&token={FAKE_TOKEN}")]}]
    page_html = build_links_page("Kurs", sections)
    assert FAKE_TOKEN not in page_html and "x.php?id=5" in page_html


@patch("downloader.requests.get")
def test_links_page_is_written_once_and_even_without_html(mock_get, tmp_path, capsys):
    mock_get.return_value = fake_get_response()
    first = run_course(mock_get, LINK_SECTIONS, tmp_path, save_html=False)
    links = tmp_path / COURSE_DIR_NAME / "Links.html"
    assert first.new == 2  # folie1.pdf + Links.html
    assert "PINGO" in links.read_text(encoding="utf-8-sig")

    second = run_course(mock_get, LINK_SECTIONS, tmp_path, save_html=False)
    assert (second.new, second.updated, second.skipped) == (0, 0, 2)
    assert "Skipped (up to date): Links.html" in capsys.readouterr().out
