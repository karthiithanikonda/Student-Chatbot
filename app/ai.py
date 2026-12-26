"""One interface to several AI services.

Gemini, OpenAI, Ollama and other compatible services share the OpenAI protocol.
Claude uses Anthropic's own library.
"""

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Iterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import TypeVar

import anthropic
import httpx
import openai
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from .db import Setting
from .security import decrypt

log = logging.getLogger("studbot.ai")


@dataclass(frozen=True)
class Provider:
    label: str
    base_url: str
    model: str
    needs_key: bool
    key_url: str
    history_chars: int
    backups: tuple[str, ...] = ()  # models to ask when the chosen one is busy


PROVIDERS = {
    "gemini": Provider(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini-3.8-flash",
        True,
        "https://aistudio.google.com/apikey",
        60_000,
        ("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    ),
    "openai": Provider(
        "OpenAI", "https://api.openai.com/v1", "gpt-5.6", True, "https://platform.openai.com/api-keys", 60_000
    ),
    "anthropic": Provider(
        "Claude (Anthropic)", "", "claude-opus-5-6", True, "https://platform.claude.com/settings/keys", 60_000
    ),
    # A model on the same computer. Its default context is small, so less history is sent.
    "ollama": Provider("Ollama (on this computer)", "http://127.0.0.1:11434/v1", "qwen3:4b", False, "", 8_000),
    "custom": Provider("Other OpenAI-compatible service", "", "", False, "", 24_000),
}


class AIError(Exception):
    """A problem with the AI service, with a message that is safe to show to students."""

    def __init__(self, message: str, status: int | None = None, detail: str = ""):
        super().__init__(message)
        self.status = status
        self.detail = detail  # the service's own words, for administrators only


def clean_key(provider: str, pasted: str) -> str:
    """Take the key out of pasted text that has quotes, a label or line breaks around it."""
    if provider == "gemini" and (found := re.search(r"AIza[\w-]{35}|AQ\.[\w.-]+", pasted, re.A)):
        return found.group()
    return pasted.strip(" \t\r\n\"'`\u201c\u201d\u2018\u2019\ufeff\u200b")


@dataclass
class AIConfig:
    provider: str
    api_key: str
    model: str
    base_url: str

    @property
    def ready(self) -> bool:
        info = PROVIDERS.get(self.provider)
        if not info or not self.model or (info.needs_key and not self.api_key):
            return False
        return bool(self.base_url) or self.provider == "anthropic"

    @property
    def history_chars(self) -> int:
        return PROVIDERS[self.provider].history_chars


def load_config(db: Session) -> AIConfig:
    """Settings saved on the admin page win over environment variables."""
    saved = {row.key: row.value for row in db.query(Setting).filter(Setting.key.like("ai_%"))}
    if saved.get("ai_provider"):
        provider = saved["ai_provider"]
        api_key, model, base_url = decrypt(saved.get("ai_key", "")), saved.get("ai_model"), saved.get("ai_base_url")
    else:
        provider = os.getenv("AI_PROVIDER", "").lower()
        api_key, model, base_url = os.getenv("AI_API_KEY", ""), os.getenv("AI_MODEL"), os.getenv("AI_BASE_URL")
    info = PROVIDERS.get(provider)
    if not info:
        return AIConfig("", "", "", "")
    return AIConfig(provider, api_key, model or info.model, base_url or info.base_url)


def _openai_client(config: AIConfig, timeout: float = 120, retries: int = 2) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        api_key=config.api_key or "none", base_url=config.base_url, timeout=timeout, max_retries=retries
    )


BUSY_SECONDS = 600
_busy_until: dict[str, float] = {}


def _attempts(config: AIConfig, patience: float) -> Iterator[tuple[str, dict]]:
    """The models to ask in order, each with its client settings. Models that were busy a moment ago come last.

    Overloads often last only seconds, so there is a second round when the first one failed quickly.
    """
    models = list(dict.fromkeys((config.model, *PROVIDERS[config.provider].backups)))
    if len(models) == 1:
        yield config.model, {}
        return
    start = time.monotonic()
    models.sort(key=lambda model: _busy_until.get(model, 0) > start)
    for model in models:
        # The last one gets more time, so that a hard question is answered even when all are slow.
        yield model, {"timeout": max(patience, 60) if model == models[-1] else patience, "retries": 0}
    for model in models:
        if time.monotonic() - start < patience:
            yield model, {"timeout": patience, "retries": 0}


def _try_next(config: AIConfig, model: str, error: Exception) -> bool:
    """Whether another model could still answer after this error."""
    status = getattr(error, "status_code", None)
    timed_out = isinstance(error, (openai.APITimeoutError, httpx.TimeoutException))
    broken = isinstance(error, openai.APIError) and not isinstance(error, openai.APIConnectionError) and status is None
    busy = timed_out or broken or status == 429 or (status or 0) >= 500
    if busy:
        log.warning("Model %s is busy (%s %s)", model, type(error).__name__, status or "")
        # Free plans count requests per minute, so that limit passes sooner than an overload.
        _busy_until[model] = time.monotonic() + (60 if status == 429 else BUSY_SECONDS)
    # A backup may be missing or refuse a request that another one accepts.
    return busy or (model != config.model and status in (400, 404))


def _with_images(messages: list[dict], provider: str) -> list[dict]:
    """Write messages that carry a photo ("image": a data: address) in the form each service expects."""
    ready = []
    for message in messages:
        if image := message.get("image"):
            if provider == "anthropic":
                kind, data = image.removeprefix("data:").split(";base64,")
                part = {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}}
            else:
                part = {"type": "image_url", "image_url": {"url": image}}
            ready.append({"role": message["role"], "content": [part, {"type": "text", "text": message["content"]}]})
        else:
            ready.append({"role": message["role"], "content": message["content"]})
    return ready


