// The lesson brief (0.18.0): the server builds the tutor's instructions for one lesson, so the app on a learner's
// computer never holds the teaching rules or the question and mark-scheme content (owner, 6 Dec 2026).
//
// Everything here is ASSEMBLY. The wording (rules, teaching methods, plans, section titles, the report example) is
// the "charter", a JSON file the owner keeps in the Drive master folder and publishes from CamJr Studio. The lesson
// content (objectives, example questions, mark schemes, scope) is the export the Studio publishes. This file never
// contains either, so the public repository holds neither.
//
// It follows app/core/prompts.py build_prompt (template prompt-templates/2), claude style (tags).

export const MAX_OBJECTIVES = 3;
const MAX_EXAMPLES = 6;
const MAX_EXAMPLES_REASSESS = 8;
const MAX_SCOPE = 6;
const SUBJECTS = ['MATH', 'ENG', 'SCI'];
const STATUS_STRONG = ['demonstrated_understanding', 'secure', 'mastered', 'confirmed'];
const STATUS_MIDDLE = ['practising', 'developing', 'needs_review'];

const str = (v, n = 400) => (typeof v === 'string' ? v.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '').slice(0, n) : '');
const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const clone = (o) => JSON.parse(JSON.stringify(o));

export class BriefError extends Error {
  constructor(code, message) { super(message); this.code = code; }
}

// ------------------------------------------------------------------ what the app may send
/** Cleans what the learner's computer sent. It cannot name content; it can only choose among published lessons. */
export function cleanRequest(body, charter) {
  const subject = body.subject;
  if (!SUBJECTS.includes(subject)) throw new BriefError('bad_subject', 'Say which subject this is (MATH, ENG or SCI).');
  const codes = Array.isArray(body.lo_codes) ? body.lo_codes.map((c) => str(c, 40)).filter(Boolean) : [];
  if (codes.length < 1 || codes.length > MAX_OBJECTIVES) throw new BriefError('bad_lesson', `Choose 1 to ${MAX_OBJECTIVES} objectives.`);
  const types = Object.keys(charter.session_types || {});
  const sessionType = types.includes(body.session_type) ? body.session_type : 'tutoring';
  const plan = Array.isArray(body.plan)
    ? body.plan.slice(0, 20).map((a) => ({ id: str(a && a.id, 12), skip: !!(a && a.skip) })).filter((a) => a.id) : [];
  const spec = {};
  const base = charter.english_spec_default || {};
  const given = body.english_spec && typeof body.english_spec === 'object' ? body.english_spec : {};
  for (const k of Object.keys(base)) spec[k] = given[k] === undefined ? base[k] : str(given[k], 300);
  const snap = body.snapshot && typeof body.snapshot === 'object' ? body.snapshot : {};
  const evidence = {};
  for (const c of codes) {
    const e = (snap.evidence && snap.evidence[c]) || {};
    const bloom = {};
    if (e.bloom && typeof e.bloom === 'object') for (const [k, v] of Object.entries(e.bloom).slice(0, 6)) bloom[str(k, 20)] = str(String(v), 20);
    evidence[c] = { status: str(e.status, 40) || 'not_started', score: num(e.score), attempts: num(e.attempts) || 0,
      support: str(e.support, 40), bloom };
  }
  const prereqStatus = {};
  if (snap.prereq_status && typeof snap.prereq_status === 'object') {
    for (const [k, v] of Object.entries(snap.prereq_status).slice(0, 40)) prereqStatus[str(k, 40)] = str(v, 40) || 'unknown';
  }
  const openErrors = (Array.isArray(snap.open_errors) ? snap.open_errors : []).slice(0, 5).map((e) => ({
    lo_code: str(e && e.lo_code, 40), diagnosis_status: str(e && e.diagnosis_status, 40),
    recurrence_count: num(e && e.recurrence_count) || 1, description: str(e && e.description, 400) })).filter((e) => codes.includes(e.lo_code));
  const lastSession = {};
  for (const c of codes) {
    const l = (snap.last_session && snap.last_session[c]) || {};
    if (l.gaps || l.next_step) lastSession[c] = { gaps: str(l.gaps, 500), next_step: str(l.next_step, 500) };
  }
  return { subject, codes, sessionType, plan, spec, sessionRef: str(body.session_ref, 60) || 'session',
    evidence, prereqStatus, openErrors, lastSession, approachChange: !!snap.approach_change };
}

