"""Seeded observation fixtures. Only prefix and requested horizon reach the network."""

import hashlib
import json
import random
import re
from pathlib import Path

CFG = json.loads(Path(__file__).with_name("config.json").read_text())
H = CFG["horizons"]
SEED = CFG["seed"]
ARCH = CFG["architecture"]


def canonical(x):
    return json.dumps(
        x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def digest(x):
    return hashlib.blake2b(
        x if isinstance(x, bytes) else canonical(x).encode(), digest_size=32
    ).hexdigest()


def payload(h, value):
    if h not in H:
        raise ValueError("unknown horizon")
    if h == "machine_state":
        if (
            not isinstance(value, dict)
            or set(value) != {"state"}
            or type(value["state"]) is not int
        ):
            raise ValueError("expected integer state")
        value = canonical(value)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode()) > ARCH["max_outcome_bytes"]
    ):
        raise ValueError("empty or oversized outcome")
    return value


def prefix(text):
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text.encode()) > ARCH["context_bytes"]
    ):
        raise ValueError("empty or oversized prefix")
    return text


def cut(row, percent):
    return row["context"][: max(1, len(row["context"]) * percent // 100)]


# Every group has two related episodes. Families occupy whole splits.
FAMILIES = [
    [
        "please help with",
        "I need some help with",
        "can you help with",
        "my question concerns",
        "could we discuss",
        "I am asking about",
        "I want help with",
    ],
    ["let us talk about", "I have a question about"],
    ["I wanted to check on", "could you advise me on"],
]
CASES = [
    ("a later time", "Can we move the appointment?", "My schedule changed."),
    ("a first visit", "What should I expect?", "I have never been there."),
    ("the price", "How much will it cost?", "I need an estimate first."),
    ("the location", "Where should I park?", "I am driving there."),
    ("a cancellation", "Can you cancel my appointment?", "I cannot make it."),
]
WORDS = [
    "morning",
    "evening",
    "weekend",
    "weekday",
    "summer",
    "autumn",
    "spring",
    "winter",
    "holiday",
    "afternoon",
]


def simulate(text):
    fields = dict(re.findall(r"(level|step)=(-?\d+)", text))
    return {"state": (int(fields["level"]) + int(fields["step"])) % 5}


def pilot():
    rng = random.Random(SEED)
    rows = []
    for split_id, (split, count) in enumerate(
        zip(("train", "validation", "test"), (350, 75, 75))
    ):
        for i in range(count):
            family = i % len(FAMILIES[split_id])
            group = f"{split_id}-{i}"
            word = WORDS[(i // 5) % 10]
            variant = i // 50
            # Each of the two domains receives the same group split.
            feature, question, reason = CASES[i % len(CASES)]
            h = H[(i // 5 + variant) % 2]
            context = f"{FAMILIES[split_id][family]} {feature} for a {word} visit in {['May', 'June', 'July', 'August', 'April', 'March', 'October'][variant]}."
            actual = question if h == "sentence" else reason + " " + question
            if split == "test" and i % 10 == 0:
                actual = (
                    "One more thing. " + actual
                    if h == "paragraph"
                    else "Could we find another date?"
                )
            step = rng.choice([-2, -1, 1, 2])
            machine = f"level={rng.randrange(5)} step={step} {['sensor', 'meter', 'probe'][split_id]}={i:03d} tick={rng.randrange(100)}"
            for kind, text, target in [
                (h, context, actual),
                ("machine_state", machine, simulate(machine)),
            ]:
                rows.append(
                    {
                        "group": group,
                        "family": f"{split_id}-{family}-{kind}",
                        "split": split,
                        "horizon": kind,
                        "context": text,
                        "cutoff": len(text.encode()),
                        "source": "simulator-v1"
                        if kind == "machine_state"
                        else "fixture-v1",
                        "actual": target,
                        "observed_at": len(text.encode()) + 1,
                        "evidence": digest([text, kind, target]),
                    }
                )
    rng.shuffle(rows)
    return rows


def admit(rows):
    """Fail closed on partial or contaminated manifests. Return rejection reasons."""
    seen = {}
    rejects = []
    for index, r in enumerate(rows):
        try:
            h, text, y = r["horizon"], prefix(r["context"]), r["actual"]
            payload(h, y)
            if r["cutoff"] != len(text.encode()) or r["observed_at"] <= r["cutoff"]:
                raise ValueError("cutoff")
            if (
                r["split"] not in ("train", "validation", "test")
                or not r["group"]
                or not r["family"]
            ):
                raise ValueError("lineage")
            if r["evidence"] != digest([text, h, y]):
                raise ValueError("observation changed")
            if h == "machine_state":
                if r["source"] != "simulator-v1" or simulate(text) != y:
                    raise ValueError("simulator mismatch")
            elif r["source"] != "fixture-v1":
                raise ValueError("unrecognized language source")
            norm = re.sub(r"[\W_]+", " ", text.casefold()).strip()
            for key in (
                ("group", r["group"]),
                ("family", r["family"]),
                ("raw", digest(text)),
                ("norm", digest(norm)),
            ):
                if key in seen and (
                    key[0] in ("raw", "norm") or seen[key] != r["split"]
                ):
                    raise ValueError("duplicate or split leakage: " + key[0])
                seen[key] = r["split"]
        except (ValueError, TypeError, KeyError) as exc:
            rejects.append((index, str(exc)))
    return {
        "total": len(rows),
        "admitted": len(rows) - len(rejects),
        "rejects": rejects,
        "unprocessed": 0,
        "seed": SEED,
        "manifest": digest(rows),
    }
