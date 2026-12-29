"""실제 모델로 검색을 잰다. 결과에는 질문 번호, 조문 이름, 점수, 시간만 남긴다.

    uv run python -m rag.measure 조정 결과.json
    uv run python -m rag.measure 측정 결과.json   (값을 정한 뒤 한 번만)
"""

import csv
import json
import math
import re
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import get_args

from pydantic import BaseModel

from rag import llm, search
from rag.index import open_store
from rag.schema import SIZE_TO_EMPLOYEES, employees_for

QUESTIONS_FILE = Path(__file__).resolve().parent / "questions.csv"
TOP_K = 5
WORKERS = 4  # 비교할 때 동시에 부르는 수(rag.compare.MAX_CALLS)와 같게 둔다
CANDIDATE_COUNTS = (20, 50, 100)


@dataclass(frozen=True)
class Question:
    number: str
    text: str
    company_size: str
    answers: tuple[str, ...]  # 비어 있으면 맞는 법이 없는 질문


def load_questions(group: str) -> list[Question]:
    """group은 "조정용" 또는 "측정용"."""
    with QUESTIONS_FILE.open(encoding="utf-8-sig", newline="") as file:
        rows = [row for row in csv.DictReader(file) if row["묶음"] == group]
    if not rows:
        raise ValueError("묶음은 조정용 또는 측정용이어야 합니다")
    return [
        Question(
            row["번호"],
            row["질문"],
            row["회사 규모"],
            tuple(answer for answer in row["정답 조문"].split("; ") if answer),
        )
        for row in rows
    ]


def wilson(hits: int, total: int) -> tuple[float, float]:
    """성공률의 95% 신뢰구간."""
    if not 0 <= hits <= total or total == 0:
        raise ValueError("맞힌 수는 0 이상, 전체 수 이하여야 합니다")
    z = 1.959964
    rate, spread = hits / total, z * z / total
    center = (rate + spread / 2) / (1 + spread)
    half = z * math.sqrt(rate * (1 - rate) / total + spread / (4 * total)) / (1 + spread)
    return max(0.0, center - half), min(1.0, center + half)


def compare_hits(before: list[bool], after: list[bool]) -> dict:
    """같은 질문으로 잰 두 방식의 차이. 결과가 달라진 질문만 센다(맥니마 정확 검정, 5%)."""
    pairs = list(zip(before, after, strict=True))
    better = sum(not old and new for old, new in pairs)
    worse = sum(old and not new for old, new in pairs)
    changed = better + worse
    tail = sum(math.comb(changed, k) for k in range(min(better, worse) + 1)) / 2**changed
    p = min(1.0, 2 * tail)
    if p >= 0.05:
        verdict = "차이를 확인하지 못함"
    else:
        verdict = "더 좋음" if better > worse else "더 나쁨"
    return {"better": better, "worse": worse, "p": round(p, 4), "verdict": verdict}


def rank_of(titles: list[str], answers: tuple[str, ...]) -> int | None:
    """정답 조문 중 하나가 처음 나온 순위. 없으면 None."""
    return next((rank for rank, title in enumerate(titles, 1) if title in answers), None)


def hits_at(records: list[dict], top_k: int = TOP_K) -> list[bool]:
    """정답 있는 질문마다 상위 top_k 안에 정답이 있는지."""
    return [r["rank"] is not None and r["rank"] <= top_k for r in records if r["has_answer"]]


def choose_min_score(answer_scores: list[float], wrong_scores: list[float]) -> tuple[float, int]:
    """(기준 점수, 그때 틀린 수). 잘못 버린 정답과 잘못 남긴 조각의 합이 가장 적은 값.

    같은 값이 여럿이면 가장 낮은 구간을 쓴다. 정답을 덜 버리는 쪽이다.
    """
    points = sorted({0.0, *answer_scores, *wrong_scores})
    middles = [0.0, *((a + b) / 2 for a, b in zip(points, points[1:])), points[-1] + 1e-6]

    def mistakes(limit: float) -> int:
        dropped = sum(score < limit for score in answer_scores)
        return dropped + sum(score >= limit for score in wrong_scores)

    best = min(middles, key=lambda limit: (mistakes(limit), limit))
    return best, mistakes(best)


class _Articles(BaseModel):
    articles: list[str]


