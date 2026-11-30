import json
from datetime import datetime, timedelta

import pytest

from app.core import curriculum, demo, pathway, repository, scoring, sessions
from app.core.prompts import default_plan
from app.core.reports import WORKFLOWS


def lo(db, code):
    return curriculum.objective(db, lo_code=code)


def make_session(db, settings, subject="MATH", code="DEMO-M1.1", stype="tutoring", provider="chatgpt"):
    o = lo(db, code)
    sid = sessions.create_session(db, subject, stype, [o["lo_id"]], provider, default_plan(subject, stype))
    build = sessions.generate_prompt(db, settings, sid)
    sessions.save_prompt(db, sid, build)
    sessions.mark_started(db, sid)
    return sid, build


def shift_session_days(db, sid, days):
    t = (datetime.now() - timedelta(days=days)).replace(microsecond=0).isoformat(sep=" ")
    db.student.execute("UPDATE learning_sessions SET started_at=?, created_at=? WHERE session_id=?", (t, t, sid))


# ------------------------------------------------------------------ curriculum
def test_enrolment_creates_progress_rows(env):
    db, _, _ = env
    n_lo = db.student.execute("SELECT COUNT(*) FROM learning_objectives").fetchone()[0]
    n_prog = db.student.execute("SELECT COUNT(*) FROM student_lo_progress").fetchone()[0]
    assert n_lo == n_prog == 11
    assert all(r[0] == "not_started" for r in db.student.execute("SELECT status FROM student_lo_progress"))


def test_curriculum_rejects_missing_codes(empty_env):
    db, _, _ = empty_env
    bad = {"subjects": [{"subject_code": "MATH", "topics": [{"topic_name": "T", "objectives": [{"lo_code": None, "lo_text": "x"}]}]}]}
    with pytest.raises(curriculum.CurriculumError):
        curriculum.load_curriculum(db, bad)
    assert not curriculum.curriculum_loaded(db)


def test_curriculum_csv(empty_env):
    db, _, _ = empty_env
    text = "subject_code,topic_name,lo_code,lo_text,page\nMATH,Number,9Xx.01,Some wording,3\nSCI,Biology,9Yy.01,Other,4\n"
    data = curriculum.parse_curriculum_text(text)
    stats = curriculum.load_curriculum(db, data)
    assert stats["objectives_added"] == 2
    # reloading keeps ids and reports changed wording
    data["subjects"][0]["topics"][0]["objectives"][0]["lo_text"] = "Changed"
    stats = curriculum.load_curriculum(db, data)
    assert stats["wording_changed"] == ["9Xx.01"]


# ------------------------------------------------------------------- prompts
def test_provider_prompts_are_distinct(env):
    db, _, settings = env
    texts = {}
    for p in WORKFLOWS:
        sid, build = make_session(db, settings, provider=p)
        s = sessions.get_session(db, sid)
        assert s["session_ref"] in build.text
        assert WORKFLOWS[p]["id"] in build.text
        assert "DEMO-M1.1" in build.text
        assert any(i["kind"] == "repository question" for i in build.included)
        texts[p] = build.text
    assert "<session_report>" in texts["claude"]
    assert "S9_REPORT_JSON" in texts["chatgpt"]
    assert "=== S9 REPORT START ===" in texts["gemini"]


