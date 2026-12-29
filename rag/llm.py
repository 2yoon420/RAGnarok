"""공용 API의 네 모델 연결. 주소, 키, 모델 이름은 .env에서만 읽는다.

입력한 문서가 새지 않도록 예외는 except 블록 밖에서 새로 만든다. 블록 안에서 만들면
요청 내용이 든 원래 예외가 __context__에 따라붙는다.
"""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeVar

import openai
import requests
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, ValidationError

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

Task = Literal["EXTRACT", "EMBEDDING", "RERANK", "LLM"]
TASK_NAMES: dict[str, str] = {
    "EXTRACT": "조건 추출",
    "EMBEDDING": "임베딩",
    "RERANK": "재정렬",
    "LLM": "비교와 설명",
}

# 처음 값이다. 응답 시간을 재 본 뒤 작업 5.5에서 다시 정한다.
TIMEOUT_SECONDS = 60
CHECK_TIMEOUT_SECONDS = 15
# openai의 기본값 2번이면 제한 시간의 3배까지 기다리므로 한 번만 다시 연결한다.
CONNECT_RETRIES = 1
# 추론 글도 이 안에 포함된다. 작으면 답이 비거나 잘린다.
MAX_TOKENS = 8000

TRACING_VARIABLES = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)

Answer = TypeVar("Answer", bound=BaseModel)


class ModelError(Exception):
    """모델을 쓰다가 생긴 오류. 메시지에 문서 내용, 주소, 키를 넣지 않는다."""


class ModelConfigError(ModelError):
    """.env 설정이 잘못됨."""


class ModelConnectionError(ModelError):
    """연결할 수 없거나 서버가 요청을 거절함."""


class ModelFormatError(ModelError):
    """연결은 됐지만 답의 형식이 틀림."""


@dataclass(frozen=True)
class ModelConfig:
    model: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)


def _require_tracing_off() -> None:
    """LangSmith로 문서가 나가지 않도록, 추적이 켜져 있으면 모델을 부르기 전에 멈춘다."""
    turned_on = [
        name
        for name in TRACING_VARIABLES
        if os.environ.get(name, "").strip().lower() not in ("", "false", "0")
    ]
    if turned_on:
        raise ModelConfigError(f"외부 추적을 꺼야 합니다. 지우거나 false로 바꾸세요: {', '.join(turned_on)}")


def load_config(task: Task) -> ModelConfig:
    """작업 하나의 설정을 읽는다. 빠진 변수는 이름만 알려 준다."""
    load_dotenv(ENV_FILE)
    _require_tracing_off()
    names = {key: f"{task}_{key}" for key in ("BASE_URL", "API_KEY", "MODEL")}
    values = {key: os.environ.get(name, "").strip() for key, name in names.items()}
    missing = [names[key] for key, value in values.items() if not value]
    if missing:
        raise ModelConfigError(f".env에 값이 없습니다: {', '.join(missing)}")
    return ModelConfig(
        model=values["MODEL"],
        base_url=values["BASE_URL"].rstrip("/"),
        api_key=values["API_KEY"],
    )


def rerank_enabled() -> bool:
    """재정렬 주소가 비어 있으면 오류가 아니라 건너뛰라는 뜻이다."""
    load_dotenv(ENV_FILE)
    return bool(os.environ.get("RERANK_BASE_URL", "").strip())


def _client(config: ModelConfig, timeout: float, retries: int) -> OpenAI:
    return OpenAI(
        base_url=config.base_url, api_key=config.api_key, timeout=timeout, max_retries=retries
    )


def _status_reason(status: int) -> str:
    reasons = {
        400: "요청을 처리할 수 없음",
        401: "키가 틀렸거나 만료됨",
        403: "권한이 없음",
        404: "주소나 모델 이름이 틀림",
        429: "요청이 너무 많음",
    }
    return f"{reasons.get(status, '서버 오류' if status >= 500 else '요청이 거절됨')} (HTTP {status})"


def call_openai(task: Task, call: Callable):
    """openai 호출의 실패를 문서 내용이 없는 오류로 바꾼다."""
    try:
        return call()
    except openai.APITimeoutError:
        reason = "제한 시간 초과"
    except openai.APIStatusError as error:
        reason = _status_reason(error.status_code)
    except openai.APIConnectionError:
        reason = "서버에 연결할 수 없음"
    except (openai.OpenAIError, ValueError):
        reason = None
    if reason is None:
        raise ModelFormatError(f"{TASK_NAMES[task]} 모델의 응답을 읽을 수 없습니다")
    raise ModelConnectionError(f"{TASK_NAMES[task]} 모델: {reason}")


