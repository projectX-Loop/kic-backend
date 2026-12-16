"""실제 LLM 연결부 테스트. 네트워크 호출은 없다 (OpenAI 클라이언트를 가짜로 바꿔 끼움)."""
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("langgraph")
openai = pytest.importorskip("openai")

from reporting import nodes, openai_llm, runlog  # noqa: E402
from reporting.errors import BadJSON, LLMCallError  # noqa: E402
from reporting.fakes import TEMPLATES, TOOLS  # noqa: E402
from reporting.prompts import PROMPTS  # noqa: E402
from reporting.run import run  # noqa: E402

TASK = {"period": "2026-03-31", "targets": ["Synthetic Fund"], "depends_on": [], "done_criteria": []}
STATE = {"template": TEMPLATES["tvpi"]}


class StubClient:
    """목적별로 정해 둔 응답(또는 예외)을 차례로 돌려주고 요청을 기록한다."""

    def __init__(self, replies: dict, finish_reason: str = "stop"):
        self.replies = {k: list(v) for k, v in replies.items()}
        self.finish_reason, self.requests = finish_reason, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.requests.append(kw)
        reply = self.replies[kw["response_format"]["json_schema"]["name"]].pop(0)
        if isinstance(reply, Exception):
            raise reply
        content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason=self.finish_reason, message=SimpleNamespace(content=content))])


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "LOG_DIR", tmp_path)
    monkeypatch.setattr(nodes, "LOG_DIR", tmp_path)
    monkeypatch.setenv("REPORTING_LLM_MODEL", "test-model")


def _use(monkeypatch, client: StubClient) -> StubClient:
    monkeypatch.setattr(openai_llm, "_client", lambda: client)
    return client


def _objects(schema: dict):
    if schema.get("type") == "object":
        yield schema
    for child in [*schema.get("properties", {}).values(), *schema.get("anyOf", []),
                  *([schema["items"]] if "items" in schema else [])]:
        yield from _objects(child)


@pytest.mark.parametrize("purpose", PROMPTS)
def test_output_schema_is_strict(purpose: str) -> None:
    for obj in _objects(openai_llm.output_schema(purpose, STATE)):
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])


def test_evidence_id_is_limited_to_known_ids() -> None:
    def allowed(state: dict) -> dict:
        return openai_llm.output_schema("tool_choice", state)["properties"]["args"]["properties"]["evidence_id"]

    assert allowed(STATE) == {"type": "null"}      # 검증 결과를 조회하기 전에는 고를 근거가 없다
    [row] = TOOLS["검증 결과 조회"](validation_id="11")
    assert allowed({**STATE, "evidence": {row["id"]: row}})["anyOf"][0]["enum"] == ["201", "202", "203", "204", "205"]


def test_openai_run_completes(tmp_path, monkeypatch) -> None:
    done = {"action": "done", "tool": None, "args": {"evidence_id": None}, "reason": "다 모음"}
    client = _use(monkeypatch, StubClient({
        "plan": [{"tasks": [{**TASK, "id": 1, "goal": "성과와 검토 항목", "sections": ["performance", "issues"]}]}],
        "tool_choice": [
            {"action": "call", "tool": "검증 결과 조회", "args": {"evidence_id": None}, "reason": "판정 필요"},
            {"action": "call", "tool": "근거 조회", "args": {"evidence_id": "105"}, "reason": "원문 필요"}, done],
        "progress": [{"decision": "finish", "reason": "완료"}],
        "compose": [{"sections": {"performance": "TVPI: {vr_10}, 원문 {ev_105}", "issues": "{n_review}건: {vr_10}"}}],
    }))
    assert run("normal", llm="openai") == "completed"
    [path] = tmp_path.glob("*_report.json")
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert rec["counters"] == {"llm_calls": 6, "tool_calls": 8}      # 코드 필수 조회 6번 + LLM이 고른 2번
    assert [x["by"] for x in rec["lookups"]] == ["code"] * 6 + ["llm"] * 2
    assert "1.30배" in rec["report"]["performance"] and not rec["fallback"]
    assert {r["model"] for r in client.requests} == {"test-model"}


def test_call_failure_stops_without_retry_or_leaking_message(tmp_path, monkeypatch) -> None:
    client = _use(monkeypatch, StubClient({"plan": [openai.OpenAIError("Incorrect API key provided: sk-secret")]}))
    assert run("normal", llm="openai") == "failed"
    assert len(client.requests) == 1
    assert all("sk-secret" not in p.read_text(encoding="utf-8") for p in tmp_path.iterdir())


@pytest.mark.parametrize(("reply", "finish_reason"), [("{not json", "stop"), ('{"tasks": []}', "length")])
def test_unusable_response_is_format_error(monkeypatch, reply: str, finish_reason: str) -> None:
    _use(monkeypatch, StubClient({"plan": [reply]}, finish_reason))
    with pytest.raises(BadJSON):
        openai_llm.openai_llm("plan", STATE, [])


def test_missing_model_setting_is_call_error(monkeypatch) -> None:
    monkeypatch.delenv("REPORTING_LLM_MODEL")
    with pytest.raises(LLMCallError):
        openai_llm.openai_llm("plan", STATE, [])
