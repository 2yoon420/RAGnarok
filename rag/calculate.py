"""퇴직금, 연장ㆍ야간ㆍ휴일근로수당, 주휴수당을 코드로 계산한다.

모델은 계산식을 지어내거나 곱셈을 틀린다. 그래서 계산을 묻는 질문에는 조문에서 확인한 식을 코드가 보여 준다.
금액은 질문에 나온 숫자를 모두 읽었을 때만 계산한다. 하나라도 읽지 못하면 식만 보여 준다.
질문창은 줄바꿈을 보여 주지 않으므로 한 줄에 온전한 문장 하나를 쓴다.
"""

import re
from fractions import Fraction

MONTH_HOURS = 209  # 주 40시간과 유급 주휴 8시간을 합친 한 달 시간
PAY_QUESTION = r"계산|산정|얼마|몇 배"
SEVERANCE = rf"퇴직금.*({PAY_QUESTION})|(계산|산정).*퇴직금"
EXTRA_WORK = (
    rf"^(?=.*(수당|받|임금|돈|면 얼마|몇 배))(?=.*({PAY_QUESTION}))"
    r".*(야근|잔업|(연장|야간|초과|추가|(?<!주)휴일|주말)\s*(근[로무]|에.*(일하|일한|일했|근무)|수당))"
)
# "경비 처리"처럼 비용을 뜻하는 경비는 보지 않는다.
EXEMPT = r"경비원|아파트 ?경비|경비 ?(일(?!부)|업무|근무|직|야간|연장|휴일|인데|예요|이에요|입니다|(를|을)? ?서[는고면])|경비로 ?(일(?!부)|근무|취직|취업|고용)|감시|단속적|관리자|관리직|관리 ?감독|관리ㆍ감독"
PREGNANT = r"임산부|임신|산모|산후|출산"
WEEKLY_REST = rf"주휴.*(수당|돈|받).*({PAY_QUESTION})|({PAY_QUESTION}).*주휴\s*수당"
# 계산법 말고 다른 것도 묻는 질문은 모델이 문서를 읽고 답한다.
OTHER_TOPICS = (
    r"포함|포괄|제외|빼고|안 [주줘받]|못 [주받]|언제|며칠|기한|중간|미리|세금|연금|신고|위반|거부|동의|대신"
    r"|휴가|휴직|최저임금|얼마 [안만]에|얼마나 (걸|늦)"
)

# 답의 근거가 되는 조항. 회사 규모에 적용되지 않는 것은 ask.py가 뺀다.
SEVERANCE_LAWS = (
    "근로자퇴직급여 보장법 제8조제1항",
    "근로기준법 제2조제1항",
    "근로기준법 제2조제2항",
    "근로자퇴직급여 보장법 제4조제1항",
)
EXTRA_LAWS = (
    "근로기준법 제56조제1항",
    "근로기준법 제56조제2항",
    "근로기준법 제56조제3항",
    "근로기준법 제11조제1항",
)
PART_TIME_LAWS = ("기간제법 제6조제3항", "기간제법 제6조제1항")
EXEMPT_LAWS = ("근로기준법 제63조", "근로기준법 시행령 제34조")
PREGNANT_LAWS = ("근로기준법 제70조제2항", "근로기준법 제74조제5항", "근로기준법 제71조")
PLAIN_LAWS = ("근로기준법 제11조제2항", "근로기준법 제43조제1항")
REST_LAWS = (
    "근로기준법 제55조제1항",
    "근로기준법 시행령 제30조제1항",
    "근로기준법 제18조제3항",
)

SEVERANCE_FORMULA = """퇴직금은 1일 평균임금 × 30일 × 계속근로기간(년)으로 계산해요.
1일 평균임금은 퇴직 전 3개월 동안 받은 임금을 그 3개월의 총일수로 나눈 금액이고, 통상임금보다 적으면 통상임금으로 계산해요.
일한 기간이 1년 미만이거나 1주 소정근로시간이 평균 15시간 미만이면 법으로 정한 퇴직금 대상이 아니에요.
"월급 300만원으로 2년 일하면 퇴직금이 얼마인가요?"처럼 월급과 기간을 함께 물으면 금액을 계산해요."""

