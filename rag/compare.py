"""공고와 계약서 비교. 지금은 화면을 먼저 만들 수 있도록 예시 결과만 돌려준다."""

from rag.schema import CompareItem, Source, employees_for, make_result

EXAMPLE_WARNING = "예시 결과입니다. 입력한 공고와 계약서를 비교한 결과가 아닙니다."
UNKNOWN_SIZE_WARNING = (
    "회사 규모를 몰라 모든 회사에 적용되는 법만 찾았습니다. 규모를 고르면 더 찾을 수 있습니다."
)

# 예시에 쓰는 법령: (적용되는 최소 인원, 근거). 원문은 시행 중인 조문을 그대로 옮겼다.
# 적용 규모의 근거: 근로기준법 시행령 별표 1, 채용절차법 제3조
_LAW_CONDITIONS = (
    1,
    Source(
        kind="law",
        title="근로기준법 제17조제1항",
        summary=None,
        text=(
            "제17조(근로조건의 명시) ① 사용자는 근로계약을 체결할 때에 근로자에게 다음 각 호의 "
            "사항을 명시하여야 한다. 근로계약 체결 후 다음 각 호의 사항을 변경하는 경우에도 또한 "
            "같다. <개정 2010. 5. 25.>\n"
            "1. 임금\n"
            "2. 소정근로시간\n"
            "3. 제55조에 따른 휴일\n"
            "4. 제60조에 따른 연차 유급휴가\n"
            "5. 그 밖에 대통령령으로 정하는 근로조건"
        ),
        scope="모든 회사",
        url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=286771",
        page=None,
    ),
)
_LAW_HOLIDAY = (
    1,
    Source(
        kind="law",
        title="근로기준법 제55조제1항",
        summary=None,
        text=(
            "제55조(휴일) ① 사용자는 근로자에게 1주에 평균 1회 이상의 유급휴일을 "
            "보장하여야 한다. <개정 2018. 3. 20.>"
        ),
        scope="모든 회사",
        url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=286771",
        page=None,
    ),
)
_LAW_POSTING_CHANGE = (
    30,
    Source(
        kind="law",
        title="채용절차법 제4조제3항",
        summary=None,
        text=(
            "③ 구인자는 구직자를 채용한 후에 정당한 사유 없이 채용광고에서 제시한 근로조건을 "
            "구직자에게 불리하게 변경하여서는 아니 된다."
        ),
        scope="상시 30명 이상",
        url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=218301",
        page=None,
    ),
)


def compare_contract(posting: str, contract: str, company_size: str) -> dict:
    """공고와 계약서를 비교한 결과를 돌려준다.

    지금은 입력과 상관없이 같은 예시를 돌려준다(작업 4.9에서 실제 결과로 바꾼다).
    company_size에 따라 sources와 warning은 달라진다. 정해진 값이 아니면 ValueError.
    """
    employees = employees_for(company_size)

    def sources(*laws: tuple[int, Source]) -> list[Source]:
        return [source for min_employees, source in laws if min_employees <= employees]

    items = [
        CompareItem(
            category="고용 형태",
            status="불리",
            title="정규직 → 계약직 1년",
            explanation="공고에는 정규직인데 계약서에는 계약기간이 1년으로 적혀 있어요.",
            posting="정규직",
            posting_quote="채용 형태는 정규직입니다.",
            contract="계약직 1년",
            contract_quote="계약기간은 입사일부터 1년으로 한다.",
            question="공고에는 정규직으로 나와 있는데, 계약기간이 1년으로 적힌 이유가 무엇인가요?",
            sources=sources(_LAW_POSTING_CHANGE),
        ),
        CompareItem(
            category="임금",
            status="재확인",
            title="연봉 3,600만 원 → 금액 없음",
            explanation="계약서에 금액이 없고 회사 기준을 따른다고만 적혀 있어, 공고와 같은지 알 수 없어요.",
            posting="연봉 3,600만 원",
            posting_quote="연봉 3,600만 원을 드립니다.",
            contract="회사 기준에 따름",
            contract_quote="임금은 회사 기준에 따라 지급한다.",
            question="공고의 연봉 3,600만 원이 그대로 적용되나요? 계약서에 금액을 적어 주실 수 있나요?",
            sources=sources(_LAW_CONDITIONS),
        ),
        CompareItem(
            category="식대",
            status="우대",
            title="월 10만 원 → 월 15만 원",
            explanation="계약서의 식대가 공고보다 월 5만 원 많아요.",
            posting="월 10만 원",
            posting_quote="식대 월 10만 원 별도 지급",
            contract="월 15만 원",
            contract_quote="식대로 매월 15만 원을 지급한다.",
            question=None,
            sources=[],
        ),
        CompareItem(
            category="휴일",
            status="빠짐",
            title="토요일, 일요일 휴무 → 계약서에 없음",
            explanation="공고에는 주말에 쉰다고 되어 있는데 계약서에서는 휴일을 찾지 못했어요.",
            posting="토요일, 일요일 휴무",
            posting_quote="토요일과 일요일은 쉽니다.",
            contract=None,
            contract_quote=None,
            question="쉬는 날이 언제인지 계약서에 적어 주실 수 있나요?",
            sources=sources(_LAW_HOLIDAY, _LAW_CONDITIONS),
        ),
        CompareItem(
            category="근무 장소",
            status="일치",
            title="본사 사무실",
            explanation="공고와 계약서의 근무 장소가 같아요.",
            posting="본사 사무실",
            posting_quote="근무지는 본사 사무실입니다.",
            contract="본사 사무실",
            contract_quote="근무 장소는 본사 사무실로 한다.",
            question=None,
            sources=[],
        ),
    ]
    warnings = [EXAMPLE_WARNING]
    if company_size == "모름":
        warnings.append(UNKNOWN_SIZE_WARNING)
    return make_result(items, " ".join(warnings)).model_dump()
