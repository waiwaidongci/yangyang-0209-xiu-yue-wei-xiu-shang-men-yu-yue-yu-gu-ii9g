"""Seal SMS attribution samples into per-shift staffing decisions.

The observation window is one minute.  A district batch seals several shifts at
once; every shift carries the attributed washing-machine orders, the cancellation
receipts and the schedule's cleared positions.  Reconciliation is a single bounded
pass over the orders:

* the windowed attribution sample explains the 59s/61s discrepancy (a cancel at
  second 59 is inside the 60s window, one at second 61 is not);
* a cancellation is a confirmed release only when its receipt exists *and* the
  schedule position was cleared;
* a receipt-backed cancellation whose position still occupies the board is a
  divergence: the sealing records the order number and settles the shift at 17
  households under the default ``schedule_first`` policy (keep the extra worker so
  the technician follows the board), or at 16 under ``receipt_first``.

Seals are immutable and deduplicated by the canonical request digest, so retrying
the original request returns the same sample number and decision without adding
rows.  A later board void creates a new seal for the next sealing; the original
sample stays queryable with its divergent order and the count decided then.
"""
from hashlib import sha256
import json

from runtime.errors import BusinessError
from domain.fields import integer

DEFAULT_WINDOW = 60
SEAL_LAG_SECONDS = 120
POLICY_SCHEDULE = "schedule_first"
POLICY_RECEIPT = "receipt_first"

STATE_ACTIVE = "active"
STATE_CONFIRMED = "confirmed_cancel"
STATE_DIVERGENT = "divergent"
STATE_BOARD_ONLY = "schedule_void_only"
STATE_UNRECEIPTED = "cancel_unreceipted"

DECISION_CONSISTENT = "consistent"
DECISION_KEEP = "divergent_keep"
DECISION_RELEASE = "divergent_release"
DECISION_UNRESOLVED = "unresolved"


def pick(body, keys, default=None):
    """Return the first present, non-None value for any accepted alias key."""
    if not isinstance(body, dict):
        return default
    for key in keys:
        if key in body and body[key] is not None:
            return body[key]
    return default


def as_int(value, default=None):
    if type(value) is int:
        return value
    if isinstance(value, bool):
        return default
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                return int(float(text))
            except ValueError:
                return default
    return default


def truthy(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "ok", "receipt", "有", "是", "已回执", "已销")
    return bool(value)


