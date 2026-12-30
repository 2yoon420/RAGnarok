"""이후윤의 함수를 받기 전까지 쓰는 예시 응답. 넣은 글을 실제로 분석하지 않는다."""
import json
from pathlib import Path

SAMPLES = Path(__file__).parent / "samples"
ANSWER_WARNING = "예시 답변입니다. 질문과 문서를 실제로 분석한 답이 아닙니다."
RESUME_WARNING = "예시 결과입니다. 입력한 공고와 자기소개서를 비교한 결과가 아닙니다."


def answer_question(question: str, posting: str, contract: str, company_size: str, history: list[dict]) -> dict:
    """질문에 든 낱말에 따라 근거 없음, 계약서 근거, 법령 근거의 예시를 돌려준다. 앞 대화는 보지 않는다."""
    if any(word in question for word in ("내년", "합격", "올려")):
        answer, sources = None, []
    elif "계약서" in question:
        lines = [line for line in contract.splitlines() if line.strip()]
        answer = "(예시) 계약서에서 찾은 내용으로 답하는 자리예요."
        sources = [{"kind": "contract", "title": "근로계약서", "text": lines[min(1, len(lines) - 1)]}]
    else:
        answer = "(예시) 법령을 근거로 쉽게 설명하는 자리예요."
        sources = [{"kind": "law", "title": "(예시) 법령 이름과 조문", "text": "(예시) 저장된 법령 원문이 들어갈 자리예요."}]
    return {"answer": answer, "sources": sources, "warning": ANSWER_WARNING, "example": True}


def compare_resume(posting: str, resume: str) -> dict:
    """GET /api/sample의 공고와 자소서를 비교한 모습의 예시를 돌려준다."""
    items = json.loads((SAMPLES / "resume_items.json").read_text(encoding="utf-8"))
    return {"items": items, "warning": RESUME_WARNING, "example": True}
