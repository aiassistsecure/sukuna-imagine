"""PINT training, interactive prediction and JSONL operator interface."""

import argparse
import json
import sys
from pathlib import Path

from .data import CFG, H, canonical
from .evaluate import run
from .model import setup
from .runtime import Session


def dispatch(session, request):
    bank = session.bank
    op = request["op"]
    if op == "predict":
        return session.predict(request["prefix"], request["horizon"])
    if op == "reveal":
        return session.reveal(request["prediction_id"], request["actual"])
    if op == "commit":
        return session.commit_observation(
            request["prediction_id"], request.get("split", "train")
        )
    if op == "status":
        return {
            "gc": bank.enabled,
            "frozen": bank.frozen,
            "slots": bank.slots,
            "occupied": int(bank.valid.sum()),
            "memory": bank.hash,
            "events": len(bank.log),
            "threshold": session.threshold,
        }
    if op == "gc":
        return bank.toggle(request["enabled"])
    if op == "pin":
        return bank.pin(request["slot"], request["pinned"])
    if op == "preview":
        return {"slots": bank.candidates(request["count"]), "memory": bank.hash}
    if op == "collect":
        if request["memory"] != bank.hash:
            raise ValueError("stale preview")
        return bank.collect(request["slots"])
    if op == "replay":
        restored = bank.replay()
        if restored.hash != bank.hash or restored.enabled != bank.enabled:
            raise ValueError("replay mismatch")
        return {"verified": True, "events": len(bank.log), "memory": restored.hash}
    raise ValueError("unknown command")


def main():
    parser = argparse.ArgumentParser(prog="python -m pint")
    parser.add_argument(
        "command", choices=["train", "jsonl", "chat", "predict", "verify"]
    )
    parser.add_argument("--device", choices=["cuda", "cpu"], default=CFG["device"])
    parser.add_argument("--gc", choices=["on", "off"])
    parser.add_argument("--epochs", type=int, default=CFG["training"]["max_epochs"])
    parser.add_argument(
        "--slots", type=int, default=CFG["architecture"]["episodic_memory"]["slots"]
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument(
        "--learn",
        action="store_true",
        help="persist operator events to a separate session checkpoint",
    )
    parser.add_argument("--horizon", choices=H, default=H[0])
    parser.add_argument("--prefix")
    args = parser.parse_args()
    if args.command == "train":
        if not args.out or not 1 <= args.epochs <= 20 or not 1 <= args.slots <= 512:
            parser.error(
                "supply a fresh --out directory, 1..20 epochs and 1..512 slots"
            )
        gc = CFG["memory_gc"]["enabled"] if args.gc is None else args.gc == "on"
        run(args.out, args.device, args.epochs, args.slots, gc)
        return
    if not args.checkpoint:
        parser.error("--checkpoint required")
    if args.learn and (
        not args.out or args.out.exists() or args.command not in ("chat", "jsonl")
    ):
        parser.error("use chat/jsonl and a new --out session file with --learn")
    if args.gc and not args.learn:
        parser.error("--gc override requires --learn in a session")
    session = Session.load(args.checkpoint, setup(args.device), frozen=not args.learn)
    if args.learn:
        if args.gc:
            session.bank.toggle(args.gc == "on")
        session.save(args.out)
    if args.command == "verify":
        info = dispatch(session, {"op": "replay"})
        probe = args.prefix or "I wanted to check on the price"
        receipt = session.predict(probe, args.horizon)
        for _ in range(99):
            if session.predict(probe, args.horizon) != receipt:
                raise ValueError("prediction replay mismatch")
        print(
            canonical(
                dict(
                    info,
                    identical_predictions=100,
                    prediction_id=receipt["prediction_id"],
                )
            )
        )
        return
    if args.command == "predict":
        if not args.prefix:
            parser.error("--prefix required")
        print(canonical(session.predict(args.prefix, args.horizon)))
        return
    for line in sys.stdin:
        try:
            if args.command == "chat":
                s = line.strip()
                if s == "/quit":
                    break
                if s in ("/gc on", "/gc off"):
                    request = {"op": "gc", "enabled": s == "/gc on"}
                elif s == "/status":
                    request = {"op": "status"}
                else:
                    request = {"op": "predict", "prefix": s, "horizon": args.horizon}
            else:
                request = json.loads(line)
            result = dispatch(session, request)
            if args.learn:
                session.save(args.out)
            if args.command == "chat" and request["op"] == "predict":
                print(
                    "Forecast:",
                    result["ranked"][0]["outcome"]
                    if result["status"] == "prediction"
                    else "[abstain]",
                    flush=True,
                )
            else:
                print(canonical(result), flush=True)
        except (KeyError, ValueError, IndexError, RuntimeError, TypeError) as exc:
            print(canonical({"error": str(exc)}), flush=True)


if __name__ == "__main__":
    main()