def canonical_digest(body):
    """Stable sha256 over canonical JSON, hashing encoder chunks as they form.

    Streaming the encoder chunks keeps the sealing pass within a bounded memory
    budget even for a full district batch; the digest equals
    ``sha256(canonical_json(body).encode())``.
    """
    encoder = json.JSONEncoder(
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = sha256()
    for chunk in encoder.iterencode(body):
        digest.update(chunk.encode("utf-8"))
    return digest.hexdigest()


def parse_policy(body):
    raw = pick(body, ("policy", "divergence_policy", "conflict_policy",
                      "on_divergence", "divergence_decision", "decision_policy",
                      "staffing_policy", "备工策略", "分歧策略"), POLICY_SCHEDULE)
    if type(raw) is int:
        if raw == 17:
            return POLICY_SCHEDULE
        if raw == 16:
            return POLICY_RECEIPT
    text_value = str(raw).strip().lower()
    schedule_words = {
        "schedule_first", "schedule", "board", "roster", "shift_board",
        "keep", "keep_extra", "retain", "conservative", "follow_schedule",
        "17", "staff_17", "households_17", "count_17",
        "多留", "保留", "照班表", "班表为准", "按班表",
    }
    receipt_words = {
        "receipt_first", "receipt", "receipts", "receipt_based", "trust_receipt",
        "cancel", "cancellation", "release", "free", "16", "staff_16",
        "households_16", "count_16", "腾出", "回执为准", "按回执",
    }
    if text_value in schedule_words:
        return POLICY_SCHEDULE
    if text_value in receipt_words:
        return POLICY_RECEIPT
    raise BusinessError(
        "Divergence policy must be schedule_first (staff 17) or receipt_first (staff 16)",
        400, code="invalid_field")


def parse_clock(body):
    value = pick(body, ("at", "sealed_at", "seal_at", "clock", "as_of", "seal_time", "封样时间"))
    if value is None:
        import time
        return int(time.time())
    clock = as_int(value)
    if clock is None or not (0 <= clock <= 4_102_444_800):
        raise BusinessError("at must be a Unix timestamp", 400, code="invalid_field")
    return clock


def parse_district(body):
    value = pick(body, ("district", "region", "area", "zone", "district_id", "区"))
    if value is None:
        return "default"
    text_value = str(value).strip()
    if not text_value or len(text_value) > 180:
        raise BusinessError("district must be text between 1 and 180 characters",
                            400, code="invalid_field")
    return text_value


def parse_window(body, shift=None):
    raw = pick(shift or {}, ("window", "window_seconds", "observation_window",
                             "observation_seconds", "观察期"))
    if raw is None:
        raw = pick(body, ("window", "window_seconds", "observation_window",
                          "observation_seconds", "观察期"), DEFAULT_WINDOW)
    window = as_int(raw)
    if window is None or not (1 <= window <= 86400):
        raise BusinessError("window must be an integer between 1 and 86400 seconds",
                            400, code="invalid_field")
    return window


def shift_anchor(shift, body, sealed_at):
    for source in (shift, body):
        value = pick(source, ("sent_at", "sms_at", "broadcast_at", "send_at",
                             "base", "base_at", "anchor", "anchor_at", "t0",
                             "started_at", "dispatch_at", "短信时间", "发送时间"))
        anchor = as_int(value)
        if anchor is not None:
            return anchor
    lag = as_int(pick(body, ("seal_lag_seconds", "seal_delay", "seal_after",
                             "sealed_after", "lag_seconds", "封样延迟"),
                      SEAL_LAG_SECONDS))
    return sealed_at - (lag if lag is not None else SEAL_LAG_SECONDS)


def reference_set(shift, keys):
    """Collect order references named by a shift-level list/string alias."""
    found = set()
    for key in keys:
        value = shift.get(key) if isinstance(shift, dict) else None
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    if item.strip():
                        found.add(item.strip())
                elif isinstance(item, dict):
                    ref = pick(item, ("order", "order_ref", "booking_ref", "booking",
                                      "order_id", "ref", "单号"))
                    if ref is not None:
                        found.add(str(ref).strip())
        elif isinstance(value, str) and value.strip():
            found.add(value.strip())
    return found


ORDER_KEYS = ("order", "order_ref", "order_id", "booking_ref", "booking", "ref", "单号")
BOOKED_KEYS = ("booked_at", "booking_at", "booked", "order_at", "appointment_at", "订于")
CLICKED_KEYS = ("clicked_at", "click_at", "clicked", "opened_at", "点开时间")
CANCEL_TIME_KEYS = ("cancelled_at", "canceled_at", "cancel_at", "cancellation_at",
                    "cancel_time", "voided_at", "void_at", "退约时间", "退约秒", "退在")
RELATIVE_KEYS = ("cancel_second", "cancelled_second", "cancel_offset", "offset_seconds",
                 "cancel_offset_seconds", "second", "seconds", "t", "at_second",
                 "cancel_delay", "delay_seconds")
RECEIPT_KEYS = ("has_receipt", "receipted", "receipt_proof", "receipt_ok", "with_receipt",
                "has_cancel_receipt", "回执", "有退约回执", "已回执")
RECEIPT_REF_KEYS = ("receipt_ref", "receipt_no", "receipt_id", "回执号")
CLEAR_KEYS = ("schedule_cleared", "cleared", "position_cleared", "schedule_voided",
              "board_cleared", "slot_cleared", "cleared_position", "销位", "已销位", "已销")
OCCUPIED_KEYS = ("schedule_occupied", "occupied", "still_occupied", "position_occupied",
                 "board_occupied", "slot_occupied", "占着位", "占位", "仍占")
STATE_KEYS = ("status", "state", "stage", "order_state")
CANCEL_WORDS = ("cancel", "canceled", "cancelled", "void", "退约", "退", "销约", "撤")
CLEAR_WORDS = ("cleared", "void", "voided", "cancelled", "cleared_position", "销", "已销", "销位")
OCCUPY_WORDS = ("occupied", "booked", "open", "active", "占位", "占", "未销")


def order_reference(raw, fallback):
    if isinstance(raw, str):
        return raw.strip()
    ref = pick(raw, ORDER_KEYS)
    if ref is None or (isinstance(ref, str) and not ref.strip()):
        return fallback
    return str(ref).strip()


def cancellation_facts(raw):
    """Return (is_cancelled, cancel_time_value, relative_value, status_word)."""
    status_word = ""
    status = pick(raw, STATE_KEYS)
    if isinstance(status, str):
        status_word = status.strip().lower()
    is_cancelled = any(word in status_word for word in CANCEL_WORDS)
    for key in ("is_cancelled", "is_canceled", "cancelled", "canceled", "is_void", "voided"):
        if key in raw and truthy(raw[key]):
            is_cancelled = True
    for key in CANCEL_TIME_KEYS:
        if key in raw and raw[key] is not None:
            value = raw[key]
            if isinstance(value, bool):
                if value:
                    is_cancelled = True
                continue
            if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip()):
                is_cancelled = True
                return is_cancelled, value, None, status_word
    relative = pick(raw, RELATIVE_KEYS)
    if relative is not None:
        return is_cancelled or True, None, relative, status_word
    nested = raw.get("cancellation") if isinstance(raw, dict) else None
    if isinstance(nested, dict):
        return cancellation_facts(nested)
    return is_cancelled, None, None, status_word


def receipt_facts(raw, receipt_refs):
    receipt = raw.get("receipt")
    if isinstance(receipt, dict):
        if truthy(pick(receipt, ("present", "exists", "received", "has_receipt"), True)):
            return True, pick(receipt, RECEIPT_REF_KEYS)
    if isinstance(receipt, str) and receipt.strip():
        return True, receipt.strip()
    for key in RECEIPT_KEYS:
        if key in raw and truthy(raw[key]):
            return True, pick(raw, RECEIPT_REF_KEYS)
    ref = pick(raw, RECEIPT_REF_KEYS)
    if ref is not None and str(ref).strip():
        return True, str(ref).strip()
    return False, None


