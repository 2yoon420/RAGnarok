"""AI가 만든 글을 화면에 보내기 전에 코드로 확인한다."""
import re

# '사기'는 '회사 기준'을 붙여 쓴 '회사기준'이나 '사기업'에도 들어 있어, 낱말의 시작일 때만 찾는다.
_BANNED = re.compile(r"위법|불법|(?<![가-힣])사기(?!업)")


def has_quote(document: str, quote: str) -> bool:
    """문장이 원문에 그대로 있는지 본다. 띄어쓰기와 줄바꿈 차이는 봐준다."""
    target = "".join(quote.split())
    return bool(target) and target in "".join(document.split())


def has_banned_word(text: str | None) -> bool:
    """위법이나 사기라고 단정할 수 있는 말이 있는지 본다."""
    return bool(text and _BANNED.search(text))
