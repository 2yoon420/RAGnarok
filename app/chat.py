"""앞 대화를 이어서 묻는 챗봇의 흐름(LangGraph).

인사면 안내만 하고, 이어지는 질문이면 혼자서도 뜻이 통하게 고친 뒤 강금강의 rag/ask.py에 묻는다.
근거를 찾지 못하면 질문을 법률 용어로 바꿔 딱 한 번 다시 묻는다.
계산, 법령 검색, 근거 확인은 모두 rag/ask.py가 한다. 앞 대화는 질문을 알아듣는 데만 쓴다.
"""
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import BaseModel

from rag import ask, llm
from rag.extract import DOCUMENT_RULE, as_document

log = logging.getLogger("app")

MAX_QUESTION = 500
# 질문을 받고 이 시간이 지나면 다시 찾기를 멈춘다. app/service.py의 제한 시간 60초 안에 답을 돌려주기 위해서다
RETRY_DEADLINE = 45
GUIDE = "공고와 계약서, 관련 법령에 대해 궁금한 점을 물어봐 주세요."
# 인사나 대답만 있는 말. 뒤에 다른 말이 있으면 질문으로 본다
_GREETING = re.compile(
    r"((안녕|반가워|고마워)(요|하세요)?|고맙습니다|감사(해요|합니다)|네|넵|알겠(어요|습니다)|[\s.,!~^]+)+")

# 모델이 예시의 문장을 그대로 베낄 때가 있어, 자주 묻지 않는 주제로 두고 새어 나오면 버린다
_EXAMPLE = "기숙사"
_SYSTEM = f"""근로계약서에 관한 대화에서 사용자의 마지막 질문을, 앞 대화를 보지 않아도 뜻이 통하는 질문 하나로 고쳐 쓴다. {DOCUMENT_RULE}

- missing: 마지막 질문만 읽어서는 알 수 없는 것을 짧게 적는다. "그럼", "그건", "거기"가 가리키는 것이나, 누가, 무엇을, 무엇이처럼 문장에서 빠진 말이다. 마지막 질문이 혼자서도 뜻이 통하거나 새로운 이야기면 비운다. "어떤 경우에", "어느 계약서에서"처럼 없어도 답할 수 있는 조건은 빠진 말이 아니므로 적지 않는다.
  - "월급은요?"처럼 짧게 이어 묻는 말은 바로 앞 대화의 주제를 이어받는다. 그 주제가 빠진 말이다.
- question: missing에 적은 것만 앞 대화에 나온 말로 채운 질문 한 문장. missing이 비었으면 마지막 질문을 그대로 옮긴다.
  - 마지막 질문에 있는 나머지 낱말은 뜻이 비슷한 말로도 바꾸지 않는다.
  - 앞에서 말한 조건(직원 수, 일한 기간, 금액 등)은 마지막 질문에 필요할 때만 넣는다. 마지막 질문에서 조건을 바꾸면 바꾼 것을 쓴다.
  - 질문에 답하지 않는다. 대화에 없는 숫자, 조건, 법 이름을 넣지 않는다.

예) 앞 질문이 "{_EXAMPLE}가 있나요?"일 때. 예의 내용은 답에 쓰지 않는다.
- "그럼 거기 월세는요?" → missing "거기가 어디인지", question "{_EXAMPLE} 월세는 얼마인가요?"
- "몇 명이 써요?" → missing "무엇을 쓰는지", question "{_EXAMPLE}는 몇 명이 써요?"
- "가족도 들어갈 수 있어요?" → missing "어디에 들어가는지", question "가족도 {_EXAMPLE}에 들어갈 수 있어요?"
- "그거 옮길 수 있나요?" → missing "그거가 무엇인지", question "{_EXAMPLE}를 옮길 수 있나요?"
- "쉬는 시간은 얼마나 되나요?" → missing "", question "쉬는 시간은 얼마나 되나요?" """

