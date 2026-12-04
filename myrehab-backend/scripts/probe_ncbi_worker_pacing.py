"""Probe deployed limiter across four independent workers; no external requests."""
import json
import os
import subprocess
import sys
import time

start = time.time() + 3
child = '''import time, sys, json
from app.services.rehab.ncbi_rate_limiter import get_ncbi_rate_limiter
limiter = get_ncbi_rate_limiter()
time.sleep(max(0, float(sys.argv[1]) - time.time()))
limiter.acquire_sync()
print(json.dumps({'granted_at':time.time(),'interval':limiter.min_interval,'implementation':type(limiter).__name__}))
'''
workers = [subprocess.Popen([sys.executable, '-c', child, str(start)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
rows = []
for worker in workers:
    out, err = worker.communicate(timeout=30)
    assert worker.returncode == 0, err
    rows.append(json.loads(out))
rows.sort(key=lambda row: row['granted_at'])
gaps = [b['granted_at']-a['granted_at'] for a,b in zip(rows,rows[1:])]
print(json.dumps({'workers':rows,'gaps_seconds':gaps,'passed':all(g >= rows[0]['interval'] * .95 for g in gaps)}), flush=True)
assert all(g >= rows[0]['interval'] * .95 for g in gaps), 'Independent workers multiply the NCBI request budget'
