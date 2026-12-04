/* Kagay Jr Studio - command center (v0.16.3). Plain JavaScript; all data comes from the app through window.bridge. */
"use strict";

const S = { view: "cockpit", legacy: null, cockpit: null, triage: null, tfilter: "all", sel: null, detail: null,
  vmode: "files", vsubject: "", vquery: "", csubject: "", collapsed: {}, busy: false };
let bridge = null;
const SUBJ = { MATH: "Mathematics", ENG: "English", SCI: "Science" };
const STATE = { ready: ["Ready", "emerald"], thin: ["Thin", "amber"], empty: ["Empty", "coral"] };

// ------------------------------------------------------------------ helpers
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const n = (x) => Number(x || 0).toLocaleString("en-IN");
function api(method, args = {}) {
  return new Promise((resolve) => {
    if (!bridge) { resolve(null); return; }
    bridge.call(method, JSON.stringify(args), (r) => {
      let o; try { o = JSON.parse(r); } catch (e) { o = { ok: false, error: String(e) }; }
      if (!o.ok) { if (o.error) toast(o.error); resolve(null); } else resolve(o.data);
    });
  });
}
function toast(msg) {
  document.querySelectorAll("#toast").forEach((t) => t.remove());
  const t = document.createElement("div"); t.id = "toast";
  t.innerHTML = `<span class="dot b-gold"></span><span>${esc(msg)}</span>`;
  document.body.appendChild(t); setTimeout(() => t.remove(), 2600);
}
const badge = (cls, text, dot = true) => `<span class="badge ${cls}">${dot ? `<span class="dot s b-${cls}"></span>` : ""}${text}</span>`;
const stateBadge = (st) => badge(STATE[st][1], STATE[st][0], false);
const searchIcon = `<svg class="ic" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M21 21l-4.35-4.35M17 11A6 6 0 115 11a6 6 0 0112 0z"/></svg>`;

// ------------------------------------------------------------------ navigation
function setTabs() {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("on", !S.legacy && b.dataset.view === S.view));
  $("#settings-btn").classList.toggle("on", S.legacy === "settings");
}
async function show(view, opts = {}) {
  S.view = view;
  if ($("#viewer")) $("#viewer").classList.add("hidden");
  if (S.legacy) { S.legacy = null; await api("studio_home"); }
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("hidden", v.id !== view));
  setTabs();
  if (view === "cockpit") await loadCockpit();
  else if (view === "triage") { if (opts.filter) S.tfilter = opts.filter; await loadTriage(); }
  else if (view === "vault") { if (opts.mode) S.vmode = opts.mode; if (opts.query !== undefined) S.vquery = opts.query; renderVaultShell(); await loadVault(); }
  else if (view === "curriculum") { if (opts.subject !== undefined) S.csubject = opts.subject; await loadCurriculum(opts.code); }
}
function legacy(page) { S.legacy = page; setTabs(); api("open_legacy", { page }); }

// ------------------------------------------------------------------ pipeline strip
function renderPipe(p) {
  if (!p) return;
  const k = p.knowledge || {};
  $("#pipe").innerHTML = `<div class="nodes">
      <span class="lbl">Pipeline</span>
      <button class="node" data-go="vault" data-mode="files"><span class="dot s b-emerald"></span><span class="num">${n(p.docs)} Docs</span></button>
      <span class="arrow">→</span>
      <span class="node box"><span class="dot s b-amber"></span><span class="num" style="color:#FBBF24">${n(p.ai_pending)} AI pending</span>
        <button class="run" data-act="run-ai" title="Open the next document's AI step">▶ Run</button></span>
      <span class="arrow">→</span>
      <button class="node" data-go="triage" data-filter="verify"><span class="dot s b-coral"></span><span class="num">${n(p.verify)} To verify</span></button>
      <span class="arrow">→</span>
      <button class="node" data-go="triage" data-filter="duplicates"><span class="dot s b-amber"></span><span class="num">${n(p.duplicates)} Duplicates</span></button>
      <span class="arrow">→</span>
      <button class="node" data-go="triage" data-filter="errors"><span class="dot s b-coral"></span><span class="num">${n(p.no_text)} No text</span></button>
    </div>
    <span class="keys">Triage keys: <kbd>A</kbd> Approve <kbd>R</kbd> Reject <kbd>C</kbd> Correct <kbd>S</kbd> Skip</span>`;
  const total = (p.verify || 0) + (p.duplicates || 0) + (p.no_text || 0);
  const b = $("#tab-badge"); b.textContent = n(total); b.classList.toggle("hidden", !total);
}

