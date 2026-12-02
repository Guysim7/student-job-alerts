import sys
sys.path.insert(0, ".")
import scraper as S
for name in ["Microsoft", "NVIDIA"]:
    jobs = S.SCRAPERS[name]()
    print(f"== {name}: kept {len(jobs)}")
    for j in jobs: print(f"   KEEP {j.job_id} [{j.degree_label()}] {j.title} | {j.url}")
