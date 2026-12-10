"""Alias module for shift roster / staffing reconciliation (see :mod:`domain.staffing`)."""
from domain.staffing import (  # noqa: F401
    seal, freeze, inspect, cut, build_plan, evaluate_shift, evaluate_order,
    reduce_shift, classify_order_rows, reconcile_batch, reconcile_shifts,
    seal_batch, stream_staffing, reduce_batch, view, record_order,
    record_receipt, record_schedule_void, list_orders, canonical_digest,
    parse_policy,
)
