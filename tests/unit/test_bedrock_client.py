from typing import Any

from vehibot.application.ports.conversation import (
    ChatMessage,
    TextPart,
    ToolResult,
    ToolSpec,
    ToolUse,
)
from vehibot.infrastructure.bedrock.client import DEFAULT_MODEL_ID, BedrockLlmClient


class FakeRuntime:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.requests: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        return self.response


SPEC = ToolSpec("listar_vehiculos", "Lista", {"type": "object", "properties": {}})


def test_request_shape_for_converse() -> None:
    runtime = FakeRuntime(
        {
            "output": {"message": {"content": [{"text": "hola"}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 5, "outputTokens": 2},
        }
    )
    messages = [
        ChatMessage.user_text("¿mis autos?"),
        ChatMessage("assistant", (ToolUse("t1", "listar_vehiculos", {}),)),
        ChatMessage("user", (ToolResult("t1", {"error": "x"}, is_error=True),)),
    ]
    reply = BedrockLlmClient(runtime).converse("sistema", messages, [SPEC])

    req = runtime.requests[0]
    assert req["modelId"] == DEFAULT_MODEL_ID
    assert req["system"] == [{"text": "sistema"}]
    assert req["inferenceConfig"]["maxTokens"] == 400
    assert req["messages"][1]["content"][0]["toolUse"]["name"] == "listar_vehiculos"
    result = req["messages"][2]["content"][0]["toolResult"]
    assert result == {"toolUseId": "t1", "content": [{"json": {"error": "x"}}], "status": "error"}
    assert req["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]["type"] == "object"
    assert reply.message.text == "hola" and reply.stop_reason == "end_turn"
    assert (reply.input_tokens, reply.output_tokens) == (5, 2)


def test_response_with_tool_use_and_unknown_blocks() -> None:
    runtime = FakeRuntime(
        {
            "output": {
                "message": {
                    "content": [
                        {"reasoningContent": {"reasoningText": {"text": "..."}}},
                        {
                            "toolUse": {
                                "toolUseId": "t9",
                                "name": "consultar_vehiculo",
                                "input": {"alias": "Vocho"},
                            }
                        },
                    ]
                }
            },
            "stopReason": "tool_use",
        }
    )
    reply = BedrockLlmClient(runtime).converse("s", [ChatMessage.user_text("x")], [])
    assert reply.message.parts == (ToolUse("t9", "consultar_vehiculo", {"alias": "Vocho"}),)
    assert reply.stop_reason == "tool_use"
    assert "toolConfig" not in runtime.requests[0]
    assert ChatMessage("assistant", (TextPart("a"),)).text == "a"


def test_unknown_stop_reason_maps_to_other() -> None:
    runtime = FakeRuntime(
        {"output": {"message": {"content": []}}, "stopReason": "guardrail_intervened"}
    )
    assert BedrockLlmClient(runtime).converse("s", [], []).stop_reason == "other"
