"""Local on-prem council-session storage."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orchestrator.budget import estimate_text_tokens
from orchestrator.models import THREAD_ID_PATTERN, Analysis, ChatMessage, RawAnswer
from orchestrator.settings import expand_user_path

THREAD_ID_RE = re.compile(THREAD_ID_PATTERN)
DEFAULT_SESSIONS_DIR = "~/.imladris/sessions"
PERSISTED_TURNS_CAP = 200


@dataclass
class _LockEntry:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiters: int = 0


_LOCKS: dict[str, _LockEntry] = {}


def validate_thread_id(thread_id: str) -> str:
    if not THREAD_ID_RE.fullmatch(thread_id):
        raise ValueError("thread_id must match ^[A-Za-z0-9_-]{1,64}$")
    return thread_id


def sessions_root(root: str | Path | None = None) -> Path:
    return expand_user_path(root or DEFAULT_SESSIONS_DIR)


def session_path(thread_id: str, *, root: str | Path | None = None) -> Path:
    validate_thread_id(thread_id)
    base = sessions_root(root)
    target = base / f"{thread_id}.json"
    resolved_base = base.resolve(strict=False)
    resolved_target = target.resolve(strict=False)
    if resolved_base != resolved_target.parent:
        raise ValueError("thread_id resolves outside the sessions directory")
    return target


def _matches_stored_thread_id(
    path: Path, thread_id: str, stored_id: Any, *, root: str | Path | None = None
) -> bool:
    if not isinstance(stored_id, str):
        return False
    if stored_id == thread_id:
        return True
    if stored_id.casefold() != thread_id.casefold() or not THREAD_ID_RE.fullmatch(stored_id):
        return False
    try:
        return path.samefile(session_path(stored_id, root=root))
    except OSError:
        return False


def load_session(thread_id: str, *, root: str | Path | None = None) -> dict[str, Any]:
    path = session_path(thread_id, root=root)
    if not path.exists():
        return {"thread_id": thread_id, "created": time.time(), "turns": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not _matches_stored_thread_id(
        path, thread_id, data.get("thread_id"), root=root
    ):
        raise ValueError("session file is malformed")
    turns = data.get("turns")
    if not isinstance(turns, list) or not all(isinstance(turn, dict) for turn in turns):
        raise ValueError("session file is malformed")
    data.setdefault("created", time.time())
    return data


def write_session(data: dict[str, Any], *, root: str | Path | None = None) -> Path:
    thread_id = str(data.get("thread_id") or "")
    path = session_path(thread_id, root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data.setdefault("created", time.time())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except PermissionError:
        pass
    return path


def _lock_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve(strict=False)))


def active_session_lock_count() -> int:
    return len(_LOCKS)


def _evict_idle_lock(key: str) -> None:
    entry = _LOCKS.get(key)
    if entry is not None and entry.waiters == 0 and not entry.lock.locked():
        _LOCKS.pop(key, None)


@asynccontextmanager
async def session_lock(thread_id: str, *, root: str | Path | None = None):
    path = session_path(thread_id, root=root)
    key = _lock_key(path)
    entry = _LOCKS.get(key)
    if entry is None:
        entry = _LockEntry()
        _LOCKS[key] = entry
    entry.waiters += 1
    acquired = False
    try:
        await entry.lock.acquire()
        acquired = True
        yield
    finally:
        if acquired:
            entry.lock.release()
        entry.waiters -= 1
        if entry.waiters == 0 and not entry.lock.locked() and _LOCKS.get(key) is entry:
            _LOCKS.pop(key, None)


def _analysis_summary(analysis: dict[str, Any] | None) -> str | None:
    if not analysis:
        return None
    parsed = Analysis.model_validate(analysis)
    parts: list[str] = []
    if parsed.consensus:
        parts.append("Consensus: " + "; ".join(parsed.consensus[:3]))
    if parsed.confidence_notes:
        parts.append("Confidence: " + parsed.confidence_notes)
    if parsed.blind_spots:
        parts.append("Blind spots: " + "; ".join(parsed.blind_spots[:3]))
    return "\n".join(parts) if parts else None


def assistant_content_for_turn(turn: dict[str, Any]) -> str:
    assistant = turn.get("assistant", turn.get("prior_answer"))
    if isinstance(assistant, str) and assistant.strip():
        return assistant.strip()
    try:
        summary = _analysis_summary(turn.get("analysis"))
    except Exception:
        summary = None
    if summary:
        return summary
    return "Previous council turn completed, but no final answer or analysis was stored."


def _is_failed_turn(turn: dict[str, Any]) -> bool:
    if "panel_raw" not in turn:
        return False
    panel_raw = turn.get("panel_raw")
    if not isinstance(panel_raw, list) or panel_raw:
        return False
    if turn.get("analysis"):
        return False
    assistant = turn.get("assistant", turn.get("prior_answer"))
    return not (isinstance(assistant, str) and assistant.strip())


def apply_prior_answer(session: dict[str, Any], prior_answer: str | None) -> bool:
    if not prior_answer or not prior_answer.strip():
        return False
    turns = session.get("turns")
    if (
        not isinstance(turns, list)
        or not turns
        or not all(isinstance(turn, dict) for turn in turns)
    ):
        return False
    target = next((turn for turn in reversed(turns) if not _is_failed_turn(turn)), None)
    if target is None or target.get("assistant") == prior_answer:
        return False
    target["assistant"] = prior_answer
    return True


def _user_content(prompt: str, context: str | None = None) -> str:
    return prompt if not context else f"{prompt}\n\nCONTEXT:\n{context}"


def estimate_messages_tokens(
    messages: list[ChatMessage],
    *,
    expected_output_tokens: int = 0,
) -> int:
    message_tokens = sum(estimate_text_tokens(message.content) for message in messages)
    return message_tokens + expected_output_tokens


def _compaction_notice(omitted_turns: int) -> ChatMessage:
    return ChatMessage(
        role="assistant",
        content=f"Earlier council history was compacted; {omitted_turns} turns were omitted.",
    )


def build_messages(
    session: dict[str, Any],
    *,
    system: str,
    prompt: str,
    context: str | None,
    max_history_turns: int,
    context_window: int | None = None,
    expected_output_tokens: int = 0,
    warning_ratio: float = 0.75,
) -> tuple[list[ChatMessage], bool]:
    turns = [turn for turn in session.get("turns", []) if isinstance(turn, dict)]
    kept_turns = turns[-max_history_turns:] if max_history_turns > 0 else []
    omitted = len(turns) - len(kept_turns)

    system_msg = ChatMessage(role="system", content=system)
    current_user_msg = ChatMessage(role="user", content=_user_content(prompt, context))

    prepared_turns: list[tuple[ChatMessage, ChatMessage, int]] = []
    for turn in kept_turns:
        old_prompt = str(turn.get("user") or turn.get("prompt") or "")
        old_context = turn.get("context")
        user_msg = ChatMessage(role="user", content=_user_content(old_prompt, old_context))
        assistant_msg = ChatMessage(role="assistant", content=assistant_content_for_turn(turn))
        turn_tokens = estimate_text_tokens(user_msg.content) + estimate_text_tokens(
            assistant_msg.content
        )
        prepared_turns.append((user_msg, assistant_msg, turn_tokens))

    base_tokens = (
        estimate_text_tokens(system_msg.content)
        + estimate_text_tokens(current_user_msg.content)
        + expected_output_tokens
    )
    kept_tokens = sum(turn_tokens for _, _, turn_tokens in prepared_turns)
    start_index = 0

    if context_window is not None:
        target_tokens = max(1, int(context_window * warning_ratio))
        while start_index < len(prepared_turns):
            notice_tokens = (
                estimate_text_tokens(_compaction_notice(omitted).content) if omitted else 0
            )
            if base_tokens + notice_tokens + kept_tokens <= target_tokens:
                break
            kept_tokens -= prepared_turns[start_index][2]
            start_index += 1
            omitted += 1

    messages: list[ChatMessage] = [system_msg]
    if omitted:
        messages.append(_compaction_notice(omitted))
    for user_msg, assistant_msg, _ in prepared_turns[start_index:]:
        messages.append(user_msg)
        messages.append(assistant_msg)
    messages.append(current_user_msg)
    return messages, omitted > 0


def append_turn(
    session: dict[str, Any],
    *,
    prompt: str,
    context: str | None,
    raw_answers: list[RawAnswer],
    analysis: Analysis | None,
    compacted: bool,
) -> None:
    turns = session.setdefault("turns", [])
    turns.append(
        {
            "user": prompt,
            "context": context,
            "assistant": None,
            "panel_raw": [answer.model_dump() for answer in raw_answers],
            "analysis": analysis.model_dump() if analysis else None,
            "compacted": compacted,
        }
    )
    if len(turns) > PERSISTED_TURNS_CAP:
        del turns[:-PERSISTED_TURNS_CAP]


def clear_sessions(*, thread_id: str | None = None, root: str | Path | None = None) -> int:
    if thread_id is not None:
        path = session_path(thread_id, root=root)
        cleared = 0
        if path.exists():
            path.unlink()
            cleared = 1
        _evict_idle_lock(_lock_key(path))
        return cleared
    base = sessions_root(root)
    resolved_base = _lock_key(base)
    count = 0
    if base.exists():
        for path in base.glob("*.json"):
            path.unlink()
            _evict_idle_lock(_lock_key(path))
            count += 1
    for key in list(_LOCKS):
        if os.path.normcase(str(Path(key).parent)) == resolved_base:
            _evict_idle_lock(key)
    return count


async def clear_sessions_async(
    *, thread_id: str | None = None, root: str | Path | None = None
) -> int:
    if thread_id is not None:
        path = session_path(thread_id, root=root)
        async with session_lock(thread_id, root=root):
            if path.exists():
                path.unlink()
                return 1
            return 0
    base = sessions_root(root)
    resolved_base = _lock_key(base)
    stems_by_key: dict[str, str] = {}
    if base.exists():
        for path in base.glob("*.json"):
            if THREAD_ID_RE.fullmatch(path.stem):
                stems_by_key[_lock_key(path)] = path.stem
    for key in list(_LOCKS):
        lock_path = Path(key)
        if os.path.normcase(str(lock_path.parent)) == resolved_base and lock_path.suffix == ".json":
            if THREAD_ID_RE.fullmatch(lock_path.stem):
                stems_by_key.setdefault(key, lock_path.stem)
    count = 0
    for stem in sorted(stems_by_key.values()):
        path = session_path(stem, root=root)
        async with session_lock(stem, root=root):
            if path.exists():
                path.unlink()
                count += 1
    return count