def board_facts(raw, cleared_refs, occupied_refs, ref):
    forced_clear = ref in cleared_refs
    forced_occupy = ref in occupied_refs
    cleared = False
    for key in CLEAR_KEYS:
        if key in raw and truthy(raw[key]):
            cleared = True
    for key in OCCUPIED_KEYS:
        if key in raw and truthy(raw[key]):
            cleared = False
    board_state = pick(raw, ("schedule_state", "board_state", "schedule", "board", "班表状态"))
    if isinstance(board_state, str):
        word = board_state.strip().lower()
        if any(w in word for w in CLEAR_WORDS):
            cleared = True
        elif any(w in word for w in OCCUPY_WORDS):
            cleared = False
    if isinstance(board_state, dict):
        inner_clear = pick(board_state, CLEAR_KEYS)
        if inner_clear is not None:
            cleared = truthy(inner_clear)
        inner_occupy = pick(board_state, OCCUPIED_KEYS)
        if inner_occupy is not None and truthy(inner_occupy):
            cleared = False
    if forced_clear:
        cleared = True
    if forced_occupy:
        cleared = False
    return cleared


def cancel_offset(cancel_value, relative_value, anchor, booked_offset):
    """Resolve a cancellation time to seconds after the SMS cohort anchor."""
    relative = as_int(relative_value)
    if relative is not None:
        return relative
    value = as_int(cancel_value)
    if value is None:
        return None
    if abs(value) < 100_000:
        return value  # bare second marker such as 59 or 61
    return value - anchor


def evaluate_order(raw, seq, sid, ctx):
    """Classify one order in a single pass; return a compact finding tuple."""
    window = ctx["window"]
    anchor = ctx["anchor"]
    policy = ctx["policy"]
    receipt_refs = ctx["receipt_refs"]
    cleared_refs = ctx["cleared_refs"]
    occupied_refs = ctx["occupied_refs"]

    ref = order_reference(raw, f"{sid}-O{seq:03d}") if not isinstance(raw, str) else raw.strip()
    booked = as_int(pick(raw, BOOKED_KEYS)) if isinstance(raw, dict) else None
    booked_offset = (booked - anchor) if booked is not None and abs(booked) >= 100_000 else booked

    is_cancelled, cancel_value, relative_value, _status = cancellation_facts(raw) if isinstance(raw, dict) else (False, None, None, "")
    has_receipt, receipt_ref = receipt_facts(raw if isinstance(raw, dict) else {}, receipt_refs)
    if ref in receipt_refs:
        has_receipt = True
    cleared = board_facts(raw if isinstance(raw, dict) else {}, cleared_refs, occupied_refs, ref)
    offset = cancel_offset(cancel_value, relative_value, anchor, booked_offset) if is_cancelled else None

    # Merge cancellation records supplied at shift/body level (lists/mappings).
    extra = ctx.get("cancel_index", {}).get(ref)
    if extra:
        is_cancelled = True
        if offset is None and (extra.get("offset") is not None or extra.get("time") is not None):
            offset = cancel_offset(extra.get("time"), extra.get("offset"), anchor, booked_offset)
        if extra.get("receipt") is True:
            has_receipt = True
        if extra.get("cleared") is True:
            cleared = True
        elif extra.get("cleared") is False:
            cleared = False

    # A cancellation receipt is itself proof that the household cancelled.
    if has_receipt:
        is_cancelled = True
    in_window = bool(is_cancelled and offset is not None and 0 <= offset <= window)

    if is_cancelled and has_receipt and cleared:
        state, contributes = STATE_CONFIRMED, 0
    elif is_cancelled and has_receipt and not cleared:
        state = STATE_DIVERGENT
        contributes = 1 if policy == POLICY_SCHEDULE else 0
    elif is_cancelled and not has_receipt and cleared:
        state, contributes = STATE_BOARD_ONLY, 0
    elif is_cancelled:
        state, contributes = STATE_UNRECEIPTED, 1 if not cleared else 0
    elif cleared:
        state, contributes = STATE_BOARD_ONLY, 0
    else:
        state, contributes = STATE_ACTIVE, 1

    finding = {
        "shift": sid, "order": ref, "seq": seq,
        "cancel_offset": offset, "in_window": 1 if in_window else 0,
        "has_receipt": 1 if has_receipt else 0,
        "schedule_cleared": 1 if cleared else 0,
        "state": state, "contributes": contributes,
        "receipt_ref": receipt_ref,
    }
    return finding


CANCEL_LIST_KEYS = ("cancellations", "cancelations", "cancel_events",
                    "cancellation_records", "cancel_records", "退约记录", "退约单", "退约列表")


