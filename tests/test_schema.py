import pytest
from pydantic import ValidationError

from rag.schema import (
    CATEGORIES,
    STATUSES,
    CompareItem,
    CompareResult,
    employees_for,
    make_result,
)

SECRET = "문서에만 있는 문장"


def make_item(**changes) -> CompareItem:
    values = {
        "category": "임금",
        "status": "일치",
        "title": "월급 300만 원",
        "explanation": None,
        "posting": None,
        "posting_quote": None,
        "contract": None,
        "contract_quote": None,
        "question": None,
        "sources": [],
    }
    return CompareItem(**(values | changes))


def test_항목은_18개이고_겹치지_않는다():
    assert len(CATEGORIES) == len(set(CATEGORIES)) == 18


@pytest.mark.parametrize(
    ("size", "employees"), [("모름", 1), ("4명 이하", 1), ("5~29명", 5), ("30명 이상", 30)]
)
def test_회사_규모를_숫자로_바꾼다(size, employees):
    assert employees_for(size) == employees


def test_없는_회사_규모는_오류이고_받은_값을_보여_주지_않는다():
    with pytest.raises(ValueError) as error:
        employees_for(SECRET)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("field", ["category", "status"])
def test_없는_항목이나_상태는_오류이고_받은_값을_보여_주지_않는다(field):
    with pytest.raises(ValidationError) as error:
        make_item(**{field: SECRET})
    assert SECRET not in str(error.value)


def test_확인할_개수는_불리_빠짐_재확인의_합이다():
    result = make_result([make_item(status=status) for status in (*STATUSES, "불리")])
    assert result.counts == {"불리": 2, "빠짐": 1, "재확인": 1, "우대": 1, "일치": 1, "추가": 1}
    assert result.check_count == 4


def test_결과가_없으면_개수는_모두_0이다():
    result = make_result([])
    assert result.counts == dict.fromkeys(STATUSES, 0)
    assert result.check_count == 0


@pytest.mark.parametrize("changes", [{"check_count": 5}, {"counts": dict.fromkeys(STATUSES, 0)}])
def test_개수가_항목과_다르면_오류이고_문서_내용을_보여_주지_않는다(changes):
    values = make_result([make_item(status="불리", posting_quote=SECRET)]).model_dump()
    with pytest.raises(ValidationError) as error:
        CompareResult.model_validate(values | changes)
    assert SECRET not in str(error.value)
