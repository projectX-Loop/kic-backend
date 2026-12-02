-- PostgreSQL 16. Apply once to a new KIC database in one transaction.
CREATE SCHEMA kic;

CREATE TABLE kic.input_file (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_key text NOT NULL CHECK (
        length(series_key) BETWEEN 1 AND 128
        AND series_key !~ '^[[:space:]]|[[:space:]]$'
    ),
    as_of_date date,
    sha256 text NOT NULL,
    content bytea NOT NULL CHECK (octet_length(content) > 0),
    supersedes_file_id bigint CHECK (supersedes_file_id < id),
    UNIQUE (series_key, sha256),
    UNIQUE (series_key, id),
    UNIQUE (id, supersedes_file_id),
    FOREIGN KEY (series_key, supersedes_file_id) REFERENCES kic.input_file (series_key, id),
    CHECK (sha256 = encode(sha256(content), 'hex'))
);

CREATE TABLE kic.source_block (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id bigint NOT NULL REFERENCES kic.input_file,
    page integer NOT NULL CHECK (page >= 1),
    locator text NOT NULL CHECK (btrim(locator) <> ''),
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    raw_text text NOT NULL,
    UNIQUE (file_id, page, locator),
    UNIQUE (file_id, id)
);

CREATE FUNCTION kic.preserve_input_file() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'document editions cannot be deleted' USING ERRCODE = '23514';
    END IF;

    IF ROW(NEW.id, NEW.series_key, NEW.sha256, NEW.content, NEW.supersedes_file_id)
        IS DISTINCT FROM ROW(OLD.id, OLD.series_key, OLD.sha256, OLD.content, OLD.supersedes_file_id)
        OR (OLD.as_of_date IS NOT NULL AND NEW.as_of_date IS DISTINCT FROM OLD.as_of_date)
    THEN
        RAISE EXCEPTION 'document edition is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER preserve_input_file
    BEFORE UPDATE OR DELETE ON kic.input_file
    FOR EACH ROW EXECUTE FUNCTION kic.preserve_input_file();

CREATE FUNCTION kic.preserve_source_block() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'source evidence is immutable' USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER preserve_source_block
    BEFORE UPDATE OR DELETE ON kic.source_block
    FOR EACH ROW EXECUTE FUNCTION kic.preserve_source_block();
