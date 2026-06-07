# DEPLOY_HIPAA — deployment-plane controls

Companion to `ADR_HIPAA_DEPLOYMENT.md`. The ADR's code-plane blockers are done in
this repo (Bedrock transport, edge-authn seam, PHI audit trail, security headers/CSP,
self-hosted fonts, Neo4j secrets-from-env, compose no-insecure-default). The controls
below are **AWS provisioning, not application code** — they are owned by the
deployment (Terraform/CDK + AWS console), verified out-of-band, and are **prerequisites
before any real PHI**. This file is the checklist + the exact setting per control, so
nothing is hand-waved.

| Control (ADR ref) | AWS service / setting | Verify |
|---|---|---|
| **Signed BAA** (ADR #1, #10) | AWS Artifact → accept the AWS BAA for the account; confirm Bedrock + every service holding PHI is HIPAA-eligible | BAA on file; account in scope |
| **Bedrock in-account** (#1) | Enable Claude models in-region; app uses the AWS credential chain (task IAM role). No `ANTHROPIC_API_KEY` anywhere | `aws bedrock list-foundation-models`; task role has `bedrock:InvokeModel` only |
| **Compute** (#4) | ECS Fargate; images in ECR with scan-on-push; tasks in **private** subnets; ALB terminates TLS | `aws ecr describe-image-scan-findings`; no public task IPs |
| **Encryption at rest — KMS** (#7) | Customer-managed KMS keys + rotation on: EBS (Neo4j, Langfuse Postgres/ClickHouse/MinIO), S3 backups, Secrets Manager | `aws kms get-key-rotation-status`; volumes/buckets show the CMK |
| **Encryption in transit** (#7) | TLS end-to-end: ALB→app (HTTPS), app→Neo4j (`neo4j+s://`, `KG_REQUIRE_TLS=1`), app→ClickHouse/Postgres (TLS), `LANGFUSE_HOST=https://…` | `Neo4jGraph.from_env()` rejects non-TLS URIs; ALB listener is 443-only |
| **Network isolation** (#13) | One VPC; private subnets; security groups deny-by-default; **VPC endpoints** for Bedrock, S3, Secrets Manager (no public egress for PHI) | No public Neo4j/ClickHouse; flow logs show egress via endpoints |
| **Secrets** (#6) | AWS Secrets Manager → injected as task env (`NEO4J_PASSWORD`, Langfuse `ENCRYPTION_KEY`/`SALT`, Postgres/ClickHouse/MinIO/Redis creds). Replace the zeroed compose `ENCRYPTION_KEY` with a real 256-bit key | No secret in image/repo/compose default; `git grep` clean |
| **Edge authn** (#8) | Amazon Cognito user pool (or OIDC IdP); set `KG_OIDC_JWKS_URL`/`KG_OIDC_ISSUER`/`KG_OIDC_AUDIENCE`; **unset `KG_DEV_AUTH`** in prod | App returns 401 without a valid bearer JWT (test: `test_auth_fail_closed_without_dev_or_oidc`) |
| **Audit retention** (#9) | Route the `kg.audit` logger → CloudWatch Logs group with ≥6-yr retention (or immutable S3); never expires | `aws logs describe-log-groups` shows retention; records present per access |
| **Backups / DR** (#10) | Automated encrypted Neo4j + Langfuse-store backups; defined retention; documented break-glass restore runbook + periodic restore test | Last restore test date on file |
| **Langfuse self-host** (#2) | Run the `observability` stack in-VPC on KMS-encrypted EBS; redaction is allowlist/fail-closed in code (`kg.observability`) | Traces carry only allowlisted scalars (no memberId) |

## Prod env delta from local

- `KG_DEV_AUTH` **unset**; `KG_OIDC_*` set → fail-closed JWT auth.
- `KG_REQUIRE_TLS` unset/`1`; `NEO4J_URI=neo4j+s://…`.
- All `*-dev-*` compose defaults overridden by Secrets Manager values.
- `AWS_REGION` set; task IAM role grants `bedrock:InvokeModel` (no static keys).