PLAIN_NOTE = """연장ㆍ야간ㆍ휴일근로의 가산 임금(근로기준법 제56조)은 상시 4명 이하 회사에는 적용되지 않아요.
계약서에 가산 임금을 따로 주기로 적었는지도 확인하세요."""
PLAIN_FORMULA = f"""더 일한 시간의 임금은 시간당 임금 × 일한 시간이에요.
{PLAIN_NOTE}
"시급 12,000원인데 연장근로를 2시간 하면 얼마를 받나요?"처럼 시급과 시간을 함께 물으면 금액을 계산해요."""

# 회사 규모를 모르면 앞에 조건을 붙인다.
FIVE_OR_MORE = "가산 임금은 상시 5명 이상인 회사에 적용돼요."
EXTRA_FORMULA = f"""{FIVE_OR_MORE}
연장근로는 시간당 통상임금의 1.5배 이상을 받아요.
휴일근로는 8시간까지 1.5배, 8시간을 넘은 시간은 2배 이상이에요.
오후 10시부터 오전 6시 사이의 야간근로에는 0.5배가 더 붙어요.
"시급 12,000원인데 연장근로를 2시간 하면 얼마를 받나요?"처럼 시급과 시간을 함께 물으면 금액을 계산해요."""

# 하루 8시간을 넘긴 연장근로만 말하면, 짧게 일하는 사람은 더 받지 못하는 것으로 읽는다.
PART_TIME_NOTE = """단시간 근로자(같은 일을 하는 직원보다 한 주에 짧게 일하기로 한 사람)는 계약으로 정한 시간을 넘겨 일하면, 하루 8시간이 안 돼도 통상임금의 50% 이상을 더 받아요."""
# 원래 일하기로 한 주말은 휴일이 아니다.
WEEKEND_NOTE = "주말이라고 모두 휴일근로는 아니에요. 원래 일하기로 한 날이면 평소 근무이고, 쉬기로 정한 휴일에 일했을 때 휴일근로예요."
# 제63조는 근로시간, 휴게, 휴일 규정만 뺀다. 야간근로 가산은 빠지지 않는다.
EXEMPT_NOTE = """관리ㆍ감독 업무를 하거나, 회사가 고용노동부장관의 승인을 받은 감시ㆍ단속 업무(경비 등)를 하면 연장ㆍ휴일근로의 가산 임금이 적용되지 않을 수 있어요.
직책 이름이 아니라 실제로 하는 일과 승인 여부에 따라 달라요.
이때도 야간근로의 가산 임금은 받아요."""
PREGNANT_NOTE = """임신 중인 근로자에게는 회사가 시간외근로를 시킬 수 없어요.
야간ㆍ휴일근로는 임신 중이면 본인의 명시적인 청구와 고용노동부장관의 인가가, 산후 1년이 지나지 않았으면 본인의 동의와 고용노동부장관의 인가가 있어야 해요.
이미 일했다면 수당은 아래와 같아요."""
_OVER = r"연장|야근|잔업|초과|추가"

REST_FORMULA = """주휴수당은 1주에 하루 주는 유급휴일의 임금이고, 시급 × 1일 소정근로시간으로 계산해요.
통상 근로자가 주 5일 일하는 회사라면 1일 소정근로시간은 1주 소정근로시간 ÷ 5일이고 최대 8시간이에요.
그 주에 일하기로 한 날을 모두 일해야 받고, 1주 소정근로시간이 평균 15시간 미만이면 적용되지 않아요.
"시급 12,000원으로 주 20시간 일하면 주휴수당은 얼마인가요?"처럼 시급과 1주 근로시간을 함께 물으면 금액을 계산해요."""

