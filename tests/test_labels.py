"""Regression tests for labels."""
from tests.desk import Desk


class LabelsTests(Desk):
    def test_separates_mature_and_immature_impressions(self):
        body={"region":"river","at":1800000000,"window":3600}
        cut=self.call("freeze-attribution",body,"operator")
        self.assertEqual((cut["mature"],cut["immature"]),(5,1))
        self.assertEqual(cut["clicked"],4)
        self.assertEqual(cut["booked"],1)
        self.assertEqual(cut["by_reason"],{"clicked_only":3,"credited":1,"no_click":1})

    def test_late_callback_changes_successor_without_mutating_parent(self):
        body={"region":"river","at":1800000000,"window":3600}
        old=self.call("freeze-attribution",body,"operator")
        record={"event":"late-paid","touch":"I-4","kind":"booking","booking_ref":"RB-LATE",
                "occurred":1799997002,"received":1800000030}
        self.call("record-touch-action",record,"operator")
        new=self.call("freeze-attribution",{**body,"at":1800000030},"operator")
        delta=self.call("compare-attribution",{"from_sample":old["sample"],"to_sample":new["sample"]},"operator")
        self.assertEqual(delta["relabelled"],[{"touch":"I-4","before":[1,0],"after":[1,1]}])
        self.assertEqual(self.call("attribution-cut",{"sample":old["sample"]},"operator"),old)

    def test_does_not_attribute_booking_before_click(self):
        body={"region":"river","at":1800000000,"window":3600}
        before=self.call("freeze-attribution",body,"operator")
        self.call("record-touch-action",{"event":"pre-click-booking","touch":"I-4","kind":"booking",
                  "booking_ref":"RB-BEFORE","occurred":1799996040,"received":1800000001},"operator")
        after=self.call("freeze-attribution",{**body,"at":1800000002},"operator")
        self.assertEqual(after["booked"],before["booked"])
        self.assertEqual(after["digest"],before["digest"])

    def test_rejects_comparison_with_incompatible_windows(self):
        body={"region":"river","at":1800000000,"window":3600}
        one=self.call("freeze-attribution",body,"operator")
        two=self.call("freeze-attribution",{**body,"window":60},"operator")
        self.rejects("cut_definition","compare-attribution",{"from_sample":one["sample"],"to_sample":two["sample"]},"operator")
        self.assertEqual(two["window"],60)

    def test_deduplicates_retries_of_a_cut(self):
        body={"region":"river","at":1800000000,"window":3600}
        first=self.call("freeze-attribution",body,"operator")
        second=self.call("freeze-attribution",body,"operator")
        self.assertEqual(first["sample"],second["sample"])
        self.assertEqual(first["digest"],second["digest"])
        self.assertEqual(first["mature"],second["mature"])

    def test_matures_at_exact_window_boundary(self):
        body={"region":"river","at":1799999500+3600,"window":3600}
        early=self.call("freeze-attribution",{**body,"at":body["at"]-1},"operator")
        aligned=self.call("freeze-attribution",body,"operator")
        self.assertEqual(early["immature"],1)
        self.assertEqual(aligned["immature"],0)
        self.assertEqual(aligned["mature"]-early["mature"],1)

    def test_keeps_last_valid_claim_on_duplicate_order(self):
        body={"region":"river","at":1800000000,"window":3600}
        cut=self.call("freeze-attribution",body,"operator")
        self.call("record-touch-action",{"event":"repeat-book","touch":"I-4","kind":"booking",
                  "booking_ref":"RB-1","occurred":1799997000,"received":1800000000},"operator")
        next_cut=self.call("freeze-attribution",{**body,"at":1800000001},"operator")
        delta=self.call("compare-attribution",{"from_sample":cut["sample"],"to_sample":next_cut["sample"]},"operator")
        self.assertEqual(next_cut["booked"],1)
        self.assertEqual({item["touch"] for item in delta["relabelled"]},{"I-1","I-4"})

    def test_returns_no_supported_sample_in_empty_region(self):
        frozen=self.call("freeze-attribution",{"region":"quay","at":1800000000},"operator")
        self.assertEqual(frozen["mature"],0)
        self.assertEqual(frozen["immature"],0)
        self.assertEqual(frozen["booked"],0)
        self.assertEqual(frozen["by_reason"],{})
