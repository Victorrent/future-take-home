# Health & Longevity Expansion — Future Labs

Source: `future-design-system.md` §Health & Longevity Expansion (Labs) + `assessment-ui-spec.md` Revision 2

**Status: partly in-scope, partly prospective.** Future is not a medical provider. All lab/health data is **synthetic member-context** — treat as such. As of the v2 single-workstream spec, the **core lab/biomarker surface is required**: `data/member-context.json` ships a blood panel + DEXA + biomarkers (resting HR, HRV, sleep, weight trend), and the Member Context KG must ingest and reason over them longitudinally (A2-R20), with the copilot surfacing them grounded (A2-R19). The **deeper longevity surfaces below (gut microbiome, GLP-1, clinician-review workflow) remain prospective** — roadmap the substrate enables, not confirmed live product features.

---

## Data domains

| Domain | What it is | A2 relevance |
|--------|------------|-------------|
| **Lab biomarkers** | Blood markers (cardiovascular, metabolic, hormonal, inflammation), clinician-reviewed before reaching member | Graph nodes: `LabPanel`, `BiomarkerReading`; edges: `HAS_LAB`, `FLAGGED_BY_CLINICIAN` |
| **Body composition (DEXA)** | Lean mass, fat mass, bone density, regional distribution | Graph nodes: `DEXAScan`; show change over time (QoQ delta), not a single number |
| **Gut microbiome** | Diversity + key ratios → inputs to nutrition and recovery guidance | Graph nodes: `MicrobiomePanel`; never presented as a diagnosis |
| **GLP-1 support** | For members on GLP-1 medications: lean-mass preservation, protein + resistance-training adherence, side-effect-aware load management | Graph node: `Medication`; edges: `ON_MEDICATION`, `AFFECTS_TRAINING_LOAD` |
| **Longitudinal trend** | Quarter-over-quarter (QoQ) cadence across all signals | Edge property: `quarter`; default display = delta + direction |

---

## Framing rules for any surface that includes these signals

1. **The coach interprets the data.** Never present a lab result, scan, or biome panel as a standalone verdict. Pair every clinical signal with the coach's read and the next action.
2. **Clinical-lite, not clinical.** Plain-language labels, reference ranges as calm in/out-of-range bands, no dense value tables, no alarming red unless a clinician flagged it.
3. **QoQ by default.** Lead with "vs. last quarter" and trend direction. One key marker per card; expand on demand.
4. **GLP-1 without shame.** Frame as strength retention, nutrition, and consistency. No before/after body pressure. Focus on lean-mass preservation and load management.
5. **The coach interprets; the member gets a human read.** Systems surface the data; coaches make it personal.

---

## A2 knowledge-graph integration pattern

When the synthetic member context includes health/labs data, the graph ingestion pipeline should:

```
IngestInput.profile → extract lab signals → LabPanel node → TRACKED_FOR → Member
                    → extract GLP1 status → Medication node → ON_MEDICATION → Member
                    → extract body comp   → DEXAScan node  → HAS_SCAN     → Member
```

Retrieval should include:
- `Member → HAS_SCAN → DEXAScan` to surface body-comp context for programming
- `Member → ON_MEDICATION → Medication` to apply load-management constraints (similar to injury constraints)
- QoQ delta as a scored signal in `ScoredExercise` (e.g. deprioritize high-intensity if recovery markers dropped)

Explainability example:
```json
{
  "text": "Reduced intensity this week — your Q2 recovery markers dropped vs Q1",
  "supportedBy": {
    "nodes": [{ "id": "lab_001", "type": "LabPanel", "props": { "quarter": "Q2", "recovery_delta": -0.12 }}],
    "edges": [{ "from": "member_001", "to": "lab_001", "type": "HAS_LAB" }],
    "summary": "Member → HAS_LAB → Q2 LabPanel (recovery_delta -12%)"
  }
}
```

---

## UI modules (future expansion)

- **Biomarker card** — one marker: current value, QoQ delta + direction, in/out-of-range band, coach note
- **Body-composition card** — DEXA lean/fat/bone with QoQ change + one-line coach interpretation
- **Health timeline** — quarterly cadence of labs, scans, and check-ins
- **Coach interpretation block** — the human read layered on top of any clinical module. Required, not optional.

## Preferred labels (health surfaces)
- "Review labs with coach"
- "See what changed this quarter"
- "Message coach about results"
- "View body composition"

---

## Correction note (do not reintroduce)

The phrase "Function→Future" in earlier documents referred to **Meredith Harris** (a hiring partner who transitioned from Function Health to Future) — NOT an acquisition of Function the company or its lab platform. All "lab platform formerly from Function" claims were fabricated and have been removed. Function-specific figures (160+ markers, 2×/yr) are not attributed to Future.
