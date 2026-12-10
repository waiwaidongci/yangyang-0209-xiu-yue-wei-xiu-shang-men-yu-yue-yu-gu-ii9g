"""Story regression tests: SMS attribution sealing for shift staffing."""
import copy
import tracemalloc

from tests.desk import Desk
from domain.staffing import reconcile_batch as staffing_reconcile

BASE = 1_800_000_000
SEAL_AT = BASE + 120
WINDOW = 60


def batch_body(*, shifts=8, size=32, cancel_second=61, divergent=None,
               policy="schedule_first", district="east", at=SEAL_AT,
               compact=False, cleared=True):
    """Build the story cohort: every shift has `size` SMS bookings; the first
    16 cancel at `cancel_second`; receipts exist; positions are cleared unless
    `divergent` names the one receipt order still occupying the board."""
    result_shifts = []
    for si in range(1, shifts + 1):
        sid = f"E{si:02d}"
        orders = []
        for j in range(1, size + 1):
            oid = f"{sid}-O{j:02d}"
            order = {"order": oid}
            if not compact:
                order["sent_at"] = BASE
                order["booked_at"] = BASE + 30 + j
            if j <= 16:
                if compact:
                    order["cancel_offset"] = cancel_second
                else:
                    order["cancelled_at"] = BASE + cancel_second
                    order["cancel_offset"] = cancel_second
                order["has_receipt"] = True
                order["receipt_ref"] = f"RC-{oid}"
                if divergent != oid and cleared:
                    order["schedule_cleared"] = True
                elif divergent == oid:
                    order["schedule_cleared"] = False
            orders.append(order)
        shift = {"shift": sid, "orders": orders, "window": WINDOW}
        if not compact:
            shift["sent_at"] = BASE
        result_shifts.append(shift)
    body = {"district": district, "at": at, "window": WINDOW,
            "policy": policy, "batch": "DISTRICT-BATCH", "shifts": result_shifts}
    return body


