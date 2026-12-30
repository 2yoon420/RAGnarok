"""앞 대화를 이어서 묻는 챗봇의 흐름(LangGraph).

인사면 안내만 하고, 이어지는 질문이면 혼자서도 뜻이 통하게 고친 뒤 강금강의 rag/ask.py에 묻는다.
짧은 질문이 무엇을 묻는지 정할 수 없으면 답을 찾지 않고 되묻는다.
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
# 되물을 때의 첫 문장. 화면이 대화를 돌려보내면 이 문장으로 되물은 것을 알아본다
ASK_BACK = "무엇이 궁금한지 조금 더 알려 주세요."
# 띄어쓰기와 문장 부호를 뺀 글자 수. 이보다 긴 질문은 되묻지 않는다
SHORT_QUESTION = 10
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
- choices: 빠진 말을 앞 대화에서 하나로 정할 수 없을 때만, 사용자가 물었을 만한 질문을 두세 개 적는다. 하나로 정해지거나 마지막 질문이 혼자서도 뜻이 통하면 빈 목록으로 둔다.
- 챗봇이 "{ASK_BACK}"라고 되물었으면 마지막 질문은 그 답이다. 되묻기 전의 질문과 합쳐 하나로 만든다.

예) 앞 질문이 "{_EXAMPLE}가 있나요?"일 때. 예의 내용은 답에 쓰지 않는다.
- "그럼 거기 월세는요?" → missing "거기가 어디인지", question "{_EXAMPLE} 월세는 얼마인가요?"
- "몇 명이 써요?" → missing "무엇을 쓰는지", question "{_EXAMPLE}는 몇 명이 써요?"
- "가족도 들어갈 수 있어요?" → missing "어디에 들어가는지", question "가족도 {_EXAMPLE}에 들어갈 수 있어요?"
- "그거 옮길 수 있나요?" → missing "그거가 무엇인지", question "{_EXAMPLE}를 옮길 수 있나요?"
- "돈은요?" → missing "내는 돈인지 받는 돈인지", question "{_EXAMPLE}는 돈을 내나요?", choices ["{_EXAMPLE}에 들어가면 돈을 내나요?", "{_EXAMPLE} 대신 돈을 받나요?"]
- "쉬는 시간은 얼마나 되나요?" → missing "", question "쉬는 시간은 얼마나 되나요?", choices []
choices를 적지 않은 예는 모두 빈 목록이다."""

# 조사가 붙은 두 글자 이상의 낱말. "그 회사는"처럼 앞 대화를 가리키는 말은 고치면 사라지는 것이 맞으므로 뺀다
_KEY_WORD = re.compile(
    r"(?<![가-힣])(?!(?:그|이|저)(?:거|것|게|때|곳|쪽|분|중)|거기|여기|저기|우리|데서)(?<!그 )(?<!이 )(?<!저 )(?<!그런 )(?<!이런 )"
    r"(?![가-힣]+대로(?![가-힣]))"  # "원래대로"는 주제가 아니어서 "원래 월급"처럼 고쳐도 뜻이 같다
    # "개월이에요", "얼마인가요"의 끝은 조사가 아니므로 "요"는 "월급은요"처럼 은, 는, 도 뒤에서만 받는다
    r"([가-힣]{2,}?)(?:(?:에서|에게|에|으로|로)?(?:은|는|도(?! ?(?:되|돼|됩|괜찮)))요?|에서|에게|에|으로|로|이|가|을|를|의|와|과|이랑|랑)(?![가-힣])")
# 낱말 하나만 있어 여러 뜻으로 읽히는 질문. "월급은요?", "수습도 돼요?", "돈은 나와요?", "얼마예요?"
_VAGUE = re.compile(
    r"((그럼|그러면) )?(\S{1,6}(은|는|도)(요?| (돼요|되나요|가능해요|가능한가요|괜찮아요|나와요|나오나요))"
    r"|(몇 ?|며칠|얼마|언제|왜|어디|어떻게)\S{0,6}( (돼요|되나요|해요|하나요))?)[?!. ]*")
# 앞 대화를 봐야 아는 말. 고친 질문에 남아 있으면 안 된다
_POINTS_BACK = re.compile(r"(?<![가-힣])(그(거|것|건|게|때)|거기|그런? (?=[가-힣])|앞서|이전에 (답|말))|언급(된|한)")

# 모델이 가끔 같은 글자를 되풀이하거나 문장을 끝맺지 못한다
_BROKEN = re.compile(r"(\S)\1{3}|\?\?|…|\u200b|[^요까오?!. ][?!. ]*$")

