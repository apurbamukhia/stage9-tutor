"""The lesson inside CamJr (0.18.0): the logic, without screens.

A lesson is a chat with the tutor, paid with credits. The teaching brief is built on the credits server; this computer
sends only
  * which lesson: subject, objective code(s), session type, the plan with the activities the student skipped,
  * what the student's OWN records say about those objectives and their direct prerequisites (the snapshot),
  * the chat so far.
The chat is kept in the local database (session_drafts), never on the server. At the end the tutor writes the session
report (the same report the copy-paste tutor wrote) and the app's own checker accepts or rejects it, exactly as before.
"""
from __future__ import annotations

import json

from app.config import Settings
from app.core import curriculum, repository, sessions
from app.db.connection import Database
from app.premium.client import PremiumClient, PremiumError, Reply

LESSON_PROVIDER = "claude"        # lessons use the report wrapper of this workflow: <session_report> ... </session_report>
START_TEXT = "Hello, I am ready to start."
END_TEXT = "END SESSION"


class LessonError(Exception):
    pass


def lesson_mode() -> bool:
    """CamJr (the learner's app) has the tutor inside and is paid only: there is no copy-paste step. The Studio and a
    source checkout keep the copy-paste prompt (a source checkout can switch the lesson on with CAMJR_LESSONS=1)."""
    import os

    from app import edition
    return edition.is_student() or bool(os.environ.get("CAMJR_LESSONS"))


def snapshot(db: Database, session_id: int) -> dict:
    """The student's records for the session's objective(s) and their direct prerequisites - nothing else."""
    s = sessions.get_session(db, session_id)
    evidence, prereq, errors, last = {}, {}, [], {}
    approach = False
    for o in s["objectives"]:
        code = o["lo_code"]
        prog = curriculum.objective(db, lo_id=o["lo_id"]) or {}
        evidence[code] = sessions.evidence_summary(db, o)
        ls = sessions._last_session(db, o["lo_id"])
        if ls:
            last[code] = ls
        approach = approach or (prog.get("consecutive_low") or 0) >= 2
        for p in repository.prerequisites_for(db, code, verified_only=True):
            po = curriculum.objective(db, lo_code=p["prerequisite_lo_code"])
            if po:
                prereq[po["lo_code"]] = po.get("status") or "not_started"
        for e in sessions.open_errors_for(db, o["lo_id"]):
            errors.append({k: e.get(k) for k in ("lo_code", "diagnosis_status", "recurrence_count", "description")})
    return {"evidence": evidence, "prereq_status": prereq, "open_errors": errors, "last_session": last,
            "approach_change": approach}


def lesson_body(db: Database, session_id: int, level: str, messages: list[dict]) -> dict:
    s = sessions.get_session(db, session_id)
    body = {"level": level, "subject": s["subject_code"], "lo_codes": [o["lo_code"] for o in s["objectives"]],
            "session_type": s["session_type"], "session_ref": s["session_ref"],
            "plan": [{"id": a["id"], "skip": bool(a.get("skip"))} for a in s["plan"]],
            "snapshot": snapshot(db, session_id), "messages": messages}
    if s.get("english_spec_json"):
        body["english_spec"] = json.loads(s["english_spec_json"])
    return body


class LessonChat:
    """One lesson's conversation. The chat is saved after every reply, so closing the app loses nothing."""

    def __init__(self, db: Database, settings: Settings, client: PremiumClient, session_id: int, level: str = "standard"):
        self.db, self.settings, self.client, self.session_id = db, settings, client, session_id
        self.level = level
        self.messages: list[dict] = []
        self.last: Reply | None = None
        d = sessions.get_draft(db, session_id)
        try:
            state = json.loads(d["state_json"]) if d and d.get("state_json") else {}
        except (TypeError, ValueError):
            state = {}
        if isinstance(state, dict) and isinstance(state.get("chat"), list):
            self.messages = [m for m in state["chat"] if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                             and isinstance(m.get("content"), str)]
            self.level = state.get("level") or level

    def save(self) -> None:
        sessions.save_draft(self.db, self.session_id, {"chat": self.messages, "level": self.level, "lesson": True})

    @property
    def started(self) -> bool:
        return bool(self.messages)

    def shown(self) -> list[dict]:
        """What the student sees: the chat without the app's own opening line."""
        return [m for i, m in enumerate(self.messages) if not (i == 0 and m["role"] == "user" and m["content"] == START_TEXT)]

    # The screen runs the network call on a background thread, and the database must stay on the main thread: so a
    # message is three steps - prepare (database), deliver (network only), accept (database). `send` does all three,
    # with `net` (default: deliver itself) as the way to run the network step, e.g. on a background thread.
    def prepare(self, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise LessonError("Type something first.")
        return lesson_body(self.db, self.session_id, self.level, self.messages + [{"role": "user", "content": text}])

    def deliver(self, body: dict) -> Reply:
        r = self.client.lesson(body)
        if not r.text.strip():
            raise LessonError("The tutor sent an empty reply (nothing was lost). Please send your message again.")
        return r

    def accept(self, text: str, r: Reply) -> Reply:
        self.messages.append({"role": "user", "content": text.strip()})
        self.messages.append({"role": "assistant", "content": r.text})
        self.last = r
        self.save()
        return r

    def send(self, text: str, net=None) -> Reply:
        body = self.prepare(text)
        return self.accept(text, (net or self.deliver)(body))

    def begin(self, net=None) -> Reply:
        return self.send(START_TEXT, net)

    def _report_text(self) -> str | None:
        for m in reversed(self.messages):
            if m["role"] == "assistant" and "<session_report>" in m["content"]:
                return m["content"]
            if m["role"] == "assistant":
                break
        return None

    def finish(self, net=None) -> sessions.SubmitResult:
        """Ask the tutor for the report (unless it has just written it), let the app check it, and when the checker
        asks for corrections, pass them to the tutor - up to the app's retry limit. The last result is returned."""
        text = self._report_text()
        if text is None:
            text = self.send(END_TEXT, net).text
        sessions.mark_started(self.db, self.session_id)
        sessions.save_draft(self.db, self.session_id, None, text)
        res = sessions.submit_report(self.db, self.settings, self.session_id, text)
        while not res.accepted and not res.already and res.correction_prompt and res.retries_left > 0:
            text = self.send(res.correction_prompt, net).text
            sessions.save_draft(self.db, self.session_id, None, text)
            res = sessions.submit_report(self.db, self.settings, self.session_id, text)
        return res


GATE_CODES = ("needs_sign_in", "consent_needed")


def friendly(exc: PremiumError) -> str:
    """A plain sentence for a student or parent for the errors a lesson can meet."""
    code = getattr(exc, "code", "")
    if code in ("lessons_empty", "lesson_missing", "lessons_not_set_up", "lesson_not_ready"):
        return "This lesson is not ready yet. Please tell the person who runs CamJr."
    if code == "no_credits":
        return "Your credits are used up. Add credit to carry on - your lesson is saved."
    if code == "slow_down":
        return "That was a lot of messages in a minute. Wait a moment, then send again."
    if code == "level_not_ready":
        return "This level has no tutor for this subject yet. Choose another level."
    if code == "blocked":
        return "This account is paused. Please tell the person who runs CamJr."
    return str(exc)
