"""앞 대화를 이어 묻는 챗봇의 흐름 app/chat.py. 모델과 rag/ask.py는 가짜로 바꾼다."""
import time

import pytest

from langsmith.utils import get_env_var, tracing_is_enabled

from app import ai, chat, service
from rag import llm
from rag.index import IndexProblem

HISTORY = [{"question": "직원 3명인 회사도 연차가 있나요?", "answer": "5명 이상인 회사에 적용돼요."}]


@pytest.fixture
def model(monkeypatch):
    """받은 글을 users에, rag/ask.py가 받은 질문을 asked에 남긴다. 모델은 reply를 답한다."""
    class Fake:
        reply = ""

    fake = Fake()
    fake.users, fake.asked = [], []

    def ask_json(task, system, user, schema, think=False):
        fake.users.append(user)
        return schema(question=fake.reply)

    def answer_question(question, posting, contract, company_size):
        fake.asked.append((question, posting, contract, company_size))
        return {"answer": "답", "sources": [], "warning": None}

    monkeypatch.setattr(llm, "ask_json", ask_json)
    monkeypatch.setattr(chat.ask, "answer_question", answer_question)
    return fake


def ask(question, history=HISTORY):
    return chat.answer_question(question, "공고", "계약서", "모름", history)


def test_서버는_실제_답변_함수를_쓴다():
    assert ai.answer_question is chat.answer_question


def test_첫_질문은_모델로_고치지_않는다(model):
    assert ask("연차가 있나요?", [])["understood"] is None
    assert model.users == [] and model.asked == [("연차가 있나요?", "공고", "계약서", "모름")]


def test_이어지는_질문은_앞_대화를_보고_고쳐서_묻는다(model):
    model.reply = "직원 5명인 회사의\n연차는 며칠인가요?"
    result = ask("그럼 5명이면요?")
    assert result["understood"] == model.asked[0][0] == "직원 5명인 회사의 연차는 며칠인가요?"
    assert HISTORY[0]["question"] in model.users[0] and HISTORY[0]["answer"] in model.users[0]


def test_그대로인_질문은_고쳤다고_알리지_않는다(model):
    model.reply = "휴일은 언제인가요?"
    assert ask("휴일은 언제인가요?")["understood"] is None


@pytest.mark.parametrize("reply", ["", "가" * 501, "직원 30명인 회사의 연차는 며칠인가요?"])
def test_믿을_수_없게_고치면_원래_질문을_쓴다(model, reply):
    model.reply = reply
    assert ask("그럼 5명이면요?")["understood"] is None
    assert model.asked[0][0] == "그럼 5명이면요?"


def test_개인정보를_가리고_보낸다(model):
    model.reply = "연락처는 어디인가요?"
    ask("거기 010-1234-5678 맞나요?", [{"question": "메일은 a@b.com 인가요?", "answer": None}])
    assert "1234" not in model.users[0] and "a@b.com" not in model.users[0]
    assert "근거를 찾지 못했어요" in model.users[0]


@pytest.mark.parametrize("question", ["안녕하세요!", "네, 감사합니다~", "고마워요"])
def test_인사에는_모델을_부르지_않고_안내한다(model, question):
    result = ask(question)
    assert (result["notice"], result["answer"], model.users, model.asked) == (chat.GUIDE, None, [], [])


@pytest.mark.parametrize("question", ["네 시간 일하면 휴게시간이 있나요?", "감사 업무도 하나요?", "안녕하세요 연차가 있나요?"])
def test_인사말이_섞인_질문은_질문으로_본다(model, question):
    ask(question, [])
    assert model.asked[0][0] == question


def test_그래프는_대화를_저장하지_않는다():
    assert chat.GRAPH.checkpointer is False and chat.GRAPH.store is None and chat.GRAPH.cache is None


def test_환경_변수로_추적을_켜도_밖으로_보내지_않는다(model, monkeypatch):
    seen = []

    def answer_question(*args):
        seen.append(tracing_is_enabled())
        return {"answer": "답", "sources": []}

    monkeypatch.setattr(chat.ask, "answer_question", answer_question)
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    get_env_var.cache_clear()
    assert tracing_is_enabled()  # 막지 않으면 켜지는 환경이다
    ask("연차가 있나요?", [])
    assert seen == [False]
    monkeypatch.undo()
    get_env_var.cache_clear()


def test_단계에서_난_오류의_종류를_그대로_낸다(model, monkeypatch):
    def broken(*args):
        raise IndexProblem("없음")

    monkeypatch.setattr(chat.ask, "answer_question", broken)
    with pytest.raises(IndexProblem):
        ask("연차가 있나요?", [])


EMPTY = {"answer": None, "sources": [], "warning": None}
LAW_QUESTION = "근로시간 도중에 휴게시간을 주나요?"


