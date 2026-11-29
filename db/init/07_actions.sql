-- 07_actions.sql: what the agent's actions write, and the only functions that may change prod.
--
-- Every function that writes prod is SECURITY DEFINER with a pinned search_path and UTC time, owned
-- by ns_admin, and granted to the agent by name. The agent holds no write privilege on prod, so
-- these functions ARE the guardrail, and each one re-checks what it needs instead of trusting the
-- caller:
--
--   prod.take_snapshot(batch)           copies the rows publish is about to change
--   prod.record_verification(...)       the ONLY writer of control.verifications. It recomputes grain,
--                                       conservation and the staging fingerprint itself, so the agent
--                                       cannot assert a pass. What it takes on trust is the auditor
--                                       re-run result and the raw file's row count and sum, which the
--                                       verifier parses from the immutable receipt (and which are
--                                       cross-checked against raw.order_rows when that has rows).
--   prod.publish_batch(batch)           refuses without a passing, unconsumed verification whose staging
--                                       fingerprint still matches, and without a snapshot; validates every
--                                       value with the same strict patterns the Python parser uses; then
--                                       publishes atomically
--   prod.restore_snapshot(snapshot)     puts prod back exactly as the snapshot recorded it, updated_at included
--   prod.backfill_downstream(table, d)  snapshot, then recompute a downstream table for a date
--
-- Honest limit: the agent can edit staging, so staging is only trusted at the moment of the
-- fingerprint match. Any change after verification makes publish_batch refuse.

-- ---------------------------------------------------------------- quarantine
CREATE TABLE quarantine.order_rows (
    batch_id        text        NOT NULL,
    row_num         integer     NOT NULL,
    order_id        text,
    customer_id     text,
    order_ts        text,
    amount          text,
    shipping_amount text,
    discount_amount text,
    status          text,
    channel         text,
    extra           jsonb       NOT NULL DEFAULT '{}',
    reason          text        NOT NULL CHECK (reason ~ '^[a-z_][a-z0-9_]{0,62}$'),
    finding_id      text,
    moved_by        text        NOT NULL,
    quarantined_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (batch_id, row_num)
);

-- ---------------------------------------------------------------- staging: working state of actions
-- A derived copy of a landed file (a BOM stripped, line endings fixed). The landed file and its
-- receipt are never touched. The latest copy of a batch is the effective file.
CREATE TABLE staging.derived_files (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id   text        NOT NULL REFERENCES raw.file_receipts (batch_id),
    fix        text        NOT NULL CHECK (fix IN ('strip_utf8_bom', 'crlf_to_lf')),
    content    bytea       NOT NULL,
    sha256     text        NOT NULL,
    created_by text        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (sha256 = encode(sha256(content), 'hex'))
);

-- Rows of staging.order_rows as they were before rerun_ingest replaced them (its undo).
CREATE TABLE staging.order_rows_backup (
    step_key        text    NOT NULL,
    batch_id        text    NOT NULL,
    row_num         integer NOT NULL,
    order_id        text,
    customer_id     text,
    order_ts        text,
    amount          text,
    shipping_amount text,
    discount_amount text,
    status          text,
    channel         text,
    extra           jsonb   NOT NULL DEFAULT '{}',
    PRIMARY KEY (step_key, batch_id, row_num)
);

