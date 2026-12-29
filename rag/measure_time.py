"""개발용 4쌍으로 비교에 걸리는 시간을 잰다. 문서 내용과 모델의 답은 남기지 않는다.

    uv run python -m rag.measure_time 가상문서폴더의_위 1 결과1.json   (두 시간대 중 첫 번째)
    uv run python -m rag.measure_time 가상문서폴더의_위 2 결과2.json   (다른 시간대에)
    uv run python -m rag.measure_time 요약 결과1.json 결과2.json
"""

import csv
import json
import os
import platform
import sys
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from statistics import median

from rag import compare, llm
from rag.index import open_store

# 시험용 11쌍은 열지 않는다. 두 번을 합치면 4쌍을 3번씩 돌린다.
ORDERS = {"1": ("01", "04", "09", "11", "01", "04"), "2": ("09", "11", "01", "04", "09", "11")}
STAGES = {"_extract_both": "조건 뽑기", "_decide": "상태 정하기", "_find_all_laws": "법령 찾기"}


def load_pair(folder: Path, number: str) -> tuple[str, str, str]:
    """(공고, 계약서, 회사 규모). 개발용이 아니면 열지 않는다."""
    if number not in ORDERS["1"]:
        raise ValueError("개발용 01, 04, 09, 11번만 쓸 수 있습니다")
    with (folder / "정답표.csv").open(encoding="utf-8-sig", newline="") as file:
        size = next(r["회사 규모"] for r in csv.DictReader(file) if r["문서"].zfill(2) == number)
    names = {unicodedata.normalize("NFC", p.name): p for p in (folder / "가상문서").iterdir()}
    posting, contract = (
        names[f"{number}_{kind}.txt"].read_text(encoding="utf-8") for kind in ("공고", "계약서")
    )
    return posting, contract, size


@contextmanager
def watch() -> Iterator[tuple[dict, Counter]]:
    """단계별 시간과 모델을 부른 횟수를 센다. 끝나면 원래 함수로 되돌린다."""
    times: dict[str, float] = {}
    calls: Counter = Counter()
    lock = threading.Lock()
    originals = [(compare, name, getattr(compare, name)) for name in STAGES]
    originals += [(llm, name, getattr(llm, name)) for name in ("ask_json", "call_openai")]

    def timed(name: str, call: Callable) -> Callable:
        def run(*args, **kwargs):
            started = time.perf_counter()
            try:
                return call(*args, **kwargs)
            finally:
                times[STAGES[name]] = time.perf_counter() - started

        return run

    def counted(name: str, call: Callable) -> Callable:
        def run(task, *args, **kwargs):
            if task in ("EXTRACT", "LLM"):
                with lock:
                    calls[name] += 1
            return call(task, *args, **kwargs)

        return run

    try:
        for module, name, call in originals:
            wrap = timed if module is compare else counted
            setattr(module, name, wrap(name, call))
        yield times, calls
    finally:
        for module, name, call in originals:
            setattr(module, name, call)


def run_once(number: str, pair: tuple[str, str, str]) -> dict:
    """한 쌍을 비교한다. 상태, 시간, 실패한 이유만 돌려준다."""
    error, result = None, None
    with watch() as (times, calls):
        started = time.perf_counter()
        try:
            result = compare.compare_contract(*pair)
        except llm.ModelError as problem:
            error = str(problem)
        total = time.perf_counter() - started
    stages = {name: round(times.get(name, 0.0), 2) for name in STAGES.values()}
    if result:
        stages["설명 쓰기"] = round(max(0.0, total - sum(times.values())), 2)
    return {
        "number": number,
        "seconds": round(total, 2),
        "stages": stages,
        # 형식이 맞으면 ask_json 한 번에 모델도 한 번만 부른다.
        "format_retries": calls["call_openai"] - calls["ask_json"],
        "statuses": {i["category"]: i["status"] for i in result["items"]} if result else None,
        "warning": result["warning"] if result else None,
        "error": error,
    }


def measure_slot(folder: Path, slot: str) -> dict:
    """한 시간대에 6번 잰다. 준비 운동이 섞이지 않도록 앞에 한 번 더 돌리고 따로 적는다."""
    pairs = {number: load_pair(folder, number) for number in set(ORDERS[slot])}
    open_store()
    order = ORDERS[slot]
    started = time.strftime("%Y-%m-%d %H:%M")
    first = run_once(order[0], pairs[order[0]])
    runs = [run_once(number, pairs[number]) for number in order]
    return {
        "started": started,
        "place": f"{platform.system()} {platform.machine()}",
        "models": {task: os.environ.get(f"{task}_MODEL") for task in llm.TASK_NAMES},
        "first": first,
        "runs": runs,
    }


def summarize(slots: list[dict]) -> dict:
    """전체와 단계별 시간의 중앙값과 최대, 성공 횟수, 상태가 바뀐 항목."""
    runs = [run for slot in slots for run in slot["runs"]]
    done = [run for run in runs if run["error"] is None]
    if not done:
        raise ValueError("성공한 실행이 없습니다")

    def spread(values: list[float]) -> dict:
        return {"median": round(median(values), 1), "max": round(max(values), 1)}

    changed = []
    for number in sorted({run["number"] for run in done}):
        seen = [run["statuses"] for run in done if run["number"] == number]
        categories = sorted({category for statuses in seen for category in statuses})
        changed += [
            f"{number} {category}"
            for category in categories
            if len({statuses.get(category) for statuses in seen}) > 1
        ]
    return {
        "started": [slot["started"] for slot in slots],
        "runs": len(runs),
        "succeeded": len(done),
        "within_60": sum(run["seconds"] <= 60 for run in done),
        "total": spread([run["seconds"] for run in done]),
        "first": [slot["first"]["seconds"] for slot in slots],
        "stages": {name: spread([r["stages"][name] for r in done]) for name in done[0]["stages"]},
        "format_retries": sum(run["format_retries"] for run in runs),
        "problems": [r["error"] or r["warning"] for r in runs if r["error"] or r["warning"]],
        "changed": changed,
    }


def main(*arguments: str) -> int:
    if arguments[0] == "요약":
        slots = [json.loads(Path(name).read_text(encoding="utf-8")) for name in arguments[1:]]
        print(json.dumps(summarize(slots), ensure_ascii=False, indent=1))
        return 0
    folder, slot, target = arguments
    if Path(target).exists():
        print(f"이미 있는 결과는 덮어쓰지 않습니다: {target}")
        return 1
    result = measure_slot(Path(folder), slot)
    Path(target).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summarize([result]), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    usable = len(sys.argv) > 2 and (
        sys.argv[1] == "요약" or (len(sys.argv) == 4 and sys.argv[2] in ORDERS)
    )
    if not usable:
        sys.exit("사용법: uv run python -m rag.measure_time 폴더 1|2 결과.json")
    sys.exit(main(*sys.argv[1:]))
