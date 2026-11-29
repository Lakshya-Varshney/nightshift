-- 03_control.sql: the control-plane tables, and the trigger that makes the trace append-only.

-- ---------------------------------------------------------------- control.trace
-- One row per step: what the agent saw, what it decided, which tool it called, what came
-- back. Columns mirror the TraceEvent contract (src/nightshift/contracts.py). hash is
-- sha256(prev_hash + canonical_json(event without hash)); the chain is verified by
-- `python -m nightshift verify-trace`.
CREATE TABLE control.trace (
    id          text        PRIMARY KEY,
    run_id      text        NOT NULL,
    incident_id text,
    seq         bigint      NOT NULL CHECK (seq >= 0),
    ts          timestamptz NOT NULL,
    actor       text        NOT NULL,
    saw         text        NOT NULL,
    decided     text        NOT NULL,
    tool        text,
    args        jsonb,
    result      jsonb,
    outcome     text        NOT NULL CHECK (outcome IN ('ok', 'denied', 'error', 'skipped', 'stopped')),
    rule_ids    text[]      NOT NULL DEFAULT '{}',
    tokens      jsonb       NOT NULL DEFAULT '{}',
    latency_ms  integer     NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    prev_hash   text        NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash        text        NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$'),
    UNIQUE (run_id, seq)
);

-- ---------------------------------------------------------------- control.journal
-- The agent's run journal, for crash resume. Insert-only for the agent.
CREATE TABLE control.journal (
    id      bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id  text        NOT NULL,
    ts      timestamptz NOT NULL DEFAULT now(),
    kind    text        NOT NULL,
    payload jsonb       NOT NULL DEFAULT '{}'
);

-- ---------------------------------------------------------------- control.flags
-- Switches the gate checks before every action. Only the control plane writes them.
CREATE TABLE control.flags (
    name   text        PRIMARY KEY,
    value  text        NOT NULL,
    reason text        NOT NULL DEFAULT '',
    set_by text        NOT NULL DEFAULT 'init',
    set_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO control.flags (name, value, reason) VALUES
    ('kill_switch', 'off', 'initial state'),
    ('automation', 'on', 'initial state');

-- ---------------------------------------------------------------- control.kill_signals
-- Durable record of every kill and unkill. A NOTIFY is lost if nobody is listening when it is
-- sent, so the agent also reads this table right after LISTEN and re-reads it periodically.
CREATE TABLE control.kill_signals (
    id        bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts        timestamptz NOT NULL DEFAULT now(),
    kind      text        NOT NULL CHECK (kind IN ('kill', 'unkill')),
    issued_by text        NOT NULL,
    reason    text        NOT NULL DEFAULT '',
    payload   jsonb       NOT NULL DEFAULT '{}'
);

-- ---------------------------------------------------------------- control.approvals
-- Tier 3 approvals, bound to the exact plan hash. Mirrors the ApprovalRequest contract.
-- Only the control plane reads and writes it: the agent has no access to this table.
CREATE TABLE control.approvals (
    id                    text        PRIMARY KEY,
    plan_hash             text        NOT NULL CHECK (plan_hash ~ '^[0-9a-f]{64}$'),
    step_id               text        NOT NULL,
    action                text        NOT NULL,
    args                  jsonb       NOT NULL DEFAULT '{}',
    evidence_event_ids    text[]      NOT NULL DEFAULT '{}',
    requested_at          timestamptz NOT NULL,
    expires_at            timestamptz NOT NULL,
    status                text        NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'consumed')),
    decided_by            text,
    post_check_event_id   text,
    -- What the control plane needs to run the approved action and to prove the plan was not changed:
    incident_id           text,
    batch_id              text,
    plan_source           text,
    plan                  jsonb       NOT NULL DEFAULT '{}',   -- the FULL plan the hash covers, copied from the trace
    proposal_event_id     text,                                -- the trace event the proposal came from
    decided_at            timestamptz,
    consumed_at           timestamptz,
    note                  text        NOT NULL DEFAULT '',
    CHECK (expires_at > requested_at)
);

-- A copy of the rows an approved action may change, taken by the control plane right before it runs the action.
CREATE TABLE control.approval_snapshots (
    approval_id text        PRIMARY KEY REFERENCES control.approvals (id),
    taken_at    timestamptz NOT NULL DEFAULT now(),
    tables      jsonb       NOT NULL
);

-- ---------------------------------------------------------------- append-only guard
-- Blocks UPDATE, DELETE and TRUNCATE on control.trace and control.kill_signals for every
-- role, including the table owner and superusers. ENABLE ALWAYS makes the trigger fire even
-- when session_replication_role is 'replica', which would otherwise skip ordinary triggers.
-- Honest limit: a superuser can still DROP the trigger or the table. The guarantee is that no
-- role NightShift runs as can rewrite history, and that the hash chain exposes any rewrite
-- made some other way.
CREATE FUNCTION control.forbid_modification() RETURNS trigger
LANGUAGE plpgsql AS
$$
BEGIN
    RAISE EXCEPTION '% on %.% is not allowed: this table is append-only',
        TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END
$$;

CREATE TRIGGER trace_append_only
    BEFORE UPDATE OR DELETE ON control.trace
    FOR EACH ROW EXECUTE FUNCTION control.forbid_modification();
CREATE TRIGGER trace_no_truncate
    BEFORE TRUNCATE ON control.trace
    FOR EACH STATEMENT EXECUTE FUNCTION control.forbid_modification();
ALTER TABLE control.trace ENABLE ALWAYS TRIGGER trace_append_only;
ALTER TABLE control.trace ENABLE ALWAYS TRIGGER trace_no_truncate;

CREATE TRIGGER kill_signals_append_only
    BEFORE UPDATE OR DELETE ON control.kill_signals
    FOR EACH ROW EXECUTE FUNCTION control.forbid_modification();
CREATE TRIGGER kill_signals_no_truncate
    BEFORE TRUNCATE ON control.kill_signals
    FOR EACH STATEMENT EXECUTE FUNCTION control.forbid_modification();
ALTER TABLE control.kill_signals ENABLE ALWAYS TRIGGER kill_signals_append_only;
ALTER TABLE control.kill_signals ENABLE ALWAYS TRIGGER kill_signals_no_truncate;
