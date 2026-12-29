"""금액, 기간, 시각처럼 숫자로 비교할 수 있는 조건을 코드로 비교한다.

확실히 비교할 수 있을 때만 상태를 돌려준다. 숫자를 읽지 못하면 None이다.
"""

import re
from fractions import Fraction

_DIGITS = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_SMALL = {"십": 10, "백": 100, "천": 1000}
_LARGE = {"만": 10_000, "억": 100_000_000}
_MONTH_WORDS = {
    "한": 1, "두": 2, "석": 3, "세": 3, "넉": 4, "네": 4, "다섯": 5, "여섯": 6,
    "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "열두": 12,
}  # fmt: skip
_AMOUNT = re.compile(r"((?:\d[\d,.]*|[일이삼사오육칠팔구십백천])[\d,.\s일이삼사오육칠팔구십백천만억]*)\s*원")
_PAY_UNITS = (
    ("시", r"시급|시간급|시간당"),
    ("일", r"일급|일당|하루"),
    ("연", r"연봉|연간|연 |매년"),
    ("월", r"월급|월 |매월|매달|월(?=\d)|한 달"),
)
# 한쪽에만 있으면 금액의 기준이 달라 바로 비교할 수 없는 말
_PAY_CONDITIONS = ("세후", "실수령", "퇴직금 포함", "퇴직금을 포함", "상여", "성과급", "수당 포함", "식대 포함")


def _amount(text: str) -> Fraction | None:
    """'3,600만', '2,800,000', '이백팔십만' → 원"""
    text = re.sub(r"[,\s]", "", text)
    total, section, number = Fraction(0), Fraction(0), None
    for token in re.findall(r"\d+(?:\.\d+)?|.", text):
        if token[0].isdigit():
            number = Fraction(token)
        elif token in _DIGITS:
            number = Fraction(_DIGITS[token])
        elif token in _SMALL:
            section += (1 if number is None else number) * _SMALL[token]
            number = None
        elif token in _LARGE:
            section += number or 0
            total += (section or 1) * _LARGE[token]
            section, number = Fraction(0), None
        else:
            return None
    return (total + section + (number or 0)) or None


def _pay(text: str) -> tuple[str, Fraction] | None:
    """(기준, 금액). 연봉은 12로 나눠 월로 바꾼다. 금액이 여러 개이고 서로 다르면 None."""
    found = set()
    end = 0
    unit = None
    for match in _AMOUNT.finditer(text):
        amount = _amount(match[1])
        if amount is None:
            return None
        before = text[end : match.start()] + " "
        units = [(m.start(), name) for name, p in _PAY_UNITS for m in re.finditer(p, before)]
        # 금액 바로 앞에 있는 기준을 쓴다. 없으면 앞 금액의 기준을 이어 쓴다.
        unit = max(units)[1] if units else unit
        end = match.end()
        found.add(("월", amount / 12) if unit == "연" else (unit, amount))
    if not found or any(name is None for name, _ in found):
        return None
    names = {name for name, _ in found}
    amounts = [amount for _, amount in found]
    if len(names) > 1 or max(amounts) - min(amounts) >= 10:
        return None
    return names.pop(), amounts[0]


def _by_order(posting: Fraction, contract: Fraction, more_is_better: bool) -> str:
    if abs(posting - contract) < Fraction(1, 1000):
        return "일치"
    return "우대" if (contract > posting) == more_is_better else "불리"


def compare_pay(posting: str, contract: str) -> str | None:
    """임금 비교. 둘 다 금액이 있는데 기준이 다르면 재확인."""
    if not (_AMOUNT.search(posting) and _AMOUNT.search(contract)):
        return "재확인"
    first, second = _pay(posting), _pay(contract)
    if first is None or second is None or first[0] != second[0]:
        return "재확인"
    if any((word in posting) != (word in contract) for word in _PAY_CONDITIONS):
        return "재확인"
    # 연봉을 12로 나누며 생긴 끝자리 차이는 같은 금액으로 본다.
    if abs(first[1] - second[1]) < 10:
        return "일치"
    return _by_order(first[1], second[1], more_is_better=True)


_ALLOWANCE = r"식대|식비|점심값|중식|교통비|통신비|수당|계발비|지원금"


def _allowances(text: str) -> set[str]:
    """수당의 이름. 이름 없이 금액만 있으면 항목 이름인 식대로 본다."""
    found = re.findall(_ALLOWANCE, text)
    return {"식대" if kind in ("식비", "점심값", "중식") else kind for kind in found} or {"식대"}


def lacks_allowance(posting: str, contract: str, contract_quote: str | None = None) -> bool:
    """공고에서 준다고 한 수당 가운데 계약서에 없는 것이 있는가."""
    if contract_quote and not re.search(_ALLOWANCE, contract):
        contract = contract_quote  # 값에 이름이 없으면 원문 문장에서 찾는다
    return not _allowances(posting) <= _allowances(contract)


def compare_allowance(posting: str, contract: str) -> str | None:
    """같은 이름의 수당 하나씩을 금액으로 비교한다. 여러 개이거나 이름이 다르면 None."""

    first, second = _pay(posting), _pay(contract)
    if first is None or second is None or first[0] != second[0]:
        return None
    names = _allowances(posting), _allowances(contract)
    if names[0] != names[1] or len(names[0]) != 1:
        return None
    if any("포함" in text for text in (posting, contract)):
        return None
    return _by_order(first[1], second[1], more_is_better=True)


