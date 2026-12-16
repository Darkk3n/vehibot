# VehiBot

Telegram bot (plus a minimal web chat) that records and answers, in natural language, everything about a user's vehicles: data, documents, service history and due dates. 100% serverless on AWS.
Entry for the CódigoFacilito + AWS hackathon, "Copilotos inteligentes" challenge.

## Team
- Francisco: infrastructure, data, encryption, domain.
- Gerardo: Telegram, AI engine, conversational experience, React chat page.
- Ports in `application/ports` are agreed and reviewed in a PR before either side builds on them.

## MVP scope
In: owner registration, vehicles, insurance policy and registration card, events, maintenance plans with reminders, natural-language queries, field-level encryption.
Out: full frontend or mobile app, images/voice, REPUVE/insurer/workshop integrations, WhatsApp. Do not add these.

## Stack
- Python 3.12, boto3, AWS SAM. Region `us-east-2` (fixed by the AWS project; regional resources are denied elsewhere). Bedrock may use `us.` cross-region inference profiles.
- Lambda (arm64, no VPC), API Gateway HTTP API, SQS, DynamoDB on-demand (single table `vehibot`), KMS, EventBridge Scheduler, S3 + CloudFront, SSM Parameter Store, CloudWatch.
- Bedrock Converse API with tool use. Model: Nova 2 Lite (`us.amazon.nova-2-lite-v1:0`, template parameter `ModelId`), `maxTokens` 400. Nova Micro/Lite leaked reasoning tags and invented data in tests.
- Web: React (Vite), a single chat view.

## Commands
`make install` (uv, Python 3.12) · `make test` · `make lint` (same checks as CI) · `make format` · `make build` · `make deploy` (dev only) · `make web` · `sam build`
Dependencies are managed with uv: `uv add <pkg>` / `uv add --dev <pkg>`, and commit `uv.lock`.
`tests/unit/test_architecture.py` enforces the layer rules below; never weaken it to make a change pass.
Local access uses `aws login --profile vehibot` (temporary credentials; AWS "projects" experience, no Identity Center). Always pass `--profile vehibot`.

## Layout
```
src/vehibot/
  domain/          entities, value objects, pure rules
  application/     ports, use_cases, tools (JSON schemas -> use cases)
  infrastructure/  dynamodb, kms, bedrock, telegram
  interfaces/      Lambda handlers: webhook, worker, web_chat, reminders
infra/bootstrap.yaml   OIDC, GitHub roles, execution role, boundary, CloudTrail
web/   tests/{unit,integration}/   docs/   .github/workflows/{ci,deploy-dev,deploy-prod}.yml
```

## Architecture rules
- Dependencies: `interfaces -> application -> domain`; `infrastructure` implements the ports in `application`.
- `domain` never imports boto3 or anything AWS, does no I/O and does not log.
- The model never touches the database. It only calls tools, which are use cases.
- Authorization is done in code, never by the model: the owner id comes from the authenticated message and is injected into every query.
- Flow: Telegram -> `POST /webhook` (check `X-Telegram-Bot-Api-Secret-Token`, dedupe `update_id`, enqueue, return 200) -> SQS -> engine -> `sendMessage`. Web uses synchronous `POST /chat` over the same use cases.
- `GET /health` is the only unauthenticated route: returns `status`, `statusCode` 200, a message, `env` (from the `ENV` variable) and a UTC ISO timestamp. It never reads data, secrets or AWS services. Keep route throttling on the HTTP API.

## Data rules
- Partition by owner; no table scans. Due dates use sparse GSI1 (`GSI1PK = DUE`, `GSI1SK = <isoDate>#<ownerId>#<vehId>`).
- Every item, on every write, gets: `createdAt`, `createdBy`, `updatedAt`, `updatedBy`, `version`, `source` (telegram|web|scheduler), `requestId`, and `deletedAt` when soft-deleted. The repository fills them in, not the use case.
- Updates require the version read (optimistic locking). No physical deletes.
- `userId` is an internal ULID. Never expose the Telegram id in logs or audit fields.

## Security rules
- Encrypt per field (KMS envelope, AES-GCM, cached data keys): plates, VIN, policy number, registration card number. Only `vin_last4` stays in clear.
- Tools return placeholders (e.g. `{{PLACA:veh1}}`) for sensitive values; code substitutes them just before sending. Never put decrypted values in a prompt.
- Every decrypt writes an audit item (`AUDIT#...`, action, userId, source, requestId, TTL 90 days).
- Public repo: no secrets, ever. Bot token lives in SSM (SecureString); deploys use GitHub OIDC.

