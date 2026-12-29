"""POST /api/ask. 모델을 부르지 않도록 가짜 함수로 시험한다."""
import time

import pytest
from fastapi.testclient import TestClient

from app import ai, service
from app.chat import answer_question
from app.main import app
from rag.index import IndexProblem

client = TestClient(app)
CONTRACT = "근로계약서\n식대는 연봉에 포함한다."
BODY = {"question": "식대는 어떻게 되나요?", "posting": "식대 별도", "contract": CONTRACT, "company_size": "모름"}
LAW = {"kind": "law", "title": "어떤 법 제1조", "text": "저장된 원문"}


def ask(**changes):
    return client.post("/api/ask", json=BODY | changes)


def use(monkeypatch, answer, *sources):
    monkeypatch.setattr(ai, "answer_question", lambda *args: {"answer": answer, "sources": list(sources)})


def test_실제_답변_함수에_연결돼_있다():
    assert ai.answer_question is answer_question


def test_질문과_문서와_회사_규모를_그대로_넘긴다(monkeypatch):
    seen = []
    monkeypatch.setattr(ai, "answer_question", lambda *args: seen.append(args) or {"answer": "답이에요.", "sources": [LAW]})
    data = ask(question=" 식대는요? ", company_size="4명 이하").json()
    assert seen == [("식대는요?", "식대 별도", CONTRACT, "4명 이하", [])]
    assert (data["found"], data["example"]) == (True, False)


def test_빈_질문과_긴_질문을_안내한다(monkeypatch):
    use(monkeypatch, "답이에요.", LAW)
    assert ask(question="  ").json()["error"] == {"code": "empty_question", "message": "질문을 적어 주세요."}
    assert ask(question="가" * 501).json()["error"]["code"] == "question_too_long"
    assert ask(question="가" * 500).status_code == 200
    assert ask(contract="").json()["error"]["code"] == "empty_contract"


@pytest.mark.parametrize("answer, sources", [
    ("출처 없는 답", []),
    ("지어낸 인용", [{"kind": "contract", "title": "근로계약서", "text": "식대는 따로 준다."}]),
    (None, [LAW]),
    ("  ", [LAW]),
])
def test_근거가_없는_답은_보내지_않는다(monkeypatch, answer, sources):
    use(monkeypatch, answer, *sources)
    data = ask().json()
    assert (data["found"], data["answer"], data["sources"]) == (False, None, [])


def test_원문에_있는_출처만_남긴다(monkeypatch):
    real = {"kind": "contract", "title": "근로계약서", "text": "식대는 연봉에 포함한다."}
    use(monkeypatch, "포함돼요.", real, {"kind": "posting", "title": "채용공고", "text": "지어낸 문장"}, LAW)
    data = ask().json()
    assert (data["found"], data["answer"], data["example"]) == (True, "포함돼요.", False)
    assert [s["kind"] for s in data["sources"]] == ["contract", "law"]


def test_단정하는_답은_기본_문장으로_바꾼다(monkeypatch):
    use(monkeypatch, "이 계약은 위법이에요.", LAW)
    assert ask().json()["answer"] == service.SAFE_ANSWER


def test_실패와_시간_초과를_근거_없음과_구분한다(monkeypatch):
    def broken(*args):
        raise ConnectionError

    monkeypatch.setattr(ai, "answer_question", broken)
    assert (ask().status_code, ask().json()["error"]["code"]) == (503, "ask_failed")
    monkeypatch.setattr(service, "TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(ai, "answer_question", lambda *args: time.sleep(0.3))
    assert (ask().status_code, ask().json()["error"]["code"]) == (504, "timeout")


def test_최근_대화만_알맞은_길이로_넘긴다(monkeypatch):
    calls = []

    def answer_question(*args):
        calls.append(args)
        return {"answer": "포함돼요.", "sources": [LAW], "understood": "고친 질문"}

    monkeypatch.setattr(ai, "answer_question", answer_question)
    history = [{"question": f"질문 {n}", "answer": "가" * 1_001} for n in range(7)] + [{"question": "끝", "answer": None}]
    assert ask(history=history).json()["understood"] == "고친 질문"
    sent = calls[0][4]
    assert [turn["question"] for turn in sent] == ["질문 3", "질문 4", "질문 5", "질문 6", "끝"]
    assert len(sent[0]["answer"]) == 1_000 and sent[-1]["answer"] is None
    ask()
    assert calls[1][4] == []


def test_앞_대화의_형식이_틀리면_안내한다():
    response = ask(history=[{"answer": "질문이 없음"}])
    assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid_history")


def test_벡터_DB가_없으면_따로_알린다(monkeypatch, caplog):
    def broken(*args):
        raise IndexProblem("없음")

    monkeypatch.setattr(ai, "answer_question", broken)
    response = ask()
    assert (response.status_code, response.json()["error"]["code"]) == (503, "laws_missing")
    assert "chroma_db/laws" in caplog.text
