-- 04_prod.sql: the production tables (CLAUDE.md section 6) and the only two functions that may
-- change them on the agent's behalf. Structure only; seed data comes with `nightshift seed`.

CREATE TABLE prod.customers (
    customer_id text        PRIMARY KEY,
    name        text        NOT NULL,
    email       text,
    created_at  timestamptz NOT NULL
);

CREATE TABLE prod.orders (
    order_id        text          PRIMARY KEY,
    customer_id     text          NOT NULL REFERENCES prod.customers (customer_id),
    order_ts        timestamptz   NOT NULL,
    amount          numeric(12,2) NOT NULL,
    shipping_amount numeric(12,2) NOT NULL DEFAULT 0,
    discount_amount numeric(12,2) NOT NULL DEFAULT 0,
    status          text          NOT NULL,
    batch_id        text          NOT NULL,
    -- Contracted additive column: upstream may add it at any time (meta.catalog.is_optional).
    channel         text
);

-- criticality: critical, owner: finance
CREATE TABLE prod.daily_revenue (
    revenue_date date          PRIMARY KEY,
    order_count  integer       NOT NULL,
    revenue      numeric(14,2) NOT NULL,
    updated_at   timestamptz   NOT NULL DEFAULT now()
);

-- criticality: normal, owner: growth
CREATE TABLE prod.customer_ltv (
    customer_id    text          PRIMARY KEY REFERENCES prod.customers (customer_id),
    order_count    integer       NOT NULL,
    lifetime_value numeric(14,2) NOT NULL,
    updated_at     timestamptz   NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- the only write path
-- SECURITY DEFINER: runs with its owner's rights, so the agent can call it without holding
-- any write privilege on prod. search_path is pinned so a caller cannot shadow a name.
--
-- Both functions refuse everything for now. publish_batch will refuse unless a passing
-- verification row exists for the batch and a snapshot was taken, then publish atomically.
-- Until those tables exist, "refuse" is the only safe behaviour.
CREATE FUNCTION prod.publish_batch(batch_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
$$
BEGIN
    RAISE EXCEPTION 'prod.publish_batch is disabled: no verification or snapshot tables exist yet'
        USING ERRCODE = 'feature_not_supported';
END
$$;

CREATE FUNCTION prod.restore_snapshot(snapshot_id text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS
$$
BEGIN
    RAISE EXCEPTION 'prod.restore_snapshot is disabled: no snapshot tables exist yet'
        USING ERRCODE = 'feature_not_supported';
END
$$;

-- Functions are executable by PUBLIC unless revoked. Name the callers explicitly.
REVOKE ALL ON FUNCTION prod.publish_batch(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION prod.restore_snapshot(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION prod.publish_batch(text) TO ns_agent;
GRANT EXECUTE ON FUNCTION prod.restore_snapshot(text) TO ns_agent;
-- Rolling back an approved tier 3 action is run by the control plane.
GRANT EXECUTE ON FUNCTION prod.restore_snapshot(text) TO ns_control;
