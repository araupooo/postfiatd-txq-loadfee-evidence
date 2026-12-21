# Postfiatd TxQ and load-fee evidence

Pinned commit: `0085a1ff885d6a446369cf73a4430f75af22be55`
(postfiatorg/postfiatd). Every line citation below was verified with
`grep -n` / direct reads on a local checkout at that pin
(`git rev-parse HEAD` equal to the pin). Labels: **verified** =
citation plus harness case; **modelled** = arithmetic reproduced in
`harness/model.py`; **documented-only** = cited in source, not
modelled; **unproven** = not established by this pack.

Limits, stated plainly: no live node was run, no ledger, account,
ticket, or queue state was observed, and live admission behaviour
under load is **unproven**. The harness is a synthetic
Python-stdlib model over the cited rules; it does not execute
postfiatd code, signatures, preflight/preclaim, ledger views,
consequences calculation, consensus, or transaction application.
Those paths are **documented-only** where cited and otherwise
**unproven**. Any node's configured `[transaction_queue]` values,
current queue contents, load factors, and base fee are **unproven**.

File shorthands: TxQ.h = `src/xrpld/app/misc/TxQ.h`;
TxQ.cpp = `src/xrpld/app/misc/detail/TxQ.cpp`;
LoadFeeTrack.h = `src/xrpld/app/misc/LoadFeeTrack.h`;
LoadFeeTrack.cpp = `src/xrpld/app/misc/detail/LoadFeeTrack.cpp`;
TER.h = `include/xrpl/protocol/TER.h`.

## 1. Fee levels and escalation arithmetic (F1)

- The reference fee level is 256 (`TxQ.h:64`). A transaction's fee
  level paid is `floor(feePaid * 256 / baseFee)`
  (`TxQ.cpp:38-64`), so paying exactly the base fee is level 256
  and paying double is 512; flooring means 11 drops against a
  10-drop base fee is level 281, not 281.6. Conversion back is
  `floor(level * baseFee / 256)` (`TxQ.h:861-874`), so level 281
  at a 10-drop base converts back to 10 drops. **verified /
  modelled** (`fee_level_*`, `to_drops_*`, `to_fee_level_floor`)
- A zero base fee does not divide by zero: both sides are shifted
  by the default base fee, or by 1 if that is also zero, so a
  zero-fee transaction against a zero base with a 10-drop default
  still scores level 256, and a 1-drop fee with both zero scores
  512 (`TxQ.cpp:41-64`). A non-positive effective fee or base
  scores 0. **verified / modelled** (`fee_level_zero_*`)
- Default setup: 20 ledgers in queue, queue size minimum 2000,
  replacement retry percent 25, minimum escalation multiplier
  `256 * 500 = 128000`, minimum transactions in ledger 32 (1000
  standalone), target 256, normal-consensus increase 20%,
  slow-consensus decrease 50%, maximum 10 queued per account, and
  a minimum LastLedgerSequence buffer of 2 (`TxQ.h:81-155`).
  **verified** (`setup_defaults`)
- The required fee level to bypass the queue is the base level
  while the open ledger holds at most the expected transaction
  count; above it, the requirement is
  `floor(multiplier * current^2 / target^2)` (`TxQ.cpp:172-192`).
  The jump is discontinuous: at target 32 with the minimum
  multiplier, 32 transactions require level 256 but 33 require
  136125, 64 require 512000, and 128 require 2048000. **verified /
  modelled** (`scale_*`)
- Clearing a queued series is priced as the sum of the escalated
  levels for each position in the series, computed with a
  sum-of-squares closed form that reports overflow at or above
  2^21 (`TxQ.cpp:196-275`). Two positions starting at the target
  boundary above cost 128000 + 136125 = 264125 in total.
  **verified / modelled** (`series_sum_*`, `series_total_two`)
- The escalation multiplier for the next ledger is the median fee
  level of the closed ledger, computed as
  `(upperMiddle + lowerMiddle + 1) // 2` and floored at the
  minimum multiplier; an empty ledger resets it to the minimum
  (`TxQ.cpp:150-166`). **verified / modelled** (`multiplier_*`)
