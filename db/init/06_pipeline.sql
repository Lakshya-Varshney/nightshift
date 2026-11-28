-- 06_pipeline.sql: the ShopSmart pipeline's catalog, baselines, receipts and working tables
-- (CLAUDE.md sections 4 and 6). Numbered after 05_grants.sql on purpose: the ALTER DEFAULT
-- PRIVILEGES there then give every table below the right access without naming it, so a new
-- table cannot silently become writable by the agent.
--
--   meta      catalog, lineage, aliases, baselines. Edited by humans and by `nightshift seed`.
--   raw       the evidence: every landed file byte for byte, and the rows loaded from it.
--             Agent access is SELECT and INSERT only (golden rule 11).
--   staging   the working copy the agent audits and repairs, and the findings it computed.
--   prod      the publication ledger, next to the tables from 04_prod.sql.

-- ---------------------------------------------------------------- meta
CREATE TABLE meta.table_info (
    schema_name text NOT NULL,
    table_name  text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('source', 'table')),
    criticality text NOT NULL CHECK (criticality IN ('critical', 'normal', 'low')),
    owner       text NOT NULL,
    description text NOT NULL DEFAULT '',
    PRIMARY KEY (schema_name, table_name)
);

-- One row per column. For the landing feed the table is 'orders' in schema 'prod' and the
-- columns are the file's columns (batch_id is added by the pipeline, not by the file).
CREATE TABLE meta.catalog (
    schema_name    text    NOT NULL,
    table_name     text    NOT NULL,
    column_name    text    NOT NULL CHECK (column_name ~ '^[a-z_][a-z0-9_]{0,62}$'),
    ordinal        integer NOT NULL,
    data_type      text    NOT NULL CHECK (data_type IN ('text', 'timestamp', 'numeric', 'integer', 'date')),
    is_nullable    boolean NOT NULL,
    is_key         boolean NOT NULL DEFAULT false,
    -- A column upstream may add without telling anyone: the loader accepts it, the auditor
    -- does not call its absence or presence a schema change.
    is_optional    boolean NOT NULL DEFAULT false,
    -- A closed set of values, or NULL. Used by the auditor for enum-like columns.
    allowed_values text[],
    PRIMARY KEY (schema_name, table_name, column_name)
);

CREATE TABLE meta.lineage (
    upstream_schema   text NOT NULL,
    upstream_table    text NOT NULL,
    downstream_schema text NOT NULL,
    downstream_table  text NOT NULL,
    PRIMARY KEY (upstream_schema, upstream_table, downstream_schema, downstream_table)
);

-- Column renames the upstream team agreed in advance. Only these are fast-path repairs.
CREATE TABLE meta.column_aliases (
    table_name text NOT NULL,
    alias      text NOT NULL CHECK (alias ~ '^[a-z_][a-z0-9_]{0,62}$'),
    canonical  text NOT NULL CHECK (canonical ~ '^[a-z_][a-z0-9_]{0,62}$'),
    agreed_on  date NOT NULL,
    note       text NOT NULL DEFAULT '',
    PRIMARY KEY (table_name, alias)
);

-- Seasonal baselines. hour_of_week is 0..167 with Monday 00:00 UTC = 0, or -1 for "all hours
-- pooled" (used where one hour of the week has too few rows to trust, such as value ranges).
-- column_name is '' for batch-level metrics. Updated only from batches published clean.
CREATE TABLE meta.baselines (
    table_name   text         NOT NULL,
    hour_of_week smallint     NOT NULL CHECK (hour_of_week BETWEEN -1 AND 167),
    column_name  text         NOT NULL DEFAULT '',
    metric       text         NOT NULL CHECK (metric ~ '^[a-z_][a-z0-9_]{0,62}$'),
    value        numeric      NOT NULL,
    samples      integer      NOT NULL CHECK (samples > 0),
    updated_at   timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (table_name, hour_of_week, column_name, metric)
);

