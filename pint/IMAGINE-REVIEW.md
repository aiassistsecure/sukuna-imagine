# Sukuna-Imagine source review for PINT

Review date: 2026-12-21. Parent: [aiassistsecure/sukuna-imagine @ dc315f9](https://github.com/aiassistsecure/sukuna-imagine/tree/dc315f915469e8a44fb9c9449572fef55866bf06), merge PR #31 (v13 corpus upgrade). This is source inspection, not a fresh execution or training audit. PINT is isolated; don't alter existing SQL/agent code.

| Source reviewed | Evidence | Decision |
|---|---|---|
| `README.md`, `scripts/train_imagine.sh`, `stealth/train.py` | DeepSeek-Coder-1.3B-Instruct student; full fine-tune default; AutoModelForCausalLM, assistant-span-only loss, packing, hardware-aware settings | **Do not inherit the model, tokenizer, weights, causal-LM loss or large train recipe.** Reuse device reporting, checkpoint discipline and masked target boundary concepts. V100 requires its own FP32/optional FP16 path, not bf16/TF32/FA2 assumptions. |
| `scripts/forge_teacher.py` | optional Devstral proposals passed through a SQL verifier | Reuse producer/admission separation, but PINT uses recorded future events or simulator truth rather than alternate SQL. Teacher is a source of observations, not a distilled policy. |
| `scripts/forge_v13_corpus.py`, `docs/tool-use/v13_corpus_build.md` | protocol + NEDB gate; admitted/rejected/unprocessed and distinct verification tiers; fixed clock injection; fallback AST checks; documented scratch state sensitivity | Borrow provenance, independent verification, rejection reasons, explicit tiers, and reset/freeze discipline. No SQL or DB dependency for initial PINT. |
| `scripts/make_temporal_corpus.py`, `docs/tool-use/temporal_eval_spec.md` | fixed clocks, held-out clock/family restrictions, prompt/SQL denylist | Borrow causal cutoff, fixed observation fixtures and family-level holdout, not SQL time arithmetic. |
| `scripts/merge_v13_corpus.py`, `tests/test_merge_v13_corpus.py` | declared counts, seeded shuffle, byte-identical replay test and rejection tests | Reuse manifest discipline, group split and both-direction fixtures. Do not import 131,400-row v12 or projected 177,390-row v13 data into tiny pilot. |
| `stealth/evaluate.py` | evaluator accepts model callable and uses result equality rather than superficial SQL text match; strict envelope diagnostics | Adopt callable independent harness, scored properties and separate malformed/abstained/incorrect verdicts. Text semantics must be judged separately from exact observed continuation. |

README reports 39/39 gate fixtures, not PINT results. v13 notes explicitly classify all 4,000 temporal admitted rows as deterministic verification, not execution; don't collapse tiers. Source review also shows Imagine is not a generic tiny tensor engine; the branch is chosen for engineering lineage and corpus/evaluation practices rather than a pretrained inference base. No claim that upstream test results were reproduced today.

## Branch strategy

Base remains pinned to dc315f915469e8a44fb9c9449572fef55866bf06. Introduce only new files in `pint/`; no edits to Imagine paths, existing workflow, licenses, weights or main. No PR or merge until Architect asks. Parent repo is public, so this branch is also public; keep proprietary data and secrets outside git. If PINT later needs a standalone repository, transplant only audited code and preserve required attribution/license. See [SPEC.md](SPEC.md).
