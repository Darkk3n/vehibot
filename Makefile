.PHONY: install test lint format build deploy web guard policies diagram

AWS_ARGS := --profile vehibot --region us-east-2

# The SAM installer on Windows only ships sam.cmd, which Git Bash does not resolve as `sam`.
ifeq ($(OS),Windows_NT)
SAM ?= sam.cmd
else
SAM ?= sam
endif

install:  ## Create .venv with Python 3.12 and all dev tools
	uv sync

test:  ## Unit tests (integration tests need: uv run pytest -m integration)
	uv run pytest -m "not integration"

lint:  ## Same checks as CI
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run mypy scripts
	uv run cfn-lint --regions us-east-2 -- infra/*.yaml
	uv run cfn-lint --regions us-east-2 -- template.yaml

guard:  ## cfn-guard project rules (needs cfn-guard, see docs/prerequisites.md)
	cfn-guard validate --show-summary fail --rules infra/guard/common.guard --rules infra/guard/workload.guard --data template.yaml
	cfn-guard validate --show-summary fail --rules infra/guard/common.guard --rules infra/guard/bootstrap.guard --data infra/bootstrap.yaml
	cfn-guard test --rules-file infra/guard/common.guard --test-data infra/guard/tests/common_tests.json
	cfn-guard test --rules-file infra/guard/workload.guard --test-data infra/guard/tests/workload_tests.json
	cfn-guard test --rules-file infra/guard/bootstrap.guard --test-data infra/guard/tests/bootstrap_tests.json

policies:  ## IAM Access Analyzer ValidatePolicy on both templates (needs aws login)
	@mkdir -p .aws-sam
	uv run cfn-policy-validator parse --template-path template.yaml $(AWS_ARGS) --parameters Env=prod ModelId=us.amazon.nova-2-lite-v1:0 > .aws-sam/policies-template.json
	uv run python scripts/validate_policies.py .aws-sam/policies-template.json $(AWS_ARGS)
	uv run cfn-policy-validator parse --template-path infra/bootstrap.yaml $(AWS_ARGS) --parameters GitHubOwner=Darkk3n RepoName=vehibot GitHubOwnerId=5014837 RepoId=1493613512 > .aws-sam/policies-bootstrap.json
	uv run python scripts/validate_policies.py .aws-sam/policies-bootstrap.json $(AWS_ARGS) --oidc-provider GitHubOidcProvider=token.actions.githubusercontent.com

format:
	uv run ruff check --fix .
	uv run ruff format .

build:  ## Runtime deps for Lambda come from uv.lock (src/requirements.txt is generated, keep it committed)
	uv export --no-dev --no-emit-project --no-hashes --no-header --format requirements-txt -o src/requirements.txt
	$(SAM) build

# Always build first: without .aws-sam/build, sam deploy uploads raw src/ with no dependencies.
deploy: build  ## Deploys dev only; prod goes through GitHub Actions with approval
	@ACCOUNT=$$(aws sts get-caller-identity $(AWS_ARGS) --query Account --output text) && \
	$(SAM) deploy --config-env dev $(AWS_ARGS) \
		--s3-bucket vehibot-artifacts-$$ACCOUNT \
		--role-arn arn:aws:iam::$$ACCOUNT:role/vehibot-cfn-exec-role

web:
	@if [ -f web/package.json ]; then cd web && pnpm dev; else echo "web/ not set up yet"; fi

diagram:  ## Regenerate docs/assets/architecture.svg from docs/assets/aws-icons
	uv run python scripts/build_architecture_diagram.py
