"""Client for the Meko Local MCP endpoint. Private tokens never enter evidence."""
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DISTRO = "ContextCon-Meko-09"

def fixture(name):
    return json.loads((ROOT / "data" / (name + ".json")).read_text(encoding="utf-8-sig"))

class Meko:
    def __init__(self):
        url = os.getenv("MEKO_URL", "http://127.0.0.1:17777/mcp")
        self.url = url
        token = os.getenv("MEKO_TOKEN")
        if not token and os.name == "nt" and url == "http://127.0.0.1:17777/mcp":
            token = subprocess.check_output(["wsl", "-d", DISTRO, "--exec", "cat",
                                             "/var/lib/relay/client.token"], text=True).strip()
        if not token:
            raise RuntimeError("Set MEKO_TOKEN to your Meko Local client token.")
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers.update({"Authorization": "Bearer " + token})
        self.seq = 0

    def call(self, tool, **kwargs):
        self.seq += 1
        r = self.http.post(self.url, json={"jsonrpc":"2.0", "id":self.seq, "method":"tools/call",
            "params":{"name":tool,"arguments":kwargs}}, timeout=90)
        r.raise_for_status()
        reply = r.json()
        if "error" in reply:
            raise RuntimeError(f"{tool}: {reply['error']}")
        body = json.loads(reply["result"]["content"][0]["text"])
        if reply["result"].get("isError") or isinstance(body, dict) and "error" in body:
            raise RuntimeError(f"{tool}: {body}")
        return body

    def provision(self):
        session = self.call("conversation_create", agent_id="RelaySetup", title="Prepare station manuals")
        pack = self.call("datapack_create", name="Relay " + uuid.uuid4().hex[:12],
                         conversation_id=session["id"])["datapack_id"]
        context = self.call("conversation_create", agent_id="RelaySetup", datapack_id=pack,
                            title="Index the source manual")
        args = dict(datapack_id=pack, conversation_id=context["id"], agent_id="RelaySetup")
        path = str(ROOT / "data" / "manual.json")
        if os.name == "nt" and not os.getenv("MEKO_MANUAL_PATH"):
            path = subprocess.check_output(["wsl", "-d", DISTRO, "--exec", "wslpath", "-a",
                                           path.replace("\\","/")], text=True, encoding="utf-8").strip()
        receipt = self.call("knowledgebase_upload_file", path=os.getenv("MEKO_MANUAL_PATH",path), **args)
        for _ in range(100):
            state = str(receipt.get("state", receipt.get("document_status", ""))).lower()
            if state in ("completed", "indexed", "ready"):
                return pack
            if state in ("failed","error"):
                raise RuntimeError(f"Indexing failed: {receipt}")
            time.sleep(.3)
            receipt = self.call("knowledgebase_document_status", document_key=receipt["document_key"], **args)
        raise RuntimeError(f"Manual indexing timed out: {receipt}")



