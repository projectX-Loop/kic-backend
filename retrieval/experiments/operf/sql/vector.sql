SELECT file_id, row_id, embedding::vector <=> %(query)s::vector AS distance
FROM pg_temp.operf_rows
WHERE file_id = %(file_id)s
ORDER BY distance, row_id;
