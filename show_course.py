"""Show the structure of one Moodle course: sections, modules and their files.

Usage (in a terminal opened in this folder):
    py show_course.py <course_id>

The course id is shown by `py main.py --choose`. A debugging tool: read-only,
nothing is downloaded.
"""
import sys

from auth import get_token
from moodle_api import MoodleError, get_course_contents

USAGE = "Usage: py show_course.py <course_id>   (find the id with: py main.py --choose)"


def parse_course_id(argv: list[str]) -> int:
    """Return the course id from the command line arguments (argv without the script name)."""
    if len(argv) != 1:
        raise MoodleError(USAGE)
    try:
        return int(argv[0])
    except ValueError:
        raise MoodleError(f"'{argv[0]}' is not a course id (must be a number).\n{USAGE}") from None


def format_size(num_bytes: int) -> str:
    """Return a size in kilobytes with one decimal, e.g. '12.3 KB'."""
    return f"{num_bytes / 1024:.1f} KB"


def has_files(module: dict) -> bool:
    """True if the module lists at least one real file (not only URLs)."""
    return any(item.get("type") == "file" for item in module.get("contents", []))


def print_tree(sections: list[dict]) -> None:
    """Print section → module (modname, name) → contents entries."""
    for section in sections:
        print(f"\n[Section] {section['name'] or '(no name)'}")
        modules = section.get("modules", [])
        if not modules:
            print("  (empty)")
        for module in modules:
            print(f"  {module.get('modname', '?'):<10} {module['name']}")
            contents = module.get("contents", [])
            if not contents:
                print("      (no contents)")
            for item in contents:
                if item.get("type") == "file":
                    print(f"      - {item['filename']} ({format_size(item.get('filesize', 0))})")
                else:
                    # e.g. 'url' modules: show the type so we learn what else exists
                    print(f"      - [{item.get('type', '?')}] {item.get('filename', '')}")


def summarize_modules(sections: list[dict]) -> dict[str, tuple[int, int]]:
    """Return modname → (number of modules, how many of them have files)."""
    summary: dict[str, tuple[int, int]] = {}
    for section in sections:
        for module in section.get("modules", []):
            modname = module.get("modname", "?")
            count, with_files = summary.get(modname, (0, 0))
            summary[modname] = (count + 1, with_files + has_files(module))
    return summary


def print_summary(summary: dict[str, tuple[int, int]]) -> None:
    """Print the module types found, sorted by name."""
    print("\nModule types in this course:")
    print(f"  {'modname':<12} {'count':>5}  {'with files':>10}")
    for modname in sorted(summary):
        count, with_files = summary[modname]
        print(f"  {modname:<12} {count:>5}  {with_files:>10}")


def main() -> None:
    course_id = parse_course_id(sys.argv[1:])
    token, _info = get_token()
    sections = get_course_contents(token, course_id)
    print_tree(sections)
    print_summary(summarize_modules(sections))


if __name__ == "__main__":
    try:
        main()
    except MoodleError as error:
        print(f"Error: {error}")
    except KeyboardInterrupt:
        print("\nCancelled.")
