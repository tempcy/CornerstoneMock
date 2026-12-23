# AGENTS.md

## Cursor Cloud specific instructions

### Project Overview

Cornerstone Remote Control is a Python suite for remotely controlling LECO Cornerstone scientific instruments. Current release versions: Mock / CLI / Bridge / Web **1.3.2**, Agent **0.4.10**.

- **`CornerstoneCLI/`** — Protocol + TCP/HTTP communication core (`cornerstone-cli`, Python 3.14+)
- **`CornerstoneBridge/`** — TCP gateway + REST API + COMPAC result forwarding + software-update receive (`cornerstone-bridge`, Python 3.14+)
- **`CornerstoneWeb/`** — Static SPA + `/api/*` reverse proxy (`cornerstone-web`, Python 3.14+)
- **`CornerstoneQueue/`** — WinUI 3 sample-queue overlay
- **`CornerstoneAgent/`** — Edge gateway, timeseries, rules, ops UI, instrument package push (`cornerstone-agent`, Python 3.11+)
- **`installer/`** / **`installer-agent/`** — Separate Windows installers for Mock and Agent

### Running the Application

One-command dev startup (Bridge + Web in one process):

```bash
cd CornerstoneWeb
python3 -m cornerstone_web.dev_web
```

Requires Bridge and Web config in CWD (copy from the `*.example.toml` files). The `upstream_host`/`upstream_port` point to a real Cornerstone instrument; without one, the Bridge will log a connection failure but still serve the Web UI and REST API.

Key ports (defaults):
- Web UI: `http://127.0.0.1:8080/`
- Bridge REST API: `http://127.0.0.1:8081/`
- TCP Gateway: `0.0.0.0:54321`
- Agent orchestrator: `http://127.0.0.1:8090/`

### Lint / Test

No lint tooling (flake8, ruff, mypy, etc.) is configured in this repo. There are package tests under `CornerstoneBridge/tests` and `CornerstoneAgent/tests`. Basic validation: `python3 -m py_compile <file>` for syntax, `python3 -c "import cornerstone_cli; import cornerstone_bridge; import cornerstone_web"` for import checks.

### Important Caveats

- Use `python3` not `python` (the system may not have an unversioned `python` symlink).
- Scripts are installed to `~/.local/bin`; ensure `PATH` includes it.
- The upstream instrument connection will always fail in Cloud Agent environments (no real instrument). This is normal — the web UI and API still function, just API calls that require instrument data will return errors.
- Config file resolution: env var `CORNERSTONE_WEB_CONFIG` / `CORNERSTONE_BRIDGE_CONFIG` > CWD config > example file fallback.
- Project report documents, closing materials, and local host ledgers stay on this machine and are gitignored.
