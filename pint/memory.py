"""Single-writer memory. Run-local audit log stays with the private checkpoint."""

import json

import torch
from torch import nn

from .data import CFG, H, canonical, digest, payload, prefix
from .model import fingerprint


class Bank(nn.Module):
    def __init__(self, slots=512, enabled=False):
        super().__init__()
        if not 1 <= slots <= CFG["budget"]["max_internal_memory_slots"]:
            raise ValueError("invalid slot budget")
        self.slots = slots
        for key, width, dtype in [
            ("K", 64, torch.float32),
            ("V", 64, torch.float32),
            ("P", 256, torch.uint8),
        ]:
            self.register_buffer(key, torch.zeros(slots, width, dtype=dtype))
        for key in ("length", "kind", "created", "uses", "last", "valid", "pinned"):
            self.register_buffer(
                key,
                torch.zeros(
                    slots,
                    dtype=torch.bool if key in ("valid", "pinned") else torch.long,
                ),
            )
        self.register_buffer("identity", torch.zeros(slots, 32, dtype=torch.uint8))
        self.enabled = enabled
        self.initial = enabled
        self.frozen = False
        self.log = []
        self.hash = fingerprint(self.state_dict())

    def size_bytes(self):
        return sum(x.element_size() * x.numel() for x in self.buffers())

    def value(self, i):
        text = bytes(self.P[i, : int(self.length[i])].tolist()).decode()
        return json.loads(text) if int(self.kind[i]) == 2 else text

    def candidates(self, n=1):
        if type(n) != int or n <= 0 or n > self.slots:
            raise ValueError("invalid collection budget")
        eligible = torch.where(self.valid & ~self.pinned)[0].tolist()
        return sorted(
            eligible,
            key=lambda i: (
                int(self.uses[i]),
                int(self.last[i]),
                int(self.created[i]),
                i,
            ),
        )[:n]

    def collect(self, preview):
        if not self.enabled:
            raise RuntimeError("GC_DISABLED")
        if (
            not isinstance(preview, list)
            or not preview
            or any(type(i) != int for i in preview)
            or preview != self.candidates(len(preview))
        ):
            raise ValueError("stale or empty preview")
        return self._transact({"op": "collect", "slots": preview})

    def toggle(self, on):
        if type(on) != bool:
            raise ValueError("expected boolean")
        return self._transact({"op": "toggle", "on": on})

    def pin(self, i, on=True):
        if (
            type(on) != bool
            or type(i) != int
            or not 0 <= i < self.slots
            or not self.valid[i]
        ):
            raise ValueError("unknown slot or pin state")
        return self._transact({"op": "pin", "slot": i, "on": on})

    def insert(self, text, h, y, k, v, split="train", credit=None):
        if split != "train":
            raise ValueError("held-out write")
        prefix(text)
        payload(h, y)

        def vector(t):
            if t.shape != (64,) or not torch.isfinite(t).all():
                raise ValueError("invalid encoding")
            return t.detach().float().cpu().tolist()

        return self._transact(
            {
                "op": "insert",
                "text": text,
                "h": h,
                "y": y,
                "k": vector(k),
                "v": vector(v),
                "credit": credit,
            }
        )

    @torch.no_grad()
    def _transact(self, action):
        if self.frozen:
            raise RuntimeError("FROZEN")
        action = json.loads(canonical(action))
        op = action["op"]
        seq = len(self.log) + 1
        enabled = self.enabled
        victims = []
        slot = None
        # Stage edits on cloned buffers. Failed overflow leaves every byte unchanged.
        state = {name: x.clone() for name, x in self.named_buffers()}

        def tensor(x, dtype=torch.long):
            return torch.tensor(x, dtype=dtype, device=self.K.device)

        if op == "toggle":
            enabled = action["on"]
        elif op == "pin":
            state["pinned"][action["slot"]] = action["on"]
        elif op == "collect":
            victims = action["slots"]
            if not enabled or not victims or victims != self.candidates(len(victims)):
                raise RuntimeError("invalid collection")
        elif op == "insert":
            if (
                sum(e["receipt"]["op"] == "insert" for e in self.log)
                >= CFG["budget"]["max_memory_records"]
            ):
                raise RuntimeError("OBSERVATION_LIMIT")
            record = digest([action["text"], action["h"], action["y"]])
            identity = tensor(list(bytes.fromhex(record)), torch.uint8)
            matches = torch.where(self.valid & (self.identity == identity).all(1))[
                0
            ].tolist()
            free = torch.where(~self.valid)[0].tolist()
            credit = action["credit"]
            if credit is not None:
                if (
                    not 0 <= credit < self.slots
                    or not self.valid[credit]
                    or self.value(credit) != action["y"]
                    or self.kind[credit] != H.index(action["h"])
                ):
                    raise ValueError("invalid confirmation")
                state["uses"][credit] += 1
                state["last"][credit] = seq
            if matches:
                slot = matches[0]
            else:
                if not free and enabled:
                    # Protect a just-confirmed contributing slot until this mutation completes.
                    victims = [i for i in self.candidates(self.slots) if i != credit][
                        :1
                    ]
                if not free and not victims:
                    raise RuntimeError("MEMORY_FULL")
                slot = (free or victims)[0]
        else:
            raise ValueError("unknown operation")
        retired = []
        for i in victims:
            retired.append(
                {
                    "slot": i,
                    "record": bytes(self.identity[i].tolist()).hex(),
                    "priority": [
                        int(self.uses[i]),
                        int(self.last[i]),
                        int(self.created[i]),
                        i,
                    ],
                }
            )
            for x in state.values():
                x[i].zero_()
        if op == "insert" and not matches:
            raw = payload(action["h"], action["y"]).encode()
            state["K"][slot] = tensor(action["k"], torch.float32)
            state["V"][slot] = tensor(action["v"], torch.float32)
            state["P"][slot, : len(raw)] = tensor(list(raw), torch.uint8)
            state["identity"][slot] = identity
            for key, val in {
                "length": len(raw),
                "kind": H.index(action["h"]),
                "created": seq,
                "valid": True,
            }.items():
                state[key][slot] = val
        receipt = {
            "sequence": seq,
            "op": op,
            "slot": slot,
            "retired": retired,
            "enabled": enabled,
            "policy": CFG["memory_gc"]["policy_version"],
            "before": self.hash,
            "after": fingerprint(state),
            "previous": self.log[-1]["id"] if self.log else None,
        }
        event = {"receipt": receipt, "action": action, "id": digest([receipt, action])}
        self.load_state_dict(state)
        self.enabled = enabled
        self.hash = receipt["after"]
        self.log.append(event)
        return json.loads(canonical(receipt))

    def replay(self, until=None):
        restored = Bank(self.slots, self.initial).to(self.K.device)
        for event in self.log[:until]:
            restored._transact(event["action"])
            if restored.log[-1] != event:
                raise ValueError("replay mismatch")
        return restored

    @torch.no_grad()
    def rank(self, q, h, top_k=5):
        ids = torch.where(self.valid & (self.kind == H.index(h)))[0]
        if not len(ids):
            return [[] for _ in q]
        sim = q @ self.K[ids].T
        chosen = sim.argsort(dim=1, descending=True, stable=True)[:, :top_k]
        idx = ids[chosen]
        strength = sim.gather(1, chosen)
        v = self.V[idx]
        read = ((strength * 12).softmax(1).unsqueeze(-1) * v).sum(1)
        logits = 12 * strength + 2 * (v * read.unsqueeze(1)).sum(-1)
        results = []
        for slots, scores in zip(idx.tolist(), logits.tolist()):
            # Collapse identical continuations before normalizing the ranking.
            best = {}
            for i, score in zip(slots, scores):
                y = self.value(i)
                key = canonical(y)
                if key not in best or (score, -i) > (best[key][0], -best[key][1]):
                    best[key] = (score, i, y)
            ranked = sorted(best.values(), key=lambda r: (-r[0], r[1]))
            probs = torch.tensor([s for s, _, _ in ranked] + [10.0]).softmax(0).tolist()
            results.append(
                [
                    {"slot": i, "outcome": y, "score": p}
                    for (_, i, y), p in zip(ranked, probs)
                ]
            )
        return results
