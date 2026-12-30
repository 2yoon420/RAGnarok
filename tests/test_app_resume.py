"""POST /api/compare-resume. 모델의 답만 가짜로 바꾸고 이후윤의 rag/resume.py는 그대로 부른다."""
from fastapi.testclient import TestClient

from app import ai, service
from app.main import app
from rag import llm
from rag.resume import NO_REQUIREMENTS_WARNING, SKIPPED_WARNING

client = TestClient(app)
BODY = {"posting": "SQL 활용 능력", "resume": "수업에서 SQL을 써 봤습니다."}
ITEM = {"category": "SQL 활용 능력", "kind": "필수", "status": "충족", "title": "SQL 활용 능력", "explanation": "찾았어요.",
        "posting_quote": "SQL 활용 능력", "resume_quote": "SQL을 써 봤습니다.", "tip": "더 적어 보세요."}


def compare(**changes):
    return client.post("/api/compare-resume", json=BODY | changes)


def use_model(monkeypatch, picks, findings=()):
    """요건을 고른 답과 근거를 찾은 답을 정해 둔다."""
    answers = {"EXTRACT": {"requirements": picks}, "LLM": {"findings": findings}}
    monkeypatch.setattr(llm, "ask_json", lambda task, system, user, schema, think=False: schema.model_validate(answers[task]))


def pick(number, kind="필수", skip=False):
    return {"number": number, "kind": kind, "not_for_resume": skip}


def test_넣은_문서를_실제로_비교한_결과를_준다(monkeypatch):
    posting = "[자격요건]\n- SQL 활용 능력\n- 판매 경험 1년 이상\n[우대사항]\n- 운전면허\n- 군필자"
    resume = "SQL로 매출표를 만들었습니다. 가게에서 8개월 동안 옷을 팔았습니다."
    words = {"explanation": "관련된 일을 적었어요.", "tip": "실제로 더 한 일이 있다면 적어 보세요."}
    use_model(monkeypatch, [pick(2), pick(3), pick(5, "우대"), pick(6, "우대", True)], [
        {"requirement": 1, "status": "충족", "sentences": [1]} | words,
        {"requirement": 2, "status": "충족", "sentences": [2]} | words,
        {"requirement": 3, "status": "안 보임", "sentences": []} | words])
    data = compare(posting=posting, resume=resume).json()
    assert [(i["title"], i["kind"], i["status"], i["resume_quote"]) for i in data["items"]] == [
        ("운전면허", "우대", "안 보임", None),
        ("판매 경험 1년 이상", "필수", "보완", "가게에서 8개월 동안 옷을 팔았습니다."),  # 기간이 모자라면 보완
        ("SQL 활용 능력", "필수", "충족", "SQL로 매출표를 만들었습니다.")]
    assert data["counts"] == {"안 보임": 1, "보완": 1, "충족": 1} and data["check_count"] == 2
    assert data["example"] is False and (data["warning"], data["skipped"]) == (None, "군필자")


def test_요건이_없는_공고는_빈_결과와_안내를_준다(monkeypatch):
    use_model(monkeypatch, [])
    data = compare(posting="근무지: 서울").json()
    assert (data["items"], data["check_count"], data["warning"]) == ([], 0, NO_REQUIREMENTS_WARNING)


def test_모델에_연결하지_못하면_문서를_남기지_않고_안내한다(monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise llm.ModelConnectionError("비교와 설명 모델: 서버에 연결할 수 없음")

    monkeypatch.setattr(llm, "ask_json", broken)
    response = compare()
    assert (response.status_code, response.json()["error"]["code"]) == (503, "compare_failed")
    assert BODY["resume"] not in caplog.text and BODY["posting"] not in caplog.text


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


def test_숫자의_일부만_맞는_근거로_충족이라고_하지_않는다(monkeypatch):
    items = [ITEM | {"resume_quote": quote} for quote in ("1년 동안 일했습니다.", "11년 동안 일했습니다.")]
    monkeypatch.setattr(ai, "compare_resume", lambda *args: {"items": items})
    data = compare(resume="카페에서 11년 동안 일했습니다.").json()
    assert [(item["status"], item["resume_quote"]) for item in data["items"]] == [
        ("안 보임", None), ("충족", "11년 동안 일했습니다.")]


def test_근거_문장이_비어_있으면_충족이나_보완이라고_하지_않는다(monkeypatch):
    unseen = ITEM | {"status": "안 보임", "resume_quote": None, "explanation": "찾지 못했어요."}
    items = [ITEM | {"resume_quote": None}, ITEM | {"status": "보완", "resume_quote": None}, ITEM | {"resume_quote": " "}, unseen]
    monkeypatch.setattr(ai, "compare_resume", lambda *args: {"items": items})
    data = compare().json()
    assert [(item["status"], item["resume_quote"]) for item in data["items"]] == [("안 보임", None)] * 4
    assert all(item["explanation"] != ITEM["explanation"] and item["tip"] == service.SAFE_RESUME for item in data["items"][:3])
    assert (data["items"][3]["explanation"], data["items"][3]["tip"]) == (unseen["explanation"], unseen["tip"])
    assert data["counts"] == {"안 보임": 4, "보완": 0, "충족": 0} and data["check_count"] == 4


def test_제외한_요건은_주의_안내와_나눠서_보낸다(monkeypatch):
    both = f"{NO_REQUIREMENTS_WARNING} {SKIPPED_WARNING}: 군필자, 해외여행에 결격 없는 분"
    for warning, expected in ((both, (NO_REQUIREMENTS_WARNING, "군필자, 해외여행에 결격 없는 분")),
                              (NO_REQUIREMENTS_WARNING, (NO_REQUIREMENTS_WARNING, None)), (None, (None, None))):
        monkeypatch.setattr(ai, "compare_resume", lambda *args, warning=warning: {"items": [], "warning": warning})
        data = compare().json()
        assert (data["warning"], data["skipped"]) == expected


def test_실패하면_안내한다(monkeypatch):
    def broken(*args):
        raise RuntimeError

    monkeypatch.setattr(ai, "compare_resume", broken)
    assert (compare().status_code, compare().json()["error"]["code"]) == (503, "compare_failed")
