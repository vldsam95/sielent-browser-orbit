# Agent access

ORBIT supports persona-scoped and workspace-level credentials. Create a grant inside the relevant deployment and keep it in your local secret store. Use the authorization required for the task and the narrowest suitable persona scope. In the SIELENT app, website automation uses an explicit controlled local session. The browser and the ORBIT worker have independent permissions.

## ORBIT HQ CLI

```bash
export ORBIT_ORIGIN=https://orbit.example.com
# Supply ORBIT_AGENT_KEY from your local credential manager before running the CLI.
python scripts/orbit.py brief
python scripts/orbit.py persona 1
```

The Windows wrapper reads a local `coordinator.dpapi` next to the script. To use the wrapper, store the key using Windows PowerShell's user-scoped DPAPI and set `ORBIT_ORIGIN` to the registered HTTPS origin.

```powershell
$env:ORBIT_ORIGIN = 'https://orbit.example.com'
Read-Host -AsSecureString 'ORBIT coordinator key' |
  ConvertFrom-SecureString | Set-Content -LiteralPath .\scripts\coordinator.dpapi
.\scripts\orbit.ps1 brief
.\scripts\open-workspace.ps1 -Persona 1
```

Keep this file private. For a portable SIELENT build, pass `-BrowserCli` to the workspace opener. Open system-wide HQ in the owner's ordinary browser profile and use a different SIELENT persona for scoped enrollment.

## MCP and work continuity

ORBIT mounts MCP at `/mcp`. Configure a client for your deployment's HTTPS endpoint and the grant issued by that deployment. Discover operations through the tool list. Read the persona context and wiki before writing, claim the assignment, and record completion against that claim. An unknown provider outcome needs reconciliation based on evidence before resubmission.

SIELENT exposes a separate local MCP server through `sielent.exe mcp`. [SIELENT setup](../browser/README.md#manual-and-agent-modes) · [Work coordination](ORBIT-AGENT-OS-HANDOFF.md)
