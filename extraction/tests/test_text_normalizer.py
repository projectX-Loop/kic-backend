import pytest

from extraction.text_normalizer import header_text, match_rule, normalize


@pytest.mark.parametrize("raw, expected", [
    ("$50.0", "50.0"), ("($3.3)", "(3.3)"), ("A&amp;M Capital  Partners", "A&MCapitalPartners"),
    ("IRR  $ ^{{1}} $", "IRR1"), ("Total Value Multiple  $ ^{{1}} $", "TotalValueMultiple1"),
    ("1，234.5", "1,234.5"), ("", ""),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected


@pytest.mark.parametrize("ocr, source, expected", [
    ("50.0", "$50.0", "exact"),
    ("-", "–", "dash"), ("—", "-", "dash"),                                   # 칸 전체가 대시일 때만
    ("Fund's", "Fund’s", "label"), ("(주)한국", "㈜한국", "label"),
    ("Buyout-Growth", "Buyout – Growth", "label"),                           # 글자 사이 긴 대시
    ("Revenue", "Revenue.....", "label"),                                    # 행 이름 뒤 채움선
    # 값이 달라지는 차이는 같다고 보지 않는다
    ("2.376", "2,376", None), ("17.8", "(7.8)", None), ("5.0", "-5.0", None), ("–5.0", "-5.0", None),
    ("-", "−", None), ("1", "–", None), ("2026–12–15", "2026-12-15", None), ("fund", "Fund", None),
    ("12", "12....", None),                                                  # 숫자 꼴에는 문자 규칙을 쓰지 않는다
    ("etc", "etc...", None), ("....", "......", None),                       # 말줄임표, 점만 있는 값
])
def test_match_rule(ocr, source, expected):
    assert match_rule(ocr, source) == expected


def test_header_text():
    assert header_text("IRR  $ ^{{1}} $") == "IRR"
    assert header_text("A&amp;M") == "A&M"
