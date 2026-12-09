"""Adapter sans état pour l'API OpenAI Responses."""

import json
import logging
import os
from typing import Any, AsyncGenerator

import httpx

from .base import BaseLLMProvider, LLMResponse, LLMStreamChunk

logger = logging.getLogger(__name__)


def _response_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for message in messages:
        role = message["role"]
        content = message.get("content")
        if role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": message["tool_call_id"],
                "output": content or "",
            })
            continue
        if role == "assistant" and message.get("_provider_content"):
            items.extend(message["_provider_content"])
            continue
        if isinstance(content, list):
            content = [
                {"type": "input_text", "text": part["text"]}
                if part["type"] == "text"
                else {"type": "input_image", "image_url": part["image_url"]["url"],
                      "detail": part["image_url"].get("detail", "auto")}
                for part in content
            ]
        if content or not message.get("tool_calls"):
            items.append({"role": role, "content": content or ""})
        for call in message.get("tool_calls", []):
            items.append({
                "type": "function_call",
                "call_id": call["id"],
                "name": call["function"]["name"],
                "arguments": call["function"]["arguments"],
            })
    return items


def _tool_call(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["call_id"],
        "type": "function",
        "function": {"name": item["name"], "arguments": item["arguments"]},
    }


def _finish_reason(response: dict[str, Any], has_calls: bool) -> str:
    if response["status"] == "completed":
        return "tool_calls" if has_calls else "stop"
    if response["status"] == "incomplete":
        reason = (response.get("incomplete_details") or {}).get("reason")
        return {"max_output_tokens": "length", "content_filter": "content_filter"}.get(
            reason, "error"
        )
    return "error"


def _parse_response(response: dict[str, Any], model: str) -> LLMResponse:
    items = response.get("output", [])
    text = [
        part["text"] if part["type"] == "output_text" else part["refusal"]
        for item in items if item["type"] == "message"
        for part in item["content"] if part["type"] in {"output_text", "refusal"}
    ]
    completed = response["status"] == "completed"
    calls = [_tool_call(item) for item in items if item["type"] == "function_call"] if completed else []
    usage = response.get("usage")
    return LLMResponse(
        model=response.get("model", model),
        provider="openai",
        content="\n".join(text) or None,
        tool_calls=calls or None,
        finish_reason=_finish_reason(response, bool(calls)),
        usage={
            "prompt_tokens": usage["input_tokens"],
            "completion_tokens": usage["output_tokens"],
            "total_tokens": usage["total_tokens"],
        } if usage else None,
        provider_content=items if calls else None,
    )


class OpenAIProvider(BaseLLMProvider):
    provider_name = "openai"

    def __init__(self) -> None:
        self.api_key = os.getenv("OPENAI_API_KEY", "")
        self.base_url = os.getenv("OPENAI_API_URL", "https://api.openai.com/v1").rstrip("/")
        self.default_model = os.getenv("OPENAI_DEFAULT_MODEL", "gpt-6.2-sol")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _payload(self, model, messages, tools, temperature, max_tokens, extra_params, *, stream):
        params = dict(extra_params or {})
        effort = params.pop("reasoning_effort", None)
        if effort is not None:
            params["reasoning"] = {"effort": effort}
        if temperature is not None:
            params["temperature"] = temperature
        if max_tokens is not None:
            params["max_output_tokens"] = max_tokens
        if tools:
            params["tools"] = [
                {"strict": False, **tool["function"], "type": "function"}
                for tool in tools
            ]
            params["tool_choice"] = "auto"
        return {
            **params,
            "model": model,
            "input": _response_input(messages),
            "stream": stream,
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }

    async def chat_completion(
        self, messages, tools=None, temperature=None, max_tokens=None,
        model_override=None, extra_params=None,
    ) -> LLMResponse:
        model = model_override or self.default_model
        try:
            payload = self._payload(
                model, messages, tools, temperature, max_tokens, extra_params, stream=False,
            )
            async with httpx.AsyncClient(timeout=180.0) as client:
                response = await client.post(
                    f"{self.base_url}/responses", headers=self._headers(), json=payload,
                )
                response.raise_for_status()
                return _parse_response(response.json(), model)
        except httpx.HTTPStatusError as exc:
            logger.warning("OpenAI HTTP %s", exc.response.status_code)
            content = f"Erreur OpenAI : HTTP {exc.response.status_code}"
        except (httpx.RequestError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Réponse OpenAI indisponible (%s)", type(exc).__name__)
            content = "Erreur temporaire du provider OpenAI"
        return LLMResponse(content=content, finish_reason="error", model=model, provider="openai")

    async def chat_completion_stream(
        self, messages, tools=None, temperature=None, max_tokens=None,
        model_override=None, extra_params=None,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        model = model_override or self.default_model
        try:
            payload = self._payload(
                model, messages, tools, temperature, max_tokens, extra_params, stream=True,
            )
            async with httpx.AsyncClient(timeout=180.0) as client:
                async with client.stream(
                    "POST", f"{self.base_url}/responses", headers=self._headers(), json=payload,
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                            continue
                        event = json.loads(line[5:])
                        kind = event["type"]
                        if kind in {"response.output_text.delta", "response.refusal.delta"}:
                            yield LLMStreamChunk(
                                delta_content=event["delta"], model=model, provider="openai",
                            )
                        elif kind in {"response.completed", "response.incomplete", "response.failed"}:
                            result = _parse_response(event["response"], model)
                            for index, call in enumerate(result.tool_calls or []):
                                yield LLMStreamChunk(
                                    delta_tool_calls=[{"index": index, **call}],
                                    model=result.model, provider="openai",
                                )
                            yield LLMStreamChunk(
                                finish_reason=result.finish_reason, model=result.model, provider="openai",
                                provider_content=result.provider_content,
                            )
                            return
                        elif kind == "error":
                            break
        except httpx.HTTPStatusError as exc:
            logger.warning("Flux OpenAI HTTP %s", exc.response.status_code)
        except (httpx.RequestError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Flux OpenAI interrompu (%s)", type(exc).__name__)
        yield LLMStreamChunk(finish_reason="error", model=model, provider="openai")

    async def test_connectivity(self) -> dict[str, Any]:
        if not self.api_key:
            return {"status": "disabled", "details": "OPENAI_API_KEY non configurée"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/models", headers=self._headers())
                response.raise_for_status()
                return {"status": "ok", "models_count": len(response.json()["data"])}
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.warning("Connectivité OpenAI (%s)", type(exc).__name__)
            return {"status": "error", "details": "Erreur de connectivité OpenAI"}
