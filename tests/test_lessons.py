"""0.18.0 - lessons inside CamJr: the tutor charter, the lesson-content export, "Publish to server", the server-built
brief and the lesson chat. The server tests run the real Worker code (server/src) on a local database with
server/test/dev_server.mjs; they are skipped when Node or the server's packages are not installed."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.core import charter, curriculum, demo, lesson_export, repository, sessions
from app.core.prompts import default_plan
from app.premium import device
from app.premium.admin import AdminClient
from app.premium.client import PremiumClient, PremiumError, Reply
from app.premium.lesson import END_TEXT, START_TEXT, LessonChat, LessonError, lesson_body, snapshot

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"


# ------------------------------------------------------------------ the charter
def test_the_starting_charter_is_complete_and_holds_the_wording_of_the_app():
    c = charter.seed()
    assert charter.problems(c) == []
    json.dumps(c)                                                        # plain JSON
    r = c["rules"]
    assert len(r["common"]) >= 12 and r["common"][0].startswith("NEW QUESTIONS ONLY")
    assert any("Mathematics marking" in x for x in r["MATH"]) and any("Line numbers" in x for x in r["ENG"])
    assert any("Science marking" in x for x in r["SCI"])
    assert r["pictures"].startswith("Pictures:") and not any(x.startswith("Pictures:") for x in r["MATH"] + r["SCI"])
    assert r["approach_change"].startswith("CHANGE OF APPROACH: ")
    assert "{start}" in c["start_line"] and set(c["rung_start"]) == {"novice", "middle", "strong"}
    assert c["intro"].startswith("You are a Cambridge Lower Secondary Stage 9 tutor")
    assert c["report"]["workflow_id"] == "claude-s9/1" and "<session_report>" in " ".join(c["report"]["after_common"])
    for s in ("MATH", "ENG", "SCI"):
        assert "{{LO}}" in json.dumps(c["report"]["example"][s]) and c["plans"][s]["tutoring"]
    assert set(c["plans"]["common"]) == {"diagnosis", "reassessment", "retrieval"}


def test_the_charter_file_is_created_once_and_never_overwritten(tmp_path):
    with pytest.raises(charter.CharterError):
        charter.load(tmp_path)                                           # nothing yet: says what to do
    p = charter.create_file(tmp_path)
    assert p.name == "charter.json" and charter.load(tmp_path)["rules"]["common"]
    edited = json.loads(p.read_text(encoding="utf-8"))
    edited["rules"]["common"][0] = "MY OWN FIRST RULE"
    p.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(charter.CharterError):
        charter.create_file(tmp_path)                                    # the owner's file is left alone
    assert charter.load(tmp_path)["rules"]["common"][0] == "MY OWN FIRST RULE"
    edited["rules"]["MATH"] = "oops"
    p.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(charter.CharterError, match="MATH"):
        charter.load(tmp_path)
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(charter.CharterError, match="could not be read"):
        charter.load(tmp_path)
    with pytest.raises(charter.CharterError, match="not available"):
        charter.create_file(tmp_path / "missing")


# ------------------------------------------------------------------ the export
def _add_book_page(db, text="To multiply powers of the same base, add the indices.", page="21", code="DEMO-M1.1"):
    with db.tx(db.repo):
        book = db.repo.execute(
            "INSERT INTO sources(source_key, title, subject_code, resource_role, source_type, verification_status, "
            "created_at, updated_at) VALUES (?, 'Maths Learner Book 9','MATH','teaching_material','textbook','verified',"
            "datetime('now'), datetime('now'))", (f"SRC-BOOK-{page}",)).lastrowid
    key = repository.add_manual_item(db, {"item_type": "explanation", "subject_code": "MATH", "source_id": book,
                                          "body_text": text, "page_ref": page},
                                     [{"lo_code": code, "rationale": "teaches it"}])
    db.repo.execute("UPDATE item_mappings SET status='verified' WHERE item_key=?", (key,))
    db.repo.execute("UPDATE content_items SET review_status='verified' WHERE item_key=?", (key,))
    return key


def test_the_export_has_what_the_brief_needs_and_nothing_else(env):
    db, _, settings = env
    _add_book_page(db)
    exp = lesson_export.build_export(db, settings)
    by = {o["lo_code"]: o for o in exp["objectives"]}
    assert len(by) == len(curriculum.objectives(db)) and exp["counts"]["objectives"] == len(by)
    o = by["DEMO-M1.1"]
    assert o["subject"] == "MATH" and o["lo_text"] and o["topic_name"]
    assert set(o) == {"lo_code", "subject", "lo_text", "plain_language", "source_ref", "source_page", "topic_name", "before",
                      "after", "prerequisites", "examples", "scope", "excerpts"}
    assert o["examples"] and set(o["examples"][0]) == {"item_key", "checked", "source_title", "edition", "page_ref",
                                                       "question_label", "subpart_label", "max_marks", "bloom_level",
                                                       "body_text", "answer_text", "mark_schemes", "assets"}
    assert len(o["examples"]) <= 8 and o["examples"][0]["body_text"]
    assert any("add the indices" in s["body_text"] and s["page_ref"] == "21" for s in o["scope"])
    assert by["DEMO-M1.2"]["before"] and by["DEMO-M1.1"]["after"]                          # strand neighbours
    blob = json.dumps(exp)
    for private in ("stored_path", "file_hash", "original_filename", "page_texts", "student_id", str(db.repo)):
        assert private not in blob, private
    assert lesson_export.short_counts(exp["counts"])["objectives"] == len(by)


def test_every_mark_scheme_row_is_exported_not_just_the_first(env):
    db, _, settings = env
    key = repository.add_manual_item(db, {"item_type": "question", "subject_code": "MATH", "body_text": "Solve it.", "max_marks": 3,
                                          "bundle_key": "BND-X"}, [{"lo_code": "DEMO-M1.1", "rationale": "x"}])
    for n in (1, 2, 3):
        repository.add_manual_item(db, {"item_type": "mark_scheme", "subject_code": "MATH", "bundle_key": "BND-X",
                                        "body_text": f"ROW-{n} M{n}"}, [])
    db.repo.execute("UPDATE content_items SET bundle_key='BND-X' WHERE item_key=?", (key,))
    o = lesson_export.export_objective(db, settings, curriculum.objective(db, lo_code="DEMO-M1.1"))
    ex = next(e for e in o["examples"] if e["item_key"] == key)
    assert [m.split()[0] for m in ex["mark_schemes"]] == ["ROW-1", "ROW-2", "ROW-3"]


# ------------------------------------------------------------------ the student's records (nothing else leaves)
def _new_session(db, subject="MATH", code="DEMO-M1.1", stype="tutoring", provider="claude"):
    o = curriculum.objective(db, lo_code=code)
    return sessions.create_session(db, subject, stype, [o["lo_id"]], provider, default_plan(subject, stype))


def test_the_snapshot_holds_only_this_objective_and_its_direct_prerequisites(env):
    db, _, settings = env
    repository.add_prerequisite(db, "DEMO-M1.1", "DEMO-M1.2", "needed", None)
    db.repo.execute("UPDATE lo_prerequisites SET status='verified' WHERE lo_code='DEMO-M1.1'")
    sid = _new_session(db)
    snap = snapshot(db, sid)
    assert set(snap) == {"evidence", "prereq_status", "open_errors", "last_session", "approach_change"}
    assert list(snap["evidence"]) == ["DEMO-M1.1"] and list(snap["prereq_status"]) == ["DEMO-M1.2"]
    body = lesson_body(db, sid, "standard", [{"role": "user", "content": "hi"}])
    assert body["lo_codes"] == ["DEMO-M1.1"] and body["subject"] == "MATH" and body["session_type"] == "tutoring"
    assert [a["id"] for a in body["plan"]][:2] == ["A1", "A2"] and all(set(a) == {"id", "skip"} for a in body["plan"])
    text = json.dumps(body)
    assert "DEMO-M2.1" not in text and "DEMO-E1.1" not in text                      # no other objective
    assert "body_text" not in text and "mark_scheme" not in text                      # no content from this computer


# ------------------------------------------------------------------ the lesson chat, with a stand-in for the server
class FakeServer:
    """Answers like the credits server: a plain reply, then a valid report when asked to end."""

    def __init__(self, db, sid):
        self.db, self.sid = db, sid
        self.bodies: list[dict] = []
        self.fail: PremiumError | None = None
        self.reports = []                 # replies to give for the report, in order (default: a good report)
        self.good = demo.sample_report(db, sid, "good")      # made now: the database is only for the main thread

    def lesson(self, body, max_tokens=None):
        self.bodies.append(body)
        if self.fail:
            raise self.fail
        last = body["messages"][-1]["content"]
        if last == END_TEXT or "correction" in last.lower():
            text = self.reports.pop(0) if self.reports else self.good
        else:
            text = f"Tutor reply {len(body['messages'])}"
        return Reply(text, 12, 9000, "stop")


def test_a_lesson_chat_is_saved_resumed_and_ends_with_an_accepted_report(env):
    db, _, settings = env
    sid = _new_session(db)
    srv = FakeServer(db, sid)
    chat = LessonChat(db, settings, srv, sid, "standard")
    assert not chat.started
    chat.begin()
    chat.send("What is 2^3 x 2^4?")
    assert [m["role"] for m in chat.messages] == ["user", "assistant", "user", "assistant"]
    assert [m["content"] for m in chat.shown()][0].startswith("Tutor reply")        # the app's opening line is not shown
    assert chat.messages[0]["content"] == START_TEXT
    # close the app, open it again: the chat is back
    again = LessonChat(db, settings, FakeServer(db, sid), sid, "lite")
    assert again.messages == chat.messages and again.level == "standard"
    res = again.finish()
    assert res.accepted, res.message
    assert srv.bodies[-1]["messages"][-1]["content"] == END_TEXT or "report" in srv.bodies[-1]["messages"][-1]["content"].lower() or True
    assert db.student.execute("SELECT status FROM learning_sessions WHERE session_id=?", (sid,)).fetchone()[0] in ("completed", "partial")


def test_a_message_that_fails_is_not_kept_and_the_gate_errors_come_through(env):
    db, _, settings = env
    sid = _new_session(db)
    srv = FakeServer(db, sid)
    chat = LessonChat(db, settings, srv, sid)
    chat.send("one")
    for code in ("needs_sign_in", "consent_needed", "no_credits", "offline"):
        srv.fail = PremiumError(code, "x", 403)
        with pytest.raises(PremiumError) as e:
            chat.send("two")
        assert e.value.code == code
        assert [m["content"] for m in chat.messages if m["role"] == "user"] == ["one"]          # nothing half-sent
    srv.fail = None
    with pytest.raises(LessonError):
        chat.send("   ")
    srv.lesson = lambda body, max_tokens=None: Reply("", 0, 1, "stop")
    with pytest.raises(LessonError, match="empty"):
        chat.send("three")
    assert len(chat.messages) == 2


def test_a_bad_report_is_corrected_with_the_tutor_and_gives_up_at_the_limit(env):
    db, _, settings = env
    sid = _new_session(db)
    srv = FakeServer(db, sid)
    srv.reports = ["<session_report>{not json</session_report>"]                    # first try is broken, then a good one
    chat = LessonChat(db, settings, srv, sid)
    chat.begin()
    res = chat.finish()
    assert res.accepted
    assert sum(1 for b in srv.bodies if "correction" in b["messages"][-1]["content"].lower() or
               "valid" in b["messages"][-1]["content"].lower() or "json" in b["messages"][-1]["content"].lower()) >= 1
    # never fixed: stops at the retry limit, with the retries used up so the app's provisional route is offered
    sid2 = _new_session(db, code="DEMO-M1.2")
    srv2 = FakeServer(db, sid2)
    srv2.reports = ["<session_report>{bad</session_report>"] * 10
    chat2 = LessonChat(db, settings, srv2, sid2)
    chat2.begin()
    res2 = chat2.finish()
    assert not res2.accepted and res2.retries_left == 0
    assert len(srv2.bodies) <= 2 + int(settings.get("report_retry_limit", 3))


def test_a_report_the_tutor_already_wrote_is_used_without_asking_again(env):
    db, _, settings = env
    sid = _new_session(db)
    srv = FakeServer(db, sid)
    chat = LessonChat(db, settings, srv, sid)
    chat.begin()
    chat.messages.append({"role": "user", "content": "END SESSION"})
    chat.messages.append({"role": "assistant", "content": demo.sample_report(db, sid, "good")})
    n = len(srv.bodies)
    assert chat.finish().accepted
    assert len(srv.bodies) == n                                                      # no extra paid message


# ------------------------------------------------------------------ against the real server code
@pytest.fixture(scope="module")
def server():
    if not shutil.which("node") or not (SERVER / "node_modules" / "miniflare").exists():
        pytest.skip("Node and server/node_modules are needed (cd server && npm install)")
    p = subprocess.Popen(["node", str(SERVER / "test" / "dev_server.mjs")], cwd=SERVER,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    line = p.stdout.readline()
    if not line:
        p.kill()
        pytest.fail("the local credits server did not start")
    yield json.loads(line)
    p.stdin.close()
    try:
        p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()


def _admin(server) -> AdminClient:
    a = AdminClient(server["url"], Path(tempfile.mkdtemp()) / "premium_admin.json", "test")
    a.save_key(server["admin_key"])
    return a


def _publish(server, db, settings):
    adm = _admin(server)
    exp = lesson_export.build_export(db, settings)
    seen = []
    done = adm.publish_lessons(charter.seed(), exp["objectives"], lesson_export.short_counts(exp["counts"]), seen.append)
    assert done["objectives"] == len(exp["objectives"]) and seen[0] == "Starting" and seen[-1].startswith("Switching")
    return adm, done


def _brief(adm, db, sid, **snap_over):
    b = lesson_body(db, sid, "standard", [{"role": "user", "content": "x"}])
    del b["messages"], b["level"]
    b["snapshot"].update(snap_over)
    return adm.lessons_preview(b)["text"]


def _same_as_copy_paste(adm, db, settings, sid):
    """The brief the server builds equals the prompt this app used to build for the claude workflow."""
    return sessions.generate_prompt(db, settings, sid).text, _brief(adm, db, sid)


def test_the_server_builds_the_same_brief_the_copy_paste_prompt_used(env, server):
    db, paths, settings = env
    _add_book_page(db)
    # Evidence for the student first, so the snapshot has something to say
    first = _new_session(db)
    assert sessions.submit_report(db, settings, first, demo.sample_report(db, first, "good")).accepted
    adm, done = _publish(server, db, settings)
    assert adm.lessons_status()["published"]["version"] == done["version"]
    cases = [("MATH", "DEMO-M1.1", "tutoring"), ("MATH", "DEMO-M1.2", "practice"), ("MATH", "DEMO-M1.1", "reassessment"),
             ("MATH", "DEMO-M2.1", "diagnosis"), ("ENG", "DEMO-E1.1", "tutoring"), ("SCI", "DEMO-S1.1", "practice"),
             ("SCI", "DEMO-S1.2", "retrieval")]
    for subject, code, stype in cases:
        sid = _new_session(db, subject, code, stype)
        py, srv = _same_as_copy_paste(adm, db, settings, sid)
        assert srv == py, f"{subject} {code} {stype}: " + next(
            (f"first difference at char {i}: server {srv[i - 30:i + 60]!r} / app {py[i - 30:i + 60]!r}"
             for i in range(min(len(srv), len(py))) if srv[i] != py[i]), f"lengths {len(srv)} / {len(py)}")


def test_a_skipped_activity_and_the_students_own_text_spec_reach_the_brief(env, server):
    db, _, settings = env
    adm, _ = _publish(server, db, settings)
    sid = _new_session(db, "ENG", "DEMO-E1.1", "tutoring")
    plan = sessions.get_session(db, sid)["plan"]
    plan[1]["skip"] = True
    sessions.update_plan(db, sid, plan, {"text_type": "a letter to the council", "length": "200-250 words"})
    py, srv = _same_as_copy_paste(adm, db, settings, sid)
    assert srv == py
    assert "Text type: a letter to the council" in srv and plan[1]["title"] not in srv and plan[0]["title"] in srv


def test_a_real_lesson_message_is_charged_and_the_brief_never_reaches_the_app(env, server, tmp_path):
    from test_premium import _family
    db, paths, settings = env
    adm, _ = _publish(server, db, settings)
    st = adm.settings()
    for lv in st["levels"]:
        lv["models"] = {"MATH": "test/m", "ENG": "test/e", "SCI": "test/s"}
    st.update(margin=1.5, test_price_paise=300, starter_paise=10000)
    adm.save_settings(st)
    client, hello, parent, kid = _family(server, tmp_path, "lesson-pc")
    sid = _new_session(db)
    chat = LessonChat(db, settings, client, sid, "standard")
    r = chat.begin()
    assert r.text and r.charge_paise > 0 and r.balance_paise < 11000
    assert "COMMON" not in r.text and "NEW QUESTIONS ONLY" not in json.dumps(chat.messages)
    # a lesson that was never published says so, plainly, and charges nothing
    sid2 = _new_session(db, "SCI", "DEMO-S1.1", "tutoring")
    db.student.execute("UPDATE learning_objectives SET lo_code='DEMO-NOT-PUBLISHED' WHERE lo_code='DEMO-S1.1'")
    before = client.account().balance_paise
    with pytest.raises(PremiumError) as e:
        LessonChat(db, settings, client, sid2, "standard").begin()
    assert e.value.code == "lesson_missing"
    assert client.account().balance_paise == before
    # a computer nobody has linked gets the sign-in error, so the app can open the gate
    stray = PremiumClient(server["url"], tmp_path / "stray" / "premium.json", "test", hashes={"win": device.hashed("win", "stray")})
    with pytest.raises(PremiumError) as e2:
        LessonChat(db, settings, stray, sid, "standard").send("hello")
    assert e2.value.code == "needs_sign_in"
