"""模型调用：OpenAI 兼容接口（默认 DeepSeek），基于 httpx。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from ..config import settings


class LLMError(Exception):
    """模型调用失败。"""


class LLMNotConfigured(LLMError):
    """未配置模型服务密钥。"""


@dataclass
class LLMResult:
    """一次模型调用的结果。"""

    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient:
    """同步模型客户端。"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.llm_api_key
        self.model = model or settings.llm_model

    @property
    def configured(self) -> bool:
        """是否配置了密钥。"""
        return bool(self.api_key)

    def chat(
        self,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, str] | None = None,
    ) -> LLMResult:
        """调用 /chat/completions，返回内容与 token 用量。"""
        if not self.configured:
            raise LLMNotConfigured("未配置模型服务密钥")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": settings.llm_temperature if temperature is None else temperature,
            "max_tokens": settings.llm_max_tokens if max_tokens is None else max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=settings.llm_timeout,
            )
        except httpx.TimeoutException as exc:
            raise LLMError(f"模型调用超时（{settings.llm_timeout} 秒）") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"模型调用失败：{exc}") from exc
        if response.status_code != 200:
            detail = response.text[:300]
            raise LLMError(f"模型调用失败：HTTP {response.status_code} {detail}")
        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError("模型返回格式不符合预期") from exc
        usage = body.get("usage") or {}
        return LLMResult(
            content=content,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
