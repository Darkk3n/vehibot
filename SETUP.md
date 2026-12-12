# VehiBot: one-time setup

Run once. Not loaded by Claude Code on every session. Replace `<gerardo-github-user>`, `<paco-github-user>`, `<account>` and `<token>`.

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
gh api -X PUT repos/<gerardo-github-user>/vehibot/collaborators/<paco-github-user> -f permission=push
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
- Set up IAM Identity Center with two permission sets. No IAM users or long-lived keys.
  - `VehibotDeveloper`: full control in dev, read-only in prod, no reading Parameter Store values, no decrypting with the field key.
  - `VehibotAdmin` (MFA): bootstrap only.
- As `VehibotAdmin`, deploy `infra/bootstrap.yaml` once: OIDC provider, `vehibot-gha-dev`, `vehibot-gha-prod`, `vehibot-cfn-exec-role`, `vehibot-boundary`, CloudTrail (management events, encrypted S3, file validation, 90-day lifecycle).
  - `vehibot-gha-dev` trusts `repo:<gerardo-github-user>/vehibot:ref:refs/heads/main`.
  - `vehibot-gha-prod` trusts `repo:<gerardo-github-user>/vehibot:environment:production`.
- In GitHub, create the `production` environment with the other person as required reviewer.
```bash
gh variable set AWS_DEV_ROLE_ARN --body "arn:aws:iam::<account>:role/vehibot-gha-dev"
gh variable set AWS_PROD_ROLE_ARN --body "arn:aws:iam::<account>:role/vehibot-gha-prod"
```
- Use one AWS account with two stacks (joining an AWS Organization expires Free Tier credits).

## 6. Secrets and security
- Create two bots in @BotFather (test and demo). Request Bedrock access.
- Store a token and a webhook secret for each environment (`dev`, `prod`):
```bash
aws ssm put-parameter --name /vehibot/<env>/telegram/token --type SecureString --value "<token>"
aws ssm put-parameter --name /vehibot/<env>/telegram/webhook-secret --type SecureString --value "<secret>"
```
- Enable secret scanning and push protection (Settings → Code security).

## Guardrails from day 1
- [ ] AWS Budget of USD 5 with alerts at 50% and 100%
- [ ] Lambdas on arm64, no VPC
- [ ] Reserved concurrency on the engine: 2 in dev, 5 in prod
- [ ] 7-day log retention in the SAM template
- [ ] Data key cache
- [ ] After the hackathon: turn off prod termination protection, `sam delete` both stacks, then remove the retained table, schedule KMS key deletion and remove the bootstrap stack

## Stages
| Stage | Paco | Gerardo | Done when |
|---|---|---|---|
| 0 Kickoff | AWS account, Budget, Bedrock, Identity Center, bootstrap.yaml | Bot, repo, folders, CLAUDE.md, rules | Both `sam deploy` a hello world |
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
