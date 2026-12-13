"""Builds docs/assets/architecture.svg from the official AWS icons in docs/assets/aws-icons.

Usage: uv run python scripts/build_architecture_diagram.py  (or `make diagram`)

Icons are inlined because GitHub shows README SVGs as <img>, which can't load other files.
Layout is hand-placed: coordinates are icon centres on a 1200 x 740 canvas.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "docs" / "assets" / "aws-icons"
OUT = ROOT / "docs" / "assets" / "architecture.svg"

W, H = 1200, 740
FONT = "font-family=\"'Amazon Ember', Helvetica, Arial, sans-serif\""
INK = "#232F3E"
MUTED = "#545B64"
ARROW = "#545B64"


def _group(pattern: str, raw: str, name: str) -> str:
    match = re.search(pattern, raw, re.S)
    if match is None:
        raise ValueError(f"{name}.svg: no match for {pattern}")
    return match.group(1)


def icon(name: str, cx: float, cy: float, size: int = 48) -> str:
    raw = (ICONS / f"{name}.svg").read_text(encoding="utf-8")
    view_box = _group(r'viewBox="([^"]+)"', raw, name)
    inner = _group(r"<svg[^>]*>(.*)</svg>", raw, name)
    inner = re.sub(r"<title>.*?</title>", "", inner, flags=re.S)
    inner = re.sub(r'\s(id|xlink:href)="[^"]*"', "", inner)
    inner = re.sub(r"\n\s*", "", inner)
    x, y = cx - size / 2, cy - size / 2
    return f'<svg x="{x}" y="{y}" width="{size}" height="{size}" viewBox="{view_box}">{inner}</svg>'


def text(
    x: float,
    y: float,
    lines: list[str],
    anchor: str = "middle",
    size: int = 13,
    color: str = INK,
    bold_first: bool = True,
) -> str:
    out: list[str] = []
    for i, line in enumerate(lines):
        weight = ' font-weight="bold"' if (i == 0 and bold_first) else ""
        c = color if i == 0 else MUTED
        s = size if i == 0 else size - 1
        out.append(
            f'<text x="{x}" y="{y + i * 16}" text-anchor="{anchor}" font-size="{s}"'
            f'{weight} fill="{c}" {FONT}>{escape(line)}</text>'
        )
    return "".join(out)


def escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def node(
    name: str, cx: float, cy: float, lines: list[str], label: str = "below", size: int = 48
) -> str:
    svg = icon(name, cx, cy, size)
    if label == "below":
        svg += text(cx, cy + size / 2 + 16, lines)
    elif label == "right":
        svg += text(cx + size / 2 + 10, cy - 2, lines, anchor="start")
    return svg


def line(points: list[tuple[float, float]], dashed: bool = False, arrow: bool = True) -> str:
    d = "M" + " L".join(f"{x},{y}" for x, y in points)
    dash = ' stroke-dasharray="6,4"' if dashed else ""
    head = ' marker-end="url(#arrow)"' if arrow else ""
    return f'<path d="{d}" fill="none" stroke="{ARROW}" stroke-width="1.6"{dash}{head}/>'


def edge_label(x: float, y: float, s: str, anchor: str = "middle") -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="11" fill="{MUTED}" '
        f'font-style="italic" {FONT}>{escape(s)}</text>'
    )


def build() -> str:
    parts: list[str] = []

    # Groups: AWS Cloud and the Region.
    parts.append(
        f'<rect x="130" y="34" width="1055" height="672" fill="none" stroke="{INK}" '
        'stroke-width="1.5"/>'
    )
    parts.append(icon("group-aws-cloud", 146, 50, 32))
    parts.append(text(168, 55, ["AWS Cloud"], anchor="start"))
    parts.append(
        '<rect x="250" y="76" width="915" height="614" fill="none" stroke="#00A4A6" '
        'stroke-width="1.5" stroke-dasharray="6,4"/>'
    )
    parts.append(icon("group-region", 266, 92, 32))
    parts.append(
        text(
            288,
            97,
            ["Region us-east-2 · stack vehibot-${Env} (dev | prod)"],
            anchor="start",
            color="#00A4A6",
        )
    )

    # Outside the cloud: the people and their clients.
    parts.append(node("users", 80, 150, ["Telegram", "user"]))
    parts.append(node("client", 80, 380, ["Web chat", "(React, Vite)"]))

    # Channel tier.
    parts.append(node("api-gateway", 310, 265, ["API Gateway", "HTTP API, throttled"]))
    parts.append(node("lambda-function", 440, 150, ["webhook λ", "secret, dedupe"]))
    parts.append(node("lambda-function", 440, 265, ["health λ", "GET /health"], label="right"))
    parts.append(node("sqs-queue", 600, 150, ["SQS", "updates + DLQ"]))
    parts.append(node("lambda-function", 760, 150, ["motor λ", "engine"]))
    parts.append(node("lambda-function", 760, 380, ["webchat λ", "POST /chat"]))

    # Data and AI tier (labels on the right so arrows can come in from the left and below).
    parts.append(
        node(
            "bedrock",
            990,
            150,
            ["Amazon Bedrock", "Nova 2 Lite, Converse", "+ tool use"],
            label="right",
        )
    )
    parts.append(
        node("kms", 990, 265, ["AWS KMS", "field key, envelope", "AES-GCM"], label="right")
    )
    parts.append(
        node(
            "dynamodb",
            990,
            380,
            ["DynamoDB", "single table, GSI1 (DUE)", "on-demand"],
            label="right",
        )
    )

    # Web hosting and reminders (later stages: dashed outline).
    parts.append(
        '<rect x="262" y="452" width="253" height="226" rx="6" fill="none" stroke="#8C4FFF" '
        'stroke-width="1" stroke-dasharray="3,3"/>'
    )
    parts.append(
        '<rect x="142" y="452" width="96" height="92" rx="6" fill="none" stroke="#8C4FFF" '
        'stroke-width="1" stroke-dasharray="3,3"/>'
    )
    parts.append(node("cloudfront", 190, 492, ["CloudFront"]))
    parts.append(node("s3-bucket", 440, 492, ["S3", "static site"]))
    parts.append(node("eventbridge-scheduler", 310, 610, ["EventBridge", "Scheduler, daily"]))
    parts.append(node("lambda-function", 440, 610, ["reminders λ", "never decrypts"]))

    # Cross-cutting box.
    parts.append(
        '<rect x="565" y="452" width="590" height="95" rx="6" fill="#F2F3F3" stroke="#D5DBDB"/>'
    )
    parts.append(text(578, 470, ["Every function"], anchor="start", size=12))
    parts.append(
        node(
            "iam-role",
            600,
            510,
            ["IAM role", "per function,", "vehibot-boundary"],
            label="right",
            size=36,
        )
    )
    parts.append(
        node(
            "ssm-parameter-store",
            780,
            510,
            ["Parameter Store", "bot token,", "SecureString"],
            label="right",
            size=36,
        )
    )
    parts.append(
        node(
            "cloudwatch-logs",
            1000,
            510,
            ["CloudWatch Logs", "JSON, 7 days,", "no sensitive data"],
            label="right",
            size=36,
        )
    )

    # Edges: Telegram path.
    parts.append(line([(104, 150), (286, 250)]))
    parts.append(edge_label(200, 188, "update", anchor="start"))
    parts.append(line([(334, 252), (416, 160)]))
    parts.append(edge_label(352, 192, "/webhook", anchor="end"))
    parts.append(line([(334, 265), (414, 265)]))
    parts.append(line([(464, 150), (574, 150)]))
    parts.append(line([(624, 150), (734, 150)]))
    # Reply to the user: sendMessage over the Telegram Bot API.
    parts.append(line([(760, 124), (760, 16), (80, 16), (80, 124)], dashed=True))
    parts.append(edge_label(420, 12, "sendMessage (Telegram Bot API)"))

    # Web path.
    parts.append(line([(104, 372), (286, 280)]))
    parts.append(line([(334, 278), (736, 372)]))
    parts.append(edge_label(560, 320, "/chat/session, /chat"))
    parts.append(line([(104, 392), (166, 480)]))
    parts.append(edge_label(140, 436, "page", anchor="start"))
    parts.append(line([(214, 492), (414, 492)]))

    # Engine bus: motor and webchat run the same tool loop and use cases.
    parts.append(line([(784, 150), (880, 150)], arrow=False))
    parts.append(line([(784, 380), (880, 380)], arrow=False))
    parts.append(line([(880, 150), (880, 380)], arrow=False))
    for y in (150, 265, 380):
        parts.append(line([(880, y), (964, y)]))
    parts.append(
        f'<text x="872" y="265" text-anchor="middle" font-size="11" fill="{MUTED}" '
        'font-style="italic" '
        f'transform="rotate(-90 872 265)" {FONT}>tools → use cases</text>'
    )

    # Reminders path.
    parts.append(line([(334, 610), (414, 610)]))
    parts.append(line([(464, 610), (940, 610), (940, 425), (990, 425), (990, 406)]))
    parts.append(edge_label(700, 604, "query GSI1 (due in 15 days), sendMessage"))

    # Legend.
    parts.append(
        '<rect x="160" y="716" width="14" height="10" fill="none" stroke="#8C4FFF" '
        'stroke-dasharray="3,3"/>'
    )
    parts.append(
        edge_label(
            180,
            725,
            "Planned: web hosting (Stage 5), daily scheduler and reminders (Stage 4)",
            anchor="start",
        )
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-labelledby="t d">'
        '<title id="t">VehiBot architecture on AWS</title>'
        '<desc id="d">Telegram and the web chat reach API Gateway; the webhook function queues '
        "updates in SQS for the motor function; motor and webchat call Bedrock tools that run use "
        "cases over DynamoDB and KMS; EventBridge Scheduler runs the reminders function "
        "daily.</desc>"
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        'markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{ARROW}"/></marker></defs>'
        f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>' + "".join(parts) + "</svg>\n"
    )


def main() -> None:
    svg = build()
    OUT.write_text(svg, encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {OUT.relative_to(ROOT)} ({len(svg)} bytes)\n")


if __name__ == "__main__":
    main()
