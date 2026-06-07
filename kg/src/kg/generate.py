"""Generation — Generator protocol + a deterministic stub + a real Anthropic impl.

The `generate` node of the runtime calls a `Generator` to turn a
RetrievedContextSlice into a structured workout (warmup/main/cooldown). Two
implementations:

  * DeterministicStubGenerator — builds the workout straight from the slice's
    POST-safety-filter candidate set. No LLM, no network — this is what TESTS
    use, so the whole pipeline runs hermetically.
  * BedrockGenerator — a REAL Generator: Anthropic Claude via Amazon Bedrock
    (model='anthropic.claude-sonnet-4-6'). NEVER called in tests; imports lazily,
    needs no creds to import. Bedrock keeps inference in-account under the AWS BAA
    (docs/ADR_HIPAA_DEPLOYMENT.md) and proves the seam is LLM-swappable.

CRITICAL invariant for BOTH: the generator may only ever select from the slice's
`candidateExercises` (which are already POST-safety-filter). A generator MUST NOT
fabricate exercise ids or reach around the safety closure. The runtime
re-validates the generator's output against the contraindicated set as a
defense-in-depth gate (retry/degrade on violation).
"""

from __future__ import annotations

import os
from typing import Protocol, runtime_checkable

from kg.guardrails import COACHING_BOUNDARY_SYSTEM, check_banned_language
from kg.models import (
    RetrievedContextSlice,
    WorkoutBlock,
    WorkoutExercise,
)


class GuardrailViolation(Exception):
    """Raised when LLM output violates the coaching language policy."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__(f"guardrail_violation: {', '.join(violations)}")

# Bedrock model id for Claude (anthropic. provider prefix). Some regions/accounts
# require the cross-region inference-profile form (e.g. "us.anthropic.claude-sonnet-4-6");
# override via BEDROCK_MODEL_ID. Creds + region come from the standard AWS chain.
BEDROCK_MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "anthropic.claude-sonnet-4-6")


@runtime_checkable
class Generator(Protocol):
    """Turns a safety-filtered slice into a structured workout plan."""

    def generate_workout(self, slice_: RetrievedContextSlice) -> list[WorkoutBlock]:
        """Build warmup/main/cooldown blocks from the slice's candidates ONLY."""
        ...


