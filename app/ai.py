"""서버가 부르는 AI 함수를 모아 둔 곳. 예시를 실제 함수로 바꿀 때 이 파일만 고친다.

- compare_contract: 이후윤의 함수. 지금은 이후윤의 예시 결과가 나오고, 완성되면 고치지 않아도 실제 결과로 바뀐다.
- answer_question, compare_resume: 아직 없어 app/fake_ai.py의 예시를 쓴다.
  받으면 아래 import의 fake_ai를 실제 파일로 바꾼다.
"""
from app.fake_ai import answer_question, compare_resume
from rag import compare as rag_compare
from rag.compare import compare_contract

__all__ = ["answer_question", "compare_contract", "compare_resume", "is_example"]


def is_example(warning: str | None) -> bool:
    """이후윤의 비교 함수가 돌려준 결과가 예시인지 안내 문장으로 알아낸다."""
    # 실제 비교로 바뀌면서 EXAMPLE_WARNING이 없어져도 서버가 멈추지 않게 한다
    text = getattr(rag_compare, "EXAMPLE_WARNING", None)
    return bool(text and warning and text in warning)
