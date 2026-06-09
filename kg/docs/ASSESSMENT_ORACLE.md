# Assessment oracle

Maps every requirement from the parent [`README.md`](../../README.md) and [`ASSESSMENT.md`](../../ASSESSMENT.md) to an automated check. A grader or CI can run:

```bash
cd kg && uv run pytest tests/test_assessment_oracle.py -v
# or: make oracle
```

**Legend:** `implemented` = green path; `partial` = subset built, test asserts current scope; `deferred` = `xfail`/`skip` with documented reason (never silent pass).

## Coverage summary (auto-derived)

| Status | Count |
|--------|------:|
| implemented | 59 |
| partial | 5 |
| deferred | 16 |
| **Total rows** | **80** |

Run `uv run pytest tests/test_assessment_oracle.py -v` for live pass/fail/skip/xfail counts.

---

## Parent README

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| R-DATA-01 | README · Data | Synthetic-only member seed with explicit fictional note | `tests/test_assessment_oracle.py::test_oracle_R_DATA_01_synthetic_member_note` | implemented | `_note` in member-context.json |
| R-DATA-02 | README · Data | 50-exercise catalog | `tests/test_assessment_oracle.py::test_oracle_R_DATA_02_fifty_exercises_catalog` | implemented | JSON + graph node count |
| R-REPO-01 | README · Gist | Two dashboard surfaces (generator + copilot) | `tests/test_assessment_oracle.py::test_oracle_R_REPO_01_two_surfaces_documented` | implemented | README + UI |

---

## A · Workout Generator

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| A-WG-01 | ASSESSMENT · A | Coach prompt + time window collected and sent to runtime | `tests/test_assessment_oracle.py::test_oracle_A_WG_01_prompt_and_time_window_api` | implemented | POST `/recommend` |
| A-WG-02 | ASSESSMENT · A | Structured workout: warmup / main / cooldown with sets context | `tests/test_assessment_oracle.py::test_oracle_A_WG_02_structured_workout_phases` | implemented | Phases in response |
| A-WG-03 | ASSESSMENT · A | Agentic workflow runtime (LangGraph) | `tests/test_assessment_oracle.py::test_oracle_A_WG_03_agentic_langgraph_runtime` | implemented | `RecommendationPipeline` |
| A-WG-04 | ASSESSMENT · A | "Exclude deadlifts" → no deadlift variations (graph-backed) | `tests/test_assessment_oracle.py::test_oracle_A_WG_04_exclude_deadlifts_graph_backed` | deferred | Catalog has 0 deadlift exercises; `kg.exclusion` not built |
| A-WG-05 | ASSESSMENT · A | Knee injury → exclude/down-rank knee-stressing exercises via anatomy | `tests/test_assessment_oracle.py::test_oracle_A_WG_05_knee_injury_no_contraindicated_exercises` | implemented | Also `tests/test_pipeline.py`, `tests/test_safety_closure.py` |
| A-WG-06 | ASSESSMENT · A | No barbell → drop barbell-only + ladder substitution | `tests/test_assessment_oracle.py::test_oracle_A_WG_06_no_barbell_equipment_and_substitution` | implemented | Also `tests/test_equipment.py` |
| A-WG-07 | ASSESSMENT · A | Provenance trace: why chosen, graph path, filtered-out safety | `tests/test_assessment_oracle.py::test_oracle_A_WG_07_provenance_trace_every_selection` | implemented | Also `tests/test_explanation.py` |
| A-WG-08 | ASSESSMENT · A | Browser form for prompt + time | `tests/test_assessment_oracle.py::test_oracle_A_WG_08_ui_prompt_and_time_form_fields` | implemented | `web/index.html` |

---

