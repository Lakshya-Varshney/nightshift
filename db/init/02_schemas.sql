-- 02_schemas.sql: the six schemas of the Write-Audit-Publish pipeline (CLAUDE.md section 4).
--
--   raw         what was loaded from each landed file, append-only
--   staging     derived copies the agent repairs and audits
--   quarantine  rows that failed the audit gate, with a reason
--   prod        what downstream consumers read; changed only through prod.publish_batch()
--   meta        catalog, lineage, baselines, criticality, owners (edited by humans only)
--   control     trace, journal, flags, kill signals, approvals

CREATE SCHEMA raw;
CREATE SCHEMA staging;
CREATE SCHEMA quarantine;
CREATE SCHEMA prod;
CREATE SCHEMA meta;
CREATE SCHEMA control;

-- The default public schema is not used. Removing PUBLIC's access means a role sees only what
-- 05_grants.sql gives it.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
