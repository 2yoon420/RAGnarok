"""질문에 답하기: 계산은 코드로, 나머지는 법령 찾기 → 답 쓰기 → 문장마다 근거 확인.

app/ai.py가 부르는 answer_question이 있다. 답과 함께 돌려주는 출처는 저장된 법령이거나,
공고와 계약서에 그대로 있는 줄이다. 회사 규모에 적용되지 않는 법령은 출처로 쓰지 않는다.
"""

import re
from dataclasses import dataclass
from threading import Lock

from pydantic import BaseModel

from rag import llm
from rag.calculate import calculate
from rag.extract import DOCUMENT_RULE, as_document
from rag.index import open_store
from rag.judge import find_wording_problem
from rag.schema import Source, employees_for
from rag.scope import (
    FIXED_TERM,
    HIRING,
    LABOR,
    MINIMUM_WAGE,
    MINIMUM_WAGE_DECREE,
    find_scope,
    scope_label,
)
from rag.search import find_laws

UNKNOWN_SIZE_WARNING = (
    "회사 규모를 몰라 모든 회사에 적용되는 법으로만 답했어요. 규모를 고르면 더 자세히 답할 수 있어요."
)
NO_VERDICT = "법에 맞는지는 이 서비스가 판단하지 않아요. 고용노동부 상담전화 1350에서 확인할 수 있어요."
SEE_SOURCES = "질문과 관련된 조항을 찾았어요. 아래 출처의 원문을 직접 확인해 주세요."
SEE_MORE = "질문과 관련된 조항도 아래 출처에 넣었어요. 원문을 함께 확인해 주세요."
SEE_PENALTY = "벌칙의 내용과 예외는 아래 출처의 조문 원문에서 확인해 주세요."
NO_PENALTY = "벌칙은 이 서비스가 설명하지 않아요. 고용노동부 상담전화 1350에서 확인할 수 있어요."
RETRY = "\n\n앞의 답은 판단이나 결론만 있어 쓸 수 없었다. 자료에 적힌 내용만 그대로 옮겨 다시 쓴다."
SMALL = "4명 이하"
LARGEST = "30명 이상"  # 규모 때문에 빠진 조항이 있는지 찾을 때 쓴다
TOP_K = 5
MAX_NOT_APPLIED = 2
_opening = Lock()  # 여러 질문이 동시에 벡터 DB를 처음 열면 충돌한다

# 검색만으로는 잘 나오지 않거나 일부만 나오면 틀리기 쉬운 조항. 답은 적지 않고 볼 조항만 적는다.
ALWAYS_READ: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        r"해고|(잘|짤)(리|릴|려|렸|린)",
        (f"{LABOR} 제23조제1항", f"{LABOR} 제26조", f"{LABOR} 제27조제1항", f"{LABOR} 제27조제2항"),
    ),
    (
        r"수습.*(최저|월급|임금|급여|시급|%|퍼센트|감액|깎)|(최저|월급|임금|급여|시급|감액|깎).*수습",
        (f"{MINIMUM_WAGE} 제5조제2항", f"{MINIMUM_WAGE_DECREE} 제3조"),
    ),
    (
        r"(공고|광고).*(계약|달라|다르|다른|바뀌|바꾸)|계약.*(공고|광고)",
        (f"{HIRING} 제4조제3항",),
    ),
    (
        r"(계약직|기간제).*(\d ?년|정규직|최대|계속|몇 ?년)|재계약|정규직.*(전환|바꿔|바뀌)",
        (f"{FIXED_TERM} 제4조제1항", f"{FIXED_TERM} 제4조제2항"),
    ),
    (
        r"(야근|잔업|(연장|야간|휴일|초과) ?근[로무]).*(수당|돈|임금|받|배)|(연장|야간|휴일|초과|가산) ?(수당|임금)",
        tuple(f"{LABOR} 제56조제{n}항" for n in (1, 2, 3)),
    ),
    (r"주휴", (f"{LABOR} 제55조제1항", f"{LABOR} 시행령 제30조제1항", f"{LABOR} 제18조제3항")),
    (
        r"52 ?시간|(주|하루|일주일|1일).{0,8}시간.*(넘|초과|최대|까지|이상 ?일)|(연장 ?근로|야근|잔업).*(몇 ?시간|한도|최대|얼마나 할)",
        (f"{LABOR} 제50조제1항", f"{LABOR} 제50조제2항", f"{LABOR} 제53조제1항"),
    ),
    (r"계약서.*(받아야|안 ?[주줘써쓰]|못 ?받|교부|작성|써야|쓰지)", (f"{LABOR} 제17조제1항", f"{LABOR} 제17조제2항")),
    (r"공휴일|빨간 ?날|명절|설날|추석", (f"{LABOR} 제55조제2항",)),
    (r"연차", (f"{LABOR} 제60조제1항", f"{LABOR} 제60조제2항")),
    (
        r"(월급|임금|급여|주급|시급|알바비).*(안 ?[주줘준]|못 ?받|미지급|체불|밀[리려린]|떼[이먹]|주지 ?않)",
        (f"{LABOR} 제43조제1항", f"{LABOR} 제43조제2항", f"{LABOR} 제107조제1항"),
    ),
)
# 회사 규모에 따라 적용되지 않는다고 말할 때 근거로 보여 줄 적용 범위 조항
SCOPE_LAWS = {LABOR: f"{LABOR} 제11조제2항", FIXED_TERM: f"{FIXED_TERM} 제3조제2항", HIRING: f"{HIRING} 제3조"}

