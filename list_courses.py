"""List all Moodle courses you are enrolled in.

Usage (in a terminal opened in this folder):
    py list_courses.py

On the first run the token is entered hidden and saved in the Windows Credential
Manager; later runs reuse it. It is never printed. To delete it: py auth.py --forget
"""
from auth import get_token
from moodle_api import MoodleError, get_courses, get_site_info


def print_table(courses: list[dict]) -> None:
    """Print courses as an aligned table: id, shortname, fullname."""
    headers = ("id", "shortname", "fullname")
    rows = [(str(c["id"]), c["shortname"], c["fullname"]) for c in courses]
    # Column width = longest value in that column (header included)
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]

    def line(values):
        return "  ".join(value.ljust(width) for value, width in zip(values, widths)).rstrip()

    print(line(headers))
    print(line("-" * width for width in widths))
    for row in rows:
        print(line(row))


def main() -> None:
    token = get_token()
    info = get_site_info(token)
    courses = get_courses(token, info["userid"])
    courses.sort(key=lambda c: c["fullname"].casefold())

    print(f"\nLogged in as {info['fullname']}: {len(courses)} courses\n")
    print_table(courses)


if __name__ == "__main__":
    try:
        main()
    except MoodleError as error:
        print(f"Error: {error}")
    except KeyboardInterrupt:
        print("\nCancelled.")
