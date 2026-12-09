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

## v0.1a: token is saved automatically (tested on iPad, 09.12.2026)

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
    Error If Not Found off (pick the folder again: Shortcuts tends to insert *If Result*)
16. If *File* does not have any value
17. Show Alert: `Нужен вход в Moodle. В Safari: долгое нажатие на «Tippen Sie hier…» → «Скопировать ссылку». Потом снова запусти команду.`
18. Open URLs:
    `https://moodle.hu-berlin.de/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl`
19. Stop This Shortcut
20. End If
21. Get Text from Input *(File)* — not *If Result*
22. Set Variable `Token` to *Text* — not *Item from List*: that variable is empty on
    runs where the token comes from the file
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

## v0.1b: menu and course choice (tested on iPad, 09.12.2026)

Builds on v0.1a. Steps 1–23 stay. Steps 24–26 (the course list check) are replaced.
Texts shown to the user are in English, for fellow students.

24. Choose from Menu, prompt `Moodle Sync`, items `Download` and `Choose courses`
25. **Case Choose courses:**
26. Get Dictionary Value for `courses` in *Contents of URL*
27. Repeat with Each item in *Dictionary Value*
28. &nbsp;&nbsp;Get Dictionary Value for `fullname` in *Repeat Item*
29. &nbsp;&nbsp;Replace Text `&amp;` with `&` in *Dictionary Value*
30. &nbsp;&nbsp;Get Dictionary Value for `id` in *Repeat Item* (tap the input and pick
    *Repeat Item* again: Shortcuts links the previous result by default)
31. &nbsp;&nbsp;Text: *Updated Text* ` (#` *Dictionary Value* `)` → e.g. `Statistik (#12345)`
32. End Repeat
33. Choose from List *Repeat Results*, **Select Multiple** on, prompt `Which courses?`
34. Match Text `\(#(\d+)\)` in *Selected Item* (the output of Choose from List)
35. Get Group from Matched Text, **Group At Index** `1`
36. Combine Text *Matched Groups* with **New Lines**
37. Set Name of *Combined Text* to `courses.txt`
38. Save File, Ask Where to Save off, folder *Moodle*, Subpath `_settings/courses.txt`,
    Overwrite on
39. Count **Items** in *Matches* (output of step 34; check that no variable ended up
    in the "Items" field)
40. Show Alert `Saved. Courses: ` *Count* `. Run again and choose Download.`
41. **Case Download:** Show Alert `Coming in v0.2` (placeholder)
42. End Menu

**Why the id is shown in the list:** course names contain dots, and Shortcuts treats
dots in dictionary keys as paths, so a "name → id" dictionary does not work. The id is
cut out of the chosen text with a regular expression instead (same idea as the text
manifest). The Python version also shows ids in its list.

**Test:** choose 2 courses → alert "Courses: 2"; Files → Moodle/_settings/courses.txt
contains two numbers, one per line.

## v0.2: download the chosen courses (DRAFT, not tested on iPad yet)

Replaces the placeholder of the *Download* case (step 41). Only `resource` and `folder`
files for now; manifest, documents-only filter, pages, assignments and Links.html come
in v0.3–v0.4. Nested Repeat blocks name their item *Repeat Item*, *Repeat Item 2*,
*Repeat Item 3*, *Repeat Item 4* (inner = higher number).

**Saved choice**
1. Get File from Folder: folder *Moodle*, path `_settings/courses.txt`, Error If Not Found off
2. If *File* does not have any value → Show Alert `Choose your courses first.` → Stop This Shortcut → End If
3. Get Text from Input *(File)*
4. Text: ⏎ *Text* ⏎ (a line break before and after: makes "is id 5 chosen?" safe, `5` is
   not found inside `15`) → Set Variable `Chosen`
5. Number `0` → Set Variable `Saved`

**Course loop** (over the course list from step 23)

6. Get Dictionary Value for `courses` in *Contents of URL*
7. Repeat with Each item in *Dictionary Value*
8. &nbsp;&nbsp;Get Dictionary Value `id` in *Repeat Item* → Set Variable `CourseId`
9. &nbsp;&nbsp;Text: ⏎ *CourseId* ⏎ → Set Variable `Needle`
10. &nbsp;&nbsp;If *Chosen* contains *Needle*
11. &nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `fullname` in *Repeat Item*
12. &nbsp;&nbsp;&nbsp;&nbsp;Replace Text `&amp;` with `&`
13. &nbsp;&nbsp;&nbsp;&nbsp;Replace Text `[\\/:*?"<>|]` with `_`, Regular Expression on
14. &nbsp;&nbsp;&nbsp;&nbsp;Replace Text `^\s+|\s+$` with *(empty)*, Regular Expression on → Set Variable `CourseFolder`
15. &nbsp;&nbsp;&nbsp;&nbsp;Get Contents of URL `https://moodle.hu-berlin.de/webservice/rest/server.php`,
    POST, Form: `wstoken` = *Token*, `wsfunction` = `core_course_get_contents`,
    `moodlewsrestformat` = `json`, `courseid` = *CourseId*

**Section loop**

16. &nbsp;&nbsp;&nbsp;&nbsp;Repeat with Each item in *Contents of URL*
17. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `section` in *Repeat Item 2*
18. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Text `0` *Dictionary Value* → Replace Text `^0(?=\d\d)` with *(empty)*,
    Regular Expression on (gives `03`, `12`) → Set Variable `SectionNo`
19. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `name` in *Repeat Item 2* → the same three Replace
    Text actions as 12–14 → Set Variable `SectionName`
20. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `modules` in *Repeat Item 2*

**Module loop**

21. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Repeat with Each item in *Dictionary Value*
22. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `modname` in *Repeat Item 3*
23. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Match Text `^(resource|folder)$`
24. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;If *Matches* has any value
25. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;If *Dictionary Value (modname)* is `folder`: Get Dictionary Value `name`
    in *Repeat Item 3* → Replace Text as 13 → Text *Updated Text* `/`;
    Otherwise: Text *(empty)*; End If → Set Variable `SubFolder` (*If Result*)
26. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `contents` in *Repeat Item 3*

**File loop**

27. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Repeat with Each item in *Dictionary Value*
28. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `type` in *Repeat Item 4* → If it is `file`
29. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `filepath` → Replace Text `^/` with *(empty)*,
    Regular Expression on (`/` → empty, `/Sub/` → `Sub/`) → Set Variable `FilePath`
30. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `filename` → Replace Text as 13 → Set Variable `FileName`
31. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Dictionary Value `fileurl` in *Repeat Item 4*
32. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Get Contents of URL *Dictionary Value*, **POST**, Form: `token` = *Token*
    (token in the body, not in the URL; to verify: if Moodle answers with an error, use
    GET with *fileurl* + `?token=` *Token*, or `&token=` if the URL already has a `?`)
33. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Set Name of *Contents of URL* to *FileName*
34. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Save File, Ask Where to Save off, folder *Moodle*, Subpath
    *CourseFolder* `/` *SectionNo* ` ` *SectionName* `/` *SubFolder* *FilePath* *FileName*,
    Overwrite on
35. &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Calculate *Saved* + `1` → Set Variable `Saved`
36. End If / End Repeat (file) / End If / End Repeat (module) / End Repeat (section) /
    End If / End Repeat (course)
37. Show Alert `Done. Files saved: ` *Saved*

**Test:** choose one small course in v0.1b, run Download, compare the folders in Files
with Moodle. Known gaps until v0.3: every run downloads everything again; data files
(.dta, .csv) are included; names are not shortened (Python cuts at 80 characters).
