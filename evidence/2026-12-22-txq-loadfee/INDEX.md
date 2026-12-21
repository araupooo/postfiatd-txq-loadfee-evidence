# Index — 2026-12-22 TxQ and load fee

Pinned postfiatd `0085a1ff885d6a446369cf73a4430f75af22be55`.
Every claim in REPORT.md maps to a pinned citation or a harness case
(`harness/model.py`, output in `logs/harness.json` / `logs/harness.log`).
TxQ.h = `src/xrpld/app/misc/TxQ.h`;
TxQ.cpp = `src/xrpld/app/misc/detail/TxQ.cpp`;
LoadFeeTrack.h = `src/xrpld/app/misc/LoadFeeTrack.h`;
LoadFeeTrack.cpp = `src/xrpld/app/misc/detail/LoadFeeTrack.cpp`;
TER.h = `include/xrpl/protocol/TER.h`;
Transactor.cpp = `src/xrpld/app/tx/detail/Transactor.cpp`;
LedgerMaster.cpp = `src/xrpld/app/ledger/detail/LedgerMaster.cpp`;
NetworkOPs.cpp = `src/xrpld/app/misc/NetworkOPs.cpp`.

| Claim | Source / case | Label |
|---|---|---|
| reference level 256, fee level floor (F1) | TxQ.h:64; TxQ.cpp:38-64; fee_level_* | verified |
| zero base fee shift (F1) | TxQ.cpp:41-64; fee_level_zero_* | verified |
| drops/level conversion floors (F1) | TxQ.h:861-874; to_drops_*, to_fee_level_floor | verified |
| setup defaults (F1) | TxQ.h:81-155; setup_defaults | verified |
| escalation cliff, quadratic (F1) | TxQ.cpp:172-192; scale_* | verified |
| series sum-of-squares, overflow 2^21 (F1) | TxQ.cpp:196-275; series_sum_*, series_total_two | verified |
| median multiplier, minimum floor (F1) | TxQ.cpp:150-166; multiplier_* | verified |
| expected-size adaptation (F1) | TxQ.cpp:109-148; expected_* | verified |
| FeeMetrics constructor clamps (F1) | TxQ.h:402-421; ctor_* | verified |
| admission order preflight/direct/queue (F2) | TxQ.cpp:737-764 | documented-only |
| direct-apply gates (F2) | TxQ.cpp:1678-1747; direct_* | verified |
| no account terNO_ACCOUNT -96 (F2) | TxQ.cpp:759-764; ter_ter_no_account | verified |
| ticket missing codes (F2) | TxQ.cpp:766-780; ticket_* | verified |
| canBeHeld telCAN_NOT_QUEUE gates (F2) | TxQ.cpp:383-409; held_prev_*, held_account_*, held_fail_hard, held_last_valid_* | verified |
| per-account cap and gap fill (F2) | TxQ.cpp:411-447; held_at_cap_*, held_under_*, held_replacement_*, held_new_* | verified |
| blocker / blocked codes (F2) | TxQ.cpp:616-644,832-893; blocker_*, blocked_* | verified |
| sequence past/pre codes (F2) | TxQ.cpp:946-958; seq_* | verified |
| next queuable sequence holes (F2) | TxQ.cpp:1621-1666; next_queuable_* | verified |
| balance/reserve fees-in-flight gate (F2) | TxQ.cpp:1043-1125; balance_* | verified |
| series clearing gate telINSUF_FEE_P (F2) | TxQ.cpp:517-614,1156-1224; series_*_insuf, series_exact_ok | verified |
| full-queue eviction, average binds (F2) | TxQ.cpp:1240-1315; full_* | verified |
| isFull fill percent, no maximum (F2) | TxQ.cpp:374-381; is_full_* | verified |
| held result terQUEUED -89 (F2) | TxQ.cpp:1317-1351; TxQ.h:264-272; ter_ter_queued | verified |
| replacement strict >1.25x (F3) | TxQ.cpp:74-79,895-930; replacement_*, increase_* | verified |
| replacement comment understates boundary (F3) | TxQ.cpp:663-669 vs 905-928 | verified |
| old entry kept until replacement held | TxQ.cpp:913-921,1318-1321,1726-1743 | documented-only |
| ordering fee desc, xor tie-break (F4) | TxQ.h:630-660; order_* | verified |
| accept walk skip/break shape (F4) | TxQ.cpp:1449-1566; accept_* | verified |
| accept next-candidate choice | TxQ.cpp:465-502 | documented-only |
| failure removal tef/tem/exhausted only (F4) | TxQ.cpp:1492-1516; outcome_* | verified |
| accept comment lists tel, code keeps it (F4) | TxQ.cpp:1405-1433 vs 1492-1516; outcome_tel_* | verified |
| retries start 10, removed on 11th failure (F4) | TxQ.h:566-580; TxQ.cpp:291; retries_until_removed_11 | verified |
| retry/drop penalties (F4) | TxQ.h:674-687; TxQ.cpp:1382-1386,1496-1560; outcome_retry_penalty_*, outcome_drop_penalty_* | verified |
| closed-ledger max size, time leap (F4) | TxQ.cpp:1365-1403; max_size_* | verified |
| expiry at LastLedgerSequence (F4) | TxQ.cpp:1380-1391; expiry_* | verified |
| metrics min processing level (F4) | TxQ.cpp:1777-1797; min_processing_* | verified |
| RPC drops bump, zero base (F4) | TxQ.cpp:1859-1910; rpc_open_fee_*, required_fee_drops | verified |
| config clamps (F4) | TxQ.cpp:1914-1980; config_clamps_* | verified |
| load defaults 256, cap 256000000 (F5) | LoadFeeTrack.h:44-157; load_initial_factor, load_max_value | verified |
| raise two-step quarter sequence (F5) | LoadFeeTrack.cpp:31-57; load_first_*, load_second_*, load_raise_* | verified |
| lower quarter, floor 256 (F5) | LoadFeeTrack.cpp:59-78; load_lower_* | verified |
| load factor max, scaling pair (F5) | LoadFeeTrack.h:88-110; load_factor_*, load_scaling_*, load_is_loaded_* | verified |
| scaleFeeLoad, unlimited 4x boundary (F5) | LoadFeeTrack.cpp:82-110; scale_load_* | verified |
| minimum-fee gate telINSUF_FEE_P (F5) | Transactor.cpp:369-412; min_fee_gate_* | verified |
| remote fee upper median (F5) | LedgerMaster.cpp:999-1028; remote_fee_* | verified |
| no production local/cluster setter caller (F5) | grep raiseLocalFee/lowerLocalFee/setClusterFee over src/xrpld at pin; NetworkOPs.cpp:1118-1149 | verified |
| server load max of server/escalation (F5) | NetworkOPs.cpp:2845-2916; server_load_* | verified |
| exact TER values (F6) | TER.h:42-69,148-188,192-245,649-678; ter_* | verified |
| constants canonical digest | harness/model.py constants; constants_canonical_sha256_full | modelled |
| live queue/load/config state | none | unproven |
