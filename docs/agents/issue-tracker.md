# Issue tracker

Where work is tracked, where plans live and where proof is posted. The workflow skills read this page before they create, claim or close work.

## Tracker

All work tracking is strictly local to this repository. The GitHub repository (`FeanorsCodeSL/imladris`) issues, project boards, and pull requests are strictly read-only during automated workflow execution; never create, edit, comment on, transition, or close remote items without an explicit user command.

## Plans

Active efforts live under `plans/<slug>/`:

- `plans/<slug>/investigation.md` — aligned destination, settled decisions, open decisions, exploration evidence, and out-of-scope boundaries.
- `plans/<slug>/spec.md` — agreed truth, numbered user stories (`US-xx`), architectural/behavioral decisions, Story Verification Matrix, and non-goals.
- `plans/<slug>/issues/NN-<ticket-slug>.md` — dependency-ordered local vertical tickets (`Status: Next` -> `Doing` -> `Done`, `Blocked by:`, mapped `US-xx`, verification, resources, and `Documents to update`).

At close-out, update affected repository documentation (including active `docs/adr/` records for built decisions) and delete `plans/<slug>/` in the closing commit so completed temporary plans do not linger.

## Proof Bundles and pull requests

Record close-out verification proof in the final chat response to the user (Gate 1 commands and counts, Gate 2 live proof when required, Gate 3 cross-model review verdict, and residual items). Pushing branches, opening/merging/closing pull requests, and deleting remote branches are strictly human-gated unless explicitly commanded by the user.
