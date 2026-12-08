"""Read and write config.json: which courses to sync and whether to save HTML.

Format (see config.example.json):
    {"courses": [{"id": 12345, "name": "Konsumentenverhalten"}], "save_html": false,
     "docs_only": false}

'docs_only' was added in stage 2 and is optional: older files without it still load.

'name' is only there so the file is readable when edited by hand; the folder name
always comes fresh from Moodle. config.json holds no secrets (the token lives in the
keyring), but it is personal, so it is in .gitignore.
"""
import json
from pathlib import Path

from moodle_api import MoodleError

CONFIG_PATH = Path(__file__).parent / "config.json"
DAMAGED = "config.json is damaged. Choose your courses again with: py main.py --choose"


def load_config(path: Path = CONFIG_PATH) -> dict | None:
    """Return the saved config, or None if there is none yet (first run)."""
    if not path.is_file():
        return None
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        courses = config["courses"]
        if not isinstance(config["save_html"], bool) or not all(
            isinstance(course["id"], int) for course in courses
        ):
            raise ValueError
        if not isinstance(config.get("docs_only", False), bool):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        # json.JSONDecodeError is a ValueError
        raise MoodleError(DAMAGED) from None
    return config


def save_config(config: dict, path: Path = CONFIG_PATH) -> None:
    """Write the config as readable JSON (umlauts kept, not escaped as \\u00fc)."""
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
