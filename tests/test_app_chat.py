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
        reply, choices = "", []

    fake = Fake()
    fake.users, fake.asked = [], []

    def ask_json(task, system, user, schema, think=False):
        fake.users.append(user)
        return schema(missing="", question=fake.reply, choices=fake.choices)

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


@pytest.mark.parametrize("question, reply", [
    ("식대는 최저임금에 들어가나요?", "식사 제공은 최저임금에 포함되나요?"),
    ("휴게시간은 월급에 들어가나요?", "휴식은 월급에 들어가나요?"),
    ("그럼 상여금도 퇴직금에 들어가요?", "수습 기간의 보너스도 퇴직금에 들어가나요?"),
    # 예, 아니요를 묻는데 다른 것을 묻는 질문으로 바꾼 것. 실제 모델이 고친 그대로다
    ("위약금을 내야 하나요?", "위약금은 어떤 경우에 내야 하나요?"),
    ("위약금을 내야 하나요?", "계약을 위반하면 위약금을 내야 하나요?"),
    ("위약금을 내야 하나요?", "계약을 해지할 경우 위약금을 내야 하나요?"),
    ("거기 말고 다른 데서도 일하나요?", "다른 근무지는 어디인가요?"),
    # 실제 모델이 깨뜨린 문장
    ("위약금을 내야 하나요?", "위약금을 내야 하는지 여부와 가능"),
    ("4명이면요?", "4명인 경우 연장근근근근근근...???"),
    ("교통비도 최저시급에 포함되나요?", "교통비도 최저시급에 앞서 언급된 퇴직금과 관련된 내용에 포함되나요?")])
def test_원래_낱말을_다른_말로_바꾸면_원래_질문을_쓴다(model, question, reply):
    model.reply = reply
    assert ask(question)["understood"] is None
    assert model.asked[0][0] == question
    assert len(model.users) == 2


def test_잘못_고치면_이유를_알려_주고_한_번만_더_고친다(model, monkeypatch):
    replies = iter(["보너스는 언제 받나요?", "직원 3명인 회사의 상여금은 언제 받나요?"])
    users = []

    def ask_json(task, system, user, schema, think=False):
        users.append(user)
        return schema(missing="", question=next(replies), choices=[])

    monkeypatch.setattr(llm, "ask_json", ask_json)
    assert ask("상여금은 언제 받나요?")["understood"] == "직원 3명인 회사의 상여금은 언제 받나요?"
    assert "상여금" in users[1].split("쓸 수 없었다")[1] and "쓸 수 없었다" not in users[0]


@pytest.mark.parametrize("question, reply", [
    # 앞의 두 답은 실제 모델이 고친 그대로다. "개월이"를 낱말로 보면 버려진다
    ("몇 개월이에요?", "수습 기간은 몇 개월인가요?"),
    ("며칠이에요?", "연차 일수는 며칠인가요?"),
    ("수당은 얼마인가요?", "야근 수당은 얼마예요?"),
    ("거기 말고 다른 데서도 일하나요?", "근무지가 본점 외에 다른 장소에서도 일하나요?"),
    ("그럼 5명이면요?", "직원 5명인 회사의 연차는 어떻게 되나요?"),
    ("4명이면요?", "4명인 회사는 연차가 어떻게 되나요?"),
    ("알바도 받을 수 있어요?", "알바도 주휴수당을 받을 수 있나요?"),
    ("그 전에 나가도 되나요?", "계약 기간 중에 그만두어도 되나요?"),
    ("그럼 그때 월급은요?", "수습 기간의 월급은 얼마인가요?"),
    ("그 회사는 연차가 있나요?", "직원 3명인 곳은 연차가 있나요?"),
    ("그런 경우에는 어떻게 하나요?", "계약서를 못 받으면 어떻게 하나요?"),
    ("그거는 언제 받아요?", "퇴직금은 언제 받아요?"),
    ("수습기간에는 얼마 받아요?", "수습 기간에는 월급을 얼마 받아요?"),
    ("회사에서는 언제 줘요?", "회사는 퇴직금을 언제 줘요?")])
def test_앞_대화를_가리키는_말만_바꾸면_고친_질문을_쓴다(model, question, reply):
    model.reply = reply
    talk = [{"question": "계약서에 수습 기간이 있나요?", "answer": "네"}, *HISTORY]
    assert ask(question, talk)["understood"] == model.asked[0][0] == reply


