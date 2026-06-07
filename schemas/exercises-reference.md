# exercises.json — Dataset Reference

**File:** `candidate-assessment/data/exercises.json`
**Record count:** 50 exercises
**Constraint:** All member context is synthetic. This dataset is general fitness knowledge, not personal data.

## Fields

| Field | Type | Purpose |
|-------|------|---------|
| `id` | string | Stable identifier — all tool calls and graph edges reference this |
| `name` | string | Canonical exercise name (e.g. "Barbell Flat Bench Press") |
| `muscle_groups` | string[] | Primary muscles worked |
| `joints_loaded` | string[] | **Safety-critical** — joints under load. Used to build the contraindication closure. |
| `movement_patterns` | string[] | e.g. "upper push – horizontal" |
| `equipment_required` | string[] | Equipment needed |
| `priority_tier` | number | Programming priority (1 = highest) |
| `is_bilateral` | boolean | True if exercise has a unilateral counterpart |
| `bilateral_pair_id` | string \| null | ID of the paired-side exercise. **Safety**: if A is contraindicated, B must also be excluded. |

## Safety-critical fields

**`joints_loaded`** is the foundation of injury-aware filtering:
- graph traversal Injury → CONTRAINDICATES → Exercise is validated by cross-referencing `joints_loaded` against the member's `affectedJoints` (through the anatomy `part-of` hierarchy, so sub-structures count too)

**`bilateral_pair_id`** is required for complete contraindication closure:
- If `Barbell Lunge (id: ex_041)` is contraindicated, `Reverse Lunge (id: ex_042)` (its bilateral pair) must also be excluded
- Failure to traverse `BILATERAL_PAIR` is a hard gate failure

## Builder rules

- All exercise IDs, names, muscle groups, and joint facts must resolve against this file — never invented
- `exercise_treatment_sourcer` may extend this dataset; all additions must preserve schema + `joints_loaded` accuracy + bilateral integrity
- Extended dataset lives at `data/exercises_extended.json`; original file is not modified
