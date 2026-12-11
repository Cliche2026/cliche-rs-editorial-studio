"""Generates the n8n workflow exports in n8n/workflows/*.json.

Every workflow calls the Studio API through one signing Code node: HMAC-SHA256 over "<timestamp>.<raw body>"
with STUDIO_SERVICE_TOKEN (n8n env), headers X-Studio-Timestamp / X-Studio-Signature. The idempotency key is
workflow + action + the trigger's time bucket, so a retried execution never repeats work.
n8n needs: STUDIO_API_URL, STUDIO_SERVICE_TOKEN, NODE_FUNCTION_ALLOW_BUILTIN=crypto, N8N_BLOCK_ENV_ACCESS_IN_NODE=false.
Run: python n8n/build_workflows.py
"""
import json
import pathlib
import uuid

OUT = pathlib.Path(__file__).parent / "workflows"
TZ = "Europe/Belgrade"

SIGN_JS = r"""// Signs a Studio API call. Body bytes must stay exactly as signed, so the HTTP node sends $json.body raw.
const crypto = require('crypto');
const action = '%(action)s';
const step = '%(label)s';
const bucketSeconds = %(bucket)d;
const now = Date.now();
const trig = $('%(trigger)s').first().json;
const t = Date.parse(trig.timestamp || trig['Readable date'] || '') || now;
const bucket = Math.floor(t / 1000 / bucketSeconds);
const env = {
  workflow: $workflow.name,
  execution_id: String($execution.id),
  idempotency_key: `${$workflow.name}:${step}:${bucket}`,
  payload: {},
};
const body = JSON.stringify(env);
const ts = Math.floor(now / 1000).toString();
const sig = crypto.createHmac('sha256', $env.STUDIO_SERVICE_TOKEN).update(ts + '.' + body).digest('hex');
return [{ json: { action, body, ts, sig } }];"""

ERROR_JS = r"""const crypto = require('crypto');
const e = $json;
const body = JSON.stringify({
  workflow: (e.workflow && e.workflow.name) || 'unknown',
  execution_id: e.execution && e.execution.id ? String(e.execution.id) : null,
  node: e.execution && e.execution.lastNodeExecuted || null,
  message: (e.execution && e.execution.error && e.execution.error.message) || 'unknown error',
});
const ts = Math.floor(Date.now() / 1000).toString();
const sig = crypto.createHmac('sha256', $env.STUDIO_SERVICE_TOKEN).update(ts + '.' + body).digest('hex');
return [{ json: { body, ts, sig } }];"""


def node(name, typ, version, params, pos, **extra):
    return {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, name + typ)), "name": name, "type": typ,
            "typeVersion": version, "position": pos, "parameters": params, **extra}


def http(name, path, pos):
    return node(name, "n8n-nodes-base.httpRequest", 4.2, {
        "method": "POST",
        "url": "={{ $env.STUDIO_API_URL }}" + path,
        "sendHeaders": True,
        "headerParameters": {"parameters": [
            {"name": "X-Studio-Timestamp", "value": "={{ $json.ts }}"},
            {"name": "X-Studio-Signature", "value": "={{ $json.sig }}"}]},
        "sendBody": True, "contentType": "raw", "rawContentType": "application/json",
        "body": "={{ $json.body }}",
        "options": {"timeout": 600000},
    }, pos, retryOnFail=True, maxTries=3, waitBetweenTries=5000)


def schedule(rule):
    return node("Schedule", "n8n-nodes-base.scheduleTrigger", 1.2, {"rule": {"interval": [rule]}}, [0, 0])


ERROR_WF_ID = "clicheStudioWF99"   # fixed ids (16 chars) so settings.errorWorkflow can point at the handler


def wf_id(key: str) -> str:
    return ("clicheStudio" + key.split("_")[0])[:16].ljust(16, "0")


