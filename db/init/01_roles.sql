-- 01_roles.sql: the two roles NightShift runs as, and the Postgres 16 grants the kill switch needs.
--
-- Runs once, as the admin role ns_admin, when the database volume is first created.
-- Passwords come from the db container's environment (see docker-compose.yml); the admin
-- password is never given to the agent or the control plane.
--
-- ns_agent   the agent's role. Cannot change prod, cannot log in once revoked.
-- ns_control the control plane's role. Can revoke ns_agent's login and end its sessions.

\set agent_pw `printenv NS_AGENT_DB_PASSWORD`
\set control_pw `printenv NS_CONTROL_DB_PASSWORD`

CREATE ROLE ns_agent
    LOGIN PASSWORD :'agent_pw'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 20;

CREATE ROLE ns_control
    LOGIN PASSWORD :'control_pw'
    NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 10;

-- Postgres 16 kill-switch grants (CLAUDE.md section 12).
-- 1. CREATEROLE alone no longer lets a role alter another role. It needs the ADMIN option on
--    ns_agent. INHERIT FALSE and SET FALSE mean ns_control can administer ns_agent (ALTER ROLE
--    ... NOLOGIN) but cannot become ns_agent or use its privileges.
GRANT ns_agent TO ns_control WITH ADMIN TRUE, INHERIT FALSE, SET FALSE;
-- 2. Ending another role's sessions with pg_terminate_backend().
GRANT pg_signal_backend TO ns_control;
-- 2b. Seeing which sessions to terminate. Without pg_read_all_stats, Postgres hides backend_type
--     (and state, query) for other roles' sessions, so the sweep "usename = 'ns_agent' AND
--     backend_type = 'client backend'" would match nothing, terminate nothing and report the
--     agent gone. Found by tests/test_db_roles.py. Read-only statistics, no write access.
GRANT pg_read_all_stats TO ns_control;
-- 3. Logging in through the connection slots reserved by reserved_connections (set in
--    docker-compose.yml), so the kill still works if a runaway agent uses every other slot.
GRANT pg_use_reserved_connections TO ns_control;

-- Role-level timeouts. Postgres 16 has idle_in_transaction_session_timeout switched off by
-- default and has no transaction_timeout (that arrives in 17), so an agent session left idle
-- in a transaction would otherwise live forever.
ALTER ROLE ns_agent SET statement_timeout = '30s';
ALTER ROLE ns_agent SET lock_timeout = '5s';
ALTER ROLE ns_agent SET idle_in_transaction_session_timeout = '15s';
ALTER ROLE ns_control SET statement_timeout = '30s';
ALTER ROLE ns_control SET lock_timeout = '5s';
ALTER ROLE ns_control SET idle_in_transaction_session_timeout = '30s';

-- Nobody connects unless named here.
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO ns_agent, ns_control', current_database());
END
$$;