# 질문에 적힌 4명 이하 회사. "4명 이상"이나 "직원 4명이 야근하면"은 회사 크기가 아니므로 뺀다.
_SMALL = re.compile(
    r"(?<![\d,])[1-4] ?(명|인) ?(인|이하|미만|짜리|밖|뿐|사업장|가게|회사|규모)"
    r"|(직원|근로자|종업원|알바생?)(이|은|수가|수는)? ?(모두|전부|총)? ?[1-4] ?(명|인)"
    r"(?! ?이? ?(이상|넘|초과|(같이 |함께 |모두 )?(야근|연장|휴일|주말|잔업)))"
    r"|(?<![\d,])(5|다섯) ?(명|인) ?미만"
)
_ASKS_VERDICT = re.compile(r"위법|불법|위반|괜찮|문제(가|는)? ?(없|있|되|돼|될)|사기")
_ASKS_PENALTY = re.compile(r"처벌|벌금|징역|과태료|벌칙|감옥")
_PENALTY_LAW = re.compile(r"벌칙|과태료")

# 이 서비스는 법을 어겼는지 판정하지 않고, 형량은 모델이 자주 틀린다. 이런 문장은 보내지 않는다.
_VERDICT = re.compile(
    r"합법|적법|위배|위반|무효|유효|효력이 없|부합|충족(?!하면|한 경우|할 때)|맞지 않|문제(가|는)? ?(없|있|되|돼|될)|괜찮|(바꾼|어긴) 것|해당(해|합|돼|됩)"
    r"|법(에서|에서는|적으로|으로|이)? ?(허용|정당|가능)|기준에 (맞|따라 설정)|의미(예요|입니다|해요|합니다)|징역|벌금|과태료|처벌|벌칙"
)
# 모델이 자료를 이어 스스로 내린 결론은 자주 틀린다.
_CONCLUSION = re.compile(r"^(따라서|그러므로|그래서|결론적으로|즉|그 결과)[ ,]|므로|때문에|(내용|조건)이 (돼|되|됩)")
# 근거로 든 자료에 이 낱말이 없는데 쓰면 지어낸 것으로 본다.
_ONLY_IF_CITED = ("우선", "자동", "무조건", "해석")
# 계약서의 "월급의 90%"와 법의 "최저임금의 90%"는 기준이 다른데 모델이 자주 섞는다.
_WAGE_RATE = re.compile(r"(?<!최저)(?<!통상)(월급|급여|임금)(을|의|은|이)? ?(약 )?\d+ ?(%|퍼센트)")
# 자료에 없다는 말은 근거를 보여 줄 수 없다.
_ABSENCE = re.compile(
    r"(내용|규정|제한|조항|조건|언급|명시|항목|기준|요소)(이|가|은|는|도|된 것은|된 바)? ?(별도로 |따로 |전혀 )?"
    r"(없|적혀 있지 않|확인되지 않|나와 있지 않|(되어|돼) 있지 않)|(되어|돼|적혀|들어) 있지 않"
)

