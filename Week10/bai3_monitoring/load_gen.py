#!/usr/bin/env python3
"""Mixed traffic generator for SOA Week 10 Bai 3 (Prometheus + Grafana RED dashboard)."""

from __future__ import annotations

import argparse
import random
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor


def send_one(base_url: str) -> int:
    r = random.random()
    if r < 0.60:
        path = "/api/items"
    elif r < 0.72:
        path = "/api/bad-request"
    elif r < 0.82:
        path = "/api/error"
    else:
        delay = random.uniform(1.15, 1.6)
        path = f"/api/slow?delay={delay:.2f}"

    url = f"{base_url.rstrip('/')}{path}"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            resp.read()
            return resp.status
    except urllib.error.HTTPError as err:
        return err.code
    except Exception:
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate mixed HTTP traffic for RED monitoring.")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Target Flask API base URL")
    parser.add_argument("--duration", type=int, default=85, help="Duration in seconds (default: 85)")
    parser.add_argument("--workers", type=int, default=4, help="Concurrent worker threads (default: 4)")
    args = parser.parse_args()

    print(f"Generating mixed traffic to {args.base_url} for {args.duration}s with {args.workers} workers...")
    counts: Counter[int] = Counter()
    deadline = time.time() + args.duration

    def worker_loop() -> Counter[int]:
        local: Counter[int] = Counter()
        while time.time() < deadline:
            code = send_one(args.base_url)
            local[code] += 1
            time.sleep(random.uniform(0.05, 0.15))
        return local

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(worker_loop) for _ in range(args.workers)]
        for fut in futures:
            counts.update(fut.result())

    total = sum(counts.values())
    print(f"Done! Sent {total} requests. Status distribution: {dict(sorted(counts.items()))}")


if __name__ == "__main__":
    main()
