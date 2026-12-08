"""Download the files of one Moodle course into Course/Section/Folder/file.

Modules with real files (seen with show_course.py):
- 'resource' and 'folder': files as they are;
- 'page': index.html saved as '<page name>.html', its images in '<page name>_files/'
  (the HTML is not parsed or rewritten);
- 'assign': no contents in core_course_get_contents, so description and attachments
  come from mod_assign_get_assignments; only assignments with attachments are saved,
  as '<NN section>/<assignment>/description.html' plus the attachments.
Links ('url' modules: Zoom, PINGO, textbooks...) are collected into one 'Links.html'
per course, grouped by section. Everything else (label, forum, quiz, ...) is skipped.

With docs_only=True (the iPad default) only documents are downloaded (see
DOCUMENT_EXTENSIONS); Stata/R data, archives, videos... are skipped and counted, so the
summary says what was left out. Pages are not filtered: save_html decides about them.

Re-runs only download new and changed files. A file is skipped when
- the manifest (<output>/_settings/manifest.txt) lists it with the same 'timemodified':
  it was downloaded before, even if it was deleted or moved since (e.g. after importing
  it into GoodNotes); redownload=True ignores the manifest for one run;
- or the local copy has the same size as Moodle's 'filesize' and its mtime equals
  Moodle's 'timemodified' (set with os.utime after each download); such a file is
  added to the manifest, so folders from before stage 2 are adopted without a download.
The manifest is a plain text file with one 'timemodified fileurl' line per file,
because the iPad shortcut uses the same format: 'does the text contain this line?' is
one action there, while dictionary keys with dots (URLs) do not work in Shortcuts.

A timeout or dropped connection is retried once after a short pause; if it fails
again the file counts as an error and is simply downloaded on the next run.

Security: file downloads (webservice/pluginfile.php) need the token as a URL
parameter, so the raw error text from requests (which contains that URL) is never
shown; errors are reported as a short reason instead.
"""
import html
import os
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import requests

from moodle_api import (
    RETRY_DELAY_SECONDS,
    TIMEOUT_SECONDS,
    MoodleError,
    TokenExpiredError,
    get_assignments,
    get_course_contents,
)

MODULES_WITH_FILES = {"resource", "folder", "page"}
DESCRIPTION_FILE = "description.html"
LINKS_FILE = "Links.html"
MAX_NAME_LENGTH = 80  # per name; keeps the whole path well under Windows' 260 limit
CHUNK_SIZE = 64 * 1024
# ChunkedEncodingError: the connection broke in the middle of the file
CONNECTION_LOST = (requests.ConnectionError, requests.exceptions.ChunkedEncodingError)
# Forbidden on Windows/iPad, plus control characters (0-31)
INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# Relative to the output folder; '_settings' is where the iPad shortcut keeps its files too
MANIFEST_PATH = Path("_settings") / "manifest.txt"
MANIFEST_HEADER = "# moodle-ipad-downloader: files downloaded before, one 'timemodified fileurl' per line\n"
SECRET_PARAMS = {"token", "wstoken"}
# "Documents only": what is useful on an iPad or in GoodNotes. A list of allowed types
# (not of forbidden ones), so the download size stays predictable; the rest is counted.
DOCUMENT_EXTENSIONS = frozenset({
    "pdf", "doc", "docx", "ppt", "pptx", "pps", "ppsx", "xls", "xlsx",
    "odt", "odp", "ods", "txt", "rtf", "md", "epub",
})


class DownloadError(MoodleError):
    """One file could not be downloaded; the message is already token-free."""


@dataclass
class DownloadResult:
    new: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    bytes: int = 0  # downloaded in this run (skipped files do not count)
    # not downloaded because of docs_only, per extension, e.g. {"dta": 8, "csv": 3}
    filtered: Counter = field(default_factory=Counter)


def sanitize_name(name: str, max_length: int = MAX_NAME_LENGTH) -> str:
    """Return a file/folder name that is valid on Windows and iPad.

    Umlauts and emoji are kept; only forbidden characters are replaced.
    Long names are shortened in the stem, so the extension ('.pdf') survives.
    """
    name = " ".join(name.split())  # first: tabs/newlines become single spaces, not '_'
    name = INVALID_CHARS.sub("_", name)
    name = name.strip(" .")  # Windows silently drops trailing dots and spaces

    if len(name) > max_length:
        stem, dot, ext = name.rpartition(".")
        if dot and stem and len(ext) <= 10:
            suffix = dot + ext
            name = stem[: max_length - len(suffix)].rstrip(" .") + suffix
        else:
            name = name[:max_length]
        name = name.strip(" .")
    return name or "_"