@pytest.fixture
def retry(monkeypatch):
    """answers를 차례로 답하는 rag/ask.py와, searchable과 reply를 답하는 모델."""
    class Fake:
        searchable, reply = True, LAW_QUESTION
        answers = (EMPTY, {"answer": "4시간이면 30분이에요.", "sources": [], "warning": None})

    fake = Fake()
    fake.asked, fake.changed, fake.tracing = [], [], []

    def ask_json(task, system, user, schema, think=False):
        fake.tracing.append(tracing_is_enabled())
        if schema is chat._Question:
            return schema(question=fake.rewritten)
        fake.changed.append(user)
        return schema(searchable=fake.searchable, question=fake.reply)

    def answer_question(question, *args):
        fake.asked.append(question)
        fake.tracing.append(tracing_is_enabled())
        answer = fake.answers[len(fake.asked) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(llm, "ask_json", ask_json)
    monkeypatch.setattr(chat.ask, "answer_question", answer_question)
    return fake


def test_근거가_없으면_법률_용어로_바꿔_다시_찾는다(retry):
    result = ask("알바 중에 밥 먹을 시간 주나요?", [])
    assert retry.asked == ["알바 중에 밥 먹을 시간 주나요?", LAW_QUESTION]
    assert (result["answer"], result["understood"]) == ("4시간이면 30분이에요.", LAW_QUESTION)


def test_다시_찾기는_한_번만_한다(retry):
    retry.answers = (EMPTY, EMPTY)
    result = ask("알바 중에 밥 먹을 시간 주나요?", [])
    assert (len(retry.asked), len(retry.changed)) == (2, 1)
    assert (result["answer"], result["understood"]) == (None, None)


def test_이어지는_질문은_고친_질문을_바꿔_다시_찾는다(retry):
    retry.rewritten = "알바 중에 밥 먹을 시간을 주나요?"
    assert ask("그럼 밥은요?")["understood"] == LAW_QUESTION
    assert retry.asked == [retry.rewritten, LAW_QUESTION] and retry.rewritten in retry.changed[0]


def test_근거를_찾았으면_다시_찾지_않는다(retry):
    retry.answers = retry.answers[1:]
    assert ask("밥 먹을 시간 주나요?", [])["understood"] is None
    assert len(retry.asked) == 1 and retry.changed == []


@pytest.mark.parametrize("question", ["저 합격할까요?", "앞으로 연봉이 얼마나 될까요?", "내년에 월급이 오를까요?", "사장님이 처벌받나요?"])
def test_예측과_벌칙은_모델도_부르지_않고_다시_찾지_않는다(retry, question):
    assert ask(question, [])["answer"] is None
    assert retry.asked == [question] and retry.changed == []


@pytest.mark.parametrize("question, rewritten", [("저 합격할까요?", "연차가 있나요?"), ("그럼 저는요?", "저는 합격할까요?")])
def test_이어지는_질문은_고치기_전과_후를_모두_본다(retry, question, rewritten):
    retry.rewritten = rewritten
    assert ask(question)["answer"] is None and retry.changed == []


@pytest.mark.parametrize("question", ["나중에 그만두면 돈을 더 주나요?", "앞으로 야근하면 돈을 더 주나요?"])
def test_앞일을_말해도_법에_관한_질문은_다시_찾는다(retry, question):
    assert ask(question, [])["answer"]


@pytest.mark.parametrize("searchable, reply", [
    (False, LAW_QUESTION), (True, ""), (True, "직원 3명인데 쉬는 시간 주나요?"), (True, LAW_QUESTION),
    (True, "직원 3명과 30명인 회사의 휴게시간은요?"), (True, "3" * 501)])
def test_믿을_수_없게_바꾸면_다시_찾지_않는다(retry, searchable, reply):
    retry.searchable, retry.reply = searchable, reply
    assert ask("직원 3명인데 쉬는 시간 주나요?", [])["answer"] is None
    assert len(retry.asked) == 1


def test_다시_찾다가_오류가_나면_처음_결과를_쓴다(retry, caplog):
    retry.answers = (EMPTY, RuntimeError("비밀 문장"))
    assert ask("밥 먹을 시간 주나요?", [])["answer"] is None
    assert "RuntimeError" in caplog.text and "비밀" not in caplog.text


def test_시간이_지나면_기다리지_않고_처음_결과를_쓴다(retry, monkeypatch):
    assert chat.RETRY_DEADLINE < service.TIMEOUT_SECONDS
    slow = lambda *args: time.sleep(1.5)
    monkeypatch.setattr(llm, "ask_json", slow)
    monkeypatch.setattr(chat, "RETRY_DEADLINE", 0.2)
    started = time.monotonic()
    assert ask("밥 먹을 시간 주나요?", [])["answer"] is None
    assert time.monotonic() - started < 1


def test_처음_답이_늦으면_다시_찾지_않는다(retry, monkeypatch):
    monkeypatch.setattr(chat, "RETRY_DEADLINE", 0)
    ask("밥 먹을 시간 주나요?", [])
    assert len(retry.asked) == 1 and retry.changed == []


def test_다시_찾을_때도_개인정보를_가리고_추적을_끈다(retry, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    get_env_var.cache_clear()
    retry.answers = (EMPTY, EMPTY)
    ask("010-1234-5678로 전화하면 밥 먹을 시간 주나요?", [])
    assert "1234" not in retry.changed[0]
    assert retry.tracing == [False] * len(retry.tracing) and len(retry.tracing) >= 2
    monkeypatch.undo()
    get_env_var.cache_clear()