- The expected ledger size adapts: on slow consensus (time leap)
  it is clamped to at most the previous expectation cut by the
  slow percent and at least the minimum, and the recent-count
  history is cleared; on normal consensus, a ledger larger than
  the expectation or the target pushes an inflated count
  (+20% by default) into a recent-history buffer, the expectation
  jumps to the buffer maximum if that is at least the current
  expectation, and otherwise shrinks only 10% of the way toward
  it, subject to a configured maximum (`TxQ.cpp:109-148`). The
  constructor raises the target to at least the minimum and a
  configured maximum to at least the target (`TxQ.h:402-421`).
  **verified / modelled** (`expected_*`, `ctor_*`)

## 2. Admission: direct apply, queue, or reject (F2)

- Admission order in `TxQ::apply` is: preflight first (a
  non-success preflight result is returned as-is), then a direct
  apply attempt, then queueing checks (`TxQ.cpp:737-764`).
  Direct apply is attempted only if the account exists, the
  sequence matches the account sequence (or a ticket is used),
  and the fee level paid is at least the required level; its
  result is returned even if application fails, and a successful
  direct apply removes any queued entry it replaced
  (`TxQ.cpp:1678-1747`). **verified** for the gates
  (`direct_*`); preflight and application themselves are
  **documented-only**.
- If direct apply does not happen and the account is not in the
  ledger, the result is `terNO_ACCOUNT` (-96) and nothing is
  queued (`TxQ.cpp:759-764`). A ticket transaction whose ticket
  is not in the ledger is never queued: `tefNO_TICKET` (-180) if
  the ticket value is below the account sequence, otherwise
  `terPRE_TICKET` (-88) (`TxQ.cpp:766-780`). **verified**
  (`ter_ter_no_account`, `ticket_*`)
- `canBeHeld` rejects, with `telCAN_NOT_QUEUE` (-392), any
  transaction carrying PreviousTxnID or AccountTxnID, any
  fail-hard transaction, and any whose LastLedgerSequence is
  less than the current ledger sequence plus the buffer (2 by
  default); exactly at the buffer boundary is allowed
  (`TxQ.cpp:383-409`). **verified** (`held_prev_txn_id`,
  `held_account_txn_id`, `held_fail_hard`, `held_last_valid_*`)
- Per account, at most 10 transactions queue by default. At the
  cap, a ticket transaction is rejected `telCAN_NOT_QUEUE_FULL`
  (-387); a sequence transaction is allowed only if it fills the
  first sequence hole and a further sequence transaction is
  already queued behind that hole, so topping off the end of the
  account queue at the cap is still rejected
  (`TxQ.cpp:411-447`). A replacement, or an account not yet in
  the queue, bypasses the cap check. **verified** (`held_*`)
- Blocking transactions (for example SetRegularKey, SignerListSet)
  may only enter an empty account queue or replace its lone
  entry, else `telCAN_NOT_QUEUE_BLOCKS` (-390); while a lone
  blocker is queued, anything other than its replacement is
  rejected `telCAN_NOT_QUEUE_BLOCKED` (-389)
  (`TxQ.cpp:616-644,832-893`). **verified** (`blocker_*`,
  `blocked_*`)
- Sequence admission with an empty account queue: below the
  account sequence is `tefPAST_SEQ` (-190), above it is
  `terPRE_SEQ` (-92), exact is admissible (`TxQ.cpp:946-958`).
  With entries already queued, a non-replacement sequence
  transaction that is not the next queuable sequence is
  `telCAN_NOT_QUEUE` (`TxQ.cpp:1031-1041`), and the next queuable
  sequence is the first hole at or after the account sequence,
  following each queued entry's following sequence, so
  ticket-creation jumps are skipped over (`TxQ.cpp:1621-1666`).
  **verified** (`seq_*`, `next_queuable_*`)
- Fees in flight are capped against the account: if the summed
  fees of the queued entries (with the candidate's fee counted
  when it replaces a middle entry) reach the account balance, or
  reach the account reserve when the reserve exceeds 10x the
  base fee, the candidate is rejected
  `telCAN_NOT_QUEUE_BALANCE` (-391) (`TxQ.cpp:1043-1125`). At
  exactly the reserve with a reserve of only 10x base or less,
  the reserve term does not bind. **verified** (`balance_*`)
