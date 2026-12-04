# SIELENT Browser

SIELENT is a local Windows workspace for browser personas. Each persona uses a separate Chrome data directory. Chrome stores the persona's tabs, navigation history, cookies, and sign-ins. A separate local dashboard stores its wiki, strategy, drafts, assets, metrics, and tasks.

## Install or run portably

Download and extract the Windows bundle from the [project releases](https://github.com/vldsam95/sielent-browser-orbit/releases). Launch `SielentBrowser.exe` from the extracted folder, or run `install.ps1` to install for the current Windows user. The installed shortcuts are **SIELENT BROWSER** and **SIELENT - Google**. The portable build only needs the entire extracted folder and a locally installed stable Chrome or Edge.

In Workspaces, select a persona or create one. Use the sidebar or colored tab bar to select its tabs. Chrome restores each persona's tabs when reopened. You can drag the colored tabs to reorder them and middle-click to close one. Duplicate or changing titles can make the custom tab order differ after a cold restart. Each profile still restores through Chrome.

From the sidebar or colored tab bar, use **Ctrl+T** for a new tab, **Ctrl+W** to close the selected tab, **Ctrl+Tab** to switch tabs, **Ctrl+F** for sidebar search, and **F1** for help. In Chrome, **Ctrl+L** focuses the address bar.

## Manual and agent modes

Workspaces opens new persona sessions in manual mode. The optional **Google in a standard window** command uses the same profile in a standalone browser window. Services control their own sign-in prompts and session expiry.

Use the CLI to open an explicit agent-controlled session. Save your work and close the persona before changing modes.

```powershell
$sielent = Join-Path $env:LOCALAPPDATA 'Programs\SielentBrowser-1.3.0\sielent.exe'
& $sielent doctor
$id = (& $sielent persona create --name 'Demo persona' | ConvertFrom-Json).id
& $sielent browser launch --persona $id --control true
& $sielent tab list --persona $id
& $sielent state --persona $id
```

`sielent browser windows` returns native Windows handles for computer-use clients. Use `sielent tab --help` for navigation, snapshots, text input, key presses, and screenshots. The agent session exposes DevTools on the local machine. Treat access to that session as access to the persona.

The MCP server is `sielent.exe mcp` over stdio. A local client can call `tools/list` to inspect available actions. To work on a shared queue, claim a task, record external results in its notes or activity log, and mark it complete with its lease. Closing a persona releases its browser process. The local HTTP dashboard uses a bearer token and binds to loopback. Its configuration is in `desktop.json` while running.

## Build from source on Windows x64

Install 64-bit [Python 3.12](https://www.python.org/downloads/), with Tcl/Tk, and .NET Framework 4.x with the C# compiler. Chrome or Edge is required to use the application and run browser integration tests.

```powershell
cd browser
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements-build.txt
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\build.ps1 -Python .\.venv\Scripts\python.exe
```

The build compiles the Windows tab helper and produces `dist/SielentBrowser/` and `dist/SIELENT-BROWSER-windows-x64.zip`. Run `dist/SielentBrowser/install.ps1` to install the built package for the current user. For portable use, keep the package together and launch `SielentBrowser.exe`.

To test or run the source directly:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m sielent workbench
```

Set `SIELENT_TEST_CHROMIUM=1` to enable the disposable Chromium test. Set `SIELENT_TEST_WINDOW=1` to enable the Windows desktop tests. The desktop tests temporarily interact with disposable windows on the active Windows desktop.

## Data and backups

The default Windows data directory is `%LOCALAPPDATA%\SielentBrowser`. The app's records are in `workspace.sqlite3`. Browser state is in `profiles\<id>`. Use `--data-dir PATH` before a command or set `SIELENT_DATA_DIR` for a separate workspace.

Close all windows before taking a private backup of the data directory. Use the backup with the same Windows user and computer where possible. Chrome may require sign-in again after a move because stored credentials depend on platform encryption. The Git repository is enough to rebuild the application and start a clean workspace.