def test_prompt_length_limit_lists_omissions(env):
    db, _, settings = env
    o = lo(db, "DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    build = sessions.generate_prompt(db, settings, sid, char_limit=2000)
    assert build.omitted
    assert all("reason" in x for x in build.omitted)


# ---------------------------------------------------------- report workflow
def test_good_report_accepted_and_provisional(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    res = sessions.submit_report(db, settings, sid, demo.sample_report(db, sid, "good"))
    assert res.accepted, [i.message for i in res.validation.issues]
    p = lo(db, "DEMO-M1.1")
    assert p["status"] == "demonstrated_understanding"
    assert p["mastery_stage"] == "provisional"
    assert p["latest_score_pct"] == pytest.approx(100.0)
    s = sessions.get_session(db, sid)
    assert s["status"] == "completed"
    # idempotent: the same report pasted again is not counted twice
    again = sessions.submit_report(db, settings, sid, demo.sample_report(db, sid, "good"))
    assert again.already and not again.accepted
    assert db.student.execute("SELECT COUNT(*) FROM math_evidence WHERE session_id=?", (sid,)).fetchone()[0] == 3


def test_weak_report_needs_review_and_error_logged(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    res = sessions.submit_report(db, settings, sid, demo.sample_report(db, sid, "weak"))
    assert res.accepted
    p = lo(db, "DEMO-M1.1")
    assert p["status"] == "needs_review"
    assert db.student.execute("SELECT COUNT(*) FROM student_error_log").fetchone()[0] == 1


def test_confirmation_needs_later_day_fresh_questions_and_unfamiliar(env):
    db, _, settings = env
    sid1, _ = make_session(db, settings)
    assert sessions.submit_report(db, settings, sid1, demo.sample_report(db, sid1)).accepted
    shift_session_days(db, sid1, 2)
    scoring.recompute_all(db, curriculum.get_student(db)["student_id"])
    # Reassessment: used repository questions are excluded, so the AI writes fresh ones.
    sid2, build = make_session(db, settings, stype="reassessment")
    assert not any(i["kind"] == "repository question" for i in build.included)
    res = sessions.submit_report(db, settings, sid2, demo.sample_report(db, sid2))
    assert res.accepted
    p = lo(db, "DEMO-M1.1")
    assert p["mastery_stage"] == "provisional"  # AI-generated items are not authoritative yet
    queue = [e for e in sessions.pending_evidence(db) if e["session_id"] == sid2]
    assert queue and all(e["queue"] == "authority" for e in queue)
    for e in queue:
        sessions.review_evidence(db, "MATH", e["evidence_id"], "accept", "parent", "checked", approve_item=True)
    p = lo(db, "DEMO-M1.1")
    assert p["mastery_stage"] == "confirmed"
    assert p["retention_status"] == "scheduled"
    # history kept: the superseded versions remain
    assert db.student.execute("SELECT COUNT(*) FROM math_evidence WHERE session_id=? AND is_current=0", (sid2,)).fetchone()[0] == len(queue)


def test_wrong_session_ref_then_provisional_after_retries(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    text = demo.sample_report(db, sid).replace(sessions.get_session(db, sid)["session_ref"], "S9-MATH-000000-XXXX")
    for _ in range(3):
        res = sessions.submit_report(db, settings, sid, text)
        assert not res.accepted
        assert "S9_REPORT_JSON" in res.correction_prompt
    assert res.retries_left == 0
    out = sessions.accept_provisional(db, sid)
    assert out["items"] == 3
    assert all(r[0] == "pending_review" for r in db.student.execute("SELECT review_status FROM math_evidence"))
    assert sessions.report_issues(db)
    assert lo(db, "DEMO-M1.1")["status"] == "introduced"  # pending evidence never changes mastery


def test_other_provider_workflow_rejected(env):
    db, _, settings = env
    sid_claude, _ = make_session(db, settings, provider="claude")
    sid_gpt, _ = make_session(db, settings, provider="chatgpt")
    text = demo.sample_report(db, sid_claude).replace(
        sessions.get_session(db, sid_claude)["session_ref"], sessions.get_session(db, sid_gpt)["session_ref"])
    res = sessions.submit_report(db, settings, sid_gpt, text)
    assert not res.accepted
    assert any(i.path == "workflow" for i in res.validation.errors)


def test_unknown_ids_and_impossible_marks(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    raw = demo.sample_report(db, sid)
    body = json.loads(raw.split("```json")[1].split("```")[0])
    body["items"][0]["lo_code"] = "NOPE-1"
    body["items"][1]["question_key"] = "QST-DOESNOTEXIST"
    body["items"][2]["answer_marks_awarded"] = 5
    res = sessions.submit_report(db, settings, sid, json.dumps(body))
    msgs = " ".join(i.message for i in res.validation.errors)
    assert "unknown objective code" in msgs and "does not exist" in msgs and "impossible marks" in msgs
    assert not res.accepted


def test_math_product_rules(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    raw = demo.sample_report(db, sid)
    body = json.loads(raw.split("```json")[1].split("```")[0])
    body["items"][0]["student_working"] = ""
    body["items"][1]["units_correct"] = False
    res = sessions.submit_report(db, settings, sid, json.dumps(body))
    assert res.accepted
    rows = {r["report_item_id"]: dict(r) for r in db.student.execute("SELECT * FROM math_evidence WHERE session_id=?", (sid,))}
    assert rows["Q1"]["accepted_marks_awarded"] == 0 and rows["Q1"]["ai_marks_awarded"] > 0
    assert rows["Q2"]["accepted_marks_awarded"] == 0
    assert rows["Q3"]["accepted_marks_awarded"] == rows["Q3"]["ai_marks_awarded"]
    # rule applied to authoritative question -> flagged for review
    assert rows["Q1"]["review_status"] == "pending_review"


def test_english_interpretive_goes_to_review(env):
    db, _, settings = env
    sid, _ = make_session(db, settings, "ENG", "DEMO-E1.1", provider="claude")
    raw = demo.sample_report(db, sid)
    raw = raw.replace('"interpretive": false', '"interpretive": true', 1)
    res = sessions.submit_report(db, settings, sid, raw)
    assert res.accepted
    r = db.student.execute("SELECT review_status FROM english_evidence WHERE session_id=?", (sid,)).fetchone()
    assert r[0] == "pending_review"
    assert db.student.execute("SELECT COUNT(*) FROM english_vocabulary").fetchone()[0] == 1


def test_unsupported_fields_are_flagged_not_lost(env):
    db, _, settings = env
    sid, _ = make_session(db, settings, "SCI", "DEMO-S1.1", provider="gemini")
    raw = demo.sample_report(db, sid).replace('"model": "demo"', '"model": "demo", "mood": "great"')
    res = sessions.submit_report(db, settings, sid, raw)
    assert res.accepted
    assert any("unsupported field" in i.message for i in res.validation.flags)
    sub = db.student.execute("SELECT raw_text FROM report_submissions WHERE session_id=?", (sid,)).fetchone()[0]
    assert '"mood"' in sub


def test_delete_session_recalculates(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    sessions.submit_report(db, settings, sid, demo.sample_report(db, sid))
    assert lo(db, "DEMO-M1.1")["status"] == "demonstrated_understanding"
    sessions.delete_session(db, sid)
    p = lo(db, "DEMO-M1.1")
    assert p["status"] == "not_started" and p["latest_score_pct"] is None
    assert db.student.execute("SELECT COUNT(*) FROM math_evidence").fetchone()[0] == 0


def test_correction_creates_new_version(env):
    db, _, settings = env
    sid, _ = make_session(db, settings)
    sessions.submit_report(db, settings, sid, demo.sample_report(db, sid))
    ev = db.student.execute("SELECT evidence_id, accepted_marks_available FROM math_evidence LIMIT 1").fetchone()
    with pytest.raises(sessions.SessionError):
        sessions.review_evidence(db, "MATH", ev[0], "correct", "parent", "", corrected_awarded=0)
    new_id = sessions.review_evidence(db, "MATH", ev[0], "correct", "parent", "Wrong sign in line 2", corrected_awarded=0)
    assert new_id != ev[0]
    assert db.student.execute("SELECT is_current FROM math_evidence WHERE evidence_id=?", (ev[0],)).fetchone()[0] == 0
    assert lo(db, "DEMO-M1.1")["latest_score_pct"] < 100


# ----------------------------------------------------------------- scoring
def _row(sid, day, pct, qid, unfamiliar=False, purpose="assessment"):
    return {"session_id": sid, "session_ref": f"S{sid}", "session_date": (datetime(2026, 1, 1) + timedelta(days=day)).isoformat(sep=" "),
            "review_status": "accepted", "support_level": "independent", "eligible": True, "purpose": purpose,
            "awarded": pct, "available": 100, "qid": qid, "unfamiliar_context": int(unfamiliar), "bloom_level": None}


@pytest.mark.parametrize("pct,status", [(59, "needs_review"), (60, "practising"), (79.9, "practising"),
                                        (80, "demonstrated_understanding")])
def test_thresholds(pct, status):
    r = scoring.evaluate([_row(1, 0, pct, "a")], 1, now=datetime(2026, 1, 2))
    assert r["status"] == status


def test_confirmation_rules():
    now = datetime(2026, 2, 1)
    same_day = scoring.evaluate([_row(1, 0, 90, "a"), _row(2, 0, 90, "b", True)], 2, now)
    assert same_day["mastery_stage"] == "provisional"
    shared_q = scoring.evaluate([_row(1, 0, 90, "a"), _row(2, 1, 90, "a", True)], 2, now)
    assert shared_q["mastery_stage"] == "provisional"
    no_unfamiliar = scoring.evaluate([_row(1, 0, 90, "a"), _row(2, 1, 90, "b")], 2, now)
    assert no_unfamiliar["mastery_stage"] == "provisional"
    ok = scoring.evaluate([_row(1, 0, 90, "a"), _row(2, 1, 85, "b", True)], 2, now)
    assert ok["mastery_stage"] == "confirmed" and ok["retention_status"] == "due"
    declined = scoring.evaluate([_row(1, 0, 90, "a"), _row(2, 1, 85, "b", True), _row(3, 20, 40, "c", purpose="retrieval")], 3, now)
    assert declined["ever_confirmed"] == 1 and declined["retention_status"] == "declined"
    assert declined["status"] == "needs_review"


def test_not_assessed_is_none_not_zero(env):
    db, _, _ = env
    rows = scoring.evidence_rows(db, "MATH", lo_id=lo(db, "DEMO-M1.1")["lo_id"])
    assert all(v is None for v in scoring.bloom_breakdown(rows).values())


def test_conflict_flag():
    r = scoring.evaluate([_row(1, 0, 95, "a"), _row(2, 3, 30, "b")], 2, datetime(2026, 1, 10))
    assert r["conflict_flag"] == 1 and r["status"] == "needs_review"


# ----------------------------------------------------------------- pathway
def test_pathway_recommends_prerequisite_after_repeated_failure(env):
    db, _, settings = env
    for d in (3, 1):
        sid, _ = make_session(db, settings, code="DEMO-M1.2")
        raw = demo.sample_report(db, sid, "weak")
        sessions.submit_report(db, settings, sid, raw)
        shift_session_days(db, sid, d)
    # make the evidence authoritative so it qualifies as assessment
    for t in ("math_evidence",):
        db.student.execute(f"UPDATE {t} SET item_authoritative=1")
    sid1, _ = make_session(db, settings, code="DEMO-M1.1")
    sessions.submit_report(db, settings, sid1, demo.sample_report(db, sid1, "weak"))
    scoring.recompute_all(db, curriculum.get_student(db)["student_id"])
    recs = pathway.recommend(db, "MATH")
    assert recs[0]["action"] == "Diagnose prerequisite"
    assert recs[0]["lo_code"] == "DEMO-M1.1"
    assert recs[0]["for_lo_code"] == "DEMO-M1.2"
    assert any(r["action"] == "Start new objective" for r in recs)


# -------------------------------------------------------------- repository
def test_import_duplicate_and_proposals(env, tmp_path):
    db, paths, settings = env
    f = tmp_path / "paper.txt"
    f.write_text("Question 1 (a) Simplify 3^2 x 3^4. [2 marks]\nQuestion 1 (b) Solve 2x = 10. [1 mark]\n" * 3)
    out = repository.import_file(db, paths, settings, f, {"title": "Demo paper", "subject_code": "MATH",
                                                           "resource_role": "question", "source_type": "past_paper"})
    assert out["outcome"] == "new"
    dup = repository.import_file(db, paths, settings, f, {"title": "Again"}, allow_duplicate=False)
    assert dup["outcome"] == "duplicate"
    prop = {"items": [
        {"ref": "1a", "item_type": "question", "question_label": "1", "subpart_label": "a",
         "body_text": "Simplify 3^2 x 3^4.", "max_marks": 2, "bundle_ref": "1a", "confidence": "high",
         "mappings": [{"lo_code": "DEMO-M1.1", "bloom_level": "apply", "confidence": "high", "source_evidence": "p1"},
                      {"lo_code": "9INVENTED", "bloom_level": "apply"}]},
        {"ref": "x", "item_type": "nonsense", "body_text": "?"}],
        "prerequisites": [{"lo_code": "DEMO-M1.1", "prerequisite_lo_code": "DEMO-M1.2"}]}
    codes = {r[0] for r in db.student.execute("SELECT lo_code FROM learning_objectives")}
    stats = repository.apply_proposals(db, settings, out["source_id"], json.dumps(prop), codes)
    assert stats["items"] == 1 and stats["mappings"] == 1 and stats["auto_approved"] == 0
    assert "9INVENTED" in stats["rejected_codes"] and stats["skipped"]
    q = repository.verification_queue(db)
    kinds = {x["kind"] for x in q}
    assert {"item", "mapping", "prerequisite"} <= kinds
    # approving DEMO-M1.2 -> DEMO-M1.1 would create a cycle with the verified demo edge
    pr = next(x for x in q if x["kind"] == "prerequisite" and x["key"] == "DEMO-M1.2->DEMO-M1.1")
    with pytest.raises(repository.RepositoryError):
        repository.review_prerequisite(db, pr["id"], "approve", "parent")
    item = next(x for x in q if x["kind"] == "item")
    new_id = repository.review_item(db, item["id"], "correct", "parent", "typo", {"body_text": "Simplify 3^2 x 3^4 fully."})
    assert repository.get_item(db, item_id=new_id)["revision_no"] == 2
    assert repository.get_item(db, item_id=item["id"])["is_current"] == 0
    assert repository.search(db, "fully")


def test_docx_and_pptx_extraction(tmp_path):
    import docx
    from pptx import Presentation
    d = docx.Document()
    d.add_paragraph("Photosynthesis converts light energy into chemical energy in plants.")
    d.save(tmp_path / "a.docx")
    ex = repository.extract_text(tmp_path / "a.docx")
    assert ex.status == "complete" and "Photosynthesis" in ex.pages[0]
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Forces"
    s.placeholders[1].text = "Balanced forces do not change the motion of an object at all."
    prs.save(tmp_path / "b.pptx")
    ex = repository.extract_text(tmp_path / "b.pptx")
    assert "Balanced" in ex.pages[0]


def test_unsupported_file_type(env, tmp_path):
    db, paths, settings = env
    f = tmp_path / "x.exe"
    f.write_bytes(b"MZ")
    with pytest.raises(repository.RepositoryError):
        repository.import_file(db, paths, settings, f, {})


def test_wellbeing_warnings(env):
    db, _, settings = env
    sunday_late = datetime(2026, 11, 8, 21, 30)
    w = sessions.wellbeing_warnings(db, settings, sunday_late)
    assert len(w) == 2
