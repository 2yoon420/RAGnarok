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
