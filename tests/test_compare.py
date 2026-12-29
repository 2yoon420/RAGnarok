import json

import pytest

from rag.compare import EXAMPLE_WARNING, UNKNOWN_SIZE_WARNING, compare_contract
from rag.schema import CHECK_STATUSES, SIZE_TO_EMPLOYEES, STATUSES, CompareResult

SIZES = list(SIZE_TO_EMPLOYEES)


def law_titles(result: dict) -> set[str]:
    return {source["title"] for item in result["items"] for source in item["sources"]}


@pytest.mark.parametrize("size", SIZES)
def test_예시_결과가_형식에_맞고_JSON으로_바뀐다(size):
    result = compare_contract("공고", "계약서", size)
    CompareResult.model_validate(json.loads(json.dumps(result, ensure_ascii=False)))


def test_필드_이름과_순서가_PRD와_같다():
    result = compare_contract("공고", "계약서", "30명 이상")
    assert list(result) == ["mode", "warning", "check_count", "counts", "suggestions", "items"]
    assert list(result["counts"]) == ["불리", "빠짐", "재확인", "우대", "일치"]
    assert list(result["items"][0]) == [
        "category",
        "status",
        "title",
        "explanation",
        "posting",
        "posting_quote",
        "contract",
        "contract_quote",
        "question",
        "sources",
    ]
    assert list(result["items"][0]["sources"][0]) == [
        "kind",
        "title",
        "summary",
        "text",
        "scope",
        "url",
        "page",
    ]


def test_다섯_상태가_모두_있고_개수가_항목과_같다():
    result = compare_contract("공고", "계약서", "5~29명")
    found = [item["status"] for item in result["items"]]
    assert set(found) == set(STATUSES)
    assert result["counts"] == {status: found.count(status) for status in STATUSES}
    assert result["check_count"] == sum(status in CHECK_STATUSES for status in found)


@pytest.mark.parametrize("size", SIZES)
def test_예시임을_알리고_모름일_때만_규모_안내를_더한다(size):
    warning = compare_contract("공고", "계약서", size)["warning"]
    assert EXAMPLE_WARNING in warning
    assert (UNKNOWN_SIZE_WARNING in warning) == (size == "모름")


@pytest.mark.parametrize("size", SIZES)
def test_채용절차법은_30명_이상일_때만_나온다(size):
    titles = law_titles(compare_contract("공고", "계약서", size))
    assert ("채용절차법 제4조제3항" in titles) == (size == "30명 이상")
    assert "근로기준법 제17조제1항" in titles


def test_우대와_일치에는_법령을_붙이지_않는다():
    for item in compare_contract("공고", "계약서", "30명 이상")["items"]:
        if item["status"] not in CHECK_STATUSES:
            assert item["sources"] == []


def test_설명과_물어볼_말에_단정하는_말이_없다():
    for item in compare_contract("공고", "계약서", "30명 이상")["items"]:
        text = f"{item['explanation']} {item['question']}"
        assert not any(word in text for word in ("위법", "불법", "사기"))


def test_없는_회사_규모는_오류이고_입력을_보여_주지_않는다():
    with pytest.raises(ValueError) as error:
        compare_contract("비밀 공고", "비밀 계약서", "under5")
    assert "비밀" not in str(error.value)
    assert "under5" not in str(error.value)