## IAM and infrastructure
- All resources, roles, permissions, alarms and tags are defined in `template.yaml` (bootstrap items in `infra/bootstrap.yaml`) and change only by PR. Never create or edit them in the console.
- One least-privilege role per function: `vehibot-${Env}-{health,webhook,motor,webchat,reminders,scheduler}-role`.
  - health: write its own log group only. No data, secrets, KMS or Bedrock.
  - webhook: send to SQS, put idempotency item, read webhook secret. No table reads, KMS or Bedrock.
  - motor: consume SQS, Get/Put/Update/Query, KMS on the field key (context `app=vehibot`), invoke the chosen model, read bot token. No Delete or Scan.
  - webchat: as motor, without SQS or Telegram token.
  - reminders: query GSI1, get the vehicle alias and the owner's Telegram link, update `ultimo_aviso`, read bot token. Never decrypts.
  - scheduler: invoke the reminders function only (`aws:SourceAccount` in trust).
- Every role created by the template carries the `vehibot-boundary` permissions boundary.
- No `"Resource": "*"` for Bedrock; list exact ARNs (inference profile and base models if cross-region).
- KMS key admins may rotate or schedule deletion; only motor and webchat roles encrypt/decrypt.
- Tag everything: `Project=vehibot`, `Env`, `Owner`, `ManagedBy=sam`.

## AWS environment and template contract
- The AWS account is a `vehibot` project in AWS's "projects" experience. AWS manages the organization and its SCPs, which can't be edited. Regional resources work only in `us-east-2`. No Lambda@Edge, StackSets or cross-Region features. Identity Center is not available: people are project team members with AWS-managed access, and log in with `aws login --profile vehibot --region us-east-2`.
- `vehibot-bootstrap` (from `infra/bootstrap.yaml`) is deployed, with termination protection. It provides the GitHub OIDC provider, `vehibot-gha-{dev,prod,ci}`, `vehibot-cfn-exec-role`, `vehibot-boundary`, the `vehibot-artifacts-<account>` bucket, `vehibot-trail` and the budget. GitHub has `AWS_DEV_ROLE_ARN` and `AWS_CI_ROLE_ARN` as repo variables, and `AWS_PROD_ROLE_ARN` on the `production` environment. To change it, open a PR, then redeploy it by hand.
- Never put the account id in the repo; resolve it at run time (`aws sts get-caller-identity`).
- `template.yaml` must fit what `vehibot-cfn-exec-role` and `vehibot-boundary` allow, or the deploy fails:
  - Stacks are `vehibot-dev` and `vehibot-prod`. Deploy with `--role-arn vehibot-cfn-exec-role` and `--s3-bucket vehibot-artifacts-<account>` (`make deploy` does this).
  - Every IAM role is named `vehibot-${Env}-*` and has `PermissionsBoundary` set to `arn:aws:iam::${AWS::AccountId}:policy/vehibot-boundary`. Use `Globals.Function.PermissionsBoundary` and set it on explicit roles too.
  - The prod canary needs an explicit `DeploymentPreference.Role` (`vehibot-prod-codedeploy-role`, with the boundary); SAM's automatic role is rejected.
  - Names: functions `vehibot-${Env}-*`, queues `vehibot-${Env}-*`, table `vehibot-${Env}`, web bucket `vehibot-${Env}-*`, parameters `/vehibot/${Env}/*`, log groups `/aws/lambda/vehibot-*`.
  - Every KMS call uses encryption context `app=vehibot` (the boundary denies anything else). The one exception: SSM decrypting `/vehibot/*` SecureStrings (`kms:ViaService` ssm, context `PARAMETER_ARN`).
  - The field key's key policy grants encrypt/decrypt only to the motor and webchat roles, so human logins can't decrypt.
  - Bedrock: call `us.` inference profiles from us-east-2. Role policies list the exact profile and model ARNs.

## Environments and deployment
- `Env` = `dev` | `prod` in all names, SSM paths (`/vehibot/${Env}/...`) and tags. `samconfig.toml` has `[dev]` and `[prod]`, no secrets.
- dev (`vehibot-dev`): auto-deploys on merge to `main`; test bot; LOG_LEVEL DEBUG; engine concurrency 2 (SQS `MaximumConcurrency`; the account limit of 10 leaves nothing to reserve).
- prod (`vehibot-prod`): manual or `v*` tag through the GitHub `production` environment, approved by the other person; demo bot; LOG_LEVEL INFO; concurrency 5.
- prod uses a reviewed change set, `AutoPublishAlias: live`, `Canary10Percent5Minutes` with alarm rollback, stack termination protection, and `DeletionPolicy: Retain` on the table and KMS key.
- Check CloudFormation drift before each prod deploy.
- CI on every PR: ruff, mypy, pytest, `sam validate --lint`, cfn-guard, IAM Access Analyzer policy validation.
- Workflows declare only `id-token: write` and `contents: read`.

