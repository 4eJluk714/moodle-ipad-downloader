# Moodle → iPad Downloader

Download all materials of your Moodle courses, organised as
**Course → Section → Folder → file** — directly on the iPad (Files app) or with a
Python script on a computer.

## Why

- There is no tool that brings a whole Moodle course to an iPad. Existing Moodle
  downloaders are desktop-only, and the Moodle app keeps files inside the app.
- HU Berlin's Moodle has the "download whole course" feature disabled, so the only
  alternative is clicking every file by hand.

This tool uses only the official **Moodle Web Services REST API** (the same one the
Moodle mobile app uses). Moodle web pages are never opened or scraped; only links
inside text the API returns (section summaries, labels) are read.

Tested with Moodle 4.5 at HU Berlin.

## On the iPad (beta)

A shortcut plus a script for the free app [Scriptable](https://scriptable.app):

- The **shortcut** (built from [`shortcut/BUILD.md`](shortcut/BUILD.md), shared as an
  iCloud link) logs in via the HU login page in Safari, stores the Moodle token in
  `On My iPad/Moodle/_settings/token.txt` and opens the script.
- **Choose courses** shows your courses by name and semester in a list with
  checkmarks, saves your choice and offers to download right away.
- **Download** runs [`scriptable/MoodleSync.js`](scriptable/MoodleSync.js):
  files, folders, assignment attachments and PDFs linked in section texts go into
  `On My iPad/Moodle/<Course>/<NN Section>/…`, documents only, all other links into
  `Links.html` per course. A text manifest makes re-runs download only new or
  changed files; deleted files stay deleted.
- Everything runs on the iPad; nothing is uploaded anywhere.
- Works with any Moodle that allows the official Moodle app: the shortcut asks for the
  address when you add it (default: HU Berlin). The Python version is HU-only for now.

Install (all free):

1. App: [Scriptable](https://apps.apple.com/app/id1405459188) from the App Store
2. Script: [`MoodleSync.js` (latest release)](https://github.com/4eJluk714/moodle-ipad-downloader/releases/latest/download/MoodleSync.js)
3. Shortcut: [Moodle Sync (iCloud link)](https://www.icloud.com/shortcuts/246debe821c74281b1e544583ac17970)

Setup: Files → create `On My iPad/Moodle`; Scriptable → Settings → File Bookmarks →
add that folder as `Moodle`; save `MoodleSync.js` into the Scriptable folder; then add
the shortcut, enter your Moodle address and pick the same folder when asked. Details
and troubleshooting: [`shortcut/BUILD.md`](shortcut/BUILD.md).

## On a computer (Python)

### Get a token

The script needs a Moodle web service token. HU Berlin logs in via SSO, so the token
is taken from the mobile-app login flow:

1. Log in to <https://moodle.hu-berlin.de> in **Chrome**.
2. Open DevTools (`F12`) → **Console** tab.
3. Paste this line and press Enter:

   ```js
   location.href = "https://moodle.hu-berlin.de/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl"
   ```

4. Chrome cannot open the `moodledl://` link and prints a red error:
   `Failed to launch 'moodledl://token=...'`. Copy that whole line.
5. On the first run the script asks for it (input is hidden). Pasting the whole
   console line is fine — the script finds the `token=` part itself.

> **The token gives full access to your university account.** Never share it, never
> paste it into chats or issues. It expires after about 7 weeks; the script then asks
> for a new one.

### Install

Requires Python 3.10+ (Windows: `py` launcher).

```
py -m pip install -r requirements.txt
```

Dependencies: `requests` (HTTP) and `keyring` (stores the token in the Windows
Credential Manager).

### Usage

Open a terminal in this folder:

```
py main.py
```

On the first run you choose your courses by number (or `all`), whether to save
Moodle HTML pages and whether to download only documents. The choice is saved in `config.json`; next time `py main.py` just
syncs.

| Command | What it does |
|---|---|
| `py main.py` | Sync the chosen courses (first run: choose them) |
| `py main.py --choose` | Choose courses and settings again |
| `py main.py --all` | Like `--choose`, but also list courses hidden on the Dashboard |
| `py main.py --html` | This run only: also save Moodle pages and assignment descriptions |
| `py main.py --no-html` | This run only: do not save them |
| `py main.py --docs-only` | This run only: only documents (PDF, slides, Word, Excel...) |
| `py main.py --all-files` | This run only: every file type |
| `py main.py --redownload` | This run only: also bring back files you deleted after downloading |
| `py main.py --out PATH` | Save into `PATH` instead of `downloads/` |
| `py auth.py --forget` | Delete the saved token |
| `py show_course.py <id>` | Debug: show one course's structure, download nothing |

`config.json` looks like [`config.example.json`](config.example.json): a list of course
ids (names are only for readability), `save_html` and `docs_only`.

At the end a table shows per course how many files were new, updated, skipped and
failed.

**To the iPad:** put the output folder into iCloud Drive (or use `--out` with an iCloud
Drive path), or copy it via Finder / iTunes file sharing.

## How sync works

- Saved per course: `Course/NN Section/Folder/file`. Files and folders come from
  `resource` and `folder` modules, Moodle pages as `<page>.html`, assignments with
  attachments as `<assignment>/description.html` plus the attachments. All links of a
  course (Zoom, PINGO, textbooks... = Moodle `url` modules) are collected into one
  `Links.html` in the course folder, grouped by section.
  Names are sanitised (no `\ / : * ? " < > |`).
- **Documents only** (optional, the default on iPad): only `pdf`, `doc(x)`, `ppt(x)`,
  `pps(x)`, `xls(x)`, `odt/odp/ods`, `txt`, `rtf`, `md` and `epub` are downloaded. Other
  files (Stata/R data, archives, videos...) are skipped and listed in the summary,
  e.g. `Not downloaded (not a document): 12 (dta 8, csv 3, zip 1)`. Pages are not
  filtered; `save_html` decides about them.
- **Incremental:** every downloaded file is recorded in `<output>/_settings/manifest.txt`
  (one `timemodified fileurl` line per file, no token). A file listed there with the same
  `timemodified` is not downloaded again, **even if you deleted or moved it** (e.g. after
  importing it into GoodNotes); `--redownload` brings deleted files back. A file changed
  on Moodle gets a new `timemodified` and is downloaded again.
- Files that are already on disk with Moodle's size and modification time (the script
  sets the mtime after each download) are skipped too and added to the manifest, so
  folders from older versions are adopted without downloading anything.
- The manifest is plain text on purpose: the iPad shortcut uses the same format, and
  "does the text contain this line?" is a single action in Shortcuts.
- Downloads are written to `file.part` and renamed when complete, so an interrupted run
  never leaves a broken file that looks finished. Leftover `.part` files are removed on
  the next run.
- On a timeout or lost connection the request is **retried once** after 2.5 seconds. If
  it fails again, the file counts as an error and is downloaded on the next run.
- A problem with one course does not stop the others. An expired token stops the run
  with a clear message.

## Security & privacy

- **Computer (Python):** the token is stored in the OS keyring (Windows Credential
  Manager), never in a file, and is never printed or logged.
- **iPad:** Shortcuts cannot use the Keychain, so the shortcut stores the token in
  `On My iPad/Moodle/_settings/token.txt` — on the device only, not in iCloud Drive.
  It clears the clipboard after reading the login link. Do not move the `Moodle`
  folder to iCloud Drive or share `_settings/`.
- In both versions, API calls send the token in the **POST body**, not in the URL. File
  downloads (`webservice/pluginfile.php`) require it as a URL parameter; error messages
  from those downloads are masked (`token=***`).
- Course materials **never leave your device**: no server, no upload, no analytics.
  `downloads/`, `config.json` and `.env` files are in `.gitignore`.

## Limitations

- Deletions and renames on Moodle are not synced: old files stay in the local folder.
- Links and images inside saved HTML pages point to Moodle (they need a login).
- If you edit a downloaded file locally and the file changes on Moodle, your local copy
  is overwritten on the next sync.
- Only files, folders, pages, assignment attachments and links (as `Links.html`) are
  saved; forums, quizzes etc. are skipped.
- Tested only on Windows and Moodle 4.5 at HU Berlin.

## Development

```
py -m pip install -r requirements-dev.txt
py -m pytest
```

Tests use fake data and mocks only; they never contact a real Moodle.
The iPad script (`scriptable/MoodleSync.js`, for the Scriptable app) has its own tests
under Node.js 18+, no dependencies: `node --test scriptable/moodle_sync.test.js`.

`tests/test_e2e.py` runs the whole program against a fake Moodle server on localhost
(real HTTP requests, fake token) and checks on every request that the token is sent
in the POST body for API calls and only as a URL parameter for file downloads.

## License

[MIT](LICENSE)