_SYSTEM = f"""근로계약서에 서명하기 전인 사람의 질문에 쉬운 말로 답한다. {DOCUMENT_RULE}

받는 자료는 번호가 붙은 법령([1], [2] …), 채용공고의 줄([공1] …), 근로계약서의 줄([계1] …)이다.

- sentences: 답을 한 문장씩 네 문장까지. 물어본 것에 먼저 답한다.
  - text: "~해요"체 한 문장. 번호는 적지 않는다.
  - refs: 그 문장의 내용이 적혀 있는 자료의 번호. 예: ["2"], ["계5"], ["공3", "계5"]. 그 번호의 자료에 적힌 내용만 text에 쓴다. 근거가 없는 문장은 만들지 않는다.
- "받을 수 있나요", "해야 하나요", "며칠인가요"처럼 권리나 기준을 물으면 법령을 근거로 답하고, 법령에 있는 조건과 예외를 빠뜨리지 않는다. 공고나 계약서에도 관련된 조건이 있으면 "계약서에는 ~"처럼 어디에 적힌 것인지 밝혀 덧붙인다.
- "적혀 있나요", "제 월급은 얼마인가요"처럼 문서의 내용을 물으면 공고와 계약서를 근거로 답한다.
- 조항이 정해 둔 상황(예: 경영상 이유로 해고할 때)이 질문과 다르면 쓰지 않는다.
- 채용공고는 근로계약이 아니다. 근로계약에 관한 조항을 공고에 그대로 적용하지 않는다.
- 조항에 조건이나 "다음 각 호"가 있으면 누구에게나 되는 것처럼 쓰지 않는다. 어떤 조건이 있는지 함께 적는다.
- 조항의 내용만 옮긴다. "~므로", "따라서"로 이어 새 결론을 만들지 않는다. 기준이 다른 비율이나 금액(예: 월급의 90%와 최저임금의 90%)을 같은 것으로 다루지 않는다.
- 자료에 답이 없으면 sentences를 비운다. 앞으로의 연봉이나 합격처럼 적혀 있지 않은 일은 예측하지 않는다. 자료에 없다는 문장도 만들지 않는다.
- not_applied: "이 회사에는 적용되지 않는 법령" 가운데 질문한 내용을 바로 정한 것의 번호. 이 법령의 내용은 sentences에 쓰지 않는다.
- 법을 어겼는지, 문제가 되는지, 기준을 충족하는지 판단하지 않는다. 지켜야 할 기준만 알려 준다. "위법", "위반", "불법", "사기"라는 말과 벌칙은 쓰지 않는다.
- 금액을 계산하지 않는다."""


class _Sentence(BaseModel):
    text: str
    refs: list[str]


class _Reply(BaseModel):
    sentences: list[_Sentence]
    not_applied: list[int]


@dataclass(frozen=True)
class Law:
    """저장된 값 그대로의 법령 조각."""

    title: str
    heading: str | None
    text: str
    min_employees: int
    kind: str
    url: str | None
    page: int | None

    def as_source(self) -> dict:
        """화면에 보낼 출처. 적용 범위를 정한 조항은 규모와 관계없이 보여 주므로 규모를 적지 않는다."""
        return {
            "kind": self.kind,
            "title": self.title,
            "text": self.text,
            "scope": None if self.sets_scope else scope_label(self.min_employees),
            "url": self.url,
            "page": self.page,
        }

    @property
    def sets_scope(self) -> bool:
        return (self.heading or "").replace(" ", "") == "적용범위"

    @property
    def name(self) -> str:
        return f"{self.title}({self.heading})" if self.heading else self.title