UNITS = {"억": 10**8, "천만": 10**7, "백만": 10**6, "만": 10**4, "천": 10**3, "원": 1}
NUMBER = r"\d[\d,]*(?:\.\d+)?"
UNIT = r"(?:억|천만|백만|만|천|원)"
MONEY = re.compile(rf"{NUMBER}\s*{UNIT}(?:\s*{NUMBER}\s*{UNIT})*(?:\s*원)?")
WAGE_KINDS = {"시급": r"시급|시간당", "월급": r"월급|월\s*(?=\d)|한\s*달에\s*(?=\d)", "연봉": r"연봉"}
PERIOD = re.compile(r"(\d+)\s*년(?:\s*(?:(\d+)\s*(?:개월|달)|(반)(?!도체|복)))?|(\d+)\s*(?:개월|달)")
HOURS = re.compile(r"(\d+(?:\.\d+)?)\s*시간(?!당)(?:\s*(?:(\d+)\s*분|(반)(?!복)))?|(\d+)\s*분")
# 숫자 뜻이 달라지거나 여러 번 곱해야 하는 말이 있으면 금액을 계산하지 않는다.
UNCLEAR = (
    r"일당|일급|주급|세후|실수령|씩|매일|매주|매달|매월|하루|이틀|사흘|나흘|일주일|부터|까지|이상|이하|미만|초과하|넘"
    r"|[한두세네] ?(번|시간|달|명|주)|년\s*(차|전|후|뒤)"
)
# 주휴수당은 하루와 한 주의 시간을 읽어야 해서 따로 둔다.
REST_UNCLEAR = r"일당|일급|주급|세후|실수령|한 ?달|매달|매월|부터|까지|이상|이하|미만|넘|[한두세네] ?(번|시간|명)|\d\s*주(?!일)(?!\s*\d)"
WEEK_HOURS = re.compile(r"(?:주당|일주일에|1주일에|1주에|1주|주에|주)\s*(\d+(?:\.\d+)?)\s*시간")
DAY_HOURS = re.compile(r"(?:하루에|하루|1일)\s*(\d+(?:\.\d+)?)\s*시간")
WEEK_DAYS = re.compile(r"(?:일주일에|1주일에|1주에|1주|주에|주)\s*([1-7])\s*일")
# "탄력적 근로시간제", "주 52시간제", "아파트"는 짧게 일한다는 말이 아니다.
_NOT_PART_TIME = "".join(rf"(?<!{word})(?<!{word} )" for word in ("근로", "근무", "탄력", "선택", "유연", r"[4-9]\d", r"\D8"))
PART_TIME = rf"아르바이트|알바|단시간|{_NOT_PART_TIME}시간제(?!한)|(?<!아)파트(?!장|너)"
FULL_TIME_NOTE = f"통상임금이 아닌 돈이 섞여 있지 않고 주 40시간(유급 주휴를 합쳐 월 {MONTH_HOURS}시간) 일한다고 보고 계산한, 세금을 떼기 전 금액이에요."


def won(value):
    return f"{int(value + Fraction(1, 2)):,}원"


def cents(value):
    """원 아래 둘째 자리까지 반올림한다. 화면에 보이는 숫자로 다시 계산해도 같은 값이 나온다."""
    return Fraction(int(value * 100 + Fraction(1, 2)), 100)


def won_cents(value):
    return f"{float(value):,.2f}".removesuffix(".00") + "원"


def plain(value):
    return f"{float(value):g}"


def read_money(text):
    parts = re.findall(rf"({NUMBER})\s*({UNIT})", text)
    sizes = [UNITS[unit] for _, unit in parts]
    if sizes != sorted(set(sizes), reverse=True):  # "3천600만원"처럼 읽는 법이 다른 금액
        return None
    value = sum(Fraction(number.replace(",", "")) * UNITS[unit] for number, unit in parts)
    return value if value > 0 and value.denominator == 1 else None


def read_wage(question, unclear=UNCLEAR):
    """임금 종류, 금액, 금액을 뺀 나머지 질문을 돌려준다. 확실하지 않으면 None."""
    found = list(MONEY.finditer(question))
    kinds = [kind for kind, pattern in WAGE_KINDS.items() if re.search(pattern, question)]
    if len(found) != 1 or len(kinds) != 1 or re.search(unclear, question):
        return None
    amount = read_money(found[0].group())
    if not amount or (kinds[0] != "시급" and re.search(PART_TIME, question)):
        return None
    return kinds[0], amount, question[:found[0].start()] + " " + question[found[0].end():]


def read_only(pattern, text):
    """숫자가 한 곳에만 있을 때 그 부분을 돌려준다."""
    found = list(pattern.finditer(text))
    if len(found) != 1 or re.search(r"\d", text[:found[0].start()] + text[found[0].end():]):
        return None
    return found[0]


