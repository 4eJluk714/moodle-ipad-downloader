"""Unit tests for moodle_api. No network: requests.post is mocked."""
import base64
from unittest.mock import MagicMock, patch

import pytest
import requests

import moodle_api
from moodle_api import (
    MoodleError,
    TokenExpiredError,
    call_api,
    extract_token,
    get_assignments,
    get_course_contents,
    get_enrolled_courses,
)

FAKE_TOKEN = "FAKE_TOKEN_123"
FAKE_B64 = base64.b64encode(f"FAKE_SIG:::{FAKE_TOKEN}:::FAKE_PRIVATE".encode()).decode()


@pytest.fixture(autouse=True)
def no_retry_pause():
    """Tests must not really wait RETRY_DELAY_SECONDS; the mock records the pauses."""
    with patch("moodle_api.time.sleep") as sleep:
        yield sleep


def fake_response(json_body):
    """A stand-in for requests.Response that returns the given JSON."""
    response = MagicMock()
    response.json.return_value = json_body
    return response


# --- extract_token ---------------------------------------------------------

def test_extract_token_from_url():
    assert extract_token(f"moodledl://token={FAKE_B64}") == FAKE_TOKEN


def test_extract_token_two_parts_without_privatetoken():
    # HU Berlin's format: 'signature:::token' with no privatetoken
    two_parts = base64.b64encode(f"FAKE_SIG:::{FAKE_TOKEN}".encode()).decode()
    assert extract_token(f"moodledl://token={two_parts}") == FAKE_TOKEN


def test_extract_token_from_whole_console_line():
    pasted = f"Failed to launch 'moodledl://token={FAKE_B64}' because the scheme..."
    assert extract_token(pasted) == FAKE_TOKEN


def test_extract_token_without_token_part():
    with pytest.raises(MoodleError):
        extract_token("hello world")


def test_extract_token_with_wrong_format():
    no_separators = base64.b64encode(b"just-some-text").decode()
    with pytest.raises(MoodleError):
        extract_token(f"moodledl://token={no_separators}")


# --- call_api --------------------------------------------------------------

@patch("moodle_api.requests.post")
def test_call_api_sends_token_in_body_not_url(mock_post):
    mock_post.return_value = fake_response({"userid": 42})

    assert call_api(FAKE_TOKEN, "core_webservice_get_site_info") == {"userid": 42}

    args, kwargs = mock_post.call_args
    assert args[0] == moodle_api.REST_URL
    assert kwargs["data"]["wstoken"] == FAKE_TOKEN
    assert kwargs["data"]["wsfunction"] == "core_webservice_get_site_info"
    assert "params" not in kwargs


@patch("moodle_api.requests.post")
def test_call_api_passes_extra_params(mock_post):
    mock_post.return_value = fake_response([])
    call_api(FAKE_TOKEN, "core_enrol_get_users_courses", userid=42)
    assert mock_post.call_args.kwargs["data"]["userid"] == 42


@patch("moodle_api.requests.post")
def test_call_api_invalid_token(mock_post):
    mock_post.return_value = fake_response({
        "exception": "moodle_exception",
        "errorcode": "invalidtoken",
        "message": "Invalid token - token not found",
    })
    with pytest.raises(TokenExpiredError, match="expired"):
        call_api(FAKE_TOKEN, "core_webservice_get_site_info")


@patch("moodle_api.requests.post")
def test_call_api_other_moodle_error(mock_post):
    mock_post.return_value = fake_response({
        "exception": "invalid_parameter_exception",
        "errorcode": "invalidparameter",
        "message": "Invalid parameter value detected",
    })
    with pytest.raises(MoodleError, match="Invalid parameter value detected") as info:
        call_api(FAKE_TOKEN, "core_enrol_get_users_courses", userid=1)
    assert not isinstance(info.value, TokenExpiredError)
    assert FAKE_TOKEN not in str(info.value)


@patch("moodle_api.requests.post")
def test_call_api_no_network_retries_once_then_names_function(mock_post, no_retry_pause):
    mock_post.side_effect = requests.ConnectionError(f"connection failed token={FAKE_TOKEN}")
    with pytest.raises(MoodleError) as info:
        call_api(FAKE_TOKEN, "core_course_get_contents", courseid=5)
    message = str(info.value)
    assert message == ("Could not reach Moodle (core_course_get_contents). "
                       "Check your internet connection.")
    assert FAKE_TOKEN not in message
    assert mock_post.call_count == 2
    no_retry_pause.assert_called_once_with(2.5)


@patch("moodle_api.requests.post")
def test_call_api_timeout_then_success(mock_post, no_retry_pause):
    mock_post.side_effect = [requests.ReadTimeout("slow"), fake_response({"userid": 42})]
    assert call_api(FAKE_TOKEN, "core_webservice_get_site_info") == {"userid": 42}
    assert mock_post.call_count == 2
    assert no_retry_pause.call_count == 1


