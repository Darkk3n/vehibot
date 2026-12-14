"""Generate VehiBot's brand SVGs: logos, icons and the web chat favicon.

Run from the repo root: `uv run python docs/brand/gen.py`. It rewrites docs/brand/logos,
docs/brand/icons and web/public/favicon.svg. No dependencies beyond the standard library.
"""

import math
from pathlib import Path

HERE = Path(__file__).parent
FAVICON = HERE.parent.parent / "web" / "public" / "favicon.svg"

PINE, PINE_D, ON_D = "#1f6f5c", "#5fbfa4", "#0d1f1a"
AMBER, INK, INK_D, WHITE, BG = "#f2a93b", "#1d1d1b", "#ecebe6", "#ffffff", "#f6f5f2"

# The mark, on a 64 grid: the dashboard that talks.
# A chat bubble (corner radius 14 = radius-md) is the bot, on any channel. Inside, a gauge:
# everything the car reports about itself. Its scale is three segments, like the three "typing"
# dots; the last one is amber (`signal`), the zone where something falls due, and the needle
# points just short of it.
BUBBLE = (
    "M20 8H44A14 14 0 0 1 58 22V34A14 14 0 0 1 44 48H24L13 57.5V47.2"
    "A14 14 0 0 1 6 34V22A14 14 0 0 1 20 8Z"
)
SEGMENTS = [(160, 212), (236, 304), (328, 380)]


def _arc(r: float, a0: float, a1: float, cx: float = 32, cy: float = 33) -> str:
    def pt(a: float) -> str:
        x = cx + r * math.cos(math.radians(a))
        y = cy + r * math.sin(math.radians(a))
        return f"{x:.2f} {y:.2f}"

    return f"M{pt(a0)}A{r} {r} 0 0 1 {pt(a1)}"


def mark(body: str, gauge: str, due: str, casing: str | None = None) -> str:
    """body: bubble; gauge: scale and needle; due: last segment, outlined by casing if given."""
    a, b, c = (_arc(15, *s) for s in SEGMENTS)
    if casing:
        due_seg = (
            f'<path d="{c}" stroke="{casing}" stroke-width="5.5"/>'
            f'<path d="{c}" stroke="{due}" stroke-width="2.75"/>'
        )
    else:
        due_seg = f'<path d="{c}" stroke="{due}" stroke-width="5"/>'
    return (
        f'<path d="{BUBBLE}" fill="{body}"/>'
        f'<g fill="none" stroke-linecap="round">'
        f'<path d="{a}" stroke="{gauge}" stroke-width="5"/>'
        f'<path d="{b}" stroke="{gauge}" stroke-width="5"/>{due_seg}'
        f'<path d="M32 33 41.5 23.5" stroke="{gauge}" stroke-width="4.5"/></g>'
        f'<circle cx="32" cy="33" r="4.5" fill="{gauge}"/>'
    )


def svg(w: int, h: int, body: str, title: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-label="{title}"><title>{title}</title>'
        f"{body}</svg>\n"
    )


DISPLAY = "'Segoe UI Variable Display','Segoe UI',system-ui,-apple-system,sans-serif"
MONO = "ui-monospace,Cascadia Code,Menlo,Consolas,monospace"


def wordmark(x: int, ink: str, accent: str) -> str:
    return (
        f'<text x="{x}" y="45" font-family="{DISPLAY}" font-size="38" font-weight="700" '
        f'letter-spacing="-0.8"><tspan fill="{ink}">Vehi</tspan>'
        f'<tspan fill="{accent}">Bot</tspan></text>'
    )


LOGOS = {
    "vehibot-mark.svg": svg(64, 64, mark(PINE, WHITE, AMBER), "VehiBot"),
    "vehibot-mark-dark.svg": svg(64, 64, mark(PINE_D, ON_D, AMBER, ON_D), "VehiBot"),
    "vehibot-mark-mono-ink.svg": svg(64, 64, mark(INK, WHITE, WHITE), "VehiBot"),
    "vehibot-mark-mono-white.svg": svg(64, 64, mark(WHITE, INK, INK), "VehiBot"),
    "vehibot-logo.svg": svg(236, 64, mark(PINE, WHITE, AMBER) + wordmark(76, INK, PINE), "VehiBot"),
    "vehibot-logo-dark.svg": svg(
        236, 64, mark(PINE_D, ON_D, AMBER, ON_D) + wordmark(76, INK_D, PINE_D), "VehiBot"
    ),
    # Bot profile picture. Channels crop it to a circle; the bubble stays inside it.
    "vehibot-avatar.svg": svg(
        512,
        512,
        f'<rect width="512" height="512" fill="{PINE}"/>'
        f'<g transform="translate(64 56) scale(6)">{mark(WHITE, PINE, AMBER, PINE)}</g>',
        "VehiBot",
    ),
    # Dev test bot: the same avatar, mark raised, with an ink band reading DEV.
    "vehibot-avatar-dev.svg": svg(
        512,
        512,
        f'<rect width="512" height="512" fill="{PINE}"/>'
        f'<g transform="translate(90 34) scale(5.2)">{mark(WHITE, PINE, AMBER, PINE)}</g>'
        f'<rect y="372" width="512" height="140" fill="{INK}"/>'
        f'<text x="256" y="466" text-anchor="middle" font-family="{MONO}" font-size="88" '
        f'font-weight="700" letter-spacing="10" fill="{BG}">DEV</text>',
        "VehiBot DEV",
    ),
}

