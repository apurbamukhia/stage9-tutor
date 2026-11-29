"""v0.12.0: the permanent question bank - schema v3, nothing removed without a reason, read-only Drive check."""
import csv
import json
import shutil
import sqlite3

import pytest

from app.config import Paths
from app.core import batch, content, curriculum, reconcile, repository
from app.db.connection import Database
from app.db.schema import REPO_MIGRATIONS


def _import(db, paths, settings, tmp_path, name, text, **meta):
    f = tmp_path / name
    f.write_text(text)
    return repository.import_file(db, paths, settings, f, {"title": name, "subject_code": "MATH",
                                                            "resource_role": "question", "source_type": "worksheet",
                                                            **meta})


def _questions(db, settings, source_id, with_scheme=True):
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    items = [{"item_type": "question", "body_text": "Simplify 3x + 2x.", "bundle_ref": "Q1", "confidence": "high",
              "mappings": [{"lo_code": sorted(codes)[0], "bloom_level": "apply"}]}]
    if with_scheme:
        items.append({"item_type": "mark_scheme", "body_text": "5x [1]", "bundle_ref": "Q1", "confidence": "high"})
    repository.apply_proposals(db, settings, source_id, json.dumps({"items": items}), codes)
    return {r["item_type"]: r["item_key"] for r in db.repo.execute(
        "SELECT item_type, item_key FROM content_items WHERE source_id=? AND item_type!='passage'", (source_id,))}


# ------------------------------------------------------------------ schema v3
def test_upgrade_v2_to_v3_keeps_every_item_and_links_bundles(tmp_path):
    """A v2 library (what Mary and Jane have) upgrades without losing or changing anything."""
    paths = Paths(tmp_path)
    paths.ensure()
    path = paths.db_file("repository", False)
    conn = sqlite3.connect(str(path))
    for v, sql in REPO_MIGRATIONS[:2]:
        conn.executescript(sql)
    conn.execute("PRAGMA user_version = 2")
    conn.execute("INSERT INTO sources(source_id, source_key, title, source_type, created_at, updated_at) "
                 "VALUES (1, 'SRC-1', 'Checkpoint 2023 Paper 1', 'past_paper', 'x', 'x')")
    conn.execute("INSERT INTO sources(source_id, source_key, title, source_type, created_at, updated_at) "
                 "VALUES (2, 'SRC-2', 'Cambridge mark scheme', 'official_mark_scheme', 'x', 'x')")
    for key, typ, bundle in (("QST-1", "question", "BND-1"), ("MSK-1", "mark_scheme", "BND-1"),
                             ("QST-2", "question", None)):
        conn.execute("INSERT INTO content_items(item_key, source_id, item_type, bundle_key, body_text, provenance, "
                     "created_at, updated_at) VALUES (?,1,?,?,'text','ai_proposed','x','x')", (key, typ, bundle))
    conn.commit()
    before = conn.execute("SELECT item_key, body_text, review_status FROM content_items ORDER BY item_key").fetchall()
    conn.close()
    backed = []
    db = Database(paths)
    db.open(pre_migration_backup=lambda: backed.append(True))
    try:
        assert backed, "a backup must be made before the upgrade"
        assert db.repo.execute("PRAGMA user_version").fetchone()[0] == 3
        after = [tuple(r) for r in db.repo.execute(
            "SELECT item_key, body_text, review_status FROM content_items ORDER BY item_key")]
        assert after == [tuple(r) for r in before]
        origins = dict(db.repo.execute("SELECT source_key, origin FROM sources").fetchall())
        assert origins == {"SRC-1": "unknown", "SRC-2": "official"}
        links = db.repo.execute("SELECT from_item_key, to_item_key, link_type, status, set_by FROM item_links").fetchall()
        assert [tuple(r) for r in links] == [("QST-1", "MSK-1", "mark_scheme", "proposed", "system")]
        assert repository.item_origin(db, "QST-1") == "unknown"
    finally:
        db.close()


