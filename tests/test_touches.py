"""Regression tests for touches."""
from tests.desk import Desk


class TouchesTests(Desk):
    def test_preserves_occurrence_vs_callback_times(self):
        current=self.call("touch-history",{"touch":"I-1","at":1800000000},"operator")
        self.assertLess(current["occurred"],current["received"])
        self.assertEqual(current["slot"],"TRAIN-1")
        self.assertTrue(current["actions"])
        self.assertTrue(all(row["received"]>=row["occurred"] for row in current["actions"]))

    def test_rejects_action_reused_with_different_payload(self):
        body={"event":"click-extra","touch":"I-1","kind":"click","occurred":1799999400,"received":1799999499}
        record=self.call("record-touch-action",body,"operator")
        self.assertEqual(self.call("record-touch-action",body,"operator"),record)
        self.rejects("action_collision","record-touch-action",{**body,"received":1799999500},"operator")
        self.assertEqual(record["received"],1799999499)

    def test_rejects_action_earlier_than_impression(self):
        history=self.call("touch-history",{"touch":"I-1","at":1800000000},"operator")
        body={"event":"bad-time","touch":"I-1","kind":"click",
              "occurred":history["occurred"]-1,"received":history["received"]}
        self.rejects("action_before_impression","record-touch-action",body,"operator")
        self.assertNotIn("bad-time",{row["event"] for row in history["actions"]})

    def test_filters_unobserved_events_in_snapshot(self):
        body={"event":"queued-044","touch":"I-1","kind":"click",
              "occurred":1799999500,"received":1800001000}
        self.call("record-touch-action",body,"operator")
        before=self.call("touch-history",{"touch":"I-1","at":1800000000},"operator")
        after=self.call("touch-history",{"touch":"I-1","at":1800001000},"operator")
        self.assertNotIn("queued-044",{row["event"] for row in before["actions"]})
        self.assertIn("queued-044",{row["event"] for row in after["actions"]})

    def test_rejects_joining_touch_after_someone_else_sent_it(self):
        body={"touch":"fresh-view","slot":"VAN-18","user_key":"C-11","occurred":1800000000,"received":1800000001}
        view=self.call("record-impression",body,"operator")
        self.assertEqual(view["region"],"river")
        self.rejects("touch_collision","record-impression",{**body,"user_key":"C-19"},"operator")
        self.assertEqual(self.call("touch-history",{"touch":"fresh-view","at":1800000001},"operator")["user_key"],"C-11")

    def test_reports_late_callbacks_at_boundary(self):
        action={"event":"late-1","touch":"I-1","kind":"click","occurred":1799999500,"received":1800000000}
        self.call("record-touch-action",action,"operator")
        body={"region":"river","at":1800000000,"minimum_lag":500}
        late=self.call("late-touch-events",body,"operator")
        self.assertEqual(late["late"][0]["event"],"late-1")
        self.assertEqual(late["late"][0]["delay"],500)
        self.assertNotIn("late-1",{item["event"] for item in self.call("late-touch-events",{**body,"minimum_lag":501},"operator")["late"]})

    def test_keeps_observation_track_separate_from_live_slots(self):
        training=self.call("slot-touch-activity",{"slot":"TRAIN-1","at":1800000000},"operator")
        serving=self.call("slot-touch-activity",{"slot":"VAN-18","at":1800000000},"operator")
        self.assertEqual(training["impressions"],6)
        self.assertEqual(serving["impressions"],0)
        self.assertFalse(serving["event_totals"])
        self.assertGreater(len(training["event_totals"]),1)

    def test_rejects_impression_after_technician_starts(self):
        upcoming=self.call("slot-status",{"slot":"VAN-18","at":1800000000})
        body={"touch":"stale","slot":"VAN-18","user_key":"C-21",
              "occurred":upcoming["starts"],"received":upcoming["starts"]}
        self.rejects("impression_after_slot","record-impression",body,"operator")
        self.rejects("not_found","touch-history",{"touch":"stale","at":upcoming["starts"]},"operator",404)

    def test_reports_observation_lag_by_channel_and_kind(self):
        clock=1800000000
        result=self.call("callback-delay-summary",{"region":"river","at":clock,"hours":2},"operator")
        entries={row["kind"]:row for row in result["observed"]}
        self.assertEqual(set(entries),{"booking","cancel","click"})
        self.assertEqual(entries["booking"]["observed"],2)
        self.assertEqual(entries["booking"]["average_delay"],28.0)
        self.assertEqual(entries["click"]["channel"],"sms")
        self.assertEqual(result["from"],clock-7200)

    def test_tracks_only_clicks_without_observed_booking_event(self):
        clock=1800000000
        body={"slot":"TRAIN-1","at":clock}
        old=self.call("awaiting-appointment",body,"operator")
        self.assertEqual([row["touch"] for row in old["awaiting"]],["I-2","I-4","I-6"])
        self.call("record-touch-action",{"event":"four-arrives","touch":"I-4","kind":"booking",
                  "booking_ref":"R-4","occurred":1799997200,"received":clock+5},"operator")
        before=self.call("awaiting-appointment",body,"operator")
        after=self.call("awaiting-appointment",{**body,"at":clock+5},"operator")
        self.assertEqual(before,old)
        self.assertEqual([row["touch"] for row in after["awaiting"]],["I-2","I-6"])
