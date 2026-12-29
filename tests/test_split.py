import json

from rag import split
from rag.split import split_law

LAW = """# 근로기준법
# 시행일: 2026.1.2.
# 출처: https://law.test/1

제1장 처음
제54조(쉬는 때) ① 첫째 항이다. 제2호의 ② 표시는 항이 아니다.
1. 하나
② 둘째 항이다.
③ 삭제 <2020. 1. 1.>
제2장 다음
제55조(쉬는 날) ①첫 항이다.
② 다음 항이다.
④ 셋째 항은 원문에서 빠졌다.
제56조 삭제 <2020. 1. 1.>
제57조(하나뿐) 항이 없다.
"""

INSURANCE = """# 4대보험 가입 기준 조문

## 고용보험법
시행일: 2026.3.4. / 법률
출처: https://law.test/2

[고용보험법] 제8조(범위) 모두에게 쓴다.

## 국민연금법
시행일: 2026.5.6. / 법률
출처: https://law.test/3

[국민연금법] 제6조(대상) 일하는 사람이다.
"""


def test_항마다_나누고_글자를_그대로_둔다():
    chunks = {chunk["title"]: chunk for chunk in split_law(LAW)}
    assert list(chunks) == [
        "근로기준법 제54조제1항",
        "근로기준법 제54조제2항",
        "근로기준법 제55조제1항",
        "근로기준법 제55조제2항",
        "근로기준법 제55조제4항",
        "근로기준법 제57조",
    ]
    first = chunks["근로기준법 제54조제1항"]
    assert first["text"] == (
        "제54조(쉬는 때) ① 첫째 항이다. 제2호의 ② 표시는 항이 아니다.\n1. 하나"
    )
    assert first["heading"] == "쉬는 때"
    assert first["url"] == "https://law.test/1"
    assert first["effective_date"] == "2026-01-02"
    assert chunks["근로기준법 제55조제1항"]["min_employees"] == 1
    assert chunks["근로기준법 제55조제2항"]["min_employees"] == 5
    assert all(chunk["text"] in LAW for chunk in chunks.values())


def test_한_파일에_법이_여러_개면_각자의_출처를_쓴다():
    chunks = list(split_law(INSURANCE))
    assert [(c["title"], c["url"], c["effective_date"]) for c in chunks] == [
        ("고용보험법 제8조", "https://law.test/2", "2026-03-04"),
        ("국민연금법 제6조", "https://law.test/3", "2026-05-06"),
    ]
    assert chunks[0]["text"] == "제8조(범위) 모두에게 쓴다."


def test_규모를_모르는_법은_빼고_있는_파일은_덮어쓰지_않는다(tmp_path, capsys):
    (tmp_path / "a.txt").write_text(LAW, encoding="utf-8")
    (tmp_path / "b.txt").write_text(LAW.replace("근로기준법", "모르는 법"), encoding="utf-8")
    target = tmp_path / "조각.json"
    assert split.main(str(tmp_path), str(target)) == 0
    assert len(json.loads(target.read_text(encoding="utf-8"))) == 6
    assert "모르는 법" in capsys.readouterr().out
    assert split.main(str(tmp_path), str(target)) == 1


EXPIRED = """# 근로기준법
# 시행일: 2026.12.10.

제16조(계약기간) 기간은 1년을 초과하지 못한다.
[법률 제8372호(2007. 4. 11.) 제16조의 개정규정은 같은 법 부칙 제3조의 규정에 의하여 2007년 6월 30일까지 유효함]
제53조(연장 근로의 제한) ① 첫째
② 둘째
③ 셋째
⑥ 여섯째
⑦ 일곱째
[법률 제15513호(2018. 3. 20.) 제53조제3항, 제53조제6항의 개정규정은 같은 법 부칙 제2조의 규정에 의하여 {year}년 12월 31일까지 유효함]
제54조(휴게) 일부만 끝난 조문
[대통령령 제31584호(2021. 3. 30.) 부칙 제2조의 규정에 의하여 이 조 제1호의 개정규정 중 법 제53조제3항에 관한 부분은 2022년 12월 31일까지 유효함]
"""


def test_효력이_끝난_조와_항만_뺀다():
    titles = [c["title"].removeprefix("근로기준법 ") for c in split_law(EXPIRED.format(year=2022))]
    assert titles == ["제53조제1항", "제53조제2항", "제53조제7항", "제54조"]


def test_아직_효력이_있는_조문은_남긴다():
    titles = [c["title"] for c in split_law(EXPIRED.format(year=2999))]
    assert "근로기준법 제53조제3항" in titles and "근로기준법 제53조제6항" in titles
