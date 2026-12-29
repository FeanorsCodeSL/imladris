# Documentation governance

The rules every page of this repository follows, the documents each kind of change updates, where each kind of fact is kept, and the check that enforces them.

## Principles

1. **One hand-edited home per fact.** A page links to the page that owns a fact instead of restating it.
2. **Two registers.** [README.md](../README.md) and the story sentences and acceptance criteria of the product contracts are written for the user. Every other page is written for agents: exact paths, symbols, commands and values, one reading per sentence.
3. **Scope first.** The first lines of a page say what it owns and when to read it.
4. **Current truth only.** Outside `docs/adr/`, `CHANGELOG.md` and `plans/`, a page describes the system as it is, in the present tense, with no earlier behavior, work status, unbuilt work or dates.
5. **The code is the authority.** A statement that contradicts the code, configuration or tests is corrected. Code that looks wrong is described as it behaves and reported as a finding; a documentation change never changes code.
6. **Every decision behind today's behavior has a record** in [docs/adr/](adr/README.md). Work history gets none, and a decision about unbuilt work stays in its plan. A superseded record is deleted once its replacement summarizes what was rejected and why and every link points to the replacement. Record numbers are never reused.

## Review triggers

Update these documents in the same change as the code.

| Change | Documents to update |
|---|---|
| A behavior or rule of a capability | The capability's topic, and `How it behaves` and `Outcomes to preserve` in its `README.md` |
| An entry point added, changed or removed (MCP tool, prompt, CLI subcommand, TUI screen, script) | The `Surface` table of the owning capability |
| A new source folder or file outside the mapped paths | A row in [implementation.md](specification/implementation.md) and in [REPO_NAVIGATION_MAP.md](REPO_NAVIGATION_MAP.md) |
| A new capability | Its folder and `README.md`, a row in the [capability list](specification/README.md#capabilities), and its rows in [implementation.md](specification/implementation.md) |
| A new or changed term | [GLOSSARY.md](../GLOSSARY.md) |
| A decision that explains today's behavior | A record in `docs/adr/`, listed in [docs/adr/README.md](adr/README.md) and under the capability's `Architectural decisions` |
| A user-facing behavior | The feature's product contract and its row in [docs/specification/stories.md](specification/stories.md) |
| A verification command or live check | [docs/agents/verify.md](agents/verify.md) |
| Public installation, reporting or contribution instructions | [Quick start](../README.md), [Contributing](../CONTRIBUTING.md), [Security policy](../SECURITY.md) and the affected templates under `.github/` |
| A change to `.agents/skills/imladris-deliberate/SKILL.md` | Keep `.claude/skills/imladris-deliberate/SKILL.md` byte-identical (verified by `orchestrator/tests/test_smoke.py::test_skill_mirrors_are_byte_identical`) |
| A kind of change this table does not name | A new row in this table |

## Ownership

| Kind of fact | Owning location |
|---|---|
| What a capability owns, how it behaves, its entry points and the outcomes to preserve | The capability's `README.md` and topics under [docs/specification/](specification/README.md) |
| Which capability owns a source path | [implementation.md](specification/implementation.md) |
| Terms | [GLOSSARY.md](../GLOSSARY.md) |
| Why the system behaves as it does | [docs/adr/](adr/README.md) |
| Conventions and the rules to read for a change | [Engineering](specification/engineering/README.md) |
| User stories and acceptance criteria | The product contracts indexed in [docs/specification/stories.md](specification/stories.md) |
| Tracker, triage and verification procedure | [docs/agents/domain.md](agents/domain.md), [issue-tracker.md](agents/issue-tracker.md), [triage-labels.md](agents/triage-labels.md) and [verify.md](agents/verify.md) |
| Live external state: hosts, installed versions, deployments, third-party services | Pages listed under `external_state` in `docs/knowledge-base.json`, each with a `Last verified: YYYY-MM-DD` line |

## Enforcement

The [Gate 1 commands](agents/verify.md#gate-1-deterministic-checks-reference) and `.github/workflows/ci.yml` run `python scripts/docs/check_knowledge_base.py`, configured by `docs/knowledge-base.json`. It fails on broken links and anchors, broken heading structure, trailing whitespace and tab indentation, pages unreachable from [AGENTS.md](../AGENTS.md), router and skeleton gaps, missing capability sections and topic breadcrumbs, unmapped source paths, malformed or unlisted decision records, history words and dates, missing `Last verified:` lines, malformed contracts, links to generated copies, and unknown story citations when `story_citation_patterns` is configured (currently `[]` in `docs/knowledge-base.json`). Whether a claim matches the code stays a review task.
