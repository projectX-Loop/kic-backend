"""Run the local comparison, then grade the saved rankings in a separate process."""

import argparse
import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

from retrieval.experiments.operf import search
from retrieval.experiments.operf.evaluate import report

DATA = Path(__file__).with_name("data")


def verified(path, digest):
    content = path.read_bytes()
    if sha256(content).hexdigest() != digest:
        raise ValueError(f"고정 입력 해시 불일치 {path}")
    return json.loads(content)


def write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def write_log(path, records):
    with path.open("x", encoding="utf-8") as stream:
        for record in records:
            print(json.dumps(record, ensure_ascii=False, allow_nan=False), file=stream)


def isolation(before, after, probe, control):
    checks = {}
    control_key = (control["file_id"], control["rows"][0]["row_id"])
    for method in search.METHODS:
        original, repeated, positive = before[method], after[method], probe[method]
        results = (original, repeated, positive)
        errors = [r for r in results if r["status"] != "ok"]
        if errors:
            checks[method] = next((r for r in errors if r["status"] == "failed"), errors[0])
        elif [(hit["file_id"], hit["row_id"]) for hit in positive["hits"]] != [control_key]:
            checks[method] = {"status": "failed", "reason": "다른 판본의 대조 행 조회 실패"}
        elif original["hits"] != repeated["hits"]:
            checks[method] = {"status": "failed", "reason": "타 판본 추가 후 후보 또는 순위 변경"}
        else:
            checks[method] = {"status": "ok"}
    return checks


def experiment(conn, primary, control, queries, out, manifest):
    conn.execute((search.SQL / "setup.sql").read_text())
    probe_text = control["rows"][0]["cells"][1]
    vectors, reason = search.embeddings(
        conn, (primary, control), [*queries.values(), probe_text], manifest
    )
    manifest["postgres"] = conn.info.server_version
    manifest["vector_unavailable"] = reason
    write_json(out / "manifest.json", manifest)

    search.insert_rows(conn, primary, vectors)
    baseline = []
    for query_id, text in queries.items():
        results = search.compare(conn, primary, text, vectors, reason)
        baseline.append({"query_id": query_id, "query": text, "results": results})
    write_log(out / "search.jsonl", baseline)

    search.insert_rows(conn, control, vectors)
    probe = search.compare(conn, control, probe_text, vectors, reason)
    checks = []
    for record in baseline:
        repeated = search.compare(conn, primary, record["query"], vectors, reason)
        checks.append(
            {
                "query_id": record["query_id"],
                "repeated": repeated,
                "checks": isolation(record["results"], repeated, probe, control),
            }
        )
    write_log(out / "isolation.jsonl", [{"probe": probe, "query": probe_text}, *checks])


def run(args):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    hashes = json.loads((DATA / "checksums.json").read_text())
    primary = verified(args.rows, hashes["rows.json"])
    control = verified(args.isolation_rows, hashes["isolation_rows.json"])
    queries = verified(args.queries, hashes["queries.json"])
    options = conninfo_to_dict(os.environ.get("RETRIEVAL_DSN", ""))
    if options.get("host") not in ("127.0.0.1", "localhost") or "service" in options:
        raise ValueError("RETRIEVAL_DSN에는 로컬 실험용 DB를 지정하세요")
    documents = []
    for document in (primary, control):
        metadata = document.copy()
        metadata["count"] = len(metadata.pop("rows"))
        documents.append(metadata)
    manifest = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "command": sys.argv,
        "sha256": hashes,
        "documents": documents,
        "python": sys.version.split()[0],
        "psycopg": psycopg.__version__,
        "fts": "simple / plainto_tsquery / ts_rank_cd DESC",
        "vector": "cosine distance ASC",
        "model": search.MODEL,
        "digest": search.DIGEST,
        "dimensions": search.DIMENSIONS,
        "encoding": "header and raw cell pairs in PDF order, unmodified queries, no truncation",
        "rrf_k": search.RRF_K,
        "tie_break": "row_id ASC",
        "top_k": args.top_k,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        raise ValueError("새 실행에는 빈 출력 디렉터리가 필요합니다")
    options.update(hostaddr="127.0.0.1", connect_timeout=5)
    try:
        with psycopg.connect(**options, autocommit=True) as conn:
            experiment(conn, primary, control, queries, args.out, manifest)
    except psycopg.Error as exc:
        write_json(args.out / "failure.json", {"error": str(exc)})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("search")
    run_parser.add_argument("--rows", type=Path, default=DATA / "rows.json")
    run_parser.add_argument("--isolation-rows", type=Path, default=DATA / "isolation_rows.json")
    run_parser.add_argument("--queries", type=Path, default=DATA / "queries.json")
    run_parser.add_argument("--top-k", type=int, choices=[search.TOP_K], default=search.TOP_K)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("--expected", type=Path, default=DATA / "expected.json")
    for command in (run_parser, evaluate):
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "search":
        run(args)
    else:
        manifest = json.loads((args.out / "manifest.json").read_text())
        expected = verified(args.expected, manifest["sha256"]["expected.json"])
        if not report(args.out, manifest, expected):
            raise SystemExit("비교 미완료. comparison.md에서 실패·미실행 사유를 확인하세요.")


if __name__ == "__main__":
    main()
