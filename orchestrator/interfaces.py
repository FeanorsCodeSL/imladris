"""Small Protocol seams so panel/judge stay testable with deterministic fakes."""

from __future__ import annotations

from typing import Protocol

from orchestrator.models import ChatRequest, ChatResult


class ChatProvider(Protocol):
    """A single non-streaming chat completion against one configured provider.

    Implementations must honour the deadline and record a structured error on
    transport/HTTP failure rather than raising into the batch.
    """

    id: str
    model: str

    async def complete(self, request: ChatRequest, *, deadline: float) -> ChatResult: ...