def file_type(filename: str) -> str:
    """Return the lower-case extension without the dot ('pdf'), or '' if there is none."""
    return Path(filename).suffix.lower().lstrip(".")


def is_document(filename: str) -> bool:
    """True if the file is a document in the sense of docs_only (see DOCUMENT_EXTENSIONS)."""
    return file_type(filename) in DOCUMENT_EXTENSIONS


def describe_types(counts: Counter) -> str:
    """'12 (dta 8, csv 3, no extension 1)': most common first, for the summary line."""
    parts = [f"{ext or 'no extension'} {n}" for ext, n in counts.most_common()]
    return f"{sum(counts.values())} ({', '.join(parts)})"


def section_folder_name(section: dict) -> str:
    """Return e.g. '01 Lectures': the number keeps sections in course order."""
    name = sanitize_name(section.get("name", "")) if section.get("name") else "Section"
    return f"{section.get('section', 0):02d} {name}"


def unique_path(path: Path, used: set[str]) -> Path:
    """Return path, or 'name (2).ext', 'name (3).ext'... if already used in this run.

    Compared case-insensitively because Windows and iPad treat 'A.pdf' and 'a.pdf'
    as the same file. Only this run counts, not files already on disk.
    """
    candidate = path
    number = 2
    while str(candidate).casefold() in used:
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    used.add(str(candidate).casefold())
    return candidate


def with_subfolders(folder: Path, filepath: str) -> Path:
    """Append Moodle's filepath ('/' or '/Sub/Deeper/') to folder, sanitising each part."""
    for part in filepath.split("/"):
        if part:
            folder = folder / sanitize_name(part)
    return folder


def plan_page(module: dict, section_dir: Path, used: set[str]) -> list[tuple[dict, Path]]:
    """Plan a 'page': index.html -> '<name>.html', other files -> '<name>_files/...'.

    The _files folder is named after the already-unique html name, so a second page
    with the same name gets 'Name (2).html' and 'Name (2)_files' together.
    """
    files = [item for item in module.get("contents", []) if item.get("type") == "file"]
    if not files:
        return []
    html_path = unique_path(section_dir / sanitize_name(module.get("name", "") + ".html"), used)
    files_dir = html_path.with_name(html_path.stem + "_files")
    planned: list[tuple[dict, Path]] = []
    for item in files:
        if item.get("filename") == "index.html" and item.get("filepath", "/") == "/":
            planned.append((item, html_path))
        else:
            folder = with_subfolders(files_dir, item.get("filepath", "/"))
            path = folder / sanitize_name(item.get("filename", ""))
            planned.append((item, unique_path(path, used)))
    return planned


def plan_downloads(
    sections: list[dict], used: set[str] | None = None, save_html: bool = True,
    docs_only: bool = False, filtered: Counter | None = None,
) -> list[tuple[dict, Path]]:
    """Return (file item, path relative to the course folder) for every file to download.

    Pure function: no network, no disk. Modules without contents (not published yet)
    are skipped silently. Pass the same `used` set to plan_assignments so that
    assignments and section files never get the same path.
    save_html=False skips 'page' modules (their .html and _files folder).
    docs_only=True skips files of resources and folders that are not documents and
    counts them per extension in `filtered` (if given). The path is reserved anyway,
    so a file keeps the same name whether the filter is on or off.
    """
    planned: list[tuple[dict, Path]] = []
    used = set() if used is None else used
    for section in sections:
        section_dir = Path(section_folder_name(section))
        for module in section.get("modules", []):
            modname = module.get("modname")
            if modname not in MODULES_WITH_FILES:
                continue
            if modname == "page" and not save_html:
                continue
            if modname == "page":
                planned.extend(plan_page(module, section_dir, used))
                continue
            for item in module.get("contents", []):
                if item.get("type") != "file":
                    continue
                folder = section_dir
                if modname == "folder":
                    folder = with_subfolders(
                        folder / sanitize_name(module.get("name", "")), item.get("filepath", "/")
                    )
                path = unique_path(folder / sanitize_name(item.get("filename", "")), used)
                if docs_only and not is_document(item.get("filename", "")):
                    if filtered is not None:
                        filtered[file_type(item.get("filename", ""))] += 1
                    continue
                planned.append((item, path))
    return planned


