"""공유자료의 법령 원문을 항 단위 조각으로 나눈다. 글자는 고치지 않는다.

    uv run python -m rag.split 법령폴더 조각.json
"""

import json
import re
import sys
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from rag.scope import find_scope, is_known_law

ARTICLE = r"제\d+조(?:의\d+)?"
# 조문의 시작. 4대보험 파일은 조문 앞에 [법 이름]이 붙는다.
_START = re.compile(rf"^(?:\[(?P<law>[^\]\n]+)\] )?(?P<article>{ARTICLE})(?P<after>\(| 삭제)", re.M)
# 조문이 끝나는 곳: 다음 조문, 장과 절의 제목, 다음 법
_END = re.compile(rf"^(?:(?:\[[^\]\n]+\] )?{ARTICLE}(?:\(| 삭제)|제\d+(?:장|절|관)(?:의\d+)?\s|## )", re.M)
# 줄의 처음이나 조문 제목 바로 뒤의 ①만 항의 시작이다. 문장 안의 ①은 아니다.
_PARAGRAPH = re.compile(rf"(?:^|(?<=\) )|(?<=\)))[①-⑳]", re.M)

# 법제처 본문은 효력이 끝난 조문도 남겨 두고 이 표시만 단다.
# "이 조 제1호의 개정규정 중 …에 관한 부분"처럼 일부만 끝난 것은 해당하지 않는다.
_EXPIRY = re.compile(
    rf"\) (?P<parts>{ARTICLE}(?:제\d+항)?(?:, ?{ARTICLE}(?:제\d+항)?)*)의 개정규정은 [^\]]*?"
    r"(?P<y>\d{4})년 (?P<m>\d+)월 (?P<d>\d+)일까지 유효함\]"
)


def _expired(text: str) -> set[str]:
    """효력이 끝난 조나 항의 이름. 예: {"제16조"}, {"제53조제3항", "제53조제6항"}"""
    return {
        part
        for match in _EXPIRY.finditer(text)
        if date(int(match["y"]), int(match["m"]), int(match["d"])) < date.today()
        for part in re.split(", ?", match["parts"])
    }


def _split_paragraphs(text: str) -> list[tuple[int | None, str]]:
    """(항 번호, 글). 원문에서 빠진 항이 있으면 번호도 건너뛴다."""
    numbers, starts = [], []
    for match in _PARAGRAPH.finditer(text):
        number = ord(match[0]) - ord("①") + 1
        if not numbers or number > numbers[-1]:
            numbers.append(number)
            starts.append(match.start())
    if not starts:
        return [(None, text)]
    # 조문 제목은 첫 항에 함께 둔다.
    cuts = [0, *starts[1:], len(text)]
    return [(n, text[a:b].rstrip()) for n, a, b in zip(numbers, cuts, cuts[1:])]


def _date(text: str) -> str | None:
    match = re.search(r"시행일: (\d{4})\.\s*(\d+)\.\s*(\d+)", text)
    return f"{match[1]}-{int(match[2]):02}-{int(match[3]):02}" if match else None


def split_law(content: str) -> Iterator[dict]:
    """파일 하나를 조각으로 나눈다. 삭제됐거나 효력이 끝난 조문은 뺀다."""
    file_law = content.split("\n", 1)[0].removeprefix("#").strip()
    for match in _START.finditer(content):
        if match["after"] != "(":
            continue
        end = _END.search(content, match.end())
        start = match.start() if not match["law"] else match.start("article")
        text = content[start : end.start() if end else len(content)].rstrip()
        # 파일에 법이 여러 개면 가장 가까운 "## 법 이름" 아래의 시행일과 출처를 쓴다.
        header = content[max(content.rfind("\n## ", 0, match.start()), 0) : match.start()]
        law = match["law"] or file_law
        heading = re.match(rf"{ARTICLE}\(([^)]*)\)", text)
        url = re.search(r"출처: (\S+)", header)
        expired = _expired(text)
        for paragraph, part in _split_paragraphs(text):
            if {match["article"], f"{match['article']}제{paragraph}항"} & expired:
                continue
            if re.match(r"[①-⑳] ?삭제( <|$)", part):
                continue
            title = f"{law} {match['article']}" + (f"제{paragraph}항" if paragraph else "")
            yield {
                "id": title.replace(" ", "-"),
                "kind": "law",
                "title": title,
                "heading": heading[1] if heading else None,
                "text": part,
                "url": url[1] if url else None,
                "effective_date": _date(header),
                "min_employees": find_scope(law, match["article"], paragraph).min_employees,
                "page": None,
            }


def main(folder: str, target: str) -> int:
    chunks, skipped = [], []
    for path in sorted(Path(folder).glob("*.txt")):
        for chunk in split_law(path.read_text(encoding="utf-8")):
            law = chunk["title"].split(" 제")[0]
            if is_known_law(law):
                chunks.append(chunk)
            elif law not in skipped:
                skipped.append(law)
    if not chunks:
        print("나눌 법령이 없습니다")
        return 1
    if Path(target).exists():
        print(f"이미 있는 파일은 덮어쓰지 않습니다: {target}")
        return 1
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
    missing = sum(chunk["min_employees"] is None for chunk in chunks)
    print(f"조각 {len(chunks)}개, 그중 적용 규모를 비운 것 {missing}개")
    print(f"적용 규모를 확인하지 못해 뺀 법령: {', '.join(skipped) or '없음'}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("사용법: uv run python -m rag.split 법령폴더 조각.json")
    sys.exit(main(*sys.argv[1:]))
