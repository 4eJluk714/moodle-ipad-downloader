"""End-to-end tests: the real main.main() against a FAKE Moodle server on localhost.

Unlike the unit tests, nothing inside the program is mocked except the token source
(get_token, so no keyring) and the server address: requests really sends POSTs and
downloads over HTTP. The fake server checks the security rules on every request:
the token travels in the POST body for API calls and as a URL parameter only for
file downloads (webservice/pluginfile.php).
"""
import contextlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

import main
import moodle_api

FAKE_TOKEN = "FAKE_TOKEN_123"
FAKE_MTIME = 1_760_000_000
FILES = {
    "folie1.pdf": b"%PDF slides",
    "blatt1.pdf": b"%PDF sheet",
    "daten.dta": b"stata data",
    "aufgabe.pdf": b"%PDF task",
}
COURSE_DIR = "Ökonometrie & Daten"  # Moodle sends 'Ökonometrie &amp; Daten '


class FakeMoodle(BaseHTTPRequestHandler):
    """Answers the four web service functions the program uses, and file downloads."""

    def log_message(self, *args):  # keep pytest output clean
        pass

    def send_body(self, data: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def file_entry(self, name: str) -> dict:
        base = f"http://127.0.0.1:{self.server.server_port}/webservice/pluginfile.php/7/mod_resource/content/1/"
        return {"type": "file", "filename": name, "filepath": "/", "filesize": len(FILES[name]),
                "timemodified": FAKE_MTIME, "fileurl": base + name}

    def do_POST(self):
        body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.server.log.append(("POST", self.path))
        if body.get("wstoken") != [FAKE_TOKEN] or FAKE_TOKEN in self.path:
            self.server.violations.append(f"API call without token in body: {self.path}")
        if self.server.token_expired:
            answer = {"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "Invalid token"}
        else:
            answer = self.answer(body["wsfunction"][0], body)
        self.send_body(json.dumps(answer).encode(), "application/json")

    def answer(self, function: str, body: dict):
        if function == "core_course_get_enrolled_courses_by_timeline_classification":
            return {"courses": [{"id": 5, "shortname": "OEK", "fullname": "Ökonometrie &amp; Daten "}]}
        if function == "core_course_get_contents":
            return [
                {"id": 1, "section": 0, "name": "Allgemeines", "modules": [
                    {"id": 10, "modname": "resource", "name": "Folien", "contents": [self.file_entry("folie1.pdf")]},
                    {"id": 11, "modname": "url", "name": "Zoom", "contents": [
                        {"type": "url", "filename": "Zoom", "fileurl": "https://zoom.example/j/1"}]},
                ]},
                {"id": 2, "section": 1, "name": "Übungen", "modules": [
                    {"id": 12, "modname": "folder", "name": "Blätter", "contents": [
                        self.file_entry("blatt1.pdf"), self.file_entry("daten.dta")]},
                    {"id": 13, "modname": "assign", "name": "Abgabe 1"},
                ]},
            ]
        if function == "mod_assign_get_assignments":
            assert body["courseids[0]"] == ["5"]  # the array format Moodle expects
            return {"courses": [{"id": 5, "assignments": [
                {"id": 99, "cmid": 13, "name": "Abgabe 1", "intro": "<p>bis Freitag</p>",
                 "introattachments": [self.file_entry("aufgabe.pdf")]}]}]}
        return {"exception": "moodle_exception", "errorcode": "unknownfunction", "message": function}

    def do_GET(self):
        url = urlsplit(self.path)
        self.server.log.append(("GET", url.path))
        if parse_qs(url.query).get("token") != [FAKE_TOKEN]:
            self.server.violations.append(f"download without token parameter: {url.path}")
        self.send_body(FILES[url.path.rsplit("/", 1)[1]], "application/octet-stream")


@pytest.fixture
def moodle():
    """Start the fake server, point the program at it and yield the server."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMoodle)
    server.log, server.violations, server.token_expired = [], [], False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    rest_url = f"http://127.0.0.1:{server.server_port}/webservice/rest/server.php"
    with patch.object(moodle_api, "REST_URL", rest_url), \
         patch.object(main, "get_token", return_value=(FAKE_TOKEN, {"fullname": "Test Student"})):
        yield server
    server.shutdown()
    server.server_close()
    assert server.violations == []


def run(argv, config_path, replies=()) -> str:
    """Run main.main like the real script (errors printed, not raised); return the output."""
    replies = list(replies)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        try:
            main.main(argv, config_path=config_path, input_func=lambda prompt: replies.pop(0))
        except moodle_api.MoodleError as error:
            print(f"Error: {error}")
    text = output.getvalue()
    assert FAKE_TOKEN not in text
    return text


def downloads(server) -> list[str]:
    return [path for method, path in server.log if method == "GET"]


def test_full_sync_cycle(moodle, tmp_path):
    config, out = tmp_path / "config.json", tmp_path / "out"
    course = out / COURSE_DIR

    # First run: choose all courses, save HTML: no, documents only: no
    text = run(["--out", str(out)], config, ["all", "n", "n"])
    assert len(downloads(moodle)) == 4
    assert (course / "01 Übungen" / "Blätter" / "daten.dta").read_bytes() == FILES["daten.dta"]
    assert (course / "01 Übungen" / "Abgabe 1" / "aufgabe.pdf").is_file()
    assert "https://zoom.example/j/1" in (course / "Links.html").read_text(encoding="utf-8-sig")
    manifest = (out / "_settings" / "manifest.txt").read_text(encoding="utf-8")
    assert len([line for line in manifest.splitlines() if not line.startswith("#")]) == 4
    assert FAKE_TOKEN not in manifest
    assert json.loads(config.read_text(encoding="utf-8"))["docs_only"] is False
    assert "New: Links.html" in text

    # Second run: nothing to download
    moodle.log.clear()
    text = run(["--out", str(out)], config)
    assert downloads(moodle) == []
    assert "Skipped (downloaded before): 00 Allgemeines/folie1.pdf" in text

    # Deleted after importing it elsewhere: stays deleted ...
    (course / "00 Allgemeines" / "folie1.pdf").unlink()
    run(["--out", str(out)], config)
    assert downloads(moodle) == []
    assert not (course / "00 Allgemeines" / "folie1.pdf").exists()

    # ... until --redownload
    run(["--redownload", "--out", str(out)], config)
    assert len(downloads(moodle)) == 1
    assert (course / "00 Allgemeines" / "folie1.pdf").is_file()


def test_docs_only_skips_data_files_and_says_so(moodle, tmp_path):
    config, out = tmp_path / "config.json", tmp_path / "out"
    text = run(["--docs-only", "--out", str(out)], config, ["all", "n", "n"])
    assert not any(path.endswith("daten.dta") for path in downloads(moodle))
    assert len(downloads(moodle)) == 3
    assert "Not downloaded (not a document): 1 (dta 1)" in text
    assert "py main.py --all-files" in text


def test_expired_token_gives_a_friendly_message(moodle, tmp_path):
    config, out = tmp_path / "config.json", tmp_path / "out"
    config.write_text('{"courses": [{"id": 5, "name": "Ök"}], "save_html": false}', encoding="utf-8")
    moodle.token_expired = True
    text = run(["--out", str(out)], config)
    assert "Error: Your Moodle token has expired or is invalid" in text
    assert downloads(moodle) == []