- A candidate that survives preclaim as likely to claim a fee can
  clear the account queue ahead of it in one all-or-nothing
  attempt when it is sequence-based, the queued head has all
  retries left, and both its fee level and the required level
  exceed the base level (`TxQ.cpp:1156-1224`). The series must
  collectively pay the escalated series total; overflow or
  underpayment returns `telINSUF_FEE_P` (-394) from the clearing
  helper and falls back to normal queueing
  (`TxQ.cpp:517-614`). A queued ticket that turns out to already
  be in the ledger (`tefNO_TICKET`) is treated as cleared rather
  than failing the series. **verified** for the fee gate
  (`series_*_insuf`, `series_exact_ok`); the sandbox apply is
  **documented-only**.
- When the whole queue is full and the candidate is not a
  replacement, it must strictly beat the effective level of the
  cheapest other account: that account's lowest queued level, or
  the floored average of all its queued levels when the lowest
  is not already above the candidate. Winning evicts that
  account's last (highest-sequence) entry; losing, or a queue
  filled entirely by the candidate's own account, is
  `telCAN_NOT_QUEUE_FULL` (`TxQ.cpp:1240-1315`). Queue fullness
  itself is `size >= floor(maxSize * fillPercent / 100)`, and
  before any maximum is set the queue is never full
  (`TxQ.cpp:374-381`). **verified** (`full_*`, `is_full_*`)
- A held transaction is stored with the retry flag cleared and
  the result is `{terQUEUED (-89), false}` (`TxQ.cpp:1317-1351`;
  the pair contract is stated at `TxQ.h:264-272`). **verified**
  (`ter_ter_queued`); storage is **documented-only**.

## 3. Replacement (F3)

- A queued entry is replaced only by a transaction with the same
  SeqProxy for the same account whose fee level is strictly
  greater than `floor(oldLevel * (100 + retrySequencePercent) /
  100)`; at the default 25%, replacing a level-512 entry needs
  641, and exactly 640 (1.25x) is rejected
  `telCAN_NOT_QUEUE_FEE` (-388) (`TxQ.cpp:74-79,895-930`). The
  overview comment says "at least 1.25 times"
  (`TxQ.cpp:663-669`), but the code comparison is strict, so the
  comment understates the boundary by one level whenever the
  increased level is an integer. **verified**
  (`replacement_equal_125_rejected`, `replacement_above_125_ok`,
  `increase_*`)
- The old entry is not removed until the replacement is actually
  held or directly applied, so a failed replacement leaves the
  queue unchanged (`TxQ.cpp:913-921,1318-1321,1726-1743`).
  **documented-only**

## 4. Queue ordering, accept, retries, expiry (F4)

- The queue is ordered by fee level descending; ties break by
  `(txID xor parentHash)` ascending, a deterministic but
  parent-dependent pseudo-random order, and the whole queue is
  rebuilt under the new parent hash after each accept pass so
  equal-fee entries reorder (`TxQ.h:630-660`;
  `TxQ.cpp:1568-1600`). **verified / modelled** (`order_*`)
- Accept walks that order, skips a sequence candidate that is not
  its account's first queued entry (tickets are not skipped this
  way), applies candidates at or above the current required
  level, and stops at the first candidate below it rather than
  scanning further (`TxQ.cpp:1449-1566`). After an applied entry,
  the next candidate is whichever comes first in fee order of the
  same account's next sequence and the next queue entry
  (`TxQ.cpp:465-502`). **verified** for the walk shape
  (`accept_*`); application is **documented-only**.
- Failure handling in accept removes the entry only for `tef` or
  `tem` results or exhausted retries; any other failure,
  including a `tel` local result, is kept and decrements
  retries, despite the overview comment listing `tel` among the
  removal classes (`TxQ.cpp:1405-1433` versus the code at
  `TxQ.cpp:1492-1516`). Fresh entries start with 10 retries
  (`TxQ.h:566-580`, `TxQ.cpp:291`), and because exhaustion is
  checked before the decrement, a fresh entry survives 10 failed
  accept attempts and is removed on the 11th. **verified**
  (`outcome_*`, `retries_until_removed_11`)
- Penalties: removal by exhausted retries sets the account's
  retryPenalty, removal by `tef`/`tem` or expiry sets
  dropPenalty (`TxQ.cpp:1496-1499,1382-1386`). Under
  retryPenalty a kept failure clamps retries to 1 when above 2
  (so the header's "at most 2 attempts", `TxQ.h:674-681`, is
  realised as at most two further failures). Under dropPenalty,
  with more than one entry queued and the queue at least 95%
  full, a kept failure drops the ticket entry itself or, for a
  sequence entry, the account's last entry
  (`TxQ.cpp:1512-1560`). **verified** (`outcome_retry_penalty_*`,
  `outcome_drop_penalty_*`)