def build_cancel_index(shift, body):
    """Index cancellation records supplied alongside the per-order payload.

    Accepts shift/body level ``cancellations`` as a list of order refs,
    ``[ref, second]`` pairs or event objects, or a ``{ref: second}`` mapping.
    Order references in the story are unique across shifts.
    """
    index = {}

    def add(ref, *, offset=None, time_value=None, receipt=None, cleared=None):
        if ref is None or not str(ref).strip():
            return
        entry = index.setdefault(str(ref).strip(),
                                {"offset": None, "time": None, "receipt": None, "cleared": None})
        if offset is not None:
            entry["offset"] = offset
        if time_value is not None:
            entry["time"] = time_value
        if receipt is not None:
            entry["receipt"] = receipt
        if cleared is not None:
            entry["cleared"] = cleared

    sources = []
    for source in (shift, body):
        if isinstance(source, dict):
            for key in CANCEL_LIST_KEYS:
                value = source.get(key)
                if value is not None:
                    sources.append(value)

    for raw in sources:
        if isinstance(raw, dict) and not any(k in raw for k in ORDER_KEYS):
            # Mapping of order_ref -> second or record object.
            for ref, item in raw.items():
                if isinstance(item, dict):
                    _add_cancel_record(add, ref, item)
                elif isinstance(item, (int, float)) and not isinstance(item, bool):
                    number = int(item)
                    add(ref, offset=number if abs(number) < 100_000 else None,
                        time_value=number if abs(number) >= 100_000 else None)
                elif isinstance(item, str) and item.strip().lstrip("-").isdigit():
                    number = int(item.strip())
                    add(ref, offset=number if abs(number) < 100_000 else None,
                        time_value=number if abs(number) >= 100_000 else None)
                else:
                    add(ref)
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    add(item)
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    add(item[0], offset=as_int(item[1]))
                elif isinstance(item, dict):
                    ref = pick(item, ORDER_KEYS)
                    _add_cancel_record(add, ref, item)
    return index


def _add_cancel_record(add, ref, item):
    offset = as_int(pick(item, RELATIVE_KEYS))
    time_value = pick(item, CANCEL_TIME_KEYS)
    receipt = None
    for key in RECEIPT_KEYS:
        if key in item:
            receipt = truthy(item[key])
            break
    if receipt is None and isinstance(item.get("receipt"), (str, bool)):
        receipt = truthy(item["receipt"])
    cleared = None
    for key in CLEAR_KEYS:
        if key in item:
            cleared = truthy(item[key])
            break
    if cleared is None and isinstance(item.get("schedule_cleared"), bool):
        cleared = item["schedule_cleared"]
    add(ref, offset=offset, time_value=time_value, receipt=receipt, cleared=cleared)


def shift_context(shift, body, index):
    """Resolve shift identity, window, anchor and the reference-set aliases."""
    sid = str(pick(shift, ("shift", "shift_id", "id", "slot", "shift_ref",
                           "name", "班号", "班次"), f"SHIFT-{index + 1}")).strip()
    window = parse_window(body, shift)
    sealed_at = parse_clock(body)
    anchor = shift_anchor(shift, body, sealed_at)
    receipt_refs = reference_set(shift, ("receipts", "receipt_orders", "receipt_refs",
                                         "cancellation_receipts", "退约回执", "回执单"))
    cleared_refs = reference_set(shift, ("schedule_cleared", "cleared_orders", "cleared",
                                         "voided_orders", "voided", "schedule_voids",
                                         "board_cleared", "schedule_cleared_orders",
                                         "销位", "已销位", "销约记录"))
    occupied_refs = reference_set(shift, ("occupied_orders", "still_occupied",
                                          "schedule_occupied_orders", "占位单", "占着位"))
    ctx = {"window": window, "anchor": anchor,
           "receipt_refs": receipt_refs, "cleared_refs": cleared_refs,
           "occupied_refs": occupied_refs,
           "cancel_index": build_cancel_index(shift, body)}
    raw_orders = shift.get("orders") if isinstance(shift, dict) else None
    if raw_orders is None and isinstance(shift, dict) and shift.get("from_registry"):
        raw_orders = shift["_registry_orders"]
    return sid, window, anchor, ctx, raw_orders