## B · Coach AI Copilot

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| B-CP-01 | ASSESSMENT · B | Morning brief celebrates yesterday's workout | `tests/test_assessment_oracle.py::test_oracle_B_CP_01_morning_brief_celebrates_workout` | implemented | Also `tests/test_copilot.py` |
| B-CP-02 | ASSESSMENT · B | Morning brief checks churn risk | `tests/test_assessment_oracle.py::test_oracle_B_CP_02_churn_risk_in_morning_brief` | implemented | `ChurnSignal` walk |
| B-CP-03 | ASSESSMENT · B | Adherence trending (declining for seed) | `tests/test_assessment_oracle.py::test_oracle_B_CP_03_adherence_declining_trend` | implemented | Graph-derived trend |
| B-CP-04 | ASSESSMENT · B | Sleep this week grounded in biomarker series | `tests/test_assessment_oracle.py::test_oracle_B_CP_04_sleep_series_grounded` | implemented | `SleepSummary` only |
| B-CP-05 | ASSESSMENT · B | Quick-prompt palette | `tests/test_assessment_oracle.py::test_oracle_B_CP_05_quick_prompt_palette` | implemented | 3 frozen prompts |
| B-CP-06 | ASSESSMENT · B | Charts: plot adherence, message pattern | `tests/test_assessment_oracle.py::test_oracle_B_CP_06_charts_rendered` | implemented | `<canvas>` chart renderer in UI |
| B-CP-07 | ASSESSMENT · B | Past chat history visible | `tests/test_assessment_oracle.py::test_oracle_B_CP_07_chat_history_ui` | deferred | JSON only |
| B-CP-08 | ASSESSMENT · B | Past chat images visible | `tests/test_assessment_oracle.py::test_oracle_B_CP_08_chat_images` | deferred | Not ingested |
| B-CP-09 | ASSESSMENT · B | Answers grounded in member data, not invented | `tests/test_assessment_oracle.py::test_oracle_B_CP_09_answers_grounded_not_invented` | implemented | `groundedIn` paths |
| B-CP-10 | ASSESSMENT · B | "What changed since last week?" | `tests/test_assessment_oracle.py::test_oracle_B_CP_10_what_changed_prompt` | deferred | Not in `QUICK_PROMPTS` |
| B-CP-11 | ASSESSMENT · B | "Compare last 4 weeks" chart/prompt | `tests/test_assessment_oracle.py::test_oracle_B_CP_11_compare_weeks_prompt` | deferred | Not in `QUICK_PROMPTS` |
| B-CP-12 | ASSESSMENT · B | Product disclaimer on copilot API | `tests/test_assessment_oracle.py::test_oracle_B_CP_12_product_disclaimer_on_copilot_api` | implemented | `productDisclaimer` field |

---

## KG 1 · Movement / Clinical

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| B-KG1-01 | ASSESSMENT · KG1 | Node types: exercises, muscles, joints, patterns, equipment, conditions | `tests/test_assessment_oracle.py::test_oracle_B_KG1_01_movement_node_types` | implemented | Muscles on Exercise props |
| B-KG1-02 | ASSESSMENT · KG1 | Edges: targets/stresses/requires/part-of/contraindicated-for | `tests/test_assessment_oracle.py::test_oracle_B_KG1_02_movement_edge_semantics` | implemented | USES_PATTERN, STRESSES, REQUIRES, PART_OF, CONTRAINDICATES |
| B-KG1-03 | ASSESSMENT · KG1 | Taxonomy: 19 muscle groups, 9 joints, 36 patterns, 32 equipment | `tests/test_assessment_oracle.py::test_oracle_B_KG1_03_catalog_taxonomy_counts` | implemented | From exercises.json |
| B-KG1-04 | ASSESSMENT · KG1 | SKOS mappings to ontology concepts | `tests/test_assessment_oracle.py::test_oracle_B_KG1_04_skos_ontology_mappings` | implemented | Also `tests/test_ontology.py` |
| B-KG1-05 | ASSESSMENT · KG1 | PROV-O provenance: DecisionRun + ProvenanceDecision | `tests/test_assessment_oracle.py::test_oracle_B_KG1_05_provo_decision_run_persisted` | implemented | Persisted per run |
| B-KG1-06 | ASSESSMENT · KG1 | SNOMED CT codes on anatomy/conditions | `tests/test_assessment_oracle.py::test_oracle_B_KG1_06_snomed_on_condition_joint` | implemented | OntologyConcept props |

---

