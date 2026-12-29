import json

import pytest

from rag import llm, measure, search
from rag.index import save_chunks
from rag.measure import Question, choose_min_score, compare_hits, load_questions, wilson
from rag.schema import SIZE_TO_EMPLOYEES


@pytest.fixture
def store(fake_embeddings, chunks, tmp_path, monkeypatch):
    save_chunks(chunks, tmp_path / "db")
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "db"))
    monkeypatch.setattr(
        llm, "rerank", lambda query, texts: [(i, 0.9 - i / 10) for i in range(len(texts))]
    )


def test_질문은_조정용_15개와_측정용_40개다():
    tuning, final = load_questions("조정용"), load_questions("측정용")
    assert [len(tuning), sum(bool(q.answers) for q in tuning)] == [15, 10]
    assert [len(final), sum(bool(q.answers) for q in final)] == [40, 30]
    assert len({q.text for q in tuning + final}) == 55
    assert {q.company_size for q in tuning + final} <= set(SIZE_TO_EMPLOYEES)


@pytest.mark.parametrize(
    "hits, total, low, high", [(5, 5, 57, 100), (8, 10, 49, 94), (24, 30, 63, 90), (80, 100, 71, 87)]
)
def test_신뢰구간은_PRD의_표와_같다(hits, total, low, high):
    assert [round(value * 100) for value in wilson(hits, total)] == [low, high]


@pytest.mark.parametrize("worse, better", [(0, 6), (1, 8), (2, 10)])
def test_더_좋다고_말하는_기준은_PRD의_표와_같다(worse, better):
    def verdict(count):
        before = [True] * worse + [False] * count + [True] * 5
        after = [False] * worse + [True] * count + [True] * 5
        return compare_hits(before, after)["verdict"]

    assert verdict(better) == "더 좋음"
    assert verdict(better - 1) == "차이를 확인하지 못함"


def test_나빠진_것과_같은_것도_구분한다():
    assert compare_hits([True] * 6, [False] * 6)["verdict"] == "더 나쁨"
    assert compare_hits([True, False], [True, False])["p"] == 1.0


def test_점수_기준은_틀린_수가_가장_적은_값이다():
    limit, mistakes = choose_min_score([0.9, 0.8, 0.01], [0.3, 0.2])
    assert 0.3 < limit < 0.8 and mistakes == 1
    assert choose_min_score([0.5], []) == (0.0, 0)


def test_단계를_켠_만큼만_시간을_재고_규모로_거른다(store):
    question = Question("1", "쉬는 날", "4명 이하", ("쉬는 날 1항",))
    plain = measure.run_search(question, use_size=False)
    assert set(plain["times"]) == {"벡터 검색"} and plain["not_applied"] == 4
    full = measure.run_search(question, use_rerank=True)
    assert set(full["times"]) == {"벡터 검색", "재정렬"}
    assert full["titles"] == ["쉬는 날 1항"] and full["rank"] == 1 and full["not_applied"] == 0
    dropped = measure.run_search(question, use_rerank=True, min_score=0.95)
    assert dropped["titles"] == [] and dropped["rank"] is None and dropped["answer_score"] == 0.9


def test_측정과_서비스의_검색_결과가_같다(store, monkeypatch):
    monkeypatch.setenv("RERANK_BASE_URL", "https://rerank.test/v1")
    question = Question("1", "쉬는 날", "30명 이상", ())
    measured = measure.run_search(question, candidates=50, use_rerank=True, min_score=0.65)
    service = search.find_laws("쉬는 날", "30명 이상", mode="그대로", candidates=50, min_score=0.65)
    assert measured["titles"] == [source.title for source in service.sources]


def test_RAG_없이_적은_조항은_이름을_맞춰_비교한다(monkeypatch):
    answer = ["기간제 및 단시간근로자 보호 등에 관한 법률 제4조", "근로기준법 제2조 제1항"]
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: measure._Articles(articles=answer))
    question = Question("1", "질문", "5~29명", ("기간제법 제4조제1항", "근로기준법 제2조제1항"))
    record = measure.ask_without_rag(question)
    assert record["rank"] == 2 and record["article_rank"] == 1


def test_연결이_끊기면_다시_재고_계속_안_되면_멈춘다(monkeypatch):
    monkeypatch.setattr(measure.time, "sleep", lambda seconds: None)
    calls = []

    def flaky(question):
        calls.append(question)
        if len(calls) < 3:
            raise llm.ModelConnectionError("끊김")
        return {"number": "1"}

    question = Question("1", "질문", "모름", ())
    assert measure.run_all([question], flaky) == [{"number": "1"}]

    def broken(question):
        raise llm.ModelConnectionError("끊김")

    with pytest.raises(llm.ModelConnectionError):
        measure.run_all([question], broken)


def test_이미_있는_결과는_덮어쓰지_않는다(tmp_path, capsys):
    target = tmp_path / "결과.json"
    target.write_text("{}")
    assert measure.main("측정", str(target)) == 1
    assert target.read_text() == "{}"


def test_결과_파일에_질문과_법령_본문을_남기지_않는다(store, tmp_path, monkeypatch):
    monkeypatch.setattr(search, "rewrite_query", lambda query, mode: query)
    question = Question("조정01", "쉬는 날은 언제인가", "모름", ("쉬는 날 1항",))
    nothing = Question("조정02", "주차장", "모름", ())
    monkeypatch.setattr(measure, "load_questions", lambda group: [question, nothing])
    target = tmp_path / "결과.json"
    assert measure.main("조정", str(target)) == 0
    text = target.read_text(encoding="utf-8")
    assert len(json.loads(text)["result"]) == 9
    assert "언제인가" not in text and "한 주에 하루" not in text
