import subprocess
import sys

import httpx2
import openai
import pytest

from rag import index
from rag.index import IndexProblem, describe, find_problems, open_store, save_chunks
from tests.conftest import make_chunk


def test_저장한_수와_거리_기준을_다시_읽어_확인한다(fake_embeddings, chunks, tmp_path):
    save_chunks(chunks, tmp_path / "db")
    store = open_store(tmp_path / "db")
    assert describe(store) == {"count": 5, "space": "cosine", "without_scope": 1}
    saved = store.get(ids=["쉬는 날 2항"])
    assert saved["documents"] == ["쉬는 날은 나라가 정한 날에도 준다"]
    assert saved["metadatas"][0]["min_employees"] == 5


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"text": "  "}, "text"),
        ({"title": None}, "title"),
        ({"url": ""}, "url"),
        ({"id": "쉬는 날 2항"}, "겹침"),
        ({"min_employees": "5"}, "min_employees"),
        ({"min_employees": 0}, "min_employees"),
        ({"kind": "공고"}, "kind"),
    ],
)
def test_문제가_하나라도_있으면_아무것도_저장하지_않는다(
    fake_embeddings, chunks, tmp_path, changes, problem
):
    chunks[0] |= changes
    with pytest.raises(IndexProblem, match=problem):
        save_chunks(chunks, tmp_path / "db")
    assert not (tmp_path / "db").exists()


def test_적용_규모가_없는_것은_문제가_아니다(chunks):
    assert find_problems(chunks) == []


def test_조각이_없으면_문제다():
    assert find_problems([])


def test_있는_폴더에는_저장하지_않는다(fake_embeddings, chunks, tmp_path):
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "소중한 파일").write_text("그대로")
    with pytest.raises(IndexProblem, match="이미 있는 폴더"):
        save_chunks(chunks, tmp_path / "db")
    assert (tmp_path / "db" / "소중한 파일").read_text() == "그대로"


def test_임베딩에_실패하면_폴더가_남지_않는다(fake_embeddings, chunks, tmp_path, monkeypatch):
    class Broken:
        def embed_documents(self, texts):
            raise openai.APIConnectionError(request=httpx2.Request("POST", "https://a.test"))

    monkeypatch.setattr(index, "make_embeddings", Broken)
    with pytest.raises(index.llm.ModelConnectionError):
        save_chunks(chunks, tmp_path / "db")
    assert not (tmp_path / "db").exists()


def test_제목은_임베딩에만_붙이고_저장하는_원문에는_붙이지_않는다(chunks, tmp_path, monkeypatch):
    sent = []

    class Recorder:
        def embed_documents(self, texts):
            sent.extend(texts)
            return [[1.0, 0.5]] * len(texts)

    monkeypatch.setattr(index, "make_embeddings", Recorder)
    chunks[0]["heading"] = "휴일"
    store = save_chunks(chunks, tmp_path / "db")
    assert sent[0] == f"쉬는 날 1항(휴일)\n{chunks[0]['text']}"
    assert store.get(ids=["쉬는 날 1항"])["documents"] == [chunks[0]["text"]]


def test_없는_벡터_DB를_열면_새로_만들지_않고_오류를_낸다(fake_embeddings, tmp_path):
    with pytest.raises(IndexProblem, match="벡터 DB가 없습니다"):
        open_store(tmp_path / "없음")
    assert not (tmp_path / "없음").exists()


def test_임베딩은_글을_그대로_보내도록_설정한다(monkeypatch):
    monkeypatch.setattr(index.llm, "load_dotenv", lambda *args: None)
    for name, value in {"BASE_URL": "https://a.test/v1", "API_KEY": "k", "MODEL": "m"}.items():
        monkeypatch.setenv(f"EMBEDDING_{name}", value)
    assert index.make_embeddings().check_embedding_ctx_length is False


def test_여러_스레드가_동시에_처음_열_수_있다(fake_embeddings, tmp_path):
    save_chunks([make_chunk("가", "내용", 1)], tmp_path / "db")
    code = (
        "import sys, threading; from pathlib import Path; from rag import index\n"
        "index.make_embeddings = lambda: None\n"
        "wait, done = threading.Barrier(4), []\n"
        "def run():\n    wait.wait(); index.open_store(Path(sys.argv[1])); done.append(1)\n"
        "threads = [threading.Thread(target=run) for _ in range(4)]\n"
        "[t.start() for t in threads]; [t.join() for t in threads]; sys.exit(len(done) != 4)"
    )
    # 이 프로세스에서는 이미 열었을 수 있어 새 프로세스에서 처음 연다.
    assert subprocess.run([sys.executable, "-c", code, str(tmp_path / "db")]).returncode == 0
