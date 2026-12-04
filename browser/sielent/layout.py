"""Match native restored tabs to workspace positions without storing account URLs."""
from collections import defaultdict,deque
from hashlib import sha256
import json


def fingerprint(url):
    return sha256(url.encode("utf-8")).hexdigest()


def tab_fingerprint(tab):
    # Chrome keeps native URLs and history in its profile. Windows tab controls
    # expose a title, not a URL. The digest only restores SIELENT's ordering.
    return fingerprint("native-title:"+tab["title"]) if tab.get("native") else fingerprint(tab["url"])


def load_layout(path):
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        if value["version"]==1 and isinstance(value["tabs"],list) and isinstance(value["windows"],list):
            if all(isinstance(w,dict) and isinstance(w.get("id"),str) for w in value["windows"]) and all(
                isinstance(t,dict) and all(isinstance(t.get(k),str) for k in ("persona","id","url")) for t in value["tabs"]):
                return value
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return {"version":1,"windows":[],"tabs":[],"active":None}


def match(records, people):
    actual={(pid,t["id"]):t for pid,p in people.items() for t in p["tabs"]}
    by_url=defaultdict(deque)
    reserved={(r["persona"],r["id"]) for r in records} & actual.keys()
    for key,t in actual.items():
        if key not in reserved:
            by_url[key[0],tab_fingerprint(t)].append(key)
    result={}
    for r in records:
        original=(r["persona"],r["id"])
        candidates=by_url[r["persona"],r["url"]]
        if original in reserved:
            result[original]=original
        elif candidates:
            result[original]=candidates.popleft()
    return result
