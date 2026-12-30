"""법령의 적용 규모: 이 조항 전체가 적용되는 최소 상시 근로자 수.

근로기준법과 기간제법은 시행령 별표 1에 적힌 조항만 4명 이하 회사에 적용된다.
한 항 안에서 일부만 4명 이하에 적용되면, 적용되지 않는 내용을 보여 주지 않도록 5로 둔다.
확인하지 못한 것은 None이고, 검색에서 빠진다.
"""

import re
from dataclasses import dataclass

LABOR = "근로기준법"
FIXED_TERM = "기간제법"
RETIREMENT = "근로자퇴직급여 보장법"
EQUALITY = "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률"
MINIMUM_WAGE = "최저임금법"
HIRING = "채용절차법"
LABOR_DECREE = "근로기준법 시행령"
RETIREMENT_DECREE = "근로자퇴직급여 보장법 시행령"
MINIMUM_WAGE_DECREE = "최저임금법 시행령"
EQUALITY_DECREE = "남녀고용평등과 일ㆍ가정 양립 지원에 관한 법률 시행령"
HIRING_DECREE = "채용절차의 공정화에 관한 법률 시행령"
FIXED_TERM_DECREE = "기간제 및 단시간근로자 보호 등에 관한 법률 시행령"
HOLIDAY_LAW = "공휴일에 관한 법률"
HOLIDAY_RULE = "관공서의 공휴일에 관한 규정"

# 시행령 별표 1의 "적용 법규정"을 글자 그대로 옮긴 것
ANNEXES = {
    LABOR: (  # 근로기준법 시행령 별표 1 <개정 2026. 12. 7.>
        "제1조부터 제13조까지의 규정",
        "제15조, 제17조, 제18조, 제19조제1항, 제20조부터 제22조까지의 규정, 제23조제2항, "
        "제26조, 제35조부터 제42조까지의 규정",
        "제43조부터 제45조까지의 규정, 제47조부터 제49조까지의 규정",
        "제54조, 제55조제1항, 제63조",
        "제64조, 제65조제1항·제3항(임산부와 18세 미만인 자로 한정한다), 제66조부터 제69조까지의 규정, "
        "제70조제2항·제3항, 제71조, 제72조, 제74조",
        "제76조",
        "제78조부터 제92조까지의 규정",
        "제101조, 제104조, 제106조",
        "제107조부터 제116조까지의 규정(제1장부터 제6장까지, 제8장, 제11장의 규정 중 상시 4명 이하 "
        "근로자를 사용하는 사업 또는 사업장에 적용되는 규정을 위반한 경우로 한정한다)",
    ),
    FIXED_TERM: (  # 기간제법 시행령 별표 1
        "제1조",
        "제2조",
        "제5조",
        "제7조",
        "제16조제4호",
        "제17조제1호·제2호(휴게에 관한 사항에 한정한다)·제3호·제4호(휴일에 관한 사항에 한정한다)·제5호",
        "제18조부터 제20조까지의 규정",
        "제21조",
        "제23조",
        "제24조제2항제2호",
        "제24조제3항부터 제6항까지의 규정",
    ),
}

# 법의 적용 범위 조항(제3조)이 정한 규모
WHOLE_LAW = {
    RETIREMENT: 1,
    EQUALITY: 1,
    MINIMUM_WAGE: 1,
    MINIMUM_WAGE_DECREE: 1,
    HIRING: 30,
    HIRING_DECREE: 30,
    # 4대보험은 근로자가 1명이라도 있으면 적용된다. 업종에 따른 예외는 조문 안에 적혀 있다.
    "고용보험법": 1,
    "고용보험법 시행령": 1,
    "산업재해보상보험법": 1,
    "산업재해보상보험법 시행령": 1,
    "국민연금법": 1,
    "국민연금법 시행령": 1,
    "국민건강보험법": 1,
    "국민건강보험법 시행령": 1,
}


@dataclass(frozen=True)
class Scope:
    min_employees: int | None
    note: str | None = None


_PARTLY = "4명 이하에는 일부 내용만 적용"
_UPPER_LIMIT = "작은 회사에만 적용되는 조항이라 최소 인원으로 나타낼 수 없음"

