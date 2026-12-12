"""The n8n exports must call only real Studio actions, sign every call, and keep workflows inactive on import."""
import json
import pathlib

from app.services import actions

WF = pathlib.Path(__file__).resolve().parents[2] / "n8n" / "workflows"


def test_exports_call_real_actions_and_are_signed():
    files = sorted(WF.glob("*.json"))
    assert len(files) >= 8
    for f in files:
        wf = json.loads(f.read_text())
        assert wf["active"] is False, f.name
        names = {n["name"] for n in wf["nodes"]}
        assert len(names) == len(wf["nodes"]), f"{f.name}: duplicate node names"
        assert len({n["id"] for n in wf["nodes"]}) == len(wf["nodes"]), f"{f.name}: duplicate node ids"
        keys = [n["parameters"]["jsCode"].split("const step = '")[1].split("'")[0]
                for n in wf["nodes"] if "const step = '" in n["parameters"].get("jsCode", "")]
        assert len(keys) == len(set(keys)), f"{f.name}: repeated steps would share an idempotency key"
        for n in wf["nodes"]:
            if n["type"] == "n8n-nodes-base.httpRequest":
                url = n["parameters"]["url"]
                path = url.split("http://api:8000", 1)[1]
                if path.startswith("/api/n8n/run/"):
                    action = path.rsplit("/", 1)[1]
                    assert action == "dispatch" or action in actions.ACTIONS, (f.name, action)
                else:
                    assert path == "/api/n8n/error"
                # authenticated by the encrypted n8n credential, never by reading the environment
                assert n["parameters"]["genericAuthType"] == "httpHeaderAuth"
                assert n["credentials"]["httpHeaderAuth"]["id"] == "clicheStudioCred"
            assert "$env" not in json.dumps(n["parameters"]), (f.name, n["name"])
        for src, c in wf["connections"].items():
            assert src in names
            for out in c["main"]:
                for link in out:
                    assert link["node"] in names
