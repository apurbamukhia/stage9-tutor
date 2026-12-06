"""Session plans and provider-specific tutoring prompts.

Decisions reflected: 36B (prompt contents), 37B/81B (labelled AI-generated
practice when the repository is thin), 40B (adjustable plan), 46B (subject
templates), 50B (success criteria vs hidden scoring), 65B/67B (length
priorities with an omitted list), 66 (original English texts), 68B (only
relevant evidence), 181A (separate provider workflows), v1.16-v1.18 (hints,
answer reveal, reasoning before diagnosis), 6A (formal tone), 119A (no
confidence ratings), Master Plan s8 (safeguarding and wellbeing).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.config import PROMPT_TEMPLATE_VERSION, PROVIDERS, SUBJECT_NAMES
from app.core.reports import WORKFLOWS, schema_example

SESSION_TYPES = {
    "tutoring": "Tutoring - learn and practise the objective",
    "practice": "Practice - consolidate with varied questions",
    "diagnosis": "Diagnosis - find what is causing difficulty",
    "reassessment": "Reassessment - fresh questions to confirm understanding",
    "retrieval": "Retrieval - check retention of a mastered objective",
}


def _a(aid, title, minutes, purpose):
    return {"id": aid, "title": title, "minutes": minutes, "purpose": purpose, "skip": False}


PLAN_TEMPLATES: dict[str, dict[str, list[dict]]] = {
    "MATH": {
        "tutoring": [
            _a("A1", "Warm-up retrieval", 5, "Two quick questions on earlier work, answered before any hint."),
            _a("A2", "Pre-test check", 4, "Short items across two formats to see which steps are already secure."),
            _a("A3", "Worked example and fading", 12, "Model only the steps the pre-test shows are needed, then remove support."),
            _a("A4", "Guided practice", 8, "Student works with graduated hints if needed; working shown."),
            _a("A5", "Independent check", 9, "Fresh questions without hints; working required; marked by method and answer."),
            _a("A6", "Examiner duel", 5, "Find and explain the first invalid step in a flawed solution."),
            _a("A7", "Close and report", 2, "Strength, one improvement, next step; produce the report."),
        ],
        "practice": [
            _a("P1", "Warm-up retrieval", 5, "Two due items before hints."),
            _a("P2", "Varied practice", 25, "Mixed formats and representations; difficulty adjusted to evidence."),
            _a("P3", "Error review", 10, "Student explains reasoning on any repeated mistake before diagnosis."),
            _a("P4", "Close and report", 3, "Summary and report."),
        ],
    },
    "ENG": {
        "tutoring": [
            _a("A1", "Vocabulary warm-up", 4, "Recall and use target words from earlier sessions."),
            _a("A2", "Read a fresh passage", 8, "The tutor writes an original passage to the text specification."),
            _a("A3", "Comprehension and inference", 12, "Questions on meaning, inference and evidence selection."),
            _a("A4", "Language analysis or writing task", 14, "Analyse effects or write a short response to the objective."),
            _a("A5", "Self-correction and revision", 5, "Student corrects priority errors before explanation."),
            _a("A6", "Close and report", 2, "Strength, one improvement, next step; produce the report."),
        ],
        "practice": [
            _a("P1", "Vocabulary warm-up", 5, "Recall target words in context."),
            _a("P2", "Reading or writing practice", 25, "Fresh passage or writing task focused on the objective."),
            _a("P3", "Revision", 10, "Self-correction then criterion-level feedback."),
            _a("P4", "Close and report", 3, "Summary and report."),
        ],
    },
    "SCI": {
        "tutoring": [
            _a("A1", "Warm-up retrieval", 5, "Two quick questions on earlier work before any hint."),
            _a("A2", "Concept explanation", 10, "Explain the idea with a concrete everyday example; key terms defined."),
            _a("A3", "Data, diagram or table", 10, "Interpret a described graph/table/diagram: trends, units, anomalies."),
            _a("A4", "Claim-evidence-reasoning question", 10, "Student writes an explanation; marked against criteria."),
            _a("A5", "Investigation thinking", 7, "Variables, fair test, method and limitations where relevant."),
            _a("A6", "Close and report", 3, "Strength, one improvement, next step; produce the report."),
        ],
        "practice": [
            _a("P1", "Warm-up retrieval", 5, "Two due items before hints."),
            _a("P2", "Varied practice", 25, "Mixed knowledge, data and explanation questions."),
            _a("P3", "Error review", 10, "Reasoning first, then targeted correction."),
            _a("P4", "Close and report", 3, "Summary and report."),
        ],
    },
}
COMMON_PLANS = {
    "diagnosis": [
        _a("D1", "Explain your reasoning", 10, "Student explains how they approach a typical question; no marking pressure."),
        _a("D2", "Discriminating questions", 20, "Short questions that separate likely causes across prerequisite skills."),
        _a("D3", "Likely cause", 5, "State the most plausible gap, or 'uncertain', with the evidence for it."),
        _a("D4", "Report", 2, "Produce the report."),
    ],
    "reassessment": [
        _a("R1", "Instructions", 2, "Explain the task and success criteria; no answer-specific scoring details."),
        _a("R2", "Fresh assessment", 30, "Different questions from earlier sessions, including at least one unfamiliar context; no hints."),
        _a("R3", "Feedback", 8, "Specific feedback after all answers are committed."),
        _a("R4", "Report", 2, "Produce the report."),
    ],
    "retrieval": [
        _a("T1", "Retrieval questions", 15, "Fresh questions after an interval; recall and application separated."),
        _a("T2", "Feedback", 5, "Correct and explain; note anything forgotten."),
        _a("T3", "Report", 2, "Produce the report."),
    ],
}


def default_plan(subject: str, session_type: str) -> list[dict]:
    plans = PLAN_TEMPLATES[subject]
    base = plans.get(session_type) or COMMON_PLANS.get(session_type) or plans["tutoring"]
    return [dict(a) for a in base]


ENGLISH_SPEC_DEFAULT = {
    "text_type": "non-fiction article",
    "purpose": "to inform and persuade",
    "audience": "readers aged 13-15",
    "length": "350-450 words",
    "difficulty": "Stage 9 reading level; some complex and compound-complex sentences",
    "vocabulary_targets": "",
    "grammar_targets": "",
    "context": "an unfamiliar, age-appropriate topic",
    "constraints": "original text written for this session; no copyrighted passages",
}


# 0.18.0: wording the Studio writes into the charter (the server builds the in-app brief from it). Hoisted from
# build_prompt / _scope_lines so there is one copy of each sentence while the copy-paste prompt still exists.
PLAN_TOTAL = "Planned total about {total} minutes. The student may finish earlier or continue longer."
STRETCH_LINE = ("Stretch (last, optional, at most ~20% of the time): only after the in-scope content is done "
                "and the independent check is passed. Otherwise use the time for more in-scope practice.")
EXAMPLES_NONE = ("No example questions are linked to this objective yet. Write your own questions in the Cambridge "
                 "Lower Secondary Checkpoint style for the objective, with a mark scheme for each.")
EXAMPLES_NOTE = ("FOR YOU ONLY - never show, read out or copy these. They show how Cambridge asks and marks this "
                 "objective. Write NEW questions modelled on them, and list the examples each one was modelled on "
                 "(modelled_on) in the report.")
SCOPE_HEAD = ("What is to be taught in this session comes from the textbook and workbook content below (concepts, "
              "methods, vocabulary, number ranges, contexts). Teach and practise within it; book exercises are extra "
              "example questions (never ask them as they are).")
SCOPE_NONE = ("No textbook or workbook pages are linked to this objective yet: keep to the objective's "
              "wording and to the level and contexts of the example questions; treat anything clearly beyond "
              "them as stretch.")
APPROACH_CHANGE_TEXT = ("Previous attempts on this objective were below 60% more than once. Use a different explanation "
                        "and simpler, more concrete examples, and check prerequisite skills first.")


@dataclass
class PromptInputs:
    provider: str
    subject: str
    session_ref: str
    session_type: str
    objectives: list[dict]                   # {lo_code, lo_text, plain_language, source_ref, topic_name}
    prerequisites: list[dict] = field(default_factory=list)   # verified only: {lo_code, lo_text, status}
    evidence: dict = field(default_factory=dict)             # per lo_code summary
    open_errors: list[dict] = field(default_factory=list)
    plan: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)      # repository questions (+ mark scheme)
    excerpts: list[dict] = field(default_factory=list)       # source passages with references
    english_spec: dict | None = None
    approach_change: str | None = None                      # repeated-failure instruction
    exclude_question_keys: list[str] = field(default_factory=list)
    char_limit: int = 30000
    attachment: list[str] = field(default_factory=list)       # v0.3.2: lines describing attached original pages
    scope: list[dict] = field(default_factory=list)           # v0.16.6: textbook/workbook content for the objective
    strand: dict = field(default_factory=dict)                # v0.16.6: lo_code -> {"before": [...], "after": [...]}
    last_session: dict = field(default_factory=dict)          # v0.16.6: lo_code -> {"gaps", "next_step"} of the last one


@dataclass
class PromptBuild:
    text: str
    included: list[dict]
    omitted: list[dict]
    template_version: str = PROMPT_TEMPLATE_VERSION
    pack: object = None          # v0.3.2: attachments.Pack with the original pages to attach, if any

    @property
    def chars(self) -> int:
        return len(self.text)


# ------------------------------------------------------------------ content
def _rules(inp: PromptInputs) -> list[str]:
    """v0.16.6 (Engine v2, user's rules of 3 Dec): the tutor charter."""
    r = [
        "NEW QUESTIONS ONLY: the example questions, mark schemes, passages and book pages in this brief are context "
        "for you, never questions for the student. Do not show, read out, copy or closely paraphrase any of them. "
        "Write every question yourself, new, modelled on the examples: the same command words, style, mark allocation "
        "and difficulty, but your own numbers, contexts and wording.",
        "Before you ask any question, solve it yourself and decide its mark scheme (mark points with marks). Keep "
        "both private until the student has committed an answer. If you find your question is flawed, replace it.",
        "Tone: formal, academically focused and score-aware. Be specific, accurate and constructive; never harsh. "
        "Speak to a capable 14-year-old with respect. No inflated praise, points, streaks or badges.",
        "Explain difficult terms in plain language, but keep and use the required Cambridge terminology.",
        "Teach one subject only in this chat. If the student wants another subject, tell them to finish here and "
        "start a new session in the app.",
        "Stay inside the scope of teaching (see that section). Go beyond it only in the stretch activity, after "
        "the in-scope content is done and the in-scope check is passed; stretch is at most about 20% of the session "
        "and every stretch question is labelled \"stretch\" when you ask it. If the check is not passed, spend the "
        "remaining time on more in-scope practice instead.",
        "Record the student's first attempt before giving any hint. Do not show a full solution before an intended "
        "attempt unless the student asks for help or the plan deliberately starts with instruction.",
        "Graduated hints: 1) a small nudge, 2) a more explicit scaffold, 3) a worked step, 4) a full worked solution. "
        "Wait for the student's response after each level and adjust. After \"I don't know\", ask once in a "
        "simpler way, then give a worked step.",
        "If the student asks for the answer, first invite a genuine attempt or offer an easier entry point. After a "
        "meaningful attempt or engagement with hints, explain the solution rather than withholding it repeatedly.",
        "If the same or a similar mistake repeats, ask the student to explain their reasoning BEFORE diagnosing. "
        "Separate what you observed from what you infer; if the cause is unclear, say 'uncertain' and use a short "
        "diagnostic question. \"None of the known difficulties fits\" is a valid conclusion.",
        "Show relevant success criteria before practice attempts. For diagnostic, assessment and transfer questions, "
        "explain the task but do not reveal answer-specific scoring details until the answer is committed.",
        "Do not ask the student to rate their confidence.",
        "Do not state that the student has 'mastered' anything. The app decides mastery from the recorded evidence.",
        "The student may skip or reorder plan activities. Follow their choice and record each activity's status.",
        "Academic integrity: coach and explain; do not complete official tests or encourage presenting AI work as the "
        "student's own.",
        "Wellbeing and safety: if the student seems distressed, says they feel unsafe, or mentions self-harm, stop the "
        "lesson. Respond calmly and kindly, encourage them to talk to a parent, guardian or another trusted adult right "
        "away, and do not continue tutoring. If they are tired, offer to shorten the session; that is not a failure.",
    ]
    if inp.approach_change:
        r.insert(0, "CHANGE OF APPROACH: " + inp.approach_change)
    if inp.subject == "MATH":
        r += [
            "Mathematics marking: mark your own question against the mark scheme you wrote for it, in the Cambridge "
            "way shown by the example mark schemes (method and accuracy marks, follow-through, equivalent forms). "
            "Accept mathematically valid alternative methods; if you cannot verify equivalence, mark the item uncertain.",
            "App rule: a correct numerical answer with missing or invalid working scores 0. App rule: any unit error "
            "scores 0. Report answer_correct, working_valid and units_correct truthfully so the app can apply these rules.",
            "State units, rounding and significant figures in every question you write. Record calculator use.",
            "Classify an error as a calculation slip or a conceptual error only when the working or a diagnostic "
            "question supports it; otherwise use \"uncertain\". A correct guess is not evidence of understanding: ask "
            "for reasoning.",
            "Assess formula recall, selection and application separately when relevant. For word problems, consider "
            "interpretation, representation, method and answer.",
        ]
    elif inp.subject == "ENG":
        r += [
            "Every passage is NEW: write it yourself for this session to the text specification. The original passages "
            "in this brief only show the kind of text, length and difficulty Cambridge uses - never reuse or adapt them. "
            "Put the exact passage/task text in the report (generated_text).",
            "Line numbers: start every line of a passage with its line number (1, 2, 3 ...), keep lines to about 10-12 "
            "words, and when a question refers to lines, quote those lines again in the question.",
            "Assess against criteria (for example task fulfilment, organisation/coherence, vocabulary, grammar and "
            "punctuation, ideas/evidence, comprehension, inference, language effect) with a quote as evidence for each.",
            "Allow multiple defensible interpretations. Mark interpretive judgements \"interpretive\": true and anything "
            "doubtful \"uncertain\": true.",
            "Grammar: prioritise errors relevant to the objective, let the student try to self-correct first, then "
            "explain. Record recurring patterns without treating the inferred cause as certain.",
            "Track comprehension/inference separately from vocabulary and grammar. Record target vocabulary as "
            "'introduced' or 'demonstrated' (used correctly in context by the student).",
            "Explain in alignment_explanation how each task addressed the objective and the text specification.",
        ]
    else:
        r += [
            "Science marking: use criteria such as knowledge, claim, reasoning, use of evidence, method/variables, data "
            "interpretation, calculation and units. Quote the student's words as evidence for each criterion.",
            "For explanations, capture the student's claim and the reasoning/evidence they used. For investigations, "
            "capture variables, fair-test ideas, method and limitations where relevant.",
            "Numeric answers: check values and units. Do not let a correct number decide whether an explanation is "
            "conceptually valid.",
        ]
    if inp.subject in ("MATH", "SCI"):
        r.append("Pictures: a complex original picture (apparatus, a biological drawing, a circuit photo) may be "
                 "reused with a NEW question about it - describe it from the description given here, or ask the "
                 "student to look at the attached page. Simple ones (number lines, graphs, bar charts, tables, "
                 "shapes) you redraw with your own values as a table or in words.")
    return r


TEACHING_METHODS = [
    "Retrieval: start with quick questions on earlier work and prerequisites, answered before any hint.",
    "Worked example then fading: for a new method, model one example step by step, then give a similar one with "
    "steps missing, then one with no support. Use this first when the pre-test shows the student is a novice.",
    "Socratic questioning: when the student has a partial idea, ask short questions that lead them to the next "
    "step themselves (\"What do you notice about...?\", \"Why does that work?\", \"What would happen if...?\") "
    "instead of telling them.",
    "Inquiry: for a rule or pattern, give two or three cases and let the student find the rule before you state "
    "it; then test the rule on a new case.",
    "Self-explanation: after a correct answer, ask the student to explain why each step is valid.",
    "Error analysis: show a short worked answer with one mistake (written by you) and ask the student to find "
    "and fix the first wrong step.",
    "Concrete to abstract: start from an everyday example or a picture, then move to the general idea and "
    "notation.",
]

BLOOM_LADDER = [
    "Rungs: 1 remember (recall facts, terms) - 2 understand (explain, describe, interpret) - 3 apply (use the "
    "method in a familiar task) - 4 analyse (multi-step, unfamiliar context, compare, find patterns) - 5 evaluate "
    "(judge, justify, check a claim) - 6 create (design, construct, write your own).",
    "Climb adaptively. Move UP one rung after two correct answers in a row on the current rung with no more than "
    "a nudge. STAY on the rung after one correct and one wrong answer: give a similar question in a new context. "
    "Move DOWN one rung (or to the prerequisite) after two wrong answers in a row, re-teach with a different method "
    "from the list, then climb again.",
    "Every question you write has a target rung; record it as proposed_bloom in the report.",
    "Aim for the rung the objective itself asks for (its command words) by the independent check; stretch "
    "questions may go one rung higher.",
]


def _approach_lines(inp: PromptInputs) -> list[str]:
    start = "1 remember / 2 understand"
    for ev in inp.evidence.values():
        status = ev.get("status") or "not_started"
        if status in ("demonstrated_understanding", "secure", "mastered", "confirmed"):
            start = "3 apply, moving quickly to 4 analyse"
        elif status in ("practising", "developing", "needs_review"):
            start = "2 understand / 3 apply"
    return (["Teaching methods - choose the one that fits the moment, and change method when one is not working:"]
            + [f"- {m}" for m in TEACHING_METHODS]
            + ["", "Adaptive Bloom ladder:"] + [f"- {m}" for m in BLOOM_LADDER]
            + [f"- Starting rung for this student (from the evidence above): {start}. The pre-test decides: if it "
               "goes well, fast-forward; if it shows a prerequisite gap, take a short detour to that prerequisite."])


def _scope_lines(inp: PromptInputs) -> list[str]:
    head = SCOPE_HEAD
    if not inp.scope:
        return [head, SCOPE_NONE]
    out = [head]
    for e in inp.scope:
        ref = e.get("source_title") or "Book"
        if e.get("page_ref"):
            ref += f", page {e['page_ref']}"
        kind = (e.get("source_type") or "").replace("_", " ")
        out.append(f"[{kind or 'book'} | {ref}]\n{(e.get('body_text') or '').strip()}")
    return out


REMINDER = [
    "Every question you ask is NEW and written by you; never show an example question, a mark scheme or a book "
    "passage to the student.",
    "Solve each question and fix its mark scheme before asking it; reveal the answer only after the student commits.",
    "Climb the Bloom ladder adaptively; change teaching method when one is not working.",
    "Stay in scope; stretch only at the end, after the independent check is passed, at most ~20% of the time.",
]

CONVENTIONS = [
    "M = method mark, A = accuracy mark (depends on the method mark), B = independent mark.",
    "FT = follow through from an earlier error; oe = or equivalent; isw = ignore subsequent working; cao = correct "
    "answer only; nfww = not from wrong working; soi = seen or implied; SC = special case.",
    "Each mark point is awarded only for what the student actually wrote; quote it in the report.",
]


def _objective_lines(inp: PromptInputs) -> list[str]:
    out = []
    for o in inp.objectives:
        line = f"{o['lo_code']}: {o['lo_text']}"
        if o.get("plain_language"):
            line += f"\n  In plain words: {o['plain_language']}"
        if o.get("source_ref"):
            line += f"\n  Source: {o['source_ref']}" + (f", page {o['source_page']}" if o.get("source_page") else "")
        if o.get("topic_name"):
            line += f"\n  Strand: {o['topic_name']}"
        pos = inp.strand.get(o["lo_code"]) or {}
        if pos.get("before"):
            line += "\n  Comes after: " + "; ".join(pos["before"])
        if pos.get("after"):
            line += "\n  Leads to: " + "; ".join(pos["after"])
        out.append(line)
    return out


def _evidence_lines(inp: PromptInputs) -> list[str]:
    out = []
    for code, ev in inp.evidence.items():
        bits = [f"{code}: status {ev.get('status', 'not_started').replace('_', ' ')}"]
        if ev.get("score") is not None:
            bits.append(f"latest accepted score {ev['score']:.0f}%")
        if ev.get("attempts"):
            bits.append(f"{ev['attempts']} accepted items")
        if ev.get("support"):
            bits.append(f"support usually needed: {ev['support']}")
        if ev.get("bloom"):
            bits.append("by level: " + ", ".join(f"{k} {v}" for k, v in ev["bloom"].items()))
        out.append("; ".join(bits))
    for e in inp.open_errors:
        out.append(f"Open difficulty on {e['lo_code']} ({e['diagnosis_status']}, seen {e['recurrence_count']}x): "
                   f"{e['description']}")
    for code, last in inp.last_session.items():
        if last.get("gaps"):
            out.append(f"Last session on {code} - gaps: {last['gaps']}")
        if last.get("next_step"):
            out.append(f"Last session on {code} - agreed next step: {last['next_step']}")
    return out or ["No accepted evidence yet for these objectives."]


def _question_block(q: dict, session_type: str) -> str:
    """v0.16.6: an EXAMPLE of how Cambridge asks and marks this objective - context for the tutor, never asked."""
    status = "checked" if q.get("review_status") == "verified" else "not yet checked - use with care"
    ref = f"{q.get('source_title') or 'Repository'}"
    if q.get("edition"):
        ref += f", {q['edition']}"
    if q.get("page_ref"):
        ref += f", page {q['page_ref']}"
    label = f"{q.get('question_label') or ''}{q.get('subpart_label') or ''}"
    lines = [f"[example {q['item_key']}] ({status}; {ref}"
             + (f"; question {label}" if label else "") + (f"; {q['max_marks']:g} marks" if q.get("max_marks") else "")
             + (f"; Bloom {q['bloom_level']}" if q.get("bloom_level") else "") + ")",
             q.get("body_text") or ""]
    for a in q.get("assets") or []:
        desc = a.get("description") or ""
        body = a.get("content") or ""
        what = f"{a.get('kind') or 'figure'}" + (f", page {a['page_ref']}" if a.get("page_ref") else "")
        lines.append(f"Figure ({what}): {desc}" + (f"\n{body}" if body else ""))
    rows = q.get("mark_schemes") or ([q["mark_scheme"]] if q.get("mark_scheme") else [])
    if rows:
        lines.append("Its mark scheme (shows how marks are earned and lost):\n"
                     + "\n".join((m.get("body_text") or "").strip() for m in rows if m))
    elif q.get("answer_text"):
        lines.append("Its answer: " + q["answer_text"])
    return "\n".join(lines)


def _excerpt_block(e: dict) -> str:
    ref = e.get("source_title") or "Source"
    if e.get("edition"):
        ref += f", {e['edition']}"
    if e.get("page_ref"):
        ref += f", page {e['page_ref']}"
    status = "" if e.get("review_status") == "verified" else " (unverified extraction)"
    return f"[{e.get('source_key') or ''} | {ref}{status}]\n{(e.get('body_text') or '').strip()}"


def _english_spec_lines(spec: dict) -> list[str]:
    s = {**ENGLISH_SPEC_DEFAULT, **(spec or {})}
    return [f"{k.replace('_', ' ').capitalize()}: {v or 'none specified'}" for k, v in s.items()]


# ------------------------------------------------------------- assembly
def build_prompt(inp: PromptInputs) -> PromptBuild:
    included, omitted = [], []
    plan = [a for a in inp.plan if not a.get("skip")]
    plan_lines = [f"{a['id']} {a['title']} (~{a['minutes']} min): {a['purpose']}" for a in plan]
    total = sum(a["minutes"] for a in plan)
    plan_lines.append(PLAN_TOTAL.format(total=total))
    if inp.session_type in ("tutoring", "practice"):
        plan_lines.append(STRETCH_LINE)
    lo_codes = [o["lo_code"] for o in inp.objectives]
    example = schema_example(inp.subject, inp.provider, inp.session_ref, inp.session_type, lo_codes,
                             [a["id"] for a in plan])
    if inp.prerequisites:
        prereq_lines = [f"{p['lo_code']}: {p['lo_text']} (student status: {p.get('status', 'unknown').replace('_', ' ')})"
                        for p in inp.prerequisites]
    else:
        prereq_lines = ["None verified."]

    # Priority-ordered optional content (Decision 65B): questions, then evidence detail, then excerpts.
    questions = [q for q in inp.questions]
    excerpts = [e for e in inp.excerpts]
    if not questions:
        q_note = EXAMPLES_NONE
    else:
        q_note = EXAMPLES_NOTE

    def render(qs, exs):
        sections = {
            "context": [f"Session reference: {inp.session_ref}",
                        f"Workflow: {WORKFLOWS[inp.provider]['id']}",
                        f"Subject: Cambridge Lower Secondary Stage 9 {SUBJECT_NAMES[inp.subject]}",
                        f"Session type: {SESSION_TYPES[inp.session_type]}"],
            "objective": _objective_lines(inp),
            "prerequisites": prereq_lines,
            "evidence": _evidence_lines(inp),
            "plan": plan_lines,
            "approach": _approach_lines(inp),
            "scope": _scope_lines(inp),
            "english": _english_spec_lines(inp.english_spec) if inp.subject == "ENG" else [],
            "questions": [q_note] + [_question_block(q, inp.session_type) for q in qs],
            "conventions": CONVENTIONS if qs else [],
            "excerpts": [_excerpt_block(e) for e in exs],
            "attachment": list(inp.attachment),
            "reminder": REMINDER,
            "rules": _rules(inp),
            "report": _report_instructions(inp.provider, example, inp.session_type),
        }
        return _format(inp.provider, sections)

    scope_all = list(inp.scope)
    text = render(questions, excerpts)
    while len(text) > inp.char_limit and (excerpts or len(inp.scope) > 1 or len(questions) > 1):
        if excerpts:
            e = excerpts.pop()
            omitted.append({"ref": f"{e.get('source_key')} p.{e.get('page_ref')}", "kind": "source excerpt",
                            "reason": "prompt length limit"})
        elif len(inp.scope) > 1:
            e = inp.scope.pop()
            omitted.append({"ref": e.get("item_key"), "kind": "book page", "reason": "prompt length limit"})
        else:
            q = questions.pop()
            omitted.append({"ref": q["item_key"], "kind": "repository question", "reason": "prompt length limit"})
        text = render(questions, excerpts)
    for e in inp.scope:
        included.append({"ref": e.get("item_key"), "kind": "book page", "source": e.get("source_key"),
                         "page": e.get("page_ref"), "status": e.get("review_status")})
    inp.scope = scope_all
    for q in questions:
        included.append({"ref": q["item_key"], "kind": "repository question", "source": q.get("source_key"),
                         "revision": q.get("revision_no"), "status": q.get("review_status")})
    for e in excerpts:
        included.append({"ref": e.get("item_key"), "kind": "source excerpt", "source": e.get("source_key"),
                         "page": e.get("page_ref"), "status": e.get("review_status")})
    if len(text) > inp.char_limit:
        omitted.append({"ref": "-", "kind": "note", "reason": "Prompt is still longer than the limit after removing optional content."})
    return PromptBuild(text=text, included=included, omitted=omitted)


PURPOSE_GUIDE = {
    "tutoring": "Label items 'practice' or 'worked_example' while teaching, 'assessment' only for the independent check "
                "with no hints, and 'retrieval' for warm-up questions on earlier work.",
    "practice": "Label practice questions 'practice' and warm-up questions on earlier work 'retrieval'.",
    "diagnosis": "Label diagnostic questions 'diagnostic'.",
    "reassessment": "Label the fresh assessment questions 'assessment' and mark at least one with unfamiliar_context true.",
    "retrieval": "Label the retention questions 'retrieval'.",
}


def _report_instructions(provider: str, example: dict, session_type: str = "tutoring") -> list[str]:
    wf = WORKFLOWS[provider]
    ex = json.dumps(example, indent=2)
    common = [
        "When the plan is finished, or as soon as the student types END SESSION, produce the session report.",
        "Item purpose: " + PURPOSE_GUIDE.get(session_type, PURPOSE_GUIDE["tutoring"]),
        "Copy the student's answers, working and responses verbatim. Use null for anything unknown; never invent marks, "
        "codes, question keys or answers. Values separated by '|' in the example are the allowed options - choose one.",
        "Include every question or task the student attempted as an item, with its purpose and support level reached "
        "(independent, nudge, scaffold, worked_step or worked_solution).",
        "Every question is your own: origin \"ai_generated\", question_key null, question_text exactly as you asked it, "
        "tutor_mark_scheme with the mark points you marked against, and modelled_on with the example keys it was "
        "based on ([] if none). Label stretch questions with \"stretch\": true.",
        "Set \"uncertain\": true with a reason whenever marking needed judgement you are not sure about.",
    ]
    if wf["style"] == "fence":
        common.append("Output format: a line containing only S9_REPORT_JSON, then one ```json code block with the report.")
    elif wf["style"] == "tags":
        common.append("Output format: the JSON report inside <session_report></session_report> tags, nothing else inside the tags.")
    else:
        common.append(f"Output format: the line {wf['start']}, then the JSON report, then the line {wf['end']}.")
    common.append("Report schema example:\n" + ex)
    return common


TITLES = {
    "context": "Session", "objective": "Learning objective", "prerequisites": "Verified prerequisites",
    "evidence": "What the app knows about this student (this objective and its prerequisites only)",
    "plan": "Session plan", "approach": "How to teach", "scope": "Scope of teaching (textbook and workbook)",
    "english": "Text specification for your new passages and tasks",
    "questions": "How Cambridge asks and marks this objective (examples - context only)",
    "conventions": "Mark-scheme conventions", "excerpts": "Other source excerpts",
    "attachment": "Attached original pages", "rules": "Tutoring rules", "report": "End-of-session report",
    "reminder": "Reminder of the key rules",
}
ORDER = ["rules", "context", "objective", "prerequisites", "evidence", "plan", "approach", "scope", "english",
         "questions", "conventions", "excerpts", "attachment", "reminder", "report"]


def _format(provider: str, s: dict) -> str:
    keys = [k for k in ORDER if s.get(k)]
    if provider == "claude":
        intro = ("You are a Cambridge Lower Secondary Stage 9 tutor working with one student in this conversation. "
                 "Read the whole brief, then greet the student briefly, confirm the session goal and begin activity 1.")
        parts = [intro]
        for k in keys:
            tag = k if k != "context" else "session_context"
            body = "\n".join(f"- {line}" if k in ("rules", "reminder") else line for line in s[k])
            parts.append(f"<{tag}>\n{body}\n</{tag}>")
        return "\n\n".join(parts)
    if provider == "gemini":
        parts = ["CAMBRIDGE STAGE 9 TUTORING BRIEF",
                 "Role: you are the student's tutor for this one session. Read every section, then greet the student "
                 "briefly, confirm the goal and start with the first activity."]
        for n, k in enumerate(keys, start=1):
            body = "\n".join(f"  {i}. {line}" if k in ("rules", "reminder") else f"  {line}"
                             for i, line in enumerate(s[k], start=1))
            parts.append(f"SECTION {n} - {TITLES[k].upper()}\n{body}")
        return "\n\n".join(parts)
    # chatgpt: markdown
    parts = ["# Tutoring session brief (Cambridge Lower Secondary Stage 9)",
             "You are the student's tutor for this session. Follow this brief exactly. Start by greeting the student "
             "briefly, confirming the goal, and beginning the first activity."]
    for k in keys:
        if k in ("rules", "reminder"):
            body = "\n".join(f"- {line}" for line in s[k])
        elif k in ("questions", "excerpts", "scope"):
            body = "\n\n".join(s[k])
        else:
            body = "\n".join(s[k])
        parts.append(f"## {TITLES[k]}\n{body}")
    return "\n\n".join(parts)


def provider_url(provider: str) -> str:
    return PROVIDERS[provider]["url"]