def test_origin_links_and_assets(empty_env, tmp_path):
    db, paths, settings = empty_env
    curriculum.load_curriculum(db, _tiny_curriculum())
    src = _import(db, paths, settings, tmp_path, "school test.txt", "Question 1 simplify 3x + 2x [1]\n" * 3,
                  origin="school")
    keys = _questions(db, settings, src["source_id"])
    q, ms = keys["question"], keys["mark_scheme"]
    assert repository.item_origin(db, q) == "school"
    repository.set_item_origin(db, q, "official")
    assert repository.item_origin(db, q) == "official"
    repository.set_item_origin(db, q, None)
    assert repository.item_origin(db, q) == "school"
    with pytest.raises(repository.RepositoryError):
        repository.set_item_origin(db, q, "exam_board_x")
    # a human link verifies; linking again by the AI never downgrades it
    repository.link_items(db, q, ms, "mark_scheme", set_by="human")
    repository.link_items(db, q, ms, "mark_scheme", set_by="ai")
    links = repository.links_for(db, q)
    assert [(l["other_key"], l["link_type"], l["status"]) for l in links] == [(ms, "mark_scheme", "verified")]
    assert repository.links_for(db, ms)[0]["direction"] == "in"
    with pytest.raises(repository.RepositoryError):
        repository.link_items(db, q, q, "solution")
    with pytest.raises(repository.RepositoryError):
        repository.link_items(db, q, "QST-nope", "examiner_guidance")
    # links follow the key, so a correction (a new revision) keeps them
    item = repository.get_item(db, item_key=q)
    repository.review_item(db, item["item_id"], "correct", "me", "typo", {"body_text": "Simplify 3x + 2x fully."})
    assert repository.links_for(db, q)[0]["status"] == "verified"
    # an equation taken from the page
    db.repo.execute("INSERT INTO item_assets(asset_key, item_key, source_id, kind, content, content_format, created_at) "
                    "VALUES ('AST-1', ?, ?, 'equation', '3x + 2x = 5x', 'latex', 'now')", (q, src["source_id"]))
    assert db.repo.execute("SELECT kind FROM item_assets WHERE item_key=?", (q,)).fetchone()[0] == "equation"


def test_batch_guess_marks_cambridge_files_official():
    assert batch.guess_meta("Cambridge Checkpoint 0862 Paper 1 2023.pdf")["origin"] == "official"
    assert batch.guess_meta("Year 9 class test algebra.pdf")["origin"] == "unknown"


# ------------------------------------------------------------------ nothing removed without a reason
def test_delete_needs_a_reason_and_keeps_the_original(empty_env, tmp_path):
    db, paths, settings = empty_env
    curriculum.load_curriculum(db, _tiny_curriculum())
    src = _import(db, paths, settings, tmp_path, "dup.txt", "Question 1 simplify 3x + 2x [1]\n" * 3)
    keys = _questions(db, settings, src["source_id"])
    with pytest.raises(repository.RepositoryError):
        repository.delete_source(db, paths, src["source_id"])
    with pytest.raises(repository.RepositoryError):
        repository.delete_source(db, paths, src["source_id"], reason="   ")
    assert repository.get_item(db, item_key=keys["question"]), "nothing may be removed without a reason"
    repository.delete_source(db, paths, src["source_id"], reason="Same worksheet uploaded twice", confirmed_by="Apurba",
                             backup_file="stage9-backup-x.zip")
    hist = repository.change_history(db, src["source_key"])
    assert len(hist) == 1 and hist[0]["reason"] == "Same worksheet uploaded twice"
    assert hist[0]["backup_file"] == "stage9-backup-x.zip" and hist[0]["confirmed_by"] == "Apurba"
    details = json.loads(hist[0]["details_json"])
    assert set(keys.values()) <= set(details["item_keys"])   # passages are listed too
    kept = list((paths.preserved / "deleted-sources").glob(f"{src['source_key']}-*"))
    assert len(kept) == 1 and any(kept[0].iterdir()), "the original file is kept, not erased"
    assert not db.repo.execute("SELECT 1 FROM item_links").fetchone()


