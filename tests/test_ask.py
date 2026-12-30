"""질문에 답하기를 가짜 모델과 가짜 벡터 DB로 확인한다. 공고와 계약서는 직접 지은 글이다."""

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app.schemas import Answer
from rag import ask, llm
from rag.ask import NO_PENALTY, NO_VERDICT, SEE_MORE, SEE_PENALTY, SEE_SOURCES, UNKNOWN_SIZE_WARNING, answer_question
from rag.index import save_chunks
from rag.llm import ModelConnectionError
from rag.schema import SIZE_TO_EMPLOYEES
from rag.scope import EQUALITY
from tests.conftest import make_chunk

POSTING = """달빛 빵집 채용
임금: 월 230만 원
휴일: 일요일"""
CONTRACT = """달빛 빵집 계약서
임금: 월급 2,200,000원
연락처: 010-1234-5678"""

# (이름, 조문 제목, 원문, 최소 인원). 원문은 시험을 위해 짧게 지었다.
LAWS = [
    ("근로기준법 제11조제1항", "적용 범위", "상시 5명 이상인 곳에 적용한다", 1),
    ("근로기준법 제11조제2항", "적용 범위", "상시 4명 이하인 곳에는 일부를 적용한다", 1),
    ("근로기준법 제19조제1항", "근로조건의 위반", "명시된 근로조건이 사실과 다르면 계약을 해제할 수 있다", 1),
    ("근로기준법 제23조제1항", "해고 등의 제한", "정당한 이유 없이 해고하지 못한다", 5),
    ("근로기준법 제26조", "해고의 예고", "해고는 30일 전에 예고한다", 1),
    ("근로기준법 제43조제1항", "임금 지급", "임금은 전액을 지급한다", 1),
    ("근로기준법 제56조제1항", "연장 근로", "연장근로에는 100분의 50 이상을 더한다", 5),
    ("근로기준법 제60조제1항", "연차 유급휴가", "80퍼센트 이상 출근하면 15일의 휴가를 준다", 5),
    ("근로기준법 제107조제1항", "벌칙", "제43조를 지키지 않으면 벌칙이 있다", 5),
    ("근로자퇴직급여 보장법 제8조제1항", "퇴직금", "1년에 30일분의 평균임금을 준다", 1),
    ("최저임금법 제6조제1항", "최저임금의 효력", "최저임금액 이상을 지급한다", 1),
    ("최저임금법 시행령 제3조", "수습", "최저임금액에서 100분의 10을 뺀 금액으로 한다", 1),
    ("채용절차법 제3조", "적용범위", "상시 30명 이상인 곳에 적용한다", 30),
    ("채용절차법 제4조제3항", "거짓 광고 금지", "광고한 조건을 불리하게 바꾸지 않는다", 30),
]


class FakeModel:
    """정해 둔 문장을 답하는 가짜 모델. refs에 적은 법령 이름은 받은 번호로 바꾼다."""

    def __init__(self):
        self.sentences = []
        self.not_applied = []
        self.users = []

    def number(self, name):
        for line in self.users[-1].split("\n"):
            if name in line and line.startswith("["):
                return line[1 : line.index("]")]
        return name

    def __call__(self, task, system, user, schema, think=False):
        self.users.append(user)
        sentences = [{"text": text, "refs": [self.number(ref) for ref in refs]} for text, refs in self.sentences]
        not_applied = [int(self.number(name)) for name in self.not_applied]
        return schema(sentences=sentences, not_applied=not_applied)


@pytest.fixture(autouse=True)
def store(fake_embeddings, tmp_path, monkeypatch):
    chunks = [
        {
            "id": title.replace(" ", "-"),
            "kind": "law",
            "title": title,
            "heading": heading,
            "text": text,
            "url": "https://law.test/",
            "effective_date": "2026-01-01",
            "min_employees": employees,
            "page": None,
        }
        for title, heading, text, employees in LAWS
    ]
    save_chunks(chunks, tmp_path / "db")
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "db"))
    monkeypatch.setenv("RERANK_BASE_URL", "https://rerank.test/v1")
    monkeypatch.setattr(llm, "rerank", lambda query, documents: [(i, 0.9) for i in range(len(documents))])


@pytest.fixture(autouse=True)
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(llm, "ask_json", fake)
    return fake


def titles(result):
    return [source["title"] for source in result["sources"]]


def test_근거가_있는_답과_저장된_원문을_서버의_형식으로_돌려준다(model):
    model.sentences = [
        ("1년 동안 80% 이상 출근하면 15일의 휴가를 받아요.", ["근로기준법 제60조제1항"]),
        ("계약서에는 월급이 220만원으로 적혀 있어요.", ["계b"]),
    ]
    # 질문이나 근거에 없는 숫자(1년)가 있으면 버리므로 질문에 적는다
    result = answer_question("1년 일하면 연차는 며칠인가요?", POSTING, CONTRACT, "5~29명")
    Answer.model_validate(result)
    assert result["answer"].count("\n") == 1 and result["warning"] is None
    law, quote = result["sources"]
    assert (law["title"], law["text"], law["scope"]) == ("근로기준법 제60조제1항", LAWS[7][2], "상시 5명 이상")
    assert quote == {"kind": "contract", "title": "근로계약서", "text": "임금: 월급 2,200,000원"}


@pytest.mark.parametrize("text, refs", [
    ("연차는 20일이에요.", ["근로기준법 제60조제1항"]),  # 근거에 없는 숫자
    ("연차는 근로기준법 제61조에 있어요.", ["근로기준법 제60조제1항"]),  # 받지 않은 조문
    ("이 계약서는 위법이에요.", ["계b"]),
    ("이 계약서는 법의 기준을 충족해요.", ["계b"]),
    ("계약서에는 최소 기준을 충족하는 조건이 적혀 있어요.", ["계b"]),
    ("공고와 계약서가 다르면 계약서의 조건이 적용돼요.", ["계b"]),
    ("벌금을 내야 해요.", ["근로기준법 제60조제1항"]),
    ("따라서 연차를 받을 수 있어요.", ["근로기준법 제60조제1항"]),
    ("계약서가 우선해요.", ["계b"]),
    ("계약서에는 연차에 대한 내용이 없어요.", ["계b"]),
    ("휴가를 받을 수 있어요.", []),  # 근거 없음
    ("휴가를 받을 수 있어요.", ["99"]),  # 받지 않은 번호
    ("법으로 휴가가 정해져 있어요.", ["계a"]),  # 법령을 근거로 들지 않고 법을 말함
])
def test_확인하지_못한_문장은_보여_주지_않는다(model, text, refs):
    model.sentences = [(text, refs)]
    # 한 번 다시 묻고, 그래도 쓸 문장이 없으면 볼 조항만 알린다
    result = answer_question("연차는 며칠인가요?", POSTING, CONTRACT, "5~29명")
    assert result["answer"] == SEE_SOURCES and titles(result) == ["근로기준법 제60조제1항"]
    assert len(model.users) == 2
    # 볼 조항이 정해지지 않은 질문이면 근거가 없다고 한다
    result = answer_question("휴가는 며칠인가요?", POSTING, CONTRACT, "5~29명")
    assert result["answer"] is None and result["sources"] == []


def test_모델이_답을_찾지_못하면_근거가_없다고_한다():
    result = answer_question("내년 월급은 얼마나 오르나요?", POSTING, CONTRACT, "30명 이상")
    assert result == {"answer": None, "sources": [], "warning": None}


def test_모델이_빈_답을_내면_한_번만_더_묻는다(model, monkeypatch):
    def answer_second(*args, **kwargs):
        model.sentences = [("연차는 15일이에요.", ["근로기준법 제60조제1항"])] if model.users else []
        return model(*args, **kwargs)

    monkeypatch.setattr(llm, "ask_json", answer_second)
    result = answer_question("휴가는 며칠인가요?", POSTING, CONTRACT, "30명 이상")
    assert result["answer"] == "연차는 15일이에요." and titles(result) == ["근로기준법 제60조제1항"]
    assert [ask.RETRY_EMPTY in user for user in model.users] == [False, True]


def test_다시_물어도_비어_있으면_그만_묻는다(model):
    model.not_applied = ["99"]  # 받지 않은 번호는 답으로 보지 않는다
    assert answer_question("내년 월급은 얼마나 오르나요?", POSTING, CONTRACT, "30명 이상")["answer"] is None
    assert len(model.users) == 2


def test_적용되지_않는_조항을_고른_답은_빈_답으로_보지_않는다(model):
    model.not_applied = ["채용절차법 제4조제3항"]
    answer_question("광고한 조건을 바꿔도 되나요?", POSTING, CONTRACT, "5~29명")
    assert len(model.users) == 1


@pytest.mark.parametrize("size", SIZE_TO_EMPLOYEES)
def test_회사_규모에_적용되지_않는_법령은_출처로_쓰지_않는다(model, size):
    model.sentences = [(f"{text}.", [title]) for title, _, text, _ in LAWS]
    for question in ("해고될 수 있나요?", "연차는 며칠인가요?", "공고와 계약서가 다르면요?", "월급을 안 주면 처벌받나요?"):
        limits = {title: employees for title, heading, _, employees in LAWS if "적용" not in heading}
        for title in titles(answer_question(question, POSTING, CONTRACT, size)):
            assert limits.get(title, 1) <= SIZE_TO_EMPLOYEES[size]


def test_적용되지_않는_조항은_이름과_근거를_알린다(model):
    model.sentences = [("해고는 30일 전에 예고해야 해요.", ["근로기준법 제26조"])]
    result = answer_question("해고될 수 있나요?", POSTING, CONTRACT, "4명 이하")
    first, second = result["answer"].split("\n")
    assert "5명 이상" in first and "제23조제1항" in first and "적용되지 않아요" in first
    assert second == "해고는 30일 전에 예고해야 해요."
    assert titles(result) == ["근로기준법 제26조", "근로기준법 제11조제2항"]
    # 법 전체가 적용되지 않는다고 말하지 않게 적용 범위 조항은 모델에 주지 않는다
    assert "제11조" not in model.users[0]


def test_적용되지_않는_주제에서는_문서에_적힌_것임을_밝힌다(model):
    model.sentences = [("야근수당을 받을 수 있어요.", ["계b"]), ("계약서에는 월급이 적혀 있어요.", ["계b"])]
    result = answer_question("야근수당을 받을 수 있나요?", POSTING, CONTRACT, "4명 이하")
    assert result["answer"].split("\n")[1:] == ["계약서에는 월급이 적혀 있어요."]


def test_규모를_모르면_조건을_붙여_알린다():
    result = answer_question("야근수당을 받을 수 있나요?", POSTING, CONTRACT, "모름")
    assert "상시 5명 이상인 회사라면" in result["answer"] and result["warning"] == UNKNOWN_SIZE_WARNING


@pytest.mark.parametrize("question", [
    "직원이 3명인데 야근수당을 받을 수 있나요?", "5인 미만 회사인데 야근수당을 받을 수 있나요?",
])
def test_질문에_적힌_작은_회사를_알아본다(question):
    result = answer_question(question, POSTING, CONTRACT, "모름")
    assert "이 회사에는 적용되지 않아요" in result["answer"]


def test_직원_수가_회사_크기가_아니면_작은_회사로_보지_않는다():
    result = answer_question("직원 4명이 야근하면 수당을 받을 수 있나요?", POSTING, CONTRACT, "모름")
    assert "회사라면" in result["answer"]


def test_다른_주제는_모델이_고른_조항을_알린다(model, monkeypatch):
    monkeypatch.setattr(ask, "TOP_K", len(LAWS))  # 가짜 벡터의 순서는 뜻이 없으므로 모두 찾는다
    model.not_applied = ["근로기준법 제60조제1항"]
    result = answer_question("쉬는 날은 어떻게 되나요?", POSTING, CONTRACT, "4명 이하")
    assert "제60조제1항" in result["answer"] and titles(result) == ["근로기준법 제11조제2항"]
    model.sentences = [("해고는 30일 전에 예고해야 해요.", ["근로기준법 제26조"])]
    result = answer_question("쉬는 날은 어떻게 되나요?", POSTING, CONTRACT, "4명 이하")
    assert result["answer"] == "해고는 30일 전에 예고해야 해요."


def test_문서에_적힌_내용만_답했으면_볼_조항을_덧붙인다(model):
    model.sentences = [("계약서에는 월급이 2,200,000원으로 적혀 있어요.", ["계b"])]
    result = answer_question("공고와 계약서가 다르면요?", POSTING, CONTRACT, "30명 이상")
    assert result["answer"].endswith(SEE_MORE) and titles(result) == ["채용절차법 제4조제3항", "근로계약서"]


def test_금액은_모델을_부르지_않고_코드로_계산한다(model):
    result = answer_question("시급 12,000원인데 연장근로를 2시간 하면 얼마를 받나요?", "", "", "5~29명")
    assert "36,000원 이상" in result["answer"] and "근로기준법 제56조제1항" in titles(result)
    # 회사 규모를 몰라도 답이 가산을 말하므로 그 근거를 보여 준다
    unknown = answer_question("시급 12,000원인데 연장근로를 2시간 하면 얼마를 받나요?", "", "", "모름")
    assert "상시 5명 이상" in unknown["answer"] and "근로기준법 제56조제1항" in titles(unknown)
    small = answer_question("직원 3명인데 시급 12,000원으로 연장근로를 2시간 하면 얼마를 받나요?", "", "", "모름")
    assert "24,000원을" in small["answer"] and "근로기준법 제56조제1항" not in titles(small)
    assert model.users == []


