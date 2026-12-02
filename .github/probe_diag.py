import json, re, sys
sys.path.insert(0, ".")
from curl_cffi import requests
import scraper as S

def get(url, **kw):
    try:
        r = requests.get(url, impersonate="chrome", timeout=20, **kw); return r
    except Exception as e:
        print("   EXC", e); return None
def post(url, body):
    try:
        r = requests.post(url, json=body, impersonate="chrome", timeout=20); return r
    except Exception as e:
        print("   EXC", e); return None
stud = lambda t: any(k in t.lower() for k in S.STUDENT_KEYWORDS)

print("=== ATS discovery")
ATS = ["lever","greenhouse","comeet","smartrecruiters","workday","ashby","eightfold","phenom","icims","successfactors","taleo","oraclecloud","bamboo","recruitee","workable","teamtailor","hibob","pinpoint","jobvite","avature","personio"]
for u in ["https://careers.checkpoint.com/", "https://www.checkpoint.com/careers/", "https://monday.com/careers", "https://www.cyberark.com/careers/", "https://careers.cyberark.com/", "https://www.mobileye.com/careers/", "https://careers.mobileye.com/", "https://jobs.paloaltonetworks.com/en/"]:
    r = get(u)
    if r is None: continue
    hosts = sorted(set(re.findall(r'https?:(?:\\\\)?/(?:\\\\)?/([a-z0-9.-]+)', r.text)))
    ats = sorted(set(m for m in re.findall(r'[a-z0-9.-]*(?:'+"|".join(ATS)+r')[a-z0-9./_-]{0,80}', r.text.lower())))
    print(f" {u}: {r.status_code} final={str(r.url)[:80]} len={len(r.text)}")
    print("   ats refs:", ats[:15])
    print("   hosts:", [h for h in hosts if any(k in h for k in ["api","job","career"]+ATS)][:15])
for u in ["https://api.lever.co/v0/postings/mobileye?mode=json", "https://careers.mobileye.com/jobs", "https://www.mobileye.com/careers/", "https://careers-api.mobileye.com/jobs"]:
    r = get(u)
    if r is None: continue
    print(f" {u}: {r.status_code} len={len(r.text)} ct={r.headers.get('content-type')}")
    if "lever" in u and r.status_code==200:
        d=r.json(); print("   lever total", len(d), [x['text'] for x in d if stud(x['text'])][:10])
    else:
        hosts = sorted(set(re.findall(r'https?://([a-z0-9.-]+)', r.text)))
        print("   hosts:", [h for h in hosts if any(k in h for k in ["api","job","career","lever","greenhouse","comeet","smartrec","workday","ashby","eightfold"])][:15])

print("=== Workday direct POST")
for name, url in [("nvidia", S.NVIDIA_WORKDAY_URL), ("intel", S.INTEL_WORKDAY_URL), ("motorola", S.MOTOROLA_WORKDAY_URL)]:
    for body in [{"appliedFacets":{}, "limit":20, "offset":0, "searchText":"intern"}]:
        r = post(url, body)
        if r is None: continue
        print(f" {name}: {r.status_code} {r.text[:200] if r.status_code!=200 else ''}")
        if r.status_code==200:
            d=r.json(); print("   total", d.get("total"))
            for f in d.get("facets",[]):
                for v in (f.get("values") or []):
                    vals = v.get("values") if isinstance(v.get("values"), list) else [v]
                    for vv in vals:
                        if "israel" in str(vv.get("descriptor","")).lower():
                            print("   facet", f.get("facetParameter"), v.get("facetParameter"), vv)
r = post(S.MOTOROLA_WORKDAY_URL, {"searchText":"intern","limit":50,"offset":0,"appliedFacets":{"locationCountry":[S.MOTOROLA_ISRAEL_FACET_ID]}})
if r is not None: print(" motorola original body ->", r.status_code, r.text[:300])

print("=== Google")
for u in ["https://www.google.com/about/careers/applications/jobs/results/?location=Israel&target_level=INTERN_AND_APPRENTICE",
          "https://www.google.com/about/careers/applications/jobs/results/?location=Israel&q=intern",
          "https://careers.google.com/jobs/results/?q=intern&location=Israel&employment_type=INTERN"]:
    r = get(u)
    if r is None: continue
    print(f" {u[:90]}: {r.status_code} final={r.url[:90]} len={len(r.text)} AF={r.text.count('AF_initDataCallback')} israel={r.text.lower().count('israel')}")
    for m in re.finditer(r"AF_initDataCallback\(\{key: '(ds:\d+)'.*?data:(.{0,300})", r.text, re.S):
        print("   ", m.group(1), m.group(2)[:300].replace("\n"," "))

print("=== Meta")
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=True); pg = b.new_page()
    caps=[]
    pg.on("response", lambda resp: caps.append((resp.url, resp.status, resp.headers.get("content-type",""))) if "metacareers" in resp.url else None)
    try: pg.goto(S.META_PAGE_URL if hasattr(S,'META_PAGE_URL') else "https://www.metacareers.com/jobs?q=intern&offices[0]=Israel", wait_until="load", timeout=45000); pg.wait_for_timeout(8000)
    except Exception as e: print(" goto", e)
    print(" final url", pg.url, "title", pg.title())
    for c in caps:
        if "graphql" in c[0] or "json" in c[2]: print("  ", c)
    txt = pg.inner_text("body")[:1500]; print(" body text:", txt.replace("\n"," | ")[:1500])
    # Workday with domcontentloaded
    for name, purl in [("nvidia","https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"),("intel","https://intel.wd1.myworkdayjobs.com/External")]:
        pg2 = b.new_page(); hits=[]
        pg2.on("response", lambda resp, hits=hits: hits.append((resp.status, resp.url[:120])) if "/wday/cxs/" in resp.url else None)
        try:
            pg2.goto(purl, wait_until="domcontentloaded", timeout=45000); pg2.wait_for_timeout(10000)
        except Exception as e: print(" ", name, "goto", e)
        print(" ", name, "title", pg2.title(), "cxs hits", hits[:5])
    b.close()
