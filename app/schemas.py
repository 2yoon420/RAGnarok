"""화면과 서버가 주고받는 JSON의 모양.

비교 결과는 이후윤의 rag/schema.py를 그대로 쓰고, 서버에만 필요한 것을 여기에 더한다.
자소서 비교는 이후윤의 rag/resume.py가 돌려주는 모양과 같다. 질문의 모양은 제안이라 바뀔 수 있다.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict

from rag.schema import CompanySize, CompareItem, CompareResult

ResumeStatus = Literal["안 보임", "보완", "충족"]


class _Base(BaseModel):
    # 형식이 틀렸을 때 오류 내용에 문서가 섞이지 않게 한다
    model_config = ConfigDict(hide_input_in_errors=True)


# 화면 → 서버
class CompareRequest(_Base):
    posting: str
    contract: str
    company_size: CompanySize


class Turn(_Base):
    """앞에서 주고받은 질문과 답. 근거를 찾지 못했으면 answer가 null이다."""

    question: str
    answer: str | None


class AskRequest(CompareRequest):
    question: str
    history: list[Turn] = []  # 오래된 것부터. 서버는 저장하지 않으므로 화면이 매번 보낸다


class ResumeRequest(_Base):
    posting: str
    resume: str


# 서버 → 화면
class CompareResponseItem(CompareItem):
    sources_failed: bool = False  # True면 근거가 없는 것이 아니라 법령 검색에 실패했을 수 있다


class CompareResponse(CompareResult):
    items: list[CompareResponseItem]
    example: bool = False  # True면 넣은 문서를 비교한 결과가 아니라 예시다


class AskSource(_Base):
    """답의 근거. 법령 자료이거나, 공고와 계약서에 그대로 있는 문장이다."""

    kind: Literal["law", "pdf", "posting", "contract"]
    title: str
    text: str
    scope: str | None = None
    url: str | None = None
    page: int | None = None


class Answer(_Base):
    """질문에 답하는 함수가 돌려주는 값"""

    answer: str | None
    sources: list[AskSource]
    warning: str | None = None
    example: bool = False
    understood: str | None = None  # 앞 대화를 보고 고쳐서 이해한 질문. 고치지 않았으면 null
    notice: str | None = None  # 인사처럼 질문이 아니거나 무엇을 묻는지 모를 때 답 대신 보여 줄 말


class AskResponse(Answer):
    found: bool  # False면 근거를 찾지 못했다는 뜻이고 answer는 null이다


class ResumeItem(_Base):
    category: str
    kind: Literal["필수", "우대"]
    status: ResumeStatus
    title: str
    explanation: str
    posting_quote: str | None
    resume_quote: str | None
    tip: str | None


class ResumeResult(_Base):
    """자소서를 비교하는 함수가 돌려주는 값"""

    warning: str | None = None
    suggestions: list[str] = []
    items: list[ResumeItem]
    example: bool = False


class ResumeResponse(ResumeResult):
    skipped: str | None = None  # 자기소개서에 쓰지 않는 조건이라 비교에서 뺀 요건. 주의 안내(warning)와 따로 보여 준다
    check_count: int  # 안 보임과 보완의 합
    counts: dict[ResumeStatus, int]


class Sample(_Base):
    posting: str
    contract: str
    resume: str
    company_size: CompanySize
