"""계산 답변을 확인한다. 기대값은 코드가 아니라 조문의 식으로 따로 계산해 적었다."""

import pytest

from rag import calculate as c


@pytest.mark.parametrize("question, article", [
    ("퇴직금은 어떻게 계산하나요?", "제8조"),
    ("퇴직금 계산해 주세요", "제8조"),
    ("월급 300만원으로 2년 일하면 퇴직금이 얼마인가요?", "제8조"),
    ("연장근로수당은 어떻게 계산하나요?", "제56조"),
    ("야근하면 수당을 얼마나 받나요?", "제56조"),
    ("야근 2시간 하면 얼마예요?", "제56조"),
    ("연장근로 2시간이면 얼마인가요?", "제56조"),
    ("주말에 일하면 몇 배를 받나요?", "제56조"),
    ("주말수당은 어떻게 계산해요?", "제56조"),
    ("야간근로수당은 몇 배인가요?", "제56조"),
    ("휴일에 10시간 일하면 수당은 얼마인가요?", "제56조"),
    ("야근은 일주일에 얼마나 할 수 있나요?", None),
    ("퇴직금은 퇴사하고 얼마 안에 받나요?", None),
    ("퇴직금은 언제 받나요?", None),
    ("퇴직금을 계산할 때 상여금도 포함되나요?", None),
    ("포괄임금제면 야근수당은 얼마인가요?", None),
    ("공휴일은 1년에 얼마나 되나요?", None),
    ("주휴일 수당은 얼마인가요?", "제55조"),
    ("주휴수당은 어떻게 계산하나요?", "제55조"),
    ("아르바이트도 주휴일을 받을 수 있나요?", None),
    ("시급에 주휴수당이 포함되면 얼마인가요?", None),
    ("단시간근로자의 연차는 어떻게 계산하나요?", None),
    ("2027년 최저임금은 얼마인가요?", None),
])
def test_계산_질문을_알아본다(question, article):
    found = c.calculate(question)
    assert (found and article in found[1][0]) if article else found is None


@pytest.mark.parametrize("text, value", [
    ("300만원", 3_000_000), ("300만 원", 3_000_000), ("3,000,000원", 3_000_000), ("1만 2천원", 12_000),
    ("1만2000원", 12_000), ("250만 5000원", 2_505_000), ("1억 2천만원", 120_000_000), ("1.2만원", 12_000),
    ("3천600만원", None), ("0원", None),
])
def test_금액을_읽는다(text, value):
    assert c.MONEY.fullmatch(text)
    assert c.read_money(text) == value


# 3,000,000 ÷ 209 × 8 = 114,832.54 / 9,000,000 ÷ 92 = 97,826.09 / 2,500,000 ÷ 209 × 8 = 95,693.78
@pytest.mark.parametrize("question, total, least", [
    ("월급 300만원으로 2년 일하면 퇴직금이 얼마인가요?", "6,889,952원", "5,869,565원"),
    ("월급이 3,000,000원이고 24개월 근무했어요. 퇴직금 얼마예요?", "6,889,952원", "5,869,565원"),
    ("연봉 3600만원으로 3년 일하면 퇴직금은 얼마인가요?", "10,334,929원", "8,804,348원"),
    ("월 250만원 받고 1년 6개월 일하면 퇴직금 계산해 주세요", "4,306,220원", "3,668,478원"),
    ("월급 250만원, 1년 반 일했는데 퇴직금 얼마인가요?", "4,306,220원", "3,668,478원"),
])
def test_퇴직금을_계산한다(question, total, least):
    answer = c.calculate(question)[0]
    assert f"퇴직금은 약 {total}이에요" in answer and f"약 {least}보다 적지는" in answer


def test_1년_미만이면_퇴직금_대상이_아니다():
    answer = c.calculate("월급 300만원으로 11개월 일하면 퇴직금이 얼마인가요?")[0]
    assert "대상이 아니에요" in answer and "원이에요" not in answer


@pytest.mark.parametrize("question, total", [
    ("시급 12,000원인데 2시간 야근하면 얼마를 받나요?", "36,000원"),
    ("시급 1만 2천원으로 연장근로 2시간이면 얼마인가요?", "36,000원"),
    ("시급 10,700원인데 연장근로 2시간 30분 하면 수당이 얼마인가요?", "40,125원"),
    ("시급 10,000원인데 20분 추가 근무하면 얼마를 받나요?", "5,000원"),
    ("시급 12,000원인데 야간 연장근로를 2시간 하면 얼마를 받나요?", "48,000원"),
    ("시급 10,000원인데 야간근로 3시간 하면 얼마를 받나요?", "45,000원"),
    ("시급 12,000원인데 휴일에 8시간 일하면 수당은 얼마인가요?", "144,000원"),
    ("시급 12,000원인데 휴일에 10시간 일하면 수당은 얼마인가요?", "192,000원"),
    ("월급 300만원인데 연장근로 10시간 하면 수당이 얼마인가요?", "215,311원"),  # 14,354.07 × 10 × 1.5
])
def test_수당을_계산한다(question, total):
    assert f"이면 더 일한 시간에 {total} 이상을 받아요" in c.calculate(question)[0]


