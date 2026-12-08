"""Sync your Moodle courses into a folder: Course/Section/Folder/file.

Usage (in a terminal opened in this folder):
    py main.py               sync the chosen courses (first run: choose them)
    py main.py --choose      choose courses and settings again
    py main.py --all         like --choose, but also list courses hidden on the Dashboard
    py main.py --html        this run: also save Moodle pages and assignment descriptions
    py main.py --no-html     this run: do not save them
    py main.py --docs-only   this run: only documents (PDF, slides, Word, Excel...)
    py main.py --all-files   this run: every file type (Stata/R data, archives...)
    py main.py --redownload  this run: also bring back files you deleted after downloading
    py main.py --out PATH    save into PATH instead of downloads/

The choice is saved in config.json (git-ignored). The token is kept in the Windows
Credential Manager, never in config.json. To delete it: py auth.py --forget
"""
import argparse
from pathlib import Path
from typing import Callable

from auth import get_token
from config import CONFIG_PATH, load_config, save_config
from downloader import DownloadResult, describe_types, download_course, format_mb
from moodle_api import MoodleError, TokenExpiredError, get_enrolled_courses

# Next to this script, so it is always the git-ignored folder, wherever you run it from
DEFAULT_OUT = Path(__file__).parent / "downloads"
# Same as the Moodle Dashboard filter "All" (past, current, future; not hidden ones)
VISIBLE = "all"
# Also the courses the user hid on the Dashboard
EVERYTHING = "allincludinghidden"
NAME_WIDTH = 45  # course name column in the summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download your Moodle courses.")
    parser.add_argument("--choose", action="store_true", help="choose courses and settings again")
    parser.add_argument("--all", action="store_true",
                        help="choose again, also listing courses hidden on the Dashboard")
    html = parser.add_mutually_exclusive_group()
    # dest=html with default None: None means "use config.json"
    html.add_argument("--html", dest="html", action="store_const", const=True,
                      help="this run: save Moodle pages and assignment descriptions")
    html.add_argument("--no-html", dest="html", action="store_const", const=False,
                      help="this run: do not save them")
    docs = parser.add_mutually_exclusive_group()
    docs.add_argument("--docs-only", dest="docs_only", action="store_const", const=True,
                      help="this run: download only documents (PDF, slides, Word, Excel...)")
    docs.add_argument("--all-files", dest="docs_only", action="store_const", const=False,
                      help="this run: download every file type")
    parser.add_argument("--redownload", action="store_true",
                        help="this run: ignore the list of downloaded files, bring back deleted ones")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="target folder")
    return parser.parse_args(argv)


def parse_selection(text: str, count: int) -> list[int]:
    """Turn '1, 3,5' or 'all' into 0-based indices. Raise ValueError with a message."""
    text = text.strip().lower()
    if text == "all":
        return list(range(count))
    indices: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(f"'{part}' is not a number.")
        number = int(part)
        if not 1 <= number <= count:
            raise ValueError(f"{number} is not in the list (1-{count}).")
        if number - 1 not in indices:
            indices.append(number - 1)
    if not indices:
        raise ValueError("Please enter at least one number.")
    return indices


def ask_courses(courses: list[dict], input_func: Callable[[str], str] = input) -> list[dict]:
    """Show a numbered course list and return the courses the user picks."""
    print()
    for number, course in enumerate(courses, start=1):
        # The id is shown for show_course.py (debugging)
        print(f"{number:3}. {course['fullname']}  (id {course['id']})")
    while True:
        answer = input_func("\nWhich courses? Numbers separated by commas, or 'all': ")
        try:
            return [courses[i] for i in parse_selection(answer, len(courses))]
        except ValueError as error:
            print(error)


def ask_save_html(input_func: Callable[[str], str] = input) -> bool:
    """Ask once; anything but y/yes means no (the default)."""
    answer = input_func("Save Moodle HTML pages and assignment descriptions? [y/N] ")
    return answer.strip().lower() in ("y", "yes")


def ask_docs_only(input_func: Callable[[str], str] = input) -> bool:
    """Ask once; default No on the PC (everything), the iPad shortcut defaults to Yes."""
    answer = input_func("Download only documents (PDF, slides, Word, Excel...), "
                        "skipping Stata/R data, archives and videos? [y/N] ")
    return answer.strip().lower() in ("y", "yes")


