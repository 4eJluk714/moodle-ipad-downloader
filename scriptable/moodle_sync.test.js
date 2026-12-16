// Tests for MoodleSync.js under Node.js (no Scriptable, no network): run with
//   node --test scriptable/
// Pure functions are tested directly; sync() runs against an in-memory file system and
// a fake Moodle that checks where the token is sent.
const test = require("node:test");
const assert = require("node:assert/strict");
const m = require("./MoodleSync.js");

const FAKE_TOKEN = "FAKE_TOKEN_123";
const MTIME = 1760000000;
const BASE = "https://moodle.example/webservice/pluginfile.php/7/mod_resource/content/1/";

// --- pure functions: same cases as the Python tests ---------------------------

test("sanitizeName replaces invalid characters and collapses spaces", () => {
  assert.equal(m.sanitizeName('a/b:c*d?"e<f>g|h'), "a_b_c_d__e_f_g_h");
  assert.equal(m.sanitizeName("  Folie \t 1 . "), "Folie 1");
  assert.equal(m.sanitizeName("Übung 🎉.pdf"), "Übung 🎉.pdf");
  assert.equal(m.sanitizeName(""), "_");
});

test("sanitizeName shortens long names but keeps the extension", () => {
  const name = m.sanitizeName("x".repeat(100) + ".pdf");
  assert.equal(name.length, 80);
  assert.ok(name.endsWith(".pdf"));
  assert.equal(m.sanitizeName("y".repeat(100)).length, 80);
});

test("unescapeHtml decodes entities and trims", () => {
  assert.equal(m.unescapeHtml(" Python for ML &amp; AI "), "Python for ML & AI");
  assert.equal(m.unescapeHtml("&#252;bung &lt;1&gt; &#x41;"), "übung <1> A");
  assert.equal(m.unescapeHtml("&unknown;"), "&unknown;");
});

test("sectionFolderName pads the number", () => {
  assert.equal(m.sectionFolderName({ section: 3, name: "Übungen: Blätter" }), "03 Übungen_ Blätter");
  assert.equal(m.sectionFolderName({ section: 12, name: "" }), "12 Section");
});

test("uniquePath numbers duplicates case-insensitively", () => {
  const used = new Set();
  assert.equal(m.uniquePath("a/Blatt.pdf", used), "a/Blatt.pdf");
  assert.equal(m.uniquePath("a/blatt.pdf", used), "a/blatt (2).pdf");
  assert.equal(m.uniquePath("a/BLATT.pdf", used), "a/BLATT (3).pdf");
  assert.equal(m.uniquePath("a.b/Abgabe", used), "a.b/Abgabe");
  assert.equal(m.uniquePath("a.b/abgabe", used), "a.b/abgabe (2)");
});

test("isDocument and fileType", () => {
  assert.ok(m.isDocument("Folie 1.PDF") && m.isDocument("x.pptx"));
  assert.ok(!m.isDocument("daten.dta") && !m.isDocument("README") && !m.isDocument("a.zip"));
  assert.equal(m.fileType("archive.tar.gz"), "gz");
});

test("withoutSecrets removes token parameters only", () => {
  assert.equal(m.withoutSecrets(`${BASE}a.pdf?forcedownload=1&token=${FAKE_TOKEN}`), `${BASE}a.pdf?forcedownload=1`);
  assert.equal(m.withoutSecrets(`${BASE}a.pdf?token=x`), `${BASE}a.pdf`);
  assert.equal(m.withoutSecrets(`${BASE}a.pdf`), `${BASE}a.pdf`);
});

test("manifestLine has the same format as the Python version", () => {
  assert.equal(m.manifestLine({ timemodified: MTIME, fileurl: BASE + "a.pdf" }), `${MTIME} ${BASE}a.pdf`);
  assert.equal(m.manifestLine({ fileurl: BASE + "a.pdf" }), null);
});

test("parseManifest and parseCourseIds ignore comments and junk", () => {
  assert.deepEqual([...m.parseManifest("# head\r\n1 x\n\n2 y\n")], ["1 x", "2 y"]);
  assert.deepEqual(m.parseCourseIds("12\r\n 34 \n\nabc\n"), [12, 34]);
});