_NO_RAG_PROMPT = (
    "한국 노동법을 묻는 질문이다. 근거가 되는 조항을 관련이 큰 순서로 5개까지 적는다. "
    '"근로기준법 제2조제1항"처럼 법령의 정식 이름, 조, 항을 붙여 적는다. '
    "회사 규모에 적용되지 않는 조항은 뺀다. 알맞은 조항이 없으면 빈 목록으로 답한다."
)
_LAW_NAMES = {
    "기간제및단시간근로자보호등에관한법률": "기간제법",
    "채용절차의공정화에관한법률": "채용절차법",
}


def _plain(title: str) -> str:
    """이름을 적는 방법이 달라도 같은 조항으로 본다."""
    text = re.sub(r"[\s·ㆍ・「」]", "", title)
    for full, short in _LAW_NAMES.items():
        text = text.replace(full, short)
    return text


def _article_only(title: str) -> str:
    return re.sub(r"(조(?:의\d+)?)제\d+항.*$", r"\1", _plain(title))


def ask_without_rag(question: Question) -> dict:
    """법령을 찾아 주지 않고 답변 모델이 아는 조항만 적게 한다."""
    started = time.perf_counter()
    user = f"회사 규모: {question.company_size}\n질문: {question.text}"
    answer = llm.ask_json("LLM", _NO_RAG_PROMPT, user, _Articles, think=True)
    seconds = time.perf_counter() - started
    titles = answer.articles[:TOP_K]
    exact = tuple(_plain(title) for title in question.answers)
    loose = tuple(_article_only(title) for title in question.answers)
    return _record(question, titles, seconds=seconds) | {
        "rank": rank_of([_plain(title) for title in titles], exact),
        "article_rank": rank_of([_article_only(title) for title in titles], loose),
    }


def _record(question: Question, titles: list[str], **values) -> dict:
    return {
        "number": question.number,
        "has_answer": bool(question.answers),
        "titles": titles[:TOP_K],
        "rank": rank_of(titles, question.answers),
        **values,
    }


def run_search(
    question: Question,
    *,
    use_size: bool = True,
    mode: search.QueryMode = "그대로",
    candidates: int = TOP_K,
    use_rerank: bool = False,
    min_score: float = 0.0,
) -> dict:
    """검색 단계를 골라 켜고, 순위와 단계별 시간을 잰다."""
    employees = employees_for(question.company_size)
    times = {}

    def timed(name: str, call: Callable):
        started = time.perf_counter()
        try:
            return call()
        finally:
            times[name] = round(time.perf_counter() - started, 3)

    query = question.text
    if mode != "그대로":
        query = timed("질문 바꾸기", lambda: search.rewrite_query(question.text, mode))
    found = timed(
        "벡터 검색",
        lambda: search.find_candidates(query, employees if use_size else None, candidates),
    )
    ranked = [(document, None) for document in found]
    if use_rerank and found:
        ranked = timed("재정렬", lambda: search.rerank_candidates(question.text, found))
    titles = [document.metadata["title"] for document, _ in ranked]
    kept = [
        document.metadata for document, score in ranked if score is None or score >= min_score
    ][:TOP_K]
    # 규모를 확인하지 못한 조각도 "적용된다"고 말할 수 없으므로 함께 센다.
    not_applied = sum((m.get("min_employees") or math.inf) > employees for m in kept)
    all_rank = rank_of(titles, question.answers)
    return _record(question, [m["title"] for m in kept], seconds=sum(times.values())) | {
        "times": times,
        "candidate_rank": all_rank,
        "answer_score": ranked[all_rank - 1][1] if all_rank else None,
        "top_score": ranked[0][1] if ranked else None,
        "not_applied": not_applied,
    }


def run_all(questions: list[Question], call: Callable[[Question], dict]) -> list[dict]:
    """여러 질문을 함께 잰다. 모델 오류가 난 질문만 두 번까지 다시 잰다."""

    def one(question: Question) -> dict:
        for wait in (5, 15):
            try:
                return call(question)
            except llm.ModelError:
                time.sleep(wait)
        return call(question)

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(one, questions))