class StaffingSealTests(Desk):
    def test_eight_shifts_at_61_seconds_all_staff_sixteen(self):
        body = batch_body(shifts=8, cancel_second=61)
        seal = self.call("seal-staffing", body, "operator")
        self.assertEqual(seal["shift_count"], 8)
        self.assertEqual(seal["order_count"], 256)
        self.assertEqual(seal["staffing"], [16] * 8)
        self.assertEqual(seal["counts"], [16] * 8)
        self.assertEqual(seal["staffing_total"], 128)
        self.assertEqual(seal["divergent_count"], 0)
        for shift in seal["shifts"]:
            self.assertEqual(shift["cohort"], 32)
            self.assertEqual(shift["raw_count"], 32)  # 61s is outside the 60s window
            self.assertEqual(shift["staffing"], 16)
            self.assertEqual(shift["decision"], "consistent")
            self.assertEqual(shift["divergent_orders"], [])
        with self._sqlite() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM staffing_seals").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM staffing_order_findings").fetchone()[0], 256)

    def test_cancel_at_59_is_inside_window_and_counts_sixteen_raw(self):
        seal = self.call("freeze-staffing", batch_body(shifts=1, cancel_second=59), "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["raw_count"], 16)
        self.assertEqual(shift["staffing"], 16)
        self.assertEqual(shift["raw_sample_count"], 16)

    def test_cancel_at_61_raw_sample_is_32_but_reconciled_staffing_is_16(self):
        seal = self.call("seal-shift-staffing", batch_body(shifts=1, cancel_second=61), "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["raw_sample_count"], 32)
        self.assertEqual(shift["staffing_households"], 16)
        self.assertEqual(shift["workers"], 16)
        self.assertEqual(shift["receipt_staffing"], 16)
        self.assertEqual(shift["confirmed_cancellations"], 16)

    def test_divergent_receipt_order_is_named_and_shift_settled_at_17(self):
        body = batch_body(shifts=1, cancel_second=61, divergent="E01-O16")
        seal = self.call("seal-staffing", body, "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["divergent_count"], 1)
        self.assertEqual(shift["divergent_order"], "E01-O16")
        self.assertEqual(shift["staffing"], 17)
        self.assertEqual(shift["decision"], "divergent_keep")
        self.assertEqual(shift["schedule_occupied"], 17)
        self.assertEqual(shift["divergent_orders"][0]["order"], "E01-O16")
        self.assertTrue(shift["divergent_orders"][0]["receipt"])
        self.assertFalse(shift["divergent_orders"][0]["schedule_cleared"])
        self.assertEqual(seal["divergent_order"], "E01-O16")
        self.assertEqual(seal["divergent_orders"][0]["order_ref"], "E01-O16")
        sample = seal["sample"]

        looked = self.call("staffing-cut", {"sample": sample}, "viewer")
        self.assertEqual(looked["sample"], sample)
        self.assertEqual(looked["shifts"][0]["staffing"], 17)
        self.assertEqual(looked["divergent_order"], "E01-O16")
        detailed = self.call("staffing-cut", {"sample": sample, "detailed": True}, "operator")
        self.assertEqual(len(detailed["shifts"][0]["orders"]), 32)
        states = {row["order"]: row["state"] for row in detailed["shifts"][0]["orders"]}
        self.assertEqual(states["E01-O16"], "divergent")
        self.assertEqual(states["E01-O01"], "confirmed_cancel")
        self.assertEqual(states["E01-O17"], "active")

    def test_retrying_original_request_adds_no_sample_and_keeps_decision(self):
        body = batch_body(shifts=1, cancel_second=61, divergent="E01-O16")
        first = self.call("seal-staffing", body, "operator")
        second = self.call("seal-staffing", copy.deepcopy(body), "operator")
        self.assertEqual(first["sample"], second["sample"])
        self.assertEqual(first["digest"], second["digest"])
        self.assertTrue(second["replayed"])
        self.assertEqual(second["shifts"][0]["staffing"], 17)
        self.assertEqual(second["shifts"][0]["divergent_order"], "E01-O16")
        with self._sqlite() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM staffing_seals").fetchone()[0], 1)
        by_number = self.call("staffing-sample", {"sample_number": first["sample"]}, "operator")
        self.assertEqual(by_number["shifts"][0]["staffing"], 17)
        self.assertEqual(by_number["shifts"][0]["divergent_order"], "E01-O16")

    def test_late_board_void_then_next_seal_is_16_original_sample_immutable(self):
        div = "E01-O16"
        body = batch_body(shifts=1, cancel_second=61, divergent=div)
        first = self.call("seal-staffing", body, "operator")
        self.assertEqual(first["shifts"][0]["staffing"], 17)
        old_sample = first["sample"]

        receipt = self.call("record-cancellation-receipt", {
            "district": "east", "shift": "E01", "order": div,
            "receipt_ref": "RC-E01-O16", "at": SEAL_AT + 10}, "operator")
        self.assertEqual(receipt["has_receipt"], 1)
        voided = self.call("record-schedule-void", {
            "district": "east", "shift": "E01", "order": div, "at": SEAL_AT + 300}, "operator")
        self.assertEqual(voided["schedule_cleared"], 1)

        updated = copy.deepcopy(body)
        for order in updated["shifts"][0]["orders"]:
            if order["order"] == div:
                order["schedule_cleared"] = True
        updated["at"] = SEAL_AT + 301
        second = self.call("seal-staffing", updated, "operator")
        self.assertNotEqual(second["sample"], old_sample)
        self.assertEqual(second["shifts"][0]["staffing"], 16)
        self.assertEqual(second["shifts"][0]["decision"], "consistent")
        self.assertEqual(second["divergent_count"], 0)

        original = self.call("staffing-cut", {"sample": old_sample}, "operator")
        self.assertEqual(original["shifts"][0]["staffing"], 17)
        self.assertEqual(original["divergent_order"], div)

    def test_receipt_first_policy_releases_the_extra_worker(self):
        body = batch_body(shifts=1, cancel_second=61, divergent="E01-O16",
                          policy="receipt_first")
        seal = self.call("seal-staffing", body, "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["staffing"], 16)
        self.assertEqual(shift["decision"], "divergent_release")
        self.assertEqual(shift["divergent_order"], "E01-O16")
        self.assertEqual(shift["schedule_occupied"], 17)

    def test_command_aliases_share_the_same_seal(self):
        body = batch_body(shifts=1, cancel_second=59)
        names = ["seal-staffing", "freeze-staffing", "staffing-seal",
                 "seal-shift-staffing", "reconcile-staffing", "prepare-shift-staff"]
        samples = {self.call(name, body, "operator")["sample"] for name in names}
        self.assertEqual(samples, {self.call("seal-staffing", body, "operator")["sample"]})
        for lookup in ("staffing-cut", "staffing-sample", "seal-staffing-result", "staffing-result"):
            got = self.call(lookup, {"sample": next(iter(samples))}, "viewer")
            self.assertEqual(got["shifts"][0]["staffing"], 16)

    def test_unknown_sample_is_not_found(self):
        self.rejects("not_found", "staffing-cut", {"sample": 99999}, "operator", 404)

    def test_rejects_empty_shifts(self):
        self.rejects("invalid_field", "seal-staffing",
                     {"district": "east", "at": SEAL_AT, "shifts": []}, "operator", 400)

    def test_registry_intake_feeds_a_later_seal(self):
        for j in range(1, 5):
            oid = f"R1-O{j:02d}"
            self.call("record-staffing-order", {
                "district": "north", "shift": "R1", "order": oid,
                "sent_at": BASE, "booked_at": BASE + 20 + j, "at": SEAL_AT}, "operator")
        self.call("record-cancellation-receipt",
                  {"district": "north", "shift": "R1", "order": "R1-O01", "at": SEAL_AT}, "operator")
        self.call("record-schedule-void",
                  {"district": "north", "shift": "R1", "order": "R1-O01", "at": SEAL_AT}, "operator")
        seal = self.call("seal-staffing", {
            "district": "north", "at": SEAL_AT + 1, "window": 60,
            "shifts": [{"shift": "R1"}]}, "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["cohort"], 4)
        self.assertEqual(shift["staffing"], 3)
        self.assertEqual(shift["decision"], "consistent")
        listed = self.call("staffing-orders", {"district": "north", "shift": "R1"}, "operator")
        self.assertEqual(len(listed["orders"]), 4)

    def test_accepts_shift_level_cancellation_records_and_ref_lists(self):
        orders = [f"C1-O{j:02d}" for j in range(1, 33)]
        cancellations = []
        for j in range(1, 17):
            oid = f"C1-O{j:02d}"
            record = {"order": oid, "second": 61, "has_receipt": True}
            record["schedule_cleared"] = oid != "C1-O16"  # one still occupies the board
            cancellations.append(record)
        body = {"district": "compact", "at": SEAL_AT, "window": 60,
                "shifts": [{"shift": "C1", "sent_at": BASE, "orders": orders,
                            "cancellations": cancellations}]}
        seal = self.call("seal-staffing", body, "operator")
        shift = seal["shifts"][0]
        self.assertEqual(shift["raw_count"], 32)  # 61s is outside the window
        self.assertEqual(shift["staffing"], 17)
        self.assertEqual(shift["decision"], "divergent_keep")
        self.assertEqual(shift["divergent_order"], "C1-O16")

        mapping_body = {
            "district": "mapping", "at": SEAL_AT, "window": 60,
            "shifts": [{
                "shift": "M1", "sent_at": BASE,
                "orders": ["M1-O01", "M1-O02", "M1-O03", "M1-O04"],
                "cancellations": {"M1-O01": 59},
                "receipts": ["M1-O01"],
                "schedule_cleared": ["M1-O01"],
            }],
        }
        mapped = self.call("seal-staffing", mapping_body, "operator")["shifts"][0]
        self.assertEqual((mapped["raw_count"], mapped["staffing"], mapped["decision"]),
                         (3, 3, "consistent"))

    def test_batch_seal_extra_memory_stays_within_96_kib(self):
        from runtime import dispatch
        # Warm the lazy command/module imports and the SQLite path outside the
        # measured region; the budget covers the sealing pass itself.
        warm = batch_body(shifts=1, size=2, cancel_second=59, compact=True,
                          district="mem-warm", at=SEAL_AT - 10)
        dispatch.invoke("seal-staffing", warm, "operator", self.database)

        body = batch_body(shifts=8, compact=True, at=SEAL_AT + 9)
        started_here = not tracemalloc.is_tracing()
        if started_here:
            tracemalloc.start(25)
        tracemalloc.reset_peak()
        seal = self.call("seal-staffing", body, "operator")
        _current, peak = tracemalloc.get_traced_memory()
        if started_here:
            tracemalloc.stop()
        self.assertEqual(seal["staffing"], [16] * 8)
        self.assertLess(peak, 96 * 1024, f"sealing peak {peak} bytes exceeds 96 KiB")

        # The pure streaming reducer has the tightest bounded-memory guarantee.
        tracemalloc.start(25)
        tracemalloc.reset_peak()
        summaries = staffing_reconcile(body["shifts"], at=SEAL_AT)
        _cur, core_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual([s["staffing"] for s in summaries], [16] * 8)
        self.assertLess(core_peak, 96 * 1024)

    def _sqlite(self):
        import sqlite3
        conn = sqlite3.connect(self.database)
        conn.row_factory = sqlite3.Row
        return _ConnContext(conn)


class _ConnContext:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        self.conn.close()
        return False