def severance(question):
    wage = read_wage(question)
    period = wage and read_only(PERIOD, wage[2])
    if not period or wage[0] == "시급":
        return None
    years, months, half, only_months = period.groups()
    months = int(only_months) if only_months else int(years) * 12 + (6 if half else int(months or 0))
    if not 0 < months <= 600:
        return None
    if months < 12:
        return "일한 기간이 1년 미만이면 법으로 정한 퇴직금 대상이 아니에요."

    kind, amount, _ = wage
    monthly = amount / 12 if kind == "연봉" else amount
    ordinary = cents(monthly / MONTH_HOURS * 8)
    average = cents(monthly * 3 / 92)  # 3개월이 가장 긴 92일일 때. 89일이어도 통상임금보다 적다.
    length = " ".join(x for x in (f"{months // 12}년", f"{months % 12}개월" if months % 12 else "") if x)
    times = f"{months // 12}년" if months % 12 == 0 else f"({months}개월 ÷ 12개월)"
    first = f"연봉 {won(amount)}은 한 달에 {won(monthly)}이에요.\n" if kind == "연봉" else ""
    return f"""{kind} {won(amount)}으로 {length} 일했다면 퇴직금은 약 {won(ordinary * 30 * months / 12)}이에요.
{first}1일 통상임금 {won_cents(ordinary)}({won(monthly)} ÷ {MONTH_HOURS}시간 × 8시간)이 평균임금보다 많아서, 통상임금 × 30일 × {times}으로 계산했어요.
{FULL_TIME_NOTE}
통상임금이 아닌 돈이 섞여 있으면 이보다 적을 수 있지만, 평균임금으로 계산한 약 {won(average * 30 * months / 12)}보다 적지는 않아요.
정확한 금액은 입사일과 퇴사일, 마지막 3개월 임금에 따라 달라져요."""


def extra_work(question, premium=True):
    wage = read_wage(question)
    # "주 52시간제"의 숫자는 더 일한 시간이 아니다.
    time = wage and read_only(HOURS, re.sub(r"주 ?(40|52) ?시간제", "", wage[2]))
    if not time:
        return None
    hours, minutes, half, only_minutes = time.groups()
    if only_minutes:
        hours = Fraction(int(only_minutes), 60)
    else:
        hours = Fraction(hours) + (Fraction(1, 2) if half else Fraction(int(minutes or 0), 60))
    night = "야간" in question
    holiday = re.search(r"(?<!주)휴일", question) or re.search(r"주말", question)
    over = re.search(_OVER, question)
    if not 0 < hours <= (24 if holiday else 200):
        return None
    # 휴일 연장근로는 앞서 일한 시간을, 주말은 휴일인지를 알아야 한다.
    weekend = "주말" in question
    if premium and ((holiday and over) or (weekend and (hours > 8 or holiday[0] == "주말"))):
        return None

    kind, amount, _ = wage
    monthly = amount / 12 if kind == "연봉" else amount
    hourly = amount if kind == "시급" else cents(monthly / MONTH_HOURS)
    parts = []  # (이름, 시간, 배수)
    if not premium:
        parts.append(("더 일한 시간", hours, Fraction(1)))
    elif holiday:
        parts.append(("휴일근로", min(hours, 8), Fraction(3, 2)))
        if hours > 8:
            parts.append(("휴일근로 8시간을 넘은 시간", hours - 8, Fraction(2)))
    elif over:
        parts.append(("연장근로", hours, Fraction(3, 2)))
    else:
        parts.append(("일한 시간", hours, Fraction(1)))
    if premium and night:
        parts.append(("야간근로 가산", hours, Fraction(1, 2)))
    total = sum(hourly * h * rate for _, h, rate in parts)

    least = " 이상" if premium else ""
    lines = [f"{kind} {won(amount)}이면 더 일한 시간에 {won(total)}{least}을 받아요."]
    if kind != "시급":
        year = f"연봉 {won(amount)} ÷ 12개월" if kind == "연봉" else won(amount)
        lines.append(f"시간당 통상임금은 {year} ÷ {MONTH_HOURS}시간 = {won_cents(hourly)}이에요.")
    for name, h, rate in parts:
        times = "" if rate == 1 else f" × {plain(rate)}"
        lines.append(f"{name}: {won_cents(hourly)} × {show_hours(h)}{times} = {won(hourly * h * rate)}.")
    if premium and over and not night:
        lines.append(f"오후 10시를 넘겨 일한 시간에는 1시간에 {won(hourly / 2)}이 더 붙어요.")
    lines.append(FULL_TIME_NOTE if kind != "시급" else "시급이 통상임금과 같다고 보고 계산한, 세금을 떼기 전 금액이에요.")
    lines.append(FIVE_OR_MORE if premium else PLAIN_NOTE)
    return "\n".join(lines)