// ------------------------------------------------------------------ sections
function planFor(charter, subject, sessionType, chosen) {
  const plans = (charter.plans || {})[subject] || {};
  const base = plans[sessionType] || ((charter.plans || {}).common || {})[sessionType] || plans.tutoring || [];
  const skip = new Set(chosen.filter((a) => a.skip).map((a) => a.id));
  return base.map((a) => ({ ...a, skip: skip.has(a.id) }));
}

function rulesFor(charter, subject, approachChange) {
  const r = charter.rules || {};
  const out = [...(r.common || []), ...(r[subject] || [])];
  if (subject === 'MATH' || subject === 'SCI') if (r.pictures) out.push(r.pictures);
  if (approachChange && r.approach_change) out.unshift(r.approach_change);
  return out;
}

function approachLines(charter, evidence) {
  let start = (charter.rung_start || {}).novice || '1 remember / 2 understand';
  for (const ev of Object.values(evidence)) {
    if (STATUS_STRONG.includes(ev.status)) start = (charter.rung_start || {}).strong || start;
    else if (STATUS_MIDDLE.includes(ev.status)) start = (charter.rung_start || {}).middle || start;
  }
  return [charter.methods_head, ...charter.teaching_methods.map((m) => `- ${m}`), '', charter.bloom_head,
    ...charter.bloom_ladder.map((m) => `- ${m}`), `- ${String(charter.start_line).replace('{start}', start)}`];
}

function objectiveLines(objs, req) {
  return objs.map((o) => {
    let line = `${o.lo_code}: ${o.lo_text}`;
    if (o.plain_language) line += `\n  In plain words: ${o.plain_language}`;
    if (o.source_ref) line += `\n  Source: ${o.source_ref}${o.source_page ? `, page ${o.source_page}` : ''}`;
    if (o.topic_name) line += `\n  Strand: ${o.topic_name}`;
    if ((o.before || []).length) line += `\n  Comes after: ${o.before.join('; ')}`;
    if ((o.after || []).length) line += `\n  Leads to: ${o.after.join('; ')}`;
    return line;
  });
}

function evidenceLines(req) {
  const out = [];
  for (const [code, ev] of Object.entries(req.evidence)) {
    const bits = [`${code}: status ${ev.status.replace(/_/g, ' ')}`];
    if (ev.score !== null) bits.push(`latest accepted score ${ev.score.toFixed(0)}%`);
    if (ev.attempts) bits.push(`${ev.attempts} accepted items`);
    if (ev.support) bits.push(`support usually needed: ${ev.support}`);
    const b = Object.entries(ev.bloom);
    if (b.length) bits.push(`by level: ${b.map(([k, v]) => `${k} ${v}`).join(', ')}`);
    out.push(bits.join('; '));
  }
  for (const e of req.openErrors) {
    out.push(`Open difficulty on ${e.lo_code} (${e.diagnosis_status}, seen ${e.recurrence_count}x): ${e.description}`);
  }
  for (const [code, l] of Object.entries(req.lastSession)) {
    if (l.gaps) out.push(`Last session on ${code} - gaps: ${l.gaps}`);
    if (l.next_step) out.push(`Last session on ${code} - agreed next step: ${l.next_step}`);
  }
  return out.length ? out : ['No accepted evidence yet for these objectives.'];
}

function exampleBlock(q) {
  const status = q.checked ? 'checked' : 'not yet checked - use with care';
  let ref = q.source_title || 'Repository';
  if (q.edition) ref += `, ${q.edition}`;
  if (q.page_ref) ref += `, page ${q.page_ref}`;
  const label = `${q.question_label || ''}${q.subpart_label || ''}`;
  const lines = [`[example ${q.item_key}] (${status}; ${ref}${label ? `; question ${label}` : ''}`
    + `${q.max_marks ? `; ${q.max_marks} marks` : ''}${q.bloom_level ? `; Bloom ${q.bloom_level}` : ''})`, q.body_text || ''];
  for (const a of q.assets || []) {
    const what = `${a.kind || 'figure'}${a.page_ref ? `, page ${a.page_ref}` : ''}`;
    lines.push(`Figure (${what}): ${a.description || ''}${a.content ? `\n${a.content}` : ''}`);
  }
  const rows = (q.mark_schemes || []).map((m) => String(m || '').trim()).filter(Boolean);
  if (rows.length) lines.push(`Its mark scheme (shows how marks are earned and lost):\n${rows.join('\n')}`);
  else if (q.answer_text) lines.push(`Its answer: ${q.answer_text}`);
  return lines.join('\n');
}