# 조사가 붙은 두 글자 이상의 낱말. "그 회사는"처럼 앞 대화를 가리키는 말은 고치면 사라지는 것이 맞으므로 뺀다
_KEY_WORD = re.compile(
    r"(?<![가-힣])(?!(?:그|이|저)(?:거|것|게|때|곳|쪽|분|중)|거기|여기|저기|우리|데서)(?<!그 )(?<!이 )(?<!저 )(?<!그런 )(?<!이런 )"
    # "개월이에요", "얼마인가요"의 끝은 조사가 아니므로 "요"는 "월급은요"처럼 은, 는, 도 뒤에서만 받는다
    r"([가-힣]{2,}?)(?:(?:에서|에게|에|으로|로)?(?:은|는|도(?! ?(?:되|돼|됩|괜찮)))요?|에서|에게|에|으로|로|이|가|을|를|의|와|과|이랑|랑)(?![가-힣])")
# 앞 대화를 봐야 아는 말. 고친 질문에 남아 있으면 안 된다
_POINTS_BACK = re.compile(r"(?<![가-힣])(그(거|것|건|게|때)|거기|그런? (?=[가-힣])|앞서|이전에 (답|말))|언급(된|한)")

# 모델이 가끔 같은 글자를 되풀이하거나 문장을 끝맺지 못한다
_BROKEN = re.compile(r"(\S)\1{3}|\?\?|…|\u200b|[^요까오?!. ][?!. ]*$")

# 묻는 말이 없는 온전한 문장은 예, 아니요를 묻는다. "월급은요?", "5명이면요?"는 뒤가 생략된 말이라 뺀다
_ASKS_WHAT = re.compile(r"언제|어디|어떤|어떻|어떡|어느|누구|누가|얼마|몇|며칠|왜|무엇|무슨|뭐|뭘")
_SENTENCE = re.compile(r"(?<!은)(?<!는)(?<!도)(?<!면)(?<!만)(?<!서)(?<!부터)(?<!까지)(요|까)[?!.~ ]*$")
# "계약을 위반하면", "해지할 경우"처럼 덧붙인 조건
_CONDITION = re.compile(r"([가-힣]{2})(?:하면|할 (?:때|경우)|했을 (?:때|경우)|한 경우|하는 경우|하게 되면)")

# 문서에도 법에도 답이 없는 예측과, 이 서비스가 설명하지 않는 벌칙. 다시 찾으면 관련 없는 조항이 붙는다
_NO_RETRY = re.compile(
    r"합격|불합격|붙을|뽑힐|채용될|전망|(연봉|월급|임금|급여|시급).{0,15}(오를|올라|오르|인상)"
    r"|(앞으로|나중에|내년|몇 ?년 ?(뒤|후)).{0,15}(연봉|월급|임금|급여|시급)|처벌|벌금|징역|과태료|벌칙|감옥")

_TERMS_SYSTEM = f"""근로계약에 관한 질문으로 법령을 찾았지만 근거가 나오지 않았다. 일상말을 법령에 쓰이는 말로 바꿔 한 번 더 찾으려고 한다. {DOCUMENT_RULE}

- searchable: 근로 관계 법령에 기준이 있을 만한 질문이면 true. 아래는 false다.
  - 앞으로의 연봉이나 합격처럼 아직 정해지지 않은 일의 예측
  - 공고나 계약서에 무엇이 적혀 있는지 묻는 질문
  - 회사의 평판, 분위기, 추천처럼 법과 관계없는 질문
- question: 뜻은 그대로 두고 일상말만 법률 용어로 바꾼 질문 한 문장. searchable이 false면 비운다.
  - 질문에 있는 숫자와 조건은 빠뜨리지 않는다. 질문에 없는 숫자, 조건, 법 이름, 조항 번호는 넣지 않는다.
  - "괜찮은가요", "문제 되나요"처럼 판단을 묻는 말은 그대로 둔다.
  - 질문에 답하지 않는다. 묻지 않은 주제로 바꾸지 않는다.

예) "알바 도중에 밥 먹을 시간은 주나요?" → "근로시간 도중에 휴게시간을 주나요?" """


class _Question(BaseModel):
    missing: str  # 고치기 전에 이유부터 적게 하면 필요 없는 질문까지 바꾸는 일이 줄어든다. 코드에서는 쓰지 않는다
    question: str


class _Terms(BaseModel):
    searchable: bool
    question: str


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


