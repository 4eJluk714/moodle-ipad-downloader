# Course picker in Scriptable (v0.4) — short design

Approved by the author on 16.12.2026 (option 1: the menu stays).

## Intent
In the beta shortcut the course list shows "Name (#id)" and after choosing the user
must run the shortcut again and tap Download. Students should see only course names
(with the semester) and get their download right after choosing. The beta link has
not been sent yet, so changing the shortcut now costs no reinstall for testers.

## Goals / non-goals
- Goal: course choice inside the Scriptable script — checkmark list, name + semester,
  then "Download now?".
- Goal: the shortcut gets simpler (the choice becomes one Run Script action).
- Non-goal: changing the download logic, the manifest or the Python version.
- Anti-goal: losing the user's previous choice or manifest — `courses.txt` keeps its
  format (one course id per line).

## Approaches
1. **Menu stays** (chosen): *Choose courses* runs the script with parameter `choose`;
   *Download* runs it without a parameter, as now. Smallest change for testers.
2. One button, no menu: the script picks on first run, "Change courses" in the
   summary. Simpler shortcut, but new behaviour to document.
3. (rejected earlier) Match the chosen name back to the course in Shortcuts:
   ~8 actions, nested Repeat, same-named courses of two semesters are both saved.

## Design
- Mode: `args.shortcutParameter === "choose"` → picker; otherwise download. If
  `courses.txt` is missing or empty, the download run opens the picker instead of
  failing (author's call: saves a dead-end alert on the first run).
- Course list: one call `core_course_get_enrolled_courses_by_timeline_classification`
  with `allincludinghidden`; shown are courses not hidden on the Dashboard plus any
  hidden course that is already chosen (so it is not silently dropped).
- Row: course name (HTML entities decoded); subtitle = course category (the semester at
  most universities), else the start year, else nothing. Order: newest start date first,
  then by name (author's call: the current semester is on top).
- Table: tap a row toggles ✓; a top row "Select all / Select none"; Scriptable's own
  Done button closes it. Previously chosen courses start checked.
- After Done: nothing checked → `courses.txt` unchanged, alert "No courses chosen".
  Otherwise write the ids (list order), then alert "N courses saved. Download now?"
  with *Download now* / *Later*; *Download now* runs the normal sync and its summary.
- Expired token in the picker: same as in the download (token.txt is deleted, the next
  shortcut run logs in again).
- Testable: list building, labels, toggling and the choose flow are plain functions /
  run against a fake `ui` object under Node; only the UITable glue is iPad-only.

## Shortcut v0.4 (BUILD.md)
- Case *Choose courses*: all actions replaced by Run Script `Moodle Sync`, Run In App
  on, Parameter `choose`.
- The course-list request before the menu (Get Contents of URL + Token variable) is
  no longer needed and is removed.

## Left to the builder
Exact UITable styling, alert texts, function names.
