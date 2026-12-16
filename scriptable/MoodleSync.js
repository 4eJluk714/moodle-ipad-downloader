// Moodle Sync — Scriptable script for the iPad (stage 2 of moodle-ipad-downloader).
//
// Downloads the chosen Moodle courses into the Files app:
//   On My iPad/Moodle/<Course>/<NN Section>/<Folder>/<file>
// The "Moodle Sync" shortcut does the login (it writes Moodle/_settings/token.txt) and
// runs this script: "Download" without a parameter, "Choose courses" with the parameter
// "choose". Choosing shows a list of course names with the semester, saves the ticked
// ones to Moodle/_settings/courses.txt (one course id per line) and offers to download
// right away; without any chosen course the download opens the list first.
// The download logic mirrors the Python version (downloader.py):
// - 'resource' and 'folder' files and assignment attachments; all links of a course
//   ('url' modules) in one Links.html; Moodle pages and assignment descriptions as .html
//   only with SAVE_HTML = true (off by default, like on the PC);
// - files linked inside the text of sections and labels (e.g. a table of chapters whose
//   links point to .../pluginfile.php/.../course/section/.../Chapter1.pdf): downloaded into
//   the section folder; other links in that text go to Links.html. Only text that the API
//   returned is read; Moodle web pages are never opened;
// - documents only (DOCUMENT_EXTENSIONS); other files are counted, not downloaded;
// - manifest Moodle/_settings/manifest.txt, one "timemodified fileurl" line per file:
//   a listed file is not downloaded again, even after it was deleted (GoodNotes import).
//
// Security: the token is read from the file and never shown. API calls send it in the
// POST body; file downloads (webservice/pluginfile.php) need it as a URL parameter, so
// error texts are masked before they are shown.
//
// Works with any Moodle that allows the Moodle app: the shortcut writes the site address to
// Moodle/_settings/site.txt (default when missing: HU Berlin).
//
// Setup in Scriptable: Settings -> File Bookmarks -> + -> Pick Folder -> On My iPad/Moodle,
// name it "Moodle". In the shortcut: Run Script "Moodle Sync" with "Run In App" on.
//
// The file also runs under Node.js for the tests (scriptable/moodle_sync.test.js):
// everything that touches files or the network goes through an `env` object.

const DEFAULT_SITE = "https://moodle.hu-berlin.de";
const MOODLE_URL = DEFAULT_SITE; // kept for the tests
const restUrl = (site) => site + "/webservice/rest/server.php";
const REST_URL = restUrl(DEFAULT_SITE);
const SITE_FILE = "_settings/site.txt";
const BOOKMARK = "Moodle";
const TOKEN_FILE = "_settings/token.txt";
const COURSES_FILE = "_settings/courses.txt";
const MANIFEST_FILE = "_settings/manifest.txt";
// Exists while a sync runs; an older one is left over from a crash and is ignored
const LOCK_FILE = "_settings/sync.lock";
const LOCK_MAX_AGE_MS = 15 * 60 * 1000;
const MANIFEST_HEADER =
  "# moodle-ipad-downloader: files downloaded before, one 'timemodified fileurl' per line";
const MAX_NAME_LENGTH = 80; // like Python: keeps paths short
// Also save Moodle pages (<page>.html) and assignment descriptions? Change to true if you want them.
const SAVE_HTML = false;
const LINKS_FILE = "Links.html";
const DESCRIPTION_FILE = "description.html";
const BOM = "\uFEFF"; // without it Safari/Files may show umlauts in .html as garbage
const RETRY_DELAY_MS = 2500;
const MODULES_WITH_FILES = new Set(["resource", "folder"]);
// "Documents only": a list of allowed types, so the download size stays predictable
const DOCUMENT_EXTENSIONS = new Set([
  "pdf", "doc", "docx", "ppt", "pptx", "pps", "ppsx", "xls", "xlsx",
  "odt", "odp", "ods", "txt", "rtf", "md", "epub",
]);
const SECRET_PARAMS = new Set(["token", "wstoken"]);
// Forbidden on Windows/iPad, plus control characters
const INVALID_CHARS = /[\\/:*?"<>|\x00-\x1f]/g;

/** 'https://moodle.example.org' from what the user typed (trailing slashes removed). */
function normalizeSite(text) {
  const site = String(text ?? "").trim().replace(/\/+$/, "");
  if (!/^https:\/\/[^\s/]+(\/[^\s]*)?$/i.test(site)) {
    throw new UserError(`The Moodle address in ${SITE_FILE} must look like https://moodle.example.org`);
  }
  return site;
}

/** A problem the user can fix; its message is shown as it is. */
class UserError extends Error {}
class TokenExpiredError extends UserError {}

// ---------------------------------------------------------------------------
// Pure functions: no files, no network (tested directly)
// ---------------------------------------------------------------------------

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };

