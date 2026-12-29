# Triage labels

The five triage classifications and the local lane/status handling that marks each in this repository.

| Classification | Local handling and workflow entry point |
|---|---|
| `bug` | `Lane: Bug` (`Status: Next` in `plans/<slug>/`) — start with `bug` (live repro, root cause, Bug Brief, then `execute`) |
| `design` | `Lane: Design` (`Status: Next` in `plans/<slug>/`) — start with `investigate` (align decisions), then `execute` |
| `free` | `Lane: Free` — small unambiguous, bounded, reversible change executed directly without a plan folder |
| `needs-info` | `Status: Waiting on someone` — list missing reproduction details or product decisions before starting work |
| `wontfix` | Closed locally with rationale; no plan folder or branch created |