@pytest.mark.parametrize("question, total", [
    ("시급 12,000원이고 주 20시간 일하면 주휴수당은 얼마인가요?", "48,000원"),
    ("시급 10,700원 주 40시간이면 주휴수당 얼마예요?", "85,600원"),
    ("시급 10,700원으로 주 48시간 일하면 주휴수당은 얼마인가요?", "85,600원"),
    ("시급 10,700원, 하루 5시간씩 주 3일 알바하면 주휴수당이 얼마인가요?", "32,100원"),
    ("일주일에 4일 하루 6시간 일하고 시급 11,000원이면 주휴수당은 얼마인가요?", "52,800원"),
])
def test_주휴수당을_계산한다(question, total):
    assert f"1주에 {total}이에요" in c.calculate(question)[0]


def test_15시간_미만이면_주휴수당_대상이_아니다():
    answer = c.calculate("시급 12,000원으로 주 14시간 일하면 주휴수당은 얼마인가요?")[0]
    assert "대상이 아니에요" in answer and "원이에요" not in answer


@pytest.mark.parametrize("question", [
    "시급 12,000원이면 주휴수당은 얼마인가요?",
    "월급 200만원인데 주 20시간 일하면 주휴수당은 얼마인가요?",
    "시급 12,000원으로 주 20시간 일하면 한 달 주휴수당은 얼마인가요?",
    "시급 12,000원으로 주 20시간 일하다 주 30시간으로 늘면 주휴수당은 얼마인가요?",
    "시급 12,000원으로 하루 10시간 주 3일 일하면 주휴수당은 얼마인가요?",
    "시급 12,000원으로 주 20시간 4주 일하면 주휴수당은 얼마인가요?",
])
def test_주휴수당도_확실하지_않으면_식만_보여_준다(question):
    assert c.calculate(question)[0] == c.REST_FORMULA


@pytest.mark.parametrize("question", [
    "시급 12,000원인데 밤 10시부터 12시까지 연장근로를 하면 얼마를 받나요?",
    "시급 12,000원인데 하루 2시간씩 야근하면 한 달에 얼마를 받나요?",
    "시급 12,000원인데 2시간 야근을 3번 하면 얼마를 받나요?",
    "시급 12,000원인데 2시간 야근을 세 번 하면 얼마를 받나요?",
    "시급 12,000원인데 8시간 근무하고 2시간 야근하면 얼마를 받나요?",
    "시급 12,000원인데 휴일에 연장근로 2시간 하면 얼마를 받나요?",
    "시급 12,000원인데 주말에 10시간 일하면 수당은 얼마인가요?",
    "일당 10만원인데 2시간 야근하면 얼마를 받나요?",
    "아르바이트 월급 100만원인데 연장근로 2시간 하면 얼마를 받나요?",
    "12,000원 받는데 2시간 야근하면 얼마를 받나요?",
    "2시간 야근하면 수당은 얼마인가요?",
    "시급 12,000원으로 2년 일하면 퇴직금이 얼마인가요?",
    "월급 300만원에서 350만원으로 올랐고 2년 일하면 퇴직금이 얼마인가요?",
    "월급 300만원으로 2년 3년 일하면 퇴직금이 얼마인가요?",
    "월급 300만원이고 2025년에 입사했어요. 퇴직금이 얼마인가요?",
    "월급 300만원으로 주 20시간 2년 일하면 퇴직금이 얼마인가요?",
    "세후 월급 300만원으로 2년 일하면 퇴직금이 얼마인가요?",
    "월급 300만원인 3년 차인데 퇴직금이 얼마인가요?",
])
def test_확실히_읽지_못하면_식만_보여_준다(question):
    assert c.calculate(question)[0].endswith((c.SEVERANCE_FORMULA, c.EXTRA_FORMULA))


def test_4명_이하_회사는_가산하지_않는다():
    answer, laws = c.calculate("시급 12,000원인데 연장근로를 2시간 하면 얼마를 받나요?", premium=False)
    assert "더 일한 시간에 24,000원을 받아요" in answer and "적용되지 않아요" in answer
    assert "근로기준법 제56조제1항" not in laws


def test_답에는_모델이_쓰는_번호가_없다():
    forms = (c.SEVERANCE_FORMULA, c.EXTRA_FORMULA, c.PLAIN_FORMULA, c.REST_FORMULA)
    assert not any("[" in form for form in forms)