def choose(token: str, show_all: bool, input_func: Callable[[str], str] = input) -> dict:
    """Ask which courses to sync, whether to save HTML and file types; return the new config."""
    courses = get_enrolled_courses(token, EVERYTHING if show_all else VISIBLE)
    if not courses:
        hint = "" if show_all else " Courses hidden on the Dashboard are listed with: py main.py --all"
        raise MoodleError("No courses found." + hint)
    courses.sort(key=lambda c: c["fullname"].casefold())
    chosen = ask_courses(courses, input_func)
    save_html = ask_save_html(input_func)
    docs_only = ask_docs_only(input_func)
    return {
        "courses": [{"id": c["id"], "name": c["fullname"]} for c in chosen],
        "save_html": save_html,
        "docs_only": docs_only,
    }


def resolve_save_html(html_flag: bool | None, config: dict) -> bool:
    """--html / --no-html win for this run; otherwise the saved setting."""
    return config["save_html"] if html_flag is None else html_flag


def resolve_docs_only(docs_flag: bool | None, config: dict) -> bool:
    """--docs-only / --all-files win for this run; otherwise the saved setting.

    Configs from before stage 2 have no 'docs_only': they keep downloading everything.
    """
    return config.get("docs_only", False) if docs_flag is None else docs_flag


def sync(token: str, config: dict, out_dir: Path, save_html: bool,
         docs_only: bool = False, redownload: bool = False) -> list[tuple[str, DownloadResult]]:
    """Download every chosen course; return (course name, result) per course.

    Courses are looked up by id among ALL courses, hidden ones included: a course
    chosen once must still sync after it is hidden on the Dashboard.
    A problem with one course does not stop the others; an expired token does.
    """
    by_id = {course["id"]: course for course in get_enrolled_courses(token, EVERYTHING)}
    results: list[tuple[str, DownloadResult]] = []
    for saved in config["courses"]:
        name = saved.get("name") or f"Course {saved['id']}"
        course = by_id.get(saved["id"])
        if course is None:
            print(f"\nSkipping '{name}' (id {saved['id']}): you are no longer enrolled. "
                  "Update your choice with: py main.py --choose")
            results.append((name, DownloadResult(errors=1)))
            continue
        name = course["fullname"]
        print(f"\n=== {name} ===")
        try:
            result = download_course(token, course, out_dir, save_html, docs_only, redownload)
        except TokenExpiredError:
            raise
        except MoodleError as error:
            print(f"Could not sync this course: {error}")
            result = DownloadResult(errors=1)
        results.append((name, result))
    return results


def shorten(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def print_summary(results: list[tuple[str, DownloadResult]]) -> DownloadResult:
    """Print a table per course plus a total line; return the total."""
    total = DownloadResult()
    header = f"{'Course':<{NAME_WIDTH}} {'new':>5} {'updated':>8} {'skipped':>8} {'errors':>7}"
    print("\n" + header)
    print("-" * len(header))

    def row(name: str, r: DownloadResult) -> str:
        return (f"{shorten(name, NAME_WIDTH):<{NAME_WIDTH}} "
                f"{r.new:>5} {r.updated:>8} {r.skipped:>8} {r.errors:>7}")

    for name, result in results:
        print(row(name, result))
        total.new += result.new
        total.updated += result.updated
        total.skipped += result.skipped
        total.errors += result.errors
        total.bytes += result.bytes
        total.filtered.update(result.filtered)
    print("-" * len(header))
    print(row("Total", total))
    print(f"\n{format_mb(total.bytes)} downloaded.")
    if total.filtered:
        print(f"Not downloaded (not a document): {describe_types(total.filtered)}. "
              "Get them with: py main.py --all-files")
    return total


def main(argv: list[str] | None = None, config_path: Path = CONFIG_PATH,
         input_func: Callable[[str], str] = input) -> None:
    args = parse_args(argv)
    token, info = get_token()
    print(f"Logged in as {info.get('fullname', '?')}.")

    config = load_config(config_path)
    if config is None or args.choose or args.all:
        config = choose(token, args.all, input_func)
        save_config(config, config_path)
        print(f"Saved your choice in {config_path.name}. "
              "Next time just run: py main.py (change it with --choose)")

    save_html = resolve_save_html(args.html, config)
    docs_only = resolve_docs_only(args.docs_only, config)
    results = sync(token, config, args.out, save_html, docs_only, args.redownload)
    print_summary(results)
    print(f"Saved in: {args.out.resolve()}")


if __name__ == "__main__":
    try:
        main()
    except MoodleError as error:
        print(f"Error: {error}")
    except KeyboardInterrupt:
        print("\nCancelled.")
