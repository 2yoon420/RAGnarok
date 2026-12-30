import json
import logging
import traceback

import httpx2
import pytest
import requests
from openai import OpenAI
from pydantic import BaseModel

from rag import llm

KEY = "secret-key"
URL = "https://secret-host.test/v1"
DOCUMENT = "문서에만 있는 문장"


class Answer(BaseModel):
    pay: int


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """실제 .env를 읽지 않고, 실제 네트워크로도 나가지 않게 한다."""
    monkeypatch.setattr(llm, "load_dotenv", lambda *args: None)
    for name in llm.TRACING_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    for task in llm.TASK_NAMES:
        monkeypatch.setenv(f"{task}_BASE_URL", URL)
        monkeypatch.setenv(f"{task}_API_KEY", KEY)
        monkeypatch.setenv(f"{task}_MODEL", f"model-{task}")
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("가짜 응답이 없음"))


@pytest.fixture
def server(monkeypatch):
    """openai 요청에 순서대로 답하는 가짜 서버. 받은 요청을 돌려준다."""

    def start(*replies):
        received = []
        waiting = list(replies)

        def handle(request):
            received.append(json.loads(request.content))
            reply = waiting.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        monkeypatch.setattr(
            llm,
            "_client",
            lambda config, timeout, retries: OpenAI(
                base_url=config.base_url,
                api_key=config.api_key,
                max_retries=0,
                http_client=httpx2.Client(transport=httpx2.MockTransport(handle)),
            ),
        )
        return received

    return start


