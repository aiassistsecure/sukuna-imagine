"""Prepare a blinded continuation review and audit repeated evidence across splits."""

import csv
import json
import random
import sys
from difflib import SequenceMatcher
from pathlib import Path

from .data import SEED, canonical, cut, digest, pilot


def prepare(out):
    episodes = pilot()
    test = {(r["group"], r["horizon"]): r for r in episodes if r["split"] == "test"}
    train = [r for r in episodes if r["split"] == "train"]
    audit = {}
    for h in ("sentence", "paragraph", "machine_state"):
        texts = [r["context"] for r in train if r["horizon"] == h]
        held = [r["context"] for r in test.values() if r["horizon"] == h]
        nearest = [
            max(SequenceMatcher(None, t, u).ratio() for u in texts) for t in held
        ]
        audit[h] = {
            "n": len(held),
            "similarity_at_least_90pct": sum(x >= 0.9 for x in nearest),
            "max_similarity": max(nearest),
        }

    def pair(t):
        return tuple(t.split()[:2])

    pairs = {pair(r["context"]) for r in train if r["horizon"] == "machine_state"}
    audit["machine_pairs_seen"] = sum(
        pair(r["context"]) in pairs
        for r in test.values()
        if r["horizon"] == "machine_state"
    )
    audit["manifest"] = digest(episodes)
    (out / "overlap.json").write_text(json.dumps(audit, indent=2))
    # Review both sources with identical context, no model names or rank scores.
    queue = []
    key = {}
    with (out / "predictions.jsonl").open() as f:
        for line in f:
            item = json.loads(line)
            if (
                item["model"] not in ("gc_off", "next_byte")
                or item["pct"] != 75
                or item["h"] == "machine_state"
            ):
                continue
            r = test[item["group"], item["h"]]
            candidate = item["ranked"][0]["outcome"] if item["ranked"] else ""
            code = digest([item["group"], item["h"], item["model"]])[:16]
            key[code] = item["model"]
            queue.append([code, cut(r, 75), item["h"], candidate, r["actual"], ""])
    random.Random(SEED).shuffle(queue)
    with (out / "blind.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["id", "prefix", "horizon", "candidate", "observed", "same_meaning_0_or_1"]
        )
        writer.writerows(queue)
    (out / "review_key.json").write_text(canonical(key))
    return audit


if __name__ == "__main__":
    print(prepare(Path(sys.argv[1])))