def _split_for_blocks(candidates: list) -> tuple[list, list, list]:
    """Deterministically partition ranked candidates into the 3 phases.

    Highest-ranked go to `main`; the next tier seeds warmup/cooldown. With few
    candidates the split stays sane (main always non-empty if any exist).
    """
    if not candidates:
        return [], [], []
    if len(candidates) == 1:
        return [], candidates[:1], []
    if len(candidates) == 2:
        return candidates[1:2], candidates[:1], []
    # 3+ : main = top half, warmup = 1 lighter, cooldown = 1 lighter.
    main_count = max(1, len(candidates) // 2)
    main = candidates[:main_count]
    rest = candidates[main_count:]
    warmup = rest[:1]
    cooldown = rest[1:2]
    return warmup, main, cooldown


def _to_workout_exercise(scored, **kw) -> WorkoutExercise:
    return WorkoutExercise(exerciseId=scored.exerciseId, name=scored.name, **kw)


class DeterministicStubGenerator:
    """No-LLM Generator — builds the workout straight from the slice (used in tests)."""

    def generate_workout(self, slice_: RetrievedContextSlice) -> list[WorkoutBlock]:
        # Build ONLY from the slice's post-safety-filter candidates. Sort by
        # score desc, then id, for a fully deterministic plan.
        candidates = sorted(
            slice_.candidateExercises,
            key=lambda s: (-s.score, s.exerciseId),
        )
        warmup, main, cooldown = _split_for_blocks(candidates)

        blocks: list[WorkoutBlock] = []
        if warmup:
            blocks.append(
                WorkoutBlock(
                    phase="warmup",
                    exercises=[
                        _to_workout_exercise(s, sets=1, reps="10", rest="30s")
                        for s in warmup
                    ],
                )
            )
        blocks.append(
            WorkoutBlock(
                phase="main",
                exercises=[
                    _to_workout_exercise(s, sets=3, reps="8-12", rest="90s")
                    for s in main
                ],
            )
        )
        if cooldown:
            blocks.append(
                WorkoutBlock(
                    phase="cooldown",
                    exercises=[
                        _to_workout_exercise(s, sets=1, reps="hold 30s", rest="—")
                        for s in cooldown
                    ],
                )
            )
        return blocks


class BedrockGenerator:
    """Real LLM Generator — Anthropic Claude via Amazon Bedrock. NEVER called in tests.

    Imports lazily so the module loads with no AWS creds and without the SDK
    being exercised (test/build stay hermetic). A non-streaming structured call
    is appropriate: the workout JSON is small (well under any timeout). Bedrock
    keeps inference in-account under the AWS BAA (docs/ADR_HIPAA_DEPLOYMENT.md) —
    auth is the standard AWS credential chain (IAM role in prod, never a key in
    code; ADR #6), region from AWS_REGION. The candidate set is the ONLY menu the
    model may pick from — the system prompt constrains it, and the runtime
    re-validates the result against the contraindicated set regardless.
    """

    def __init__(self, model: str = BEDROCK_MODEL_ID, aws_region: str | None = None) -> None:
        self._model = model
        self._aws_region = aws_region or os.getenv("AWS_REGION")

    def generate_workout(self, slice_: RetrievedContextSlice) -> list[WorkoutBlock]:
        import json

        from anthropic import AnthropicBedrock  # lazy import — keeps test/build hermetic

        # Creds resolve via the standard AWS chain (IAM role / env / profile);
        # no API key in code (ADR #6 — secrets via Secrets Manager / role).
        client = (
            AnthropicBedrock(aws_region=self._aws_region)
            if self._aws_region
            else AnthropicBedrock()
        )

        menu = [
            {"exerciseId": s.exerciseId, "name": s.name, "score": s.score}
            for s in slice_.candidateExercises
        ]
        system = (
            f"{COACHING_BOUNDARY_SYSTEM} "
            "You are a coaching engine. Build a workout using ONLY exercises from "
            "the provided candidate menu — these are already injury-safe for this "
            "member (a deterministic graph traversal removed every contraindicated "
            "exercise). NEVER invent an exerciseId not in the menu. Return STRICT "
            "JSON: {\"blocks\": [{\"phase\": \"warmup|main|cooldown\", "
            "\"exercises\": [{\"exerciseId\": str, \"name\": str, \"sets\": int, "
            "\"reps\": str, \"rest\": str}]}]}."
        )
        user = json.dumps(
            {
                "ask": "Build a balanced session from the safe candidates.",
                "candidateMenu": menu,
                "contraindicatedExerciseIds": slice_.contraindicatedExerciseIds,
            }
        )

        # Non-streaming structured call. Sonnet 4.6: no budget_tokens /
        # temperature (use adaptive thinking only if needed — omitted here, the
        # task is short and deterministic-friendly). max_tokens kept modest.
        response = client.messages.create(
            model=self._model,
            max_tokens=4000,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = next(
            (b.text for b in response.content if getattr(b, "type", None) == "text"),
            "{}",
        )
        guard = check_banned_language(text)
        if not guard.passed:
            raise GuardrailViolation(guard.violations)
        data = json.loads(text)

        allowed = {s.exerciseId for s in slice_.candidateExercises}
        names = {s.exerciseId: s.name for s in slice_.candidateExercises}
        blocks: list[WorkoutBlock] = []
        for raw in data.get("blocks", []):
            phase = raw.get("phase")
            if phase not in ("warmup", "main", "cooldown"):
                continue
            exercises: list[WorkoutExercise] = []
            for ex in raw.get("exercises", []):
                ex_id = ex.get("exerciseId")
                # Defense-in-depth: drop anything the model invented off-menu.
                if ex_id not in allowed:
                    continue
                exercises.append(
                    WorkoutExercise(
                        exerciseId=ex_id,
                        name=ex.get("name") or names[ex_id],
                        sets=ex.get("sets"),
                        reps=ex.get("reps"),
                        rest=ex.get("rest"),
                    )
                )
            if exercises:
                blocks.append(WorkoutBlock(phase=phase, exercises=exercises))
        return blocks
