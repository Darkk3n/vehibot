"""Deploy gates for the GitHub Actions deploy workflows (deploy-dev.yml, deploy-prod.yml).

Subcommands (all exit non-zero when the gate fails):

  report   Read a change set made by `sam deploy --no-execute-changeset`: CloudFormation
           pre-deployment validation results (DescribeEvents), its status and its
           changes. Fails on FAIL-mode validation, a FAILED change set, or a replacement
           or removal of a protected resource (the table and the field key by default).
  drift    Run drift detection on the stack and fail if anything drifted. A role whose only
           difference is inline policies attached by this stack's own in-sync
           AWS::IAM::RolePolicy resources is not drift (CloudFormation reports those as ADD).
  execute  Execute a reviewed change set and wait for the stack to settle.
  smoke    After a deploy: GET /health returns 200 with `status` and the deployed `env`, and
           the motor, webhook, webchat and reminders functions exist with the expected environment
           variable names.

Output never prints ARNs or the account id (the repo and its Actions logs are public):
change sets are referred to by name, functions by name, env vars by key only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROTECTED_DEFAULT = ("Table", "FieldKey")

# Env var names every function gets from Globals, plus each function's own.
_GLOBAL_VARS = {"ENV", "POWERTOOLS_SERVICE_NAME", "LOG_LEVEL"}
EXPECTED_ENV_VARS: dict[str, set[str]] = {
    "motor": _GLOBAL_VARS | {"TABLE_NAME", "BOT_TOKEN_PARAM", "MODEL_ID", "FIELD_KEY_ARN"},
    "webhook": _GLOBAL_VARS | {"TABLE_NAME", "QUEUE_URL", "WEBHOOK_SECRET_PARAM"},
    "webchat": _GLOBAL_VARS | {"TABLE_NAME", "MODEL_ID", "FIELD_KEY_ARN"},
    "reminders": _GLOBAL_VARS | {"TABLE_NAME", "BOT_TOKEN_PARAM"},
}
EXPECTED_LOG_LEVEL = {"dev": "DEBUG", "prod": "INFO"}

_ARN_RE = re.compile(r"arn:aws[a-z-]*:[^\s\"']+")
_ACCOUNT_RE = re.compile(r"\b\d{12}\b")


def redact(text: str) -> str:
    """Remove ARNs and 12-digit account ids from text that may reach a public log."""
    return _ACCOUNT_RE.sub("<account>", _ARN_RE.sub("<arn>", text))


def _out(line: str = "") -> None:
    sys.stdout.write(redact(line) + "\n")


def _is_access_denied(exc: Exception) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code in {"AccessDenied", "AccessDeniedException"}


# --------------------------------------------------------------------------- report


@dataclass
class ChangeSetReport:
    name: str
    status: str
    status_reason: str
    changes: list[dict[str, Any]]
    validation: list[dict[str, Any]]
    validation_readable: bool = True
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _paged(call: Callable[..., dict[str, Any]], key: str, **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        response = call(**kwargs)
        items.extend(response.get(key, []))
        token = response.get("NextToken")
        if not token:
            return items
        kwargs["NextToken"] = token


def _validation_events(cfn: Any, stack: str, change_set: str | None) -> list[dict[str, Any]]:
    """VALIDATION_ERROR events for the change set, or for the stack's latest operation."""
    if change_set:
        events = _paged(
            cfn.describe_events, "OperationEvents", ChangeSetName=change_set, StackName=stack
        )
    else:
        # The change set failed before sam printed its id: use the newest operation.
        events = _paged(
            cfn.describe_events, "OperationEvents", StackName=stack, Filters={"FailedEvents": True}
        )
        if events:
            latest = max(events, key=lambda e: str(e.get("Timestamp", "")))
            events = [e for e in events if e.get("OperationId") == latest.get("OperationId")]
    return [e for e in events if e.get("EventType") == "VALIDATION_ERROR"]