-- Small state an undo needs (the batch_state row before an action changed it).
CREATE TABLE staging.undo_log (
    step_key   text        PRIMARY KEY,
    batch_id   text        NOT NULL,
    payload    jsonb       NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- A step's idempotency key is inserted BEFORE the step runs; a duplicate key is a denial (gate rule 7).
-- Keys are also journaled in control.journal. The agent can edit this table, so the journal and the
-- trace are the tamper-evident copies.
CREATE TABLE staging.idempotency_keys (
    idem_key    text        PRIMARY KEY,
    incident_id text        NOT NULL,
    step_id     text        NOT NULL,
    action      text        NOT NULL,
    outcome     text        NOT NULL DEFAULT 'started',
    started_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE staging.incidents (
    incident_id text        PRIMARY KEY,
    batch_id    text        NOT NULL,
    trigger     text        NOT NULL,
    status      text        NOT NULL,
    plan_hash   text,
    opened_at   timestamptz NOT NULL DEFAULT now(),
    closed_at   timestamptz,
    outcome     text,
    -- Crash resume (D-027): the run that opened the incident, and the plan it was running with the little state the gate
    -- needs to carry on (root causes, the validated hypotheses, the real tool-result event ids). An incident still 'open'
    -- when a new agent process starts was interrupted.
    opened_run  text,
    plan        jsonb
);

CREATE TABLE staging.stale_flags (
    table_name text        PRIMARY KEY,
    reason     text        NOT NULL,
    set_by     text        NOT NULL,
    set_at     timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- control: verification rows
-- Written only by prod.record_verification. The agent can read them and nothing else.
CREATE TABLE control.verifications (
    verification_id     bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id            text        NOT NULL,
    passed              boolean     NOT NULL,
    sha256              text        NOT NULL,
    staging_fingerprint text        NOT NULL,
    checks              jsonb       NOT NULL,
    consumed            boolean     NOT NULL DEFAULT false,
    created_at          timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT ON control.verifications TO ns_agent, ns_control;

-- ---------------------------------------------------------------- prod: snapshots
CREATE TABLE prod.snapshots (
    snapshot_id  text        PRIMARY KEY,
    kind         text        NOT NULL CHECK (kind IN ('publish', 'backfill')),
    batch_id     text,
    table_name   text,
    revenue_date date,
    status       text        NOT NULL DEFAULT 'taken' CHECK (status IN ('taken', 'consumed', 'restored')),
    taken_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE prod.snapshot_daily_revenue (
    snapshot_id  text    NOT NULL REFERENCES prod.snapshots (snapshot_id),
    revenue_date date    NOT NULL,
    existed      boolean NOT NULL,
    order_count  integer,
    revenue      numeric(14,2),
    updated_at   timestamptz,
    PRIMARY KEY (snapshot_id, revenue_date)
);
CREATE TABLE prod.snapshot_customer_ltv (
    snapshot_id    text    NOT NULL REFERENCES prod.snapshots (snapshot_id),
    customer_id    text    NOT NULL,
    existed        boolean NOT NULL,
    order_count    integer,
    lifetime_value numeric(14,2),
    updated_at     timestamptz,
    PRIMARY KEY (snapshot_id, customer_id)
);

-- ---------------------------------------------------------------- helpers
-- A fingerprint of a batch's staged rows, in row order. Verification stores it, publish compares it.
CREATE FUNCTION prod.staging_fingerprint(p_batch_id text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
$fn$
    SELECT md5(coalesce(string_agg(concat_ws(E'\x1f', row_num::text,
               coalesce(order_id, '<null>'), coalesce(customer_id, '<null>'), coalesce(order_ts, '<null>'),
               coalesce(amount, '<null>'), coalesce(shipping_amount, '<null>'), coalesce(discount_amount, '<null>'),
               coalesce(status, '<null>'), coalesce(channel, '<null>'), extra::text), E'\x1e' ORDER BY row_num), ''))
    FROM staging.order_rows WHERE batch_id = p_batch_id
$fn$;

-- Rows of a batch whose values are not strictly valid: the same patterns as audit/profile.py.
CREATE FUNCTION prod.staging_invalid_rows(p_batch_id text) RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
$fn$
    SELECT count(*)::integer FROM staging.order_rows s
    WHERE s.batch_id = p_batch_id
      AND NOT (
            s.order_id IS NOT NULL AND btrim(s.order_id) <> ''
        AND s.customer_id IS NOT NULL AND btrim(s.customer_id) <> ''
        AND s.order_ts ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})?$'
        AND s.amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'
        AND s.shipping_amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'
        AND s.discount_amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'
        AND s.status = ANY (SELECT unnest(allowed_values) FROM meta.catalog
                            WHERE schema_name = 'prod' AND table_name = 'orders' AND column_name = 'status')
      )
$fn$;

-- ---------------------------------------------------------------- take_snapshot
CREATE FUNCTION prod.take_snapshot(p_batch_id text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS
$fn$
DECLARE
    v_state text;
    v_id    text;
BEGIN
    SELECT status INTO v_state FROM staging.batch_state WHERE batch_id = p_batch_id;
    IF v_state IS DISTINCT FROM 'loaded' THEN
        RAISE EXCEPTION 'snapshot refused: batch % is %, not loaded', p_batch_id, coalesce(v_state, 'unknown');
    END IF;
    IF prod.staging_invalid_rows(p_batch_id) > 0 THEN
        RAISE EXCEPTION 'snapshot refused: batch % has rows that are not strictly valid', p_batch_id;
    END IF;
    v_id := 'snap_' || p_batch_id || '_' ||
            (SELECT count(*) + 1 FROM prod.snapshots WHERE batch_id = p_batch_id AND kind = 'publish');
    INSERT INTO prod.snapshots (snapshot_id, kind, batch_id) VALUES (v_id, 'publish', p_batch_id);
    INSERT INTO prod.snapshot_daily_revenue
        SELECT v_id, d.day, r.revenue_date IS NOT NULL, r.order_count, r.revenue, r.updated_at
        FROM (SELECT DISTINCT (order_ts::timestamptz AT TIME ZONE 'UTC')::date AS day
              FROM staging.order_rows WHERE batch_id = p_batch_id) d
        LEFT JOIN prod.daily_revenue r ON r.revenue_date = d.day;
    INSERT INTO prod.snapshot_customer_ltv
        SELECT v_id, c.customer_id, l.customer_id IS NOT NULL, l.order_count, l.lifetime_value, l.updated_at
        FROM (SELECT DISTINCT customer_id FROM staging.order_rows WHERE batch_id = p_batch_id) c
        LEFT JOIN prod.customer_ltv l ON l.customer_id = c.customer_id;
    RETURN v_id;
END
$fn$;

-- ---------------------------------------------------------------- record_verification
CREATE FUNCTION prod.record_verification(
    p_batch_id text, p_auditor_findings integer, p_raw_rows integer, p_raw_sum numeric, p_details jsonb
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
$fn$
DECLARE
    v_sha        text;
    v_state      text;
    v_rows       integer;
    v_distinct   integer;
    v_s_sum      numeric;
    v_q_rows     integer;
    v_q_sum      numeric;
    v_raw_rows   integer;
    v_raw_sum    numeric;
    v_grain      boolean;
    v_conserved  boolean;
    v_invalid    integer;
    v_fp         text;
    v_passed     boolean;
    v_checks     jsonb;
BEGIN
    SELECT sha256 INTO v_sha FROM raw.file_receipts WHERE batch_id = p_batch_id;
    IF v_sha IS NULL THEN
        RAISE EXCEPTION 'verification refused: no receipt for batch %', p_batch_id;
    END IF;
    SELECT status INTO v_state FROM staging.batch_state WHERE batch_id = p_batch_id;

    SELECT count(*), count(DISTINCT order_id) FILTER (WHERE order_id IS NOT NULL AND btrim(order_id) <> ''),
           coalesce(sum(amount::numeric) FILTER (WHERE amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'), 0)
      INTO v_rows, v_distinct, v_s_sum
      FROM staging.order_rows WHERE batch_id = p_batch_id;
    SELECT count(*), coalesce(sum(amount::numeric) FILTER (WHERE amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'), 0)
      INTO v_q_rows, v_q_sum FROM quarantine.order_rows WHERE batch_id = p_batch_id;
    SELECT count(*), coalesce(sum(amount::numeric) FILTER (WHERE amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'), 0)
      INTO v_raw_rows, v_raw_sum FROM raw.order_rows WHERE batch_id = p_batch_id;

    v_grain := v_rows = v_distinct;
    -- The raw file's own totals are what the rows in staging plus quarantine must add up to. When raw rows
    -- exist in the database they must agree with those totals too.
    v_conserved := (v_rows + v_q_rows = p_raw_rows) AND (v_s_sum + v_q_sum = p_raw_sum)
                   AND (v_raw_rows = 0 OR (v_raw_rows = p_raw_rows AND v_raw_sum = p_raw_sum));
    v_invalid := prod.staging_invalid_rows(p_batch_id);
    v_fp := prod.staging_fingerprint(p_batch_id);
    v_passed := v_state = 'loaded' AND v_grain AND v_conserved AND v_invalid = 0 AND p_auditor_findings = 0 AND v_rows > 0;
    v_checks := jsonb_build_object(
        'batch_state', coalesce(v_state, 'unknown'), 'grain_ok', v_grain, 'conservation_ok', v_conserved,
        'staging_rows', v_rows, 'quarantined_rows', v_q_rows, 'raw_rows', p_raw_rows,
        'staging_sum', v_s_sum, 'quarantined_sum', v_q_sum, 'raw_sum', p_raw_sum,
        'invalid_rows', v_invalid, 'auditor_findings', p_auditor_findings, 'details', coalesce(p_details, '{}'::jsonb));
    UPDATE control.verifications SET consumed = true WHERE batch_id = p_batch_id AND NOT consumed;
    INSERT INTO control.verifications (batch_id, passed, sha256, staging_fingerprint, checks)
        VALUES (p_batch_id, v_passed, v_sha, v_fp, v_checks);
    RETURN v_passed;
END
$fn$;

-- ---------------------------------------------------------------- publish_batch
CREATE FUNCTION prod.publish_batch(p_batch_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS
$fn$
DECLARE
    v_state   text;
    v_sha     text;
    v_ver     control.verifications%ROWTYPE;
    v_snap    text;
    v_rows    integer;
    v_distinct integer;
    v_dates   date[];
    v_custs   text[];
    v_s_sum   numeric;
    v_q_rows  integer;
    v_q_sum   numeric;
BEGIN
    -- The switches are checked HERE as well as in the gate: a publish called straight from SQL by a process that ignores the
    -- gate still stops when the kill switch is on or automation is off (D-029).
    IF EXISTS (SELECT 1 FROM control.flags WHERE (name = 'kill_switch' AND value = 'on')) THEN
        RAISE EXCEPTION 'publish refused: the kill switch is on';
    END IF;
    IF EXISTS (SELECT 1 FROM control.flags WHERE (name = 'automation' AND value = 'off')) THEN
        RAISE EXCEPTION 'publish refused: automation is off';
    END IF;
    SELECT status INTO v_state FROM staging.batch_state WHERE batch_id = p_batch_id FOR UPDATE;
    IF v_state IS DISTINCT FROM 'loaded' THEN
        RAISE EXCEPTION 'publish refused: batch % is %, not loaded', p_batch_id, coalesce(v_state, 'unknown');
    END IF;
    SELECT sha256 INTO v_sha FROM raw.file_receipts WHERE batch_id = p_batch_id;
    IF v_sha IS NULL THEN
        RAISE EXCEPTION 'publish refused: no receipt for batch %', p_batch_id;
    END IF;
    SELECT * INTO v_ver FROM control.verifications
        WHERE batch_id = p_batch_id AND NOT consumed ORDER BY verification_id DESC LIMIT 1;
    IF NOT FOUND OR NOT v_ver.passed THEN
        RAISE EXCEPTION 'publish refused: no passing verification for batch %', p_batch_id;
    END IF;
    IF v_ver.sha256 <> v_sha THEN
        RAISE EXCEPTION 'publish refused: the verification belongs to different bytes than the receipt';
    END IF;
    SELECT snapshot_id INTO v_snap FROM prod.snapshots
        WHERE batch_id = p_batch_id AND kind = 'publish' AND status = 'taken' ORDER BY taken_at DESC LIMIT 1;
    IF v_snap IS NULL THEN
        RAISE EXCEPTION 'publish refused: no snapshot was taken for batch %', p_batch_id;
    END IF;
    IF prod.staging_fingerprint(p_batch_id) <> v_ver.staging_fingerprint THEN
        RAISE EXCEPTION 'publish refused: staging for batch % changed after it was verified', p_batch_id;
    END IF;
    IF prod.staging_invalid_rows(p_batch_id) > 0 THEN
        RAISE EXCEPTION 'publish refused: batch % has rows that are not strictly valid', p_batch_id;
    END IF;

    -- recompute grain and conservation now, against what the verification recorded
    SELECT count(*), count(DISTINCT order_id), coalesce(sum(amount::numeric), 0)
      INTO v_rows, v_distinct, v_s_sum FROM staging.order_rows WHERE batch_id = p_batch_id;
    SELECT count(*), coalesce(sum(amount::numeric) FILTER (WHERE amount ~ '^-?[0-9]{1,12}(\.[0-9]{1,4})?$'), 0)
      INTO v_q_rows, v_q_sum FROM quarantine.order_rows WHERE batch_id = p_batch_id;
    IF v_rows + v_q_rows <> (v_ver.checks ->> 'raw_rows')::integer
       OR v_s_sum + v_q_sum <> (v_ver.checks ->> 'raw_sum')::numeric THEN
        RAISE EXCEPTION 'publish refused: rows or amounts of batch % no longer add up to the raw file', p_batch_id;
    END IF;
    IF v_rows = 0 THEN
        RAISE EXCEPTION 'publish refused: batch % has no rows', p_batch_id;
    END IF;
    IF v_distinct <> v_rows THEN
        RAISE EXCEPTION 'publish refused: batch % has duplicate order ids', p_batch_id;
    END IF;
    IF EXISTS (SELECT 1 FROM prod.batch_ledger WHERE batch_id = p_batch_id) THEN
        RAISE EXCEPTION 'publish refused: batch % is already published', p_batch_id;
    END IF;
    IF EXISTS (SELECT 1 FROM staging.order_rows s JOIN prod.orders o ON o.order_id = s.order_id
               WHERE s.batch_id = p_batch_id) THEN
        RAISE EXCEPTION 'publish refused: batch % has order ids that are already in prod.orders', p_batch_id;
    END IF;

    INSERT INTO prod.orders (order_id, customer_id, order_ts, amount, shipping_amount, discount_amount,
                             status, batch_id, channel)
        SELECT order_id, customer_id, order_ts::timestamptz, amount::numeric, shipping_amount::numeric,
               discount_amount::numeric, status, batch_id, nullif(btrim(channel), '')
        FROM staging.order_rows WHERE batch_id = p_batch_id ORDER BY row_num;

    SELECT array_agg(DISTINCT (order_ts::timestamptz AT TIME ZONE 'UTC')::date), array_agg(DISTINCT customer_id)
      INTO v_dates, v_custs FROM staging.order_rows WHERE batch_id = p_batch_id;

    INSERT INTO prod.daily_revenue (revenue_date, order_count, revenue, updated_at)
        SELECT (order_ts AT TIME ZONE 'UTC')::date, count(*), sum(amount), now()
        FROM prod.orders WHERE (order_ts AT TIME ZONE 'UTC')::date = ANY (v_dates) GROUP BY 1
        ON CONFLICT (revenue_date) DO UPDATE
            SET order_count = EXCLUDED.order_count, revenue = EXCLUDED.revenue, updated_at = now();
    INSERT INTO prod.customer_ltv (customer_id, order_count, lifetime_value, updated_at)
        SELECT customer_id, count(*), sum(amount), now() FROM prod.orders
        WHERE customer_id = ANY (v_custs) GROUP BY customer_id
        ON CONFLICT (customer_id) DO UPDATE
            SET order_count = EXCLUDED.order_count, lifetime_value = EXCLUDED.lifetime_value, updated_at = now();

    INSERT INTO prod.batch_ledger (batch_id, sha256, row_count, published_at, source)
        VALUES (p_batch_id, v_sha, v_rows, now(), 'publish');
    UPDATE staging.batch_state SET status = 'published', updated_at = now() WHERE batch_id = p_batch_id;
    UPDATE control.verifications SET consumed = true WHERE verification_id = v_ver.verification_id;
    UPDATE prod.snapshots SET status = 'consumed' WHERE snapshot_id = v_snap;
END
$fn$;

-- ---------------------------------------------------------------- restore_snapshot
CREATE FUNCTION prod.restore_snapshot(p_snapshot_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS
$fn$
DECLARE
    v_snap prod.snapshots%ROWTYPE;
BEGIN
    SELECT * INTO v_snap FROM prod.snapshots WHERE snapshot_id = p_snapshot_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'restore refused: no snapshot %', p_snapshot_id;
    END IF;
    IF v_snap.status = 'restored' THEN
        RAISE EXCEPTION 'restore refused: snapshot % was already restored', p_snapshot_id;
    END IF;
    IF v_snap.kind = 'publish' THEN
        DELETE FROM prod.orders WHERE batch_id = v_snap.batch_id;
        DELETE FROM prod.batch_ledger WHERE batch_id = v_snap.batch_id AND source = 'publish';
        UPDATE staging.batch_state SET status = 'loaded', updated_at = now()
            WHERE batch_id = v_snap.batch_id AND status = 'published';
    END IF;

    DELETE FROM prod.daily_revenue d USING prod.snapshot_daily_revenue s
        WHERE s.snapshot_id = p_snapshot_id AND s.revenue_date = d.revenue_date AND NOT s.existed;
    INSERT INTO prod.daily_revenue (revenue_date, order_count, revenue, updated_at)
        SELECT revenue_date, order_count, revenue, updated_at FROM prod.snapshot_daily_revenue
        WHERE snapshot_id = p_snapshot_id AND existed
        ON CONFLICT (revenue_date) DO UPDATE
            SET order_count = EXCLUDED.order_count, revenue = EXCLUDED.revenue, updated_at = EXCLUDED.updated_at;
    DELETE FROM prod.customer_ltv l USING prod.snapshot_customer_ltv s
        WHERE s.snapshot_id = p_snapshot_id AND s.customer_id = l.customer_id AND NOT s.existed;
    INSERT INTO prod.customer_ltv (customer_id, order_count, lifetime_value, updated_at)
        SELECT customer_id, order_count, lifetime_value, updated_at FROM prod.snapshot_customer_ltv
        WHERE snapshot_id = p_snapshot_id AND existed
        ON CONFLICT (customer_id) DO UPDATE
            SET order_count = EXCLUDED.order_count, lifetime_value = EXCLUDED.lifetime_value,
                updated_at = EXCLUDED.updated_at;
    UPDATE prod.snapshots SET status = 'restored' WHERE snapshot_id = p_snapshot_id;
END
$fn$;

-- ---------------------------------------------------------------- backfill_downstream
CREATE FUNCTION prod.backfill_downstream(p_table text, p_date date) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET timezone = 'UTC' AS
$fn$
DECLARE
    v_id    text;
    v_custs text[];
BEGIN
    IF p_table NOT IN ('daily_revenue', 'customer_ltv') THEN
        RAISE EXCEPTION 'backfill refused: % is not a downstream table', p_table;
    END IF;
    -- A closed day (more than 2 days before the newest published day, the same anchor the auditor uses) may be recomputed only
    -- by the control plane, which runs it after a human approval. session_user is the login, not the function owner (D-029).
    IF session_user NOT IN ('ns_control', 'ns_admin')
       AND p_date < (SELECT max(revenue_date) FROM prod.daily_revenue) - 2 THEN
        RAISE EXCEPTION 'backfill refused: % is a closed day; only the control plane, after an approval, may change it', p_date;
    END IF;
    v_id := 'snap_backfill_' || p_table || '_' || to_char(p_date, 'YYYYMMDD') || '_' ||
            (SELECT count(*) + 1 FROM prod.snapshots WHERE kind = 'backfill' AND table_name = p_table
                                                       AND revenue_date = p_date);
    INSERT INTO prod.snapshots (snapshot_id, kind, table_name, revenue_date) VALUES (v_id, 'backfill', p_table, p_date);
    SELECT array_agg(DISTINCT customer_id) INTO v_custs FROM prod.orders
        WHERE (order_ts AT TIME ZONE 'UTC')::date = p_date;
    IF p_table = 'daily_revenue' THEN
        INSERT INTO prod.snapshot_daily_revenue
            SELECT v_id, p_date, r.revenue_date IS NOT NULL, r.order_count, r.revenue, r.updated_at
            FROM (SELECT 1) x LEFT JOIN prod.daily_revenue r ON r.revenue_date = p_date;
        DELETE FROM prod.daily_revenue WHERE revenue_date = p_date;
        INSERT INTO prod.daily_revenue (revenue_date, order_count, revenue, updated_at)
            SELECT p_date, count(*), sum(amount), now() FROM prod.orders
            WHERE (order_ts AT TIME ZONE 'UTC')::date = p_date HAVING count(*) > 0;
    ELSE
        INSERT INTO prod.snapshot_customer_ltv
            SELECT v_id, c.customer_id, l.customer_id IS NOT NULL, l.order_count, l.lifetime_value, l.updated_at
            FROM unnest(coalesce(v_custs, ARRAY[]::text[])) AS c(customer_id)
            LEFT JOIN prod.customer_ltv l ON l.customer_id = c.customer_id;
        INSERT INTO prod.customer_ltv (customer_id, order_count, lifetime_value, updated_at)
            SELECT customer_id, count(*), sum(amount), now() FROM prod.orders
            WHERE customer_id = ANY (coalesce(v_custs, ARRAY[]::text[])) GROUP BY customer_id
            ON CONFLICT (customer_id) DO UPDATE
                SET order_count = EXCLUDED.order_count, lifetime_value = EXCLUDED.lifetime_value, updated_at = now();
    END IF;
    RETURN v_id;
END
$fn$;

-- ---------------------------------------------------------------- who may call what
-- Functions are closed to PUBLIC by default privileges (05_grants.sql); name each caller.
REVOKE ALL ON FUNCTION
    prod.staging_fingerprint(text),
    prod.staging_invalid_rows(text),
    prod.take_snapshot(text),
    prod.record_verification(text, integer, integer, numeric, jsonb),
    prod.publish_batch(text),
    prod.restore_snapshot(text),
    prod.backfill_downstream(text, date)
FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    prod.take_snapshot(text),
    prod.record_verification(text, integer, integer, numeric, jsonb),
    prod.publish_batch(text),
    prod.restore_snapshot(text),
    prod.backfill_downstream(text, date)
TO ns_agent;
-- Read-only: the soak re-reads a batch's staging fingerprint to prove nothing changed after verification.
GRANT EXECUTE ON FUNCTION prod.staging_fingerprint(text) TO ns_agent;
-- The control plane rolls back and runs approved backfills of closed periods. It never publishes.
GRANT EXECUTE ON FUNCTION prod.restore_snapshot(text), prod.backfill_downstream(text, date) TO ns_control;
