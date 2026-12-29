"""POST /api/compare-resume. 비교 함수는 아직 없어 예시 응답과 가짜 함수로 시험한다."""
from fastapi.testclient import TestClient

from app import ai, service
from app.main import app

client = TestClient(app)
BODY = {"posting": "SQL 활용 능력", "resume": "수업에서 SQL을 써 봤습니다."}
ITEM = {"category": "SQL 활용 능력", "kind": "필수", "status": "충족", "title": "SQL 활용 능력", "explanation": "찾았어요.",
        "posting_quote": "SQL 활용 능력", "resume_quote": "SQL을 써 봤습니다.", "tip": "더 적어 보세요."}


def compare(**changes):
    return client.post("/api/compare-resume", json=BODY | changes)


def test_예시_결과는_예시라고_알리고_개수가_맞는다():
    data = compare().json()
    assert data["example"] is True and "예시" in data["warning"]
    found = [item["status"] for item in data["items"]]
    assert data["counts"] == {status: found.count(status) for status in ("안 보임", "보완", "충족")}
    assert data["check_count"] == found.count("안 보임") + found.count("보완")


def test_빈_자소서와_긴_자소서를_안내한다():
    assert compare(resume=" ").json()["error"]["code"] == "empty_resume"
    assert compare(resume="가" * 20_001).json()["error"]["code"] == "resume_too_long"


def test_원문에_없는_근거로_충족이라고_하지_않는다(monkeypatch):
    items = [ITEM, ITEM | {"resume_quote": "지어낸 문장"}, ITEM | {"explanation": "사기예요."}]
    monkeypatch.setattr(ai, "compare_resume", lambda *args: {"items": items})
    data = compare().json()
    assert [item["status"] for item in data["items"]] == ["충족", "안 보임", "충족"]
    assert data["items"][1]["resume_quote"] is None
    assert data["items"][2]["explanation"] == service.SAFE_RESUME
    assert data["counts"] == {"안 보임": 1, "보완": 0, "충족": 2}


def test_실패하면_안내한다(monkeypatch):
    def broken(*args):
        raise RuntimeError

    monkeypatch.setattr(ai, "compare_resume", broken)
    assert (compare().status_code, compare().json()["error"]["code"]) == (503, "compare_failed")