def plan_assignments(
    assignments: list[dict], sections: list[dict], used: set[str],
    docs_only: bool = False, filtered: Counter | None = None,
) -> tuple[list[tuple[dict, Path]], list[tuple[Path, str]]]:
    """Return (attachments to download, (description path, intro html) to write).

    The section comes from cmid: core_course_get_contents lists each assignment as a
    module whose 'id' is that cmid. Assignments without attachments are skipped, and so
    are those not in the course contents (hidden from the student).
    docs_only / filtered work as in plan_downloads, for the attachments.
    """
    section_of_cmid = {
        module.get("id"): section
        for section in sections
        for module in section.get("modules", [])
    }
    downloads: list[tuple[dict, Path]] = []
    descriptions: list[tuple[Path, str]] = []
    for assignment in assignments:
        attachments = assignment.get("introattachments") or []
        section = section_of_cmid.get(assignment.get("cmid"))
        if not attachments or section is None:
            continue
        folder = Path(section_folder_name(section)) / sanitize_name(assignment.get("name", ""))
        folder = unique_path(folder, used)
        descriptions.append((unique_path(folder / DESCRIPTION_FILE, used), assignment.get("intro", "")))
        for item in attachments:
            path = with_subfolders(folder, item.get("filepath", "/")) / sanitize_name(
                item.get("filename", "")
            )
            path = unique_path(path, used)
            if docs_only and not is_document(item.get("filename", "")):
                if filtered is not None:
                    filtered[file_type(item.get("filename", ""))] += 1
                continue
            downloads.append((item, path))
    return downloads, descriptions


LINKS_PAGE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Links: {title}</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 42em;
       margin: 2em auto; padding: 0 1em; line-height: 1.5; }}
