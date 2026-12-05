"""Unit tests for downloader on fake course data. No network: requests.get is mocked."""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from downloader import (
    DownloadError,
    download_course,
    download_file,
    mask_token,
    plan_downloads,
    sanitize_name,
    section_folder_name,
    unique_path,
)
from moodle_api import MoodleError, TokenExpiredError

FAKE_TOKEN = "FAKE_TOKEN_123"
URL = "https://moodle.example/webservice/pluginfile.php/1/mod_resource/content/1/"


def fake_file(filename, filepath="/", size=10):
    return {"type": "file", "filename": filename, "filepath": filepath,
            "filesize": size, "fileurl": URL + filename}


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
    assert FAKE_TOKEN not in str(info.value)
    assert "token=***" in str(info.value)
    assert not dest.exists()
    assert not (tmp_path / "folie1.pdf.part").exists()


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

FAKE_COURSES = [{"id": 99, "shortname": "MIKRO", "fullname": "Mikroökonomik: WiSe 26/27"}]


@patch("downloader.requests.get")
@patch("downloader.get_course_contents", return_value=FAKE_SECTIONS[:1] + [{
    "id": 5, "section": 1, "name": "Week 1", "modules": [
        {"modname": "resource", "name": "Broken", "contents": [fake_file("broken.pdf")]},
    ]}])
@patch("downloader.get_courses", return_value=FAKE_COURSES)
@patch("downloader.get_site_info", return_value={"userid": 42})
def test_download_course_continues_after_error(_info, _courses, _contents, mock_get, tmp_path, capsys):
    def fake_get(url, **kwargs):
        if url.endswith("broken.pdf"):
            raise requests.ConnectionError(f"failed {url}?token={kwargs['params']['token']}")
        return fake_get_response()

    mock_get.side_effect = fake_get

    result = download_course(FAKE_TOKEN, 99, tmp_path)

    assert (result.files, result.bytes, result.errors) == (2, 22, 1)
    course_dir = tmp_path / "Mikroökonomik_ WiSe 26_27"
    assert (course_dir / "00 General" / "folie1.pdf").read_bytes() == b"hello world"
    assert (course_dir / "00 General" / "folie1_notes.pdf").exists()
    out = capsys.readouterr().out
    assert "Failed: 01 Week 1/broken.pdf" in out
    assert FAKE_TOKEN not in out


@patch("downloader.get_courses", return_value=FAKE_COURSES)
@patch("downloader.get_site_info", return_value={"userid": 42})
def test_download_course_unknown_course(_info, _courses, tmp_path):
    with pytest.raises(MoodleError, match="not in your course list"):
        download_course(FAKE_TOKEN, 12345, tmp_path)
