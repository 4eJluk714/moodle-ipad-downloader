"""Download the files of one Moodle course into Course/Section/Folder/file.

Only 'resource' and 'folder' modules hold real files (seen with show_course.py);
everything else (url, label, forum, quiz, ...) is skipped.

Re-runs only download new and changed files: a file is skipped when the local copy
has the same size as Moodle's 'filesize' and its mtime equals Moodle's 'timemodified'
(set with os.utime after each download). No database or manifest needed.

Security: file downloads (webservice/pluginfile.php) need the token as a URL
parameter, so any error text from requests is masked before it is shown.
"""
import os
import re
from dataclasses import dataclass
from pathlib import Path

import requests

from moodle_api import (
    TIMEOUT_SECONDS,
    MoodleError,
    TokenExpiredError,
    get_course_contents,
    get_courses,
    get_site_info,
)

MODULES_WITH_FILES = {"resource", "folder"}
MAX_NAME_LENGTH = 80  # per name; keeps the whole path well under Windows' 260 limit
CHUNK_SIZE = 64 * 1024
# Forbidden on Windows/iPad, plus control characters (0-31)
INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class DownloadError(MoodleError):
    """One file could not be downloaded; the message is already token-free."""


@dataclass
class DownloadResult:
    new: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    bytes: int = 0  # downloaded in this run (skipped files do not count)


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


def plan_downloads(sections: list[dict]) -> list[tuple[dict, Path]]:
    """Return (file item, path relative to the course folder) for every file to download.

    Pure function: no network, no disk. Modules without contents (not published yet)
    are skipped silently.
    """
    planned: list[tuple[dict, Path]] = []
    used: set[str] = set()
    for section in sections:
        section_dir = Path(section_folder_name(section))
        for module in section.get("modules", []):
            modname = module.get("modname")
            if modname not in MODULES_WITH_FILES:
                continue
            for item in module.get("contents", []):
                if item.get("type") != "file":
                    continue
                folder = section_dir
                if modname == "folder":
                    folder = folder / sanitize_name(module.get("name", ""))
                    # filepath is like '/' or '/Sub/Deeper/' inside the folder
                    for part in item.get("filepath", "/").split("/"):
                        if part:
                            folder = folder / sanitize_name(part)
                path = folder / sanitize_name(item.get("filename", ""))
                planned.append((item, unique_path(path, used)))
    return planned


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
    """
    size = item.get("filesize")
    modified = item.get("timemodified")
    if size is None or not modified:
        return False
    try:
        stat = dest.stat()
    except OSError:  # missing (or unreadable) -> download it
        return False
    return dest.is_file() and stat.st_size == size and int(stat.st_mtime) == modified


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


def download_file(url: str, token: str, dest: Path, mtime: int | None = None) -> int:
    """Download url to dest and return the number of bytes written.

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
    except (requests.RequestException, OSError) as error:
        part.unlink(missing_ok=True)
        raise DownloadError(mask_token(str(error), token)) from None
    finally:
        if response is not None:
            response.close()


def find_course_name(token: str, course_id: int) -> str:
    """Return the course fullname (core_course_get_contents does not include it)."""
    info = get_site_info(token)
    for course in get_courses(token, info["userid"]):
        if course["id"] == course_id:
            return course["fullname"]
    raise MoodleError(
        f"Course {course_id} is not in your course list. Check the id with: py list_courses.py"
    )


def format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def download_course(token: str, course_id: int, target_dir: Path) -> DownloadResult:
    """Download new and changed files of one course into target_dir/<course name>/...

    Files that are already up to date (see is_up_to_date) are skipped.
    """
    course_dir = target_dir / sanitize_name(find_course_name(token, course_id))
    planned = plan_downloads(get_course_contents(token, course_id))
    result = DownloadResult()

    removed = remove_leftover_parts(course_dir, {course_dir / path for _, path in planned})
    if removed:
        print(f"Removed {removed} unfinished .part file(s) from an earlier run.")

    for number, (item, relative_path) in enumerate(planned, start=1):
        dest = course_dir / relative_path
        prefix = f"[{number}/{len(planned)}]"
        label = relative_path.as_posix()
        if is_up_to_date(dest, item):
            result.skipped += 1
            print(f"{prefix} Skipped (up to date): {label}")
            continue
        existed = dest.exists()
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            size = download_file(item["fileurl"], token, dest, item.get("timemodified"))
        except DownloadError as error:
            result.errors += 1
            print(f"{prefix} Failed: {label}: {error}")
        except OSError as error:  # e.g. folder cannot be created
            result.errors += 1
            print(f"{prefix} Failed: {label}: {mask_token(str(error), token)}")
        else:
            result.bytes += size
            if existed:
                result.updated += 1
                print(f"{prefix} Updated: {label} ({format_mb(size)})")
            else:
                result.new += 1
                print(f"{prefix} New: {label} ({format_mb(size)})")
    return result