// ------------------------------------------------------------------ cockpit
async function loadCockpit() {
  const d = await api("studio_cockpit"); if (!d) return;
  S.cockpit = d; renderPipe(d.pipeline); renderCockpit(d);
}
function waffleCols(total) { return total > 60 ? 14 : total > 40 ? 12 : total > 20 ? 10 : 8; }
function subjectCard(s) {
  const seg = s.total ? [["emerald", s.ready], ["amber", s.thin], ["coral", s.empty]].filter(([, c]) => c)
    .map(([k, c]) => `<div class="b-${k}" style="width:${(100 * c / s.total).toFixed(2)}%"></div>`).join("") : "";
  const dd = s.docs || {};
  const docs = [`${n(dd.textbook)} Textbooks`, `${n(dd.workbook)} Workbooks`, `${n(dd.paper)} Papers`].concat(dd.other ? [`${n(dd.other)} Other`] : []);
  const cells = s.cells.map((c) => `<div class="cell ${c.state}" data-code="${esc(c.code)}" data-subj="${s.code}" data-tip="${esc(c.code)}|${esc(c.short)}|${c.state}"></div>`).join("");
  return `<div class="card subj">
    <div>
      <div class="hd"><div style="display:flex;align-items:center;gap:8px"><span class="dot k-${s.code}" style="width:10px;height:10px"></span>
        <h2>${esc(s.name)}</h2><span class="faint num" style="font-size:11px">${n(s.total)} pts</span></div>
        <span class="pct num">${s.pct}%</span></div>
      <div class="segbar">${seg}</div>
      <div class="badges">${badge("emerald", `${s.ready} Ready`)}${badge("amber", `${s.thin} Thin`)}${badge("coral", `${s.empty} Empty`)}</div>
    </div>
    <div style="flex:1;min-height:0;display:flex;align-items:flex-start;overflow:auto;padding:4px 2px">
      ${s.total ? `<div class="waffle" style="grid-template-columns:repeat(${waffleCols(s.total)},minmax(0,1fr));max-width:${waffleCols(s.total) * 26}px">${cells}</div>`
        : `<span class="muted" style="font-size:12px">No syllabus points loaded yet. <button class="link" data-legacy="curriculum">Load curriculum →</button></span>`}
    </div>
    <div class="foot"><span class="num">${docs.join(" · ")}${s.to_check ? ` · <span style="color:#FBBF24">${n(s.to_check)} to check</span>` : ""}</span>
      <button class="link" data-go="curriculum" data-subject="${s.code}">Matrix →</button></div>
  </div>`;
}
function renderCockpit(d) {
  const p = d.pipeline, left = p.ai_pending, pct = p.ai_total ? (100 * p.ai_done / p.ai_total) : 0, k = p.knowledge || {};
  const gaps = d.gaps.length ? d.gaps.map((g) => `<div class="gap"><div class="l"><span class="dot k-${g.subject}" title="${SUBJ[g.subject] || g.subject}"></span>
      <span class="mono num" style="font-size:11px;font-weight:600;color:var(--t3)">${esc(g.code)}</span><span class="muted trunc">${esc(g.short)}</span></div>
      <button class="link" data-go="curriculum" data-subject="${g.subject}" data-code="${esc(g.code)}">Inspect</button></div>`).join("")
    : `<div class="muted" style="font-size:12px;text-align:center">No empty syllabus points.</div>`;
  $("#cockpit").innerHTML = `
    <div class="row top">${d.subjects.map(subjectCard).join("")}</div>
    <div class="row bot">
      <div class="card radar">
        <div><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><span class="cap">Next bottleneck</span>
          ${left ? badge("amber", "Waiting", false) : badge("emerald", "Up to date", false)}</div>
          <h3>AI step</h3><p>Reads each document and finds its questions, mark schemes and syllabus links.</p></div>
        <div style="margin:8px 0"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px" class="num">
          <span style="font-weight:500">${n(p.ai_done)} / ${n(p.ai_total)} documents done</span><span class="muted">${pct.toFixed(1)}%</span></div>
          <div class="prog"><div style="width:${pct.toFixed(1)}%"></div></div></div>
        <button class="bigbtn num" data-act="run-ai" ${left ? "" : "disabled"}>▶ ${left ? `Run next AI step (${n(left)} left)` : "Nothing waiting"}</button>
      </div>
      <div class="card radar">
        <div style="display:flex;justify-content:space-between;align-items:center"><span class="cap">System health</span><span class="faint" style="font-size:11px">Click to fix</span></div>
        <div class="stack">
          <button class="hrow" data-go="triage" data-filter="errors"><span><span class="dot b-coral"></span>Documents with no readable text</span><b class="num" style="color:#F87171">${n(p.no_text)}</b></button>
          <button class="hrow" data-go="triage" data-filter="duplicates"><span><span class="dot b-amber"></span>Duplicate pairs</span><b class="num" style="color:#FBBF24">${n(p.duplicates)}</b></button>
          <button class="hrow" data-go="vault" data-mode="search"><span><span class="dot b-slate"></span>Pages without text</span><b class="num" style="color:var(--t3)">${n(k.pages_empty)}</b></button>
          <button class="hrow" data-go="triage" data-filter="verify"><span><span class="dot b-coral"></span>Low-confidence items</span><b class="num" style="color:#F87171">${n(p.low_confidence)}</b></button>
        </div>
      </div>
      <div class="card radar">
        <div style="display:flex;justify-content:space-between;align-items:center"><span class="cap">Biggest syllabus gaps</span>${badge("coral", `${n(d.empty_total)} Empty`, false)}</div>
        <div class="stack" style="gap:2px">${gaps}</div>
      </div>
    </div>`;
}

// tooltip for waffle cells
document.addEventListener("mouseover", (e) => {
  const c = e.target.closest(".cell"); const tip = $("#tip");
  if (!c) { tip.classList.add("hidden"); return; }
  const [code, short, st] = c.dataset.tip.split("|");
  tip.innerHTML = `<div class="t"><b class="mono">${esc(code)}</b>${stateBadge(st)}</div><div class="d">${esc(short)}</div>`;
  tip.classList.remove("hidden");
});
document.addEventListener("mousemove", (e) => {
  const tip = $("#tip"); if (tip.classList.contains("hidden")) return;
  tip.style.left = `${Math.min(e.clientX + 12, window.innerWidth - 270)}px`; tip.style.top = `${Math.max(4, e.clientY - 64)}px`;
});

