"""Rank whole OPERF rows within a single document edition."""

import json
import math
from collections import Counter
from pathlib import Path
from urllib.request import Request, urlopen

SQL = Path(__file__).with_name("sql")
FTS = (SQL / "search.sql").read_text()
VECTOR = (SQL / "vector.sql").read_text()
METHODS = ("fts", "vector", "rrf")
TOP_K = 3
RRF_K = 60
MODEL = "all-minilm:22m"
DIGEST = "1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef"
DIMENSIONS = 384


def row_text(document, row):
    return " | ".join(
        f"{header} {value}" for header, value in zip(document["columns"], row["cells"], strict=True)
    )


def ollama(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(
        f"http://127.0.0.1:11434/api/{path}", data=data, headers={"Content-Type": "application/json"}
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def embeddings(conn, documents, query_texts, settings):
    version = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    settings["pgvector"] = version[0] if version else None
    if not version:
        return {}, "pgvector 확장 미설치"
    try:
        settings["ollama"] = ollama("version")["version"]
        models = {model["name"]: model["digest"] for model in ollama("tags")["models"]}
        if models.get(MODEL) != DIGEST:
            return {}, f"{MODEL} 미설치 또는 모델 해시 불일치"
        texts = [row_text(doc, row) for doc in documents for row in doc["rows"]]
        texts.extend(query_texts)
        texts = list(dict.fromkeys(texts))
        vectors = ollama("embed", {"model": MODEL, "input": texts, "truncate": False})["embeddings"]
        if len(vectors) != len(texts) or any(
            len(v) != DIMENSIONS or not all(map(math.isfinite, v)) or not any(v) for v in vectors
        ):
            return {}, "임베딩 개수, 차원 또는 값 오류"
        # Ollama can encode a zero as an integer. Psycopg needs homogeneous arrays.
        by_text = {text: list(map(float, v)) for text, v in zip(texts, vectors, strict=True)}
        return by_text, None
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return {}, f"임베딩 준비 실패 {exc}"


def insert_rows(conn, document, vectors):
    with conn.cursor() as cursor:
        rows = []
        for row in document["rows"]:
            text = row_text(document, row)
            rows.append((document["file_id"], row["row_id"], text, vectors.get(text)))
        cursor.executemany(
            "INSERT INTO pg_temp.operf_rows (file_id, row_id, search_text, embedding) "
            "VALUES (%s, %s, %s, %s)", rows
        )


def ranked(hits, metric):
    counts = Counter(hit[metric] for hit in hits)
    for rank, hit in enumerate(hits, 1):
        hit.update(rank=rank, tied=counts[hit[metric]] > 1)
    return {"status": "ok", "hits": hits, "top3": [h["row_id"] for h in hits[:TOP_K]]}


def retrieve(conn, document, method, query):
    import psycopg

    lexical = method == "fts"
    params = {"file_id": document["file_id"], "query": query if lexical else json.dumps(query)}
    metric = "score" if lexical else "distance"
    rows = {row["row_id"]: row for row in document["rows"]}
    hits = []
    try:
        results = conn.execute(FTS if lexical else VECTOR, params).fetchall()
        for file_id, row_id, value in results:
            if file_id != document["file_id"] or row_id not in rows:
                raise ValueError(f"판본 범위 이탈 {file_id}/{row_id}")
            if value is None or not math.isfinite(value):
                raise ValueError(f"유효하지 않은 {metric} {row_id}")
            row = rows[row_id]
            hits.append(
                {
                    "file_id": file_id,
                    "row_id": row_id,
                    "fund": row["cells"][1],
                    "page": document["page"],
                    "table": document["table"],
                    "row": row["row"],
                    "columns": document["columns"],
                    metric: value,
                }
            )
        if not lexical and len(hits) != len(rows):
            raise ValueError("판본 내 벡터 후보 누락")
    except (psycopg.Error, ValueError) as exc:
        return {"status": "failed", "reason": str(exc)}
    return ranked(hits, metric)


def fuse(fts, vector):
    for result in (fts, vector):
        if result["status"] != "ok":
            return {"status": "skipped", "reason": result["reason"]}
    # Full exact vector ranking includes every row, even when FTS has no matches.
    lexical_ranks = {(h["file_id"], h["row_id"]): h["rank"] for h in fts["hits"]}
    hits = []
    for hit in vector["hits"]:
        lexical_rank = lexical_ranks.get((hit["file_id"], hit["row_id"]))
        score = 1 / (RRF_K + hit["rank"])
        if lexical_rank is not None:
            score += 1 / (RRF_K + lexical_rank)
        hits.append(
            {**hit, "fts_rank": lexical_rank, "vector_rank": hit["rank"], "score": score}
        )
    hits.sort(key=lambda hit: (-hit["score"], hit["row_id"]))
    return ranked(hits, "score")


def compare(conn, document, query, vectors, unavailable):
    fts = retrieve(conn, document, "fts", query)
    if unavailable:
        vector = {"status": "skipped", "reason": unavailable}
    else:
        vector = retrieve(conn, document, "vector", vectors[query])
    return {"fts": fts, "vector": vector, "rrf": fuse(fts, vector)}
