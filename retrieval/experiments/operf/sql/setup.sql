-- Connection-local rows. Plain PostgreSQL can run the lexical experiment alone.
CREATE TEMP TABLE operf_rows (
    file_id text NOT NULL,
    row_id text COLLATE "C" NOT NULL,
    search_text text NOT NULL,
    embedding real[],
    PRIMARY KEY (file_id, row_id)
);