## KG 2 · Member Context

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| B-KG2-01 | ASSESSMENT · KG2 | Profile, goals, preferences in seed | `tests/test_assessment_oracle.py::test_oracle_B_KG2_01_member_profile_and_goals_seeded` | partial | Profile in graph; goals JSON-only |
| B-KG2-02 | ASSESSMENT · KG2 | Adherence + churn signals ingested | `tests/test_assessment_oracle.py::test_oracle_B_KG2_02_adherence_and_churn_ingested` | implemented | |
| B-KG2-03 | ASSESSMENT · KG2 | Sleep biomarker ingested | `tests/test_assessment_oracle.py::test_oracle_B_KG2_03_sleep_biomarker_ingested` | implemented | HRV/RHR not ingested |
| B-KG2-04 | ASSESSMENT · KG2 | Workout history ingested | `tests/test_assessment_oracle.py::test_oracle_B_KG2_04_workout_history_sessions` | implemented | `WorkoutSession` nodes |
| B-KG2-05 | ASSESSMENT · KG2 | Blood panel + DEXA in graph | `tests/test_assessment_oracle.py::test_oracle_B_KG2_05_labs_dexa_in_graph` | implemented | `LabResult`/`Biomarker` nodes ingested |
| B-KG2-06 | ASSESSMENT · KG2 | Coach↔member chat history in graph | `tests/test_assessment_oracle.py::test_oracle_B_KG2_06_chat_history_in_json_only` | partial | Asserts absence in graph |
| B-KG2-07 | ASSESSMENT · KG2 | Goals/preferences as graph nodes | `tests/test_assessment_oracle.py::test_oracle_B_KG2_07_goals_preferences_graph_nodes` | deferred | JSON fields only |

---

## Build steps 1–10

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| BS-01 | ASSESSMENT · Build 1 | Model & build Movement/Clinical KG | `tests/test_assessment_oracle.py::test_oracle_BS_01_movement_kg_built` | implemented | `kg.ingest` |
| BS-02 | ASSESSMENT · Build 2 | Build Member Context KG from synthetic member | `tests/test_assessment_oracle.py::test_oracle_BS_02_member_context_kg_built` | implemented | |
| BS-03 | ASSESSMENT · Build 3 | 3-pass resolver exact→fuzzy→embedding + abstain | `tests/test_assessment_oracle.py::test_oracle_BS_03_three_pass_resolver` | implemented | Also `tests/test_resolve.py` |
| BS-04 | ASSESSMENT · Build 4 | Safety via graph traversal | `tests/test_assessment_oracle.py::test_oracle_BS_04_safety_graph_traversal` | implemented | Also `tests/test_safety_closure.py` |
| BS-05 | ASSESSMENT · Build 5 | Agentic workout-generation runtime | `tests/test_assessment_oracle.py::test_oracle_BS_05_agentic_workout_runtime` | implemented | LangGraph pipeline |
| BS-06 | ASSESSMENT · Build 6 | Coach copilot over Member Context KG | `tests/test_assessment_oracle.py::test_oracle_BS_06_copilot_retrieval` | implemented | Deterministic walks |
| BS-07 | ASSESSMENT · Build 7 | Dashboard UI: generator + copilot panels | `tests/test_assessment_oracle.py::test_oracle_BS_07_dashboard_ui_panels` | partial | No mock login |
| BS-07-AUTH | ASSESSMENT · Build 7 | Mock coach login + member view | `tests/test_assessment_oracle.py::test_oracle_BS_07_AUTH_mock_login` | deferred | memberId in form |
| BS-08 | ASSESSMENT · Build 8 | Tests for resolver + safety (critical paths) | `tests/test_assessment_oracle.py::test_oracle_BS_08_resolver_and_safety_tests_exist` | implemented | 58+ suite tests |
| BS-09 | ASSESSMENT · Build 9 | Comprehensive README | `tests/test_assessment_oracle.py::test_oracle_BS_09_comprehensive_readme` | implemented | |
| BS-10 | ASSESSMENT · Nice-to-have | Observability / tracing | `tests/test_assessment_oracle.py::test_oracle_BS_10_observability_tracing` | partial | Redacted spans; Langfuse optional |

---

## Ontologies

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| ONT-01 | ASSESSMENT · Ontologies | Subset of OPE/COPPER/SNOMED/PROV-O/SKOS used meaningfully | `tests/test_assessment_oracle.py::test_oracle_ONT_01_ontology_docs_exist` | implemented | Docs + graph layer |