test("downloadUrl and maskToken", () => {
  assert.equal(m.downloadUrl(BASE + "a.pdf", "T"), BASE + "a.pdf?token=T");
  assert.equal(m.downloadUrl(BASE + "a.pdf?forcedownload=1", "T"), BASE + "a.pdf?forcedownload=1&token=T");
  assert.equal(m.maskToken(`failed ${BASE}a.pdf?token=${FAKE_TOKEN}`, FAKE_TOKEN), `failed ${BASE}a.pdf?token=***`);
  assert.equal(m.maskToken("x?token=abc123 y", ""), "x?token=*** y");
});

const file = (name, extra = {}) => ({ type: "file", filename: name, filepath: "/", filesize: 5,
  timemodified: MTIME, fileurl: BASE + name, ...extra });

const SECTIONS = [
  { section: 0, name: "Allgemeines", modules: [
    { modname: "resource", name: "Folien", contents: [file("folie1.pdf")] },
    { modname: "url", name: "Zoom", contents: [{ type: "url", fileurl: "https://zoom.example" }] },
    { modname: "page", name: "Info", contents: [file("index.html")] },
  ] },
  { section: 1, name: "Übungen", modules: [
    { modname: "folder", name: "Blätter", contents: [
      file("blatt1.pdf"), file("daten.dta"), file("lösung.pdf", { filepath: "/Sub/" }),
    ] },
    { modname: "resource", name: "Not published yet" },
  ] },
];

test("planDownloads: resource and folder files, documents only, filtered counted", () => {
  const filtered = new Map();
  const planned = m.planDownloads(SECTIONS, { filtered });
  assert.deepEqual(planned.map((p) => p.path), [
    "00 Allgemeines/folie1.pdf",
    "01 Übungen/Blätter/blatt1.pdf",
    "01 Übungen/Blätter/Sub/lösung.pdf",
  ]);
  assert.deepEqual([...filtered], [["dta", 1]]);
  assert.equal(m.planDownloads(SECTIONS, { docsOnly: false }).length, 4);
});

test("describeTypes: most common first", () => {
  assert.equal(m.describeTypes(new Map([["csv", 3], ["dta", 8], ["", 1]])), "12 (dta 8, csv 3, no extension 1)");
});

// --- sync() against a fake Moodle ------------------------------------------------

const COURSE_LIST = [{ id: 5, fullname: "Ökonometrie &amp; Daten " }, { id: 6, fullname: "Statistik" }];

function fakeEnv({ token = FAKE_TOKEN, courses = "5\n", sections = SECTIONS, expired = false, assignments = null,
  courseList = COURSE_LIST } = {}) {
  const store = new Map();
  if (token) store.set(m.TOKEN_FILE, token + "\n");
  if (courses !== null) store.set(m.COURSES_FILE, courses);
  const env = {
    store, gets: [], posts: [], violations: [], logs: [], failOnce: new Set(),
    files: {
      exists: (p) => store.has(p),
      readString: (p) => store.get(p),
      writeString: (p, t) => store.set(p, t),
      writeData: (p, d) => store.set(p, d),
      remove: (p) => store.delete(p),
    },
    http: {
      async postForm(url, body) {
        const fields = Object.fromEntries(new URLSearchParams(body));
        env.posts.push(fields.wsfunction);
        if (url !== (env.expectedRest ?? m.REST_URL) || url.includes(FAKE_TOKEN) || fields.wstoken !== FAKE_TOKEN) {
          env.violations.push("API call without token in the POST body");
        }
        if (expired) return { status: 200, text: JSON.stringify({ exception: "x", errorcode: "invalidtoken" }) };
        const answers = {
          core_course_get_enrolled_courses_by_timeline_classification: { courses: structuredClone(courseList) },
          core_course_get_contents: structuredClone(sections),
        };
        if (assignments) {
          if (fields.wsfunction === "mod_assign_get_assignments" && fields["courseids[0]"] !== "5") {
            env.violations.push("assignments without courseids[0]");
          }
          answers.mod_assign_get_assignments = { courses: [{ id: 5, assignments }] };
        }
        return { status: 200, text: JSON.stringify(answers[fields.wsfunction] ?? { exception: "x", errorcode: "nofunc" }) };
      },
      async getData(url) {
        env.gets.push(url);
        if (!url.includes(`token=${FAKE_TOKEN}`)) env.violations.push("download without token parameter");
        const name = decodeURIComponent(url.split("/").pop().split("?")[0]);
        if (env.failOnce.has(name)) {
          env.failOnce.delete(name);
          throw new Error(`timeout ${url}`); // contains the token, like real errors
        }
        return { status: 200, contentType: "application/pdf", data: `data of ${name}`, text: () => "" };
      },
    },
    sleep: async () => {},
    log: (t) => env.logs.push(t),
  };
  return env;
}

