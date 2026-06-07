# NEXT STEPS — local end-to-end demo & delivery

How to run the full coach-dashboard demo locally, what env vars exist, and the exact
story on Claude/LLM keys. **The demo needs zero secrets and zero LLM keys** — the core
path is deterministic. Keys are only for the *optional* live-LLM generator (see §4).

---

## 1. Prerequisites

- **uv** (Python package manager) and **Python 3.11+** — the only hard requirement.
- **Docker** — optional, only for the full-stack path (Neo4j + Langfuse) in §3 Option B.

## 2. Fastest e2e demo — no Docker, no keys (recommended)

```bash
cd kg
uv run uvicorn api.main:app --reload      # → http://localhost:8000
```

This is the full dashboard, end-to-end, with **no environment setup**:

- **In-memory graph** (seed members ingested at boot) — no database.
- **Mock auth** — binds the seed coach (`KG_DEV_AUTH` defaults on; ASSESSMENT allows mock auth).
- **Deterministic generator** — workouts are built straight from the graph-filtered safe
  candidate set; **no LLM call, no API key, fully reproducible**.

Open http://localhost:8000 and demo: switch members → "Build workout plan" (injury-safe
plan + safety badges) → open the provenance drawer (every pick/exclusion traces to a
`GraphPath`) → uncheck equipment to see live re-substitution → Coach copilot → the
muscle-load card + trend charts.

## 3. Full-stack demo (Docker: Neo4j + API + UI)

```bash
cd kg
cp .env.example .env          # local dev secrets (gitignored); compose requires NEO4J_PASSWORD
docker compose up             # → http://localhost:8000
# optional self-hosted Langfuse tracing:
docker compose --profile observability up     # Langfuse UI → http://localhost:3000
```

Setting `NEO4J_URI`+`NEO4J_USER`+`NEO4J_PASSWORD` makes the API use the **live Neo4j**
adapter (seeded idempotently on first boot); otherwise it stays in-memory.

> `docker compose` auto-loads `.env`. The §2 `uvicorn` path does **not** — keep it env-free
> for the zero-secrets demo (don't export `NEO4J_*`, or it will try to reach a DB).

## 4. LLM / Claude keys — the honest story

**The demo does not use an LLM and needs no key.** Generation is the deterministic stub
(`kg.generate.DeterministicStubGenerator`); `recommend()` defaults to it and `api/main.py`
never passes another generator. Safety + explainability are deterministic graph traversal,
not a prompt — so the gradable core runs with nothing to configure.

To exercise the **real Claude generator**, the build uses **Amazon Bedrock** (ADR #1) — so
you provide **AWS credentials, not an Anthropic API key**:

| What | Value |
|---|---|
| Bedrock model access | Enable `anthropic.claude-sonnet-4-6` in your AWS account/region (Bedrock console) |
| `AWS_REGION` | e.g. `us-east-1` |
| AWS credentials | the standard chain — `aws sso login`, or `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (+ `AWS_SESSION_TOKEN`) |
| `BEDROCK_MODEL_ID` | optional; defaults to `anthropic.claude-sonnet-4-6` (or the regional profile `us.anthropic.claude-sonnet-4-6`) |

**One code step is required** to put it on the request path (today the API always uses the
stub). In `api/main.py`, wire the generator into the `recommend(...)` call:

```python
import os
from kg.generate import BedrockGenerator
# inside recommend_endpoint, before calling recommend():
gen = BedrockGenerator() if os.getenv("AWS_REGION") else None
response = recommend(store, request, generator=gen,
                     practitioner_id=principal.practitioner_id, role_id=principal.role_id)
```

The runtime re-validates any LLM output against the contraindication closure (defense-in-depth),
so the safety guarantee holds regardless of the generator.

**Alternative — first-party Anthropic API key** (if you'd rather not use Bedrock): swap the
client in `kg/src/kg/generate.py` from `AnthropicBedrock()` back to `anthropic.Anthropic()`
and set `ANTHROPIC_API_KEY=sk-ant-...`. This is the documented reversal in
`docs/ADR_HIPAA_DEPLOYMENT.md` #1 (gives up the AWS-BAA boundary).

## 5. Environment variables (reference)

Every var is optional for the §2 demo. Defaults shown.

| Var | Default | Needed for |
|---|---|---|
| `KG_DEV_AUTH` | `1` (mock auth on) | Demo. Set `0` to force fail-closed 401 (no IdP) — staging only. |
| `KG_OIDC_JWKS_URL` / `_ISSUER` / `_AUDIENCE` | unset | **Prod** edge auth (Cognito/OIDC); not for the demo. |
| `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` | unset → in-memory | Live Neo4j (Docker path). Compose requires the password. |
| `KG_REQUIRE_TLS` | `1` | Neo4j TLS enforcement; `.env.example` sets `0` for local plaintext bolt. |
| `AWS_REGION` / AWS creds / `BEDROCK_MODEL_ID` | unset / `anthropic.claude-sonnet-4-6` | Live Claude generator via Bedrock (§4). |
| `ANTHROPIC_API_KEY` | unset | Only if you switch to the first-party Anthropic client (§4 alternative). |
| `LANGFUSE_HOST` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | unset | Self-hosted Langfuse tracing (redacted); all three required or tracing is a no-op. |

## 6. Verify before delivering

```bash
cd kg
uv run pytest -q        # 187 passing (7 skipped, deterministic, hermetic)
uv run ruff check       # clean
```

## 7. Troubleshooting (operational gotchas)

- **Dashboard looks "all broken"** (equipment pills gone, graph hidden, prompts generic) → it's a
  **401**, not a UI bug: a stale server or `KG_DEV_AUTH=0`. Restart the API with `KG_DEV_AUTH=1`
  (the default) and hard-refresh.
- **Edited seed data or code and don't see it?** `get_store()` is `@lru_cache`d — **restart the API**
  to pick it up. The static UI is served live (StaticFiles), so HTML/CSS/JS edits only need a
  hard-refresh, no rebuild.
- **Seed data lives in two copies** — only `kg/data/members/*.json` is ingested; keep the top-level
  `data/` copy in sync if you edit members.
- **`docker compose up` fails on a missing password** → `cp .env.example .env` first (compose
  requires `NEO4J_PASSWORD`; no insecure default).

## 8. Delivery checklist

- [ ] Commit the working tree on a branch; push to the GitHub repo.
- [ ] Confirm `README.md` "Run locally" matches §2/§3 here; `cp .env.example .env` noted for Docker.
- [ ] Synthetic data only — `data/members/*.json` are synthetic (no real PHI). ✓ by design.
- [ ] (Optional) capture screenshots of the dashboard (desktop + ~360px mobile) for the README.
- [ ] (Optional) wire the live Bedrock generator per §4 if you want an LLM-backed demo.
- [ ] Share the repo link.

## 9. Future work (beyond the demo)

- Wire the live generator behind an env toggle (so §4 needs no code edit).
- 3 deterministic recommendation tracks over the shared safe candidate set
  (goal-emphasis / joint-sparing / time-efficient), each `GraphPath`-explained.
- Production hardening — see `docs/ADR_HIPAA_DEPLOYMENT.md` + `docs/DEPLOY_HIPAA.md`.