/** Decode HTML entities ('&amp;' -> '&', '&#252;' -> 'ü') and trim, like html.unescape + strip. */
function unescapeHtml(text) {
  return String(text ?? "")
    .replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, code) => {
      if (code[0] === "#") {
        const n = code[1].toLowerCase() === "x" ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10);
        return Number.isFinite(n) ? String.fromCodePoint(n) : match;
      }
      return ENTITIES[code.toLowerCase()] ?? match;
    })
    .trim();
}

/** A file/folder name valid on Windows and iPad; long names keep their extension. */
function sanitizeName(name, maxLength = MAX_NAME_LENGTH) {
  let result = String(name ?? "").split(/\s+/).filter(Boolean).join(" ");
  result = result.replace(INVALID_CHARS, "_").replace(/^[ .]+|[ .]+$/g, "");
  if (result.length > maxLength) {
    const dot = result.lastIndexOf(".");
    const ext = dot > 0 ? result.slice(dot + 1) : "";
    if (dot > 0 && ext.length <= 10) {
      const suffix = "." + ext;
      result = result.slice(0, maxLength - suffix.length).replace(/[ .]+$/, "") + suffix;
    } else {
      result = result.slice(0, maxLength);
    }
    result = result.replace(/^[ .]+|[ .]+$/g, "");
  }
  return result || "_";
}

/** '01 Lectures': the number keeps sections in course order. */
function sectionFolderName(section) {
  const name = section.name ? sanitizeName(section.name) : "Section";
  return `${String(section.section ?? 0).padStart(2, "0")} ${name}`;
}

/** Split 'a/b/name.pdf' into ['a/b/name', '.pdf'] like Python's Path.stem/suffix. */
function splitExtension(path) {
  const slash = path.lastIndexOf("/");
  const dot = path.lastIndexOf(".");
  return dot > slash + 1 ? [path.slice(0, dot), path.slice(dot)] : [path, ""];
}

/** path, or 'name (2).ext', 'name (3).ext'... if already used in this run (case-insensitive). */
function uniquePath(path, used) {
  let candidate = path;
  let number = 2;
  while (used.has(candidate.toLowerCase())) {
    const [stem, ext] = splitExtension(path);
    candidate = `${stem} (${number})${ext}`;
    number += 1;
  }
  used.add(candidate.toLowerCase());
  return candidate;
}

/** Append Moodle's filepath ('/' or '/Sub/Deeper/') to folder, sanitising each part. */
function withSubfolders(folder, filepath) {
  const parts = String(filepath ?? "/").split("/").filter(Boolean).map((p) => sanitizeName(p));
  return [folder, ...parts].join("/");
}

/** Lower-case extension without the dot ('pdf'), or '' if there is none. */
function fileType(filename) {
  const [, ext] = splitExtension(String(filename ?? ""));
  return ext.slice(1).toLowerCase();
}

function isDocument(filename) {
  return DOCUMENT_EXTENSIONS.has(fileType(filename));
}

/** url without 'token'/'wstoken' query parameters (all others are kept). */
function withoutSecrets(url) {
  const [beforeHash, ...hashParts] = String(url).split("#");
  const [base, query] = beforeHash.split(/\?(.*)/s);
  if (query === undefined) return url;
  const kept = query.split("&").filter((p) => p && !SECRET_PARAMS.has(decodeURIComponent(p.split("=")[0])));
  const hash = hashParts.length ? "#" + hashParts.join("#") : "";
  return base + (kept.length ? "?" + kept.join("&") : "") + hash;
}

/** '1760000000 https://.../folie.pdf', or null without timemodified/fileurl. */
function manifestLine(item) {
  if (!item.timemodified || !item.fileurl) return null;
  return `${item.timemodified} ${withoutSecrets(item.fileurl)}`;
}

/** The manifest lines without comments and empty lines. */
function parseManifest(text) {
  return new Set(String(text ?? "").split(/\r?\n/).filter((line) => line && !line.startsWith("#")));
}

/** Course ids from courses.txt (one per line; anything else is ignored). */
function parseCourseIds(text) {
  return String(text ?? "").split(/\r?\n/).map((l) => l.trim()).filter((l) => /^\d+$/.test(l)).map(Number);
}

/** One id per line, the format the shortcut wrote before v0.4 (and parseCourseIds reads). */
function coursesFileText(ids) {
  return ids.join("\n") + "\n";
}

/** Subtitle in the course list: the category (the semester at most universities),
 * else the start year, else nothing. Tells apart courses with the same name. */
function semesterLabel(course) {
  const category = unescapeHtml(course.coursecategory ?? "");
  if (category) return category;
  return course.startdate > 0 ? String(new Date(course.startdate * 1000).getUTCFullYear()) : "";
}

/** Rows of the course picker: courses hidden on the Dashboard only when already chosen
 * (so they are not dropped silently), newest semester first, chosen ones checked. */
