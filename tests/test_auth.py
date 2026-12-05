"""Unit tests for auth. The real keyring and the network are never touched:
keyring functions, get_site_info and getpass are all mocked."""
import base64
from unittest.mock import patch

import pytest
from keyring.errors import KeyringError, PasswordDeleteError

import auth
from moodle_api import MoodleError, TokenExpiredError

FAKE_TOKEN = "FAKE_TOKEN_123"
NEW_FAKE_TOKEN = "FAKE_TOKEN_456"


def pasted_line(token: str) -> str:
    """What the user pastes: moodledl://token=<base64 of 'signature:::token'>."""
    return "moodledl://token=" + base64.b64encode(f"FAKE_SIG:::{token}".encode()).decode()


@pytest.fixture
def fake_keyring():
    """Replace the three keyring calls used by auth with mocks."""
    with patch("auth.keyring.get_password") as get, \
         patch("auth.keyring.set_password") as set_, \
         patch("auth.keyring.delete_password") as delete:
        yield get, set_, delete


# --- get_token -------------------------------------------------------------

@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_saved_valid_token_is_reused(mock_info, mock_getpass, fake_keyring, capsys):
    get, set_, delete = fake_keyring
    get.return_value = FAKE_TOKEN

    assert auth.get_token() == (FAKE_TOKEN, mock_info.return_value)

    get.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME)
    mock_info.assert_called_once_with(FAKE_TOKEN)
    mock_getpass.assert_not_called()
    set_.assert_not_called()
    delete.assert_not_called()
    assert FAKE_TOKEN not in capsys.readouterr().out


@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_no_saved_token_asks_checks_and_saves(mock_info, mock_getpass, fake_keyring, capsys):
    get, set_, _ = fake_keyring
    get.return_value = None
    mock_getpass.return_value = pasted_line(FAKE_TOKEN)

    assert auth.get_token() == (FAKE_TOKEN, mock_info.return_value)

    mock_info.assert_called_once_with(FAKE_TOKEN)
    set_.assert_called_once_with("moodle-ipad-downloader", "https://moodle.hu-berlin.de", FAKE_TOKEN)
    assert FAKE_TOKEN not in capsys.readouterr().out


@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_expired_saved_token_is_deleted_and_replaced(mock_info, mock_getpass, fake_keyring, capsys):
    get, set_, delete = fake_keyring
    get.return_value = FAKE_TOKEN
    # First call checks the old token (expired), second checks the new one (ok).
    mock_info.side_effect = [TokenExpiredError("expired"), {"userid": 42}]
    mock_getpass.return_value = pasted_line(NEW_FAKE_TOKEN)

    assert auth.get_token() == (NEW_FAKE_TOKEN, {"userid": 42})

    delete.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME)
    set_.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME, NEW_FAKE_TOKEN)
    out = capsys.readouterr().out
    assert "expired" in out
    assert FAKE_TOKEN not in out and NEW_FAKE_TOKEN not in out


@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_network_error_keeps_saved_token(mock_info, mock_getpass, fake_keyring):
    get, _, delete = fake_keyring
    get.return_value = FAKE_TOKEN
    mock_info.side_effect = MoodleError("Could not reach Moodle. Check your internet connection.")

    with pytest.raises(MoodleError, match="internet"):
        auth.get_token()

    delete.assert_not_called()
    mock_getpass.assert_not_called()


@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_bad_input_then_good_input_asks_again(mock_info, mock_getpass, fake_keyring, capsys):
    get, set_, _ = fake_keyring
    get.return_value = None
    mock_getpass.side_effect = ["hello world", pasted_line(FAKE_TOKEN)]

    assert auth.get_token() == (FAKE_TOKEN, mock_info.return_value)

    assert mock_getpass.call_count == 2
    set_.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME, FAKE_TOKEN)
    assert "No 'token='" in capsys.readouterr().out


@patch("auth.getpass.getpass")
@patch("auth.get_site_info")
def test_rejected_new_token_asks_again(mock_info, mock_getpass, fake_keyring):
    get, set_, _ = fake_keyring
    get.return_value = None
    mock_info.side_effect = [TokenExpiredError("expired"), {"userid": 42}]
    mock_getpass.side_effect = [pasted_line(FAKE_TOKEN), pasted_line(NEW_FAKE_TOKEN)]

    assert auth.get_token() == (NEW_FAKE_TOKEN, {"userid": 42})
    set_.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME, NEW_FAKE_TOKEN)


def test_keyring_failure_becomes_friendly_error(fake_keyring):
    get, _, _ = fake_keyring
    get.side_effect = KeyringError("backend broken")

    with pytest.raises(MoodleError, match="Credential Manager"):
        auth.get_token()


# --- forget_token ----------------------------------------------------------

def test_forget_token_deletes_entry(fake_keyring):
    _, _, delete = fake_keyring
    assert auth.forget_token() is True
    delete.assert_called_once_with(auth.SERVICE_NAME, auth.USERNAME)


def test_forget_token_when_nothing_saved(fake_keyring):
    _, _, delete = fake_keyring
    delete.side_effect = PasswordDeleteError("not found")
    assert auth.forget_token() is False


@patch("auth.sys.argv", ["auth.py", "--forget"])
def test_main_forget_prints_result(fake_keyring, capsys):
    auth.main()
    assert "Saved token deleted." in capsys.readouterr().out
