"""CDS/SaMD guardrails — wellness/coaching boundary enforcement.

Loads LANGUAGE_POLICY.yaml, checks member-facing text for banned clinical language,
detects urgent symptoms in coach asks, and exposes constants for API disclaimers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

_DOCS_DIR = Path(__file__).resolve().parents[2] / "docs"
POLICY_PATH = _DOCS_DIR / "LANGUAGE_POLICY.yaml"

EMERGENCY_DISCLAIMER = (
    "This sounds like it may need urgent medical attention. This coaching tool "
    "cannot assess emergencies or provide medical triage. If you are experiencing "
    "severe or sudden symptoms, call emergency services (911 in the US) or go to "
    "the nearest emergency room."
)

PRODUCT_DISCLAIMER = (
    "Future coaching tools provide exercise programming and operational member "
    "context for coaches — not medical diagnosis, treatment, or emergency triage. "
    "Lab and biomarker data, when shown, is descriptive and coach-framed only."
)

COACHING_BOUNDARY_SYSTEM = (
    "PRODUCT BOUNDARY (non-regulatory coaching): You are a coach-facing exercise "
    "programming assistant, NOT a clinician. Do NOT diagnose, prescribe, treat, "
    "cure, or prevent disease. Do NOT interpret labs or biomarkers as medical "
    "verdicts. Do NOT direct medication changes or emergency triage. Graph "
    "Condition nodes represent movement constraints for programming — not clinical "
    "diagnoses. Use descriptive, coach-framed language only."
)


@dataclass(frozen=True)
class GuardrailResult:
    """Outcome of a language-policy check."""

    passed: bool
    violations: list[str] = field(default_factory=list)
    matched_patterns: list[str] = field(default_factory=list)


def _parse_simple_yaml(text: str) -> dict:
    """Minimal YAML subset parser (no PyYAML dependency).

    Handles top-level keys, list-of-dicts with id/pattern/reason, and string lists.
    Sufficient for LANGUAGE_POLICY.yaml's fixed structure.
    """
    data: dict = {}
    current_key: str | None = None
    current_list: list | None = None
    current_item: dict | None = None
    in_scalar_block = False
    scalar_lines: list[str] = []

    def _flush_scalar() -> None:
        nonlocal in_scalar_block, scalar_lines
        if in_scalar_block and current_key is not None:
            data[current_key] = " ".join(scalar_lines).strip()
        in_scalar_block = False
        scalar_lines = []

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if stripped.endswith(":") and not stripped.startswith("-") and ": " not in stripped:
            _flush_scalar()
            key = stripped[:-1]
            current_key = key
            current_list = []
            data[key] = current_list
            current_item = None
            continue

        if current_key == "intended_use" and stripped.startswith(">"):
            in_scalar_block = True
            rest = stripped[1:].strip()
            if rest:
                scalar_lines.append(rest)
            continue

        if in_scalar_block:
            if line.startswith("  ") or not stripped.endswith(":"):
                scalar_lines.append(stripped)
                continue
            _flush_scalar()

        if stripped.startswith("- id:"):
            if current_list is None:
                current_list = []
                data[current_key or ""] = current_list
            current_item = {"id": stripped.split(":", 1)[1].strip()}
            current_list.append(current_item)
            continue

        if stripped.startswith("- ") and ": " not in stripped[2:]:
            val = stripped[2:].strip().strip("'\"")
            if current_list is None:
                current_list = []
                data[current_key or ""] = current_list
            current_list.append(val)
            continue

        if current_item is not None and ": " in stripped:
            k, v = stripped.split(":", 1)
            current_item[k.strip()] = v.strip().strip("'\"")

    _flush_scalar()
    return data


@lru_cache(maxsize=1)
def load_policy(path: Path | None = None) -> dict | None:
    """Load and cache the language policy YAML. Returns None if unreadable (fail-closed)."""
    p = path or POLICY_PATH
    try:
        return _parse_simple_yaml(p.read_text(encoding="utf-8"))
    except OSError:
        return None


def _compile_patterns(policy: dict, *keys: str) -> list[tuple[str, re.Pattern[str], str]]:
    compiled: list[tuple[str, re.Pattern[str], str]] = []
    for key in keys:
        for entry in policy.get(key, []):
            if isinstance(entry, dict):
                pid = entry.get("id", key)
                pattern = entry["pattern"]
                reason = entry.get("reason", "policy violation")
            else:
                continue
            compiled.append((pid, re.compile(pattern, re.IGNORECASE), reason))
    return compiled


def check_banned_language(text: str, *, include_biomarker: bool = True) -> GuardrailResult:
    """Scan text against banned clinical / CDS language patterns."""
    if not text or not text.strip():
        return GuardrailResult(passed=True)

    policy = load_policy()
    if policy is None:
        return GuardrailResult(
            passed=False,
            violations=["policy_unavailable: language policy could not be loaded"],
        )

    keys = ["banned_patterns"]
    if include_biomarker:
        keys.append("biomarker_banned_patterns")
    patterns = _compile_patterns(policy, *keys)

    violations: list[str] = []
    matched: list[str] = []
    for pid, regex, reason in patterns:
        if regex.search(text):
            violations.append(f"{pid}: {reason}")
            matched.append(pid)

    return GuardrailResult(
        passed=len(violations) == 0,
        violations=violations,
        matched_patterns=matched,
    )


def is_urgent_symptom(ask: str) -> bool:
    """True when the ask contains an urgent symptom substring (case-insensitive)."""
    if not ask:
        return False
    lowered = ask.lower()
    policy = load_policy()
    for symptom in (policy or {}).get("urgent_symptoms", []):
        if isinstance(symptom, str) and symptom.lower() in lowered:
            return True
    return False


def scan_response_texts(*texts: str) -> GuardrailResult:
    """Check multiple text fields; fails if any violate the policy."""
    combined_violations: list[str] = []
    combined_matched: list[str] = []
    for text in texts:
        result = check_banned_language(text or "")
        combined_violations.extend(result.violations)
        combined_matched.extend(result.matched_patterns)
    return GuardrailResult(
        passed=len(combined_violations) == 0,
        violations=combined_violations,
        matched_patterns=combined_matched,
    )