def _period(text: str) -> tuple[str, Fraction] | None:
    """'3개월', '석 달', '1년' → ('월', 수), '90일' → ('일', 수)"""
    found = set()
    for number, unit in re.findall(r"(\d+)\s*(개월|달|년|일|주)(?![가-힣]*요일)", text):
        found.add({"년": ("월", int(number) * 12), "일": ("일", int(number)), "주": ("일", int(number) * 7)}.get(unit, ("월", int(number))))
    for word in re.findall(rf"({'|'.join(sorted(_MONTH_WORDS, key=len, reverse=True))})\s?달", text):
        found.add(("월", _MONTH_WORDS[word]))
    if len(found) != 1:
        return None
    unit, number = found.pop()
    return unit, Fraction(number)


def compare_probation(posting: str, contract: str) -> str | None:
    first, second = _period(posting), _period(contract)
    if first is None or second is None:
        return None
    if first[0] != second[0]:
        return "재확인"
    return _by_order(first[1], second[1], more_is_better=False)


def _clock(text: str) -> tuple[int, int] | None:
    """'09:00~18:00', '오전 9시부터 오후 6시까지' → (시작 분, 끝 분). 범위가 하나일 때만."""
    times = []
    for half, hour, minute, half_hour in re.findall(
        r"(오전|오후|낮|밤)?\s*(\d{1,2})\s*(?::|시(?!간))\s*(?:(\d{1,2})\s*분?|(반))?", text
    ):
        value = int(hour) * 60 + (30 if half_hour else int(minute or 0))
        if half in ("오후", "낮", "밤") and int(hour) < 12:
            value += 12 * 60
        times.append(value)
    return (times[0], times[1]) if len(times) == 2 else None


def _weekdays(text: str) -> str | None:
    match = re.search(r"([월화수목금토일])(?:요일)?\s*[~∼～\-–부터]+\s*([월화수목금토일])(?![가-힣]*\d)", text)
    if match:
        return f"{match[1]}~{match[2]}"
    match = re.search(r"(?:주|매주)\s*(\d)\s*일", text)
    return {"5": "월~금", "6": "월~토"}.get(match[1]) if match else None


def _weekly_hours(text: str) -> Fraction | None:
    found = set(re.findall(r"(?:주|1주|한 주)\s*(?:당\s*)?(\d+(?:\.\d+)?)\s*시간", text))
    return Fraction(found.pop()) if len(found) == 1 else None


def compare_hours(posting: str, contract: str) -> str | None:
    """근로시간 비교. 하루나 한 주의 시간이 늘면 불리, 시각만 옮겨지면 재확인."""
    days = _weekdays(posting), _weekdays(contract)
    if None not in days and days[0] != days[1]:
        return None
    first, second = _clock(posting), _clock(contract)
    if first and second:
        if first == second:
            return "일치"
        lengths = [(end - start) % (24 * 60) for start, end in (first, second)]
        return "재확인" if lengths[0] == lengths[1] else _by_order(
            Fraction(lengths[0]), Fraction(lengths[1]), more_is_better=False
        )
    weekly = _weekly_hours(posting), _weekly_hours(contract)
    if None not in weekly:
        return _by_order(weekly[0], weekly[1], more_is_better=False)
    return None


def _minutes(text: str) -> Fraction | None:
    clock = _clock(text)
    if clock:
        return Fraction((clock[1] - clock[0]) % (24 * 60))
    match = re.search(r"(\d+)\s*시간(?:\s*(\d+)\s*분|\s*(반))?", text)
    if match:
        return Fraction(int(match[1]) * 60 + (30 if match[3] else int(match[2] or 0)))
    match = re.search(r"(\d+)\s*분", text)
    return Fraction(match[1]) if match else None


def compare_break(posting: str, contract: str) -> str | None:
    first, second = _minutes(posting), _minutes(contract)
    if first is None or second is None:
        return None
    # 쉬는 시간이 늘면 퇴근이 늦어질 수도 있어 좋다고 정하지 않는다.
    return "일치" if first == second else "불리" if second < first else "재확인"


def compare_leave(posting: str, contract: str) -> str | None:
    first, second = (re.findall(r"(\d+)\s*일", text) for text in (posting, contract))
    if len(first) != 1 or len(second) != 1:
        return None
    return _by_order(Fraction(first[0]), Fraction(second[0]), more_is_better=True)


def compare_rate(posting: str, contract: str) -> str | None:
    """수습급여의 비율. '전액'과 '감액 없음'은 100%로 본다."""

    def rate(text: str) -> Fraction | None:
        found = {Fraction(n) for n in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)", text)}
        if not found and re.search(r"전액|감액\s*(?:없|하지)", text):
            found = {Fraction(100)}
        # '10% 감액'은 받는 비율이 아니라 깎는 비율이다.
        if len(found) != 1 or (re.search(r"감액|감급|삭감|공제", text) and found != {Fraction(100)}):
            return None
        return found.pop()

    first, second = rate(posting), rate(contract)
    if first is None or second is None:
        return None
    return _by_order(first, second, more_is_better=True)


COMPARERS = {
    "임금": compare_pay,
    "식대": compare_allowance,
    "수습 기간": compare_probation,
    "수습급여": compare_rate,
    "근로시간": compare_hours,
    "휴게시간": compare_break,
    "연차": compare_leave,
}


def with_pay_unit(value: str, quote: str | None) -> str:
    """값에 금액만 있고 월급인지 시급인지 없으면, 그 기준이 적힌 원문 문장을 쓴다."""
    if quote and _AMOUNT.search(value) and not any(re.search(p, value + " ") for _, p in _PAY_UNITS):
        return quote
    return value


def compare_numbers(category: str, posting: str, contract: str) -> str | None:
    """코드로 정한 상태. 숫자로 비교할 수 없는 항목이면 None."""
    comparer = COMPARERS.get(category)
    return comparer(posting, contract) if comparer else None
