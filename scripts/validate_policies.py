"""Runs every IAM policy in a CloudFormation template through IAM Access Analyzer ValidatePolicy.

Why not `cfn-policy-validator validate`: that command needs an account analyzer
(ListAnalyzers / CreateAnalyzer / CreateAccessPreview), and the AWS-managed SCP of
the vehibot project denies those. ValidatePolicy needs no analyzer and is allowed, so
we use `cfn-policy-validator parse` to resolve the template's policies and send each
one here. What is lost: access previews of trust policies (external-access findings).

Usage:
    cfn-policy-validator parse --template-path template.yaml ... > policies.json
    python scripts/validate_policies.py policies.json [--blocking ERROR,SECURITY_WARNING]

Output never includes policy documents (they carry the account id), only the
policy label, finding type, issue code and a link.

`parse` resolves `!Ref` of an AWS::IAM::OIDCProvider to `oidc-provider/<LogicalId>`
instead of the provider URL, which makes Access Analyzer report INVALID_SERVICE and
MISSING_CONDITION_KEY_FOR_OIDC_PRINCIPAL on every GitHub trust policy. Pass
`--oidc-provider GitHubOidcProvider=token.actions.githubusercontent.com` to put the
real host back before validating.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_BLOCKING = ("ERROR", "SECURITY_WARNING")

# Resource types ValidatePolicy accepts in validatePolicyResourceType; others are
# validated as generic resource policies.
_RESOURCE_TYPES = {
    "AWS::S3::Bucket",
    "AWS::S3::AccessPoint",
    "AWS::DynamoDB::Table",
}


@dataclass(frozen=True)
class PolicyToCheck:
    label: str
    document: dict[str, Any]
    policy_type: str  # IDENTITY_POLICY | RESOURCE_POLICY
    resource_type: str | None = None


@dataclass(frozen=True)
class Finding:
    label: str
    finding_type: str
    issue_code: str
    link: str


def policies_from_parse(parsed: dict[str, Any]) -> Iterator[PolicyToCheck]:
    """Every policy in `cfn-policy-validator parse` output, labelled without the account id."""
    for role in parsed.get("Roles", []):
        name = role["RoleName"]
        yield PolicyToCheck(
            f"{name}/TrustPolicy",
            role["TrustPolicy"],
            "RESOURCE_POLICY",
            "AWS::IAM::AssumeRolePolicyDocument",
        )
        for policy in role.get("Policies", []):
            if not policy.get("IsAWSManagedPolicy"):
                yield PolicyToCheck(f"{name}/{policy['Name']}", policy["Policy"], "IDENTITY_POLICY")
    for kind in ("Users", "Groups", "PermissionSets"):
        for principal in parsed.get(kind, []):
            name = principal.get("UserName") or principal.get("GroupName") or principal.get("Name")
            for policy in principal.get("Policies", []):
                if not policy.get("IsAWSManagedPolicy"):
                    yield PolicyToCheck(
                        f"{name}/{policy['Name']}", policy["Policy"], "IDENTITY_POLICY"
                    )
    for policy in parsed.get("OrphanedPolicies", []):
        yield PolicyToCheck(policy["Name"], policy["Policy"], "IDENTITY_POLICY")
    for resource in parsed.get("Resources", []):
        rtype = resource["ResourceType"]
        yield PolicyToCheck(
            f"{resource['ResourceName']}/{resource['Policy']['Name']}",
            resource["Policy"]["Policy"],
            "RESOURCE_POLICY",
            rtype if rtype in _RESOURCE_TYPES else None,
        )


def fix_oidc_principals(document: dict[str, Any], providers: dict[str, str]) -> dict[str, Any]:
    """Replace `oidc-provider/<LogicalId>` federated principals with the provider host."""
    if not providers:
        return document
    text = json.dumps(document)
    for logical_id, host in providers.items():
        text = text.replace(f':oidc-provider/{logical_id}"', f':oidc-provider/{host}"')
    result: dict[str, Any] = json.loads(text)
    return result


def validate(client: Any, policy: PolicyToCheck) -> list[Finding]:
    kwargs: dict[str, Any] = {
        "policyDocument": json.dumps(policy.document),
        "policyType": policy.policy_type,
    }
    if policy.resource_type:
        kwargs["validatePolicyResourceType"] = policy.resource_type
    findings: list[Finding] = []
    while True:
        response = client.validate_policy(**kwargs)
        findings.extend(
            Finding(policy.label, f["findingType"], f["issueCode"], f.get("learnMoreLink", ""))
            for f in response.get("findings", [])
        )
        token = response.get("nextToken")
        if not token:
            return findings
        kwargs["nextToken"] = token


def run(
    parsed: dict[str, Any],
    client: Any,
    blocking: set[str],
    oidc_providers: dict[str, str] | None = None,
) -> tuple[list[Finding], int]:
    """All findings, and how many of them are blocking."""
    providers = oidc_providers or {}
    findings = [
        f
        for p in policies_from_parse(parsed)
        for f in validate(
            client,
            PolicyToCheck(
                p.label,
                fix_oidc_principals(p.document, providers),
                p.policy_type,
                p.resource_type,
            ),
        )
    ]
    return findings, sum(1 for f in findings if f.finding_type in blocking)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("parsed", type=Path, help="JSON from `cfn-policy-validator parse`")
    parser.add_argument("--blocking", default=",".join(DEFAULT_BLOCKING))
    parser.add_argument(
        "--oidc-provider",
        action="append",
        default=[],
        metavar="LOGICAL_ID=HOST",
        help="Map an OIDC provider's logical id to its host (see module docstring).",
    )
    parser.add_argument("--region", default=None)
    parser.add_argument("--profile", default=None)
    args = parser.parse_args(argv)

    import boto3

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    client = session.client("accessanalyzer")
    parsed = json.loads(args.parsed.read_text(encoding="utf-8"))
    blocking = {b.strip().upper() for b in args.blocking.split(",") if b.strip()}

    providers = dict(item.split("=", 1) for item in args.oidc_provider)

    checked = sum(1 for _ in policies_from_parse(parsed))
    findings, blocking_count = run(parsed, client, blocking, providers)
    for f in findings:
        mark = "BLOCKING" if f.finding_type in blocking else "info"
        sys.stdout.write(f"[{mark}] {f.finding_type} {f.issue_code} in {f.label} {f.link}\n")
    sys.stdout.write(
        f"{checked} policies checked, {len(findings)} findings, {blocking_count} blocking "
        f"({', '.join(sorted(blocking))}).\n"
    )
    return 1 if blocking_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