def _reason(error: Exception) -> str:
    """The service's own explanation. Google wraps it in a list, which the library leaves out of its message."""
    try:
        body = error.response.json()
        body = body[0] if isinstance(body, list) else body
        return str(body["error"]["message"])[:300]
    except (AttributeError, LookupError, TypeError, ValueError):
        return str(error)[:300]


def _friendly(error: Exception) -> AIError:
    status, reason = getattr(error, "status_code", None), _reason(error)
    log.warning("AI request failed: %s %s: %s", type(error).__name__, status or "", reason)
    if status in (401, 403) or (status == 400 and re.search(r"\b(api|auth) key\b", reason, re.I)):
        message = "The AI service did not accept the API key. An administrator can fix this under Admin."
    elif status == 404:
        message = "The AI service does not know this model. An administrator can choose another under Admin."
    elif status == 429:
        message = "The AI service's usage limit has been reached. Please wait a minute and try again."
    elif status and status >= 500:
        message = "The AI service is having problems right now. Please try again shortly."
    elif isinstance(error, (openai.APITimeoutError, anthropic.APITimeoutError, httpx.TimeoutException)):
        message, status = "The AI service took too long to answer. Please try again.", 504
    elif isinstance(error, (openai.APIConnectionError, anthropic.APIConnectionError, httpx.HTTPError)):
        message = "The AI service could not be reached. Check the internet connection, or that Ollama is running."
    else:
        message = "The AI service could not answer this request. Please try again."
    return AIError(message, status, reason)


CLAUDE_WITH_FALLBACK = {"claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-6", "claude-sonnet-5-5"}
SERVICE_ERRORS = (openai.OpenAIError, anthropic.AnthropicError, httpx.HTTPError)


async def _pieces(client: openai.AsyncOpenAI, request: dict) -> AsyncIterator[str]:
    async with await client.with_options(timeout=120).chat.completions.create(**request, stream=True) as response:
        async for part in response:
            if part.choices and part.choices[0].delta.content:
                yield part.choices[0].delta.content


async def _in_time(first: Awaitable[str], seconds: float | None) -> str:
    """Wait for the first words only this long, so that a busy model can be replaced before anything is shown."""
    try:
        return await asyncio.wait_for(first, seconds)
    except TimeoutError as error:
        raise httpx.ReadTimeout("no answer in time") from error