// ------------------------------------------------------------------ triage
async function loadTriage() {
  const d = await api("studio_triage"); if (!d) return;
  S.triage = d; renderTriage(); refreshPipe();
}
async function refreshPipe() { const d = await api("studio_cockpit"); if (d) { S.cockpit = d; renderPipe(d.pipeline); } }
function filtered() {
  const items = (S.triage || {}).items || [];
  return S.tfilter === "all" ? items : items.filter((i) => i.type === S.tfilter);
}
function renderTriage() {
  const d = S.triage, c = d.counts, items = filtered();
  if (!S.sel || !items.some((i) => i.id === S.sel)) S.sel = items.length ? items[0].id : null;
  const pill = (k, label, cnt) => `<button class="pill ${S.tfilter === k ? "on" : ""}" data-tfilter="${k}">${label}${cnt !== undefined ? ` <span class="num">(${n(cnt)})</span>` : ""}</button>`;
  const tag = (i) => i.type === "verify" ? badge(i.uncertain ? "coral" : "amber", `P${i.priority}`, false)
    : i.type === "duplicates" ? badge("amber", i.match !== null && i.match !== undefined ? `${i.match}%` : "pair", false) : badge("coral", "no text", false);
  const more = S.tfilter !== "duplicates" && S.tfilter !== "errors" && c.verify > d.shown_verify
    ? `<div class="more-note">Showing the ${n(d.shown_verify)} most important of ${n(c.verify)}. The rest follow as these are done.</div>` : "";
  $("#triage").innerHTML = `
    <aside class="rail">
      <div class="pills">${pill("all", "All")}${pill("verify", "Verify", c.verify)}${pill("duplicates", "Duplicates", c.duplicates)}${pill("errors", "No text", c.errors)}</div>
      <div class="queue scroll" id="queue">${items.length ? items.map((i) => `<div class="qi ${i.type} ${i.id === S.sel ? "on" : ""}" data-sel="${esc(i.id)}">
          <div class="t"><span class="trunc">${esc(i.title)}</span>${tag(i)}</div><div class="s trunc">${esc(i.subtitle)}</div></div>`).join("")
        : `<div class="more-note">All caught up here.</div>`}${more}</div>
    </aside>
    <div class="stage"><div class="content scroll" id="stage"></div><div class="footer" id="sfoot"></div></div>`;
  loadDetail();
}
async function loadDetail() {
  const stage = $("#stage"), foot = $("#sfoot");
  if (!S.sel) {
    stage.innerHTML = `<div class="empty-state"><div class="ok badge emerald">✓</div><h3>Queue cleared</h3>
      <p class="muted" style="font-size:12px">Switch filters or go back to the Cockpit.</p></div>`;
    foot.innerHTML = ""; return;
  }
  const d = await api("studio_detail", { id: S.sel }); if (!d) return;
  S.detail = d;
  if (d.type === "gone") { await loadTriage(); return; }
  if (d.type === "verify") renderVerify(d, stage, foot);
  else if (d.type === "duplicates") renderDup(d, stage, foot);
  else renderErr(d, stage, foot);
  const q = document.querySelector(".qi.on"); if (q) q.scrollIntoView({ block: "nearest" });
}
function objBox(o, title) {
  return `<div class="card panel" style="display:flex;flex-direction:column;gap:12px;justify-content:space-between">
    <div><div style="display:flex;justify-content:space-between;margin-bottom:8px"><span class="cap">${title}</span>
      <span class="mono" style="font-size:12px;font-weight:600;color:var(--gold)">${esc(o.code)}</span></div>
      <div class="txt">${esc(o.text)}</div>${o.strand ? `<div class="faint" style="font-size:11px;margin-top:6px">${esc(o.strand)}</div>` : ""}</div></div>`;
}
function renderVerify(d, stage, foot) {
  const conf = d.confidence ? badge(d.confidence === "high" ? "emerald" : d.confidence === "medium" ? "amber" : "coral", `${esc(d.confidence)} confidence`, false) : "";
  let title = "", body = "";
  if (d.kind === "item") {
    title = `${esc(d.item_type)} ${esc(d.label)}`;
    const objs = d.objectives.length ? d.objectives.map((o) => `<div class="li"><span><b class="mono" style="color:var(--gold)">${esc(o.code)}</b> ${esc(o.text)}</span>
        <span class="faint">${esc(o.bloom)}${o.status === "proposed" ? " · AI" : ""}</span></div>`).join("") : `<span class="muted">No syllabus point linked yet.</span>`;
    body = `<div class="two"><div class="card panel"><div class="cap" style="margin-bottom:8px">Extracted content</div><div class="txt">${esc(d.text) || "<span class='muted'>(no text)</span>"}</div></div>
      <div class="card panel" style="display:flex;flex-direction:column;gap:12px">
        <div><div class="cap" style="margin-bottom:8px">Answer / mark scheme</div><div class="txt">${esc(d.answer) || "<span class='muted'>(none)</span>"}</div></div>
        ${d.marks ? `<div class="faint" style="font-size:11px">${esc(d.marks)} mark(s)</div>` : ""}
        <div class="quote"><span class="cap">Linked syllabus points</span><div class="list" style="border:0;padding:0;background:none">${objs}</div></div></div></div>`;
  } else if (d.kind === "mapping") {
    title = `${esc(d.key)} → ${esc(d.objective.code)}${d.bloom ? ` (${esc(d.bloom)})` : ""}`;
    body = `<div class="two"><div class="card panel"><div class="cap" style="margin-bottom:8px">Extracted ${esc(d.item_type) || "content"}</div><div class="txt">${esc(d.text) || "<span class='muted'>(no text)</span>"}</div></div>
      <div style="display:flex;flex-direction:column;gap:12px">${objBox(d.objective, "Proposed syllabus point")}
        <div class="quote"><span class="cap">AI reason</span>${esc(d.rationale) || "—"}</div>
        <div class="quote"><span class="cap">Evidence quoted</span>${esc(d.evidence) || "none cited"}</div></div></div>`;
  } else {
    title = `${esc(d.before.code)} before ${esc(d.after.code)}`;
    body = `<div class="two">${objBox(d.before, "Comes first")}${objBox(d.after, "Builds on it")}</div>
      <div class="quote"><span class="cap">Reason</span>${esc(d.rationale) || "—"} · evidence: ${esc(d.evidence) || "none cited"}</div>`;
  }
  const item = (S.triage.items.find((i) => i.id === d.id) || {});
  stage.innerHTML = `<div class="inner">
    <div class="meta"><div><div style="display:flex;gap:8px;flex-wrap:wrap">${badge("coral", `Priority ${item.priority ?? ""}`, false)}${conf}
      ${d.source ? badge("slate", esc(d.source), false) : ""}${d.page ? badge("slate", `p. ${esc(d.page)}`, false) : ""}</div>
      <h2>${title}</h2></div><span class="cap">${esc(d.kind)}</span></div>
    ${body}
    <input class="note" id="note" type="text" placeholder="Reviewer note or reason for a correction (optional for Approve)">
  </div>`;
  foot.innerHTML = `<span class="muted" style="font-size:12px">Decide</span><div class="acts">
    <button class="btn" data-dec="skip">Skip <kbd>S</kbd></button>
    <button class="btn danger" data-dec="reject">Reject <kbd>R</kbd></button>
    ${d.kind !== "prerequisite" ? `<button class="btn" data-dec="correct">Correct <kbd>C</kbd></button>` : ""}
    <button class="btn gold" data-dec="approve">Approve <kbd>A</kbd></button></div>`;
}
function renderDup(d, stage, foot) {
  const side = (x, label, cls) => `<div class="card panel" style="display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;justify-content:space-between"><span class="cap">${label}</span>${badge(cls, `${n(x.items)} items`, false)}</div>
    <div style="font-size:14px;font-weight:600;word-break:break-all">${esc(x.title)}</div>
    <div class="muted num" style="font-size:12px">${esc(x.subject)} · ${esc(x.file)}${x.imported ? ` · imported ${esc(x.imported)}` : ""}</div>
    <div class="muted" style="font-size:12px">${x.ai_runs ? `${n(x.ai_runs)} AI run(s)` : "Not processed yet"}${d.keeper === x.key ? " · <b style='color:#34D399'>stays</b>" : ""}</div>
    <div><button class="btn" data-open-dup="${esc(x.key)}">Open</button></div></div>`;
  stage.innerHTML = `<div class="inner">
    <div class="meta"><div>${badge("amber", "Possible duplicate", false)}<h2>${esc(d.a.title)}</h2></div>
      ${d.match !== null && d.match !== undefined ? badge("coral", `${d.match}% text match`, false) : badge("slate", esc(d.reasons.join(", ")), false)}</div>
    <div class="two">${side(d.a, "Document A", "emerald")}${side(d.b, "Document B", "amber")}</div>
    <div class="quote">${d.keeper ? "<b>Same document</b> removes the unprocessed copy (after a backup) and keeps the processed one."
      : "Both copies are processed, so both stay; <b>Same document</b> opens the Duplicates page to decide."} <b>Not the same</b> is remembered.</div></div>`;
  foot.innerHTML = `<span class="muted" style="font-size:12px">Duplicate</span><div class="acts">
    <button class="btn" data-dec="skip">Skip <kbd>S</kbd></button>
    <button class="btn" data-dec="not_same">Not the same <kbd>R</kbd></button>
    <button class="btn gold" data-dec="same">Same document <kbd>A</kbd></button></div>`;
}
function renderErr(d, stage, foot) {
  stage.innerHTML = `<div class="inner">
    <div class="meta"><div>${badge("coral", "No readable text", false)}<h2>${esc(d.title)}</h2>
      <p class="muted" style="font-size:12px;margin:4px 0 0">${esc(d.subject)} · ${esc(d.key)} · ${d.pages ? `${n(d.pages)} pages` : "pages unknown"}${d.pages_text ? `, ${n(d.pages_text)} with text` : ""}</p></div></div>
    <div class="card panel"><div class="txt" style="font-size:13px">The AI step needs text. Scanned pages can be read with Windows' own OCR
      (<b>Read text again</b>), or open the original to check the file.</div></div></div>`;
  foot.innerHTML = `<span class="muted" style="font-size:12px">Document</span><div class="acts">
    <button class="btn" data-dec="skip">Skip <kbd>S</kbd></button>
    <button class="btn" data-open-src="${d.source_id}">Open original</button>
    <button class="btn gold" data-dec="ocr">Read text again <kbd>A</kbd></button></div>`;
}
async function decide(action) {
  if (S.busy || !S.detail) return;
  const d = S.detail, note = ($("#note") || {}).value || "";
  const items = filtered(), idx = items.findIndex((i) => i.id === d.id);
  const nextId = () => { const rest = items.filter((i) => i.id !== d.id); return rest.length ? rest[Math.min(idx, rest.length - 1)].id : null; };
  if (action === "skip") {                     // move to the end of the list for this sitting
    const all = S.triage.items, k = all.findIndex((i) => i.id === d.id);
    if (k >= 0) all.push(all.splice(k, 1)[0]);
    S.sel = nextId(); renderTriage(); return;
  }
  S.busy = true;
  try {
    let r = null;
    if (action === "approve" || action === "reject" || action === "not_same") r = await api("studio_decide", { id: d.id, action, note });
    else if (action === "correct") r = await api("studio_correct", { id: d.id, note });
    else if (action === "same") r = await api("studio_same", { id: d.id });
    else if (action === "ocr") r = await api("studio_read_text", { source_id: d.source_id });
    if (r && r.done) {
      toast({ approve: "Approved", reject: "Rejected", correct: "Corrected", not_same: "Marked as different", same: "Duplicate resolved",
        ocr: "Reading the text again in the background" }[action] || "Done");
      if (action === "ocr") { S.sel = nextId(); renderTriage(); }
      else { S.sel = nextId(); await loadTriage(); }
    }
  } finally { S.busy = false; }
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#viewer") && !$("#viewer").classList.contains("hidden")) { $("#viewer").classList.add("hidden"); return; }
  if (S.view !== "triage" || S.legacy || !S.detail) return;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (e.ctrlKey || e.altKey || e.metaKey) return;
  const k = e.key.toLowerCase(), t = S.detail.type;
  const map = t === "verify" ? { a: "approve", r: "reject", c: "correct", s: "skip" }
    : t === "duplicates" ? { a: "same", r: "not_same", s: "skip" } : { a: "ocr", s: "skip" };
  if (k === "c" && S.detail.kind === "prerequisite") return;
  if (map[k]) { e.preventDefault(); decide(map[k]); }
  if (k === "arrowdown" || k === "arrowup") {
    const items = filtered(), i = items.findIndex((x) => x.id === S.sel), j = i + (k === "arrowdown" ? 1 : -1);
    if (items[j]) { e.preventDefault(); S.sel = items[j].id; renderTriage(); }
  }
});

