import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__
from .browser import BrowserError
from .core import ACTIONS, INTEGERS, NUMBERS, Workspace
from .store import Invalid


def default_root():
    specified = os.environ.get("SIELENT_DATA_DIR")
    if specified:
        return Path(specified)
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"])/"SielentBrowser"
    return Path(os.environ.get("XDG_DATA_HOME",Path.home()/".local"/"share"))/"sielent-browser"


def boolean(value):
    if value.lower() in ("1","true","yes"):
        return True
    if value.lower() in ("0","false","no"):
        return False
    raise argparse.ArgumentTypeError("use true or false")


def parser():
    cli = argparse.ArgumentParser(prog="sielent",description="SIELENT BROWSER · local persona workspace")
    cli.add_argument("--version",action="version",version=__version__)
    cli.add_argument("--data-dir",type=Path,default=default_root(),help="workspace and profiles directory")
    subs = cli.add_subparsers(dest="command")
    for name,description in [("google","Open human-operated Google Search or sign-in"),("workbench","Open the single-window browser"),("dashboard","Open the desktop dashboard"),("sidebar","Open the identity and tab switcher"),
                             ("serve","Serve the dashboard on loopback until Ctrl+C"),("mcp","Serve MCP over stdio"),
                             ("doctor","Show engine version and workspace paths"),("state","Read portfolio or persona state"),
                             ("action","Read one action object as UTF-8 JSON from stdin")]:
        sub = subs.add_parser(name,help=description)
        if name in ("state","google"):
            sub.add_argument("--persona","--persona-id",dest="persona_id")
    groups = {}
    for action,(description,fields) in ACTIONS.items():
        group,verb = action.split(".")
        if group not in groups:
            groups[group] = subs.add_parser(group).add_subparsers(dest="verb",required=True)
        sub = groups[group].add_parser(verb.replace("_","-"),help=description,description=description)
        sub.set_defaults(operation=action)
        for raw in fields.split():
            key = raw.lstrip("+")
            aliases = ["--"+key.replace("_","-")]
            if key == "persona_id":
                aliases.append("--persona")
            elif key == "tab_id":
                aliases.append("--tab")
            kind = boolean if key == "control" else int if key in INTEGERS else float if key in NUMBERS else str
            sub.add_argument(*aliases,type=kind,dest=key,required=raw.startswith("+"),default=argparse.SUPPRESS)
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        app = Workspace(args.data_dir)
        command = args.command or ("workbench" if os.name == "nt" else "dashboard")
        if command == "google":
            from .google_window import run
            run(app,args.persona_id)
            return 0
        if command in ("workbench","sidebar") and os.name == "nt":
            from .workbench import run_workbench
            run_workbench(app)
            return 0
        if command in ("dashboard","serve"):
            from .server import serve
            serve(app,command=="dashboard")
            return 0
        if command == "sidebar":
            from .sidebar import run_sidebar
            run_sidebar(app)
            return 0
        if command == "mcp":
            from .mcp import run_mcp
            run_mcp(app)
            return 0
        if command == "state":
            result = app.state(args.persona_id)
        elif command == "doctor":
            result = {"version":__version__,"engine":app.browser.engine(),"data_dir":str(app.root),
                      "workspace":str(app.db.path),"profiles":str(app.root/"profiles"),
                      "persona_count":len(app.db.state()),"api_descriptor":str(app.root/"desktop.json")}
        elif command == "action":
            result = app.act(json.load(sys.stdin.buffer))
        else:
            data = vars(args).copy()
            for key in ("command","verb","data_dir","operation"):
                data.pop(key,None)
            result = app.act({"action":args.operation,**data})
        if sys.stdout is not None:
            # Windows PowerShell and MCP clients can both consume UTF-8 JSON.
            sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,indent=2)+"\n").encode("utf-8"))
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError,Invalid,BrowserError,ValueError) as exc:
        message = str(exc)
        if sys.stderr:
            print(json.dumps({"error":message},ensure_ascii=True),file=sys.stderr)
        elif os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,message,"SIELENT BROWSER",0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
