"""Grounded coach copilot (feature_6 · A2-R19) — deterministic graph walks only.

Mirrors the FROZEN seam (a2-wireframe.ts §9). The copilot answers three FROZEN
quick prompts by walking the member_context longitudinal subgraph — NO LLM, NO
network, NO datetime.now()/random. Every figure in `answer` is read from a node
prop it walked; every emitted GraphPath in `groundedIn` carries >=1 node AND >=1
edge reflecting a real MemberEdgeType relationship. When a signal is absent the
answer STATES the limit and sets thinContext=True — it never invents the fact.

PoLP: the copilot holds ONLY a ReadGraph (no writer ever crosses this boundary).
"""

from __future__ import annotations

from kg.auth import MemberForbiddenError, serves
from kg.graph_store import ReadGraph
from kg.guardrails import PRODUCT_DISCLAIMER, check_banned_language
from kg.models import (
    ChurnRisk,
    CopilotAnswer,
    CopilotQuery,
    GraphNode,
    GraphPath,
    MorningBrief,
    MorningBriefTask,
    QuickPrompt,
)
from kg.retrieve import global_contraindicated

# The 3 FROZEN quick prompts (ids are exact, frozen strings).
QUICK_PROMPTS: tuple[QuickPrompt, ...] = (
    QuickPrompt(id="morning_brief", label="Morning brief",
                ask="What should I know about this member this morning?"),
    QuickPrompt(id="adherence_trend", label="Adherence trend",
                ask="How is this member's adherence trending?"),
    QuickPrompt(id="sleep_recovery", label="Sleep & recovery",
                ask="How has this member been sleeping?"),
)


def quick_prompts() -> list[QuickPrompt]:
    return list(QUICK_PROMPTS)


def _name_of(node: GraphNode) -> str:
    return str(node.props.get("name") or node.props.get("label") or node.id)


# The copilot's forbidden error IS the shared one (anti-IDOR, A2-R25): refusing a
# cross-member pull leaks ZERO PHI. Alias preserves the existing import/catch site.
CopilotForbiddenError = MemberForbiddenError


