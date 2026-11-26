"""LLM and embedding providers. Ollama is the only runtime provider for now.

The factory functions are the single place to add another provider later
(e.g. a hosted model) without touching the agent code.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Callable

import httpx
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel

from ..config import get_settings

# Tests register factories here to run the graph without Ollama.
_override_chat: Callable[[bool], BaseChatModel] | None = None
_override_embed: Callable[[], Embeddings] | None = None


def set_overrides(chat: Callable[[bool], BaseChatModel] | None = None, embed: Callable[[], Embeddings] | None = None) -> None:
    global _override_chat, _override_embed
    _override_chat, _override_embed = chat, embed
    get_chat_model.cache_clear()
    get_embeddings.cache_clear()


@lru_cache
def get_chat_model(json_mode: bool = False) -> BaseChatModel:
    if _override_chat:
        return _override_chat(json_mode)
    s = get_settings()
    if s.llm_provider != "ollama":
        raise ValueError(f"Unsupported LLM_PROVIDER '{s.llm_provider}'. Only 'ollama' is configured.")
    from langchain_ollama import ChatOllama

    return ChatOllama(
        model=s.ollama_chat_model,
        base_url=s.ollama_base_url,
        temperature=s.ollama_temperature,
        num_ctx=s.ollama_num_ctx,
        keep_alive=s.ollama_keep_alive,
        format="json" if json_mode else None,
        client_kwargs={"timeout": s.llm_timeout_seconds},
    )


class _NomicAwareEmbeddings(Embeddings):
    """nomic-embed-text expects task prefixes; other models get the raw text."""

    def __init__(self, inner: Embeddings, model: str):
        self.inner = inner
        self.prefix = "nomic" in model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.prefix:
            texts = [f"search_document: {t}" for t in texts]
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return self.inner.embed_query(f"search_query: {text}" if self.prefix else text)


@lru_cache
def get_embeddings() -> Embeddings:
    if _override_embed:
        return _override_embed()
    s = get_settings()
    from langchain_ollama import OllamaEmbeddings

    return _NomicAwareEmbeddings(OllamaEmbeddings(model=s.ollama_embed_model, base_url=s.ollama_base_url), s.ollama_embed_model)


async def ollama_health() -> dict:
    s = get_settings()
    if _override_chat:
        return {"reachable": True, "provider": "override"}
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{s.ollama_base_url}/api/tags")
        names = [m["name"] for m in r.json().get("models", [])]
        has = lambda m: any(n == m or n.startswith(m + ":") or n.split(":")[0] == m for n in names)  # noqa: E731
        return {"reachable": True, "chat_model": s.ollama_chat_model, "chat_model_pulled": has(s.ollama_chat_model),
                "embed_model": s.ollama_embed_model, "embed_model_pulled": has(s.ollama_embed_model)}
    except Exception as exc:
        return {"reachable": False, "base_url": s.ollama_base_url, "error": exc.__class__.__name__}
