"""Keep the Moodle token between runs in the OS keyring (Windows Credential Manager).

Usage (in a terminal opened in this folder):
    py auth.py --forget    delete the saved token

Other scripts call get_token(). The token is never printed or written to a file.
"""
import getpass
import sys

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from moodle_api import MOODLE_URL, MoodleError, TokenExpiredError, extract_token, get_site_info

SERVICE_NAME = "moodle-ipad-downloader"
# One entry per Moodle site, so a second university could be added later.
USERNAME = MOODLE_URL

KEYRING_ERROR = "Could not access the Windows Credential Manager."


def load_token() -> str | None:
    """Return the saved token, or None if nothing is saved."""
    try:
        return keyring.get_password(SERVICE_NAME, USERNAME)
    except KeyringError:
        raise MoodleError(KEYRING_ERROR) from None


def save_token(token: str) -> None:
    """Save the token in the keyring (overwrites an older one)."""
    try:
        keyring.set_password(SERVICE_NAME, USERNAME, token)
    except KeyringError:
        raise MoodleError(KEYRING_ERROR) from None


def forget_token() -> bool:
    """Delete the saved token. Return False if there was nothing to delete."""
    try:
        keyring.delete_password(SERVICE_NAME, USERNAME)
    except PasswordDeleteError:
        return False
    except KeyringError:
        raise MoodleError(KEYRING_ERROR) from None
    return True


def ask_for_token() -> tuple[str, dict]:
    """Ask for the moodledl://token=... text until a token that Moodle accepts is given.

    Returns (token, site info). Input is hidden. Ctrl+C cancels (KeyboardInterrupt
    goes to the caller).
    """
    while True:
        pasted = getpass.getpass("Paste the moodledl://token=... text, then press Enter: ").strip()
        print(f"Received {len(pasted)} characters.")
        try:
            token = extract_token(pasted)
        except MoodleError as error:
            print(error)
            continue
        try:
            info = get_site_info(token)  # proves the token works before we save it
        except TokenExpiredError:
            print("Moodle rejected this token. Get a fresh one and try again.")
            continue
        # Other MoodleErrors (e.g. no network) propagate: asking again would not help.
        return token, info


def get_token() -> tuple[str, dict]:
    """Return (working token, site info): the saved token, or a new one asked and saved.

    The site info comes from the check that the token works, so callers that need
    'userid' or 'fullname' do not have to call get_site_info a second time.
    """
    token = load_token()
    if token:
        try:
            return token, get_site_info(token)
        except TokenExpiredError:
            # Only delete on invalidtoken; on a network error the token may still be fine.
            print("Your saved Moodle token has expired. Please paste a new one.")
            forget_token()

    token, info = ask_for_token()
    save_token(token)
    print("Token saved in the Windows Credential Manager.")
    return token, info


def main() -> None:
    if sys.argv[1:] == ["--forget"]:
        if forget_token():
            print("Saved token deleted.")
        else:
            print("No saved token found.")
    else:
        print("Usage: py auth.py --forget    (deletes the saved Moodle token)")


if __name__ == "__main__":
    try:
        main()
    except MoodleError as error:
        print(f"Error: {error}")
