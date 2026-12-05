"""Download all files of one Moodle course into downloads/.

Usage (in a terminal opened in this folder):
    py download_course.py <course_id>

The course id comes from `py list_courses.py`. Files end up in
downloads/<course>/<NN section>/... (downloads/ is in .gitignore).
"""
import sys
from pathlib import Path

from auth import get_token
from downloader import download_course, format_mb
from moodle_api import MoodleError

USAGE = "Usage: py download_course.py <course_id>   (find the id with: py list_courses.py)"
# Next to this script, so it is always the git-ignored folder, wherever you run it from
DOWNLOADS_DIR = Path(__file__).parent / "downloads"


def parse_course_id(argv: list[str]) -> int:
    """Return the course id from the command line arguments (argv without the script name)."""
    if len(argv) != 1:
        raise MoodleError(USAGE)
    try:
        return int(argv[0])
    except ValueError:
        raise MoodleError(f"'{argv[0]}' is not a course id (must be a number).\n{USAGE}") from None


def main() -> None:
    course_id = parse_course_id(sys.argv[1:])
    token = get_token()
    result = download_course(token, course_id, DOWNLOADS_DIR)
    print(
        f"\nDone: {result.new} new, {result.updated} updated, {result.skipped} skipped, "
        f"{result.errors} errors ({format_mb(result.bytes)} downloaded)"
    )
    print(f"Saved in: {DOWNLOADS_DIR}")


if __name__ == "__main__":
    try:
        main()
    except MoodleError as error:
        print(f"Error: {error}")
    except KeyboardInterrupt:
        print("\nCancelled.")
