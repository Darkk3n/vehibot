"""Stage 5 contract of template.yaml: `live` alias, canary, rollback alarms and web hosting."""

import copy
from pathlib import Path
from typing import Any

import boto3
import pytest
from cfnlint.decode import decode
from samtranslator.parser.parser import Parser
from samtranslator.translator.translator import Translator

TEMPLATE = Path(__file__).resolve().parents[2] / "template.yaml"


@pytest.fixture(scope="module")
def template() -> dict[str, Any]:
    tpl, errors = decode(str(TEMPLATE))
    assert not errors, errors
    assert tpl is not None
    return dict(tpl)


def _functions(template: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        name: res
        for name, res in template["Resources"].items()
        if res["Type"] == "AWS::Serverless::Function"
    }


def test_every_function_publishes_live_with_canary_in_prod(template: dict[str, Any]) -> None:
    globals_fn = template["Globals"]["Function"]
    assert globals_fn["AutoPublishAlias"] == "live"
    preference = globals_fn["DeploymentPreference"]
    assert preference["Type"] == {"Fn::If": ["IsProd", "Canary10Percent5Minutes", "AllAtOnce"]}
    # The exec role refuses SAM's automatic CodeDeploy role.
    assert preference["Role"] == {"Fn::GetAtt": ["CodeDeployRole", "Arn"]}
    for name, fn in _functions(template).items():
        assert "AutoPublishAlias" not in fn["Properties"], f"{name} overrides the alias"


def test_every_function_rolls_back_on_its_own_errors_alarm(template: dict[str, Any]) -> None:
    resources = template["Resources"]
    for name, fn in _functions(template).items():
        alarms = fn["Properties"]["DeploymentPreference"]["Alarms"]
        assert len(alarms) == 1, name
        alarm = resources[alarms[0]["Ref"]]["Properties"]
        short = fn["Properties"]["FunctionName"]["Fn::Sub"]
        dims = {d["Name"]: d["Value"]["Fn::Sub"] for d in alarm["Dimensions"]}
        assert dims == {"FunctionName": short, "Resource": f"{short}:live"}, name
        # Naming rule, not an IAM scope: DescribeAlarms can't be limited by alarm name.
        assert alarm["AlarmName"]["Fn::Sub"].startswith("vehibot-${Env}-"), name


def test_codedeploy_role_is_named_and_bounded(template: dict[str, Any]) -> None:
    role = template["Resources"]["CodeDeployRole"]["Properties"]
    assert role["RoleName"] == {"Fn::Sub": "vehibot-${Env}-codedeploy-role"}
    assert role["PermissionsBoundary"]["Fn::Sub"].endswith(":policy/vehibot-boundary")
    actions = {
        action
        for policy in role["Policies"]
        for statement in policy["PolicyDocument"]["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
    }
    assert "lambda:InvokeFunction" not in actions


def test_codedeploy_role_can_read_the_rollback_alarms(template: dict[str, Any]) -> None:
    # CloudWatch authorizes DescribeAlarms against `alarm:*`; a name pattern such as
    # `alarm:vehibot-${Env}-*` is denied and every alias shift rolls the stack back.
    role = template["Resources"]["CodeDeployRole"]["Properties"]
    statements = {
        statement["Sid"]: statement
        for policy in role["Policies"]
        for statement in policy["PolicyDocument"]["Statement"]
    }
    alarms = statements["RollbackAlarms"]
    assert alarms["Action"] == "cloudwatch:DescribeAlarms"
    assert alarms["Resource"] == {
        "Fn::Sub": "arn:${AWS::Partition}:cloudwatch:${AWS::Region}:${AWS::AccountId}:alarm:*"
    }


def test_schedule_runs_only_the_live_alias(template: dict[str, Any]) -> None:
    resources = template["Resources"]
    target = resources["RemindersSchedule"]["Properties"]["Target"]
    assert target["Arn"] == {"Ref": "RemindersFunction.Alias"}
    statement = resources["SchedulerRole"]["Properties"]["Policies"][0]["PolicyDocument"][
        "Statement"
    ][0]
    assert statement["Resource"]["Fn::Sub"].endswith(":function:vehibot-${Env}-reminders:live")


def test_web_bucket_is_private_and_read_only_by_its_distribution(template: dict[str, Any]) -> None:
    resources = template["Resources"]
    bucket = resources["WebBucket"]["Properties"]
    assert all(bucket["PublicAccessBlockConfiguration"].values())
    statements = resources["WebBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    allows = [s for s in statements if s["Effect"] == "Allow"]
    assert len(allows) == 1
    assert allows[0]["Principal"] == {"Service": "cloudfront.amazonaws.com"}
    assert allows[0]["Action"] == "s3:GetObject"
    assert "AWS:SourceArn" in allows[0]["Condition"]["StringEquals"]
    behavior = resources["WebDistribution"]["Properties"]["DistributionConfig"][
        "DefaultCacheBehavior"
    ]
    assert behavior["ViewerProtocolPolicy"] == "redirect-to-https"


def test_prod_cors_allows_only_the_hosted_page(template: dict[str, Any]) -> None:
    cors = template["Resources"]["HttpApi"]["Properties"]["CorsConfiguration"]
    condition, prod, dev = cors["Fn::If"]
    assert condition == "IsProd"
    assert prod["AllowOrigins"] == [{"Fn::Sub": "https://${WebDistribution.DomainName}"}]
    assert "${WebDistribution.DomainName}" in str(dev["AllowOrigins"])


def _sam_cors(template: dict[str, Any]) -> Any:
    """The CORS block the SAM transform writes into the HTTP API (what API Gateway reads)."""
    doc = copy.deepcopy(template)
    doc.get("Globals", {}).get("Function", {}).pop("CodeUri", None)
    for resource in doc["Resources"].values():
        if resource.get("Type") == "AWS::Serverless::Function":
            resource.setdefault("Properties", {})["CodeUri"] = "s3://bucket/key.zip"
    # Explicit Region and no credentials: the transform must not depend on the environment.
    translator = Translator({}, Parser(), boto_session=boto3.Session(region_name="us-east-2"))
    out = translator.translate(doc, parameter_values={"Env": "dev"})
    return out["Resources"]["HttpApi"]["Properties"]["Body"]["x-amazon-apigateway-cors"]


def test_sam_writes_a_complete_cors_block_for_each_env(template: dict[str, Any]) -> None:
    # An intrinsic inside AllowOrigins makes SAM use it as the whole CORS block, dropping
    # methods and headers: API Gateway then keeps its old origins (PR #27, first dev deploy).
    cors = _sam_cors(template)
    condition, prod, dev = cors["Fn::If"]
    assert condition == "IsProd"
    for block in (prod, dev):
        assert isinstance(block, dict)
        assert block["allowMethods"] == ["POST"]
        assert block["allowHeaders"] == ["content-type", "authorization"]
        assert "${WebDistribution.DomainName}" in str(block["allowOrigins"])
