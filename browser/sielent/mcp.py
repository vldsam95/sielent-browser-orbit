"""Local MCP server over UTF-8 newline-delimited JSON-RPC."""
import json
import sys

from . import __version__
from .core import ACTIONS, INTEGERS, NUMBERS


def catalog():
    definitions = {"workspace_state": ("Read the portfolio or one persona, including tabs, pending tasks and handoff", "persona_id")}
    definitions.update({name.replace(".","_"):spec for name,spec in ACTIONS.items()})
    tools = []
    for name,(description,fields) in definitions.items():
        properties,required = {},[]
        for item in fields.split():
            key = item.lstrip("+")
            kind = "string"
            if key == "control":
                kind = "boolean"
            elif key in INTEGERS:
                kind = "integer"
            elif key in NUMBERS:
                kind = "number"
            properties[key] = {"type":kind}
            if item.startswith("+"):
                required.append(key)
        tools.append({"name":name,"description":description,"inputSchema":{
            "type":"object","properties":properties,"required":required,"additionalProperties":False}})
    return tools


VERSIONS = ("2025-11-25","2025-06-18","2025-03-26","2024-11-05")


def handle(app, request):
    if not isinstance(request,dict) or request.get("jsonrpc")!="2.0" or not isinstance(request.get("method"),str):
        return {"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Invalid request"}}
    method = request["method"]
    if "id" not in request:
        return None
    reply = {"jsonrpc":"2.0","id":request["id"]}
    params = request.get("params",{})
    if not isinstance(params,dict):
        return {**reply,"error":{"code":-32602,"message":"Invalid parameters"}}
    if method == "initialize":
        requested = params.get("protocolVersion")
        result = {"protocolVersion":requested if requested in VERSIONS else VERSIONS[0],
                  "capabilities":{"tools":{"listChanged":False}},
                  "serverInfo":{"name":"sielent-browser","version":__version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools":catalog()}
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments",{})
        existing = {action.replace(".","_"):action for action in ACTIONS}
        if not isinstance(args,dict) or not isinstance(name,str) or (name not in existing and name != "workspace_state"):
            return {**reply,"error":{"code":-32602,"message":"Unknown tool or invalid arguments"}}
        try:
            if name == "workspace_state":
                value = app.state(args.get("persona_id"))
            else:
                value = app.act({**args,"action":existing[name]})
            result = {"content":[{"type":"text","text":json.dumps(value,ensure_ascii=False)}]}
        except Exception as exc:
            result = {"isError":True,"content":[{"type":"text","text":str(exc)}]}
    else:
        return {**reply,"error":{"code":-32601,"message":"Method not found"}}
    return {**reply,"result":result}


def run_mcp(app):
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            reply = handle(app,json.loads(line))
        except (ValueError,UnicodeError):
            reply = {"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"Parse error"}}
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply,ensure_ascii=False).encode("utf-8")+b"\n")
            sys.stdout.buffer.flush()
