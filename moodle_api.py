"""Small wrapper around the official Moodle Web Services REST API.

Security: the token is only ever sent in the POST body and never appears
in error messages or output.
"""
import base64
import binascii
import html
import re
import time

import requests

MOODLE_URL = "https://moodle.hu-berlin.de"
REST_URL = MOODLE_URL + "/webservice/rest/server.php"
TIMEOUT_SECONDS = 30
RETRY_DELAY_SECONDS = 2.5  # pause before the one retry after a timeout / lost connection


class MoodleError(Exception):
    """An expected problem (bad input, no network, Moodle error) with a friendly message."""


class TokenExpiredError(MoodleError):
    """The token is no longer valid; the user has to get a new one."""


def extract_token(pasted: str) -> str:
    """Return the web service token from a pasted 'moodledl://token=<base64>' string.

    The Base64 part decodes to 'signature:::token' or 'signature:::token:::privatetoken'
    (privatetoken is optional; HU Berlin sends only two parts). The token is always
    the second part. The regex keeps only Base64 characters, so the whole console
    line can be pasted.
    """
    match = re.search(r"token=([A-Za-z0-9+/=]+)", pasted)
    if not match:
        raise MoodleError(
            "No 'token=' found in what was pasted. Copy the moodledl://token=... line again."
        )
    try:
        decoded = base64.b64decode(match.group(1), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise MoodleError("The pasted token is damaged. Copy the whole line again.") from None

    parts = decoded.split(":::")
    if len(parts) not in (2, 3) or not parts[1]:
        raise MoodleError("The pasted text has an unexpected format. Copy the whole line again.")
    return parts[1]


def post_once(data: dict) -> requests.Response:
    """One POST to the REST endpoint; requests exceptions go to the caller."""
    response = requests.post(REST_URL, data=data, timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    return response


def call_api(token: str, function: str, **params) -> dict | list:
    """Call a Moodle web service function and return the decoded JSON.

    Uses POST with the token in the request body, so it never ends up in a URL
    (URLs can appear in logs and in exception messages).
    """
    data = {
        "wstoken": token,
        "wsfunction": function,
        "moodlewsrestformat": "json",
        **params,
    }
    # Messages name the function (not secret) but never show the exception text:
    # short output, and no chance of leaking the token.
    try:
        try:
            response = post_once(data)
        except (requests.Timeout, requests.ConnectionError):
            # Temporary problems (Wi-Fi hiccup, slow server): one retry after a pause.
            # HTTP errors are not retried: a second try would get the same answer.
            time.sleep(RETRY_DELAY_SECONDS)
            response = post_once(data)
    # Timeout first: ConnectTimeout is also a ConnectionError
    except requests.Timeout:
        raise MoodleError(
            f"Moodle did not answer in time ({function}). The server may be slow; try again later."
        ) from None
    except requests.ConnectionError:
        raise MoodleError(
            f"Could not reach Moodle ({function}). Check your internet connection."
        ) from None
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else "?"
        raise MoodleError(f"Moodle answered with HTTP {status} ({function}).") from None
    except requests.RequestException:
        raise MoodleError(f"Network error while calling Moodle ({function}).") from None

    try:
        result = response.json()
    except ValueError:
        raise MoodleError("Moodle sent an unexpected (non-JSON) answer.") from None

    # Moodle reports errors with HTTP 200 and an "exception" key in the body.
    if isinstance(result, dict) and "exception" in result:
        errorcode = result.get("errorcode", "unknown")
        if errorcode == "invalidtoken":
            raise TokenExpiredError(
                "Your Moodle token has expired or is invalid. Please get a new one."
            )
        raise MoodleError(f"Moodle error ({errorcode}): {result.get('message', '')}")
    return result


def get_site_info(token: str) -> dict:
    """Return info about the logged-in user (includes 'userid' and 'fullname')."""
    return call_api(token, "core_webservice_get_site_info")


def get_enrolled_courses(token: str, classification: str = "all") -> list[dict]:
    """Return the user's courses for one dashboard filter, with clean shortname/fullname.

    classification: the Moodle Dashboard filter: 'all' (past, current and future, but
    not hidden), 'allincludinghidden' (also the courses hidden on the Dashboard),
    'inprogress', 'past', 'future'.
    limit=0 means "no limit", so one call returns all courses.

    Moodle returns names with HTML entities ('&amp;' instead of '&') and sometimes
    stray spaces; html.unescape only decodes entities, it does not parse HTML.
    """
    result = call_api(
        token,
        "core_course_get_enrolled_courses_by_timeline_classification",
        classification=classification,
        limit=0,
    )
    courses = result.get("courses", [])
    for course in courses:
        for key in ("shortname", "fullname"):
            course[key] = html.unescape(course.get(key, "")).strip()
    return courses


def get_course_contents(token: str, course_id: int) -> list[dict]:
    """Return the sections of a course; each section has a 'modules' list.

    Each module may have a 'contents' list (files, URLs). Nothing is downloaded here.
    """
    sections = call_api(token, "core_course_get_contents", courseid=course_id)
    # Same reason as get_enrolled_courses: names come with HTML entities ('&amp;')
    for section in sections:
        section["name"] = html.unescape(section.get("name", "")).strip()
        for module in section.get("modules", []):
            module["name"] = html.unescape(module.get("name", "")).strip()
    return sections


def get_assignments(token: str, course_id: int) -> list[dict]:
    """Return the assignments of one course (with 'cmid', 'intro', 'introattachments').

    Moodle expects arrays as 'courseids[0]=...'; a Python list would be sent by
    requests as 'courseids=...', which Moodle rejects.
    """
    result = call_api(token, "mod_assign_get_assignments", **{"courseids[0]": course_id})
    for course in result.get("courses", []):
        if course.get("id") == course_id:
            assignments = course.get("assignments", [])
            for assignment in assignments:
                assignment["name"] = html.unescape(assignment.get("name", "")).strip()
            return assignments
    return []