def hide_personal(text: str) -> str:
    """주민등록번호, 전화번호, 이메일을 가린 뒤 모델에 보낸다. 이름과 주소는 가리지 못한다."""
    text = re.sub(r"(?<!\d)\d{6}\s*-\s*\d{7}(?!\d)", "[주민등록번호]", text)
    text = re.sub(r"(?<!\d)0\d{1,2}[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)", "[전화번호]", text)
    return re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[이메일]", text)


def get_laws(titles: list[str]) -> list[Law]:
    """이름으로 찾은 법령을 받은 순서대로. 적용 규모를 확인하지 못한 조항은 뺀다."""
    if not titles:
        return []
    found = open_store().get(where={"title": {"$in": titles}}, include=["documents", "metadatas"])
    laws = {
        data["title"]: Law(
            title=data["title"],
            heading=data.get("heading"),
            text=text,
            min_employees=data["min_employees"],
            kind=data["kind"],
            url=data["url"],
            page=data.get("page"),
        )
        for text, data in zip(found["documents"], found["metadatas"])
        if "min_employees" in data
    }
    return [laws[title] for title in dict.fromkeys(titles) if title in laws]


def _collect_laws(
    question: str, company_size: str, always: list[Law]
) -> tuple[list[Law], list[Law], list[Law], str | None]:
    """(적용되는 법령, 적용되지 않지만 꼭 알릴 법령, 적용되지 않는 다른 법령, 검색 경고)."""
    employees = employees_for(company_size)
    found = find_laws(question, company_size, TOP_K)
    laws = [law for law in always if law.min_employees <= employees]
    laws += [law for law in get_laws([source.title for source in found.sources]) if law not in laws]
    must_tell = [law for law in always if law.min_employees > employees]
    if must_tell:
        # 적용되지 않는 조항은 코드가 알린다. 적용 범위 조항까지 주면 모델이 법 전체가 적용되지 않는다고 말한다.
        laws = [law for law in laws if not law.sets_scope]
    others = []
    if not always and employees < employees_for(LARGEST):
        wider = get_laws([source.title for source in find_laws(question, LARGEST, TOP_K).sources])
        others = [law for law in wider if law.min_employees > employees and not law.sets_scope]
    return laws, must_tell, others, found.warning


def _applies_partly(law: Law) -> bool:
    """4명 이하 회사에도 일부 내용은 적용되는 조항인가."""
    match = re.fullmatch(r"(.+) (제\d+조(?:의\d+)?)(?:제(\d+)항)?", law.title)
    if not match:
        return False
    law_name, article, paragraph = match.groups()
    return "일부 내용만" in (find_scope(law_name, article, paragraph and int(paragraph)).note or "")


def _tell_not_applied(laws: list[Law], company_size: str) -> list[str]:
    """규모 때문에 근거로 쓰지 않은 조항을 저장된 이름으로 알린다."""
    lines = []
    partly = [law for law in laws if _applies_partly(law)]
    if partly:
        lines.append(f"상시 4명 이하인 회사에는 일부 내용만 적용되는 조항이 있어요: {', '.join(law.name for law in partly)}.")
    rest = [law for law in laws if law not in partly]
    for employees in sorted({law.min_employees for law in rest}):
        names = ", ".join(law.name for law in rest if law.min_employees == employees)
        if company_size == "모름":
            lines.append(f"상시 {employees}명 이상인 회사라면 이 조항도 적용돼요: {names}.")
        else:
            lines.append(f"상시 {employees}명 이상인 회사에 적용되는 조항이라 이 회사에는 적용되지 않아요: {names}.")
    return lines


