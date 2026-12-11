// Moodle Sync — Scriptable script for the iPad (stage 2 of moodle-ipad-downloader).
//
// Downloads the courses chosen in the "Moodle Sync" shortcut into the Files app:
//   On My iPad/Moodle/<Course>/<NN Section>/<Folder>/<file>
// The shortcut does the login (it writes Moodle/_settings/token.txt) and the course
// choice (Moodle/_settings/courses.txt, one course id per line); its "Download" button
// runs this script. The logic mirrors the Python version (downloader.py):
// - only 'resource' and 'folder' files (pages, assignments and links come later);
// - documents only (DOCUMENT_EXTENSIONS); other files are counted, not downloaded;
// - manifest Moodle/_settings/manifest.txt, one "timemodified fileurl" line per file:
//   a listed file is not downloaded again, even after it was deleted (GoodNotes import).
//
// Security: the token is read from the file and never shown. API calls send it in the
// POST body; file downloads (webservice/pluginfile.php) need it as a URL parameter, so
// error texts are masked before they are shown.
//
// Setup in Scriptable: Settings -> File Bookmarks -> + -> Pick Folder -> On My iPad/Moodle,
// name it "Moodle". In the shortcut: Run Script "Moodle Sync" with "Run In App" on.
//
// The file also runs under Node.js for the tests (scriptable/moodle_sync.test.js):
// everything that touches files or the network goes through an `env` object.

const MOODLE_URL = "https://moodle.hu-berlin.de";
const REST_URL = MOODLE_URL + "/webservice/rest/server.php";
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

/**
 * Every file to download as {item, path} (path relative to the course folder).
 * Only resource and folder modules for now. With docsOnly, other files are counted per
 * extension in `filtered` (a Map); their path is reserved anyway, so names stay stable.
 */
function planDownloads(sections, { docsOnly = true, filtered = new Map() } = {}) {
  const planned = [];
  const used = new Set();
  for (const section of sections) {
    const sectionDir = sectionFolderName(section);
    for (const module of section.modules ?? []) {
      if (!MODULES_WITH_FILES.has(module.modname)) continue;
      for (const item of module.contents ?? []) {
        if (item.type !== "file") continue;
        let folder = sectionDir;
        if (module.modname === "folder") {
          folder = withSubfolders(`${sectionDir}/${sanitizeName(module.name)}`, item.filepath);
        }
        const path = uniquePath(`${folder}/${sanitizeName(item.filename)}`, used);
        if (docsOnly && !isDocument(item.filename)) {
          const type = fileType(item.filename);
          filtered.set(type, (filtered.get(type) ?? 0) + 1);
          continue;
        }
        planned.push({ item, path });
      }
    }
  }
  return planned;
}

/** Module types without downloadable files in this version, e.g. Map {url: 11, page: 2}. */
function countOtherModules(sections) {
  const counts = new Map();
  for (const section of sections) {
    for (const module of section.modules ?? []) {
      if (MODULES_WITH_FILES.has(module.modname) || module.modname === "label") continue;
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
      const other = c.otherModules?.size ? ` (only: ${describeCounts(c.otherModules)})` : "";
      lines.push(`${c.name}: no files${other}`);
    } else {
      lines.push(`${c.name}: ${c.new} new, ${c.updated} updated, ${c.skipped} skipped` +
        (c.errors ? `, ${c.errors} failed` : ""));
    }
  }
  if (result.filtered.size) {
    lines.push("", `Not downloaded (not a document): ${describeTypes(result.filtered)}`);
  }
  return lines.join("\n");
}

// ---------------------------------------------------------------------------
// With files and network, through env = {files, http, sleep, log}
// ---------------------------------------------------------------------------

/** Call a Moodle web service function (POST, token in the body); return the JSON. */
async function callApi(env, token, wsfunction, params = {}) {
  const fields = { wstoken: token, wsfunction, moodlewsrestformat: "json", ...params };
  let response;
  try {
    response = await env.http.postForm(REST_URL, formBody(fields));
  } catch (error) {
    await env.sleep(RETRY_DELAY_MS); // one retry: Wi-Fi hiccup, slow server
    try {
      response = await env.http.postForm(REST_URL, formBody(fields));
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

async function syncLocked(env, { docsOnly = true } = {}) {
  const { files } = env;
  const token = files.exists(TOKEN_FILE) ? files.readString(TOKEN_FILE).trim() : "";
  if (!token) throw new UserError("No Moodle login yet. Run the Moodle Sync shortcut first.");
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
      stats.otherModules = countOtherModules(sections);
      if (stats.otherModules.size) env.log(`Not supported yet (skipped): ${describeCounts(stats.otherModules)}`);
      const courseDir = sanitizeName(name);
      for (const { item, path } of planDownloads(sections, { docsOnly, filtered: result.filtered })) {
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

async function runInScriptable() {
  let message;
  try {
    const env = scriptableEnv();
    try {
      message = summaryText(await sync(env));
    } catch (error) {
      if (error instanceof TokenExpiredError) env.files.remove(TOKEN_FILE); // next shortcut run logs in again
      throw error;
    }
  } catch (error) {
    message = error instanceof UserError ? error.message : "Unexpected error: " + maskToken(error.message ?? error, "");
  }
  console.log(message);
  const alert = new Alert();
  alert.title = "Moodle Sync";
  alert.message = message;
  alert.addAction("OK");
  await alert.present();
  Script.setShortcutOutput(message);
  Script.complete();
}

if (typeof FileManager !== "undefined" && typeof Request !== "undefined") {
  runInScriptable();
} else if (typeof module !== "undefined") {
  module.exports = {
    unescapeHtml, sanitizeName, sectionFolderName, uniquePath, withSubfolders, fileType, isDocument,
    withoutSecrets, manifestLine, parseManifest, parseCourseIds, planDownloads, describeTypes,
    countOtherModules, describeCounts, mergedManifest, LOCK_FILE,
    downloadUrl, maskToken, formBody, summaryText, callApi, sync, UserError, TokenExpiredError,
    TOKEN_FILE, COURSES_FILE, MANIFEST_FILE, REST_URL,
  };
}
