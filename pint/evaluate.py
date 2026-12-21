"""Held-out comparison on fixed synthetic streams. No learning during measurement."""

import json
import math
import platform
import subprocess
import sys
import time
from collections import Counter, defaultdict
from difflib import SequenceMatcher

import torch

from .data import CFG, H, admit, canonical, cut, digest, payload, pilot
from .memory import Bank
from .model import setup
from .runtime import Session
from .train import fit


def unpack(h, y):
    return json.loads(y) if h == "machine_state" else y


def labels(rows, h):
    return sorted({payload(h, r["actual"]) for r in rows if r["horizon"] == h})


def normalize(scores, h):
    ordered = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    probs = torch.tensor([float(x[1]) for x in ordered]).softmax(0).tolist()
    return [{"outcome": unpack(h, y), "score": p} for (y, _), p in zip(ordered, probs)]


class Simple:
    """Suffix retrieval, majority and smoothed character trigram likelihood."""

    def __init__(self, train, h):
        self.rows = [
            (r["context"], payload(h, r["actual"])) for r in train if r["horizon"] == h
        ]
        self.freq = Counter(y for _, y in self.rows)
        self.trans = defaultdict(Counter)
        self.h = h
        for text, y in self.rows:
            s = text[-2:] + y + "\0"
            for i in range(2, len(s)):
                self.trans[s[i - 2 : i]][s[i]] += 1

    def run(self, text, mode):
        if mode == "majority":
            return normalize({y: math.log(n) for y, n in self.freq.items()}, self.h)
        if mode in ("suffix", "prefix"):
            scores = {}
            for a, y in self.rows:
                i = 0
                pairs = (
                    zip(a, text)
                    if mode == "prefix"
                    else zip(reversed(a), reversed(text))
                )
                for x, z in pairs:
                    if x != z:
                        break
                    i += 1
                scores[y] = max(scores.get(y, 0), i + int(a == text) * 256)
        else:
            scores = {}
            for y in self.freq:
                s = text[-2:] + y + "\0"
                cost = 0
                for i in range(2, len(s)):
                    c = self.trans.get(s[i - 2 : i], Counter())
                    cost += math.log((c[s[i]] + 1) / (c.total() + 257))
                scores[y] = cost / (len(y) + 1)
        return normalize(scores, self.h)


@torch.no_grad()
def populate(model, train, gc, slots):
    bank = Bank(slots, gc).to(model.device)
    denied = 0
    for i in range(0, len(train), 32):
        rs = train[i : i + 32]
        hs = [r["horizon"] for r in rs]
        keys = model.query([r["context"] for r in rs], hs)
        values = model.outcome([payload(h, r["actual"]) for h, r in zip(hs, rs)])
        for r, k, v in zip(rs, keys, values):
            try:
                bank.insert(
                    r["context"], r["horizon"], r["actual"], k, v, split=r["split"]
                )
            except RuntimeError as exc:
                if str(exc) != "MEMORY_FULL":
                    raise
                denied += 1
    bank.frozen = True
    return bank, {
        "occupied": int(bank.valid.sum()),
        "denied": denied,
        "reclaimed": sum(len(e["receipt"]["retired"]) for e in bank.log),
        "bytes": bank.size_bytes(),
        "log_bytes": len(canonical(bank.log).encode()),
        "hash": bank.hash,
    }


@torch.no_grad()
def predictions(model, bank, rows, pct, mode, train, ar=None):
    output = []
    for h in H:
        subset = [r for r in rows if r["horizon"] == h]
        if not subset:
            continue
        candidates = labels(train, h)
        simple = (
            Simple(train, h)
            if mode in ("majority", "suffix", "trigram", "prefix")
            else None
        )
        for i in range(0, len(subset), 32):
            rs = subset[i : i + 32]
            texts = [cut(r, pct) for r in rs]
            if simple:
                ranked = [simple.run(t, mode) for t in texts]
            elif mode == "next_byte":
                scores = ar.scores(
                    [t for t in texts for _ in candidates],
                    [h] * (len(rs) * len(candidates)),
                    candidates * len(rs),
                ).view(len(rs), -1)
                ranked = [
                    normalize(dict(zip(candidates, row)), h) for row in scores.tolist()
                ]
            else:
                q = model.query(texts, [h] * len(rs))
                if mode == "no_episodic":
                    scores = 12 * q @ model.outcome(candidates).T
                    ranked = [
                        normalize(dict(zip(candidates, row)), h)
                        for row in scores.tolist()
                    ]
                else:
                    ranked = bank.rank(q, h)
            # The observed label is consulted only after prediction.
            for r, text, rank in zip(rs, texts, ranked):
                output.append(
                    {
                        "group": r["group"],
                        "h": h,
                        "pct": pct,
                        "lead_bytes": len(r["context"].encode()) - len(text.encode()),
                        "known": payload(h, r["actual"]) in candidates,
                        "ranked": rank,
                        "actual": r["actual"],
                    }
                )
    return output


