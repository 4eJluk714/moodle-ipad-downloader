# Moodle → iPad Downloader

Free, open-source tool that downloads all course materials from Moodle into the iPad
Files app, organised as **Course → Section → Folder → file**. No iPad solution exists yet:
existing downloaders are desktop-only, and HU Berlin's Moodle disables "download whole course".

Goal: a real tool for students and a portfolio project the author must be able to explain
in job interviews.

## About the user
- Economics student (HU Berlin), intermediate Python, learning as we go.
- Windows PC. Run scripts with `py script.py` from a terminal in this folder.
- **Talk to the user in Russian.** Code, comments, commit messages and README in English.
- After each change, explain in Russian in 3–5 short bullets: what you did, why this way,
  and one alternative you rejected. Keep it interview-ready, not a lecture.

## Current stage
Stage 2 — iPad MVP via the iOS Shortcuts app, in beta since 16.12.2026 (release v0.3.0).
`stage-2` is merged into `main`; new work goes on a short feature branch from `main`.
Stage 1 (Python core, desktop) is done and is the reference implementation. Shortcuts
can't be generated as files, so the shortcut (login, course choice) is built by hand on
the iPad from `shortcut/BUILD.md`; the download logic lives in the Scriptable script
`scriptable/MoodleSync.js` (JavaScript, same logic as the Python core, tested with
`node --test scriptable/moodle_sync.test.js`, no npm dependencies). The user tests on
the iPad and reports back. Stage-2 changes to the Python core: download manifest,
file-type filter ("documents only" by default on iPad), Links.html for url modules.
The full plan lives in a separate Claude project; the user tells you which step we are
on. Do only that step. If a request jumps ahead, say so and ask before doing it.

## Principles
- Small steps: one task = one working result the user can run and check.
- Official Moodle Web Services REST API only. **No HTML scraping, no browser automation.**
  Moodle web pages are never opened or parsed. Allowed since 11.12.2026: reading the
  links inside HTML text that the API itself returned (section summaries, labels), to
  download Moodle files linked there and list other links in Links.html.
- Everything runs locally on the user's machine. Course materials are never uploaded,
  stored on servers or shared.
- Simplest solution first. Add complexity (new libraries, classes, async, frameworks)
  only with a one-line reason the user agrees with.
- Prefer the standard library plus `requests`. Ask before adding any other dependency,
  and add it to `requirements.txt`.
- When we make an important decision, suggest one line for the "decision log" in
  roadmap.md (format: `| DD.MM.YYYY | decision |`). Don't edit roadmap.md here — it
  lives in the Claude project.

## Security rules (non-negotiable)
The Moodle token gives full access to the user's university account.

1. **Never print, log or echo the token** — not fully, not partially, not in debug output,
   test output, error messages or examples. Print only `len(token)` if anything.
2. **Never read token storage**: do not open, cat, grep or print `.env`, any token or
   secrets file, or the keyring/Credential Manager entry. Do not write code whose only
   purpose is to show the stored token.
3. **Never commit secrets.** Before any commit, run `git status` and `git diff --cached`
   and check that no token, `.env`, config with secrets, or downloaded course files are
   staged. Commit only on a feature branch (e.g. `stage-2`); commits there need no
   separate approval. Ask the user before merging into `main` and before any push.
4. **Keep the token out of URLs where possible**: call the REST API with POST and the
   token in the request body (`data=`), not in `params=`. File downloads
   (`webservice/pluginfile.php`) need `token` as a URL parameter — there, catch
   `requests` exceptions and print a message with the token replaced by `***`
   (exception text from `requests` contains the full URL).
5. **Do not run scripts that talk to the real Moodle.** The user runs them himself in a
   separate terminal and pastes the (token-free) output. You may run unit tests and
   scripts that use fake data or mocks.
6. Tests and examples use obviously fake tokens such as `"FAKE_TOKEN_123"`.
7. Downloaded course materials (`downloads/` or any output folder) must stay in
   `.gitignore` and are never committed.

## Moodle API notes
- Site: `https://moodle.hu-berlin.de` (Moodle 4.5). Endpoint:
  `/webservice/rest/server.php` with `wsfunction`, `wstoken`, `moodlewsrestformat=json`.
- Moodle often returns HTTP 200 with an error body: always check for an `"exception"` key
  in the JSON. `errorcode == "invalidtoken"` means the token expired (~7 weeks) — the user
  must get a new one.
- Token comes from the SSO flow: `moodledl://token=<base64>`, decoded as
  `signature:::token` (HU Berlin) or `signature:::token:::privatetoken` (privatetoken is
  optional); the token is always the second part.
- Functions used in stage 1: `core_webservice_get_site_info` (gives `userid`),
  `core_enrol_get_users_courses`, `core_course_get_contents`, `mod_assign_get_assignments`.
- File names from Moodle can contain characters that are invalid on Windows/iPad
  (`\ / : * ? " < > |`): always sanitise names before creating files or folders.

## Code style
- Python 3, small functions with clear names, short comments that explain *why*.
- `pathlib` for paths. Type hints on public functions.
- Show friendly error messages instead of raw tracebacks for expected problems
  (no network, expired token, unknown course).

## Workflow
- For a new step: first a short plan (files, functions, what the user will run to check),
  wait for OK, then code.
- Keep changes limited to the current step. Don't refactor unrelated code silently.
- End every step with: the exact command the user should run and what output means success.
