"""Unit tests for show_course on fake course data. No network, no token."""
import pytest

from moodle_api import MoodleError
from show_course import format_size, parse_course_id, print_tree, summarize_modules

FAKE_SECTIONS = [
    {"id": 1, "name": "Allgemeines", "modules": [
        {"id": 10, "modname": "resource", "name": "Vorlesung 1", "contents": [
            {"type": "file", "filename": "folie1.pdf", "filesize": 524288},
            {"type": "file", "filename": "folie1_notes.pdf", "filesize": 1536},
        ]},
        {"id": 11, "modname": "url", "name": "Zoom-Link", "contents": [
            {"type": "url", "filename": "Zoom-Link", "filesize": 0},
        ]},
        {"id": 12, "modname": "label", "name": "Willkommen!"},
    ]},
    {"id": 2, "name": "Übungen", "modules": [
        {"id": 20, "modname": "folder", "name": "Blätter", "contents": [
            {"type": "file", "filename": "blatt1.pdf", "filesize": 2048},
        ]},
        {"id": 21, "modname": "resource", "name": "Leere Ressource", "contents": []},
    ]},
    {"id": 3, "name": "", "modules": []},
]


def test_format_size():
    assert format_size(0) == "0.0 KB"
    assert format_size(1536) == "1.5 KB"
    assert format_size(524288) == "512.0 KB"


def test_summarize_modules():
    assert summarize_modules(FAKE_SECTIONS) == {
        "resource": (2, 1),
        "url": (1, 0),  # has contents, but no real file
        "label": (1, 0),
        "folder": (1, 1),
    }


def test_print_tree(capsys):
    print_tree(FAKE_SECTIONS)
    out = capsys.readouterr().out

    assert "[Section] Allgemeines" in out
    assert "resource" in out and "Vorlesung 1" in out
    assert "- folie1.pdf (512.0 KB)" in out
    assert "- blatt1.pdf (2.0 KB)" in out
    assert "- [url] Zoom-Link" in out
    assert "(no contents)" in out
    assert "[Section] (no name)" in out
    assert "(empty)" in out


def test_parse_course_id():
    assert parse_course_id(["1234"]) == 1234


@pytest.mark.parametrize("argv", [[], ["abc"], ["1", "2"]])
def test_parse_course_id_bad_input(argv):
    with pytest.raises(MoodleError, match="Usage"):
        parse_course_id(argv)
