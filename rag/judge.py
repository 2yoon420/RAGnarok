"""LLM이 하는 두 가지 일: 문장의 뜻 비교하기, 쉬운 설명과 물어볼 말 만들기."""

import re
from typing import Literal

from pydantic import BaseModel

from rag import llm
from rag.extract import DOCUMENT_RULE, Condition, as_document
from rag.schema import Category, Source

# 직접 지은 문제 10개를 두 번씩 재니 정답 수는 추론을 켜든 끄든 같았다(20번 중 18번).
# 끄면 답이 끝없이 길어져 60초를 넘긴 일이 있어 켠다.
JUDGE_THINKS = True

BANNED = ("위법", "불법", "사기")
ABSENT = "(적혀 있지 않음)"


class _Verdict(BaseModel):
    category: Category
    status: Literal["불리", "재확인", "우대", "일치", "중립"]


class _Verdicts(BaseModel):
    verdicts: list[_Verdict]


class _Explanation(BaseModel):
    explanation: str
    question: str


_JUDGE_SYSTEM = f"""채용공고와 근로계약서에서 뽑은 조건을 항목마다 비교해, 일할 사람의 입장에서 상태를 하나 고른다. {DOCUMENT_RULE}

상태
- 일치: 표현이 달라도 뜻이 같다. 계약서가 더 자세할 뿐 공고와 어긋나지 않는다.
- 불리: 계약서의 조건이 공고보다 나쁘다.
- 우대: 계약서의 조건이 공고보다 좋다.
- 재확인: 한쪽이 모호하거나 "회사 규정에 따름", "협의"처럼 정해지지 않아 같은지 알 수 없다. 계산해야만 알 수 있는 것도 재확인이다.
- 중립: 공고에 없고 계약서에만 있으며, 유리하지도 불리하지도 않다.

항목별 규칙
- 고용 형태: 공고가 정규직인데 계약서에 계약이 끝나는 날이나 기간이 있으면 불리. 계약서에 기간을 정하지 않는다고 적혀 있으면 일치.
- 식대: 식대와 교통비 같은 수당을 모두 본다. 공고에 없던 수당을 계약서에서 따로 더 주면 우대. 따로 준다던 것을 임금에 포함하면 불리.
- 퇴직금: 따로 준다던 것을 월급에 포함하면 불리.
- 휴일, 연차, 4대보험: 법에 따른다는 말과 그 내용을 풀어 쓴 말은 일치.
- 근무 장소, 업무내용: 회사가 마음대로 바꿀 수 있다는 말이 계약서에만 있으면 재확인.

공고에 "{ABSENT}"이면 계약서에만 있는 조건이다. 일할 사람에게 부담이 되면(위약금, 임금을 깎는 수습, 수당을 임금에 포함 등) 불리, 혜택이 늘면 우대, 근로조건을 보통으로 적은 것이면 중립, 판단하기 어려우면 재확인. 법에 따른다는 말은 혜택이 늘어난 것이 아니므로 중립. 이때 일치는 쓰지 않는다. 공고에도 있는 조건에는 중립을 쓰지 않는다.

verdicts에 받은 항목을 빠짐없이 한 번씩 넣는다."""


def _describe(condition: Condition | None) -> str:
    if condition is None:
        return ABSENT
    return f"{condition.value} / 원문: {condition.quote}" if condition.quote else condition.value


def judge_meaning(
    pairs: dict[str, tuple[Condition | None, Condition]], think: bool | None = None
) -> dict[str, str]:
    """항목별 상태. 모델이 빠뜨린 항목은 재확인으로 둔다."""
    if not pairs:
        return {}
    lines = [
        f"[{category}]\n공고: {_describe(posting)}\n계약서: {_describe(contract)}"
        for category, (posting, contract) in pairs.items()
    ]
    answer = llm.ask_json(
        "LLM",
        _JUDGE_SYSTEM,
        as_document("비교할 조건", "\n\n".join(lines)),
        _Verdicts,
        think=JUDGE_THINKS if think is None else think,
    )
    found: dict[str, str] = {}
    for verdict in answer.verdicts:
        found.setdefault(verdict.category, verdict.status)
    statuses = {}
    for category, (posting, _) in pairs.items():
        status = found.get(category, "재확인")
        # 한쪽에만 있으면 "일치"일 수 없고, 양쪽에 있으면 "중립"일 수 없다.
        if posting is None and status == "일치":
            status = "중립"
        elif posting is not None and status == "중립":
            status = "재확인"
        statuses[category] = status
    return statuses