const COURSE = "Ökonometrie & Daten";

test("first sync downloads documents into Course/NN Section/Folder and writes the manifest", async () => {
  const env = fakeEnv();
  const result = await m.sync(env);
  assert.deepEqual(env.violations, []);
  assert.equal(env.gets.length, 3);
  assert.equal(env.store.get(`${COURSE}/01 Übungen/Blätter/Sub/lösung.pdf`), "data of lösung.pdf");
  assert.ok(!env.store.has(`${COURSE}/01 Übungen/Blätter/daten.dta`));
  const manifest = env.store.get(m.MANIFEST_FILE);
  assert.ok(manifest.startsWith("# "));
  assert.equal([...m.parseManifest(manifest)].length, 3);
  assert.ok(!manifest.includes(FAKE_TOKEN));
  assert.equal(result.courses[0].new, 3);
  const summary = m.summaryText(result);
  assert.match(summary, /Ökonometrie & Daten: 3 new, 0 updated, 0 skipped/);
  assert.match(summary, /Not downloaded \(not a document\): 1 \(dta 1\)/);
  assert.ok(!env.logs.join("\n").includes(FAKE_TOKEN));
});

test("second sync downloads nothing, deleted files stay deleted", async () => {
  const env = fakeEnv();
  await m.sync(env);
  env.store.delete(`${COURSE}/00 Allgemeines/folie1.pdf`);
  env.gets.length = 0;
  const result = await m.sync(env);
  assert.equal(env.gets.length, 0);
  assert.equal(result.courses[0].skipped, 3);
});

test("a file changed on Moodle is downloaded again and counted as updated", async () => {
  const env = fakeEnv();
  await m.sync(env);
  const changed = structuredClone(SECTIONS);
  changed[0].modules[0].contents[0].timemodified = MTIME + 3600;
  const env2 = fakeEnv({ sections: changed });
  env2.store = env.store; // same iPad
  Object.assign(env2.files, {
    exists: (p) => env.store.has(p), readString: (p) => env.store.get(p),
    writeString: (p, t) => env.store.set(p, t), writeData: (p, d) => env.store.set(p, d),
  });
  const result = await m.sync(env2);
  assert.equal(env2.gets.length, 1);
  assert.equal(result.courses[0].updated, 1);
});

test("one retry after a network error; the error text never contains the token", async () => {
  const env = fakeEnv();
  env.failOnce.add("folie1.pdf");
  const result = await m.sync(env);
  assert.equal(result.courses[0].new, 3);
  assert.equal(result.courses[0].errors, 0);
});

test("a file that fails twice is counted, logged without token and retried next run", async () => {
  const env = fakeEnv();
  const original = env.http.getData;
  env.http.getData = async (url) => {
    if (url.includes("blatt1.pdf")) throw new Error(`failed ${url}`);
    return original(url);
  };
  const result = await m.sync(env);
  assert.equal(result.courses[0].errors, 1);
  assert.ok(!env.logs.join("\n").includes(FAKE_TOKEN));
  assert.ok(![...m.parseManifest(env.store.get(m.MANIFEST_FILE))].some((l) => l.includes("blatt1.pdf")));
});

test("friendly errors: no login, no courses, expired token, unknown course", async () => {
  await assert.rejects(m.sync(fakeEnv({ token: "" })), /Run the Moodle Sync shortcut first/);
  await assert.rejects(m.sync(fakeEnv({ courses: null })), /Choose courses/);
  await assert.rejects(m.sync(fakeEnv({ expired: true })), (e) => e instanceof m.TokenExpiredError);
  const result = await m.sync(fakeEnv({ courses: "999\n5\n" }));
  assert.equal(result.courses[0].error, "you are no longer enrolled");
  assert.equal(result.courses[1].new, 3);
});

// --- one sync at a time, merged manifest, unsupported modules ------------------