async def stream(config: AIConfig, system: str, messages: list[dict]) -> AsyncIterator[str]:
    """Yield the answer piece by piece."""
    has_image = any(message.get("image") for message in messages)
    messages = _with_images(messages, config.provider)
    try:
        if config.provider == "anthropic":
            async with anthropic.AsyncAnthropic(api_key=config.api_key, timeout=120) as client:
                # These models can hand a declined request to another model on Anthropic's side.
                fallback = (
                    {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
                    if config.model in CLAUDE_WITH_FALLBACK
                    else {}
                )
                async with client.beta.messages.stream(
                    model=config.model, max_tokens=16000, system=system, messages=messages, **fallback
                ) as response:
                    async for text in response.text_stream:
                        yield text
                    if (await response.get_final_message()).stop_reason == "refusal":
                        raise AIError("The AI service declined to answer this request.")
            return
        problem = None
        for model, settings in _attempts(config, 10):
            started = False
            try:
                async with _openai_client(config, **settings) as client:
                    request = {"model": model, "messages": [{"role": "system", "content": system}, *messages]}
                    pieces = _pieces(client, request)
                    async with aclosing(pieces):
                        first = await _in_time(anext(pieces, ""), settings.get("timeout"))
                        started = True
                        yield first
                        async for piece in pieces:
                            yield piece
                return
            except SERVICE_ERRORS as error:
                problem = problem or error
                if started or not _try_next(config, model, error):
                    raise
        raise problem
    except SERVICE_ERRORS as error:
        if has_image and getattr(error, "status_code", None) in (400, 415, 422) and "key" not in str(error).lower():
            log.warning("Photo refused: %s", str(error)[:300])
            raise AIError("This AI model could not read the photo. Try a clearer photo or another model.") from error
        raise _friendly(error) from error


async def complete(
    config: AIConfig,
    system: str,
    prompt: str,
    as_json: bool = False,
    patience: float = 30,
    used: list[str] | None = None,
) -> str:
    """The whole answer at once. The name of the model that gave it is added to "used"."""
    messages = [{"role": "user", "content": prompt}]
    used = [] if used is None else used
    if config.provider == "anthropic":
        used.append(config.model)
        return "".join([text async for text in stream(config, system, messages)])
    problem = None
    for model, settings in _attempts(config, patience):
        try:
            async with _openai_client(config, **settings) as client:
                request = {"model": model, "messages": [{"role": "system", "content": system}, *messages]}
                try:
                    extra = {"response_format": {"type": "json_object"}} if as_json else {}
                    response = await client.chat.completions.create(**request, **extra)
                except openai.BadRequestError:
                    if not as_json:
                        raise
                    # Some compatible services have no JSON mode; the prompt also asks for JSON.
                    response = await client.chat.completions.create(**request)
            used.append(model)
            return (response.choices[0].message.content if response.choices else "") or ""
        except SERVICE_ERRORS as error:
            problem = problem or error
            if not _try_next(config, model, error):
                raise _friendly(error) from error
    raise _friendly(problem) from problem


Shape = TypeVar("Shape", bound=BaseModel)


def parse_json(text: str, shape: type[Shape]) -> Shape:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    # strict=False accepts raw line breaks inside strings, which models often produce.
    return shape.model_validate(json.loads(text[start : end + 1], strict=False))


async def generate(config: AIConfig, system: str, prompt: str, shape: type[Shape]) -> Shape:
    """Ask for JSON and check it. A malformed answer is requested once more."""
    problem = ""
    for _ in range(2):
        text = await complete(config, system, prompt + problem, as_json=True)
        try:
            return parse_json(text, shape)
        except (ValueError, ValidationError) as error:
            log.warning("AI returned unusable JSON: %s", str(error)[:300])
            problem = "\n\nYour previous answer was not valid. Return only one JSON object in exactly the format above."
    raise AIError("The AI returned an answer the app could not read. Please try again.")


async def list_models(config: AIConfig) -> list[str]:
    try:
        if config.provider == "anthropic":
            async with anthropic.AsyncAnthropic(api_key=config.api_key, timeout=20) as client:
                return [model.id async for model in client.models.list()]
        async with _openai_client(config) as client:
            return sorted(model.id.removeprefix("models/") for model in (await client.models.list()).data)
    except SERVICE_ERRORS as error:
        raise _friendly(error) from error
