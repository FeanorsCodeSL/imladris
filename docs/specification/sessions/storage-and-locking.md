# Storage and locking
[Sessions](README.md) · [System specification](../README.md)

Owns on-disk session file layout, `thread_id` validation and path containment, atomic `0600` persistence, `PERSISTED_TURNS_CAP`, refcounted case-normalized per-thread locking, Windows case-variant preservation, synchronous and asynchronous clearing, and store-error degradation. Read this topic when changing `orchestrator/sessions.py` storage or locking, `run_deliberation()` session error handling in `orchestrator/panel.py`, or session-clearing call sites.

## Storage layout and validation

- `DEFAULT_SESSIONS_DIR = "~/.imladris/sessions"` (`orchestrator/sessions.py`). `sessions_root(root)` resolves `root or DEFAULT_SESSIONS_DIR` through `expand_user_path()` (`orchestrator/settings.py`), honoring an explicit `HOME` override before falling back to `Path.home()`.
- `THREAD_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"` (`orchestrator/models.py`, compiled as `THREAD_ID_RE` in `orchestrator/sessions.py`). `validate_thread_id(thread_id)` raises `ValueError("thread_id must match ^[A-Za-z0-9_-]{1,64}$")` on any mismatch.
- `session_path(thread_id, *, root=None)` validates `thread_id`, forms `base / f"{thread_id}.json"`, resolves both `base` and `target` with `resolve(strict=False)`, and raises `ValueError("thread_id resolves outside the sessions directory")` when `resolved_base != resolved_target.parent`.
- Each thread file stores UTF-8 indented JSON with a trailing newline:
  - `thread_id`: canonical string thread identifier.
  - `created`: UNIX epoch float timestamp, defaulted with `time.time()` when absent on load or write.
  - `turns`: list of turn dictionaries, each containing `user`, `context`, `assistant` (`str | None`), `panel_raw` (list of serialized `RawAnswer` dicts), `analysis` (serialized `Analysis` dict or `None`), and `compacted` (`bool`).
- `PERSISTED_TURNS_CAP = 200` (`orchestrator/sessions.py`). Whenever `append_turn()` extends `turns` past `200`, it deletes oldest entries (`del turns[:-PERSISTED_TURNS_CAP]`), keeping the `200` newest turns.

## Atomic writes and permissions

`write_session(data, *, root=None)` writes session state atomically:

1. Extract `thread_id = str(data.get("thread_id") or "")` and compute `path = session_path(thread_id, root=root)`.
2. Create `path.parent` with `mkdir(parents=True, exist_ok=True)` and default `data["created"]` to `time.time()`.
3. Write `json.dumps(data, indent=2) + "\n"` in UTF-8 to sibling temporary file `<thread_id>.json.tmp`.
4. Call `os.chmod(tmp, 0o600)`.
5. Atomically swap the temporary file into place with `os.replace(tmp, path)`.
6. Re-apply `os.chmod(path, 0o600)`, catching `PermissionError`.

## Refcounted locking and Windows preservation

`_LOCKS: dict[str, _LockEntry]` (`orchestrator/sessions.py`) maps `_lock_key(path)` — `os.path.normcase(str(path.resolve(strict=False)))` — to `_LockEntry(lock=asyncio.Lock(), waiters=0)`. `active_session_lock_count()` returns `len(_LOCKS)`.

`session_lock(thread_id, *, root=None)` serializes concurrent turns without retaining unbounded idle lock objects:

1. Compute `key = _lock_key(session_path(thread_id, root=root))`. Because `os.path.normcase()` folds case on Windows, case variants such as `"CaseThread"` and `"casethread"` map to the same lock entry.
2. Fetch or create `_LockEntry()` at `_LOCKS[key]` and increment `entry.waiters`.
3. Await `entry.lock.acquire()`, record `acquired = True`, and yield to the caller.
4. In `finally`, release `entry.lock` if `acquired`, decrement `entry.waiters`, and evict `_LOCKS.pop(key, None)` only when `entry.waiters == 0`, `not entry.lock.locked()`, and `_LOCKS.get(key) is entry`. Cancelled waiters decrement `waiters` without disturbing an active holder or other queued waiters.

`load_session(thread_id, *, root=None)` preserves existing history across case-insensitive filesystems via `_matches_stored_thread_id()`:

1. Compute `path = session_path(thread_id, root=root)`. If `path` does not exist, return `{"thread_id": thread_id, "created": time.time(), "turns": []}`.
2. Parse UTF-8 JSON and require `isinstance(data, dict)`, `isinstance(data.get("turns"), list)`, and `all(isinstance(turn, dict) for turn in turns)`.
3. Verify `stored_id = data.get("thread_id")`:
   - Accept immediately when `stored_id == thread_id`.
   - On case differences, require `isinstance(stored_id, str)`, `stored_id.casefold() == thread_id.casefold()`, `THREAD_ID_RE.fullmatch(stored_id)`, and `path.samefile(session_path(stored_id, root=root))` returning `True` (catching `OSError` as `False`).
   - Reject all other mismatches with `ValueError("session file is malformed")`.