# 묻는 말이 없는 온전한 문장은 예, 아니요를 묻는다. "월급은요?", "5명이면요?"는 뒤가 생략된 말이라 뺀다
_ASKS_WHAT = re.compile(r"언제|어디|어떤|어떻|어떡|어느|누구|누가|얼마|몇|며칠|왜|무엇|무슨|뭐|뭘")
_SENTENCE = re.compile(r"(?<!은)(?<!는)(?<!도)(?<!면)(?<!만)(?<!서)(?<!부터)(?<!까지)(요|까)[?!.~ ]*$")
# "계약을 위반하면", "해지할 경우"처럼 덧붙인 조건
_CONDITION = re.compile(r"([가-힣]{2})(?:하면|할 (?:때|경우)|했을 (?:때|경우)|한 경우|하는 경우|하게 되면)")

# 숫자가 같아도 단위(3개월, 3년), 범위(미만, 이상), 기준 기간(주 15시간, 월 15시간)이 다르면 답이 달라진다
_QUANTITY = re.compile(
    r"(\d+(?:\.\d+)?)\s*([억만천]*\s*원|명|인|개월|달|년|주|일|시간|시|분|월|배|세|살|회|번|조|항|%|퍼센트|프로)?"
    r"(?:\s*(?:이|을|를|인)?\s*(이상|이하|미만|초과|넘))?")
_SAME_UNIT = {"인": "명", "달": "개월", "퍼센트": "%", "프로": "%", "살": "세", "번": "회", "넘": "초과"}
_PERIOD = re.compile(
    r"(시간당|하루|1일|매일|일주일|1주일|1주|매주|(?<![가-힣])주|한 ?달|매달|매월|(?<![가-힣])월|(?<![가-힣])연|1년|매년)"
    r"(?:에|에는|당)?\s*(\d+(?:\.\d+)?)")
_SAME_PERIOD = {"1일": "하루", "매일": "하루", "일주일": "주", "1주일": "주", "1주": "주", "매주": "주",
                "한달": "월", "매달": "월", "매월": "월", "1년": "연", "매년": "연"}
_COMPARES = re.compile(r"달라|다르|다른|차이|비교")  # "5명이면 뭐가 달라요?"는 앞의 사람 수와 견주는 질문이다

# 법률 용어로 바꿀 때 서로 섞이기 쉬운 돈과 기준. (지켜야 하는 말, 대신 써도 되는 법률 용어). 띄어쓰기를 없앤 글에서 찾는다
_WAGE = r"(?<!최저)(?<!통상)(?<!평균)임금"
_PAY_TERMS = (
    (r"식대|식비|식사비|밥값|점심값", None),
    (r"(식사|밥)(를|을|도|은|는)?(제공|주|줘|준)|급식|구내식당", None),  # 돈이 아닌 것으로 주는 식사
    (r"교통비|차비|출퇴근비", None),
    (r"최저(임금|시급)", None),
    (r"통상임금", None),
    (r"평균임금", None),
    (r"(?<!최저)시급|시간급", _WAGE),
    (r"연봉", _WAGE),
    (r"퇴직금|퇴직급여", None),
    (rf"월급|급여|{_WAGE}", r"보수"),
)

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
    choices: list[str]  # 여러 뜻으로 읽힐 때 되물을 질문


class _Terms(BaseModel):
    searchable: bool
    question: str


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


def _quantities(text: str) -> set[tuple[str, str, str]]:
    """글에 나온 (숫자, 단위, 범위). "5인 미만"과 "5명 미만"은 같다."""
    found = _QUANTITY.findall(text.replace(",", ""))
    return {(number, *(_SAME_UNIT.get(word, word) for word in ("".join(unit.split()), limit))) for number, unit, limit in found}


def _periods(text: str) -> set[tuple[str, str]]:
    """글에 나온 (기준 기간, 숫자). "일주일에 15시간"과 "주 15시간"은 ("주", "15")로 같다."""
    found = [(word.replace(" ", ""), number) for word, number in _PERIOD.findall(text.replace(",", ""))]
    return {(_SAME_PERIOD.get(word, word), number) for word, number in found}


def _quantity_problem(question: str, changed: str, known: str) -> str | None:
    """바꾼 질문의 숫자가 뜻하는 것이 달라진 이유. question의 조건은 남아야 하고, 더한 것은 known과 같아야 한다."""
    asked, used, said = _quantities(question), _quantities(changed), _quantities(known)
    for number, unit, _ in used:
        units = {u for n, u, _ in said if n == number}
        if unit and units and not units & {unit, ""}:  # 단위 없이 적은 숫자에는 단위를 붙여도 된다
            return f"{number}의 단위를 바꿨다"
    for number, unit, limit in asked:
        if not any(n == number and (u == unit or not (u and unit)) and limit in ("", r) for n, u, r in used):
            return f"마지막 질문의 조건({number}{unit}{' ' if limit else ''}{limit})을 빼거나 바꿨다"
    people = [{n for n, u, _ in found if u == "명"} for found in (asked, used)]
    if people[0] and people[0] != people[1] and not _COMPARES.search(question):
        return "마지막 질문의 사람 수에 앞 대화의 사람 수를 섞었다"
    old, new = _periods(question), _periods(changed)
    for period, number in new:
        periods = {p for p, n in _periods(known) if n == number}
        if periods and period not in periods:
            return f"{number}의 기준 기간(주, 월 등)을 바꿨다"
    money = {n for n, u, _ in asked if u.endswith("원")}
    for period, number in old - new:
        # "월 200만원"은 "월급 200만원"처럼 고쳐도 뜻이 같다
        if number not in money or any(n == number for _, n in new):
            return f"{number}의 기준 기간({period})을 빼거나 바꿨다"
    return None