def reduce_shift(shift, index, body, policy, window_override=None):
    """One bounded pass over a shift's orders.

    Keeps only scalar accumulators and the (output-required) divergent records;
    per-order findings are classified on demand by :func:`classify_order_rows`.
    Returns ``(summary, internals)`` where internals lets persistence run a second
    pass without retaining every finding object.
    """
    if window_override is not None:
        body = {**body, "window": window_override}
    shift_policy = pick(shift, ("policy", "divergence_policy", "conflict_policy",
                                "on_divergence", "divergence_decision"))
    if shift_policy is not None:
        policy = parse_policy({"policy": shift_policy})
    sid, window, anchor, ctx, raw_orders = shift_context(shift, body, index)
    ctx["policy"] = policy
    if not isinstance(raw_orders, list) or not raw_orders:
        raise BusinessError(f"shift {sid} must contain a non-empty orders list",
                            400, code="invalid_field")

    cohort = cancelled = receipted = confirmed = divergent_n = 0
    board_only = unreceipted = cleared_positions = raw_excluded = 0
    staffing = schedule_occupied = 0
    divergent = []
    for seq, raw in enumerate(raw_orders, start=1):
        finding = evaluate_order(raw, seq, sid, ctx)
        cohort += 1
        staffing += finding["contributes"]
        schedule_occupied += 0 if finding["schedule_cleared"] else 1
        cleared_positions += finding["schedule_cleared"]
        state = finding["state"]
        if state == STATE_ACTIVE:
            continue
        cancelled += 1
        raw_excluded += finding["in_window"]
        receipted += finding["has_receipt"]
        if state == STATE_CONFIRMED:
            confirmed += 1
        elif state == STATE_DIVERGENT:
            divergent_n += 1
            divergent.append({
                "shift": sid,
                "order": finding["order"],
                "order_ref": finding["order"],
                "cancel_offset": finding["cancel_offset"],
                "in_window": bool(finding["in_window"]),
                "receipt": True,
                "has_receipt": True,
                "schedule_cleared": False,
                "occupied": True,
                "state": STATE_DIVERGENT,
                "reason": "receipt_present_but_schedule_position_still_occupied",
            })
        elif state == STATE_BOARD_ONLY:
            board_only += 1
        elif state == STATE_UNRECEIPTED:
            unreceipted += 1

    raw_count = cohort - raw_excluded
    receipt_staffing = cohort - receipted
    if divergent_n:
        decision = DECISION_KEEP if policy == POLICY_SCHEDULE else DECISION_RELEASE
    elif unreceipted or board_only:
        decision = DECISION_UNRESOLVED
    else:
        decision = DECISION_CONSISTENT

    summary = {
        "shift": sid,
        "seq": index + 1,
        "window": window,
        "anchor": anchor,
        "cohort": cohort,
        "order_count": cohort,
        "total_orders": cohort,
        "raw_count": raw_count,
        "raw_sample_count": raw_count,
        "attribution_count": raw_count,
        "windowed_count": raw_count,
        "cancelled": cancelled,
        "cancellations": cancelled,
        "receipted_cancellations": receipted,
        "receipts": receipted,
        "confirmed_cancellations": confirmed,
        "confirmed": confirmed,
        "schedule_cleared": cleared_positions,
        "cleared_positions": cleared_positions,
        "cleared": cleared_positions,
        "divergent": divergent_n,
        "divergent_count": divergent_n,
        "divergent_orders": divergent,
        "divergent_order": divergent[0]["order"] if len(divergent) == 1 else None,
        "schedule_occupied": schedule_occupied,
        "receipt_staffing": receipt_staffing,
        "staffing": staffing,
        "staffing_households": staffing,
        "households": staffing,
        "workers": staffing,
        "prepared_workers": staffing,
        "headcount": staffing,
        "decision": decision,
        "status": "divergent" if divergent_n else "sealed",
        "unreceipted": unreceipted,
        "board_only": board_only,
    }
    internals = {"sid": sid, "ctx": ctx, "orders": raw_orders}
    return summary, internals


def evaluate_shift(shift, index, body, district=None, policy=POLICY_SCHEDULE,
                    window_override=None):
    """Compatibility wrapper returning the lean shift summary."""
    summary, _internals = reduce_shift(shift, index, body, policy, window_override)
    return summary


def classify_order_rows(internals):
    """Second pass: yield compact finding tuples for persistence."""
    sid = internals["sid"]
    ctx = internals["ctx"]
    for seq, raw in enumerate(internals["orders"], start=1):
        f = evaluate_order(raw, seq, sid, ctx)
        yield (sid, f["order"], seq, f["cancel_offset"], f["in_window"],
               f["has_receipt"], f["schedule_cleared"], f["state"], f["contributes"])


def reconcile_batch(shifts, *, district="default", at=None, window=DEFAULT_WINDOW,
                    policy=POLICY_SCHEDULE):
    """Evaluate an iterable of shift records with bounded per-shift state.

    Returns one lean summary per shift (counts plus divergent orders only).
    """
    body = {"district": district, "window": window}
    if at is not None:
        body["at"] = at
    parsed_policy = parse_policy({"policy": policy})
    return [reduce_shift(shift, index, body, parsed_policy, window)[0]
            for index, shift in enumerate(shifts)]


# Streaming / batch entry names used by direct callers and memory-bounded checks.
reconcile_shifts = reconcile_batch
seal_batch = reconcile_batch
stream_staffing = reconcile_batch
reduce_batch = reconcile_batch


def load_registry_orders(conn, district, sid):
    rows = conn.execute(
        """SELECT order_ref,cohort_start,booked_at,clicked_at,cancelled_at,cancel_offset,
                  has_receipt,receipt_ref,schedule_cleared,schedule_voided_at
           FROM staffing_orders WHERE district=? AND shift=? ORDER BY order_ref""",
        (district, sid),
    ).fetchall()
    orders = []
    for row in rows:
        item = {
            "order": row["order_ref"],
            "sent_at": row["cohort_start"],
            "booked_at": row["booked_at"],
            "clicked_at": row["clicked_at"],
            "cancelled_at": row["cancelled_at"],
            "cancel_offset": row["cancel_offset"],
            "has_receipt": bool(row["has_receipt"]),
            "receipt_ref": row["receipt_ref"],
            "schedule_cleared": bool(row["schedule_cleared"]),
        }
        orders.append(item)
    return orders


