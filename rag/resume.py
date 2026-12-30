"""공고와 자기소개서 비교: 요건 고르기 → 근거 문장 찾기 → 코드로 확인. 법령 검색과 합격 예측은 하지 않는다.

모델은 문장을 옮겨 쓰지 않고 번호로만 고른다. 그래서 화면에 나오는 문장은 늘 원문 그대로다.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from rag import llm
from rag.extract import DOCUMENT_RULE, as_document
from rag.judge import BANNED

NO_REQUIREMENTS_WARNING = "공고에서 자격요건이나 우대사항을 찾지 못했습니다. 그 부분까지 넣었는지 확인해 주세요."
SKIPPED_WARNING = "자기소개서에 쓰지 않는 조건은 비교하지 않았습니다"

# 한 번에 물어볼 요건의 수와, 공용 API에 한꺼번에 보내는 요청 수의 한도
BATCH = 8
MAX_CALLS = 4
VOTES = 3

NOT_SEEN = (
    "자기소개서에서 관련된 내용을 찾지 못했어요.",
    "해당하는 경험이나 자격이 있다면 자기소개서에 추가해 보세요. 없다면 지어내지 말고, "
    "준비 중인 내용이나 비슷한 경험이 있는지 생각해 보세요.",
)
_DEFAULTS = {
    "충족": (
        "자기소개서에서 관련된 경험을 찾았어요.",
        "맡은 일과 결과가 잘 드러나는지 한 번 더 읽어 보세요.",
    ),
    "보완": (
        "관련된 말은 있지만 요건에 맞는 경험이 구체적으로 보이지 않아요.",
        "실제로 한 일이 있다면 언제, 어디서, 무엇을 했고 결과가 어땠는지 한두 문장으로 더 적어 보세요.",
    ),
}
_PERIOD_TIP = "실제로 일하거나 공부한 기간이 더 있다면 언제부터 언제까지였는지 함께 적어 보세요."


@dataclass(frozen=True)
class Requirement:
    text: str  # 공고에 적힌 그대로. 앞의 기호와 제목만 뗀다
    kind: Literal["필수", "우대"]


class _Picked(BaseModel):
    number: int
    kind: Literal["필수", "우대"]
    not_for_resume: bool


class _Requirements(BaseModel):
    requirements: list[_Picked]


class _Finding(BaseModel):
    requirement: int
    sentences: list[int]
    status: Literal["충족", "보완", "안 보임"]
    explanation: str
    tip: str


class _Findings(BaseModel):
    findings: list[_Finding]


def split_sentences(document: str) -> list[tuple[int, int]]:
    """줄과 문장의 (시작, 끝) 자리. "0.5초"나 "1. 제목"에서는 나누지 않는다."""
    spans = []
    for line in re.finditer(r"[^\n]+", document):
        start = line.start()
        for end in re.finditer(r"(?<=[^\d\s][.!?])\s+", line[0]):
            spans.append((start, line.start() + end.start()))
            start = line.start() + end.end()
        spans.append((start, line.end()))
    trimmed = []
    for start, end in spans:
        text = document[start:end]
        if text.strip():
            left = start + len(text) - len(text.lstrip())
            trimmed.append((left, left + len(text.strip())))
    return trimmed


def _numbered(document: str, spans: list[tuple[int, int]]) -> str:
    return "\n".join(f"{number}: {document[a:b]}" for number, (a, b) in enumerate(spans, 1))


_PICK_SYSTEM = f"""채용공고에서 지원자가 갖춰야 하는 요건이 적힌 줄을 모두 고른다. {DOCUMENT_RULE}

