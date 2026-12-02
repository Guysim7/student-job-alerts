import re, sys
sys.path.insert(0, ".")
import scraper as S
site = S.WORKDAY_SITES["NVIDIA"]; api = site["api"]
first = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
param, ids = S._workday_israel_facet(first.get("facets", []))
posts, off, total = [], 0, None
while total is None or off < total:
    d = S._workday_post(api, "NVIDIA", {"appliedFacets": {param: ids}, "limit": 20, "offset": off, "searchText": ""})
    total = d.get("total", 0) if total is None else total
    b = d.get("jobPostings", [])
    if not b: break
    posts += b; off += len(b)
print("total Israel:", len(posts))
pat = re.compile(r"grad|junior|jr\.?\b|student|intern|universit|college|entry|early|trainee|apprentic|young|fresh|summer|co-?op|beginner|associate", re.I)
for p in posts:
    if pat.search(p["title"]):
        print("  MATCH:", p["title"], "|", p.get("locationsText"), "|", p.get("postedOn"))
# also global keyword searches, show Israel-located ones
for q in ["student", "intern", "new college grad", "graduate"]:
    d = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
    print(f"search {q!r}: total {d.get('total')}", [ (p['title'], p.get('locationsText')) for p in d.get('jobPostings', []) if 'israel' in (p.get('locationsText') or '').lower() or 'Locations' in (p.get('locationsText') or '')][:15])
