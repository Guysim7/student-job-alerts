import sys, time
sys.path.insert(0, ".")
import scraper as S
for name, fn in S.SCRAPERS.items():
    t = time.time()
    try:
        jobs = fn()
        print(f"== {name}: kept {len(jobs)} ({time.time()-t:.0f}s)")
        for j in jobs:
            print(f"   KEEP  [{j.degree_label()}] {j.title} | {j.url[:90]}")
    except Exception as e:
        print(f"== {name}: FAILED {e}")
print("cache entries:", len(S._REQUIREMENTS_CACHE))
# diagnostics: student-ish titles in Workday Israel postings
for label in S.WORKDAY_SITES:
    site = S.WORKDAY_SITES[label]
    first = S._workday_post(site["api"], label, {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "student"})
    param, ids = S._workday_israel_facet(first.get("facets", []))
    d = S._workday_post(site["api"], label, {"appliedFacets": {param: ids}, "limit": 20, "offset": 0, "searchText": "student"})
    print(label, "searchText=student in Israel:", d.get("total"), [p["title"] for p in d.get("jobPostings", [])][:20])
