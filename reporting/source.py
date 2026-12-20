"""조회 도구가 읽을 데이터를 고른다: 합성 데이터(기본, fakes.py) 또는 JSON 파일.

JSON 파일의 검증 결과·원문 근거는 API 명세(docs/api-draft.md)의 2단계 응답 모양 그대로다.
  {"synthetic": false,                          실제 문서에서 온 값이면 false
   "validations": [GET /validations/{id} 응답, ...],
   "evidence":    [GET /documents/{file_id}/evidence/{id} 응답, ...]}
값을 고치거나 계산하지 않는다. 모양이 다르면 실행 전에 무엇이 틀렸는지 알리고 멈춘다.
"""
from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from . import fakes
from .fields import ROLE_KO
from .tools import OUTCOME_KO

_VALIDATION_KEYS = {"validation_id", "file_id", "fund_key", "expected_as_of_date", "as_of_date", "basis", "rule_code", "rule_version",
                    "calculation_status", "outcome", "reason_code", "reason", "disclosed_value", "computed_value", "difference", "inputs"}
_INPUT_KEYS = {"role", "raw_value", "value", "unit", "currency", "scale", "evidence"}
_LINK_KEYS = {"role", "evidence_id", "page", "locator"}
_EVIDENCE_KEYS = {"file_id", "evidence_id", "page", "locator", "kind", "raw_text"}
# ID와 금융 수치는 문자열이다. 숫자로 오면 "1.30"이 1.3이 되므로 받지 않는다
_NUMBER_KEYS = {"value", "scale", "disclosed_value", "computed_value", "difference"}   # 십진 문자열 또는 null ("1.62x"·"100,000"은 안 됨)
_REQUIRED_TEXT = {"validation_id", "file_id", "evidence_id", "fund_key", "as_of_date", "rule_code", "raw_text"}   # null이면 안 되는 글
_OPTIONAL_TEXT = {"raw_value", "reason", "reason_code"}
_LIST_KEYS = {"validations", "evidence", "inputs"}


class SourceError(ValueError):
    """공통 입력 JSON의 모양이 계약과 다름."""


@dataclass(frozen=True)
class Source:
    tools: dict[str, Callable[..., list[dict]]]
    synthetic: bool


def _require(row: Any, keys: set[str], where: str) -> None:
    if not isinstance(row, dict):
        raise SourceError(f"{where}: 객체가 아님")
    if missing := sorted(keys - row.keys()):
        raise SourceError(f"{where}: 빠진 칸 {missing}")
    if wrong := sorted(k for k in _LIST_KEYS & keys if not isinstance(row[k], list)):
        raise SourceError(f"{where}: 목록이어야 하는 칸 {wrong}")
    if wrong := sorted(k for k in keys if (k in _REQUIRED_TEXT and not (isinstance(row[k], str) and row[k].strip()))
                       or (k in _OPTIONAL_TEXT | _NUMBER_KEYS and row[k] is not None and not isinstance(row[k], str))):
        raise SourceError(f"{where}: 문자열이어야 하는 칸 {wrong}")
    if wrong := sorted(k for k in _NUMBER_KEYS & keys if row[k] is not None and not _is_number(row[k])):
        raise SourceError(f"{where}: 쉼표·단위 없는 십진수여야 하는 칸 {wrong}")


def _is_number(text: str) -> bool:
    try:
        return "_" not in text and Decimal(text).is_finite()
    except InvalidOperation:
        return False


def _index(rows: list[dict], key: Callable[[dict], Any], where: str) -> dict[Any, dict]:
    out: dict[Any, dict] = {}
    for r in rows:
        if key(r) in out:
            raise SourceError(f"{where}: 같은 ID가 두 번 나옴 {key(r)}")
        out[key(r)] = r
    return out


def load_json(path: str | Path) -> Source:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SourceError(f"{path}: 읽을 수 없음 ({type(e).__name__})") from None
    _require(data, {"synthetic", "validations", "evidence"}, "파일")
    if not isinstance(data["synthetic"], bool):
        raise SourceError("파일: synthetic은 true 또는 false")
    for n, v in enumerate(data["validations"]):
        _require(v, _VALIDATION_KEYS, f"validations[{n}]")
        if v["outcome"] not in OUTCOME_KO:
            raise SourceError(f"validations[{n}]: 모르는 판정 {v['outcome']!r} (가능: {sorted(OUTCOME_KO)})")
        for m, i in enumerate(v["inputs"]):
            _require(i, _INPUT_KEYS, f"validations[{n}].inputs[{m}]")
            for k, link in enumerate(i["evidence"]):
                _require(link, _LINK_KEYS, f"validations[{n}].inputs[{m}].evidence[{k}]")
        roles = [i["role"] for i in v["inputs"]]
        if unknown := sorted({str(r) for r in roles if r not in ROLE_KO}):
            raise SourceError(f"validations[{n}]: 모르는 입력값 역할 {unknown} (가능: {sorted(ROLE_KO)})")
        if len(set(roles)) != len(roles):
            raise SourceError(f"validations[{n}]: 같은 역할의 입력값이 두 번 나옴 {roles}")
    for n, e in enumerate(data["evidence"]):
        _require(e, _EVIDENCE_KEYS, f"evidence[{n}]")
    validations = _index(data["validations"], lambda v: v["validation_id"], "validations")
    evidence = _index(data["evidence"], lambda e: (e["file_id"], e["evidence_id"]), "evidence")

    def get_validation(validation_id: str) -> list[dict]:
        v = validations.get(validation_id)
        return [] if v is None else [{"id": f"vr_{validation_id}", **v}]

    def get_evidence(file_id: str, evidence_id: str) -> list[dict]:
        e = evidence.get((file_id, evidence_id))      # 다른 파일의 근거는 없음 (판본 섞임 방지)
        return [] if e is None else [{"id": f"ev_{evidence_id}", **e}]

    return Source({"검증 결과 조회": get_validation, "근거 조회": get_evidence}, data["synthetic"])


_load_once = functools.cache(load_json)


def source_for(config: dict) -> Source:
    """실행 설정의 data(JSON 경로)가 있으면 그 파일, 없으면 합성 데이터."""
    path = config["configurable"].get("data")
    return _load_once(path) if path else Source(fakes.TOOLS, fakes.SYNTHETIC)
