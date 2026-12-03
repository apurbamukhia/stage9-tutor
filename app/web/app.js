/* Kagay Jr - new screens (v0.8.0). Plain JavaScript; data comes from the app through window.bridge. */
"use strict";

const S = {
  shell: null, active: "today", screen: "today", today: null,
  learn: { subject: null, strand: null, topic: null, lo: null, type: null, data: null, obj: null },
};
let bridge = null;

// ------------------------------------------------------------------ helpers
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function ic(name, size = 16, sw = 1.8, extra = "") {
  return `<svg class="i" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${sw}" ` +
    `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}>${(window.ICONS || {})[name] || ""}</svg>`;
}
function api(method, args = {}) {
  return new Promise((resolve) => {
    if (!bridge) { resolve(null); return; }
    bridge.call(method, JSON.stringify(args), (r) => {
      let o; try { o = JSON.parse(r); } catch (e) { o = { ok: false, error: String(e) }; }
      if (!o.ok) { if (o.error) toast(o.error); resolve(null); } else resolve(o.data);
    });
  });
}
function toast(text) {
  document.querySelectorAll(".toast").forEach((t) => t.remove());
  const t = document.createElement("div"); t.className = "toast"; t.textContent = text; document.body.appendChild(t);
  setTimeout(() => t.remove(), 3200);
}
function ring(pct, key, size = 104, inner = null, txt = null, label = "") {
  const r = 52, c = 2 * Math.PI * r, r2 = 38, c2 = 2 * Math.PI * r2;
  const col = key.startsWith("var") ? key : `var(--${key})`;
  let s = `<svg width="${size}" height="${size}" viewBox="0 0 120 120" role="img" aria-label="${esc(label)}">` +
    `<circle cx="60" cy="60" r="${r}" fill="none" stroke="var(--track)" stroke-width="10"/>` +
    `<circle cx="60" cy="60" r="${r}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${(c * pct / 100).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 60 60)" style="transition: stroke-dasharray .6s"/>`;
  if (inner !== null) s += `<circle cx="60" cy="60" r="${r2}" fill="none" stroke="var(--track)" stroke-width="5"/>` +
    `<circle cx="60" cy="60" r="${r2}" fill="none" stroke="${col}" stroke-opacity="0.5" stroke-width="5" stroke-linecap="round" stroke-dasharray="${(c2 * inner / 100).toFixed(1)} ${c2.toFixed(1)}" transform="rotate(-90 60 60)"/>`;
  s += `<text x="60" y="68" text-anchor="middle" fill="var(--text)" font-family="Inter" font-size="24" font-weight="700">${esc(txt ?? pct + "%")}</text></svg>`;
  return s;
}
function mini(pct) {
  const c = 2 * Math.PI * 16;
  return `<svg width="36" height="36" viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="16" fill="none" stroke="var(--track)" stroke-width="5"/>` +
    `<circle cx="20" cy="20" r="16" fill="none" stroke="var(--k)" stroke-width="5" stroke-linecap="round" stroke-dasharray="${(c * pct / 100).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 20 20)"/></svg>`;
}
const LEVELS = ["Not started", "Getting started", "Developing", "Secure", "Mastered"];
const meter = (lvl) => `<span class="meter" title="${LEVELS[lvl]}">${[0, 1, 2, 3].map((i) => `<span class="${i < lvl ? "on" : ""}"></span>`).join("")}</span>`;
const badge = (o) => `<span class="badge k-${o.subject}" title="${esc(o.code)} · ${esc(o.strand)}\n${esc(o.text)}">${ic(o.icon, 13, 2)}<span>${esc(o.short_code)}</span></span>`;
const tile = (o) => `<span class="tile k-${o.subject}" title="${esc(o.code)} · ${esc(o.strand)}">${ic(o.icon, 17, 2)}</span>`;
const chip = (icon, text, cls = "", title = "") => `<span class="chip ${cls}" ${title ? `title="${esc(title)}"` : ""}>${ic(icon, 14)}${esc(text)}</span>`;

