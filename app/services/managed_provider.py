"""Bounded transports for policy-authorized calls. No SDK auto-retries or redirects."""

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config.settings import Settings, TenantInference
from app.models.exceptions import LLMProviderError
from app.models.query_result import TokenUsage
from app.rag.prompt_builder import Message
from app.services.llm_service import LLMProvider, LLMResponse

LOCAL = {"tinyllama:latest": 2048, "mistral:latest": 32768, "llama3:latest": 8192}
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/",
}


class InferenceError(LLMProviderError):
    """Only stable categories cross the provider boundary."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Capability:
    provider: str
    model: str
    context: int
    local: bool
    json_mode: bool
    text: bool = True
    streaming: bool = False
    usage: bool = True


def check_local(base: str) -> None:
    url = urlsplit(base)
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
        or url.username is not None
        or url.query
        or url.fragment
        or url.path not in ("", "/")
    ):
        raise InferenceError("forbidden")


def capability(s: Settings, p: TenantInference, local_only: bool) -> Capability:
    name, _, model = p.deployment.partition("/")
    if name == "ollama":
        check_local(s.OLLAMA_BASE_URL)
        if model not in LOCAL:
            raise InferenceError("forbidden")
        return Capability(name, model, LOCAL[model], True, True)
    if (
        local_only
        or not p.cloud
        or not s.CLOUD_ENABLED
        or name not in ENDPOINTS
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", model)
        or s.CLOUD_CONTEXTS.get(p.deployment, 0) < 1024
    ):
        raise InferenceError("forbidden")
    return Capability(name, model, s.CLOUD_CONTEXTS[p.deployment], False, False)


def discover(base: str, transport: httpx.BaseTransport | None = None) -> dict[str, str]:
    """Local inventory only. Never pull a tag or start inference."""
    check_local(base)
    with httpx.Client(timeout=3, trust_env=False, transport=transport) as client:
        response = client.get(base.rstrip("/") + "/api/tags")
        response.raise_for_status()
        return {
            m["name"]: m["digest"]
            for m in response.json()["models"]
            if m["name"] in LOCAL and not m.get("remote_model") and not m.get("remote_host")
        }


class ManagedProvider(LLMProvider):
    def __init__(
        self,
        s: Settings,
        c: Capability,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        super().__init__(c.model, "", max(1, int(timeout)))
        self.deadline = timeout
        self.sent = False
        self.s = s
        self.cap = c
        self.transport = transport
        self.estimated = False
        self.revision: str | None = None

    @property
    def provider_name(self) -> str:
        return self.cap.provider

    def wire(
        self, messages: list[Message], structured: bool
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        n = self.provider_name
        limit = self.s.INFERENCE_OUTPUT
        model = self.model_name
        if structured and not self.cap.json_mode:
            raise InferenceError("unsupported")
        if self.cap.local:
            body: dict[str, Any] = dict(
                model=model,
                messages=messages,
                stream=False,
                options=dict(
                    num_ctx=min(self.cap.context, 4096), num_predict=limit, temperature=0, seed=37
                ),
            )
            if structured:
                body["format"] = "json"
            return self.s.OLLAMA_BASE_URL.rstrip("/") + "/api/chat", {}, body
        key = self.s.CLOUD_KEYS.get(n)
        if not key or key.get_secret_value().strip() in {"", "changeme"}:
            raise InferenceError("credentials")
        secret = key.get_secret_value()
        url = ENDPOINTS[n]
        if n == "openai":
            return (
                url,
                {"Authorization": "Bearer " + secret},
                dict(model=model, messages=messages, max_completion_tokens=limit, store=False),
            )
        system, user = messages
        if n == "anthropic":
            return (
                url,
                {"x-api-key": secret, "anthropic-version": "2023-06-01"},
                dict(model=model, system=system["content"], messages=[user], max_tokens=limit),
            )
        return (
            url + model + ":generateContent",
            {"x-goog-api-key": secret},
            dict(
                systemInstruction={"parts": [{"text": system["content"]}]},
                contents=[{"role": "user", "parts": [{"text": user["content"]}]}],
                generationConfig={"maxOutputTokens": limit},
            ),
        )

    async def send(self, messages: list[Message], structured: bool) -> dict[str, Any]:
        url, headers, body = self.wire(messages, structured)
        async with (
            asyncio.timeout(self.deadline),
            httpx.AsyncClient(
                trust_env=False,
                transport=self.transport,
                timeout=self.timeout_seconds,
                follow_redirects=False,
            ) as client,
        ):
            if self.cap.local:
                inventory = await client.get(self.s.OLLAMA_BASE_URL.rstrip("/") + "/api/tags")
                inventory.raise_for_status()
                self.revision = next(
                    (
                        m["digest"]
                        for m in inventory.json()["models"]
                        if m["name"] == self.model_name
                        and not m.get("remote_model")
                        and not m.get("remote_host")
                    ),
                    None,
                )
                if not self.revision or not re.fullmatch("[0-9a-f]{64}", self.revision):
                    raise InferenceError("model_unavailable")
            self.sent = True
            response = await client.post(url, headers=headers, json=body)
            if response.status_code != 200:
                raise InferenceError(
                    {
                        401: "credentials",
                        403: "forbidden",
                        404: "model_unavailable",
                        429: "rate_limit",
                    }.get(
                        response.status_code,
                        "server" if response.status_code >= 500 else "rejected",
                    )
                )
            if len(response.content) > 262144:
                raise InferenceError("invalid_response")
            data: dict[str, Any] = response.json()
            return data

    def generate(self, messages: list[Message], structured: bool = False) -> LLMResponse:
        start = time.monotonic()
        cap = self.cap
        size = sum(len(m["content"].encode()) for m in messages)
        if size + 256 + self.s.INFERENCE_OUTPUT > min(4096, cap.context):
            raise InferenceError("context")
        try:
            d = asyncio.run(self.send(messages, structured))
            model = d.get("model", d.get("modelVersion", self.model_name if cap.local else None))
            if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", model):
                raise InferenceError("invalid_response")
            if model != self.model_name:
                raise InferenceError("model_mismatch")
            if cap.local:
                if d.get("done") is not True or d.get("done_reason") not in ("stop", None):
                    raise InferenceError("incomplete")
                content = d["message"]["content"]
                a, b = d.get("prompt_eval_count"), d.get("eval_count")
            elif cap.provider == "openai":
                choice = d["choices"][0]
                if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
                    raise InferenceError("incomplete")
                content = choice["message"]["content"]
                usage = d.get("usage") or {}
                a, b = usage.get("prompt_tokens"), usage.get("completion_tokens")
            elif cap.provider == "anthropic":
                if d["stop_reason"] not in ("end_turn", "stop_sequence"):
                    raise InferenceError("incomplete")
                content = "".join(x["text"] for x in d["content"] if x["type"] == "text")
                usage = d.get("usage") or {}
                a, b = usage.get("input_tokens"), usage.get("output_tokens")
                if a is not None:
                    a += usage.get("cache_creation_input_tokens", 0) + usage.get(
                        "cache_read_input_tokens", 0
                    )
            else:
                candidate = d["candidates"][0]
                if candidate["finishReason"] != "STOP":
                    raise InferenceError("incomplete")
                content = "".join(
                    x["text"] for x in candidate["content"]["parts"] if not x.get("thought")
                )
                usage = d.get("usageMetadata") or {}
                a = usage.get("promptTokenCount")
                b = (
                    usage["totalTokenCount"] - a
                    if a is not None and "totalTokenCount" in usage
                    else None
                )
            if not isinstance(content, str) or not content.strip() or len(content) > 8192:
                raise InferenceError("invalid_response")
            if not cap.local:
                # A nonempty prompt and completion cannot establish zero billable usage.
                if a == 0 and not isinstance(a, bool):
                    a = None
                if b == 0 and not isinstance(b, bool):
                    b = None
            self.estimated = a is None or b is None
            if a is None:
                a = max(1, size // 4)
            if b is None:
                b = max(1, len(content.encode()) // 4)
            if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in (a, b)):
                raise InferenceError("invalid_response")
            return LLMResponse(
                content,
                TokenUsage.from_counts(a, b),
                model,
                cap.provider,
                int((time.monotonic() - start) * 1000),
            )
        except InferenceError:
            raise
        except (TimeoutError, httpx.TimeoutException):
            raise InferenceError("timeout") from None
        except httpx.HTTPError:
            raise InferenceError("unavailable") from None
        except (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError):
            raise InferenceError("invalid_response") from None
