"""rag/resume.py. 모델은 가짜 답으로 바꾼다. 문서는 모두 직접 지은 것이다."""

import pytest

from rag import llm, resume
from rag.resume import (compare_resume, has_wording_problem, needed_months, pick_requirements, split_sentences,
                        written_months)

POSTING = "가상회사 채용\n[자격요건]\n- 엑셀 활용 능력\n- 판매 경험 1년 이상\n[우대사항]\n- 운전면허\n- 군필자"
RESUME = "가게에서 8개월 동안 옷을 팔았습니다. 엑셀로 재고표를 만들어 매주 썼습니다.\n운전은 배우고 싶습니다."


def picked(number, kind="필수", skip=False):
    return {"number": number, "kind": kind, "not_for_resume": skip}


def finding(requirement, status, *sentences, explanation="관련된 일을 적었어요.", tip="실제로 더 한 일이 있다면 적어 보세요."):
    return {"requirement": requirement, "status": status, "sentences": list(sentences),
            "explanation": explanation, "tip": tip}


PICKS = {"requirements": [picked(3), picked(4), picked(6, "우대"), picked(7, "우대", True)]}


@pytest.fixture
def answers(monkeypatch):
    """요건을 고른 답 다음에, 정해 둔 답 세 개를 돌려준다. 하나만 주면 세 번 모두 같은 답이다."""

    def prepare(*replies, picks=PICKS):
        sent = []
        left = [{"findings": reply} for reply in (replies * 3 if len(replies) == 1 else replies)]

        def fake(task, system, user, schema, think=False):
            sent.append(user)
            return schema.model_validate(picks if task == "EXTRACT" else left.pop(0))

        monkeypatch.setattr(llm, "ask_json", fake)
        return sent

    return prepare


def by_title(result):
    return {item["title"]: item for item in result["items"]}


def test_문장을_나눠도_원문의_자리를_지킨다():
    text = "  2초에서 0.5초로 줄였다. 다음 문장!\n\n1. 제목 줄"
    assert [text[a:b] for a, b in split_sentences(text)] == ["2초에서 0.5초로 줄였다.", "다음 문장!", "1. 제목 줄"]


def test_요건은_원문_그대로이고_자소서에_쓰지_않는_조건은_뺀다(answers):
    answers(picks={"requirements": [*PICKS["requirements"], picked(99)]})
    found, skipped = pick_requirements(POSTING)
    assert [(item.text, item.kind) for item in found] == [
        ("엑셀 활용 능력", "필수"), ("판매 경험 1년 이상", "필수"), ("운전면허", "우대")]
    assert skipped == ["군필자"]


def test_상태와_근거와_뺀_조건을_돌려준다(answers):
    answers([finding(1, "충족", 2), finding(2, "보완", 1), finding(3, "안 보임", 3)])
    result = compare_resume(POSTING, RESUME)
    assert [item["status"] for item in result["items"]] == ["안 보임", "보완", "충족"]
    items = by_title(result)
    assert items["엑셀 활용 능력"]["resume_quote"] == "엑셀로 재고표를 만들어 매주 썼습니다."
    assert items["운전면허"]["resume_quote"] is None and items["운전면허"]["tip"] == resume.NOT_SEEN[1]
    assert "군필자" in result["warning"]


def test_근거_문장이_없으면_안_보임이다(answers):
    answers([finding(1, "충족"), finding(2, "보완", 99), finding(3, "안 보임")])
    assert {item["status"] for item in compare_resume(POSTING, RESUME)["items"]} == {"안 보임"}


def test_기간이_모자라면_모델이_충족이라고_해도_보완이다(answers):
    answers([finding(1, "충족", 2), finding(2, "충족", 1), finding(3, "안 보임")])
    item = by_title(compare_resume(POSTING, RESUME))["판매 경험 1년 이상"]
    assert item["status"] == "보완" and "짧아요" in item["explanation"]


@pytest.mark.parametrize(("text", "months"), [
    ("경력 3년 이상", 36), ("6개월 이상", 6), ("경력 2~4년", 24), ("5년차 이상", 60),
    ("신입 또는 경력 3년 이상", None), ("졸업 2년 이내", None), ("판매 경험", None)])
def test_요건의_기간(text, months):
    assert needed_months(text) == months


@pytest.mark.parametrize(("text", "months"), [
    ("1년 6개월 동안", 18), ("2023년 3월부터 2024년 8월까지", 18), ("2023.03 ~ 2024.02", 12),
    ("2년 전에", None), ("2023년에 했다", None), ("일했다", None),
    # 두 자리 연도를 일한 기간으로 세지 않는다
    ("24년 3월부터 6개월 동안", 6), ("'23년 6월에 3개월", 3), ("24년 상반기에 3개월", 3), ("22년에 했다", None),
    ("23년 3월부터 24년 8월까지", 18), ("98년 3월 ~ 2000년 2월", 24), ("10년 동안", 10 * 12), ("10년에 걸쳐", 10 * 12),
    ("12년 6개월", 150)])
