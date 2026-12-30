"""AI 함수를 부르고, 결과를 확인해 화면에 보낼 모양으로 정리한다."""
import asyncio
import logging
from collections.abc import Callable
from typing import get_args

from app import ai
from app.checks import has_banned_word, has_quote
from app.errors import ApiError
from app.schemas import (Answer, AskRequest, AskResponse, CompareRequest, CompareResponse, CompareResponseItem,
                         ResumeRequest, ResumeResponse, ResumeResult, ResumeStatus)
from rag.schema import CHECK_STATUSES, CompareItem, CompareResult, count_checks, count_statuses

log = logging.getLogger("app")

MAX_DOCUMENT = 20_000
MAX_QUESTION = 500
# 이어지는 질문을 알아듣는 데 쓸 만큼만 넘긴다. 넘치는 앞 대화는 오류를 내지 않고 뺀다
MAX_TURNS = 5
MAX_TURN_TEXT = 1_000
TIMEOUT_SECONDS = 60

NAMES = {"posting": "채용공고", "contract": "근로계약서", "resume": "자기소개서"}
COMPARE_FAILED = ("compare_failed", "지금은 비교할 수 없어요. 잠시 뒤 다시 시도해 주세요.")
COMPARE_TIMEOUT = ("timeout", "비교가 너무 오래 걸려요. 잠시 뒤 다시 시도해 주세요.")
ASK_FAILED = ("ask_failed", "지금은 답할 수 없어요. 잠시 뒤 다시 시도해 주세요.")
ASK_TIMEOUT = ("timeout", ASK_FAILED[1])
LAWS_MISSING = ("laws_missing", "법령 자료가 아직 준비되지 않아 답할 수 없어요.")

# AI가 단정하는 말을 썼을 때 대신 보여 줄 문장
SAFE_EXPLANATION = "공고와 계약서의 내용을 원문에서 직접 확인해 주세요."
SAFE_QUESTION = "이 조건이 어떻게 적용되는지 알려 주실 수 있나요?"
SAFE_RESUME = "공고와 자기소개서의 내용을 원문에서 직접 확인해 주세요."
SAFE_ANSWER = "아래 출처의 원문을 직접 확인해 주세요. 법에 맞는지는 이 서비스가 판정하지 않아요."


def _check_documents(**documents: str) -> None:
    for name, text in documents.items():
        if not text.strip():
            raise ApiError(400, f"empty_{name}", f"{NAMES[name]} 내용을 넣어 주세요.")
        if len(text) > MAX_DOCUMENT:
            # 몰래 자르면 뒤쪽 조항이 '빠짐'으로 잘못 나올 수 있어 받지 않는다
            raise ApiError(400, f"{name}_too_long", f"{NAMES[name]} 내용이 너무 길어요. 2만 자 안으로 줄여 주세요.")


async def _call(function: Callable, *args, model: type, failed: tuple, timeout: tuple):
    """AI 함수를 부르고 형식을 확인한다. 실패하면 로그에 오류의 종류만 남긴다.

    설정 오류는 고칠 수 있게 내용도 남긴다. rag/llm.py가 변수 이름만 적고 값은 넣지 않는다.
    """
    try:
        result = await asyncio.wait_for(asyncio.to_thread(function, *args), TIMEOUT_SECONDS)
        return model.model_validate(result)
    except TimeoutError:
        log.warning("AI 응답 시간 초과: %s", failed[0])
        raise ApiError(504, *timeout) from None
    except ai.ModelConfigError as exc:
        log.warning("AI 설정 오류: %s, %s", failed[0], exc)
        raise ApiError(503, *failed) from None
    except ai.IndexProblem:
        log.warning("벡터 DB가 없습니다: chroma_db/laws 폴더나 .env의 CHROMA_DIR을 확인하세요")
        raise ApiError(503, *LAWS_MISSING) from None
    except Exception as exc:
        log.warning("AI 호출 실패: %s, %s", failed[0], type(exc).__name__)
        raise ApiError(503, *failed) from None


def _check_item(item: CompareItem, posting: str, contract: str) -> CompareItem:
    changes = {}
    for field, document in (("posting_quote", posting), ("contract_quote", contract)):
        quote = getattr(item, field)
        if quote is not None and not has_quote(document, quote):
            changes |= {field: None, "status": "재확인"}
    return item.model_copy(update=changes)


