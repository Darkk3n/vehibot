"""scripts/deploy_gate.py and scripts/validate_policies.py, with fake AWS clients."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = _load("deploy_gate")
policies = _load("validate_policies")


class ClientError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.response = {"Error": {"Code": code, "Message": message}}


class ResourceNotFoundException(Exception):  # noqa: N818 - mirrors the botocore name
    pass


def _change(logical_id: str, action: str = "Modify", replacement: str = "False") -> dict[str, Any]:
    return {
        "ResourceChange": {
            "Action": action,
            "LogicalResourceId": logical_id,
            "ResourceType": "AWS::DynamoDB::Table",
            "Replacement": replacement,
        }
    }


def _event(mode: str, status: str = "FAILED", name: str = "PROPERTY_VALIDATION") -> dict[str, Any]:
    return {
        "EventType": "VALIDATION_ERROR",
        "ValidationName": name,
        "ValidationFailureMode": mode,
        "ValidationStatus": status,
        "LogicalResourceId": "Table",
        "ValidationPath": "/Resources/Table/Properties/TableName",
        "ValidationStatusReason": "bad",
    }


# --------------------------------------------------------------------------- evaluate


def test_clean_change_set_passes() -> None:
    cs = {"Status": "CREATE_COMPLETE", "Changes": [_change("MotorFunction")]}
    assert gate.evaluate("cs", cs, [], gate.PROTECTED_DEFAULT).ok


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (_change("Table", replacement="True"), "Table would be replaced"),
        (_change("FieldKey", action="Remove", replacement=""), "FieldKey would be removed"),
    ],
)
def test_protected_replacement_or_removal_blocks(change: dict[str, Any], fragment: str) -> None:
    report = gate.evaluate(
        "cs", {"Status": "CREATE_COMPLETE", "Changes": [change]}, [], gate.PROTECTED_DEFAULT
    )
    assert not report.ok
    assert any(fragment in p for p in report.problems)


def test_unprotected_replacement_and_conditional_only_warn() -> None:
    cs = {
        "Status": "CREATE_COMPLETE",
        "Changes": [
            _change("UpdatesQueue", replacement="True"),
            _change("Table", replacement="Conditional"),
        ],
    }
    report = gate.evaluate("cs", cs, [], gate.PROTECTED_DEFAULT)
    assert report.ok
    assert report.warnings == ["Table may be replaced (Replacement: Conditional)"]


def test_fail_mode_validation_blocks_and_warn_mode_does_not() -> None:
    cs = {"Status": "CREATE_COMPLETE", "Changes": []}
    assert not gate.evaluate("cs", cs, [_event("FAIL")], gate.PROTECTED_DEFAULT).ok
    warned = gate.evaluate("cs", cs, [_event("WARN", name="SERVICE_QUOTA")], gate.PROTECTED_DEFAULT)
    assert warned.ok
    assert warned.warnings and warned.warnings[0].startswith("WARN SERVICE_QUOTA")
    passed = gate.evaluate("cs", cs, [_event("FAIL", status="PASSED")], gate.PROTECTED_DEFAULT)
    assert passed.ok


def test_failed_or_missing_change_set_blocks() -> None:
    failed = gate.evaluate("cs", {"Status": "FAILED", "StatusReason": "x"}, [], ())
    assert not failed.ok
    assert not gate.evaluate("", None, [], ()).ok


def test_markdown_hides_arns_and_account_ids() -> None:
    event = _event("FAIL") | {
        "ValidationStatusReason": "arn:aws:iam::123456789012:role/x exists in 123456789012"
    }
    report = gate.evaluate("cs", {"Status": "CREATE_COMPLETE"}, [event], ())
    text = gate.render_markdown(report, "vehibot-dev")
    assert "123456789012" not in text
    assert "<arn>" in text


# ---------------------------------------------------------------------------- report


class FakeCfn:
    def __init__(self, **kw: Any) -> None:
        self.kw = kw
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def describe_change_set(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("describe_change_set", kwargs))
        if "NextToken" in kwargs:
            return {"Changes": [_change("Table", replacement="True")]}
        return {
            "ChangeSetName": "samcli-deploy1",
            "Status": "CREATE_COMPLETE",
            "Changes": [_change("MotorFunction")],
            "NextToken": "t",
        }

    def describe_events(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("describe_events", kwargs))
        if self.kw.get("events_denied"):
            raise ClientError("AccessDenied")
        return {"OperationEvents": self.kw.get("events", [])}


def _args(**kw: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "stack": "vehibot-dev",
        "change_set": "arn",
        "protect": "Table,FieldKey",
        "summary": None,
        "timeout": 30,
        "env": "dev",
    }
    return argparse.Namespace(**(base | kw))


def test_report_reads_every_page_of_changes(tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    rc = gate.cmd_report(FakeCfn(), _args(summary=str(summary)))
    assert rc == 1  # the Table replacement is on the second page
    assert "Table would be replaced" in summary.read_text(encoding="utf-8")


def test_report_survives_missing_describe_events_permission() -> None:
    class OnePage(FakeCfn):
        def describe_change_set(self, **kwargs: Any) -> dict[str, Any]:
            return {"ChangeSetName": "cs", "Status": "CREATE_COMPLETE", "Changes": []}

    assert gate.cmd_report(OnePage(events_denied=True), _args()) == 0


def test_report_on_missing_stack_still_blocks_without_crashing() -> None:
    class NoStack(FakeCfn):
        def describe_events(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError("ValidationError", "Stack [vehibot-prod] does not exist")

    assert gate.cmd_report(NoStack(), _args(change_set="")) == 1


def test_report_without_change_set_uses_latest_failed_operation() -> None:
    old = _event("FAIL") | {"OperationId": "old", "Timestamp": "2026-01-01"}
    new = _event("WARN") | {"OperationId": "new", "Timestamp": "2026-02-01"}
    cfn = FakeCfn(events=[old, new])
    rc = gate.cmd_report(cfn, _args(change_set=""))
    assert rc == 1  # no change set at all is itself blocking
    call = next(kw for name, kw in cfn.calls if name == "describe_events")
    assert call["Filters"] == {"FailedEvents": True}


# ----------------------------------------------------------------------------- drift


def _role_drift(
    role: str = "vehibot-prod-motor-role",
    policy: str = "field-key",
    diff_type: str = "ADD",
    path: str = "/Policies/0",
) -> dict[str, Any]:
    """A role that drift detection reports as MODIFIED because of an inline policy."""
    return {
        "LogicalResourceId": "MotorRole",
        "ResourceType": "AWS::IAM::Role",
        "PhysicalResourceId": role,
        "StackResourceDriftStatus": "MODIFIED",
        "PropertyDifferences": [
            {
                "PropertyPath": path,
                "DifferenceType": diff_type,
                "ExpectedValue": "null",
                "ActualValue": json.dumps({"PolicyName": policy, "PolicyDocument": "{}"}),
            }
        ],
    }


def _role_policy(
    status: str = "IN_SYNC", role: str = "vehibot-prod-motor-role", policy: str = "field-key"
) -> dict[str, Any]:
    """The stack's own AWS::IAM::RolePolicy that attaches `policy` to `role`."""
    return {
        "LogicalResourceId": "MotorFieldKeyPolicy",
        "ResourceType": "AWS::IAM::RolePolicy",
        "PhysicalResourceId": f"{policy}|{role}",
        "StackResourceDriftStatus": status,
        "ExpectedProperties": json.dumps({"RoleName": role, "PolicyName": policy}),
    }


