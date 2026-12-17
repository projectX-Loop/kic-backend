"""비교용 정규화(설계서 7.4). 저장 값은 바꾸지 않는다."""
import html
import re

_LATEX_NOTE = re.compile(r"\$\s*\^\{+(.*?)\}+\s*\$")
DASHES = frozenset("-–—")                                    # 칸 전체가 이 한 글자면 "값 없음" 표시
LEADER = re.compile(r"\.{4,}")                               # 행 이름 뒤 채움선. 말줄임표(...)와 가르려고 4개부터
_NUMERIC = re.compile(r"[+−-]?\d[\d,.]*[%x]?|\(\d[\d,.]*[%x]?\)")
_LABEL = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "㈜": "(주)"})
_WORD_DASH = re.compile(r"(?<=[A-Za-z가-힣])[–—](?=[A-Za-z가-힣])")


def normalize(text: str) -> str:
    """LaTeX 각주 → 안의 글자, 엔티티 해제, 전각 쉼표 → ',', 공백·$ 제거."""
    text = _LATEX_NOTE.sub(r"\1", text)
    text = html.unescape(text).replace("，", ",")
    return re.sub(r"[\s$]", "", text)


def is_number(text: str) -> bool:
    """금액·비율·배수 표기 전체가 숫자인 원문 단어만 센다."""
    return _NUMERIC.fullmatch(normalize(text).lstrip("€£₩¥")) is not None


def fold(text: str) -> str:
    """normalize 뒤 표기만 다른 것을 한 꼴로. 단독 대시 → '-', 숫자 꼴은 그대로, 그 밖(문자)은
    따옴표·㈜·글자 사이 긴 대시·채움선. 쉼표·마침표·괄호·부호처럼 값이 달라지는 글자는 건드리지 않는다."""
    t = normalize(text)
    if t in DASHES:
        return "-"
    if _NUMERIC.fullmatch(t):
        return t
    t = _WORD_DASH.sub("-", t.translate(_LABEL))
    return LEADER.sub("", t) or t                            # 점만 있는 값은 지우지 않는다


def match_rule(ocr: str, source: str) -> str | None:
    """같다고 본 근거: "exact"(normalize로 같음) | "dash" | "label"(fold로 같음). 다르면 None."""
    a, b = normalize(ocr), normalize(source)
    if a == b:
        return "exact"
    if fold(a) != fold(b):
        return None
    return "dash" if a in DASHES else "label"


def header_text(ocr: str) -> str:
    """LaTeX 각주 표기를 통째로 지우고 엔티티를 풀고 양끝 공백 제거."""
    return html.unescape(_LATEX_NOTE.sub("", ocr)).strip()