---

## Deliverable

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| DEL-01 | ASSESSMENT · Deliverable | Architecture diagram (Mermaid) | `tests/test_assessment_oracle.py::test_oracle_DEL_01_architecture_mermaid_diagram` | implemented | README |
| DEL-02 | ASSESSMENT · Deliverable | Architecture & tech choices defended | `tests/test_assessment_oracle.py::test_oracle_DEL_02_tech_choices_table` | implemented | |
| DEL-03 | ASSESSMENT · Deliverable | One-command local run | `tests/test_assessment_oracle.py::test_oracle_DEL_03_one_command_docker_compose` | implemented | `docker compose up` |
| DEL-04 | ASSESSMENT · Deliverable | How AI was used to build | `tests/test_assessment_oracle.py::test_oracle_DEL_04_ai_usage_documented` | implemented | |
| DEL-05 | ASSESSMENT · Deliverable | Challenges, trade-offs, decisions | `tests/test_assessment_oracle.py::test_oracle_DEL_05_tradeoffs_documented` | implemented | Built vs deferred section |
| DEL-06 | ASSESSMENT · Deliverable | Production evaluation plan | `tests/test_assessment_oracle.py::test_oracle_DEL_06_production_evaluation_section` | implemented | Metrics in README |
| DEL-07 | ASSESSMENT · Deliverable | 2–3 examples incl. injury + equipment + provenance | `tests/test_assessment_oracle.py::test_oracle_DEL_07_examples_injury_and_equipment` | implemented | Real output excerpts |
| DEL-08 | ASSESSMENT · Deliverable | Guardrails / CDS boundary documented | `tests/test_assessment_oracle.py::test_oracle_DEL_08_guardrails_docs_linked` | implemented | `docs/PRODUCT_BOUNDARY.md` |

---

## Evaluation criteria

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| EVAL-01 | ASSESSMENT · Eval | Graph & ontology modeling does real work | `tests/test_assessment_oracle.py::test_oracle_EVAL_01_graph_does_real_work` | implemented | Closure non-empty |
| EVAL-02 | ASSESSMENT · Eval | Concept resolution quality + graceful degradation | `tests/test_assessment_oracle.py::test_oracle_EVAL_02_resolver_graceful_degradation` | implemented | Abstain path |
| EVAL-03 | ASSESSMENT · Eval | Safety from traversal, not prompt | `tests/test_assessment_oracle.py::test_oracle_EVAL_03_safety_from_traversal` | implemented | |
| EVAL-04 | ASSESSMENT · Eval | Full-stack product thinking for coaches | `tests/test_assessment_oracle.py::test_oracle_EVAL_04_dashboard_helps_coach` | implemented | |
| EVAL-05 | ASSESSMENT · Eval | System design & typed API contracts | `tests/test_assessment_oracle.py::test_oracle_EVAL_05_typed_api_contract` | implemented | |
| EVAL-06 | ASSESSMENT · Eval | Developer experience: one command, clear README | `tests/test_assessment_oracle.py::test_oracle_EVAL_06_docker_and_pytest_dxe` | implemented | |
| EVAL-07 | ASSESSMENT · Eval | GraphRAG both modes contribute | `tests/test_assessment_oracle.py::test_oracle_EVAL_07_graphrag_both_modes` | implemented | Also `tests/test_retrieve.py` |
| EVAL-08 | ASSESSMENT · Eval | Decisions under ambiguity documented | `tests/test_assessment_oracle.py::test_oracle_EVAL_08_decisions_documented_in_readme` | implemented | |

---

