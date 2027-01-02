# Табла — Home Assistant app

Home Assistant app (add-on) that maps the owner's main electrical panel: terminal rails, breakers, ESP relay boards and network ports, with live HA states and editing.

## State (27 Dec 2026, v0.1.1)
- `tabla/app/server.py`: stdlib Python HTTP server on 8099 (ingress), openpyxl for Excel. Data in `/data/tabla.json`, change log `/data/history.jsonl`.
- `tabla/app/index.html`: single-page UI, vanilla JS, relative `api/...` URLs (ingress prefix).
- API: GET `data`, `states`, `entities`, `history`, `export`; POST `core`, `device`, `toggle`, `import` (raw xlsx body).
- Live states via Supervisor (`SUPERVISOR_TOKEN`, `http://supervisor/core/api`), polled every 3 s; toggle for light/switch/input_boolean/fan.
- The repo holds **no wiring data**. The app starts empty; the owner loads their schedule with Import (`Tabla import.xlsx`, sheets `Cores` + `Devices`). Never commit schedule data.
- Arch: amd64, aarch64. Base image `ghcr.io/home-assistant/{arch}-base-python:3.12-alpine3.20` (not yet verified on the real host).

## Open steps (owner was mid-way)
1. Repo still **private** → HA can't fetch it. Make public (`gh repo edit --visibility public --accept-visibility-change-consequences`).
2. Create release `v0.1.1` (`gh release create v0.1.1`) → `.github/workflows/release.yml` builds and pushes `ghcr.io/kirko-art/{arch}-addon-tabla:{version}`.
3. Make both GHCR packages public.
4. Then release 0.1.2 adding `image: ghcr.io/kirko-art/{arch}-addon-tabla` to `tabla/config.yaml`, so HA pulls prebuilt images.
5. Install in HA, Import the Excel, check app logs.
6. Next feature work: suggest HA entity per terminal from ESPHome entities (owner confirms), breaker/network details when owner sends photos, trace mode (button → lights).

## Releasing
Bump `version` in `tabla/config.yaml`, add to `tabla/CHANGELOG.md`, push, create GitHub release `v<version>`.

## Owner preferences
Brief, direct answers. Show a mockup before building any visual change. Everything the app shows is in English (since 0.1.40); Macedonian input is still understood, and stored type keys (кутија, светилка…) stay as they are.