class DriftCfn:
    def __init__(
        self,
        drift_status: str = "IN_SYNC",
        exists: bool = True,
        resources: list[dict[str, Any]] | None = None,
    ) -> None:
        self.drift_status = drift_status
        self.exists = exists
        self.polls = 0
        self.resources = resources

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        if not self.exists:
            raise ClientError("ValidationError", "Stack with id vehibot-prod does not exist")
        return {"Stacks": [{"StackStatus": "UPDATE_COMPLETE"}]}

    def detect_stack_drift(self, **kwargs: Any) -> dict[str, Any]:
        return {"StackDriftDetectionId": "d1"}

    def describe_stack_drift_detection_status(self, **kwargs: Any) -> dict[str, Any]:
        self.polls += 1
        if self.polls == 1:
            return {"DetectionStatus": "DETECTION_IN_PROGRESS"}
        return {"DetectionStatus": "DETECTION_COMPLETE", "StackDriftStatus": self.drift_status}

    def describe_stack_resource_drifts(self, **kwargs: Any) -> dict[str, Any]:
        if self.resources is not None:
            return {"StackResourceDrifts": self.resources}
        return {
            "StackResourceDrifts": [
                {
                    "StackResourceDriftStatus": "MODIFIED",
                    "LogicalResourceId": "MotorRole",
                    "PropertyDifferences": [{"PropertyPath": "/Policies/0"}],
                }
            ]
        }