test("a second sync while one is running stops with a message; the lock is removed afterwards", async () => {
  const env = fakeEnv();
  env.now = () => 1_000_000;
  env.store.set(m.LOCK_FILE, String(1_000_000 - 60_000)); // started a minute ago
  await assert.rejects(m.sync(env), /already running/);
  assert.equal(env.gets.length, 0);

  env.store.set(m.LOCK_FILE, String(1_000_000 - 60 * 60_000)); // an hour ago: left over from a crash
  await m.sync(env);
  assert.equal(env.gets.length, 3);
  assert.ok(!env.store.has(m.LOCK_FILE));
});

test("the lock is removed even when the sync fails", async () => {
  const env = fakeEnv({ expired: true });
  await assert.rejects(m.sync(env));
  assert.ok(!env.store.has(m.LOCK_FILE));
});

test("mergedManifest keeps lines another run wrote in the meantime", () => {
  const disk = "# header\n1 a\n2 other-run\n";
  const merged = m.mergedManifest(disk, new Set(["1 a", "3 mine"]));
  assert.deepEqual([...m.parseManifest(merged)].sort(), ["1 a", "2 other-run", "3 mine"]);
  assert.ok(m.mergedManifest("", new Set(["1 a"])).startsWith("# "));
});

test("manifest lines written by someone else during the sync survive", async () => {
  const env = fakeEnv();
  const original = env.http.getData;
  env.http.getData = async (url) => {
    const current = env.store.get(m.MANIFEST_FILE) ?? "";
    env.store.set(m.MANIFEST_FILE, current + "9 https://other.example/x.pdf\n");
    return original(url);
  };
  await m.sync(env);
  const lines = m.parseManifest(env.store.get(m.MANIFEST_FILE));
  assert.ok(lines.has("9 https://other.example/x.pdf"));
  assert.ok(lines.has(`${MTIME} ${BASE}folie1.pdf`));
});

test("a course made of links says so instead of '0 new'", async () => {
  const links = [{ section: 0, name: "Material", modules: [
    { modname: "url", name: "GitHub", contents: [{ type: "url", fileurl: "https://github.example" }] },
    { modname: "url", name: "Skript", contents: [{ type: "url", fileurl: "https://skript.example" }] },
    { modname: "page", name: "Info", contents: [file("index.html")] },
    { modname: "label", name: "Willkommen" },
  ] }];
  const env = fakeEnv({ sections: links });
  const result = await m.sync(env);
  assert.equal(m.summaryText(result), "Ökonometrie & Daten: no files, 2 links in Links.html");
  assert.ok(env.logs.some((l) => l === "Not saved (skipped): page 1"));
  assert.ok(env.store.get(`${COURSE}/Links.html`).includes("https://github.example"));
});

test("a course with neither files nor links lists what it has", async () => {
  const only = [{ section: 0, name: "X", modules: [
    { modname: "forum", name: "News" }, { modname: "page", name: "Info", contents: [file("index.html")] },
  ] }];
  const result = await m.sync(fakeEnv({ sections: only }));
  assert.equal(m.summaryText(result), "Ökonometrie & Daten: no files (only: forum 1, page 1)");
});

// --- step 2.6: assignments, pages, Links.html --------------------------------

const ASSIGN_SECTIONS = [
  { section: 0, name: "Allgemeines", modules: [
    { id: 10, modname: "resource", name: "Folien", contents: [file("folie1.pdf")] },
    { id: 11, modname: "url", name: "Zoom <Vorlesung>", contents: [{ type: "url", fileurl: "https://zoom.example/j/1?pwd=a&b=c" }] },
    { id: 12, modname: "page", name: "Infos", contents: [file("index.html"), file("bild.png")] },
  ] },
  { section: 3, name: "Abgaben", modules: [{ id: 7, modname: "assign", name: "Blatt 1" }] },
];
const ASSIGNMENTS = [
  { cmid: 7, name: "Blatt 1", intro: "<p>bis Freitag</p>", introattachments: [file("aufgabe.pdf"), file("daten.csv")] },
  { cmid: 8, name: "Hidden", intro: "", introattachments: [file("x.pdf")] },   // not in the contents
  { cmid: 7, name: "Leer", intro: "", introattachments: [] },                    // no attachments
];

test("planAssignments: section from cmid, documents only, hidden and empty ones skipped", () => {
  const filtered = new Map();
  const { downloads, descriptions } = m.planAssignments(ASSIGNMENTS, ASSIGN_SECTIONS, { filtered });
  assert.deepEqual(downloads.map((d) => d.path), ["03 Abgaben/Blatt 1/aufgabe.pdf"]);
  assert.deepEqual(descriptions.map((d) => d.path), ["03 Abgaben/Blatt 1/description.html"]);
  assert.deepEqual([...filtered], [["csv", 1]]);
});

