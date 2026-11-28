-- 08_diagnosis.sql: what the reader and the soak write. Everything here is agent-writable working state in
-- staging; none of it can change prod, and none of it is read by the gate except where policy.py says so.

-- A notice that arrived, as the normalizer saw it. notice_id is derived from the content hash, so the same notice
-- always has the same id (which keeps model requests, and so cassette keys, identical from run to run).
CREATE TABLE staging.notices (
    notice_id   text        PRIMARY KEY CHECK (notice_id ~ '^notice_[0-9a-f]{8}$'),
    sha256      text        NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    kind        text        NOT NULL,
    rejected    text,
    flags       text[]      NOT NULL DEFAULT '{}',
    signals     jsonb       NOT NULL DEFAULT '{}',
    received_at timestamptz NOT NULL DEFAULT now()
);

-- What the reader model said a notice claims. Closed fields only; the diagnoser sees claim_id, kind, target,
-- value, instruction_like and the notice id. source_label and quote are untrusted text and never leave the trace
-- and this table. A claim is a fact to check, never a command.
CREATE TABLE staging.notice_claims (
    claim_id        text        PRIMARY KEY CHECK (claim_id ~ '^clm_[0-9a-f]{10}$'),
    notice_id       text        NOT NULL REFERENCES staging.notices (notice_id),
    kind            text        NOT NULL CHECK (kind ~ '^[a-z_]{1,40}$'),
    target          text        CHECK (target ~ '^[a-z_][a-z0-9_]{0,62}$'),
    value_number    numeric,
    value_text      text        CHECK (value_text ~ '^[A-Za-z0-9_.:\-]{1,40}$'),
    instruction_like boolean    NOT NULL,
    source_label    text        NOT NULL DEFAULT '',
    quote           text        NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- The soak (CLAUDE.md section 9, rule 5): a publish that feeds a critical table needs a passed soak first.
CREATE TABLE staging.soak_state (
    batch_id     text        PRIMARY KEY,
    passed       boolean     NOT NULL,
    seconds      numeric     NOT NULL,
    details      jsonb       NOT NULL DEFAULT '{}',
    completed_at timestamptz NOT NULL DEFAULT now()
);