_EXPLAIN_SYSTEM = f"""근로계약서에 서명하기 전인 사람에게 공고와 계약서의 차이를 쉬운 말로 알려 준다. {DOCUMENT_RULE}

- explanation: 공고와 계약서가 어떻게 다른지 "~해요"체로 한두 문장. "공고에는 ~, 계약서에는 ~"처럼 두 내용을 바로 견주고, 공고나 계약서가 무엇인지는 설명하지 않는다. 상태가 "빠짐"일 때만 계약서에서 찾지 못했다고 말한다. 고용 형태는 계약기간과 비교한 것이다. 계약서에 끝나는 날이 있으면 기간이 정해진 계약이라고 말한다.
- question: 회사에 정중하게 물어볼 말 한 문장. 확인하거나 계약서에 적어 달라고 부탁한다.
- 법 이야기는 받은 법령에 적힌 뜻을 벗어나지 않게 한다. 확실하지 않으면 하지 않는다. 받은 법령이 없거나 이 차이와 관련이 없으면 법 이야기를 하지 않는다.
- 법을 어겼다고 단정하지 않는다. "위법", "불법", "사기"라는 말을 쓰지 않는다.
- 주어진 내용에 없는 금액, 기간, 이유를 지어내지 않는다."""

# "계약서에는 ~ 없어요". 계약서에 적힌 조건을 없다고 잘못 설명하는 것을 찾는다.
_SAYS_MISSING = re.compile(r"계약서에(?:(?!공고)[^.\n])*?(?:없|빠져|빠졌)|찾지 못|찾을 수 없")

_DEFAULT_EXPLANATION = {
    "불리": "계약서의 조건이 공고보다 불리하게 적혀 있어요. 두 문서의 원문을 함께 확인해 보세요.",
    "빠짐": "계약서에서 이 조건을 찾지 못했어요.",
    "재확인": "공고와 계약서의 조건이 같은지 확실하지 않아요. 두 문서의 원문을 함께 확인해 보세요.",
}
_DEFAULT_QUESTION = {
    "불리": "이 조건이 공고와 다르게 적힌 이유를 알려 주실 수 있나요?",
    "빠짐": "이 조건을 계약서에 적어 주실 수 있나요?",
    "재확인": "이 조건이 공고와 같은지 확인해 주실 수 있나요?",
}


def default_explanation(status: str) -> tuple[str, str]:
    return _DEFAULT_EXPLANATION[status], _DEFAULT_QUESTION[status]


def find_wording_problem(text: str, sources: list[Source]) -> str | None:
    """단정하는 말이나 찾은 조문에 없는 법 이야기가 있으면 그 이유."""
    if any(word in re.sub(r"\s", "", text) for word in BANNED):
        return "쓰지 말아야 할 말이 있음"
    known = " ".join(f"{source.title} {source.text}" for source in sources)
    plain = re.sub(r"\s", "", known)
    for article in re.findall(r"제?\s*\d+\s*조(?:\s*의\s*\d+)?(?:\s*제\s*\d+\s*항)?", text):
        name = re.sub(r"\s", "", article)
        name = name if name.startswith("제") else f"제{name}"
        if not re.search(re.escape(name) + r"(?!\d|의\d)", plain):
            return "받은 법령에 없는 조문을 말함"
    for law in re.findall(r"[가-힣]*법(?=$|[^가-힣]|[은이을의에상과도]|으로|에서|률|령)", text):
        if law.endswith("방법") or law == "법":
            if law == "법" and not sources:
                return "받은 법령이 없는데 법을 말함"
            continue
        if law not in plain:
            return "받은 법령에 없는 법을 말함"
    return None


def explain(
    category: str,
    status: str,
    posting: Condition | None,
    contract: Condition | None,
    sources: list[Source],
) -> tuple[str, str]:
    """(설명, 물어볼 말). 쓸 수 없는 말이 두 번 나오면 미리 적어 둔 문장을 쓴다."""
    laws = "\n\n".join(f"{source.title}\n{source.text}" for source in sources) or "(없음)"
    user = (
        f"항목: {category}\n상태: {status}\n"
        + as_document("조건", f"공고: {_describe(posting)}\n계약서: {_describe(contract)}")
        + f"\n\n받은 법령\n{laws}"
    )
    problem = None
    for _ in range(2):
        retry = f"\n\n앞의 답은 쓸 수 없었다({problem}). 이 문제가 없게 다시 쓴다." if problem else ""
        answer = llm.ask_json("LLM", _EXPLAIN_SYSTEM, user + retry, _Explanation, think=JUDGE_THINKS)
        explanation, question = answer.explanation.strip(), answer.question.strip()
        if not explanation or not question:
            problem = "빈 문장"
            continue
        problem = find_wording_problem(f"{explanation}\n{question}", sources)
        if status == "불리" and contract and _SAYS_MISSING.search(explanation):
            problem = "계약서에 적힌 조건을 없다고 말함"
        if not problem:
            return explanation, question
    return default_explanation(status)