@pytest.mark.parametrize(
    "question",
    [
        "단시간 근로자가 초과근무를 하면 얼마를 더 받나요?",
        "주 20시간 알바인데 초과근무하면 돈을 얼마나 받아요?",
        "시급 12,000원 아르바이트인데 연장근로를 2시간 하면 얼마를 받나요?",
    ],
)
def test_단시간_근로자에게는_정한_시간을_넘기면_더_받는다고_알린다(question):
    answer, laws = c.calculate(question)
    assert answer.startswith(c.PART_TIME_NOTE)
    assert laws[0] == "기간제법 제6조제3항"
    # 상시 4명 이하 회사에는 적용되지 않는다
    answer, laws = c.calculate(question, premium=False)
    assert c.PART_TIME_NOTE not in answer and laws == c.PLAIN_LAWS


@pytest.mark.parametrize("question", ["초과근무를 하면 얼마를 더 받나요?", "알바 야간수당은 얼마인가요?"])
def test_단시간_근로자의_초과근로가_아니면_덧붙이지_않는다(question):
    assert c.PART_TIME_NOTE not in c.calculate(question)[0]


def test_주말이라는_말만으로는_휴일근로로_계산하지_않는다():
    question = "시급 12,000원 주말 알바인데 주말에 8시간 일하면 얼마를 받나요?"
    answer, _ = c.calculate(question)
    assert c.WEEKEND_NOTE in answer and answer.endswith(c.EXTRA_FORMULA) and "144,000" not in answer
    # 상시 4명 이하 회사는 가산이 없어 휴일인지 몰라도 금액이 같다
    assert "96,000원" in c.calculate(question, premium=False)[0]
    # 휴일근로라고 밝히면 계산한다
    assert "144,000원" in c.calculate("시급 12,000원인데 주말에 휴일근로 8시간 하면 얼마를 받나요?")[0]


@pytest.mark.parametrize("words", ["시간제로", "주 20시간제로", "파트타임으로"])
def test_시간제_근로자의_월급은_209시간으로_나누지_않는다(words):
    assert "209시간" not in c.calculate(f"{words} 월급 100만원 받는데 연장근로 2시간 하면 얼마를 받나요?")[0]


@pytest.mark.parametrize("words", ["탄력적 근로시간제로", "선택적 근로 시간제로", "유연근무시간제로", "파트장이고", "시간제한 없이", "선택시간제로", "유연 시간제로", "주 52시간제로", "주 40 시간제로", "아파트 관리사무소에서", "파트너사에서"])
def test_시간제_근로자가_아닌_말은_그대로_계산한다(words):
    answer = c.calculate(f"{words} 월급 300만원 받는데 연장근로 2시간 하면 얼마를 받나요?")[0]
    assert "43,062원" in answer and c.PART_TIME_NOTE not in answer


@pytest.mark.parametrize("who", ["관리자인데", "관리직인데", "경비원인데", "아파트 경비인데", "경비로 일하는데", "경비인데"])
def test_가산이_적용되지_않을_수_있는_사람에게_알린다(who):
    answer, laws = c.calculate(f"{who} 연장근로 수당은 얼마인가요?")
    assert answer.startswith(c.EXEMPT_NOTE) and laws[0] == "근로기준법 제63조"
    # 연장근로는 받는지 모르므로 금액을 말하지 않고, 야간근로는 계산한다
    assert c.calculate(f"{who} 시급 12,000원이고 연장근로 2시간 하면 얼마를 받나요?")[0].endswith(c.EXTRA_FORMULA)
    assert "원 이상을 받아요" in c.calculate(f"{who} 시급 12,000원이고 야간근로 2시간 하면 얼마를 받나요?")[0]
    # 상시 4명 이하 회사는 원래 가산이 없고, 퇴직금에는 예외가 없다
    assert c.EXEMPT_NOTE not in c.calculate(f"{who} 연장근로 수당은 얼마인가요?", premium=False)[0]
    assert c.calculate(f"{who} 월급 300만원으로 2년 일하면 퇴직금이 얼마인가요?")[1] == c.SEVERANCE_LAWS


@pytest.mark.parametrize("premium", [True, False])
@pytest.mark.parametrize("who", ["임산부인데", "임신 중인데"])
def test_임산부에게_근로의_제한을_알린다(who, premium):
    answer, laws = c.calculate(f"{who} 야간근로 수당은 얼마인가요?", premium)
    assert answer.startswith(c.PREGNANT_NOTE) and laws[0] == "근로기준법 제70조제2항"


@pytest.mark.parametrize("words", ["법인카드 경비 처리를 하는데", "출장 경비로 받는 돈 말고", "경비 일부를 받는데"])
def test_비용을_뜻하는_경비는_예외로_보지_않는다(words):
    assert c.EXEMPT_NOTE not in c.calculate(f"{words} 연장근로 수당은 얼마인가요?")[0]


def test_관리라는_말만으로는_예외로_보지_않는다():
    assert "36,000원" in c.calculate("시설관리 직원인데 시급 12,000원이고 연장근로 2시간 하면 얼마를 받나요?")[0]

def test_하루_8시간제는_단시간_근로자로_보지_않는다():
    assert c.PART_TIME_NOTE not in c.calculate("하루 8시간제로 일하는데 연장근로 수당은 얼마인가요?")[0]