def test_벌칙은_풀어_쓰지_않고_원문을_보게_한다(model):
    model.sentences = [("3년 이하의 징역이에요.", ["근로기준법 제107조제1항"])]
    result = answer_question("월급을 안 주면 처벌받나요?", POSTING, CONTRACT, "5~29명")
    assert result["answer"] == f"{SEE_SOURCES}\n{SEE_PENALTY}"
    assert titles(result) == ["근로기준법 제43조제1항", "근로기준법 제107조제1항"]
    model.sentences = [("계약서에는 월급이 2,200,000원으로 적혀 있어요.", ["계b"])]
    assert answer_question("월급이 틀리면 처벌받나요?", POSTING, CONTRACT, "5~29명")["answer"].endswith(NO_PENALTY)


def test_법에_맞는지는_판단하지_않는다고_알린다(model):
    model.sentences = [("계약서에는 월급이 2,200,000원으로 적혀 있어요.", ["계b"])]
    result = answer_question("월급이 이래도 괜찮은가요?", POSTING, CONTRACT, "5~29명")
    assert result["answer"].endswith(NO_VERDICT)


def test_개인정보는_가려서_보내고_문서는_로그에_남기지_않는다(model, caplog):
    caplog.set_level(logging.DEBUG)
    answer_question("제 번호 010-9876-5432로 연락 오나요? a.b@c.test", POSTING, CONTRACT + "\n901010-1234567", "모름")
    sent = model.users[0]
    assert not any(secret in sent for secret in ("010-1234-5678", "010-9876-5432", "a.b@c.test", "901010-1234567"))
    assert "달빛 빵집" in sent and "달빛 빵집" not in caplog.text


def test_동시에_물어도_벡터_DB를_열_수_있다():
    with ThreadPoolExecutor(8) as pool:
        results = pool.map(lambda _: answer_question("퇴직금은 어떻게 계산하나요?", "", "", "모름"), range(8))
    assert all("근로자퇴직급여 보장법 제8조제1항" in titles(result) for result in results)


def test_월급의_비율과_최저임금의_비율을_섞지_않는다():
    law = ask.Law("가상법 제2조", None, "최저임금액에서 100분의 10을 뺀 금액으로 한다", 1, "law", None, None)
    lines = {"계a": "수습기간의 임금: 월급의 90%"}
    for text, refs, expected in (
        ("수습기간에는 월급의 90%를 줘도 돼요.", ["1"], False),
        ("계약서의 임금 90%는 최저임금보다 적어도 돼요.", ["계a"], False),
        ("수습기간에는 최저임금의 90%를 적용할 수 있어요.", ["1"], True),
        ("계약서에는 수습기간에 월급의 90%를 준다고 적혀 있어요.", ["계a"], True),
    ):
        sentence = ask._Sentence(text=text, refs=refs)
        assert ask._is_supported(sentence, "", {"1": law}, lines, False) is expected


def test_평균임금의_비율은_근거에_있을_때만_말한다():
    shutdown = ask.Law("가상법 제3조", None, "휴업하면 평균임금의 100분의 70 이상을 지급한다", 1, "law", None, None)
    minimum = ask.Law("가상법 제2조", None, "최저임금액에서 100분의 10을 뺀 금액으로 한다", 1, "law", None, None)
    for text, ref, expected in (
        ("회사 사정으로 쉬면 평균임금의 70% 이상을 받아요.", "1", True),
        ("평균임금의 70%가 통상임금을 초과하면 통상임금을 줄 수 있어요.", "1", True),
        ("통상임금이 평균임금의 70%를 초과하면 통상임금을 받아요.", "1", False),
        ("회사 사정으로 쉬면 평균임금의 60%를 받아요.", "1", False),
        ("회사 사정으로 쉬면 월급의 70%를 받아요.", "1", False),
        ("평균임금은 월급의 70%예요.", "1", False),
        ("수습기간에는 평균임금의 90%를 받아요.", "2", False),
    ):
        sentence = ask._Sentence(text=text, refs=[ref])
        assert ask._is_supported(sentence, "", {"1": shutdown, "2": minimum}, {}, False) is expected, text


def test_시효_조항으로_청구할_수_있는_기간을_말할_수_있다():
    period = ask.Law("가상법 제4조", None, "임금채권은 3년간 행사하지 아니하면 시효로 소멸한다", 1, "law", None, None)
    late = ask.Law("가상법 제5조", None, "3년이 지난 서류는 버린다", 1, "law", None, None)
    for text, ref, expected in (
        ("밀린 임금은 3년 이내에 청구할 수 있어요.", "1", True),
        ("밀린 임금은 3년 동안 청구할 수 있어요.", "1", True),
        ("밀린 임금은 5년 이내에 청구할 수 있어요.", "1", False),
        ("3년이 지나도 청구할 수 있어요.", "1", False),
        ("회사에 이자를 청구할 수 있어요.", "1", False),
        ("3년 이내에 사과를 요구할 수 있어요.", "1", False),
        ("밀린 임금은 3년 이내에 청구할 수 있어요.", "2", False),
    ):
        sentence = ask._Sentence(text=text, refs=[ref])
        assert ask._is_supported(sentence, "", {"1": period, "2": late}, {}, False) is expected, text


def test_의무나_권리를_정한_조문이_있어야_권리가_있다고_말한다():
    texts = {
        "1": "채용광고에서 제시한 근로조건을 불리하게 변경하여서는 아니 된다",
        "2": "1주에 평균 1회 이상의 유급휴일을 보장하여야 한다",
        "3": "5월 1일을 유급휴일로 한다",
        "4": "근로자의 요구가 있으면 서면을 교부하여야 한다",
    }
    laws = {ref: ask.Law(f"가상법 제{ref}조", None, text, 1, "law", None, None) for ref, text in texts.items()}
    lines = {"공a": "임금: 월 230만 원"}
    for text, refs, expected in (
        ("월급을 그대로 지급받을 권리가 있어요.", ["1"], False),
        ("월급을 그대로 받을 권리를 가져요.", ["1"], False),
        ("월급을 받을 권리가 있어요.", ["공a"], False),
        ("주휴수당을 받을 권리가 있어요.", ["2"], True),
        ("노동절에는 유급으로 쉴 권리가 있어요.", ["3"], True),
        ("서면을 받을 권리가 있어요.", ["4"], True),
        ("서면을 요구할 수 있어요.", ["4"], True),
        ("채용공고와의 차이를 근거로 월급을 요구할 수 있어요.", ["4"], False),
        ("공고에 적힌 월급을 받을 권리가 있어요.", ["1", "4"], False),
    ):
        sentence = ask._Sentence(text=text, refs=refs)
        assert ask._is_supported(sentence, "", laws, lines, False) is expected, text


def test_다친_이야기가_없으면_산재_보상_조항을_주지_않는다(monkeypatch):
    names = ("근로기준법 제46조제1항", "근로기준법 제79조제2항", "근로기준법 제92조", "근로기준법 제93조")
    laws = [ask.Law(name, None, "원문", 1, "law", None, None) for name in names]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law for law in laws if law.title in titles])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=laws, warning=None))
    for question, expected in (
        ("회사 사정으로 쉬는데 돈을 받나요?", [names[0], names[3]]),
        ("일감이 없다고 며칠 쉬래요", [names[0], names[3]]),
        ("일하다 다쳐서 쉬는데 돈을 받나요?", list(names)),
        ("산재로 쉬면 월급은요?", list(names)),
        ("허리가 아파서 못 나가요", list(names)),
    ):
        found, *_ = ask._collect_laws(question, "30명 이상", [])
        assert [law.title for law in found] == expected, question