function excerptBlock(e) {
  let ref = e.source_title || 'Source';
  if (e.edition) ref += `, ${e.edition}`;
  if (e.page_ref) ref += `, page ${e.page_ref}`;
  const status = e.checked ? '' : ' (unverified extraction)';
  return `[${e.source_key || ''} | ${ref}${status}]\n${String(e.body_text || '').trim()}`;
}

function scopeLines(charter, scope) {
  if (!scope.length) return [charter.scope_head, charter.scope_none];
  const out = [charter.scope_head];
  for (const e of scope) {
    let ref = e.source_title || 'Book';
    if (e.page_ref) ref += `, page ${e.page_ref}`;
    const kind = String(e.source_type || '').replace(/_/g, ' ');
    out.push(`[${kind || 'book'} | ${ref}]\n${String(e.body_text || '').trim()}`);
  }
  return out;
}

function englishLines(spec) {
  return Object.entries(spec).map(([k, v]) => {
    const name = k.replace(/_/g, ' ');
    return `${name.charAt(0).toUpperCase()}${name.slice(1)}: ${v || 'none specified'}`;
  });
}

/** The report example the tutor ends with; the app's own checker reads it afterwards. */
function reportExample(charter, req, plan) {
  const ex = (((charter.report || {}).example || {})[req.subject]);
  if (!ex) throw new BriefError('lesson_not_ready', 'The lesson wording is not complete on the server yet.');
  const lo = req.codes[0];
  const e = JSON.parse(JSON.stringify(ex).split('{{LO}}').join(lo));
  e.workflow = charter.report.workflow_id;
  e.session_ref = req.sessionRef;
  e.subject = req.subject;
  e.session_type = req.sessionType;
  e.objectives_addressed = req.codes;
  e.activities = plan.map((a) => ({ activity_id: a.id, status: charter.report.activity_status, note: null }));
  return e;
}

function reportLines(charter, req, plan) {
  const rep = charter.report;
  return [
    ...rep.common,
    `Item purpose: ${(rep.purpose_guide || {})[req.sessionType] || (rep.purpose_guide || {}).tutoring || ''}`,
    ...rep.after_common,
    `Report schema example:\n${JSON.stringify(reportExample(charter, req, plan), null, 2)}`,
  ];
}

const tagLines = (k, lines) => (k === 'rules' || k === 'reminder' ? lines.map((l) => `- ${l}`) : lines);

function format(charter, sections) {
  const keys = (charter.order || []).filter((k) => sections[k] && sections[k].length);
  const parts = [charter.intro];
  for (const k of keys) {
    const tag = k === 'context' ? 'session_context' : k;
    parts.push(`<${tag}>\n${tagLines(k, sections[k]).join('\n')}\n</${tag}>`);
  }
  return parts.join('\n\n');
}

// ------------------------------------------------------------------ the brief
/**
 * charter: the published wording. lessons: { lo_code: exported objective }. req: cleanRequest(...).
 * Returns { text, included, omitted, template_version }.
 */