규칙
- 줄마다 앞에 번호가 있다. number에는 그 번호를 적는다.
- 자격요건, 지원자격, 필수, 우대사항에 적힌 경험, 능력, 기술, 자격증, 학력, 성향을 고른다.
- "자격요건" 같은 제목만 있는 줄, 회사 소개, 맡을 업무, 고용 형태, 급여, 근무시간, 휴가, 복지, 근무지, 제출 서류, 전형 절차는 고르지 않는다.
- "학력 무관", "경력 무관"처럼 갖출 것이 없는 줄은 고르지 않는다.
- kind: 우대사항이거나 있으면 좋다고 적힌 것은 우대, 나머지는 필수.
- not_for_resume: 병역, 결격사유, 비자, 나이, 입사 가능한 날처럼 자기소개서에 경험으로 쓰지 않는 조건이면 true, 나머지는 false."""

_BULLET = re.compile(r"^(?:[\s\-–—*•·ㆍ▪■□●○◦※✓✔]+|\(?\d{1,2}[.)]\s+|[①-⑳]\s*)+")
_NAME = r"\s*(?:자격\s*요건|지원\s*자격|자격\s*조건|필수\s*(?:요건|사항|조건)?|우대\s*(?:사항|요건|조건)?)\s*"
_HEADING = re.compile(rf"^(?:[\[<【(]{_NAME}[\]>】)]\s*[:：]?|{_NAME}[:：])\s*")


def _clean(line: str) -> str:
    return _HEADING.sub("", _BULLET.sub("", line)).strip()


def pick_requirements(posting: str) -> tuple[list[Requirement], list[str]]:
    """공고의 요건과, 자기소개서에 쓰지 않아 뺀 조건."""
    spans = split_sentences(posting)
    answer = llm.ask_json(
        "EXTRACT", _PICK_SYSTEM, as_document("채용공고", _numbered(posting, spans)), _Requirements
    )
    picked = {item.number: item for item in reversed(answer.requirements)}
    found, skipped, seen = [], [], set()
    for number, (start, end) in enumerate(spans, 1):
        text = _clean(posting[start:end])
        if number not in picked or len(text) < 2 or text in seen:
            continue
        seen.add(text)
        if picked[number].not_for_resume:
            skipped.append(text)
        else:
            found.append(Requirement(text, picked[number].kind))
    return found, skipped


_FIND_SYSTEM = f"""지원하기 전인 사람을 위해, 공고의 요건마다 자기소개서에 근거가 있는지 본다. {DOCUMENT_RULE}

상태
- 충족: 요건에 맞는 경험을 무엇을 했는지까지 적은 문장이 있다. 요건에 기간이나 수준이 있으면 그것도 채운다.
- 보완: 관련된 말은 있지만 "써 봤다", "할 수 있다", "자신 있다"처럼 무엇을 했는지 없다. 또는 기간이나 수준이 모자라거나 적혀 있지 않다. 또는 요건의 일부만 보인다.
- 안 보임: 관련된 문장이 없다. 배우고 싶다는 계획, 해 본 적이 없다는 말, 요건과 다른 기술의 경험만 있어도 안 보임이다.
- 충족과 보완 가운데 애매하면 보완.

규칙
- "A 또는 B"는 하나만 있어도 된다. "A, B"나 "A와 B"는 모두 있어야 한다.
- 요건에 있는 기술의 한 종류를 쓴 경험은 맞는 경험이다. 예: 요건이 "클라우드 경험"일 때 AWS를 쓴 경험.
- 성향이나 태도의 요건은 그런 모습이 드러나는 일을 적었을 때만 충족이고, 그렇다고 말만 했으면 보완이다.
- 자기소개서에 적힌 것만 본다. 적히지 않은 것을 추측하지 않는다.
- sentences: 근거가 되는 문장의 번호. 가장 잘 맞는 문장부터 적고, 안 보임이면 빈 목록.
- explanation: 왜 이 상태인지 "~해요"체로 한 문장. 요건과 자기소개서의 내용을 함께 말한다.
- tip: 자기소개서를 어떻게 고치면 좋은지 "~해 보세요"로 한 문장. 보완이면 "실제로 ~한 적이 있다면"처럼 사실일 때만 적으라는 말로 시작한다. 없는 경험이나 숫자를 지어내거나 예로 들지 않고, 더 많이 한 것처럼 보이게 하라고 하지 않는다.
- 문장 번호를 explanation과 tip에 쓰지 않는다. 합격이나 탈락을 말하지 않는다. "위법", "불법", "사기"라는 말도 쓰지 않는다.