- On ledger close, the maximum queue size becomes
  `max(expected * ledgersInQueue, queueSizeMin)` (2000 minimum by
  default), but only when consensus was not slow; a time leap
  leaves the previous maximum in place. Entries whose
  LastLedgerSequence is at or before the closed ledger sequence
  expire and set dropPenalty, and empty account records are
  removed (`TxQ.cpp:1365-1403`). **verified** (`max_size_*`,
  `expiry_*`)
- Metrics report the minimum processing level as the cheapest
  queued level plus one when the queue is full, else the base
  level; the open-ledger level is the escalated required level
  (`TxQ.cpp:1777-1797`). The RPC drops conversion treats a zero
  base fee as 1 drop when escalation is active and bumps the
  open-ledger fee by 1 drop if flooring made it convert back
  below the open-ledger level (`TxQ.cpp:1859-1910`).
  **verified** (`min_processing_*`, `rpc_open_fee_*`,
  `required_fee_drops`)
- Configuration is read from `[transaction_queue]`; the normal
  increase percent is clamped to 0-1000 and the slow decrease
  percent to 0-100, and a configured maximum below the minimum
  (or standalone minimum) throws at startup
  (`TxQ.cpp:1914-1980`). **verified** for the clamps
  (`config_clamps_*`); the throw is **documented-only**.

## 5. Load fee track (F5)

- The load track holds local, remote, and cluster scale factors,
  all starting at the normal fee 256, with increase and decrease
  fractions of 1/4 and a maximum of `256 * 1000000 = 256000000`
  (`LoadFeeTrack.h:44-157`). **verified** (`load_initial_factor`,
  `load_max_value`)
- Raising the local fee is two-step: the first call only
  increments the raise count and returns false with the fee
  unchanged (but `isLoadedLocal` already reports true); from the
  second call, the local fee first jumps up to the remote fee if
  below it, then grows by a floored quarter, capped at the
  maximum, returning whether it changed. From 256 the sequence
  is 320, 400, 500, 625 (`LoadFeeTrack.cpp:31-57`).
  **verified** (`load_first_raise_no_change`,
  `load_second_raise_quarter`, `load_raise_sequence_625`,
  `load_raise_jumps_to_remote_first`, `load_raise_at_cap_no_change`)
- Lowering resets the raise count, cuts the local fee by a
  floored quarter, and floors it at 256; at 256 it returns false
  (`LoadFeeTrack.cpp:59-78`). **verified** (`load_lower_*`)
- The reported load factor is the maximum of cluster, local, and
  remote. The scaling pair used for fee computation is
  `(max(local, remote), max(remote, cluster))`, so the cluster
  factor never raises the first element and the local factor
  never raises the second (`LoadFeeTrack.h:88-110`).
  **verified** (`load_factor_max_of_three`,
  `load_scaling_factors_pair`, `load_is_loaded_cluster_only`)
- `scaleFeeLoad` returns a zero fee unchanged and otherwise
  computes `floor(fee * feeFactor / 256)`, throwing on overflow;
  its `Fees` argument is unused in the pinned implementation.
  An unlimited (privileged) caller pays the remote factor instead
  only while the fee factor is strictly above the remote factor
  and strictly below four times it; at exactly 4x the privilege
  ends (`LoadFeeTrack.cpp:82-110`). **verified** (`scale_load_*`)
- The minimum fee gate applies this scaling to the base fee and
  rejects an open-ledger transaction paying less with
  `telINSUF_FEE_P` (-394); on a closed ledger the sufficiency
  check is skipped (`src/xrpld/app/tx/detail/Transactor.cpp:
  369-412`). **verified** (`min_fee_gate_*`)
- The remote factor is set from validation fees for the ledger
  and its parent: sorted, element `size // 2` (the upper median
  for even counts), or the base 256 when there are none
  (`src/xrpld/app/ledger/detail/LedgerMaster.cpp:999-1028`).
  **verified** (`remote_fee_*`)
