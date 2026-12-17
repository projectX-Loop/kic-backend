"""LLM 호출에서 나는 오류 (가짜·실제 LLM이 같이 쓴다)."""


class BadJSON(Exception):
    """응답 형식이 틀림. 다시 부르면 나아질 수 있어 재시도한다."""


class LLMCallError(Exception):
    """응답 형식이 아니라 호출 자체가 실패함 (인증·연결·한도 등). 다시 불러도 같으므로 재시도하지 않는다."""
