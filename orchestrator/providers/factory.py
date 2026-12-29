from __future__ import annotations

import httpx2

from orchestrator.interfaces import ChatProvider
from orchestrator.providers.openai_compatible import OpenAiCompatibleProvider
from orchestrator.settings import ProviderDescriptor


def build_provider(
    descriptor: ProviderDescriptor,
    http_client: httpx2.AsyncClient,
) -> ChatProvider:
    """Build the chat provider for a descriptor.

    Every provider is OpenAI-compatible (POST {base_url}/chat/completions); the
    ``openrouter`` kind is a documented alias of ``openai`` (same path, optional
    referer headers). There is no other kind.
    """
    return OpenAiCompatibleProvider(descriptor, http_client)