def evaluate(
    name: str,
    change_set: dict[str, Any] | None,
    validation: Iterable[dict[str, Any]],
    protected: Iterable[str],
    validation_readable: bool = True,
) -> ChangeSetReport:
    """Apply the gate rules to a described change set and its validation events."""
    change_set = change_set or {}
    report = ChangeSetReport(
        name=name,
        status=change_set.get("Status", "MISSING"),
        status_reason=change_set.get("StatusReason", ""),
        changes=[c.get("ResourceChange", {}) for c in change_set.get("Changes", [])],
        validation=list(validation),
        validation_readable=validation_readable,
    )
    for event in report.validation:
        mode = event.get("ValidationFailureMode", "FAIL")
        line = (
            f"{event.get('ValidationName', '?')} on {event.get('LogicalResourceId', '-')}"
            f" {event.get('ValidationPath', '')}: {event.get('ValidationStatusReason', '')}"
        )
        if event.get("ValidationStatus", "FAILED") != "FAILED":
            continue
        (report.problems if mode == "FAIL" else report.warnings).append(f"{mode} {line}")
    if report.status != "CREATE_COMPLETE":
        report.problems.append(f"change set status {report.status}: {report.status_reason}")
    protected_ids = set(protected)
    for change in report.changes:
        logical_id = change.get("LogicalResourceId", "")
        if logical_id not in protected_ids:
            continue
        action = change.get("Action", "")
        replacement = change.get("Replacement", "")
        if action == "Remove" or replacement == "True":
            report.problems.append(
                f"{logical_id} would be {'removed' if action == 'Remove' else 'replaced'}"
            )
        elif replacement == "Conditional":
            report.warnings.append(f"{logical_id} may be replaced (Replacement: Conditional)")
    return report


def render_markdown(report: ChangeSetReport, stack: str) -> str:
    lines = [f"### Change set `{report.name or '(not created)'}` for `{stack}`", ""]
    lines.append(f"**Gate:** {'passed' if report.ok else 'FAILED'} - status `{report.status}`")
    lines.append("")
    lines.append("#### Pre-deployment validation")
    if not report.validation_readable:
        lines.append(
            "_Could not read validation events (the deploy role lacks "
            "`cloudformation:DescribeEvents`). FAIL-mode checks still block: a failed "
            "validation leaves the change set FAILED._"
        )
    elif not report.validation:
        lines.append("No validation findings.")
    else:
        lines += [
            "| Check | Mode | Status | Resource | Path | Reason |",
            "|---|---|---|---|---|---|",
        ]
        for e in report.validation:
            lines.append(
                "| {} | {} | {} | {} | `{}` | {} |".format(
                    e.get("ValidationName", "?"),
                    e.get("ValidationFailureMode", "?"),
                    e.get("ValidationStatus", "?"),
                    e.get("LogicalResourceId", "-"),
                    e.get("ValidationPath", ""),
                    str(e.get("ValidationStatusReason", "")).replace("|", "\\|"),
                )
            )
    lines += ["", "#### Changes"]
    if not report.changes:
        lines.append("No resource changes.")
    else:
        lines += ["| Action | Resource | Type | Replacement |", "|---|---|---|---|"]
        for c in report.changes:
            lines.append(
                f"| {c.get('Action', '')} | {c.get('LogicalResourceId', '')} | "
                f"{c.get('ResourceType', '')} | {c.get('Replacement', '-') or '-'} |"
            )
    for title, items in (("Blocking", report.problems), ("Warnings", report.warnings)):
        if items:
            lines += ["", f"#### {title}"] + [f"- {i}" for i in items]
    return redact("\n".join(lines)) + "\n"


def cmd_report(cfn: Any, args: argparse.Namespace) -> int:
    change_set_id = (args.change_set or "").strip() or None
    described: dict[str, Any] | None = None
    if change_set_id:
        described = cfn.describe_change_set(ChangeSetName=change_set_id, StackName=args.stack)
        changes = described.get("Changes", [])
        token = described.get("NextToken")
        while token:
            page = cfn.describe_change_set(
                ChangeSetName=change_set_id, StackName=args.stack, NextToken=token
            )
            changes.extend(page.get("Changes", []))
            token = page.get("NextToken")
        described["Changes"] = changes
    try:
        validation = _validation_events(cfn, args.stack, change_set_id)
        readable = True
    except Exception as exc:
        if _is_access_denied(exc):
            validation, readable = [], False
        elif "does not exist" in str(exc):
            # First deploy whose change set failed before the stack was created.
            validation, readable = [], True
        else:
            raise
    name = (described or {}).get("ChangeSetName", "")
    report = evaluate(name, described, validation, args.protect.split(","), readable)
    markdown = render_markdown(report, args.stack)
    _out(markdown)
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as fh:
            fh.write(markdown)
    return 0 if report.ok else 1


# ---------------------------------------------------------------------------- drift