def _no_sleep(_: float) -> None:
    return None


def test_drift_in_sync_passes() -> None:
    assert gate.cmd_drift(DriftCfn(), _args(), sleep=_no_sleep) == 0


def test_drift_detected_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert gate.cmd_drift(DriftCfn("DRIFTED"), _args(), sleep=_no_sleep) == 1
    assert "MODIFIED MotorRole /Policies/0" in capsys.readouterr().out


def test_drift_on_missing_stack_passes() -> None:
    assert gate.cmd_drift(DriftCfn(exists=False), _args(), sleep=_no_sleep) == 0


def test_drift_ignores_inline_policy_from_in_sync_role_policy(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # What vehibot-prod reported on the v1.1 deploy: the field-key grant is a separate
    # AWS::IAM::RolePolicy, so drift detection lists it on the role as an ADD.
    cfn = DriftCfn("DRIFTED", resources=[_role_drift(), _role_policy()])
    assert gate.cmd_drift(cfn, _args(), sleep=_no_sleep) == 0
    out = capsys.readouterr().out
    assert "ignored: MotorRole" in out
    assert "has drifted" not in out


@pytest.mark.parametrize(
    "resources",
    [
        # The stack's RolePolicy was itself changed outside the template.
        [_role_drift(), _role_policy(status="MODIFIED")],
        # Someone added an inline policy the stack doesn't own.
        [_role_drift(policy="console-extra"), _role_policy()],
        # The RolePolicy attaches to another role.
        [_role_drift(), _role_policy(role="vehibot-prod-webchat-role")],
        # An inline policy was removed or edited, not just listed.
        [_role_drift(diff_type="REMOVE"), _role_policy()],
        [_role_drift(diff_type="NOT_EQUAL"), _role_policy()],
        # Something other than inline policies changed on the role.
        [_role_drift(path="/AssumeRolePolicyDocument/Statement/0"), _role_policy()],
        # No RolePolicy in the stack at all.
        [_role_drift()],
    ],
)
def test_drift_on_roles_still_blocks(resources: list[dict[str, Any]]) -> None:
    cfn = DriftCfn("DRIFTED", resources=resources)
    assert gate.cmd_drift(cfn, _args(), sleep=_no_sleep) == 1


@pytest.mark.parametrize("stack_status", ["DRIFTED", "UNKNOWN", "NOT_CHECKED"])
def test_drift_not_in_sync_without_resource_drifts_still_blocks(stack_status: str) -> None:
    # Nothing to excuse, so no proof the stack is clean: fail closed as before.
    cfn = DriftCfn(stack_status, resources=[_role_policy()])
    assert gate.cmd_drift(cfn, _args(), sleep=_no_sleep) == 1


def test_drift_blocks_real_drift_next_to_an_ignored_echo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    table = {
        "LogicalResourceId": "Table",
        "ResourceType": "AWS::DynamoDB::Table",
        "StackResourceDriftStatus": "MODIFIED",
        "PropertyDifferences": [{"PropertyPath": "/BillingMode", "DifferenceType": "NOT_EQUAL"}],
    }
    cfn = DriftCfn("DRIFTED", resources=[_role_drift(), _role_policy(), table])
    assert gate.cmd_drift(cfn, _args(), sleep=_no_sleep) == 1
    out = capsys.readouterr().out
    assert "MODIFIED Table /BillingMode" in out
    assert "MODIFIED MotorRole" not in out


# --------------------------------------------------------------------------- execute


class ExecCfn:
    def __init__(self, statuses: list[str], before: str = "UPDATE_COMPLETE") -> None:
        self.statuses = statuses
        self.before = before
        self.executed: dict[str, Any] = {}
        self.calls = 0

    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            return {"Stacks": [{"StackStatus": self.before, "LastUpdatedTime": "t0"}]}
        status = self.statuses[min(self.calls - 2, len(self.statuses) - 1)]
        return {"Stacks": [{"StackStatus": status, "LastUpdatedTime": "t1"}]}

    def execute_change_set(self, **kwargs: Any) -> None:
        self.executed = kwargs


def test_execute_waits_for_complete() -> None:
    cfn = ExecCfn(["UPDATE_IN_PROGRESS", "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS", "UPDATE_COMPLETE"])
    assert gate.cmd_execute(cfn, _args(change_set="cs"), sleep=_no_sleep) == 0
    assert cfn.executed == {"ChangeSetName": "cs", "StackName": "vehibot-dev"}


def test_execute_rollback_fails() -> None:
    cfn = ExecCfn(["UPDATE_IN_PROGRESS", "UPDATE_ROLLBACK_COMPLETE"])
    assert gate.cmd_execute(cfn, _args(change_set="cs"), sleep=_no_sleep) == 1


def test_execute_first_create_waits_past_review() -> None:
    cfn = ExecCfn(
        ["REVIEW_IN_PROGRESS", "CREATE_IN_PROGRESS", "CREATE_COMPLETE"], before="REVIEW_IN_PROGRESS"
    )
    assert gate.cmd_execute(cfn, _args(change_set="cs"), sleep=_no_sleep) == 0


# ----------------------------------------------------------------------------- smoke


def _function_config(env: str, short: str, **extra: str) -> dict[str, Any]:
    variables = dict.fromkeys(gate.EXPECTED_ENV_VARS[short], "x")
    variables["LOG_LEVEL"] = gate.EXPECTED_LOG_LEVEL[env]
    variables.update(extra)
    return {"Environment": {"Variables": variables}}


class SmokeCfn:
    def describe_stacks(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "Stacks": [{"Outputs": [{"OutputKey": "HealthUrl", "OutputValue": "https://x/health"}]}]
        }


class FakeLambda:
    def __init__(self, configs: dict[str, Any], denied: bool = False) -> None:
        self.configs = configs
        self.denied = denied

    def get_function_configuration(self, FunctionName: str) -> dict[str, Any]:  # noqa: N803
        if self.denied:
            raise ClientError("AccessDeniedException")
        if FunctionName not in self.configs:
            raise ResourceNotFoundException(FunctionName)
        config: dict[str, Any] = self.configs[FunctionName]
        return config


def _healthy_for(env: str) -> Callable[[str], tuple[int, dict[str, Any]]]:
    return lambda _: (200, {"status": "ok", "env": env})


_healthy = _healthy_for("dev")


def _all_functions(env: str) -> dict[str, Any]:
    return {f"vehibot-{env}-{s}": _function_config(env, s) for s in gate.EXPECTED_ENV_VARS}


def test_smoke_passes() -> None:
    lam = FakeLambda(_all_functions("dev"))
    assert gate.cmd_smoke(SmokeCfn(), lam, _args(), get_json=_healthy, sleep=_no_sleep) == 0


def test_smoke_fails_on_unhealthy_health() -> None:
    lam = FakeLambda(_all_functions("dev"))
    rc = gate.cmd_smoke(SmokeCfn(), lam, _args(), get_json=lambda _: (500, {}), sleep=_no_sleep)
    assert rc == 1


def test_smoke_fails_when_health_reports_another_env(capsys: pytest.CaptureFixture[str]) -> None:
    lam = FakeLambda(_all_functions("prod"))
    rc = gate.cmd_smoke(
        SmokeCfn(),
        lam,
        _args(env="prod", stack="vehibot-prod"),
        get_json=_healthy_for("dev"),
        sleep=_no_sleep,
    )
    assert rc == 1
    assert "/health reports env `dev`, expected `prod`" in capsys.readouterr().out


def test_check_health_flags_missing_env() -> None:
    assert gate.check_health(200, {"status": "ok"}, "dev") == [
        "/health reports env `None`, expected `dev`"
    ]


def test_smoke_fails_on_missing_function_or_env_var(capsys: pytest.CaptureFixture[str]) -> None:
    configs = _all_functions("prod")
    del configs["vehibot-prod-webhook"]
    configs["vehibot-prod-motor"]["Environment"]["Variables"].pop("MODEL_ID")
    rc = gate.cmd_smoke(
        SmokeCfn(),
        FakeLambda(configs),
        _args(env="prod", stack="vehibot-prod"),
        get_json=_healthy_for("prod"),
        sleep=_no_sleep,
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "/health" not in out
    assert "vehibot-prod-webhook does not exist" in out
    assert "vehibot-prod-motor is missing env var MODEL_ID" in out


def test_smoke_requires_webchat_function(capsys: pytest.CaptureFixture[str]) -> None:
    configs = _all_functions("dev")
    del configs["vehibot-dev-webchat"]
    configs["vehibot-dev-motor"]["Environment"]["Variables"].pop("FIELD_KEY_ARN")
    lam = FakeLambda(configs)
    rc = gate.cmd_smoke(SmokeCfn(), lam, _args(), get_json=_healthy, sleep=_no_sleep)
    out = capsys.readouterr().out
    assert rc == 1
    assert "vehibot-dev-webchat does not exist" in out
    assert "vehibot-dev-motor is missing env var FIELD_KEY_ARN" in out


def test_smoke_flags_wrong_log_level() -> None:
    problems = gate.check_function(
        "prod", "motor", _function_config("prod", "motor", LOG_LEVEL="DEBUG")
    )
    assert problems == ["vehibot-prod-motor LOG_LEVEL is DEBUG, expected INFO"]


def test_smoke_warns_when_role_cannot_read_functions() -> None:
    lam = FakeLambda({}, denied=True)
    assert gate.cmd_smoke(SmokeCfn(), lam, _args(), get_json=_healthy, sleep=_no_sleep) == 0


def test_smoke_rejects_non_https_url() -> None:
    with pytest.raises(ValueError, match="https"):
        gate._get_json("http://example.com/health")


# ------------------------------------------------------------------ validate_policies


OIDC_ARN = "arn:aws:iam::123456789012:oidc-provider/GitHubOidcProvider"

PARSED: dict[str, Any] = {
    "Roles": [
        {
            "RoleName": "vehibot-gha-dev",
            "TrustPolicy": {"Statement": [{"Principal": {"Federated": OIDC_ARN}}]},
            "Policies": [
                {"Name": "deploy", "Policy": {"Statement": []}, "IsAWSManagedPolicy": False},
                {"Name": "managed", "Policy": {}, "IsAWSManagedPolicy": True},
            ],
        }
    ],
    "OrphanedPolicies": [{"Name": "vehibot-boundary", "Policy": {"Statement": []}}],
    "Resources": [
        {
            "ResourceName": "bucket",
            "ResourceType": "AWS::S3::Bucket",
            "Policy": {"Name": "BucketPolicy", "Policy": {}},
        },
        {
            "ResourceName": "queue",
            "ResourceType": "AWS::SQS::Queue",
            "Policy": {"Name": "QueuePolicy", "Policy": {}},
        },
    ],
}


def test_policies_from_parse_covers_trust_identity_orphaned_and_resource() -> None:
    found = [
        (p.label, p.policy_type, p.resource_type) for p in policies.policies_from_parse(PARSED)
    ]
    assert found == [
        ("vehibot-gha-dev/TrustPolicy", "RESOURCE_POLICY", "AWS::IAM::AssumeRolePolicyDocument"),
        ("vehibot-gha-dev/deploy", "IDENTITY_POLICY", None),
        ("vehibot-boundary", "IDENTITY_POLICY", None),
        ("bucket/BucketPolicy", "RESOURCE_POLICY", "AWS::S3::Bucket"),
        ("queue/QueuePolicy", "RESOURCE_POLICY", None),
    ]


class FakeAnalyzer:
    def __init__(self) -> None:
        self.documents: list[str] = []

    def validate_policy(self, **kwargs: Any) -> dict[str, Any]:
        self.documents.append(kwargs["policyDocument"])
        if "nextToken" not in kwargs and kwargs["policyType"] == "IDENTITY_POLICY":
            return {"findings": [{"findingType": "SUGGESTION", "issueCode": "A"}], "nextToken": "n"}
        if kwargs.get("validatePolicyResourceType") == "AWS::S3::Bucket":
            return {"findings": [{"findingType": "SECURITY_WARNING", "issueCode": "B"}]}
        return {"findings": []}


def test_run_counts_blocking_and_follows_pages() -> None:
    analyzer = FakeAnalyzer()
    findings, blocking = policies.run(PARSED, analyzer, {"ERROR", "SECURITY_WARNING"})
    assert blocking == 1
    assert [f.issue_code for f in findings] == ["A", "A", "B"]


def test_oidc_logical_id_is_replaced_by_host() -> None:
    analyzer = FakeAnalyzer()
    policies.run(
        PARSED, analyzer, set(), {"GitHubOidcProvider": "token.actions.githubusercontent.com"}
    )
    assert "oidc-provider/token.actions.githubusercontent.com" in analyzer.documents[0]
    assert "GitHubOidcProvider" not in analyzer.documents[0]
