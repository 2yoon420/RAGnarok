"""법령 검색: 질문 바꾸기 → 회사 규모로 거르기 → 벡터 검색 → 재정렬."""

from dataclasses import dataclass
from typing import Literal, get_args

from langchain_core.documents import Document
from pydantic import BaseModel

from rag import llm
from rag.index import open_store, text_for_model
from rag.schema import CATEGORIES, STATUSES, Source, employees_for
from rag.scope import scope_label

QueryMode = Literal["그대로", "고쳐 쓰기", "가상의 조문"]

# 아래 세 값은 조정용 질문 15개로 재서 정했다(작업 5.3, 2026-12-29).
# 20, 50, 100개 모두 정답이 후보에 들어, 가장 작고 빠른 값을 쓴다.
CANDIDATES = 20
# 조정용 15개로 정한 0.2가 측정용에서 정답 7개를 버려, 담당자 결정으로 낮췄다(2026-12-29).
# 측정용 답을 보고 고른 값이므로, 최종 확인은 시험용 11쌍으로 한다.
MIN_RERANK_SCORE = 0.05
# 세 방법의 맞힌 수가 같아 LLM을 부르지 않는 방법을 쓴다.
QUERY_MODE: QueryMode = "그대로"

RERANK_SKIPPED = "재정렬을 하지 않아 관련이 적은 법령이 섞일 수 있습니다."

# query 없이 부를 때 쓰는 질문. 법령에 가까운 말로 적는다.
QUERIES: dict[str, str] = {
    "고용 형태": "근로계약기간과 기간제근로자의 사용, 채용광고에서 제시한 근로조건의 변경",
    "수습 기간": "수습 중인 근로자의 근로계약기간과 수습 기간",
    "수습급여": "수습 중에 있는 근로자에 대한 최저임금액",
    "임금": "임금의 구성항목ㆍ계산방법ㆍ지급방법의 명시",
    "포괄임금": "연장ㆍ야간 및 휴일 근로의 가산임금과 임금의 구성항목 명시",
    "임금 지급방법": "임금은 통화로 직접 근로자에게 전액을 매월 일정한 날짜에 지급",
    "식대": "임금의 구성항목과 수당, 복리후생비",
    "근로시간": "소정근로시간과 1주 및 1일의 근로시간",
    "휴게시간": "근로시간 도중에 주는 휴게시간",
    "휴일": "1주에 평균 1회 이상의 유급휴일 보장",
    "연차": "연차 유급휴가",
    "육아휴직": "육아휴직의 신청과 허용",
    "근무 장소": "취업의 장소에 관한 근로조건의 명시",
    "업무내용": "종사하여야 할 업무에 관한 근로조건의 명시",
    "위약금": "근로계약 불이행에 대한 위약금 또는 손해배상액의 예정 금지",
    "복지": "복리후생에 관한 근로조건",
    "퇴직금": "퇴직하는 근로자에게 지급하는 퇴직금과 퇴직급여제도",
    "4대보험": "국민연금, 건강보험, 고용보험, 산업재해보상보험의 가입 대상",
}
MISSING_SUFFIX = ". 근로계약을 체결할 때 서면으로 명시하여야 하는 사항"


# 최저임금법 제6조제4항만 보면 식대 일부가 최저임금 계산에서 빠지는 것처럼 읽힌다.
# 그 비율을 2024년부터 0으로 낮춘 부칙은 검색으로 나오지 않아, 이 조항이 나오면 함께 보여 준다.
MINIMUM_WAGE_COUNTED = "최저임금법 제6조제4항"
MINIMUM_WAGE_RATE = "최저임금법 부칙(법률 제15666호) 제2조제2항"


@dataclass(frozen=True)
class LawSearch:
    sources: list[Source]
    warning: str | None  # 재정렬을 건너뛰었을 때만 있다


class _Query(BaseModel):
    text: str


_PROMPTS = {
    "고쳐 쓰기": "근로조건에 관한 질문을 법령 검색에 알맞게, 법령에서 쓰는 말로 짧게 고쳐 쓴다. "
    "법령 이름과 조문 번호는 쓰지 않는다. text에 고친 질문만 적는다.",
    "가상의 조문": "질문에 답이 될 만한 한국 노동법 조문을 법령 문체로 두세 문장 지어 쓴다. "
    "검색에만 쓰는 글이다. 법령 이름과 조문 번호는 쓰지 않는다. text에 조문만 적는다.",
}