def cmd_drift(
    cfn: Any, args: argparse.Namespace, sleep: Callable[[float], None] = time.sleep
) -> int:
    try:
        stacks = cfn.describe_stacks(StackName=args.stack)["Stacks"]
    except Exception as exc:
        if "does not exist" in str(exc):
            _out(f"{args.stack} does not exist yet: nothing can have drifted.")
            return 0
        raise
    if stacks[0]["StackStatus"] == "REVIEW_IN_PROGRESS":
        _out(f"{args.stack} has never been executed: nothing can have drifted.")
        return 0
    detection_id = cfn.detect_stack_drift(StackName=args.stack)["StackDriftDetectionId"]
    deadline = args.timeout
    while True:
        status = cfn.describe_stack_drift_detection_status(StackDriftDetectionId=detection_id)
        if status["DetectionStatus"] != "DETECTION_IN_PROGRESS":
            break
        if deadline <= 0:
            _out("Drift detection timed out.")
            return 1
        sleep(5)
        deadline -= 5
    if status["DetectionStatus"] == "DETECTION_FAILED":
        _out(f"Drift detection failed: {status.get('DetectionStatusReason', '')}")
        return 1
    if status.get("StackDriftStatus") == "IN_SYNC":
        _out(f"{args.stack}: no drift.")
        return 0
    every = _paged(cfn.describe_stack_resource_drifts, "StackResourceDrifts", StackName=args.stack)
    drifted = [d for d in every if d.get("StackResourceDriftStatus") in {"MODIFIED", "DELETED"}]
    stack_policies = _in_sync_role_policies(every)
    real = [d for d in drifted if not _is_stack_role_policy_echo(d, stack_policies)]
    for d in drifted:
        if d not in real:
            _out(
                f"  ignored: {d['LogicalResourceId']} lists inline policies that this stack "
                "attaches as separate AWS::IAM::RolePolicy resources (in sync)"
            )
    # Pass only when drift was reported on resources and every one of them was an echo. A
    # DRIFTED/UNKNOWN stack with no resource listed is not proof of no drift: keep failing.
    if drifted and not real:
        _out(f"{args.stack}: no drift (only role-policy echoes, see above).")
        return 0
    _out(f"{args.stack} has drifted ({status.get('StackDriftStatus')}):")
    for d in real:
        paths = ", ".join(p.get("PropertyPath", "") for p in d.get("PropertyDifferences", []))
        _out(f"  {d['StackResourceDriftStatus']} {d['LogicalResourceId']} {paths}")
    _out("Fix the drift through a PR (or revert the console change) before deploying.")
    return 1


_INLINE_POLICY_PATH = re.compile(r"^/Policies/\d+$")


def _in_sync_role_policies(drifts: Iterable[dict[str, Any]]) -> set[tuple[str, str]]:
    """(role name, policy name) of every AWS::IAM::RolePolicy in the stack that is IN_SYNC."""
    found: set[tuple[str, str]] = set()
    for d in drifts:
        if d.get("ResourceType") != "AWS::IAM::RolePolicy":
            continue
        if d.get("StackResourceDriftStatus") != "IN_SYNC":
            continue
        expected = json.loads(d.get("ExpectedProperties") or "{}")
        role, name = expected.get("RoleName"), expected.get("PolicyName")
        if isinstance(role, str) and isinstance(name, str):
            found.add((role, name))
    return found


def _is_stack_role_policy_echo(drift: dict[str, Any], stack_policies: set[tuple[str, str]]) -> bool:
    """True when a role's only drift is inline policies the stack itself attached.

    Drift detection compares a role with its own `Policies` property, so an inline policy that
    a separate AWS::IAM::RolePolicy resource attaches shows up on the role as an ADD. That is
    not drift when the RolePolicy resource is in sync (its document matches the template). Any
    other difference on the role, or a policy name no RolePolicy of this stack owns, is drift.
    """
    if drift.get("ResourceType") != "AWS::IAM::Role":
        return False
    if drift.get("StackResourceDriftStatus") != "MODIFIED":
        return False
    differences = drift.get("PropertyDifferences") or []
    if not differences:
        return False
    role = drift.get("PhysicalResourceId", "")
    for diff in differences:
        if diff.get("DifferenceType") != "ADD":
            return False
        if not _INLINE_POLICY_PATH.match(diff.get("PropertyPath", "")):
            return False
        try:
            actual = json.loads(diff.get("ActualValue") or "")
        except ValueError:
            return False
        if not isinstance(actual, dict) or (role, actual.get("PolicyName")) not in stack_policies:
            return False
    return True


# -------------------------------------------------------------------------- execute

_TERMINAL_OK = {"CREATE_COMPLETE", "UPDATE_COMPLETE"}


def cmd_execute(
    cfn: Any, args: argparse.Namespace, sleep: Callable[[float], None] = time.sleep
) -> int:
    before = cfn.describe_stacks(StackName=args.stack)["Stacks"][0]
    cfn.execute_change_set(ChangeSetName=args.change_set, StackName=args.stack)
    _out(f"Executing {args.change_set} on {args.stack}.")
    sleep(5)
    waited = 0
    while True:
        stack = cfn.describe_stacks(StackName=args.stack)["Stacks"][0]
        status = stack["StackStatus"]
        settled = not status.endswith("_IN_PROGRESS")
        moved = stack.get("LastUpdatedTime") != before.get("LastUpdatedTime") or (
            before["StackStatus"] == "REVIEW_IN_PROGRESS"
        )
        if settled and moved:
            break
        if waited >= args.timeout:
            _out(f"Timed out after {waited}s; last status {status}.")
            return 1
        sleep(10)
        waited += 10
    _out(f"{args.stack}: {status}")
    return 0 if status in _TERMINAL_OK else 1