test("planDownloads with saveHtml: page as <name>.html plus <name>_files", () => {
  const paths = m.planDownloads(ASSIGN_SECTIONS, { saveHtml: true }).map((p) => p.path);
  assert.deepEqual(paths, ["00 Allgemeines/folie1.pdf", "00 Allgemeines/Infos.html", "00 Allgemeines/Infos_files/bild.png"]);
  assert.deepEqual(m.planDownloads(ASSIGN_SECTIONS).map((p) => p.path), ["00 Allgemeines/folie1.pdf"]);
});

test("buildLinksPage: same page as Python, escaped, token removed", () => {
  const { html, count } = m.buildLinksPage("Mikro & Makro", [
    ...ASSIGN_SECTIONS,
    { section: 4, name: "", modules: [{ modname: "url", name: "Moodle", contents: [
      { type: "url", fileurl: `https://moodle.example/x.php?id=5&token=${FAKE_TOKEN}` }] }] },
  ]);
  assert.equal(count, 2);
  assert.ok(html.includes("<title>Links: Mikro &amp; Makro</title>"));
  assert.ok(html.includes('<a href="https://zoom.example/j/1?pwd=a&amp;b=c">Zoom &lt;Vorlesung&gt;</a>'));
  assert.ok(html.includes("<h2>Section 4</h2>"));
  assert.ok(!html.includes(FAKE_TOKEN) && html.includes("x.php?id=5"));
  assert.equal(m.buildLinksPage("Kurs", [{ section: 0, name: "A", modules: [] }]), null);
});

test("sync: assignment attachments downloaded, Links.html written once with BOM", async () => {
  const env = fakeEnv({ sections: ASSIGN_SECTIONS, assignments: ASSIGNMENTS });
  const result = await m.sync(env);
  assert.deepEqual(env.violations, []);
  assert.equal(env.store.get(`${COURSE}/03 Abgaben/Blatt 1/aufgabe.pdf`), "data of aufgabe.pdf");
  assert.ok(!env.store.has(`${COURSE}/03 Abgaben/Blatt 1/description.html`)); // SAVE_HTML is off
  assert.ok(!env.store.has(`${COURSE}/00 Allgemeines/Infos.html`));
  const links = env.store.get(`${COURSE}/Links.html`);
  assert.ok(links.startsWith("﻿<!DOCTYPE html>"));
  assert.equal(result.courses[0].new, 2);
  assert.match(m.summaryText(result), /2 new, 0 updated, 0 skipped; 1 links in Links.html/);
  assert.match(m.summaryText(result), /csv 1/);

  env.logs.length = 0;
  await m.sync(env);
  assert.ok(env.logs.includes("Links.html: 1 links (skipped)"));
});

test("sync with saveHtml: pages and descriptions are saved, descriptions only when changed", async () => {
  const env = fakeEnv({ sections: ASSIGN_SECTIONS, assignments: ASSIGNMENTS });
  const first = await m.sync(env, { saveHtml: true });
  assert.equal(env.store.get(`${COURSE}/03 Abgaben/Blatt 1/description.html`), "﻿<p>bis Freitag</p>");
  assert.equal(env.store.get(`${COURSE}/00 Allgemeines/Infos.html`), "data of index.html");
  assert.equal(first.courses[0].new, 5); // folie1, Infos.html, bild.png, aufgabe.pdf, description
  const second = await m.sync(env, { saveHtml: true });
  assert.equal(second.courses[0].skipped, 5);
});

test("SAVE_HTML is off by default, like on the PC", () => {
  assert.equal(m.SAVE_HTML, false);
});

test("an assignment error does not stop the course", async () => {
  const env = fakeEnv({ sections: ASSIGN_SECTIONS }); // no assignments answer -> Moodle error
  const result = await m.sync(env);
  assert.equal(result.courses[0].new, 1);
  assert.ok(env.logs.some((l) => l.startsWith("Could not load assignments")));
});

// --- files linked inside section texts (Statistical Inference case) ----------

const HU = m.MOODLE_URL;
const CHAPTER1 = `${HU}/pluginfile.php/7186089/course/section/1409193/Chapter1_StatInf1.pdf?time=1789463590579`;