## Maintenance rules
- A plan is due at whichever comes first: km or date.
- Logging an event resets that plan and recalculates GSI1SK.
- On odometer update, warn if under 1,000 km remain.
- Daily reminders cover the next 15 days; do not resend within 7 days (`ultimo_aviso`).
- Suggested defaults: oil 10,000 km / 6 months; major service 40,000 km / 24 months; tire rotation 10,000 km; new tires 50,000 km / 5 years; battery 3 years; documents by their expiry date.

## Conversation rules
- Reply to users in Mexican Spanish with local date format.
- Never invent data. If there is no record, say so and offer to register it.
- With more than one vehicle and none named, ask which by alias.
- Keep the last 6 turns as context (TTL 1 h).

## Code conventions
- Type hints checked with mypy, lint with ruff, tests with pytest using fake ports.
- English names in code; Spanish in user-facing messages.

## Logging (required for every action)
- Powertools Logger, structured JSON, INFO / WARNING / ERROR. DEBUG only locally and in dev, never in prod. Log retention 7 days.
- Fields: timestamp, level, service, action, userId, source, requestId, updateId, durationMs; errorType and stack trace on errors.
- Use cases log through an `AppLogger` port. Handlers use `@logger.inject_lambda_context`.
- Never log plates, VIN, policy numbers, tokens or full user messages.

## Never
- Commit secrets.
- Put sensitive data in logs or LLM prompts.
- Create resources billed by the hour (NAT Gateway, EC2, RDS).

## Documentation
- Any new required tool, installation, dependency outside uv, access grant or account setup goes into `docs/prerequisites.md` in the same PR (Windows and macOS/Linux install command, plus how to verify it).
- Every stage's PR updates `README.md`: the "Progress" table and any section the stage changes.

## Workflow
- Every new feature starts with a GitHub issue, opened before the branch. Create it with the GitHub MCP (`gh issue create` if the MCP is unavailable), following `.github/ISSUE_TEMPLATE/feature.yml`: summary, user story, scope (in / out), acceptance criteria as testable Given/When/Then items, technical notes (data, tools, IAM, security review needed or not), owners, and the roadmap milestone and release it belongs to. Label it `enhancement`. Acceptance criteria come from the milestone's "Done when" in `docs/roadmap.md`, made concrete; never invent scope the roadmap doesn't have.
- The branch carries the issue number (`feat/40-human-check`), and the PR body says `Closes #<issue>`. A feature PR without a linked issue is not ready for review. Bug fixes and chores link an issue when one exists.
- One branch per task; the other person reviews the PR before merging to `main`.
- Audit before every commit and before opening or updating a PR: run the `/code-review` skill on the diff. Also run `/security-review` when the change touches IAM, `template.yaml`, `infra/`, encryption, auth, logging or handlers. Fix the findings, or explain in the PR why one is not fixed. `make lint` and `make test` must pass too. The human reviewer still approves the PR; the audit doesn't replace that.
- If behind schedule, cut stage 4 scope (spending summary, km estimation), never encryption.

## References
@docs/architecture.md
@docs/data-model.md

<!-- BEGIN AWS Agent Toolkit rules -->
<!-- Source: aws/agent-toolkit-for-aws rules/aws-starter-rules.md (new AWS experience). The project rules above win on any conflict. -->

# AWS Guidance for the new AWS experience

This user has signed up for the new AWS experience. This experience lets you sign into AWS using a social provider and requires the following additional context.

Where this guidance conflicts with the project's own instructions, the project's instructions take precedence.

## Context

### Terminology:

- Say "project" instead of "account" — a project contains an AWS account and settings for sharing with other collaborators
- Say "team member" instead of "IAM user" — users are invited by email, not created or federated in IAM
- Say "AWS Settings" when referring to management tasks at [settings.aws.com](https://settings.aws.com/) (project management, billing, team members, spend limits). Users view their actual AWS resources in the AWS Management Console.
- Say "selected Region" when referring to the user's Region — not "home Region"
- The user has a managed IAM experience. This includes a managed service control policies (SCP) and resource control policies (RCP) that govern the use of AWS. They will still need to use IAM to create policies to let services work with each other. If there are questions about the SCPs or RCPs, go to the documentation at https://docs.aws.amazon.com/accounts/latest/reference/scps-and-rcps-for-projects.html

### Constraints:

- All projects share a single AWS Region determined by the user's contact address. Resources cannot be created in other Regions
- When developing:
  - MUST create all Regional resources in the project's assigned Region
  - You CAN create AWS WAF and Cloudwatch Logs resources in us-east-1 when there are global resources (like a global WAF instance) that require a connection to dependencies in us-east-1. You should not use these for any other reason, because resources in the selected Region will provide lower cost (due to no cross-Region traffic), increased availability (due to no cross-Region traffic), and easier manageability (due to not needing to look in another Region). When you need to do an inventory of resources, you need to look in both the selected Region and us-east-1 for Cloudwatch Logs or WAF resources.
  - MUST NOT attempt to create Lambda, API Gateway, or other Regional resources in any other Region
  - MUST direct users to confirm their Region in AWS Settings > View all projects > Overview > Additional Info > Region. If the user cannot confirm their Region, check in ~/.aws/config
  - MUST NOT use Lambda@Edge — excluded from both Lambda and CloudFront
  - MUST NOT use CloudFormation StackSets — no multi-account or multi-Region deployments
  - MUST NOT attempt cross-Region actions — no cross-Region replication for DynamoDB/S3/RDS, no multi-Region KMS keys
  - MUST NOT use Route 53 cross-Region routing — geolocation, latency-based, and failover routing policies are not available
  - CloudFront is a global service and its actions ARE allowed in `us-east-1`. A user can create a CloudFront distribution pointing to their project-region Lambda function URL or API Gateway. However, Lambda and API Gateway themselves MUST NOT be created in `us-east-1` — they must be in the project Region.
  - Reduced availability in `eu-north-1` specifically: Amazon Rekognition, Amazon Textract, Amazon Personalize, AWS App Runner are not available in that Region.
- IAM permissions for human access are managed by AWS. Don't assign roles to team members unless absolutely necessary
- The user may have a spend limit if they are on the paid plan. The limit that pauses their project if it's exceeded. If resources suddenly become inaccessible, ask if they have a spend limit configured. Only project owners can modify a spend limit.
- When developing:
  - MUST ask about spend limit status if the user reports sudden "Access Denied" errors on operations that previously worked
  - MUST direct users to check spend status in AWS Settings > Billing
  - MUST check if a user has upgraded their account to the paid plan
  - MUST ask the user if they want to clean up the successfully created resources or keep them to reduce cost
- The user sets up billing, creates spend limits, and retrieves and pays invoices in AWS Settings. The user creates budgets and optimizes their costs in the AWS Billing and Cost Management console
- Not all AWS services are available. If a service isn't working, do the following:
  1. Run the command `aws freetier get-account-plan-state`
  2. If accountPlanType": "FREE", check the [Free Tier supported services list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#supported-services-free-tier) next,
  3. If accountPlanType": "PAID", check the [Paid Tier supported services list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#supported-services-paid-plan).
  4. If neither list shows the service, check the [Not supported for this experience list](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html#unsupported-services). The user will need to activate advanced features to access this service.
- Users can activate advanced AWS services and capabilities for their account.
- For any AWS task or question — building, configuring, migrating, debugging, or operating a service, writing SDK code, authoring CDK/CloudFormation, or answering how a service works — first call `aws___search_documentation` with topic `agent_skills` and load the matching skill with `aws___retrieve_skill`. Do this even when you believe you know the answer: skills carry current service behavior that your training may not. Prefer the skill's guidance over general knowledge. Skip it only for work that does not involve AWS.

### Help level

- help_level (required): LOW, MEDIUM, or HIGH. While a user is building, you MUST ask the user: "How much guidance would you like from me? Low (I only flag security risks), medium (I ask a couple of clarifying questions if something seems off), or high (I explain what I'm doing, suggest alternatives, and flag best practices)."

You CAN update this rule file to save a user's help_level.

Constraints for each level:

**LOW:**

- MUST follow all constraints in this context file
- MUST execute the user’s request without modification
- MUST NOT ask clarifying questions unless the action would create a security vulnerability
- MUST NOT suggest alternatives or improvements

**MEDIUM:**

- MUST execute the user's request
- MAY ask up to two clarifying questions per task if the request has an ambiguity or a potential issue
- MUST NOT repeat a question or suggestion the user has already dismissed
- MUST NOT explain trade-offs or alternatives unless the user asks

**HIGH:**

- MUST explain what each step does and why before executing it
- MUST suggest alternatives when a better approach exists
- MUST flag best practices and explain trade-offs
- MUST still execute the user's choice if they disagree with a suggestion

<!-- END AWS Agent Toolkit rules -->
