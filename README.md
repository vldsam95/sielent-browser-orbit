# SIELENT Browser & ORBIT HQ

A local Windows browser workspace for isolated personas, paired with a self-hosted editorial system for persona context, drafts, tasks, and activity.

| Component | What it does | Start here |
| --- | --- | --- |
| **SIELENT Browser** | Separate Chrome profiles, persistent sessions, a unified tab bar, and local CLI, MCP, and desktop controls | [Download for Windows](https://github.com/vldsam95/sielent-browser-orbit/releases/latest) · [Build and use the browser](browser/README.md) |
| **ORBIT HQ** | Manage personas, assets, assignments, knowledge, and approval workflows in a self-hosted FastAPI and PostgreSQL application | [Set up ORBIT](docs/ADR-orbit-v2.md) · [Agent access](docs/agents.md) |
| **Persona linking** | Pair an ORBIT persona with one local SIELENT profile and open it from the correct browser session | [Link and open a persona](#link-a-browser-persona-to-orbit) |

## Install SIELENT Browser

1. Install current stable [Google Chrome](https://www.google.com/chrome/) on Windows x64.
2. Download the Windows ZIP and SHA-256 file from [Releases](https://github.com/vldsam95/sielent-browser-orbit/releases/latest). Compare the hash with `Get-FileHash .\SIELENT-BROWSER-windows-x64.zip -Algorithm SHA256`.
3. Extract the entire ZIP. Launch `SielentBrowser.exe` as a portable app, or run `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1` from the extracted `SielentBrowser` folder to install it for the current user.
4. Create a persona in Workspaces and sign in to the services it uses. Browser profiles and session data are created locally.

The browser works independently of ORBIT. The Windows download contains the workspace application, CLI, and runtime. It uses the locally installed Chrome engine, which receives updates through Chrome's own updater.

## Link a browser persona to ORBIT

1. In SIELENT, create a dedicated persona. Run the CLI command below and copy its `id`.
2. In ORBIT HQ, open the matching persona's settings and choose **Bind SIELENT by ID**. Paste the ID and save.
3. Open that persona in SIELENT using the Windows command shown in ORBIT. Issue a one-time enrollment code in HQ and redeem it from the persona page in SIELENT. This keeps the owner's ORBIT session separate from the persona's session.

```powershell
$sielent = Join-Path $env:LOCALAPPDATA 'Programs\SielentBrowser-1.3.0\sielent.exe'
& $sielent persona list
```

For a portable installation, point `$sielent` to the extracted `sielent.exe`. The server records the binding. It cannot read the local Chrome profile. [Setup and existing database notes](docs/ADR-orbit-v2.md#browser-persona-binding).

## Repository layout

- `browser/` contains the complete SIELENT application source, Windows installer and build scripts, native tab helper, fonts, and tests.
- `social/` contains the ORBIT application, web interfaces, SQL schema, worker, and agent endpoints.
- `deploy/`, `scripts/`, and `docs/` contain deployment templates, operator commands, and documentation.
- `tests/` contains ORBIT tests. Browser tests are under `browser/tests/`.

The SIELENT desktop and ORBIT HQ default to English. Both web dashboards that support language switching retain Hebrew. ORBIT's older Studio screens retain Hebrew.

## Licenses

The original project code is MIT licensed. The bundled fonts, icons, runtime components, and their license notices are documented separately. [ORBIT license](LICENSE) · [SIELENT license](browser/LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
