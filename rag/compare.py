"""공고와 계약서 비교: 조건 뽑기 → 비교 → 법령 찾기 → 설명 → 확인."""

import re
from concurrent.futures import ThreadPoolExecutor

from rag import judge
from rag.extract import Condition, extract_conditions
from rag.index import open_store
from rag.llm import ModelError
from rag.numbers import compare_numbers, lacks_allowance, with_pay_unit
from rag.schema import (
    CATEGORIES,
    CHECK_STATUSES,
    CompareItem,
    Source,
    employees_for,
    make_result,
)
from rag.scope import HIRING, WHOLE_LAW
from rag.search import add_wage_rate, default_query, find_laws

UNKNOWN_SIZE_WARNING = (
    "회사 규모를 몰라 모든 회사에 적용되는 법만 찾았습니다. 규모를 고르면 더 찾을 수 있습니다."
)
NOT_CONTRACT_WARNING = "계약서로 넣은 글에서 근로조건을 찾지 못했습니다. 근로계약서가 맞는지 확인해 주세요."
SEARCH_FAILED_WARNING = "법령을 찾지 못한 항목이 있습니다. 비교 결과만 보여 드립니다."
EXPLAIN_FAILED_WARNING = "설명을 만들지 못한 항목이 있어 기본 문장으로 대신했습니다."

# 공고에 없어도 계약서에 있어야 하는 항목. 연차는 5명 이상일 때만 더한다.
ALWAYS_NEEDED = ("임금", "근로시간", "휴일")
LEAVE_MIN_EMPLOYEES = 5

# 계약서에만 있고 "없음"이라고 적혀 있으면 양쪽에 모두 없는 것과 같은 항목
MAY_BE_NONE = ("식대", "포괄임금", "위약금", "복지")

# 공용 API에 한꺼번에 보내는 요청 수의 한도
MAX_CALLS = 4
TOP_K = 5

# 공고보다 나빠진 조건에는 항목별 법령과 함께 이 질문으로도 찾는다. 이 내용을 정한 채용절차법이
# 적용되는 규모에서만 찾는다. 작은 회사에서 찾으면 관련 없는 조문이 나왔다.
# 다른 뜻의 조문이 섞이지 않게 기준 점수를 높게 둔다. 임시값이며 작업 5.3에서 함께 정한다.
CHANGE_QUERY = "채용한 후에 채용광고에서 제시한 근로조건을 구직자에게 불리하게 변경하는 것"
CHANGE_MIN_SCORE = 0.5


def _extract_both(
    posting: str, contract: str, employees: int
) -> tuple[dict[str, Condition], dict[str, Condition]]:
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(extract_conditions, "채용공고", posting)
        second = pool.submit(extract_conditions, "근로계약서", contract)
        in_posting, in_contract = first.result(), second.result()

    needed = set(ALWAYS_NEEDED) | set(in_posting)
    if employees >= LEAVE_MIN_EMPLOYEES:
        needed.add("연차")
    missing = tuple(name for name in CATEGORIES if name in needed and name not in in_contract)
    if missing:
        # "빠짐"이라고 하기 전에 다른 모델로 계약서 전체를 한 번 더 본다.
        in_contract |= extract_conditions("근로계약서", contract, missing, task="LLM")
    return in_posting, in_contract


# 식대를 임금에 넣는다는 말. "포함하지 않음"도 걸리지만, 그때는 모델이 문장을 읽고 정한다.
_INCLUDED = re.compile(r"포함|산입|합산|합친|합쳐|들어 ?(있|간|가)")
_UNDECIDED = re.compile(r"협의|규정|내규|여부")


def _same_promise(posting: str, contract: str) -> bool:
    """띄어쓰기만 빼고 같은 문장인가. 모델에 물으면 같은 문장도 결과가 달라질 수 있다."""
    same = "".join(posting.split()) == "".join(contract.split())
    return same and not _UNDECIDED.search(contract)  # 정해지지 않은 말은 같아도 재확인이다


def _decide(
    in_posting: dict[str, Condition], in_contract: dict[str, Condition], employees: int
) -> dict[str, str]:
    """항목별 상태. 숫자는 코드로, 문장의 뜻은 LLM으로 비교한다."""
    statuses: dict[str, str] = {}
    unclear: dict[str, tuple[Condition | None, Condition]] = {}
    for category in CATEGORIES:
        posting, contract = in_posting.get(category), in_contract.get(category)
        if posting is None and contract is None:
            if category in ALWAYS_NEEDED or (
                category == "연차" and employees >= LEAVE_MIN_EMPLOYEES
            ):
                statuses[category] = "빠짐"
        elif posting is None and category in MAY_BE_NONE and contract.value.endswith("없음"):
            continue
        elif any(found is not None and found.quote is None for found in (posting, contract)):
            statuses[category] = "재확인"  # 원문에서 확인하지 못한 값이다
        elif contract is None:
            statuses[category] = "빠짐"
        else:
            left, right = posting and posting.value, contract.value
            if posting and category == "임금":
                left = with_pay_unit(left, posting.quote)
                right = with_pay_unit(right, contract.quote)
            # 뽑은 값에는 금액만 남을 때가 있어, 식대를 임금에 포함하는지는 원문 문장에서 본다.
            included = category == "식대" and any(
                found and _INCLUDED.search(found.quote) for found in (posting, contract)
            )
            if included and posting and _same_promise(posting.quote, contract.quote):
                status = "일치"
            else:
                status = posting and not included and compare_numbers(category, left, right)
            if status:
                statuses[category] = status
            else:
                unclear[category] = (posting, contract)
    statuses |= judge.judge_meaning(unclear)
    if statuses.get("식대") in ("우대", "일치") and "식대" in in_posting:
        posting, contract = in_posting["식대"], in_contract["식대"]
        # 식대가 없어지고 다른 수당이 생긴 것을 좋아졌다고 하지 않는다.
        if lacks_allowance(posting.value, contract.value, contract.quote):
            statuses["식대"] = "재확인"
    return {category: statuses[category] for category in CATEGORIES if category in statuses}


