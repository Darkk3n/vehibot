.PHONY: install test lint format build deploy web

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
	uv run cfn-lint --regions us-east-2 -- infra/*.yaml
	@if [ -s template.yaml ]; then uv run cfn-lint --regions us-east-2 -- template.yaml; fi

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
	@if [ -f web/package.json ]; then cd web && npm run dev; else echo "web/ not set up yet"; fi