test("extractLinks reads href and text, skips mailto and relative links", () => {
  const html = `<table><tr><td><a href="${CHAPTER1.replace(/&/g, "&amp;")}"><b>Chapter 1</b></a></td>
    <td><a class="x" href='https://terrytao.example/blog'>Terence  Tao</a> <a href="mailto:a@b.de">mail</a>
    <a href="/local/x">rel</a></td></tr></table>`;
  assert.deepEqual(m.extractLinks(html), [
    { href: CHAPTER1, text: "Chapter 1" },
    { href: "https://terrytao.example/blog", text: "Terence Tao" },
  ]);
});

test("embeddedFileItem: Moodle file via webservice/pluginfile.php, time as timemodified", () => {
  const item = m.embeddedFileItem(CHAPTER1);
  assert.equal(item.filename, "Chapter1_StatInf1.pdf");
  assert.equal(item.fileurl, `${HU}/webservice/pluginfile.php/7186089/course/section/1409193/Chapter1_StatInf1.pdf?time=1789463590579`);
  assert.equal(item.timemodified, 1789463590);
  const ws = m.embeddedFileItem(`${HU}/webservice/pluginfile.php/1/course/section/2/R%20code%201.R`);
  assert.equal(ws.fileurl, `${HU}/webservice/pluginfile.php/1/course/section/2/R%20code%201.R`);
  assert.equal(ws.filename, "R code 1.R");
  assert.equal(ws.timemodified, 1); // no time: download once
  assert.equal(m.embeddedFileItem("https://terrytao.example/blog"), null);
  assert.equal(m.embeddedFileItem(`${HU}/mod/resource/view.php?id=5`), null);
  assert.ok(!m.embeddedFileItem(`${CHAPTER1}&token=${FAKE_TOKEN}`).fileurl.includes(FAKE_TOKEN));
});

const TABLE_SECTIONS = [
  { section: 1, name: "Course Material", summary:
    `<p>Lecture</p><table><tr><td><a href="${CHAPTER1}">Chapter 1</a></td></tr>
     <tr><td><a href="${HU}/pluginfile.php/7186089/course/section/1409193/Deltamethod.R?time=1789463590000">R code</a></td>
     <td><a href="https://terrytao.example/blog">Terence Tao</a></td>
     <td><a href="${CHAPTER1}">Chapter 1 again</a></td></tr></table>`,
    modules: [
      { modname: "forum", name: "Forum" },
      { modname: "label", name: "Info", description: `<a href="${HU}/pluginfile.php/9/mod_label/intro/Syllabus.pdf">Syllabus</a>` },
    ] },
];

test("planEmbedded: Moodle files into the section folder, other links for Links.html, each URL once", () => {
  const filtered = new Map();
  const { downloads, external } = m.planEmbedded(TABLE_SECTIONS, { filtered });
  assert.deepEqual(downloads.map((d) => d.path), [
    "01 Course Material/Chapter1_StatInf1.pdf",
    "01 Course Material/Syllabus.pdf",
  ]);
  assert.deepEqual([...filtered], [["r", 1]]);
  assert.deepEqual(external.get(1), [["Terence Tao", "https://terrytao.example/blog"]]);
});

test("sync downloads files linked in a section text; Links.html gets the other links", async () => {
  const env = fakeEnv({ sections: TABLE_SECTIONS });
  const result = await m.sync(env);
  assert.deepEqual(env.violations, []);
  assert.equal(env.store.get(`${COURSE}/01 Course Material/Chapter1_StatInf1.pdf`), "data of Chapter1_StatInf1.pdf");
  assert.ok(env.gets.every((url) => url.includes("/webservice/pluginfile.php/")));
  assert.ok(env.store.get(`${COURSE}/Links.html`).includes("Terence Tao"));
  assert.match(m.summaryText(result), /2 new, 0 updated, 0 skipped; 1 links in Links.html/);
  assert.match(m.summaryText(result), /\(r 1\)/);

  env.gets.length = 0;
  const second = await m.sync(env);
  assert.equal(env.gets.length, 0);
  assert.equal(second.courses[0].skipped, 2);
});

// --- any Moodle, not only HU (site address in _settings/site.txt) -------------

test("normalizeSite accepts https addresses and rejects anything else", () => {
  assert.equal(m.normalizeSite(" https://lehre.charite.de/ \n"), "https://lehre.charite.de");
  assert.equal(m.normalizeSite("https://uni.example/moodle"), "https://uni.example/moodle");
  assert.throws(() => m.normalizeSite("lehre.charite.de"), m.UserError);
  assert.throws(() => m.normalizeSite("http://insecure.example"), m.UserError);
});