function pickerRows(courses, chosenIds) {
  const chosen = new Set(chosenIds);
  const rows = courses
    .filter((c) => !c.hidden || chosen.has(c.id))
    .map((c) => ({ id: c.id, name: unescapeHtml(c.fullname ?? ""), subtitle: semesterLabel(c),
      checked: chosen.has(c.id), start: c.startdate ?? 0 }))
    .sort((a, b) => b.start - a.start || a.name.localeCompare(b.name));
  // Same name and subtitle (e.g. the category is an institute, not a semester):
  // add the start month so the two "Statistik" rows can be told apart
  const seen = new Map();
  for (const r of rows) {
    const key = `${r.name}\n${r.subtitle}`;
    seen.set(key, (seen.get(key) ?? 0) + 1);
  }
  return rows.map(({ start, ...row }) => {
    if (seen.get(`${row.name}\n${row.subtitle}`) > 1 && start > 0) {
      const date = new Date(start * 1000);
      const month = `${String(date.getUTCMonth() + 1).padStart(2, "0")}/${date.getUTCFullYear()}`;
      row.subtitle = row.subtitle ? `${row.subtitle} \u00B7 ${month}` : month;
    }
    return row;
  });
}

/** Keep the file, or count it in `filtered` when docsOnly and it is not a document. */
function keepFile(filename, docsOnly, filtered) {
  if (!docsOnly || isDocument(filename)) return true;
  const type = fileType(filename);
  filtered.set(type, (filtered.get(type) ?? 0) + 1);
  return false;
}

/** A Moodle page: index.html -> '<name>.html', its other files -> '<name>_files/...'. */
function planPage(module, sectionDir, used) {
  const items = (module.contents ?? []).filter((item) => item.type === "file");
  if (!items.length) return [];
  const htmlPath = uniquePath(`${sectionDir}/${sanitizeName((module.name ?? "") + ".html")}`, used);
  const filesDir = htmlPath.slice(0, -".html".length) + "_files";
  return items.map((item) => {
    if (item.filename === "index.html" && (item.filepath ?? "/") === "/") return { item, path: htmlPath };
    return { item, path: uniquePath(`${withSubfolders(filesDir, item.filepath)}/${sanitizeName(item.filename)}`, used) };
  });
}

/**
 * Every file to download as {item, path} (path relative to the course folder):
 * resource and folder files, and pages when saveHtml. With docsOnly, other files of
 * resources/folders are counted per extension in `filtered` (a Map); their path is
 * reserved anyway, so names stay stable. Pass the same `used` set to planAssignments.
 */
function planDownloads(sections, { docsOnly = true, filtered = new Map(), saveHtml = false, used = new Set() } = {}) {
  const planned = [];
  for (const section of sections) {
    const sectionDir = sectionFolderName(section);
    for (const module of section.modules ?? []) {
      if (module.modname === "page") {
        if (saveHtml) planned.push(...planPage(module, sectionDir, used));
        continue;
      }
      if (!MODULES_WITH_FILES.has(module.modname)) continue;
      for (const item of module.contents ?? []) {
        if (item.type !== "file") continue;
        let folder = sectionDir;
        if (module.modname === "folder") {
          folder = withSubfolders(`${sectionDir}/${sanitizeName(module.name)}`, item.filepath);
        }
        const path = uniquePath(`${folder}/${sanitizeName(item.filename)}`, used);
        if (keepFile(item.filename, docsOnly, filtered)) planned.push({ item, path });
      }
    }
  }
  return planned;
}

/**
 * Assignments with attachments -> {downloads: [{item, path}], descriptions: [{path, html}]}.
 * The section comes from cmid (the assignment's module id in the course contents);
 * assignments without attachments, or not in the contents (hidden), are skipped.
 */
function planAssignments(assignments, sections, { docsOnly = true, filtered = new Map(), used = new Set() } = {}) {
  const sectionOfCmid = new Map();
  for (const section of sections) {
    for (const module of section.modules ?? []) sectionOfCmid.set(module.id, section);
  }
  const downloads = [];
  const descriptions = [];
  for (const assignment of assignments) {
    const attachments = assignment.introattachments ?? [];
    const section = sectionOfCmid.get(assignment.cmid);
    if (!attachments.length || !section) continue;
    const folder = uniquePath(`${sectionFolderName(section)}/${sanitizeName(unescapeHtml(assignment.name))}`, used);
    descriptions.push({ path: uniquePath(`${folder}/${DESCRIPTION_FILE}`, used), html: assignment.intro ?? "" });
    for (const item of attachments) {
      const path = uniquePath(`${withSubfolders(folder, item.filepath)}/${sanitizeName(item.filename)}`, used);
      if (keepFile(item.filename, docsOnly, filtered)) downloads.push({ item, path });
    }
  }
  return { downloads, descriptions };
}

