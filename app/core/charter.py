"""CamJr Studio only: the tutor charter (0.18.0).

The charter is the TEACHING WORDING of a lesson: the tutor's rules, the teaching methods, the Bloom ladder, the lesson
plans, the report example. It is the owner's most valuable text, so it is not kept in the (public) repository from
now on. It lives as one file, charter.json, in the Drive master folder next to the content packs, and CamJr Studio
sends it to the credits server in "Publish to server". The server builds every lesson brief from it; learners' computers
never hold it.

First time only: "Create the charter" writes charter.json from the wording the app already has (the copy-paste prompt
of releases up to 0.17.x). After that the owner edits the file; the app never overwrites it.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.config import PROMPT_TEMPLATE_VERSION, SUBJECT_NAMES
from app.core import prompts
from app.core.reports import ACTIVITY_STATUS, WORKFLOWS, schema_example

FILE_NAME = "charter.json"
SUBJECT_CODES = ("MATH", "ENG", "SCI")

# The keys the server needs (server/src/brief.js CHARTER_KEYS).
REQUIRED = ("intro", "order", "subject_names", "session_types", "rules", "teaching_methods", "bloom_ladder", "methods_head",
            "bloom_head", "start_line", "rung_start", "conventions", "reminder", "plans", "plan_total", "stretch_line",
            "scope_head", "scope_none", "examples_note", "examples_none", "english_spec_default", "report", "template_version")


class CharterError(Exception):
    pass


def charter_path(folder: str | Path) -> Path:
    return Path(folder) / FILE_NAME


def _inputs(subject: str, **over) -> prompts.PromptInputs:
    return prompts.PromptInputs(provider="claude", subject=subject, session_ref="x", session_type="tutoring",
                                objectives=[], **over)


def _common_prefix(lists: list[list[str]]) -> list[str]:
    out: list[str] = []
    for items in zip(*lists):
        if all(i == items[0] for i in items):
            out.append(items[0])
        else:
            break
    return out


def seed() -> dict:
    """The charter made from the wording built into this version of the app."""
    rules = {s: prompts._rules(_inputs(s)) for s in SUBJECT_CODES}
    common = _common_prefix(list(rules.values()))
    pictures = ""
    per_subject: dict[str, list[str]] = {}
    for s, r in rules.items():
        tail = r[len(common):]
        if tail and tail[-1].startswith("Pictures:"):
            pictures = tail[-1]
            tail = tail[:-1]
        per_subject[s] = tail
    # the starting rung depends on the student's evidence (see prompts._approach_lines)
    starts: dict[str, str] = {}
    for key, status in (("novice", "not_started"), ("middle", "practising"), ("strong", "secure")):
        line = prompts._approach_lines(_inputs("MATH", evidence={"x": {"status": status}}))[-1]
        starts[key] = line.split("(from the evidence above): ")[1].split(". The pre-test")[0]
    line = prompts._approach_lines(_inputs("MATH"))[-1]
    start_line = line.replace(starts["novice"], "{start}", 1)
    lines = prompts._approach_lines(_inputs("MATH"))
    bloom_at = lines.index("Adaptive Bloom ladder:")
    plans = {s: {t: [{k: a[k] for k in ("id", "title", "minutes", "purpose")} for a in acts]
                 for t, acts in prompts.PLAN_TEMPLATES[s].items()} for s in SUBJECT_CODES}
    plans["common"] = {t: [{k: a[k] for k in ("id", "title", "minutes", "purpose")} for a in acts]
                       for t, acts in prompts.COMMON_PLANS.items()}
    # the report example is made once per subject with markers the server fills in (objective, activities ...)
    example = {s: schema_example(s, "claude", "{{REF}}", "{{TYPE}}", ["{{LO}}"], []) for s in SUBJECT_CODES}
    report_lines = prompts._report_instructions("claude", example["MATH"], "tutoring")
    purpose_at = next(i for i, x in enumerate(report_lines) if x.startswith("Item purpose: "))
    after = report_lines[purpose_at + 1:-1]
    return {
        "_about": ("The CamJr tutor charter: the teaching wording the credits server builds every lesson from. "
                   "Edit it here, then CamJr Studio > Settings > Premium credits > Publish to server. "
                   "Keep this file private (the Drive master folder). Do not put it in the public repository."),
        "template_version": PROMPT_TEMPLATE_VERSION,
        "intro": prompts._format("claude", {}),
        "order": list(prompts.ORDER),
        "subject_names": dict(SUBJECT_NAMES),
        "session_types": dict(prompts.SESSION_TYPES),
        "rules": {"common": common, **per_subject, "pictures": pictures,
                  "approach_change": "CHANGE OF APPROACH: " + prompts.APPROACH_CHANGE_TEXT},
        "teaching_methods": list(prompts.TEACHING_METHODS),
        "methods_head": lines[0],
        "bloom_head": lines[bloom_at],
        "bloom_ladder": list(prompts.BLOOM_LADDER),
        "start_line": start_line.lstrip("- ").strip() if start_line.startswith("- ") else start_line,
        "rung_start": starts,
        "conventions": list(prompts.CONVENTIONS),
        "reminder": list(prompts.REMINDER),
        "plans": plans,
        "plan_total": prompts.PLAN_TOTAL,
        "stretch_line": prompts.STRETCH_LINE,
        "scope_head": prompts.SCOPE_HEAD,
        "scope_none": prompts.SCOPE_NONE,
        "examples_note": prompts.EXAMPLES_NOTE,
        "examples_none": prompts.EXAMPLES_NONE,
        "english_spec_default": dict(prompts.ENGLISH_SPEC_DEFAULT),
        "char_limit": 30000,
        "report": {"workflow_id": WORKFLOWS["claude"]["id"], "activity_status": "|".join(ACTIVITY_STATUS),
                   "common": report_lines[:purpose_at], "after_common": after, "purpose_guide": dict(prompts.PURPOSE_GUIDE),
                   "example": example},
    }


def problems(c) -> list[str]:
    """Plain-words problems that would stop the server using this charter (it checks again itself)."""
    if not isinstance(c, dict):
        return ["The charter file is not a JSON object."]
    out = [f'Missing "{k}".' for k in REQUIRED if c.get(k) in (None, "", [], {})]
    r = c.get("rules") or {}
    if isinstance(r, dict):
        if not r.get("common"):
            out.append("There are no common rules.")
        for s in SUBJECT_CODES:
            if not isinstance(r.get(s), list):
                out.append(f"There are no rules for {s}.")
    for s in SUBJECT_CODES:
        if not ((c.get("plans") or {}).get(s) or {}).get("tutoring"):
            out.append(f"There is no tutoring plan for {s}.")
        if not (((c.get("report") or {}).get("example") or {}).get(s)):
            out.append(f"There is no report example for {s}.")
    return out


def load(folder: str | Path) -> dict:
    """The owner's charter from the master folder. Raises CharterError saying what to do."""
    p = charter_path(folder)
    if not p.exists():
        raise CharterError(f"There is no {FILE_NAME} in the master folder yet. Use \"Create the charter\" first.")
    try:
        c = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CharterError(f"{FILE_NAME} could not be read: {exc}") from exc
    found = problems(c)
    if found:
        raise CharterError(f"{FILE_NAME} is not complete: " + " ".join(found[:5]))
    return c


def create_file(folder: str | Path) -> Path:
    """Write the starting charter once. Never overwrites the owner's file."""
    p = charter_path(folder)
    if p.exists():
        raise CharterError(f"{FILE_NAME} already exists in the master folder; it was left as it is.")
    if not Path(folder).is_dir():
        raise CharterError("The master folder is not available. Is Google Drive running and signed in?")
    tmp = p.with_name(p.name + ".partial")
    tmp.write_text(json.dumps(seed(), ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p
