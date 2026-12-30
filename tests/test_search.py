import logging

import pytest

from rag import llm, search
from rag.index import save_chunks
from rag.schema import CATEGORIES, STATUSES, Source
from tests.conftest import make_chunk

LIMITS = {"모름": 1, "4명 이하": 1, "5~29명": 5, "30명 이상": 30}


@pytest.fixture(autouse=True)
def store(fake_embeddings, chunks, tmp_path, monkeypatch):
    save_chunks(chunks, tmp_path / "db")
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "db"))
    monkeypatch.setenv("RERANK_BASE_URL", "https://rerank.test/v1")


@pytest.fixture(autouse=True)
def reranker(monkeypatch):
    """받은 문서를 거꾸로 정렬하는 가짜 재정렬. 받은 (질문, 문서들)을 돌려준다."""
    received = []

    def rerank(query, documents):
        received.append((query, documents))
        return [(i, 0.9 - 0.1 * n) for n, i in enumerate(reversed(range(len(documents))))]

    monkeypatch.setattr(llm, "rerank", rerank)
    return received


def titles(laws):
    return [law["title"] for law in laws]


@pytest.mark.parametrize("size", LIMITS)
@pytest.mark.parametrize("status", ["불리", "빠짐", "재확인"])
def test_적용되지_않는_조항과_규모를_모르는_조항은_나오지_않는다(chunks, reranker, size, status):
    allowed = {
        chunk["title"]
        for chunk in chunks
        if chunk["min_employees"] and chunk["min_employees"] <= LIMITS[size]
    }
    assert set(titles(search.search_laws("휴일", status, size))) == allowed
    # 재정렬에 넘기기 전에 이미 걸러져 있어야 한다.
    assert len(reranker[0][1]) == len(allowed)


def test_저장된_값을_그대로_담는다(chunks):
    law = next(law for law in search.search_laws("휴일", "불리", "5~29명") if "2항" in law["title"])
    assert law == {
        "kind": "law",
        "title": "쉬는 날 2항",
        "summary": None,
        "text": chunks[1]["text"],
        "scope": "상시 5명 이상",
        "url": chunks[1]["url"],
        "page": None,
    }
    Source.model_validate(law)


def test_재정렬_순서를_따르고_개수를_지킨다(monkeypatch):
    monkeypatch.setattr(llm, "rerank", lambda q, d: [(2, 0.9), (0, 0.8), (1, 0.7)])
    all_laws = search.find_laws("쉬는 날", "30명 이상", mode="그대로")
    assert len(all_laws.sources) == 3
    assert len(search.search_laws("휴일", "불리", "30명 이상", top_k=2)) == 2


def test_기준보다_낮은_조각은_버리고_없으면_빈_목록이다(monkeypatch):
    monkeypatch.setattr(llm, "rerank", lambda q, d: [(0, 0.5), (1, 0.01)])
    assert len(search.find_laws("쉬는 날", "5~29명", min_score=0.1).sources) == 1
    result = search.find_laws("쉬는 날", "5~29명", min_score=0.6)
    assert result.sources == [] and result.warning is None
    monkeypatch.setattr(search, "MIN_RERANK_SCORE", 0.6)
    assert search.search_laws("휴일", "불리", "5~29명") == []


def test_재정렬_주소가_비면_건너뛰고_알린다(monkeypatch, reranker):
    monkeypatch.setenv("RERANK_BASE_URL", "")
    result = search.find_laws("쉬는 날", "30명 이상", top_k=2)
    assert len(result.sources) == 2
    assert result.warning == search.RERANK_SKIPPED
    assert reranker == []
    assert isinstance(search.search_laws("휴일", "불리", "30명 이상"), list)


def test_질문을_넣으면_그것을_쓰고_없으면_적어_둔_질문을_쓴다(reranker):
    search.search_laws("휴일", "불리", "모름", query="직접 쓴 질문")
    search.search_laws("휴일", "불리", "모름", query="  ")
    search.search_laws("휴일", "빠짐", "모름")
    queries = [query for query, _ in reranker]
    assert queries[0] == "직접 쓴 질문"
    assert queries[1] == search.QUERIES["휴일"]
    assert queries[2] == search.QUERIES["휴일"] + search.MISSING_SUFFIX


def test_항목마다_적어_둔_질문이_있다():
    assert set(search.QUERIES) == set(CATEGORIES)
    for status in STATUSES:
        assert search.default_query("임금", status)


@pytest.mark.parametrize("mode", ["고쳐 쓰기", "가상의 조문"])
def test_바꾼_글은_벡터_검색에만_쓰고_결과와_로그에_남기지_않는다(
    monkeypatch, reranker, caplog, mode
):
    caplog.set_level(logging.DEBUG)
    made_up = "제999조 지어낸 조문"
    monkeypatch.setattr(llm, "ask_json", lambda task, system, user, schema: schema(text=made_up))
    result = search.find_laws("쉬는 날", "30명 이상", mode=mode)
    assert result.sources
    assert made_up not in str(result) and made_up not in caplog.text
    assert reranker[0][0] == "쉬는 날"


def test_그대로_쓰면_LLM을_부르지_않는다(monkeypatch):
    monkeypatch.setattr(llm, "ask_json", lambda *args: pytest.fail("LLM을 부름"))
    assert search.rewrite_query("질문", "그대로") == "질문"


@pytest.mark.parametrize(
    "arguments", [("비밀", "불리", "모름"), ("휴일", "비밀", "모름"), ("휴일", "불리", "비밀")]
)
def test_없는_값은_오류이고_받은_값을_보여_주지_않는다(arguments):
    with pytest.raises(ValueError) as error:
        search.search_laws(*arguments)
    assert "비밀" not in str(error.value)


@pytest.fixture
def wage_store(tmp_path, monkeypatch):
    names = [search.MINIMUM_WAGE_COUNTED, search.MINIMUM_WAGE_RATE, "가", "나", "다"]
    texts = ["식대를 넣는다", "비율은 0", "식대 가", "식대 나", "식대 다"]
    save_chunks([make_chunk(n, t, 1) for n, t in zip(names, texts)], tmp_path / "wage")
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "wage"))


def sources_named(*names):
    return [
        Source(kind="law", title=n, summary=None, text=n, scope="모든 회사", url="u", page=None)
        for n in names
    ]


@pytest.mark.parametrize(
    "found, top_k, expected",
    [
        (["가", "법", "나"], 5, ["가", "법", "부칙", "나"]),
        (["법", "가", "나"], 3, ["법", "부칙", "가"]),
        (["가", "나", "법"], 3, ["가", "법", "부칙"]),
        (["법", "가", "부칙"], 5, ["법", "가", "부칙"]),
        (["가", "나"], 5, ["가", "나"]),
        (["법"], 1, ["법"]),
    ],
)
def test_최저임금_조항에는_부칙을_함께_보여_준다(wage_store, found, top_k, expected):
    names = {"법": search.MINIMUM_WAGE_COUNTED, "부칙": search.MINIMUM_WAGE_RATE}
    result = search.add_wage_rate(sources_named(*(names.get(n, n) for n in found)), top_k)
    assert [source.title for source in result] == [names.get(n, n) for n in expected]
    assert all(s.text == "비율은 0" for s in result if s.title == names["부칙"] and "부칙" not in found)


def test_부칙이_없는_벡터_DB에서도_검색된다():
    found = sources_named(search.MINIMUM_WAGE_COUNTED)
    assert search.add_wage_rate(found, 5) == found