def _soften_item(item: CompareItem) -> CompareItem:
    changes = {}
    if has_banned_word(item.title):
        changes["title"] = f"{item.category} 조건 확인"
    if has_banned_word(item.explanation):
        changes["explanation"] = SAFE_EXPLANATION
    if has_banned_word(item.question):
        changes["question"] = SAFE_QUESTION
    return item.model_copy(update=changes)


async def compare(req: CompareRequest) -> CompareResponse:
    _check_documents(posting=req.posting, contract=req.contract)
    result: CompareResult = await _call(ai.compare_contract, req.posting, req.contract, req.company_size,
                                        model=CompareResult, failed=COMPARE_FAILED, timeout=COMPARE_TIMEOUT)
    items = [_soften_item(_check_item(item, req.posting, req.contract)) for item in result.items]
    search_failed = ai.SEARCH_FAILED_WARNING in (result.warning or "")
    items = [CompareResponseItem(**item.model_dump(), sources_failed=search_failed and not item.sources
                                 and item.status in CHECK_STATUSES) for item in items]
    counts = count_statuses(items)
    return CompareResponse(mode=result.mode, warning=result.warning, check_count=count_checks(counts), counts=counts,
                           suggestions=result.suggestions, items=items)


async def ask(req: AskRequest) -> AskResponse:
    if not req.question.strip():
        raise ApiError(400, "empty_question", "질문을 적어 주세요.")
    if len(req.question) > MAX_QUESTION:
        raise ApiError(400, "question_too_long", "질문이 너무 길어요. 500자 안으로 줄여 주세요.")
    _check_documents(posting=req.posting, contract=req.contract)
    history = [{"question": turn.question[:MAX_QUESTION], "answer": turn.answer and turn.answer[:MAX_TURN_TEXT]}
               for turn in req.history[-MAX_TURNS:]]
    result: Answer = await _call(ai.answer_question, req.question.strip(), req.posting, req.contract, req.company_size,
                                 history, model=Answer, failed=ASK_FAILED, timeout=ASK_TIMEOUT)
    documents = {"posting": req.posting, "contract": req.contract}
    sources = [s for s in result.sources if s.kind not in documents or has_quote(documents[s.kind], s.text)]
    found = bool(sources and result.answer and result.answer.strip())
    if not found:  # 출처가 없는 답은 보여 주지 않는다
        answer, sources = None, []
    else:
        answer = SAFE_ANSWER if has_banned_word(result.answer) else result.answer
    return AskResponse(found=found, answer=answer, sources=sources, warning=result.warning, example=result.example,
                       understood=result.understood, notice=result.notice)


async def compare_resume(req: ResumeRequest) -> ResumeResponse:
    _check_documents(posting=req.posting, resume=req.resume)
    result: ResumeResult = await _call(ai.compare_resume, req.posting, req.resume,
                                       model=ResumeResult, failed=COMPARE_FAILED, timeout=COMPARE_TIMEOUT)
    items = []
    for item in result.items:
        changes = {}
        if item.posting_quote is not None and not has_quote(req.posting, item.posting_quote):
            changes["posting_quote"] = None
        no_quote = item.resume_quote is None and item.status != "안 보임"
        if no_quote or (item.resume_quote is not None and not has_quote(req.resume, item.resume_quote)):
            # 근거 문장이 없거나 원문에 없으면 충족이나 보완이라고 할 수 없다. 그 상태에 맞춰 쓴 보완 방법도 바꾼다
            changes |= {"resume_quote": None, "status": "안 보임", "tip": SAFE_RESUME,
                        "explanation": "자기소개서에서 근거 문장을 확인하지 못했어요."}
        for field in ("title", "explanation", "tip"):
            if has_banned_word(getattr(item, field)):
                changes[field] = item.category if field == "title" else SAFE_RESUME
        items.append(item.model_copy(update=changes))
    counts = {status: sum(item.status == status for item in items) for status in get_args(ResumeStatus)}
    # 비교 함수는 안내를 한 문장으로 이어 보낸다. 제외한 요건은 주의할 일이 아니므로 나눠서 보낸다
    warning, _, skipped = (result.warning or "").partition(f"{ai.SKIPPED_WARNING}: ")
    return ResumeResponse(warning=warning.strip() or None, skipped=skipped.strip() or None,
                          suggestions=result.suggestions, items=items, example=result.example,
                          check_count=counts["안 보임"] + counts["보완"], counts=counts)