def _changes_pay_term(question: str, changed: str) -> bool:
    old, new = "".join(question.split()), "".join(changed.split())
    return any(re.search(words, old) and not re.search(f"{words}|{legal}" if legal else words, new)
               for words, legal in _PAY_TERMS)


def _text_problem(text: str, known: str) -> str | None:
    """모델이 쓴 질문을 그대로 보여 주거나 찾는 데 쓸 수 없는 이유. known은 앞 대화와 마지막 질문이다."""
    if not text or len(text) > MAX_QUESTION:
        return "질문이 비었거나 너무 길다"
    if _BROKEN.search(text):
        return "문장이 깨졌거나 끝나지 않았다"
    if _POINTS_BACK.search(text):
        return "앞 대화를 봐야 아는 말이 남았다. 앞 대화에서 찾아 넣는다"
    if _EXAMPLE in text and _EXAMPLE not in known:
        return f"대화에 없는 말({_EXAMPLE})을 넣었다"
    # 지어낸 숫자가 들어가면 회사 규모나 퇴직금 계산이 틀어진다
    if not _numbers(text) <= _numbers(known):
        return "대화에 없는 숫자를 넣었다"
    return None


def _added_conditions(text: str, known: str) -> list[str]:
    return [word for word in _CONDITION.findall(text) if word not in known]


def _is_guess(question: str, rewritten: str, talk: str) -> bool:
    """여러 뜻으로 읽히는 질문을 앞 대화와 잇지 못하고 짐작해서 고쳤는가."""
    linked = any(word in rewritten for word in _KEY_WORD.findall(talk) if word not in question)
    return bool(_VAGUE.fullmatch(question)) and not linked


def _rewrite_problem(question: str, rewritten: str, talk: str, asked: str | None = None) -> str | None:
    """고친 질문을 쓸 수 없는 이유. 문제가 없으면 None. 되물은 말에 답한 것이면 asked는 되묻기 전의 질문이다."""
    known = f"{talk} {question}"
    problem = _text_problem(rewritten, known) or _quantity_problem(question, rewritten, known)
    if problem:
        return problem
    # 비슷해 보여도 법에서는 뜻이 다를 수 있다(식대와 식사 제공)
    lost = [word for word in _KEY_WORD.findall(question) if word not in rewritten.replace(" ", "")]
    if lost:
        return f"마지막 질문에 있는 말을 빼거나 바꿨다({', '.join(lost)})"
    # "퇴직금이요"라고 답했으면 되묻기 전의 "얼마예요?"가 묻는 내용을 정한다
    if _SENTENCE.search(asked or question) and not _ASKS_WHAT.search(f"{asked or ''} {question}"):
        if _ASKS_WHAT.search(rewritten):
            return "예, 아니요로 답할 질문을 다른 것을 묻는 질문으로 바꿨다"
        added = _added_conditions(rewritten, known)
        if added and _KEY_WORD.search(question):
            return f"묻지 않은 조건({', '.join(added)})을 넣었다"
    return None


def _is_short(question: str) -> bool:
    return len(re.sub(r"[\s?!.,~]", "", question)) <= SHORT_QUESTION


def _unclear_alone(question: str) -> bool:
    """앞 대화 없이는 무엇을 묻는지 알 수 없는 짧은 질문인가."""
    return _is_short(question) and bool(_VAGUE.fullmatch(question) or _POINTS_BACK.search(question))


def _ask_back(choices: list[str]) -> str:
    # "무엇의 가격인가요?"처럼 주제가 없는 것은 보여 줘도 고를 수 없다
    examples = "\n".join(f"- {choice}" for choice in choices if _KEY_WORD.search(choice) and not re.search("무엇|어떤", choice))
    return f"{ASK_BACK} 이런 질문인가요?\n{examples}" if examples else f'{ASK_BACK} 예를 들어 "퇴직금은 언제 받나요?"처럼 적어 주세요.'


