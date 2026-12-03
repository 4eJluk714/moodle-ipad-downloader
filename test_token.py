"""
Stage 0 test: extract a Moodle token from the SSO launch URL and check that the API answers.

Usage (in a terminal opened in this folder):
    py -m pip install requests
    py test_token.py

The token is entered at runtime and never saved or printed.
"""
import base64
import getpass
import re

import requests

MOODLE_URL = "https://moodle.hu-berlin.de"


def main():
    # 1. Paste the console message or the "moodledl://token=..." address (input is hidden)
    pasted = getpass.getpass("Paste the moodledl://token=... text, then press Enter: ").strip()
    print(f"Received {len(pasted)} characters.")

    # 2. The part after "token=" is Base64: "signature:::token:::privatetoken"
    #    The regex keeps only Base64 characters, so the whole console message can be pasted
    match = re.search(r"token=([A-Za-z0-9+/=]+)", pasted)
    if not match:
        print("No 'token=' found in what was pasted. Copy the red console line again and retry.")
        return
    decoded = base64.b64decode(match.group(1)).decode()
    token = decoded.split(":::")[1]

    # 3. Ask Moodle who we are: if this works, the token is valid
    response = requests.get(
        f"{MOODLE_URL}/webservice/rest/server.php",
        params={
            "wstoken": token,
            "wsfunction": "core_webservice_get_site_info",
            "moodlewsrestformat": "json",
        },
        timeout=30,
    )
    info = response.json()

    if "exception" in info:
        print("Moodle returned an error:", info.get("message"))
    else:
        print("Token works. Logged in as:", info["fullname"])
        print("Moodle version:", info.get("release"))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # show any error instead of closing silently
        print("Error:", type(error).__name__, "-", error)
    input("\nPress Enter to close...")
