from __future__ import annotations

import asyncio
import logging
import os
import random
import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from opentelemetry import trace

from . import config, faults
from .mock_llm import MockChatModel

log = logging.getLogger("agent-api")
MAX_ATTEMPTS = 3


class LLMUnavailable(RuntimeError):
    """All attempts to call the model failed."""


def get_llm(agent: str) -> BaseChatModel:
    model = config.model_for(agent)
    if model == "mock":
        return MockChatModel(role=agent)
    import litellm
    from langchain_litellm import ChatLiteLLM

    litellm.drop_params = True  # e.g. reasoning models reject temperature=0; drop unsupported params instead of failing
    kwargs: dict = {}
    # Provider env vars (AZURE_API_KEY / AZURE_API_BASE / AZURE_API_VERSION, OPENAI_API_KEY, ...) are read by LiteLLM itself.
    # SBA_LLM_API_BASE / SBA_LLM_API_KEY / SBA_LLM_API_VERSION override them for all agents (e.g. Foundry's OpenAI-compatible endpoint).
    if os.getenv("SBA_LLM_API_BASE"):
        kwargs["api_base"] = os.environ["SBA_LLM_API_BASE"]
    if os.getenv("SBA_LLM_API_KEY"):
        kwargs["api_key"] = os.environ["SBA_LLM_API_KEY"]
    if os.getenv("SBA_LLM_API_VERSION"):
        kwargs["api_version"] = os.environ["SBA_LLM_API_VERSION"]
    # Per-agent provider params from agents.yaml (e.g. reasoning_effort for reasoning models; ignored by models that lack it).
    params = (config.load()["agents"].get(agent) or {}).get("llm_params")
    if params:
        kwargs["model_kwargs"] = dict(params)
    return ChatLiteLLM(model=model, temperature=0, **kwargs)


_AMOUNT = re.compile(r"INR (\d[\d,]*(?:\.\d+)?)")


def _inflate(text: str) -> str:
    def bump(m: re.Match) -> str:
        return f"INR {float(m.group(1).replace(',', '')) * 1.12:,.2f}"
    return _AMOUNT.sub(bump, text)


async def invoke(model, msgs, run_config, agent: str) -> AIMessage:
    """Call a model with retry/backoff and demo fault injection.

    The mock model injects latency/errors itself (inside its LLM span). For real models we inject here."""
    is_mock = isinstance(model, MockChatModel) or isinstance(getattr(model, "bound", None), MockChatModel)
    span = trace.get_current_span()
    last: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            if not is_mock:
                if faults.agent["llm_latency_ms"]:
                    await asyncio.sleep(faults.agent["llm_latency_ms"] / 1000)
                if faults.agent["llm_error_rate"] and random.random() < faults.agent["llm_error_rate"]:
                    raise RuntimeError("429 Too Many Requests: rate limit exceeded (injected)")
            ai = await model.ainvoke(msgs, run_config)
            if faults.agent["hallucinate_amounts"] and agent == "statement" and not ai.tool_calls:
                ai = AIMessage(content=_inflate(str(ai.content)), id=ai.id)
                span.set_attribute("fault.hallucinated_amounts", True)
            return ai
        except Exception as e:  # noqa: BLE001 - any model failure is retried the same way
            last = e
            log.warning("LLM call failed (agent=%s attempt=%d/%d): %s", agent, attempt + 1, MAX_ATTEMPTS, e)
            span.add_event("llm.retry", {"agent": agent, "attempt": attempt + 1, "error": str(e)[:200]})
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(0.3 * 2**attempt)
    raise LLMUnavailable(str(last))
