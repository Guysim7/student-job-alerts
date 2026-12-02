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