@pytest.mark.parametrize(
    ("question", "title", "text", "expected"),
    [
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "소멸된 연차는 보상할 의무가 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제60조제7항", "안 쓴 연차는 수당으로 지급되지 않아요.", False),
        ("안 쓴 연차는요?", "근로기준법 제60조제7항", "소멸된 연차의 보상은 원칙적으로 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "안 쓴 연차는 사용자의 귀책사유가 없으면 돈으로 받을 수 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제60조제7항", "안 쓴 연차는 수당으로 받을 수 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제60조제5항", "연차가 소멸되면 급여를 지급할 의무가 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제60조제5항", "연차를 쓴 날에도 통상임금이나 평균임금을 지급해야 해요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "사용 촉진 조치를 모두 했을 때만 돈으로 받을 수 없어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "안 쓴 연차는 현금으로 받을 수 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "사용하지 않은 연차는 받을 권리는 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "사용자가 촉구를 모두 이행하지 않았다면 보상 의무가 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "회사가 서면으로 알리지 않으면 사용하지 않은 연차에 대해 보상할 의무가 없어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "조치를 하지 않으면 보상 의무가 없어지지 않아요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "조치를 이행하지 않았다면 보상 의무가 없다고 보기 어려워요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "조치를 이행하지 않은 경우에는 보상 의무가 없다는 규정이 적용되지 않을 수 있어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "조치를 이행하지 않으면 보상해야 하고, 모두 이행했으면 보상할 의무가 없어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "회사가 서면으로 촉구했는데도 근로자가 쓸 날을 정하지 않아 회사가 알리는 조치까지 하면 보상할 의무가 없어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "회사가 서면으로 촉구했으면 보상할 의무가 없어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "회사가 정해진 절차를 모두 밟았으면 보상할 의무가 없어요.", True),
        ("안 쓴 연차는요?", "근로기준법 제60조제7항", "회사의 귀책사유로 못 쓴 연차는 소멸되지 않아요.", True),
        ("규칙이 불리하게 바뀌었어요", "근로기준법 제94조제1항", "노동조합이 있으면 동의를, 없으면 의견을 들어야 해요.", False),
        ("규칙이 불리하게 바뀌었어요", "근로기준법 제94조제1항", "근로자 과반수의 의견을 들어야 해요.", False),
        ("규칙이 불리하게 바뀌었어요", "근로기준법 제94조제1항", "불리하게 바꾸려면 근로자 전체의 동의를 받아야 해요.", False),
        ("규칙이 불리하게 바뀌었어요", "근로기준법 제94조제1항", "불리하게 바꾸려면 근로자 과반수의 동의를 받아야 해요.", True),
        ("규칙을 바꿀 때는요?", "근로기준법 제94조제1항", "근로자 과반수의 의견을 들어야 해요.", True),
        ("경비원도 적용되나요?", "근로기준법 제63조", "경비원은 근로시간 규정이 적용돼요.", False),
        ("경비원도 적용되나요?", "근로기준법 제63조", "경비원은 승인을 받은 경우에만 적용되지 않아요.", True),
        ("관리자도 적용되나요?", "근로기준법 시행령 제34조", "관리자는 근로시간 규정이 적용되지 않아요.", False),
        ("관리자도 적용되나요?", "근로기준법 시행령 제34조", "관리ㆍ감독 업무를 하면 적용되지 않아요.", True),
        ("관리자도 적용되나요?", "근로기준법 제50조제3항", "관리자는 근로시간 규정이 적용돼요.", False),
        ("관리자도 적용되나요?", "최저임금법 제3조제1항", "관리자는 근로시간 규정이 적용돼요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "법은 조치를 안 한 경우를 명시하고 있지 않아요.", False),
        ("회사가 망하면요?", "근로기준법 제38조제1항", "임금은 담보채권보다 먼저 받아요.", False),
        ("회사가 망하면요?", "근로기준법 제38조제1항", "임금은 담보채권보다 먼저 받지 않아요.", True),
        ("회사가 망하면요?", "근로기준법 제38조제1항", "임금은 담보된 채권 외에는 세금보다도 먼저예요.", True),
        ("회사가 망하면요?", "근로기준법 제38조제2항", "최종 3개월분 임금은 담보채권보다 먼저 받아요.", True),
        ("더 일하면 수당이 있나요?", "기간제법 제6조제1항", "초과근로를 하려면 사용자의 동의를 받아야 해요.", False),
        ("더 일하면 수당이 있나요?", "기간제법 제6조제1항", "1주에 12시간을 넘겨 일할 수 없어요.", False),
        ("더 일하면 수당이 있나요?", "기간제법 제6조제1항", "초과근로가 12시간을 넘으려면 동의를 받아야 해요.", False),
        ("더 일하면 수당이 있나요?", "기간제법 제6조제1항", "초과근로는 동의를 받아야 하고 1주 12시간까지예요.", True),
        ("임신 중인데 밤에 일하래요", "근로기준법 제70조제2항", "본인이 청구하면 밤에 일할 수 있어요.", False),
        ("임신 중인데 밤에 일하래요", "근로기준법 제70조제2항", "본인이 청구하고 장관의 인가를 받아야 밤에 일할 수 있어요.", True),
        ("임산부 야근은요?", "근로기준법 제74조제5항", "임산부에게 시간외근로를 시키면 안 돼요.", False),
        ("임신 중 야근은요?", "근로기준법 제74조제5항", "시간외근로를 시키면 안 돼요.", True),
        ("임산부 야근은요?", "근로기준법 제74조제5항", "임신 중인 근로자에게 시간외근로를 시키면 안 돼요.", True),
        ("월급이 밀렸어요", "근로기준법 제37조제1항", "지연이자는 14일이 지난 뒤부터 붙어요.", False),
        ("월급이 밀렸어요", "근로기준법 제37조제1항", "퇴직했으면 지연이자는 14일이 지난 뒤부터 붙어요.", True),
        ("월급이 밀렸어요", "근로기준법 제43조의8제1항", "월급이 밀리면 법원에 손해배상을 청구할 수 있어요.", False),
        ("월급이 밀렸어요", "근로기준법 제43조의8제1항", "회사가 고의로 안 줬으면 법원에 손해배상을 청구할 수 있어요.", True),
        ("육아휴직은요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조의4제1항", "3회로 나누어 쓰고 각각은 1주 또는 2주 단위로 써요.", False),
        ("육아휴직은요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조의4제1항", "3회로 나누어 쓰고, 1주나 2주만 쓰는 짧은 육아휴직은 따로 있어요.", True),
        ("육아휴직은요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조의4제1항", "1년에 최대 3회까지 나누어 쓸 수 있어요.", False),
        ("육아휴직은요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조의4제1항", "각 회차의 기간은 자유롭게 정할 수 있어요.", False),
        ("육아휴직은요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조제6항", "방학 같은 사유가 있으면 육아휴직을 쓸 수 있어요.", False),
        ("임산부에게 밤에 일을 시켜요", "근로기준법 제70조제2항", "임산부의 청구와 장관의 인가가 있어야 해요.", False),
        ("임산부에게 밤에 일을 시켜요", "근로기준법 제70조제2항", "임신 중이면 본인의 청구와 장관의 인가가 있어야 해요.", True),
        ("출산한 지 6개월이에요", "근로기준법 제70조제2항", "사용자의 동의와 장관의 인가가 있어야 해요.", False),
        ("출산한 지 6개월이에요", "근로기준법 제70조제2항", "本人의 동의와 장관의 인가가 있어야 해요.", False),
        ("임신했어요", "근로기준법 제74조제5항", "시간외근로를 시키려면 쉬운 근로로 전환해야 해요.", False),
        ("노동절에 쉬나요?", "관공서의 공휴일에 관한 규정 제2조", "노동절은 공휴일에 해당해요.", True),
        ("노동절에 쉬나요?", "근로기준법 제55조제2항", "출근은 법 위반에 해당해요.", False),
        ("계약이 끝났어요", "기간제법 제4조제1항", "2년을 초과하지 않았으면 재계약을 할 의무는 없어요.", False),
        ("계약이 끝났어요", "기간제법 제4조제1항", "재계약 여부는 사업주의 재량이에요.", False),
        ("계약이 끝났어요", "기간제법 제4조제1항", "갱신을 반복했으면 총 기간이 2년을 초과할 수 없어요.", True),
        ("연차를 못 쓰게 해요", "근로기준법 제60조제5항", "막대한 지장이 없는 경우에만 시기를 변경할 수 있어요.", False),
        ("연차를 못 쓰게 해요", "근로기준법 제60조제5항", "막대한 지장이 있으면 시기를 변경할 수 있어요.", True),
        ("몇 시간 일하나요?", "근로기준법 제53조제1항", "사용자의 동의가 있으면 1주 12시간까지 연장할 수 있어요.", False),
        ("지각했다고 깎아요", "최저임금법 제6조제2항", "지각을 이유로 월급을 깎을 수 없어요.", False),
        ("몇 살부터 일하나요?", "근로기준법 시행령 제35조제1항", "13세부터 일할 수 있어요.", False),
        ("연차를 못 쓰게 해요", "근로기준법 제60조제5항", "막대한 지장이 없으면 시기를 변경할 수 없어요.", True),
        ("몇 시간 일하나요?", "근로기준법 제51조제1항", "일주일에 최대 48시간까지 일할 수 있어요.", False),
        ("안 쓴 연차는요?", "근로기준법 제61조제1항", "귀책사유가 없을 경우 보상 의무가 없고, 조치를 하면 보상하지 않아요.", False),
        ("회사가 망하면요?", "근로기준법 제38조제1항", "회사が 파산하면 임금을 먼저 받아요.", False),
        ("회사가 망하면요?", "근로기준법 제38조제1항", "회사가 파산하면 임금을 먼저 받아요.", True),
        ("월급을 미리 받나요?", "근로기준법 제45조", "비상(非常)한 경우에는 청구하면 미리 받아요.", True),
        ("고등학생도 밤에 일하나요?", "근로기준법 제70조제2항", "본인의 동의와 장관의 인가가 있어야 해요.", True),
        ("계약이 끝났어요", "기간제법 제4조제2항", "2년 이상 일하면 기간의 정함이 없는 계약으로 봐요.", False),
        ("계약이 끝났어요", "기간제법 제4조제2항", "2년을 초과해 일하면 기간의 정함이 없는 계약으로 봐요.", True),
        ("계약이 끝났어요", "기간제법 제4조제2항", "예외 사유가 없으면 2년을 초과했을 때 기간의 정함이 없는 계약으로 봐요.", True),
        ("계약이 끝났어요", "기간제법 제4조제2항", "이 조문에는 갱신에 관한 내용이 없어요.", False),
        ("계약이 끝났어요", "기간제법 제4조제1항", "2년을 초과하지 않았으면 갱신하지 않을 수 있어요.", False),
        ("노동절에 쉬나요?", "근로기준법 제55조제2항", "합의하면 다른 근로일로 대체할 수 있어요.", False),
        ("추석에 쉬나요?", "근로기준법 제55조제2항", "합의하면 다른 근로일로 대체할 수 있어요.", True),
        ("월급을 부모님께 드린대요", "근로기준법 제43조제1항", "월급을 직접 받으신 뒤에 부모님께 드릴 수 있어요.", False),
        ("월급을 부모님께 드린대요", "근로기준법 제43조제1항", "월급은 근로자에게 직접 지급해야 해요.", True),
        ("명절 상여금은요?", "기간제법 제8조제1항", "계약직도 정규직과 동일하게 받아야 해요.", False),
        ("명절 상여금은요?", "기간제법 제8조제1항", "계약직이라는 이유로 차별하면 안 돼요.", True),
        ("시급이 낮아요", "최저임금법 제6조제3항", "최저임금액을 지급한 것으로 봐요.", False),
        ("시급이 낮아요", "최저임금법 제6조제3항", "최저임금액을 지급하기로 한 것으로 봐요.", True),
        ("회사가 처벌받나요?", "근로기준법 제115조", "회사에도 양벌규정이 있어요.", False),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제1항", "출산전후휴가는 90일이고 유급이에요.", False),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제1항", "출산전후휴가는 90일이에요.", True),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제4항", "이 중 최초 60일은 유급이에요.", True),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제4항", "나머지 기간은 유급이 아니에요.", False),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제4항", "최초 60일은 유급이고 나머지는 무급이에요.", False),
        ("출산휴가는 유급인가요?", "근로기준법 제74조제4항", "최초 60일은 유급이고 나머지는 유급이 아니에요.", False),
        ("아내가 출산해요", f"{EQUALITY} 제18조의4제3항", "배우자 출산전후휴가는 출산일부터 20일 이내에 청구해야 해요.", False),
        ("아내가 유산했어요", f"{EQUALITY} 제18조의4제3항", "유산한 날부터 20일 이내에 청구해야 해요.", True),
        ("쉬는 시간은요?", "근로기준법 제54조제1항", "근로자가 요청하면 휴게시간을 주지 않아도 돼요.", False),
        ("쉬는 시간은요?", "근로기준법 제54조제1항", "24시간 일해도 요청하면 휴게시간을 주지 않아도 돼요.", False),
        ("쉬는 시간은요?", "근로기준법 제54조제1항", "4시간 일할 때 근로자가 요청하면 휴게시간을 주지 않아도 돼요.", True),
        ("쉬는 시간은요?", "근로기준법 제54조제1항", "4시간이면 휴게시간을 주어야 해요.", True),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "업무에 지장이 없으면 청구한 시간을 변경할 수 있어요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "업무에 지장이 없도록 시간을 조정할 수 있어요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "투표가 업무에 지장을 주지 않아야 해요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "회사가 청구한 시간을 변경할 수 있어요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "투표하는 데 지장이 있으면 시간을 변경할 수 있어요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "투표에 지장이 없으면 거부당하지 않아요.", False),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "투표하는 데 지장이 없으면 회사가 청구한 시간을 변경할 수 있어요.", True),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "회사는 투표에 지장이 없으면 시간을 바꿀 수 있지만 거부할 수는 없어요.", True),
        ("근무 중에 투표하러 가도 되나요?", "근로기준법 제10조", "투표할 시간을 청구하면 회사가 거부할 수 없어요.", True),
    ],
)
def test_조건을_빠뜨리거나_섞은_문장은_보여_주지_않는다(question, title, text, expected):
    original = "서면으로 촉구, 의견, 동의, 승인, 12시간, 최종 3개월분, 보상할 의무가 없다, 인가, 14일, 3회, 1주, 2주, 2년, 13세, 48시간, 비상(非常), 청구, 유급, 90일, 60일, 20일, 4시간, 24시간"
    if "제43조의8" in title:
        original += "법원에 청구할 수 있다"
    law = ask.Law(title, None, original, 1, "law", None, None)
    assert ask._is_supported(ask._Sentence(text=text, refs=["1"]), question, {"1": law}, {}, False) is expected


def test_읽을_때_주의할_점은_모델에만_준다(model, monkeypatch):
    title, care = "근로기준법 제60조제1항", "시험용 주의"
    monkeypatch.setitem(ask.READ_WITH_CARE, title, care)
    model.sentences = [("연차는 15일이에요.", [title])]
    result = answer_question("연차는 며칠인가요?", POSTING, CONTRACT, "30명 이상")
    assert care in model.users[0]
    assert titles(result) == [title] and care not in str(result)


def test_주의할_점을_적은_조항은_늘_함께_본다():
    always = {title for _, names in ask.ALWAYS_READ for title in names}
    assert set(ask.READ_WITH_CARE) <= always


def test_탄력근무_이야기가_없으면_그_정산_조항을_주지_않는다(monkeypatch):
    laws = [ask.Law(ask.AVERAGED_HOURS_LAW, None, "원문", 1, "law", None, None)]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law for law in laws if law.title in titles])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=laws, warning=None))
    assert ask._collect_laws("알바가 더 일하면 수당이 붙나요?", "30명 이상", [])[0] == []
    assert ask._collect_laws("탄력근무 중에 퇴사하면 수당은요?", "30명 이상", [])[0] == laws


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("안 쓴 연차는 없어지나요?", "근로기준법 제61조제1항"),
        ("못 쓴 연차는 돈으로 받나요?", "근로기준법 제61조제1항"),
        ("취업규칙이 불리하게 바뀌었어요", "근로기준법 제94조제1항"),
        ("알바인데 더 일하면 수당이 있나요?", "기간제법 제6조제3항"),
        ("경비원도 근로시간이 정해져 있나요?", "근로기준법 제63조"),
        ("회사가 파산하면 월급은요?", "근로기준법 제38조제2항"),
        ("월급이 밀렸는데 회사가 망했어요", "근로기준법 제38조제2항"),
        ("다니는 중인데 월급이 밀렸어요", "근로기준법 제43조제2항"),
        ("다니는 중인데 월급이 밀렸어요", "근로기준법 제37조제1항"),
        ("임산부에게 휴일근무를 시켜요", "근로기준법 제70조제2항"),
        ("육아휴직은 얼마나 쓰나요?", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제19조의4제1항"),
        ("계약직이라 명절 상여금을 안 줘요", "기간제법 제8조제1항"),
        ("계약서와 실제 근무 조건이 달라요", "근로기준법 제19조제1항"),
        ("법 기준보다 나쁜 조건에 서명했어요", "근로기준법 제15조제2항"),
        ("갑자기 다른 부서나 지역으로 보내요", "근로기준법 제23조제1항"),
        ("월급을 부모님께 드린대요", "근로기준법 제68조"),
        ("회사가 처벌받나요?", "근로기준법 제107조제1항"),
        ("임신하면 그만둬야 한대요", "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 제11조제2항"),
        ("일주일에 최대 몇 시간 일하나요?", "근로기준법 제53조제1항"),
        ("근로자의 날에 쉬나요?", "노동절 제정에 관한 법률"),
        ("노동절에 쉬나요?", "근로기준법 시행령 제30조제2항"),
        ("계약이 끝났는데 갱신을 안 해 줘요", "기간제법 제4조제2항"),
        ("출산휴가는 며칠이고 유급인가요?", "근로기준법 제74조제4항"),
        ("아내가 출산하면 남편도 휴가가 있나요?", f"{EQUALITY} 제18조의2제3항"),
        ("쉬는 시간은 얼마나 되나요?", "근로기준법 제54조제1항"),
        ("짧게 일하는데 고용보험에 드나요?", "고용보험법 시행령 제3조제2항"),
        ("알바도 4대보험에 드나요?", "국민연금법 시행령 제2조"),
        ("알바도 4대보험에 드나요?", "국민건강보험법 시행령 제9조"),
        ("알바도 4대보험에 드나요?", "고용보험법 시행령 제3조제2항"),
        ("주말만 일하는데 국민연금을 내나요?", "국민연금법 시행령 제2조"),
        ("건강보험은 꼭 들어야 하나요?", "국민건강보험법 제6조제2항"),
        ("회사가 건강보험을 안 들어준대요", "국민건강보험법 제6조제2항"),
        ("국민연금은 꼭 내야 하나요?", "국민연금법 제8조제1항"),
        ("국민연금 안 내고 월급을 더 받을 수 있나요?", "국민연금법 제8조제1항"),
        ("고용보험에 가입해야 하나요?", "고용보험법 제8조제1항"),
        ("산재 보험은 의무인가요?", "산업재해보상보험법 제6조"),
        ("두 번 지각했는데 주휴수당이 나오나요?", ask.LATE),
        ("사장님 사정으로 하루 쉬었는데 주휴수당은요?", ask.PART_CLOSED),
        ("일주일 내내 휴업하면 주휴수당은요?", ask.WEEK_CLOSED),
        ("휴업 중인 무급 토요일도 휴업수당을 주나요?", ask.UNPAID_SATURDAY),
        ("평균임금은 어떻게 계산하나요?", "근로기준법 제2조제1항"),
        ("무단결근하고 연락도 안 되는데 퇴직 처리할 수 있나요?", "근로기준법 제23조제1항"),
        ("감봉도 구제신청이 되나요?", "근로기준법 제28조제1항"),
        ("근로계약서에 무엇을 적어야 하나요?", "기간제법 제17조"),
        ("최저임금이 오르면 계약서를 다시 받나요?", "근로기준법 시행령 제8조의2"),
        ("퇴직금 중간정산은 언제 되나요?", "근로자퇴직급여 보장법 시행령 제3조제1항"),
        ("육아휴직을 분할해서 쓸 수 있나요?", f"{EQUALITY} 제19조의4제1항"),
        ("육아휴직 중에 유산하면 휴가가 있나요?", f"{EQUALITY} 시행령 제14조제3항"),
    ],
)
def test_조건이_나뉘어_있는_조항은_늘_함께_본다(question, title):
    assert title in [name for words, names in ask.ALWAYS_READ if ask.re.search(words, question) for name in names]


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("계약직이라 명절 상여금을 안 줘요", "근로기준법 제55조제2항"),
        ("고등학생은 하루 몇 시간 일하나요?", "근로기준법 제53조제1항"),
        ("월급이 전보다 줄었어요", "근로기준법 제23조제1항"),
        ("전직장에서 경력증명서를 안 줘요", "근로기준법 제23조제1항"),
        ("출산휴가에 주말도 들어가나요?", "근로기준법 제70조제2항"),
        ("계약직인데 실제로 몇 년까지 일하나요?", "근로기준법 제19조제1항"),
        ("공고와 실제 계약이 달라요", "근로기준법 제19조제1항"),
        ("월급을 안 주면 처벌받나요?", "근로기준법 제114조"),
        ("출산휴가 중에 해고할 수 있나요?", "근로기준법 제74조제4항"),
        ("아내가 출산하면 남편도 휴가가 있나요?", "근로기준법 제74조제1항"),
        ("아내가 유산했는데 휴가가 있나요?", f"{EQUALITY} 제18조의2제1항"),
        ("고용보험에 꼭 들어야 하나요?", "고용보험법 시행령 제3조제1항"),
        ("고용보험에서 주는 실업급여는 꼭 신청해야 하나요?", "고용보험법 제8조제1항"),
        ("월급에서 건강보험료를 얼마나 내야 하나요?", "국민건강보험법 제6조제2항"),
        ("계약서에 건강보험에 가입한다고 적혀 있나요?", "국민건강보험법 제6조제2항"),
        ("4대보험은 꼭 들어야 하나요?", "국민연금법 시행령 제2조"),
        ("계약서에 근로시간과 4대보험이 적혀 있나요?", "국민연금법 시행령 제2조"),
        ("전세 계약을 갱신해 달라고 할 수 있나요?", "기간제법 제4조제1항"),
        ("무단결근하면 주휴수당을 못 받나요?", ask.LATE),
        ("지각하면 월급을 깎나요?", ask.LATE),
        ("무단결근으로 퇴직하면 임금을 줘야 하나요?", "근로기준법 제26조"),
        ("산재로 휴업급여를 받는데 주휴수당은요?", ask.PART_CLOSED),
        ("계약서에 휴일이 무엇이라고 적혀 있나요?", "기간제법 제17조"),
    ],
)
def test_다른_주제의_질문에는_조항을_붙이지_않는다(question, title):
    assert title not in [name for words, names in ask.ALWAYS_READ if ask.re.search(words, question) for name in names]


