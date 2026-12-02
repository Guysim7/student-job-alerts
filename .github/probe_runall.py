import sys, time
sys.path.insert(0, ".")
import scraper
names = sys.argv[1:]
for n in names:
    t=time.time()
    try:
        jobs = getattr(scraper, n)()
        print(f"OK   {n}: {len(jobs)} jobs ({time.time()-t:.0f}s)", *[f"\n     - {j.title} | {j.location if hasattr(j,'location') else ''}" for j in jobs[:3]], flush=True)
    except Exception as e:
        print(f"FAIL {n}: {type(e).__name__}: {e}", flush=True)
