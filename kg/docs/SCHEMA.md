# Knowledge Graph Schema

> Salvaged from `2-knowledge-graph` scaffold. Describes the legacy A2 graph shape; the canonical typed seam is `../../schemas/a2-wireframe.ts` and runtime models live in `../src/kg/models.py`.

Mirrors `../../schemas/a2-wireframe.ts` — `NodeType`, `EdgeType`, `GraphNode`, `GraphEdge`.
The Python side represents these as Pydantic models in `../src/kg/models.py`.

---

## Node Types

| Node type | id convention | Key properties | Source |
|-----------|---------------|----------------|--------|
| `Member` | `member_<uuid>` | `name`, `age`, `fitness_level`, `created_at` | Synthetic only (A2-R11 / no real PII) |
| `Exercise` | UUID from `exercises.json` | `name`, `is_bilateral`, `side`, `bilateral_pair_id`, `priority_tier`, `movement_patterns`, `is_reps`, `is_duration`, `supports_weight`, `estimated_rep_duration` | `exercises.json` |
| `Injury` | `seed_injury_<joint_id>` (seed), or `member_<mid>_injury_<slug>` (member) | `name`, `affected_joint`, `severity` (member injuries), `is_seed` | Derived from joint topology (seed) or member ingest |
| `Goal` | `goal_<slug>` | `name`, `description` | Member ingest |
| `Equipment` | lowercased, spaces→underscores | `name` | `exercises.json` |
| `MuscleGroup` | lowercased, spaces→underscores | `name` | `exercises.json` |
| `Joint` | lowercased, spaces→underscores | `name` | `exercises.json` |
| `Medication` | `med_<member>_<raw_id>` | `name`, drug `class` (e.g. GLP-1 RA), `status` | Member ingest (`medications[]`) — e.g. semaglutide |

### Constraint: synthetic data only

All `Member` nodes carry synthetic profile data. The `is_seed` flag on Injury seed nodes marks
graph-structural placeholders. No real PII is stored.

---

## Edge Types

| Edge type | Direction | Cardinality | Properties | Semantics |
|-----------|-----------|-------------|------------|-----------|
| `HAS_INJURY` | `Member → Injury` | M:N | `reported_at` | Member has reported this injury / condition |
| `HAS_GOAL` | `Member → Goal` | M:N | `priority` | Member has this training goal |
| `OWNS_EQUIPMENT` | `Member → Equipment` | M:N | — | Member has access to this equipment |
| `CONTRAINDICATES` | `Injury → Exercise` | M:N | — | **Safety-critical.** The exercise loads a joint affected by this injury and MUST NOT be recommended. This edge is immutable from graph traversal perspective — freeText input can never remove it. |
| `LOADS_JOINT` | `Exercise → Joint` | M:N | — | Exercise mechanically loads this joint |
| `TARGETS` | `Exercise → MuscleGroup` | M:N | — | Exercise primarily trains this muscle group |
| `REQUIRES` | `Exercise → Equipment` | M:N | — | Exercise requires this equipment |
| `BILATERAL_PAIR` | `Exercise ↔ Exercise` | 1:1 (bidirectional) | `pair_id` | Both directions created. The safety closure in feature_3 must traverse this: if exercise A is contraindicated, its bilateral partner B is also contraindicated. |
| `TAKES_MEDICATION` | `Member → Medication` | M:N | `status` | Member is on this medication; an **active** one grounds a coach-framed brief task (e.g. a GLP-1 lean-mass note). Descriptive context, never CDS. |

### Member-context layer (longitudinal signals)

Beyond the movement/safety spine above, member ingest also materializes a **descriptive** member-context
layer that grounds the copilot and charts but **never gates exercise selection** (outside the safety
closure). Canonical list: `MemberEdgeType` in `../src/kg/models.py`. Key edges: `HAS_CONDITION`,
`HAS_GOAL`, `HAS_PREFERENCE`, `TAKES_MEDICATION`, `COMPLETED` (workout), `HAS_ADHERENCE_POINT`,
`HAS_SLEEP_SUMMARY`, `HAS_CHURN_SIGNAL`, and `HAS_LAB_RESULT` / `HAS_BIOMARKER` (blood panel + DEXA,
surfaced coach-framed via `_answer_labs` — QoQ, calm bands, never clinical interpretation).

---

## Contraindication Rule

The safety-critical rule implemented at ingestion and enforced at retrieval:

> An `Injury` node affecting joint **J** `CONTRAINDICATES` every `Exercise` node that has a
> `LOADS_JOINT` edge pointing to **J**.

At retrieval time (feature_3), the contraindicated set is expanded via `BILATERAL_PAIR`:

```
contraindicated_full = CONTRAINDICATES(injury)
                     ∪ BILATERAL_PAIR(CONTRAINDICATES(injury))
```

This two-step closure ensures neither the left nor the right side of a bilateral movement
appears in the output when either side is unsafe.

**freeText is untrusted** — member-supplied free text can never flip a `CONTRAINDICATES` edge
(A2-R11 / rule_sweep_2 `assert_freetext_cannot_flip_safety`).

---

## Bilateral Pair Strategy

The seed file `../../data/exercises.json` contains only one side (left) of each bilateral exercise.
For each bilateral exercise, `../src/kg/ingest.py` creates:

- A stub partner `Exercise` node with `id = "pair_partner_<bilateral_pair_id>"` and `is_stub = true`.
- `BILATERAL_PAIR` edges in **both directions** between the real node and the stub.

When the right-side exercise is later ingested (via member context or an expanded exercise
catalogue), it MERGE-replaces the stub, preserving the edge topology.

---

## Vector Index

An optional `exercise_embedding` vector index (384-dim cosine) is created on `Exercise.embedding`
for semantic retrieval (feature_3 hybrid GraphRAG). The index is created at startup but embeddings
are populated lazily during member ingest or background indexing.

---

## Uniqueness Constraints

One uniqueness constraint per node label (`id` property):

```
Exercise.id, Member.id, Injury.id, Goal.id, Equipment.id, MuscleGroup.id, Joint.id
```

---

## Correspondence to `wireframe.ts`

| TypeScript type | Python equivalent | File |
|-----------------|-------------------|------|
| `NodeType` | `NodeType` (Literal) | `../src/kg/models.py` |
| `EdgeType` | `EdgeType` (Literal) | `../src/kg/models.py` |
| `GraphNode` | `GraphNode` (Pydantic BaseModel) | `../src/kg/models.py` |
| `GraphEdge` | `GraphEdge` (Pydantic BaseModel, `from` alias) | `../src/kg/models.py` |
