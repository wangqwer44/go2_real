"""Check recorded SimpleVLN answers against the Go2 decoder without starting a server."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from .policy import STEP_NAMES, first_step


def audit(folder):
    counts = Counter()
    rejected = 0
    for path in sorted(folder.glob("*.json")):
        try:
            answer = json.loads(path.read_text())["answer"]
            counts[STEP_NAMES[first_step(answer)]] += 1
        except (KeyError, TypeError, ValueError) as exc:
            rejected += 1
            print(f"{path.name} rejected: {exc}", file=sys.stderr)
    return {"accepted": sum(counts.values()), "rejected": rejected, "first_steps": dict(counts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requests", type=Path, help="requests/ directory from a completed DUMP=1 evaluation")
    args = parser.parse_args()
    report = audit(args.requests)
    if not (report["accepted"] or report["rejected"]):
        parser.error("no JSON requests found")
    print(json.dumps(report))
    return int(report["rejected"] > 0)


if __name__ == "__main__":
    sys.exit(main())