def workflow(name, trigger, steps, bucket, note):
    nodes = [trigger]
    conns = {}
    prev = trigger["name"]
    x = 220
    for i, action in enumerate(steps):
        label = action if steps.count(action) == 1 else f"{action} {steps[:i + 1].count(action)}"  # unique node names
        sign = node(f"Sign {label}", "n8n-nodes-base.code", 2,
                    {"jsCode": SIGN_JS % {"action": action, "label": label, "bucket": bucket, "trigger": trigger["name"]}}, [x, 0])
        call = http(f"Studio {label}", f"/api/n8n/run/{action}", [x + 220, 0])
        nodes += [sign, call]
        conns[prev] = {"main": [[{"node": sign["name"], "type": "main", "index": 0}]]}
        conns[sign["name"]] = {"main": [[{"node": call["name"], "type": "main", "index": 0}]]}
        prev = call["name"]
        x += 440
    nodes.append(node("Note", "n8n-nodes-base.stickyNote", 1, {"content": note, "width": 420, "height": 160}, [0, -220]))
    return {"name": name, "nodes": nodes, "connections": conns, "active": False,
            "settings": {"executionOrder": "v1", "timezone": TZ, "saveManualExecutions": True,
                         "errorWorkflow": ERROR_WF_ID},
            "pinData": {}}


EVERY = lambda minutes: {"field": "minutes", "minutesInterval": minutes}
CRON = lambda expr: {"field": "cronExpression", "expression": expr}

WORKFLOWS = {
    "WF00_dispatcher": workflow("WF00 Studio dispatcher", schedule(EVERY(5)), ["dispatch"], 300,
        "Every 5 min. Runs every agent schedule stored in the Studio (Agents > Schedule): trend scans, Editor-in-Chief "
        "plans, horoscopes, analytics, reports. Edit schedules in the dashboard, not here."),
    "WF01_production": workflow("WF01 Studio production pipeline", schedule(EVERY(10)), ["tasks", "advance"], 600,
        "Every 10 min. Writer runs open tasks, then QC > design > social advance each article one step. "
        "Nothing is published here: finished items wait for owner approval."),
    "WF02_publishing": workflow("WF02 Studio publishing queue", schedule(EVERY(5)), ["publish_due"], 300,
        "Every 5 min. Publishes ONLY owner-approved, due jobs whose content hash still matches the approval "
        "(DB-enforced). Integrations stay in test mode until the owner switches them to live."),
    "WF03_budget": workflow("WF03 Studio budget guard", schedule(CRON("5 * * * *")), ["budget_check"], 3600,
        "Hourly. Recomputes the monthly budget level, notifies at economy / critical / blocked."),
    "WF04_feedback": workflow("WF04 Studio weekly feedback", schedule(CRON("0 20 * * 0")), ["feedback_weekly"], 86400,
        "Sunday 20:00. Turns the week's owner feedback into instruction proposals; nothing changes until the owner accepts."),
    "WF05_archive": workflow("WF05 Studio archive import", schedule(CRON("30 3 * * 1")), ["archive_import"], 86400,
        "Monday 03:30. Reads published cliche.rs posts via the public REST API (read only) for duplicate checks and internal links."),
    "WF10_full_day_test": workflow("WF10 Studio full day (manual test)",
        node("Manual", "n8n-nodes-base.manualTrigger", 1, {}, [0, 0]),
        ["trend_scan", "daily_plan", "horoscope_daily", "tasks", "advance", "advance", "advance", "report_daily"], 60,
        "Manual. Runs a full editorial day end to end. In test mode everything is simulated and labelled [TEST]."),
}

err_trigger = node("Error Trigger", "n8n-nodes-base.errorTrigger", 1, {}, [0, 0])
err_sign = node("Sign error", "n8n-nodes-base.code", 2, {"jsCode": ERROR_JS}, [220, 0])
err_call = http("Studio error", "/api/n8n/error", [440, 0])
WORKFLOWS["WF99_error_handler"] = {
    "name": "WF99 Studio error handler", "nodes": [err_trigger, err_sign, err_call], "active": False,
    "connections": {"Error Trigger": {"main": [[{"node": "Sign error", "type": "main", "index": 0}]]},
                    "Sign error": {"main": [[{"node": "Studio error", "type": "main", "index": 0}]]}},
    "settings": {"executionOrder": "v1", "timezone": TZ}, "pinData": {}}

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for k, wf in WORKFLOWS.items():
        wf["id"] = wf_id(k)
        (OUT / f"{k}.json").write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n")
    print("wrote", len(WORKFLOWS), "workflows to", OUT)
