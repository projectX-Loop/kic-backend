"""추적 기록: 보고서에 나온 값을 계산·입력값·원문 위치와 작업 단계까지 거슬러 올라가게 정리한다.

LLM은 쓰지 않는다. 실행이 남긴 이름표·근거·조회 기록을 모으기만 하고, 값을 새로 계산하지 않는다.
  build_trace  → 최종 기록(*_report.json)의 "trace" 칸
  to_markdown  → 담당자가 읽는 파일(*_trace.md)
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from .fields import ROLE_KO, ROLES, validation_fields
from .tools import OUTCOME_KO

# 검증 규칙 코드 → 산식 (설명, 실제 값을 넣을 자리)
_FORMULAS = {"TVPI": ("(누적 분배액 + 잔존가치) ÷ 누적 납입액", "({distributed} + {residual}) ÷ {contributed}")}
_VALUE_KO = {**ROLE_KO, "computed": "재계산 TVPI", "difference": "차이(재계산 − 공시)"}   # 보고서 값 중 추적할 것
REPORT_STATUS_KO = {"completed": "승인", "partial": "승인 (일부 미완)", "rejected": "반려"}   # 보고서가 있는 실행의 마지막 상태
_STATUS_KO = {"completed": "완료", "failed": "실패", "pending": "시작 못 함", "in_progress": "끝내지 못함", "replaced": "재계획으로 교체"}
_LOOKUP_KO = {"found": "찾음", "empty": "결과 없음", "error": "에러"}


def _source(file_id: str, ev: dict, evidence: dict) -> dict:
    """입력값에 달린 근거 하나. 조회해서 찾았으면 원문 글(raw_text), 못 찾았으면 None."""
    row = next((e for e in evidence.values() if "raw_text" in e
                and (e["file_id"], e["evidence_id"]) == (file_id, ev["evidence_id"])), None)
    return {"role": ev["role"], "file_id": file_id, "evidence_id": ev["evidence_id"], "page": ev["page"],
            "locator": ev["locator"], "raw_text": row and row["raw_text"]}


def _number(value: str) -> str:
    n = f"{Decimal(value):,f}"
    return f"({n})" if n.startswith("-") else n      # 산식 안에서 음수가 "+ -3"처럼 보이지 않게


def _metric(row: dict, evidence: dict) -> dict:
    """검증 결과 하나: 판정 + 공시값·재계산값 + 산식 + 입력값과 원문."""
    values = {i["role"]: i["value"] for i in row["inputs"] if i.get("value") is not None}
    text, slots = _FORMULAS.get(row["rule_code"], (None, None))
    numbers = None
    if slots and row.get("computed_value") is not None and set(ROLES) <= values.keys():
        numbers = slots.format(**{r: _number(values[r]) for r in ROLES}) + f" = {row['computed_value']}"
    return {"id": row["id"], **{k: row.get(k) for k in (
                "validation_id", "file_id", "fund_key", "expected_as_of_date", "as_of_date", "basis", "rule_code", "rule_version",
                "calculation_status", "outcome", "reason_code", "disclosed_value", "computed_value", "difference")},
            "reason": validation_fields(row).get("reason"), "unverified": row.get("unverified", []),
            "formula": text, "formula_with_values": numbers, "tasks": row["tasks"],
            "inputs": [{**{k: i.get(k) for k in ("role", "raw_value", "value", "unit", "currency", "scale")},
                        "sources": [_source(row["file_id"], ev, evidence) for ev in i["evidence"]]} for i in row["inputs"]]}


def _report_values(tags: dict[str, list[tuple[str, str]]], evidence: dict) -> list[dict]:
    """절마다 본문에 나온 값과 그 값이 온 근거. {vr_…} 통째 이름표는 공시값·재계산값으로 풀어 쓴다."""
    out = []
    for section, pairs in tags.items():
        for ref, field in dict.fromkeys(pairs):
            row = evidence.get(ref)
            if row is None:
                continue
            if "raw_text" in row:
                out.append({"section": section, "name": "원문 인용", "shown": row["raw_text"], "ref": ref, "field": None})
                continue
            have = validation_fields(row)
            for f in ([field] if field else ["disclosed", "computed"]):
                if f in _VALUE_KO and f in have:
                    out.append({"section": section, "name": _VALUE_KO[f], "shown": have[f], "ref": ref, "field": f})
    return out


def build_trace(tags: dict[str, list[tuple[str, str]]], evidence: dict) -> dict[str, Any]:
    return {"report_values": _report_values(tags, evidence),
            "metrics": [_metric(e, evidence) for e in evidence.values() if "calculation_status" in e]}


# ------------------------------------------------------------------ 사람이 읽는 글
def _cell(x: Any) -> str:
    return str("-" if x in (None, "", []) else x).replace("|", "\\|").replace("\n", " ")


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    if not rows:
        return ["없음", ""]
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(_cell(c) for c in r) + " |" for r in rows), ""]


def _where(src: dict) -> str:
    page = f"{src['page']}쪽" if src["page"] else "쪽 번호 없음"
    place = f"파일 {src['file_id']} · {page} · {src['locator']}"
    return place + (f" · 원문 \"{src['raw_text']}\"" if src["raw_text"] is not None else " · **근거 미확인**")


def _origin(value: dict, metrics: dict[str, dict], evidence_places: dict[str, str]) -> str:
    """보고서 값 하나가 어디서 왔는지 한 줄."""
    if value["field"] is None:
        return evidence_places.get(value["ref"], "-")
    m = metrics[value["ref"]]
    if value["field"] == "computed":
        return f"계산 {m['formula_with_values'] or m['formula'] or '-'}"
    if value["field"] == "difference":
        return f"{m['computed_value']} − {m['disclosed_value']}"
    return "; ".join(_where(s) for i in m["inputs"] if i["role"] == value["field"] for s in i["sources"] if s["role"] == "VALUE") or "-"


def values_markdown(record: dict, titles: dict[str, str]) -> list[str]:
    """보고서에 나온 값 → 출처."""
    metrics = {m["id"]: m for m in record["trace"]["metrics"]}
    places = {f"ev_{s['evidence_id']}": _where(s) for m in metrics.values() for i in m["inputs"] for s in i["sources"]}
    return _table(["절", "값", "보고서 표기", "어디서 왔나"],
                  [[titles.get(v["section"], v["section"]), v["name"], v["shown"], _origin(v, metrics, places)]
                   for v in record["trace"]["report_values"]])


def metrics_markdown(record: dict) -> list[str]:
    """검증 결과마다 판정 → 공시값·재계산값 → 산식 → 입력값과 원문 위치."""
    out = []
    for m in record["trace"]["metrics"]:
        judged = OUTCOME_KO.get(m["outcome"], m["outcome"] or "판정 없음")
        out += [f"### {m['rule_code']} · 검증 {m['validation_id']}", "",
                f"- 대상: {m['fund_key']} · 문서 기준일 {m['as_of_date']} (요청 {m['expected_as_of_date']}) · 산출 기준 {m['basis'] or '확인 안 됨'} · 파일 {m['file_id']}",
                f"- 판정: **{judged}**" + (f" ({m['reason']})" if m["reason"] else ""),
                f"- 공시값 {_cell(m['disclosed_value'])} · 재계산값 {_cell(m['computed_value'])} · 차이 {_cell(m['difference'])}",
                f"- 산식: {m['formula'] or '-'} (규칙 {m['rule_code']} v{m['rule_version']})",
                f"- 계산: {m['formula_with_values'] or '하지 못함'}"]
        if m["unverified"]:
            out.append(f"- **근거 미확인**: {'·'.join(ROLE_KO.get(r, r) for r in m['unverified'])}")
        out += ["", *_table(["입력값", "원문 표기", "적용한 값", "통화·배율", "원문 위치"],
                            [[ROLE_KO.get(i["role"], i["role"]), i["raw_value"], i["value"],
                              " ".join(filter(None, [i["currency"], f"×{i['scale']}" if i["scale"] not in (None, "1") else None])),
                              "; ".join(("단위: " if s["role"] == "UNIT" else "") + _where(s) for s in i["sources"])] for i in m["inputs"]])]
    return out


def steps_markdown(record: dict, titles: dict[str, str]) -> list[str]:
    """작업 단계와 선행 관계·상태·조회한 근거."""
    found = {t["id"]: [i for x in record["lookups"] if x["task"] == t["id"] for i in x["result_ids"]] for t in record["plan"]}
    return _table(["작업", "목적", "보고서 절", "대상·기준일", "선행 작업", "상태", "조회한 근거", "미완 사유"],
                  [[t["id"], t["goal"], "·".join(titles.get(s, s) for s in t["sections"]), f"{'·'.join(t['targets'])} · {t['period']}",
                    ", ".join(map(str, t["depends_on"])), _STATUS_KO.get(t["status"], t["status"]),
                    ", ".join(dict.fromkeys(found[t["id"]])), t.get("limited")] for t in record["plan"]])


def lookups_markdown(record: dict) -> list[str]:
    """조회 범위와 결과 (빈 결과·에러 포함)."""
    return _table(["작업", "고른 쪽", "툴", "조회 범위", "결과"],
                  [[x["task"], "코드(필수)" if x["by"] == "code" else "LLM", x["tool"], ", ".join(f"{k}={v}" for k, v in x["args"].items()),
                    _LOOKUP_KO[x["status"]] + (f" ({', '.join(x['result_ids'])})" if x["result_ids"] else "")] for x in record["lookups"]])


def data_label(record: dict) -> str:
    return "합성 데이터 (실제 원문 PDF 없음)" if record["synthetic"] else "실제 문서"


def status_label(record: dict) -> str:
    """보고서 상태와 사유. 반려·미완 보고서를 다 된 보고서로 오해하지 않게 한다."""
    why = [(record.get("review") or {}).get("reason") if record["status"] == "rejected" else None,
           record["report"].get("incomplete")]
    return " · ".join(filter(None, [REPORT_STATUS_KO.get(record["status"], record["status"]), *why]))


def llm_label(llm: dict) -> str:
    return llm["mode"] + (f" ({llm['model']})" if llm["model"] else "")


def to_markdown(record: dict, titles: dict[str, str]) -> str:
    out = [f"# 추적 기록 · {record['run_id']}", "",
           f"- 상태: {status_label(record)}",
           f"- 요청: 양식 {record['request']['template_code']} · 검증 {record['request']['validation_id']}",
           f"- LLM: {llm_label(record['llm'])}",
           f"- 데이터: {data_label(record)}", "",
           "## 1. 보고서", ""]
    for sec, text in record["report"].items():
        out += [f"**{titles.get(sec, '안내')}**", "", text, ""]
    out += ["## 2. 보고서에 나온 값의 출처", "", *values_markdown(record, titles),
            "## 3. 계산과 판정", "", *metrics_markdown(record),
            "## 4. 작업 단계", "", *steps_markdown(record, titles),
            "## 5. 조회 기록", "", *lookups_markdown(record)]
    return "\n".join(out)