def test_고치는_모델의_답이_형식에_맞지_않으면_원래_질문을_쓴다(model, monkeypatch):
    def broken(*args, **kwargs):
        raise llm.ModelFormatError("형식이 다름")

    monkeypatch.setattr(llm, "ask_json", broken)
    assert ask("그럼 5명이면요?")["understood"] is None
    assert model.asked[0][0] == "그럼 5명이면요?"


def test_대화에_나온_조건은_넣어도_된다(model):
    model.reply = "야근할 때 교통비는 그대로 나와요?"
    assert ask("교통비는 그대로 나와요?", [{"question": "야근하면 수당을 주나요?", "answer": "네"}])["understood"] == model.reply


def test_지시문의_예시를_베끼면_쓰지_않는다(model):
    model.reply = "기숙사 월세는 얼마인가요?"
    assert ask("그럼 월세는요?")["understood"] is None
    assert ask("그럼 월세는요?", [{"question": "기숙사가 있나요?", "answer": "네"}])["understood"] == model.reply


@pytest.mark.parametrize("question, calls", [
    ("그거 매달 나오는 월급에 포함돼요?", 2), ("그때 회사가 정한 월급도 그대로 나와요?", 2),
    # 주제가 빠졌는지는 모델에 맡긴다. 코드로 의심하면 멀쩡한 질문을 다시 고치게 된다
    ("해고할 때 미리 알려야 하나요?", 1), ("식대는 최저임금에 들어가나요?", 1), ("그럼 퇴직금은 언제 받나요?", 1)])
def test_앞_대화를_가리키는_말이_남으면_한_번_더_고친다(model, question, calls):
    model.reply = question
    assert ask(question)["understood"] is None
    assert len(model.users) == calls


CHOICES = ["휴게시간에도 돈이 나와요?", "쉬는 날에도 돈이 나와요?"]


PROBATION = [{"question": "계약서에 수습 기간이 3개월인가요?", "answer": "네, 3개월이에요."}]
WEEKLY = [{"question": "주 15시간 일하면 주휴수당이 있나요?", "answer": "네"}]


@pytest.mark.parametrize("talk, question, reply, reason", [
    (PROBATION, "그럼 3개월이면요?", "수습 기간이 3년이면 어떻게 되나요?", "단위"),
    (PROBATION, "수습 월급은 얼마인가요?", "수습 기간 3년의 수습 월급은 얼마인가요?", "단위"),  # 앞 대화의 숫자
    (HISTORY, "그럼 5명이면요?", "직원 3명인 회사의 연차는 어떻게 되나요?", "5명"),
    (HISTORY, "그럼 5명이면요?", "직원 3명인 회사가 5명이면 연차가 있나요?", "섞었다"),
    (HISTORY, "그럼 5명 미만이면요?", "직원 5명 이상인 회사도 연차가 있나요?", "5명 미만"),
    (WEEKLY, "주 15시간이면 연차도 있나요?", "월 15시간이면 연차도 있나요?", "기준 기간"),
    (WEEKLY, "그럼 휴일도 있나요?", "월 15시간 일하면 휴일도 있나요?", "기준 기간"),  # 앞 대화의 기준
    (WEEKLY, "하루 15시간이면요?", "주 15시간 일하면 주휴수당이 있나요?", "기준 기간")])
def test_숫자의_뜻이_바뀌면_이유를_알려_다시_고치고_그래도_바뀌면_원래_질문을_쓴다(model, talk, question, reply, reason):
    model.reply = reply
    assert ask(question, talk)["understood"] is None
    assert model.asked[0][0] == question and len(model.users) == 2  # 호출은 전과 같이 두 번까지다
    assert reason in model.users[1].split("쓸 수 없었다")[1]


