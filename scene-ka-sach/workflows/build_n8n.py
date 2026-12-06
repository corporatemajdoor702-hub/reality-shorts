"""Generates workflows/n8n_autopilot.json. Edit the JOBS table, then: python -m workflows.build_n8n"""
import json
import uuid
from pathlib import Path

JOBS = [  # (label, cron in IST, job)
    ("Analytics sync", "10 6 * * *", "analytics"),
    ("Research cycle", "0 7 * * *", "research"),
    ("Produce AM", "0 9 * * *", "produce_next"),
    ("Produce PM", "0 14 * * *", "produce_next"),
    ("Publish due", "5 * * * *", "publish_due"),
    ("Post comments", "20 * * * *", "post_comments"),
    ("Weekly report", "0 8 * * 1", "weekly_report"),
    ("Backup", "30 23 * * *", "backup"),
]


def nid():
    return str(uuid.uuid4())


def build() -> dict:
    nodes, conns = [], {}
    for i, (label, cron, job) in enumerate(JOBS):
        y = 200 + i * 180
        t, h, f = f"⏰ {label}", f"▶ {label} ({job})", f"Failed? {label}"
        nodes += [
            {"parameters": {"rule": {"interval": [{"field": "cronExpression", "expression": cron}]}},
             "id": nid(), "name": t, "type": "n8n-nodes-base.scheduleTrigger", "typeVersion": 1.2, "position": [200, y]},
            {"parameters": {"method": "POST",
                            "url": f"={{{{ $env.SSK_DASHBOARD_URL || 'http://127.0.0.1:8765' }}}}/api/run/{job}",
                            "authentication": "genericCredentialType", "genericAuthType": "httpBasicAuth",
                            "options": {"timeout": 3600000}},
             "id": nid(), "name": h, "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": [460, y],
             "credentials": {"httpBasicAuth": {"id": "ssk-dashboard", "name": "SCENE KA SACH dashboard"}},
             "retryOnFail": True, "maxTries": 2, "waitBetweenTries": 5000, "onError": "continueRegularOutput"},
            {"parameters": {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                                           "conditions": [{"id": nid(), "leftValue": "={{ $json.ok }}", "rightValue": True,
                                                           "operator": {"type": "boolean", "operation": "false", "singleValue": True}}],
                                           "combinator": "and"}, "options": {}},
             "id": nid(), "name": f, "type": "n8n-nodes-base.if", "typeVersion": 2, "position": [720, y]},
        ]
        conns[t] = {"main": [[{"node": h, "type": "main", "index": 0}]]}
        conns[h] = {"main": [[{"node": f, "type": "main", "index": 0}]]}
        conns[f] = {"main": [[{"node": "Alert: job failed", "type": "main", "index": 0}], []]}
    nodes.append({"parameters": {"assignments": {"assignments": [{"id": nid(), "name": "alert", "type": "string",
                                                                  "value": "=SCENE KA SACH job failed: {{ JSON.stringify($json) }}"}]}, "options": {}},
                  "id": nid(), "name": "Alert: job failed", "type": "n8n-nodes-base.set", "typeVersion": 3.4, "position": [980, 800],
                  "notes": "Connect an Email / Telegram / WhatsApp node here to get failure alerts on your phone."})
    return {"name": "SCENE KA SACH — Autopilot", "nodes": nodes, "connections": conns, "active": False,
            "settings": {"executionOrder": "v1", "timezone": "Asia/Kolkata", "saveManualExecutions": True},
            "pinData": {}, "meta": {"templateCredsSetupCompleted": False}, "tags": []}


if __name__ == "__main__":
    out = Path(__file__).with_name("n8n_autopilot.json")
    out.write_text(json.dumps(build(), indent=1, ensure_ascii=False), encoding="utf-8")
    print(out)