export function buildBrief(charter, lessons, req) {
  const objs = req.codes.map((c) => lessons[c]);
  if (objs.some((o) => !o)) throw new BriefError('lesson_missing', 'This lesson is not on the server yet. Ask the person who runs CamJr to publish it.');
  if (objs.some((o) => o.subject !== req.subject)) throw new BriefError('bad_lesson', 'The objectives are not all in this subject.');

  const plan = planFor(charter, req.subject, req.sessionType, req.plan).filter((a) => !a.skip);
  const planLines = plan.map((a) => `${a.id} ${a.title} (~${a.minutes} min): ${a.purpose}`);
  const total = plan.reduce((n, a) => n + a.minutes, 0);
  planLines.push(String(charter.plan_total).replace('{total}', String(total)));
  if (['tutoring', 'practice'].includes(req.sessionType)) planLines.push(charter.stretch_line);

  const prereq = [];
  const seen = new Set();
  for (const o of objs) {
    for (const p of o.prerequisites || []) {
      if (seen.has(p.lo_code)) continue;
      seen.add(p.lo_code);
      prereq.push(`${p.lo_code}: ${p.lo_text} (student status: ${String(req.prereqStatus[p.lo_code] || 'unknown').replace(/_/g, ' ')})`);
    }
  }

  const maxQ = (req.sessionType === 'reassessment' ? MAX_EXAMPLES_REASSESS : MAX_EXAMPLES) * objs.length;
  let examples = objs.flatMap((o) => o.examples || []).slice(0, maxQ);
  let scope = objs.flatMap((o) => (o.scope || []).slice(0, MAX_SCOPE));
  let excerpts = objs.flatMap((o) => o.excerpts || []);
  if (req.subject === 'ENG') excerpts = excerpts.filter((e) => e.item_type === 'passage').slice(0, 2);
  const qNote = (id) => (examples.length ? charter.examples_note : charter.examples_none);

  const render = () => format(charter, {
    rules: rulesFor(charter, req.subject, req.approachChange),
    context: [`Session reference: ${req.sessionRef}`, `Workflow: ${charter.report.workflow_id}`,
      `Subject: Cambridge Lower Secondary Stage 9 ${charter.subject_names[req.subject]}`,
      `Session type: ${charter.session_types[req.sessionType]}`],
    objective: objectiveLines(objs, req),
    prerequisites: prereq.length ? prereq : ['None verified.'],
    evidence: evidenceLines(req),
    plan: planLines,
    approach: approachLines(charter, req.evidence),
    scope: scopeLines(charter, scope),
    english: req.subject === 'ENG' ? englishLines(req.spec) : [],
    questions: [qNote(), ...examples.map(exampleBlock)],
    conventions: examples.length ? charter.conventions : [],
    excerpts: excerpts.map(excerptBlock),
    reminder: charter.reminder,
    report: reportLines(charter, req, plan),
  });

  const limit = Number(charter.char_limit) || 30000;
  const omitted = [];
  let text = render();
  while (text.length > limit && (excerpts.length || scope.length > 1 || examples.length > 1)) {
    if (excerpts.length) { const e = excerpts.pop(); omitted.push({ ref: e.item_key, kind: 'source excerpt' }); }
    else if (scope.length > 1) { const e = scope.pop(); omitted.push({ ref: e.item_key, kind: 'book page' }); }
    else { const q = examples.pop(); omitted.push({ ref: q.item_key, kind: 'example question' }); }
    text = render();
  }
  return { text, omitted, template_version: charter.template_version || '', chars: text.length,
    examples: examples.length, scope: scope.length };
}

// ------------------------------------------------------------------ checks on what the Studio publishes
export const CHARTER_KEYS = ['intro', 'order', 'subject_names', 'session_types', 'rules', 'teaching_methods', 'bloom_ladder',
  'methods_head', 'bloom_head', 'start_line', 'rung_start', 'conventions', 'reminder', 'plans', 'plan_total', 'stretch_line',
  'scope_head', 'scope_none', 'examples_note', 'examples_none', 'english_spec_default', 'report', 'template_version'];

/** Returns a plain-words problem with the charter, or null when it can build briefs. */
export function charterProblem(c) {
  if (!c || typeof c !== 'object') return 'The charter is not a JSON object.';
  for (const k of CHARTER_KEYS) if (c[k] === undefined || c[k] === null) return `The charter is missing "${k}".`;
  const r = c.rules;
  if (!r || !Array.isArray(r.common) || !r.common.length) return 'The charter has no common rules.';
  for (const s of SUBJECTS) {
    if (!Array.isArray(r[s])) return `The charter has no rules for ${s}.`;
    if (!c.subject_names[s]) return `The charter has no name for ${s}.`;
    if (!c.plans[s] || !Array.isArray(c.plans[s].tutoring) || !c.plans[s].tutoring.length) return `The charter has no tutoring plan for ${s}.`;
    if (!c.report.example || typeof c.report.example[s] !== 'object') return `The charter has no report example for ${s}.`;
  }
  const rep = c.report;
  for (const k of ['workflow_id', 'activity_status', 'common', 'after_common', 'purpose_guide']) if (rep[k] === undefined) return `The charter report part is missing "${k}".`;
  if (!Array.isArray(c.order) || !c.order.includes('rules') || !c.order.includes('report')) return 'The charter section order must include "rules" and "report".';
  return null;
}

/** Returns a plain-words problem with one exported objective, or null. */
export function lessonProblem(o) {
  if (!o || typeof o !== 'object') return 'An objective is not an object.';
  if (typeof o.lo_code !== 'string' || !o.lo_code) return 'An objective has no code.';
  if (!SUBJECTS.includes(o.subject)) return `${o.lo_code}: unknown subject.`;
  if (typeof o.lo_text !== 'string' || !o.lo_text) return `${o.lo_code}: no wording.`;
  for (const k of ['examples', 'scope', 'excerpts', 'prerequisites', 'before', 'after']) {
    if (o[k] !== undefined && !Array.isArray(o[k])) return `${o.lo_code}: "${k}" must be a list.`;
  }
  return null;
}

export { clone };
