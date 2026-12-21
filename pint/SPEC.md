# PINT v0.1 — Pre-Intelligence

**Status:** draft for architect review, not a trained model  
**Established:** 2026-12-21 · **Model identifier:** `pint`  
**Architect:** Interchained · **Engineering review:** Oracle  
**Parent:** sukuna-imagine, `dc315f915469e8a44fb9c9449572fef55866bf06`  
**Branch:** `pint/v0.1` (no changes to main)

## 1. Research objective

PINT is an independent predictive inference architecture. From a partial observation stream and its recorded context, predict a subsequently observed outcome: the next sentence, next paragraph, or next bounded machine state. No teacher is required or designated. Human conversations, machine simulations and optionally LLM-generated streams are observation sources, not teachers or inference dependencies. PINT does not imitate a source's logits, hidden states, reasoning, or desired response behavior. It is evaluated on predictions committed before the outcome is revealed. Synthetic language targets represent what the source actually emitted, not necessarily reality or truth.

PINT is not a rebrand, LoRA, frozen LLM backbone, MoE, SQL agent, tool caller, DORA extension, or deployment agent. Prediction does not grant permission to act. No automated execution, no feedback loop through its own predictions, and no autonomous corpus ingestion.

## 2. Size contract (proposed)

| Resource | Initial experiment |
|---|---|
| Total/trainable parameters | target 100k–500k; hard ceiling 1M INCLUDING encoder, trainable memory matrices, heads, decoder and embeddings |
| Context | 256 UTF-8 byte tokens (ablation: 128 / 512; truncate explicitly) |
| Outcome | up to 256 byte tokens, with explicit EOS; truncation reported, never silently scored as complete |
| Pilot corpus | 1,000 distinct sequences initially; cap 5,000 before scale review |
| Memory | 512 addressable internal tensor slots initially (proposed); fixed-size trainable memory matrices and separate bounded external observation/evidence store (5,000 records cap); report their bytes separately |
| Hardware | Architect's NVIDIA Tesla V100 (device memory/driver/CUDA/PyTorch detected, not assumed) |
| Training | PyTorch FP32 initially; optional FP16 with loss scaling only after replay and accuracy validation |
| Runtime | Local CUDA inference on V100; CPU smoke tests; no external model required at inference |
| Scope | one bounded conversational domain and one synthetic machine-state domain |

No pretrained weights, teacher weights, download-on-start, multi-GPU, distributed training, quantization project, API server, or infrastructure expansion. V100 is Volta (SM 7.0): do not require BF16, TF32, or FlashAttention-2; choose compatible CUDA/PyTorch builds after checking the actual machine. Start with batch 32, seed 20261221, AdamW, LR 0.001, maximum 20 epochs, validation early stopping; these are tentative. Report wall time, peak allocated/reserved GPU memory, total GPU memory, parameters, CPU RSS and memory-store bytes, not just trainable weights.

## 3. Observation and outcome boundary

Stream = ordered events with immutable sequence index, modality, stream id, source/group id, and observed payload. Source metadata identifies original episode, source generator/version, and capture conditions. No wall clock or mutable global state in inference. An example has a cutoff t and horizon h (sentence, paragraph or next machine reading); inputs consist only of prefix events at or before t plus a frozen approved memory snapshot. The target is the bounded subsequent observed outcome for h. All cutoffs from one original episode stay together in splits.

Separate `predict(prefix, horizon, snapshot)` from `reveal(prediction_id, actual)` and from explicit `commit_observation`. Prediction receipts contain cutoff, horizon, input hash, memory/weight/tokenizer/config hashes, ranked hypotheses, scores and abstention status. Outcome storage is inaccessible to prediction. Reveal grades the prior receipt; it cannot retroactively change it. Memory updates are explicit, deduplicated and restricted to declared learning mode; append-only receipts record every mutation of the current tensor state. Evaluation mode freezes tensor memory, metadata, GC and weights. Reads do not silently modify memory or recency; a committed, verified observation may record the usage of a retrieved slot.

## 4. Proposed inference tensors (hypothesis, not implementation)

Use a self-contained, randomly initialized network. Start with the following small, replaceable operations instead of copying Imagine's causal LM.

