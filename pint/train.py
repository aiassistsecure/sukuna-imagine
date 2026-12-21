"""Both models learn from the same observed train split and cutoffs."""

import copy
import random
import time

import torch
from torch.nn import functional as F

from .data import CFG, SEED, cut, payload
from .model import NextByte, Predictor


def fit(rows, device, epochs, ar=False):
    torch.manual_seed(SEED)
    model = (NextByte() if ar else Predictor()).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=CFG["training"]["learning_rate"])
    rng = random.Random(SEED)
    train = [r for r in rows if r["split"] == "train"]
    valid = [r for r in rows if r["split"] == "validation"]
    labels = sorted({(r["horizon"], payload(r["horizon"], r["actual"])) for r in train})
    history = []
    best = float("inf")
    size = CFG["training"]["batch_size"]
    start = time.perf_counter()
    for epoch in range(epochs):
        rng.shuffle(train)
        metrics = {}
        for learning, source in [(True, train), (False, valid)]:
            model.train(learning)
            total = 0
            with torch.set_grad_enabled(learning):
                for i in range(0, len(source), size):
                    batch = source[i : i + size]
                    hs = [r["horizon"] for r in batch]
                    texts = [
                        cut(r, rng.choice([25, 50, 75, 100]) if learning else 75)
                        for r in batch
                    ]
                    ys = [payload(h, r["actual"]) for h, r in zip(hs, batch)]
                    if ar:
                        loss = -model.scores(texts, hs, ys).mean()
                    else:
                        # One column per unique observed outcome. No duplicate false negatives.
                        scores = (
                            12
                            * model.query(texts, hs)
                            @ model.outcome([y for _, y in labels]).T
                        )
                        mask = torch.tensor(
                            [[a != h for a, _ in labels] for h in hs], device=device
                        )
                        gold = torch.tensor(
                            [labels.index(pair) for pair in zip(hs, ys)], device=device
                        )
                        loss = F.cross_entropy(
                            scores.masked_fill(mask, -torch.inf), gold
                        )
                    if not torch.isfinite(loss):
                        raise ValueError("nonfinite loss")
                    if learning:
                        opt.zero_grad()
                        loss.backward()
                        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                        opt.step()
                    total += float(loss.detach()) * len(batch)
            metrics["train" if learning else "validation"] = round(
                total / len(source), 6
            )
        history.append(metrics)
        print(type(model).__name__, epoch + 1, metrics, flush=True)
        if metrics["validation"] < best:
            best = metrics["validation"]
            snapshot = copy.deepcopy(model.state_dict())
            selected = epoch + 1
        if epoch + 1 >= 10 and epoch + 1 - selected >= 4:
            break
    model.load_state_dict(snapshot)
    model.eval()
    return model, {
        "history": history,
        "selected_epoch": selected,
        "parameters": model.count,
        "seconds": round(time.perf_counter() - start, 3),
    }
