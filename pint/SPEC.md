# PINT v0.1 — Pre-Intelligence

**Status:** draft for architect review, not a trained model  
**Established:** 2026-12-21 · **Model identifier:** `pint`  
**Architect:** Interchained · **Engineering review:** Oracle  
**Parent:** sukuna-imagine, `dc315f915469e8a44fb9c9449572fef55866bf06`  
**Branch:** `pint/v0.1` (no changes to main)

## 1. Research objective

PINT is an independent predictive inference architecture. From a partial observation stream and its recorded context, predict a subsequently observed outcome: the next sentence, next paragraph, or next bounded machine state. An LLM may supply observed language outcomes for training, but PINT does not imitate a teacher's logits, hidden states, reasoning, or answer quality. It is evaluated on predictions committed before the outcome is revealed. Synthetic language targets represent what that teacher actually emitted, not necessarily reality or truth.

PINT is not a rebrand, LoRA, frozen LLM backbone, MoE, SQL agent, tool caller, DORA extension, or deployment agent. Prediction does not grant permission to act. No automated execution, no feedback loop through its own predictions, and no autonomous corpus ingestion.

## 2. Size contract (proposed)

| Resource | Initial experiment |
|---|---|
| Total/trainable parameters | target 100k–500k; hard ceiling 1M INCLUDING encoder, heads, decoder and embeddings |
| Context | 256 UTF-8 byte tokens (ablation: 128 / 512; truncate explicitly) |
| Outcome | up to 256 byte tokens, with explicit EOS; truncation reported, never silently scored as complete |
| Pilot corpus | 1,000 distinct sequences initially; cap 5,000 before scale review |
| Memory | at most 5,000 confirmed train/observed records; memory bytes separately reported |
| Hardware | Architect's NVIDIA Tesla V100 (device memory/driver/CUDA/PyTorch detected, not assumed) |
| Training | PyTorch FP32 initially; optional FP16 with loss scaling only after replay and accuracy validation |
| Runtime | Local CUDA inference on V100; CPU smoke tests; no external model required at inference |
| Scope | one bounded conversational domain and one synthetic machine-state domain |

No pretrained weights, teacher weights, download-on-start, multi-GPU, distributed training, quantization project, API server, or infrastructure expansion. V100 is Volta (SM 7.0): do not require BF16, TF32, or FlashAttention-2; choose compatible CUDA/PyTorch builds after checking the actual machine. Start with batch 32, seed 20261221, AdamW, LR 0.001, maximum 20 epochs, validation early stopping; these are tentative. Report wall time, peak allocated/reserved GPU memory, total GPU memory, parameters, CPU RSS and memory-store bytes, not just trainable weights.

## 3. Observation and outcome boundary

Stream = ordered events with immutable sequence index, modality, stream id, source/group id, and observed payload. Source metadata identifies original episode, source generator/version, and capture conditions. No wall clock or mutable global state in inference. An example has a cutoff t and horizon h (sentence, paragraph or next machine reading); inputs consist only of prefix events at or before t plus a frozen approved memory snapshot. The target is the bounded subsequent observed outcome for h. All cutoffs from one original episode stay together in splits.

Separate `predict(prefix, horizon, snapshot)` from `reveal(prediction_id, actual)` and from explicit `commit_observation`. Prediction receipts contain cutoff, horizon, input hash, memory/weight/tokenizer/config hashes, ranked hypotheses, scores and abstention status. Outcome storage is inaccessible to prediction. Reveal grades the prior receipt; it cannot retroactively change it. Memory updates are explicit, append-only, deduplicated and restricted to declared learning mode. Evaluation mode freezes memory and weights.

## 4. Proposed inference tensors (hypothesis, not implementation)

Use a self-contained, randomly initialized network. Start with the following small, replaceable operations instead of copying Imagine's causal LM.

1. **Observation**: bytes + role/boundary tokens and explicit machine fields. Vocabulary <= 272; embedding [V, 64]. Input embeddings [B, T, 64].
2. **Temporal/context**: single-layer GRU, hidden 128, masked lengths; output [B, T, 128] and prefix state [B, 128]. Add learned horizon embedding [H, 16]. The temporal encoder is an experimental placeholder, not a claim of novelty.
3. **Outcome representation**: shared encoder for completed training targets only; normalize projected outcome vectors [B, 64]. At inference use only candidate vectors from confirmed training memory. Project prefix + horizon to [B, 64].
4. **Predictive memory**: exact and suffix match plus learned cosine retrieval over bounded confirmed outcomes, top-k=5. Scores sorted descending; tie-break canonical record ID ascending. Memory remains external, hash-addressed and frozen per prediction.
5. **Output heads**: retrieval/ranking logits over possible known outcomes plus unknown/abstain score. First prove retrieval outputs full stored sentence or paragraph, and typed machine state. A small conditional byte decoder may be added after retrieval gates, to generate unseen text; budget its weights within the same 1M ceiling. Report retrieval vs generation separately. A retrieval-only success is not evidence of novel paragraph generation.

Training objective: rank actual future outcome above matched hard negatives (contrastive cross entropy, allow multiple observed plausible positives and deduplicate equivalents), calibrate abstention on validation, and optionally train the conditional decoder on future span only. Score structured state by typed field correctness; no SQL execution. Compare a parameter-matched next-token baseline; the goal is whole-outcome prediction, not merely a different name for language modeling.