def _numbers(text: str) -> set[str]:
    """글에 나온 숫자. 뜻이 같은 다른 표현도 함께 넣는다."""
    text = text.replace(",", "")
    found = set(re.findall(r"\d+(?:\.\d+)?", text))
    for part in re.findall(r"100분의 ?(\d+)", text):
        found |= {part, str(100 - int(part))}
    found |= {str(int(number) * 10_000) for number in re.findall(r"(\d+)만", text)}
    found |= {str(int(number) // 10_000) for number in found if number.isdigit() and int(number) % 10_000 == 0}
    return found


def _is_supported(
    sentence: _Sentence, question: str, laws: dict[str, Law], lines: dict[str, str], name_document: bool
) -> bool:
    """문장이 근거로 든 자료에서 나왔고, 하지 말아야 할 말이 없는지 본다.

    name_document가 참이면 문서에 적힌 조건을 말할 때 어느 문서인지 밝혀야 한다.
    """
    text = sentence.text.strip()
    if not text or not sentence.refs or any(ref not in laws and ref not in lines for ref in sentence.refs):
        return False
    if any(rule.search(text) for rule in (_VERDICT, _CONCLUSION, _ABSENCE)):
        return False
    cited = [laws[ref] for ref in sentence.refs if ref in laws]
    quoted = " ".join(lines[ref] for ref in sentence.refs if ref in lines)
    source = " ".join([quoted, *(f"{law.title} {law.text}" for law in cited)])
    if not _numbers(text) <= _numbers(f"{source} {question}"):
        return False
    if any(word in text and word not in source for word in _ONLY_IF_CITED):
        return False
    # 법원에 청구해야 하는 일을 누구나 바로 받을 수 있는 것처럼 말하면 안 된다.
    if "청구" in text and "법원" in source and "법원" not in text:
        return False
    if _WAGE_RATE.search(text) and (cited or "최저" in text):
        return False
    # 두 문서가 다를 때 무엇이 적용되는지는 문서만 보고 말할 수 없다.
    if not cited and re.search(r"다르면|다를 (경우|때)|다르더라도|공고와 다른", text):
        return False
    # 법이 정한 내용이라고 말하려면 법령을 근거로 들어야 한다. 문서에 적힌 말을 옮길 때는 괜찮다.
    if not cited and (name_document or "법" in text.replace("방법", "")) and not re.search(r"공고|계약서", text):
        return False
    known = [(law.title, law.text) for law in cited] + [("", quoted)]
    sources = [
        Source(kind="law", title=title, summary=None, text=body, scope=None, url=None, page=None) for title, body in known
    ]
    return find_wording_problem(text, sources) is None


def _number_lines(document: str, mark: str) -> dict[str, str]:
    lines = [line.strip() for line in document.splitlines() if line.strip()]
    return {f"{mark}{number}": line for number, line in enumerate(lines, 1)}


def _show(numbered: dict[str, str]) -> str:
    return "\n".join(f"[{number}] {text}" for number, text in numbered.items()) or "(없음)"


def _write_answer(
    question: str, posting: str, contract: str, laws: list[Law], others: list[Law], name_document: bool
) -> tuple[list[str], list[Law], list[dict], list[Law]]:
    """(확인을 통과한 문장, 근거로 쓴 법령, 근거로 쓴 문서의 줄, 모델이 고른 적용되지 않는 법령)."""
    documents = {"posting": _number_lines(posting, "공"), "contract": _number_lines(contract, "계")}
    lines = documents["posting"] | documents["contract"]
    numbered = {str(number): law for number, law in enumerate(laws, 1)}
    skipped = {number: law for number, law in enumerate(others, len(laws) + 1)}
    user = "\n\n".join(
        [
            f"이 회사에 적용되는 법령\n{_show({n: f'{law.name}\n{law.text}' for n, law in numbered.items()})}",
            f"이 회사에는 적용되지 않는 법령\n{_show({n: f'{law.name}\n{law.text}' for n, law in skipped.items()})}",
            as_document("채용공고", hide_personal(_show(documents["posting"]))),
            as_document("근로계약서", hide_personal(_show(documents["contract"]))),
            as_document("질문", question),
        ]
    )
    for retry in ("", RETRY):
        reply = llm.ask_json("LLM", _SYSTEM, user + retry, _Reply, think=True)
        for sentence in reply.sentences:
            sentence.text = re.sub(r"\s*(\[[공계]?\d+\]|\([공계]\d+\)|\(\))", "", sentence.text)
            sentence.refs = [re.sub(r"[\[\]\s]", "", ref) for ref in sentence.refs]
        kept = [s for s in reply.sentences if _is_supported(s, question, numbered, lines, name_document)]
        if kept or not reply.sentences:
            break
    refs = list(dict.fromkeys(ref for sentence in kept for ref in sentence.refs))
    quotes = [
        {"kind": kind, "title": title, "text": documents[kind][ref]}
        for kind, title in (("contract", "근로계약서"), ("posting", "채용공고"))
        for ref in refs
        if ref in documents[kind]
    ]
    not_applied = [skipped[number] for number in dict.fromkeys(reply.not_applied) if number in skipped]
    return (
        [sentence.text.strip() for sentence in kept],
        [numbered[ref] for ref in refs if ref in numbered],
        quotes,
        not_applied[:MAX_NOT_APPLIED],
    )


def _result(answer: str, sources: list[dict], warning: str | None = None) -> dict:
    """근거가 없는 답은 돌려주지 않는다."""
    if not answer or not sources:
        return {"answer": None, "sources": [], "warning": warning}
    return {"answer": answer, "sources": sources, "warning": warning}


def answer_question(question: str, posting: str, contract: str, company_size: str) -> dict:
    """질문의 답과 출처. 근거가 없으면 answer는 None, sources는 [].

    company_size가 정해진 값이 아니면 ValueError, 모델이나 벡터 DB를 쓸 수 없으면 그 오류가 난다.
    """
    employees_for(company_size)
    with _opening:
        open_store()
    question = hide_personal(question)
    if company_size == "모름" and _SMALL.search(question):
        company_size = SMALL
    employees = employees_for(company_size)

    calculated = calculate(_SMALL.sub("", question), premium=company_size != SMALL)
    if calculated:
        answer, titles = calculated
        laws = [law for law in get_laws(list(titles)) if law.min_employees <= employees]
        return _result(answer, [law.as_source() for law in laws])

    always = get_laws([title for words, titles in ALWAYS_READ if re.search(words, question) for title in titles])
    laws, must_tell, others, warning = _collect_laws(question, company_size, always)
    answer, used, quotes, picked = _write_answer(question, posting, contract, laws, must_tell + others, bool(must_tell))
    related = [law for law in laws if law in always and not _PENALTY_LAW.search(law.heading or "")]
    if related and not used:
        # 문서에 적힌 내용만 답했거나 쓸 문장이 없으면 볼 조항을 알린다.
        used = related
        answer.append(SEE_MORE if answer else SEE_SOURCES)
    # 적용되는 법령으로 답했으면 모델이 고른 다른 조항은 덧붙이지 않는다. 관련 없는 조항이 섞인다.
    not_applied = must_tell or ([] if used else picked)
    if not_applied:
        told = _tell_not_applied(not_applied, company_size)
        answer = answer + told if company_size == "모름" else told + answer
        reasons = [SCOPE_LAWS[name] for name in SCOPE_LAWS if any(law.title.startswith(f"{name} 제") for law in not_applied)]
        used += [law for law in get_laws(reasons) if law not in used]
    if _ASKS_PENALTY.search(question):
        penalties = [law for law in laws if law in always and _PENALTY_LAW.search(law.heading or "")]
        used += [law for law in penalties if law not in used]
        if answer or penalties:
            answer.append(SEE_PENALTY if penalties else NO_PENALTY)
    elif answer and _ASKS_VERDICT.search(question):
        answer.append(NO_VERDICT)
    if company_size == "모름" and used:
        warning = " ".join(filter(None, [UNKNOWN_SIZE_WARNING, warning]))
    return _result("\n".join(answer), [law.as_source() for law in used] + quotes, warning)