def test_studio_install_over_unpublished_work_needs_a_reason(empty_env, tmp_path):
    db, paths, settings = empty_env
    master = tmp_path / "master"
    master.mkdir()
    content.save(settings, role="studio", folder=str(master))
    curriculum.load_curriculum(db, _tiny_curriculum())
    _import(db, paths, settings, tmp_path, "a.txt", "Question 1 simplify 3x + 2x [1]\n" * 3)
    job = content.prepare_publish(db, paths, settings)
    content.run_publish(job)
    content.finish_publish(db, settings, job)
    _import(db, paths, settings, tmp_path, "b.txt", "Question 2 expand (x + 1)(x + 2) [2]\n" * 3)  # not published
    assert content.unpublished_changes(db, settings)
    pack = content.latest(master)

    def install(**kw):
        j = content.run_install_files(content.InstallJob(pack, master, paths.root))
        return content.apply_install(db, paths, settings, j, earlier=True, **kw)

    with pytest.raises(content.ContentError):
        install()
    assert len(repository.list_sources(db)) == 2, "nothing was replaced"
    install(reason="Started again from the published library", confirmed_by="Apurba")
    hist = repository.change_history(db, "v1")
    assert hist and hist[0]["action"] == "replace_library" and hist[0]["backup_file"]


# ------------------------------------------------------------------ the read-only Drive check
def test_drive_check_reports_every_case_and_changes_nothing(empty_env, tmp_path):
    db, paths, settings = empty_env
    master = tmp_path / "master"
    a = _import(db, paths, settings, tmp_path, "a.txt", "Alpha questions\n" * 5)
    b = _import(db, paths, settings, tmp_path, "b.txt", "Beta questions\n" * 5)
    c = _import(db, paths, settings, tmp_path, "c.txt", "Gamma questions\n" * 5)
    d = _import(db, paths, settings, tmp_path, "d.txt", "Delta questions\n" * 5)
    _import(db, paths, settings, tmp_path, "e.txt", "Epsilon questions\n" * 5, retain_original=False)
    rel = {k: db.repo.execute("SELECT stored_path FROM source_revisions WHERE source_id=?",
                              (s["source_id"],)).fetchone()[0] for k, s in (("a", a), ("b", b), ("c", c), ("d", d))}
    rel = {k: v.replace("\\", "/") for k, v in rel.items()}
    for k in ("a", "b", "c"):
        (master / rel[k]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(paths.root / rel[k], master / rel[k])
    (master / rel["b"]).write_text("Beta questions - a different file of another size\n")
    (paths.root / rel["c"]).unlink()                      # only in Drive now
    (paths.root / rel["d"]).unlink()                      # nowhere
    (master / "sources" / "SRC-ORPHAN").mkdir(parents=True)
    (master / "sources" / "SRC-ORPHAN" / "r1_found.pdf").write_bytes(b"%PDF-1.4 x")
    (master / "sources" / "SRC-ORPHAN" / "r1_found.pdf.partial").write_bytes(b"x")

    snapshot = lambda: (sorted(str(p) for p in tmp_path.rglob("*") if "exports" not in p.parts),   # noqa: E731
                        db.repo.execute("SELECT COUNT(*), MAX(updated_at) FROM content_items").fetchone()[:],
                        db.repo.execute("SELECT COUNT(*) FROM sources").fetchone()[0])
    before = snapshot()
    chk = reconcile.scan(reconcile.plan(db, paths.root, master))
    status = {r.title: r.status for r in chk.rows}
    assert status == {"a.txt": "matched", "b.txt": "differs", "c.txt": "only_drive", "d.txt": "missing",
                      "e.txt": "not_kept"}
    assert chk.extra == ["sources/SRC-ORPHAN/r1_found.pdf"]
    report = reconcile.write_report(chk, paths.exports)
    rows = list(csv.reader(open(report, encoding="utf-8-sig")))
    assert rows[0][0] == "Status" and len(rows) == 1 + 5 + 1
    assert rows[1][0] in ("Different in Drive", "Only in Drive", "Original missing"), "problems come first"
    assert "Nothing was changed" in reconcile.summary_text(chk)
    assert snapshot() == before, "the check must never change anything"
    # byte for byte: same size but different content is caught
    (master / rel["a"]).write_text((paths.root / rel["a"]).read_text().replace("Alpha", "Alphx"))
    deep = reconcile.scan(reconcile.plan(db, paths.root, master, deep=True))
    assert {r.title: r.status for r in deep.rows}["a.txt"] == "differs"
    with pytest.raises(ValueError):
        reconcile.plan(db, paths.root, "")


def _tiny_curriculum() -> dict:
    return {"subjects": [{"subject_code": "MATH", "topics": [{"strand": "Algebra", "topic_name": "Expressions",
            "objectives": [{"lo_code": "9Ae.01", "lo_text": "Understand that letters represent unknown numbers."}]}]}]}