4. Return `data` with its stored canonical `data["thread_id"]` preserved so subsequent `write_session(session)` calls retain the original thread identifier and history rather than overwriting the file as corrupt.

## Clearing

Imladris retains session files until an explicit clear call removes them; there is no automatic cross-thread expiry or disk pruning.

`clear_sessions_async(*, thread_id=None, root=None) -> int` backs MCP `imladris_clear_sessions` (`orchestrator/mcp_server.py`):

1. When `thread_id` is supplied, validate `session_path(thread_id, root=root)`, acquire `session_lock(thread_id, root=root)`, unlink the file if it exists, and return `1` or `0`.
2. When `thread_id` is `None`, collect valid `THREAD_ID_RE` stems from both `base.glob("*.json")` on disk and active `_LOCKS` keys whose normalized parent matches `_lock_key(base)` and suffix is `.json` (capturing in-flight first turns whose file is not on disk yet), deduplicating by normalized lock key.
3. For each stem in sorted order, acquire `session_lock(stem, root=root)`, unlink the file if present, and increment the cleared count.

`clear_sessions(*, thread_id=None, root=None) -> int` backs CLI `imladris clear-sessions [thread_id]` (`orchestrator/cli/app.py`):

1. When `thread_id` is supplied, validate `session_path(thread_id, root=root)`, unlink the file if present, call `_evict_idle_lock(_lock_key(path))` (leaving any locked or contended entry intact), and return `1` or `0`.
2. When `thread_id` is `None`, unlink every `*.json` file under `sessions_root(root)`, evict each file's idle lock, then scan `_LOCKS` to evict any remaining idle lock entries under that normalized directory.

Error handling at the two call sites differs by surface:

- `clear_sessions_command()` (`orchestrator/cli/app.py`) catches `ValueError` on an invalid `thread_id`, writes `Invalid thread_id: ...` to stderr, and returns exit code `1`.
- `imladris_clear_sessions()` (`orchestrator/mcp_server.py`) lets `ValueError` propagate as a FastMCP tool error, whereas `imladris()` catches `ValueError` on invalid `DeliberateRequest.thread_id` and returns a typed `DeliberationResponse` with `meta.failure = "unexpected_error"`.

## Store degradation and egress boundaries

Inside `run_deliberation()` (`orchestrator/panel.py`):

1. Pre-flight validation (`_preflight()` and `_resolve_local_only_client()`) runs before `session_lock(request.thread_id)`. Depth-cap, unknown or undefined empty preset, bad panel, off-prem `local-only`, and proxy-capable client errors return without reading or mutating any session file.
2. Within `session_lock(request.thread_id)`, `load_session()` and `apply_prior_answer()` run inside one load-error guard. If either raises any exception (corrupt JSON, malformed payload, non-object turn entry, mismatched `thread_id`, or I/O error), `run_deliberation()` starts from `{"thread_id": request.thread_id, "turns": []}`, sets `session_warning = f"session load failed: {type(exc).__name__}"`, runs the deliberation, and attaches `response.meta["session_warning"]`.
3. After `_run_deliberation()` returns, when `response.meta.get("ok", 0) > 0`, `run_deliberation()` appends the turn via `append_turn()` and persists via `write_session(session)`. When `response.meta.get("ok", 0) == 0`, `append_turn()` is skipped and `write_session(session)` runs only when `apply_prior_answer()` updated the preceding succeeded turn ([Replay and compaction](replay-and-compaction.md)). If `write_session()` raises any exception, `run_deliberation()` still returns the deliberation response and records `f"session write failed: {type(exc).__name__}"` in `response.meta["session_warning"]`. When both load and write fail in the same turn, both messages are joined with `"; "`.

Egress boundary: the JSON file stays on the MCP host under `~/.imladris/sessions/`, while panel calls send reconstructed prior turns to each selected panel provider and the analysis judge receives the question plus successful panel answers. Keeping session history and answers fully on-prem requires both an all-local panel and a local (or unset) analysis judge; selecting the `local-only` preset enforces those checks fail-closed and disables environment proxy inheritance ([Configuration](../configuration/README.md)).

## Limits

- `thread_id` must match `^[A-Za-z0-9_-]{1,64}$` (1 to 64 ASCII letters, digits, underscores, or hyphens).
- Each thread file holds at most `PERSISTED_TURNS_CAP = 200` turns; older turns are dropped on `append_turn()`.
- No automatic time-based or cross-thread size pruning runs; operators remove threads explicitly.
- On POSIX, `os.chmod(..., 0o600)` restricts file permissions to the owner; on Windows, `os.chmod` sets only the read-only bit and relies on user-profile ACLs.
- `clear_sessions_async(thread_id=None)` unlinks only `*.json` files whose stem matches `THREAD_ID_RE`, while `clear_sessions(thread_id=None)` unlinks all `*.json` files in `sessions_root(root)`.

## Decisions

- [Lifespan-Scoped HTTP Client, Refcounted Session Locks, and Cached Catalog Index](../../adr/0003-lifespan-http-client-and-refcounted-session-locks.md)
- [Local JSON Council Sessions with Explicit Clearing](../../adr/0300-local-json-sessions-with-explicit-clearing.md)
