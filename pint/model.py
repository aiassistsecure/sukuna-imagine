"""FP32 retrieval and independent byte-level autoregressive comparison."""

import os
import random

import torch
from torch import nn
from torch.nn import functional as F

from .data import CFG, SEED, H, digest, prefix


def setup(device):
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    if device == "cuda" and (
        not torch.cuda.is_available() or "V100" not in torch.cuda.get_device_name(0)
    ):
        raise RuntimeError("V100 required for this run. No CPU fallback.")
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    random.seed(SEED)
    torch.manual_seed(SEED)
    return torch.device(device)


def fingerprint(state):
    return digest(
        [
            (
                key,
                str(x.dtype),
                list(x.shape),
                digest(x.detach().cpu().contiguous().numpy().tobytes()),
            )
            for key, x in sorted(state.items())
        ]
    )


def pack(sequences, device):
    return torch.nn.utils.rnn.pad_sequence(
        [torch.tensor(s, dtype=torch.long) for s in sequences],
        batch_first=True,
        padding_value=256,
    ).to(device)


class Predictor(nn.Module):
    def __init__(self):
        super().__init__()
        self.embed = nn.Embedding(272, 64, padding_idx=256)
        self.encoder = nn.GRU(64, 128, batch_first=True)
        self.horizon = nn.Embedding(len(H), 16)
        self.project = nn.Linear(144, 64)
        self.target = nn.Linear(128, 64)
        self.keys = nn.Parameter(torch.randn(64, 64) * 0.2)
        self.values = nn.Parameter(torch.randn(64, 64) * 0.2)
        self.fuse = nn.Linear(128, 64)
        self.count = sum(p.numel() for p in self.parameters())
        if self.count > CFG["budget"]["max_total_parameters"]:
            raise ValueError("parameter budget")
        self.associative = True

    @property
    def device(self):
        return self.keys.device

    def encode(self, texts):
        seqs = [list(prefix(t).encode()) for t in texts]
        x = pack(seqs, self.device)
        out, _ = self.encoder(self.embed(x))
        mask = (x != 256).unsqueeze(-1)
        mean = (out * mask).sum(1) / mask.sum(1)
        last = out[torch.arange(len(seqs), device=self.device), (x != 256).sum(1) - 1]
        return mean + 0.15 * last

    def query(self, texts, horizons):
        ids = torch.tensor([H.index(h) for h in horizons], device=self.device)
        q = self.project(torch.cat((self.encode(texts), self.horizon(ids)), 1))
        a = (
            (q @ self.keys.T / 8).softmax(-1) @ self.values
            if self.associative
            else torch.zeros_like(q)
        )
        return F.normalize(self.fuse(torch.cat((q, a), 1)), dim=1)

    def outcome(self, texts):
        return F.normalize(self.target(self.encode(texts)), dim=1)


class NextByte(nn.Module):
    """Independent causal GRU. Score the same candidates by conditional likelihood."""

    def __init__(self):
        super().__init__()
        self.embed = nn.Embedding(272, 64, padding_idx=256)
        self.gru = nn.GRU(64, 128, batch_first=True)
        self.out = nn.Linear(128, 272)
        self.count = sum(p.numel() for p in self.parameters())

    def scores(self, texts, horizons, ys):
        prompts = [
            [258 + H.index(h), *t.encode(), 261] for t, h in zip(texts, horizons)
        ]
        x = pack(
            [p + list(y.encode()) + [257] for p, y in zip(prompts, ys)],
            self.embed.weight.device,
        )
        logits = self.out(self.gru(self.embed(x[:, :-1]))[0])
        mask = (
            torch.arange(1, x.size(1), device=x.device)[None, :]
            >= torch.tensor(list(map(len, prompts)), device=x.device)[:, None]
        )
        labels = x[:, 1:].masked_fill(~mask, 256)
        losses = F.cross_entropy(
            logits.transpose(1, 2), labels, ignore_index=256, reduction="none"
        )
        return -losses.sum(1) / (labels != 256).sum(1)
