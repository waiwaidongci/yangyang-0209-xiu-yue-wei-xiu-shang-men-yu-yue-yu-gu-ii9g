"""Regression tests for schedule."""
from tests.desk import Desk


class ScheduleTests(Desk):
    def test_reports_seeded_slot_capacity(self):
        status=self.call("slot-status",{"slot":"VAN-18","at":1800000000})
        self.assertEqual(status["remaining"],2)
        self.assertEqual(status["availability"],"open")
        self.assertEqual((status["district"],status["skill"]),("river","washer"))

    def test_rejects_booking_on_exact_slot_start(self):
        look={"slot":"VAN-18","at":1800000000}
        starts=self.call("slot-status",look)["starts"]
        self.rejects("started","reserve-repair-time",{**look,"booking":"BR-001","at":starts},"operator")
        after=self.call("slot-status",{**look,"at":starts})
        self.assertEqual(after["revision"],1)
        self.assertEqual(after["remaining"],2)

    def test_rejects_capacity_smaller_than_live_bookings(self):
        body={"slot":"VAN-18","at":1800000000}
        for code in ("book-1","book-2"):
            self.call("reserve-repair-time",{**body,"booking":code},"operator")
        self.rejects("bookings_exist","change-slot",{**body,"expected":3,"capacity":1},"admin")
        result=self.call("slot-status",body)
        self.assertEqual(result["reserved"],2)
        self.assertEqual(result["capacity"],2)
        self.assertEqual(result["availability"],"full")

    def test_voiding_reopens_capacity_exactly_once(self):
        base={"slot":"VAN-18","at":1800000000,"booking":"book-1"}
        reserved=self.call("reserve-repair-time",base,"operator")
        first=self.call("void-repair-time",{"booking":"book-1","at":1800000001},"operator")
        again=self.call("void-repair-time",{"booking":"book-1","at":1800000002},"operator")
        self.assertEqual((reserved["remaining"],first["remaining"],again["remaining"]),(1,2,2))
        self.assertEqual(first["revision"],again["revision"])

    def test_rejects_collision_on_a_different_slot(self):
        base={"slot":"VAN-18","at":1800000000,"booking":"book-1"}
        self.call("reserve-repair-time",base,"operator")
        self.rejects("booking_collision","reserve-repair-time",{**base,"slot":"VAN-19"},"operator")
        self.assertEqual(self.call("slot-status",{"slot":"VAN-19","at":1800000000})["reserved"],0)

    def test_returns_ordered_shift_windows(self):
        body={"district":"river","skill":"washer","at":1800000000,"hours":5}
        calendar=self.call("district-calendar",body)
        self.assertEqual([row["slot"] for row in calendar["slots"]],["VAN-18","VAN-19"])
        self.assertLess(calendar["slots"][0]["starts"],calendar["slots"][1]["starts"])
        self.assertTrue(all(row["availability"]=="open" for row in calendar["slots"]))

    def test_rejects_operator_calendar_revision(self):
        body={"slot":"VAN-18","at":1800000000,"expected":1,"state":"closed"}
        self.rejects("forbidden","change-slot",body,"operator",403)
        closed=self.call("change-slot",body,"admin")
        self.assertEqual(closed["availability"],"closed")
        self.assertEqual(closed["revision"],2)

    def test_rejects_invalid_future_shift_window(self):
        body={"slot":"N-1","district":"river","skill":"washer","channel":"sms",
              "at":1800000000,"starts":1800000000,"ends":1800050000,"capacity":4}
        self.rejects("shift_window","register-slot",body,"operator")
        self.rejects("not_found","slot-status",{"slot":"N-1"},"viewer",404)

    def test_moves_booked_capacity_between_two_valid_slots(self):
        clock=1800000000
        body={"slot":"VAN-18","booking":"TR-1","at":clock}
        one=self.call("reserve-repair-time",body,"operator")
        self.assertEqual(one["remaining"],1)
        transfer=self.call("move-repair-time",{"booking":"TR-1","destination":"VAN-19","at":clock+7},"operator")
        self.assertEqual(transfer["origin"]["remaining"],2)
        self.assertEqual(transfer["destination"]["remaining"],2)
        self.assertEqual(transfer["origin"]["revision"],3)
        self.assertEqual(transfer["destination"]["revision"],2)
        replayed=self.call("reserve-repair-time",body,"operator")
        self.assertEqual(replayed["slot"],"VAN-19")
        self.assertEqual(replayed["reserved"],1)
        cancelled=self.call("void-repair-time",{"booking":"TR-1","at":clock+8},"operator")
        self.assertEqual(cancelled["slot"],"VAN-19")
        self.assertEqual(cancelled["remaining"],3)

    def test_rejects_transfer_without_free_destination_capacity(self):
        clock=1800000000
        single={"booking":"TR-1","slot":"VAN-18","at":clock}
        self.call("reserve-repair-time",single,"operator")
        for index in range(3):
            self.call("reserve-repair-time",{"slot":"VAN-19","booking":f"occupied-{index}","at":clock},"operator")
        self.rejects("full","move-repair-time",{"booking":"TR-1","destination":"VAN-19","at":clock+1},"operator")
        origin=self.call("slot-status",{"slot":"VAN-18","at":clock+1})
        target=self.call("slot-status",{"slot":"VAN-19","at":clock+1})
        self.assertEqual(origin["reserved"],1)
        self.assertEqual(target["reserved"],3)