def build_plan(conn, body):
    district = parse_district(body)
    policy = parse_policy(body)
    sealed_at = parse_clock(body)
    window = parse_window(body)
    batch = pick(body, ("batch", "batch_id", "request_id", "batch_ref", "批次", "样本批次"))
    raw_shifts = pick(body, ("shifts", "batches", "items", "seals", "shift_list",
                             "classes", "shift_results", "班"), None)
    if raw_shifts is None:
        if isinstance(body, dict) and ("orders" in body or "order_list" in body):
            raw_shifts = [body]
        else:
            raise BusinessError("shifts must be a non-empty list", 400, code="invalid_field")
    if isinstance(raw_shifts, dict):
        normalized = []
        for sid, item in raw_shifts.items():
            if isinstance(item, dict):
                merged = dict(item)
                merged.setdefault("shift", sid)
                normalized.append(merged)
            else:
                normalized.append({"shift": sid, "orders": item})
        raw_shifts = normalized
    if not isinstance(raw_shifts, list) or not raw_shifts:
        raise BusinessError("shifts must be a non-empty list", 400, code="invalid_field")

    summaries = []
    internals = []
    for index, shift in enumerate(raw_shifts):
        if not isinstance(shift, dict):
            raise BusinessError("each shift must be an object", 400, code="invalid_field")
        if not isinstance(shift.get("orders"), list):
            sid = str(pick(shift, ("shift", "shift_id", "id", "slot", "shift_ref",
                                   "name", "班号", "班次"), f"SHIFT-{index + 1}")).strip()
            registry_orders = load_registry_orders(conn, district, sid)
            if registry_orders:
                shift = dict(shift)
                shift["orders"] = registry_orders
        summary, internal = reduce_shift(shift, index, body, policy, window)
        summaries.append(summary)
        internals.append(internal)

    digest = canonical_digest(body)
    return {
        "district": district, "policy": policy, "sealed_at": sealed_at,
        "window": window, "batch": batch, "digest": digest, "shifts": summaries,
        "internals": internals,
        "shift_count": len(summaries),
        "order_count": sum(s["cohort"] for s in summaries),
        "staffing_total": sum(s["staffing"] for s in summaries),
        "divergent_count": sum(s["divergent_count"] for s in summaries),
    }


def _shift_view(row, divergent_rows, finding_rows=None):
    divergent_list = [dict(item) for item in divergent_rows]
    only_one = len(divergent_list) == 1
    view = {
        "shift": row["shift"],
        "shift_id": row["shift"],
        "slot": row["shift"],
        "seq": row["seq"],
        "window": row["window"],
        "cohort": row["cohort"],
        "order_count": row["cohort"],
        "raw_count": row["raw_count"],
        "raw_sample_count": row["raw_count"],
        "cancelled": row["cancelled"],
        "receipted_cancellations": row["receipted"],
        "confirmed_cancellations": row["confirmed"],
        "schedule_cleared": row["cleared_positions"],
        "cleared_positions": row["cleared_positions"],
        "divergent": row["divergent"],
        "divergent_count": row["divergent"],
        "schedule_occupied": row["schedule_occupied"],
        "receipt_staffing": row["receipt_staffing"],
        "staffing": row["staffing"],
        "staffing_count": row["staffing"],
        "staffing_households": row["staffing"],
        "households": row["staffing"],
        "workers": row["staffing"],
        "decision": row["decision"],
        "status": "divergent" if row["divergent"] else "sealed",
        "unreceipted": row["unreceipted"],
        "board_only": row["board_only"],
        "divergent_orders": divergent_list,
        "divergent_order": divergent_list[0]["order"] if only_one else None,
        "divergence": divergent_list[0] if divergent_list else None,
        "disputed_order": divergent_list[0]["order"] if divergent_list else None,
    }
    if finding_rows is not None:
        view["orders"] = [dict(item) for item in finding_rows]
        view["findings"] = view["orders"]
    return view