def metrics(items, threshold):
    n = len(items)
    if not n:
        return {"n": 0}
    hits = top3 = answered = accepted = 0
    error = overlap = 0
    bins = [[0, 0, 0.0] for _ in range(5)]
    for row in items:
        ranks, y = row["ranked"], row["actual"]
        p = ranks[0]["score"] if ranks else 0
        ok = bool(ranks and ranks[0]["outcome"] == y)
        hits += ok
        top3 += any(r["outcome"] == y for r in ranks[:3])
        if ranks and p >= threshold:
            answered += 1
            accepted += ok
        if ranks:
            overlap += SequenceMatcher(
                None, canonical(ranks[0]["outcome"]).encode(), canonical(y).encode()
            ).ratio()
        error += (p - int(ok)) ** 2
        b = bins[min(4, int(p * 5))]
        b[0] += 1
        b[1] += ok
        b[2] += p
    # Wilson interval for single-cutoff cells, descriptive only for correlated templates.
    freq = hits / n
    z = 1.96
    center = (freq + z * z / (2 * n)) / (1 + z * z / n)
    radius = (
        z * math.sqrt(freq * (1 - freq) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    )
    return {
        "n": n,
        "hits": hits,
        "top1": freq,
        "wilson95": [center - radius, center + radius],
        "top3": top3 / n,
        "coverage": answered / n,
        "answered": answered,
        "accepted_hits": accepted,
        "selective_accuracy": accepted / answered if answered else None,
        "correct_after_abstention": accepted / n,
        "top_label_brier": error / n,
        "bins": bins,
        "byte_similarity": overlap / n,
        "mean_lead_bytes": sum(r["lead_bytes"] for r in items) / n,
    }


def tune(validation):
    # Utility +1 correct, -1 incorrect, 0 abstain. Ties favor coverage.
    def utility(t):
        return sum(
            (1 if r["ranked"][0]["outcome"] == r["actual"] else -1)
            for r in validation
            if r["ranked"] and r["ranked"][0]["score"] >= t
        )

    return max([i / 20 for i in range(21)], key=utility)


def score(model, bank, rows, train, ar, mode, output):
    validation = [r for r in rows if r["split"] == "validation"]
    test = [r for r in rows if r["split"] == "test"]
    threshold = tune(predictions(model, bank, validation, 75, mode, train, ar))
    report = {"threshold": threshold}
    for pct in [25, 50, 75, 100]:
        start = time.perf_counter()
        items = predictions(model, bank, test, pct, mode, train, ar)
        cell = {"seconds": time.perf_counter() - start}
        for h in H:
            subset = [r for r in items if r["h"] == h]
            cell[h] = metrics(subset, threshold)
        cell["known"] = metrics([r for r in items if r["known"]], threshold)
        cell["novel"] = metrics([r for r in items if not r["known"]], threshold)
        report[str(pct)] = cell
        for item in items:
            output.write(
                canonical(dict(model=mode, threshold=threshold, **item)) + "\n"
            )
    return report


def run(out, device, epochs, slots, gc):
    device = setup(device)
    out.mkdir(parents=True, exist_ok=False)
    rows = pilot()
    manifest = admit(rows)
    (out / "manifest.json").write_text(canonical(manifest))
    if manifest["rejects"] or len(rows) != CFG["budget"]["pilot_episodes"]:
        raise ValueError("invalid corpus")
    train = [r for r in rows if r["split"] == "train"]
    device_info = {
        "device": str(device),
        "torch": str(torch.__version__),
        "python": platform.python_version(),
        "cuda": torch.version.cuda,
        "platform": platform.platform(),
        "threads": torch.get_num_threads(),
    }
    if device.type == "cuda":
        device_info.update(
            name=torch.cuda.get_device_name(),
            capability=torch.cuda.get_device_capability(),
            memory=torch.cuda.get_device_properties(0).total_memory,
            driver=subprocess.check_output(
                ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                text=True,
            ).strip(),
        )
    model, training = fit(rows, device, epochs)
    ar, baseline = fit(rows, device, epochs, True)
    report = {
        "hardware": device_info,
        "training": training,
        "baseline": baseline,
        "seed": CFG["seed"],
        "corpus": manifest,
        "slots": slots,
        "models": {},
        "memory": {},
        "config": digest(CFG),
    }
    with (out / "predictions.jsonl").open("w") as output:
        for enabled in [False, True]:
            name = "gc_on" if enabled else "gc_off"
            bank, info = populate(model, train, enabled, slots)
            report["memory"][name] = info
            result = score(model, bank, rows, train, ar, name, output)
            report["models"][name] = result
            session = Session(model, bank, result["threshold"])
            session.save(out / (name + ".pt"))
            # Exact recall fixture drawn only from still-resident train observations.
            resident = {
                bytes(bank.identity[i].tolist()).hex()
                for i in torch.where(bank.valid)[0].tolist()
            }
            recall = [
                r
                for r in train
                if digest([r["context"], r["horizon"], r["actual"]]) in resident
            ]
            result["recall"] = metrics(
                predictions(model, bank, recall, 100, name, train), session.threshold
            )
            result["all_train"] = metrics(
                predictions(model, bank, train, 100, name, train), session.threshold
            )
            if enabled == gc:
                active = bank
                active_name = name
        report["selected"] = active_name
        for mode in [
            "majority",
            "suffix",
            "prefix",
            "trigram",
            "next_byte",
            "no_episodic",
            "no_associative",
        ]:
            model.associative = mode != "no_associative"
            if not model.associative:
                ablated, _ = populate(model, train, gc, slots)
            report["models"][mode] = score(
                model,
                ablated if not model.associative else active,
                rows,
                train,
                ar,
                mode,
                output,
            )
        model.associative = True
    if device.type == "cuda":
        device_info.update(
            peak_allocated=torch.cuda.max_memory_allocated(),
            peak_reserved=torch.cuda.max_memory_reserved(),
        )
    if sys.platform != "win32":
        import resource

        device_info["max_rss_native_units"] = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss
    from .gates import summary

    (out / "gates.json").write_text(json.dumps(summary(report), indent=2))
    (out / "report.json").write_text(json.dumps(report, indent=2))
    print("Saved", out)
