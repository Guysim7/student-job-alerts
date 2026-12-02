import json, sys
sys.path.insert(0, ".")
import scraper as S
api = S.WORKDAY_SITES["NVIDIA"]["api"]; base = api[:-len("/jobs")]
for q in ["JR2030035", "JR2030035-1", "2030035"]:
    d = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
    print(f"search {q!r}: total", d.get("total"), [p["title"] for p in d.get("jobPostings", [])])
for path in ["/job/JR2030035", "/job/x_JR2030035", "/job/x_JR2030035-1", "/job/Israel-Yokneam/x_JR2030035", "/job/Israel-Yokneam/x_JR2030035-1", "/job/Israel-Tel-Aviv/x_JR2030035-1"]:
    r = S.http("GET", base + path, headers={"Accept": "application/json"})
    info = (r.json().get("jobPostingInfo") or {}) if r.status_code == 200 else {}
    print(f"detail {path}: {r.status_code}", info.get("title"), info.get("location"), info.get("additionalLocations"), info.get("jobReqId"), info.get("externalUrl"))
    if info:
        text = S.html_to_text(info.get("jobDescription", ""))
        print("DESC:", text[:2000])
        job = S.Job("t", info.get("title",""), "NVIDIA", info.get("location",""), "u")
        print("title filter:", job.passes_title_filter(), "| degrees:", S.classify_degrees(info.get("jobDescription","")), "| cs:", S.is_cs_relevant_text(info.get("jobDescription","")))
        break
# scan all Israel postings' bulletFields
first = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
param, ids = S._workday_israel_facet(first.get("facets", []))
posts, off, total = [], 0, None
while total is None or off < total:
    d = S._workday_post(api, "NVIDIA", {"appliedFacets": {param: ids}, "limit": 20, "offset": off, "searchText": ""})
    total = d.get("total", 0) if total is None else total
    b = d.get("jobPostings", []);  posts += b; off += len(b)
    if not b: break
hits = [p for p in posts if "2030035" in json.dumps(p)]
print("in Israel list:", len(posts), "hits:", hits)
