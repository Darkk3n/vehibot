# VehiBot: one-time setup

Run once. Not loaded by Claude Code on every session. Tools and access every team member needs on their own machine are in [docs/prerequisites.md](docs/prerequisites.md). Replace `<gerardo-github-user>`, `<francisco-github-user>`, `<account>` and `<token>`.

## 1. Create the repo
```bash
gh repo create vehibot --public --description "Copiloto de tus vehículos en Telegram, serverless en AWS" --license mit --gitignore Python --clone
cd vehibot
```

## 2. Base structure
Copy `CLAUDE.md` into the repo root after this step.
```bash
mkdir -p infra docs/adr src/vehibot/{domain/{entities,value_objects,services},application/{ports,use_cases,tools},infrastructure/{dynamodb,kms,bedrock,telegram},interfaces} web tests/{unit,integration} .github/{workflows,ISSUE_TEMPLATE}
touch infra/bootstrap.yaml .github/workflows/{ci,deploy-dev,deploy-prod}.yml README.md CLAUDE.md template.yaml samconfig.toml pyproject.toml Makefile
mkdir -p .claude/{rules,commands,agents} && touch .claude/settings.json .claude/rules/{clean-architecture,logging-auditoria,seguridad,dynamodb,testing}.md
touch docs/{architecture,data-model,conversation-design,security,demo-script}.md
touch docs/adr/{0001-clean-architecture,0002-dynamodb-single-table,0003-envelope-encryption-kms,0004-sensitive-data-placeholders}.md
printf '%s\n' CLAUDE.local.md .claude/settings.local.json .env .aws-sam/ >> .gitignore
git add . && git commit -m "chore: estructura Clean Architecture y docs" && git push
```

## 3. Collaborator and branch protection
```bash
gh api -X PUT repos/<gerardo-github-user>/vehibot/collaborators/<francisco-github-user> -f permission=push
gh api -X PUT repos/<gerardo-github-user>/vehibot/branches/main/protection --input - <<'JSON'
{"required_status_checks":{"strict":true,"contexts":["ci"]},"enforce_admins":false,"required_pull_request_reviews":{"required_approving_review_count":1},"restrictions":null}
JSON
```

## 4. Milestones and issues
```bash
for m in "0 Arranque" "1 Contratos" "2 Canal y datos" "3 Registro y consulta" "4 Eventos y mantenimiento" "5 Pulido y demo"; do gh api repos/<gerardo-github-user>/vehibot/milestones -f title="$m"; done
gh issue create --title "Cifrado de sobre con KMS" --milestone "3 Registro y consulta" --assignee @me
```

## 5. AWS access and bootstrap
- The account uses AWS's "projects" experience (settings.aws.com): AWS manages the organization and its SCPs. Create a dedicated `vehibot` project; dev and prod are two stacks in it. Region is fixed by the project (`us-east-2`); regional resources are denied in other Regions. Identity Center is not available, and long-lived IAM keys are never used.
- Invite the other person as a team member: AWS Settings → Projects → `vehibot` → Manage team. AWS manages team member permissions.
- Log in locally with `aws login --profile vehibot --region us-east-2`.
- Deploy `infra/bootstrap.yaml` once (stack `vehibot-bootstrap`, termination protection on): GitHub OIDC provider, `vehibot-gha-{dev,prod,ci}`, `vehibot-cfn-exec-role`, `vehibot-boundary`, SAM artifacts bucket, CloudTrail (management events, encrypted S3, file validation, 90-day lifecycle), USD 5 budget.
  - `vehibot-gha-dev` trusts `repo:<gerardo-github-user>/vehibot:ref:refs/heads/main`.
  - `vehibot-gha-prod` trusts `repo:<gerardo-github-user>/vehibot:environment:production`.
  - `vehibot-gha-ci` trusts pull requests and can only validate templates and policies.
- In GitHub, create the `production` environment with both people as required reviewers, self-review blocked, no admin bypass, deploys only from `main` and `v*` tags.
```bash
gh variable set AWS_DEV_ROLE_ARN --body "arn:aws:iam::<account>:role/vehibot-gha-dev"
gh variable set AWS_CI_ROLE_ARN --body "arn:aws:iam::<account>:role/vehibot-gha-ci"
gh variable set AWS_PROD_ROLE_ARN --env production --body "arn:aws:iam::<account>:role/vehibot-gha-prod"
```