test("without site.txt the script uses HU Berlin", async () => {
  const env = fakeEnv();
  await m.sync(env);
  assert.deepEqual(env.violations, []);
});

test("with site.txt API calls and linked files use that Moodle", async () => {
  const site = "https://lehre.charite.example";
  const sections = [{ section: 1, name: "Material", summary:
    `<a href="${site}/pluginfile.php/1/course/section/2/Skript.pdf?time=1789463590000">Skript</a>
     <a href="${m.DEFAULT_SITE}/pluginfile.php/1/course/section/2/Other.pdf">other Moodle</a>`, modules: [] }];
  const env = fakeEnv({ sections });
  env.store.set(m.SITE_FILE, site + "/\n");
  env.expectedRest = `${site}/webservice/rest/server.php`;
  const result = await m.sync(env);
  assert.deepEqual(env.violations, []);
  assert.deepEqual(env.gets.map((u) => u.split("?")[0]), [`${site}/webservice/pluginfile.php/1/course/section/2/Skript.pdf`]);
  assert.match(m.summaryText(result), /1 new.*1 links in Links.html/);
});

test("a broken site.txt gives a friendly error", async () => {
  const env = fakeEnv();
  env.store.set(m.SITE_FILE, "moodle.example");
  await assert.rejects(m.sync(env), /must look like https:\/\//);
  assert.ok(!env.store.has(m.LOCK_FILE));
});

// --- course picker (v0.4) -------------------------------------------------------

test("semesterLabel: category, else start year, else empty", () => {
  assert.equal(m.semesterLabel({ coursecategory: " WiSe 2026/27 &amp; X " }), "WiSe 2026/27 & X");
  assert.equal(m.semesterLabel({ coursecategory: "", startdate: 1760000000 }), "2025");
  assert.equal(m.semesterLabel({ startdate: 0 }), "");
  assert.equal(m.semesterLabel({}), "");
});

test("pickerRows: hidden only when chosen, newest first, chosen checked, same names kept", () => {
  const courses = [
    { id: 1, fullname: "Statistik", coursecategory: "SoSe 2025", startdate: 1740000000 },
    { id: 2, fullname: "Statistik", coursecategory: "WiSe 2026/27", startdate: 1790000000 },
    { id: 3, fullname: "Alt &amp; versteckt", startdate: 1700000000, hidden: true },
    { id: 4, fullname: "Versteckt, gewählt", startdate: 1700000000, hidden: true },
    { id: 5, fullname: "Analysis", coursecategory: "WiSe 2026/27", startdate: 1790000000 },
  ];
  const rows = m.pickerRows(courses, [1, 4, 999]);
  assert.deepEqual(rows.map((r) => r.id), [5, 2, 1, 4]);
  assert.deepEqual(rows.map((r) => r.checked), [false, false, true, true]);
  assert.deepEqual(rows.slice(1, 3).map((r) => r.subtitle), ["WiSe 2026/27", "SoSe 2025"]);
  assert.equal(rows[3].name, "Versteckt, gewählt");
  assert.ok(!rows.some((r) => r.id === 999)); // no longer enrolled: dropped on the next save
});

test("coursesFileText: one id per line, readable by parseCourseIds", () => {
  assert.equal(m.coursesFileText([12, 34]), "12\n34\n");
  assert.deepEqual(m.parseCourseIds(m.coursesFileText([12, 34])), [12, 34]);
});

/** A stand-in for the iPad screen: records what it was shown and answers as told. */
function fakeUi({ pick = (rows) => rows.filter((r) => r.checked).map((r) => r.id), download = true } = {}) {
  const ui = {
    shown: [], asked: [],
    async pickCourses(rows) { ui.shown.push(rows); return typeof pick === "function" ? pick(rows) : pick; },
    async confirmDownload(count) { ui.asked.push(count); return download; },
  };
  return ui;
}

test("choose: saves picked ids and downloads after \"Download now\"", async () => {
  const env = fakeEnv({ courses: "6\n" });
  const ui = fakeUi({ pick: [5, 6] });
  const message = await m.run(env, ui, "choose");
  assert.deepEqual(ui.shown[0].map((r) => [r.id, r.name, r.checked]).sort(),
    [[5, COURSE, false], [6, "Statistik", true]]);
  assert.equal(env.store.get(m.COURSES_FILE), "5\n6\n");
  assert.deepEqual(ui.asked, [2]);
  assert.match(message, new RegExp(`${COURSE}: 3 new`));
  assert.deepEqual(env.violations, []);
});

test("choose: nothing picked leaves courses.txt as it was", async () => {
  const env = fakeEnv();
  const ui = fakeUi({ pick: [] });
  assert.equal(await m.run(env, ui, "choose"), "No courses chosen, nothing changed.");
  assert.equal(env.store.get(m.COURSES_FILE), "5\n");
  assert.deepEqual(ui.asked, []);
  assert.deepEqual(env.gets, []);
});

test("choose: \"Later\" saves without downloading", async () => {
  const env = fakeEnv();
  const ui = fakeUi({ pick: [6], download: false });
  assert.equal(await m.run(env, ui, "choose"), null);
  assert.equal(env.store.get(m.COURSES_FILE), "6\n");
  assert.deepEqual(env.gets, []);
  assert.ok(!env.store.has(m.LOCK_FILE));
});

test("choose: no courses in the account gives a message, no empty list", async () => {
  const ui = fakeUi();
  assert.equal(await m.run(fakeEnv({ courseList: [] }), ui, "choose"), "No courses found in your Moodle account.");
  assert.deepEqual(ui.shown, []);
});

test("choose: an expired token is reported like in the download", async () => {
  await assert.rejects(m.run(fakeEnv({ expired: true }), fakeUi(), "choose"), (e) => e instanceof m.TokenExpiredError);
  await assert.rejects(m.run(fakeEnv({ token: "" }), fakeUi(), "choose"), /Run the Moodle Sync shortcut first/);
});

test("run without parameter and with courses only downloads (no picker)", async () => {
  const ui = fakeUi();
  const message = await m.run(fakeEnv(), ui, undefined);
  assert.deepEqual(ui.shown, []);
  assert.match(message, /3 new/);
});

test("run without courses.txt opens the picker first", async () => {
  const env = fakeEnv({ courses: null });
  const ui = fakeUi({ pick: [5] });
  assert.match(await m.run(env, ui, undefined), /3 new/);
  assert.equal(ui.shown.length, 1);
  assert.equal(env.store.get(m.COURSES_FILE), "5\n");
});

test("pickerRows: same name and same subtitle get the start month added", () => {
  const courses = [
    { id: 1, fullname: "Statistik", coursecategory: "Institut für Statistik", startdate: Date.UTC(2025, 3, 14) / 1000 },
    { id: 2, fullname: "Statistik", coursecategory: "Institut für Statistik", startdate: Date.UTC(2026, 9, 12) / 1000 },
    { id: 3, fullname: "Analysis", coursecategory: "Institut für Statistik", startdate: Date.UTC(2026, 9, 12) / 1000 },
  ];
  const rows = m.pickerRows(courses, []);
  assert.deepEqual(rows.map((r) => [r.id, r.subtitle]), [
    [3, "Institut für Statistik"],
    [2, "Institut für Statistik · 10/2026"],
    [1, "Institut für Statistik · 04/2025"],
  ]);
});

test("parameterFromArgs: 'choose' from any field the Run Script action may use", () => {
  assert.equal(m.parameterFromArgs({ shortcutParameter: " Choose\n" }), "choose");
  assert.equal(m.parameterFromArgs({ shortcutParameter: ["choose"] }), "choose");
  assert.equal(m.parameterFromArgs({ shortcutParameter: null, plainTexts: ["choose"] }), "choose");
  assert.equal(m.parameterFromArgs({ shortcutParameter: { text: "x" }, plainTexts: [] }), "");
  assert.equal(m.parameterFromArgs({}), "");
  assert.equal(m.parameterFromArgs(undefined), "");
});

test("summaryText: an empty line between courses, easier to read on the iPad", () => {
  const course = (name) => ({ name, new: 1, updated: 0, skipped: 2, errors: 0 });
  const text = m.summaryText({ courses: [course("A"), course("B")], filtered: new Map([["r", 3]]) });
  assert.equal(text, "A: 1 new, 0 updated, 2 skipped\n\nB: 1 new, 0 updated, 2 skipped\n\nNot downloaded (not a document): 3 (r 3)");
});