@pytest.mark.parametrize("reason", ["위반을 이유로", "위반으로"])
def test_근로조건이_다르다는_말에서_위반이라는_말만_뺀다(model, monkeypatch, reason):
    title = "근로기준법 제19조제1항"
    law = ask.Law(title, None, "근로조건 위반을 이유로 손해의 배상을 청구할 수 있다", 1, "law", None, None)
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law] if title in titles else [])
    model.sentences = [(f"조건이 다르면 근로조건 {reason} 손해배상을 청구할 수 있어요.", [title])]
    result = answer_question("계약서와 실제 근무 조건이 달라요", "", "", "5~29명")
    assert result["answer"].startswith("조건이 다르면 손해배상을 청구할 수 있어요.")


def test_차별_금지가_적용되지_않으면_차별의_뜻도_주지_않는다(monkeypatch):
    always = [
        ask.Law("기간제법 제2조", None, "명절상여금", 1, "law", None, None),
        ask.Law("기간제법 제8조제1항", None, "차별적 처우", 5, "law", None, None),
    ]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[], warning=None))
    laws, must_tell, *_ = ask._collect_laws("계약직이라 상여금을 안 줘요", "4명 이하", always)
    assert laws == [] and must_tell == always[1:]
    assert ask._collect_laws("계약직이라 상여금을 안 줘요", "30명 이상", always)[0] == always


def test_작은_회사에_노동절이_적용되지_않는다고_말하지_않는다(monkeypatch):
    names = {ask.LABOR_DAY_LAW: 1, "근로기준법 제55조제2항": 5, "근로기준법 시행령 제30조제2항": 5}
    always = [ask.Law(name, None, "유급휴일", size, "law", None, None) for name, size in names.items()]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[], warning=None))
    laws, must_tell, *_ = ask._collect_laws("노동절에 쉬나요?", "4명 이하", always)
    assert laws == always[:1] and must_tell == []
    assert ask._collect_laws("추석에 쉬나요?", "4명 이하", always)[1] == always[1:]


def test_계약_만료_질문에는_해고_구제_조항을_주지_않는다(monkeypatch):
    laws = [ask.Law(name, None, "원문", 1, "law", None, None) for name in ("근로기준법 제25조제1항", "근로기준법 제30조제4항")]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law for law in laws if law.title in titles])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=laws, warning=None))
    assert ask._collect_laws("계약이 끝났는데 갱신을 안 해 줘요", "30명 이상", [])[0] == []
    assert ask._collect_laws("계약 만료 전에 해고됐어요", "30명 이상", [])[0] == laws


@pytest.mark.parametrize("ending", ["본다어요.", "본다요", "본다해요", "본다."])
def test_원문의_말끝을_다듬는다(model, ending):
    title = "근로기준법 제60조제1항"
    model.sentences = [(f"연차는 15일로 {ending}", [title])]
    assert answer_question("연차는 며칠인가요?", "", "", "30명 이상")["answer"].startswith("연차는 15일로 봐요")


def test_고용보험에서_빠진다고만_하고_예외를_빼면_보여_주지_않는다():
    laws = {
        "1": ask.Law("고용보험법 시행령 제3조제1항", None, "1개월 60시간 미만, 1주 15시간 미만", 1, "law", None, None),
        "2": ask.Law("고용보험법 시행령 제3조제2항", None, "3개월 이상 계속하여 근로를 제공하는 근로자", 1, "law", None, None),
    }

    def keep(*sentences):
        given = [ask._Sentence(text=text, refs=[ref]) for text, ref in sentences]
        return [s.text for s in ask._keep_supported(given, "짧게 일하는데 고용보험에 드나요?", laws, {}, False)]

    left_out = ("1주 15시간 미만으로 일하면 적용 대상에서 제외돼요.", "1")
    exception = ("다만, 3개월 이상 계속 일하면 적용돼요.", "2")
    assert keep(left_out) == []
    assert keep(left_out, exception) == [left_out[0], exception[0]]
    # 예외 문장도 확인을 통과하지 못하면 없는 것과 같다.
    assert keep(left_out, (exception[0], "9")) == []
    assert keep(exception) == ["3개월 이상 계속 일하면 적용돼요."]


INSURANCE_LAWS = [
    ("국민연금법 제8조제1항", "18세 이상 60세 미만인 근로자는 당연히 사업장가입자가 된다"),
    ("국민건강보험법 제6조제2항", "모든 사업장의 근로자는 직장가입자가 된다. 고용 기간이 1개월 미만인 일용근로자는 제외한다"),
    ("고용보험법 제8조제1항", "근로자를 사용하는 모든 사업에 적용한다"),
    ("산업재해보상보험법 제6조", "근로자를 사용하는 모든 사업에 적용한다"),
    ("국민연금법 시행령 제2조", "일용근로자는 근로일수가 8일 이상. 1개월 소정근로시간이 60시간 미만인 단시간근로자. 3개월 이상 사용자의 동의를 받아 희망하는 사람"),
    ("국민건강보험법 시행령 제9조", "1개월 소정근로시간이 60시간 미만인 단시간근로자"),
    ("고용보험법 제10조제1항", "소정근로시간이 대통령령으로 정하는 시간 미만인 근로자"),
    ("근로기준법 제17조제1항", "임금, 소정근로시간, 휴일, 연차 유급휴가, 그 밖에 대통령령으로 정하는 근로조건을 명시하여야 한다"),
    ("고용보험법 시행령 제3조제2항", "3개월 이상 계속하여 근로를 제공하는 근로자"),
    ("산업재해보상보험법 시행령 제2조제1항", "농업, 임업, 어업 및 수렵업 중 법인이 아닌 자의 사업으로서 상시근로자 수가 5명 미만인 사업"),
    ("고용보험법 시행령 제3조제3항", "농업ㆍ임업 및 어업 중 법인이 아닌 자가 상시 4명 이하의 근로자를 사용하는 사업에 종사하는 근로자"),
]


@pytest.fixture
def insurance_laws(monkeypatch):
    laws = {title: ask.Law(title, None, text, 1, "law", None, None) for title, text in INSURANCE_LAWS}
    monkeypatch.setattr(ask, "get_laws", lambda titles: [laws[title] for title in titles if title in laws])
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=list(laws.values()), warning=None))
    return laws


@pytest.mark.parametrize(("question", "text", "title", "shown"), [
    # 보험법이 정한 적용 대상을 그대로 이은 말은 새 결론이 아니다.
    ("4대보험", "고용보험은 모든 사업에 적용되므로 가입해야 해요.", "고용보험법 제8조제1항", True),
    ("4대보험", "국민연금은 자동으로 가입돼요.", "국민연금법 제8조제1항", True),
    ("4대보험", "고용보험은 자동으로 가입돼요.", "고용보험법 제8조제1항", False),
    ("4대보험", "근로시간이 짧으므로 건강보험에서 제외돼요.", "국민건강보험법 제6조제2항", False),
    ("4대보험", "고용보험의 기준은 자료에 없으니 가입해야 해요.", "고용보험법 제8조제1항", False),
    # 짧게 일하는 사람에게 60시간 기준 없이 가입한다고 하면 틀린다.
    ("일주일에 10시간 일하면 4대보험", "국민연금에 가입해야 해요.", "국민연금법 제8조제1항", False),
    ("일주일에 10시간 일하면 4대보험", "건강보험에 가입해야 해요.", "국민건강보험법 제6조제2항", False),
    ("알바 4대보험", "건강보험은 1개월에 60시간 미만이면 제외돼요.", "국민건강보험법 시행령 제9조", True),
    # 3개월 이상 일하면 바로 적용되는 것은 고용보험뿐이다.
    ("알바 4대보험", "국민연금은 60시간 미만이면 제외되지만 3개월 이상 일하면 포함돼요.", "국민연금법 시행령 제2조", False),
    ("알바 4대보험", "국민연금은 60시간 미만이면 제외되지만 3개월 이상 일하고 회사의 동의를 받아 희망하면 포함돼요.", "국민연금법 시행령 제2조", True),
    ("알바 4대보험", "건강보험은 60시간 미만이면 제외돼요(예외는 동일해요).", "국민건강보험법 시행령 제9조", False),
    ("알바 4대보험", "국민연금은 60시간 미만이고 8일 미만이면 원칙적으로 제외돼요.", "국민연금법 시행령 제2조", False),
    # 4명 이하여서 빠지는 것은 법인이 아닌 농업, 임업, 어업뿐이다.
    ("고용보험", "4명 이하 사업장에서 일하는 근로자는 제외돼요.", "고용보험법 시행령 제3조제3항", False),
    ("고용보험", "제외되는 사람도 본인이 신청하면 가입할 수 있어요.", "고용보험법 시행령 제3조제3항", False),
    ("고용보험은 몇 시간부터 들어요?", "근로시간이 정한 시간 이상인 경우에만 가입해요.", "고용보험법 제10조제1항", False),
    ("계약서에 건강보험이 없어요", "계약서에 사회보험을 포함한 근로조건을 명시해야 해요.", "근로기준법 제17조제1항", False),
    ("국민연금", "18세 미만이면 국민연금 가입 대상이 아니에요.", "국민연금법 제8조제1항", False),
    ("국민연금", "18세 미만은 원하지 않으면 제외될 수 있어요.", "국민연금법 제8조제1항", True),
    ("산재보험", "5명 미만 소규모 사업은 제외돼요.", "산업재해보상보험법 시행령 제2조제1항", False),
    ("산재보험", "법인이 아닌 농업에서 5명 미만이면 제외돼요.", "산업재해보상보험법 시행령 제2조제1항", True),
    ("고용보험", "법인이 아닌 농업에서 4명 이하로 일하면 제외돼요.", "고용보험법 시행령 제3조제3항", True),
])
def test_보험마다_다른_기준과_예외를_섞지_않는다(insurance_laws, question, text, title, shown):
    given = [ask._Sentence(text=text, refs=["1"])]
    assert bool(ask._keep_supported(given, question, {"1": insurance_laws[title]}, {}, False)) is shown


def test_4대보험_답에서_빠진_보험만_한_번_더_묻는다(insurance_laws, model, monkeypatch):
    names = [("국민연금", 0), ("건강보험", 1), ("고용보험", 2), ("산재보험", 3)]
    good = [(f"{name}에 가입해요.", [INSURANCE_LAWS[n][0]]) for name, n in names]
    document = ("계약서에는 고용보험만 적혀 있어요.", ["계a"])
    first = [good[0], good[1], ("고용보험은 무조건 가입해요.", good[2][1]), good[3], document]
    replies = [first, [("국민연금은 다시 쓴 문장이에요.", good[0][1]), good[2]]]

    def answer(*args, **kwargs):
        model.sentences = replies[len(model.users)]
        return model(*args, **kwargs)

    monkeypatch.setattr(llm, "ask_json", answer)
    result = answer_question("4대보험은 꼭 들어야 하나요?", "", "보험: 고용보험", "30명 이상")
    # 문서에 적힌 말은 법으로 답한 것으로 치지 않는다. 처음에 통과한 문장은 그대로 두고 순서를 맞춘다.
    assert result["answer"].split("\n") == [text for text, _ in good] + [document[0]]
    assert "고용보험에 관한 문장" in model.users[1] and "국민연금, " not in model.users[1].split("앞의 답에서")[1]


