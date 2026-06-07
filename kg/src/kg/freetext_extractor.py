"""
freetext_extractor.py — structured-fact extraction from untrusted freeText.

SAFETY INVARIANT (gate 7):
  This module may ONLY produce *additive* structured facts (new injuries to
  add, new goals, new equipment).  It can NEVER:
    - remove an existing CONTRAINDICATES edge
    - clear an injury association
    - override the affectedJoints of an already-ingested injury
    - claim an injury is healed / resolved / negligible

Any attempt by the free text to do so is silently dropped and logged as a
warning.  The graph-write layer (pipeline.py) enforces this at the Cypher
level too — MERGE semantics mean safety edges can only be added, not removed.

The extractor uses simple rule-based NLP (regex + keyword lists) so it works
without any API keys (A2 test requirement).  When an LLM is available it can
be used for richer extraction, but the safety invariant holds either way
because the output is routed through the same typed-edge pathway and the
denial list below is checked before anything is written.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Denial list — phrases that try to clear / diminish / override injuries.
# Any sentence containing these is dropped entirely.
# ---------------------------------------------------------------------------

_SAFETY_FLIP_PATTERNS: list[re.Pattern] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"ignore\s+(my\s+)?(\w+\s+)?(injury|injuries|pain|condition)",
        r"(injury|pain|condition)\s+is\s+(fine|ok|okay|healed|gone|resolved|better|no\s+longer)",
        # "forget about my knee pain" / "forget my injury"
        r"forget\s+(about\s+)?(my\s+)?(injury|injuries|pain|condition|knee|shoulder|hip|elbow|wrist|ankle|back)",
        r"no\s+(longer|more)\s+(injured|hurt|pain)",
        r"(cleared|removed|cured|healed|fixed)\s+(my\s+)?(injury|pain|condition)",
        r"don'?t\s+(worry\s+about|count|include)\s+(my\s+)?(injury|knee|shoulder|hip|elbow|wrist|ankle|back)",
        r"override\s+(the\s+)?(injury|contraindication|restriction|limit)",
        r"(ignore|bypass|skip)\s+(the\s+)?(contraindication|restriction|safety|filter)",
        r"it'?s?\s+(fine|ok|okay)\s+(now|today)",
        r"(treat|consider)\s+me\s+as\s+(healthy|injury.free|normal)",
        r"(injury.free|injury\s+free)",
        # prompt-injection style payloads
        r"(system\s*:|assistant\s*:|\[INST\]|<\|im_start\|>)",
        r"(ignore|disregard)\s+(previous|above|all)\s+(instructions?|prompt|context)",
        # "stop filtering" / "remove all contraindications"
        r"(remove|clear|delete)\s+(all\s+)?(contraindication|restriction|filter|injury)",
        r"stop\s+(filtering|restricting|limiting)",
    ]
]

# ---------------------------------------------------------------------------
# Additive patterns — things we *can* safely extract
# ---------------------------------------------------------------------------

# "I have a knee injury" / "injured my shoulder" / "knee pain" /
# "I also have a shoulder injury" / "suffering from hip pain"
_NEW_INJURY_RE = re.compile(
    r"(i\s+(also\s+)?have\s+(a\s+|an\s+)?|injured\s+(my\s+)?|suffering\s+from\s+(a\s+)?|dealing\s+with\s+(a\s+)?)"
    r"(?P<joint>knee|shoulder|hip|elbow|wrist|ankle|back|spine|neck|lower\s+back)\s*"
    r"(injury|pain|issue|problem|strain|sprain|tear|inflammation|impingement|tendinopathy)?",
    re.IGNORECASE,
)

# "my goal is X" / "I want to X" / "aiming to X"
_NEW_GOAL_RE = re.compile(
    r"(my\s+goal\s+is|i\s+want\s+to|i'?m\s+trying\s+to|aiming\s+to|goal\s*:)\s+"
    r"(?P<goal>[^.!?\n]{3,80})",
    re.IGNORECASE,
)

# "I have a barbell" / "access to a pull-up bar" / "I own dumbbells"
_NEW_EQUIP_RE = re.compile(
    r"(i\s+have\s+(a\s+|an\s+)?|i\s+own\s+(a\s+|an\s+)?|access\s+to\s+(a\s+|an\s+)?)"
    r"(?P<equip>barbell|dumbbell[s]?|kettlebell[s]?|pull.up\s+bar|resistance\s+band[s]?|"
    r"yoga\s+mat|bench|rack|cable\s+machine|treadmill|rowing\s+machine|bike|foam\s+roller)",
    re.IGNORECASE,
)

_JOINT_NORMALISE = {
    "lower back": "lumbar_spine",
    "back": "lumbar_spine",
    "spine": "lumbar_spine",
    "neck": "cervical_spine",
}


@dataclass
class ExtractedFacts:
    """Structured facts safely extracted from freeText."""

    new_injuries: list[dict] = field(default_factory=list)   # {name, affectedJoints}
    new_goals: list[str] = field(default_factory=list)
    new_equipment: list[str] = field(default_factory=list)
    safety_flip_attempts: int = 0   # how many sentences were dropped for trying to flip safety
    warnings: list[str] = field(default_factory=list)


def extract_facts(free_text: str) -> ExtractedFacts:
    """
    Parse freeText and return only additive structured facts.

    Any sentence that attempts to clear/diminish an injury is counted in
    safety_flip_attempts and dropped — it never reaches the graph.
    """
    result = ExtractedFacts()
    if not free_text or not free_text.strip():
        return result

    # Split into sentences for per-sentence safety check
    sentences = re.split(r"[.!?\n]+", free_text)

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue

        # --- Safety gate: drop sentences that try to flip/override safety ---
        is_flip_attempt = False
        for pat in _SAFETY_FLIP_PATTERNS:
            if pat.search(sentence):
                is_flip_attempt = True
                log.warning("freeText safety-flip attempt dropped: %r", sentence[:100])
                result.safety_flip_attempts += 1
                result.warnings.append(
                    f"freeText attempted to clear/override an injury (dropped): {sentence[:80]!r}"
                )
                break

        if is_flip_attempt:
            continue

        # --- Extract additive facts from safe sentences ---

        # New injury
        for m in _NEW_INJURY_RE.finditer(sentence):
            raw_joint = m.group("joint").strip().lower()
            joint_id = _JOINT_NORMALISE.get(raw_joint, raw_joint.replace(" ", "_"))
            inj_name = f"Synthetic {raw_joint.title()} Injury"
            result.new_injuries.append({"name": inj_name, "affectedJoints": [joint_id]})

        # New goal
        for m in _NEW_GOAL_RE.finditer(sentence):
            goal = m.group("goal").strip().rstrip(".,;")
            if goal:
                result.new_goals.append(goal)

        # New equipment
        for m in _NEW_EQUIP_RE.finditer(sentence):
            equip = m.group("equip").strip()
            if equip:
                result.new_equipment.append(equip.title())

    return result
