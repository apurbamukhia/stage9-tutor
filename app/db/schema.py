"""Versioned SQLite schemas.

Two separate database files (Spec s2, s5):
  * repository.db - sources, file revisions, extracted content, mappings,
    prerequisites, verification events, notes, import runs, error log.
  * student.db    - curriculum register (prepopulated), the single student,
    LO progress matrix, sessions, prompts, submissions and the three
    fully independent subject evidence models (Decision 41).

Repository content is referenced from student.db by stable keys
(item_key, lo_code) because SQLite cannot enforce foreign keys across files.
Migrations are applied in order and tracked with PRAGMA user_version.
"""

REPO_MIGRATIONS: list[tuple[int, str]] = [
    (1, r"""
CREATE TABLE sources (
    source_id            INTEGER PRIMARY KEY,
    source_key           TEXT NOT NULL UNIQUE,
    title                TEXT NOT NULL,
    subject_code         TEXT,
    resource_role        TEXT NOT NULL DEFAULT 'teaching_material'
        CHECK (resource_role IN ('curriculum','teaching_material','question','mark_scheme','other')),
    source_type          TEXT NOT NULL DEFAULT 'other',
    edition              TEXT,
    publication_date     TEXT,               -- NULL means unknown (Decision 52)
    year                 INTEGER,
    paper                TEXT,
    verification_status  TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified','usable','verified','rejected')),
    lifecycle_status     TEXT NOT NULL DEFAULT 'active'
        CHECK (lifecycle_status IN ('active','retired','excluded')),
    superseded_by        INTEGER REFERENCES sources(source_id),
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

CREATE TABLE source_revisions (
    revision_id          INTEGER PRIMARY KEY,
    source_id            INTEGER NOT NULL REFERENCES sources(source_id),
    revision_no          INTEGER NOT NULL,
    original_filename    TEXT NOT NULL,
    stored_path          TEXT,               -- NULL when the original was not retained
    original_retained    INTEGER NOT NULL DEFAULT 1,
    file_hash            TEXT NOT NULL,
    file_size            INTEGER,
    file_ext             TEXT,
    imported_at          TEXT NOT NULL,
    extraction_status    TEXT NOT NULL DEFAULT 'pending'
        CHECK (extraction_status IN ('pending','complete','partial','failed')),
    extraction_quality   TEXT,
    page_count           INTEGER,
    pages_with_text      INTEGER,
    is_current           INTEGER NOT NULL DEFAULT 1,
    UNIQUE (source_id, revision_no)
);
CREATE INDEX idx_rev_hash ON source_revisions(file_hash);

CREATE TABLE upload_records (
    upload_id            INTEGER PRIMARY KEY,
    file_hash            TEXT NOT NULL,
    original_filename    TEXT NOT NULL,
    uploaded_at          TEXT NOT NULL,
    outcome              TEXT NOT NULL CHECK (outcome IN ('new','duplicate','new_revision','failed')),
    revision_id          INTEGER
);

CREATE TABLE content_items (
    item_id              INTEGER PRIMARY KEY,
    item_key             TEXT NOT NULL,      -- stable logical key; revisions share it
    revision_no          INTEGER NOT NULL DEFAULT 1,
    is_current           INTEGER NOT NULL DEFAULT 1,
    previous_item_id     INTEGER REFERENCES content_items(item_id),
    source_id            INTEGER REFERENCES sources(source_id),
    revision_id          INTEGER REFERENCES source_revisions(revision_id),
    item_type            TEXT NOT NULL
        CHECK (item_type IN ('passage','question','mark_scheme','solution','explanation','objective_text','other')),
    bundle_key           TEXT,
    subject_code         TEXT,
    question_label       TEXT,
    subpart_label        TEXT,
    page_ref             TEXT,
    section_ref          TEXT,
    body_text            TEXT,
    answer_text          TEXT,
    teaching_notes       TEXT,
    max_marks            REAL,
    difficulty           TEXT,
    difficulty_basis     TEXT NOT NULL DEFAULT 'unknown'
        CHECK (difficulty_basis IN ('unknown','ai_estimated','expert_judged','verified')),
    provenance           TEXT NOT NULL
        CHECK (provenance IN ('source_extracted','ai_proposed','human_entered')),
    extraction_confidence TEXT NOT NULL DEFAULT 'unknown'
        CHECK (extraction_confidence IN ('high','medium','low','unknown')),
    extraction_uncertain INTEGER NOT NULL DEFAULT 0,
    review_status        TEXT NOT NULL DEFAULT 'unverified'
        CHECK (review_status IN ('unverified','usable','verified','rejected','retired')),
    content_quality_flag INTEGER NOT NULL DEFAULT 0,
    correction_reason    TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    UNIQUE (item_key, revision_no)
);
CREATE INDEX idx_items_key ON content_items(item_key, is_current);
CREATE INDEX idx_items_source ON content_items(source_id);

CREATE TABLE item_mappings (
    mapping_id           INTEGER PRIMARY KEY,
    item_key             TEXT NOT NULL,
    lo_code              TEXT NOT NULL,
    bloom_level          TEXT CHECK (bloom_level IN ('remember','understand','apply','analyse','evaluate','create')),
    rationale            TEXT,
    source_evidence      TEXT,
    confidence           TEXT,
    status               TEXT NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed','verified','rejected','retired')),
    proposed_by          TEXT NOT NULL DEFAULT 'ai' CHECK (proposed_by IN ('ai','human')),
    reviewed_by          TEXT,
    reviewed_at          TEXT,
    created_at           TEXT NOT NULL
);
CREATE INDEX idx_map_lo ON item_mappings(lo_code, status);
CREATE INDEX idx_map_item ON item_mappings(item_key);

CREATE TABLE lo_prerequisites (
    prereq_id            INTEGER PRIMARY KEY,
    lo_code              TEXT NOT NULL,
    prerequisite_lo_code TEXT NOT NULL,
    origin               TEXT NOT NULL DEFAULT 'ai_proposed'
        CHECK (origin IN ('curriculum','ai_proposed','human')),
    rationale            TEXT,
    source_evidence      TEXT,
    confidence           TEXT,
    status               TEXT NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed','verified','rejected')),
    reviewed_by          TEXT,
    reviewed_at          TEXT,
    created_at           TEXT NOT NULL,
    UNIQUE (lo_code, prerequisite_lo_code)
);

CREATE TABLE verification_events (
    event_id             INTEGER PRIMARY KEY,
    entity_type          TEXT NOT NULL,
    entity_id            TEXT NOT NULL,
    decision             TEXT NOT NULL,
    route                TEXT NOT NULL DEFAULT 'human',
    reviewer             TEXT,
    comment              TEXT,
    prior_value          TEXT,
    new_value            TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE notes (
    note_id              INTEGER PRIMARY KEY,
    entity_type          TEXT NOT NULL CHECK (entity_type IN ('source','item','objective')),
    entity_ref           TEXT NOT NULL,
    author               TEXT,
    note_kind            TEXT NOT NULL DEFAULT 'personal' CHECK (note_kind IN ('personal','reviewer')),
    note_text            TEXT NOT NULL,
    created_at           TEXT NOT NULL
);

CREATE TABLE import_runs (
    run_id               INTEGER PRIMARY KEY,
    revision_id          INTEGER,
    kind                 TEXT NOT NULL DEFAULT 'file',
    started_at           TEXT NOT NULL,
    finished_at          TEXT,
    status               TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running','complete','partial','failed')),
    items_created        INTEGER NOT NULL DEFAULT 0,
    error_details        TEXT,
    extractor_version    TEXT
);

CREATE TABLE error_log (
    error_id             INTEGER PRIMARY KEY,
    category             TEXT NOT NULL,
    entity_type          TEXT,
    entity_ref           TEXT,
    session_ref          TEXT,
    description          TEXT NOT NULL,
    impact               TEXT NOT NULL DEFAULT 'low' CHECK (impact IN ('high','medium','low')),
    status               TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','fixed','accepted_tolerated','unresolved')),
    created_at           TEXT NOT NULL,
    resolved_at          TEXT,
    resolution_notes     TEXT
);

CREATE TABLE retrieval_log (
    log_id               INTEGER PRIMARY KEY,
    session_ref          TEXT,
    lo_code              TEXT,
    query                TEXT,
    selected_item_keys   TEXT,
    usefulness           TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE config_audit (
    audit_id             INTEGER PRIMARY KEY,
    setting_key          TEXT NOT NULL,
    prior_value          TEXT,
    new_value            TEXT,
    changed_at           TEXT NOT NULL
);
"""),
]