def rewrite_question(question: str, history: list[dict]) -> tuple[str, str | None]:
    """혼자서도 뜻이 통하게 고친 질문과, 답을 찾는 대신 되물을 말. 믿을 수 없게 고쳤으면 원래 질문을 쓴다."""
    if not history:  # 참고할 대화가 없으면 모델이 엉뚱한 선택지를 지어내므로 부르지 않는다
        return question, _ask_back([]) if _unclear_alone(question) else None
    # 이미 되물었으면 또 되묻지 않는다
    asked = history[-1]["question"] if (history[-1]["answer"] or "").startswith(ASK_BACK) else None
    can_ask = _is_short(question) and not asked
    talk = "\n".join(f"사용자: {turn['question']}\n챗봇: {turn['answer'] or '근거를 찾지 못했어요.'}" for turn in history)
    talk, question = ask.hide_personal(talk), ask.hide_personal(question)
    user = f"{as_document('앞 대화', talk)}\n\n{as_document('마지막 질문', question)}"
    retry = ""
    for _ in range(2):  # 잘못 고쳤으면 이유를 알려 주고 한 번만 더 고치게 한다
        try:
            # 추론을 끄면 글자가 깨지고 앞 대화와 잇지 못하는 일이 잦았다. 켜면 1초쯤 더 걸린다
            reply = llm.ask_json("LLM", _SYSTEM, user + retry, _Question, think=True)
        except llm.ModelFormatError:
            return question, None
        choices = [" ".join(choice.split()) for choice in reply.choices]
        known = f"{talk} {question}"
        choices = [choice for choice in dict.fromkeys(choices)
                   if choice != question and not _text_problem(choice, known) and not _added_conditions(choice, known)][:3]
        if can_ask and len(choices) > 1:
            return question, _ask_back(choices)
        rewritten = " ".join(reply.question.split())
        problem = _rewrite_problem(question, rewritten, talk, asked)
        if problem is None:
            if can_ask and _is_guess(question, rewritten, talk):
                return question, _ask_back(choices or [rewritten])
            return rewritten, None
        retry = f"\n\n앞에서 고친 질문은 쓸 수 없었다. {problem}. 묻는 내용과 낱말을 그대로 두고 다시 적는다."
    # "그때 월급은 나와요?"를 그대로 찾으면 엉뚱한 답이 나온다
    return question, _ask_back([]) if can_ask and _POINTS_BACK.search(question) else None


def to_law_question(question: str) -> str:
    """일상말을 법률 용어로 바꾼 질문. 다시 찾지 않는 편이 나으면 빈 글을 돌려준다."""
    question = ask.hide_personal(question)
    reply = llm.ask_json("LLM", _TERMS_SYSTEM, as_document("질문", question), _Terms)
    changed = " ".join(reply.question.split())
    if not reply.searchable or changed == question or len(changed) > MAX_QUESTION:
        return ""
    # 직원 수 같은 숫자가 빠지거나 늘면 다른 회사에 관한 답이 되고, 식대가 식사 제공으로 바뀌면 다른 질문이 된다
    if (_numbers(changed) != _numbers(question) or _quantity_problem(question, changed, question)
            or _changes_pay_term(question, changed)):
        return ""
    return changed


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
    return "질문 고치기" if state["history"] or _unclear_alone(state["question"]) else "답 찾기"


def guide(state: ChatState) -> ChatState:
    return {"result": {"answer": None, "sources": [], "notice": GUIDE}}


def rewrite(state: ChatState) -> ChatState:
    rewritten, ask_back = rewrite_question(state["question"], state["history"])
    if ask_back:
        return {"result": {"answer": None, "sources": [], "notice": ask_back}}
    return {"rewritten": rewritten}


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
    graph.add_conditional_edges("질문 고치기", lambda state: END if "result" in state else "답 찾기", ["답 찾기", END])
    graph.add_edge("안내하기", END)
    graph.add_conditional_edges("답 찾기", after_answer, ["법률 용어로 바꾸기", END])
    graph.add_conditional_edges("법률 용어로 바꾸기", lambda state: "답 찾기" if state["law_question"] else END,
                                ["답 찾기", END])
    # 문서와 대화를 남기지 않도록 중간 저장(체크포인트)을 쓰지 않는다
    return graph.compile(checkpointer=False)


GRAPH = build_graph()


def answer_question(question: str, posting: str, contract: str, company_size: str, history: list[dict]) -> dict:
    """답과 출처. 질문을 고쳐서 이해했으면 understood에, 답 대신 안내할 말이 있으면 notice에 담는다."""
    history = [turn for turn in history if turn["answer"] != GUIDE]  # 인사는 질문을 알아듣는 데 도움이 되지 않는다
    state = {"question": question, "posting": posting, "contract": contract, "company_size": company_size,
             "history": history, "started": time.monotonic()}
    # LangGraph는 환경 변수에 따라 실행 내용을 LangSmith로 보낸다. 문서가 나가지 않게 항상 끈다
    with tracing_context(enabled=False):
        return GRAPH.invoke(state)["result"]
