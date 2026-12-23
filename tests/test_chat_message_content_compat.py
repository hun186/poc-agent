from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from api.main import app
from api.routers import chat
from api.routers.chat_support import ChatPayload
from api.services.sessions import ChatMessage
from api.services.turn_execution import AgentTurnResult
from tests.security_test_utils import bearer


def test_chat_message_normalizes_plain_none_and_omitted_content():
    assert ChatMessage(role="user", content="一般文字").content == "一般文字"
    assert ChatMessage(role="assistant", content=None).content == ""
    assert ChatMessage(role="assistant").content == ""


def test_chat_message_extracts_text_parts_from_list():
    msg = ChatMessage(
        role="user",
        content=[
            {"type": "text", "text": "第一段"},
            {"type": "image_url", "image_url": {"url": "https://example.invalid/img.png"}},
            {"type": "input_text", "text": "第二段"},
            {"type": "output_text", "text": "第三段"},
            {"text": "無type文字"},
            {"type": "text", "text": ""},
        ],
    )
    assert msg.content == "第一段\n第二段\n第三段\n無type文字"


def test_chat_message_joins_list_of_strings():
    msg = ChatMessage(role="user", content=["第一行", "", "第二行"])
    assert msg.content == "第一行\n第二行"


@pytest.mark.parametrize("bad_content", [123, {"type": "text", "text": "x"}, [123]])
def test_chat_message_rejects_invalid_content_types(bad_content):
    with pytest.raises(ValidationError):
        ChatPayload(messages=[{"role": "user", "content": bad_content}])


def test_chat_completions_accepts_none_and_multimodal_list_content(monkeypatch, tmp_path):
    captured = {}

    def fake_execute_agent_turn(**kwargs):
        captured["messages"] = [(m.role, m.content) for m in kwargs["payload"].messages]
        return AgentTurnResult(
            session_id="chat-session",
            turn_id="chat-turn",
            request_id="chat-turn",
            user_message="第一段\n第二段",
            output={"mode": "SRA_REPORT", "answer": "回答", "citations": []},
            trace={"timing": {}},
        )

    monkeypatch.setattr(chat, "execute_agent_turn", fake_execute_agent_turn)
    monkeypatch.setattr(chat, "save_session_and_memory", lambda **kwargs: None)
    monkeypatch.setattr(chat.API_STORE, "save_all_throttled", lambda **kwargs: None)
    monkeypatch.setattr(chat, "save_trace", lambda trace: None)

    headers = {**bearer(monkeypatch, tmp_path, ["model:invoke"]), "X-Session-Id": "chat-session"}
    client = TestClient(app)

    response = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "messages": [
                {"role": "system", "content": "系統提示"},
                {"role": "assistant", "content": None},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "第一段"},
                        {"type": "image_url", "image_url": {"url": "https://example.invalid/img.png"}},
                        {"type": "input_text", "text": "第二段"},
                    ],
                },
            ]
        },
    )

    assert response.status_code == 200
    assert captured["messages"] == [
        ("system", "系統提示"),
        ("assistant", ""),
        ("user", "第一段\n第二段"),
    ]

    invalid_response = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"messages": [{"role": "user", "content": 123}]},
    )
    assert invalid_response.status_code == 422
