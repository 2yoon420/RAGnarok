import pytest

from app.checks import has_banned_word, has_quote


@pytest.mark.parametrize("quote, expected", [
    ("계약기간은 1년", True),
    ("계약기간은\n 1 년", True),
    ("계약기간은 2년", False),
    ("  ", False),
])
def test_인용_문장이_원문에_있는지_본다(quote, expected):
    assert has_quote("제1조 계약기간은 1년으로 한다.", quote) is expected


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