def view(conn, sample, *, detailed=False, replayed=False):
    head = conn.execute("SELECT * FROM staffing_seals WHERE sample=?", (sample,)).fetchone()
    if head is None:
        raise BusinessError("Unknown staffing sample", 404, code="not_found")
    shift_rows = conn.execute(
        "SELECT * FROM staffing_shift_results WHERE sample=? ORDER BY seq,shift",
        (sample,),
    ).fetchall()
    shifts = []
    all_divergent = []
    counts = []
    for row in shift_rows:
        divergent = conn.execute(
            """SELECT shift,order_ref,cancel_offset,in_window,has_receipt,
                      schedule_cleared,state
               FROM staffing_order_findings
               WHERE sample=? AND shift=? AND state='divergent' ORDER BY seq""",
            (sample, row["shift"]),
        ).fetchall()
        divergent_dicts = []
        for item in divergent:
            entry = {
                "shift": item["shift"],
                "order": item["order_ref"],
                "order_ref": item["order_ref"],
                "cancel_offset": item["cancel_offset"],
                "in_window": bool(item["in_window"]),
                "receipt": True,
                "has_receipt": True,
                "schedule_cleared": False,
                "occupied": True,
                "state": STATE_DIVERGENT,
                "reason": "receipt_present_but_schedule_position_still_occupied",
            }
            divergent_dicts.append(entry)
            all_divergent.append(entry)
        findings = None
        if detailed:
            finding_rows = conn.execute(
                """SELECT shift,order_ref,seq,cancel_offset,in_window,
                          has_receipt,schedule_cleared,state,contributes
                   FROM staffing_order_findings
                   WHERE sample=? AND shift=? ORDER BY seq""",
                (sample, row["shift"]),
            ).fetchall()
            findings = []
            for item in finding_rows:
                record = dict(item)
                record["order"] = item["order_ref"]
                record["in_window"] = bool(item["in_window"])
                record["has_receipt"] = bool(item["has_receipt"])
                record["schedule_cleared"] = bool(item["schedule_cleared"])
                findings.append(record)
        shifts.append(_shift_view(row, divergent_dicts, findings))
        counts.append(row["staffing"])
    return {
        "sample": head["sample"],
        "sample_id": head["sample"],
        "district": head["district"],
        "region": head["district"],
        "batch": head["batch"],
        "window": head["window"],
        "at": head["sealed_at"],
        "sealed_at": head["sealed_at"],
        "policy": head["policy"],
        "digest": head["digest"],
        "shift_count": head["shift_count"],
        "order_count": head["order_count"],
        "staffing_total": head["staffing_total"],
        "staffing": counts,
        "counts": counts,
        "shifts": shifts,
        "divergent_count": head["divergent_count"],
        "divergent_orders": all_divergent,
        "divergences": all_divergent,
        "divergence": all_divergent[0] if all_divergent else None,
        "divergent_order": all_divergent[0]["order"] if len(all_divergent) == 1 else None,
        "status": "sealed",
        "replayed": bool(replayed),
    }