def _only_json(text: str) -> str:
    """앞뒤에 붙은 말이나 코드 블록 표시를 뗀다."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else text


def ask_json(
    task: Literal["EXTRACT", "LLM"],
    system: str,
    user: str,
    schema: type[Answer],
    think: bool = False,
) -> Answer:
    """정해진 JSON으로 답을 받는다. 형식이 틀리면 한 번만 다시 요청한다.

    think를 켜면 답하기 전에 추론한다. gpt-oss-120b는 형식을 강제하면 추론을 건너뛰므로,
    이때는 형식을 프롬프트로만 요청하고 받은 답을 pydantic으로 확인한다.
    """
    config = load_config(task)
    client = _client(config, TIMEOUT_SECONDS, CONNECT_RETRIES)
    json_schema = schema.model_json_schema()
    # response_format만 쓰면 모델이 형식을 모른 채 답해 값이 깨진다(gpt-oss-120b에서 확인).
    # 그래서 프롬프트에도 같은 형식을 적는다.
    instruction = (
        f"{system}\n\n다음 JSON schema에 맞는 JSON 하나만 답한다. "
        f"다른 글이나 코드 블록 표시는 쓰지 않는다.\n{json.dumps(json_schema, ensure_ascii=False)}"
    )
    messages = [{"role": "system", "content": instruction}, {"role": "user", "content": user}]
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": "answer", "strict": True, "schema": json_schema},
    }
    options: dict = {"response_format": response_format}
    if task == "EXTRACT":
        options["extra_body"] = {"chat_template_kwargs": {"enable_thinking": think}}
    elif think:
        options = {}
    problem = ""
    for _ in range(2):
        # temperature가 0이면 같은 요청에 같은 답이 나오기 쉬워, 두 번째에는 틀린 점을 알려 준다.
        retry = (
            [{"role": "user", "content": f"앞의 답은 쓸 수 없었다({problem}). 정해진 JSON만 짧게 답하라."}]
            if problem
            else []
        )
        response = call_openai(
            task,
            lambda: client.chat.completions.create(
                model=config.model,
                messages=messages + retry,
                temperature=0,
                max_tokens=MAX_TOKENS,
                **options,
            ),
        )
        choices = getattr(response, "choices", None)
        if not choices:
            problem = "답이 없음"
        elif choices[0].finish_reason == "length":
            problem = "답이 길어서 잘림"
        else:
            try:
                return schema.model_validate_json(_only_json(choices[0].message.content or ""))
            except ValidationError:
                problem = "JSON 형식이 다름"
    raise ModelFormatError(f"{TASK_NAMES[task]} 모델의 답이 두 번 모두 형식에 맞지 않습니다: {problem}")


def rerank(
    query: str, documents: list[str], timeout: float = TIMEOUT_SECONDS
) -> list[tuple[int, float]]:
    """(문서 번호, 점수)를 점수가 높은 순서로 돌려준다."""
    config = load_config("RERANK")
    reason = None
    results = None
    try:
        response = requests.post(
            f"{config.base_url}/rerank",
            headers={"Authorization": f"Bearer {config.api_key}"},
            json={
                "model": config.model,
                "query": query,
                "documents": documents,
                "top_n": len(documents),
            },
            timeout=timeout,
        )
        if response.ok:
            results = [
                (int(row["index"]), float(row["relevance_score"]))
                for row in response.json()["results"]
            ]
        else:
            reason = _status_reason(response.status_code)
    except requests.JSONDecodeError:
        pass
    except requests.Timeout:
        reason = "제한 시간 초과"
    except requests.RequestException:
        reason = "서버에 연결할 수 없음"
    except (KeyError, TypeError, ValueError):
        pass
    if reason:
        raise ModelConnectionError(f"재정렬 모델: {reason}")
    if results is None or sorted(index for index, _ in results) != list(range(len(documents))):
        raise ModelFormatError("재정렬 모델의 응답을 읽을 수 없습니다")
    return sorted(results, key=lambda row: row[1], reverse=True)


def _check(task: Task) -> None:
    """모델을 짧은 글로 한 번 부른다. 실패하면 ModelError."""
    if task == "RERANK":
        rerank("연결 시험", ["연결 시험"], CHECK_TIMEOUT_SECONDS)
        return
    config = load_config(task)
    client = _client(config, CHECK_TIMEOUT_SECONDS, 0)
    if task == "EMBEDDING":
        response = call_openai(
            task, lambda: client.embeddings.create(model=config.model, input=["연결 시험"])
        )
        answered = bool(getattr(response, "data", None))
    else:
        response = call_openai(
            task,
            lambda: client.chat.completions.create(
                model=config.model,
                messages=[{"role": "user", "content": "연결 시험"}],
                temperature=0,
                max_tokens=5,
            ),
        )
        answered = bool(getattr(response, "choices", None))
    if not answered:
        raise ModelFormatError(f"{TASK_NAMES[task]} 모델의 응답을 읽을 수 없습니다")


def check_models() -> list[dict]:
    """네 모델의 연결 상태. 주소와 키는 넣지 않는다."""
    results = []
    for task, name in TASK_NAMES.items():
        started = time.perf_counter()
        reason = None
        if task == "RERANK" and not rerank_enabled():
            reason = "주소가 비어 있어 재정렬을 건너뜁니다"
        else:
            try:
                _check(task)
            except ModelError as error:
                reason = str(error)
        results.append(
            {
                "task": name,
                "model": os.environ.get(f"{task}_MODEL", "").strip() or None,
                "connected": reason is None,
                "seconds": round(time.perf_counter() - started, 2),
                "reason": reason,
            }
        )
    return results


if __name__ == "__main__":
    for row in check_models():
        state = "연결됨" if row["connected"] else f"안 됨 - {row['reason']}"
        print(f"{row['task']} ({row['model']}): {state}, {row['seconds']}초")