def _rewrite_problem(question: str, rewritten: str, talk: str) -> str | None:
    """고친 질문을 쓸 수 없는 이유. 문제가 없으면 None."""
    if not rewritten or len(rewritten) > MAX_QUESTION:
        return "질문이 비었거나 너무 길다"
    if _BROKEN.search(rewritten):
        return "문장이 깨졌거나 끝나지 않았다"
    if _POINTS_BACK.search(rewritten) or (rewritten == question and not _KEY_WORD.search(question)):
        return "앞 대화를 봐야 아는 말이 남았거나 무엇에 관한 질문인지 빠졌다. 앞 대화에서 찾아 넣는다"
    if _EXAMPLE in rewritten and _EXAMPLE not in f"{talk} {question}":
        return f"대화에 없는 말({_EXAMPLE})을 넣었다"
    # 지어낸 숫자가 들어가면 회사 규모나 퇴직금 계산이 틀어진다
    if not _numbers(rewritten) <= _numbers(f"{talk} {question}"):
        return "대화에 없는 숫자를 넣었다"
    # 비슷해 보여도 법에서는 뜻이 다를 수 있다(식대와 식사 제공)
    lost = [word for word in _KEY_WORD.findall(question) if word not in rewritten.replace(" ", "")]
    if lost:
        return f"마지막 질문에 있는 말을 빼거나 바꿨다({', '.join(lost)})"
    if _SENTENCE.search(question) and not _ASKS_WHAT.search(question):
        if _ASKS_WHAT.search(rewritten):
            return "예, 아니요로 답할 질문을 다른 것을 묻는 질문으로 바꿨다"
        added = [word for word in _CONDITION.findall(rewritten) if word not in f"{talk} {question}"]
        if added and _KEY_WORD.search(question):
            return f"묻지 않은 조건({', '.join(added)})을 넣었다"
    return None


def rewrite_question(question: str, history: list[dict]) -> str:
    """앞 대화가 있어야 뜻이 통하는 질문을 고쳐 쓴다. 믿을 수 없게 고쳤으면 원래 질문을 쓴다."""
    if not history:
        return question
    talk = "\n".join(f"사용자: {turn['question']}\n챗봇: {turn['answer'] or '근거를 찾지 못했어요.'}" for turn in history)
    talk, question = ask.hide_personal(talk), ask.hide_personal(question)
    user = f"{as_document('앞 대화', talk)}\n\n{as_document('마지막 질문', question)}"
    retry = ""
    for _ in range(2):  # 잘못 고쳤으면 이유를 알려 주고 한 번만 더 고치게 한다
        try:
            # 추론을 끄면 글자가 깨지고 앞 대화와 잇지 못하는 일이 잦았다. 켜면 1초쯤 더 걸린다
            reply = llm.ask_json("LLM", _SYSTEM, user + retry, _Question, think=True)
        except llm.ModelFormatError:
            return question
        rewritten = " ".join(reply.question.split())
        problem = _rewrite_problem(question, rewritten, talk)
        if problem is None:
            return rewritten
        retry = f"\n\n앞에서 고친 질문은 쓸 수 없었다. {problem}. 묻는 내용과 낱말을 그대로 두고 다시 적는다."
    return question


def to_law_question(question: str) -> str:
    """일상말을 법률 용어로 바꾼 질문. 다시 찾지 않는 편이 나으면 빈 글을 돌려준다."""
    question = ask.hide_personal(question)
    reply = llm.ask_json("LLM", _TERMS_SYSTEM, as_document("질문", question), _Terms)
    changed = " ".join(reply.question.split())
    if not reply.searchable or changed == question or len(changed) > MAX_QUESTION:
        return ""
    # 직원 수 같은 숫자가 빠지거나 늘면 다른 회사에 관한 답이 된다
    return changed if _numbers(changed) == _numbers(question) else ""