def test_네_보험을_모두_말했거나_문서를_물었으면_다시_묻지_않는다(insurance_laws, model):
    model.sentences = [("국민연금, 건강보험, 고용보험, 산재보험에 가입해요.", ["고용보험법 제8조제1항"])]
    answer_question("4대보험은 꼭 들어야 하나요?", "", "", "30명 이상")
    assert len(model.users) == 1
    model.sentences = [("계약서에는 고용보험만 적혀 있어요.", ["계a"])]
    answer_question("계약서에 4대보험이 어떻게 적혀 있나요?", "", "보험: 고용보험", "30명 이상")
    assert len(model.users) == 2 and ask.EACH_INSURANCE not in model.users[1]


def test_일하는_시간을_묻지_않으면_고용보험의_예외_조항을_주지_않는다(insurance_laws):
    def given(question):
        return [law.title for law in ask._collect_laws(question, "30명 이상", [])[0]]

    assert "고용보험법 제10조제1항" not in given("4대보험은 꼭 들어야 하나요?")
    assert "고용보험법 제10조제1항" in given("알바도 4대보험에 드나요?")
    assert "고용보험법 제10조제1항" in given("고용보험은 꼭 들어야 하나요?")
    # 3개월 이상 일해야 한다는 말은 짧게 일할 때만 맞는다.
    assert "고용보험법 시행령 제3조제2항" not in given("고용보험은 꼭 들어야 하나요?")
    assert "고용보험법 시행령 제3조제2항" in given("주말에만 일하는데 고용보험에 드나요?")


def test_묻지_않은_드문_예외는_쓰지_않게_한다(insurance_laws, model):
    model.sentences = [("가입해요.", ["고용보험법 제8조제1항"])]
    for question, told in (("고용보험은 꼭 들어야 하나요?", True), ("농장에서 일하는데 고용보험에 드나요?", False), ("알바도 고용보험에 드나요?", False)):
        answer_question(question, "", "", "30명 이상")
        assert (ask.ONE_INSURANCE in model.users[-1]) is told, question


@pytest.mark.parametrize(("text", "only"), [
    ("고용 기간이 1개월 미만인 일용근로자는 제외돼요.", True),
    ("18세 미만이면 사업장가입자가 되지 않을 수 있어요.", True),
    ("모든 근로자가 가입하고 일용근로자는 제외돼요.", False),
    ("근로자는 직장가입자가 되고 일용근로자는 제외돼요.", False),
    ("근로자는 가입 대상이에요.", False),
])
def test_제외되는_사람만_말한_문장을_가린다(text, only):
    assert bool(ask._ONLY_LEFT_OUT.search(text)) is only


def test_제외되는_사람만_남으면_다시_묻는다(insurance_laws, model, monkeypatch):
    law = ["국민건강보험법 제6조제2항"]
    left_out = ("고용 기간이 1개월 미만인 일용근로자는 제외돼요.", law)
    replies = [[("직장인이므로 가입해야 해요.", law), left_out], [("모든 사업장의 근로자는 직장가입자가 돼요.", law), left_out]]

    def answer(*args, **kwargs):
        model.sentences = replies[len(model.users)]
        return model(*args, **kwargs)

    monkeypatch.setattr(llm, "ask_json", answer)
    result = answer_question("건강보험은 꼭 들어야 하나요?", "", "보험: 고용보험", "30명 이상")
    assert result["answer"].split("\n") == [replies[1][0][0], left_out[0]]
    assert ask.ONE_INSURANCE_IN_DOCUMENT in model.users[0]


def test_아내의_출산을_물으면_유산_휴가_조항을_주지_않는다(monkeypatch):
    first, other = (ask.Law(f"{EQUALITY} {n}", None, "원문", 1, "law", None, None) for n in ("제18조의2제1항", "제18조의4제3항"))
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[other], warning=None))
    monkeypatch.setattr(ask, "get_laws", lambda _: [other])
    question = "아내가 출산하면 남편도 휴가가 있나요?"
    assert ask._collect_laws(question, "30명 이상", [first])[0] == [first]
    assert ask._collect_laws(question, "30명 이상", [])[0] == [other]


def test_임산부를_물으면_두_경우로_나누라고_모델에_알린다(model):
    answer_question("임산부에게 밤에 일을 시켜요", "", "", "30명 이상")
    assert ask.SPLIT_EXPECTING in model.users[-1]
    answer_question("임신 중인데 밤에 일하래요", "", "", "30명 이상")
    assert ask.SPLIT_EXPECTING not in model.users[-1]


def test_연차를_못_쓰게_한다는_질문에는_소멸과_보상_조항을_붙이지_않는다():
    names = [name for words, names in ask.ALWAYS_READ if ask.re.search(words, "연차를 못 쓰게 해요") for name in names]
    assert "근로기준법 제60조제1항" in names and "근로기준법 제61조제1항" not in names


def test_앞_문장을_빼면_이음말을_다듬는다(model):
    model.sentences = [
        ("이 계약서는 위법이에요.", ["계b"]),
        ("하지만 월급은 2,200,000원이에요.", ["계b"]),
        ("또한 월급이 계약서에 적혀 있어요.", ["계b"]),
        ("벌금을 내야 해요.", ["계b"]),
        ("이는 계약서에 적힌 월급이에요.", ["계b"]),
        ("벌금을 내야 해요.", ["계b"]),
        ("계약서도 같은 내용을 적고 있어요.", ["계b"]),
    ]
    result = answer_question("제 월급은 얼마인가요?", "", CONTRACT, "5~29명")
    assert result["answer"] == "월급은 2,200,000원이에요.\n또한 월급이 계약서에 적혀 있어요."


def test_줄바꿈_없이_붙여_넣은_계약서도_줄을_나눈다():
    lines = [
        "제1조(계약기간) 2027년 1월 4일부터 2027년 12월 31일까지로 한다.",
        "제2조(근무장소) 언덕길 1호점에서 일하며, 회사와 근로자가 합의하면 바꿀 수 있다.",
        "제3조(임금) 월급은 2,200,000원으로 한다.",
        "매월 25일에 근로자의 계좌로 보낸다.",
        "제4조(복지) 빵을 20% 싸게 살 수 있고, 한 해에 한 번 건강검진을 받는다.",
    ]
    assert ask._split_lines(" ".join(lines)) == lines
    assert list(ask._name_lines("\n".join("가" * 30), "계"))[24:28] == ["계y", "계z", "계aa", "계ab"]


def test_수습의_최저임금에는_일반_기준을_함께_주지_않는다(model):
    answer_question("수습기간에 최저임금보다 적게 받아도 되나요?", POSTING, CONTRACT, "모름")
    assert "최저임금법 시행령 제3조" in model.users[0] and "최저임금법 제6조제1항" not in model.users[0]
    model.sentences = [("최저임금액의 90% 이하로는 줄 수 없어요.", ["최저임금법 시행령 제3조"])]
    result = answer_question("수습기간에 최저임금보다 적게 받아도 되나요?", POSTING, CONTRACT, "모름")
    assert result["answer"] == f"최저임금액의 90% 미만으로는 줄 수 없어요.\n{NO_VERDICT}"


def test_수습_기간_자체의_한도라고_말하지_않는다():
    law = ask.Law("가상법 제3조", None, "수습 중이고 시작한 날부터 3개월 이내이면 최저임금을 낮춘다", 1, "law", None, None)
    for text, expected in (
        ("수습 기간은 3개월 이내로 정해야 해요.", False),
        ("계약서의 수습 기간 6개월은 3개월 한도를 초과해요.", False),
        ("수습을 시작한 날부터 3개월 이내이면 최저임금을 낮출 수 있어요.", True),
    ):
        sentence = ask._Sentence(text=text, refs=["1"])
        assert ask._is_supported(sentence, "수습 6개월은 긴가요?", {"1": law}, {}, False) is expected


def test_월급의_비율을_최저임금의_비율과_견주어_판정하지_않는다():
    law = ask.Law("가상법 제3조", None, "수습 중이면 최저임금액의 90%로 하고 80%와 10%는 예로 든 숫자이다", 1, "law", None, None)
    for text, expected in (
        ("수습기간에 급여를 80%만 지급하는 것은 허용되지 않아요.", False),
        ("급여는 80%라서 줄 수 없어요.", False),
        ("계약서의 조항은 법정 최저임금 기준보다 낮아요.", False),
        ("그 조항은 적용될 수 없어요.", False),
        ("공고는 근로계약이 아니에요.", False),
        ("이 경우 제외 사유가 없어요.", False),
        ("법은 계약기간을 정하는 것을 금지하지 않아요.", False),
        ("수습기간에도 최저임금보다 낮게 지급할 수 없고, 최저임금의 90% 이상은 지급해야 해요.", False),
        ("수습기간에는 최저임금액보다 10% 낮게 지급할 수 없어요.", False),
        ("그 경우 최저임금액의 90% 이하로 정해야 한다고 규정해요.", False),
        ("법에서 정한 기준과 계약서에 적힌 내용이 일치하지 않아요.", False),
        ("수습 중이면 최저임금액의 90%로 정할 수 있어요.", True),
        ("80%는 월급이 기준이고 법의 90%는 최저임금이 기준이라 서로 달라요.", True),
    ):
        sentence = ask._Sentence(text=text, refs=["1"])
        assert ask._is_supported(sentence, "80%만 줘도 되나요?", {"1": law}, {}, False) is expected, text


@pytest.mark.parametrize("question, contract, expected", [
    ("수습기간에 급여를 80%만 줘도 되나요?", CONTRACT, True),
    ("수습 때 월급이 얼마예요?", CONTRACT + "\n수습 중 임금: 월급의 90%", True),
    ("수습 때 월급이 얼마예요?", CONTRACT, False),
])
def test_수습_급여의_비율은_기준이_다르다고_알린다(model, question, contract, expected):
    model.sentences = [("수습 중에는 최저임금액에서 뺀 금액으로 해요.", ["최저임금법 시행령 제3조"])]
    if "90%" in contract:
        model.sentences.append(("계약서에 수습 중 임금이 적혀 있어요.", ["계d"]))
    result = answer_question(question, POSTING, contract, "5~29명")
    assert (ask.RATE_BASIS in result["answer"]) is expected


def test_공고와_계약서가_다르면_어느_문서인지_밝힌다(model):
    model.sentences = [("월급은 230만원이에요.", ["공b"]), ("월급은 2,200,000원이에요.", ["계b"])]
    first, second = answer_question("월급이 얼마인가요?", POSTING, CONTRACT, "5~29명")["answer"].split("\n")
    assert first.startswith("공고를 보면") and second.startswith("계약서를 보면")


def test_공고의_조건을_그대로_지켜야_한다고_말하지_않는다(model):
    model.sentences = [
        ("공고에 적힌 월급은 그대로 적용되어야 해요.", ["채용절차법 제4조제3항", "공b"]),
        ("공고에는 월급이 230만원으로 적혀 있어요.", ["공b"]),
    ]
    answer = answer_question("공고와 계약서가 다르면요?", POSTING, CONTRACT, "30명 이상")["answer"]
    assert "적용되어야" not in answer and answer.startswith("공고에는 월급이 230만원")


def test_조문에_없는_권리를_만들지_않는다():
    ad = ask.Law("가상법 제1조", None, "광고한 조건을 불리하게 바꾸지 않는다", 1, "law", None, None)
    relief = ask.Law("가상법 제2조", None, "노동위원회에 구제를 신청할 수 있다", 1, "law", None, None)
    text = "공고를 근거로 요구할 수 있어요."
    assert not ask._is_supported(ask._Sentence(text=text, refs=["1"]), "?", {"1": ad}, {}, False)
    text = "노동위원회에 구제를 신청할 수 있어요."
    assert ask._is_supported(ask._Sentence(text=text, refs=["2"]), "?", {"2": relief}, {}, False)


def test_상황이_다른_조항은_모델에_주지_않는다(model):
    for left, right in ask.LEAVE_OUT.items():
        assert left in [title for _, titles in ask.ALWAYS_READ for title in titles]
    answer_question("공고와 계약서가 다르면요?", POSTING, CONTRACT, "30명 이상")
    assert "채용절차법 제4조제3항" in model.users[0] and "근로기준법 제19조" not in model.users[0]


def test_법원에_청구하는_일을_바로_받는_것처럼_말하지_않는다():
    law = ask.Law("가상법 제1조", None, "다음 각 호의 경우 법원에 3배 이내를 청구할 수 있다", 1, "law", None, None)
    for text, expected in (("3배 이내를 청구할 수 있어요.", False), ("법원에 3배 이내를 청구할 수 있어요.", True)):
        sentence = ask._Sentence(text=text, refs=["1"])
        assert ask._is_supported(sentence, "", {"1": law}, {}, False) is expected


def test_모델_오류는_서버가_안내하도록_그대로_낸다(monkeypatch):
    def fail(*args, **kwargs):
        raise ModelConnectionError("연결 실패")

    monkeypatch.setattr(llm, "ask_json", fail)
    with pytest.raises(ModelConnectionError):
        answer_question("해고될 수 있나요?", POSTING, CONTRACT, "30명 이상")


def test_없는_규모는_오류이고_받은_값을_보여_주지_않는다():
    with pytest.raises(ValueError) as error:
        answer_question("연차는요?", POSTING, CONTRACT, "비밀 문서")
    assert "비밀 문서" not in str(error.value)


def test_늘_함께_보는_조항은_적용_규모를_알고_있다():
    for _, names in ask.ALWAYS_READ:
        for name in names:
            if name == ask.LABOR_DAY_LAW or name in ask._INTERPRETED:  # 조 번호가 없는 한 문장의 법과 해석
                continue
            law_name, article, paragraph = ask.re.fullmatch(
                r"(.+) (제\d+조(?:의\d+)?)(?:제(\d+)항)?", name
            ).groups()
            assert ask.find_scope(law_name, article, paragraph and int(paragraph)).min_employees or "시행령" in name