# The web chat favicon: the light mark, switching to the dark one when the browser is dark.
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    "<style>.d{display:none}@media (prefers-color-scheme:dark){.l{display:none}.d{display:inline}}"
    "</style>"
    f'<g class="l">{mark(PINE, WHITE, AMBER)}</g>'
    f'<g class="d">{mark(PINE_D, ON_D, AMBER, ON_D)}</g></svg>\n'
)

# Outline icons: 24px grid, 1.75 stroke, round caps and joins, no fill.
ICON_PATHS = {
    "vehicle": (
        '<path d="M4 11 6 6.6A1.6 1.6 0 0 1 7.5 5.5h9a1.6 1.6 0 0 1 1.5 1.1L20 11"/>'
        '<rect x="3" y="11" width="18" height="6.5" rx="1.5"/><path d="M6 17.5V20M18 17.5V20"/>'
        '<circle cx="7" cy="14.25" r="1"/><circle cx="17" cy="14.25" r="1"/>'
    ),
    "insurance-policy": (
        '<path d="M12 3l7 2.6v5.6c0 4.4-3 7.8-7 9.8-4-2-7-5.4-7-9.8V5.6z"/>'
        '<path d="M9 12l2.2 2.2L15.5 10"/>'
    ),
    "registration-card": (
        '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="11" r="2"/>'
        '<path d="M5.5 16c.5-1.3 1.6-2 3-2s2.5.7 3 2M14 10h4.5M14 13h3.5"/>'
    ),
    "service-event": (
        '<path d="M14.7 6.3a4 4 0 0 0-5.3 5.2L4 17v3h3l5.4-5.4a4 4 0 0 0 5.3-5.3'
        'l-2.4 2.4-2.6-.5-.5-2.6z"/>'
    ),
    "maintenance-plan": (
        '<rect x="3" y="5" width="18" height="16" rx="2"/>'
        '<path d="M3 10h18M8 3v4M16 3v4M9 15.5l2 2 4-4"/>'
    ),
    "reminder": '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 21h4"/>',
    "odometer": (
        '<path d="M5.6 17.4a8 8 0 1 1 12.8 0"/><path d="M12 13l3.5-3.5"/>'
        '<circle cx="12" cy="13" r="1.2"/>'
    ),
    "history": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "chat": (
        '<path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8l-4 3.5V17H5a2 2 0 0 1-2-2V6'
        'a2 2 0 0 1 2-2z"/><path d="M7.5 9h9M7.5 12.5h6"/>'
    ),
    "owner": '<circle cx="12" cy="8" r="4"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
    "encrypted": (
        '<rect x="5" y="10" width="14" height="11" rx="2"/>'
        '<path d="M8 10V7.5a4 4 0 0 1 8 0V10M12 14.5V17"/>'
    ),
    "channel": '<path d="M9 3v4M15 3v4M6.5 7h11v3.5a5.5 5.5 0 0 1-11 0zM12 16v5"/>',
    "web-chat": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M3 8.5h18M6 6.25h.01M8.5 6.25h.01"/>'
    ),
    "input-voice": (
        '<rect x="9" y="3" width="6" height="11" rx="3"/>'
        '<path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M9 21h6"/>'
    ),
    "input-photo": (
        '<path d="M4 8h3l1.8-2.5h6.4L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9'
        'a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>'
    ),
    "input-document": (
        '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>'
        '<path d="M14 3v5h5M8.5 13h7M8.5 16.5h5"/>'
    ),
}


def icon(body: str, name: str, color: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.75" stroke-linecap="round" '
        f'stroke-linejoin="round" role="img" aria-label="{name}"><title>{name}</title>'
        f"{body}</svg>\n"
    )


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    for name, text in LOGOS.items():
        write(HERE / "logos" / name, text)
    for name, body in ICON_PATHS.items():
        write(HERE / "icons" / f"{name}.svg", icon(body, name, INK))
        write(HERE / "icons" / "dark" / f"{name}.svg", icon(body, name, INK_D))
    write(FAVICON, FAVICON_SVG)


if __name__ == "__main__":
    main()