class Copilot:
    """Read-only grounded copilot. Constructed from a ReadGraph alone (PoLP).

    `practitioner_id` is the SERVER-BOUND caller principal (never from the
    client/LLM, like the /recommend slice). Every answer is authorized against
    the member's caseload edge (Practitioner -FOR_MEMBER-> Member) before any
    member context is walked — the body memberId alone never selects PHI.
    """

    def __init__(self, read_graph: ReadGraph, practitioner_id: str | None) -> None:
        # REQUIRED (no default): the caller MUST bind a server-side principal.
        # `serves` fails closed on None, so an unbound copilot refuses every member.
        self._g = read_graph
        self._practitioner_id = practitioner_id

    def answer(self, query: CopilotQuery) -> CopilotAnswer:
        if not serves(self._g, self._practitioner_id, query.memberId):
            # Bare — no memberId in the exception so no logger can echo the id.
            raise MemberForbiddenError
        # Intent routing is SERVER-SIDE and deterministic (no LLM): the client may
        # send a frozen quickPromptId OR free text; `_route` maps both to one of the
        # grounded handlers below, or None for the honest thin-context default.
        handlers = {
            "morning_brief": self._answer_morning_brief,
            "adherence_trend": self._answer_adherence,
            "sleep_recovery": self._answer_sleep,
            "exclusions": self._answer_exclusions,
            "injury": self._answer_injury,
            "labs": self._answer_labs,
        }
        handler = handlers.get(self._route(query) or "")
        if handler is None:
            return self._with_disclaimer(CopilotAnswer(
                answer="No grounded data for that request — ask one of the quick prompts.",
                groundedIn=[],
                thinContext=True,
            ))
        result = handler(query.memberId)
        guard = check_banned_language(result.answer)
        if not guard.passed:
            return self._with_disclaimer(CopilotAnswer(
                answer=(
                    "Answer withheld — language policy review required. "
                    "Ask your coach directly for member context."
                ),
                groundedIn=[],
                thinContext=True,
            ))
        return self._with_disclaimer(result)

    @staticmethod
    def _with_disclaimer(answer: CopilotAnswer) -> CopilotAnswer:
        if answer.productDisclaimer:
            return answer
        return answer.model_copy(update={"productDisclaimer": PRODUCT_DISCLAIMER})

    @staticmethod
    def _route(query: CopilotQuery) -> str | None:
        """Map (quickPromptId | free-text ask) -> a handler key (NO LLM).

        A frozen quickPromptId wins outright. Otherwise a deterministic keyword
        map over the lowercased ask picks the intent; an unmatched ask returns
        None -> the honest thin-context default.
        """
        known = {
            "morning_brief", "adherence_trend", "sleep_recovery",
            "exclusions", "injury", "labs",
        }
        if query.quickPromptId in known:
            return query.quickPromptId
        ask = query.ask.lower()

        def has(*words: str) -> bool:
            return any(w in ask for w in words)

        if has(
            "lab", "labs", "biomarker", "blood", "bloodwork", "dexa",
            "body composition", "ferritin", "iron", "cholesterol", "marker",
        ):
            return "labs"
        if has("sleep", "recover"):
            return "sleep_recovery"
        if has("filter", "exclud") or ("why" in ask and "exercise" in ask):
            return "exclusions"
        if has("knee", "aggrav", "injur") or ("safe" in ask and "exercise" in ask):
            return "injury"
        if has("adher", "churn", "risk", "changed", "last week"):
            return "adherence_trend"
        if has("brief", "morning"):
            return "morning_brief"
        return None

    # ── shared helpers ────────────────────────────────────────────────────────
    def _member(self, member_id: str) -> GraphNode | None:
        return self._g.get_node(member_id)

    def _path(self, member: GraphNode, child: GraphNode, edge, summary: str) -> GraphPath:
        """A grounded path: the member + the walked child, the real edge, a summary."""
        return GraphPath(nodes=[member, child], edges=[edge], summary=summary)

    # ── adherence_trend ───────────────────────────────────────────────────────
    def _answer_adherence(self, member_id: str) -> CopilotAnswer:
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "adherence")

        edges = self._g.out_edges(member_id, "HAS_ADHERENCE_POINT")
        points = [
            (self._g.get_node(e.to), e) for e in edges
        ]
        points = [(n, e) for n, e in points if n is not None]
        if not points:
            return CopilotAnswer(
                answer="No adherence history on record for this member — can't assess a trend.",
                groundedIn=[],
                thinContext=True,
            )

        points.sort(key=lambda ne: str(ne[0].props["week_of"]))
        name = _name_of(member)
        first_pct = int(points[0][0].props["pct"])
        last_node = points[-1][0]
        last_pct = int(last_node.props["pct"])
        if last_pct > first_pct:
            trend = "improving"
        elif last_pct < first_pct:
            trend = "declining"
        else:
            trend = "flat"

        n = len(points)
        # Answer carries ONLY walked pct figures + the week-count — every number is
        # a walked AdherencePoint prop (no fabrication; week-of dates live in the
        # grounded path summaries, not as bare numerals in the prose).
        answer = (
            f"Adherence is {trend}: from {first_pct}% to {last_pct}% across {n} weeks. "
            f"Most recent week: {last_pct}%."
        )
        grounded = [
            self._path(
                member, node, edge,
                f"{name} -HAS_ADHERENCE_POINT-> {node.props['week_of']}: {int(node.props['pct'])}%",
            )
            for node, edge in points
        ]
        return CopilotAnswer(answer=answer, groundedIn=grounded, thinContext=False)

    # ── sleep_recovery ────────────────────────────────────────────────────────
    def _answer_sleep(self, member_id: str) -> CopilotAnswer:
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "sleep")

        edges = self._g.out_edges(member_id, "HAS_SLEEP_SUMMARY")
        summary_node = self._g.get_node(edges[0].to) if edges else None
        if summary_node is None:
            return CopilotAnswer(
                answer="No sleep data on record for this member — can't summarize recovery.",
                groundedIn=[],
                thinContext=True,
            )

        name = _name_of(member)
        avg = summary_node.props["avg_hours"]
        below = int(summary_node.props["nights_below_7"])
        series = list(summary_node.props["hours_last_7"])
        n = len(series)
        answer = (
            f"Average sleep over the last {n} nights is {avg}h, with {below} of {n} "
            f"nights below 7h. Series: {', '.join(str(h) for h in series)}."
        )
        path = self._path(
            member, summary_node, edges[0],
            f"{name} -HAS_SLEEP_SUMMARY-> avg {avg}h over {n} nights",
        )
        return CopilotAnswer(answer=answer, groundedIn=[path], thinContext=False)

    # ── morning_brief (composite) ─────────────────────────────────────────────
    def _answer_morning_brief(self, member_id: str) -> CopilotAnswer:
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "morning brief")

        name = _name_of(member)

        # Walk WorkoutSessions once: keep (node, edge) pairs for the celebrate pick
        # and the bare nodes for the deterministic generated-for date.
        walked = [
            (self._g.get_node(e.to), e)
            for e in self._g.out_edges(member_id, "COMPLETED")
        ]
        sessions = [n for n, _ in walked if n is not None]
        completed = [
            (n, e) for n, e in walked if n is not None and n.props.get("completed")
        ]
        celebrate = max(completed, key=lambda ne: str(ne[0].props["date"])) if completed else None

        # ChurnSignal (review_risk).
        churn_edges = self._g.out_edges(member_id, "HAS_CHURN_SIGNAL")
        churn_node = self._g.get_node(churn_edges[0].to) if churn_edges else None

        tasks: list[MorningBriefTask] = []
        grounded: list[GraphPath] = []
        churn: ChurnRisk | None = None
        answer_parts: list[str] = []
        gaps: list[str] = []

        generated_for = self._generated_for(sessions, member_id)

        if celebrate is not None:
            node, edge = celebrate
            title = node.props.get("title")
            date = node.props["date"]
            rpe = node.props.get("rpe")
            dur = node.props.get("duration_min")
            tasks.append(MorningBriefTask(
                type="celebrate",
                text=f"Celebrate {name}'s completed session on {date}: "
                     f"'{title}' (RPE {rpe}, {dur} min).",
            ))
            grounded.append(self._path(
                member, node, edge,
                f"{name} -COMPLETED-> {title} on {date}",
            ))
            answer_parts.append(f"celebrate {name}'s completed '{title}' session")
        else:
            gaps.append("no completed session on record")

        if churn_node is not None:
            level = churn_node.props["level"]
            reasons = list(churn_node.props.get("reasons", []))
            churn = ChurnRisk(level=level, reasons=reasons)
            top = reasons[0] if reasons else "no reason recorded"
            # Churn is surfaced once, via the `churn` field (CHURN RISK block) + its
            # grounding path below — no duplicate review_risk task in the brief.
            grounded.append(self._path(
                member, churn_node, churn_edges[0],
                f"{name} -HAS_CHURN_SIGNAL-> {level} ({top})",
            ))
            answer_parts.append(f"review {level} churn risk ({top})")
        else:
            gaps.append("churn risk unavailable — not on record")

        # Medication context (e.g. GLP-1) — surface ACTIVE medications only (the
        # graph holds the full list; "active" is the state-based coaching rule).
        # Coach-framed training adaptation ONLY, never a medication directive
        # (CDS boundary). Supplemental: absence never trips thinContext.
        for med_edge in self._g.out_edges(member_id, "TAKES_MEDICATION"):
            med = self._g.get_node(med_edge.to)
            if med is None or med.props.get("status") != "active":
                continue
            med_name = _name_of(med)
            label = "GLP-1" if med.props.get("class_id") == "drugclass_glp1_ra" else med_name
            started = med.props.get("start_date")
            since = f", since {started}" if started else ""
            tasks.append(MorningBriefTask(
                type="medication",
                text=(
                    f"Active {label} medication context ({med_name}{since}): "
                    f"prioritize 2-3 resistance sessions to protect lean mass and "
                    f"keep protein intake adequate while appetite is reduced."
                ),
            ))
            grounded.append(self._path(
                member, med, med_edge,
                f"{name} -TAKES_MEDICATION-> {med_name} ({med.props.get('status')})",
            ))
            answer_parts.append(f"note active {label} context (resistance + protein priority)")

        thin = celebrate is None or churn_node is None
        brief = MorningBrief(generatedFor=generated_for, tasks=tasks)

        body = "; ".join(answer_parts) if answer_parts else "no grounded signals"
        answer = f"Morning brief for {generated_for}: {body}."
        if gaps:
            answer += " Gap: " + "; ".join(gaps) + "."

        return CopilotAnswer(
            answer=answer,
            groundedIn=grounded,
            brief=brief,
            churn=churn,
            thinContext=thin,
        )

    def _generated_for(self, sessions: list[GraphNode], member_id: str) -> str:
        """Deterministic 'today': the latest fact the graph knows (no datetime.now)."""
        dates = [str(s.props["date"]) for s in sessions]
        if dates:
            return max(dates)
        weeks = [
            str(self._g.get_node(e.to).props["week_of"])
            for e in self._g.out_edges(member_id, "HAS_ADHERENCE_POINT")
            if self._g.get_node(e.to) is not None
        ]
        return max(weeks) if weeks else ""

    # ── injury (knee-aggravation safety) ──────────────────────────────────────
    def _answer_injury(self, member_id: str) -> CopilotAnswer:
        """Walk HAS_CONDITION -> Condition -SENSITIZES-> Joint and state the
        deterministic exclusion closure that keeps sessions off the injury.

        Every number is read from a walked node (condition count, closure size);
        nothing is fabricated. No condition on record -> honest thinContext.
        """
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "injury")

        name = _name_of(member)
        cond_edges = self._g.out_edges(member_id, "HAS_CONDITION")
        conditions = [(self._g.get_node(e.to), e) for e in cond_edges]
        conditions = [(n, e) for n, e in conditions if n is not None]
        if not conditions:
            return CopilotAnswer(
                answer=f"No injury on record for {name} — nothing to aggravate.",
                groundedIn=[],
                thinContext=True,
            )

        grounded: list[GraphPath] = []
        joint_labels: list[str] = []
        for cond_node, cond_edge in conditions:
            grounded.append(self._path(
                member, cond_node, cond_edge,
                f"{name} -HAS_CONDITION-> {cond_node.props.get('joint') or cond_node.id} "
                f"({cond_node.props.get('status')})",
            ))
            for sens in self._g.out_edges(cond_node.id, "SENSITIZES"):
                joint = self._g.get_node(sens.to)
                if joint is None:
                    continue
                label = str(joint.props.get("label") or joint.id)
                joint_labels.append(label)
                grounded.append(GraphPath(
                    nodes=[cond_node, joint],
                    edges=[sens],
                    summary=(
                        f"{cond_node.props.get('joint') or cond_node.id} "
                        f"-SENSITIZES-> {label}"
                    ),
                ))

        closure_size = len(global_contraindicated(self._g, member_id))
        joints = ", ".join(sorted(set(joint_labels))) or "the affected joint"
        answer = (
            f"{name} has a sensitized {joints}; every plan deterministically "
            f"excludes the {closure_size} exercises that load it (the "
            f"contraindication closure), so sessions cannot aggravate the condition."
        )
        return CopilotAnswer(answer=answer, groundedIn=grounded, thinContext=False)

    # ── exclusions (what was filtered and why) ────────────────────────────────
    def _answer_exclusions(self, member_id: str) -> CopilotAnswer:
        """Name the exercises the safety closure filtered out + the traversal that
        excluded each. Numbers come ONLY from walked nodes; empty -> honest thin."""
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "exclusions")

        closure = sorted(global_contraindicated(self._g, member_id))
        if not closure:
            return CopilotAnswer(
                answer="No exercises are filtered — this member has no contraindications.",
                groundedIn=[],
                thinContext=True,
            )

        grounded: list[GraphPath] = []
        names: list[str] = []
        for ex_id in closure[:5]:
            ex = self._g.get_node(ex_id)
            if ex is None:
                continue
            names.append(_name_of(ex))
            for edge_type in ("USES_PATTERN", "STRESSES", "AFFECTS_REGION"):
                edges = self._g.out_edges(ex_id, edge_type)
                if not edges:
                    continue
                edge = edges[0]
                target = self._g.get_node(edge.to)
                target_label = (
                    str(target.props.get("label") or target.id) if target else edge.to
                )
                grounded.append(GraphPath(
                    nodes=[ex, target] if target else [ex],
                    edges=[edge],
                    summary=f"{_name_of(ex)} -{edge_type}-> {target_label}",
                ))
                break

        examples = ", ".join(names) if names else "—"
        answer = (
            f"{len(closure)} exercises are filtered by the deterministic "
            f"contraindication closure (Condition -CONTRAINDICATES-> MovementPattern / "
            f"-SENSITIZES-> Joint, traversed back through USES_PATTERN / STRESSES / "
            f"AFFECTS_REGION). For example: {examples}."
        )
        return CopilotAnswer(answer=answer, groundedIn=grounded, thinContext=False)

    # ── labs / biomarkers (DESCRIPTIVE + COACH-FRAMED — never clinical) ────────
    @staticmethod
    def _band(node: GraphNode) -> str:
        """Calm, descriptive in/out-of-range label read from walked ref bounds.

        The COACH is the interpreter — this states WHERE a value sits relative to
        a typical range, never what it MEANS clinically. No verdict, no diagnosis.
        Returns '' when the node carries no reference band (describe value only).
        """
        low, high = node.props.get("ref_low"), node.props.get("ref_high")
        if low is None or high is None:
            return ""
        value = node.props["value"]
        if value < low:
            return "below the typical range — worth discussing with your coach"
        if value > high:
            return "above the typical range — worth discussing with your coach"
        return "within the typical range"

    def _answer_labs(self, member_id: str) -> CopilotAnswer:
        """DESCRIBE the member's labs/biomarkers from walked nodes — value + unit,
        a calm descriptive band, and QoQ/trend where a dated series exists.

        Coach-framed only: the answer frames every reading as context to discuss
        with the coach, never a clinical verdict/diagnosis/interpretation. Numbers
        come ONLY from walked LabResult/Biomarker props (no fabrication). No labs
        on record -> honest thinContext.
        """
        member = self._member(member_id)
        if member is None:
            return self._unknown_member(member_id, "labs")

        name = _name_of(member)
        labs = [
            (self._g.get_node(e.to), e)
            for e in self._g.out_edges(member_id, "HAS_LAB_RESULT")
        ]
        bios = [
            (self._g.get_node(e.to), e)
            for e in self._g.out_edges(member_id, "HAS_BIOMARKER")
        ]
        labs = [(n, e) for n, e in labs if n is not None]
        bios = [(n, e) for n, e in bios if n is not None]
        if not labs and not bios:
            return CopilotAnswer(
                answer=f"No labs or biomarkers on record for {name} — nothing to surface.",
                groundedIn=[],
                thinContext=True,
            )

        grounded: list[GraphPath] = []
        lines: list[str] = []

        # Single-value labs + point biomarkers (resting HR / HRV): value + unit +
        # the calm descriptive band, framed for the coach.
        for node, edge in sorted(labs, key=lambda ne: str(ne[0].props["name"])):
            label, value, unit = (
                node.props["name"], node.props["value"], node.props.get("unit", "")
            )
            band = self._band(node)
            unit_s = f" {unit}".rstrip()
            piece = f"{label} {value}{unit_s}"
            if band:
                piece += f" ({band})"
            lines.append(piece)
            grounded.append(self._path(
                member, node, edge,
                f"{name} -HAS_LAB_RESULT-> {label}: {value}{unit_s}",
            ))

        # Weight-trend series -> QoQ/trend from the walked, date-sorted samples.
        weight = sorted(
            [(n, e) for n, e in bios if n.props.get("series") == "weight_trend"],
            key=lambda ne: str(ne[0].props.get("date")),
        )
        point_bios = [(n, e) for n, e in bios if n.props.get("series") != "weight_trend"]

        for node, edge in sorted(point_bios, key=lambda ne: str(ne[0].props["name"])):
            label, value, unit = (
                node.props["name"], node.props["value"], node.props.get("unit", "")
            )
            unit_s = f" {unit}".rstrip()
            lines.append(f"{label} {value}{unit_s}")
            grounded.append(self._path(
                member, node, edge,
                f"{name} -HAS_BIOMARKER-> {label}: {value}{unit_s}",
            ))

        if weight:
            first, last = weight[0][0], weight[-1][0]
            f_kg, l_kg = first.props["value"], last.props["value"]
            direction = "down" if l_kg < f_kg else "up" if l_kg > f_kg else "flat"
            delta = round(abs(l_kg - f_kg), 2)
            lines.append(
                f"Weight trend {direction} {delta} kg across {len(weight)} readings "
                f"({f_kg} -> {l_kg} kg)"
            )
            for node, edge in weight:
                grounded.append(self._path(
                    member, node, edge,
                    f"{name} -HAS_BIOMARKER-> Weight {node.props['date']}: "
                    f"{node.props['value']} kg",
                ))

        answer = (
            f"Descriptive lab and biomarker context for {name} (coach-framed, "
            f"not a clinical assessment — review with your coach): "
            + "; ".join(lines)
            + "."
        )
        return CopilotAnswer(answer=answer, groundedIn=grounded, thinContext=False)

    # ── thinContext: member absent is the universal trigger ───────────────────
    def _unknown_member(self, member_id: str, topic: str) -> CopilotAnswer:
        return CopilotAnswer(
            answer=f"No member on record for '{member_id}' — can't ground a {topic} answer.",
            groundedIn=[],
            thinContext=True,
        )


def answer_copilot(
    store, query: CopilotQuery, practitioner_id: str | None
) -> CopilotAnswer:
    """Convenience seam the API binds to (mirrors runtime.recommend).

    `store.read()` is the ONLY thing handed in — the writer never crosses here.
    `practitioner_id` is the SERVER-BOUND caller principal (anti-IDOR): when
    supplied, the body memberId is authorized against the caseload edge before
    any PHI is walked; a cross-member pull raises CopilotForbiddenError.
    """
    return Copilot(store.read(), practitioner_id).answer(query)