@pytest.mark.parametrize("talk, question, reply", [
    (HISTORY, "그럼 5명이면요?", "직원 5명인 회사도 연차가 있나요?"),
    (HISTORY, "5인 미만이면요?", "직원 5명 미만인 회사도 연차가 있나요?"),
    (HISTORY, "그럼 5명 안 되면요?", "직원 5명 미만인 회사도 연차가 있나요?"),
    (HISTORY, "10명 넘으면요?", "직원이 10명을 초과하면 연차가 있나요?"),
    (HISTORY, "직원이 3명에서 5명으로 늘면요?", "직원이 3명에서 5명으로 늘면 연차가 있나요?"),
    (HISTORY, "그럼 5명이면 뭐가 달라요?", "직원 3명과 5명인 회사의 연차는 뭐가 달라요?"),
    (PROBATION, "그럼 6개월이면요?", "수습 기간이 6개월이면 어떻게 되나요?"),
    (PROBATION, "6달이면요?", "수습 기간이 6개월이면 어떻게 되나요?"),
    (PROBATION, "그때 월급은요?", "수습 기간 3개월의 월급은 얼마인가요?"),
    (PROBATION, "1개월만 하고 그만두면요?", "수습 기간 3개월 중 1개월만 하고 그만두면 어떻게 되나요?"),
    (PROBATION, "9시부터 6시까지면요?", "수습 때 9시부터 6시까지 일하면 어떻게 되나요?"),
    (PROBATION, "90퍼센트만 줘도 돼요?", "수습 기간에 90%만 줘도 되나요?"),
    (PROBATION, "300만 원이면요?", "수습 월급이 300만원이면 어떻게 되나요?"),
    (WEEKLY, "그럼 20시간이면요?", "주 20시간 일하면 주휴수당이 있나요?"),
    (WEEKLY, "월 60시간이면요?", "월 60시간 일하면 주휴수당이 있나요?"),
    (WEEKLY, "월 200만원 받아도요?", "월급을 200만원 받아도 주휴수당이 있나요?"),
    (WEEKLY, "1년 3개월 일하면요?", "1년 3개월 일하면 주휴수당이 있나요?")])
def test_숫자가_있는_정상_후속_질문은_한_번에_고친다(model, talk, question, reply):
    model.reply = reply
    assert ask(question, talk)["understood"] == model.asked[0][0] == reply
    assert len(model.users) == 1


def test_짧은_질문이_여러_뜻이면_답을_찾지_않고_되묻는다(model):
    model.reply, model.choices = "휴게시간에도 돈이 나와요?", CHOICES
    result = ask("돈은 나와요?")
    assert result["notice"].startswith(chat.ASK_BACK) and all(choice in result["notice"] for choice in CHOICES)
    assert (result["answer"], result["sources"], model.asked) == (None, [], [])


@pytest.mark.parametrize("question, choices", [
    ("얼마나 나와요?", CHOICES[:1]), ("얼마나 나와요?", [CHOICES[0], "직원 30명이면 돈이 나와요?"]),
    ("얼마나 나와요?", [CHOICES[0], "기숙사에 들어가면 돈을 내나요?"]), ("회사가 쉬는 시간에도 돈을 주나요?", CHOICES)])
def test_고를_것이_하나거나_질문이_길면_되묻지_않는다(model, question, choices):
    model.reply, model.choices = question, choices
    assert ask(question).get("notice") is None and len(model.asked) == 1


@pytest.mark.parametrize("question, reply, asks", [
    ("월급은요?", "월급은 얼마인가요?", True), ("알바도 돼요?", "알바도 가능한가요?", True), ("돈은 나와요?", "돈은 나와요?", True),
    ("월급은요?", "직원 3명인 회사의 월급은 얼마인가요?", False), ("알바도 돼요?", "알바도 연차를 쓸 수 있나요?", False),
    ("월급은 언제 나와요?", "월급은 언제 나와요?", False), ("얼마예요?", "월급은 얼마인가요?", True),
    ("어디서 일해요?", "어디서 일해요?", False), ("며칠이에요?", "연차는 며칠인가요?", False)])
def test_여러_뜻인_짧은_질문을_앞_대화와_잇지_못하면_되묻는다(model, question, reply, asks):
    model.reply = reply
    result = ask(question)
    assert bool(result.get("notice")) is asks and bool(model.asked) is not asks
    assert not asks or (reply in result["notice"]) is (reply != question)


def test_대화에_없는_조건을_지어낸_선택지로는_되묻지_않는다(model):
    model.reply = "위약금을 내야 하나요?"
    model.choices = ["계약을 해지하면 위약금을 내야 하나요?", "근무지를 변경하면 위약금을 내야 하나요?"]
    assert ask("위약금을 내야 하나요?").get("notice") is None


def test_되물은_뒤에는_또_되묻지_않고_합쳐서_답한다(model):
    model.reply, model.choices = "휴게시간에도 돈이 나와요?", CHOICES
    asked_back = ask("돈은 나와요?")["notice"]
    result = ask("휴게시간이요", [{"question": "돈은 나와요?", "answer": asked_back}])
    assert result["understood"] == model.reply
    assert asked_back in model.users[1]


def test_원래대로는_주제가_아니어서_바뀌어도_고친_질문을_쓴다(model):
    model.reply = "수습 기간이 끝나면 원래 월급을 주나요?"
    talk = [{"question": "수습 때 월급을 깎을 수 있나요?", "answer": "네"}]
    assert ask("끝나면 원래대로 줘요?", talk)["understood"] == model.reply
    assert len(model.users) == 1


