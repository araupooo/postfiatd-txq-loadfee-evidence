# Postfiatd TxQ and load-fee evidence pack

TxQ admission and fee-level escalation, queue ordering,
replacement, retry and expiry handling, and load-fee tracking
assessment at a pinned commit.
Evidence: `evidence/2026-12-22-txq-loadfee/` (REPORT.md,
INDEX.md, harness/model.py, scripts/verify-upstream-pin.sh,
unedited logs, MANIFEST.sha256, clean-clone transcript). CI:
harness, upstream pin, manifest, tamper detection, clean clone;
separate tamper-abort expected-failure workflow.
