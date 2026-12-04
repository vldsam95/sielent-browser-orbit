import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sielent.core import Workspace
from sielent.mcp import handle
from sielent.server import Handler, Server
from sielent.store import Invalid


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Workspace(self.root)
        self.pid = self.app.act({"action":"persona.create","name":"בדיקה"})["id"]

    def act(self,action,**kw):
        return self.app.act({"action":action,"persona_id":self.pid,**kw})

    def test_scoped_assets_and_restart(self):
        link = self.act("asset.add",label="Blog",url="https://example.org/")["id"]
        second = self.app.act({"action":"persona.create","name":"Another"})["id"]
        with self.assertRaises(Invalid):
            self.act("asset.remove",persona_id=second,id=link)
        self.act("persona.update",handoff="Review post")
        self.act("metric.add",label="Readers",value=15)
        d = self.act("draft.add",title="Next week",body="First draft")["id"]
        self.act("draft.update",id=d,status="ready")
        p = Workspace(self.root).state(self.pid)["personas"][0]
        self.assertEqual((p["handoff"],p["assets"][0]["id"],p["drafts"][0]["status"],p["metrics"][0]["value"]),
                         ("Review post",link,"ready",15))
        self.assertFalse((self.root/"profiles").exists())

    def test_concurrent_claim_and_expiry(self):
        self.act("task.add",title="Future",due_at="2100-01-03T11:01:00+02:00")
        task = self.act("task.add",title="Due")
        def take(i):
            return self.act("task.claim",owner="Agent "+str(i))
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = [r for r in pool.map(take,range(8)) if r]
        self.assertEqual([c["id"] for c in claims],[task["id"]])
        self.assertNotIn("lease",self.app.state(self.pid)["personas"][0]["tasks"][0])
        self.act("task.renew",id=task["id"],lease=claims[0]["lease"],minutes=45)
        with self.assertRaises(Invalid):
            self.act("task.update",id=task["id"],status="done")
        with self.app.db.connection(True) as db:
            db.execute("UPDATE tasks SET lease_until='2020-01-01' WHERE id=?",(task["id"],))
        next_claim = take(11)
        with self.assertRaises(Invalid):
            self.act("task.update",id=task["id"],status="done",lease=claims[0]["lease"])
        self.act("task.update",id=task["id"],status="done",lease=next_claim["lease"])
        self.assertIsNone(take(42))

    def test_api_authorization_static_and_origin(self):
        http = Server(("127.0.0.1",0),Handler)
        http.app,http.token,http.endpoint = self.app,"test-token","http://127.0.0.1:"+str(http.server_port)
        th = threading.Thread(target=http.serve_forever,daemon=True)
        th.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        def call(path,headers=None,data=None):
            request = urllib.request.Request(http.endpoint+path,headers=headers or {},data=data)
            try:
                with urllib.request.urlopen(request,timeout=4) as response:
                    return response.status,response.read()
            except urllib.error.HTTPError as exc:
                return exc.code,exc.read()
        bearer = {"Authorization":"Bearer test-token"}
        self.assertEqual(call("/api/state")[0],401)
        self.assertEqual(call("/api/state",{**bearer,"Origin":"https://foreign.invalid"})[0],403)
        self.assertEqual(call("/api/state",{**bearer,"Host":"foreign.invalid"})[0],403)
        self.assertEqual(call("/../core.py")[0],404)
        self.assertIn(b"SIELENT",call("/")[1])
        status,body = call("/api/action",{**bearer,"Content-Type":"application/json"},
                           json.dumps({"action":"bookmark.add","persona_id":self.pid,"url":"https://example.com"}).encode())
        self.assertEqual(status,200)
        self.assertTrue(json.loads(body)["ok"])
        self.assertEqual(json.loads(call("/api/state",bearer)[1])["personas"][0]["saved_tabs"][0]["url"],"https://example.com")

    def test_mcp_dispatch(self):
        def send(method,params):
            return handle(self.app,{"id":1,"jsonrpc":"2.0","method":method,"params":params})
        self.assertEqual(send("initialize",{"protocolVersion":"2025-06-18"})["result"]["protocolVersion"],"2025-06-18")
        tools = send("tools/list",{})["result"]["tools"]
        self.assertIn("browser_windows",[t["name"] for t in tools])
        data = send("tools/call",{"name":"workspace_state","arguments":{"persona_id":self.pid}})
        self.assertEqual(json.loads(data["result"]["content"][0]["text"])["personas"][0]["name"],"בדיקה")
        bad = send("tools/call",{"name":"task_add","arguments":{"title":"x"}})
        self.assertTrue(bad["result"]["isError"])
