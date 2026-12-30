from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from pydantic import ValidationError

from orchestrator.interfaces import ChatProvider
from orchestrator.json_utils import parse_lenient
from orchestrator.models import Analysis, ChatRequest, RawAnswer, TokenUsage

ANALYSIS_SYSTEM = (
    "You are a deliberation judge. ANALYSE the panel answers; do not curate, merge, "
    "or write a final answer. Preserve contradictions (never smooth them into "
    "consensus), preserve minority-but-plausible claims, and keep every caveat, "
    "assumption, source-limit, or uncertainty that affects the answer. Attribute "
    "contradictions, partial_coverage, and unique_insights to the real provider ids "
    "you were given. Output STRICT JSON only, with this exact shape:\n"
    '{"consensus": ["..."], '
    '"contradictions": [{"topic": "...", "positions": '
    '[{"ids": ["provider-id"], "claim": "..."}]}], '
    '"partial_coverage": [{"ids": ["provider-id"], "point": "..."}], '
    '"unique_insights": [{"id": "provider-id", "insight": "..."}], '
    '"blind_spots": ["..."], "confidence_notes": "..."}'
)


@dataclass
class JudgeOutcome:
    analysis: Analysis | None = None
    analysis_error: str | None = None
    usages: list[tuple[str, TokenUsage]] = field(default_factory=list)
    analysis_text: str = ""


def render_answers(answers: list[RawAnswer]) -> str:
    parts = ["ANSWERS:"]
    for answer in answers:
        parts.append(f"\n[{answer.id}]\n{answer.answer}")
    return "\n".join(parts)


def build_judge_user(question: str, answers: list[RawAnswer]) -> str:
    """The judge's user-message content. Single source of truth so the advisory cost
    estimate counts exactly what the judge is sent (the question plus the answers)."""
    return f"QUESTION:\n{question}\n\n{render_answers(answers)}"


def _is_analysis(candidate: dict[str, Any]) -> bool:
    try:
        Analysis.model_validate(candidate)
    except ValidationError:
        return False
    return True


async def run_deliberation_judge(
    question: str,
    answers: list[RawAnswer],
    analysis_provider: ChatProvider | None,
    *,
    deadline: float,
    max_tokens: int | None = None,
    judge_user: str | None = None,
) -> JudgeOutcome:
    """Run the analysis judge at temperature 0.

    The judge sees real provider ids. If JSON parsing, schema validation, deadline
    enforcement, or provider execution fails, the caller still returns all raw
    answers and records ``meta.judge_error``.
    """
    outcome = JudgeOutcome()
    if not answers:
        outcome.analysis_error = "no successful panel answers to analyse"
        return outcome

    if analysis_provider is None:
        outcome.analysis_error = "no analysis provider configured"
        return outcome

    remaining = deadline - monotonic()
    if remaining <= 0:
        outcome.analysis_error = "overall deadline exceeded"
        return outcome

    user_prompt = judge_user if judge_user is not None else build_judge_user(question, answers)
    try:
        analysis_result = await asyncio.wait_for(
            analysis_provider.complete(
                ChatRequest(
                    system=ANALYSIS_SYSTEM,
                    user=user_prompt,
                    max_tokens=max_tokens,
                    temperature=0,
                ),
                deadline=deadline,
            ),
            timeout=remaining,
        )
    except TimeoutError as exc:
        outcome.analysis_error = str(exc) or "overall deadline exceeded"
        return outcome
    except Exception as exc:
        outcome.analysis_error = str(exc) or type(exc).__name__
        return outcome

    if analysis_result.status != "ok":
        outcome.analysis_error = analysis_result.error or "analysis call failed"
        return outcome

    outcome.usages.append((analysis_result.provider_id, analysis_result.usage))
    outcome.analysis_text = analysis_result.text

    try:
        parsed = parse_lenient(analysis_result.text, accepts=_is_analysis)
    except Exception:
        parsed = None
    if parsed is None:
        outcome.analysis_error = "analysis returned malformed JSON"
        return outcome

    try:
        outcome.analysis = Analysis.model_validate(parsed)
    except Exception as exc:
        outcome.analysis_error = f"analysis schema error: {exc}"
    return outcome
