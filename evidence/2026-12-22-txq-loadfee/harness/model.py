#!/usr/bin/env python3
"""Offline TxQ admission, fee escalation, queue ordering, replacement,
retry, and load-fee model.

Pinned postfiatd 0085a1ff885d6a446369cf73a4430f75af22be55.
Setup/defaults: src/xrpld/app/misc/TxQ.h:64,81-155.
Fee level paid / increase: src/xrpld/app/misc/detail/TxQ.cpp:38-79.
FeeMetrics update/scale/series: TxQ.cpp:83-275.
canBeHeld / isFull: TxQ.cpp:374-447.
Series clearing: TxQ.cpp:517-614. Admission overview: TxQ.cpp:616-727.
TxQ::apply: TxQ.cpp:729-1351.
processClosedLedger / accept: TxQ.cpp:1365-1603.
nextQueuableSeq: TxQ.cpp:1608-1666. Direct apply: TxQ.cpp:1668-1747.
Metrics / required fee / RPC drops: TxQ.cpp:1777-1910.
Config setup: TxQ.cpp:1914-1980.
Ordering: TxQ.h:630-660. Retries/penalties: TxQ.h:566-580,674-687.
Load fee: src/xrpld/app/misc/LoadFeeTrack.h:44-167;
src/xrpld/app/misc/detail/LoadFeeTrack.cpp:31-110.
Result codes: include/xrpl/protocol/TER.h:42-69,148-188,192-245,
649-678. Minimum-fee gate: src/xrpld/app/tx/detail/Transactor.cpp:
369-412. Remote fee median: src/xrpld/app/ledger/detail/
LedgerMaster.cpp:999-1028. Server load reporting:
src/xrpld/app/misc/NetworkOPs.cpp:2845-2916.
Synthetic integer arithmetic only; it does not execute postfiatd code,
signatures, preflight/preclaim, ledger views, tickets in a ledger,
consensus, or a live node. No ledger, no funds, no transaction.
"""
import hashlib, json, sys

PIN = "0085a1ff885d6a446369cf73a4430f75af22be55"
BASE_LEVEL = 256                 # TxQ.h:64
LEDGERS_IN_QUEUE = 20            # TxQ.h:81
QUEUE_SIZE_MIN = 2000            # TxQ.h:87
RETRY_SEQUENCE_PERCENT = 25      # TxQ.h:97
MIN_ESCALATION_MULTIPLIER = BASE_LEVEL * 500   # 128000, TxQ.h:100
MIN_TXN_IN_LEDGER = 32           # TxQ.h:103
MIN_TXN_IN_LEDGER_SA = 1000      # TxQ.h:106
TARGET_TXN_IN_LEDGER = 256       # TxQ.h:109
NORMAL_INCREASE_PERCENT = 20     # TxQ.h:132
SLOW_DECREASE_PERCENT = 50       # TxQ.h:146
MAX_TXN_PER_ACCOUNT = 10         # TxQ.h:148
MIN_LAST_LEDGER_BUFFER = 2       # TxQ.h:155
RETRIES_ALLOWED = 10             # TxQ.h:580
MULDIV_MAX = (1 << 64) - 1       # include/xrpl/basics/mulDiv.h:28
LFT_NORMAL = 256                 # LoadFeeTrack.h:141-142
LFT_INC_FRACTION = 4             # LoadFeeTrack.h:143-144
LFT_DEC_FRACTION = 4             # LoadFeeTrack.h:145-146
LFT_MAX = LFT_NORMAL * 1000000   # 256000000, LoadFeeTrack.h:147

# Exact result-code values, counted from the anchored enum entries in
# TER.h (telLOCAL_ERROR=-399 at :52, tefFAILURE=-199 at :166,
# terRETRY=-99 at :214, tesSUCCESS=0 at :244).
TER = {
    "telINSUF_FEE_P": -394,        # TER.h:57
    "telCAN_NOT_QUEUE": -392,      # TER.h:59
    "telCAN_NOT_QUEUE_BALANCE": -391,   # TER.h:60
    "telCAN_NOT_QUEUE_BLOCKS": -390,    # TER.h:61
    "telCAN_NOT_QUEUE_BLOCKED": -389,   # TER.h:62
    "telCAN_NOT_QUEUE_FEE": -388,       # TER.h:63
    "telCAN_NOT_QUEUE_FULL": -387,      # TER.h:64
    "tefINTERNAL": -192,           # TER.h:173
    "tefPAST_SEQ": -190,           # TER.h:175
    "tefNO_TICKET": -180,          # TER.h:185
    "terNO_ACCOUNT": -96,          # TER.h:217
    "terPRE_SEQ": -92,             # TER.h:221
    "terQUEUED": -89,              # TER.h:225
    "terPRE_TICKET": -88,          # TER.h:226
    "tesSUCCESS": 0,               # TER.h:244
}

def mul_div(value, mul, div):
    """mulDiv: floor(value*mul/div), None on overflow past uint64.
    include/xrpl/basics/mulDiv.h:28-41."""
    result = (value * mul) // div
    return None if result > MULDIV_MAX else result

def fee_level_paid(fee_paid, base_fee, default_base_fee=0):
    """getFeeLevelPaid, TxQ.cpp:38-64. A zero base fee is shifted by
    the default base fee (or 1 if that is also zero) on both sides;
    a non-positive effective fee or base yields level 0."""
    mod = 0
    if base_fee <= 0:
        mod = default_base_fee if default_base_fee != 0 else 1
    effective_base = base_fee + mod
    effective_paid = fee_paid + mod
    if effective_paid <= 0 or effective_base <= 0:
        return 0
    result = mul_div(effective_paid, BASE_LEVEL, effective_base)
    return MULDIV_MAX if result is None else result