# 별표나 제3조만으로 정할 수 없는 조항. 항이 None이면 조 전체에 쓴다.
_EXCEPTIONS: dict[tuple[str, str, int | None], Scope] = {
    (LABOR, "제65조", 1): Scope(1, "임산부와 18세 미만인 자로 한정"),
    (LABOR, "제65조", 3): Scope(1, "임산부와 18세 미만인 자로 한정"),
    (LABOR, "제93조", None): Scope(10, "조문에 상시 10명 이상"),
    **{(LABOR, f"제{n}조", None): Scope(5, f"{_PARTLY}(적용되는 규정을 위반한 경우)") for n in range(107, 117)},
    (FIXED_TERM, "제16조", None): Scope(5, f"{_PARTLY}(제4호)"),
    (FIXED_TERM, "제17조", None): Scope(5, f"{_PARTLY}(제1호~제5호, 제2호는 휴게, 제4호는 휴일만)"),
    (FIXED_TERM, "제24조", 2): Scope(5, f"{_PARTLY}(제2호)"),
    # 시행령은 근거가 되는 법 조항의 규모를 따른다. 근거를 확인하지 못한 조항은 비워 둔다.
    (LABOR_DECREE, "제8조", None): Scope(1, "법 제17조제1항"),
    (LABOR_DECREE, "제8조의2", None): Scope(1, "법 제17조제2항"),
    (LABOR_DECREE, "제30조", 1): Scope(1, "법 제55조제1항"),
    (LABOR_DECREE, "제30조", 2): Scope(5, "법 제55조제2항"),
    **{
        (LABOR_DECREE, article, None): Scope(employees, reason)
        for article, employees, reason in (
            ("제2조", 1, "법 제2조제1항제6호(평균임금)"),
            ("제6조", 1, "통상임금의 뜻. 법 제26조 등 모든 회사에 적용되는 조항에 쓰임"),
            ("제7조의2", 1, "법 제11조제3항. 규모를 판단하는 방법이라 규모로 거르지 않음"),
            ("제17조", 1, "법 제37조제1항"),
            ("제18조", 1, "법 제37조제3항"),
            ("제19조", 1, "법 제39조제1항"),
            ("제23조", 1, "법 제43조제2항"),
            ("제24조", 1, "법 제44조제2항"),
            ("제25조", 1, "법 제45조"),
            ("제26조", 5, "법 제46조제1항"),
            ("제27조", 1, "법 제48조제1항"),
            ("제27조의2", 1, "법 제48조제2항"),
            ("제31조", 5, "법 제58조제3항"),
            ("제33조", 5, "법 제60조제5항"),
            ("제34조", 1, "법 제63조제4호"),
            ("제35조", 1, "법 제64조제1항"),
            ("제43조", 1, "법 제74조제2항, 제3항"),
            ("제43조의2", 1, "법 제74조제7항"),
            ("제43조의3", 1, "법 제74조제9항"),
        )
    },
    # 나머지 조항은 비워 둔다. 작은 회사에만 적용되는 조항(제16조~제16조의21, 제19조)이 섞여 있다.
    (RETIREMENT_DECREE, "제2조", None): Scope(1, "법 제7조제2항"),
    (RETIREMENT_DECREE, "제3조", None): Scope(1, "법 제8조제2항"),
    (RETIREMENT_DECREE, "제3조의2", None): Scope(1, "법 제9조제2항"),
    (RETIREMENT_DECREE, "제14조", None): Scope(1, "법 제22조"),
    (FIXED_TERM_DECREE, "제3조", None): Scope(5, "법 제4조제1항"),
    **{
        (law, article, None): Scope(5, "근로기준법 제55조제2항, 같은 법 시행령 제30조제2항")
        for law in (HOLIDAY_LAW, HOLIDAY_RULE)
        for article in ("제2조", "제3조")
    },
    (RETIREMENT, "제18조의2", None): Scope(300, "조문에 상시 300명 이상"),
    (RETIREMENT, "제25조", None): Scope(None, f"{_UPPER_LIMIT}(10명 미만)"),
    (EQUALITY, "제17조의3", None): Scope(None, "회사 종류에 따라 300명 또는 500명 이상(시행령 제4조)"),
}


def _number(article: str) -> tuple[int, int]:
    """'제43조의2' → (43, 2)"""
    match = re.fullmatch(r"제(\d+)조(?:의(\d+))?", article)
    if not match:
        raise ValueError(f"조문 번호를 읽을 수 없습니다: {article}")
    return int(match[1]), int(match[2] or 0)


def _in_annex(law: str, article: str, paragraph: int | None) -> bool:
    number = _number(article)
    for line in ANNEXES[law]:
        line = re.sub(r"\([^)]*\)", "", line)
        for first, last in re.findall(r"제(\d+)조부터 제(\d+)조까지", line):
            # 제43조부터 제45조까지는 그 사이의 제43조의2, 제44조의2도 포함한다.
            if (int(first), 0) <= number <= (int(last), 0):
                return True
        line = re.sub(r"제\d+조부터 제\d+조까지", "", line)
        for found, detail in re.findall(r"제(\d+)조((?:[·]?제\d+[항호](?:부터 제\d+항까지)?)*)", line):
            if number != (int(found), 0):
                continue
            paragraphs = {int(n) for n in re.findall(r"제(\d+)항", detail)}
            for first, last in re.findall(r"제(\d+)항부터 제(\d+)항까지", detail):
                paragraphs |= set(range(int(first), int(last) + 1))
            if not detail or paragraph in paragraphs:
                return True
    return False


def find_scope(law: str, article: str, paragraph: int | None = None) -> Scope:
    """조항의 적용 규모. 항이 없는 조문은 paragraph를 비운다."""
    for key in ((law, article, paragraph), (law, article, None)):
        if key in _EXCEPTIONS:
            return _EXCEPTIONS[key]
    if law == RETIREMENT and _number(article)[0] == 23 and _number(article)[1]:
        return Scope(None, f"{_UPPER_LIMIT}(중소기업퇴직연금기금, 100명 미만)")
    if law == EQUALITY_DECREE and (9, 2) <= _number(article) <= (16, 11) and article != "제16조":
        return Scope(1, "휴가, 육아휴직, 가족돌봄에 관한 조항. 법 제3조")
    if law in ANNEXES:
        return Scope(1 if _in_annex(law, article, paragraph) else 5)
    return Scope(WHOLE_LAW.get(law))


def is_known_law(law: str) -> bool:
    """적용 규모를 확인한 법인가."""
    known = {*ANNEXES, *WHOLE_LAW, EQUALITY_DECREE, *(key[0] for key in _EXCEPTIONS)}
    return law in known


def scope_label(min_employees: int) -> str:
    return "모든 회사" if min_employees <= 1 else f"상시 {min_employees}명 이상"