// v0.11.1: Student computers get the curriculum with the content from the Studio, not from the Library.
const loadCurriculumBtn = () => ((S.shell || {}).role === "student"
  ? `<button class="btn" data-act="sharing">${ic("cloud", 16, 2)}Get content</button>`
  : `<button class="btn" data-legacy="curriculum">${ic("upload", 16, 2)}Load curriculum</button>`);

// ------------------------------------------------------------------ menus
function closeMenus() { document.querySelectorAll(".menu").forEach((m) => m.remove()); }
function openMenu(anchor, html, above = false) {
  closeMenus();
  const m = document.createElement("div"); m.className = "menu"; m.innerHTML = html; document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  m.style.left = Math.min(r.left, innerWidth - m.offsetWidth - 12) + "px";
  m.style.top = (above ? r.top - m.offsetHeight - 6 : r.bottom + 6) + "px";
  return m;
}
document.addEventListener("click", (e) => { if (!e.target.closest(".menu") && !e.target.closest("[data-menu]")) closeMenus(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });

// ------------------------------------------------------------------ sidebar
const NAV = [["today", "home", "Today"], ["learn", "learn", "Learn"], ["progress", "progress", "Progress"],
  ["review", "review", "Review"], ["library", "library", "Library"]];
function renderSide() {
  const sh = S.shell || {};
  const role = { standalone: "Standalone", studio: "Studio", student: "Student" }[sh.role] || "Standalone";
  const extra = [];
  if (sh.update) extra.push(`<button class="pill-btn" data-act="update">${ic("spark", 16)}Update ${esc(sh.update)}</button>`);
  if (sh.content) extra.push(`<button class="pill-btn" data-act="content">${ic("cloud", 16)}New content v${esc(sh.content)}</button>`);
  // v0.11.1: Kagay Jr (Student) has no Library - books and sources stay on the Studio.
  const nav = NAV.filter(([k]) => !(k === "library" && sh.role === "student"));
  // v0.16.1: Kagay Jr Studio is for content only - Library (with Overview first) and Settings.
  const studioApp = sh.role === "studio" && sh.role_fixed;
  const shownNav = studioApp ? nav.filter(([k]) => k === "library") : nav;
  const countOn = studioApp ? "library" : "review";
  // v0.11.1: the two products have a fixed mode, so the mode/data button is gone (demo data: Settings > Data).
  const modeBtn = sh.role_fixed ? "" :
    `<button class="mode" data-menu="mode" title="Data and how this computer shares content">${ic(sh.role === "standalone" ? "home" : "cloud", 16, 1.8, `style="color: var(--${sh.demo ? "hlInk" : "good"})"`)}` +
    `<b>${sh.demo ? "Demo data" : role}</b><span>${sh.content_version ? "v" + sh.content_version : ""}</span>${ic("chev", 14, 2, 'style="transform: rotate(-90deg)"')}</button>`;
  if (sh.role_fixed && sh.demo) extra.push(`<button class="pill-btn" data-nav="settings" title="Demo data is on. Switch back in Settings > Data">${ic("spark", 16)}Demo data</button>`);
  $("#side").innerHTML = `<div class="brand"><div class="mark">K</div>${esc(sh.app_name || "Kagay Jr")}</div>` +
    shownNav.map(([k, icon, text]) => `<button class="nav ${S.active === k ? "on" : ""}" data-nav="${k}" ${S.active === k ? 'aria-current="page"' : ""}>` +
      `${ic(icon, 18)}${text}${k === countOn && sh.review ? `<span class="count">${sh.review}</span>` : ""}</button>`).join("") +
    `<div class="side-gap"></div>${extra.join("")}${modeBtn}` +
    `<div class="side-row"><button class="nav grow ${S.active === "settings" ? "on" : ""}" data-nav="settings">${ic("gear", 18)}Settings</button>` +
    `<button class="icon-btn" data-act="theme" aria-label="Switch light or dark" title="Switch light or dark">${ic(document.body.classList.contains("t-light") ? "moon" : "sun", 18)}</button></div>`;
}
function modeMenu(anchor) {
  const sh = S.shell || {};
  const tick = (on) => (on ? `<span class="tick">${ic("check", 15, 2.4)}</span>` : "");
  openMenu(anchor, `<h6>Data</h6>` +
    `<button data-act="data" data-v="0">${ic("home", 16)}Real data${tick(!sh.demo)}</button>` +
    `<button data-act="data" data-v="1">${ic("spark", 16)}Demo data (practice)${tick(sh.demo)}</button>` +
    (sh.role_fixed ? "" :
    `<h6>This computer</h6>` +
    `<button data-act="role" data-v="standalone">${ic("home", 16)}Standalone, this computer only${tick(sh.role === "standalone")}</button>` +
    `<button data-act="role" data-v="studio">${ic("library", 16)}Studio, publishes content${tick(sh.role === "studio")}</button>` +
    `<button data-act="role" data-v="student">${ic("learn", 16)}Student, receives content${tick(sh.role === "student")}</button>`) +
    `<hr><button data-act="sharing">${ic("cloud", 16)}Shared content settings</button>`, true);
}
function applyTheme(theme, hc) {
  document.body.className = hc ? "t-hc" : (theme === "light" ? "t-light" : "t-dark");
}

// ------------------------------------------------------------------ navigation
async function go(screen, opts = {}) {
  closeMenus();
  if (["today", "learn"].includes(screen)) {
    S.active = screen; S.screen = screen;
    if (!opts.fromApp) api("show_web", { screen });
    renderSide();
    if (screen === "today") await loadToday(); else await loadLearn(opts);
    if (!opts.keepScroll) $("#view").scrollTop = 0;
  } else {
    S.active = screen; renderSide();
    api("open_legacy", { page: screen });
  }
}

// ------------------------------------------------------------------ today
async function loadToday() {
  const d = await api("today");
  if (!d) return;
  S.today = d;
  $("#view").innerHTML = renderToday(d);
}
function renderToday(d) {
  if (!d.curriculum) {
    return `<div class="page enter"><div><span class="faint small">${esc(d.date)}</span><h1 class="h1 serif">${esc(d.greeting)}.</h1></div>` +
      `<div class="panel empty">${ic("learn", 34, 1.6)}<b style="font-size: 17px">${(S.shell || {}).role === "student" ? "Get the content to begin" : "Load the curriculum to begin"}</b>` +
      loadCurriculumBtn() + `</div></div>`;
  }
  const todo = d.plan.filter((p) => !p.done), done = d.plan.filter((p) => p.done);
  const first = todo[0];
  const bars = d.plan.map((p) => `<span style="width: 22px; height: 6px; border-radius: 3px; background: ${p.done ? "var(--hl)" : "var(--track)"}"></span>`).join("");
  const unfinished = d.unfinished.map((u) => `<div class="banner enter">${ic("pause", 18)}<span class="grow"><b>${esc(u.subject_name)}</b> session paused</span>` +
    `<button class="btn" style="padding: 9px 16px" data-act="resume" data-id="${u.session_id}">${ic("play", 14)}Resume</button>` +
    `<button class="ghost sq" data-menu="unfinished" data-id="${u.session_id}" aria-label="More">${ic("chev", 16, 2, 'style="transform: rotate(90deg)"')}</button></div>`).join("");
  const rings = d.subjects.map((s) => `<button class="ring-cell" data-subject="${s.code}" title="${s.started} of ${s.total} objectives started">` +
    `${ring(s.pct, s.key, 104, s.mastered_pct, null, `${s.name}: ${s.pct}% started, ${s.mastered} mastered`)}` +
    `<div style="display: flex; flex-direction: column; gap: 8px; text-align: left"><span style="font-size: 17px; font-weight: 600">${esc(s.name)}</span>` +
    `<span class="row" style="gap: 6px">${chip("star", s.mastered, "flat k-" + s.key, s.mastered + " mastered").replace('class="chip', 'style="color: var(--k)" class="chip')}` +
    `${s.due ? chip("revise", s.due, "flat", s.due + " revision due").replace('class="chip', 'style="color: var(--hlInk)" class="chip') : ""}</span></div></button>`).join("");
  const nextCard = first ? `<article class="panel hero">
      <div class="row wrap">${badge(first)}${chip(first.kind_icon, first.kind)}${chip("clock", first.minutes + " min")}${first.questions ? chip("doc", first.questions, "", first.questions + " questions from your books") : ""}</div>
      <h2 class="h2 serif" title="${esc(first.text)}">${esc(first.title)}</h2>
      <div class="row"><button class="btn" data-start='${esc(JSON.stringify({ subject: first.subject_code, lo_id: first.lo_id, session_type: first.session_type }))}'>${ic("play", 15)}Start</button>
      <button class="ghost sq" data-act="choose" data-subject="${first.subject_code}" aria-label="Choose something else" title="Choose something else">${ic("shuffle", 18)}</button></div>
    </article>` : `<article class="panel hero"><span class="row">${ic("check", 22, 2.4, 'style="color: var(--good)"')}<h2 class="h2 serif">All done today</h2></span>
      <div><button class="ghost" data-act="choose">${ic("learn", 16)}Learn something else</button></div></article>`;
  const rows = todo.slice(1).map((p) => `<div class="li">${tile(p)}<span class="grow" style="font-weight: 600" title="${esc(p.text)}">${esc(p.title)}</span>${chip(p.kind_icon, p.kind, "flat")}` +
    `<button class="ghost sq" aria-label="Start" data-start='${esc(JSON.stringify({ subject: p.subject_code, lo_id: p.lo_id, session_type: p.session_type }))}'>${ic("play", 14)}</button></div>`)
    .concat(done.map((p) => `<div class="li">${tile(p)}<span class="grow done-title" title="${esc(p.text)}">${esc(p.title)}</span>${ic("check", 20, 2.4, 'style="color: var(--good)" role="img" aria-label="Done"')}</div>`)).join("");
  const week = d.week.map((w) => {
    let dots = w.items.map((i) => `<span class="wdot k-${i.subject} ${i.done ? "" : "plan"}"></span>`).join("");
    if (w.past && !w.items.length) dots = w.done_count ? `<span class="small">${w.done_count}</span>` : "";
    if (!dots) dots = `<span style="width: 8px; height: 2px; background: var(--line2); margin-top: 3px"></span>`;
    return `<div class="day ${w.today ? "today" : ""}" title="${w.rest ? "Rest day" : ""}"><span>${w.day}</span><span class="row" style="gap: 3px; min-height: 8px">${dots}</span></div>`;
  }).join("");
  const mins = d.week_minutes || 0;
  const side = (d.week.length ? `<div class="panel" style="border-radius: 14px; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px">
      <div class="row" style="justify-content: space-between"><b style="font-weight: 600">Week</b><span class="row faint small" style="gap: 6px" title="Time studied this week">${ic("clock", 14)}${Math.floor(mins / 60)} h ${mins % 60} m</span></div>
      <div class="week">${week}</div></div>` : "") +
    ((S.shell || {}).review ? `<button class="panel" data-nav="review" style="all: unset; cursor: pointer; box-sizing: border-box; background: var(--surf); border: 1px solid var(--line); border-radius: 14px; padding: 16px 18px; display: flex; gap: 14px; align-items: center">
      <span class="tile" style="background: var(--hlSoft); color: var(--hlInk); width: 40px; height: 40px">${ic("review", 20)}</span>
      <span class="grow row" style="align-items: baseline; gap: 8px"><span style="font-size: 26px; font-weight: 700">${S.shell.review}</span><span class="muted">to check</span></span>${ic("chev", 16, 2, 'class="faint"')}</button>` : "") +
    (d.missing_reports ? `<button class="panel" data-legacy="history" style="all: unset; cursor: pointer; box-sizing: border-box; background: var(--surf); border: 1px solid var(--line); border-radius: 14px; padding: 14px 18px; display: flex; gap: 12px; align-items: center">
      ${ic("paste", 18)}<span class="grow"><b>${d.missing_reports}</b> <span class="muted">reports missing</span></span>${ic("chev", 16, 2)}</button>` : "");
  return `<div class="page enter">
    <header class="row wrap" style="justify-content: space-between; gap: 24px">
      <div style="display: flex; flex-direction: column; gap: 4px"><span class="faint small">${esc(d.date)}</span>
      <h1 class="h1 serif">${esc(d.greeting)}${d.name ? ", " + esc(d.name) : ""}.</h1></div>
      <div class="row" style="gap: 18px"><span class="row" style="gap: 5px" title="${done.length} of ${d.plan.length} planned sessions done today">${bars}<span class="small muted" style="margin-left: 6px; font-variant-numeric: tabular-nums">${done.length}/${d.plan.length}</span></span>
      ${first ? `<button class="btn" data-start='${esc(JSON.stringify({ subject: first.subject_code, lo_id: first.lo_id, session_type: first.session_type }))}'>${ic("play", 15)}Start</button>` : ""}</div>
    </header>
    ${unfinished}
    <section class="panel rings" aria-label="Subjects">${rings}</section>
    <div class="cols">
      <section style="flex: 3 1 520px; min-width: 0; display: flex; flex-direction: column; gap: 12px" aria-label="Up next">${nextCard}${rows ? `<div class="panel list">${rows}</div>` : ""}</section>
      <aside style="flex: 2 1 300px; min-width: 0; display: flex; flex-direction: column; gap: 14px">${side}</aside>
    </div></div>`;
}

// ------------------------------------------------------------------ learn
async function loadLearn(opts = {}) {
  const L = S.learn;
  if (opts.subject) { if (opts.subject !== L.subject) { L.strand = L.topic = L.lo = null; } L.subject = opts.subject; }
  if (!L.subject) L.subject = "MATH";
  if (opts.lo_id) L.lo = opts.lo_id;
  const d = await api("learn", { subject: L.subject });
  if (!d) return;
  L.data = d;
  // choose what to show: the asked-for objective, else the top suggestion, else the first strand
  const all = d.strands.flatMap((s) => s.chapters.flatMap((c) => c.objectives.map((o) => ({ s, c, o }))));
  const want = L.lo || d.top[0];
  const hit = all.find((x) => x.o.lo_id === want);
  if (hit && (!L.strand || opts.lo_id)) { L.strand = hit.s.name; L.topic = hit.c.topic_id; L.lo = hit.o.lo_id; }
  if (!L.strand && d.strands.length) { L.strand = d.strands[0].name; }
  const st = d.strands.find((s) => s.name === L.strand) || d.strands[0];
  if (st && !st.chapters.find((c) => c.topic_id === L.topic)) {
    const ch = st.chapters.find((c) => c.suggested) || st.chapters.find((c) => c.level < 4) || st.chapters[0];
    L.topic = ch ? ch.topic_id : null;
  }
  const ch = st ? st.chapters.find((c) => c.topic_id === L.topic) : null;
  if (ch && !ch.objectives.find((o) => o.lo_id === L.lo)) {
    const best = ch.objectives.filter((o) => o.rank !== null).sort((a, b) => a.rank - b.rank)[0] || ch.objectives.find((o) => o.state !== "done") || ch.objectives[0];
    L.lo = best ? best.lo_id : null;
  }
  L.obj = L.lo ? await api("objective", { lo_id: L.lo }) : null;
  L.type = L.obj ? L.obj.session_type : null;
  $("#view").innerHTML = renderLearn();
}
function renderLearn(anim = "enter") {
  const L = S.learn, d = L.data;
  const key = d.key;
  const tabs = [["MATH", "math", "Maths"], ["ENG", "eng", "English"], ["SCI", "sci", "Science"]].map(([c, k, n]) =>
    `<button class="tab ${c === L.subject ? "on" : ""}" role="tab" aria-selected="${c === L.subject}" data-learn-subject="${c}"><span class="dot k-${k}"></span>${n}</button>`).join("");
  if (!d.strands.length) {
    return `<div class="page enter"><div class="tabs" role="tablist">${tabs}</div><div class="panel empty">${ic("learn", 34, 1.6)}<b>No objectives for this subject yet</b>` +
      loadCurriculumBtn() + `</div></div>`;
  }
  const st = d.strands.find((s) => s.name === L.strand) || d.strands[0];
  const ch = st.chapters.find((c) => c.topic_id === L.topic) || st.chapters[0];
  const strands = d.strands.map((s) => `<button class="strand k-${key} ${s.name === st.name ? "on" : ""}" data-strand="${esc(s.name)}" title="${s.started} of ${s.total} started">` +
    `<span class="mini">${mini(s.pct)}<span class="ic">${ic(s.icon, 14, 2)}</span></span>` +
    `<span class="grow" style="display: flex; flex-direction: column; gap: 5px; text-align: left"><span>${esc(s.name)}</span>${meter(s.level)}</span>` +
    `${s.suggested ? `<span title="Suggested" style="color: var(--hlInk)">${ic("star", 14, 2)}</span>` : ""}</button>`).join("");
  const pills = st.chapters.map((c) => `<button class="cpill ${c.topic_id === ch.topic_id ? "on" : ""}" data-topic="${c.topic_id}">${esc(c.name)} <span style="opacity: .6">${c.started}/${c.total}</span></button>`).join("");
  const nodes = ch.objectives.map((o) => {
    const isNext = L.data.top[0] === o.lo_id;
    const state = isNext ? "next" : o.state;
    const icon = o.state === "done" ? ic("check", 18, 2.8) : o.state === "review" ? ic("flag", 15, 2) : o.state === "due" ? ic("revise", 15, 2) : "";
    const titles = { done: "Mastered", next: "Up next", once: "80% once, confirm on a later day", review: "Needs another look", due: "Revision due", learning: "In progress", new: "Not started" };
    return `<li><button class="node k-${key} ${o.lo_id === L.lo ? "sel" : ""} ${isNext ? "next" : ""}" data-lo="${o.lo_id}">` +
      `<span class="ns ${state}" title="${titles[state]}">${isNext ? "" : icon}</span>` +
      `<span class="grow" style="font-weight: 600; text-align: left" title="${esc(o.text)}">${esc(o.title)}</span>` +
      `${isNext ? `<span class="small" style="color: var(--hlInk); font-weight: 600">Up next</span>` : ""}${badge(o)}</button></li>`;
  }).join("");
  return `<div class="page ${anim}" style="gap: 22px; max-width: none">
    <div class="tabs" role="tablist" aria-label="Subject">${tabs}</div>
    <div class="learn">
      <section class="strands" aria-label="Strands">${strands}</section>
      <section class="chapter-col" id="chapter" aria-label="${esc(ch.name)}">${renderChapterBody(st, ch, pills, nodes)}</section>
      <aside class="panel detail" id="detail" aria-label="Objective">${renderDetail()}</aside>
    </div></div>`;
}
function renderChapterBody(st, ch, pills, nodes) {
  return `<div><span class="faint small">${esc(st.name)}</span><h1 class="h2 serif" style="font-size: 42px">${esc(ch.name)}</h1></div>
    <div class="row wrap" style="gap: 8px">${pills}</div><ol class="path">${nodes}</ol>`;
}
function renderDetail() {
  const o = S.learn.obj;
  if (!o) return `<span class="faint">Choose an objective</span>`;
  const types = o.types.filter((t) => ["retrieval", "practice", "tutoring"].includes(t.key) || t.key === o.session_type).slice(0, 3);
  if (!types.find((t) => t.key === S.learn.type)) types[types.length - 1] = o.types.find((t) => t.key === S.learn.type) || types[types.length - 1];
  const kinds = types.map((t) => `<button class="kind ${t.key === S.learn.type ? "on" : ""}" data-type="${t.key}" aria-pressed="${t.key === S.learn.type}">${ic(t.icon, 16)}${t.word}</button>`).join("");
  const stateChip = { due: chip("revise", "Revision due", "warn"), review: chip("flag", "Needs another look", "warn"), done: chip("star", "Mastered", "flat"), once: chip("target", "Confirm later", "flat") }[o.state] || "";
  const pre = o.prerequisites.length ? `<span class="row faint" style="margin-left: auto; gap: 4px" title="Builds on">${ic("link", 14)}${o.prerequisites.slice(0, 2).map(badge).join("")}</span>` : "";
  return `<div class="row wrap" style="gap: 8px">${badge(o)}${stateChip}</div>
    <h2 class="h3 serif">${esc(o.title)}</h2>
    <div class="stats3">
      <div class="stat" title="Last assessment score"><span class="faint">${ic("target", 16)}</span><b>${o.last_score === null || o.last_score === undefined ? "–" : Math.round(o.last_score) + "%"}</b></div>
      <div class="stat" title="Sessions so far"><span class="faint">${ic("chat", 16)}</span><b>${o.sessions}</b></div>
      <div class="stat" title="Questions from your books"><span class="faint">${ic("doc", 16)}</span><b>${o.questions}</b></div></div>
    <div class="kinds" role="group" aria-label="Kind of session">${kinds}</div>
    <div class="row">${chip("chat", o.tutor)}${chip("clock", o.minutes + " min")}${pre}</div>
    <button class="btn block" data-start='${esc(JSON.stringify({ subject: o.subject_code, lo_id: o.lo_id }))}' data-use-type="1">${ic("play", 15)}Start</button>
    <details><summary>Official wording</summary><p>${esc(o.text)}</p>${o.reason ? `<p class="faint">${esc(o.reason)}</p>` : ""}</details>`;
}
async function pickObjective(lo) {
  S.learn.lo = lo;
  S.learn.obj = await api("objective", { lo_id: lo });
  S.learn.type = S.learn.obj ? S.learn.obj.session_type : null;
  document.querySelectorAll(".node").forEach((n) => n.classList.toggle("sel", Number(n.dataset.lo) === lo));
  const det = $("#detail"); det.innerHTML = renderDetail(); det.classList.remove("enter-r"); void det.offsetWidth; det.classList.add("enter-r");
}

// ------------------------------------------------------------------ clicks
document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, a");
  if (!t) return;
  const ds = t.dataset;
  if (ds.nav) { go(ds.nav); return; }
  if (ds.legacy) { api("open_legacy", { page: ds.legacy }); return; }
  if (ds.menu === "mode") { modeMenu(t); return; }
  if (ds.menu === "unfinished") {
    openMenu(t, `<button data-act="end-later" data-id="${ds.id}">${ic("pause", 16)}End now, add report later</button>` +
      `<button data-act="abandon" data-id="${ds.id}" style="color: var(--bad)">${ic("stop", 16)}Abandon session</button>`);
    return;
  }
  if (ds.start) {
    const a = JSON.parse(ds.start);
    if (ds.useType && S.learn.type) a.session_type = S.learn.type;
    t.disabled = true; await api("start", a); t.disabled = false;
    return;
  }
  if (ds.subject && t.classList.contains("ring-cell")) { go("learn", { subject: ds.subject }); return; }
  if (ds.learnSubject) { go("learn", { subject: ds.learnSubject }); return; }
  if (ds.strand) {
    const L = S.learn; L.strand = ds.strand; L.topic = null; L.lo = null;
    const st = L.data.strands.find((s) => s.name === ds.strand);
    const ch = st.chapters.find((c) => c.suggested) || st.chapters.find((c) => c.level < 4) || st.chapters[0];
    L.topic = ch.topic_id;
    const best = ch.objectives.filter((o) => o.rank !== null).sort((a, b) => a.rank - b.rank)[0] || ch.objectives.find((o) => o.state !== "done") || ch.objectives[0];
    L.lo = best.lo_id; L.obj = await api("objective", { lo_id: L.lo }); L.type = L.obj ? L.obj.session_type : null;
    $("#view").innerHTML = renderLearn("");
    $("#chapter").classList.add("enter-r"); $("#detail").classList.add("enter-r");
    return;
  }
  if (ds.topic) {
    const L = S.learn; L.topic = Number(ds.topic);
    const st = L.data.strands.find((s) => s.name === L.strand);
    const ch = st.chapters.find((c) => c.topic_id === L.topic);
    const best = ch.objectives.filter((o) => o.rank !== null).sort((a, b) => a.rank - b.rank)[0] || ch.objectives.find((o) => o.state !== "done") || ch.objectives[0];
    L.lo = best.lo_id; L.obj = await api("objective", { lo_id: L.lo }); L.type = L.obj ? L.obj.session_type : null;
    $("#view").innerHTML = renderLearn("");
    $("#chapter").classList.add("enter-r"); $("#detail").classList.add("enter-r");
    return;
  }
  if (ds.lo) { pickObjective(Number(ds.lo)); return; }
  if (ds.type) { S.learn.type = ds.type; $("#detail").innerHTML = renderDetail(); return; }
  switch (ds.act) {
    case "theme": {
      const light = !document.body.classList.contains("t-light");
      const theme = light ? "light" : "dark";
      await api("set_theme", { theme });
      if (!(S.shell || {}).high_contrast) applyTheme(theme, false);
      S.shell = Object.assign(S.shell || {}, { theme });
      renderSide(); break;
    }
    case "data": closeMenus(); await api("set_data", { demo: ds.v === "1" }); break;
    case "role": closeMenus(); await api("set_role", { role: ds.v }); break;
    case "sharing": closeMenus(); go("settings"); api("open_legacy", { page: "settings", card: "content" }); break;
    case "resume": api("resume", { session_id: Number(ds.id) }); break;
    case "end-later": closeMenus(); await api("end_later", { session_id: Number(ds.id) }); break;
    case "abandon": closeMenus(); await api("abandon", { session_id: Number(ds.id) }); break;
    case "choose": go("learn", ds.subject ? { subject: ds.subject } : {}); break;
    case "update": api("open_update"); break;
    case "content": api("open_content"); break;
  }
});

// ------------------------------------------------------------------ events from the app
function onEvent(name, payload) {
  let p = null; try { p = payload ? JSON.parse(payload) : null; } catch (e) { p = payload; }
  if (name === "shell") {
    S.shell = p; applyTheme(p.theme, p.high_contrast); renderSide();
  } else if (name === "data") {
    if (S.screen === "today" && S.active === "today") loadToday();
    else if (S.screen === "learn" && S.active === "learn") loadLearn({});
  } else if (name === "go") {
    go(p.screen, Object.assign({ fromApp: true }, p.args || {}));
  } else if (name === "active") {
    S.active = p.group; renderSide();
  }
}

function boot() {
  new QWebChannel(qt.webChannelTransport, async (ch) => {
    bridge = ch.objects.bridge;
    bridge.event.connect(onEvent);
    const sh = await api("shell");
    if (sh) { S.shell = sh; applyTheme(sh.theme, sh.high_contrast); }
    renderSide();
    await go("today", { fromApp: true });
    document.body.dataset.ready = "1";
    api("ready");
  });
}
if (window.qt && window.qt.webChannelTransport) boot();
