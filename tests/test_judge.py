import pytest

from rag import judge, llm
from rag.extract import Condition
from rag.judge import default_explanation, explain, find_wording_problem, judge_meaning
from rag.schema import Source

LAW = Source(
    kind="law",
    title="쉬는날법 제12조제1항",
    summary=None,
    text="제12조(쉬는 날) ① 한 주에 하루 쉰다. 제3조를 따른다.",
    scope="모든 회사",
    url=None,
    page=None,
)
OLD, NEW = Condition("하루", "하루 쉰다"), Condition("반나절", "반나절 쉰다")


def answers(monkeypatch, *replies):
    """정해 둔 답을 차례로 돌려준다. 보낸 글의 목록을 돌려준다."""
    sent, left = [], list(replies)

    def fake(task, system, user, schema, think=False):
        sent.append(user)
        return schema.model_validate(left.pop(0))

    monkeypatch.setattr(llm, "ask_json", fake)
    return sent


def reply(explanation, question="언제 쉬나요?"):
    return {"explanation": explanation, "question": question}


def test_모델이_빠뜨린_항목은_재확인이다(monkeypatch):
    answers(monkeypatch, {"verdicts": [{"category": "휴일", "status": "불리"}]})
    result = judge_meaning({"휴일": (OLD, NEW), "복지": (None, NEW)})
    assert result == {"휴일": "불리", "복지": "재확인"}


def test_한쪽에만_있으면_일치가_아니고_양쪽에_있으면_추가가_아니다(monkeypatch):
    names = ("휴일", "연차", "위약금")
    said = zip(names, ("일치", "추가", "불리"))
    answers(monkeypatch, {"verdicts": [{"category": c, "status": s} for c, s in said]})
    result = judge_meaning({"휴일": (None, NEW), "연차": (OLD, NEW), "위약금": (None, NEW)})
    assert result == {"휴일": "추가", "연차": "재확인", "위약금": "불리"}


def test_비교할_것이_없으면_모델을_부르지_않는다(monkeypatch):
    assert answers(monkeypatch) == [] and judge_meaning({}) == {}


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("쉬는날법 제12조제1항에 따라 하루 쉬어요.", True),
        ("쉬는날법 12조를 보면 하루 쉬어요.", True),
        ("돈을 주는 방법이 달라요.", True),
        ("쉬는날법 제13조를 보세요.", False),
        ("쉬는날법 제1조를 보세요.", False),
        ("근로기준법에 따라 쉬어요.", False),
        ("이건 위법이에요.", False),
        ("이건 불 법이에요.", False),
        ("사기일 수 있어요.", False),
    ],
)
def test_단정하는_말과_찾지_않은_법을_찾아낸다(text, ok):
    assert (find_wording_problem(text, [LAW]) is None) == ok


def test_법령이_없으면_법_이야기를_하지_않는다():
    assert find_wording_problem("법에 따라 쉬어야 해요.", []) is not None
    assert find_wording_problem("공고와 달라요.", []) is None


def test_쓸_수_없는_말이_나오면_한_번_다시_만든다(monkeypatch):
    sent = answers(monkeypatch, reply("이건 위법이에요."), reply("쉬는 시간이 줄었어요."))
    assert explain("휴일", "불리", OLD, NEW, [LAW]) == ("쉬는 시간이 줄었어요.", "언제 쉬나요?")
    assert len(sent) == 2


def test_또_나오면_기본_문장을_쓴다(monkeypatch):
    sent = answers(monkeypatch, reply("이건 위법이에요."), reply("줄었어요.", "불법 아닌가요?"))
    assert explain("휴일", "불리", OLD, NEW, [LAW]) == default_explanation("불리")
    assert len(sent) == 2


def test_계약서에_있는_조건을_없다고_설명하면_다시_만든다(monkeypatch):
    answers(monkeypatch, reply("계약서에는 휴일 내용이 없어요."), reply("반나절로 줄었어요."))
    assert explain("휴일", "불리", OLD, NEW, [])[0] == "반나절로 줄었어요."
    answers(monkeypatch, reply("계약서에만 있고 공고에는 없어요."))
    assert explain("휴일", "불리", None, NEW, [])[0] == "계약서에만 있고 공고에는 없어요."


def test_기본_문장에도_단정하는_말이_없다():
    for status in ("불리", "빠짐", "재확인"):
        assert find_wording_problem(" ".join(default_explanation(status)), []) is None
    assert judge.BANNED == ("위법", "불법", "사기")
