import json, sys
sys.path.insert(0, ".")
import scraper as S
api = S.WORKDAY_SITES["NVIDIA"]["api"]
d = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "JR2030035"})
print("search total:", d.get("total"))
for p in d.get("jobPostings", []):
    print("POSTING:", json.dumps(p))
    info = S.http("GET", api[:-len("/jobs")] + p["externalPath"]).json().get("jobPostingInfo", {})
    print("LOCATION:", info.get("location"), "| ADDITIONAL:", info.get("additionalLocations"), "| country:", info.get("country"))
    print("TIME TYPE:", info.get("timeType"), "| start:", info.get("startDate"))
    text = S.html_to_text(info.get("jobDescription", ""))
    print("DESC:", text[:2500])
    job = S.Job("t", p["title"], "NVIDIA", p.get("locationsText",""), "u")
    print("title filter:", job.passes_title_filter(), "| degrees:", S.classify_degrees(info.get("jobDescription","")), "| cs:", S.is_cs_relevant_text(info.get("jobDescription","")))
# is it in the Israel facet results?
first = S._workday_post(api, "NVIDIA", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
param, ids = S._workday_israel_facet(first.get("facets", []))
d2 = S._workday_post(api, "NVIDIA", {"appliedFacets": {param: ids}, "limit": 20, "offset": 0, "searchText": "JR2030035"})
print("with Israel facet:", d2.get("total"), [p["title"] for p in d2.get("jobPostings", [])])
