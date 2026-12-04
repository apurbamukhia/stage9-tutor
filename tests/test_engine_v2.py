"""v0.16.6 - Engine v2, the new lesson prompt (user's rules of 3 Dec 2026):
papers, worksheets and textbooks are context, never questions; the AI writes every question new; explicit teaching
methods and an adaptive Bloom ladder; textbook/workbook scope with stretch only at the end; only the student's data
for the objective and its direct prerequisites; complete mark schemes; English passages always new."""
import json

from app.core import curriculum, demo, repository, sessions
from app.core.prompts import default_plan
from app.core.reports import copied_from


def _session(db, settings, subject="MATH", code="DEMO-M1.1", stype="tutoring"):
    o = curriculum.objective(db, lo_code=code)
    sid = sessions.create_session(db, subject, stype, [o["lo_id"]], "chatgpt", default_plan(subject, stype))
    build = sessions.generate_prompt(db, settings, sid)
    sessions.save_prompt(db, sid, build)
    sessions.mark_started(db, sid)
    return sid, build


def _item(db, **fields):
    return repository.add_manual_item(db, dict(subject_code="MATH", **fields), [])


def test_examples_are_context_and_every_question_is_new(env):
    db, _, settings = env
    _, b = _session(db, settings)
    t = b.text
    assert "NEW QUESTIONS ONLY" in t and "never show, read out or copy" in t
    assert "Prefer the repository questions" not in t and "Use these repository questions first" not in t
    assert "solve it yourself" in t                       # the tutor solves before asking
    assert "[example QST-" in t and "[question_key" not in t
    assert t.index("## Tutoring rules") < t.index("## Session")       # key rules first ...
    assert "## Reminder of the key rules" in t                        # ... and repeated at the end
    assert '"origin": "ai_generated"' in t and "modelled_on" in t and "tutor_mark_scheme" in t


def test_teaching_methods_and_adaptive_bloom_ladder(env):
    db, _, settings = env
    t = _session(db, settings)[1].text
    for method in ("Socratic questioning", "Inquiry", "Worked example then fading", "Retrieval", "Error analysis",
                   "Self-explanation"):
        assert method in t, method
    assert "Adaptive Bloom ladder" in t and "Move UP one rung" in t and "Move DOWN one rung" in t
    assert "Starting rung for this student" in t


def test_scope_from_textbook_and_workbook_with_stretch_last(env):
    db, _, settings = env
    with db.tx(db.repo):
        book = db.repo.execute(
            "INSERT INTO sources(source_key, title, subject_code, resource_role, source_type, verification_status, "
            "created_at, updated_at) VALUES ('SRC-BOOK1','Maths Learner Book 9','MATH','teaching_material','textbook','verified',"
            "datetime('now'), datetime('now'))").lastrowid
    key = repository.add_manual_item(db, {"item_type": "explanation", "subject_code": "MATH", "source_id": book,
                                          "body_text": "To multiply powers of the same base, add the indices.",
                                          "page_ref": "21"}, [{"lo_code": "DEMO-M1.1", "rationale": "teaches it"}])
    db.repo.execute("UPDATE item_mappings SET status='verified' WHERE item_key=?", (key,))
    db.repo.execute("UPDATE content_items SET review_status='verified' WHERE item_key=?", (key,))
    _, b = _session(db, settings)
    scope = b.text.split("## Scope of teaching")[1].split("## ")[0]
    assert "add the indices" in scope and "Maths Learner Book 9, page 21" in scope
    assert "Stretch (last, optional, at most ~20% of the time)" in b.text
    assert "after the in-scope content is done" in b.text
    assert any(i["kind"] == "book page" for i in b.included)