/** Every <a href="...">text</a> in an HTML text from the API, as {href, text} (unescaped). */
function extractLinks(html) {
  const links = [];
  const pattern = /<a\b[^>]*?\bhref\s*=\s*(["'])(.*?)\1[^>]*>([\s\S]*?)<\/a>/gi;
  for (const match of String(html ?? "").matchAll(pattern)) {
    const href = unescapeHtml(match[2]);
    const text = unescapeHtml(match[3].replace(/<[^>]*>/g, " ").replace(/\s+/g, " "));
    if (/^https?:\/\//i.test(href)) links.push({ href, text: text || href });
  }
  return links;
}

/**
 * A link to a file stored in this Moodle -> a file item like those of core_course_get_contents
 * ({filename, fileurl, timemodified}), or null for any other link.
 * Downloads with a token only work through webservice/pluginfile.php. The '?time=...'
 * parameter (milliseconds) changes when the teacher replaces the file, so it serves as
 * timemodified; without it the file is downloaded once and then kept.
 */
function embeddedFileItem(href, site = DEFAULT_SITE) {
  if (!href.startsWith(site + "/") || !href.includes("/pluginfile.php/")) return null;
  let url = withoutSecrets(href);
  if (!url.includes("/webservice/pluginfile.php/")) {
    url = url.replace("/pluginfile.php/", "/webservice/pluginfile.php/");
  }
  const [path, query = ""] = url.split("?");
  let filename = path.split("/").pop();
  try {
    filename = decodeURIComponent(filename);
  } catch (error) { /* keep it as it is */ }
  const time = Number((query.match(/(?:^|&)time=(\d+)/) ?? [])[1]);
  const timemodified = time ? Math.floor(time > 1e11 ? time / 1000 : time) : 1;
  return { type: "file", filename, fileurl: url, timemodified, filesize: 0 };
}

/**
 * Links inside section summaries and labels:
 * {downloads: [{item, path}], external: Map(section number -> [[name, url], ...])}.
 * Moodle files go into the section folder (documents only, same `used` set as the rest);
 * every other link is collected for Links.html. Each URL is handled once per course.
 */
function planEmbedded(sections, { docsOnly = true, filtered = new Map(), used = new Set(), site = DEFAULT_SITE } = {}) {
  const downloads = [];
  const external = new Map();
  const seen = new Set();
  for (const section of sections) {
    const texts = [section.summary, ...(section.modules ?? [])
      .filter((module) => module.modname === "label").map((module) => module.description)];
    const sectionDir = sectionFolderName(section);
    for (const { href, text } of texts.flatMap(extractLinks)) {
      if (seen.has(href)) continue;
      seen.add(href);
      const item = embeddedFileItem(href, site);
      if (!item) {
        const key = section.section ?? 0;
        external.set(key, [...(external.get(key) ?? []), [text, href]]);
        continue;
      }
      const path = uniquePath(`${sectionDir}/${sanitizeName(item.filename)}`, used);
      if (keepFile(item.filename, docsOnly, filtered)) downloads.push({ item, path });
    }
  }
  return { downloads, external };
}

const escapeHtml = (text) => String(text)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");

/** {html, count}: a page with the course's links by section, or null. Same page as Python;
 * `external` adds the links found in section texts (see planEmbedded). */
function buildLinksPage(courseName, sections, external = new Map()) {
  let body = "";
  let count = 0;
  for (const section of sections) {
    const links = [];
    for (const module of section.modules ?? []) {
      if (module.modname !== "url") continue;
      for (const item of module.contents ?? []) {
        if (item.type === "url" && item.fileurl) links.push([module.name || item.filename || item.fileurl, item.fileurl]);
      }
    }
    links.push(...(external.get(section.section ?? 0) ?? []));
    if (!links.length) continue;
    const heading = section.name || `Section ${section.section ?? 0}`;
    body += `<h2>${escapeHtml(heading)}</h2>\n<ul>\n`;
    for (const [name, url] of links) {
      body += `<li><a href="${escapeHtml(withoutSecrets(url))}">${escapeHtml(name)}</a></li>\n`;
    }
    body += "</ul>\n";
    count += links.length;
  }
  if (!count) return null;
  const title = escapeHtml(courseName);
  const html = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Links: ${title}</title>
<style>
body { font-family: -apple-system, system-ui, sans-serif; max-width: 42em;
       margin: 2em auto; padding: 0 1em; line-height: 1.5; }
h2 { font-size: 1.1em; margin-top: 1.6em; }
a { word-break: break-word; }
footer { margin-top: 2em; color: #777; font-size: 0.85em; }
</style>
</head>
<body>
<h1>${title}</h1>
${body}<footer>All links of this Moodle course, collected by moodle-ipad-downloader.</footer>
</body>
</html>
`;
  return { html, count };
}

// Handled elsewhere (links, assignments) or never containing files (labels)
const HANDLED_MODULES = new Set(["label", "url", "assign"]);

/** Module types not saved in this run, e.g. Map {forum: 1, page: 2}; pages count only without saveHtml. */
function countOtherModules(sections, saveHtml = false) {
  const counts = new Map();
  for (const section of sections) {
    for (const module of section.modules ?? []) {
      if (MODULES_WITH_FILES.has(module.modname) || HANDLED_MODULES.has(module.modname)) continue;
      if (saveHtml && module.modname === "page") continue;
      counts.set(module.modname, (counts.get(module.modname) ?? 0) + 1);
    }
  }
  return counts;
}

/** 'url 11, page 2', most common first. */
function describeCounts(counts) {
  return [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} ${n}`).join(", ");
}

/** Merge the manifest file on disk with `known` and return the text to write.
 * Re-reading first means two runs at the same time cannot remove each other's lines. */
function mergedManifest(textOnDisk, known) {
  const text = textOnDisk || MANIFEST_HEADER + "\n";
  const onDisk = parseManifest(text);
  const missing = [...known].filter((line) => !onDisk.has(line));
  return (text.endsWith("\n") ? text : text + "\n") + missing.map((l) => l + "\n").join("");
}

/** '12 (dta 8, csv 3, no extension 1)', most common first. */
function describeTypes(filtered) {
  const entries = [...filtered.entries()].sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((sum, [, n]) => sum + n, 0);
  return `${total} (${entries.map(([ext, n]) => `${ext || "no extension"} ${n}`).join(", ")})`;
}

/** fileurl + token parameter ('?' or '&' depending on the URL). */
function downloadUrl(fileurl, token) {
  return fileurl + (fileurl.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(token);
}

/** Replace the token (and any token=... parameter) in a text before it is shown. */
function maskToken(text, token) {
  let result = String(text);
  if (token) result = result.split(token).join("***");
  return result.replace(/(token=)[^&\s"']+/gi, "$1***");
}

/** Form body 'a=1&b=2' for a POST. */
function formBody(fields) {
  return Object.entries(fields)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");
}

/** The text of the final alert. */
function summaryText(result) {
  const lines = [];
  for (const c of result.courses) {
    if (c.error) {
      lines.push(`${c.name}: ${c.error}`);
    } else if (c.new + c.updated + c.skipped + c.errors === 0) {
      if (c.links) {
        lines.push(`${c.name}: no files, ${c.links} links in ${LINKS_FILE}`);
      } else {
        const other = c.otherModules?.size ? ` (only: ${describeCounts(c.otherModules)})` : "";
        lines.push(`${c.name}: no files${other}`);
      }
    } else {
      lines.push(`${c.name}: ${c.new} new, ${c.updated} updated, ${c.skipped} skipped` +
        (c.errors ? `, ${c.errors} failed` : "") + (c.links ? `; ${c.links} links in ${LINKS_FILE}` : ""));
    }
  }
  if (result.filtered.size) {
    lines.push(`Not downloaded (not a document): ${describeTypes(result.filtered)}`);
  }
  return lines.join("\n\n"); // an empty line between courses: easier to read in the alert
}

// ---------------------------------------------------------------------------
// With files and network, through env = {files, http, sleep, log}
// ---------------------------------------------------------------------------

/** Call a Moodle web service function (POST, token in the body); return the JSON. */
async function callApi(env, token, wsfunction, params = {}) {
  const fields = { wstoken: token, wsfunction, moodlewsrestformat: "json", ...params };
  let response;
  try {
    response = await env.http.postForm(restUrl(env.site ?? DEFAULT_SITE), formBody(fields));
  } catch (error) {
    await env.sleep(RETRY_DELAY_MS); // one retry: Wi-Fi hiccup, slow server
    try {
      response = await env.http.postForm(restUrl(env.site ?? DEFAULT_SITE), formBody(fields));
    } catch (again) {
      throw new UserError(`Could not reach Moodle (${wsfunction}). Check your internet connection.`);
    }
  }
  let result;
  try {
    result = JSON.parse(response.text);
  } catch (error) {
    throw new UserError(`Moodle sent an unexpected answer (${wsfunction}, HTTP ${response.status}).`);
  }
  if (result && typeof result === "object" && "exception" in result) {
    if (result.errorcode === "invalidtoken") {
      throw new TokenExpiredError("Your Moodle login has expired. Run the Moodle Sync shortcut again to log in.");
    }
    throw new UserError(`Moodle error (${result.errorcode ?? "unknown"}).`);
  }
  return result;
}

/** Download one file to dest (one retry); throws Error with a token-free message. */
async function downloadFile(env, token, item, dest) {
  const url = downloadUrl(item.fileurl, token);
  let response;
  try {
    response = await env.http.getData(url);
  } catch (error) {
    await env.sleep(RETRY_DELAY_MS);
    try {
      response = await env.http.getData(url);
    } catch (again) {
      throw new Error("network error, will retry next run");
    }
  }
  if (response.status >= 400) throw new Error(`HTTP ${response.status}`);
  // Moodle answers errors with HTTP 200 and JSON instead of the file
  if ((response.contentType ?? "").startsWith("application/json") && fileType(dest) !== "json") {
    let errorcode = "unknown";
    try {
      errorcode = JSON.parse(response.text()).errorcode ?? "unknown";
    } catch (error) { /* not JSON after all */ }
    if (errorcode === "invalidtoken") {
      throw new TokenExpiredError("Your Moodle login has expired. Run the Moodle Sync shortcut again to log in.");
    }
    throw new Error(`Moodle error (${errorcode})`);
  }
  env.files.writeData(dest, response.data);
}

/** Download new files of the chosen courses; return {courses: [...], filtered: Map}.
 * Only one sync at a time: a second one stops with a message (see LOCK_FILE). */
async function sync(env, options = {}) {
  const { files } = env;
  const now = env.now ? env.now() : Date.now();
  if (files.exists(LOCK_FILE)) {
    const started = Number(files.readString(LOCK_FILE)) || 0;
    if (now - started < LOCK_MAX_AGE_MS) {
      throw new UserError("A sync is already running. Wait until it shows its summary.");
    }
  }
  files.writeString(LOCK_FILE, String(now));
  try {
    return await syncLocked(env, options);
  } finally {
    files.remove(LOCK_FILE);
  }
}

/** Write text (with BOM) only if it changed; return 'new', 'updated' or 'skipped'. */
function writeTextIfChanged(files, path, text) {
  const existed = files.exists(path);
  if (existed && files.readString(path).replace(/^\uFEFF/, "") === text) return "skipped";
  files.writeString(path, BOM + text);
  return existed ? "updated" : "new";
}

/** The course's assignments, or [] with a log line if Moodle refuses (expired token still stops). */
async function loadAssignments(env, token, courseId) {
  try {
    const result = await callApi(env, token, "mod_assign_get_assignments", { "courseids[0]": courseId });
    const course = (result.courses ?? []).find((c) => c.id === courseId);
    return course?.assignments ?? [];
  } catch (error) {
    if (error instanceof TokenExpiredError) throw error;
    env.log(`Could not load assignments (skipping them): ${error.message}`);
    return [];
  }
}

/** The Moodle site and token for API calls; a friendly error before the first login. */
function loadLogin(baseEnv) {
  const { files } = baseEnv;
  const site = files.exists(SITE_FILE) ? normalizeSite(files.readString(SITE_FILE)) : DEFAULT_SITE;
  const token = files.exists(TOKEN_FILE) ? files.readString(TOKEN_FILE).trim() : "";
  if (!token) throw new UserError("No Moodle login yet. Run the Moodle Sync shortcut first.");
  return { env: { ...baseEnv, site }, token };
}

/** Let the user tick courses (ui.pickCourses) and save them to courses.txt; return
 * {download, message}. Nothing ticked keeps the old choice. ui.confirmDownload asks
 * "Download now?" so nobody has to run the shortcut a second time. */
async function chooseCourses(baseEnv, ui) {
  const { env, token } = loadLogin(baseEnv);
  const { files } = env;
  const chosen = files.exists(COURSES_FILE) ? parseCourseIds(files.readString(COURSES_FILE)) : [];
  // with hidden ones: a chosen course hidden on the Dashboard stays in the list
  const all = await callApi(env, token, "core_course_get_enrolled_courses_by_timeline_classification",
    { classification: "allincludinghidden", limit: 0 });
  const rows = pickerRows(all.courses ?? [], chosen);
  if (!rows.length) return { download: false, message: "No courses found in your Moodle account." };
  const ids = await ui.pickCourses(rows);
  if (!ids.length) return { download: false, message: "No courses chosen, nothing changed." };
  files.writeString(COURSES_FILE, coursesFileText(ids));
  return { download: await ui.confirmDownload(ids.length), message: null };
}

/** Entry point: parameter "choose" (the shortcut's "Choose courses") or no courses yet
 * opens the picker; otherwise download. Returns the text for the final alert, or null. */
async function run(env, ui, parameter) {
  const { files } = env;
  const hasCourses = files.exists(COURSES_FILE) && parseCourseIds(files.readString(COURSES_FILE)).length > 0;
  if (parameter === "choose" || !hasCourses) {
    const choice = await chooseCourses(env, ui);
    if (!choice.download) return choice.message;
  }
  return summaryText(await sync(env));
}

async function syncLocked(baseEnv, { docsOnly = true, saveHtml = SAVE_HTML } = {}) {
  const { env, token } = loadLogin(baseEnv);
  const { files } = env;
  const site = env.site;
  const ids = files.exists(COURSES_FILE) ? parseCourseIds(files.readString(COURSES_FILE)) : [];
  if (!ids.length) throw new UserError("No courses chosen yet. Run the shortcut and tap \"Choose courses\".");

  // By id among ALL courses: a chosen course must still sync after it was hidden
  const all = await callApi(env, token, "core_course_get_enrolled_courses_by_timeline_classification",
    { classification: "allincludinghidden", limit: 0 });
  const byId = new Map((all.courses ?? []).map((c) => [c.id, c]));

  const readManifest = () => (files.exists(MANIFEST_FILE) ? files.readString(MANIFEST_FILE) : "");
  const known = parseManifest(readManifest());
  const result = { courses: [], filtered: new Map() };

  for (const id of ids) {
    const course = byId.get(id);
    if (!course) {
      result.courses.push({ name: `Course ${id}`, error: "you are no longer enrolled" });
      continue;
    }
    const name = unescapeHtml(course.fullname);
    const stats = { name, new: 0, updated: 0, skipped: 0, errors: 0 };
    result.courses.push(stats);
    env.log(`=== ${name} ===`);
    try {
      const sections = await callApi(env, token, "core_course_get_contents", { courseid: id });
      for (const section of sections) {
        section.name = unescapeHtml(section.name);
        for (const module of section.modules ?? []) module.name = unescapeHtml(module.name);
      }
      stats.otherModules = countOtherModules(sections, saveHtml);
      if (stats.otherModules.size) env.log(`Not saved (skipped): ${describeCounts(stats.otherModules)}`);
      const courseDir = sanitizeName(name);
      const used = new Set();
      const planned = planDownloads(sections, { docsOnly, filtered: result.filtered, saveHtml, used });
      const assignments = await loadAssignments(env, token, id);
      const { downloads, descriptions } = planAssignments(assignments, sections,
        { docsOnly, filtered: result.filtered, used });
      planned.push(...downloads);
      const embedded = planEmbedded(sections, { docsOnly, filtered: result.filtered, used, site });
      planned.push(...embedded.downloads);
      for (const { item, path } of planned) {
        const line = manifestLine(item);
        if (line && known.has(line)) {
          stats.skipped += 1;
          continue;
        }
        const dest = `${courseDir}/${path}`;
        const existed = files.exists(dest);
        try {
          await downloadFile(env, token, item, dest);
        } catch (error) {
          if (error instanceof TokenExpiredError) throw error;
          stats.errors += 1;
          env.log(`Failed (${maskToken(error.message, token)}): ${path}`);
          continue;
        }
        if (existed) stats.updated += 1;
        else stats.new += 1;
        env.log(`${existed ? "Updated" : "New"}: ${path}`);
        if (line) {
          known.add(line);
          // after each file, so an interrupted run keeps what it downloaded
          files.writeString(MANIFEST_FILE, mergedManifest(readManifest(), known));
        }
      }
      for (const { path, html } of saveHtml ? descriptions : []) {
        const status = writeTextIfChanged(files, `${courseDir}/${path}`, html);
        stats[status] += 1;
        if (status !== "skipped") env.log(`${status === "new" ? "New" : "Updated"}: ${path}`);
      }
      // Links.html: always, even without saveHtml; not counted as a downloaded file
      const links = buildLinksPage(name, sections, embedded.external);
      if (links) {
        stats.links = links.count;
        const status = writeTextIfChanged(files, `${courseDir}/${LINKS_FILE}`, links.html);
        env.log(`${LINKS_FILE}: ${links.count} links (${status})`);
      }
    } catch (error) {
      if (error instanceof TokenExpiredError) throw error;
      stats.error = error instanceof UserError ? error.message : "could not sync this course";
      env.log(`${name}: ${maskToken(error.message, token)}`);
    }
  }
  return result;
}

// ---------------------------------------------------------------------------
// Scriptable: real files and network
// ---------------------------------------------------------------------------

function scriptableEnv() {
  const fm = FileManager.local();
  if (!fm.bookmarkExists(BOOKMARK)) {
    throw new UserError(
      "Scriptable has no access to the Moodle folder yet. In Scriptable: Settings -> File Bookmarks -> + -> " +
      "Pick Folder -> On My iPad/Moodle, and name the bookmark \"Moodle\"."
    );
  }
  const root = fm.bookmarkedPath(BOOKMARK);
  const full = (path) => fm.joinPath(root, path);
  const ensureParent = (path) => {
    const parent = full(path).split("/").slice(0, -1).join("/");
    if (!fm.fileExists(parent)) fm.createDirectory(parent, true);
  };
  return {
    files: {
      exists: (path) => fm.fileExists(full(path)),
      readString: (path) => fm.readString(full(path)),
      writeString: (path, text) => { ensureParent(path); fm.writeString(full(path), text); },
      writeData: (path, data) => { ensureParent(path); fm.write(full(path), data); },
      remove: (path) => { if (fm.fileExists(full(path))) fm.remove(full(path)); },
    },
    http: {
      async postForm(url, body) {
        const request = new Request(url);
        request.method = "POST";
        request.headers = { "Content-Type": "application/x-www-form-urlencoded" };
        request.body = body;
        request.timeoutInterval = 60;
        const text = await request.loadString();
        return { status: request.response.statusCode, text };
      },
      async getData(url) {
        const request = new Request(url);
        request.timeoutInterval = 120;
        const data = await request.load();
        const headers = request.response.headers ?? {};
        const contentType = headers["Content-Type"] ?? headers["content-type"] ?? "";
        return { status: request.response.statusCode, contentType, data, text: () => data.toRawString() };
      },
    },
    sleep: (ms) => new Promise((resolve) => Timer.schedule(ms, false, resolve)),
    log: (text) => console.log(text),
  };
}

/** The text the shortcut passed ("choose" for "Choose courses"), lower case, or "".
 * The old Run Script action fills args.shortcutParameter; the newer "Run saved script"
 * action with Input Type = Text may deliver it as args.plainTexts, so both are read. */
function parameterFromArgs(a) {
  const candidates = [a?.shortcutParameter, ...(Array.isArray(a?.plainTexts) ? a.plainTexts : [])].flat();
  const text = candidates.find((c) => (typeof c === "string" || typeof c === "number") && String(c).trim());
  return text === undefined ? "" : String(text).trim().toLowerCase();
}

/** The course list and the "Download now?" question on the iPad (see run()). */
function scriptableUi() {
  return {
    async pickCourses(rows) {
      const checked = new Set(rows.filter((r) => r.checked).map((r) => r.id));
      const table = new UITable();
      table.showSeparators = true;
      const render = () => {
        table.removeAllRows();
        const header = new UITableRow();
        header.isHeader = true;
        header.dismissOnSelect = false;
        header.addText("Tick your courses, then tap Done");
        table.addRow(header);
        // Scriptable only shows an X; a real "Done" row closes the list the same way
        const done = new UITableRow();
        done.dismissOnSelect = true;
        done.onSelect = () => {}; // Scriptable makes a row tappable only when it has onSelect
        const doneCell = done.addText("Done");
        doneCell.titleColor = Color.blue();
        doneCell.titleFont = Font.boldSystemFont(17);
        table.addRow(done);
        const allChecked = checked.size === rows.length;
        const toggleAll = new UITableRow();
        toggleAll.dismissOnSelect = false;
        toggleAll.addText(allChecked ? "Select none" : "Select all").titleColor = Color.blue();
        toggleAll.onSelect = () => {
          if (allChecked) checked.clear();
          else rows.forEach((r) => checked.add(r.id));
          render();
        };
        table.addRow(toggleAll);
        for (const r of rows) {
          const row = new UITableRow();
          row.height = r.subtitle ? 60 : 44;
          row.dismissOnSelect = false;
          row.addText(checked.has(r.id) ? "\u2713" : "\u25CB").widthWeight = 8;
          const text = r.subtitle ? row.addText(r.name, r.subtitle) : row.addText(r.name);
          text.widthWeight = 92;
          text.subtitleColor = Color.gray();
          row.onSelect = () => {
            if (checked.has(r.id)) checked.delete(r.id);
            else checked.add(r.id);
            render();
          };
          table.addRow(row);
        }
        table.reload();
      };
      render();
      await table.present(false); // resolves when the user taps Done
      return rows.filter((r) => checked.has(r.id)).map((r) => r.id);
    },
    async confirmDownload(count) {
      const alert = new Alert();
      alert.title = "Moodle Sync";
      alert.message = `${count} course${count === 1 ? "" : "s"} saved. Download now?`;
      alert.addAction("Download now");
      alert.addCancelAction("Later");
      return (await alert.present()) === 0;
    },
  };
}

async function runInScriptable() {
  let message;
  let env;
  // "Choose courses" in the shortcut passes "choose"; run in the app: none
  const parameter = parameterFromArgs(typeof args !== "undefined" ? args : undefined);
  try {
    env = scriptableEnv();
    message = await run(env, scriptableUi(), parameter);
  } catch (error) {
    if (error instanceof TokenExpiredError && env) env.files.remove(TOKEN_FILE); // next shortcut run logs in again
    message = error instanceof UserError ? error.message : "Unexpected error: " + maskToken(error.message ?? error, "");
  }
  if (message !== null) {
    console.log(message);
    const alert = new Alert();
    alert.title = "Moodle Sync";
    alert.message = message;
    alert.addAction("OK");
    await alert.present();
  }
  Script.setShortcutOutput(message ?? "");
  Script.complete();
}

if (typeof FileManager !== "undefined" && typeof Request !== "undefined") {
  runInScriptable();
} else if (typeof module !== "undefined") {
  module.exports = {
    unescapeHtml, sanitizeName, sectionFolderName, uniquePath, withSubfolders, fileType, isDocument,
    withoutSecrets, manifestLine, parseManifest, parseCourseIds, planDownloads, describeTypes,
    countOtherModules, describeCounts, mergedManifest, LOCK_FILE, planAssignments, buildLinksPage,
    writeTextIfChanged, SAVE_HTML, extractLinks, embeddedFileItem, planEmbedded, MOODLE_URL,
    downloadUrl, maskToken, formBody, summaryText, callApi, sync, UserError, TokenExpiredError,
    TOKEN_FILE, COURSES_FILE, MANIFEST_FILE, REST_URL, SITE_FILE, DEFAULT_SITE, normalizeSite,
    coursesFileText, semesterLabel, pickerRows, chooseCourses, run, parameterFromArgs,
  };
}
