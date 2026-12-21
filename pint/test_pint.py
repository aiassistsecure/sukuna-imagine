"""Run from repository root with python -m unittest pint.test_pint -v."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

from .__main__ import dispatch
from .data import H, admit, cut, digest, payload, pilot
from .evaluate import metrics
from .memory import Bank
from .model import Predictor, fingerprint, setup
from .runtime import Session


def setUpModule():
    setup("cpu")


def add(bank, n, credit=None):
    x = torch.ones(64) * (n + 1)
    return bank.insert(str(n), "sentence", f"item {n % 2}", x, x, credit=credit)


class MemoryTests(unittest.TestCase):
    def test_full_size_off(self):
        b = Bank()
        for i in range(512):
            add(b, i)
        before = b.hash
        with self.assertRaisesRegex(RuntimeError, "MEMORY_FULL"):
            add(b, 512)
        with self.assertRaisesRegex(RuntimeError, "GC_DISABLED"):
            b.collect([0])
        self.assertEqual(b.hash, before)
        self.assertEqual(int(b.valid.sum()), 512)
        self.assertEqual(len(b.log), 512)

    def test_eviction_and_usage(self):
        b = Bank(3, True)
        for i in range(3):
            add(b, i)
        add(b, 0, credit=0)
        self.assertEqual(int(b.uses[0]), 1)
        b.pin(1)
        event = add(b, 3)
        self.assertEqual(event["retired"][0]["slot"], 2)
        self.assertEqual(b.value(2), "item 1")
        self.assertEqual(int(b.valid.sum()), 3)
        self.assertEqual(b.replay().hash, b.hash)
        self.assertEqual(b.replay(3).hash, b.log[2]["receipt"]["after"])

    def test_toggle_and_all_pinned(self):
        b = Bank(2)
        add(b, 0)
        add(b, 1)
        before = b.hash
        for mode in [True, False, True]:
            b.toggle(mode)
            self.assertEqual(b.hash, before)
        b.pin(0)
        b.pin(1)
        with self.assertRaisesRegex(RuntimeError, "MEMORY_FULL"):
            add(b, 2)
        self.assertEqual(b.replay().hash, b.hash)
        self.assertEqual(b.candidates(), [])

    def test_manual_collect(self):
        b = Bank(3, True)
        for i in range(3):
            add(b, i)
        self.assertEqual(b.candidates(2), [0, 1])
        with self.assertRaises(ValueError):
            b.collect([2])
        b.collect([0, 1])
        for name, x in b.named_buffers():
            self.assertFalse(x[:2].any(), name)
        self.assertEqual(b.rank(torch.ones(1, 64), "sentence")[0][0]["slot"], 2)

    def test_empty_and_ties(self):
        b = Bank(2, True)
        self.assertEqual(b.rank(torch.ones(1, 64), "sentence"), [[]])
        for i in range(2):
            b.insert(str(i), "sentence", str(i), torch.ones(64), torch.ones(64))
        self.assertEqual(b.rank(torch.zeros(1, 64), "sentence")[0][0]["slot"], 0)
        self.assertEqual(b.rank(torch.ones(1, 64), "paragraph"), [[]])

    def test_replay_detects_drift(self):
        b = Bank(2)
        add(b, 1)
        b.log[0]["action"]["text"] = "corrupt"
        with self.assertRaises(ValueError):
            b.replay()

    def test_frozen(self):
        b = Bank(2, True)
        add(b, 0)
        b.frozen = True
        for action in [
            lambda: b.toggle(False),
            lambda: add(b, 1),
            lambda: b.collect([0]),
            lambda: b.pin(0),
        ]:
            with self.assertRaisesRegex(RuntimeError, "FROZEN"):
                action()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.s = Session(Predictor(), Bank(4), 0)

    def test_receipt_boundary(self):
        a = self.s.predict("first", "sentence")
        key = a["prediction_id"]
        a["prefix"] = "modified externally"
        self.assertEqual(self.s.predict("first", "sentence")["prediction_id"], key)
        with self.assertRaises(KeyError):
            self.s.commit_observation(key)
        self.s.reveal(key, "next")
        with self.assertRaises(ValueError):
            self.s.reveal(key, "other")
        with self.assertRaises(ValueError):
            self.s.commit_observation(key, "test")
        self.s.commit_observation(key)
        with self.assertRaises(KeyError):
            self.s.commit_observation(key)
        self.assertIn('"prefix":"first"', self.s.events[0])
        self.assertNotIn("modified externally", self.s.events[0])

    def test_frozen_replay_100(self):
        s = self.s
        item = s.predict("move", "sentence")
        s.reveal(item["prediction_id"], "new date")
        s.commit_observation(item["prediction_id"])
        s.bank.frozen = True
        reference = s.predict("move", "sentence")
        self.assertEqual(reference["ranked"][0]["outcome"], "new date")
        for _ in range(100):
            self.assertEqual(s.predict("move", "sentence"), reference)

    def test_counterfactual(self):
        s2 = copy.deepcopy(self.s)
        a = self.s.predict("start", "sentence")
        b = s2.predict("start", "sentence")
        self.s.reveal(a["prediction_id"], "first future")
        s2.reveal(b["prediction_id"], "different future")
        self.assertEqual(a, b)
        self.assertEqual(self.s.bank.hash, s2.bank.hash)

    def test_weights_survive_gc_and_checkpoint(self):
        s = self.s
        s.bank.toggle(True)
        a = s.predict("level=1 step=1", "machine_state")
        key = a["prediction_id"]
        s.reveal(key, {"state": 2})
        s.commit_observation(key)
        self.assertEqual(s.bank.value(0), {"state": 2})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.pt"
            s.save(path)
            loaded = Session.load(path, "cpu")
            self.assertEqual(loaded.bank.replay().hash, s.bank.hash)
            self.assertEqual(loaded.events, s.events)
            self.assertTrue(loaded.bank.frozen)
            self.assertEqual(
                loaded.predict("level=1 step=1", "machine_state"),
                s.predict("level=1 step=1", "machine_state"),
            )
        preview = dispatch(s, {"op": "preview", "count": 1})
        dispatch(s, {"op": "collect", **preview})
        self.assertEqual(fingerprint(s.model.state_dict()), s.weights)
        self.assertFalse(s.bank.valid.any())

    def test_tensor_shapes(self):
        m = self.s.model
        self.assertTrue(100000 <= m.count <= 500000)
        self.assertEqual(m.keys.shape, (64, 64))
        self.assertEqual(m.query(["a", "bc"], H[:2]).shape, (2, 64))
        m.query(["abc"], ["sentence"])[0, 0].backward()
        for x in [m.keys, m.values]:
            self.assertGreater(x.grad.abs().sum(), 0)
        self.assertEqual(list(self.s.bank.parameters()), [])

    def test_strict_device(self):
        with (
            patch("torch.cuda.is_available", return_value=False),
            self.assertRaisesRegex(RuntimeError, "V100"),
        ):
            setup("cuda")


class CorpusTests(unittest.TestCase):
    def test_manifest(self):
        rows = pilot()
        self.assertEqual(len(rows), 1000)
        self.assertEqual(admit(rows)["rejects"], [])
        self.assertEqual(digest(rows), digest(pilot()))
        self.assertEqual(
            [
                sum(r["split"] == s for r in rows)
                for s in ("train", "validation", "test")
            ],
            [700, 150, 150],
        )
        self.assertTrue(all(len(cut(r, 25)) < len(cut(r, 75)) for r in rows))

    def test_leakage_and_wrong_state(self):
        rows = pilot()
        self.assertTrue(admit(rows + [rows[0]])["rejects"])
        r = next(r for r in rows if r["horizon"] == "machine_state")
        r["actual"] = {"state": 999}
        r["evidence"] = digest([r["context"], r["horizon"], r["actual"]])
        self.assertIn("simulator mismatch", str(admit(rows)["rejects"]))
        rows = pilot()
        rows[0]["observed_at"] = 0
        self.assertIn("cutoff", str(admit(rows)["rejects"]))
        rows = pilot()
        rows[0]["split"] = "test" if rows[0]["split"] == "train" else "train"
        self.assertIn("leakage", str(admit(rows)["rejects"]))

    def test_payload(self):
        with self.assertRaises(ValueError):
            payload("sentence", "é" * 129)
        with self.assertRaises(ValueError):
            payload("machine_state", {"state": False})
        with self.assertRaises(ValueError):
            payload("unknown", "ok")

    def test_metrics(self):
        rows = [
            {"actual": "a", "lead_bytes": 10, "ranked": [{"outcome": y, "score": p}]}
            for y, p in [("a", 0.9), ("b", 0.4)]
        ]
        m = metrics(rows, 0.5)
        self.assertEqual(m["top1"], 0.5)
        self.assertEqual(m["coverage"], 0.5)
        self.assertEqual(m["selective_accuracy"], 1)
        self.assertAlmostEqual(m["top_label_brier"], 0.085)


class IntegrationTests(unittest.TestCase):
    def test_small_run(self):
        import json

        from .evaluate import run

        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "pilot"
            run(out, "cpu", 1, 16, False)
            report = json.loads((out / "report.json").read_text())
            self.assertEqual(report["memory"]["gc_on"]["reclaimed"], 684)
            self.assertEqual(report["memory"]["gc_off"]["denied"], 684)
            self.assertEqual(
                len((out / "predictions.jsonl").read_text().splitlines()), 5400
            )
            checkpoint = Session.load(out / "gc_on.pt", "cpu")
            self.assertEqual(checkpoint.bank.hash, report["memory"]["gc_on"]["hash"])
            self.assertEqual(
                json.loads((out / "gates.json").read_text())["selected"], "gc_off"
            )

    def test_live_toggle(self):
        session = Session(Predictor(), Bank(2))
        for i in range(2):
            add(session.bank, i)
        key = session.predict("a new request", "sentence")["prediction_id"]
        session.reveal(key, "a new outcome")
        with self.assertRaisesRegex(RuntimeError, "MEMORY_FULL"):
            session.commit_observation(key)
        dispatch(session, {"op": "gc", "enabled": True})
        self.assertEqual(len(session.commit_observation(key)["receipt"]["retired"]), 1)
        dispatch(session, {"op": "gc", "enabled": False})
        self.assertTrue(dispatch(session, {"op": "replay"})["verified"])

    def test_stale_preview_and_writes(self):
        session = Session(Predictor(), Bank(2, True))
        add(session.bank, 0)
        preview = dispatch(session, {"op": "preview", "count": 1})
        key = session.predict("pending", "sentence")["prediction_id"]
        session.reveal(key, "outcome")
        session.bank.pin(0)
        with self.assertRaisesRegex(ValueError, "stale"):
            dispatch(session, {"op": "collect", **preview})
        with self.assertRaisesRegex(ValueError, "stale"):
            session.commit_observation(key)