def chat(content, finish_reason="stop"):
    message = {"role": "assistant", "content": content}
    choice = {"index": 0, "message": message, "finish_reason": finish_reason}
    body = {"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [choice]}
    return httpx2.Response(200, json=body)


def ask():
    return llm.ask_json("LLM", "규칙", DOCUMENT, Answer)


def assert_no_leak(error: BaseException):
    """메시지와, 따라붙은 원인 예외까지 모두 본다."""
    text = "".join(traceback.format_exception(error, chain=True)) + repr(error)
    assert error.__cause__ is None and error.__context__ is None
    for secret in (DOCUMENT, KEY, URL):
        assert secret not in str(error)
        assert secret not in repr(error)
    assert KEY not in text and URL not in text


# 설정


def test_작업마다_설정을_따로_읽는다(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://other.test/v1/")
    assert llm.load_config("LLM").base_url == "https://other.test/v1"
    assert llm.load_config("EXTRACT").base_url == URL
    assert llm.load_config("EXTRACT").model == "model-EXTRACT"


def test_설정을_출력해도_주소와_키가_나오지_않는다():
    text = repr(llm.load_config("LLM"))
    assert KEY not in text and URL not in text


def test_빠진_변수는_이름만_알려_준다(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", " ")
    monkeypatch.delenv("LLM_MODEL")
    with pytest.raises(llm.ModelConfigError) as error:
        llm.load_config("LLM")
    assert "LLM_BASE_URL, LLM_MODEL" in str(error.value)
    assert "LLM_API_KEY" not in str(error.value)
    assert_no_leak(error.value)


@pytest.mark.parametrize("name", llm.TRACING_VARIABLES)
def test_외부_추적이_켜져_있으면_모델을_부르기_전에_멈춘다(monkeypatch, server, name):
    received = server(chat('{"pay": 1}'))
    monkeypatch.setenv(name, "true")
    with pytest.raises(llm.ModelConfigError, match=name):
        ask()
    assert received == []


def test_외부_추적을_false로_적으면_그대로_진행한다(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    llm.load_config("LLM")


# JSON 답 받기


def test_정상_답은_한_번에_받는다(server):
    received = server(chat('{"pay": 250}'))
    assert ask() == Answer(pay=250)
    assert len(received) == 1
    assert received[0]["temperature"] == 0
    assert received[0]["model"] == "model-LLM"
    assert received[0]["response_format"]["type"] == "json_schema"


def test_형식을_프롬프트에도_적는다(server):
    received = server(chat('{"pay": 250}'))
    ask()
    system = received[0]["messages"][0]["content"]
    assert system.startswith("규칙")
    assert '"pay"' in system


@pytest.mark.parametrize(
    "bad",
    [chat("JSON이 아님"), chat('{"pay": "많이"}'), chat(None), chat('{"pay": 2', "length")],
    ids=["JSON 아님", "값이 다름", "빈 답", "잘림"],
)
def test_형식이_틀리면_한_번_다시_요청해_성공한다(server, bad):
    received = server(bad, chat('{"pay": 250}'))
    assert ask() == Answer(pay=250)
    assert len(received) == 2


def test_잘린_답은_JSON이_맞아도_쓰지_않는다(server):
    server(chat('{"pay": 2}', "length"), chat('{"pay": 250}'))
    assert ask() == Answer(pay=250)


def test_두_번_모두_틀리면_형식_오류이고_세_번째는_요청하지_않는다(server):
    received = server(chat(DOCUMENT), chat(json.dumps({"pay": DOCUMENT})), chat('{"pay": 1}'))
    with pytest.raises(llm.ModelFormatError) as error:
        ask()
    assert len(received) == 2
    assert_no_leak(error.value)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (httpx2.ConnectError(DOCUMENT), "연결할 수 없음"),
        (httpx2.ReadTimeout(DOCUMENT), "제한 시간"),
        (httpx2.Response(401, json={"error": {"message": DOCUMENT}}), "HTTP 401"),
        (httpx2.Response(400, json={"error": {"message": DOCUMENT}}), "HTTP 400"),
        (httpx2.Response(503, text=DOCUMENT), "HTTP 503"),
    ],
)
def test_연결_실패는_형식_오류와_다른_오류이고_다시_묻지_않는다(server, reply, reason):
    received = server(reply)
    with pytest.raises(llm.ModelConnectionError, match=reason) as error:
        ask()
    assert not isinstance(error.value, llm.ModelFormatError)
    assert len(received) == 1
    assert_no_leak(error.value)


def test_디버그_로그를_켜도_문서와_키가_남지_않는다(server, caplog):
    caplog.set_level(logging.DEBUG)
    server(chat("JSON이 아님"), chat('{"pay": 250}'))
    ask()
    assert DOCUMENT not in caplog.text
    assert KEY not in caplog.text


# 재정렬


def fake_post(monkeypatch, status=200, body=None, error=None):
    def post(url, **kwargs):
        if error:
            raise error
        response = requests.Response()
        response.status_code = status
        response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests, "post", post)


def test_재정렬은_점수가_높은_순서로_돌려준다(monkeypatch):
    rows = [{"index": 0, "relevance_score": 0.1}, {"index": 1, "relevance_score": 0.9}]
    fake_post(monkeypatch, body={"results": rows})
    assert llm.rerank("질문", ["가", "나"]) == [(1, 0.9), (0, 0.1)]


@pytest.mark.parametrize(
    "body", [b"<html>", {"other": 1}, {"results": [{"index": 0, "relevance_score": 0.1}]}]
)
def test_재정렬_응답이_이상하면_형식_오류다(monkeypatch, body):
    fake_post(monkeypatch, body=body)
    with pytest.raises(llm.ModelFormatError) as error:
        llm.rerank(DOCUMENT, ["가", "나"])
    assert_no_leak(error.value)


@pytest.mark.parametrize(
    "failure", [{"error": requests.ConnectionError(URL)}, {"error": requests.Timeout(URL)}, {"status": 401}]
)
def test_재정렬_연결_실패(monkeypatch, failure):
    fake_post(monkeypatch, **failure)
    with pytest.raises(llm.ModelConnectionError) as error:
        llm.rerank(DOCUMENT, ["가"])
    assert_no_leak(error.value)


# check_models


def embedding():
    row = {"object": "embedding", "index": 0, "embedding": [0.1]}
    usage = {"prompt_tokens": 1, "total_tokens": 1}
    return httpx2.Response(
        200, json={"object": "list", "model": "m", "data": [row], "usage": usage}
    )


def test_네_모델의_상태를_각각_알려_주고_주소와_키는_없다(monkeypatch, server):
    server(chat("네"), embedding(), httpx2.Response(401, json={}))
    fake_post(monkeypatch, body={"results": [{"index": 0, "relevance_score": 0.5}]})
    result = llm.check_models()
    assert [row["connected"] for row in result] == [True, True, True, False]
    assert "HTTP 401" in result[3]["reason"]
    assert result[0]["model"] == "model-EXTRACT"
    text = json.dumps(result, ensure_ascii=False)
    assert KEY not in text and URL not in text


def test_재정렬_주소가_비면_건너뛴다고_알린다(monkeypatch, server):
    monkeypatch.setenv("RERANK_BASE_URL", "")
    server(chat("네"), embedding(), chat("네"))
    result = llm.check_models()
    assert [row["connected"] for row in result] == [True, True, False, True]
    assert "건너뜁니다" in result[2]["reason"]


# 추론


def test_120b에_추론을_켜면_형식을_프롬프트로만_요청한다(server):
    received = server(chat('답이다.\n```json\n{"pay": 7}\n```'))
    assert llm.ask_json("LLM", "규칙", DOCUMENT, Answer, think=True).pay == 7
    assert "response_format" not in received[0]
    assert '"pay"' in received[0]["messages"][0]["content"]


@pytest.mark.parametrize("think", [False, True])
def test_30b는_형식을_강제한_채_추론을_켜고_끈다(server, think):
    received = server(chat('{"pay": 7}'))
    llm.ask_json("EXTRACT", "규칙", DOCUMENT, Answer, think=think)
    assert received[0]["chat_template_kwargs"] == {"enable_thinking": think}
    assert "response_format" in received[0]
