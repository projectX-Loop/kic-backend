"""Evaluate saved rankings against the preselected PDF cells, offline."""

import json

from retrieval.experiments.operf.search import METHODS, TOP_K

LABELS = {"fts": "전문", "vector": "pgvector", "rrf": "RRF"}
STATUS = {"ok": "통과", "skipped": "미실행", "failed": "실패"}


def correct_rank(hits, expected, answer):
    for hit in hits:
        if (
            all(hit[key] == expected[key] for key in ("file_id", "page", "table"))
            and hit["row_id"] == answer["row_id"]
            and hit["row"] == answer["row"]
            and hit["columns"][answer["column"] - 1] == answer["header"]
        ):
            return hit["rank"]
    return None


def summarize(result, expected, answer):
    if result["status"] != "ok":
        return STATUS[result["status"]], False
    hits = result["hits"]
    rank = correct_rank(hits, expected, answer)
    top = []
    for hit in hits[:TOP_K]:
        row = str(hit["row"])
        if hit["rank"] == rank:
            row = f"**{row}**"
        top.append(row + ("†" if hit["tied"] else ""))
    order = " → ".join(top) or "빈 결과"
    position = f"{rank}위" if rank else "미검색"
    return f"{order} ({position})", rank is not None and rank <= TOP_K


def report(out, manifest, expected):
    records = [json.loads(line) for line in (out / "search.jsonl").read_text().splitlines()]
    _, *checks = [json.loads(line) for line in (out / "isolation.jsonl").read_text().splitlines()]
    ids = list(expected["answers"])
    if [r["query_id"] for r in records] != ids or [c["query_id"] for c in checks] != ids:
        raise ValueError("검색·판본 검사·정답의 질의 목록 불일치")
    primary, control = manifest["documents"]
    lines = [
        "# OPERF 펀드 행 검색 비교", "",
        f'[{primary["file_id"]}]({primary["url"]}#page=1) · {primary["table"]} 1쪽 · '
        f'{primary["count"]}개 펀드 · 질의 {len(records)}개 · {manifest["model"]}', "",
        "숫자는 상위 3개 행 번호, 괄호는 정답의 전체 순위다. **굵은 행**은 기대 셀을 포함한다. "
        "†는 점수 또는 거리가 같아 행 ID 순으로 정렬한 후보를 뜻한다.", "",
        "| 질의 | 기대 위치 | 전문 검색 | pgvector | RRF |",
        "| --- | --- | --- | --- | --- |",
    ]
    totals = dict.fromkeys(METHODS, 0)
    passed = dict.fromkeys(METHODS, 0)
    issues = set()
    for record, check in zip(records, checks, strict=True):
        query_id = record["query_id"]
        answer = expected["answers"][query_id]
        location = f'{answer["row"]}행 {answer["column"]}열 {answer["header"]}'
        cells = [f'{query_id} {record["query"]}', location]
        for method in METHODS:
            result = record["results"][method]
            isolation = check["checks"][method]
            summary, found = summarize(result, expected, answer)
            cells.append(summary)
            totals[method] += int(found)
            passed[method] += int(isolation["status"] == "ok")
            for outcome in (result, isolation):
                if outcome["status"] != "ok":
                    issues.add(f'{LABELS[method]} {STATUS[outcome["status"]]} — {outcome["reason"]}')
        lines.append("| " + " | ".join(cells) + " |")
    if issues:
        lines.extend(["", "## 비교 미완료", "", *[f"- {issue}" for issue in sorted(issues)]])
    else:
        for label, counts in [("상위 3개 정답 포함", totals), ("판본 격리 통과", passed)]:
            results = " | ".join(f"{counts[m]}/{len(records)}" for m in METHODS)
            lines.append(f"| **{label}** | | {results} |")
    lines.extend([
        "", f'판본 검사는 [{control["file_id"]}]({control["url"]}#page=1)의 같은 펀드를 추가하고 '
        "기존 판본의 전체 순위와 원문 위치를 대조한다. 각 행은 1~8열을 모두 포함하므로 이 결과로 "
        "개별 열 선택의 정확도는 판단할 수 없다. 전문 검색 결과가 비면 RRF는 벡터 순위를 따른다.",
        "", "[실행 조건](manifest.json) · [전체 순위](search.jsonl) · [판본 검사](isolation.jsonl)", "",
    ])
    (out / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    return not issues