@patch("moodle_api.requests.post")
def test_call_api_two_timeouts_say_timeout_not_no_internet(mock_post):
    # ConnectTimeout is also a ConnectionError: it must still be reported as a timeout
    mock_post.side_effect = requests.ConnectTimeout("slow")
    with pytest.raises(MoodleError, match=r"did not answer in time \(core_webservice_get_site_info\)"):
        call_api(FAKE_TOKEN, "core_webservice_get_site_info")
    assert mock_post.call_count == 2


@patch("moodle_api.requests.post")
def test_call_api_http_error_is_not_retried(mock_post, no_retry_pause):
    response = MagicMock(status_code=503)
    response.raise_for_status.side_effect = requests.HTTPError("503", response=response)
    mock_post.return_value = response
    with pytest.raises(MoodleError, match=r"HTTP 503 \(core_course_get_contents\)"):
        call_api(FAKE_TOKEN, "core_course_get_contents", courseid=5)
    assert mock_post.call_count == 1
    no_retry_pause.assert_not_called()


# --- get_enrolled_courses --------------------------------------------------

@patch("moodle_api.requests.post")
def test_get_enrolled_courses_decodes_entities_and_strips_spaces(mock_post):
    mock_post.return_value = fake_response({"nextoffset": 2, "courses": [
        {"id": 1, "shortname": "  MIKRO&amp;MAKRO ", "fullname": " Mikro- &amp; Makroökonomik  "},
        {"id": 2, "shortname": "STAT", "fullname": "Statistik &quot;II&quot; &lt;WiSe&gt;"},
    ]})

    courses = get_enrolled_courses(FAKE_TOKEN)

    assert courses[0]["shortname"] == "MIKRO&MAKRO"
    assert courses[0]["fullname"] == "Mikro- & Makroökonomik"
    assert courses[1]["fullname"] == 'Statistik "II" <WiSe>'
    assert courses[1]["id"] == 2  # other fields untouched


@patch("moodle_api.requests.post")
def test_get_enrolled_courses_sends_classification_without_limit(mock_post):
    mock_post.return_value = fake_response({"courses": []})
    assert get_enrolled_courses(FAKE_TOKEN, "allincludinghidden") == []
    data = mock_post.call_args.kwargs["data"]
    assert data["wsfunction"] == "core_course_get_enrolled_courses_by_timeline_classification"
    assert data["classification"] == "allincludinghidden"
    assert data["limit"] == 0


# --- get_course_contents ---------------------------------------------------

@patch("moodle_api.requests.post")
def test_get_course_contents_sends_courseid(mock_post):
    mock_post.return_value = fake_response([])
    get_course_contents(FAKE_TOKEN, 1234)
    data = mock_post.call_args.kwargs["data"]
    assert data["wsfunction"] == "core_course_get_contents"
    assert data["courseid"] == 1234


@patch("moodle_api.requests.post")
def test_get_course_contents_unescapes_names(mock_post):
    mock_post.return_value = fake_response([
        {"id": 1, "name": " Woche 1 &amp; 2 ", "modules": [
            {"id": 10, "modname": "resource", "name": "Folien &quot;VL1&quot;", "contents": []},
        ]},
        {"id": 2, "name": "Leer"},  # section without 'modules' must not crash
    ])

    sections = get_course_contents(FAKE_TOKEN, 1234)

    assert sections[0]["name"] == "Woche 1 & 2"
    assert sections[0]["modules"][0]["name"] == 'Folien "VL1"'
    assert sections[1]["name"] == "Leer"


# --- get_assignments (step 1.6) -------------------------------------------

@patch("moodle_api.requests.post")
def test_get_assignments_sends_array_param_and_unescapes(mock_post):
    mock_post.return_value = fake_response({"courses": [
        {"id": 5, "assignments": [{"cmid": 1, "name": "x"}]},
        {"id": 99, "assignments": [{"cmid": 8, "name": " Blatt 1 &amp; 2 "}]},
    ], "warnings": []})

    assignments = get_assignments(FAKE_TOKEN, 99)

    assert assignments == [{"cmid": 8, "name": "Blatt 1 & 2"}]
    args, kwargs = mock_post.call_args
    assert kwargs["data"]["courseids[0]"] == 99
    assert kwargs["data"]["wsfunction"] == "mod_assign_get_assignments"
    assert FAKE_TOKEN not in args[0]
    assert "params" not in kwargs


@patch("moodle_api.requests.post")
def test_get_assignments_course_missing(mock_post):
    mock_post.return_value = fake_response({"courses": [], "warnings": []})
    assert get_assignments(FAKE_TOKEN, 99) == []