def to_drops(level, base_fee):
    """TxQ.h:861-867; overflow falls back to the native maximum,
    represented here by None (the C++ cMaxNativeN sentinel)."""
    return mul_div(level, base_fee, BASE_LEVEL)

def to_fee_level(drops, base_fee):
    """TxQ.h:869-874; overflow falls back to uint64 max."""
    result = mul_div(drops, BASE_LEVEL, base_fee)
    return MULDIV_MAX if result is None else result

def increase(level, percent):
    """TxQ.cpp:74-79."""
    result = mul_div(level, 100 + percent, 100)
    return MULDIV_MAX if result is None else result

def scale_fee_level(current, target, multiplier):
    """FeeMetrics::scaleFeeLevel, TxQ.cpp:172-192. At or below the
    expected count the required level is the base level; above it,
    multiplier * current^2 / target^2 (floored, capped on overflow)."""
    if current > target:
        result = mul_div(multiplier, current * current, target * target)
        return MULDIV_MAX if result is None else result
    return BASE_LEVEL

def sum_first_squares(x):
    """detail::sumOfFirstSquares, TxQ.cpp:196-213 (returns ok, sum)."""
    if x >= (1 << 21):
        return (False, MULDIV_MAX)
    return (True, (x * (x + 1) * (2 * x + 1)) // 6)

def escalated_series_fee_level(current, extra, series_size, target,
                               multiplier):
    """FeeMetrics::escalatedSeriesFeeLevel, TxQ.cpp:233-275.
    Returns (ok, total). Caller asserts current+extra > target."""
    first = current + extra
    last = first + series_size - 1
    ok_last, sum_last = sum_first_squares(last)
    _, sum_before = sum_first_squares(first - 1)
    if not ok_last:
        return (False, sum_last)
    total = mul_div(multiplier, sum_last - sum_before, target * target)
    if total is None:
        return (False, MULDIV_MAX)
    return (True, total)

def escalation_multiplier(fee_levels, minimum=MIN_ESCALATION_MULTIPLIER):
    """Median term of FeeMetrics::update, TxQ.cpp:150-166: empty
    ledger resets to the minimum; otherwise the two middle levels
    are averaged with a +1 before halving, then floored at minimum."""
    if not fee_levels:
        return minimum
    levels = sorted(fee_levels)
    size = len(levels)
    median = (levels[size // 2] + levels[(size - 1) // 2] + 1) // 2
    return max(median, minimum)

def update_expected(expected, size, time_leap, recent,
                    minimum=MIN_TXN_IN_LEDGER,
                    target=TARGET_TXN_IN_LEDGER,
                    maximum=None,
                    normal_pct=NORMAL_INCREASE_PERCENT,
                    slow_pct=SLOW_DECREASE_PERCENT):
    """Expected-count term of FeeMetrics::update, TxQ.cpp:109-148.
    `recent` is the circular buffer of inflated counts above target
    (capacity ledgersInQueue in C++; modelled as a plain list here).
    Returns (new_expected, new_recent)."""
    recent = list(recent)
    if time_leap:
        cut = 100 - slow_pct
        upper = max((expected * cut) // 100, minimum)
        value = (size * cut) // 100
        new_expected = min(max(value, minimum), upper)
        return (new_expected, [])
    if size > expected or size > target:
        inflated = mul_div(size, 100 + normal_pct, 100)
        recent.append(MULDIV_MAX if inflated is None else inflated)
        peak = max(recent)
        nxt = peak if peak >= expected else (expected * 9 + peak) // 10
        if maximum is not None:
            nxt = min(nxt, maximum)
        return (nxt, recent)
    return (expected, recent)

def fee_metrics_ctor(stand_alone=False, minimum=MIN_TXN_IN_LEDGER,
                     minimum_sa=MIN_TXN_IN_LEDGER_SA,
                     target=TARGET_TXN_IN_LEDGER, maximum=None):
    """FeeMetrics constructor clamps, TxQ.h:402-421: target is raised
    to the minimum; a configured maximum below target is raised to
    target. Returns (minimum_count, target_count, maximum_count)."""
    min_count = minimum_sa if stand_alone else minimum
    target_count = min_count if target < min_count else target
    if maximum is None:
        max_count = None
    else:
        max_count = target_count if maximum < target_count else maximum
    return (min_count, target_count, max_count)

def is_full(max_size, queue_size, fill_percent=100):
    """TxQ::isFull, TxQ.cpp:374-381. No maximum yet means not full."""
    if max_size is None:
        return False
    return queue_size >= (max_size * fill_percent // 100)

def can_be_held(prev_txn_id=False, account_txn_id=False,
                fail_hard=False, last_valid=None, ledger_seq=100,
                account_in_queue=True, replacement=False,
                account_count=0, tx_is_ticket=False,
                tx_seq=None, next_queuable=None,
                next_after_gap_is_seq=False,
                maximum_per_account=MAX_TXN_PER_ACCOUNT,
                buffer=MIN_LAST_LEDGER_BUFFER):
    """TxQ::canBeHeld, TxQ.cpp:383-447. Returns a TER token."""
    if prev_txn_id or account_txn_id or fail_hard:
        return "telCAN_NOT_QUEUE"
    if last_valid is not None and last_valid < ledger_seq + buffer:
        return "telCAN_NOT_QUEUE"
    if not account_in_queue:
        return "tesSUCCESS"
    if replacement:
        return "tesSUCCESS"
    if account_count < maximum_per_account:
        return "tesSUCCESS"
    if tx_is_ticket:
        return "telCAN_NOT_QUEUE_FULL"
    if tx_seq != next_queuable:
        return "telCAN_NOT_QUEUE_FULL"
    if next_after_gap_is_seq:
        return "tesSUCCESS"
    return "telCAN_NOT_QUEUE_FULL"

def blocker_gate(is_blocker, account_count, replaces_lone):
    """TxQ.cpp:837-856: a blocker may only enter an empty account
    queue or replace its lone entry."""
    if not is_blocker:
        return "tesSUCCESS"
    if account_count > 1:
        return "telCAN_NOT_QUEUE_BLOCKS"
    if account_count == 1 and not replaces_lone:
        return "telCAN_NOT_QUEUE_BLOCKS"
    return "tesSUCCESS"

def blocked_gate(account_count, first_is_blocker, replaces_first):
    """TxQ.cpp:881-893: a queued lone blocker blocks everything
    except its own replacement."""
    if account_count == 1 and first_is_blocker and not replaces_first:
        return "telCAN_NOT_QUEUE_BLOCKED"
    return "tesSUCCESS"

def replacement_gate(new_level, old_level,
                     percent=RETRY_SEQUENCE_PERCENT):
    """TxQ.cpp:898-930: strictly greater than the increased old
    level is required; equality is rejected."""
    if new_level > increase(old_level, percent):
        return "tesSUCCESS"
    return "telCAN_NOT_QUEUE_FEE"

def seq_gate(account_seq, tx_seq):
    """Empty-account-queue sequence check, TxQ.cpp:946-958."""
    if account_seq > tx_seq:
        return "tefPAST_SEQ"
    if account_seq < tx_seq:
        return "terPRE_SEQ"
    return "tesSUCCESS"

def ticket_gate(ticket_in_ledger, ticket_value, account_seq):
    """TxQ.cpp:766-780: a missing ticket at or below the account
    sequence can never appear; above it, it may still arrive."""
    if ticket_in_ledger:
        return "tesSUCCESS"
    if ticket_value < account_seq:
        return "tefNO_TICKET"
    return "terPRE_TICKET"

def balance_gate(total_fee, balance, reserve, base):
    """TxQ.cpp:1116-1125: fees in flight at or above the balance, or
    at or above the reserve when the reserve exceeds 10x base fee."""
    if total_fee >= balance or (reserve > 10 * base
                                 and total_fee >= reserve):
        return "telCAN_NOT_QUEUE_BALANCE"
    return "tesSUCCESS"

def full_queue_gate(candidate_level, last_level, end_account_levels,
                   same_account_only=False):
    """TxQ.cpp:1243-1315: when full and not replacing, the candidate
    must strictly beat the effective level of the cheapest other
    account (its last level, or the floored average of that
    account's queued levels when that is not already higher)."""
    if same_account_only:
        return "telCAN_NOT_QUEUE_FULL"
    if last_level > candidate_level or len(end_account_levels) == 1:
        effective = last_level
    else:
        effective = sum(end_account_levels) // len(end_account_levels)
    if candidate_level > effective:
        return "tesSUCCESS"
    return "telCAN_NOT_QUEUE_FULL"

def series_clear_gate(total_paid, required):
    """tryClearAccountQueueUpThruTx fee gate, TxQ.cpp:541-559:
    overflow (required None) or underpayment both give
    telINSUF_FEE_P and fall back to normal queueing."""
    if required is None:
        return "telINSUF_FEE_P"
    if total_paid < required:
        return "telINSUF_FEE_P"
    return "tesSUCCESS"

def order_candidates(candidates, parent_hash):
    """OrderCandidates, TxQ.h:652-659: fee level descending, ties by
    (txID xor parentHash) ascending. Candidates are (name, level,
    txid) with txid a synthetic integer standing in for the hash."""
    return [name for name, _, _ in sorted(
        candidates, key=lambda c: (-c[1], c[2] ^ parent_hash))]

def accept_pass(candidates, required_level, account_first_seq):
    """Accept iteration shape, TxQ.cpp:1449-1566: walk fee order;
    skip a sequence candidate that is not its account's first;
    stop (break, not skip) at the first candidate below the
    required level. Candidates are (name, level, account, seq,
    is_ticket) already in fee order. Returns attempted names."""
    attempted = []
    for name, level, account, seq, is_ticket in candidates:
        if not is_ticket and seq > account_first_seq[account]:
            continue
        if level >= required_level:
            attempted.append(name)
        else:
            break
    return attempted

def accept_outcome(applied, result_class, retries_remaining,
                   retry_penalty=False, drop_penalty=False,
                   account_size=1, queue_95_full=False,
                   is_ticket=False):
    """Accept failure handling, TxQ.cpp:1481-1560. Returns
    (action, new_retries, penalty) where action is one of
    remove-applied, remove-failed, keep, drop-self-ticket,
    drop-last. Note: only tef/tem classes (or exhausted retries)
    remove here; a tel result is kept and decremented."""
    if applied:
        return ("remove-applied", retries_remaining, None)
    if result_class in ("tef", "tem") or retries_remaining <= 0:
        penalty = "retryPenalty" if retries_remaining <= 0 \
            else "dropPenalty"
        return ("remove-failed", retries_remaining, penalty)
    if retry_penalty and retries_remaining > 2:
        new_retries = 1
    else:
        new_retries = retries_remaining - 1
    if drop_penalty and account_size > 1 and queue_95_full:
        if is_ticket:
            return ("drop-self-ticket", new_retries, None)
        return ("drop-last", new_retries, None)
    return ("keep", new_retries, None)

def retries_until_removed():
    """Failed accept attempts from a fresh entry (retriesRemaining
    starts at retriesAllowed, TxQ.h:580 / TxQ.cpp:291) until the
    removal branch fires, TxQ.cpp:1492-1504,1512-1515."""
    retries = RETRIES_ALLOWED
    attempts = 0
    while True:
        attempts += 1
        action, retries, _ = accept_outcome(False, "ter", retries)
        if action == "remove-failed":
            return attempts

def process_closed_max_size(expected, time_leap, previous=None,
                            ledgers=LEDGERS_IN_QUEUE,
                            minimum=QUEUE_SIZE_MIN):
    """TxQ.cpp:1375-1377: maximum queue size is only recomputed
    when consensus is not slow (no time leap)."""
    if time_leap:
        return previous
    return max(expected * ledgers, minimum)

def expired(last_valid, ledger_seq):
    """TxQ.cpp:1380-1391: LastLedgerSequence at or before the
    closed ledger sequence is removed and sets dropPenalty."""
    return last_valid is not None and last_valid <= ledger_seq

def next_queuable(account_seq, queued):
    """nextQueuableSeqImpl, TxQ.cpp:1621-1666. `queued` maps a
    sequence value to its following sequence (consequences
    followingSeq, modelled as seq+1 unless overridden). Tickets
    are not sequence entries and are absent from this map."""
    seqs = sorted(s for s in queued if s >= account_seq)
    if not seqs or seqs[0] != account_seq:
        return account_seq
    attempt = queued[seqs[0]]
    for seq in seqs[1:]:
        if attempt < seq:
            break
        attempt = queued[seq]
    return attempt

def direct_apply_gate(account_in_ledger, tx_is_ticket, tx_seq,
                      account_seq, fee_level, required_level):
    """tryDirectApply gates, TxQ.cpp:1678-1747. Returns True when a
    direct apply is attempted (its result is then returned as-is,
    even on failure), False to fall through to queueing checks."""
    if not account_in_ledger:
        return False
    if not tx_is_ticket and tx_seq != account_seq:
        return False
    return fee_level >= required_level

def min_processing_level(full, cheapest_level):
    """getMetrics, TxQ.cpp:1791-1792."""
    return cheapest_level + 1 if full else BASE_LEVEL

def required_fee_drops(required_level, base_fee):
    """getTxRequiredFeeAndSeq fee term, TxQ.cpp:1816-1820 (overflow
    falls back to int64 max, represented by None here)."""
    return mul_div(required_level, base_fee, BASE_LEVEL)

def rpc_open_ledger_fee(open_level, base_fee, reference_level=BASE_LEVEL):
    """doRPC drops term, TxQ.cpp:1887-1907: a zero base fee with
    escalation active is treated as 1 drop, and the converted fee
    is bumped by 1 drop if flooring made it convert back below
    the open-ledger level."""
    effective_base = base_fee
    if not base_fee and open_level != reference_level:
        effective_base = 1
    fee = to_drops(open_level, effective_base)
    if effective_base and to_fee_level(fee, effective_base) < open_level:
        fee += 1
    return fee

def config_clamps(normal_pct, slow_pct):
    """setup_TxQ percentage clamps, TxQ.cpp:1959-1973."""
    return (min(max(normal_pct, 0), 1000),
            min(max(slow_pct, 0), 100))

class LoadFee:
    """LoadFeeTrack, LoadFeeTrack.h:44-157 and .cpp:31-78."""
    def __init__(self, local=LFT_NORMAL, remote=LFT_NORMAL,
                 cluster=LFT_NORMAL, raise_count=0):
        self.local = local
        self.remote = remote
        self.cluster = cluster
        self.raise_count = raise_count

    def raise_local(self):
        self.raise_count += 1
        if self.raise_count < 2:
            return False
        orig = self.local
        if self.local < self.remote:
            self.local = self.remote
        self.local += self.local // LFT_INC_FRACTION
        if self.local > LFT_MAX:
            self.local = LFT_MAX
        return orig != self.local

    def lower_local(self):
        orig = self.local
        self.raise_count = 0
        self.local -= self.local // LFT_DEC_FRACTION
        if self.local < LFT_NORMAL:
            self.local = LFT_NORMAL
        return orig != self.local

    def load_factor(self):
        return max(self.cluster, self.local, self.remote)

    def scaling_factors(self):
        return (max(self.local, self.remote),
                max(self.remote, self.cluster))

    def is_loaded_local(self):
        return self.raise_count != 0 or self.local != LFT_NORMAL

    def is_loaded_cluster(self):
        return (self.raise_count != 0 or self.local != LFT_NORMAL
                or self.cluster != LFT_NORMAL)

def scale_fee_load(fee, track, unlimited=False):
    """scaleFeeLoad, LoadFeeTrack.cpp:82-110. The Fees argument is
    unused by the pinned implementation. Overflow throws in C++;
    represented by None here."""
    if fee == 0:
        return fee
    fee_factor, remote_factor = track.scaling_factors()
    if unlimited and fee_factor > remote_factor \
            and fee_factor < 4 * remote_factor:
        fee_factor = remote_factor
    return mul_div(fee, fee_factor, LFT_NORMAL)

def remote_fee_from_validations(fees, base=LFT_NORMAL):
    """LedgerMaster.cpp:999-1028: sorted validation fees, element
    at size//2 (upper median for even counts); empty means base."""
    if not fees:
        return base
    return sorted(fees)[len(fees) // 2]

def minimum_fee_gate(fee_paid, fee_due, ledger_open=True):
    """Transactor::checkFee open-ledger term, Transactor.cpp:
    399-412. On a closed ledger the sufficiency check is skipped."""
    if ledger_open and fee_paid < fee_due:
        return "telINSUF_FEE_P"
    return "tesSUCCESS"

def server_load_factor(load_factor_server, open_level,
                       load_base=LFT_NORMAL,
                       reference_level=BASE_LEVEL):
    """NetworkOPs.cpp:2848-2861: reported load factor is the max of
    the server factor and the escalation level rescaled to load
    units."""
    escalation = mul_div(open_level, load_base, reference_level)
    if escalation is None:
        escalation = MULDIV_MAX
    return max(load_factor_server, escalation)

def run():
    cases = []
    def rec(name, expected, actual):
        cases.append({"case": name, "expected": expected,
                      "actual": actual, "pass": expected == actual})

    # Defaults and exact codes
    rec("base_level_256", 256, BASE_LEVEL)
    rec("setup_defaults", [20, 2000, 25, 128000, 32, 1000, 256, 20,
                           50, 10, 2],
        [LEDGERS_IN_QUEUE, QUEUE_SIZE_MIN, RETRY_SEQUENCE_PERCENT,
         MIN_ESCALATION_MULTIPLIER, MIN_TXN_IN_LEDGER,
         MIN_TXN_IN_LEDGER_SA, TARGET_TXN_IN_LEDGER,
         NORMAL_INCREASE_PERCENT, SLOW_DECREASE_PERCENT,
         MAX_TXN_PER_ACCOUNT, MIN_LAST_LEDGER_BUFFER])
    rec("ter_tel_can_not_queue", -392, TER["telCAN_NOT_QUEUE"])
    rec("ter_tel_balance", -391, TER["telCAN_NOT_QUEUE_BALANCE"])
    rec("ter_tel_blocks", -390, TER["telCAN_NOT_QUEUE_BLOCKS"])
    rec("ter_tel_blocked", -389, TER["telCAN_NOT_QUEUE_BLOCKED"])
    rec("ter_tel_fee", -388, TER["telCAN_NOT_QUEUE_FEE"])
    rec("ter_tel_full", -387, TER["telCAN_NOT_QUEUE_FULL"])
    rec("ter_tel_insuf_fee_p", -394, TER["telINSUF_FEE_P"])
    rec("ter_tef_past_seq", -190, TER["tefPAST_SEQ"])
    rec("ter_tef_no_ticket", -180, TER["tefNO_TICKET"])
    rec("ter_ter_no_account", -96, TER["terNO_ACCOUNT"])
    rec("ter_ter_pre_seq", -92, TER["terPRE_SEQ"])
    rec("ter_ter_queued", -89, TER["terQUEUED"])
    rec("ter_ter_pre_ticket", -88, TER["terPRE_TICKET"])

    # Fee level conversion
    rec("fee_level_reference", 256, fee_level_paid(10, 10))
    rec("fee_level_double", 512, fee_level_paid(20, 10))
    rec("fee_level_floor", 281, fee_level_paid(11, 10))
    rec("fee_level_zero_paid", 0, fee_level_paid(0, 10))
    rec("fee_level_zero_base_default", 256,
        fee_level_paid(0, 0, default_base_fee=10))
    rec("fee_level_zero_base_zero_default", 512,
        fee_level_paid(1, 0, default_base_fee=0))
    rec("to_drops_reference", 10, to_drops(256, 10))
    rec("to_drops_floor", 10, to_drops(281, 10))
    rec("to_fee_level_floor", 281, to_fee_level(11, 10))
    rec("increase_25pct_512", 640, increase(512, 25))
    rec("increase_floor", 638, increase(511, 25))

    # Escalation required level
    rec("scale_below_target_base", 256, scale_fee_level(10, 32, 128000))
    rec("scale_at_target_base", 256, scale_fee_level(32, 32, 128000))
    rec("scale_just_above_target", 136125,
        scale_fee_level(33, 32, 128000))
    rec("scale_double_target", 512000, scale_fee_level(64, 32, 128000))
    rec("scale_quadratic_growth", 2048000,
        scale_fee_level(128, 32, 128000))
    rec("series_sum_squares_2", [True, 5], list(sum_first_squares(2)))
    rec("series_sum_squares_overflow", [False, MULDIV_MAX],
        list(sum_first_squares(1 << 21)))
    rec("series_total_two", [True, 264125],
        list(escalated_series_fee_level(32, 0, 2, 32, 128000)))
    rec("series_overflow_not_ok", False,
        escalated_series_fee_level(1 << 21, 0, 2, 32, 128000)[0])

    # Median multiplier and expected-count update
    rec("multiplier_empty_minimum", 128000, escalation_multiplier([]))
    rec("multiplier_below_minimum_floored", 128000,
        escalation_multiplier([256, 256, 256]))
    rec("multiplier_odd_median", 200000,
        escalation_multiplier([256, 200000, 300000]))
    rec("multiplier_even_average_plus_one", 150000,
        escalation_multiplier([100000, 200000]))
    rec("expected_no_growth_small_ledger", [32, []],
        list(update_expected(32, 10, False, [])))
    rec("expected_grows_to_inflated", [600, [600]],
        list(update_expected(32, 500, False, [])))
    rec("expected_shrinks_slowly", [486, [300, 360]],
        list(update_expected(500, 300, False, [300])))
    rec("expected_capped_by_maximum", 400,
        update_expected(32, 500, False, [], maximum=400)[0])
    rec("expected_time_leap_halves", [50, []],
        list(update_expected(100, 200, True, [999])))
    rec("expected_time_leap_floor_minimum", 32,
        update_expected(100, 10, True, [])[0])
    rec("ctor_target_raised_to_minimum", [1000, 1000, None],
        list(fee_metrics_ctor(stand_alone=True)))
    rec("ctor_maximum_raised_to_target", [32, 256, 256],
        list(fee_metrics_ctor(maximum=100)))

    # canBeHeld gates
    rec("held_prev_txn_id", "telCAN_NOT_QUEUE",
        can_be_held(prev_txn_id=True))
    rec("held_account_txn_id", "telCAN_NOT_QUEUE",
        can_be_held(account_txn_id=True))
    rec("held_fail_hard", "telCAN_NOT_QUEUE",
        can_be_held(fail_hard=True))
    rec("held_last_valid_too_close", "telCAN_NOT_QUEUE",
        can_be_held(last_valid=101, ledger_seq=100))
    rec("held_last_valid_at_buffer_ok", "tesSUCCESS",
        can_be_held(last_valid=102, ledger_seq=100,
                    account_in_queue=False))
    rec("held_new_account_ok", "tesSUCCESS",
        can_be_held(account_in_queue=False))
    rec("held_replacement_ok_at_cap", "tesSUCCESS",
        can_be_held(replacement=True, account_count=10))
    rec("held_under_account_cap", "tesSUCCESS",
        can_be_held(account_count=9))
    rec("held_at_cap_ticket_full", "telCAN_NOT_QUEUE_FULL",
        can_be_held(account_count=10, tx_is_ticket=True))
    rec("held_at_cap_wrong_seq_full", "telCAN_NOT_QUEUE_FULL",
        can_be_held(account_count=10, tx_seq=55, next_queuable=54,
                    next_after_gap_is_seq=True))
    rec("held_at_cap_gap_fill_ok", "tesSUCCESS",
        can_be_held(account_count=10, tx_seq=54, next_queuable=54,
                    next_after_gap_is_seq=True))
    rec("held_at_cap_top_off_full", "telCAN_NOT_QUEUE_FULL",
        can_be_held(account_count=10, tx_seq=54, next_queuable=54,
                    next_after_gap_is_seq=False))

    # Blocker / blocked / replacement / sequence / ticket
    rec("blocker_empty_ok", "tesSUCCESS", blocker_gate(True, 0, False))
    rec("blocker_replaces_lone_ok", "tesSUCCESS",
        blocker_gate(True, 1, True))
    rec("blocker_with_others_blocks", "telCAN_NOT_QUEUE_BLOCKS",
        blocker_gate(True, 2, False))
    rec("blocker_not_replacing_lone_blocks", "telCAN_NOT_QUEUE_BLOCKS",
        blocker_gate(True, 1, False))
    rec("blocked_by_lone_blocker", "telCAN_NOT_QUEUE_BLOCKED",
        blocked_gate(1, True, False))
    rec("blocked_replacing_blocker_ok", "tesSUCCESS",
        blocked_gate(1, True, True))
    rec("replacement_equal_125_rejected", "telCAN_NOT_QUEUE_FEE",
        replacement_gate(640, 512))
    rec("replacement_above_125_ok", "tesSUCCESS",
        replacement_gate(641, 512))
    rec("replacement_floor_boundary", "tesSUCCESS",
        replacement_gate(639, 511))
    rec("seq_past", "tefPAST_SEQ", seq_gate(10, 9))
    rec("seq_pre", "terPRE_SEQ", seq_gate(10, 11))
    rec("seq_exact_ok", "tesSUCCESS", seq_gate(10, 10))
    rec("ticket_missing_low", "tefNO_TICKET", ticket_gate(False, 9, 10))
    rec("ticket_missing_future", "terPRE_TICKET",
        ticket_gate(False, 10, 10))
    rec("ticket_present_ok", "tesSUCCESS", ticket_gate(True, 9, 10))

    # Balance and full-queue eviction
    rec("balance_fees_equal_balance", "telCAN_NOT_QUEUE_BALANCE",
        balance_gate(100, 100, 20, 1))
    rec("balance_fees_equal_reserve", "telCAN_NOT_QUEUE_BALANCE",
        balance_gate(20, 1000, 20, 1))
    rec("balance_reserve_ignored_small", "tesSUCCESS",
        balance_gate(20, 1000, 20, 2))
    rec("balance_under_both_ok", "tesSUCCESS",
        balance_gate(19, 1000, 20, 1))
    rec("full_equal_level_rejected", "telCAN_NOT_QUEUE_FULL",
        full_queue_gate(512, 512, [512]))
    rec("full_above_cheapest_ok", "tesSUCCESS",
        full_queue_gate(513, 512, [512]))
    rec("full_average_binds", "telCAN_NOT_QUEUE_FULL",
        full_queue_gate(700, 256, [256, 1792]))
    rec("full_above_average_ok", "tesSUCCESS",
        full_queue_gate(1025, 256, [256, 1792]))
    rec("full_same_account_only", "telCAN_NOT_QUEUE_FULL",
        full_queue_gate(999999, 256, [256], same_account_only=True))
    rec("is_full_no_maximum", False, is_full(None, 999999))
    rec("is_full_at_maximum", True, is_full(2000, 2000))
    rec("is_full_95_percent", True, is_full(2000, 1900, 95))
    rec("is_full_95_percent_below", False, is_full(2000, 1899, 95))

    # Series clearing gate
    rec("series_underpaid_insuf", "telINSUF_FEE_P",
        series_clear_gate(100, 101))
    rec("series_exact_ok", "tesSUCCESS", series_clear_gate(101, 101))
    rec("series_overflow_insuf", "telINSUF_FEE_P",
        series_clear_gate(10 ** 9, None))

    # Ordering and accept pass
    rec("order_fee_descending", ["hi", "mid", "lo"],
        order_candidates([("lo", 256, 1), ("hi", 1024, 2),
                          ("mid", 512, 3)], parent_hash=0))
    rec("order_tie_xor_parent", ["a", "b"],
        order_candidates([("a", 512, 0b1010), ("b", 512, 0b0101)],
                         parent_hash=0b1111))
    rec("order_tie_flips_with_parent", ["b", "a"],
        order_candidates([("a", 512, 0b1010), ("b", 512, 0b0101)],
                         parent_hash=0))
    rec("accept_skips_nonfirst_seq", ["a1", "b1"],
        accept_pass([("a2", 2048, "A", 11, False),
                     ("a1", 1024, "A", 10, False),
                     ("b1", 512, "B", 7, False)],
                    required_level=512,
                    account_first_seq={"A": 10, "B": 7}))
    rec("accept_breaks_below_required", ["a1"],
        accept_pass([("a1", 1024, "A", 10, False),
                     ("b1", 256, "B", 7, False),
                     ("c1", 256, "C", 3, True)],
                    required_level=512,
                    account_first_seq={"A": 10, "B": 7, "C": 3}))
    rec("accept_ticket_not_seq_skipped", ["t1"],
        accept_pass([("t1", 1024, "A", 99, True)],
                    required_level=512,
                    account_first_seq={"A": 10}))

    # Accept outcomes and retries
    rec("outcome_applied_removed", ["remove-applied", 10, None],
        list(accept_outcome(True, "tes", 10)))
    rec("outcome_tef_removed_drop_penalty",
        ["remove-failed", 10, "dropPenalty"],
        list(accept_outcome(False, "tef", 10)))
    rec("outcome_tem_removed_drop_penalty",
        ["remove-failed", 10, "dropPenalty"],
        list(accept_outcome(False, "tem", 10)))
    rec("outcome_tel_kept_decremented", ["keep", 9, None],
        list(accept_outcome(False, "tel", 10)))
    rec("outcome_ter_kept_decremented", ["keep", 9, None],
        list(accept_outcome(False, "ter", 10)))
    rec("outcome_exhausted_removed_retry_penalty",
        ["remove-failed", 0, "retryPenalty"],
        list(accept_outcome(False, "ter", 0)))
    rec("outcome_retry_penalty_clamps_to_one", ["keep", 1, None],
        list(accept_outcome(False, "ter", 10, retry_penalty=True)))
    rec("outcome_retry_penalty_at_two_decrements", ["keep", 1, None],
        list(accept_outcome(False, "ter", 2, retry_penalty=True)))
    rec("outcome_drop_penalty_ticket_dropped",
        ["drop-self-ticket", 9, None],
        list(accept_outcome(False, "ter", 10, drop_penalty=True,
                            account_size=3, queue_95_full=True,
                            is_ticket=True)))
    rec("outcome_drop_penalty_seq_drops_last", ["drop-last", 9, None],
        list(accept_outcome(False, "ter", 10, drop_penalty=True,
                            account_size=3, queue_95_full=True)))
    rec("outcome_drop_penalty_not_full_kept", ["keep", 9, None],
        list(accept_outcome(False, "ter", 10, drop_penalty=True,
                            account_size=3, queue_95_full=False)))
    rec("retries_until_removed_11", 11, retries_until_removed())

    # Closed-ledger processing, expiry, next queuable
    rec("max_size_minimum_binds", 2000,
        process_closed_max_size(32, False))
    rec("max_size_expected_binds", 10000,
        process_closed_max_size(500, False))
    rec("max_size_time_leap_unchanged", 2000,
        process_closed_max_size(500, True, previous=2000))
    rec("expiry_at_ledger_seq", True, expired(100, 100))
    rec("expiry_after_ledger_seq", False, expired(101, 100))
    rec("expiry_no_last_valid", False, expired(None, 100))
    rec("next_queuable_empty", 10, next_queuable(10, {}))
    rec("next_queuable_contiguous", 13,
        next_queuable(10, {10: 11, 11: 12, 12: 13}))
    rec("next_queuable_gap", 11, next_queuable(10, {10: 11, 13: 14}))
    rec("next_queuable_ticket_jump", 16,
        next_queuable(10, {10: 15, 15: 16}))
    rec("next_queuable_stale_ignored", 10,
        next_queuable(10, {8: 9, 9: 10}))

    # Direct apply, metrics, RPC drops, config
    rec("direct_no_account_fallthrough", False,
        direct_apply_gate(False, False, 10, 10, 9999, 256))
    rec("direct_seq_mismatch_fallthrough", False,
        direct_apply_gate(True, False, 11, 10, 9999, 256))
    rec("direct_ticket_any_seq", True,
        direct_apply_gate(True, True, 99, 10, 256, 256))
    rec("direct_fee_equal_required", True,
        direct_apply_gate(True, False, 10, 10, 256, 256))
    rec("direct_fee_below_required", False,
        direct_apply_gate(True, False, 10, 10, 255, 256))
    rec("min_processing_not_full", 256, min_processing_level(False, 512))
    rec("min_processing_full_cheapest_plus_one", 513,
        min_processing_level(True, 512))
    rec("required_fee_drops", 20, required_fee_drops(512, 10))
    rec("rpc_open_fee_exact", 20, rpc_open_ledger_fee(512, 10))
    rec("rpc_open_fee_bumped", 11, rpc_open_ledger_fee(281, 10))
    rec("rpc_open_fee_zero_base_escalated", 2,
        rpc_open_ledger_fee(512, 0))
    rec("rpc_open_fee_zero_base_reference", 0,
        rpc_open_ledger_fee(256, 0))
    rec("config_clamps", [1000, 100], list(config_clamps(5000, 500)))
    rec("config_clamps_zero", [0, 0], list(config_clamps(0, 0)))

    # Load fee track
    track = LoadFee()
    rec("load_initial_factor", 256, track.load_factor())
    rec("load_first_raise_no_change", [False, 256, True],
        [track.raise_local(), track.local, track.is_loaded_local()])
    rec("load_second_raise_quarter", [True, 320],
        [track.raise_local(), track.local])
    rec("load_raise_sequence_625", 625,
        [track.raise_local() for _ in range(3)] and track.local)
    rec("load_lower_quarter", [True, 469],
        [track.lower_local(), track.local])
    rec("load_lower_resets_raise_count", 0, track.raise_count)
    floor_track = LoadFee(local=264)
    rec("load_lower_floors_at_normal", [True, 256],
        [floor_track.lower_local(), floor_track.local])
    rec("load_lower_at_normal_no_change", [False, 256],
        [floor_track.lower_local(), floor_track.local])
    remote_track = LoadFee(local=256, remote=1024, raise_count=1)
    rec("load_raise_jumps_to_remote_first", [True, 1280],
        [remote_track.raise_local(), remote_track.local])
    cap_track = LoadFee(local=LFT_MAX, raise_count=5)
    rec("load_raise_at_cap_no_change", [False, LFT_MAX],
        [cap_track.raise_local(), cap_track.local])
    rec("load_max_value", 256000000, LFT_MAX)
    mixed = LoadFee(local=512, remote=256, cluster=1024)
    rec("load_factor_max_of_three", 1024, mixed.load_factor())
    rec("load_scaling_factors_pair", [512, 1024],
        list(mixed.scaling_factors()))
    rec("load_is_loaded_cluster_only", [False, True],
        [LoadFee(cluster=512).is_loaded_local(),
         LoadFee(cluster=512).is_loaded_cluster()])

    # scaleFeeLoad and minimum-fee gate
    rec("scale_load_zero_fee", 0,
        scale_fee_load(0, LoadFee(local=999999)))
    rec("scale_load_normal", 10000, scale_fee_load(10000, LoadFee()))
    rec("scale_load_double", 20000,
        scale_fee_load(10000, LoadFee(local=512)))
    rec("scale_load_floor", 1,
        scale_fee_load(1, LoadFee(local=384)))
    rec("scale_load_cluster_not_in_first_factor", 10000,
        scale_fee_load(10000, LoadFee(cluster=102400)))
    rec("scale_load_remote_binds", 40000,
        scale_fee_load(10000, LoadFee(remote=1024)))
    rec("scale_load_unlimited_privilege", 10000,
        scale_fee_load(10000, LoadFee(local=512, remote=256),
                       unlimited=True))
    rec("scale_load_unlimited_at_4x_no_privilege", 40000,
        scale_fee_load(10000, LoadFee(local=1024, remote=256),
                       unlimited=True))
    rec("scale_load_unlimited_below_4x_privilege", 10000,
        scale_fee_load(10000, LoadFee(local=1023, remote=256),
                       unlimited=True))
    rec("scale_load_not_unlimited_no_privilege", 20000,
        scale_fee_load(10000, LoadFee(local=512, remote=256),
                       unlimited=False))
    rec("min_fee_gate_insufficient", "telINSUF_FEE_P",
        minimum_fee_gate(9, 10))
    rec("min_fee_gate_exact_ok", "tesSUCCESS", minimum_fee_gate(10, 10))
    rec("min_fee_gate_closed_ledger_skipped", "tesSUCCESS",
        minimum_fee_gate(0, 10, ledger_open=False))

    # Remote median and server load reporting
    rec("remote_fee_empty_base", 256, remote_fee_from_validations([]))
    rec("remote_fee_odd_median", 512,
        remote_fee_from_validations([1024, 256, 512]))
    rec("remote_fee_even_upper_median", 512,
        remote_fee_from_validations([256, 512]))
    rec("server_load_escalation_binds", 512000,
        server_load_factor(256, 512000))
    rec("server_load_server_binds", 1024,
        server_load_factor(1024, 256))

    constants = {
        "base_level": BASE_LEVEL,
        "ledgers_in_queue": LEDGERS_IN_QUEUE,
        "queue_size_min": QUEUE_SIZE_MIN,
        "retry_sequence_percent": RETRY_SEQUENCE_PERCENT,
        "minimum_escalation_multiplier": MIN_ESCALATION_MULTIPLIER,
        "minimum_txn_in_ledger": MIN_TXN_IN_LEDGER,
        "minimum_txn_in_ledger_sa": MIN_TXN_IN_LEDGER_SA,
        "target_txn_in_ledger": TARGET_TXN_IN_LEDGER,
        "normal_consensus_increase_percent": NORMAL_INCREASE_PERCENT,
        "slow_consensus_decrease_percent": SLOW_DECREASE_PERCENT,
        "maximum_txn_per_account": MAX_TXN_PER_ACCOUNT,
        "minimum_last_ledger_buffer": MIN_LAST_LEDGER_BUFFER,
        "retries_allowed": RETRIES_ALLOWED,
        "lft_normal_fee": LFT_NORMAL,
        "lft_fee_max": LFT_MAX,
        "ter": TER,
    }
    canonical = json.dumps(constants, sort_keys=True).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    rec("constants_canonical_sha256_full", digest,
        hashlib.sha256(json.dumps(
            dict(reversed(list(constants.items()))),
            sort_keys=True).encode()).hexdigest())
    for c in cases:
        for key in ("expected", "actual"):
            if isinstance(c[key], tuple):
                c[key] = list(c[key])
    return {"pinned_commit": PIN,
            "constants_canonical_sha256": digest,
            "cases": cases,
            "overall_pass": all(c["pass"] for c in cases)}

def main():
    result = run()
    print(json.dumps(result, indent=2, sort_keys=True))
    if not result["overall_pass"]:
        print("HARNESS ABORT", file=sys.stderr)
        return 1
    print("HARNESS PASS: all %d cases passed" % len(result["cases"]),
          file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
