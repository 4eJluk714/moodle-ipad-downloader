# Course picker in Scriptable (v0.4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Scriptable script lets the user pick courses by name (+ semester) in a checkmark list and offers "Download now?"; the shortcut's *Choose courses* becomes one Run Script action.

**Architecture:** Pure functions build the list rows and the courses.txt text; `chooseCourses(env, ui)` and `run(env, ui, parameter)` contain the flow and talk to the screen only through a small `ui` object, so Node tests use a fake `ui`. Only `scriptableUi()` (UITable + Alert) is iPad-only.

**Tech Stack:** Scriptable JavaScript (`scriptable/MoodleSync.js`), `node --test`, no npm deps.

**Spec:** `docs/superpowers/specs/2026-12-16-course-picker-design.md`

## Global Constraints
- Token never printed or logged; tests use `"FAKE_TOKEN_123"`.
- `courses.txt` format unchanged: one course id per line.
- Download logic, manifest and Python version unchanged.
- User-facing texts in English. Run tests with `node --test scriptable/`.
- Commit on branch `course-picker` only; check `git diff --cached` for secrets first.

## Review Focus
- Two courses with the same name in different semesters: both rows, told apart by the subtitle (test in Task 1).
- A chosen course the user is no longer enrolled in: not in the list, so saving drops it (test in Task 1).
- Category names with HTML entities (`WiSe 2026/27 &amp; …`): decoded (test in Task 1).
- Account with no courses at all: message, no empty picker (test in Task 2).
- Run from the Scriptable app with courses already chosen and no parameter: plain download, as before (test in Task 2).

---

### Task 1: Pure functions for the list

**Files:** Modify `scriptable/MoodleSync.js`, `scriptable/moodle_sync.test.js`

**Interfaces — Produces:**
- `semesterLabel(course: {coursecategory?: string, startdate?: number}) -> string` — decoded category; else UTC start year as string when `startdate > 0`; else `""`.
- `pickerRows(courses: object[], chosenIds: number[]) -> {id, name, subtitle, checked}[]` — skips `hidden` courses unless chosen; `name` decoded; sorted by `startdate` desc, then name (`localeCompare`).
- `coursesFileText(ids: number[]) -> string` — `ids.join("\n") + "\n"`.

- [ ] Step 1: tests `semesterLabel: category, else start year, else empty` (`{coursecategory:"WiSe 2026/27 &amp; X"}` → `"WiSe 2026/27 & X"`; `{coursecategory:"", startdate:1760000000}` → `"2025"`; `{}` → `""`), `pickerRows: hidden only when chosen, newest first, chosen checked, same names kept`, `coursesFileText: one id per line, readable by parseCourseIds`.
- [ ] Step 2: run, expect FAIL (`m.semesterLabel is not a function`).
- [ ] Step 3: implement and export.
- [ ] Step 4: run `node --test scriptable/`, expect all pass.
- [ ] Step 5: commit "Scriptable: course list rows for the picker".

### Task 2: Choose flow and run()

**Interfaces — Consumes:** Task 1. **Produces:**
- `loadLogin(baseEnv) -> {env, token}` — the site/token reading now at the top of `syncLocked` moved here (same errors); `syncLocked` uses it.
- `ui = { pickCourses(rows) -> Promise<number[]>, confirmDownload(count) -> Promise<boolean> }`
- `chooseCourses(baseEnv, ui) -> Promise<{download: boolean, message: string|null}>` — API call `allincludinghidden`, `limit: 0`; no courses → `{download:false, message:"No courses found in your Moodle account."}`; picked `[]` → courses.txt untouched, message `"No courses chosen, nothing changed."`; else write `coursesFileText`, then `confirmDownload(n)`; Later → `{download:false, message:null}`.
- `run(env, ui, parameter) -> Promise<string|null>` — picker when `parameter === "choose"` or courses.txt has no ids; download → `summaryText(await sync(env))`.

- [ ] Step 1: tests with a fake ui recording calls: `choose: saves picked ids and downloads after "Download now"`, `choose: nothing picked leaves courses.txt as it was`, `choose: "Later" saves without downloading`, `choose: no courses in the account gives a message`, `run without parameter and with courses only downloads (no picker)`, `run without courses.txt opens the picker`, `choose: the API call never puts the token in the URL` (reuse the fake Moodle).
- [ ] Step 2: run, expect FAIL.
- [ ] Step 3: implement; keep existing sync tests green.
- [ ] Step 4: run `node --test scriptable/`, all pass.
- [ ] Step 5: commit "Scriptable: choose courses in the script, download right after".

### Task 3: Scriptable glue

**Interfaces — Consumes:** `run`, `ui` shape.
- [ ] Step 1: `scriptableUi()` — UITable: first row "Select all / Select none", course rows with "✓"/"○" cell + name + subtitle, `onSelect` toggles and `reload()`, `present(false)` resolves on Done; `confirmDownload` = Alert with "Download now" / "Later".
- [ ] Step 2: `runInScriptable()` calls `run(env, scriptableUi(), args.shortcutParameter)`; TokenExpiredError deletes token.txt for both modes; final alert only when the message is not null. Update the header comment.
- [ ] Step 3: `node --check scriptable/MoodleSync.js` and `node --test scriptable/` pass.
- [ ] Step 4: commit "Scriptable: UITable picker, shortcut parameter".

### Task 4: Docs

- [ ] Step 1: `shortcut/BUILD.md` new section "v0.4: course choice in the script": Choose courses case → one Run Script (Run In App, Parameter `choose`); remove the course-list Get Contents of URL and the Token variable; import questions now only on site.txt, token.txt, Get File token.txt; test steps.
- [ ] Step 2: README iPad section: courses chosen by name in a list, download starts after choosing.
- [ ] Step 3: commit "Docs: shortcut v0.4 and README".

The author tests on the iPad, then merges, pushes and releases v0.4.0 himself.
