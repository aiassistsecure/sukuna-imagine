# pint · Pre-Intelligence v0.1

Small outcome-oriented prediction experiment on the Architect's V100. This is a research subproject isolated from Imagine on branch `pint/v0.1`. No model or training results exist yet.

- [Specification](SPEC.md)
- [Parent source review](IMAGINE-REVIEW.md)
- [Proposed pilot configuration](config.json)

Start with D1 in the spec: immutable observation/outcome boundaries, exact/suffix recall baseline, admission and leakage fixtures. Then implement D2 from scratch (tiny tensors, trainable associative matrices, persistent episodic memory and operator-switchable deterministic garbage collection) and run a V100 FP32 smoke test. GC defaults OFF; ON reclaims eligible internal slots deterministically on explicit collection or capacity pressure. Config and proposed CLI switch are a specification, not yet implemented. No teacher is required: only observed outcomes. Do not call `scripts/train_imagine.sh` for PINT; it trains a different architecture. Handle GPU availability explicitly, no silent fallback during GPU measurements.

Preflight on the training host before selecting a compatible torch build:

```bash
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
python -c 'import torch; print(torch.__version__, torch.version.cuda); print(torch.cuda.is_available()); print(torch.cuda.get_device_name(0), torch.cuda.get_device_capability(0)) if torch.cuda.is_available() else None'
```

Keep weights and private corpora outside this public repo. Do not push to or merge main.
