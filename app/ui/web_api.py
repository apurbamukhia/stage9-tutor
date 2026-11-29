"""Data for the new screens (v0.8.0). Plain Python on top of app.core - no Qt here, so it is tested on its own.

Every function returns JSON-ready dicts. The web screens show numbers, icons and short titles; the full
objective wording travels along for tooltips and the "Official wording" disclosure.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from app.config import APP_VERSION, SUBJECTS
from app.core import chapters, curriculum, pathway, planner, repository, sessions

SUBJECT_KEYS = {"MATH": "math", "ENG": "eng", "SCI": "sci"}
SUBJECT_SHORT = {"MATH": "Maths", "ENG": "English", "SCI": "Science"}
STRAND_ICON = {"Biology": "leaf", "Chemistry": "flask", "Physics": "bolt", "Earth and space": "globe",
               "Thinking and working scientifically": "lens", "Science in context": "chat", "Number": "hash",
               "Algebra": "xvar", "Geometry and measure": "tri", "Statistics and probability": "bars",
               "Thinking and working mathematically": "lens", "Reading": "book", "Writing": "pen",
               "Speaking and listening": "chat", "Other": "doc"}
KIND_ICON = {"Revise": "revise", "Fix a gap": "flag", "Confirm mastery": "target", "Practise": "target", "New": "spark"}
TYPE_ICON = {"tutoring": "spark", "practice": "target", "diagnosis": "flag", "reassessment": "target", "retrieval": "revise"}
TYPE_WORD = {"tutoring": "Learn", "practice": "Practise", "diagnosis": "Fix a gap", "reassessment": "Confirm",
             "retrieval": "Revise"}
LEVEL_STEP = {"Not started": 0, "Getting started": 1, "Developing": 2, "Secure": 3, "Mastered": 4, "No objectives": 0}

_VERBS = ("describe", "explain", "know and use", "know that", "know", "understand that", "understand", "use",
          "identify", "recognise", "recognize", "deduce", "estimate", "calculate", "interpret", "discuss", "compare",
          "investigate", "evaluate", "analyse", "analyze", "develop", "make", "apply", "construct", "draw", "plan",
          "suggest", "decide", "sort", "present", "find", "solve", "write", "read", "explore", "consider", "show",
          "demonstrate", "summarise", "summarize", "infer")


_VAGUE = {"science", "issues", "examples", "equipment", "people", "uses", "conclusions", "experiments", "energy",
          "evidence", "results", "models", "symbols"}
_CUT = {"is", "are", "occurs", "occur", "to", "which", "that", "when", "could", "can", "contain", "contains",
        "contribute", "contributes", "affect", "affects", "affected", "relate", "relates", "using", "by", "with",
        "including", "where", "whether"}


def short_title(lo: dict) -> str:
    """A few plain words for an objective (the full wording stays one hover away).
    Uses plain_language when the curriculum has it."""
    if lo.get("plain_language"):
        return lo["plain_language"].strip()
    t = re.sub(r"\s+", " ", (lo.get("lo_text") or "").strip())
    t = re.sub(r"^\(Demo objective[^)]*\)\s*", "", t)
    low = t.lower()
    for v in _VERBS:
        if low.startswith(v + " "):
            t = t[len(v) + 1:]
            break
    t = re.sub(r"^(what could happen to|what happens to|how to|how|what|that|why|when|and \w+|to)\s+", "", t, flags=re.I)
    t = re.sub(r"^(the|a|an|some)\s+", "", t, flags=re.I)
    body = t
    t = re.split(r"\s*(?:[;:(]|\. | e\.g\.)", t, maxsplit=1)[0]
    parts = t.split(", ")
    if len(parts) > 1 and len(parts[0].split()) > 2:
        t = parts[0]
    words = t.split()
    out = []
    for i, w in enumerate(words):
        lw = w.lower().strip(",")
        nxt = words[i + 1].lower() if i + 1 < len(words) else ""
        if i >= 1 and (lw in _CUT or (lw == "and" and (nxt in _VERBS or nxt in ("how", "why", "the")))):
            break
        out.append(w)
        if len(out) >= 6:
            break
    t = " ".join(out).rstrip(".,")
    if len(out) >= 6 and len(words) > 6:
        t += "…"
    if len(out) == 1 and (len(out[0]) < 7 or out[0].lower() in _VAGUE) and len(words) > 1:
        bw = body.split()       # too vague on its own: show the opening words instead
        t = " ".join(bw[:6]).rstrip(".,") + ("…" if len(bw) > 6 else "")
    return (t[:1].upper() + t[1:]) if t else (lo.get("lo_code") or "")


def _code(lo_code: str) -> str:
    return re.sub(r"^\*?9", "", lo_code or "")


def _lo_brief(o: dict, subject: str) -> dict:
    strand = chapters.strand_of(subject, o["lo_code"], o.get("topic_name") or "")
    return {"lo_id": o["lo_id"], "code": o["lo_code"], "short_code": _code(o["lo_code"]), "title": short_title(o),
            "text": o.get("lo_text") or "", "subject": SUBJECT_KEYS.get(subject, "sci"), "strand": strand,
            "icon": STRAND_ICON.get(strand, "doc")}


def _state(o: dict) -> str:
    b = chapters.bucket(o)
    if o.get("retention_status") == "due":
        return "due"
    return {"mastered": "done", "provisional": "once", "review": "review", "learning": "learning",
            "not_started": "new"}[b]


# ------------------------------------------------------------------ shell
def shell(ctx, pending_update=None, pending_content=None) -> dict:
    from app.core import content
    db = ctx.db
    locked = content.repository_locked(ctx.settings, db)
    review = len(sessions.pending_evidence(db)) + len(sessions.report_issues(db))
    if not locked:
        try:
            review += len(repository.verification_queue(db))
        except Exception:  # noqa: BLE001
            pass
    c = content.config(ctx.settings)
    return {"version": APP_VERSION, "theme": ctx.settings.get("ui_theme") or "dark",
            "high_contrast": bool(ctx.settings.get("high_contrast")), "demo": bool(db.demo),
            "role": content.role(ctx.settings), "role_fixed": bool(__import__("app.edition", fromlist=["x"]).fixed_role()),
            "app_name": __import__("app.config", fromlist=["x"]).APP_NAME, "content_version": c.get("installed_version") or 0,
            "review": review, "update": pending_update, "content": pending_content,
            "backup": (ctx.settings.get("backup") or {}).get("last_success")}


# ------------------------------------------------------------------ today
def _subject_rings(db) -> list[dict]:
    out = []
    for code, name, _ in SUBJECTS:
        objs = curriculum.objectives(db, code)
        counts = {b: 0 for b in chapters.BUCKETS}
        due = 0
        for o in objs:
            counts[chapters.bucket(o)] += 1
            due += 1 if o.get("retention_status") == "due" else 0
        total = sum(counts.values())
        started = total - counts["not_started"]
        out.append({"code": code, "key": SUBJECT_KEYS[code], "name": name, "total": total, "started": started,
                    "pct": round(100 * started / total) if total else 0,
                    "mastered": counts["mastered"], "mastered_pct": round(100 * counts["mastered"] / total) if total else 0,
                    "due": due, "level": LEVEL_STEP.get(chapters.level(counts)[1], 0)})
    return out


def today(ctx) -> dict:
    db = ctx.db
    student = curriculum.get_student(db)
    name = student.get("display_name") or ctx.settings.get("display_name") or ""
    h = datetime.now().hour
    greeting = "Good morning" if h < 12 else ("Good afternoon" if h < 18 else "Good evening")
    data = {"greeting": greeting, "name": name, "date": f"{date.today():%a %d %b}",
            "curriculum": curriculum.curriculum_loaded(db), "plan": [], "week": [], "subjects": [],
            "unfinished": [], "missing_reports": 0}
    if not data["curriculum"]:
        return data
    data["subjects"] = _subject_rings(db)
    for s in sessions.unfinished_sessions(db):
        data["unfinished"].append({"session_id": s["session_id"], "subject": SUBJECT_KEYS.get(s.get("subject_code"), "sci"),
                                   "subject_name": s["subject_name"], "codes": s["lo_codes"] or "",
                                   "status": s["status"]})
    data["missing_reports"] = len(sessions.missing_reports(db))
    if planner.config(ctx.settings).get("enabled", True):
        try:
            days = planner.week_plan(db, ctx.settings)
        except Exception:  # noqa: BLE001 - the plan must never stop Today from showing
            days = []
        for d in days:
            data["week"].append({"day": f"{d.day:%a}"[0], "date": d.day.isoformat(), "today": d.is_today,
                                 "rest": d.rest, "past": d.past, "done_count": d.sessions_done,
                                 "items": [{"subject": SUBJECT_KEYS.get(i.subject, "sci"), "done": i.done} for i in d.items]})
            if d.is_today:
                for i in d.items:
                    o = curriculum.objective(db, lo_id=i.lo_id) or {"lo_code": i.lo_code, "lo_text": i.lo_text,
                                                                    "lo_id": i.lo_id}
                    q = len(repository.items_for_lo(db, ctx.settings, i.lo_code, ("question",)))
                    data["plan"].append({**_lo_brief(o, i.subject), "subject_code": i.subject, "kind": i.kind,
                                         "kind_icon": KIND_ICON.get(i.kind, "spark"), "session_type": i.session_type,
                                         "reason": i.reason, "done": i.done, "questions": q,
                                         "minutes": 30})
                data["rest_today"] = d.rest
    if not data["plan"]:
        # no plan (planner off or rest day): offer the top suggestion per subject
        for code, _, _ in SUBJECTS:
            for r in pathway.recommend(db, code, limit=1):
                o = curriculum.objective(db, lo_id=r["lo_id"])
                if o:
                    data["plan"].append({**_lo_brief(o, code), "subject_code": code, "kind": r["action"],
                                         "kind_icon": TYPE_ICON.get(r["session_type"], "spark"),
                                         "session_type": r["session_type"], "reason": r["reason"], "done": False,
                                         "questions": len(repository.items_for_lo(db, ctx.settings, o["lo_code"],
                                                                                 ("question",))),
                                         "minutes": 30, "suggestion": True})
    data["week_minutes"] = _week_minutes(db)
    return data


def _week_minutes(db) -> int:
    monday = date.fromordinal(date.today().toordinal() - date.today().weekday()).isoformat()
    row = db.student.execute("SELECT COALESCE(SUM(total_time_seconds),0) FROM learning_sessions "
                             "WHERE status IN ('completed','partial') AND COALESCE(started_at, created_at) >= ?",
                             (monday,)).fetchone()
    return round((row[0] or 0) / 60)


# ------------------------------------------------------------------ learn
def learn(ctx, subject: str | None = None) -> dict:
    db = ctx.db
    subject = subject or "MATH"
    ov = chapters.overview(db, subject)
    strands = []
    for s in ov:
        chs = []
        for ch in s.chapters:
            objs = []
            for o in ch.objectives:
                b = _lo_brief(o, subject)
                rec = o.get("rec")
                objs.append({**b, "state": _state(o), "session_type": o["session_type"],
                             "suggested": bool(o.get("suggested")), "rank": rec["rank"] if rec else None,
                             "action": rec["action"] if rec else None, "reason": rec["reason"] if rec else None})
            chs.append({"topic_id": ch.topic_id, "name": ch.name, "started": ch.started, "total": ch.total,
                        "pct": ch.coverage, "level": LEVEL_STEP.get(ch.level[1], 0), "suggested": ch.suggested,
                        "objectives": objs})
        strands.append({"name": s.name, "icon": STRAND_ICON.get(s.name, "doc"), "started": s.started, "total": s.total,
                        "pct": s.coverage, "level": LEVEL_STEP.get(s.level[1], 0), "due": s.due,
                        "suggested": s.suggested, "chapters": chs})
    recs = pathway.recommend(db, subject, limit=3)
    return {"subject": subject, "key": SUBJECT_KEYS.get(subject, "sci"), "strands": strands,
            "top": [r["lo_id"] for r in recs]}


def objective(ctx, lo_id: int) -> dict:
    db = ctx.db
    o = curriculum.objective(db, lo_id=lo_id)
    if not o:
        return {}
    subject = o["subject_code"]
    b = _lo_brief(o, subject)
    recs = {r["lo_id"]: r for r in pathway.recommend(db, subject, limit=200)}
    rec = recs.get(lo_id)
    stype = rec["session_type"] if rec else chapters.suggested_type(o)
    n_sessions = db.student.execute("SELECT COUNT(*) FROM session_objectives so JOIN learning_sessions s "
                                    "ON s.session_id=so.session_id WHERE so.lo_id=? AND s.status IN ('completed','partial')",
                                    (lo_id,)).fetchone()[0]
    prereqs = []
    for p in repository.prerequisites_for(db, o["lo_code"], verified_only=True):
        po = curriculum.objective(db, lo_code=p["prerequisite_lo_code"])
        if po:
            prereqs.append({**_lo_brief(po, subject), "state": _state(po)})
    provider = (ctx.settings.get("providers") or {}).get(subject, "chatgpt")
    from app.config import PROVIDERS
    return {**b, "subject_code": subject, "state": _state(o), "session_type": stype,
            "types": [{"key": k, "word": TYPE_WORD[k], "icon": TYPE_ICON[k]} for k in
                      ("retrieval", "practice", "tutoring", "reassessment", "diagnosis")],
            "last_score": o.get("latest_score_pct"), "sessions": n_sessions,
            "questions": len(repository.items_for_lo(db, ctx.settings, o["lo_code"], ("question",))),
            "reason": rec["reason"] if rec else None, "action": rec["action"] if rec else None,
            "prerequisites": prereqs, "tutor": PROVIDERS.get(provider, {}).get("name", provider), "minutes": 30}
