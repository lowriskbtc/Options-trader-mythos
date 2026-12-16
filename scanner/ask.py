"""Claude's reads, on request: python -m scanner.ask --market both

Reads the latest scan results, asks Claude once per market for a read of each setup, and saves
them in docs/data/claude_reads.json with the time and each setup's status. Scans never call
Claude; they and the dashboard show a saved read while its setup keeps the same status and the
read is fresh (24 hours for options, 6 for perps), and the free built-in read otherwise.
"""
import argparse
import datetime as dt
import json
import os
import sys

from . import config as C
from . import insights

PERPS_PATH = "docs/data/perps.json"


def _reads_for(market, results):
    if market == "options":
        return insights.claude_reads(results), "ticker"
    from perps import reads
    return reads.claude_reads(results), "coin"


def ask(market, results, now):
    """{"at", "reads": {"scan:name": {read, at, status, price}}} for every setup Claude read."""
    ai, name = _reads_for(market, results)
    at = now.isoformat()
    out = {}
    for key, scan in results.get("scans", {}).items():
        for h in scan.get("hits", []):
            r = ai.get(h[name])
            if r:
                live = h.get("live") or {}
                out[f"{key}:{h[name]}"] = {"read": r, "at": at, "status": h.get("status") or "ready",
                                           "price": live.get("price") or live.get("mid") or h["metrics"]["price"]}
    return {"at": at, "scan_at": results.get("generated_at"), "reads": out}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", choices=["both", "options", "perps"], default="both")
    ap.add_argument("--out", default=insights.READS_PATH)
    a = ap.parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY isn't set: add it as a repository secret to get Claude's reads.")
    try:
        with open(a.out) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    now = dt.datetime.now(dt.timezone.utc)
    paths = {"options": C.OUTPUT_PATH, "perps": PERPS_PATH}
    failed = []
    for market in (["options", "perps"] if a.market == "both" else [a.market]):
        try:
            with open(paths[market]) as f:
                results = json.load(f)
        except (OSError, ValueError):
            print(f"{market}: no scan results yet")
            continue
        n = sum(len(s.get("hits", [])) for s in results.get("scans", {}).values())
        if not n:
            print(f"{market}: no setups to read")
            saved[market] = {"at": now.isoformat(), "scan_at": results.get("generated_at"), "reads": {}}
            continue
        try:
            saved[market] = ask(market, results, now)
            print(f"{market}: Claude read {len(saved[market]['reads'])} of {n} setups")
        except Exception as e:
            print(f"{market}: Claude reads failed ({type(e).__name__}: {e})")
            failed.append(market)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(saved, f, separators=(",", ":"))
    if failed:
        sys.exit(f"Claude reads failed for {', '.join(failed)}")


if __name__ == "__main__":
    main()
