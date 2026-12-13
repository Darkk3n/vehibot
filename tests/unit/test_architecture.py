"""Enforces the dependency rules in CLAUDE.md by reading imports, not by convention.

- domain: stdlib and vehibot.domain only. No AWS, no logging, no I/O libraries.
- application: no infrastructure, interfaces or AWS SDK; talks to the outside through ports.
- infrastructure: implements ports; never imports interfaces.
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "vehibot"

AWS_AND_IO = ("boto3", "botocore", "aws_lambda_powertools", "requests", "httpx", "urllib3")

FORBIDDEN: dict[str, tuple[str, ...]] = {
    "domain": (
        *AWS_AND_IO,
        "logging",
        "vehibot.application",
        "vehibot.infrastructure",
        "vehibot.interfaces",
    ),
    "application": (*AWS_AND_IO, "vehibot.infrastructure", "vehibot.interfaces"),
    "infrastructure": ("vehibot.interfaces",),
}


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def _violations(layer: str) -> list[str]:
    found = []
    for path in sorted((SRC / layer).rglob("*.py")):
        for name in _imports(path):
            for banned in FORBIDDEN[layer]:
                if name == banned or name.startswith(banned + "."):
                    found.append(f"{path.relative_to(SRC.parent)} imports {name}")
    return found


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_respects_dependency_rules(layer: str) -> None:
    assert _violations(layer) == []


def test_layers_exist() -> None:
    for layer in ("domain", "application", "infrastructure", "interfaces"):
        assert (SRC / layer / "__init__.py").is_file()
