"""POST /api/compare. AI 함수는 가짜로 바꿔 네트워크와 API 키 없이 시험한다."""
import time

import pytest
from fastapi.testclient import TestClient

from app import ai, fake_ai, service
from app.main import app
from rag import llm
from rag.compare import SEARCH_FAILED_WARNING
from rag.schema import STATUSES, CompareItem, Source, make_result

client = TestClient(app)
POSTING = "고용형태는 정규직입니다. 휴일은 주말입니다."
CONTRACT = "계약기간은 1년으로 한다. 식대 월 10만 원을 준다."
BODY = {"posting": POSTING, "contract": CONTRACT, "company_size": "30명 이상"}
LAW = Source(kind="law", title="어떤 법 제1조", summary=None, text="불법 행위라는 말이 든 원문", scope=None, url=None, page=None)


def item(**changes) -> CompareItem:
    values = {"category": "고용 형태", "status": "불리", "title": "정규직 → 1년", "explanation": "달라요.",
              "posting": "정규직", "posting_quote": "고용형태는 정규직입니다.", "contract": "1년",
              "contract_quote": "계약기간은 1년으로 한다.", "question": "왜 다른가요?", "sources": [LAW]}
    return CompareItem(**values | changes)


def use(monkeypatch, *items, warning=None):
    calls = []

    def compare_contract(*args):
        calls.append(args)
        return make_result(list(items), warning).model_dump()

    monkeypatch.setattr(ai, "compare_contract", compare_contract)
    return calls


@pytest.mark.parametrize("size", ["모름", "4명 이하", "5~29명", "30명 이상"])
def test_네_가지_회사_규모를_받는다(monkeypatch, size):
    calls = use(monkeypatch, item())
    assert client.post("/api/compare", json=BODY | {"company_size": size}).status_code == 200
    assert calls[0][2] == size


def test_여섯_상태를_모두_보낸다(monkeypatch):
    use(monkeypatch, *[item(status=status) for status in STATUSES])
    data = client.post("/api/compare", json=BODY).json()
    assert [i["status"] for i in data["items"]] == list(STATUSES)
    assert data["counts"] == {status: 1 for status in STATUSES}
    assert data["check_count"] == 3  # 우대, 일치, 중립은 세지 않는다


def test_문서와_회사_규모를_그대로_넘기고_법령을_붙여_돌려준다(monkeypatch):
    calls = use(monkeypatch, item(), warning="재정렬을 하지 않았습니다.")
    data = client.post("/api/compare", json=BODY).json()
    assert calls == [(POSTING, CONTRACT, "30명 이상")]
    assert data["example"] is False
    assert data["warning"] == "재정렬을 하지 않았습니다."
    assert data["items"][0]["sources"] == [LAW.model_dump()]
    assert data["items"][0]["status"] == "불리"


@pytest.mark.parametrize("name, label", [("posting", "채용공고"), ("contract", "근로계약서")])
def test_빈_문서와_긴_문서를_안내한다(monkeypatch, name, label):
    calls = use(monkeypatch)
    response = client.post("/api/compare", json=BODY | {name: " \n "})
    assert (response.status_code, response.json()["error"]) == (
        400, {"code": f"empty_{name}", "message": f"{label} 내용을 넣어 주세요."})
    response = client.post("/api/compare", json=BODY | {name: "가" * 20_001})
    assert (response.status_code, response.json()["error"]["code"]) == (400, f"{name}_too_long")
    assert calls == []
    assert client.post("/api/compare", json=BODY | {name: "가" * 20_000}).status_code == 200


def test_원문에_없는_인용은_빼고_재확인으로_바꾼다(monkeypatch):
    use(monkeypatch, item(contract_quote="지어낸 문장"), item(category="식대", status="우대", posting_quote=None,
                                                         contract_quote="식대 월\n10만 원을 준다."))
    data = client.post("/api/compare", json=BODY).json()
    assert (data["items"][0]["contract_quote"], data["items"][0]["status"]) == (None, "재확인")
    assert data["items"][0]["posting_quote"] == "고용형태는 정규직입니다."
    assert data["items"][1]["status"] == "우대"
    assert data["counts"] == {"불리": 0, "빠짐": 0, "재확인": 1, "우대": 1, "일치": 0, "중립": 0}
    assert data["check_count"] == 1


def test_숫자의_일부만_맞는_인용은_빼고_재확인으로_바꾼다(monkeypatch):
    body = BODY | {"posting": "식대 월 110만 원", "contract": "식대 월 10만 원을 준다."}
    use(monkeypatch, item(status="일치", posting_quote="10만 원", contract_quote="10만 원을 준다."))
    result = client.post("/api/compare", json=body).json()["items"][0]
    assert (result["posting_quote"], result["contract_quote"], result["status"]) == (None, "10만 원을 준다.", "재확인")