def test_되물은_말에_낱말로_답하면_앞의_질문과_합친다(model):
    model.reply = "퇴직금은 얼마인가요?"
    turn = {"question": "얼마예요?", "answer": f"{chat.ASK_BACK} 예를 들어 주제를 함께 적어 주세요."}
    assert ask("퇴직금이요", [turn])["understood"] == model.reply
    assert len(model.users) == 1


def test_되물은_말에_답해도_앞에서_묻던_내용은_바꾸지_않는다(model):
    model.reply = "휴게시간은 얼마인가요?"
    result = ask("휴게시간이요", [{"question": "돈은 나와요?", "answer": f"{chat.ASK_BACK} 이런 질문인가요?"}])
    assert result["understood"] is None and len(model.users) == 2


def test_주제가_없는_선택지는_보여_주지_않는다(model):
    model.reply = "무엇의 가격인가요?"
    assert "무엇의" not in ask("얼마예요?")["notice"]


def test_앞_대화를_가리키는_짧은_질문을_고치지_못하면_되묻는다(model):
    model.reply = "그거 돼요?"
    assert ask("그거 돼요?")["notice"].startswith(chat.ASK_BACK) and model.asked == []


@pytest.mark.parametrize("question, asks", [
    ("얼마예요?", True), ("월급은요?", True), ("그거 돼요?", True), ("몇 개월이에요?", True),
    ("언제 월급 주나요?", False), ("어디서 일해요?", False),
    ("밥 먹을 시간 주나요?", False), ("퇴직금 얼마예요?", False), ("식대는 최저임금에 들어가나요?", False)])
def test_주제가_빠진_첫_질문은_모델을_부르지_않고_되묻는다(model, question, asks):
    result = ask(question, [])
    assert bool(result.get("notice")) is asks and bool(model.asked) is not asks and model.users == []


def test_인사는_앞_대화로_치지_않는다(model):
    ask("연차가 있나요?", [{"question": "안녕하세요", "answer": chat.GUIDE}])
    assert model.users == []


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
            return schema(missing="", question=fake.rewritten, choices=[])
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
    assert ask("그럼 밥 먹는 시간은 어떻게 돼요?")["understood"] == LAW_QUESTION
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


@pytest.mark.parametrize("question, reply", [
    ("식대도 월급에 들어가요?", "식사 제공도 임금에 포함되나요?"),
    ("밥 주는 것도 월급에 들어가요?", "식대도 임금에 포함되나요?"),
    ("시급이 적으면 어떡해요?", "월급이 적으면 어떻게 하나요?"),
    ("월급이 적으면 어떡해요?", "최저임금이 적으면 어떻게 하나요?"),
    ("3개월 일하면 뭐가 생겨요?", "3년 근로하면 어떤 권리가 생기나요?"),
    ("주 15시간 일하면 뭐가 생겨요?", "월 15시간 근로하면 어떤 권리가 생기나요?"),
    ("5명 미만이면 더 쉬나요?", "5명 이상이면 휴일이 있나요?")])
def test_법률_용어로_바꾸다가_뜻이_바뀌면_다시_찾지_않는다(retry, question, reply):
    retry.reply = reply
    assert ask(question, [])["answer"] is None
    assert retry.asked == [question] and len(retry.changed) == 1


@pytest.mark.parametrize("question, reply", [
    ("월급이 늦으면 어떡해요?", "임금 지급이 늦으면 어떻게 하나요?"),
    ("시급이 밀리면 어떡해요?", "임금이 체불되면 어떻게 하나요?"),
    ("밥값도 월급이에요?", "식대도 임금에 해당하나요?"),
    ("현금으로 월급 받아도 돼요?", "임금을 통화로 지급받아도 되나요?"),
    ("일주일에 15시간 일하면 쉬는 날 있어요?", "주 15시간 근로하면 휴일이 있나요?"),
    ("5인 회사에서 잘리면 어떡해요?", "5명인 회사에서 해고되면 어떻게 하나요?"),
    ("산재 나면 어떡해요?", "업무상 재해가 발생하면 어떻게 하나요?"),
    ("야근하면 돈 더 줘요?", "연장근로를 하면 가산임금을 지급하나요?")])
def test_같은_뜻의_법률_용어로는_다시_찾는다(retry, question, reply):
    retry.reply = reply
    assert ask(question, [])["understood"] == reply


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
