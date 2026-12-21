"""Summarize measured pilot gates from a finished run directory."""

import json
import sys
from pathlib import Path

from .data import CFG, H, digest, pilot


def summary(report):
    models = report["models"]
    selected = report["selected"]
    p = models[selected]
    baselines = ("majority", "suffix", "trigram", "next_byte", "prefix")
    cutoffs = ("25", "50", "75", "100")

    def total(model, pct):
        return sum(model[pct][h]["hits"] for h in H) / sum(
            model[pct][h]["n"] for h in H
        )

    def gain(pct):
        return total(p, pct) - max(total(models[m], pct) for m in baselines)

    comparison = {pct: gain(pct) for pct in cutoffs}

    def machine(model):
        return model["100"]["machine_state"]["top1"]

    advantage = machine(p) - max(machine(models[m]) for m in baselines)
    passed_early = any(
        gain(c) > 0 and all(gain(later) >= -0.02 for later in cutoffs[i + 1 :])
        for i, c in enumerate(cutoffs[:-1])
    )
    return {
        "selected": selected,
        "parameter_budget": report["training"]["parameters"]
        <= CFG["budget"]["max_total_parameters"],
        "manifest_matches": report["corpus"]["manifest"] == digest(pilot())
        and not report["corpus"]["rejects"],
        "retained_top1_ge_95pct": p["recall"]["top1"] >= 0.95,
        "known_75pct_top3_ge_80pct": p["75"]["known"]["top3"] >= 0.8,
        "machine_100pct_gain": advantage,
        "machine_gain_ge_5pp": advantage >= 0.05,
        "early_gain": comparison,
        "early_gain_with_later_floor": passed_early,
        "v100_measured": report["hardware"]["device"] == "cuda"
        and "V100" in report["hardware"].get("name", ""),
        "blinded_semantic_review": "pending",
        "exact_counts": {
            m: {
                pct: [
                    sum(model[pct][h][key] for h in H)
                    for key in ("hits", "n", "accepted_hits", "answered")
                ]
                for pct in cutoffs
            }
            for m, model in models.items()
        },
    }


if __name__ == "__main__":
    print(
        json.dumps(
            summary(json.loads((Path(sys.argv[1]) / "report.json").read_text())),
            indent=2,
        )
    )
