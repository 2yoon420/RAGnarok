import pytest
from langchain_core.embeddings import Embeddings

from rag import index, llm


class FakeEmbeddings(Embeddings):
    """같은 글자가 많을수록 가까운 가짜 임베딩. 네트워크를 쓰지 않는다."""

    def embed_query(self, text):
        vector = [0.01] * 64
        for letter in text:
            vector[ord(letter) % 64] += 1
        return vector

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


@pytest.fixture
def fake_embeddings(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda *args: None)
    monkeypatch.setattr(index, "make_embeddings", FakeEmbeddings)


def make_chunk(name, text, employees, **changes):
    chunk = {
        "id": name,
        "kind": "law",
        "title": name,
        "text": text,
        "url": f"https://law.test/{name}",
        "effective_date": "2026-01-01",
        "min_employees": employees,
        "page": None,
    }
    return chunk | changes


@pytest.fixture
def chunks():
    return [
        make_chunk("쉬는 날 1항", "쉬는 날은 한 주에 하루 준다", 1),
        make_chunk("쉬는 날 2항", "쉬는 날은 나라가 정한 날에도 준다", 5),
        make_chunk("규칙 1항", "쉬는 날의 규칙을 적어 낸다", 10),
        make_chunk("뽑기 1항", "쉬는 날의 광고를 나쁘게 바꾸지 않는다", 30),
        make_chunk("확인 안 됨", "쉬는 날은 아직 모른다", None),
    ]
