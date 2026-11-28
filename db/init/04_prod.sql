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
-- The functions that may change prod on the agent's behalf (prod.take_snapshot,
-- prod.record_verification, prod.publish_batch, prod.restore_snapshot, prod.backfill_downstream)
-- are SECURITY DEFINER: they run with their owner's rights, so the agent can call them without
-- holding any write privilege on prod. They are defined in 07_actions.sql, after the tables they
-- read (staging, quarantine, control.verifications) exist.
