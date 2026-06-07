# ADR — HIPAA-compliant deployment architecture

**Status:** Accepted · **Date:** 2026-06-06 · **Scope:** the `kg/` build · **Extends:** `DECISIONS.md` #3, #5, #6, #8

## Context

Future KG coaching is expanding toward longitudinal health surfaces (labs, biomarkers, DEXA,
GLP-1 — see `DECISIONS.md` #8, `docs/PRODUCT_BOUNDARY.md`). Those surfaces carry PHI, so the
deployment must be HIPAA-grade. Three decisions are locked:

- **Posture: HIPAA-ready now, real PHI later.** Build and verify the controls now; member data stays
  **synthetic** (`data/members/`) until the AWS BAA is signed and the blockers below are closed.
- **LLM observability: self-host Langfuse in our AWS VPC** (already chosen and wired — `DECISIONS.md` #5).
- **Claude access: Amazon Bedrock**, not the first-party Anthropic API.

Governing principle is unchanged: **safety is a deterministic graph traversal, never a prompt.** HIPAA
controls wrap that spine; they do not relocate it into the model.

## Already satisfied by the current build (do not re-litigate)

| Concern | Where | Note |
|---|---|---|
| Single-vendor Claude, no cross-cloud failover | `src/kg/generate.py:41` | `DECISIONS.md` #3 — degrade-in-place, never fail over to a 2nd cloud |
| Zero embedding egress (offline TF-IDF) | `src/kg/embed.py` | PHI never leaves for embedding; resolver **abstains** rather than mis-resolve |
| Self-host Langfuse, redaction allowlist + fail-closed | `src/kg/observability.py` | `DECISIONS.md` #5 — traces are PHI; default-deny boundary already wired |
| PoLP + server-bound principals (anti-IDOR) | `src/kg/auth.py`, `api/main.py:87` | `DECISIONS.md` #6 — `memberId` authorized against server-bound caller, never trusted from body |
| CDS-language guardrails, product boundary | `src/kg/guardrails.py`, `docs/LANGUAGE_POLICY.yaml` | `DECISIONS.md` #8 — wellness/coaching, not SaMD |
| Swappable Neo4j adapter | `src/kg/graph_store_neo4j.py` | `DECISIONS.md` #2 — in-memory for tests, Neo4j for deploy |

> The stale top-level `1-multi-agent/` and `2-knowledge-graph/` directories are **not** the live build
> and are out of scope for this ADR (their OpenAI fallbacks never existed in `kg/`).

## Decisions

Each: decision · tradeoff · reversal trigger · status (✅ done / ➕ new / ⛔ blocker before PHI).

1. **Claude via Amazon Bedrock** (`anthropic.AnthropicBedrock`), model `anthropic.claude-sonnet-4-6`
   (generate) and `anthropic.claude-haiku-4-5` (cheap nodes); regional inference-profile form
   `us.anthropic.claude-*` where required. *Tradeoff:* Claude stays inside our AWS account under the
   **AWS BAA** — so Zero Data Retention is satisfied by Bedrock's data policy (no prompt/completion
   storage, no provider sharing, in-region) rather than a separate Anthropic ZDR agreement; the cost is
   **no server-side tools / managed agents** and some feature lag. *Reversal trigger:* we need server-side
   tools or same-day model parity → switch to first-party Anthropic API + signed BAA + ZDR, or Claude
   Platform on AWS. *Status:* ➕ new — single change point at `src/kg/generate.py:140-145` (+ id `:41`).

2. **LLM observability: self-host Langfuse in the VPC**, Postgres + ClickHouse on KMS-encrypted EBS;
   keep the allowlist, fail-closed redaction span. *Tradeoff:* full data residency (PHI in traces never
   leaves our boundary) vs. we operate the stack. *Reversal trigger:* ops burden outweighs control →
   Langfuse Cloud Enterprise under a BAA (PHI then leaves the boundary to a subprocessor). *Status:*
   ✅ decided (`DECISIONS.md` #5, `src/kg/observability.py`); ➕ the VPC + encrypted-store hosting is new.

3. **Frontend: keep vanilla (Lit only if interactivity grows); never React-for-compliance.** The
   framework is not a HIPAA control. The real controls: strict CSP, **self-hosted fonts**, no third-party
   CDNs/analytics, no PHI in `localStorage`. *Tradeoff:* Lit/vanilla = small auditable supply surface;
   React = ecosystem/velocity but a larger dependency/CVE tree to track. *Reversal trigger:* the dashboard
   becomes a rich SPA a small team can't sustain in vanilla → adopt Lit (web components, no heavy build).
   *Status:* ⛔ `web/index.html:8-11` pulls Google Fonts — must self-host before PHI.

4. **Compute: ECS Fargate on HIPAA-eligible AWS**, images in ECR with scanning, private subnets.
   *Tradeoff:* Fargate = least ops (no node patching); EKS = more control/more burden; App Runner =
   simplest but weaker network control. *Reversal trigger:* we need GPU or k8s-native operators → EKS.
   *Status:* ⛔ requires signed AWS BAA + in-account run.

5. **Datastore: self-host Neo4j on KMS-encrypted EBS**, private subnet, creds in Secrets Manager;
   Neo4j Enterprise only if native RBAC/TDE is needed. *Tradeoff:* Community lacks at-rest encryption +
   RBAC → volume-level KMS encryption covers at-rest; Enterprise/Aura add cost and (Aura) BAA
   uncertainty. *Reversal trigger:* per-role data scoping must be enforced in the DB (`DECISIONS.md` #6
   v2 `RoleScope`) → Neo4j Enterprise RBAC. *Status:* ⛔ encryption + secret-managed creds + private subnet.

6. **Secrets: AWS Secrets Manager + KMS**, runtime injection. *Tradeoff:* rotatable/audited vs. a little
   wiring. *Reversal trigger:* none expected. *Status:* ⛔ replace env-var API key (`generate.py`) and
   Neo4j creds with Secrets Manager.

7. **Encryption at rest: customer-managed KMS keys + rotation** across EBS (Neo4j, ClickHouse, Postgres),
   S3 backups, Secrets Manager. **In transit: TLS everywhere** (ALB→app, app→Neo4j `bolt+s`,
   app→ClickHouse) + **VPC endpoints** for Bedrock/S3/Secrets (keeps traffic off the public internet).
   *Status:* ⛔.

8. **AuthN at the edge: Cognito/OIDC**, feeding the server-bound principal the authz layer already
   expects. *Tradeoff:* none — authz (anti-IDOR caseload) is already built (`src/kg/auth.py`); only
   authentication is missing. *Reversal trigger:* enterprise SSO required → SAML/OIDC federation.
   *Status:* ⛔ `api/main.py:17` states "v1 demo has no auth layer."

9. **Audit trail: append-only PHI-access log** (who · what · when · which member), separate sink, ~6-yr
   retention (HIPAA §164.312(b)). *Tradeoff:* a second log path. *Reversal trigger:* none.
   *Status:* ➕ new — sits alongside `src/kg/observability.py`.

10. **Data lifecycle: encrypted automated backups, defined retention, break-glass restore**; de-identify
    for analytics; BAA must cover every subprocessor. *Status:* ⛔ before PHI.

## Explicitly rejected

- **A medical-specific LLM.** The safety guarantee is the graph closure (`CONTRAINDICATES ∪
  BILATERAL_PAIR`), not the model — a medical-tuned LLM changes neither safety nor compliance posture and
  adds procurement/BAA friction and weaker general reasoning. The KG is the differentiator.
- **OpenAI / any second inference vendor in a PHI path** (`DECISIONS.md` #3). No AWS-BAA path; would breach.
- **Langfuse Cloud (default).** Rejected for now in favor of self-host; held as the documented reversal.
- **React as a compliance measure.** Framework choice is not a HIPAA control.

## Hard blockers before any real PHI

- [x] Bedrock client swap + model-id prefix — `src/kg/generate.py` (`BedrockGenerator`, `AnthropicBedrock`, `anthropic.claude-sonnet-4-6`); `anthropic[bedrock]` locked. *Code done; deploy-side IAM role + region pending.*
- [x] Self-host fonts + CSP/security headers — `web/index.html` (Google Fonts removed), `api/main.py` (`_security_headers` middleware, strict CSP). *Brand woff2 vendoring is a design follow-up.*
- [x] Edge authn → server-bound principal (code seam) — `src/kg/identity.py` (`resolve_principal`, fail-closed) + `require_principal` on every PHI route. *Cognito pool is deployment.*
- [x] PHI-access audit trail — `src/kg/audit.py` wired into /recommend·/copilot·/series·/members (allow + deny). *Retention sink is deployment.*
- [x] Secrets-from-env / no insecure default (code) — `Neo4jGraph.from_env()` (TLS-required, fail-closed); `docker-compose.yml` requires `NEO4J_PASSWORD`. *Secrets Manager wiring is deployment.*
- [ ] **Deployment-plane (AWS) — see `docs/DEPLOY_HIPAA.md`:** signed BAA · KMS at rest · TLS in transit · VPC/private subnets/endpoints · Secrets Manager · Cognito pool · audit retention · backups/DR.