def _try_in_time(started: float, function: Callable, *args):
    """다시 찾기의 한 단계. 오류가 나거나 시간이 지나면 None을 돌려줘 처음 결과를 그대로 쓰게 한다."""
    left = started + RETRY_DEADLINE - time.monotonic()
    if left <= 0:
        return None
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        # 새 스레드에서도 추적을 끈 상태를 이어받는다
        return pool.submit(copy_context().run, function, *args).result(timeout=left)
    except Exception as exc:
        log.warning("다시 찾기를 멈춤: %s", type(exc).__name__)
        return None
    finally:
        pool.shutdown(wait=False)


class ChatState(TypedDict, total=False):
    """질문 하나에 답하는 동안만 쓰는 값. 답을 돌려주면 사라진다."""

    question: str
    posting: str
    contract: str
    company_size: str
    history: list[dict]
    started: float
    rewritten: str
    law_question: str  # 다시 찾을 질문. 빈 글이면 다시 찾지 않는다
    result: dict


def route(state: ChatState) -> str:
    """질문의 종류에 따라 갈 곳을 정한다."""
    if _GREETING.fullmatch(state["question"]):
        return "안내하기"
    return "질문 고치기" if state["history"] else "답 찾기"


def guide(state: ChatState) -> ChatState:
    return {"result": {"answer": None, "sources": [], "notice": GUIDE}}


def rewrite(state: ChatState) -> ChatState:
    return {"rewritten": rewrite_question(state["question"], state["history"])}


def find_answer(state: ChatState) -> ChatState:
    if state.get("law_question"):
        return find_again(state)
    question = state["question"]
    rewritten = state.get("rewritten", question)
    result = ask.answer_question(rewritten, state["posting"], state["contract"], state["company_size"])
    understood = rewritten if rewritten not in (question, ask.hide_personal(question)) else None
    return {"result": result | {"understood": understood}}


def find_again(state: ChatState) -> ChatState:
    """바꾼 질문으로 답을 찾았을 때만 처음 결과와 바꾼다. 근거 확인은 처음과 똑같이 rag/ask.py가 한다."""
    question = state["law_question"]
    result = _try_in_time(state["started"], ask.answer_question, question, state["posting"], state["contract"],
                          state["company_size"])
    if not result or not result["answer"]:
        return {"result": state["result"]}
    return {"result": result | {"understood": question}}


def after_answer(state: ChatState) -> str:
    """근거를 찾았거나 이미 다시 찾았으면 끝낸다."""
    questions = f"{state['question']}\n{state.get('rewritten', '')}"
    if state["result"]["answer"] or "law_question" in state or _NO_RETRY.search(questions):
        return END
    return "법률 용어로 바꾸기"


def change_terms(state: ChatState) -> ChatState:
    question = state.get("rewritten", state["question"])
    return {"law_question": _try_in_time(state["started"], to_law_question, question) or ""}


def build_graph():
    graph = StateGraph(ChatState)
    graph.add_node("안내하기", guide)
    graph.add_node("질문 고치기", rewrite)
    graph.add_node("답 찾기", find_answer)
    graph.add_node("법률 용어로 바꾸기", change_terms)
    graph.add_conditional_edges(START, route, ["안내하기", "질문 고치기", "답 찾기"])
    graph.add_edge("질문 고치기", "답 찾기")
    graph.add_edge("안내하기", END)
    graph.add_conditional_edges("답 찾기", after_answer, ["법률 용어로 바꾸기", END])
    graph.add_conditional_edges("법률 용어로 바꾸기", lambda state: "답 찾기" if state["law_question"] else END,
                                ["답 찾기", END])
    # 문서와 대화를 남기지 않도록 중간 저장(체크포인트)을 쓰지 않는다
    return graph.compile(checkpointer=False)


GRAPH = build_graph()


def answer_question(question: str, posting: str, contract: str, company_size: str, history: list[dict]) -> dict:
    """답과 출처. 질문을 고쳐서 이해했으면 understood에, 답 대신 안내할 말이 있으면 notice에 담는다."""
    state = {"question": question, "posting": posting, "contract": contract, "company_size": company_size,
             "history": history, "started": time.monotonic()}
    # LangGraph는 환경 변수에 따라 실행 내용을 LangSmith로 보낸다. 문서가 나가지 않게 항상 끈다
    with tracing_context(enabled=False):
        return GRAPH.invoke(state)["result"]