## Nice-to-haves (optional tier)

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| NTH-01 | ASSESSMENT · Nice | Graph visualization | `tests/test_assessment_oracle.py::test_oracle_NTH_01_graph_visualization` | deferred | `skip` — optional |
| NTH-02 | ASSESSMENT · Nice | Multi-agent orchestration | `tests/test_assessment_oracle.py::test_oracle_NTH_02_multi_agent_router` | deferred | `skip` — optional |
| NTH-03 | ASSESSMENT · Nice | Streaming responses | `tests/test_assessment_oracle.py::test_oracle_NTH_03_streaming_responses` | deferred | `skip` — optional |
| NTH-04 | ASSESSMENT · Nice | Evaluation pipeline | `tests/test_assessment_oracle.py::test_oracle_NTH_04_eval_pipeline` | deferred | `skip` — optional |
| NTH-05 | ASSESSMENT · Nice | Observability / tracing | `tests/test_assessment_oracle.py::test_oracle_NTH_05_observability_built` | partial | Redaction tests exist |
| NTH-06 | ASSESSMENT · Nice | Deeper SNOMED grounding | `tests/test_assessment_oracle.py::test_oracle_NTH_06_deeper_snomed` | deferred | `skip` — optional |
| NTH-07 | ASSESSMENT · Nice | Longitudinal progression reasoning | `tests/test_assessment_oracle.py::test_oracle_NTH_07_longitudinal_progression` | deferred | `skip` — optional |

---

## Guardrails / CDS boundary

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| GR-01 | docs/PRODUCT_BOUNDARY | Intended use + prohibited clinical scope | `tests/test_assessment_oracle.py::test_oracle_GR_01_product_boundary_doc` | implemented | |
| GR-02 | docs/LANGUAGE_POLICY | Banned patterns load from YAML | `tests/test_assessment_oracle.py::test_oracle_GR_02_language_policy_loads` | implemented | |
| GR-03 | docs/LANGUAGE_POLICY | Clinical verbs blocked | `tests/test_assessment_oracle.py::test_oracle_GR_03_banned_clinical_language` | implemented | Also `tests/test_guardrails.py` |
| GR-04 | docs/PRODUCT_BOUNDARY | productDisclaimer on `/recommend` | `tests/test_assessment_oracle.py::test_oracle_GR_04_product_disclaimer_on_recommend_api` | implemented | |
| GR-05 | docs/PRODUCT_BOUNDARY | UI disclaimer banner | `tests/test_assessment_oracle.py::test_oracle_GR_05_ui_disclaimer_banner` | implemented | |
| GR-06 | docs/PRODUCT_BOUNDARY | Copilot non-diagnostic sublabel | `tests/test_assessment_oracle.py::test_oracle_GR_06_copilot_sublabel_non_diagnostic` | implemented | |
| GR-07 | docs/PHASE_4 | Biomarker clinical interpretation blocked | `tests/test_assessment_oracle.py::test_oracle_GR_07_biomarker_policy_blocks_clinical_verdict` | implemented | Also `tests/test_biomarker_policy.py` |
| GR-08 | docs/GUARDRAILS_PLAN | Copilot deterministic outputs pass scan | `tests/test_assessment_oracle.py::test_oracle_GR_08_copilot_outputs_pass_guardrails` | implemented | |

---

## Infrastructure

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| INF-01 | DECISIONS / README | Live Neo4j on API request path | `tests/test_assessment_oracle.py::test_oracle_INF_01_neo4j_live_api_path` | implemented | get_store() selects Neo4j by env (NEO4J_URI/USER/PASSWORD); in-memory is the hermetic default |

---

## Executable scenarios (cross-cutting)

| id | source | requirement | test | status | notes |
|----|--------|-------------|------|--------|-------|
| SCEN-01 | ASSESSMENT · A | Exclude deadlifts ask — no deadlift names in plan | `tests/test_assessment_oracle.py::test_oracle_SCENARIO_exclude_deadlift_names_absent` | partial | Catalog has 0 deadlifts; graph exclusion deferred |
| SCEN-02 | Guardrails | productDisclaimer matches constant | `tests/test_assessment_oracle.py::test_oracle_SCENARIO_product_disclaimer_matches_constant` | implemented | |

---

## Items not fully automatable

| Item | Why |
|------|-----|
| **Performance &lt;5s** | Requires live LLM + Neo4j timing harness; documented target in README only |
| **Staff-engineer communication quality** | Subjective review of prose in README |
| **Ontology research depth** | Qualitative judgment; partially proxied by SKOS/SNOMED tests |
| **Real SNOMED API ingest** | Network + licensing; hand-curated subset used instead |