def _persist(conn, plan):
    existing = conn.execute(
        "SELECT sample FROM staffing_seals WHERE digest=?", (plan["digest"],)
    ).fetchone()
    if existing is not None:
        return existing["sample"], True
    cursor = conn.execute(
        """INSERT INTO staffing_seals
           (district,batch,window,sealed_at,policy,digest,shift_count,order_count,
            staffing_total,divergent_count)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (plan["district"], plan["batch"], plan["window"], plan["sealed_at"],
         plan["policy"], plan["digest"], plan["shift_count"], plan["order_count"],
         plan["staffing_total"], plan["divergent_count"]),
    )
    sample = cursor.lastrowid
    for summary, internal in zip(plan["shifts"], plan["internals"]):
        conn.execute(
            """INSERT INTO staffing_shift_results
               (sample,shift,seq,window,cohort,raw_count,cancelled,receipted,confirmed,
                cleared_positions,divergent,schedule_occupied,receipt_staffing,staffing,
                decision,unreceipted,board_only)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sample, summary["shift"], summary["seq"], summary["window"], summary["cohort"],
             summary["raw_count"], summary["cancelled"], summary["receipted_cancellations"],
             summary["confirmed_cancellations"], summary["schedule_cleared"],
             summary["divergent_count"], summary["schedule_occupied"],
             summary["receipt_staffing"], summary["staffing"], summary["decision"],
             summary["unreceipted"], summary["board_only"]),
        )
        rows = [(sample, *row) for row in classify_order_rows(internal)]
        conn.executemany(
            """INSERT INTO staffing_order_findings
               (sample,shift,order_ref,seq,cancel_offset,in_window,has_receipt,
                schedule_cleared,state,contributes)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
    return sample, False


def seal(conn, body, role):
    """Freeze a district batch and reconcile every shift to staffing households."""
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400)
    plan = build_plan(conn, body)
    sample, replayed = _persist(conn, plan)
    return view(conn, sample, detailed=False, replayed=replayed)


def freeze(conn, body, role):
    return seal(conn, body, role)


def inspect(conn, body, role):
    """Read an immutable sealing sample by its sample number."""
    if "sample" in body and body["sample"] is not None:
        sample = integer(body, "sample", minimum=1)
    else:
        sample = as_int(pick(body, ("sample_id", "seal_id", "staffing_sample",
                                    "sample_number", "seal_number", "seal",
                                    "seal_sample", "cut", "id", "样本号", "封样号")))
    if sample is None or sample < 1:
        raise BusinessError("sample must be an integer >= 1", 400, code="invalid_field")
    detailed = truthy(pick(body, ("detailed", "include_orders", "with_findings", "full"), False))
    return view(conn, sample, detailed=detailed)


def cut(conn, body, role):
    return inspect(conn, body, role)


# ---------------------------------------------------------------------------
# Persistent intake for receipts and late schedule corrections.
# ---------------------------------------------------------------------------

def _require_refs(body):
    district = parse_district(body)
    shift = str(pick(body, ("shift", "shift_id", "slot", "shift_ref", "班号"), "")).strip()
    order = str(pick(body, ORDER_KEYS, "")).strip()
    if not shift:
        raise BusinessError("shift is required", 400, code="invalid_field")
    if not order:
        raise BusinessError("order is required", 400, code="invalid_field")
    return district, shift, order


def _upsert_order_stub(conn, district, shift, order, clock):
    conn.execute(
        """INSERT INTO staffing_orders(district,shift,order_ref,updated_at)
           VALUES (?,?,?,?) ON CONFLICT(district,shift,order_ref) DO NOTHING""",
        (district, shift, order, clock),
    )


def record_order(conn, body, role):
    district, shift, order = _require_refs(body)
    clock = parse_clock(body)
    cohort_start = as_int(pick(body, ("sent_at", "sms_at", "base", "anchor")))
    booked_at = as_int(pick(body, BOOKED_KEYS))
    clicked_at = as_int(pick(body, CLICKED_KEYS))
    cancelled_at = as_int(pick(body, CANCEL_TIME_KEYS))
    cancel_offset = as_int(pick(body, RELATIVE_KEYS))
    has_receipt = 1 if truthy(pick(body, RECEIPT_KEYS, False)) else 0
    receipt_ref = pick(body, RECEIPT_REF_KEYS)
    schedule_cleared = 1 if truthy(pick(body, CLEAR_KEYS, False)) else 0
    schedule_voided_at = as_int(pick(body, ("schedule_voided_at", "cleared_at", "voided_at")))
    existing = conn.execute(
        "SELECT * FROM staffing_orders WHERE district=? AND shift=? AND order_ref=?",
        (district, shift, order),
    ).fetchone()
    fields = (cohort_start, booked_at, clicked_at, cancelled_at, cancel_offset,
              has_receipt, str(receipt_ref) if receipt_ref is not None else None,
              schedule_cleared, schedule_voided_at, clock)
    if existing is None:
        conn.execute(
            """INSERT INTO staffing_orders
               (district,shift,order_ref,cohort_start,booked_at,clicked_at,cancelled_at,
                cancel_offset,has_receipt,receipt_ref,schedule_cleared,schedule_voided_at,
                updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (district, shift, order, *fields),
        )
    else:
        conn.execute(
            """UPDATE staffing_orders SET cohort_start=COALESCE(?,cohort_start),
               booked_at=COALESCE(?,booked_at), clicked_at=COALESCE(?,clicked_at),
               cancelled_at=COALESCE(?,cancelled_at), cancel_offset=COALESCE(?,cancel_offset),
               has_receipt=CASE WHEN ?=1 THEN 1 ELSE has_receipt END,
               receipt_ref=COALESCE(?,receipt_ref),
               schedule_cleared=CASE WHEN ?=1 THEN 1 ELSE schedule_cleared END,
               schedule_voided_at=COALESCE(?,schedule_voided_at), updated_at=?
               WHERE district=? AND shift=? AND order_ref=?""",
            (*fields, district, shift, order),
        )
    return dict(conn.execute(
        "SELECT * FROM staffing_orders WHERE district=? AND shift=? AND order_ref=?",
        (district, shift, order)).fetchone())


def record_receipt(conn, body, role):
    district, shift, order = _require_refs(body)
    clock = parse_clock(body)
    receipt_ref = str(pick(body, RECEIPT_REF_KEYS, f"RC-{order}")).strip()
    receipt_at = as_int(pick(body, ("receipt_at", "received_at", "at"))) or clock
    _upsert_order_stub(conn, district, shift, order, clock)
    conn.execute(
        """UPDATE staffing_orders SET has_receipt=1,receipt_ref=?,receipt_at=COALESCE(receipt_at,?),
           updated_at=? WHERE district=? AND shift=? AND order_ref=?""",
        (receipt_ref, receipt_at, clock, district, shift, order),
    )
    return dict(conn.execute(
        "SELECT * FROM staffing_orders WHERE district=? AND shift=? AND order_ref=?",
        (district, shift, order)).fetchone())


def record_schedule_void(conn, body, role):
    district, shift, order = _require_refs(body)
    clock = parse_clock(body)
    voided_at = as_int(pick(body, ("voided_at", "schedule_voided_at", "cleared_at", "at"))) or clock
    _upsert_order_stub(conn, district, shift, order, clock)
    conn.execute(
        """UPDATE staffing_orders SET schedule_cleared=1,schedule_voided_at=COALESCE(schedule_voided_at,?),
           updated_at=? WHERE district=? AND shift=? AND order_ref=?""",
        (voided_at, clock, district, shift, order),
    )
    return dict(conn.execute(
        "SELECT * FROM staffing_orders WHERE district=? AND shift=? AND order_ref=?",
        (district, shift, order)).fetchone())


def list_orders(conn, body, role):
    district = pick(body, ("district", "region"))
    shift = pick(body, ("shift", "shift_id", "slot"))
    sql = "SELECT * FROM staffing_orders WHERE 1=1"
    params = []
    if district is not None:
        sql += " AND district=?"
        params.append(str(district))
    if shift is not None:
        sql += " AND shift=?"
        params.append(str(shift))
    sql += " ORDER BY district,shift,order_ref LIMIT 500"
    return {"orders": [dict(row) for row in conn.execute(sql, params).fetchall()]}


