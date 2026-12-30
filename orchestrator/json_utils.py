from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any


def parse_lenient(
    text: str, accepts: Callable[[dict[str, Any]], bool] = lambda _: True
) -> dict[str, Any] | None:
    """Best-effort extraction of a single JSON object from model output.

    Returns the last embedded object that ``accepts`` approves, so a draft, an echoed
    template or braces in prose never displace the final answer. When none is approved,
    returns the outer-brace span if it parses, so the caller can report why it is invalid."""
    s = text.strip()
    for candidate in reversed(_embedded_objects(s)):
        if accepts(candidate):
            return candidate
    return _loads_dict(s[s.find("{") : s.rfind("}") + 1])


def _embedded_objects(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    objects: list[dict[str, Any]] = []
    start = text.find("{")
    while start >= 0:
        try:
            data, end = decoder.raw_decode(text, start)
        except RecursionError:
            break
        except ValueError:
            end = start + 1
        else:
            objects.append(data)
        start = text.find("{", end)
    return objects


def _loads_dict(candidate: str) -> dict[str, Any] | None:
    try:
        data = json.loads(candidate)
    except (json.JSONDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None
