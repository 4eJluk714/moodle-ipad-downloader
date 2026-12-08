# Building the iPad shortcut

Shortcuts cannot be generated as files without a Mac (they must be signed), so the
shortcut is built by hand in the Shortcuts app from this list. Action names are those of
an English iPadOS. Finished versions are shared as an iCloud link, so students never
build anything themselves.

Values in `code` should be copied exactly (no extra spaces).

## What the spike showed (step 2.1, Dec 2026)

- **Token without a computer:** Safari must request the *mobile* site (Settings → Safari
  → Request Desktop Website → All Websites **off**). Then
  `launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl` shows a page
  "Tippen Sie hier, falls sich die mobile App nicht automatisch öffnet" (plus an
  expected "address is invalid" alert). Long-press the link → **Copy Link**.
- Do **not** switch to the mobile site with the per-site **aA** menu: Safari then
  repeats the SAML POST from HU-Login as a GET → `opensaml::BindingException`.
- `urlscheme` is validated by Moodle (letters, digits, `+ - .` only), so the token cannot
  be handed to Shortcuts directly through a custom URL.
- **Get Contents of URL** with Method POST and Request Body Form works with the Moodle
  REST API; JSON is read with **Get Dictionary Value**.
- **Save File** with a Subpath creates missing folders; umlauts and `&` work; *Overwrite
  If File Exists* does not create duplicates. Save to **On My iPad**, not to the default
  `Shortcuts` folder (that one is iCloud Drive).
- The Privacy prompt on the first connection shows the copied link including the token:
  answer *Always Allow* and do not take screenshots of it.
- Dictionary keys containing dots do not work in Shortcuts (dots are key paths), which
  is why the manifest is a plain text file (see README).

## v0.1a: token is saved automatically

Folder: **On My iPad → Moodle** (create it once in the Files app). Files of the
shortcut live in `Moodle/_settings/` (`token.txt`, later `courses.txt`, `manifest.txt`).

1. Get Clipboard
2. If *Clipboard* contains `moodledl://token=`
3. Replace Text `^.*token=` with *(empty)* in *Clipboard*, Regular Expression on
4. Replace Text ` ` (one space) with `+`
5. Replace Text `[^A-Za-z0-9+/=]` with *(empty)*, Regular Expression on
6. Base64 Encode, mode **Decode**, input: result of step 5
7. Get Text from Input
8. Split Text by Custom `:::`
9. Get Item from List, Item At Index `2`
10. Set Name of *Item from List* to `token.txt`
11. Save File, Ask Where to Save off, folder *Moodle*, Subpath `_settings/token.txt`,
    Overwrite If File Exists on
12. Text `-`
13. Copy to Clipboard *(Text)* — removes the link with the token from the clipboard
14. Otherwise *(empty)* / End If
15. Get File from Folder: folder *Moodle*, path `_settings/token.txt`,
    Error If Not Found off
16. If *File* does not have any value
17. Show Alert: `Нужен вход в Moodle. В Safari: долгое нажатие на «Tippen Sie hier…» → «Скопировать ссылку». Потом снова запусти команду.`
18. Open URLs:
    `https://moodle.hu-berlin.de/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl`
19. Stop This Shortcut
20. End If
21. Get Text from Input *(File)*
22. Set Variable `Token` to *Text*
23. Get Contents of URL `https://moodle.hu-berlin.de/webservice/rest/server.php`,
    Method POST, Request Body Form:
    - `wstoken` = variable *Token*
    - `wsfunction` = `core_course_get_enrolled_courses_by_timeline_classification`
    - `moodlewsrestformat` = `json`
    - `classification` = `all`
24. Get Dictionary Value for `courses`
25. Repeat with Each → Get Dictionary Value for `fullname` in *Repeat Item* → End Repeat
26. Choose from List *(Repeat Results)* — only a check in v0.1a

**Test:** run 1 opens Safari (copy the link), run 2 shows the course list and creates
`Moodle/_settings/token.txt`, run 3 shows the list without Safari.
