"""Regression tests for offers."""
from tests.desk import Desk


class OffersTests(Desk):
    def test_degrades_without_signed_model(self):
        decision=self.call("plan-slot-traffic",{"slot":"VAN-18","at":1800000000},"operator")
        self.assertEqual(decision["reason"],"insufficient_data")
        self.assertEqual(decision["status"],"degraded")
        self.assertIsNone(decision["model"])
        self.assertNotIn("ticket",decision)

    def test_bounds_marketing_views_by_capacity_and_upper_estimate(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        decision=self.call("plan-slot-traffic",{**base,"slot":"VAN-18","budget":80},"operator")
        self.assertEqual(decision["status"],"recommended")
        self.assertEqual(decision["sample"],sample["sample"])
        self.assertEqual(decision["available"],2)
        self.assertLess(decision["views"],80)
        self.assertEqual(decision["expected_bookings"],round(decision["views"]*decision["estimate"]["expected_per_view"],4))

    def test_degrades_signed_suggestion_after_slot_closure(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        decision=self.call("plan-slot-traffic",{**base,"slot":"VAN-18"},"operator")
        self.call("change-slot",{"slot":"VAN-18","at":1800000001,"expected":1,"state":"closed"},"admin")
        request={"ticket":decision["ticket"],"at":1800000002}
        now=self.call("verify-traffic-ticket",request,"operator")
        self.assertFalse(now["valid"])
        self.assertEqual(now["reason"],"closed")
        self.rejects("closed","ack-traffic-ticket",request,"operator")

    def test_rejects_future_signature_at_historical_serve_time(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{"at":1800000005,"model":draft["model"]},"admin")
        decision=self.call("plan-slot-traffic",{**base,"slot":"VAN-18"},"operator")
        self.assertEqual(decision["reason"],"model_not_effective")
        self.assertNotIn("ticket",decision)

    def test_degrades_after_bookings_change_slot_revision(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        old=self.call("plan-slot-traffic",{**base,"slot":"VAN-18"},"operator")
        self.call("reserve-repair-time",{"slot":"VAN-18","booking":"X-01","at":1800000001},"operator")
        expired=self.call("verify-traffic-ticket",{"ticket":old["ticket"],"at":1800000001},"operator")
        self.assertEqual(expired["reason"],"schedule_changed")
        changed=self.call("plan-slot-traffic",{"slot":"VAN-18","at":1800000001},"operator")
        self.assertLess(changed["views"],old["views"])
        self.assertEqual(changed["slot_revision"],2)

    def test_rejects_acknowledging_expired_traffic_ticket(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        decision=self.call("plan-slot-traffic",{**base,"slot":"VAN-18"},"operator")
        self.rejects("expired","ack-traffic-ticket",{"ticket":decision["ticket"],"at":decision["expires"]},"operator")
        self.assertEqual(decision["expires"],1800000900)

    def test_acknowledges_same_ticket_idempotently(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        decision=self.call("plan-slot-traffic",{**base,"slot":"VAN-18"},"operator")
        first=self.call("ack-traffic-ticket",{"ticket":decision["ticket"],"at":1800000001},"operator")
        again=self.call("ack-traffic-ticket",{"ticket":decision["ticket"],"at":1800000002},"operator")
        self.assertEqual(first["outcome"],"acknowledged")
        self.assertEqual(first["noted"],again["noted"])
        self.assertTrue(again["valid"])

    def test_does_not_use_a_different_channel_for_an_open_slot(self):
        base={"at":1800000000}
        sample=self.call("freeze-attribution",{**base,"region":"river"},"operator")
        draft=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.call("publish-forecast",{**base,"model":draft["model"]},"admin")
        plans=self.call("find-slot-traffic",{**base,"district":"river","skill":"washer","hours":5})
        self.assertEqual([row["slot"] for row in plans["recommended"]],["VAN-18"])
        self.assertEqual([row["reason"] for row in plans["gated"]],["insufficient_data"])
        self.assertEqual(plans["gated"][0]["available"],3)

    def test_reports_only_current_acknowledged_commitments(self):
        clock=1800000000
        base={"region":"river","at":clock}
        cut=self.call("freeze-attribution",base,"operator")
        draft=self.call("fit-forecast",{**base,"sample":cut["sample"]},"operator")
        self.call("publish-forecast",{"model":draft["model"],"at":clock},"admin")
        slot={"slot":"VAN-18","at":clock}
        one=self.call("plan-slot-traffic",slot,"operator")
        self.call("ack-traffic-ticket",{"ticket":one["ticket"],"at":clock+1},"operator")
        now=self.call("slot-traffic-register",{**slot,"at":clock+2},"operator")
        self.assertEqual(now["commitments"],one["views"])
        self.assertEqual(now["items"][0]["stage"],"acknowledged")
        expired=self.call("slot-traffic-register",{**slot,"at":one["expires"]},"operator")
        self.assertEqual(expired["commitments"],0)
        self.assertEqual(expired["items"][0]["currently"],"expired")