def default_query(category: str, status: str) -> str:
    # 받은 값은 문서 내용일 수도 있으므로 메시지에 넣지 않는다.
    if category not in CATEGORIES:
        raise ValueError(f"category는 다음 중 하나여야 합니다: {', '.join(CATEGORIES)}")
    if status not in STATUSES:
        raise ValueError(f"status는 다음 중 하나여야 합니다: {', '.join(STATUSES)}")
    return QUERIES[category] + (MISSING_SUFFIX if status == "빠짐" else "")


def rewrite_query(query: str, mode: QueryMode) -> str:
    """벡터 검색에만 쓸 글로 바꾼다. 지어낸 조문일 수 있으니 결과나 로그에 쓰지 않는다."""
    if mode not in get_args(QueryMode):
        raise ValueError(f"mode는 다음 중 하나여야 합니다: {', '.join(get_args(QueryMode))}")
    if mode == "그대로":
        return query
    return llm.ask_json("LLM", _PROMPTS[mode], query, _Query).text.strip() or query


def find_candidates(vector_query: str, employees: int | None, count: int) -> list[Document]:
    """벡터 검색으로 후보를 찾는다. employees가 None이면 규모로 거르지 않는다(측정할 때만 쓴다)."""
    store = open_store()
    # 검색하기 전에 DB에서 거른다. min_employees가 없는 조각도 여기서 빠진다.
    size_filter = None if employees is None else {"min_employees": {"$lte": employees}}
    return llm.call_openai(
        "EMBEDDING", lambda: store.similarity_search(vector_query, k=count, filter=size_filter)
    )


def rerank_candidates(query: str, found: list[Document]) -> list[tuple[Document, float]]:
    """후보를 질문과 맞는 순서로 다시 정렬한다."""
    texts = [
        text_for_model(d.metadata["title"], d.metadata.get("heading"), d.page_content)
        for d in found
    ]
    return [(found[index], score) for index, score in llm.rerank(query, texts)]


def _to_source(document: Document) -> Source:
    """저장된 값만 그대로 옮긴다."""
    metadata = document.metadata
    return Source(
        kind=metadata["kind"],
        title=metadata["title"],
        summary=None,
        text=document.page_content,
        scope=scope_label(metadata["min_employees"]),
        url=metadata["url"],
        page=metadata.get("page"),
    )


def add_wage_rate(sources: list[Source], top_k: int) -> list[Source]:
    """최저임금법 제6조제4항 바로 뒤에 부칙을 붙인다. 자리가 없으면 순위가 가장 낮은 것을 뺀다."""
    titles = [source.title for source in sources]
    if MINIMUM_WAGE_COUNTED not in titles or MINIMUM_WAGE_RATE in titles or top_k < 2:
        return sources
    saved = open_store().get(where={"title": MINIMUM_WAGE_RATE})
    if not saved["ids"]:  # 부칙을 넣지 않은 벡터 DB
        return sources
    rate = _to_source(Document(saved["documents"][0], metadata=saved["metadatas"][0]))
    kept = list(sources)
    if len(kept) >= top_k:
        kept.pop(-2 if kept[-1].title == MINIMUM_WAGE_COUNTED else -1)
    place = [source.title for source in kept].index(MINIMUM_WAGE_COUNTED) + 1
    return [*kept[:place], rate, *kept[place:]]


def find_laws(
    query: str,
    company_size: str,
    top_k: int = 5,
    *,
    mode: QueryMode | None = None,
    candidates: int | None = None,
    min_score: float | None = None,
) -> LawSearch:
    """질문으로 법령을 찾는다. 설정을 비우면 위의 값을 쓴다."""
    employees = employees_for(company_size)
    if top_k < 1:
        raise ValueError("top_k는 1 이상이어야 합니다")
    candidates = max(CANDIDATES if candidates is None else candidates, top_k)
    min_score = MIN_RERANK_SCORE if min_score is None else min_score

    found = find_candidates(rewrite_query(query, mode or QUERY_MODE), employees, candidates)
    if not found:
        return LawSearch([], None)
    if not llm.rerank_enabled():
        sources = [_to_source(document) for document in found[:top_k]]
        return LawSearch(add_wage_rate(sources, top_k), RERANK_SKIPPED)
    # 지어낸 조문이 아니라 원래 질문과 얼마나 맞는지로 순서를 정한다.
    ranked = rerank_candidates(query, found)
    kept = [_to_source(document) for document, score in ranked if score >= min_score]
    return LawSearch(add_wage_rate(kept[:top_k], top_k), None)


def search_laws(
    category: str, status: str, company_size: str, top_k: int = 5, query: str | None = None
) -> list[dict]:
    """항목에 맞는 법령 목록. 관련된 법령이 없으면 []."""
    default = default_query(category, status)
    return [
        source.model_dump()
        for source in find_laws((query or "").strip() or default, company_size, top_k).sources
    ]
