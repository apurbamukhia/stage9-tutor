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

-- 0.16.8: learners top up their credit with UPI through Razorpay payment links (owner, 5 Dec 2026).
-- One row per link the app asked for. Credit is added exactly once, when Razorpay says it was paid
-- (its webhook, or the app asking "has it been paid?"), in the same transaction that marks the row paid.
CREATE TABLE IF NOT EXISTS topups (
  id          TEXT PRIMARY KEY,              -- Razorpay payment link id, plink_...
  account_id  TEXT NOT NULL REFERENCES accounts(id),
  amount      INTEGER NOT NULL,              -- paise
  status      TEXT NOT NULL DEFAULT 'created', -- created, paid, expired, cancelled
  created_at  INTEGER NOT NULL,
  paid_at     INTEGER,
  payment_id  TEXT,                          -- Razorpay payment id, pay_...
  url         TEXT                           -- the link the learner opens or scans
);
CREATE INDEX IF NOT EXISTS topups_account ON topups(account_id, created_at);

-- 0.16.8: accounts the owner has paused (no tutor messages, no top-ups) until unpaused.
CREATE TABLE IF NOT EXISTS blocked (
  account_id  TEXT PRIMARY KEY REFERENCES accounts(id),
  at          INTEGER NOT NULL,
  reason      TEXT
);

-- 0.17.0 (item G, 6 Dec 2026): parents sign in with Google, add their child, give consent, link computers.
-- The credit account (accounts) is the student's. A computer is linked to a student by a row in links.

-- The parent or guardian. Only what Google gives for "openid email profile".
CREATE TABLE IF NOT EXISTS parents (
  id          TEXT PRIMARY KEY,              -- p + 16 hex
  google_sub  TEXT NOT NULL UNIQUE,
  email       TEXT NOT NULL,
  name        TEXT,
  created_at  INTEGER NOT NULL,
  last_login  INTEGER
);

-- One row per child, tied to the credit account. Withdrawing consent blanks first_name and birth_year.
CREATE TABLE IF NOT EXISTS students (
  account_id    TEXT PRIMARY KEY REFERENCES accounts(id),
  parent_id     TEXT NOT NULL REFERENCES parents(id),
  first_name    TEXT NOT NULL,
  birth_year    INTEGER,
  grade         TEXT,
  guardian_self INTEGER NOT NULL DEFAULT 0,  -- 1 = an adult learner who is their own guardian
  created_at    INTEGER NOT NULL,
  withdrawn_at  INTEGER
);
CREATE INDEX IF NOT EXISTS students_parent ON students(parent_id);

-- The proof of consent. Kept after withdrawal (with the time it was withdrawn) as the record that it was asked for.
-- status: agreed (ticked, payment not made yet), active (paid), withdrawn.
CREATE TABLE IF NOT EXISTS consents (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id     TEXT NOT NULL REFERENCES accounts(id),
  parent_id      TEXT NOT NULL REFERENCES parents(id),
  notice_version TEXT NOT NULL,
  status         TEXT NOT NULL DEFAULT 'agreed',
  agreed_at      INTEGER NOT NULL,
  link_id        TEXT,                       -- the Razorpay payment link of the consent payment
  activated_at   INTEGER,
  withdrawn_at   INTEGER
);
CREATE INDEX IF NOT EXISTS consents_account ON consents(account_id);
CREATE INDEX IF NOT EXISTS consents_link ON consents(link_id);

-- The computers linked to a student (at most 3 at a time). Hashes as in devices. removed_at set = no longer linked.
CREATE TABLE IF NOT EXISTS links (
  id          TEXT PRIMARY KEY,              -- L + 16 hex; the computer's token is made from it
  account_id  TEXT NOT NULL REFERENCES accounts(id),
  label       TEXT,
  win_hash    TEXT,
  board_hash  TEXT,
  linked_at   INTEGER NOT NULL,
  last_seen   INTEGER,
  removed_at  INTEGER,
  removed_by  TEXT                           -- parent, owner, replaced, withdrawn
);
CREATE INDEX IF NOT EXISTS links_account ON links(account_id);
CREATE INDEX IF NOT EXISTS links_win ON links(win_hash);
CREATE INDEX IF NOT EXISTS links_board ON links(board_hash);

-- A Google sign-in in progress. The app holds the poll key; only its hash is stored here.
CREATE TABLE IF NOT EXISTS signins (
  id          TEXT PRIMARY KEY,
  key_hash    TEXT NOT NULL,
  nonce       TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'pending', -- pending, done, used, failed
  parent_id   TEXT,
  error       TEXT,
  created_at  INTEGER NOT NULL
);

-- An old computer account (made before accounts existed) whose credit moved to a student. Once only.
CREATE TABLE IF NOT EXISTS claims (
  legacy_id   TEXT PRIMARY KEY REFERENCES accounts(id),
  student_id  TEXT NOT NULL REFERENCES accounts(id),
  amount      INTEGER NOT NULL,
  at          INTEGER NOT NULL
);
