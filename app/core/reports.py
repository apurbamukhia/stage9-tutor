"""Structured session report contract, parsing and deterministic validation.

* Each provider has its own workflow and wrapper (Decision 181A). A report
  produced with one provider's workflow is rejected for a session prepared
  for another provider.
* Mathematics, English and Science items have fully independent schemas
  (Decision 41). Only the envelope (session reference, timestamps, audit) is
  shared application infrastructure.
* JSON paste and the guided form normalise to the same canonical structure and
  pass the same validation (Spec s8.2).
* A valid report does not prove the marking is correct: uncertain items are
  routed for review and cannot change mastery until resolved.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.config import REPORT_SCHEMA_VERSION

# ------------------------------------------------------------- provider formats
WORKFLOWS = {
    "chatgpt": {"id": "chatgpt-s9/1", "start": "S9_REPORT_JSON", "end": None, "style": "fence"},
    "claude": {"id": "claude-s9/1", "start": "<session_report>", "end": "</session_report>", "style": "tags"},
    "gemini": {"id": "gemini-s9/1", "start": "=== S9 REPORT START ===", "end": "=== S9 REPORT END ===",
               "style": "markers"},
}

SUPPORT_LEVELS = ["independent", "nudge", "scaffold", "worked_step", "worked_solution"]
PURPOSES = ["practice", "assessment", "diagnostic", "retrieval", "worked_example"]
BLOOM = ["remember", "understand", "apply", "analyse", "evaluate", "create"]
ACTIVITY_STATUS = ["completed", "partial", "skipped", "not_started"]
DIAG_STATUS = ["observed", "inferred", "uncertain"]

# Field spec: (name, type, required, extra)
#  types: str, text, num, bool, tribool (true/false/null), enum, list_str, list_obj, obj
F = dict


def f(name, typ, required=True, label=None, help="", enum=None, of=None, when=None):
    return F(name=name, type=typ, required=required, label=label or name.replace("_", " ").capitalize(),
             help=help, enum=enum, of=of, when=when)


ENVELOPE = [
    f("workflow", "str", help="Workflow id printed in the prompt"),
    f("report_schema", "str", help=REPORT_SCHEMA_VERSION),
    f("session_ref", "str", label="Session reference"),
    f("subject", "enum", enum=["MATH", "ENG", "SCI"]),
    f("session_type", "enum", enum=["tutoring", "practice", "diagnosis", "reassessment", "retrieval"]),
    f("model", "str", required=False, help="AI model name/version if known, else 'unknown'"),
    f("duration_minutes", "num", required=False, help="Active minutes actually spent"),
    f("objectives_addressed", "list_str", help="Objective codes worked on"),
    f("activities", "list_obj", of=[
        f("activity_id", "str"), f("status", "enum", enum=ACTIVITY_STATUS), f("note", "text", required=False)]),
    f("items", "list_obj"),
    f("errors_observed", "list_obj", required=False, of=[
        f("item_id", "str", required=False), f("lo_code", "str"), f("error_type", "str"),
        f("description", "text"), f("diagnosis_status", "enum", enum=DIAG_STATUS)]),
    f("summary", "obj", of=[f("practised", "text"), f("strengths", "text"), f("gaps", "text"),
                            f("next_step", "text")]),
    f("uncertainty_notes", "list_str", required=False),
]

MATH_ITEM = [
    f("item_id", "str", help="Unique within this report, e.g. Q1"),
    f("lo_code", "str", label="Objective code"),
    f("origin", "enum", enum=["repository", "ai_generated"]),
    f("question_key", "str", required=False, help="Repository key if origin is repository", when=("origin", "repository")),
    f("question_text", "text"),
    f("purpose", "enum", enum=PURPOSES),
    f("fresh", "bool", help="First time the student sees this question"),
    f("unfamiliar_context", "bool", help="Application in an unfamiliar context"),
    f("student_answer", "text"),
    f("student_working", "text", required=False),
    f("answer_correct", "tribool"),
    f("working_valid", "tribool", help="null if no working was shown"),
    f("method_marks_awarded", "num"),
    f("method_marks_available", "num"),
    f("answer_marks_awarded", "num"),
    f("answer_marks_available", "num"),
    f("units_correct", "tribool", required=False, help="null if units not relevant"),
    f("calculator_used", "tribool", required=False),
    f("support_level", "enum", enum=SUPPORT_LEVELS),
    f("error_classification", "enum", required=False,
      enum=["none", "calculation_slip", "conceptual", "procedural", "reading_interpretation", "uncertain"]),
    f("marking_rationale", "text"),
    f("proposed_bloom", "enum", required=False, enum=BLOOM),
    f("uncertain", "bool"),
    f("uncertainty_reason", "text", required=False),
    f("modelled_on", "list_str", required=False, help="Keys of the example questions this one was modelled on"),
    f("tutor_mark_scheme", "text", required=False, help="The mark points the tutor wrote and marked against"),
    f("stretch", "bool", required=False, help="true for a stretch question beyond the scope of teaching"),
]

ENGLISH_CRITERIA = ["task_fulfilment", "organisation_coherence", "vocabulary", "grammar_punctuation",
                    "ideas_evidence", "comprehension", "inference", "language_effect", "other"]
ENGLISH_ITEM = [
    f("item_id", "str"),
    f("lo_code", "str", label="Objective code"),
    f("task_type", "enum", enum=["reading_comprehension", "inference", "writing", "vocabulary", "grammar",
                                 "language_analysis", "other"]),
    f("purpose", "enum", enum=PURPOSES),
    f("fresh", "bool"),
    f("passage_reused", "bool", help="true only when deliberately reusing a passage"),
    f("unfamiliar_context", "bool"),
    f("generated_text", "text", required=False, help="Exact passage/task text the tutor wrote"),
    f("task_instructions", "text"),
    f("student_response", "text"),
    f("criteria", "list_obj", of=[
        f("criterion", "enum", enum=ENGLISH_CRITERIA), f("marks_awarded", "num"), f("marks_available", "num"),
        f("evidence", "text"), f("interpretive", "bool"), f("uncertain", "bool")]),
    f("support_level", "enum", enum=SUPPORT_LEVELS),
    f("alignment_explanation", "text", help="How the task addressed the objective and constraints"),
    f("proposed_bloom", "enum", required=False, enum=BLOOM),
    f("uncertain", "bool"),
    f("uncertainty_reason", "text", required=False),
    f("modelled_on", "list_str", required=False, help="Keys of the example questions this one was modelled on"),
    f("tutor_mark_scheme", "text", required=False, help="The mark points the tutor wrote and marked against"),
    f("stretch", "bool", required=False, help="true for a stretch question beyond the scope of teaching"),
]
VOCAB = [f("term", "str"), f("lo_code", "str", required=False), f("evidence", "text"),
         f("status", "enum", enum=["introduced", "demonstrated"])]

SCIENCE_CRITERIA = ["knowledge", "claim", "reasoning", "evidence_use", "method_variables", "data_interpretation",
                    "calculation", "units", "conclusion", "other"]
SCIENCE_ITEM = [
    f("item_id", "str"),
    f("lo_code", "str", label="Objective code"),
    f("origin", "enum", enum=["repository", "ai_generated"]),
    f("question_key", "str", required=False, when=("origin", "repository")),
    f("question_text", "text"),
    f("purpose", "enum", enum=PURPOSES),
    f("fresh", "bool"),
    f("unfamiliar_context", "bool"),
    f("student_response", "text"),
    f("claim", "text", required=False),
    f("reasoning_evidence", "text", required=False),
    f("method_elements", "text", required=False),
    f("units_correct", "tribool", required=False),
    f("criteria", "list_obj", of=[
        f("criterion", "enum", enum=SCIENCE_CRITERIA), f("marks_awarded", "num"), f("marks_available", "num"),
        f("evidence", "text"), f("uncertain", "bool")]),
    f("support_level", "enum", enum=SUPPORT_LEVELS),
    f("marking_rationale", "text"),
    f("proposed_bloom", "enum", required=False, enum=BLOOM),
    f("uncertain", "bool"),
    f("uncertainty_reason", "text", required=False),
    f("modelled_on", "list_str", required=False, help="Keys of the example questions this one was modelled on"),
    f("tutor_mark_scheme", "text", required=False, help="The mark points the tutor wrote and marked against"),
    f("stretch", "bool", required=False, help="true for a stretch question beyond the scope of teaching"),
]

ITEM_SCHEMAS = {"MATH": MATH_ITEM, "ENG": ENGLISH_ITEM, "SCI": SCIENCE_ITEM}


def schema_example(subject: str, provider: str, session_ref: str, session_type: str,
                   lo_codes: list[str], activity_ids: list[str]) -> dict:
    """Example report used inside prompts; shows every field with allowed values."""
    lo = lo_codes[0] if lo_codes else "<objective code>"
    if subject == "MATH":
        item = {"item_id": "Q1", "lo_code": lo, "origin": "ai_generated",
                "question_key": None, "question_text": "<exact question you asked>",
                "modelled_on": ["<example key>"], "tutor_mark_scheme": "<your mark points, e.g. M1 ... A1 ...>",
                "stretch": False,
                "purpose": "|".join(PURPOSES), "fresh": True, "unfamiliar_context": False,
                "student_answer": "<student's final answer verbatim>", "student_working": "<working verbatim or null>",
                "answer_correct": True, "working_valid": True,
                "method_marks_awarded": 1, "method_marks_available": 1, "answer_marks_awarded": 1,
                "answer_marks_available": 1, "units_correct": None, "calculator_used": False,
                "support_level": "|".join(SUPPORT_LEVELS),
                "error_classification": "none|calculation_slip|conceptual|procedural|reading_interpretation|uncertain",
                "marking_rationale": "<criterion or mark-scheme point used>", "proposed_bloom": "apply",
                "uncertain": False, "uncertainty_reason": None}
    elif subject == "ENG":
        item = {"item_id": "T1", "lo_code": lo,
                "task_type": "reading_comprehension|inference|writing|vocabulary|grammar|language_analysis|other",
                "purpose": "|".join(PURPOSES), "fresh": True, "passage_reused": False, "unfamiliar_context": False,
                "generated_text": "<the exact passage (with its line numbers) or task text you wrote>",
                "modelled_on": ["<example key>"], "tutor_mark_scheme": "<your marking points>", "stretch": False,
                "task_instructions": "<instructions given to the student>",
                "student_response": "<student's response verbatim>",
                "criteria": [{"criterion": "|".join(ENGLISH_CRITERIA), "marks_awarded": 2, "marks_available": 3,
                              "evidence": "<quote from the response>", "interpretive": False, "uncertain": False}],
                "support_level": "|".join(SUPPORT_LEVELS),
                "alignment_explanation": "<how this task addressed the objective and constraints>",
                "proposed_bloom": "analyse", "uncertain": False, "uncertainty_reason": None}
    else:
        item = {"item_id": "Q1", "lo_code": lo, "origin": "ai_generated",
                "question_key": None, "question_text": "<exact question you asked>",
                "modelled_on": ["<example key>"], "tutor_mark_scheme": "<your mark points>", "stretch": False,
                "purpose": "|".join(PURPOSES), "fresh": True, "unfamiliar_context": False,
                "student_response": "<verbatim>", "claim": "<student's claim>",
                "reasoning_evidence": "<reasoning/evidence used>", "method_elements": "<variables, fair test, etc. or null>",
                "units_correct": None,
                "criteria": [{"criterion": "|".join(SCIENCE_CRITERIA), "marks_awarded": 1, "marks_available": 2,
                              "evidence": "<quote>", "uncertain": False}],
                "support_level": "|".join(SUPPORT_LEVELS), "marking_rationale": "<rubric point used>",
                "proposed_bloom": "understand", "uncertain": False, "uncertainty_reason": None}
    rep = {
        "workflow": WORKFLOWS[provider]["id"], "report_schema": REPORT_SCHEMA_VERSION, "session_ref": session_ref,
        "subject": subject, "session_type": session_type, "model": "<model name/version or unknown>",
        "duration_minutes": 45, "objectives_addressed": lo_codes or [lo],
        "activities": [{"activity_id": a, "status": "|".join(ACTIVITY_STATUS), "note": None} for a in activity_ids],
        "items": [item],
        "errors_observed": [{"item_id": item["item_id"], "lo_code": lo, "error_type": "<short label>",
                             "description": "<what the student did>", "diagnosis_status": "|".join(DIAG_STATUS)}],
        "summary": {"practised": "", "strengths": "", "gaps": "", "next_step": ""},
        "uncertainty_notes": [],
    }
    if subject == "ENG":
        rep["vocabulary"] = [{"term": "<word>", "lo_code": lo, "evidence": "<sentence the student wrote>",
                              "status": "introduced|demonstrated"}]
    return rep


# ------------------------------------------------------------------- parsing
class ReportParseError(ValueError):
    pass


def detect_workflow(text: str) -> str | None:
    m = re.search(r'"workflow"\s*:\s*"([a-z]+)-s9/\d+"', text)
    return m.group(1) if m else None


def extract_json(text: str, provider: str) -> tuple[dict, list[str]]:
    """Pull the report JSON out of pasted text using the provider's wrapper."""
    wf = WORKFLOWS[provider]
    notes: list[str] = []
    t = text.strip()
    if not t:
        raise ReportParseError("Nothing was pasted.")
    body = None
    if wf["style"] == "fence":
        m = re.search(r"S9_REPORT_JSON\s*```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
        if m:
            body = m.group(1)
    elif wf["style"] == "tags":
        m = re.search(r"<session_report>\s*(.*?)\s*</session_report>", t, re.S)
        if m:
            body = m.group(1)
    else:
        m = re.search(re.escape(wf["start"]) + r"\s*(.*?)\s*" + re.escape(wf["end"]), t, re.S)
        if m:
            body = m.group(1)
    if body is None:
        notes.append(f"The report was not inside the expected {_wrapper_label(provider)} wrapper; the JSON was read directly.")
        body = t
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        raise ReportParseError("No JSON object was found. Paste the whole report the AI produced.")
    raw = body[start:end + 1]
    raw = raw.replace("“", '"').replace("”", '"')
    try:
        return json.loads(raw), notes
    except json.JSONDecodeError as exc:
        line = raw.splitlines()[exc.lineno - 1] if exc.lineno - 1 < len(raw.splitlines()) else ""
        raise ReportParseError(f"The JSON is not valid at line {exc.lineno}, column {exc.colno}: {exc.msg}. "
                               f"Near: {line.strip()[:80]}")


def _wrapper_label(provider: str) -> str:
    wf = WORKFLOWS[provider]
    if wf["style"] == "fence":
        return "S9_REPORT_JSON code block"
    if wf["style"] == "tags":
        return "<session_report> tags"
    return "'=== S9 REPORT START/END ===' markers"


# ---------------------------------------------------------------- validation
@dataclass
class Issue:
    severity: str          # error | flag | warning
    path: str
    message: str

    def as_dict(self):
        return {"severity": self.severity, "path": self.path, "message": self.message}


@dataclass
class ValidationResult:
    status: str = "invalid"
    issues: list[Issue] = field(default_factory=list)
    canonical: dict | None = None
    item_flags: dict[str, list[str]] = field(default_factory=dict)

    @property
    def errors(self):
        return [i for i in self.issues if i.severity == "error"]

    @property
    def flags(self):
        return [i for i in self.issues if i.severity == "flag"]

    def to_json(self) -> str:
        return json.dumps({"status": self.status, "issues": [i.as_dict() for i in self.issues],
                           "item_flags": self.item_flags})


@dataclass
class SessionContext:
    """What the app knows about the session the report claims to belong to."""
    session_ref: str
    provider: str
    subject: str
    session_type: str
    session_lo_codes: set[str]
    known_lo_codes: set[str]
    offered_item_keys: set[str]
    repo_item_lookup: callable          # item_key -> dict | None
    activity_ids: set[str]
    new_questions_only: bool = False    # v0.16.6: the prompt said "new questions only" (template 2 and later)


def _coerce(value, spec, path, issues: list[Issue]):
    t = spec["type"]
    if value is None:
        if t == "tribool" or not spec["required"]:
            return None
        issues.append(Issue("error", path, "must not be null"))
        return None
    if t in ("str", "text"):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        if not isinstance(value, str):
            issues.append(Issue("error", path, "must be text"))
            return None
        if t == "str" and spec["required"] and not value.strip():
            issues.append(Issue("error", path, "must not be empty"))
        return value
    if t == "num":
        if isinstance(value, bool):
            issues.append(Issue("error", path, "must be a number"))
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                v = float(value.strip())
                issues.append(Issue("warning", path, "number was given as text; converted"))
                return v
            except ValueError:
                pass
        issues.append(Issue("error", path, "must be a number"))
        return None
    if t in ("bool", "tribool"):
        if isinstance(value, bool):
            return value
        issues.append(Issue("error", path, "must be true or false" + (" or null" if t == "tribool" else "")))
        return None
    if t == "enum":
        if isinstance(value, str) and value.strip().lower() in spec["enum"]:
            return value.strip().lower() if spec["enum"][0].islower() else value.strip()
        if isinstance(value, str) and value.strip().upper() in spec["enum"]:
            return value.strip().upper()
        issues.append(Issue("error", path, f"must be one of: {', '.join(spec['enum'])}"))
        return None
    if t == "list_str":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            issues.append(Issue("error", path, "must be a list of text values"))
            return None
        return value
    if t == "list_obj":
        if not isinstance(value, list):
            issues.append(Issue("error", path, "must be a list"))
            return None
        if spec.get("of"):
            return [_obj(v, spec["of"], f"{path}[{i}]", issues) for i, v in enumerate(value)]
        return value
    if t == "obj":
        if not isinstance(value, dict):
            issues.append(Issue("error", path, "must be an object"))
            return None
        return _obj(value, spec["of"], path, issues)
    return value


def _obj(value, specs, path, issues: list[Issue]) -> dict:
    if not isinstance(value, dict):
        issues.append(Issue("error", path, "must be an object"))
        return {}
    out = {}
    names = {s["name"] for s in specs}
    for s in specs:
        p = f"{path}.{s['name']}" if path else s["name"]
        cond = s.get("when")
        required = s["required"] or (cond is not None and value.get(cond[0]) == cond[1])
        if s["name"] not in value:
            if required:
                issues.append(Issue("error", p, "is required but missing"))
            out[s["name"]] = None
            continue
        spec = dict(s, required=required)
        out[s["name"]] = _coerce(value[s["name"]], spec, p, issues)
    extra = {k: v for k, v in value.items() if k not in names}
    if extra:
        for k in extra:
            issues.append(Issue("flag", f"{path}.{k}" if path else k,
                                "unsupported field - kept in the original submission but not used"))
        out["_unsupported"] = extra
    return out


def _marks_ok(awarded, available, path, issues: list[Issue]) -> bool:
    if awarded is None or available is None:
        return False
    if available <= 0:
        issues.append(Issue("error", path, f"marks available must be more than 0 (got {available:g})"))
        return False
    if awarded < 0 or awarded > available:
        issues.append(Issue("error", path, f"impossible marks {awarded:g}/{available:g}"))
        return False
    return True


COPY_LIMIT = 0.6        # share of a question's 5-word runs found in one example: above this it is a copy


def _runs(text: str, n: int = 5) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {" ".join(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def copied_from(question: str, examples: dict[str, str]) -> tuple[str, float] | None:
    """v0.16.6: the example a question was copied from (most of its wording found there), or None."""
    q = _runs(question)
    if len(q) < 3:
        return None
    best = None
    for key, text in examples.items():
        share = len(q & _runs(text)) / len(q)
        if share >= COPY_LIMIT and (best is None or share > best[1]):
            best = (key, share)
    return best


def _check_new_question(it: dict, ctx: SessionContext, path: str, issues: list, flags: list) -> None:
    """Students only ever get new questions (user's rule, 3 Dec). A real repository question, or one copied from
    an example, is sent to Review instead of counting."""
    if it.get("origin") == "repository":
        flags.append("a real repository question was given to the student (lessons must use new questions)")
        issues.append(Issue("flag", f"{path}.origin", "a real repository question was used; the brief asked for new "
                                                      "questions only"))
        return
    text = it.get("question_text") or it.get("task_instructions") or ""
    examples = {}
    for key in ctx.offered_item_keys:
        ex = ctx.repo_item_lookup(key)
        if ex and ex.get("body_text") and ex.get("item_type") in ("question", "passage", None):
            examples[key] = ex["body_text"]
    hit = copied_from(text, examples)
    if hit:
        flags.append(f"question copied from example {hit[0]} ({hit[1]:.0%} the same wording)")
        issues.append(Issue("flag", f"{path}.question_text", f"this question copies example {hit[0]} "
                                                             f"({hit[1]:.0%} of its wording)"))


def validate(data: dict, ctx: SessionContext, parse_notes: list[str] | None = None) -> ValidationResult:
    res = ValidationResult()
    issues = res.issues
    for n in parse_notes or []:
        issues.append(Issue("warning", "", n))
    if not isinstance(data, dict):
        issues.append(Issue("error", "", "The report must be a JSON object."))
        return res
    wf = data.get("workflow")
    expected_wf = WORKFLOWS[ctx.provider]["id"]
    if isinstance(wf, str) and wf != expected_wf:
        other = wf.split("-")[0]
        issues.append(Issue("error", "workflow",
                            f"This report uses the '{wf}' workflow, but session {ctx.session_ref} was prepared for "
                            f"{ctx.provider} ('{expected_wf}'). Reports from different provider workflows are not "
                            f"interchangeable{' - paste it into the ' + other + ' session instead' if other in WORKFLOWS else ''}."))
    env = _obj(data, [s for s in ENVELOPE if s["name"] != "items"] + [f("items", "list_obj")] +
               ([f("vocabulary", "list_obj", required=False, of=VOCAB)] if ctx.subject == "ENG" else []), "", issues)
    if env.get("report_schema") and env["report_schema"] != REPORT_SCHEMA_VERSION:
        issues.append(Issue("error", "report_schema", f"must be '{REPORT_SCHEMA_VERSION}'"))
    if env.get("session_ref") and env["session_ref"].strip() != ctx.session_ref:
        issues.append(Issue("error", "session_ref",
                            f"'{env['session_ref']}' does not match this session ({ctx.session_ref}). "
                            "Make sure you are pasting the report for the session that is open."))
    if env.get("subject") and env["subject"] != ctx.subject:
        issues.append(Issue("error", "subject", f"is {env['subject']} but this is a {ctx.subject} session"))
    if env.get("session_type") and env["session_type"] != ctx.session_type:
        issues.append(Issue("error", "session_type", f"is {env['session_type']} but this session is {ctx.session_type}"))
    dur = env.get("duration_minutes")
    if dur is not None and (dur < 0 or dur > 600):
        issues.append(Issue("error", "duration_minutes", "must be between 0 and 600"))
    for i, code in enumerate(env.get("objectives_addressed") or []):
        if code not in ctx.known_lo_codes:
            issues.append(Issue("error", f"objectives_addressed[{i}]", f"unknown objective code '{code}' - codes are never substituted"))
        elif code not in ctx.session_lo_codes:
            issues.append(Issue("flag", f"objectives_addressed[{i}]", f"'{code}' was not part of this session's plan"))
    for i, a in enumerate(env.get("activities") or []):
        if a and a.get("activity_id") and ctx.activity_ids and a["activity_id"] not in ctx.activity_ids:
            issues.append(Issue("warning", f"activities[{i}]", f"activity '{a['activity_id']}' was not in the plan"))

    raw_items = data.get("items") if isinstance(data.get("items"), list) else []
    items = []
    seen_ids: set[str] = set()
    specs = ITEM_SCHEMAS[ctx.subject]
    for i, raw in enumerate(raw_items):
        path = f"items[{i}]"
        before = len([x for x in issues if x.severity == "error"])
        it = _obj(raw, specs, path, issues)
        iid = it.get("item_id") or f"#{i + 1}"
        flags = res.item_flags.setdefault(iid, [])
        if iid in seen_ids:
            issues.append(Issue("error", f"{path}.item_id", f"duplicate item_id '{iid}'"))
        seen_ids.add(iid)
        code = it.get("lo_code")
        if code and code not in ctx.known_lo_codes:
            issues.append(Issue("error", f"{path}.lo_code", f"unknown objective code '{code}' - fix the code; it is never substituted"))
        elif code and code not in ctx.session_lo_codes:
            flags.append("objective attribution outside this session's plan")
            issues.append(Issue("flag", f"{path}.lo_code", f"'{code}' was not planned for this session; attribution needs review"))
        if ctx.new_questions_only:
            _check_new_question(it, ctx, path, issues, flags)
        if it.get("origin") == "repository":
            key = it.get("question_key")
            if key:
                repo_item = ctx.repo_item_lookup(key)
                if not repo_item:
                    issues.append(Issue("error", f"{path}.question_key", f"repository question '{key}' does not exist"))
                else:
                    if ctx.offered_item_keys and key not in ctx.offered_item_keys:
                        flags.append("repository question was not offered in this session's prompt")
                        issues.append(Issue("flag", f"{path}.question_key", f"'{key}' was not included in the prompt"))
                    _check_repo_marks(ctx.subject, it, repo_item, path, issues, flags)
        if ctx.subject == "MATH":
            if it.get("method_marks_available") not in (None, 0):
                _marks_ok(it.get("method_marks_awarded"), it.get("method_marks_available"), f"{path}.method_marks", issues)
            else:
                _zero_ok(it, "method", path, issues)
            if it.get("answer_marks_available") not in (None, 0):
                _marks_ok(it.get("answer_marks_awarded"), it.get("answer_marks_available"), f"{path}.answer_marks", issues)
            else:
                _zero_ok(it, "answer", path, issues)
            if (it.get("method_marks_available") or 0) + (it.get("answer_marks_available") or 0) <= 0:
                issues.append(Issue("error", path, "total marks available must be more than 0"))
            if it.get("working_valid") is None and it.get("student_working"):
                flags.append("working present but validity not judged")
        else:
            crits = it.get("criteria") or []
            if not crits:
                issues.append(Issue("error", f"{path}.criteria", "at least one criterion is required"))
            for j, c in enumerate(crits):
                if not c:
                    continue
                _marks_ok(c.get("marks_awarded"), c.get("marks_available"), f"{path}.criteria[{j}]", issues)
                if c.get("uncertain"):
                    flags.append(f"criterion '{c.get('criterion')}' marked uncertain")
                if ctx.subject == "ENG" and c.get("interpretive"):
                    flags.append(f"interpretive judgement on '{c.get('criterion')}'")
            if ctx.subject == "ENG":
                if not (it.get("alignment_explanation") or "").strip():
                    flags.append("no explanation of curriculum alignment")
                if it.get("task_type") in ("reading_comprehension", "inference", "language_analysis") and \
                        not (it.get("generated_text") or "").strip():
                    flags.append("reading task without the passage text")
        if it.get("uncertain"):
            flags.append("tutor marked this item uncertain: " + (it.get("uncertainty_reason") or "no reason given"))
        if it.get("purpose") in ("assessment", "retrieval") and it.get("fresh") is False and not it.get("passage_reused"):
            flags.append("assessment item is not fresh")
        it["_had_errors"] = len([x for x in issues if x.severity == "error"]) > before
        items.append(it)
        if not flags:
            res.item_flags.pop(iid, None)
    if not raw_items:
        issues.append(Issue("warning", "items", "No question/task items were reported, so no learning evidence will be recorded."))
    for i, e in enumerate(env.get("errors_observed") or []):
        if e and e.get("item_id") and e["item_id"] not in seen_ids:
            issues.append(Issue("warning", f"errors_observed[{i}]", f"refers to unknown item '{e['item_id']}'"))
        if e and e.get("lo_code") and e["lo_code"] not in ctx.known_lo_codes:
            issues.append(Issue("error", f"errors_observed[{i}].lo_code", f"unknown objective code '{e['lo_code']}'"))
    blob = json.dumps(data).lower()
    if "mastered" in blob or "mastery" in blob:
        issues.append(Issue("warning", "summary", "Statements about mastery in the report are not used. "
                                                  "Mastery is decided only by the app's evidence rules."))
    env["items"] = items
    res.canonical = env
    if res.errors:
        res.status = "invalid"
    elif res.flags or res.item_flags:
        res.status = "valid_with_flags"
    else:
        res.status = "valid"
    return res


def _zero_ok(it, kind, path, issues):
    if it.get(f"{kind}_marks_available") == 0 and (it.get(f"{kind}_marks_awarded") or 0) != 0:
        issues.append(Issue("error", f"{path}.{kind}_marks", "marks awarded but none available"))
        return False
    return True


def _check_repo_marks(subject, it, repo_item, path, issues, flags):
    mm = repo_item.get("max_marks")
    if mm is None:
        return
    if subject == "MATH":
        total = (it.get("method_marks_available") or 0) + (it.get("answer_marks_available") or 0)
    else:
        total = sum((c or {}).get("marks_available") or 0 for c in it.get("criteria") or [])
    if total and abs(total - mm) > 1e-9:
        flags.append(f"marks available {total:g} differ from the repository's {mm:g}")
        issues.append(Issue("flag", path, f"reported marks available ({total:g}) differ from the repository ({mm:g})"))


def correction_prompt(provider: str, session_ref: str, result: ValidationResult) -> str:
    errs = "\n".join(f"- {i.path or 'report'}: {i.message}" for i in result.errors) or "- (none)"
    flags = "\n".join(f"- {i.path or 'report'}: {i.message}" for i in result.flags[:15])
    wf = WORKFLOWS[provider]
    if provider == "claude":
        return (f"<correction_request session=\"{session_ref}\">\nThe tutoring app could not accept the session report.\n"
                f"<problems>\n{errs}\n</problems>\n"
                + (f"<also_check>\n{flags}\n</also_check>\n" if flags else "") +
                "<instructions>\nOutput the complete corrected report again inside <session_report></session_report> tags, "
                "as one JSON object using exactly the same schema. Fix only what is listed. Do not invent marks, codes or "
                "answers: if something cannot be determined, use null and set \"uncertain\": true with a reason.\n"
                "</instructions>\n</correction_request>")
    if provider == "gemini":
        return (f"CORRECTION REQUEST - session {session_ref}\n\n1. Problems found by the tutoring app:\n{errs}\n\n"
                + (f"2. Please also check:\n{flags}\n\n" if flags else "") +
                f"3. Re-output the complete corrected report between the lines\n{wf['start']}\n{wf['end']}\n"
                "as one JSON object with the same schema. Change only what is needed; if something cannot be determined use "
                "null and set \"uncertain\": true with a reason. Do not invent marks, codes or answers.")
    return (f"## Correction needed (session {session_ref})\n\nThe tutoring app could not accept the report:\n{errs}\n\n"
            + (f"Also check:\n{flags}\n\n" if flags else "") +
            "Please reply with the complete corrected report: a line containing S9_REPORT_JSON followed by one ```json code "
            "block with the same schema. Fix only the listed problems. Never invent marks, codes or answers; use null and "
            "\"uncertain\": true with a reason when unsure.")
