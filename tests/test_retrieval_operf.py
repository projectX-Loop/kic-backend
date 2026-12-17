"""Synthetic ranking checks and an opt-in run with the real OPERF excerpts."""

import json
import os
import sys

import pytest

from retrieval.experiments.operf import run, search
from retrieval.experiments.operf.evaluate import correct_rank, summarize


def synthetic_ranking(*ids):
    hits = [
        {"file_id": "synthetic", "row_id": row_id, "distance": index}
        for index, row_id in enumerate(ids)
    ]
    return search.ranked(hits, "distance")


def test_rrf_uses_full_lists_and_breaks_ties_by_row_id():
    lexical = synthetic_ranking("b", "a", "c", "d")
    vector = synthetic_ranking("a", "b", "d", "e", "c")
    combined = search.fuse(lexical, vector)
    assert combined["top3"] == ["a", "b", "d"]
    first, second, third = combined["hits"][:3]
    assert first["score"] == second["score"] == 1 / 61 + 1 / 62
    assert first["tied"] and second["tied"]
    assert (third["fts_rank"], third["vector_rank"]) == (4, 3)
    assert combined["hits"][-1]["score"] == 1 / 64


def test_empty_matches_and_unavailable_search_are_distinct():
    empty = synthetic_ranking()
    vector = synthetic_ranking("a")
    assert search.fuse(empty, vector)["top3"] == ["a"]
    skipped = {"status": "skipped", "reason": "synthetic unavailable"}
    assert search.fuse(empty, skipped) == skipped
    failure = {"status": "failed", "reason": "synthetic failure"}
    assert search.fuse(failure, vector)["status"] == "skipped"


def test_grade_requires_same_edition_row_and_column_even_outside_top_three():
    expected = {"file_id": "synthetic", "page": 1, "table": "Synthetic table"}
    answer = {"row_id": "d", "row": 4, "column": 2, "header": "Partnership"}
    result = synthetic_ranking("a", "b", "c", "d")
    for hit in result["hits"]:
        hit.update(expected, row=hit["rank"], columns=["Vintage", "Partnership"])
    assert summarize(result, expected, answer) == ("1 → 2 → 3 (4위)", False)
    assert correct_rank(result["hits"], expected, {**answer, "column": 1}) is None
    assert correct_rank(result["hits"], {**expected, "file_id": "other"}, answer) is None


def test_isolation_rejects_same_row_id_from_wrong_edition():
    primary = {method: synthetic_ranking("a") for method in search.METHODS}
    control = {"file_id": "other", "rows": [{"row_id": "a"}]}
    checks = run.isolation(primary, primary, primary, control)
    assert all(check["status"] == "failed" for check in checks.values())


def test_frozen_queries_and_answers(tmp_path):
    hashes = json.loads((run.DATA / "checksums.json").read_text())
    queries = run.verified(run.DATA / "queries.json", hashes["queries.json"])
    expected = run.verified(run.DATA / "expected.json", hashes["expected.json"])
    assert 3 <= len(queries) <= 5
    assert queries.keys() == expected["answers"].keys()
    changed = tmp_path / "changed.json"
    changed.write_text("{}")
    with pytest.raises(ValueError, match="해시"):
        run.verified(changed, hashes["expected.json"])


@pytest.mark.skipif(not os.getenv("RETRIEVAL_DSN"), reason="Requires local OPERF DB and prepared data")
def test_local_operf_search_and_isolation(tmp_path, monkeypatch):
    pytest.importorskip("psycopg")
    monkeypatch.setattr(sys, "argv", ["run.py", "search", "--out", str(tmp_path)])
    run.main()
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    records = [json.loads(line) for line in (tmp_path / "search.jsonl").read_text().splitlines()]
    primary = manifest["documents"][0]
    assert len(records) == 5
    for record in records:
        results = record["results"]
        assert results["fts"]["status"] == "ok"
        for method, result in results.items():
            if method != "fts" and manifest["vector_unavailable"]:
                assert result["status"] == "skipped"
                continue
            assert result["status"] == "ok"
            assert len(result["top3"]) == min(3, len(result["hits"]))
            assert all(hit["file_id"] == primary["file_id"] for hit in result["hits"])
            if method != "fts":
                assert len(result["hits"]) == primary["count"]
    assert records[0]["results"]["fts"]["hits"][0]["tied"]
    assert records[3]["results"]["fts"]["hits"] == []
    monkeypatch.setattr(sys, "argv", ["run.py", "evaluate", "--out", str(tmp_path)])
    if manifest["vector_unavailable"]:
        with pytest.raises(SystemExit, match="비교 미완료"):
            run.main()
        assert "미실행" in (tmp_path / "comparison.md").read_text()
    else:
        run.main()
        assert "판본 격리 통과" in (tmp_path / "comparison.md").read_text()
