# VehiBot

[![CI](https://github.com/Darkk3n/vehibot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Darkk3n/vehibot/actions/workflows/ci.yml?query=branch%3Amain)

**Tu copiloto vehicular en Telegram.** Registra y consulta en lenguaje natural todo sobre tus vehículos: datos, póliza, tarjeta de circulación, servicios y vencimientos, con recordatorios automáticos.

*Telegram bot (plus a minimal web chat) that records and answers, in natural language, everything about your vehicles. 100% serverless on AWS.*

Entry for the CódigoFacilito + AWS hackathon, **"Copilotos inteligentes"** challenge.

## The problem it solves

Vehicle information is scattered: a policy PDF in an email, the registration card in the glovebox, service dates in a notebook. People miss insurance renewals and oil changes. VehiBot keeps all of it in one chat, answers questions like *"¿cuándo vence mi seguro?"* and messages you before something is due.

## Architecture

<p align="center">
  <img src="docs/assets/architecture.svg" alt="VehiBot architecture: Telegram and the web chat reach API Gateway; the webhook function queues updates in SQS for the motor function; motor and webchat call Bedrock tools that run use cases over DynamoDB and KMS; EventBridge Scheduler runs the reminders function daily." width="100%">
</p>

How a message flows:

| | Step | What happens |
|---|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/aws-icons/users-dark.svg"><img src="docs/assets/aws-icons/users.svg" width="32" alt="User"></picture> | 1. Telegram user | Writes to the bot. Telegram calls our webhook with the secret token header. |
| <img src="docs/assets/aws-icons/api-gateway.svg" width="32" alt="Amazon API Gateway"> | 2. API Gateway (HTTP API) | Routes `POST /webhook`, `POST /chat/session`, `POST /chat` and the public `GET /health`. Throttled per route. |
| <img src="docs/assets/aws-icons/lambda-function.svg" width="32" alt="AWS Lambda function"> | 3. `webhook` function | Checks `X-Telegram-Bot-Api-Secret-Token`, dedupes `update_id`, enqueues and answers 200 right away. |
| <img src="docs/assets/aws-icons/sqs-queue.svg" width="32" alt="Amazon SQS queue"> | 4. SQS updates queue + DLQ | Decouples Telegram from the model; failed messages land in the dead-letter queue. |
| <img src="docs/assets/aws-icons/lambda-function.svg" width="32" alt="AWS Lambda function"> | 5. `motor` function (engine) | Runs the tool-use loop and replies with Telegram `sendMessage`. `webchat` runs the same engine synchronously for `POST /chat`. |
| <img src="docs/assets/aws-icons/bedrock.svg" width="32" alt="Amazon Bedrock"> | 6. Amazon Bedrock | Nova 2 Lite through the Converse API. The model only picks tools; each tool is a use case. |
| <img src="docs/assets/aws-icons/dynamodb-table.svg" width="32" alt="Amazon DynamoDB table"> | 7. DynamoDB single table | Owner-scoped reads and writes, optimistic locking, sparse `GSI1` for due dates. |
| <img src="docs/assets/aws-icons/kms.svg" width="32" alt="AWS KMS"> | 8. AWS KMS | Envelope encryption of plates, VIN, policy and registration numbers. |
| <img src="docs/assets/aws-icons/eventbridge-scheduler.svg" width="32" alt="Amazon EventBridge Scheduler"> | 9. EventBridge Scheduler → `reminders` | Daily run at 9:00 (Mexico City) that queries `GSI1` for the next 15 days and overdue items, and sends each owner one Telegram message. Not resent within 7 days. Never decrypts. |
| <img src="docs/assets/aws-icons/cloudfront.svg" width="32" alt="Amazon CloudFront"> | Web chat hosting | React page in a private S3 bucket, served over HTTPS by CloudFront (origin access control, security headers). The deploy workflows build and publish it. |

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

Python 3.12 (boto3, Powertools) · AWS SAM · React (Vite) · GitHub Actions with OIDC. Everything runs in `us-east-2`, serverless and pay-per-use: nothing is billed by the hour.

| | Service | Used for |
|---|---|---|
| <img src="docs/assets/aws-icons/lambda.svg" width="40" alt="AWS Lambda"> | **AWS Lambda** (arm64, no VPC) | One function per job: `health`, `webhook`, `motor`, `webchat`, `reminders`. Each deploy publishes a version; AWS CodeDeploy moves the `live` alias that every trigger calls (all at once in dev, `Canary10Percent5Minutes` in prod) |
| <img src="docs/assets/aws-icons/api-gateway.svg" width="40" alt="Amazon API Gateway"> | **Amazon API Gateway** (HTTP API) | Public routes with per-route throttling |
| <img src="docs/assets/aws-icons/sqs.svg" width="40" alt="Amazon SQS"> | **Amazon SQS** | Updates queue between webhook and engine, with a DLQ; engine concurrency 2 (dev) / 5 (prod) |
| <img src="docs/assets/aws-icons/bedrock.svg" width="40" alt="Amazon Bedrock"> | **Amazon Bedrock** | Nova 2 Lite (`us.amazon.nova-2-lite-v1:0`) through the Converse API with tool use |
| <img src="docs/assets/aws-icons/dynamodb.svg" width="40" alt="Amazon DynamoDB"> | **Amazon DynamoDB** (on-demand) | Single table `vehibot-${Env}`, sparse `GSI1` for due dates, TTL for conversation, dedupe and audit items |
| <img src="docs/assets/aws-icons/kms.svg" width="40" alt="AWS KMS"> | **AWS KMS** | Field key for envelope encryption (AES-GCM, cached data keys), rotation on |
| <img src="docs/assets/aws-icons/eventbridge.svg" width="40" alt="Amazon EventBridge"> | **Amazon EventBridge Scheduler** | Daily reminders run (`vehibot-${Env}-reminders`) |
| <img src="docs/assets/aws-icons/s3.svg" width="40" alt="Amazon S3"> | **Amazon S3** | Web chat static files (`vehibot-${Env}-web-<account>`, private) and deploy artifacts |
| <img src="docs/assets/aws-icons/cloudfront.svg" width="40" alt="Amazon CloudFront"> | **Amazon CloudFront** | HTTPS delivery of the web chat page |
| <img src="docs/assets/aws-icons/systems-manager.svg" width="40" alt="AWS Systems Manager"> | **AWS Systems Manager Parameter Store** | Bot tokens and webhook secret as SecureString under `/vehibot/${Env}/` |
| <img src="docs/assets/aws-icons/cloudwatch.svg" width="40" alt="Amazon CloudWatch"> | **Amazon CloudWatch** | Structured JSON logs with 7-day retention; an errors alarm per function on its `live` alias (canary rollback), DLQ and API 5xx alarms |
| <img src="docs/assets/aws-icons/cloudformation.svg" width="40" alt="AWS CloudFormation"> | **AWS CloudFormation** (via SAM) | `vehibot-dev` / `vehibot-prod` stacks, change sets, drift checks |
| <img src="docs/assets/aws-icons/iam.svg" width="40" alt="AWS IAM"> | **AWS IAM** | One least-privilege role per function, GitHub OIDC roles, `vehibot-boundary` |
| <img src="docs/assets/aws-icons/cloudtrail.svg" width="40" alt="AWS CloudTrail"> | **AWS CloudTrail** | `vehibot-trail` records management API activity in the project (who changed what) |
| <img src="docs/assets/aws-icons/budgets.svg" width="40" alt="AWS Budgets"> | **AWS Budgets** | Cost alert for the project |

## Repository layout

```
src/vehibot/
  domain/          entities, value objects, pure rules (no AWS, no I/O)
  application/     ports, use cases, tools (JSON schemas -> use cases)
  infrastructure/  dynamodb, kms, bedrock, telegram
  interfaces/      Lambda handlers (health, webhook, motor, web_chat, reminders)
infra/bootstrap.yaml   one-time account bootstrap (OIDC, roles, boundary, CloudTrail, budget)
infra/guard/           cfn-guard rules for both templates
template.yaml          workload stack (vehibot-dev / vehibot-prod)
scripts/               deploy gates, IAM policy validation, web chat publishing
web/                   React (Vite) chat page
docs/                  architecture, data model, prerequisites, ADRs, assets (diagram, AWS icons), brand (logos, bot avatars, icons)
tests/{unit,integration}/
```

Where each AWS service lives in the code:

| | Folder | Talks to |
|---|---|---|
| <img src="docs/assets/aws-icons/lambda-function.svg" width="32" alt="AWS Lambda function"> | `src/vehibot/interfaces/` | Lambda handlers: API Gateway events (`health`, `webhook`, `web_chat`) and SQS batches (`motor`) |
| <img src="docs/assets/aws-icons/dynamodb-table.svg" width="32" alt="Amazon DynamoDB table"> | `src/vehibot/infrastructure/dynamodb/` | DynamoDB: repositories, audit log, conversation store, dedupe; `table.py` fills the audit attributes |
| <img src="docs/assets/aws-icons/data-encryption-key.svg" width="32" alt="Data encryption key"> | `src/vehibot/infrastructure/kms/` | KMS: `KmsFieldCipher` (envelope encryption, data-key cache) |
| <img src="docs/assets/aws-icons/bedrock.svg" width="32" alt="Amazon Bedrock"> | `src/vehibot/infrastructure/bedrock/` | Bedrock Converse API client |
| <img src="docs/assets/aws-icons/sqs-queue.svg" width="32" alt="Amazon SQS queue"> | `src/vehibot/interfaces/webhook.py` | SQS: enqueue Telegram updates |
| <img src="docs/assets/aws-icons/ssm-parameter-store.svg" width="32" alt="Parameter Store"> | `src/vehibot/infrastructure/telegram/` | Telegram Bot API (`sendMessage`); the handlers read the bot token from Parameter Store (cached by Powertools) |
| <img src="docs/assets/aws-icons/cloudformation.svg" width="32" alt="AWS CloudFormation"> | `template.yaml`, `infra/bootstrap.yaml` | Every resource, role, alarm and tag (SAM / CloudFormation) |
| <img src="docs/assets/aws-icons/iam-permissions.svg" width="32" alt="IAM permissions"> | `infra/guard/`, `scripts/validate_policies.py` | cfn-guard rules and IAM Access Analyzer checks run in CI |

AWS icons: [`docs/assets/aws-icons/`](docs/assets/aws-icons/README.md) holds the few official [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/) this README uses (release 2025-07-31), not the whole package.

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

Web chat: `cd web && pnpm install`, then `make web`. Without `VITE_API_URL` (see `web/.env.example`) it runs in demo mode. `VITE_ENV=dev` shows the DEV badge in the header (prod builds show none). To log in, send `/web` to the bot and type the code it replies with (valid 10 minutes, once). The hosted page's CloudFront URL is the stack output `WebUrl` and is always allowed by CORS. In dev, extra origins go in the `WebOrigins` template parameter (comma-separated, default `http://localhost:5173`); prod allows only the hosted page.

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
| Canary (CodeDeploy, `AutoPublishAlias: live`) | prod, while executing | A new version that errors: 10% of traffic for 5 minutes, then the function's errors alarm rolls `live` back |
| Web publish (`scripts/publish_web.sh`) | after the smoke checks | Builds `web/` against the stack's `ApiUrl`, syncs it to the web bucket, invalidates CloudFront and checks the page answers 200 |

- **dev** (`deploy-dev.yml`): on every push to `main`. Creates the change set, reports, executes (all functions move to `live` at once), smoke-checks and publishes the web page.
- **prod** (`deploy-prod.yml`): manual dispatch from `main` or a `v*` tag, in the GitHub `production` environment. The `plan` job checks drift, creates the change set and writes the report to the job summary; the `deploy` job, approved by the other team member, re-checks drift and executes **that** change set, with the canary, then smoke-checks and publishes the web page (also when the stack has no changes). The prod role trusts only `production` tokens, so GitHub asks for approval on both jobs.
- What no gate can catch before a real deploy: runtime IAM and KMS behaviour (a role missing a permission, the boundary or a key policy denying a call). That is why dev deploys first on every merge, and why prod runs a canary on the `live` alias. Example: the CodeDeploy role's alarm permission passed every gate but was denied at the first real alias shift in dev, which rolled back cleanly (PR #32).

Locally: `make guard` (needs cfn-guard) and `make policies` (needs `aws login`).

## Progress

| Stage | Scope | Done when | Status |
|---|---|---|---|
| 0 Kickoff | AWS project, budget, bootstrap, repo, tooling, CI, `GET /health` | Both `sam deploy` a hello world | ✅ bootstrap, tooling, CI, prerequisites, `/health` live in dev, both deploys, Telegram bots and SSM parameters |
| 1 Contracts | Domain entities and value objects, ports, 11 tool schemas, system prompt | Ports reviewed in PR | ✅ domain, maintenance rules, ports, data model, tool schemas, system prompt, engine loop, Bedrock and Telegram clients |
| 2 Channel and data | SAM template, DynamoDB repository, webhook, dedupe, SQS | A message is stored | ✅ table, updates queue + DLQ, webhook and engine roles, DynamoDB repositories for every port (Francisco) · ✅ `POST /webhook` (secret check, dedupe, enqueue), engine worker on the queue, conversation store, Nova 2 Lite grant (Gerardo) |
| 3 Register and query | Encryption, owner/vehicle/document use cases, tool-use loop | "Dame mis placas" works; only ciphertext stored | ✅ use cases behind the 12 chat tools (tested with fakes and live with Nova 2 Lite) · ✅ field key, KMS envelope cipher with cached data keys, audit entry on every reveal, wired into the engine (Francisco) · ✅ end-to-end check in dev: "dame mis placas" answered in Telegram and the web chat, only `plate_ct` ciphertext in the table, an audit item per reveal |
| 4 Events and maintenance | Rules, GSI, reminders, event/odometer/plan tools | A reminder arrives unprompted | ✅ maintenance rules, sparse `GSI1`, event, odometer and plan tools (Stage 3) · ✅ daily `reminders` function, EventBridge schedule, `reminders` and `scheduler` roles, user → Telegram link for unprompted messages, 7-day resend on documents, deployed in dev (Francisco) · ⏳ first reminder received in dev |
| 5 Polish and demo | Tests, alarms, costs, prod deploy with canary, web chat | Public page, video, clean repo | ✅ web chat page and `/chat/session` + `/chat` backend with the `/web` login code (`XXXX-XXXX`), tested end to end in dev (Gerardo) · ✅ brand mark in the web chat header, next to the live-text wordmark, switching with light/dark mode (Gerardo) · ✅ engine answers only what was asked, refuses off-topic requests and untracked items (verificación, tenencia, fines) without inventing (Gerardo) · ✅ deploy workflows with pre-deployment gates: cfn-guard, Access Analyzer, change-set validation report, prod drift check, smoke checks; dev deploys from `main` are green · ✅ `live` alias on every function with CodeDeploy (`Canary10Percent5Minutes` in prod), errors alarm per function for rollback, DLQ and API 5xx alarms, S3 + CloudFront hosting published by the deploy workflows, live in dev (Francisco) · ✅ CodeDeploy role fixed so `live` aliases can shift: `DescribeAlarms` is authorized on `alarm:*`, never one alarm name (PR #32) · ✅ prod drift check no longer flags the `field-key` grants: a role's inline policy that the stack attaches through its own in-sync `AWS::IAM::RolePolicy` is not drift; anything else still blocks · ✅ prod deployed from tag `v1.0` with both approvals: smoke checks, web page published, demo bot webhook set, stack termination protection on · ✅ prod on `v1.1.1` (`v1.1` was stopped by the drift check, fixed in `v1.1.1`) · ✅ cost summary and per-photo estimate in [docs/roadmap.md](docs/roadmap.md#where-we-are-15122026) · ⏳ first canary in prod (`v1.1` and `v1.1.1` changed no function code or configuration, so it runs on the next release that does), public page URL, demo video |
| M1 Onboarding and trust (v1.2) | Human check for new Telegram users, welcome and commands, privacy notice ([roadmap](docs/roadmap.md#m1-onboarding-and-trust-items-1-2-4)) | A new account passes the check, gets the welcome and registers; no Bedrock call before the check | ⏳ ports for review: `HumanChallenge` rules, `HumanCheckStore`, `InteractiveChannel` (Francisco) · ⏳ DynamoDB store and `registrar_usuario` guard (Francisco) · ⏳ `callback_query` updates, buttons, commands, texts, `mostrar_ayuda` (Gerardo) |

## Security

| | Control | How |
|---|---|---|
| <img src="docs/assets/aws-icons/encrypted-data.svg" width="32" alt="Encrypted data"> | **Field-level encryption** | Plates, VIN, policy and registration numbers are sealed with KMS envelope encryption (AES-GCM, context `app=vehibot` + field + owner) and stored only as ciphertext. Only `vin_last4` stays in clear. |
| <img src="docs/assets/aws-icons/data-encryption-key.svg" width="32" alt="Data encryption key"> | **Field key nobody can read by hand** | The key policy lets only the `motor` and `webchat` roles generate and decrypt data keys. Project admins can rotate or schedule deletion, not decrypt. The key is retained if the stack is deleted. |
| <img src="docs/assets/aws-icons/dynamodb-table.svg" width="32" alt="Amazon DynamoDB table"> | **Audit on every reveal** | An `AUDIT#` item (who, which field, why, 90-day TTL) is written *before* the decrypt call; if the write fails, nothing is decrypted. |
| <img src="docs/assets/aws-icons/bedrock.svg" width="32" alt="Amazon Bedrock"> | **The model never sees secrets or the database** | Tools return placeholders such as `{{PLACA:veh1}}`, filled in just before the message is sent. The owner id comes from the authenticated message, never from the model. |
| <img src="docs/assets/aws-icons/iam-role.svg" width="32" alt="IAM role"> | **One least-privilege role per function** | `vehibot-${Env}-{health,webhook,motor,webchat,reminders,scheduler}-role`; no `Delete`, no `Scan`, exact Bedrock ARNs. `reminders` has no KMS grant and touches only owner partitions and `GSI1`; `scheduler` can only invoke `reminders`. |
| <img src="docs/assets/aws-icons/iam-permissions.svg" width="32" alt="IAM permissions"> | **Permissions boundary** | Every role carries `vehibot-boundary`, which also denies KMS calls without `app=vehibot`. CI checks it with cfn-guard and IAM Access Analyzer. |
| <img src="docs/assets/aws-icons/iam-temporary-credential.svg" width="32" alt="IAM temporary security credential"> | **No long-lived AWS keys** | GitHub Actions deploys through OIDC roles (prod only from the approved `production` environment); people use `aws login` temporary credentials. |
| <img src="docs/assets/aws-icons/ssm-parameter-store.svg" width="32" alt="Parameter Store"> | **Public repo, no secrets** | Bot tokens and the webhook secret live in Parameter Store as SecureString; the account id is resolved at run time. |
| <img src="docs/assets/aws-icons/api-gateway.svg" width="32" alt="Amazon API Gateway"> | **Small public surface** | `GET /health` is the only unauthenticated route and reads no data. `/webhook` checks Telegram's secret header, `/chat` needs a bearer token. Every route is throttled. The web page's bucket is private; only its CloudFront distribution can read it (origin access control), over HTTPS with security headers. In prod, CORS allows only that page. |
| <img src="docs/assets/aws-icons/cloudwatch-logs.svg" width="32" alt="Amazon CloudWatch Logs"> | **Clean logs** | Structured JSON with `userId` (internal ULID), never plates, VIN, policy numbers, tokens, Telegram ids or full user messages. |
| <img src="docs/assets/aws-icons/cloudtrail.svg" width="32" alt="AWS CloudTrail"> | **Traceability** | `vehibot-trail` records management API activity; every item stores `createdBy`, `updatedBy`, `source` and `requestId`; prod deploys check drift first. |

## Team

- **Francisco:** infrastructure, data, encryption, domain.
- **Gerardo:** Telegram, AI engine, conversational experience, web chat.

## License

MIT