findings에 받은 요건을 빠짐없이 한 번씩 넣고, requirement에는 요건의 번호를 적는다."""

# 합격을 예측하는 말과, 화면에 없는 문장 번호를 말하는 것, 끝이 이상한 말
_UNWANTED = re.compile(r"합격|탈락|붙을|떨어질|뽑힐|채용될|\d번(?:째)?문장|니다요")


# 보완 방법은 사실일 때만 적으라고 해야 한다. 조건 없이 "추가하세요"라고 하면 없는 경험을 쓰게 할 수 있다.
_ONLY_IF_TRUE = re.compile(r"다면|라면")


def _is_bad_tip(status: str, tip: str) -> bool:
    return "보이게" in tip or (status == "보완" and not _ONLY_IF_TRUE.search(tip))


def has_wording_problem(text: str, documents: str) -> bool:
    """단정하거나 합격을 예측하는 말, 문장 번호, 두 문서에 없는 숫자가 있는가."""
    plain = re.sub(r"\s", "", text)
    if not plain or _UNWANTED.search(plain) or any(word in plain for word in BANNED):
        return True
    known = set(re.findall(r"\d+", documents))
    return any(number not in known for number in re.findall(r"\d+", text))


def _quote(numbers: list[int], spans: list[tuple[int, int]], resume: str) -> str | None:
    """가장 잘 맞는 문장. 바로 이어지는 문장도 골랐으면 함께 보여 준다."""
    if not numbers:
        return None
    first = last = numbers[0]
    while first - 1 in numbers:
        first -= 1
    while last + 1 in numbers:
        last += 1
    return resume[spans[first - 1][0] : spans[last - 1][1]]


_NEEDED = re.compile(r"(\d+)\s*(?:[~\-–]\s*\d+\s*)?(년|개월)\s*(?:이상|차\s*이상|[~\-–])|(\d+)\s*[~\-–]\s*\d+\s*(년|개월)")
# "24년 3월", "24년에"의 24년은 일한 기간이 아니라 연도다. "10년에 걸쳐"는 기간이다.
_SHORT_YEAR = r"(?<!\d)\d\d\s*년(?=\s*\d{1,2}\s*월|\s*(?:상|하)반기|\s*[~\-–]|부터|까지|에(?!\s*걸쳐))"
_LENGTH = re.compile(rf"(?!{_SHORT_YEAR})(?<!\d)(\d{{1,2}})\s*(년|개월)(?!\s*전)")
_DATE = r"((?:19|20)\d\d|(?<!\d)\d\d(?=\s*년))\s*[.년/\-]\s*(\d{1,2})\s*월?\.?"
_RANGE = re.compile(_DATE + r"\s*(?:부터|[~\-–])\s*" + _DATE)


def _months(count: str, unit: str) -> int:
    return int(count) * (12 if unit == "년" else 1)


def _full_year(year: str) -> int:
    """"24"는 2024, "98"은 1998."""
    number = int(year)
    return number if number >= 100 else number + (2000 if number < 70 else 1900)


def needed_months(requirement: str) -> int | None:
    """"1년 이상"처럼 요건에 적힌 최소 기간. 신입도 되는 요건은 기간이 없는 것으로 본다."""
    found = _NEEDED.search(requirement)
    if found is None or "신입" in requirement:
        return None
    return _months(found[1] or found[3], found[2] or found[4])


def written_months(text: str) -> int | None:
    """문장에 적힌 기간의 합. 적혀 있지 않으면 None."""
    total = [
        (_full_year(y2) - _full_year(y1)) * 12 + int(m2) - int(m1) + 1 for y1, m1, y2, m2 in _RANGE.findall(text)
    ]
    total += [_months(count, unit) for count, unit in _LENGTH.findall(_RANGE.sub(" ", text))]
    return sum(total) if total else None


def _check_period(requirement: str, evidence: str) -> str | None:
    """기간이 모자라거나 없으면 그 이유. 모델이 숫자를 잘못 견주는 것을 막는다."""
    needed = needed_months(requirement)
    if needed is None:
        return None
    written = written_months(evidence)
    if written is None:
        return "관련된 경험은 보이지만, 공고에서 요구한 기간을 채웠는지는 적혀 있지 않아요."
    if written < needed:
        return "관련된 경험은 보이지만, 적힌 기간이 공고에서 요구한 기간보다 짧아요."
    return None


def _ask(numbers: list[int], requirements: list[Requirement], shown: str) -> list[_Finding]:
    listed = "\n".join(f"{number}: {requirements[number - 1].text}" for number in numbers)
    user = f"{as_document('공고의 요건', listed)}\n\n{as_document('자기소개서', shown)}"
    findings = llm.ask_json("LLM", _FIND_SYSTEM, user, _Findings, think=True).findings
    return list({item.requirement: item for item in reversed(findings) if item.requirement in numbers}.values())


def _choose(votes: list[_Finding], sentence_count: int, documents: str) -> _Finding:
    """가장 많이 나온 상태의 답. 수가 같으면 보완, 안 보임, 충족 순서로 고른다."""
    for vote in votes:
        vote.sentences = [n for n in dict.fromkeys(vote.sentences) if 1 <= n <= sentence_count]
        if not vote.sentences:  # 근거 문장이 없으면 충족이나 보완이라고 할 수 없다
            vote.status = "안 보임"
    statuses = [vote.status for vote in votes]
    winner = max(("보완", "안 보임", "충족"), key=statuses.count)

    def flaws(vote: _Finding) -> tuple[bool, bool]:
        texts = (vote.explanation, vote.tip)
        wrong = _is_bad_tip(winner, vote.tip) or any(has_wording_problem(text, documents) for text in texts)
        return wrong, not vote.explanation.strip().endswith("요.")

    return min((vote for vote in votes if vote.status == winner), key=flaws)


def _find_evidence(requirements: list[Requirement], resume: str, documents: str) -> dict[int, _Finding]:
    """요건을 나눠 묻되, 같은 질문을 세 번 해서 가장 많이 나온 상태를 쓴다.

    temperature가 0이어도 같은 요건의 답이 가끔 바뀌었다. 한 번만 물으면 볼 때마다 결과가 달라질 수 있다.
    """
    spans = split_sentences(resume)
    shown = _numbered(resume, spans)
    numbers = list(range(1, len(requirements) + 1))
    batches = [numbers[start : start + BATCH] for start in range(0, len(numbers), BATCH)]
    votes: dict[int, list[_Finding]] = {number: [] for number in numbers}
    problem: llm.ModelError | None = None
    with ThreadPoolExecutor(MAX_CALLS) as pool:
        calls = [pool.submit(_ask, batch, requirements, shown) for _ in range(VOTES) for batch in batches]
        for call in calls:
            try:
                findings = call.result()
            except llm.ModelError as error:  # 한 번 실패해도 나머지 답으로 정할 수 있다
                problem = error
                continue
            for item in findings:
                votes[item.requirement].append(item)
    if not all(votes.values()):
        # 보지 못한 요건을 "안 보임"이라고 하면 틀린 결과가 된다.
        raise problem or llm.ModelFormatError("비교와 설명 모델의 답에 빠진 요건이 있습니다")
    return {number: _choose(votes[number], len(spans), documents) for number in numbers}


def _make_item(
    requirement: Requirement, finding: _Finding, spans: list[tuple[int, int]], resume: str, documents: str
) -> dict:
    status: str = finding.status
    quote = _quote(finding.sentences, spans, resume) if status != "안 보임" else None
    if quote is None:
        explanation, tip = NOT_SEEN
    else:
        written = (finding.explanation.strip(), finding.tip.strip())
        explanation, tip = (
            default if has_wording_problem(text, documents) else text
            for text, default in zip(written, _DEFAULTS[status])
        )
        if _is_bad_tip(status, tip):
            tip = _DEFAULTS[status][1]
        evidence = "\n".join(resume[slice(*spans[number - 1])] for number in finding.sentences)
        short = _check_period(requirement.text, evidence)
        if short:
            status, explanation, tip = "보완", short, _PERIOD_TIP
    return {
        "category": requirement.text,
        "kind": requirement.kind,
        "status": status,
        "title": requirement.text,
        "explanation": explanation,
        "posting_quote": requirement.text,
        "resume_quote": quote,
        "tip": tip,
    }


def compare_resume(posting: str, resume: str) -> dict:
    """공고의 요건마다 상태, 두 문서의 문장, 이유, 보완 방법. 모델을 쓸 수 없으면 ModelError."""
    requirements, skipped = pick_requirements(posting)
    warnings = []
    if skipped:
        warnings.append(f"{SKIPPED_WARNING}: {', '.join(skipped)}")
    if not requirements:
        warnings.insert(0, NO_REQUIREMENTS_WARNING)
        return {"items": [], "suggestions": [], "warning": " ".join(warnings)}

    documents = f"{posting}\n{resume}"
    findings = _find_evidence(requirements, resume, documents)
    spans = split_sentences(resume)
    items = [
        _make_item(requirement, findings[number], spans, resume, documents)
        for number, requirement in enumerate(requirements, 1)
    ]
    order = ("안 보임", "보완", "충족")
    items.sort(key=lambda item: (order.index(item["status"]), item["kind"] != "필수"))
    return {"items": items, "suggestions": [], "warning": " ".join(warnings) or None}