1. **Observation**: bytes + role/boundary tokens and explicit machine fields. Vocabulary <= 272; embedding [V, 64]. Input embeddings [B, T, 64].
2. **Temporal/context**: single-layer GRU, hidden 128, masked lengths; output [B, T, 128] and prefix state [B, 128]. Add learned horizon embedding [H, 16]. The temporal encoder is an experimental placeholder, not a claim of novelty.
3. **Outcome representation**: shared encoder for completed training targets only; normalize projected outcome vectors [B, 64]. Project prefix + horizon to query q [B, 64].
4. **Trainable associative tensor memory**: proposed learned prototype keys A_K [64, 64] and values A_V [64, 64], initially random, counted as 8,192 trainable parameters. Read via softmax(q · A_Kᵀ / sqrt(64)) · A_V; fuse the read vector with q through a learned projection and use the fused query for outcome inference. Gradients train these long-term pattern associations only during authorized training. This is a testable candidate, not a claim of established architecture novelty.
5. **Persistent episodic/outcome tensor memory**: registered, checkpointed tensor buffers K [512, 64] (observed prefix/context keys), V [512, 64] (confirmed outcome vectors), P [512, 256] (bounded tokenized outcome payload, integer dtype), lengths [512], valid/pinned masks [512], and integral metadata for stable record ID, creation sequence, confirmed uses and last confirmed use. A typed machine outcome is encoded canonically into the bounded payload; reject overflow rather than truncating silently. Mask invalid slots before scoring; retrieve top-k=5 by cosine of fused query and valid K, stable tie-break slot/record ID, combine V into the predictor. Return exact stored payload when ranking a memory candidate. Persistent buffers are mutable state, not trainable parameters; checkpoint them, report bytes separately, and do not write them via optimizer gradients. At inference no external store lookup is needed for internal memory retrieval. External records are provenance/replay and baseline evidence only; exact/suffix external retrieval remains an independent comparison.
6. **Output heads**: retrieval/ranking logits over possible known outcomes plus unknown/abstain score. First prove internal tensor retrieval outputs a full stored sentence or paragraph and typed machine state. A small conditional byte decoder may later generate unseen text if supported by results; budget its weights within the same 1M ceiling. Report retrieval vs generation separately. A retrieval-only success is not evidence of novel paragraph generation.

Training objective: rank actual future outcome above matched hard negatives (contrastive cross entropy, allow multiple observed plausible positives and deduplicate equivalents), calibrate abstention on validation, and optionally train the conditional decoder on future span only. Score structured state by typed field correctness; no SQL execution. Compare a parameter-matched next-token baseline; the goal is whole-outcome prediction, not merely a different name for language modeling.

## 4.1 Tensor memory lifecycle and operator-controlled garbage collection

The PINT operator can switch the internal episodic garbage collector ON or OFF without changing trained weights or restarting a future persistent process. v0.1 exposes the policy in config, with proposed CLI override `--gc on|off`; a later runtime may offer a local control. Operator change is explicit, logged, versioned and applies only at the next safe learning-mode mutation boundary. No live toggle or implementation exists yet.

**Default: OFF.** This is intentional for the first memorization experiment.

| Mode | Contract |
|---|---|
| OFF | Preserve every admitted valid slot: no score decay, silent eviction, merging, overwriting or automatic cleanup. An attempted insert into a full tensor reports MEMORY_FULL, leaves state intact and requires an explicit policy decision. Identical confirmed duplicate may reference existing slot with auditable metadata, not overwrite its contents. |
| ON | Reclaim only eligible, unpinned episodic slots at an explicit collection boundary or when a new confirmed insert would exceed the fixed slot limit. No background timer. Use deterministic priority below. |
| Frozen evaluation | Neither inserts, GC, usage increments nor policy changes alter evaluation state; reject mutations. Use predeclared snapshots for separate ON/OFF comparisons. |

GC is semantic reclamation of episodic slots, not Python/CUDA allocator garbage collection or pruning learned associative weights. It must not erase trainable prototype matrices, optimizer state, active prediction receipts, provenance or external observation history. Pins are explicit, operator- or fixture-controlled. Keep GC and insertion separate from prediction and reveal: no future labels may affect an earlier prediction. Memory reads are pure; usage metadata changes only after a confirmed learning-mode observation.

### Collection algorithm (v0.1)

1. Compute candidates from valid, unpinned slots in the current committed snapshot. Never evict a slot needed by an uncommitted mutation; if no eligible slot, return MEMORY_FULL. No wall-clock or randomness.
2. Order candidates ascending by (confirmed correct-use count, last confirmed use sequence, creation sequence, stable slot ID). Least demonstrated utility wins; oldest evidence breaks ties. Counts are integer and only increase when the slot actually contributed to a confirmed correct prediction. This is an initial policy, not a validated forgetting strategy.
3. Reclaim the minimum number of slots needed for the requested insert or explicitly requested collection budget. Emit a dry-run candidate list before manual collection; accept only an explicit collection command. Automatic collection is permitted on capacity pressure ONLY when ON.
4. Append a collection receipt with policy version, operator mode, before/after state hashes, reason, retired record/slot IDs, ranking fields and collection sequence. Invalidate/zero the reclaimed tensor rows and reset their slot metadata atomically with any replacement insert. Preserve the former record and event history for replay. No silent compaction, slot index drift or delete-in-place of evidence.
5. A commit failure leaves the prior snapshot intact. New predictions use the new snapshot only after commit; old receipts remain immutable. Checkpoint + replay must reconstruct earlier logical snapshots. This is not a secure-erasure or privacy-deletion promise.