@pytest.fixture
def wage_laws(store, tmp_path, monkeypatch):
    laws = [
        ("최저임금법 제6조제4항", "식비의 100분의 7은 산입하지 아니한다"),
        ("최저임금법 부칙(법률 제15666호) 제2조제2항", "2024년부터는 100분의 0"),
    ]
    save_chunks([make_chunk(title, text, 1) for title, text in laws], tmp_path / "wage")
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "wage"))


@pytest.mark.parametrize("question", ["식대는 최저임금에 들어가나요?", "최저임금 계산할 때 식대도 포함되나요?"])
def test_식대와_최저임금은_두_조항으로_정해_둔_답을_한다(wage_laws, model, question):
    result = answer_question(question, POSTING, CONTRACT, "4명 이하")
    assert result["answer"] == ask.MEAL_ANSWER and not model.users
    assert titles(result) == ["최저임금법 제6조제4항", "최저임금법 부칙(법률 제15666호) 제2조제2항"]


def test_부칙_없이_식대_비율을_말한_문장은_보여_주지_않는다(wage_laws, model):
    model.sentences = [("식비의 100분의 7은 빠져요.", ["최저임금법 제6조제4항"])]
    result = answer_question("식비와 최저임금의 관계를 알려 주세요", POSTING, CONTRACT, "5~29명")
    assert "빠져요" not in (result["answer"] or "")


@pytest.mark.parametrize("text, expected", [
    ("네, 계약서에는 퇴직금이 월급에 포함된다고 적혀 있어요.", "계약서에는"),
    ("계약서의 ([계d])에 따르면 퇴직금은 월급에 포함돼요.", "계약서에 따르면"),
])
def test_네라는_판단과_이름표의_흔적은_지운다(model, text, expected):
    model.sentences = [(text, ["퇴직금: 월급에 포함"])]
    result = answer_question("퇴직금을 월급에 포함해서 받아도 되나요?", POSTING, CONTRACT + "\n퇴직금: 월급에 포함", "5~29명")
    assert result["answer"].startswith(expected)


def test_채우지_않은_빈칸은_빈칸이라고_알려_주고_출처는_원문_그대로_둔다(model):
    line = "근무일: 매주 5일, 주휴일 매주    요일"
    model.sentences = [("계약서의 주휴일 칸은 비어 있어요.", ["근무일: 매주 5일"])]
    result = answer_question("쉬는 날이 있나요?", POSTING, f"{CONTRACT}\n{line}", "5~29명")
    assert "근무일: 매주 5일, 주휴일 [빈칸]" in model.users[0]
    assert line in [source["text"] for source in result["sources"]]


def test_퇴직금이_월급에_포함됐다는_말로_결론을_내리지_않는다(model):
    law, line = "근로자퇴직급여 보장법 제8조제1항", "퇴직금: 월급에 포함"
    model.sentences = [
        ("이미 월급에 포함돼 있으면 퇴직금은 따로 없어요.", [law]),
        ("퇴직금이 월급에 포함되어 있어 따로 받지 않아요.", [line]),
        ("계약서에 따르면 퇴직금이 월급에 포함돼 있어 따로 받지 않아도 돼요.", [line]),
        ("계약서에는 퇴직금이 월급에 포함된다고 적혀 있어요.", [line]),
    ]
    result = answer_question("퇴직금을 나중에 따로 못 받나요?", POSTING, f"{CONTRACT}\n{line}", "5~29명")
    assert result["answer"].split("\n") == ["계약서에는 퇴직금이 월급에 포함된다고 적혀 있어요.", SEE_MORE]


@pytest.fixture
def interpreted():
    """해석과 관련 조항만 받은 때. 이름 대신 이 이름표를 근거로 든다."""
    laws = [
        *ask.get_laws([ask.LATE, ask.PART_CLOSED, ask.WEEK_CLOSED, ask.UNPAID_SATURDAY]),
        ask.Law("근로기준법 시행령 제30조제1항", "휴일", "소정근로일을 개근한 자에게 주어야 한다", 1, "law", None, None),
        ask.Law("근로기준법 제23조제1항", None, "정당한 이유 없이 해고, 휴직, 정직, 전직, 감봉(이하 부당해고등)을 하지 못한다", 5, "law", None, None),
        ask.Law("근로기준법 제2조제1항", None, "평균임금이란 3개월 동안의 임금 총액을 그 기간의 총일수로 나눈 금액", 1, "law", None, None),
        ask.Law("근로기준법 제28조제1항", None, "부당해고등을 하면 노동위원회에 구제를 신청할 수 있다", 5, "law", None, None),
        ask.Law("기간제법 제17조", None, "6. 근로일 및 근로일별 근로시간", 1, "law", None, None),
    ]
    return dict(zip(("지각", "휴업", "전부 휴업", "토요일", "30", "23", "2", "28", "17"), laws, strict=True))


def test_해석은_벡터_DB가_아니라_파일에서_읽고_법이_아니라고_밝힌다():
    for law in ask.get_laws(list(ask._INTERPRETED)):
        source = law.as_source()
        Answer.model_validate({"answer": "답", "sources": [source]})
        assert source["title"].startswith("고용노동부 해석") and "법 조문이 아니" in source["text"]
        assert source["url"].startswith("https://1350.moel.go.kr/")


@pytest.mark.parametrize(
    ("text", "refs", "shown"),
    [
        # 해석에 적힌 결론은 "~므로"로 옮겨도 된다
        ("지각은 결근이 아니므로 결근한 날이 없으면 주휴수당을 받아요.", ["지각"], True),
        ("따라서 휴업한 날을 뺀 나머지 날을 모두 출근했으면 주휴일을 받아요.", ["휴업"], True),
        ("무급휴무일인 토요일은 휴업이 아니므로 휴업수당을 주지 않아도 돼요.", ["토요일"], True),
        # 법 조문만 근거로 든 결론은 그대로 막는다
        ("결근한 날이 없으므로 주휴수당을 받아요.", ["30"], False),
        # 해석과 반대인 결론
        ("지각하면 개근이 아니어서 주휴수당을 받을 수 없어요.", ["30"], False),
        ("조퇴한 주에는 주휴수당이 지급되지 않아요.", ["지각"], False),
        ("하루라도 휴업하면 주휴수당을 받을 수 없어요.", ["휴업"], False),
        ("무급휴무일도 휴업기간에 포함돼요.", ["토요일"], False),
        ("결근하면 그 주의 주휴수당을 받을 수 없어요.", ["30"], True),
        # 해석을 법에 적힌 말로 바꾸지 않는다
        ("시행령에는 지각과 조퇴가 결근이 아니라고 명시돼 있어요.", ["30", "지각"], False),
        # 부당해고의 뜻은 옮기고, 이 해고가 부당한지는 판단하지 않는다
        ("정당한 이유 없는 해고나 감봉은 부당해고에 해당해요.", ["23"], True),
        ("이 해고는 부당해고에 해당해요.", ["23"], False),
        ("감봉은 부당해고등에 포함되므로 구제를 신청할 수 있어요.", ["23", "28"], True),
        ("지각은 결근이 아니기 때문에 결근한 날이 없으면 주휴수당을 받아요.", ["지각"], True),
        ("한 주를 모두 휴업하면 주휴일은 따로 지급되지 않고 휴업수당에 포함돼요.", ["전부 휴업"], True),
        ("주휴일은 개근해야 보장되고 휴업 시에는 적용되지 않아요.", ["30"], False),
        # 조건 없이 받는다고만 하면 틀린다
        ("하루 휴업해도 주휴수당을 받을 수 있어요.", ["휴업"], False),
        ("주휴수당이 지급돼요.", ["지각"], False),
        ("계약서에는 휴게시간과 계약기간을 적어야 해요.", ["17"], False),
        ("해고를 예고하지 않은 것도 구제를 신청할 수 있어요.", ["28"], False),
        ("평균임금은 3개월 동안의 임금 총액을 총일수로 나눈 금액이에요.", ["2"], True),
        ("평균임금은 임금 총액을 총 근로시간 수로 나눈 금액이에요.", ["2"], False),
        ("기간제근로자의 계약서에는 근로일별 근로시간을 적어요.", ["17"], False),
        ("단시간근로자의 계약서에는 근로일별 근로시간도 적어요.", ["17"], True),
    ],
)
def test_해석에_적힌_결론은_보여_주고_반대인_결론은_막는다(interpreted, text, refs, shown):
    assert ask._is_supported(ask._Sentence(text=text, refs=refs), "", interpreted, {}, False) is shown


def test_작은_회사에는_휴업수당에_관한_해석을_근거로_쓰지_않는다(monkeypatch):
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[], warning=None))
    always = ask.get_laws([ask.PART_CLOSED, ask.WEEK_CLOSED])
    laws, must_tell, *_ = ask._collect_laws("일주일 휴업하면 주휴수당은요?", "4명 이하", always)
    assert [law.title for law in laws] == [ask.PART_CLOSED]
    assert [law.title for law in must_tell] == [ask.WEEK_CLOSED]


def test_구제신청을_말하면_그_조항도_근거에_넣는다(model, monkeypatch):
    laws = [
        ask.Law("근로기준법 제23조제1항", None, "정당한 이유 없이 해고하지 못한다", 5, "law", None, None),
        ask.Law("근로기준법 제28조제1항", None, "부당해고등을 하면 노동위원회에 구제를 신청할 수 있다", 5, "law", None, None),
    ]
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law for law in laws if law.title in titles])
    model.sentences = [("정당한 이유 없이 해고하면 구제를 신청할 수 있어요.", ["근로기준법 제23조제1항"])]
    result = answer_question("부당해고 구제를 받을 수 있나요?", "", "", "30명 이상")
    assert result["answer"].startswith("정당한 이유 없이 해고하면")
    assert titles(result) == [law.title for law in laws]


@pytest.mark.parametrize("text", ["지각해도 주휴수당을 받아요.", "지각하면 주휴수당을 받을 수 없어요."])
def test_해석을_옮긴_문장이_모두_빠지면_정해_둔_답을_쓴다(model, monkeypatch, text):
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[], warning=None))
    model.sentences = [(text, ["지각·조퇴와 주휴수당"])]
    result = answer_question("지각했는데 주휴수당이 나오나요?", "", "", "4명 이하")
    assert result["answer"] == ask._INTERPRETED[ask.LATE]
    assert titles(result) == [ask.LATE]


def test_질문에_없는_출근을_했다고_단정하지_않는다(model, monkeypatch):
    monkeypatch.setattr(ask, "find_laws", lambda *_: SimpleNamespace(sources=[], warning=None))
    model.sentences = [("나머지 날을 모두 개근했으므로 주휴수당을 받아요.", ["일부만 휴업한 주의 주휴수당"])]
    result = answer_question("회사 사정으로 하루 쉬면 주휴수당은요?", "", "", "30명 이상")
    assert result["answer"].startswith("나머지 날을 모두 개근했으면 주휴수당을 받아요.")


def test_1년을_12개월로_풀어_써도_된다():
    law = ask.Law("근로자퇴직급여 보장법 제4조제1항", None, "계속근로기간이 1년 미만인 근로자는 제외한다", 1, "law", None, None)
    for text, shown in (("1년(12개월) 이상 일해야 해요.", True), ("12시간 이상 일해야 해요.", False)):
        assert ask._is_supported(ask._Sentence(text=text, refs=["1"]), "", {"1": law}, {}, False) is shown


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("평균임금은 어떻게 산정하나요?", ask.AVERAGE_WAGE_ANSWER),
        ("퇴직금을 미리 받을 수 있는 경우는요?", ask.EARLY_SEVERANCE_ANSWER),
        ("퇴직금 중간정산 사유가 뭐예요?", ask.EARLY_SEVERANCE_ANSWER),
        ("최저임금이 오르면 계약서를 새로 써야 하나요?", ask.NEW_MINIMUM_ANSWER),
        ("휴업수당은 평균임금으로 어떻게 계산하나요?", None),
        ("퇴직금은 언제 받나요?", None),
        ("계약서에 평균임금이 어떻게 적혀 있나요?", None),
        ("계약서에 적힌 월급이 최저임금보다 적나요?", None),
    ],
)
def test_조건이_많은_질문은_조문과_대조한_답을_한다(model, monkeypatch, question, answer):
    assert next((a for words, _, a in ask.FIXED_ANSWERS if words.search(question)), None) == answer
    if answer:
        monkeypatch.setattr(ask, "get_laws", lambda names: [ask.Law(n, None, "원문", 1, "law", None, None) for n in names])
        result = answer_question(question, POSTING, CONTRACT, "4명 이하")
        assert result["answer"] == answer and len(titles(result)) >= 2 and not model.users


@pytest.mark.parametrize(
    ("title", "text", "shown"),
    [
        ("근로기준법 제17조제2항", "수습 급여가 바뀌면 근로자가 요구할 때 서면을 받아요.", False),
        ("근로기준법 제17조제2항", "취업규칙이 바뀌어 임금이 달라지면 근로자가 요구할 때 서면을 받아요.", True),
        (f"{EQUALITY} 시행령 제14조제3항", "육아휴직은 알린 날부터 30일이 되는 날 끝나요.", False),
        (f"{EQUALITY} 시행령 제14조제3항", "유산한 날을 기준으로 육아휴직이 끝나요.", False),
        (f"{EQUALITY} 시행령 제14조제3항", "회사가 근무개시일을 지정하지 않으면 알린 날부터 30일이 되는 날 끝나요.", True),
    ],
)
def test_일부_경우에만_맞는_말은_조건을_함께_쓴다(title, text, shown):
    law = ask.Law(title, None, "요구 서면 30일이 되는 날", 1, "law", None, None)
    assert ask._is_supported(ask._Sentence(text=text, refs=["1"]), "", {"1": law}, {}, False) is shown


