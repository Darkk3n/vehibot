"""LlmClient on the Bedrock Converse API (Nova 2 Lite through the `us.` inference profile)."""

from collections.abc import Mapping, Sequence
from typing import Any

from vehibot.application.ports.conversation import (
    ChatMessage,
    LlmReply,
    Part,
    StopReason,
    TextPart,
    ToolSpec,
    ToolUse,
)

DEFAULT_MODEL_ID = "us.amazon.nova-2-lite-v1:0"
MAX_TOKENS = 400  # CLAUDE.md: lightest model, maxTokens 400
TEMPERATURE = 0.2  # tool calls and facts, not creativity
_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
}


def _to_block(part: Part) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"text": part.text}
    if isinstance(part, ToolUse):
        return {
            "toolUse": {
                "toolUseId": part.tool_use_id,
                "name": part.name,
                "input": dict(part.arguments),
            }
        }
    return {
        "toolResult": {
            "toolUseId": part.tool_use_id,
            "content": [{"json": dict(part.content)}],
            "status": "error" if part.is_error else "success",
        }
    }


def _from_block(block: Mapping[str, Any]) -> Part | None:
    if "text" in block:
        return TextPart(str(block["text"]))
    if "toolUse" in block:
        use = block["toolUse"]
        raw = use.get("input")
        return ToolUse(
            str(use["toolUseId"]), str(use["name"]), raw if isinstance(raw, dict) else {}
        )
    return None  # reasoning or other blocks are not passed on


def to_request(
    model_id: str, system_prompt: str, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
) -> dict[str, Any]:
    request: dict[str, Any] = {
        "modelId": model_id,
        "system": [{"text": system_prompt}],
        "messages": [
            {"role": m.role, "content": [_to_block(p) for p in m.parts]} for m in messages
        ],
        "inferenceConfig": {"maxTokens": MAX_TOKENS, "temperature": TEMPERATURE},
    }
    if tools:
        request["toolConfig"] = {
            "tools": [
                {
                    "toolSpec": {
                        "name": t.name,
                        "description": t.description,
                        "inputSchema": {"json": dict(t.input_schema)},
                    }
                }
                for t in tools
            ]
        }
    return request


def from_response(response: Mapping[str, Any]) -> LlmReply:
    content = response.get("output", {}).get("message", {}).get("content", [])
    parts = tuple(p for b in content if (p := _from_block(b)) is not None)
    usage = response.get("usage", {})
    return LlmReply(
        message=ChatMessage("assistant", parts),
        stop_reason=_STOP_REASONS.get(str(response.get("stopReason")), "other"),
        input_tokens=int(usage.get("inputTokens", 0)),
        output_tokens=int(usage.get("outputTokens", 0)),
    )


class BedrockLlmClient:
    def __init__(self, client: Any, model_id: str = DEFAULT_MODEL_ID) -> None:
        """`client` is a boto3 `bedrock-runtime` client, created once per Lambda container."""
        self._client = client
        self._model_id = model_id

    def converse(
        self, system_prompt: str, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> LlmReply:
        response = self._client.converse(
            **to_request(self._model_id, system_prompt, messages, tools)
        )
        return from_response(response)