def test_complete_mark_scheme_is_sent(env):
    db, _, settings = env
    q = repository.items_for_lo(db, settings, "DEMO-M1.1", ("question",))[0]
    _item(db, item_type="mark_scheme", body_text="(b) M1 for using the index law", bundle_key=q["bundle_key"])
    db.repo.execute("UPDATE content_items SET review_status='verified' WHERE bundle_key=?", (q["bundle_key"],))
    t = _session(db, settings)[1].text
    block = t.split(f"[example {q['item_key']}]")[1].split("[example ")[0]
    assert "3^9 [1 mark(s)]" in block and "(b) M1 for using the index law" in block
    assert "## Mark-scheme conventions" in t and "FT = follow through" in t


def test_only_this_objective_and_its_prerequisites(env):
    db, _, settings = env
    student = curriculum.get_student(db)
    other = curriculum.objective(db, lo_code="DEMO-S1.1")
    db.student.execute(
        "INSERT INTO student_error_log(student_id, lo_id, error_type, description, diagnosis_status, status, "
        "recurrence_count, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,datetime('now'),datetime('now'))",
        (student["student_id"], other["lo_id"], "units", "SECRET SCIENCE DIFFICULTY", "observed", "open", 3))
    _, b = _session(db, settings, code="DEMO-M1.2")             # its prerequisite is DEMO-M1.1
    assert "SECRET SCIENCE DIFFICULTY" not in b.text and "DEMO-S1.1" not in b.text
    prereq = b.text.split("## Verified prerequisites")[1].split("## ")[0]
    assert "DEMO-M1.1" in prereq


def test_english_passages_are_always_new_with_line_numbers(env):
    db, _, settings = env
    t = _session(db, settings, subject="ENG", code="DEMO-E1.1")[1].text
    assert "Every passage is NEW" in t and "never reuse or adapt them" in t
    assert "start every line of a passage with its line number" in t


def test_copied_question_detected():
    examples = {"QST-1": "Simplify 3^4 x 3^5, giving your answer as a power of 3 and show your working clearly."}
    assert copied_from("Simplify 3^4 x 3^5, giving your answer as a power of 3 and show your working clearly.",
                       examples)[0] == "QST-1"
    assert copied_from("A box holds 2^6 marbles. Another holds 2^3. How many times more marbles are in the "
                       "first box? Give your answer as a power of 2.", examples) is None


def _report(db, sid, change):
    raw = demo.sample_report(db, sid)
    body = json.loads(raw.split("```json")[1].split("```")[0])
    change(body["items"])
    return json.dumps(body)


def test_real_or_copied_question_goes_to_review_new_one_counts(env):
    db, _, settings = env
    sid, b = _session(db, settings)
    good = sessions.submit_report(db, settings, sid, demo.sample_report(db, sid))
    assert good.accepted
    rows = db.student.execute("SELECT item_authoritative, review_status FROM math_evidence WHERE session_id=?",
                              (sid,)).fetchall()
    assert rows and all(r[0] == 1 and r[1] == "accepted" for r in rows)     # new questions with a mark scheme count

    ex = next(i["ref"] for i in b.included if i["kind"] == "repository question")
    text = repository.get_item(db, item_key=ex)["body_text"]

    def copy(items):
        items[0]["question_text"] = text
        items[1]["origin"] = "repository"
        items[1]["question_key"] = ex
    sid2, _ = _session(db, settings)
    res = sessions.submit_report(db, settings, sid2, _report(db, sid2, copy))
    assert res.accepted
    flags = " ".join(i.message for i in res.validation.issues)
    assert "copies example" in flags and "real repository question was used" in flags
    st = dict(db.student.execute("SELECT report_item_id, review_status FROM math_evidence WHERE session_id=?",
                                 (sid2,)).fetchall())
    assert st["Q1"] == "pending_review" and st["Q2"] == "pending_review" and st["Q3"] == "accepted"


def test_generated_question_without_its_mark_scheme_does_not_count(env):
    db, _, settings = env
    sid, _ = _session(db, settings)

    def drop(items):
        for it in items:
            it["tutor_mark_scheme"] = None
    assert sessions.submit_report(db, settings, sid, _report(db, sid, drop)).accepted
    assert all(r[0] == 0 for r in db.student.execute(
        "SELECT item_authoritative FROM math_evidence WHERE session_id=?", (sid,)))