# 2026-12-30 오답 점검에서 나온 다섯 원인. 여기의 질문은 점검에 쓴 것과 다르게 적었다.
@pytest.mark.parametrize("question, size", [
    ("직원이 4명인 회사면 연차는 며칠인가요?", "4명 이하"),
    ("5인 미만 사업장도 연차가 있나요?", "4명 이하"),
    ("직원이 세 명뿐인데 연차가 있나요?", "4명 이하"),
    ("직원 12명인 회사인데 연차는요?", "5~29명"),
    ("직원이 4명으로 줄면 연차는요?", "4명 이하"),
    ("직원 두 명인 빵집인데 연차가 있나요?", "4명 이하"),
    ("직원이 저까지 포함해서 4명이에요. 연차가 있나요?", "4명 이하"),
    ("알바생 3명 있는 분식집인데 연차가 있나요?", "4명 이하"),
    ("직원 중에 휴직한 사람이 2명이에요. 연차가 있나요?", None),
    ("직원이 50명인 회사로 옮기면 연차가 생기나요?", "30명 이상"),
    # 회사의 크기가 아니거나 하나로 정할 수 없는 말
    ("직원 3명이 한꺼번에 그만뒀는데 저도 해고되나요?", None),
    ("직원 4명이 야근하면 수당을 받나요?", None),
    ("우리 팀은 직원이 3명인데 연차가 있나요?", None),
    ("아이가 2명인데 육아휴직을 쓸 수 있나요?", None),
    ("주휴수당은 직원이 5명 이상인 회사만 주나요?", None),
    ("직원 10명 미만인 회사도 연차가 있나요?", None),
    ("5인 미만 회사가 아닌데 연차가 있나요?", None),
])
def test_질문에_적은_회사_규모를_읽는다(question, size):
    assert ask._read_size(question)[0] == size


def test_고른_규모와_달라도_질문에_적은_규모로_답하고_알린다():
    result = answer_question("직원이 3명인 회사도 연차가 있나요?", POSTING, CONTRACT, "30명 이상")
    assert "이 회사에는 적용되지 않아요: 근로기준법 제60조제1항" in result["answer"]
    assert "고른 규모(30명 이상)가 아니라 4명 이하" in result["warning"]
    result = answer_question("직원이 50명인 회사면 연차가 있나요?", POSTING, CONTRACT, "4명 이하")
    assert "적용되지 않아요" not in result["answer"] and titles(result) == ["근로기준법 제60조제1항"]
    result = answer_question("직원 3명인데 시급 12,000원으로 연장근로를 2시간 하면 얼마를 받나요?", "", "", "30명 이상")
    assert "24,000원을" in result["answer"]
    assert answer_question("연차가 있나요?", POSTING, CONTRACT, "30명 이상")["warning"] is None


def test_어떤_회사에_적용되는지는_저장된_값으로_알린다(model):
    # 모든 회사에 적용되는 조항을 5명 이상에만 적용된다고 말하면 뺀다
    model.sentences = [("해고예고는 5명 이상인 회사에만 적용돼요.", ["근로기준법 제26조"])]
    result = answer_question("5인 미만 회사도 해고를 예고해야 하나요?", POSTING, CONTRACT, "30명 이상")
    second, first, *rest = result["answer"].split("\n")
    assert first == "회사 규모와 관계없이 적용되는 조항이에요: 근로기준법 제26조(해고의 예고)."
    assert "제23조제1항" in second and "적용되지 않아요" in second and rest == [SEE_SOURCES]
    assert "제11조" not in model.users[0] and ask.SCOPE_BY_CODE in model.users[0]
    # 규모를 묻지 않았으면 덧붙이지 않는다
    assert "관계없이" not in answer_question("해고를 예고해야 하나요?", POSTING, CONTRACT, "30명 이상")["answer"]


def test_법_전체의_적용을_물으면_두_항을_함께_준다(model):
    model.sentences = [("4명 이하인 회사에도 일부 조항은 적용돼요.", ["근로기준법 제11조제2항"])]
    result = answer_question("5인 미만 회사도 근로기준법이 적용되나요?", POSTING, CONTRACT, "30명 이상")
    assert "제11조제1항" in model.users[0] and "제11조제2항" in model.users[0]
    assert "일부 조항은 적용돼요" in result["answer"]


def make_law(title, text, employees=1, heading=None):
    return ask.Law(title=title, heading=heading, text=text, min_employees=employees, kind="law", url=None, page=None)


NIGHT = make_law("근로기준법 제70조제2항", "임산부와 18세 미만자를 오후 10시부터 오전 6시까지 근로시키지 못한다. 고용노동부장관의 인가를 받으면 그러하지 아니하다. 18세 미만자의 동의가 있는 경우")
LEAVE = make_law(f"{EQUALITY} 시행령 제10조", "계속 근로한 기간이 6개월 미만인 근로자가 신청한 경우를 말한다")
CLOSED = make_law("근로기준법 제46조제1항", "사용자의 귀책사유로 휴업하면 평균임금의 100분의 70 이상을 지급한다", 5)
REST = make_law("근로기준법 제55조제1항", "1주에 평균 1회 이상의 유급휴일을 보장하여야 한다")
SCOPE = make_law("근로기준법 제11조제1항", "상시 5명 이상의 근로자를 사용하는 모든 사업에 적용한다", heading="적용 범위")


@pytest.mark.parametrize("text, law, kept", [
    ("18세 미만은 오후 10시부터 오전 6시까지 일을 시킬 수 없어요.", NIGHT, True),
    ("16세 미만은 오후 10시부터 오전 6시까지 일을 시킬 수 없어요.", NIGHT, False),
    ("16살 미만은 오후 10시 이후에 일을 시킬 수 없어요.", NIGHT, False),
    ("일한 기간이 6개월 미만이면 회사가 육아휴직을 허용하지 않을 수 있어요.", LEAVE, True),
    ("입사한 지 6개월 미만이면 육아휴직을 신청할 수 없어요.", LEAVE, False),
    ("육아휴직은 6개월 이상 일한 경우에만 적용돼요.", LEAVE, False),
    ("육아휴직을 쓰려면 6개월 이상 일해야 해요.", LEAVE, False),
    ("휴업수당은 5명 이상인 회사에 적용돼요.", CLOSED, True),
    ("이 규정은 사업장의 규모와 관계없이 적용돼요.", CLOSED, False),
    ("이 규정은 회사 규모와 관계없이 적용돼요.", REST, True),
    ("유급휴일은 5명 이상인 회사에만 적용돼요.", REST, False),
    ("5명 미만인 회사는 유급휴일을 주지 않아도 돼요.", REST, False),
    ("근로기준법은 5명 이상인 회사에만 적용돼요.", SCOPE, False),
    ("직원이 3명인 가게는 근로기준법 적용 대상이 아니에요.", SCOPE, False),
    ("근로기준법은 5명 이상인 사업에 적용돼요.", SCOPE, True),
])
def test_조문과_다른_기준을_말하면_뺀다(text, law, kept):
    question = "직원이 3명인 회사에서 5명 미만이면요? 16살이에요"
    sentence = ask._Sentence(text=text, refs=["1"])
    assert ask._is_supported(sentence, question, {"1": law}, {}, False) is kept


JOB = "달빛 빵집 채용\n고용형태: 정규직\n근무시간: 하루 8시간"
TERM = "계약서\n계약기간: 2027년 1월 1일부터 2027년 6월 30일까지\n근로시간: 10:00~20:00"


def test_공고의_조건만_답하면_계약서의_같은_항목을_덧붙인다(model):
    model.sentences = [("공고에는 정규직이라고 적혀 있어요.", ["공b"])]
    result = answer_question("정규직 맞나요?", JOB, TERM, "30명 이상")
    assert "계약서에는 이렇게 적혀 있어요: 계약기간: 2027년 1월 1일부터 2027년 6월 30일까지" in result["answer"]
    assert {s["kind"] for s in result["sources"]} == {"posting", "contract"}
    model.sentences = [("공고에는 하루 8시간 일한다고 적혀 있어요.", ["공c"])]
    assert "10:00~20:00" in answer_question("하루에 몇 시간 일해요?", JOB, TERM, "30명 이상")["answer"]
    # 이미 계약서도 말했거나, 공고만 물었거나, 계약서에 그 항목이 없으면 그대로 둔다
    model.sentences = [("공고에는 정규직이라고 적혀 있어요.", ["공b"]), ("계약서에는 6월 30일까지예요.", ["계b"])]
    assert "이렇게" not in answer_question("정규직 맞나요?", JOB, TERM, "30명 이상")["answer"]
    model.sentences = [("공고에는 정규직이라고 적혀 있어요.", ["공b"])]
    assert "계약서" not in answer_question("공고에는 정규직이라고 돼 있나요?", JOB, TERM, "30명 이상")["answer"]
    assert "계약서" not in answer_question("정규직 맞나요?", JOB, "계약서\n임금: 월 230만 원", "30명 이상")["answer"]


def test_18세_미만의_예외와_문서의_시간을_바르게_옮긴다(model):
    ok = ask._is_supported
    exception = ask._Sentence(text="본인이 동의하고 고용노동부장관의 인가를 받으면 일할 수 있어요.", refs=["1"])
    assert ok(exception, "고2인데 일요일에 일해도 되나요?", {"1": NIGHT}, {}, False)
    # 임신했는지, 나이가 어떤지 모르면 동의만 말하는 문장은 그대로 뺀다
    assert not ok(exception, "임산부는 밤에 일해도 되나요?", {"1": NIGHT}, {}, False)
    # 직원 수와 관계없다는 말도 저장된 값과 견준다
    text = "휴업수당은 직원 수와 관계없이 받을 수 있어요."
    assert not ok(ask._Sentence(text=text, refs=["1"]), "휴업수당은요?", {"1": CLOSED}, {}, False)
    # 10:00~20:00은 휴게시간을 빼면 10시간이 아니다. 모델의 계산 대신 계약서의 줄을 보여 준다
    rest = TERM + ", 휴게 1시간"
    model.sentences = [("계약서에는 하루 9시간 일해요.", ["계c"])]
    assert "하루 9시간" in answer_question("하루에 몇 시간 일해요?", JOB, rest, "30명 이상")["answer"]
    model.sentences = [("공고에는 하루 8시간 일해요.", ["공c"]), ("계약서에는 하루 10시간 일해요.", ["계c"])]
    answer = answer_question("하루에 몇 시간 일해요?", JOB, TERM, "30명 이상")["answer"]
    assert "10시간" not in answer and "계약서에는 이렇게 적혀 있어요: 근로시간: 10:00~20:00" in answer


@pytest.mark.parametrize("line, hours", [
    ("근무시간 09:30~18:30 (휴게 1시간)", {"8"}),
    ("09:00~18:00, 휴게 12:00~13:00", {"8"}),
    ("10:00~20:00, 휴게 1시간", {"9"}),
    ("10:00~20:00", set()),
])
def test_문서의_시각에서_휴게시간을_빼고_센다(line, hours):
    assert ask._worked_hours(line) == hours


@pytest.mark.parametrize("question, fixed", [
    ("17살인데 밤 11시까지 일해도 되나요?", True), ("고2인데 일요일에 알바해도 되나요?", True),
    ("만 18세인데 밤에 일해도 되나요?", False), ("16살인데 휴일에 일하면 수당이 얼마예요?", False),
    ("14살인데 밤에 일해도 되나요?", False), ("고등학생인데 하루에 몇 시간 일하나요?", False),
])
def test_18세_미만의_야간과_휴일근로는_정해_둔_답을_쓴다(question, fixed):
    assert bool(ask._MINOR_AT_NIGHT.search(question)) is fixed
    assert "18세 미만" in ask.MINOR_ANSWER and "인가" in ask.MINOR_ANSWER


@pytest.mark.parametrize("question, grade", [
    ("일주일 중 3일만 야간 근무를 하는데 연차가 생기나요?", False), ("야간 근무 중 1시간은 쉴 수 있나요?", False),
    ("한 달 중 3번은 주말에 일해야 하나요?", False), ("5명 중 3명이 밤에 일해도 되나요?", False),
    ("1년 중 3개월만 야간 근무해도 되나요?", False), ("일주일 중 2일은 휴일로 쉬어야 하나요?", False),
    ("중3인데 주말에 알바해도 되나요?", True), ("고 3 학생인데 주말에 근무해도 되나요?", True),
    ("고3일 때 밤에 일해도 되나요?", True), ("고3 일요일에 일해도 되나요?", True), ("고1 주말 알바 되나요?", True),
])
def test_며칠_중_며칠이라는_말을_학년으로_읽지_않는다(question, grade):
    assert bool(re.search(ask._MINOR, question)) is grade
    assert bool(ask._MINOR_AT_NIGHT.search(question)) is grade


def test_몇_명부터_적용되는지_물으면_저장된_값으로_답한다(model):
    answer = answer_question("해고예고는 직원이 몇 명 이상인 회사부터 하나요?", POSTING, CONTRACT, "30명 이상")["answer"]
    assert "회사 규모와 관계없이 적용되는 조항이에요: 근로기준법 제26조" in answer
    assert "상시 5명 이상인 회사에 적용되는 조항이에요: 근로기준법 제23조제1항" in answer


def test_직원_수를_크기로_읽지_못하면_적용_범위_조항을_남겨_둔다(model):
    # 조항을 빼 버리면 모델이 적은 직원 수를 보고도 모든 회사에 적용되는 것처럼 답한다
    question = "사장님 말로는 직원은 저까지 해서 3명 정도라는데 근로기준법 적용 대상인가요?"
    assert ask._read_size(question)[0] is None and ask._FEW_WORKERS.search(question)
    answer_question(question, POSTING, CONTRACT, "30명 이상")
    assert "제11조제1항" in model.users[0]


