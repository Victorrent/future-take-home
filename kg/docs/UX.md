# UX Specification — Knowledge Graph Coaching Platform

> Salvaged from `2-knowledge-graph` scaffold (legacy A2 worktree). Canonical implementation lives under `kg/`.

**Owner:** `experience_designer`
**Anchored to:** A2-R7, A2-R13, ROSTER §8
**Implements:** `assert_frontend_renders_explanation` (rule_sweep_1 #10)

---

## Design principles

### Coach-first framing

The UI is a tool for a human coach, not a consumer product. Every surface is optimised for speed of comprehension in a coaching session — the coach should be able to scan the screen and immediately understand:

1. Whether any exercises were filtered (and why)
2. What the system recommends
3. The graph-traced reasoning behind each claim

There is one obvious next action at all times: the Ask button. The results panel is read-only and structured for scanning.

### Explainability as traceable reasoning

The `ExplanationTrace` is surfaced as a first-class UI element, not hidden behind a disclosure or tucked into a tooltip. Each `ExplanationClaim` shows:

- The claim text (what the system is asserting)
- A graph path toggle that reveals the real graph nodes and edges that back the claim

Claims without a `GraphPath` are never displayed. The UI makes it visually clear that reasoning is grounded in the knowledge graph, not in LLM rationalisation.

### Safety transparency

`SafetyFilterResult` is rendered prominently before the recommendation, not after. The coach sees:

- A clearly labelled safety badge (passed / filtered)
- The count and IDs of filtered exercises when `removedExerciseIds` is non-empty
- A thin-context banner when `thinContext = true`, explaining why the recommendation is conservative

---

## Visual language

**No gym-neon, dark-mode admin, or SaaS-dashboard aesthetics.** The palette is warm neutral with a natural green accent — calm, professional, trust-building.

| Token | Value | Use |
|---|---|---|
| `--color-bg` | `#F7F6F3` | Page background — warm off-white |
| `--color-surface` | `#FFFFFF` | Card backgrounds |
| `--color-accent` | `#2C6E49` | Primary action, safety-pass, graph paths |
| `--color-warn` | `#92400E` | Thin-context, filtered exercises (warning) |
| `--color-danger` | `#991B1B` | Contraindicated / filtered (critical) |
| `--color-path` | `#1E3A5F` | Graph path via-tags |

Node type badges use distinct tints (Member=amber, Exercise=green, Injury=red, Joint=sky, etc.) so a coach can scan the graph trail and immediately understand node types.

---

## Accessibility

- WCAG 2.1 AA contrast ratios on all text/background pairs
- All interactive elements have a minimum 44×44 px touch target (`min-height: 44px` on buttons)
- `aria-live="polite"` on the results region for screen-reader announcements
- Graph path toggles are keyboard-accessible (`tabindex="0"`, `onkeydown` Enter/Space)
- `aria-expanded` on each claim toggle tracks open/closed state
- `role="list"` / `role="listitem"` on exercise and path trail lists
- `role="alert"` on error boxes

---

## Component inventory

### Query panel (left column)

| Component | Notes |
|---|---|
| Member selector | Populated from `GET /members`; synthetic IDs only |
| Ask textarea | Free-form coaching question; pre-filled by quick-example buttons |
| Submit button | Primary, full-width, 44px height; disabled during loading |
| Quick-example buttons | Secondary; populate the textarea with common coaching questions |

### Results panel (right column)

| Component | Notes |
|---|---|
| Safety card | Always first — `SafetyFilterResult` badge + filtered-exercise list |
| Thin-context banner | Amber warning; shown when `SafetyFilterResult.thinContext = true` |
| Recommendation card | Pre-formatted text; no markdown rendering to avoid injection |
| Exercises card | Scored list with via-tag (graph/vector/both) and score percentage |
| Explanation trace card | One `ClaimItem` per `ExplanationClaim`; graph path toggle per claim |
| Graph path trail | Interleaved Node → Edge → Node visualisation with type-coloured badges |

---

## ExplanationTrace rendering (A2-R13)

The `ExplanationTrace` is rendered in a dedicated section titled "Graph-traced reasoning" with a subtitle clarifying that claims are backed by real graph paths, not LLM rationalisation.

Each `ExplanationClaim`:

1. Shows the claim number, claim text, and a "Show graph path" toggle
2. On expand, reveals the `GraphPath`:
   - `summary` — the path's human-readable summary
   - Trail of nodes and edges in traversal order, with type-coloured node badges

Interaction:
- Toggle is keyboard-accessible (Enter / Space)
- `aria-expanded` updated on each toggle
- One claim can be open at a time (no constraint — coach may open all)

---

## Error and loading states

| State | Treatment |
|---|---|
| Loading | Spinner + "Querying the knowledge graph…" |
| API error | Red error box with `ApiError.code` and `ApiError.message` |
| Empty (initial) | Neutral illustration + prompt to select a member |
| DB not ready | 503 returned by API → shown as error state with retry hint |

---

## What was cut / tradeoffs

- **Graph visualisation (stretch goal):** The path trail is a linear node/edge list, not a D3 force graph. A force-directed graph would add visual appeal but not coaching utility for short paths of 2–5 nodes. Can be added without changing the API contract.
- **Streaming:** Responses are sent as a single JSON payload. Streaming would reduce perceived latency for LLM responses; deferred to avoid CORS complexity in the nginx proxy layer.
- **Dark mode:** Intentionally excluded — the warm neutral palette requires careful tuning per-mode and adds complexity without coaching value.
- **Ingest form:** The UI does not expose the `/ingest` endpoint as a form. Coaches do not ingest members in real time; ingestion is a back-office operation. The endpoint is available for programmatic use.
