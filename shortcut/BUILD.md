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

## v0.2: download with the Scriptable script (decided 09.12.2026)

Building the download loops by hand (about 40 actions, four nested Repeat blocks) was
too slow and error-prone, so the shortcut keeps the login and the course choice, and
**Download** runs `scriptable/MoodleSync.js` in the free Scriptable app. The script has
the same logic as the Python version and is tested under Node.js with a fake Moodle
(`node --test scriptable/moodle_sync.test.js`).

**One-time setup**
1. Install **Scriptable** from the App Store.
2. Scriptable → Settings → **File Bookmarks** → + → **Pick Folder** → On My iPad → Moodle,
   bookmark name exactly `Moodle` (the script can only reach this folder).
3. Put `MoodleSync.js` into the Scriptable folder in Files (or create a new script named
   `Moodle Sync` in Scriptable and paste the file's text).

**Order matters (found 11.12.2026):** giving Scriptable access to the Moodle folder made
the shortcut's folder references stale ("The file doesn't exist" in Get File although the
file is there, plus a prompt for "Documents"). Fix: pick On My iPad → Moodle again in
every file action of the shortcut. For new users: create the Scriptable bookmark first,
then add the shortcut (its first run asks for the folder).

**In the shortcut** (case *Download* of the menu): replace the placeholder alert with
Scriptable's **Run Script**: script `Moodle Sync`, **Run In App** on (downloads take
longer than Shortcuts allows in the background).

What the script does: reads `_settings/token.txt` and `_settings/courses.txt`, downloads
`resource` and `folder` files and assignment attachments of the chosen courses into
`<Course>/<NN Section>/<Folder>/<file>` (attachments: `<NN Section>/<Assignment>/`),
downloads Moodle files linked inside section texts and labels (e.g. a table of chapters)
into the section folder, writes all other links of a course into `<Course>/Links.html`, saves Moodle pages and
assignment descriptions only with `SAVE_HTML = true` at the top of the script, documents only, skips files listed in
`_settings/manifest.txt` (same format as Python) and shows a summary alert. An expired
token is deleted, so the next shortcut run starts the login again.

## Sharing the shortcut (beta)

The folder chosen in the shortcut's file actions belongs to this iPad and does not
travel with a shared shortcut. Before sharing: shortcut → ⓘ (details) → **Setup** →
add an **import question** for the folder of every action that saves or reads a file
(Save `site.txt`, Save `token.txt`, Get File `token.txt`, Save `courses.txt`), e.g.
"Choose On My iPad → Moodle". In the parameter list pick **Folder**, not *Ask Where To
Save*. Then Share → Copy iCloud Link. The token is not part of the shortcut (it lives
in `_settings/token.txt`), so the link is safe to share — as long as the **If** action
compares with the literal `moodledl://token=` only, never with a pasted real link.
Remove test shortcuts (Moodle Test, Save Test) from what you share.

Published (16.12.2026, v0.4: course choice in the script): https://www.icloud.com/shortcuts/2c88332ce23941149cf23797f1e05322
(v0.3 link, replaced: https://www.icloud.com/shortcuts/246debe821c74281b1e544583ac17970)

Pitfalls met while building v0.3:

- *Site* + `/path` in a URL field means the variable directly followed by the text. A
  typed ` + ` becomes part of the URL ("server with the specified hostname could not be
  found", or Open URLs silently does nothing).
- Copying `moodledl://token=` (e.g. to type it into the If) leaves it in the clipboard:
  the next run tries to parse it and fails at Get Item at Index 2. Copy any other word
  first.
- Picking the folder again in one file action can make the others stale ("The file
  doesn't exist"): re-pick it in every file action.

## v0.3: any Moodle, not only HU (11.12.2026)

The script reads the site from `_settings/site.txt` (default: HU Berlin). The shortcut
writes that file and uses the same address for login and course list:

1. At the very top (before Get Clipboard): **Text** `https://moodle.hu-berlin.de`
2. **Set Variable** `Site`
3. **Set Name** of *Text* to `site.txt` → **Save File**: folder *Moodle*, Subpath
   `_settings/site.txt`, Ask Where to Save off, Overwrite on
4. **Open URLs**: replace the address by *Site* + `/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=12345&urlscheme=moodledl`
5. **Get Contents of URL** (course list): replace the address by *Site* + `/webservice/rest/server.php`
6. Shortcut ⓘ → Setup → import question on the Text of step 1: "Moodle address of your
   university (e.g. https://moodle.hu-berlin.de)" — plus the folder questions above.

Works only where the university allows the official Moodle app (same access). Quick
check for a new university: if the Moodle app can log in there, this tool can too.

## v0.4: course choice in the script (16.12.2026)

The script now shows the course list itself (names with the semester, checkmarks,
"Select all / none") and asks "Download now?" after saving the choice. The shortcut
only logs in and opens the script. Why: the list needed "Name (#id)" because Shortcuts
can't use course names with dots as dictionary keys; in the script it is a plain list.
And a change of the script is a new GitHub release, a change of the shortcut is a new
iCloud link that everyone has to reinstall, so the logic lives in the script.

1. Save the new `MoodleSync.js` into the Scriptable folder, **replacing** the old one.
2. In the shortcut, delete the course list request: **Get Text from Input** (step 21),
   **Set Variable** `Token` (22) and **Get Contents of URL** (23). The script asks
   Moodle itself; the token check (steps 15–20) stays.
3. **Case Choose courses:** delete every action inside it (steps 26–40, from Get
   Dictionary Value to Show Alert) and add Scriptable's **Run Script**: script
   `Moodle Sync`, **Run In App** on, **Parameter** = text `choose`.
   Newer Scriptable shows the action as **Run saved script named MoodleSync**: tap the
   arrow to expand it, set **Input Type** to **Text** and type `choose` into the text
   field; **Open When Run** on (the list needs the app) and **Allow Long Running** on,
   in both Run actions (Download and Choose courses): without it Shortcuts stops the
   action after a short time ("could not run because it was cancelled") while you are
   still ticking courses or the download runs. With Input Type *None* the script gets
   no parameter and simply downloads (both found on the iPad, 16.12.2026).
4. **Case Download** stays: Run Script without a parameter. If no courses are chosen
   yet, the script opens the list first.
5. Sharing: the *Save courses.txt* action is gone, so import questions for the folder
   are needed only on Save `site.txt`, Save `token.txt` and Get File `token.txt` (plus
   the Moodle address). Then Share → Copy iCloud Link (a new link).

**Test:**
- Choose courses → list with course names and semesters, your current courses ticked.
  Untick one, tap Done → "N courses saved. Download now?" → *Download now* → summary.
- Choose courses → untick all, Done → "No courses chosen, nothing changed."
  (`_settings/courses.txt` keeps the old choice.)
- Choose courses → change something → *Later* → no alert, nothing downloaded; then
  Download → summary for the new choice.