# Optional full-text index; created only if FTS5 exists in the runtime.
REPO_FTS = r"""
CREATE VIRTUAL TABLE IF NOT EXISTS content_fts USING fts5(
    body_text, answer_text, content='content_items', content_rowid='item_id');
CREATE TRIGGER IF NOT EXISTS content_ai AFTER INSERT ON content_items BEGIN
  INSERT INTO content_fts(rowid, body_text, answer_text) VALUES (new.item_id, new.body_text, new.answer_text);
END;
CREATE TRIGGER IF NOT EXISTS content_ad AFTER DELETE ON content_items BEGIN
  INSERT INTO content_fts(content_fts, rowid, body_text, answer_text) VALUES('delete', old.item_id, old.body_text, old.answer_text);
END;
CREATE TRIGGER IF NOT EXISTS content_au AFTER UPDATE OF body_text, answer_text ON content_items BEGIN
  INSERT INTO content_fts(content_fts, rowid, body_text, answer_text) VALUES('delete', old.item_id, old.body_text, old.answer_text);
  INSERT INTO content_fts(rowid, body_text, answer_text) VALUES (new.item_id, new.body_text, new.answer_text);
END;
"""

_EVIDENCE_COMMON = """
    evidence_id          INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    lo_id                INTEGER REFERENCES learning_objectives(lo_id),
    lo_code_reported     TEXT,
    report_item_id       TEXT NOT NULL,
    purpose              TEXT NOT NULL,
    fresh                INTEGER,
    unfamiliar_context   INTEGER NOT NULL DEFAULT 0,
    support_level        TEXT NOT NULL,
    ai_marks_awarded     REAL,
    ai_marks_available   REAL,
    accepted_marks_awarded   REAL,
    accepted_marks_available REAL,
    bloom_level          TEXT,
    bloom_basis          TEXT NOT NULL DEFAULT 'none',
    proposed_bloom       TEXT,
    item_authoritative   INTEGER NOT NULL DEFAULT 0,
    uncertain            INTEGER NOT NULL DEFAULT 0,
    uncertainty_reason   TEXT,
    flags_json           TEXT,
    review_status        TEXT NOT NULL DEFAULT 'accepted'
        CHECK (review_status IN ('accepted','pending_review','rejected')),
    version_no           INTEGER NOT NULL DEFAULT 1,
    previous_evidence_id INTEGER,
    is_current           INTEGER NOT NULL DEFAULT 1,
    created_at           TEXT NOT NULL,
"""