def _title(status: str, posting: Condition | None, contract: Condition | None) -> str:
    if status == "일치" and contract:
        return contract.value
    left = posting.value if posting else "공고에 없음"
    right = contract.value if contract else "계약서에 없음"
    return right if not posting and not contract else f"{left} → {right}"


def _simple_explanation(status: str, posting: Condition | None) -> str:
    if status == "우대":
        return (
            "계약서의 조건이 공고보다 좋아요."
            if posting
            else "공고에는 없던 좋은 조건이 계약서에 있어요."
        )
    if status == "중립":
        return "공고에는 없고 계약서에만 적혀 있어요."
    return "공고와 계약서의 내용이 같아요."


def _search(
    category: str, status: str, company_size: str, change: list[Source]
) -> tuple[list[Source], str | None]:
    found = find_laws(default_query(category, status), company_size, TOP_K)
    titles = {source.title for source in change}
    rest = [source for source in found.sources if source.title not in titles]
    # 앞에 조항을 더하면서 부칙이 잘렸을 수 있어 다시 붙인다.
    return add_wage_rate((change + rest)[:TOP_K], TOP_K), found.warning


def _find_all_laws(
    statuses: dict[str, str], changed: set[str], company_size: str
) -> tuple[dict[str, list[Source]], list[str]]:
    """항목별 법령과 알릴 말. 검색이 실패해도 비교 결과는 살린다."""
    laws: dict[str, list[Source]] = {category: [] for category in statuses}
    warnings: list[str] = []
    if not statuses:
        return laws, warnings
    try:
        open_store()  # 여러 스레드가 동시에 처음 열면 충돌할 수 있어 먼저 한 번 연다
        change: list[Source] = []
        if changed and employees_for(company_size) >= WHOLE_LAW[HIRING]:
            found = find_laws(CHANGE_QUERY, company_size, 1, min_score=CHANGE_MIN_SCORE)
            # 재정렬 점수가 없으면 관련 있는지 알 수 없으므로 붙이지 않는다.
            change = [] if found.warning else found.sources
    except Exception:  # 벡터 DB는 여러 종류의 오류를 낸다. 내용은 남기지 않는다
        return laws, [SEARCH_FAILED_WARNING]
    with ThreadPoolExecutor(MAX_CALLS) as pool:
        jobs = {
            category: pool.submit(
                _search, category, status, company_size, change if category in changed else []
            )
            for category, status in statuses.items()
        }
        for category, job in jobs.items():
            try:
                laws[category], warning = job.result()
            except Exception:
                warning = SEARCH_FAILED_WARNING
            if warning and warning not in warnings:
                warnings.append(warning)
    return laws, warnings


def compare_contract(posting: str, contract: str, company_size: str) -> dict:
    """공고와 계약서를 비교한 결과를 돌려준다.

    company_size가 정해진 값이 아니면 ValueError, 조건을 뽑거나 비교하는 모델을 쓸 수 없으면
    ModelConnectionError나 ModelFormatError가 난다. 법령 검색이나 설명만 실패하면 비교 결과를
    돌려주고 warning에 적는다.
    """
    employees = employees_for(company_size)
    in_posting, in_contract = _extract_both(posting, contract, employees)
    if not in_contract:
        return make_result([], NOT_CONTRACT_WARNING).model_dump()

    statuses = _decide(in_posting, in_contract, employees)
    to_check = {name: status for name, status in statuses.items() if status in CHECK_STATUSES}
    changed = {name for name, status in to_check.items() if status == "불리" and name in in_posting}
    laws, warnings = _find_all_laws(to_check, changed, company_size)
    if company_size == "모름":
        warnings.insert(0, UNKNOWN_SIZE_WARNING)

    def write(category: str) -> tuple[str, str, bool]:
        status = statuses[category]
        found = in_posting.get(category), in_contract.get(category)
        try:
            return *judge.explain(category, status, *found, laws[category]), True
        except ModelError:
            return *judge.default_explanation(status), False

    with ThreadPoolExecutor(MAX_CALLS) as pool:
        written = dict(zip(to_check, pool.map(write, to_check)))
    if not all(done for _, _, done in written.values()):
        warnings.append(EXPLAIN_FAILED_WARNING)

    items = []
    for category, status in statuses.items():
        left, right = in_posting.get(category), in_contract.get(category)
        if category in written:
            explanation, question, _ = written[category]
        else:
            explanation, question = _simple_explanation(status, left), None
        items.append(
            CompareItem(
                category=category,
                status=status,
                title=_title(status, left, right),
                explanation=explanation,
                posting=left and left.value,
                posting_quote=left and left.quote,
                contract=right and right.value,
                contract_quote=right and right.quote,
                question=question,
                sources=laws.get(category, []),
            )
        )
    return make_result(items, " ".join(warnings) or None).model_dump()
