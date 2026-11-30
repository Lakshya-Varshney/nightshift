-- 09_contract.sql: how a person turns an escalated rename into a contracted one (D-032).
--
-- meta.column_aliases is the list of renames the upstream team agreed in advance, and it is the ONLY thing that lets the fast
-- path map a renamed column without the model. The agent reads it and can never write it. This function is the one way a
-- row gets in, and only the control plane (a person at the keyboard) may call it. It is SECURITY DEFINER with a pinned
-- search_path and it checks the evidence itself, because the alias is a word that came out of a file an outsider wrote:
--
--   * the caller must be ns_control (session_user), not a role that merely inherited the right;
--   * both names are catalog-style identifiers; the canonical name is a column of the feed's catalog entry; the alias is not;
--   * the alias must be, character for character, one of the header names in the raw file of that batch (read from the
--     immutable receipt), and that header must have been loaded as an unknown column (col_N) of the batch;
--   * the canonical column must be absent from that file, and the auditor must have raised BOTH findings for this batch:
--     schema_unknown_column on that col_N and schema_missing_column on the canonical column.
--
-- Nothing a notice, a model or an agent says can satisfy those checks. Honest limit: "the upstream team agreed" is the
-- person's statement, recorded with their name in the row and in the trace; the function cannot know it is true.

CREATE FUNCTION control.add_column_alias(
    p_batch     text,
    p_alias     text,
    p_canonical text,
    p_by        text,
    p_note      text DEFAULT ''
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $fn$
DECLARE
    v_table  constant text := 'orders';
    v_schema constant text := 'prod';
    v_text   text;
    v_names  text[];
    v_pos    integer;
BEGIN
    IF session_user <> 'ns_control' THEN
        RAISE EXCEPTION 'only the control plane may change the column contract' USING ERRCODE = '42501';
    END IF;
    IF p_alias !~ '^[a-z_][a-z0-9_]{0,62}$' OR p_canonical !~ '^[a-z_][a-z0-9_]{0,62}$' THEN
        RAISE EXCEPTION 'the alias and the canonical name must be identifiers (lower case letters, digits, underscore)';
    END IF;
    IF p_alias = p_canonical THEN
        RAISE EXCEPTION 'an alias cannot rename a column to itself';
    END IF;
    IF coalesce(btrim(p_by), '') = '' OR char_length(p_by) > 80 THEN
        RAISE EXCEPTION 'say who approved this (1 to 80 characters)';
    END IF;
    IF char_length(coalesce(p_note, '')) > 200 THEN
        RAISE EXCEPTION 'the note may be at most 200 characters';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM meta.catalog WHERE schema_name = v_schema AND table_name = v_table AND column_name = p_canonical
    ) THEN
        RAISE EXCEPTION '% is not a column of the feed catalog', p_canonical;
    END IF;
    IF EXISTS (
        SELECT 1 FROM meta.catalog WHERE schema_name = v_schema AND table_name = v_table AND column_name = p_alias
    ) THEN
        RAISE EXCEPTION '% is already a catalog column, not a rename', p_alias;
    END IF;

    SELECT convert_from(content, 'UTF8') INTO v_text FROM raw.file_receipts WHERE batch_id = p_batch;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no receipt for batch %', p_batch;
    END IF;
    v_names := string_to_array(
        replace(split_part(replace(v_text, E'\r', ''), E'\n', 1), E'﻿', ''), ','
    );
    v_pos := array_position(v_names, p_alias);
    IF v_pos IS NULL THEN
        RAISE EXCEPTION 'the alias is not a header name of the file for batch %', p_batch;
    END IF;
    IF p_canonical = ANY (v_names) THEN
        RAISE EXCEPTION 'the file already has a % column, so this is not a rename of it', p_canonical;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM staging.order_rows WHERE batch_id = p_batch AND jsonb_exists(extra, 'col_' || v_pos)
    ) THEN
        RAISE EXCEPTION 'that header was not loaded as an unknown column of the batch';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM staging.findings
        WHERE batch_id = p_batch AND check_name = 'schema_unknown_column' AND column_name = 'col_' || v_pos
    ) OR NOT EXISTS (
        SELECT 1 FROM staging.findings
        WHERE batch_id = p_batch AND check_name = 'schema_missing_column' AND column_name = p_canonical
    ) THEN
        RAISE EXCEPTION 'the auditor did not find this rename (an unknown column and a missing % column) in batch %',
            p_canonical, p_batch;
    END IF;

    INSERT INTO meta.column_aliases (table_name, alias, canonical, agreed_on, note)
    VALUES (
        v_table, p_alias, p_canonical, (now() AT TIME ZONE 'utc')::date,
        format('approved by %s from batch %s%s', btrim(p_by), p_batch,
               CASE WHEN coalesce(p_note, '') = '' THEN '' ELSE ': ' || p_note END)
    );
    RETURN p_alias;
END
$fn$;

ALTER FUNCTION control.add_column_alias(text, text, text, text, text) OWNER TO ns_admin;
REVOKE ALL ON FUNCTION control.add_column_alias(text, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION control.add_column_alias(text, text, text, text, text) TO ns_control;
