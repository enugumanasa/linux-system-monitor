#!/usr/bin/env python3
"""Burn CPU on purpose so you can watch the monitor raise an alert.

    python3 simulate_load.py --seconds 15          # all cores
    python3 simulate_load.py --seconds 15 --workers 2

In a second terminal:  python3 monitor.py watch --interval 3
"""

import argparse
import multiprocessing as mp
import time


def burn(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        sum(i * i for i in range(10_000))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate CPU load for testing.")
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--workers", type=int, default=mp.cpu_count())
    args = parser.parse_args()

    print(f"Burning CPU on {args.workers} worker(s) for {args.seconds:g}s ...")
    procs = [mp.Process(target=burn, args=(args.seconds,)) for _ in range(args.workers)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    print("Done.")


if __name__ == "__main__":
    main()