# ---------------------------------------------------------------------------- smoke


def _get_json(url: str) -> tuple[int, dict[str, Any]]:
    if not url.startswith("https://"):
        raise ValueError("health URL must be https")
    request = urllib.request.Request(url, method="GET")  # noqa: S310 - https checked above
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
        body: dict[str, Any] = json.loads(response.read().decode("utf-8"))
        return int(response.status), body


def check_health(status: int, body: dict[str, Any], env: str) -> list[str]:
    problems = []
    if status != 200:
        problems.append(f"/health returned HTTP {status}")
    if "status" not in body:
        problems.append("/health body has no `status`")
    if status == 200 and body.get("env") != env:
        # Catches a HealthUrl that points at the other environment's stack.
        problems.append(f"/health reports env `{body.get('env')}`, expected `{env}`")
    return problems


def check_function(env: str, short_name: str, config: dict[str, Any] | None) -> list[str]:
    name = f"vehibot-{env}-{short_name}"
    if config is None:
        return [f"{name} does not exist"]
    present = set((config.get("Environment") or {}).get("Variables", {}))
    problems = [
        f"{name} is missing env var {v}" for v in sorted(EXPECTED_ENV_VARS[short_name] - present)
    ]
    level = (config.get("Environment") or {}).get("Variables", {}).get("LOG_LEVEL")
    if level is not None and level != EXPECTED_LOG_LEVEL[env]:
        problems.append(f"{name} LOG_LEVEL is {level}, expected {EXPECTED_LOG_LEVEL[env]}")
    return problems


def cmd_smoke(
    cfn: Any,
    lam: Any,
    args: argparse.Namespace,
    get_json: Callable[[str], tuple[int, dict[str, Any]]] = _get_json,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    outputs = {
        o["OutputKey"]: o["OutputValue"]
        for o in cfn.describe_stacks(StackName=args.stack)["Stacks"][0].get("Outputs", [])
    }
    problems: list[str] = []
    url = outputs.get("HealthUrl")
    if not url:
        problems.append("stack has no HealthUrl output")
    else:
        last: list[str] = []
        for attempt in range(3):  # a fresh API can take a moment to answer
            try:
                last = check_health(*get_json(url), args.env)
            except Exception as exc:
                last = [f"/health request failed: {type(exc).__name__}"]
            if not last:
                break
            if attempt < 2:
                sleep(5)
        problems += last
    for short_name in EXPECTED_ENV_VARS:
        try:
            config = lam.get_function_configuration(FunctionName=f"vehibot-{args.env}-{short_name}")
        except Exception as exc:
            if _is_access_denied(exc):
                # Until infra/bootstrap.yaml grants lambda:GetFunctionConfiguration to the
                # deploy role. Loud, but not a failed deploy: /health still has to pass.
                _out(f"::warning::cannot read vehibot-{args.env}-{short_name}: access denied")
                continue
            if "ResourceNotFound" not in type(exc).__name__:
                raise
            config = None
        problems += check_function(args.env, short_name, config)
    for p in problems:
        _out(f"FAIL {p}")
    if not problems:
        _out(f"Smoke checks passed for {args.stack}.")
    return 1 if problems else 0


# ----------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--profile", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("report")
    p.add_argument("--stack", required=True)
    p.add_argument("--change-set", default="", help="Change set id/name; empty if creation failed")
    p.add_argument("--protect", default=",".join(PROTECTED_DEFAULT))
    p.add_argument("--summary", default=None, help="Append markdown here ($GITHUB_STEP_SUMMARY)")

    p = sub.add_parser("drift")
    p.add_argument("--stack", required=True)
    p.add_argument("--timeout", type=int, default=600)

    p = sub.add_parser("execute")
    p.add_argument("--stack", required=True)
    p.add_argument("--change-set", required=True)
    p.add_argument("--timeout", type=int, default=2400)

    p = sub.add_parser("smoke")
    p.add_argument("--stack", required=True)
    p.add_argument("--env", required=True, choices=sorted(EXPECTED_LOG_LEVEL))

    args = parser.parse_args(argv)

    import boto3

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    cfn = session.client("cloudformation")
    if args.command == "report":
        return cmd_report(cfn, args)
    if args.command == "drift":
        return cmd_drift(cfn, args)
    if args.command == "execute":
        return cmd_execute(cfn, args)
    return cmd_smoke(cfn, session.client("lambda"), args)


if __name__ == "__main__":
    raise SystemExit(main())
