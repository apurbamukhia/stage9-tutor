-- CamJr lessons database (Cloudflare D1, binding LESSONS). Separate from the accounts database.
-- The Studio publishes into it ("Publish to server"). Nothing here is about a student.
-- Files are stored in chunks (part) so no single value is large; a publish is staged under a new version and only
-- becomes the live one when it is committed, so a failed upload never leaves half a lesson set.

CREATE TABLE IF NOT EXISTS lesson_meta (
  id               INTEGER PRIMARY KEY CHECK (id = 1),
  version          INTEGER NOT NULL,          -- the live content version
  published_at     INTEGER NOT NULL,
  objectives       INTEGER NOT NULL,
  template_version TEXT,
  counts           TEXT                       -- JSON: what was published (examples, scope items ...)
);

CREATE TABLE IF NOT EXISTS lesson_staging (
  version    INTEGER PRIMARY KEY,
  started_at INTEGER NOT NULL
);

-- kind: 'charter' (the teaching wording, one file) or 'objective' (name = the objective code).
CREATE TABLE IF NOT EXISTS lesson_blob (
  version INTEGER NOT NULL,
  kind    TEXT NOT NULL,
  name    TEXT NOT NULL,
  seq     INTEGER NOT NULL,
  part    TEXT NOT NULL,
  PRIMARY KEY (version, kind, name, seq)
);

CREATE TABLE IF NOT EXISTS lesson_index (
  version INTEGER NOT NULL,
  lo_code TEXT NOT NULL,
  subject TEXT NOT NULL,
  PRIMARY KEY (version, lo_code)
);
