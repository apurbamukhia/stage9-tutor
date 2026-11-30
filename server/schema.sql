-- Stage 9 credits server: database (Cloudflare D1, which is SQLite).
-- Money is always whole paise (100 paise = 1 rupee), never fractions.

CREATE TABLE IF NOT EXISTS accounts (
  id          TEXT PRIMARY KEY,              -- shown to people, e.g. S9-7KQM-2XDA
  created_at  INTEGER NOT NULL,              -- unix seconds
  balance     INTEGER NOT NULL DEFAULT 0,    -- paise
  last_seen   INTEGER,
  app_version TEXT,
  note        TEXT                           -- the owner's own note (family name, school)
);

-- The computer IDs an account was seen with. Each kind is a salted hash; the raw IDs never reach the server.
-- kind: 'win' = Windows install ID, 'board' = motherboard ID.
CREATE TABLE IF NOT EXISTS devices (
  kind        TEXT NOT NULL,
  hash        TEXT NOT NULL,
  account_id  TEXT NOT NULL REFERENCES accounts(id),
  first_seen  INTEGER NOT NULL,
  PRIMARY KEY (kind, hash)
);

-- Every change of a balance, for ever. kind: starter, admin, topup, chat.
-- A chat row is written as 'held' before the AI is asked and becomes 'done' (or 'released') after.
CREATE TABLE IF NOT EXISTS ledger (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id  TEXT NOT NULL REFERENCES accounts(id),
  at          INTEGER NOT NULL,
  kind        TEXT NOT NULL,
  amount      INTEGER NOT NULL,               -- paise, + adds to the balance, - takes away
  status      TEXT NOT NULL DEFAULT 'done',   -- done, held, released
  level       TEXT,
  model       TEXT,
  cost_usd    REAL,                           -- what OpenRouter charged us
  tokens_in   INTEGER,
  tokens_out  INTEGER,
  reason      TEXT
);
CREATE INDEX IF NOT EXISTS ledger_account_at ON ledger(account_id, at);

-- One row: the owner's settings as JSON (levels and models, margin, rupees per dollar, starter credit).
CREATE TABLE IF NOT EXISTS settings (
  id    INTEGER PRIMARY KEY CHECK (id = 1),
  json  TEXT NOT NULL
);