def test_자소서의_기간(text, months):
    assert written_months(text) == months


def test_두_자리_연도가_있어도_모자란_기간을_찾는다():
    assert "짧아요" in resume._check_period("판매 경험 1년 이상", "24년 3월부터 6개월 동안 일했습니다.")


@pytest.mark.parametrize(("text", "wrong"), [
    ("8개월 동안 일했어요.", False), ("합격할 수 있어요.", True), ("불법이에요.", True), ("1번 문장에 있어요.", True),
    ("30% 늘렸다고 적어 보세요.", True), (" ", True)])
def test_합격_예측과_단정과_지어낸_숫자를_찾는다(text, wrong):
    assert has_wording_problem(text, POSTING + RESUME) is wrong


REST = [finding(2, "보완", 1), finding(3, "안 보임")]


def test_세_번_물어_가장_많이_나온_상태를_쓴다(answers):
    good, other = [finding(1, "보완", 2), *REST], [finding(1, "충족", 2), *REST]
    answers(good, other, good)
    assert by_title(compare_resume(POSTING, RESUME))["엑셀 활용 능력"]["status"] == "보완"
    answers(good, other, [finding(1, "안 보임"), *REST])
    assert by_title(compare_resume(POSTING, RESUME))["엑셀 활용 능력"]["status"] == "보완"


def test_말이_올바른_답을_고르고_없으면_기본_문장을_쓴다(answers):
    bad = [finding(1, "충족", 2, explanation="합격할 거예요."), *REST]
    answers(bad, [finding(1, "충족", 2), *REST], bad)
    assert by_title(compare_resume(POSTING, RESUME))["엑셀 활용 능력"]["explanation"] == "관련된 일을 적었어요."
    answers(bad)
    assert by_title(compare_resume(POSTING, RESUME))["엑셀 활용 능력"]["explanation"] == resume._DEFAULTS["충족"][0]


def test_모델이_늘_빠뜨린_요건을_안_보임이라고_하지_않는다(answers):
    answers([finding(1, "충족", 2)], [finding(1, "충족", 2), *REST], [finding(1, "충족", 2)])
    assert len(compare_resume(POSTING, RESUME)["items"]) == 3
    answers([finding(1, "충족", 2)])
    with pytest.raises(llm.ModelFormatError):
        compare_resume(POSTING, RESUME)


def test_한_번_실패해도_답하고_모두_실패하면_오류다(monkeypatch):
    failures = []

    def fake(task, system, user, schema, think=False):
        if task == "EXTRACT":
            return schema.model_validate(PICKS)
        if failures and failures.pop():
            raise llm.ModelConnectionError("서버에 연결할 수 없음")
        return schema.model_validate({"findings": [finding(1, "충족", 2), *REST]})

    monkeypatch.setattr(llm, "ask_json", fake)
    failures[:] = [True]
    assert len(compare_resume(POSTING, RESUME)["items"]) == 3
    failures[:] = [True] * 3
    with pytest.raises(llm.ModelConnectionError):
        compare_resume(POSTING, RESUME)


def test_요건이_많으면_나눠_물어도_모두_나온다(monkeypatch):
    lines = [f"기술{name} 경험" for name in "가나다라마바사아자차"]

    def fake(task, system, user, schema, think=False):
        if task == "EXTRACT":
            return schema.model_validate({"requirements": [picked(n) for n in range(1, 11)]})
        asked = [n for n, line in enumerate(lines, 1) if f"{n}: {line}" in user]
        assert len(asked) <= resume.BATCH
        return schema.model_validate({"findings": [finding(n, "보완", 1) for n in asked]})

    monkeypatch.setattr(llm, "ask_json", fake)
    assert [item["title"] for item in compare_resume("\n".join(lines), RESUME)["items"]] == lines


def test_요건이_없으면_모델에_더_묻지_않고_알린다(answers):
    sent = answers(picks={"requirements": []})
    result = compare_resume("근무지: 서울", RESUME)
    assert len(sent) == 1 and result["items"] == [] and result["warning"] == resume.NO_REQUIREMENTS_WARNING


@pytest.mark.parametrize("tip", ["3년 이상으로 보이게 하려면 기간을 추가해 보세요.", "사용한 사례를 추가해 보세요."])
def test_없는_경험을_쓰게_할_수_있는_보완_방법은_보여_주지_않는다(answers, tip):
    answers([finding(1, "보완", 2, tip=tip), *REST])
    assert by_title(compare_resume(POSTING, RESUME))["엑셀 활용 능력"]["tip"] == resume._DEFAULTS["보완"][1]


@pytest.mark.parametrize(("line", "text"), [
    ("[필수] 매장 관리", "매장 관리"), ("우대사항: 제빵 경험", "제빵 경험"), ("1) SQL 경험", "SQL 경험"),
    ("우대 고객 관리 경험", "우대 고객 관리 경험"), ("3년 이상 경력", "3년 이상 경력")])
def test_줄_앞의_기호와_제목만_뗀다(line, text):
    assert resume._clean(line) == text