// ------------------------------------------------------------------ vault
function renderVaultShell() {
  const seg = (m, label) => `<button class="${S.vmode === m ? "on" : ""}" data-vmode="${m}">${label}</button>`;
  $("#vault").innerHTML = `
    <div class="bar"><div class="seg">${seg("files", "Files")}${seg("items", "Items")}${seg("search", "Full-text search")}</div>
      <div class="search">${searchIcon}<input id="vq" type="text" value="${esc(S.vquery)}" placeholder="${S.vmode === "search" ? "Search the words inside every document (e.g. hypotenuse)" : S.vmode === "items" ? "Item ID, words, question number (7a) or document" : "Title, file name or ID"}">
        <select id="vs"><option value="">All subjects</option>${Object.entries(SUBJ).map(([k, v]) => `<option value="${k}" ${S.vsubject === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
      <button class="btn gold" data-legacy="repository" title="Import PDFs and manage documents">+ Import</button></div>
    <div class="telemetry" id="vt"></div>
    <div class="pane scroll" id="vp"></div>
    <div class="drawer hidden" id="drawer"></div>`;
  let timer = null;
  $("#vq").addEventListener("input", (e) => { S.vquery = e.target.value; clearTimeout(timer); timer = setTimeout(loadVault, 250); });
  $("#vs").addEventListener("change", (e) => { S.vsubject = e.target.value; loadVault(); });
}
async function loadVault() {
  const args = { subject: S.vsubject, query: S.vquery };
  const pane = $("#vp"); if (!pane) return;
  if (S.vmode === "files") {
    const d = await api("studio_files", args); if (!d) return;
    const k = d.knowledge || {};
    $("#vt").innerHTML = `<div><b class="num">${n(k.searchable)} / ${n(k.documents)}</b> searchable<span class="sep">·</span><b class="num">${n(k.pages_text)}</b> pages with text
      <span class="sep">·</span><b class="num">${n(k.pages_ocr)}</b> read by OCR<span class="sep">·</span><span style="color:#F87171"><b class="num" style="color:#F87171">${n(k.pages_empty)}</b> unreadable</span></div>
      <span class="faint">${n(d.rows.length)} documents · click a row to inspect</span>`;
    pane.innerHTML = d.rows.length ? `<table><thead><tr><th>Document</th><th>Kind</th><th>Pages</th><th class="r">Items</th><th class="r">Pipeline</th></tr></thead><tbody>
      ${d.rows.map((f) => { const pct = f.pages ? Math.round(100 * f.pages_text / f.pages) : 0;
        const ai = f.ai === "done" ? "b-emerald" : f.ai === "no_text" ? "b-coral" : "b-amber";
        const ver = f.verify === "done" ? `<span class="dot s b-emerald"></span>` : `<span class="ring-o"></span>`;
        return `<tr class="click" data-src="${f.source_id}"><td><div style="display:flex;align-items:center;gap:10px"><span class="dot k-${f.subject}" title="${SUBJ[f.subject] || ""}"></span>
          <span class="trunc" style="font-weight:500;max-width:460px">${esc(f.title)}</span></div></td><td class="muted">${esc(f.kind)}</td>
          <td class="num"><span class="minibar"><div class="${pct === 100 ? "b-emerald" : "b-coral"}" style="width:${pct}%"></div></span> <span class="muted" style="font-size:11px">${n(f.pages_text)}/${n(f.pages)}</span></td>
          <td class="r num" style="font-weight:500;color:var(--t3)">${n(f.items)}</td>
          <td class="r"><span class="flags" title="${esc(f.ai_label)} · ${esc(f.verify_label)}"><span><span class="dot s ${f.pages_text ? "b-emerald" : "b-coral"}"></span>Text</span>
            <span><span class="dot s ${ai}"></span>AI</span><span>${ver}Verified</span></span></td></tr>`; }).join("")}</tbody></table>`
      : `<div class="more-note">No documents match.</div>`;
  } else if (S.vmode === "items") {
    const d = await api("studio_items", args); if (!d) return;
    $("#vt").innerHTML = `<span><b class="num">${n(d.rows.length)}</b> items${d.rows.length >= 200 ? " (first 200)" : ""}</span><span class="faint">Find any question, mark scheme or guidance by ID, words or question number</span>`;
    pane.innerHTML = `<table><thead><tr><th>ID</th><th>Type</th><th>Q</th><th>Status</th><th>Confidence</th><th>Text</th></tr></thead><tbody>
      ${d.rows.map((i) => `<tr><td class="mono" style="font-size:11px;color:var(--t3)">${esc(i.key)}</td><td class="muted">${esc(i.type)}</td><td class="num">${esc(i.q)}</td>
        <td>${badge(i.status === "verified" ? "emerald" : i.status === "rejected" ? "coral" : "slate", esc(i.status), false)}</td>
        <td>${i.confidence ? badge(i.confidence === "high" ? "emerald" : i.confidence === "medium" ? "amber" : "coral", esc(i.confidence), false) : ""}</td>
        <td class="trunc" style="max-width:520px;color:var(--t2)" title="${esc(i.doc)}">${esc(i.text)}</td></tr>`).join("")}</tbody></table>`;
  } else {
    const d = await api("studio_search", args); if (!d) return;
    $("#vt").innerHTML = `<span>${d.empty ? "Type a word or phrase to search inside every document" : `<b class="num">${n(d.rows.length)}</b> matches`}</span><span class="faint">Searches the text and OCR of all documents</span>`;
    pane.innerHTML = d.rows.map((m) => `<div class="card hit click" data-src="${m.source_id}"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px">
        <b>${esc(m.title)}</b>${m.pages ? badge("slate", esc(m.pages), false) : ""}</div><div class="snip">${m.snippet}</div></div>`).join("")
      || (d.empty ? "" : `<div class="more-note">No matches.</div>`);
  }
}
async function openInspector(id) {
  const d = await api("studio_inspector", { source_id: id }); if (!d || d.gone) return;
  const dr = $("#drawer"); if (!dr) return;
  const types = Object.entries(d.by_type).map(([k, v]) => `<div class="li"><span class="muted">${esc(k)}</span><b class="num">${n(v)}</b></div>`).join("") || `<span class="muted">Nothing extracted yet.</span>`;
  dr.innerHTML = `<div class="dh"><span class="cap">Document</span><button class="iconbtn" data-act="close-drawer">✕</button></div>
    <div class="db scroll"><div><span class="mono faint" style="font-size:11px">${esc(d.key)}</span><div style="font-size:14px;font-weight:600;margin-top:2px;user-select:text">${esc(d.title)}</div>
      <div style="display:flex;gap:6px;margin-top:8px;flex-wrap:wrap">${badge("slate", esc(d.subject), false)}${badge("slate", esc(d.type), false)}${d.series ? badge("slate", esc(d.series), false) : ""}</div></div>
      <div class="kv"><div><div class="k">Pages with text</div><div class="v">${n(d.pages_text)} / ${n(d.pages)}</div></div><div><div class="k">Extracted items</div><div class="v">${n(d.items)}</div></div></div>
      <div class="list"><span class="cap" style="font-size:10px">Pipeline</span><div class="li"><span class="muted">AI step</span><b>${esc(d.ai)}</b></div><div class="li"><span class="muted">Checking</span><b>${esc(d.verify)}</b></div></div>
      <div class="list"><span class="cap" style="font-size:10px">Items by type</span>${types}</div>
      ${d.file ? `<div class="faint" style="font-size:11px;word-break:break-all">${esc(d.file)}</div>` : ""}</div>
    <div class="df"><button class="btn" data-open-src="${d.source_id}">Open original</button>
      <button class="btn gold" data-ai-src="${d.source_id}" ${d.ai_state === "no_text" ? "disabled" : ""}>AI step</button></div>`;
  dr.classList.remove("hidden");
}

// ------------------------------------------------------------------ curriculum
async function loadCurriculum(code) {
  const d = await api("studio_curriculum", { subject: S.csubject }); if (!d) return;
  const pill = (k, label) => `<button class="pill ${S.csubject === k ? "on" : ""}" data-csubj="${k}">${label}</button>`;
  $("#curriculum").innerHTML = `
    <div class="bar"><div style="display:flex;align-items:center;gap:12px">${badge("emerald", `Stage 9 · ${n(d.total)} syllabus points`)}
      <div style="display:flex;gap:4px">${pill("", "All")}${Object.entries(SUBJ).map(([k, v]) => pill(k, v)).join("")}</div></div>
      <button class="btn gold" data-legacy="curriculum">+ Import / update</button></div>
    <div class="groups scroll" id="groups">${d.groups.map((g, i) => {
      const key = `${g.subject}|${g.strand}`, shut = !!S.collapsed[key];
      return `<div class="card grp"><button data-toggle="${esc(key)}"><span class="l"><span class="faint" style="width:12px">${shut ? "▸" : "▾"}</span>
          <span class="dot k-${g.subject}"></span><span>${esc(g.strand)}</span><span class="faint" style="font-weight:400">(${g.items.length})</span></span>
          <span class="muted" style="font-weight:400;font-size:11px">${esc(g.subject_name)}</span></button>
        ${shut ? "" : `<table><tbody>${g.items.map((o) => `<tr class="click" data-point="${esc(o.code)}" id="pt-${esc(o.code)}">
          <td class="mono">${esc(o.code)}</td><td class="txt">${esc(o.text)}${o.gaps.length && o.state !== "empty" ? `<div style="color:#F87171;font-size:11px;margin-top:2px">${esc(o.gaps.join(" · "))}</div>` : ""}</td>
          <td class="counts num" title="Textbook · workbook · paper questions (with mark scheme)">${n(o.textbook)} · ${n(o.workbook)} · ${n(o.papers)}${o.papers ? ` (${n(o.ms)} MS)` : ""}</td>
          <td class="r" style="width:110px">${stateBadge(o.state)}</td></tr>`).join("")}</tbody></table>`}</div>`; }).join("")
      || `<div class="more-note">No syllabus points yet. Use Import / update to load the curriculum.</div>`}</div>
    <div class="drawer hidden" id="pdrawer"></div>`;
  if (code) { const row = document.getElementById(`pt-${code}`); if (row) { row.scrollIntoView({ block: "center" }); row.style.outline = "1px solid var(--gold)"; openPoint(code); } }
}
async function openPoint(code) {
  const d = await api("studio_point", { code }); if (!d || d.gone) return;
  const dr = $("#pdrawer"); if (!dr) return;
  S.pcode = d.code;
  const order = ["Textbook", "Workbook / worksheet", "Past / sample papers", "Other"];
  const kinds = order.filter((k) => d.links.some((x) => x.kind === k)).concat([...new Set(d.links.map((x) => x.kind))].filter((k) => !order.includes(k)));
  const links = d.links.length ? kinds.map((k) => { const xs = d.links.filter((x) => x.kind === k);
    return `<div class="lgroup"><span class="cap" style="font-size:10px">${esc(k)} (${xs.length})</span>${xs.map((x) => `<button class="li link" data-link="${esc(x.key)}" title="See exactly what this is and the page it comes from">
      <span style="min-width:0"><b>${esc(x.what)}</b>${x.page ? ` <span class="faint">· p. ${esc(x.page)}</span>` : ""}<br><span class="faint trunc" style="display:block;max-width:250px;font-size:11px">${esc(x.doc)}</span></span>
      <span style="text-align:right;white-space:nowrap">${x.ms === true ? badge("emerald", "MS", false) : x.ms === false ? badge("coral", "no MS", false) : ""}<br><span class="faint" style="font-size:10px">${x.checked ? "checked" : "AI only"} · View ›</span></span></button>`).join("")}</div>`; }).join("")
    : `<span class="muted">Nothing linked yet.</span>`;
  dr.innerHTML = `<div class="dh"><span class="cap">Syllabus point</span><button class="iconbtn" data-act="close-pdrawer">✕</button></div>
    <div class="db scroll"><div><span class="mono" style="font-weight:600;color:var(--gold)">${esc(d.code)}</span> ${stateBadge(d.state)}
      <div style="font-size:13px;margin-top:6px;line-height:1.5;user-select:text">${esc(d.text)}</div><div class="faint" style="font-size:11px;margin-top:4px">${esc(d.strand)}</div></div>
      ${d.gaps.length ? `<div class="quote" style="color:#F87171">${esc(d.gaps.join(" · "))}</div>` : ""}
      <div class="list"><span class="cap" style="font-size:10px">Linked content (${d.links.length}) - click one to see it</span>${links}</div></div>`;
  dr.classList.remove("hidden");
}

// ------------------------------------------------------------------ viewer (v0.16.4): exactly what is linked
async function openLink(key) {
  const d = await api("studio_link", { key, code: S.pcode || null }); if (!d || d.gone) return;
  let v = $("#viewer");
  if (!v) { v = document.createElement("div"); v.id = "viewer"; v.className = "viewer"; document.body.appendChild(v); }
  const L = d.link;
  const block = (cap, text) => text ? `<div class="quote"><span class="cap">${cap}</span><div class="vtext">${esc(text)}</div></div>` : "";
  v.innerHTML = `<div class="vh"><div><span class="cap">${esc(d.kind)}</span><div style="font-weight:600;font-size:14px">${esc(d.doc)}</div>
      <div class="faint" style="font-size:11px">${esc(d.type)}${d.label ? ` ${esc(d.label)}` : ""} · ${d.page_ref ? `page ${esc(d.page_ref)}` : "no page recorded"} · ${esc(d.status)}${d.confidence ? ` · AI confidence ${esc(d.confidence)}` : ""} · <span class="mono">${esc(d.key)}</span></div></div>
      <div style="display:flex;gap:8px"><button class="btn" data-act="open-doc" data-sid="${d.source_id}">Open whole document</button><button class="iconbtn" data-act="close-viewer">✕</button></div></div>
    <div class="vb scroll"><div class="vside">
      ${block("Text the AI took from the page", d.text)}${block("Answer", d.answer)}
      ${d.ms ? block(`Linked mark scheme${d.ms.page ? ` (p. ${d.ms.page})` : ""}`, [d.ms.text, d.ms.answer].filter(Boolean).join("\n")) : ""}
      ${L ? `<div class="quote"><span class="cap">Why it is linked to ${esc(S.pcode || "")}</span><div class="vtext">${esc(L.rationale || "No reason recorded.")}</div>
        <div class="faint" style="font-size:11px;margin-top:6px">${L.source_evidence ? `Evidence: ${esc(L.source_evidence)} · ` : ""}Bloom: ${esc(L.bloom_level || "not set")} · link ${esc(L.status)}${L.confidence ? ` · ${esc(L.confidence)}` : ""}</div></div>` : ""}
    </div><div class="vpages">${d.why ? `<div class="more-note">${esc(d.why)}</div>`
      : d.pages.map((p) => `<figure class="vpage" id="vp-${p}"><figcaption>Page ${p} of this file${d.how ? ` · ${esc(d.how)}` : ""}${d.page_ref ? ` · the AI wrote p. ${esc(d.page_ref)}` : ""}</figcaption><div class="vload">Loading page ${p}…</div></figure>`).join("")}</div></div>`;
  v.classList.remove("hidden");
  for (const p of d.pages) {                 // one page at a time, so the text shows straight away
    const r = await api("studio_page", { key, page: p });
    const fig = document.getElementById(`vp-${p}`); if (!fig || !r) continue;
    fig.querySelector(".vload").outerHTML = r.src ? `<img alt="Page ${p}" src="${r.src}">` : `<div class="more-note">${esc(r.error || "")}</div>`;
  }
}

// ------------------------------------------------------------------ menus
function openMenu(anchor, items) {
  document.querySelectorAll(".menu").forEach((m) => m.remove());
  const r = anchor.getBoundingClientRect(), m = document.createElement("div"); m.className = "menu";
  m.innerHTML = items.map(([page, label]) => `<button data-legacy="${page}">${label}</button>`).join("");
  m.style.top = `${r.bottom + 6}px`; m.style.right = `${window.innerWidth - r.right}px`;
  document.body.appendChild(m);
}

// ------------------------------------------------------------------ clicks
document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, [data-sel], [data-src], [data-point], .cell, .brand");
  if (!e.target.closest(".menu") && !e.target.closest("#more-btn")) document.querySelectorAll(".menu").forEach((m) => m.remove());
  if (!t) return;
  const ds = t.dataset;
  if (t.classList.contains("cell")) { show("curriculum", { subject: ds.subj, code: ds.code }); return; }
  if (t.id === "more-btn") { openMenu(t, [["repository", "Documents (classic)"], ["verification", "Verification (classic)"], ["allitems", "All items (classic)"],
    ["duplicates", "Duplicates (classic)"], ["knowledge", "Knowledge search (classic)"], ["curriculum", "Curriculum (classic)"], ["errorlog", "Improvement log"]]); return; }
  if (t.id === "settings-btn") { legacy("settings"); return; }
  if (ds.legacy) { document.querySelectorAll(".menu").forEach((m) => m.remove()); legacy(ds.legacy); return; }
  if (ds.view) { show(ds.view); return; }
  if (ds.go) { show(ds.go, { filter: ds.filter, mode: ds.mode, subject: ds.subject, code: ds.code }); return; }
  if (ds.act === "run-ai") { api("studio_run_ai", {}); return; }
  if (ds.act === "close-drawer") { $("#drawer").classList.add("hidden"); return; }
  if (ds.link) { openLink(ds.link); return; }
  if (ds.act === "close-viewer") { $("#viewer").classList.add("hidden"); return; }
  if (ds.act === "open-doc") { api("studio_open_original", { source_id: Number(ds.sid) }); return; }
  if (ds.act === "close-pdrawer") { $("#pdrawer").classList.add("hidden"); return; }
  if (ds.tfilter) { S.tfilter = ds.tfilter; S.sel = null; renderTriage(); return; }
  if (ds.sel) { S.sel = ds.sel; document.querySelectorAll(".qi").forEach((q) => q.classList.toggle("on", q.dataset.sel === ds.sel)); loadDetail(); return; }
  if (ds.dec) { decide(ds.dec); return; }
  if (ds.openSrc) { api("studio_open_original", { source_id: Number(ds.openSrc) }); return; }
  if (ds.openDup) { api("studio_open_original", { source_key: ds.openDup }); return; }
  if (ds.aiSrc) { api("studio_run_ai", { source_id: Number(ds.aiSrc) }); return; }
  if (ds.vmode) { S.vmode = ds.vmode; renderVaultShell(); loadVault(); return; }
  if (ds.src) { openInspector(Number(ds.src)); return; }
  if (ds.csubj !== undefined) { S.csubject = ds.csubj; loadCurriculum(); return; }
  if (ds.toggle) { S.collapsed[ds.toggle] = !S.collapsed[ds.toggle]; loadCurriculum(); return; }
  if (ds.point) { openPoint(ds.point); return; }
});

// ------------------------------------------------------------------ events from the app
function onEvent(name, payload) {
  let p = null; try { p = payload ? JSON.parse(payload) : null; } catch (e) { p = payload; }
  if (name === "data") {
    if (S.legacy) { refreshPipe(); return; }
    if (S.view === "cockpit") loadCockpit();
    else if (S.view === "triage") loadTriage();
    else if (S.view === "vault") { loadVault(); refreshPipe(); }
    else if (S.view === "curriculum") { loadCurriculum(); refreshPipe(); }
  } else if (name === "legacy") {
    S.legacy = p && p.page; setTabs();
  } else if (name === "go") {
    show((p && p.view) || "cockpit", (p && p.args) || {});
  }
}

function boot() {
  new QWebChannel(qt.webChannelTransport, async (ch) => {
    bridge = ch.objects.bridge;
    bridge.event.connect(onEvent);
    await show("cockpit");
    document.body.dataset.ready = "1";
    api("ready");
  });
}
if (window.qt && window.qt.webChannelTransport) boot();
