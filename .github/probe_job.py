import json, sys
sys.path.insert(0, ".")
import scraper as S
B = "https://jobs.nvidia.com"
def show(label, r, n=1500):
    print(f"{label}: {r.status_code} ct={r.headers.get('content-type')} len={len(r.text)}")
    print("   ", r.text[:n].replace("\n", " "))
show("pcsx details", S.http("GET", f"{B}/api/pcsx/position_details", params={"position_id": "893398955982", "domain": "nvidia.com", "hl": "en"}), 3000)
show("apply v2 details", S.http("GET", f"{B}/api/apply/v2/jobs/893398955982", params={"domain": "nvidia.com"}), 600)
r = S.http("GET", f"{B}/api/pcsx/search", params={"domain": "nvidia.com", "query": "", "location": "Israel", "start": 0, "num": 10})
show("pcsx search Israel", r, 600)
try:
    d = r.json().get("data", {}); print("   keys:", list(d.keys()), "count:", d.get("count"), "positions:", len(d.get("positions", [])))
    if d.get("positions"): print("   sample:", json.dumps(d["positions"][0])[:800])
except Exception as e: print("   json err", e)
r = S.http("GET", f"{B}/api/pcsx/search", params={"domain": "nvidia.com", "query": "student", "location": "Israel", "start": 0, "num": 50})
try:
    d = r.json().get("data", {}); print("student search count:", d.get("count"), [(p.get("name"), p.get("locations"), p.get("id")) for p in d.get("positions", [])])
except Exception as e: print("student search err", r.status_code, r.text[:300])
r = S.http("GET", f"{B}/api/apply/v2/jobs", params={"domain": "nvidia.com", "query": "student", "location": "Israel", "start": 0, "num": 50})
show("apply v2 search", r, 400)
