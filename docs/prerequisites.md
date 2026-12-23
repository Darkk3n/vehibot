# Prerequisites

Everything a team member needs on their own machine to build, test and deploy VehiBot.
**Rule:** any new required tool, installation or access goes here in the same PR that needs it (see CLAUDE.md, "Documentation").

The commands assume the repo root as the working directory. Windows examples use PowerShell; on macOS/Linux use the alternative given.

## 1. Tools

| Tool | Version | Windows (PowerShell) | macOS / Linux | Verify |
|---|---|---|---|---|
| Git (+ Git Bash on Windows) | any recent | `winget install --id Git.Git -e` | `brew install git` / distro package | `git --version` |
| GitHub CLI | any recent | `winget install --id GitHub.cli -e` | `brew install gh` | `gh auth status` |
| uv | ≥ 0.5 | `winget install --id astral-sh.uv -e` (or `irm https://astral.sh/uv/install.ps1 \| iex`) | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | `uv --version` |
| Python 3.12 (managed by uv) | 3.12.x | `uv python install 3.12` | same | `uv run python --version` |
| AWS CLI v2 (needs `aws login`) | ≥ 2.32 | `winget install --id Amazon.AWSCLI -e` (or `irm 'https://awscli.amazonaws.com/v2/install.ps1' \| iex`) | [official installer](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) | `aws --version` |
| AWS SAM CLI | ≥ 1.175 (builds with `BuildMethod: python-uv`) | `winget install --id Amazon.SAM-CLI -e` | `brew install aws-sam-cli` | `sam --version` |
| GNU make | ≥ 4 | `winget install --id ezwinports.make -e` | preinstalled / `xcode-select --install` | `make --version` |
| Node.js + npm (web chat, stage 5) | 20 LTS+ | `winget install --id OpenJS.NodeJS.LTS -e` | `brew install node` | `node --version` |
| cfn-guard (optional, `make guard`; CI always runs it) | 3.4.0 | download `cfn-guard-v3-x86_64-windows-latest.tar.gz` from the [3.4.0 release](https://github.com/aws-cloudformation/cloudformation-guard/releases/tag/3.4.0), extract, put `cfn-guard.exe` on `PATH` | `brew install cloudformation-guard` (or the `cfn-guard-v3-*-macos/ubuntu-latest.tar.gz` asset of the same release) | `cfn-guard --version` |
| actionlint (optional, workflow lint) | ≥ 1.7 | `winget install --id rhysd.actionlint -e` | `brew install actionlint` | `actionlint --version` |
| pnpm (web chat dependencies) | 9+ | `npm install -g pnpm` | `brew install pnpm` | `pnpm --version` |
| Edge or Chrome (optional, re-export the Telegram avatar PNGs and render the demo video in `docs/brand`) | any recent | Edge is preinstalled; or `winget install --id Google.Chrome -e` | `brew install --cask google-chrome` / distro package | `msedge --version` or `google-chrome --version` |
| ffmpeg (optional, render the demo video in `docs/brand/video`) | ≥ 6 | `winget install --id Gyan.FFmpeg -e` | `brew install ffmpeg` / distro package | `ffmpeg -version` |

Notes:
- After a `winget` install, open a new terminal so the updated `PATH` is picked up.
- **Windows:** the `Makefile` uses POSIX shell syntax. Run `make` targets from **Git Bash**, not PowerShell or cmd. (`uv run ...` commands work from any shell.)
- `cfn-guard` is only needed in CI; local install is optional.
- `cfn-policy-validator` (IAM Access Analyzer checks, `make policies`) is a dev dependency installed by `uv sync`; nothing to install. Verify: `uv run cfn-policy-validator --version`. It only uses `parse` plus `access-analyzer:ValidatePolicy`, because the project's SCP denies the analyzer APIs that `cfn-policy-validator validate` needs.

## 2. Access

- **GitHub:** collaborator on the repo (push permission). PRs to `main` need the `ci` check and one review from the other person.
- **AWS:** team member of the `vehibot` project (AWS Settings → Projects → `vehibot` → Manage team). Region is fixed by the project: `us-east-2`. No IAM users or long-lived keys.
- **Telegram:** access to the test bot (dev). The demo bot (prod) token is only stored in SSM.

## 3. First-time setup

```powershell
uv sync
```
Creates `.venv` with Python 3.12 and every dev tool (ruff, mypy, pytest, cfn-lint).

```powershell
aws configure set region us-east-2 --profile vehibot
```
```powershell
aws login --region us-east-2 --profile vehibot
```
A browser opens; sign in to the `vehibot` project. Credentials last 12 hours and renew for up to 90 days without a new browser sign-in. Always pass `--profile vehibot`.

```powershell
aws sts get-caller-identity --profile vehibot
```

## 4. AWS Agent Toolkit for Claude Code (optional, recommended)

Gives Claude Code the AWS skills and the AWS MCP server. Source: [aws/agent-toolkit-for-aws setup](https://github.com/aws/agent-toolkit-for-aws/tree/main/setup-instructions). Requires `uv` and a working `vehibot` profile (section 3).

```powershell
aws configure agent-toolkit --yes --region us-east-1 --profile vehibot
```
The toolkit endpoint only exists in `us-east-1`; this does not create any resources there. Our workload stays in `us-east-2`.

Then edit `~/.claude.json` → `mcpServers` → `aws-mcp` and add (keep `command` and `args` as they are):
```json
"env": { "AWS_MCP_PROXY_PROFILES": "vehibot" }
```
Without it the server falls back to the `default` profile and fails with `Invalid request parameters`.

```powershell
aws agent-toolkit list-available-skills --region us-east-1 --profile vehibot
```
Restart Claude Code afterwards. The new-experience agent rules are already in `CLAUDE.md` (between the `AWS Agent Toolkit rules` markers).

## 5. Verify everything

From Git Bash (Windows) or any shell (macOS/Linux):
```bash
make lint
make test
sam validate --lint --region us-east-2
sam build
```
Then deploy dev and hit the health check (see README, "Getting started").
