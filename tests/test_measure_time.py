import pytest

from rag import compare, llm, measure_time


def test_시험용_문서는_열지_않는다(tmp_path):
    with pytest.raises(ValueError):
        measure_time.load_pair(tmp_path, "02")


def test_두_번을_합치면_네_쌍을_세_번씩_돌린다():
    both = measure_time.ORDERS["1"] + measure_time.ORDERS["2"]
    assert sorted(both) == sorted(["01", "04", "09", "11"] * 3)


def fake_compare(posting, contract, size):
    for name in measure_time.STAGES:
        getattr(compare, name)()
    llm.ask_json("LLM")
    llm.call_openai("EMBEDDING")
    item = {"category": "임금", "status": "일치", "explanation": posting}
    return {"items": [item], "warning": None}


@pytest.fixture
def faked(monkeypatch):
    for name in measure_time.STAGES:
        monkeypatch.setattr(compare, name, lambda: None)
    monkeypatch.setattr(compare, "compare_contract", fake_compare)
    monkeypatch.setattr(llm, "call_openai", lambda task: None)
    # 형식이 틀려 모델을 두 번 부르는 경우
    monkeypatch.setattr(
        llm, "ask_json", lambda task: [llm.call_openai(task), llm.call_openai(task)]
    )


def test_시간과_상태만_남기고_문서_내용은_남기지_않는다(faked):
    before = compare._decide, llm.ask_json
    run = measure_time.run_once("01", ("비밀 공고", "비밀 계약서", "모름"))
    assert run["statuses"] == {"임금": "일치"} and run["format_retries"] == 1
    assert set(run["stages"]) == {"조건 뽑기", "상태 정하기", "법령 찾기", "설명 쓰기"}
    assert "비밀" not in str(run)
    assert (compare._decide, llm.ask_json) == before


def test_실패한_이유를_남긴다(faked, monkeypatch):
    def fail(*args):
        raise llm.ModelConnectionError("조건 추출 모델: 제한 시간 초과")

    monkeypatch.setattr(compare, "compare_contract", fail)
    run = measure_time.run_once("01", ("공고", "계약서", "모름"))
    assert run["error"] == "조건 추출 모델: 제한 시간 초과" and run["statuses"] is None


def test_요약은_바뀐_상태와_실패를_센다():
    def run(number, seconds, status, error=None):
        statuses = None if error else {"임금": status}
        stages = {"조건 뽑기": seconds}
        return dict(
            number=number, seconds=seconds, stages=stages, statuses=statuses,
            format_retries=0, warning=None, error=error,
        )

    runs = [run("01", 10, "일치"), run("01", 20, "불리"), run("04", 70, "일치"), run("04", 5, "", "끊김")]
    result = measure_time.summarize([{"started": "지금", "first": runs[0], "runs": runs}])
    assert [result["runs"], result["succeeded"], result["within_60"]] == [4, 3, 2]
    assert result["total"] == {"median": 20, "max": 70}
    assert result["changed"] == ["01 임금"] and result["problems"] == ["끊김"]
