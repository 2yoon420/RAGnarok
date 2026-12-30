"""AI가 만든 글을 화면에 보내기 전에 코드로 확인한다."""
import re

# '사기'는 '회사 기준'을 붙여 쓴 '회사기준'이나 '사기업'에도 들어 있어, 낱말의 시작일 때만 찾는다.
_BANNED = re.compile(r"위법|불법|(?<![가-힣])사기(?!업)")

# 날짜의 점은 소수점이 아니다. "2026. 3. 1.", "2026.3", "3.1.부터"
_DATE = (r"(?<!\d)(?:\d{2,4}\.\s*\d{1,2}\.\s*\d{1,2}|(?:19|20)\d\d\.\s*\d{1,2}"
         r"|\d{1,2}\.\s*\d{1,2}(?=\.\s*(?:부터|까지|[~∼\-])))(?!\d)")
_TIME = r"\d{1,2}:\d{2}"
# 쉼표는 세 자리씩 끊은 것만 한 숫자로 본다. "3.2026년"의 3은 줄 번호다
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(?!(?:19|20)\d\d)\d+)?"
# "10만 5천 원"에서 "10만"만 떼면 금액이 달라진다. "만 18세"와 "천안"은 금액이 아니다
_BIG = r"[^\S\n]?(?!만\s*\d+\s*세)[십백천만억]+(?![가-힣])|[^\S\n]?[십백천만억]+(?=[원명여건개])"
_AMOUNT = rf"{_NUMBER}(?:(?:{_BIG})(?:[^\S\n]?{_NUMBER}(?:{_BIG}))*(?:[^\S\n]?{_NUMBER}(?=[^\S\n]?원))?)?"

_NUMBERS = re.compile(rf"{_DATE}|{_TIME}|{_NUMBER}")
_WHOLE = re.compile(rf"(?P<date>{_DATE})|{_TIME}|{_AMOUNT}")
_UNIT = re.compile(r"(?<=\d)[^\S\n]*(개월|시간|분기)")  # "3개", "8시", "1분"으로 끊으면 뜻이 달라진다
_LINE_NUMBER = re.compile(r"^([^\S\n]*)(\d{1,2})\.", re.MULTILINE)


def _hide_line_numbers(document: str) -> str:
    """"1.3개월"의 1이 줄 번호면 점을 지워 소수로 보지 않게 한다. 앞뒤 번호의 줄이 있을 때만 줄 번호로 본다."""
    found = {int(line[2]) for line in _LINE_NUMBER.finditer(document)}
    return _LINE_NUMBER.sub(lambda line: f"{line[1]}{line[2]} " if {int(line[2]) - 1, int(line[2]) + 1} & found else line[0],
                            document)


def _numbers(text: str) -> list[str]:
    return ["".join(number.split()) for number in _NUMBERS.findall(text)]


def _inside_numbers(document: str) -> set[int]:
    """숫자나 단위의 가운데라서 자르면 안 되는 자리. 예: "110만 원"에서 "10만 원"이 시작하는 자리"""
    plain = _hide_line_numbers(document)
    spans = [found.span() for found in _WHOLE.finditer(plain) if not found["date"]]
    spans += [found.span(1) for found in _UNIT.finditer(plain)]
    inside = {place for start, end in spans for place in range(start + 1, end)}
    return inside | {found.start() for found in re.finditer(r"(?<=\d)(?=\d)", document)}


def has_quote(document: str, quote: str) -> bool:
    """문장이 원문에 그대로 있는지 본다. 띄어쓰기와 줄바꿈 차이는 봐준다.

    숫자의 일부만 맞거나, 띄어쓰기를 빼서 다른 숫자가 된 인용은 받지 않는다.
    """
    target = "".join(quote.split())
    if not target:
        return False
    places = [place for place, letter in enumerate(document) if not letter.isspace()]
    letters = "".join(document[place] for place in places)
    found = letters.find(target)
    inside = _inside_numbers(document) if found >= 0 else set()
    while found >= 0:
        start, end = places[found], places[found + len(target) - 1] + 1
        if not {start, end} & inside and _numbers(document[start:end]) == _numbers(quote):
            return True
        found = letters.find(target, found + 1)  # 같은 글자가 뒤에 온전한 숫자로 또 있을 수 있다
    return False


def has_banned_word(text: str | None) -> bool:
    """위법이나 사기라고 단정할 수 있는 말이 있는지 본다."""
    return bool(text and _BANNED.search(text))