def summarize(records: list[dict], before: list[dict] | None = None) -> dict:
    """맞힌 수, 신뢰구간, 앞 단계와의 차이, 시간."""
    total = sum(r["has_answer"] for r in records)
    empty = [not r["titles"] for r in records if not r["has_answer"]]
    hits = sum(hits_at(records))
    seconds = [r["seconds"] for r in records]
    result = {
        "answerable": total,
        "top1": sum(hits_at(records, 1)),
        "top3": sum(hits_at(records, 3)),
        "top5": hits,
        "top5_range": [round(value, 3) for value in wilson(hits, total)],
        "no_answer": len(empty),
        "empty": sum(empty),
        "seconds_mean": round(sum(seconds) / len(seconds), 2),
        "seconds_median": round(median(seconds), 2),
        "seconds_max": round(max(seconds), 2),
        "not_applied": sum(r.get("not_applied", 0) for r in records),
    }
    if before is not None:
        result["change"] = compare_hits(hits_at(before), hits_at(records))
    return result


def tune() -> dict:
    """조정용 질문으로 질문 바꾸는 방법과 후보 수를 모두 짝지어 잰다. 점수 기준은 적용하지 않는다."""
    questions = load_questions("조정용")
    runs = {}
    for mode in get_args(search.QueryMode):
        for count in CANDIDATE_COUNTS:
            records = run_all(
                questions,
                lambda q: run_search(q, mode=mode, candidates=count, use_rerank=True),
            )
            in_candidates = sum(r["candidate_rank"] is not None for r in records)
            runs[f"{mode}/{count}"] = {
                "summary": summarize(records) | {"in_candidates": in_candidates},
                "records": records,
            }
    return runs


def measure(rewrite_mode: search.QueryMode) -> dict:
    """측정용 질문으로 단계를 하나씩 더하며 잰다. 마지막은 서비스가 쓰는 설정이다.

    rewrite_mode는 비교표의 "질문 바꾸기" 단계에서 잴 방법이다.
    """
    questions = load_questions("측정용")
    final = {
        "mode": search.QUERY_MODE,
        "candidates": search.CANDIDATES,
        "use_rerank": True,
        "min_score": search.MIN_RERANK_SCORE,
    }
    stages: list[tuple[str, Callable[[Question], dict]]] = [
        ("RAG 없음", ask_without_rag),
        ("벡터 검색만", lambda q: run_search(q, use_size=False)),
        ("+ 규모 필터", run_search),
        (f"+ 질문 바꾸기({rewrite_mode})", lambda q: run_search(q, mode=rewrite_mode)),
        ("+ 재정렬(서비스 설정)", lambda q: run_search(q, **final)),
    ]
    runs, before = {}, None
    for name, call in stages:
        records = run_all(questions, call)
        runs[name] = {"summary": summarize(records, before), "records": records}
        before = records
    by_size = {
        size: run_all(
            [Question(q.number, q.text, size, q.answers) for q in questions],
            lambda q: run_search(q, **final),
        )
        for size in SIZE_TO_EMPLOYEES
    }
    return {
        "settings": final,
        "stages": runs,
        "sizes": {
            size: {"not_applied": sum(r["not_applied"] for r in rows), "top5": sum(hits_at(rows))}
            for size, rows in by_size.items()
        },
    }


def main(kind: str, target: str, rewrite_mode: str = "가상의 조문") -> int:
    # 측정용은 한 번만 재므로, 앞의 결과를 덮어쓰지 않는다.
    if Path(target).exists():
        print(f"이미 있는 결과는 덮어쓰지 않습니다: {target}")
        return 1
    started = time.strftime("%Y-%m-%d %H:%M")
    open_store()  # 여러 스레드가 동시에 처음 열면 충돌할 수 있어 먼저 한 번 연다
    try:
        result = tune() if kind == "조정" else measure(rewrite_mode)
    except llm.ModelError as error:
        print(error)
        return 1
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    content = {"started": started, "kind": kind, "result": result}
    Path(target).write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf-8")
    runs = result if kind == "조정" else result["stages"]
    for name, run in runs.items():
        print(name, json.dumps(run["summary"], ensure_ascii=False))
    if kind == "측정":
        print("규모별", json.dumps(result["sizes"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in ("조정", "측정"):
        sys.exit("사용법: uv run python -m rag.measure 조정|측정 결과.json [질문 바꾸는 방법]")
    sys.exit(main(*sys.argv[1:]))