-- ---------------------------------------------------------------- raw
-- One receipt per landed file: the exact bytes and their SHA-256. The database refuses a
-- receipt whose hash or size does not match its bytes. Receipts are never updated or deleted
-- by the agent. batch_id is the file stem, with _r2, _r3 ... if the same name lands again
-- with different bytes.
CREATE TABLE raw.file_receipts (
    batch_id    text        PRIMARY KEY CHECK (batch_id ~ '^[a-z_][a-z0-9_]{0,62}$'),
    file_name   text        NOT NULL,
    sha256      text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes  integer     NOT NULL,
    received_at timestamptz NOT NULL,
    source      text        NOT NULL CHECK (source IN ('seed', 'landing')),
    content     bytea       NOT NULL,
    CHECK (size_bytes = octet_length(content)),
    CHECK (sha256 = encode(sha256(content), 'hex'))
);
CREATE INDEX file_receipts_sha256 ON raw.file_receipts (sha256);

-- Rows exactly as loaded, every value text. A header that is a catalog column name loads into
-- that column; any other header loads into extra under the key col_N (N = its 1-based position
-- in the file), so no file text ever becomes an identifier. Loaded by header name, never by
-- position.
CREATE TABLE raw.order_rows (
    batch_id        text    NOT NULL REFERENCES raw.file_receipts (batch_id),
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
    PRIMARY KEY (batch_id, row_num)
);

-- ---------------------------------------------------------------- staging
-- Working copy of raw.order_rows. The agent repairs and audits this, never raw or prod.
CREATE TABLE staging.order_rows (
    batch_id        text    NOT NULL REFERENCES raw.file_receipts (batch_id),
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
    PRIMARY KEY (batch_id, row_num)
);

-- What intake decided about each file. header_roles maps col_N to what the header was, for
-- example {"col_2": {"role": "alias", "canonical": "customer_id"}} or {"role": "unknown"}.
-- It never holds the header text itself.
CREATE TABLE staging.batch_state (
    batch_id     text        PRIMARY KEY REFERENCES raw.file_receipts (batch_id),
    status       text        NOT NULL CHECK (status IN ('loaded', 'held_at_intake', 'held', 'published')),
    issues       text[]      NOT NULL DEFAULT '{}',
    data_rows    integer,
    header_roles jsonb       NOT NULL DEFAULT '{}',
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- Audit results. The auditor computes both tables; the model never writes them. An action
-- refers to a row set only by finding_id.
CREATE TABLE staging.findings (
    finding_id  text        PRIMARY KEY CHECK (finding_id ~ '^[A-Za-z0-9_.:-]{1,80}$'),
    -- No foreign key: a batch that never arrived has no receipt, and batch_overdue is about that.
    batch_id    text        NOT NULL,
    check_name  text        NOT NULL CHECK (check_name ~ '^[a-z_][a-z0-9_]{0,62}$'),
    column_name text        CHECK (column_name ~ '^[a-z_][a-z0-9_]{0,62}$'),
    severity    text        NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
    metrics     jsonb       NOT NULL DEFAULT '{}',
    row_count   integer     NOT NULL CHECK (row_count >= 0),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE staging.finding_rows (
    finding_id text    NOT NULL REFERENCES staging.findings (finding_id) ON DELETE CASCADE,
    row_num    integer NOT NULL,
    PRIMARY KEY (finding_id, row_num)
);

-- ---------------------------------------------------------------- prod
-- Which batches were published, and the SHA-256 of the file each came from. Written by seed
-- and (later) by prod.publish_batch only. The agent can read it: it is how a re-uploaded file
-- is recognised.
CREATE TABLE prod.batch_ledger (
    batch_id     text        PRIMARY KEY,
    sha256       text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    row_count    integer     NOT NULL,
    published_at timestamptz NOT NULL,
    source       text        NOT NULL CHECK (source IN ('seed', 'publish'))
);
CREATE INDEX batch_ledger_sha256 ON prod.batch_ledger (sha256);
