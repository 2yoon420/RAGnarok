import pytest

from rag.scope import (
    EQUALITY,
    EQUALITY_DECREE,
    FIXED_TERM,
    HIRING,
    HIRING_DECREE,
    HOLIDAY_RULE,
    LABOR,
    LABOR_DECREE,
    MINIMUM_WAGE,
    RETIREMENT,
    RETIREMENT_DECREE,
    find_scope,
    is_known_law,
)


@pytest.mark.parametrize(
    ("law", "article", "paragraph", "employees"),
    [
        # 같은 조문도 항마다 다르다
        (LABOR, "제55조", 1, 1),
        (LABOR, "제55조", 2, 5),
        (LABOR, "제19조", 1, 1),
        (LABOR, "제19조", 2, 5),
        (LABOR, "제23조", 1, 5),
        (LABOR, "제23조", 2, 1),
        (LABOR, "제65조", 2, 5),
        (LABOR, "제65조", 3, 1),
        (LABOR, "제70조", 1, 5),
        (LABOR, "제70조", 2, 1),
        (LABOR, "제70조", 3, 1),
        # 범위로 적힌 조항
        (LABOR, "제13조", None, 1),
        (LABOR, "제14조", None, 5),
        (LABOR, "제21조", None, 1),
        (LABOR, "제43조의2", 1, 1),
        (LABOR, "제46조", 1, 5),
        (LABOR, "제92조", None, 1),
        # 제76조만 있고 제76조의2(직장 내 괴롭힘)는 별표에 없다
        (LABOR, "제76조", None, 1),
        (LABOR, "제76조의2", None, 5),
        (LABOR, "제74조의2", 1, 5),
        # 별표에 없는 조항과 조문 안에 인원이 적힌 조항
        (LABOR, "제50조", 1, 5),
        (LABOR, "제56조", 1, 5),
        (LABOR, "제60조", 1, 5),
        (LABOR, "제93조", None, 10),
        # 일부 호만 적용되면 5
        (LABOR, "제110조", None, 5),
        (FIXED_TERM, "제16조", None, 5),
        (FIXED_TERM, "제17조", None, 5),
        (FIXED_TERM, "제24조", 2, 5),
        (FIXED_TERM, "제24조", 3, 1),
        (FIXED_TERM, "제24조", 6, 1),
        (FIXED_TERM, "제4조", 1, 5),
        (FIXED_TERM, "제5조", None, 1),
        (FIXED_TERM, "제19조", None, 1),
        (HIRING, "제4조", 3, 30),
        (RETIREMENT, "제4조", 1, 1),
        (RETIREMENT, "제18조의2", 1, 300),
        (MINIMUM_WAGE, "제5조", 2, 1),
        # 시행령은 근거가 되는 법 조항을 따른다
        (LABOR_DECREE, "제8조", None, 1),
        (LABOR_DECREE, "제30조", 1, 1),
        (LABOR_DECREE, "제30조", 2, 5),
        (LABOR_DECREE, "제7조의2", 3, 1),
        (LABOR_DECREE, "제26조", None, 5),
        (LABOR_DECREE, "제27조의2", None, 1),
        (LABOR_DECREE, "제33조", None, 5),
        (LABOR_DECREE, "제43조", 3, 1),
        (LABOR_DECREE, "제9조", 1, None),
        (LABOR_DECREE, "제10조", 1, None),
        (RETIREMENT_DECREE, "제3조", 1, 1),
        (RETIREMENT_DECREE, "제14조", 1, 1),
        (EQUALITY_DECREE, "제11조", 1, 1),
        (HIRING_DECREE, "제2조", None, 30),
        (HOLIDAY_RULE, "제2조", None, 5),
        (HOLIDAY_RULE, "제4조", None, None),
        # 최소 인원으로 나타낼 수 없거나 확인하지 못한 것
        (RETIREMENT, "제23조", 1, 1),
        (RETIREMENT, "제23조의2", 1, None),
        (RETIREMENT, "제25조", 1, None),
        (RETIREMENT_DECREE, "제16조", 1, None),
        (EQUALITY, "제17조의3", 1, None),
        (EQUALITY_DECREE, "제4조", 1, None),
        ("모르는 법", "제1조", None, None),
    ],
)
def test_조항의_적용_규모(law, article, paragraph, employees):
    assert find_scope(law, article, paragraph).min_employees == employees


def test_조건이_붙은_조항은_비고에_적는다():
    assert "임산부" in find_scope(LABOR, "제65조", 1).note
    assert "제4호" in find_scope(FIXED_TERM, "제16조").note


def test_퇴직급여법_시행령도_조각을_만든다():
    # 표에 없는 법은 rag/split.py가 조각을 만들지 않는다
    assert is_known_law(RETIREMENT_DECREE)