def show_hours(hours):
    return f"{plain(hours)}시간" if (hours * 100).denominator == 1 else f"({int(hours * 60)}분 ÷ 60분)"


def read_week_hours(text):
    """"주 20시간" 또는 "하루 4시간 주 5일"에서 1주 소정근로시간을 읽는다."""
    week = read_only(WEEK_HOURS, text)
    if week:
        return Fraction(week[1])
    day, days = list(DAY_HOURS.finditer(text)), list(WEEK_DAYS.finditer(text))
    if len(day) != 1 or len(days) != 1 or re.search(r"\d", WEEK_DAYS.sub("", DAY_HOURS.sub("", text))):
        return None
    return Fraction(day[0][1]) * int(days[0][1]) if Fraction(day[0][1]) <= 8 else None


def weekly_rest(question):
    wage = read_wage(question, REST_UNCLEAR)
    week = wage and wage[0] == "시급" and read_week_hours(wage[2])
    if not week or week > 52:
        return None
    if week < 15:
        return "1주 소정근로시간이 평균 15시간 미만이면 법으로 정한 주휴수당 대상이 아니에요."
    hourly = wage[1]
    day = min(week, 40) / 5
    limit = " 40시간까지만 계산했어요." if week > 40 else ""
    return f"""시급 {won(hourly)}으로 주 {plain(week)}시간 일하면 주휴수당은 1주에 {won(hourly * day)}이에요.
1일 소정근로시간 {plain(day)}시간({plain(min(week, 40))}시간 ÷ 5일)에 시급을 곱했어요.{limit}
통상 근로자가 주 5일 일하는 회사이고, 주휴수당이 시급에 들어 있지 않을 때의 세금을 떼기 전 금액이에요.
그 주에 일하기로 한 날을 모두 일해야 받아요."""


def calculate(question: str, premium: bool = True) -> tuple[str, tuple[str, ...]] | None:
    """계산을 묻는 질문이면 (답, 근거 조항의 이름), 아니면 None.

    상시 4명 이하 회사는 가산 임금이 적용되지 않으므로 premium을 False로 준다.
    """
    if re.search(OTHER_TOPICS, question):
        return None
    if re.search(WEEKLY_REST, question):
        return weekly_rest(question) or REST_FORMULA, REST_LAWS
    if re.search(SEVERANCE, question):
        return severance(question) or SEVERANCE_FORMULA, SEVERANCE_LAWS
    if re.search(EXTRA_WORK, question):
        exempt = premium and re.search(EXEMPT, question)
        # 연장ㆍ휴일 가산을 받는지 모르는 사람에게는 금액을 말하지 않는다. 야간 가산은 그대로 받는다.
        only_night = "야간" in question and not re.search(rf"{_OVER}|(?<!주)휴일|주말", question)
        answer = extra_work(question, premium) if not exempt or only_night else None
        if not answer:
            answer = EXTRA_FORMULA if premium else PLAIN_FORMULA
            if premium and "주말" in question:
                answer = f"{WEEKEND_NOTE}\n{answer}"
        laws = EXTRA_LAWS if premium else PLAIN_LAWS
        if premium and re.search(PART_TIME, question) and re.search(_OVER, question):
            answer, laws = f"{PART_TIME_NOTE}\n{answer}", PART_TIME_LAWS + laws
        if exempt:
            answer, laws = f"{EXEMPT_NOTE}\n{answer}", EXEMPT_LAWS + laws
        if re.search(PREGNANT, question):
            answer, laws = f"{PREGNANT_NOTE}\n{answer}", PREGNANT_LAWS + laws
        return answer, laws
    return None
