"""0.6.2: objectives grouped into strands and chapters with coverage and level."""
from app.core import chapters, curriculum


def test_strands_from_official_codes():
    s = chapters.strand_of
    assert s("SCI", "9Bs.01") == "Biology" and s("SCI", "9Cm.02") == "Chemistry" and s("SCI", "9Pf.03") == "Physics"
    assert s("SCI", "9ESp.02") == "Earth and space" and s("SCI", "9TWSm.01").startswith("Thinking")
    assert s("SCI", "9SIC.01") == "Science in context"
    assert s("ENG", "*9Rv.01") == "Reading" and s("ENG", "9Ww.01") == "Writing" and s("ENG", "9SLm.01").startswith("Speaking")
    assert s("MATH", "9Ni.02") == "Number" and s("MATH", "9As.01") == "Algebra" and s("MATH", "9Gg.04").startswith("Geometry")
    assert s("MATH", "9Sp.01").startswith("Statistics") and s("MATH", "TWM.03").startswith("Thinking")
    # codes that don't follow the pattern fall back to the topic name, then "Other"
    assert s("SCI", "DEMO-S1.1", "Physics - Forces") == "Physics"
    assert s("ENG", "X1", "Reading - Inference") == "Reading"
    assert s("MATH", "X1", "Mystery topic") == "Other"
    assert chapters.chapter_name("Biology", "Biology: Structure and function") == "Structure and function"
    assert chapters.chapter_name("Number", "Integers, powers and roots") == "Integers, powers and roots"


def test_level_words():
    assert chapters.level({"not_started": 5}) == (0, "Not started")
    assert chapters.level({"mastered": 5})[1] == "Mastered"
    assert chapters.level({"learning": 2, "not_started": 3})[1] == "Getting started"
    assert chapters.level({"mastered": 1, "provisional": 1, "learning": 1, "not_started": 1})[1] == "Secure"


def test_overview_groups_demo_curriculum(env):
    db, _, _ = env
    st = chapters.overview(db, "SCI")
    names = [s.name for s in st]
    assert names[:1] == ["Physics"] and "Thinking and working scientifically" in names
    phys = st[0]
    assert phys.total == 2 and phys.chapters[0].name == "Forces" and phys.coverage == 0
    o = phys.objectives[0]
    assert o["session_type"] in ("tutoring", "practice", "diagnosis", "reassessment", "retrieval")
    assert sum(s.total for s in st) == len(curriculum.objectives(db, "SCI"))
    assert any(o["suggested"] for s in st for o in s.objectives)


def test_ai_short_names(env):
    """0.8.0: objectives get 2-5 word names from the AI (plain_language); the screens use them."""
    from app.ui.web_api import short_title
    db, _, _ = env
    p = curriculum.short_names_prompt(db)
    assert "DEMO-M1.1" in p and "JSON" in p
    res = curriculum.apply_short_names(db, 'Here you go: {"DEMO-M1.1": "Index laws", "NOPE": "x", '
                                           '"DEMO-M1.2": "A name that is far far far far far too long to use"}')
    assert res["saved"] == 1 and set(res["skipped"]) == {"NOPE", "DEMO-M1.2"}
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    assert short_title(o) == "Index laws"
    assert "DEMO-M1.1" not in curriculum.short_names_prompt(db)      # only the ones still missing
    assert short_title({"lo_text": "Describe the scientific theory of natural selection and how it relates to "
                                   "genetic changes over time."}) == "Scientific theory of natural selection"
