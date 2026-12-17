SELECT file_id, row_id, ts_rank_cd(document, query) AS score
FROM (
    SELECT file_id, row_id, to_tsvector('simple', search_text) AS document
    FROM pg_temp.operf_rows
    WHERE file_id = %(file_id)s
) AS scoped
CROSS JOIN plainto_tsquery('simple', %(query)s) AS query
WHERE document @@ query
ORDER BY score DESC, row_id;
