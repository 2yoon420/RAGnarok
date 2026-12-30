import json
import re
from pathlib import Path

import pytest

from app.checks import has_banned_word, has_quote
from rag.extract import find_in_document

SAMPLE = json.loads((Path(__file__).parents[1] / "app/samples/sample.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("quote, expected", [
    ("계약기간은 1년", True),
    ("계약기간은\n 1 년", True),
    ("계약기간은 2년", False),
    ("  ", False),
])
def test_인용_문장이_원문에_있는지_본다(quote, expected):
    assert has_quote("제1조 계약기간은 1년으로 한다.", quote) is expected


@pytest.mark.parametrize("document, quote", [
    ("계약기간은 11년", "1년"),
    ("시급 10,030원", "시급 10,03"),
    ("월급 1,350,000원", "350,000원"),
    ("월급 1,350,000원", "월급 1,350"),
    ("월급 1,350,000원", "월급 1"),
    ("하루 2.5시간", "5시간"),
    ("하루 2.5시간", "하루 2"),
    ("보험료 13.545%", "3.545%"),
    ("식대 110만 원", "10만 원"),
    ("식대 110만 원", "0만 원"),
    ("식대 10만 원", "만 원"),
    ("연봉 3,400만 원", "연봉 3,400"),
    ("시급 1만 2천 원", "2천 원"),
    ("시급 1만 2천 원", "시급 1만"),
    ("월 10만 5,000원", "월 10만"),
    ("상여금 1억 5천만 원", "5천만 원"),
    ("수습 3개월", "수습 3개"),
    ("하루 8시간", "하루 8시"),
    ("19:00 퇴근", "9:00 퇴근"),
    ("09:00~18:30", "09:00~18"),
    ("입사일 2026.3.15", "입사일 2026.3.1"),
])
def test_숫자의_일부만_맞는_인용은_받지_않는다(document, quote):
    assert has_quote(document, quote) is False


@pytest.mark.parametrize("document, quote", [
    ("1. 3개월 수습", "1.3개월 수습"),
    ("하루 2.5시간", "하루 2. 5시간"),
    ("제1\n3개월 수습", "13개월 수습"),
    ("1명, 200만 원", "1,200만 원"),
    ("부서 2, 300명", "2,300명"),
])
def test_띄어쓰기를_빼서_다른_숫자가_된_인용은_받지_않는다(document, quote):
    assert has_quote(document, quote) is False


@pytest.mark.parametrize("document, quote", [
    ("시급 10,030원", "시급 10,030원"),
    ("시급 10,030원", "10,030"),  # 단위가 빠져도 숫자는 온전하다
    ("식대 월 10만 원", "식대 월 10 만원"),
    ("식대 월 10\n만 원", "식대 월 10만 원"),
    ("시급 1만2천원", "시급 1만 2천 원"),
    ("연봉 3,400만 원으로 한다", "연봉 3,400만 원"),
    ("하루 2.5시간 일한다.", "하루 2.5 시간"),
    ("급여는 80%를 준다", "급여는 80 %"),
    ("수습 3 개월", "수습 3개월"),
    ("수습 3~6개월", "6개월"),
    ("근무 09:00~18:00", "09:00 ~ 18:00"),
    ("2026. 3. 1.부터 일한다", "2026.3.1.부터"),
    ("2026.3.1. 입사", "2026. 3. 1. 입사"),
    ("3. 1.부터 일한다", "3.1.부터"),
    ("2026.12.31까지", "12.31까지"),
    ("2. 3년 이상 경력", "3년 이상 경력"),
    ("1.근무지: 서울\n2.3년 이상 경력", "3년 이상 경력"),  # 줄 번호의 점은 소수점이 아니다
    ("3.2026년 1월부터 일한다", "2026년 1월부터"),
    ("급여 200\n3. 휴일은 일요일", "급여 200"),
    ("주 5일, 40시간", "40시간"),
    ("모집 3 만 18세 이상", "만 18세 이상"),
    ("수습 13개월, 휴직 3개월", "3개월"),  # 뒤에 온전한 숫자로 또 있다
])
def test_정상_인용은_그대로_받는다(document, quote):
    assert has_quote(document, quote) is True


@pytest.mark.parametrize("name", ["posting", "contract", "resume"])
def test_예시_문서에서_옮긴_문장은_모두_받는다(name):
    """줄, 문장, 쉼표로 나눈 부분, 이어진 낱말을 rag가 찾아 준 대로 확인한다."""
    document = SAMPLE[name]
    lines = [line for line in document.splitlines() if line.strip()]
    quotes = [document, *lines]
    for line in lines:
        quotes += re.split(r"(?<=[.])\s+|(?<!\d),\s*|,\s+", line)
        words = line.split()
        quotes += [" ".join(words[a:b]) for a in range(len(words)) for b in range(a + 1, len(words) + 1)]
    for quote in quotes:
        for text in (quote, find_in_document(quote, document), "".join(quote.split())):
            assert text is None or not text or has_quote(document, text), text


@pytest.mark.parametrize("text, expected", [
    ("이 계약은 위법입니다", True),
    ("불법이에요", True),
    ("사기입니다", True),
    ("이건 사기예요", True),
    ("회사기준에 따름", False),
    ("사기업에 다녀요", False),
    (None, False),
])
def test_단정하는_말을_찾는다(text, expected):
    assert has_banned_word(text) is expected