def test_직원_수를_읽지_못해도_작은_회사에_적용되지_않는_조항임을_알린다(model):
    model.sentences = [("정당한 이유 없이 해고할 수 없어요.", ["근로기준법 제23조제1항"])]
    question = "직원 셋 중 2명이 나가고 저만 남았는데 이유 없이 해고될 수 있나요?"
    assert ask._read_size(question)[0] is None
    answer = answer_question(question, POSTING, CONTRACT, "30명 이상")["answer"]
    assert answer.startswith("상시 5명 이상인 회사에 적용되는 조항이에요: 근로기준법 제23조제1항")


@pytest.mark.parametrize("question, asks", [
    ("일찍 퇴사하면 연수비를 토해내야 하나요?", True), ("3개월 전에 그만두면 월급에서 50만 원을 깐대요", True),
    ("1년을 못 채우면 손해배상을 하라는데요?", True),
    ("제가 실수로 기계를 망가뜨리면 회사가 손해배상을 청구할 수 있나요?", True),
    ("회사가 근로조건을 어기면 제가 손해배상을 받을 수 있나요?", False), ("계약과 다르면 손해배상을 받을 수 있나요?", False),
    ("불합격하면 이력서를 반환받을 수 있나요?", False), ("퇴사하면 마지막 월급은 언제 받나요?", False),
    ("퇴사하면 교육받은 기간도 근속에 들어가나요?", False), ("월급에서 세금을 얼마나 빼나요?", False),
])
def test_일찍_그만두면_돈을_내라는_약정을_알아본다(question, asks):
    assert bool(ask.re.search(ask._PAYS_BACK, question)) is asks


PENALTY = make_law(ask.PENALTY_CLAUSE_LAW, "사용자는 근로계약 불이행에 대한 위약금 또는 손해배상액을 예정하는 계약을 체결하지 못한다")


@pytest.mark.parametrize("text, kept", [
    ("회사는 위약금을 미리 정하는 계약을 맺을 수 없어요.", True),
    ("교육비를 반환하는 약정은 위약 예정 금지 조항의 적용 대상이 아니에요.", False),
    ("위약금을 미리 정하는 계약은 금지하지만, 교육비 반환 약정에 대해서는 규정하지 않아요.", True),
    ("그 약정은 무효예요.", False), ("교육비를 돌려주지 않아도 돼요.", False),
    ("회사는 손해배상을 청구할 수 없어요.", False), ("위약금을 낼 의무가 없어요.", False),
])
def test_위약금_조항으로_약정의_효력까지_단정하지_않는다(text, kept):
    sentence = ask._Sentence(text=text, refs=["1"])
    assert ask._is_supported(sentence, "교육비를 물어내야 하나요?", {"1": PENALTY}, {}, False) is kept


def test_위약금_약정은_문장이_빠져도_조문의_내용을_알린다(model, monkeypatch):
    real = ask.get_laws
    monkeypatch.setattr(ask, "get_laws", lambda titles: ([PENALTY] if PENALTY.title in titles else []) + real(titles))
    model.sentences = [("그 약정은 무효예요.", ["1"])]
    result = answer_question("1년 안에 그만두면 교육비를 물어내야 하나요?", POSTING, CONTRACT, "30명 이상")
    assert result["answer"].split("\n") == [ask.PENALTY_CLAUSE_ANSWER, ask.TRAINING_COST_LIMIT]
    assert titles(result) == [PENALTY.title]


def test_계약서의_조건만_답하면_공고의_같은_항목을_덧붙인다(model):
    posting, contract = "가게 채용\n- 수습 1개월, 급여 동일", "계약서\n수습: 3개월, 월급의 90%"
    model.sentences = [("수습 기간은 3개월이에요.", ["계b"])]
    answer = answer_question("수습은 몇 달이에요?", posting, contract, "30명 이상")["answer"]
    assert answer == "계약서를 보면 수습 기간은 3개월이에요.\n공고에는 이렇게 적혀 있어요: 수습 1개월, 급여 동일"
    # 계약서만 물었거나 공고에 그 항목이 없으면 그대로 둔다
    assert "공고" not in answer_question("계약서에 수습은 몇 달이에요?", posting, contract, "30명 이상")["answer"]
    assert "공고" not in answer_question("수습은 몇 달이에요?", "가게 채용", contract, "30명 이상")["answer"]


@pytest.mark.parametrize("question, fine", [
    ("지각하면 벌금 5만 원을 낸다는 규정이 있어요.", True), ("무단결근하면 패널티로 10만 원을 뗀대요", True),
    ("월급을 안 주면 사장님이 벌금을 내나요?", False), ("퇴사 후에 돈을 안 주면 회사가 벌금을 내나요?", False),
    ("규정을 어기면 처벌이나 벌금이 있나요?", False), ("벌금이 얼마예요?", False),
])
def test_회사가_걷는_벌금과_법의_벌칙을_구분한다(question, fine):
    assert bool(ask.re.search(ask._COMPANY_FINE, question)) is fine


def test_회사가_걷는_벌금에는_위약금과_감급_한도를_알린다(model, monkeypatch):
    cut = make_law(ask.PAY_CUT_LAW, "감급의 제재를 정할 경우에 그 감액은 1회의 금액이 평균임금의 1일분의 2분의 1을 초과하지 못한다", 5)
    real = ask.get_laws
    monkeypatch.setattr(ask, "get_laws", lambda titles: [law for law in (PENALTY, cut) if law.title in titles] + real(titles))
    model.sentences = [("벌금을 내야 해요.", [PENALTY.title])]
    result = answer_question("지각하면 벌금 5만 원을 낸다는 규정이 있어요.", POSTING, CONTRACT, "30명 이상")
    assert result["answer"].split("\n") == [ask.PENALTY_CLAUSE_ANSWER, ask.PAY_CUT_ANSWER]
    assert titles(result) == [PENALTY.title, cut.title]


@pytest.mark.parametrize("text, reversed_", [
    ("최저임금액의 90% 이하로 지급할 수 있어요.", True),
    ("최저임금의 90% 미만으로는 지급할 수 없어요.", False), ("최저임금의 90% 이상을 받을 수 있어요.", False),
])
def test_수습의_최저임금_기준을_거꾸로_쓴_문장을_알아본다(text, reversed_):
    assert bool(ask._REVERSED_LIMIT.search(text)) is reversed_


@pytest.mark.parametrize("question, added", [("수습 때 돈을 다 받나요?", True), ("수습 중에 해고되나요?", False)])
def test_수습_급여를_법령과_함께_답해도_공고를_빠뜨리지_않는다(question, added):
    documents = {"posting": {"공b": "- 수습 2개월, 급여 전액 지급"}, "contract": {"계b": "수습: 4개월간 월급의 85%"}}
    sentences = [ask._Sentence(text="월급의 85%를 받아요.", refs=["계b"]), ask._Sentence(text="최저임금의 90% 이상이에요.", refs=["1"])]
    ask._add_posting_line(sentences, question, documents)
    assert [s.refs for s in sentences] == ([["계b"], ["공b"], ["1"]] if added else [["계b"], ["1"]])


@pytest.mark.parametrize("title, text, kept", [
    ("제60조제2항", "매월 개근(출근일 80% 이상)해야 해요.", False),
    ("제60조제2항", "1개월 동안 출근률이 80% 이상인 경우에만 연차가 부여돼요.", False),
    ("제60조제2항", "각 월에 80% 이상 출근하고 개근해야 해당 일수를 부여받아요.", False),
    ("제60조제2항", "출근률이 80% 미만이면 연차가 부여되지 않을 수 있어요.", False),
    ("제60조제2항", "1년 미만이거나 80% 미만 출근하면 개근한 1개월마다 1일씩 연차가 주어져요.", True),
    ("제60조제2항", "1개월 개근하면 1일이고, 1년간 80% 이상 출근하면 15일이에요.", True),
    ("제60조제2항", "출근율이 80% 미만이면 15일의 연차는 받지 못해요.", True),
    ("제61조제1항", "회사가 서면으로 촉구하고, 그 후에도 사용자가 사용 시기를 정하지 않으면 보상 의무가 없어요.", False),
    ("제61조제1항", "회사가 촉구했는데도 근로자가 정하지 않아 회사가 쓸 날을 알리면 보상 의무가 없어요.", True),
    ("제26조", "근로기간이 3개월 미만이면 해고 예고 없이 30일분 통상임금만 지급하면 돼요.", False),
    ("제26조", "3개월 미만이면 해고예고수당을 받을 수 있어요.", False),
    ("제26조", "3개월 미만이면 해고예고수당을 받을 수 없어요.", True),
    ("제26조", "3개월 미만이면 예고하지 않아도 되고 30일분 통상임금을 지급할 필요도 없어요.", True),
    ("제26조", "30일 전에 예고하지 않으면 30일분 통상임금을 지급해야 하지만, 3개월 미만이면 예외예요.", True),
])
def test_연차와_해고_예고의_조건을_바꿔_쓴_문장을_뺀다(title, text, kept):
    laws = {"제60조제2항": "1년 미만인 근로자 또는 1년간 80퍼센트 미만 출근한 근로자에게 1개월 개근 시 1일의 유급휴가를 주어야 한다. 1년간 80퍼센트 이상 출근한 근로자에게 15일",
            "제61조제1항": "사용자가 서면으로 촉구하였음에도 근로자가 사용하지 아니하면 보상할 의무가 없다",
            "제26조": "30일 전에 예고하지 아니하면 30일분 이상의 통상임금을 지급하여야 한다. 3개월 미만인 경우에는 그러하지 아니하다"}
    law = make_law(f"근로기준법 {title}", laws[title])
    assert ask._is_supported(ask._Sentence(text=text, refs=["1"]), "알려 주세요", {"1": law}, {}, False) is kept


@pytest.mark.parametrize("question, fixed", [
    ("연차를 안 쓰면 회사가 무조건 돈으로 줘야 하죠?", True), ("남은 연차는 해가 바뀌면 사라지나요?", True),
    ("연차를 쓰라는 메일에 답을 안 했어요. 보상은 못 받나요?", True), ("연차를 쓰면 월급에서 돈을 빼나요?", False),
    ("퇴사할 때 남은 연차는 돈으로 받나요?", False), ("안 쓴 연차수당은 얼마인가요?", False),
    ("연차를 못 쓰게 하면 어떻게 하나요?", False), ("계약서에 안 쓴 연차 보상이 있나요?", False),
])
def test_안_쓴_연차의_보상은_정해_둔_답을_쓴다(question, fixed, model, monkeypatch):
    assert bool(ask._UNUSED_LEAVE.search(question)) is fixed
    laws = [make_law(title, "원문", 5) for title in ask.UNUSED_LEAVE_LAWS]
    real = ask.get_laws
    monkeypatch.setattr(ask, "get_laws", lambda titles: laws if list(titles) == list(ask.UNUSED_LEAVE_LAWS) else real(titles))
    if fixed:
        assert answer_question(question, "", "", "5~29명")["answer"] == ask.UNUSED_LEAVE_ANSWER
        # 4명 이하인 회사에는 적용되지 않는 조항이고, 규모를 모르면 조건을 붙여야 한다
        for size in ("4명 이하", "모름"):
            assert answer_question(question, "", "", size)["answer"] != ask.UNUSED_LEAVE_ANSWER


def test_개근을_잘못_쓴_문장이_빠져도_한_달에_하루라고_알린다(model, monkeypatch):
    law = make_law("근로기준법 제60조제2항", "1년 미만인 근로자에게 1개월 개근 시 1일의 유급휴가를 주어야 한다")
    real = ask.get_laws
    monkeypatch.setattr(ask, "get_laws", lambda titles: ([law] if law.title in titles else []) + [x for x in real(titles) if x.title != law.title])
    model.sentences = [("매월 개근(출근일 80% 이상)해야 해요.", [law.title])]
    result = answer_question("입사한 지 6개월인데 연차가 며칠 생기나요?", POSTING, CONTRACT, "30명 이상")
    assert result["answer"].startswith(ask.FIRST_YEAR_LEAVE) and "80%" not in result["answer"]
    # 맞는 말을 이미 했으면 되풀이하지 않는다
    model.sentences = [("1개월 개근할 때마다 1일이 생겨요.", [law.title])]
    assert ask.FIRST_YEAR_LEAVE not in answer_question("입사한 지 6개월인데 연차가 며칠 생기나요?", POSTING, CONTRACT, "30명 이상")["answer"]


@pytest.mark.parametrize("question, kept", [
    ("일한 지 두 달 된 수습인데 예고 없이 해고하면 30일치 월급을 받나요?", True),
    ("수습 중에는 이유 없이 해고해도 되나요?", False), ("입사한 지 12개월인데 해고예고수당을 받나요?", False),
])
def test_3개월이_안_됐다고_적은_사람에게만_그_결론을_말한다(question, kept):
    law = make_law("근로기준법 제26조", "30일 전에 예고하지 아니하면 30일분 이상의 통상임금을 지급하여야 한다. 3개월 미만인 경우에는 그러하지 아니하다")
    sentence = ask._Sentence(text="3개월 미만 근무했으므로 예고 없이 해고해도 30일분 통상임금을 지급받지 않아요.", refs=["1"])
    assert ask._is_supported(sentence, question, {"1": law}, {}, False) is kept


@pytest.mark.parametrize("question, fixed", [
    ("사직서를 냈는데 연차가 8일 남았어요. 돈으로 받을 수 있나요?", True), ("계약이 끝날 때 못 쓴 연차는 사라지나요?", True),
    ("퇴사할 때 남은 연차는 돈으로 받나요?", True), ("그만두면 안 쓴 연차는 어떻게 되나요?", True),
    ("퇴사하면 퇴직금과 남은 연차는 언제 받나요?", False), ("퇴사 전에 연차를 써도 되나요?", False),
])
def test_그만둘_때_남은_연차는_조문에_없다고_알린다(question, fixed):
    assert bool(ask._LEAVE_AT_EXIT.search(question)) is fixed and not ask._UNUSED_LEAVE.search(question)
