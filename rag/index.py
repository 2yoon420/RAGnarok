"""법령 조각을 임베딩해 벡터 DB(Chroma)에 저장한다. 비교할 때는 실행되지 않고 따로 실행한다.

    uv run python -m rag.index 조각.json 새폴더
"""

import json
import os
import sys
from pathlib import Path
from threading import Lock

from chromadb.config import Settings
from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings

from rag import llm

COLLECTION = "laws"
_opening = Lock()  # 여러 스레드가 동시에 처음 열면 Chroma가 충돌한다
DEFAULT_FOLDER = Path(__file__).resolve().parent.parent / "chroma_db" / "laws"

REQUIRED = ("id", "kind", "title", "text", "url")
OPTIONAL = ("heading", "effective_date", "min_employees", "page")

# 저장이 잘됐는지 확인하는 질문과, 상위 3개에 나와야 하는 조항
KNOWN_QUESTIONS = (
    ("일주일에 하루는 유급으로 쉴 수 있나요?", "근로기준법 제55조제1항"),
    ("계약할 때 임금과 근로시간을 알려 줘야 하나요?", "근로기준법 제17조제1항"),
    ("채용한 뒤에 공고의 근로조건을 나쁘게 바꿔도 되나요?", "채용절차법 제4조제3항"),
)


class IndexProblem(Exception):
    """벡터 DB를 만들거나 열 수 없음."""


def store_folder() -> Path:
    """검색에 쓰는 벡터 DB 폴더. 환경 변수 CHROMA_DIR로 바꿀 수 있다."""
    folder = os.environ.get("CHROMA_DIR", "").strip()
    return Path(folder) if folder else DEFAULT_FOLDER


def find_problems(chunks: list[dict]) -> list[str]:
    """저장하면 안 되는 이유의 목록. 비어 있으면 저장해도 된다."""
    problems = [] if chunks else ["조각이 하나도 없습니다"]
    seen = set()
    for number, chunk in enumerate(chunks, 1):
        name = f"{number}번째 조각({chunk.get('id') or 'id 없음'})"
        missing = [key for key in REQUIRED if not str(chunk.get(key) or "").strip()]
        if missing:
            problems.append(f"{name}: {', '.join(missing)}이(가) 비어 있음")
        if chunk.get("kind") and chunk["kind"] not in ("law", "pdf"):
            problems.append(f"{name}: kind는 law 또는 pdf여야 함")
        employees = chunk.get("min_employees")
        if employees is not None and (type(employees) is not int or employees < 1):
            problems.append(f"{name}: min_employees는 1 이상의 정수여야 함")
        if chunk.get("id") and chunk["id"] in seen:
            problems.append(f"{name}: id가 겹침")
        seen.add(chunk.get("id"))
    return problems


def text_for_model(title: str, heading: str | None, text: str) -> str:
    """임베딩과 재정렬에 넘기는 글. 짧은 항도 뜻이 통하도록 법과 조문의 제목을 앞에 붙인다.

    저장하고 화면에 보여 주는 원문에는 붙이지 않는다.
    """
    return f"{title}({heading})\n{text}" if heading else f"{title}\n{text}"


def make_embeddings() -> OpenAIEmbeddings:
    config = llm.load_config("EMBEDDING")
    return OpenAIEmbeddings(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        # 빼면 글 대신 토큰 번호를 보내, 오류 없이 검색 결과만 틀어진다.
        check_embedding_ctx_length=False,
        timeout=llm.TIMEOUT_SECONDS,
        max_retries=llm.CONNECT_RETRIES,
        chunk_size=64,
    )


def _open(folder: Path) -> Chroma:
    return Chroma(
        collection_name=COLLECTION,
        embedding_function=make_embeddings(),
        persist_directory=str(folder),
        client_settings=Settings(anonymized_telemetry=False, is_persistent=True),
        # Chroma의 기본값은 l2라서 직접 정한다.
        collection_configuration={"hnsw": {"space": "cosine"}},
    )


def open_store(folder: Path | None = None) -> Chroma:
    """이미 만든 벡터 DB를 연다. 없으면 빈 DB를 만들지 않고 오류를 낸다."""
    folder = folder or store_folder()
    if not (folder / "chroma.sqlite3").exists():
        raise IndexProblem(f"벡터 DB가 없습니다: {folder}")
    with _opening:
        return _open(folder)


def save_chunks(chunks: list[dict], folder: Path) -> Chroma:
    """새 폴더에 저장한다. 문제가 있거나 폴더가 이미 있으면 아무것도 저장하지 않는다."""
    problems = find_problems(chunks)
    if problems:
        raise IndexProblem("저장하지 않았습니다.\n- " + "\n- ".join(problems))
    if folder.exists():
        raise IndexProblem(f"이미 있는 폴더에는 저장하지 않습니다: {folder}")
    texts = [chunk["text"] for chunk in chunks]
    # 임베딩에 실패했을 때 빈 폴더가 남지 않도록 폴더를 만들기 전에 끝낸다.
    labeled = [text_for_model(c["title"], c.get("heading"), c["text"]) for c in chunks]
    vectors = llm.call_openai("EMBEDDING", lambda: make_embeddings().embed_documents(labeled))
    metadatas = [
        # 빈 값은 넣지 않는다. min_employees가 없는 조각은 규모로 거를 때 빠진다.
        {
            key: chunk[key]
            for key in (*REQUIRED, *OPTIONAL)
            if key != "text" and chunk.get(key) is not None
        }
        for chunk in chunks
    ]
    store = _open(folder)
    store._collection.add(
        ids=[chunk["id"] for chunk in chunks],
        documents=texts,
        embeddings=vectors,
        metadatas=metadatas,
    )
    return store


def describe(store: Chroma) -> dict:
    """저장된 조각 수, 거리 기준, 적용 규모가 없는 조각 수를 DB에서 다시 읽는다."""
    metadatas = store.get(include=["metadatas"])["metadatas"]
    return {
        "count": len(metadatas),
        "space": store._collection.configuration["hnsw"]["space"],
        "without_scope": sum("min_employees" not in metadata for metadata in metadatas),
    }


def main(source: str, folder: str) -> int:
    chunks = json.loads(Path(source).read_text(encoding="utf-8"))
    try:
        save_chunks(chunks, Path(folder))
        store = open_store(Path(folder))
        found = [
            llm.call_openai("EMBEDDING", lambda: store.similarity_search(question, k=3))
            for question, _ in KNOWN_QUESTIONS
        ]
    except (IndexProblem, llm.ModelError) as error:
        print(error)
        return 1
    info = describe(store)
    print(f"조각 {len(chunks)}개 중 {info['count']}개 저장, 거리 기준 {info['space']}")
    print(f"적용 규모가 없어 검색에서 빠지는 조각 {info['without_scope']}개")
    passed = info["count"] == len(chunks) and info["space"] == "cosine"
    for (question, answer), documents in zip(KNOWN_QUESTIONS, found):
        titles = [document.metadata["title"] for document in documents]
        passed = passed and answer in titles
        print(f"{'맞음' if answer in titles else '틀림'}: {question} → {', '.join(titles)}")
    return 0 if passed else 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("사용법: uv run python -m rag.index 조각.json 새폴더")
    sys.exit(main(*sys.argv[1:]))
