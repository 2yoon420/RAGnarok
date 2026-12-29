"""비교 결과를 주고받는 형식. 항목, 상태, 회사 규모의 이름도 여기에만 적는다."""

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, model_validator

# 고용 형태는 계약서의 계약기간과 비교하고, 식대에는 교통비 같은 수당도 포함한다.
Category = Literal[
    "고용 형태",
    "수습 기간",
    "수습급여",
    "임금",
    "포괄임금",
    "임금 지급방법",
    "식대",
    "근로시간",
    "휴게시간",
    "휴일",
    "연차",
    "육아휴직",
    "근무 장소",
    "업무내용",
    "위약금",
    "복지",
    "퇴직금",
    "4대보험",
]
# 중립: 계약서에만 있고 유리하지도 불리하지도 않은 조건
Status = Literal["불리", "빠짐", "재확인", "우대", "일치", "중립"]
CompanySize = Literal["모름", "4명 이하", "5~29명", "30명 이상"]

CATEGORIES: tuple[str, ...] = get_args(Category)
STATUSES: tuple[str, ...] = get_args(Status)

# 사용자가 확인해야 하는 상태. check_count는 이 셋의 합이다.
CHECK_STATUSES = ("불리", "빠짐", "재확인")

# 회사 규모를 숫자로 바꾼 값. 법령의 적용 규모가 이 값 이하일 때만 보여 준다.
SIZE_TO_EMPLOYEES: dict[str, int] = {
    "모름": 1,
    "4명 이하": 1,
    "5~29명": 5,
    "30명 이상": 30,
}


def employees_for(company_size: str) -> int:
    """회사 규모를 기준 숫자로 바꾼다. 정해진 네 값이 아니면 ValueError."""
    if company_size not in SIZE_TO_EMPLOYEES:
        # 문서를 잘못 넣었을 수도 있으므로 받은 값은 메시지에 넣지 않는다.
        raise ValueError(f"company_size는 다음 중 하나여야 합니다: {', '.join(SIZE_TO_EMPLOYEES)}")
    return SIZE_TO_EMPLOYEES[company_size]


class _Base(BaseModel):
    # 형식 오류 메시지에 공고나 계약서 내용이 나오지 않게 한다.
    model_config = ConfigDict(hide_input_in_errors=True)


class Source(_Base):
    """근거 법령. 저장된 값만 담고 LLM이 쓴 글은 넣지 않는다."""

    kind: Literal["law", "pdf"]
    title: str
    summary: str | None
    text: str
    scope: str | None
    url: str | None
    page: int | None


class CompareItem(_Base):
    category: Category
    status: Status
    title: str
    explanation: str | None
    posting: str | None
    posting_quote: str | None
    contract: str | None
    contract_quote: str | None
    question: str | None
    sources: list[Source]


def count_statuses(items: list[CompareItem]) -> dict[str, int]:
    """상태별 개수. 없는 상태도 0으로 넣는다."""
    return {status: sum(item.status == status for item in items) for status in STATUSES}


def count_checks(counts: dict[str, int]) -> int:
    return sum(counts[status] for status in CHECK_STATUSES)


class CompareResult(_Base):
    mode: Literal["llm", "rule"]
    warning: str | None
    check_count: int
    counts: dict[Status, int]
    suggestions: list[str]
    items: list[CompareItem]

    @model_validator(mode="after")
    def _counts_match_items(self) -> "CompareResult":
        counts = count_statuses(self.items)
        if self.counts != counts or self.check_count != count_checks(counts):
            raise ValueError("counts 또는 check_count가 items와 다릅니다")
        return self


def make_result(items: list[CompareItem], warning: str | None = None) -> CompareResult:
    """개수를 items에서 계산해 결과를 만든다. 개수를 손으로 적지 않는다."""
    counts = count_statuses(items)
    return CompareResult(
        mode="llm",
        warning=warning,
        check_count=count_checks(counts),
        counts=counts,
        suggestions=[],
        items=items,
    )
