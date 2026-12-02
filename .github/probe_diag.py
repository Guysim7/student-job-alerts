import json, re, sys
sys.path.insert(0, ".")
from curl_cffi import requests
def get(url, **kw):
    try: return requests.get(url, impersonate="chrome", timeout=20, **kw)
    except Exception as e: print("   EXC", str(e)[:150])
def post(url, body):
    try: return requests.post(url, json=body, impersonate="chrome", timeout=20)
    except Exception as e: print("   EXC", str(e)[:150])

print("=== Workday facet application")
W = {"nvidia":"https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs",
     "intel":"https://intel.wd1.myworkdayjobs.com/wday/cxs/intel/External/jobs",
     "motorola":"https://motorolasolutions.wd5.myworkdayjobs.com/wday/cxs/motorolasolutions/Careers/jobs",
     "panw":"https://paloaltonetworks.wd5.myworkdayjobs.com/wday/cxs/paloaltonetworks/PANWExternalCareers/jobs"}
for name,url in W.items():
    r = post(url, {"appliedFacets":{}, "limit":20, "offset":0, "searchText":""})
    if r is None or r.status_code!=200: print(name, r and r.status_code, r and r.text[:200]); continue
    d = r.json(); print(name, "total", d.get("total"))
    groups = {}
    for f in d.get("facets",[]):
        for v in f.get("values") or []:
            vals = v.get("values") if isinstance(v.get("values"), list) else [v]
            param = v.get("facetParameter") if isinstance(v.get("values"), list) else f.get("facetParameter")
            for vv in vals:
                if "israel" in str(vv.get("descriptor","")).lower():
                    groups.setdefault(param, []).append(vv["id"])
    print("  israel facets:", {k: len(v) for k,v in groups.items()})
    for param, ids in groups.items():
        for st in ["", "intern"]:
            r2 = post(url, {"appliedFacets":{param: ids}, "limit":20, "offset":0, "searchText":st})
            if r2 is None: continue
            if r2.status_code==200:
                d2=r2.json(); print(f"  {param} q={st!r}: 200 total={d2.get('total')} sample={[ (j['title'], j.get('locationsText'), j.get('bulletFields'), j.get('postedOn')) for j in d2.get('jobPostings',[])[:3]]}")
            else: print(f"  {param} q={st!r}: {r2.status_code}")

print("=== Google ds:1 structure")
r = get("https://www.google.com/about/careers/applications/jobs/results/?location=Israel&target_level=INTERN_AND_APPRENTICE")
m = re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel: \{\}\}\);</script>", r.text, re.S)
if m:
    data = json.loads(m.group(1))
    jobs = data[0]; print(" n jobs", len(jobs), "top-level len", len(data), "other top-level:", json.dumps(data[1:])[:300])
    for j in jobs[:2]:
        print(" ENTRY:", json.dumps(j)[:2500])
    print(" titles:", [j[1] for j in jobs])
else: print(" no ds:1 match; snippet:", r.text[r.text.find("ds:1")-50:r.text.find("ds:1")+400])

print("=== Mobileye Lever EU")
for slug in ["mobileye", "Mobileye"]:
    r = get(f"https://api.eu.lever.co/v0/postings/{slug}?mode=json")
    if r is None: continue
    print(slug, r.status_code, len(r.text))
    if r.status_code==200:
        d=r.json(); print(" total", len(d)); print(" sample", json.dumps(d[0])[:800] if d else "")
        print(" student-ish:", [x['text'] for x in d if any(k in x['text'].lower() for k in ['intern','student','graduate'])][:15])
r = get("https://careers.mobileye.com/jobs")
print(" lever links:", sorted(set(re.findall(r'jobs\.eu\.lever\.co/[A-Za-z0-9_-]+', r.text)))[:5], "comeet:", sorted(set(re.findall(r'comeet\.com/[A-Za-z0-9_./-]{0,60}', r.text)))[:5])

print("=== monday Ashby")
r = get("https://monday.com/careers")
slugs = sorted(set(re.findall(r'ashbyhq\.com/([A-Za-z0-9_.%-]+)', r.text)))
print(" ashby refs:", slugs[:10], [r.text[i-80:i+80] for i in [m.start() for m in re.finditer('ashby', r.text)][:3]])
for slug in slugs[:3] + ["monday", "mondaycom", "monday.com"]:
    r = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if r is None: continue
    print(f" {slug}: {r.status_code}")
    if r.status_code==200:
        d=r.json(); js=d.get("jobs",[]); print("  total", len(js), "sample", json.dumps(js[0])[:700] if js else "")
        print("  student-ish:", [(x['title'], x.get('location')) for x in js if any(k in x['title'].lower() for k in ['intern','student','graduate'])][:15]); break

print("=== Check Point")
for u in ["https://boards-api.greenhouse.io/v1/boards/checkpoint/jobs", "https://api.lever.co/v0/postings/checkpoint?mode=json", "https://api.smartrecruiters.com/v1/companies/checkpointsoftwaretechnologies/postings"]:
    r = get(u); print(" ", u, r and r.status_code, r and r.text[:200])
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=True); pg = b.new_page(); hits=[]
    pg.on("response", lambda resp: hits.append((resp.status, resp.url[:150], resp.headers.get("content-type",""))) )
    try: pg.goto("https://careers.checkpoint.com/", wait_until="load", timeout=45000); pg.wait_for_timeout(8000)
    except Exception as e: print(" goto", e)
    print(" title", pg.title(), "url", pg.url)
    for h in hits:
        if "json" in h[2] or "api" in h[1]: print("  ", h)
    print(" body:", pg.inner_text("body")[:600].replace("\n"," | "))
    print("=== Meta graphql bodies (Israel, no query)")
    pg = b.new_page(); bodies=[]
    def on(resp):
        if "metacareers.com/graphql" in resp.url:
            try: bodies.append(resp.text())
            except Exception: pass
    pg.on("response", on)
    pg.goto("https://www.metacareers.com/jobsearch/?offices[0]=Israel", wait_until="load", timeout=45000); pg.wait_for_timeout(8000)
    print(" body:", pg.inner_text("body")[:900].replace("\n"," | "))
    for t in bodies: print("  GQL", len(t), t[:700].replace("\n"," "))
    b.close()
