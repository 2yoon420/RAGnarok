import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import add_error_handlers
from app.main import app

SECRET = "홍길동의 비밀 계약 내용"
SIZE = "30명 이상"
client = TestClient(app)


@pytest.mark.parametrize("path, body, code, message", [
    ("/api/compare", {"posting": SECRET, "contract": SECRET, "company_size": SECRET},
     "invalid_company_size", "회사 규모를 다시 골라 주세요."),
    ("/api/compare", {"posting": SECRET, "contract": SECRET}, "invalid_company_size", "회사 규모를 다시 골라 주세요."),
    ("/api/compare", {"contract": SECRET, "company_size": SIZE}, "invalid_posting", "채용공고 내용을 넣어 주세요."),
    ("/api/compare", {"posting": SECRET, "contract": [SECRET], "company_size": SIZE},
     "invalid_contract", "근로계약서 내용을 넣어 주세요."),
    ("/api/compare", [SECRET], "invalid_request", "보낸 내용의 형식이 맞지 않아요."),
    ("/api/ask", {"posting": SECRET, "contract": SECRET, "company_size": SIZE}, "invalid_question", "질문을 적어 주세요."),
    ("/api/compare-resume", {"posting": SECRET}, "invalid_resume", "자기소개서 내용을 넣어 주세요."),
])
def test_잘못된_입력은_한국어로_안내한다(path, body, code, message):
    response = client.post(path, json=body)
    assert response.status_code == 400
    # 정확히 이 내용뿐이므로 입력한 글은 들어가지 않는다
    assert response.json() == {"error": {"code": code, "message": message}}


def test_깨진_JSON도_같은_모양으로_안내한다():
    response = client.post("/api/compare", content='{"posting": "' + SECRET,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert SECRET not in response.text


def test_예상하지_못한_오류의_내용은_안내와_로그에_없다(caplog):
    broken = FastAPI()
    add_error_handlers(broken)

    @broken.get("/crash")
    def crash():
        raise RuntimeError(SECRET)

    response = TestClient(broken).get("/crash")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "server_error"
    assert SECRET not in response.text + caplog.text
    assert "RuntimeError" in caplog.text


def test_없는_주소와_잘못된_요청_방식도_같은_모양이다():
    assert client.get("/api/none").json() == {"error": {"code": "not_found", "message": "없는 주소예요."}}
    assert client.get("/api/none").status_code == 404
    assert client.post("/api/status").json()["error"]["code"] == "method_not_allowed"