## 5. The game

Observe prefix -> predict and commit -> reveal actual outcome -> grade -> (training mode only) update memory/weights. Evaluate at several prefix cutoffs, including 25%, 50%, 75% of the observed lead-in, with no future bytes or annotations leaked. Horizon in both tokens/events until target start and lead-in fraction. Next sentence/paragraph boundaries must be labeled by corpus producer, not discovered from the unseen text during inference.

Two output forms: conversational transcript (display a clearly marked prediction) and static JSONL event records. No hidden agent loop. Machine-state first: finite-state synthetic sensor sequences, typed state values, known transition rules, ambiguous cases.

## 6. Corpus and admission

Begin with 1,000 episodes (proposal: half language/half machine); do not auto-expand. Exact train repetitions are deliberate for recall cells only. Retain source lineage, producer version, seed, prefix boundary, horizon, real observation, deterministic verifier result or observed-teacher tier. For teacher text, verify it is a complete observed continuation, not factual truth; independently adjudicate a small fixed semantic set without grading by that same teacher.

Split by original source/group and template family, not individual rows. Train/validation/test 70/15/15 by group; reserve an additional unseen-family challenge set inside held-out test. Prevent target leakage, duplicate prompts, near-duplicate cross-split sequences, teacher labels in input, cross-split memory insertion, and future access. Test raw and normalized hashes and audit representative near-duplicates. A separate explicit train-overlap recall suite is never pooled with held-out results.

PINT Gate 0 = schema/types/order; G1 = cutoff/target integrity; G2 = provenance and split membership; G3 = outcome verified against simulator or captured observation; G4 = admitted record/reject reason + manifest hash. A candidate is not an admitted record. Distinguish deterministic simulator truth, recorded language continuation and semantic human judgment. Preserve rejects and count unprocessed rows.

## 7. Evaluation and acceptance

Baselines: unconditional most-common outcome, deterministic exact/suffix retrieval, n-gram completion, and a small parameter-matched autoregressive model when tensor training begins. All use identical allowed prefixes, memory split and compute reporting. Evaluate in separate cells:

| Gate | Proposed requirement |
|---|---|
| Replay | 100 identical receipts for fixed prefix/config/weights/snapshot on fixed device/software; no wall-clock differences in receipt hash |
| Leakage | zero cross-split duplicate/group leaks; future-only changes cannot change prediction |
| Memorization | >=95% exact top-1 on deliberate unambiguous train-overlap recall fixtures; report coverage |
| Reconstruction | >=80% top-3 on held-out prefix variants where the intended outcome is present in train memory |
| Generalization | report unseen group and unseen outcome separately; on deterministic machine challenge beat strongest simple baseline by >=5 percentage points, with counts and uncertainty |
| Anticipation | report exact/top-k accuracy and coverage at all cutoff points; beat strongest baseline at least one earlier cutoff without degrading later cutoff by >2pp |
| Language | exact, byte/token overlap, and fixed blinded semantic judgment; distinguish stored candidates from generated unseen strings; no claim of open-ended prediction from exact match alone |
| Calibration | report Brier score, reliability buckets and coverage; abstain on unknown/ambiguous evidence; compare with baseline |
| Hardware | <=1M total parameters; record actual V100 runtime/VRAM, no mandatory unsupported precision or kernel |
| Integrity | prediction receipt is immutable after reveal; learning mode cannot mutate held-out memory |

Targets are initial review gates, not achieved results. Use actual denominators, sample sizes, uncertainty and error breakdowns rather than headline percentages. Failure of a baseline comparison is a failed hypothesis, not a reason to increase parameters. Determinism is scoped to fixed model, memory, runtime, hardware and configuration. Use seeded initialization, deterministic algorithms where available, stable sorting, fixed FP32 reference, and capture CUDA/lib versions; reject unsupported nondeterministic operators, do not promise cross-device bit equality. Neither teacher determinism nor arbitrary language accuracy is guaranteed.

## 8. Deliverables and sequence

- D0 branch, spec, parent audit, config and no main changes.
- D1 deterministic local corpus/receipt contract and exact/suffix retrieval oracle. Positive and negative fixtures; leakage tests; no GPU training.
- D2 tiny randomly initialized tensor predictor; CPU shape smoke then V100 FP32 smoke. Parameter count, device/driver, determinism and frozen checkpoint evidence.
- D3 1,000-episode pilot, train/validate, frozen evaluation; compare all baselines, separately report memory and inference.
- D4 optional bounded text decoder, only if D3 shows a reason for it; evaluate novel output without relying on an LLM at inference.
- D5 architect decides whether to scale. Do not grow past caps or merge into main without approval.

No weights, credentials, private transcripts, or large datasets in git. Existing Imagine LICENSE/NOTICE remain untouched; record model/data provenance and review licensing of independently trained PINT weights before distribution. No release or tag until gates and architect review.

## 9. Open architect decisions

Confirm which V100 host/device has access, driver/CUDA/runtime, memory budget, pilot language domain, and whether decoder generation belongs in D3 or only D4. The 1M ceiling and specific GRU/byte choices are Oracle's proposed reversible starting defaults. Architecture and training may change after evidence; the defining objective and no-main policy do not.