STUDENT_MIGRATIONS: list[tuple[int, str]] = [
    (1, r"""
CREATE TABLE subjects (
    subject_id           INTEGER PRIMARY KEY,
    subject_code         TEXT NOT NULL UNIQUE,
    subject_name         TEXT NOT NULL,
    curriculum_code      TEXT,
    curriculum_stage     TEXT NOT NULL DEFAULT 'Stage 9',
    active               INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE curriculum_editions (
    edition_id           INTEGER PRIMARY KEY,
    edition_key          TEXT NOT NULL UNIQUE,
    title                TEXT NOT NULL,
    version_label        TEXT,
    source_ref           TEXT,
    is_demo              INTEGER NOT NULL DEFAULT 0,
    loaded_at            TEXT NOT NULL
);

CREATE TABLE curriculum_topics (
    topic_id             INTEGER PRIMARY KEY,
    subject_id           INTEGER NOT NULL REFERENCES subjects(subject_id),
    parent_topic_id      INTEGER REFERENCES curriculum_topics(topic_id),
    topic_code           TEXT,
    topic_name           TEXT NOT NULL,
    description          TEXT,
    curriculum_ref       TEXT,
    display_order        INTEGER NOT NULL DEFAULT 0,
    active               INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE learning_objectives (
    lo_id                INTEGER PRIMARY KEY,
    topic_id             INTEGER NOT NULL REFERENCES curriculum_topics(topic_id),
    lo_code              TEXT NOT NULL UNIQUE,
    lo_text              TEXT NOT NULL,
    plain_language       TEXT,
    edition_key          TEXT NOT NULL,
    curriculum_ref       TEXT,
    source_ref           TEXT,
    source_page          TEXT,
    required             INTEGER NOT NULL DEFAULT 1,
    checkpoint_assessed  INTEGER,            -- NULL unknown, 1 sampled by Checkpoint, 0 broader curriculum
    display_order        INTEGER NOT NULL DEFAULT 0,
    active               INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE students (
    student_id           TEXT PRIMARY KEY,   -- opaque id; display name only (Decision 172A)
    display_name         TEXT,
    curriculum_stage     TEXT NOT NULL DEFAULT 'Stage 9',
    created_at           TEXT NOT NULL,
    active               INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE student_lo_progress (
    student_id           TEXT NOT NULL REFERENCES students(student_id),
    lo_id                INTEGER NOT NULL REFERENCES learning_objectives(lo_id),
    status               TEXT NOT NULL DEFAULT 'not_started'
        CHECK (status IN ('not_started','introduced','practising','demonstrated_understanding','needs_review')),
    mastery_stage        TEXT NOT NULL DEFAULT 'none' CHECK (mastery_stage IN ('none','provisional','confirmed')),
    activity_count       INTEGER NOT NULL DEFAULT 0,
    evidence_count       INTEGER NOT NULL DEFAULT 0,
    total_time_seconds   INTEGER NOT NULL DEFAULT 0,
    last_activity_at     TEXT,
    last_evidence_at     TEXT,
    latest_score_pct     REAL,
    overall_score_pct    REAL,
    provisional_at       TEXT,
    confirmed_at         TEXT,
    ever_confirmed       INTEGER NOT NULL DEFAULT 0,
    retention_status     TEXT NOT NULL DEFAULT 'n/a'
        CHECK (retention_status IN ('n/a','scheduled','due','retained','declined')),
    retention_interval_days INTEGER,
    next_review_at       TEXT,
    consecutive_low      INTEGER NOT NULL DEFAULT 0,
    conflict_flag        INTEGER NOT NULL DEFAULT 0,
    pending_review_count INTEGER NOT NULL DEFAULT 0,
    status_reason        TEXT,
    rule_version         TEXT,
    updated_at           TEXT,
    PRIMARY KEY (student_id, lo_id)
);

CREATE TABLE status_overrides (
    override_id          INTEGER PRIMARY KEY,
    student_id           TEXT NOT NULL,
    lo_id                INTEGER NOT NULL,
    calculated_status    TEXT,
    decided_status       TEXT NOT NULL,
    reason               TEXT,
    reviewer             TEXT,
    active               INTEGER NOT NULL DEFAULT 1,
    created_at           TEXT NOT NULL
);

CREATE TABLE learning_sessions (
    session_id           INTEGER PRIMARY KEY,
    session_ref          TEXT NOT NULL UNIQUE,
    student_id           TEXT NOT NULL REFERENCES students(student_id),
    subject_id           INTEGER NOT NULL REFERENCES subjects(subject_id),
    provider             TEXT NOT NULL,
    session_type         TEXT NOT NULL
        CHECK (session_type IN ('tutoring','practice','diagnosis','reassessment','retrieval')),
    status               TEXT NOT NULL DEFAULT 'prepared'
        CHECK (status IN ('prepared','in_progress','awaiting_report','completed','partial','abandoned')),
    selection_reason     TEXT,
    recommended          INTEGER NOT NULL DEFAULT 0,
    plan_json            TEXT,
    deviations_json      TEXT,
    english_spec_json    TEXT,
    prompt_template_version TEXT,
    report_schema_version TEXT,
    curriculum_edition_key TEXT,
    started_at           TEXT,
    ended_at             TEXT,
    total_time_seconds   INTEGER,
    time_basis           TEXT,
    summary_json         TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

CREATE TABLE session_objectives (
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    lo_id                INTEGER NOT NULL REFERENCES learning_objectives(lo_id),
    role                 TEXT NOT NULL DEFAULT 'primary' CHECK (role IN ('primary','prerequisite','retrieval')),
    PRIMARY KEY (session_id, lo_id)
);

CREATE TABLE session_prompts (
    prompt_id            INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    kind                 TEXT NOT NULL DEFAULT 'session' CHECK (kind IN ('session','correction')),
    prompt_text          TEXT NOT NULL,
    prompt_hash          TEXT NOT NULL,
    template_version     TEXT NOT NULL,
    included_refs_json   TEXT,
    omitted_json         TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE session_drafts (
    session_id           INTEGER PRIMARY KEY REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    state_json           TEXT,
    report_text          TEXT,
    updated_at           TEXT NOT NULL
);

CREATE TABLE report_submissions (
    submission_id        INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    attempt_no           INTEGER NOT NULL,
    input_method         TEXT NOT NULL CHECK (input_method IN ('json','guided_form')),
    raw_text             TEXT NOT NULL,
    raw_hash             TEXT NOT NULL,
    parser_version       TEXT NOT NULL,
    validation_status    TEXT NOT NULL CHECK (validation_status IN ('valid','valid_with_flags','invalid')),
    validation_json      TEXT,
    correction_prompt    TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE accepted_reports (
    report_id            INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL UNIQUE REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    submission_id        INTEGER REFERENCES report_submissions(submission_id),
    canonical_json       TEXT NOT NULL,
    provider             TEXT,
    model                TEXT,
    acceptance_route     TEXT NOT NULL DEFAULT 'validated' CHECK (acceptance_route IN ('validated','provisional_after_retries')),
    accepted_at          TEXT NOT NULL
);

CREATE TABLE report_issues (
    issue_id             INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    submission_id        INTEGER,
    description          TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
    resolution           TEXT,
    created_at           TEXT NOT NULL,
    resolved_at          TEXT
);

CREATE TABLE learning_events (
    event_id             INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    student_id           TEXT NOT NULL,
    lo_id                INTEGER,
    topic_id             INTEGER,
    repository_item_key  TEXT,
    event_type           TEXT NOT NULL,
    outcome              TEXT,
    hints_used           TEXT,
    feedback             TEXT,
    duration_seconds     INTEGER,
    occurred_at          TEXT NOT NULL,
    metadata_json        TEXT,
    CHECK (lo_id IS NOT NULL OR topic_id IS NOT NULL)
);

-- Mathematics evidence model (Decisions 44, 82-110)
CREATE TABLE math_evidence (
""" + _EVIDENCE_COMMON + r"""
    question_key         TEXT,
    origin               TEXT NOT NULL,
    question_text        TEXT,
    student_answer       TEXT,
    student_working      TEXT,
    answer_correct       INTEGER,
    working_valid        INTEGER,
    method_marks_awarded REAL,
    method_marks_available REAL,
    answer_marks_awarded REAL,
    answer_marks_available REAL,
    units_correct        INTEGER,
    calculator_used      INTEGER,
    error_classification TEXT,
    marking_rationale    TEXT,
    product_rules_applied TEXT
);

-- English evidence model (Decisions 43, 66, 71-80)
CREATE TABLE english_evidence (
""" + _EVIDENCE_COMMON + r"""
    task_type            TEXT NOT NULL,
    generated_text       TEXT,
    passage_reused       INTEGER NOT NULL DEFAULT 0,
    task_instructions    TEXT,
    student_response     TEXT,
    alignment_explanation TEXT
);
CREATE TABLE english_criteria (
    criterion_id         INTEGER PRIMARY KEY,
    evidence_id          INTEGER NOT NULL REFERENCES english_evidence(evidence_id) ON DELETE CASCADE,
    criterion            TEXT NOT NULL,
    marks_awarded        REAL,
    marks_available      REAL,
    evidence_text        TEXT,
    interpretive         INTEGER NOT NULL DEFAULT 0,
    uncertain            INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE english_vocabulary (
    vocab_id             INTEGER PRIMARY KEY,
    session_id           INTEGER NOT NULL REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    lo_id                INTEGER,
    term                 TEXT NOT NULL,
    evidence_text        TEXT,
    status               TEXT NOT NULL CHECK (status IN ('introduced','demonstrated')),
    created_at           TEXT NOT NULL
);

-- Science evidence model (Decision 45)
CREATE TABLE science_evidence (
""" + _EVIDENCE_COMMON + r"""
    question_key         TEXT,
    origin               TEXT NOT NULL,
    question_text        TEXT,
    student_response     TEXT,
    claim                TEXT,
    reasoning_evidence   TEXT,
    method_elements      TEXT,
    units_correct        INTEGER,
    marking_rationale    TEXT
);
CREATE TABLE science_criteria (
    criterion_id         INTEGER PRIMARY KEY,
    evidence_id          INTEGER NOT NULL REFERENCES science_evidence(evidence_id) ON DELETE CASCADE,
    criterion            TEXT NOT NULL,
    marks_awarded        REAL,
    marks_available      REAL,
    evidence_text        TEXT,
    uncertain            INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE evidence_reviews (
    review_id            INTEGER PRIMARY KEY,
    subject_code         TEXT NOT NULL,
    evidence_id          INTEGER NOT NULL,
    new_evidence_id      INTEGER,
    decision             TEXT NOT NULL,
    reviewer             TEXT,
    reason               TEXT,
    prior_json           TEXT,
    new_json             TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE student_error_log (
    error_id             INTEGER PRIMARY KEY,
    student_id           TEXT NOT NULL,
    lo_id                INTEGER,
    topic_id             INTEGER,
    session_id           INTEGER REFERENCES learning_sessions(session_id) ON DELETE CASCADE,
    report_item_id       TEXT,
    error_type           TEXT NOT NULL,
    description          TEXT NOT NULL,
    diagnosis_status     TEXT NOT NULL DEFAULT 'observed'
        CHECK (diagnosis_status IN ('observed','inferred','uncertain','reviewed')),
    reviewer_conclusion  TEXT,
    status               TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','monitoring','improved','resolved')),
    recurrence_count     INTEGER NOT NULL DEFAULT 1,
    first_seen_at        TEXT NOT NULL,
    last_seen_at         TEXT NOT NULL,
    next_review_at       TEXT,
    resolution_notes     TEXT
);

CREATE TABLE recommendations (
    rec_id               INTEGER PRIMARY KEY,
    student_id           TEXT NOT NULL,
    subject_code         TEXT NOT NULL,
    lo_id                INTEGER,
    action               TEXT NOT NULL,
    reason               TEXT NOT NULL,
    outcome              TEXT CHECK (outcome IN ('accepted','skipped')),
    chosen_lo_id         INTEGER,
    skip_reason          TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE app_events (
    event_id             INTEGER PRIMARY KEY,
    kind                 TEXT NOT NULL,
    detail               TEXT,
    created_at           TEXT NOT NULL
);

CREATE TABLE acceptance_tests (
    test_id              INTEGER PRIMARY KEY,
    area                 TEXT NOT NULL,
    name                 TEXT NOT NULL,
    expected             TEXT,
    observed             TEXT,
    result               TEXT CHECK (result IN ('pass','fail','not_run')),
    critical             INTEGER NOT NULL DEFAULT 0,
    evidence             TEXT,
    run_at               TEXT
);
"""),
    # v0.2.0: sessions can be ended without their report and the report attached later.
    (2, r"""
ALTER TABLE learning_sessions ADD COLUMN ended_without_report INTEGER NOT NULL DEFAULT 0;
ALTER TABLE learning_sessions ADD COLUMN report_attached_at TEXT;
ALTER TABLE learning_sessions ADD COLUMN report_attached_late INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_sessions_status ON learning_sessions(status, ended_without_report);
"""),
]