h2 {{ font-size: 1.1em; margin-top: 1.6em; }}
a {{ word-break: break-word; }}
footer {{ margin-top: 2em; color: #777; font-size: 0.85em; }}
</style>
</head>
<body>
<h1>{title}</h1>
{body}<footer>All links of this Moodle course, collected by moodle-ipad-downloader.</footer>
</body>
</html>
"""


def build_links_page(course_name: str, sections: list[dict]) -> str | None:
    """Return an HTML page with the course's links ('url' modules) by section, or None.

    Pure function. Names and URLs are HTML-escaped; token parameters are removed
    (defensive: links point to other sites and should carry none).
    """
    body = ""
    for section in sections:
        links = [
            (module.get("name") or item.get("filename") or item.get("fileurl"), item["fileurl"])
            for module in section.get("modules", [])
            if module.get("modname") == "url"
            for item in module.get("contents", [])
            if item.get("type") == "url" and item.get("fileurl")
        ]
        if not links:
            continue
        heading = section.get("name") or f"Section {section.get('section', 0)}"
        body += f"<h2>{html.escape(heading)}</h2>\n<ul>\n"
        for name, url in links:
            body += f'<li><a href="{html.escape(without_secrets(url))}">{html.escape(name)}</a></li>\n'
        body += "</ul>\n"
    if not body:
        return None
    return LINKS_PAGE.format(title=html.escape(course_name), body=body)


def mask_token(text: str, token: str) -> str:
    """Replace the token in text with '***' (requests puts full URLs in error messages)."""
    return text.replace(token, "***") if token else text


def check_not_error_response(response, dest: Path) -> None:
    """Raise if Moodle sent a JSON error instead of the file (it does so with HTTP 200)."""
    content_type = response.headers.get("Content-Type", "")
    if not content_type.startswith("application/json") or dest.suffix.lower() == ".json":
        return
    try:
        body = response.json()
    except ValueError:
        body = {}
    errorcode = body.get("errorcode", "unknown") if isinstance(body, dict) else "unknown"
    if errorcode == "invalidtoken":
        raise TokenExpiredError("Your Moodle token has expired or is invalid. Please get a new one.")
    raise DownloadError(f"Moodle error ({errorcode})")


def is_up_to_date(dest: Path, item: dict) -> bool:
    """Return True if dest already matches the Moodle file (same size and mtime).

    If Moodle does not send filesize/timemodified, return False: downloading again
    is safer than skipping a file that may have changed.
    filesize == 0 means "unknown": Moodle reports 0 for a page's generated index.html
    although the real file is larger, so then only the mtime is compared.
    """
    size = item.get("filesize")
    modified = item.get("timemodified")
    if size is None or not modified:
        return False
    try:
        stat = dest.stat()
    except OSError:  # missing (or unreadable) -> download it
        return False
    size_matches = size == 0 or stat.st_size == size
    return dest.is_file() and size_matches and int(stat.st_mtime) == modified


def manifest_line(item: dict) -> str | None:
    """Return '1760000000 https://.../folie.pdf' for the manifest, or None.

    None if Moodle sent no timemodified or fileurl: then only the disk check decides.
    A token in the URL is removed first (defensive: Moodle's fileurl has none), so the
    manifest can never contain a secret.
    """
    modified = item.get("timemodified")
    url = item.get("fileurl")
    if not modified or not url:
        return None
    return f"{modified} {without_secrets(url)}"


def without_secrets(url: str) -> str:
    """Return url without 'token'/'wstoken' query parameters (all others are kept)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in SECRET_PARAMS]
    return urlunsplit(parts._replace(query=urlencode(query)))


def load_manifest(path: Path) -> set[str]:
    """Return the manifest lines (without comments); empty if there is no file yet."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set()
    return {line for line in text.splitlines() if line and not line.startswith("#")}


def add_to_manifest(path: Path, line: str) -> None:
    """Append one line right after a download, so even an interrupted run keeps it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", encoding="utf-8", newline="\n") as file:
        if new_file:
            file.write(MANIFEST_HEADER)
        file.write(line + "\n")


def remove_leftover_parts(course_dir: Path, planned_paths: set[Path]) -> int:
    """Delete '*.part' files left by interrupted runs; return how many were removed.

    A file that Moodle itself calls 'something.part' is in planned_paths and is kept.
    """
    if not course_dir.is_dir():
        return 0
    removed = 0
    for part in course_dir.rglob("*.part"):
        if part.is_file() and part not in planned_paths:
            part.unlink(missing_ok=True)
            removed += 1
    return removed


def is_temporary(error: Exception) -> bool:
    """True for problems that may be gone a few seconds later (worth one retry)."""
    return isinstance(error, (requests.Timeout, *CONNECTION_LOST))


def short_reason(error: Exception, token: str) -> str:
    """A short, token-free reason for the 'Failed (...)' line.

    Never the raw requests text: it contains the full URL with the token.
    Timeout is checked first because ConnectTimeout is also a ConnectionError.
    """
    if isinstance(error, requests.Timeout):
        return "timeout, will retry next run"
    if isinstance(error, CONNECTION_LOST):
        return "connection lost, will retry next run"
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"HTTP {error.response.status_code}"
    if isinstance(error, requests.RequestException):
        return "network error"
    return mask_token(str(error), token)  # OSError: disk problem, text has no URL


def download_file(url: str, token: str, dest: Path, mtime: int | None = None) -> int:
    """Download url to dest and return the number of bytes written.

    A timeout or dropped connection is retried once after RETRY_DELAY_SECONDS;
    other errors (HTTP 404, disk full, Moodle error) are not, a retry would not help.
    """
    try:
        try:
            return download_once(url, token, dest, mtime)
        except (requests.RequestException, OSError) as error:
            if not is_temporary(error):
                raise
        time.sleep(RETRY_DELAY_SECONDS)
        return download_once(url, token, dest, mtime)
    except (requests.RequestException, OSError) as error:
        raise DownloadError(short_reason(error, token)) from None


def download_once(url: str, token: str, dest: Path, mtime: int | None = None) -> int:
    """One download attempt; requests/OS errors go to the caller unchanged.

    Writes to 'dest.part' first and renames at the end, so a broken download never
    looks like a complete file. If mtime is given (Moodle's timemodified), it is set
    on the .part before the rename, so a finished file always carries it.
    """
    part = dest.with_name(dest.name + ".part")
    response = None
    try:
        response = requests.get(url, params={"token": token}, stream=True, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        check_not_error_response(response, dest)
        written = 0
        with part.open("wb") as file:
            for chunk in response.iter_content(CHUNK_SIZE):
                file.write(chunk)
                written += len(chunk)
        if mtime:
            os.utime(part, (mtime, mtime))  # (access time, modification time)
        part.replace(dest)  # replace, not rename: rename fails on Windows if dest exists
        return written
    except (requests.RequestException, OSError):
        part.unlink(missing_ok=True)  # never leave a half-written .part behind
        raise
    finally:
        if response is not None:
            response.close()


def write_description(path: Path, text: str) -> str:
    """Write an assignment intro (or Links.html) to path; return 'new', 'updated' or 'skipped'.

    Such text has no filesize/timemodified, so 'up to date' means: same content.
    Saved as UTF-8 with BOM: the intro itself stays as Moodle sent it, but without a
    BOM or charset tag Safari on iPad may show umlauts as garbage.
    """
    existed = path.is_file()
    if existed:
        try:
            if path.read_text(encoding="utf-8-sig") == text:
                return "skipped"
        except (OSError, UnicodeDecodeError):
            pass  # unreadable -> just write it again
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        # newline="" keeps Moodle's line endings instead of turning \n into \r\n on Windows
        part.write_text(text, encoding="utf-8-sig", newline="")
        part.replace(path)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    return "updated" if existed else "new"


def load_assignments(token: str, course_id: int) -> list[dict]:
    """Return the course's assignments, or [] with a warning if Moodle refuses.

    The function may not be allowed for the token's service; that is no reason to
    lose the rest of the course. An expired token still stops everything.
    """
    try:
        return get_assignments(token, course_id)
    except TokenExpiredError:
        raise
    except MoodleError as error:
        print(f"Could not load assignments (skipping them): {error}")
        return []


def format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def download_course(
    token: str, course: dict, target_dir: Path, save_html: bool = True,
    docs_only: bool = False, redownload: bool = False,
) -> DownloadResult:
    """Download new and changed files of one course into target_dir/<course name>/...

    course is an entry from get_enrolled_courses ('id' and 'fullname'); the caller
    already has the course list, so no extra API call is needed for the name.
    Files listed in the manifest or already up to date on disk are skipped (see the
    module docstring); redownload=True ignores the manifest, to bring deleted files back.
    save_html=False skips pages and assignment descriptions; assignment attachments
    are downloaded anyway. HTML files from earlier runs stay on disk.
    docs_only=True downloads only documents; the others are counted in result.filtered.
    """
    course_id = course["id"]
    course_dir = target_dir / sanitize_name(course["fullname"])
    sections = get_course_contents(token, course_id)
    used: set[str] = set()
    result = DownloadResult()
    planned = plan_downloads(sections, used, save_html, docs_only, result.filtered)
    assign_files, descriptions = plan_assignments(
        load_assignments(token, course_id), sections, used, docs_only, result.filtered
    )
    planned += assign_files
    if not save_html:
        descriptions = []
    # Links.html is written like a description (only when its content changed), but
    # always: a list of links is useful even without Moodle's HTML pages
    links_page = build_links_page(course["fullname"], sections)
    if links_page:
        descriptions.append((unique_path(Path(LINKS_FILE), used), links_page))
    if result.filtered:
        print(f"Not downloaded (not a document): {describe_types(result.filtered)}")
    total = len(planned) + len(descriptions)

    keep = {course_dir / path for _, path in planned} | {course_dir / path for path, _ in descriptions}
    removed = remove_leftover_parts(course_dir, keep)
    if removed:
        print(f"Removed {removed} unfinished .part file(s) from an earlier run.")

    manifest_path = target_dir / MANIFEST_PATH
    known = load_manifest(manifest_path)

    def remember(line: str | None) -> None:
        if line and line not in known:
            add_to_manifest(manifest_path, line)
            known.add(line)

    for number, (item, relative_path) in enumerate(planned, start=1):
        dest = course_dir / relative_path
        prefix = f"[{number}/{total}]"
        label = relative_path.as_posix()
        line = manifest_line(item)
        if line in known and not redownload:
            result.skipped += 1
            print(f"{prefix} Skipped (downloaded before): {label}")
            continue
        if is_up_to_date(dest, item):
            result.skipped += 1
            print(f"{prefix} Skipped (up to date): {label}")
            remember(line)
            continue
        existed = dest.exists()
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            size = download_file(item["fileurl"], token, dest, item.get("timemodified"))
        except DownloadError as error:
            result.errors += 1
            print(f"{prefix} Failed ({error}): {label}")
        except OSError as error:  # e.g. folder cannot be created
            result.errors += 1
            print(f"{prefix} Failed ({mask_token(str(error), token)}): {label}")
        else:
            result.bytes += size
            remember(line)
            if existed:
                result.updated += 1
                print(f"{prefix} Updated: {label} ({format_mb(size)})")
            else:
                result.new += 1
                print(f"{prefix} New: {label} ({format_mb(size)})")

    for number, (relative_path, text) in enumerate(descriptions, start=len(planned) + 1):
        prefix = f"[{number}/{total}]"
        label = relative_path.as_posix()
        try:
            status = write_description(course_dir / relative_path, text)
        except OSError as error:
            result.errors += 1
            print(f"{prefix} Failed ({mask_token(str(error), token)}): {label}")
            continue
        if status == "skipped":
            result.skipped += 1
            print(f"{prefix} Skipped (up to date): {label}")
        elif status == "updated":
            result.updated += 1
            print(f"{prefix} Updated: {label}")
        else:
            result.new += 1
            print(f"{prefix} New: {label}")
    return result
