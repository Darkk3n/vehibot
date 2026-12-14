# VehiBot brand assets

The files VehiBot needs outside the code: logos, the bot's profile pictures, the outline icons and the web chat favicon. The full brand book (palette, type, components, usage rules) lives in the VehiBot design system on claude.ai; ask Francisco for access.

## The mark: the dashboard that talks

A chat bubble with a gauge inside. The bubble is the bot, on whatever channel you use; the gauge is everything the car reports about itself. The scale has three segments, like the three "typing" dots, and the last one is amber (`signal`): the zone where something falls due. The needle points just short of it. No face, no mascot.

| File | Use |
|---|---|
| `logos/vehibot-mark.svg` | Mark on light grounds |
| `logos/vehibot-mark-dark.svg` | Mark on dark grounds (amber cased in dark, since amber on mint is 1.1:1) |
| `logos/vehibot-mark-mono-ink.svg`, `-mono-white.svg` | Single-colour uses |
| `logos/vehibot-logo.svg`, `-logo-dark.svg` | Mark + wordmark. The wordmark is live text; outline it before print |
| `logos/vehibot-avatar.svg` | Profile picture of the prod bot, safe for a circular crop |
| `logos/vehibot-avatar-dev.svg` | Profile picture of the dev test bot ("VehiBot DEV") |
| `telegram/*.png` | The two avatars at 512 × 512 for Telegram (BotFather `/setuserpic`) |
| `icons/*.svg`, `icons/dark/*.svg` | Outline icons, 24px grid, 1.75 stroke, in light and dark `ink` |
| `../../web/public/favicon.svg`, `apple-touch-icon.png` | Web chat favicon (follows the browser's light or dark mode) and its PNG fallback for iOS and older Safari. `favicon.svg` is also the mark in the web chat header |

Rules: don't recolour, rotate, mirror (the tail stays bottom-left), outline or add shadows; don't put the mark on amber. Telegram and WhatsApp logos are other companies' marks: use only their official files, never redrawn.

## Regenerating

`gen.py` draws every SVG above from code (standard library only):

```
uv run python docs/brand/gen.py
```

The Telegram PNGs are not made by `gen.py`. After any change to the mark, re-export them by hand from the avatar SVGs with headless Edge or Chrome (see `docs/prerequisites.md`), from the repo root:

```
msedge --headless --hide-scrollbars --window-size=512,512 --screenshot="$PWD/docs/brand/telegram/vehibot-avatar-512.png" "file:///$PWD/docs/brand/logos/vehibot-avatar.svg"
msedge --headless --hide-scrollbars --window-size=512,512 --screenshot="$PWD/docs/brand/telegram/vehibot-avatar-dev-512.png" "file:///$PWD/docs/brand/logos/vehibot-avatar-dev.svg"
```

Run these in PowerShell, where `$PWD` is a Windows path. `msedge` is not on `PATH` by default: call `& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"`. On macOS/Linux use `google-chrome` with the same flags.

`web/public/apple-touch-icon.png` is a copy of `vehibot-avatar-512.png`; copy it again too.

After changing the mark, update the design system too, so the two stay the same.