### Acceptance tests

- GC OFF retains all 512 slots; 513th unique admitted insert fails cleanly without changing memory hash. Explicit collect also refuses when OFF.
- GC ON with a fixed full fixture and known metadata reclaims exactly the expected lowest-priority eligible slot; pinned slots survive, ties are stable, minimum reclamation is measured, and all-pinned fails cleanly.
- ON→OFF→ON is reproducible from the recorded policy changes. A policy toggle alone cannot change content, weights or previous prediction receipts.
- Identical observation and snapshot with GC disabled or no GC pressure produces identical ranked outcomes (operating-policy/receipt metadata may differ); replay of identical GC events yields identical new tensor state hashes.
- Freeze rejects both collection and writes; no test outcome leaks into retained train memory. Retrieval never reads invalidated rows.
- Compare retention, exact recall, reconstruction, held-out anticipation, abstention, capacity, reclamation count, state size and latency with GC OFF vs ON at the same capacity and seeded episode order; report both. Do not increase slot count to hide GC regressions.

## 5. The game

Observe prefix -> predict and commit -> reveal actual outcome -> grade -> (training mode only) update memory/weights. Evaluate at several prefix cutoffs, including 25%, 50%, 75% of the observed lead-in, with no future bytes or annotations leaked. Horizon in both tokens/events until target start and lead-in fraction. Next sentence/paragraph boundaries must be labeled by corpus producer, not discovered from the unseen text during inference.

Two output forms: conversational transcript (display a clearly marked prediction) and static JSONL event records. No hidden agent loop. Machine-state first: finite-state synthetic sensor sequences, typed state values, known transition rules, ambiguous cases.

## 6. Corpus and admission

Begin with 1,000 episodes (proposal: half language/half machine); do not auto-expand. Exact train repetitions are deliberate for recall cells only. Retain source lineage, producer version, seed, prefix boundary, horizon, real observation, deterministic verifier result or recorded-observation tier. For generated text, verify it is a complete observed continuation, not factual truth; independently adjudicate a small fixed semantic set without grading by that same source.

Split by original source/group and template family, not individual rows. Train/validation/test 70/15/15 by group; reserve an additional unseen-family challenge set inside held-out test. Prevent target leakage, duplicate prompts, near-duplicate cross-split sequences, future-outcome labels in input, cross-split memory insertion, and future access. Test raw and normalized hashes and audit representative near-duplicates. A separate explicit train-overlap recall suite is never pooled with held-out results.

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
| Tensor memory | learned associative and episodic tensors are independently ablated; internal retrieval works with external store unavailable |
| GC | OFF overflow, ON deterministic eviction, all-pinned rejection, mode transitions, freeze and replay gates in §4.1 pass; compare ON vs OFF |

Targets are initial review gates, not achieved results. Use actual denominators, sample sizes, uncertainty and error breakdowns rather than headline percentages. Failure of a baseline comparison is a failed hypothesis, not a reason to increase parameters. Determinism is scoped to fixed model, memory, runtime, hardware and configuration. Use seeded initialization, deterministic algorithms where available, stable sorting, fixed FP32 reference, and capture CUDA/lib versions; reject unsupported nondeterministic operators, do not promise cross-device bit equality. Neither source determinism nor arbitrary language accuracy is guaranteed.

## 8. Deliverables and sequence

- D0 branch, spec, parent audit, config and no main changes.
- D1 deterministic local corpus/receipt contract and exact/suffix retrieval oracle. Positive and negative fixtures; leakage tests; no GPU training.
- D2 tiny randomly initialized tensor predictor with trainable associative matrices and persistent episodic tensor buffers; implement switchable deterministic GC and lifecycle fixtures before V100 FP32 smoke. Parameter count, device/driver, determinism and frozen checkpoint evidence.
- D3 1,000-episode pilot, train/validate, frozen evaluation; compare all baselines and internal-memory ablations, run GC OFF vs ON under matched capacity and ordering; separately report memory and inference.
- D4 optional bounded text decoder, only if D3 shows a reason for it; evaluate novel output without relying on an LLM at inference.
- D5 architect decides whether to scale. Do not grow past caps or merge into main without approval.

No weights, credentials, private transcripts, or large datasets in git. Existing Imagine LICENSE/NOTICE remain untouched; record model/data provenance and review licensing of independently trained PINT weights before distribution. No release or tag until gates and architect review.

## 9. Open architect decisions

Confirm which V100 host/device has access, driver/CUDA/runtime, memory budget, pilot language domain, and whether decoder generation belongs in D3 or only D4. The 1M ceiling and specific GRU/byte choices are Oracle's proposed reversible starting defaults. Architecture and training may change after evidence; the defining objective and no-main policy do not.