## 6. Secrets and security
- Create two bots in @BotFather (test and demo). Request Bedrock access.
- Give each bot its profile picture: in @BotFather send `/setuserpic`, pick the bot and send the PNG as a photo (not as a file). The demo (prod) bot uses `docs/brand/telegram/vehibot-avatar-512.png`, the test (dev) bot `docs/brand/telegram/vehibot-avatar-dev-512.png`. It isn't part of any deploy, so a new bot shows no picture until this is done.
- Store a token and a webhook secret for each environment (`dev`, `prod`):
```bash
aws ssm put-parameter --name /vehibot/<env>/telegram/token --type SecureString --value "<token>"
aws ssm put-parameter --name /vehibot/<env>/telegram/webhook-secret --type SecureString --value "<secret>"
```
- After the first deploy of each environment, point the bot at the webhook. The secret is read from SSM, so it never lands in shell history:
```bash
URL=$(aws cloudformation describe-stacks --stack-name vehibot-<env> --profile vehibot --region us-east-2 --query "Stacks[0].Outputs[?OutputKey=='WebhookUrl'].OutputValue" --output text)
TOKEN=$(aws ssm get-parameter --name /vehibot/<env>/telegram/token --with-decryption --profile vehibot --region us-east-2 --query Parameter.Value --output text)
SECRET=$(aws ssm get-parameter --name /vehibot/<env>/telegram/webhook-secret --with-decryption --profile vehibot --region us-east-2 --query Parameter.Value --output text)
curl -s "https://api.telegram.org/bot$TOKEN/setWebhook" --data-urlencode "url=$URL" --data-urlencode "secret_token=$SECRET" --data-urlencode 'allowed_updates=["message"]'
curl -s "https://api.telegram.org/bot$TOKEN/getWebhookInfo"  # url matches, no last_error_message
unset TOKEN SECRET
```
- In @BotFather, `/setcommands` for each bot. `/web` is the only command the bot answers in code (everything else, `/start` included, goes to the model as a normal message):
```
web - Código para entrar al chat web
```
- After the **first** prod deploy, turn on the stack's termination protection. Neither the template nor the workflow sets it, and `vehibot-gha-prod` can't:
```bash
aws cloudformation update-termination-protection --enable-termination-protection --stack-name vehibot-prod --profile vehibot --region us-east-2
aws cloudformation describe-stacks --stack-name vehibot-prod --profile vehibot --region us-east-2 --query "Stacks[0].EnableTerminationProtection"  # true
```
- Enable secret scanning and push protection (Settings → Code security).

## Guardrails from day 1
- [ ] AWS Budget of USD 5 with alerts at 50% and 100%
- [ ] Lambdas on arm64, no VPC
- [x] Engine concurrency capped at 2 in dev, 5 in prod (SQS `MaximumConcurrency`: the account limit of 10 leaves nothing to reserve)
- [ ] 7-day log retention in the SAM template
- [ ] Data key cache
- [ ] The table is retained on stack delete in every env (fixed name `vehibot-<env>`): after `sam delete` on dev, run `aws dynamodb delete-table --table-name vehibot-dev --profile vehibot --region us-east-2` before redeploying
- [ ] After the hackathon: turn off prod termination protection, `sam delete` both stacks, then remove the retained table, schedule KMS key deletion and remove the bootstrap stack

## Stages
| Stage | Francisco | Gerardo | Done when |
|---|---|---|---|
| 0 Kickoff | AWS project, Budget, Bedrock, bootstrap.yaml | Bot, repo, folders, CLAUDE.md, rules | Both `sam deploy` a hello world |
| 1 Contracts | Domain entities and value objects | 11 tool schemas, system prompt | Ports reviewed in PR |
| 2 Channel and data | SAM template, DynamoDB repository | Webhook, dedupe, SQS, echo | A message is stored |
| 3 Register and query | Encryption, owner/vehicle/document use cases | Tool-use loop, placeholders | "Dame mis placas" works; only ciphertext stored |
| 4 Events and maintenance | Rules, GSI, reminders | Event, odometer, plan, spending tools | A reminder arrives unprompted |
| 5 Polish and demo | Tests, alarms, costs, deploy-prod with approval and canary, first prod deploy | Web chat, demo script, README | Public page, video, clean repo |

## Deliverables (submission opens Dec 14, 2026)
- [ ] Title, short description, challenge it solves
- [ ] Public repo with README
- [ ] Working online demo page
- [ ] Video, 5 minutes maximum (longer means disqualification), one per team
- [ ] Confirm the closing date and time
- [ ] Decide whether the web demo needs login
