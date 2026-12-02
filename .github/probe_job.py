import sys
sys.path.insert(0, ".")
import scraper as S
api = S.WORKDAY_SITES["NVIDIA"]["api"]
for q in ["JR2030553", "JR2030035"]:
    d = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
    print(f"search {q!r}: total", d.get("total"), [(p["title"], p.get("locationsText")) for p in d.get("jobPostings", [])])
