"""서버가 부르는 AI 함수를 모아 둔 곳. 함수를 바꿀 때 이 파일만 고친다.

- compare_contract: 이후윤의 비교 함수. `.env`와 벡터 DB가 있어야 끝까지 동작한다.
- answer_question: 앞 대화를 이해한 뒤 강금강의 rag/ask.py로 답한다. `.env`와 벡터 DB가 모두 필요하다.
- compare_resume: 이후윤의 자소서 비교 함수. 법령을 찾지 않아 벡터 DB 없이 `.env`만 있으면 된다.
"""
from app.chat import answer_question
from rag.compare import SEARCH_FAILED_WARNING, compare_contract
from rag.index import IndexProblem
from rag.llm import ModelConfigError
from rag.resume import SKIPPED_WARNING, compare_resume

__all__ = ["SEARCH_FAILED_WARNING", "SKIPPED_WARNING", "IndexProblem", "ModelConfigError", "answer_question",
           "compare_contract", "compare_resume"]
