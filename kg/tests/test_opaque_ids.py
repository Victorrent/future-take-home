"""Identifier privacy: graph node ids are OPAQUE — PII lives only in props.

Regression for the seed-id defect where the member id embedded "JORDAN" and the
coach id embedded "SAM", names that then propagated into every derived node id
(adh_/sleep_/wkt_/churn_ via _slug(member_id) and prac_ via the coach_id). An
opaque ULID-format id structurally cannot spell a name; the member's name must
appear ONLY in node props (profile.name -> Member.props["name"]).
"""

from __future__ import annotations

import json
import pathlib
import typing

from kg.ingest import load_graph
from kg.models import NodeType

_NAME_SUBSTRINGS = ("jordan", "rivera", "sam")

# Every member-or-coach name + archetype token that must never appear inside an
# opaque id across ALL profiles in data/members/.
_PROFILE_NAME_SUBSTRINGS = (
    "jordan", "rivera", "sam",
    "caleb", "nguyen", "iron", "run",
    "alicia", "patel", "cf", "startup", "crossfit",
    "miles", "thompson", "athlete", "skate", "d1",
)

# Tokens that are pure hex (0-9a-f) collide with random ULID/UUID node ids by
# chance, so they carry signal ONLY in human-authored profile SLUGS — not in the
# random-id node scan. Everything else is a real WORD that cannot occur in random
# hex, so a hit anywhere in the graph is a genuine leak.
_HEX_AMBIGUOUS = frozenset(s for s in _PROFILE_NAME_SUBSTRINGS if set(s) <= set("0123456789abcdef"))
_NODE_ID_SUBSTRINGS = tuple(s for s in _PROFILE_NAME_SUBSTRINGS if s not in _HEX_AMBIGUOUS)

_MEMBERS_DIR = pathlib.Path(__file__).resolve().parents[1] / "data" / "members"


def _node_type_literals() -> list[str]:
    out: list[str] = []
    stack = [NodeType]
    while stack:
        t = stack.pop()
        if typing.get_origin(t) is typing.Literal:
            out.extend(typing.get_args(t))
        else:
            stack.extend(typing.get_args(t))
    return out


def _all_node_ids(read) -> list[str]:
    return [n.id for t in _node_type_literals() for n in read.nodes_by_type(t)]


def test_no_node_id_embeds_a_name() -> None:
    read = load_graph().read()
    ids = _all_node_ids(read)
    assert ids, "graph produced no nodes"
    offenders = {
        nid: sub
        for nid in ids
        for sub in _NAME_SUBSTRINGS
        if sub in nid.lower()
    }
    assert not offenders, f"node ids leak a name substring: {offenders}"


# Persona/archetype tokens that must never appear in ANY id — distinct from the
# coincidental substrings of legitimate clinical/equipment WORDS below. "run" is a
# substring of "Running Shoes" (real equipment); "patel" of "patellofemoral pain"
# (a real SNOMED-aligned term, data/member-context.json:43). Those full words are
# clinical labels, not the member's identity, so they are allowlisted — the guard
# flags persona/name tokens, not every substring collision.
_CLINICAL_TERM_WHOLE_WORDS = ("running", "patellofemoral")


def _strip_clinical(text: str) -> str:
    out = text
    for word in _CLINICAL_TERM_WHOLE_WORDS:
        out = out.replace(word, "")
    return out


def test_no_node_id_embeds_a_name_full_graph() -> None:
    """Across the FULL multi-member graph, NO node id of ANY type may spell a
    member-or-coach name/persona token. Names and archetypes live only in props.
    Legitimate clinical/equipment WORDS (running, patellofemoral) are allowlisted
    so their coincidental substrings (run, patel) don't read as a name leak."""
    read = load_graph().read()
    assert len(read.nodes_by_type("Member")) == 4, "all four members must ingest"
    offenders = {
        nid: sub
        for nid in _all_node_ids(read)
        for sub in _NODE_ID_SUBSTRINGS
        if sub in _strip_clinical(nid.lower())
    }
    assert not offenders, f"node ids leak a name/persona substring: {offenders}"


def test_member_name_lives_in_props_only() -> None:
    """The name is not lost in the fix: it persists as a Member prop."""
    read = load_graph().read()
    members = read.nodes_by_type("Member")
    assert members, "no Member node materialized"
    names = " ".join(str(m.props.get("name", "")) for m in members).lower()
    assert "jordan" in names and "rivera" in names


def _member_profiles() -> list[tuple[str, dict]]:
    paths = sorted(_MEMBERS_DIR.glob("*.json"))
    assert paths, f"no member profiles in {_MEMBERS_DIR}"
    return [(p.name, json.loads(p.read_text())["profile"]) for p in paths]


def _profile_ids(prof: dict) -> list[str]:
    ids = [str(prof[f]) for f in ("id", "coach_id") if prof.get(f)]
    ids += [str(g["id"]) for g in prof.get("goals", []) if g.get("id")]
    return ids


def test_no_profile_id_embeds_a_name() -> None:
    """Across all four members/*.json, no profile id (profile.id, coach_id, or any
    goals[].id) may contain a member-or-coach name/persona substring; names and
    archetypes (e.g. 'crossfit', 'iron') live only in props/text, never in an id."""
    offenders = {
        f"{fname}:{pid}": sub
        for fname, prof in _member_profiles()
        for pid in _profile_ids(prof)
        for sub in _PROFILE_NAME_SUBSTRINGS
        if sub in _strip_clinical(pid.lower())
    }
    assert not offenders, f"profile ids leak a name substring: {offenders}"


def test_profile_name_lives_in_props_only() -> None:
    """Each profile still carries its display name as a prop, not in an id."""
    for fname, prof in _member_profiles():
        assert prof.get("name"), f"{fname} lost profile.name"
