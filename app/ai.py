"""서버가 부르는 AI 함수를 모아 둔 곳. 예시를 실제 함수로 바꿀 때 이 파일만 고친다.

- compare_contract: 이후윤의 비교 함수. `.env`와 벡터 DB가 있어야 끝까지 동작한다.
- answer_question: 앞 대화를 이해한 뒤 강금강의 rag/ask.py로 답한다. `.env`와 벡터 DB가 모두 필요하다.
- compare_resume: 아직 없어 app/fake_ai.py의 예시를 쓴다.
"""
from app.chat import answer_question
from app.fake_ai import compare_resume
from rag.compare import SEARCH_FAILED_WARNING, compare_contract
from rag.index import IndexProblem
from rag.llm import ModelConfigError

__all__ = ["SEARCH_FAILED_WARNING", "IndexProblem", "ModelConfigError", "answer_question", "compare_contract",
           "compare_resume"]
