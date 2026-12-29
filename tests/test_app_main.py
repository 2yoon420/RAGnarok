from fastapi.testclient import TestClient

from app import ai
from app.checks import has_quote
from app.main import app
from rag.schema import make_result

client = TestClient(app)


def test_서버_상태와_docs():
    assert client.get("/api/status").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200


def test_예시_문서를_그대로_비교에_쓸_수_있다(monkeypatch):
    monkeypatch.setattr(ai, "compare_contract", lambda *args: make_result([]).model_dump())
    sample = client.get("/api/sample").json()
    assert set(sample) == {"posting", "contract", "resume", "company_size"}
    body = {key: sample[key] for key in ("posting", "contract", "company_size")}
    assert client.post("/api/compare", json=body).status_code == 200


def test_발표용_예시_결과는_예시_문서와_맞는다():
    sample = client.get("/api/sample").json()
    result = client.get("/api/example-result").json()
    assert result["example"] is True
    assert "예시" in result["warning"]
    assert {"불리", "빠짐", "우대", "일치"} <= {item["status"] for item in result["items"]}
    for item in result["items"]:
        for name in ("posting", "contract"):
            quote = item[f"{name}_quote"]
            assert quote is None or has_quote(sample[name], quote), (item["category"], name)


def test_예시_자소서_결과도_예시_문서와_맞는다():
    sample = client.get("/api/sample").json()
    result = client.post("/api/compare-resume", json={"posting": sample["posting"], "resume": sample["resume"]}).json()
    for item in result["items"]:
        assert has_quote(sample["posting"], item["posting_quote"])
        assert item["resume_quote"] is None or has_quote(sample["resume"], item["resume_quote"])
