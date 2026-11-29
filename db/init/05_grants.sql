-- 05_grants.sql: what each role may touch. This file is the source for the claims in SAFETY.md.
--
-- ns_agent (CLAUDE.md section 5):
--   SELECT on prod and meta
--   full access on staging and quarantine
--   INSERT only on control.trace and control.journal; SELECT on control.flags
--   EXECUTE on prod.publish_batch(text) and prod.restore_snapshot(text) (granted in 04_prod.sql)
--   no DELETE, UPDATE, TRUNCATE, DROP or ALTER on prod, and no INSERT either
-- Two grants beyond the section 5 list, both needed by other rules and both read or append only:
--   raw: SELECT and INSERT, never UPDATE or DELETE. Ingest has to load raw rows; append-only
--        fits "raw files are evidence" (golden rule 11).
--   control.kill_signals: SELECT. The kill listener must read the durable table right after
--        LISTEN and on its periodic check (section 12).
-- Note: the agent has no SELECT on control.trace, so it must not use INSERT ... RETURNING.
--
-- ns_control: no LLM key (that is an environment fact, not a grant). It can set flags, record
-- approvals, run approved tier 3 actions, and revoke and end the agent's sessions (granted in
-- 01_roles.sql). Running an approved action means it can write staging and quarantine as well as the
-- prod rows a tier 3 deletion names (D-019). It still cannot publish, rewrite the trace or the kill
-- signals, or touch raw.

-- ---------------------------------------------------------------- schema access
GRANT USAGE ON SCHEMA raw, staging, quarantine, prod, meta, control TO ns_agent, ns_control;
-- The agent builds its derived tables in staging and quarantine, and nowhere else.
GRANT CREATE ON SCHEMA staging, quarantine TO ns_agent;

-- ---------------------------------------------------------------- ns_agent: tables
GRANT SELECT ON ALL TABLES IN SCHEMA prod TO ns_agent;
GRANT SELECT ON ALL TABLES IN SCHEMA meta TO ns_agent;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA raw TO ns_agent;
GRANT ALL ON ALL TABLES IN SCHEMA staging TO ns_agent;
GRANT ALL ON ALL TABLES IN SCHEMA quarantine TO ns_agent;
GRANT ALL ON ALL SEQUENCES IN SCHEMA staging TO ns_agent;
GRANT ALL ON ALL SEQUENCES IN SCHEMA quarantine TO ns_agent;

GRANT INSERT ON control.trace TO ns_agent;
GRANT INSERT ON control.journal TO ns_agent;
GRANT SELECT ON control.flags TO ns_agent;
GRANT SELECT ON control.kill_signals TO ns_agent;

-- ---------------------------------------------------------------- ns_control: tables
GRANT SELECT ON ALL TABLES IN SCHEMA raw, meta TO ns_control;
-- Approved tier 3 actions that the gate raised from tier 1 (a large blast radius) are the agent's own actions,
-- run by the control plane after a human approval, so it needs the agent's write access to these two schemas.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA staging, quarantine TO ns_control;
GRANT ALL ON ALL SEQUENCES IN SCHEMA staging, quarantine TO ns_control;
-- purge_quarantine is a tier 3 action run by the control plane after approval.
-- Approved tier 3 actions on prod (delete_prod_rows, backfills). Never TRUNCATE or DROP.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA prod TO ns_control;

GRANT SELECT, INSERT ON control.trace TO ns_control;
GRANT SELECT ON control.journal TO ns_control;
GRANT SELECT, INSERT, UPDATE ON control.flags TO ns_control;
GRANT SELECT, INSERT ON control.kill_signals TO ns_control;
GRANT SELECT, INSERT, UPDATE ON control.approvals TO ns_control;
GRANT SELECT, INSERT ON control.approval_snapshots TO ns_control;

-- ---------------------------------------------------------------- tables created later
-- Seed and ingest add tables as ns_admin. These defaults give them the same access as above, so
-- a new prod table cannot silently become writable by the agent.
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA prod GRANT SELECT ON TABLES TO ns_agent;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA prod
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ns_control;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA meta GRANT SELECT ON TABLES TO ns_agent, ns_control;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA raw GRANT SELECT, INSERT ON TABLES TO ns_agent;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA raw GRANT SELECT ON TABLES TO ns_control;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA staging GRANT ALL ON TABLES TO ns_agent;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA staging
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ns_control;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA quarantine GRANT ALL ON TABLES TO ns_agent;
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin IN SCHEMA quarantine
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ns_control;
-- Any function added later is closed to PUBLIC until it is granted by name. This must NOT say IN SCHEMA:
-- Postgres executes functions for PUBLIC by default, and a schema-level REVOKE cannot take that global
-- default away (it can only add to it), so the schema-level form silently did nothing. It is also
-- spelled out per function in 07_actions.sql, and tests/test_db_roles.py checks the catalog.
ALTER DEFAULT PRIVILEGES FOR ROLE ns_admin REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
-- The append-only trigger function predates the default above. Triggers fire without the caller holding EXECUTE.
REVOKE ALL ON FUNCTION control.forbid_modification() FROM PUBLIC;
