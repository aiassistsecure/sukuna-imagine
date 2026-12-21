"""Local, single-writer prediction sessions with explicit confirmation and replay."""

import json
import os
import tempfile
from pathlib import Path

import torch

from .data import CFG, H, canonical, digest, payload, prefix
from .memory import Bank
from .model import Predictor, fingerprint


class Session:
    def __init__(self, model, bank, threshold=0.5):
        self.model = model.eval()
        self.bank = bank
        self.weights = fingerprint(model.state_dict())
        self.threshold = threshold
        self.events = []
        self.pending = {}
        self.confirmed = {}

    def record(self, event):
        data = canonical(event)
        self.events.append(data)
        return json.loads(data)

    @torch.no_grad()
    def predict(self, text, h):
        if h not in H:
            raise ValueError("unknown horizon")
        q = self.model.query([prefix(text)], [h])
        ranking = self.bank.rank(q, h)[0]
        status = (
            "abstain"
            if not ranking or ranking[0]["score"] < self.threshold
            else "prediction"
        )
        body = {
            "prefix": text,
            "cutoff": len(text.encode()),
            "input_hash": digest(text),
            "horizon": h,
            "weights": self.weights,
            "memory": self.bank.hash,
            "config": digest([CFG, self.threshold, self.bank.enabled]),
            "tokenizer": digest("utf8-v1"),
            "ranked": ranking,
            "status": status,
        }
        key = digest(body)
        # Same prediction has the same receipt regardless of request time.
        self.pending[key] = canonical(body)
        return self.record(dict(op="predict", prediction_id=key, **body))

    def reveal(self, key, actual):
        body = json.loads(self.pending[key])
        payload(body["horizon"], actual)
        if key in self.confirmed:
            raise ValueError("already revealed")
        correct = (
            body["status"] == "prediction" and body["ranked"][0]["outcome"] == actual
        )
        self.confirmed[key] = canonical(actual)
        return self.record(
            {"op": "reveal", "prediction_id": key, "actual": actual, "correct": correct}
        )

    @torch.no_grad()
    def commit_observation(self, key, split="train"):
        body = json.loads(self.pending[key])
        actual = json.loads(self.confirmed[key])
        if body["memory"] != self.bank.hash:
            raise ValueError("stale snapshot")
        h, text = body["horizon"], body["prefix"]
        credit = None
        if body["status"] == "prediction" and body["ranked"][0]["outcome"] == actual:
            credit = body["ranked"][0]["slot"]
        receipt = self.bank.insert(
            text,
            h,
            actual,
            self.model.query([text], [h])[0],
            self.model.outcome([payload(h, actual)])[0],
            split,
            credit,
        )
        del self.pending[key]
        del self.confirmed[key]
        return self.record({"op": "commit", "prediction_id": key, "receipt": receipt})

    def save(self, path):
        path = Path(path)
        state = {
            "model": self.model.state_dict(),
            "weights": self.weights,
            "bank": self.bank.state_dict(),
            "slots": self.bank.slots,
            "initial": self.bank.initial,
            "enabled": self.bank.enabled,
            "memory": self.bank.hash,
            "log": self.bank.log,
            "threshold": self.threshold,
            "config": digest(CFG),
            "events": self.events,
            "pending": self.pending,
            "confirmed": self.confirmed,
        }
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
        try:
            torch.save(state, tmp)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    @classmethod
    def load(cls, path, device, frozen=True):
        data = torch.load(path, map_location="cpu", weights_only=True)
        model = Predictor()
        model.load_state_dict(data["model"])
        bank = Bank(data["slots"], data["initial"])
        bank.load_state_dict(data["bank"])
        bank.log = data["log"]
        bank.enabled = data["enabled"]
        bank.hash = fingerprint(bank.state_dict())
        bank.frozen = frozen
        result = cls(model.to(device), bank.to(device), data["threshold"])
        if (data["config"], data["weights"], data["memory"]) != (
            digest(CFG),
            result.weights,
            bank.hash,
        ):
            raise ValueError("checkpoint mismatch")
        result.events = data["events"]
        result.pending = data["pending"]
        result.confirmed = data["confirmed"]
        return result
