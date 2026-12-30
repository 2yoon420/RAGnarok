"""FastAPI 서버. 저장소 맨 위 폴더에서 `uv run uvicorn app.main:app --reload`로 켠다.

주소와 요청, 응답만 여기에 적고 실제 일은 app/service.py가 한다.
받은 문서와 질문은 파일, DB, 로그에 남기지 않는다.
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import service
from app.errors import add_error_handlers
from app.schemas import (AskRequest, AskResponse, CompareRequest, CompareResponse, ResumeRequest, ResumeResponse,
                         Sample)

FOLDER = Path(__file__).parent
SAMPLES = FOLDER / "samples"
STATIC = FOLDER / "static"

app = FastAPI(title="채용공고 비교 도우미 API")


@app.middleware("http")
async def no_stale_files(request, call_next):
    # 화면 파일을 고친 뒤 브라우저가 옛 파일을 보여 주지 않게 한다
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


add_error_handlers(app)


@app.get("/api/status")
def get_status() -> dict[str, str]:
    """서버가 켜져 있는지 알려 준다."""
    return {"status": "ok"}


@app.get("/api/sample")
def get_sample() -> Sample:
    """직접 지어낸 가상 공고, 계약서, 자기소개서를 준다."""
    return Sample.model_validate_json((SAMPLES / "sample.json").read_text(encoding="utf-8"))


@app.get("/api/example-result")
def get_example_result() -> CompareResponse:
    """발표 대비용. /api/sample의 공고와 계약서를 비교한 모습을 미리 만들어 둔 결과다."""
    return CompareResponse.model_validate_json((SAMPLES / "example_result.json").read_text(encoding="utf-8"))


@app.post("/api/compare")
async def compare(req: CompareRequest) -> CompareResponse:
    """공고와 근로계약서를 비교한다."""
    return await service.compare(req)


@app.post("/api/ask")
async def ask(req: AskRequest) -> AskResponse:
    """비교한 공고와 계약서에 대한 질문에 답한다. 앞 대화는 저장하지 않고 요청에 담긴 것만 본다."""
    return await service.ask(req)


@app.post("/api/compare-resume")
async def compare_resume(req: ResumeRequest) -> ResumeResponse:
    """공고와 자기소개서를 비교한다."""
    return await service.compare_resume(req)


# "/"는 모든 주소를 받으므로 API를 다 적은 뒤 맨 마지막에 연결한다
if STATIC.is_dir():
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
