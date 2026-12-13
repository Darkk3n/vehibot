# VehiBot

[![CI](https://github.com/Darkk3n/vehibot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Darkk3n/vehibot/actions/workflows/ci.yml?query=branch%3Amain)

**Tu copiloto vehicular en Telegram.** Registra y consulta en lenguaje natural todo sobre tus vehículos: datos, póliza, tarjeta de circulación, servicios y vencimientos, con recordatorios automáticos.

*Telegram bot (plus a minimal web chat) that records and answers, in natural language, everything about your vehicles. 100% serverless on AWS.*

Entry for the CódigoFacilito + AWS hackathon, **"Copilotos inteligentes"** challenge.

## The problem it solves

Vehicle information is scattered: a policy PDF in an email, the registration card in the glovebox, service dates in a notebook. People miss insurance renewals and oil changes. VehiBot keeps all of it in one chat, answers questions like *"¿cuándo vence mi seguro?"* and messages you before something is due.

## Architecture

```
Telegram ──► API Gateway (HTTP API) ──► webhook λ ──► SQS ──► engine λ ──► Bedrock (Converse + tools)
                 │   POST /webhook                               │
                 │   POST /chat  ◄── web chat (React, S3+CloudFront)  └──► use cases ──► DynamoDB (single table)
                 │   GET  /health   (public, no auth)                                  └──► KMS (field encryption)
EventBridge Scheduler ──► reminders λ ──► GSI1 (due dates) ──► Telegram sendMessage
```

- **Clean Architecture:** `interfaces → application → domain`; `infrastructure` implements the ports. Enforced by `tests/unit/test_architecture.py`.
- **The model never touches the database.** It can only call tools, which are use cases; the owner id comes from the authenticated message.
- **Field-level encryption** (KMS envelope, AES-GCM) for plates, VIN, policy and registration numbers. Tools return placeholders such as `{{PLACA:veh1}}`; decrypted values never enter a prompt or a log.
- **Region:** `us-east-2`. One least-privilege role per function, all under the `vehibot-boundary` permissions boundary.

### Endpoints

| Method | Path | Auth | Purpose | Since |
|---|---|---|---|---|
| GET | `/health` | none | Liveness: `{"status":"ok","statusCode":200,"message":"VehiBot service is healthy","env":"dev","timestamp":"<UTC ISO-8601>"}`; `env` is `dev` or `prod`, so a tester can tell which stack a URL belongs to | Stage 0 |
| POST | `/webhook` | Telegram secret token header | Telegram updates | Stage 2 |
| POST | `/chat/session` | one-time code from the bot's `/web` command | `{code}` → `{token}` (valid 12 h) | Stage 5 |
| POST | `/chat` | `Authorization: Bearer <token>` | `{message}` → `{reply}`; 401 asks for a new code | Stage 5 |

## Domain model

Pure Python in `src/vehibot/domain` (no AWS, no I/O, no logging). Key design: [docs/data-model.md](docs/data-model.md).

- **Entities:** `Owner`, `Vehicle`, `InsurancePolicy`, `RegistrationCard`, `ServiceEvent`, `MaintenancePlan`. All are immutable and validated on creation.
- **Sensitive values:** `Plate`, `Vin`, `PolicyNumber` and `RegistrationNumber` are validated in clear but print as `***`. Entities only hold them sealed (`SealedValue`, ciphertext). Only `vin_last4` stays in clear.
- **Maintenance rules** (`domain/services/maintenance.py`):
  - A plan is due at whichever comes first, km or date.
  - Default intervals: oil 10,000 km / 6 months, major service 40,000 km / 24 months, tire rotation 10,000 km, new tires 50,000 km / 5 years, battery 3 years.
  - Warn when fewer than 1,000 km remain.
  - Remind 15 days ahead, and never twice within 7 days.
  - Logging a service resets the plan.
- **Ports** (`application/ports`): repositories scoped by owner with optimistic locking, `FieldCipher` (seal/reveal with audit), `AuditLog`, `AppLogger`, `Clock`, `IdGenerator`, `RequestContext`. The conversation ports (`LlmClient`, `ConversationStore`, `ChatChannel`) are a draft for Gerardo to shape.

## Stack

Python 3.12 · AWS SAM · Lambda (arm64) · API Gateway HTTP API · SQS · DynamoDB on-demand · KMS · EventBridge Scheduler · Bedrock (Nova 2 Lite) · S3 + CloudFront · SSM Parameter Store · CloudWatch · GitHub Actions with OIDC · React (Vite).

## Repository layout

```
src/vehibot/
  domain/          entities, value objects, pure rules (no AWS, no I/O)
  application/     ports, use cases, tools (JSON schemas -> use cases)
  infrastructure/  dynamodb, kms, bedrock, telegram
  interfaces/      Lambda handlers (health, webhook, worker, web_chat, reminders)
infra/bootstrap.yaml   one-time account bootstrap (OIDC, roles, boundary, CloudTrail, budget)
template.yaml          workload stack (vehibot-dev / vehibot-prod)
docs/                  architecture, data model, prerequisites, ADRs
tests/{unit,integration}/
```

## Getting started

1. Install the tools and get access: **[docs/prerequisites.md](docs/prerequisites.md)**.
2. Install, lint and test:
   ```bash
   make install
   make lint
   make test
   ```
3. Deploy dev and call the health check (needs `aws login --profile vehibot`):
   ```bash
   make deploy   # runs make build first
   curl "$(aws cloudformation describe-stacks --stack-name vehibot-dev --profile vehibot --region us-east-2 --query "Stacks[0].Outputs[?OutputKey=='HealthUrl'].OutputValue" --output text)"
   ```

Web chat: `cd web && pnpm install`, then `make web`. Without `VITE_API_URL` (see `web/.env.example`) it runs in demo mode. To log in, send `/web` to the bot and type the code it replies with (valid 10 minutes, once). Browser calls need the page's origin in the `WebOrigins` template parameter (default `http://localhost:5173`).

`make deploy` only targets dev. Prod is deployed from GitHub Actions with approval from the other team member.

## Deployment

Every check runs and passes before an environment changes. Both deploy workflows first call `ci.yml` on the commit being deployed, then:

| Gate | Where | Catches |
|---|---|---|
| ruff, mypy, pytest, cfn-lint, `sam validate --lint` | `ci.yml` | Code, type and template schema errors |
| cfn-guard (`infra/guard/*.guard`) | `ci.yml` | Project rules a linter can't see: boundary and `vehibot-${Env}-*` names on every role, tags, retained table and key, 7-day logs, HTTP API throttling, no Bedrock `Resource: "*"`, encrypted queues/buckets, no hourly-billed resources |
| IAM Access Analyzer `ValidatePolicy` (`scripts/validate_policies.py`) | PRs (`vehibot-gha-ci`) and each deploy (deploy role) | Invalid actions, condition keys and ARNs; security warnings (blocking: `ERROR`, `SECURITY_WARNING`) |
| Drift detection | prod, before the change set and again before executing | Console changes to `vehibot-prod` |
| CloudFormation pre-deployment validation | `sam deploy --no-execute-changeset` | Property syntax and resource name conflicts (fail); quota, S3 emptiness and Config recorder (warn). Read with `describe-events` |
| Change-set report (`scripts/deploy_gate.py report`) | before executing | A replacement or removal of `Table` or `FieldKey`; shows validation results and changes in the job summary |
| Smoke checks (`scripts/deploy_gate.py smoke`) | after executing | `GET /health` is 200 with `status` and `env` matching the deployed environment; motor, webhook and webchat exist with their env vars and the right `LOG_LEVEL` |

- **dev** (`deploy-dev.yml`): on every push to `main`. Creates the change set, reports, executes, smoke-checks.
- **prod** (`deploy-prod.yml`): manual dispatch from `main` or a `v*` tag, in the GitHub `production` environment. The `plan` job checks drift, creates the change set and writes the report to the job summary; the `deploy` job, approved by the other team member, re-checks drift and executes **that** change set, then smoke-checks. The prod role trusts only `production` tokens, so GitHub asks for approval on both jobs.
- What no gate can catch before a real deploy: runtime IAM and KMS behaviour (a role missing a permission, the boundary or a key policy denying a call). That is why dev deploys first on every merge, and why prod runs a canary once the `live` alias is in the template.

Locally: `make guard` (needs cfn-guard) and `make policies` (needs `aws login`).

## Progress

| Stage | Scope | Done when | Status |
|---|---|---|---|
| 0 Kickoff | AWS project, budget, bootstrap, repo, tooling, CI, `GET /health` | Both `sam deploy` a hello world | ✅ bootstrap, tooling, CI, prerequisites, `/health` live in dev, both deploys, Telegram bots and SSM parameters |
| 1 Contracts | Domain entities and value objects, ports, 11 tool schemas, system prompt | Ports reviewed in PR | ✅ domain, maintenance rules, ports, data model, tool schemas, system prompt, engine loop, Bedrock and Telegram clients |
| 2 Channel and data | SAM template, DynamoDB repository, webhook, dedupe, SQS | A message is stored | ✅ table, updates queue + DLQ, webhook and engine roles, DynamoDB repositories for every port (Francisco) · ✅ `POST /webhook` (secret check, dedupe, enqueue), engine worker on the queue, conversation store, Nova 2 Lite grant (Gerardo) |
| 3 Register and query | Encryption, owner/vehicle/document use cases, tool-use loop | "Dame mis placas" works; only ciphertext stored | ✅ use cases behind the 12 chat tools (tested with fakes and live with Nova 2 Lite) · ✅ field key, KMS envelope cipher with cached data keys, audit entry on every reveal, wired into the engine (Francisco) · 🚧 end-to-end check in dev ("Dame mis placas", only ciphertext stored, audit item written) |
| 4 Events and maintenance | Rules, GSI, reminders, event/odometer/plan tools | A reminder arrives unprompted | ⏳ |
| 5 Polish and demo | Tests, alarms, costs, prod deploy with canary, web chat | Public page, video, clean repo | 🚧 web chat page scaffold · 🚧 `/chat/session` + `/chat` backend, `/web` login code (Gerardo) · 🚧 deploy workflows with pre-deployment gates: cfn-guard, Access Analyzer, change-set validation report, prod drift check, smoke checks (canary still to add); dev deploys from `main` are green · ⏳ S3 + CloudFront hosting |

## Security

- Public repo: no secrets, ever. Bot tokens live in SSM SecureString; deploys use GitHub OIDC (no AWS keys).
- Field-level encryption, audit item on every decrypt, no sensitive data in logs or LLM prompts.
- `GET /health` is the only unauthenticated route; it reads no data and is throttled.

## Team

- **Francisco:** infrastructure, data, encryption, domain.
- **Gerardo:** Telegram, AI engine, conversational experience, web chat.

## License

MIT
