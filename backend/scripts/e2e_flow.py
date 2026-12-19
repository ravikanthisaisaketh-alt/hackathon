"""End-to-end data-flow check against a RUNNING API (any database behind it):  python scripts/e2e_flow.py [http://127.0.0.1:8000]

Walks the real flow: sign in -> read dashboards -> upload cases -> run the analysis -> see the dashboards change -> approve an action plan ->
ask the AI (with memory) -> community report -> field sync -> reports. Prints one line per step and exits non-zero on the first error."""
import io
import sys
import time
from datetime import date, timedelta

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/") + "/api"
c = httpx.Client(base_url=BASE, timeout=180)
fails = []


def step(name, ok, detail=""):
    print(("✓ " if ok else "✗ ") + name + (f" — {detail}" if detail else ""))
    if not ok:
        fails.append(name)


def call(method, path, **kw):
    r = c.request(method, path, **kw)
    if r.status_code >= 500:
        step(f"{method} {path}", False, f"HTTP {r.status_code} {r.text[:160]}")
        sys.exit(1)
    return r


def login(user):
    r = call("POST", "/auth/login", json={"username": user, "password": "demo1234"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


H, F = login("dmho"), login("fieldworker")
step("health", call("GET", "/health").json()["seeded"])
ov = call("GET", "/risk/overview", headers=H).json()
step("dashboard reads the stored analysis", bool(ov["run"]) and len(ov["ranking"]) == 28, f"run #{ov['run']['id']} week {ov['run']['as_of_week']}")
step("every response carries 'Data as of'", ov["data_as_of"]["label"].startswith("Data as of:"), ov["data_as_of"]["label"])
for path in ("/overview", "/map/districts", "/hospitals/summary", "/demand", "/briefs", "/alerts", "/reports", "/allocation/plan", "/feedback", "/field/coverage", "/community/summary", "/data/freshness", "/pipeline/runs"):
    r = call("GET", path, headers=H)
    step(f"GET {path}", r.status_code == 200, f"HTTP {r.status_code}")
step("scenario simulator", call("POST", "/scenarios/simulate", headers=H, json={"scenario": {"horizon_weeks": 3, "rain_weeks": 2}}).status_code == 200)

# upload a new week of cases, run the analysis, the dashboards move on
nxt = (date.fromisoformat(ov["run"]["as_of_week"]) + timedelta(days=7))
csv = "district,disease,week_start,cases\n" + "".join(f"Krishna,{d},{nxt},{n}\n" for d, n in (("dengue", 240), ("malaria", 30), ("chikungunya", 25), ("diarrheal", 380), ("heat_illness", 0)))
up = call("POST", "/ingest/cases", headers=H, files={"file": ("wk.csv", io.BytesIO(csv.encode()), "text/csv")}, data={"dry_run": "false"})
step("upload one week of cases", up.status_code == 200 and up.json()["rows_accepted"] == 5, str({k: up.json().get(k) for k in ("status", "rows_accepted", "rows_rejected")}))
call("POST", "/pipeline/run", headers=H)
t0 = time.time()
while call("GET", "/pipeline/latest", headers=H).json()["running"] and time.time() - t0 < 300:
    time.sleep(4)
ov2 = call("GET", "/risk/overview", headers=H).json()
step("analysis ran on the new data", ov2["run"]["id"] > ov["run"]["id"] and ov2["run"]["as_of_week"] == str(nxt), f"run #{ov2['run']['id']} week {ov2['run']['as_of_week']} in {int(time.time() - t0)}s")
step("data-as-of moved forward", ov2["data_as_of"]["label"] != ov["data_as_of"]["label"], ov2["data_as_of"]["label"])

# human-in-the-loop
brs = call("GET", "/briefs?status=proposed", headers=H).json()
if brs:
    b = brs[0]
    step("executing an unapproved plan is refused", call("POST", f"/briefs/{b['id']}/execute", headers=H).status_code == 409)
    step("DMHO approves a plan", call("POST", f"/briefs/{b['id']}/decision", headers=H, json={"action": "approve", "note": "e2e"}).status_code == 200)
    step("field worker cannot approve", call("POST", f"/briefs/{brs[-1]['id']}/decision", headers=F, json={"action": "approve", "note": "x"}).status_code == 403)

# AI chat with memory
call("DELETE", "/ask/history", headers=H)
a1 = call("POST", "/ask", headers=H, json={"question": "Which districts have the highest dengue risk this week?"}).json()
a2 = call("POST", "/ask", headers=H, json={"question": "And which hospitals may face bed shortages?"}).json()
h = call("GET", "/ask/history", headers=H).json()
step("AI answers with a data timestamp", a1["data_as_of"]["label"].startswith("Data as of:") and a2["data_as_of"]["label"].startswith("Data as of:"), f"mode={a1['mode']}")
step("AI conversation is remembered", [m["role"] for m in h] == ["user", "assistant", "user", "assistant"], f"{len(h)} messages")
step("another user has their own empty conversation", call("GET", "/ask/history", headers=F).json() == [])
nd = call("POST", "/ask", headers=H, json={"question": "blorp zxq wibble"}).json()
step("unsupported question gets the 'not enough data' reply", nd["answer"].startswith("There is not enough available data to provide a reliable answer."))

# community + field
cr = call("POST", "/public/reports", data={"type": "stagnant_water", "district_id": "16", "area": f"E2E ward {int(time.time()) % 1000}"})
step("public hazard report accepted (no login)", cr.status_code == 200 and cr.json()["ok"], cr.json().get("reference", ""))
step("personal data in a report is refused", call("POST", "/public/reports", data={"type": "stagnant_water", "district_id": "16", "area": "ward 1", "description": "call 98765 43210"}).status_code == 422)
areas = call("GET", "/field/areas", headers=F).json()["areas"]
rec = {"client_id": f"e2e-{int(time.time())}", "area_id": areas[0]["id"], "kind": "larval", "visit_date": date.today().isoformat(), "checked": 30, "flagged": 3, "revision": 1}
s1 = call("POST", "/field/sync", headers=F, json={"device_id": "e2e-device-001", "records": [rec]}).json()["results"][0]["status"]
s2 = call("POST", "/field/sync", headers=F, json={"device_id": "e2e-device-001", "records": [rec]}).json()["results"][0]["status"]
step("field record syncs once, replay is safe", s1 in ("accepted", "duplicate", "conflict") and s2 == "duplicate", f"{s1} then {s2}")
step("report generation", call("POST", "/reports/generate", headers=H, json={"kind": "daily"}).status_code == 200)
step("role checks hold", call("POST", "/pipeline/run", headers=F).status_code == 403 and call("GET", "/risk/overview").status_code == 401)
print("\n" + ("ALL STEPS PASSED" if not fails else f"{len(fails)} STEP(S) FAILED: {fails}"))
sys.exit(1 if fails else 0)