def test_단정하는_말은_바꾸고_법령_원문은_그대로_둔다(monkeypatch):
    use(monkeypatch, item(title="위법한 계약", explanation="이 계약은 불법이에요.", question="사기 아닌가요?"))
    result = client.post("/api/compare", json=BODY).json()["items"][0]
    assert result["title"] == "고용 형태 조건 확인"
    assert result["explanation"] == service.SAFE_EXPLANATION
    assert result["question"] == service.SAFE_QUESTION
    assert result["sources"][0]["text"] == LAW.text


def test_법령을_찾지_못한_것과_검색_실패를_구분한다(monkeypatch):
    use(monkeypatch, item(sources=[]))
    none = client.post("/api/compare", json=BODY).json()
    use(monkeypatch, item(sources=[]), warning=f"규모 안내. {SEARCH_FAILED_WARNING}")
    failed = client.post("/api/compare", json=BODY).json()
    assert (none["items"][0]["sources"], none["warning"]) == ([], None)
    assert none["items"][0]["sources_failed"] is False
    assert failed["items"][0]["sources"] == [] and SEARCH_FAILED_WARNING in failed["warning"]
    assert failed["items"][0]["sources_failed"] is True


def test_검색_실패_표시는_법령이_필요한데_비어_있는_항목에만_한다(monkeypatch):
    use(monkeypatch, item(), item(status="빠짐", sources=[]), item(status="일치", sources=[]),
        item(status="중립", sources=[]), warning=SEARCH_FAILED_WARNING)
    data = client.post("/api/compare", json=BODY).json()
    assert [i["sources_failed"] for i in data["items"]] == [False, True, False, False]


def test_비교가_실패해도_다음_요청은_받는다(monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError(f"http://secret-server {POSTING}")

    with monkeypatch.context() as patch:
        patch.setattr(ai, "compare_contract", broken)
        response = client.post("/api/compare", json=BODY)
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "compare_failed",
                                         "message": "지금은 비교할 수 없어요. 잠시 뒤 다시 시도해 주세요."}}
    assert "secret" not in caplog.text and POSTING not in caplog.text
    use(monkeypatch, item())
    assert client.post("/api/compare", json=BODY).status_code == 200


def test_형식이_틀린_결과는_보내지_않는다(monkeypatch, caplog):
    monkeypatch.setattr(ai, "compare_contract", lambda *args: {"items": [{"category": POSTING}]})
    response = client.post("/api/compare", json=BODY)
    assert response.json()["error"]["code"] == "compare_failed"
    assert POSTING not in caplog.text


def test_너무_오래_걸리면_안내한다(monkeypatch):
    monkeypatch.setattr(service, "TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(ai, "compare_contract", lambda *args: time.sleep(0.3))
    response = client.post("/api/compare", json=BODY)
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "timeout"


def test_env가_없으면_빠진_변수_이름을_로그에_남긴다(monkeypatch, caplog):
    monkeypatch.setattr(llm, "load_dotenv", lambda *args: None)
    for name in ("BASE_URL", "API_KEY", "MODEL"):
        monkeypatch.delenv(f"EXTRACT_{name}", raising=False)
    monkeypatch.setenv("EXTRACT_BASE_URL", "http://secret-server")
    response = client.post("/api/compare", json=BODY)  # 설정이 없어 모델을 부르기 전에 멈춘다
    assert (response.status_code, response.json()["error"]["code"]) == (503, "compare_failed")
    assert "EXTRACT_API_KEY" in caplog.text and "EXTRACT" not in response.text
    assert "secret" not in caplog.text and POSTING not in caplog.text


def test_문서와_질문을_파일과_로그에_남기지_않는다(monkeypatch, tmp_path, caplog, capfd):
    secret = "홍길동비밀문장"
    opened = []
    real_open = open

    def spy(file, mode="r", *args, **kwargs):
        opened.append(mode)
        return real_open(file, mode, *args, **kwargs)

    use(monkeypatch, item(posting_quote=secret, contract_quote=secret))
    monkeypatch.setattr(ai, "answer_question", fake_ai.answer_question)
    monkeypatch.setattr(ai, "compare_resume", lambda *args: {"items": []})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("builtins.open", spy)
    body = {"posting": secret, "contract": secret, "company_size": "모름", "question": secret,
            "history": [{"question": secret, "answer": secret}]}
    resume = {"posting": secret, "resume": secret}
    assert client.post("/api/compare", json=body).status_code == 200
    assert client.post("/api/ask", json=body).status_code == 200
    assert client.post("/api/compare-resume", json=resume).status_code == 200

    def broken(*args):
        raise RuntimeError(secret)

    for name in ("compare_contract", "answer_question", "compare_resume"):
        monkeypatch.setattr(ai, name, broken)
    assert client.post("/api/compare", json=body).status_code == 503
    assert client.post("/api/ask", json=body).status_code == 503
    assert client.post("/api/compare-resume", json=resume).status_code == 503

    assert list(tmp_path.iterdir()) == []
    assert not any(set(mode) & set("wax+") for mode in opened)
    out, err = capfd.readouterr()
    assert secret not in caplog.text + out + err