- At this pin, no production caller in `src/xrpld` calls
  `raiseLocalFee`, `lowerLocalFee`, or `setClusterFee`; the only
  callers are unit tests, and the cluster timer only reads the
  local fee to report it (`src/xrpld/app/misc/NetworkOPs.cpp:
  1118-1149`). So in production the local and cluster factors
  stay at 256 and the moving part is the remote factor, unless a
  caller outside `src/xrpld` exists, which is **unproven**.
  **verified** by grep over the pinned checkout; the negative is
  bounded to that tree.
- Server load reporting takes the maximum of the server load
  factor and the TxQ open-ledger level rescaled into load units,
  so fee escalation alone can raise the reported load factor
  (`src/xrpld/app/misc/NetworkOPs.cpp:2845-2916`). **verified**
  (`server_load_*`)

## 6. Exact result codes (F6)

Values counted from the anchored enum entries in `TER.h`
(`telLOCAL_ERROR = -399` at line 52, `tefFAILURE = -199` at
line 166, `terRETRY = -99` at line 214, `tesSUCCESS = 0` at
line 244); the tel range is local-only, not forwarded, with no
fee check (`TER.h:42-69`), and `terQUEUED` is the one retry code
that indicates forwarding (`TER.h:198-230`). Class predicates
are range checks (`TER.h:649-678`). **verified** (`ter_*`)

| Code | Value | Where produced here |
|---|---|---|
| telINSUF_FEE_P | -394 | minimum-fee gate; series clearing |
| telCAN_NOT_QUEUE | -392 | canBeHeld; wrong next sequence |
| telCAN_NOT_QUEUE_BALANCE | -391 | fees in flight vs balance/reserve |
| telCAN_NOT_QUEUE_BLOCKS | -390 | blocker cannot enter |
| telCAN_NOT_QUEUE_BLOCKED | -389 | queued blocker blocks others |
| telCAN_NOT_QUEUE_FEE | -388 | replacement fee too low |
| telCAN_NOT_QUEUE_FULL | -387 | account cap; full-queue eviction loss |
| tefPAST_SEQ | -190 | sequence below account sequence |
| tefNO_TICKET | -180 | ticket missing and not forthcoming |
| terNO_ACCOUNT | -96 | account not in ledger |
| terPRE_SEQ | -92 | sequence above account sequence |
| terQUEUED | -89 | held in queue |
| terPRE_TICKET | -88 | ticket not yet in ledger |
| tesSUCCESS | 0 | admissible / applied |

## Findings

- F1. Escalation is a cliff, not a slope: at or below the
  expected count the required level is 256, and one transaction
  past it at default minimums the requirement jumps to 136125
  and then grows quadratically, priced off the closed ledger's
  median fee level floored at 128000.
- F2. Admission is a gauntlet with exact codes: preflight, then
  direct apply at or above the required level, then account,
  ticket, blocker, replacement, sequence, balance, series, and
  full-queue checks, each with its own tel/tef/ter result;
  queueing itself returns `terQUEUED` (-89).
- F3. Replacement needs strictly more than 1.25x the old level
  at defaults (641 to replace 512; exactly 640 is
  `telCAN_NOT_QUEUE_FEE`), one level stricter than the overview
  comment states.
- F4. Ordering is fee-descending with parent-hash-xor tie-breaks
  rebuilt each ledger; accept stops at the first under-priced
  candidate, keeps `tel` failures despite the comment, and a
  fresh entry takes 11 failed accept attempts to be removed,
  with retry/drop penalties then squeezing the account.
- F5. The load track's local raise is two-step and quarter-step
  (256, then 320/400/500/625) with a 256000000 cap, the
  unlimited privilege ends at exactly 4x remote, the remote
  factor is the upper median of validation fees, and at this
  pin nothing in production raises the local or cluster factor.
- F6. Every queue outcome has a stable exact numeric code
  (tel -394..-387, tef -190/-180, ter -96..-88), counted from
  the anchored enums rather than assumed.

## Unproven

Live queue contents, configured `[transaction_queue]` values on
any node, current base fee and load factors, preflight/preclaim
and consequences behaviour for any real transaction type,
ticket and blocker handling against a real ledger, consensus
timing that sets the time-leap flag, validation fee values from
real validators, any caller of the local/cluster load setters
outside `src/xrpld`, and admission behaviour under real load are
all **unproven** by this pack. The harness proves the cited
arithmetic and decision taxonomy in a synthetic model only.
