"""Regression tests for models."""
from tests.desk import Desk


class ModelsTests(Desk):
    def test_calculates_smoothed_click_and_booking_probabilities(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        draft=self.call("fit-forecast",{"sample":cut["sample"],"at":1800000001},"operator")
        cohort=draft["cohorts"][0]
        self.assertEqual((cohort["views"],cohort["clicks"],cohort["conversions"]),(5,4,1))
        self.assertAlmostEqual(cohort["ctr"]["mean"],6/15,places=5)
        self.assertAlmostEqual(cohort["cvr"]["mean"],4/14,places=5)
        self.assertGreater(cohort["ctr"]["mean"],cohort["ctr"]["low"])
        self.assertLess(cohort["cvr"]["mean"],cohort["cvr"]["high"])

    def test_rejects_releasing_sample_with_no_observations(self):
        cut=self.call("freeze-attribution",{"region":"quay","at":1800000000},"operator")
        model=self.call("fit-forecast",{"sample":cut["sample"],"at":1800000000},"operator")
        self.assertEqual(model["supported"],0)
        self.rejects("immature_model","publish-forecast",{"model":model["model"],"at":1800000000},"admin")
        self.assertEqual(self.call("forecast-model",{"model":model["model"]},"operator")["state"],"draft")

    def test_rejects_fit_from_future_cut(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        self.rejects("sample_from_future","fit-forecast",{"sample":cut["sample"],"at":1799999999},"operator")
        forecast=self.call("cohort-forecast",{"region":"river","channel":"sms","skill":"washer"})
        self.assertIsNone(forecast["model"])
        self.assertEqual(forecast["state"],"insufficient_data")

    def test_publishes_supported_cohort_and_no_channel_substitution(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        model=self.call("fit-forecast",{"sample":cut["sample"],"at":1800000001},"operator")
        signed=self.call("publish-forecast",{"model":model["model"],"at":1800000002},"admin")
        sms=self.call("cohort-forecast",{"region":"river","skill":"washer","channel":"sms"})
        web=self.call("cohort-forecast",{"region":"river","skill":"washer","channel":"web"})
        self.assertEqual(sms["model"],signed["model"])
        self.assertEqual(sms["state"],"ready")
        self.assertEqual(web["state"],"insufficient_data")
        self.assertIsNone(web["estimate"])

    def test_rejects_regressing_the_public_sample_date(self):
        base={"region":"river","at":1800000000}
        future=self.call("freeze-attribution",{**base,"at":1800000200},"operator")
        past=self.call("freeze-attribution",base,"operator")
        fresh=self.call("fit-forecast",{"sample":future["sample"],"at":1800000200},"operator")
        older=self.call("fit-forecast",{"sample":past["sample"],"at":1800000200},"operator")
        self.call("publish-forecast",{"model":fresh["model"],"at":1800000201},"admin")
        self.rejects("sample_regression","publish-forecast",{"model":older["model"],"at":1800000202},"admin")
        forecast=self.call("cohort-forecast",{"region":"river","channel":"sms","skill":"washer"})
        self.assertEqual(forecast["sample"],future["sample"])

    def test_rejects_operator_publication(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        model=self.call("fit-forecast",{"sample":cut["sample"],"at":1800000000},"operator")
        self.rejects("forbidden","publish-forecast",{"model":model["model"],"at":1800000000},"operator",403)
        self.assertEqual(self.call("forecast-model",{"model":model["model"]},"operator")["state"],"draft")

    def test_raises_minimum_required_without_excluding_overview(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        model=self.call("fit-forecast",{"sample":cut["sample"],"minimum":10,"at":1800000000},"operator")
        self.assertEqual(model["minimum"],10)
        self.assertEqual(model["supported"],0)
        self.assertFalse(model["cohorts"][0]["supported"])
        self.assertGreater(model["cohorts"][0]["ctr"]["mean"],0)

    def test_rejects_backdated_model_publication(self):
        cut=self.call("freeze-attribution",{"region":"river","at":1800000000},"operator")
        model=self.call("fit-forecast",{"sample":cut["sample"],"at":1800000100},"operator")
        self.rejects("publish_clock","publish-forecast",{"model":model["model"],"at":1800000099},"admin")
        self.assertIsNone(self.call("forecast-model",{"model":model["model"]},"operator")["signed"])

    def test_compares_model_parameters_on_same_cut(self):
        base={"region":"river","at":1800000000}
        sample=self.call("freeze-attribution",base,"operator")
        old=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        new=self.call("fit-forecast",{**base,"sample":sample["sample"],"prior_cvr":60},"operator")
        result=self.call("forecast-delta",{"from_model":old["model"],"to_model":new["model"]},"operator")
        one=result["cohorts"][0]
        self.assertEqual(one["prior_views"],one["next_views"])
        self.assertEqual(one["ctr_shift"],0)
        self.assertGreater(one["cvr_shift"],0)
        self.assertEqual(result["region"],"river")

    def test_links_deployed_forecast_to_immutable_observation_summary(self):
        clock=1800000000
        base={"region":"river","at":clock}
        sample=self.call("freeze-attribution",base,"operator")
        candidate=self.call("fit-forecast",{**base,"sample":sample["sample"]},"operator")
        self.assertIsNone(self.call("deployed-forecast",base)["active"])
        self.call("publish-forecast",{"model":candidate["model"],"at":clock+1},"admin")
        deployed=self.call("deployed-forecast",base)
        self.assertEqual(deployed["membership"],sample["digest"])
        self.assertEqual(deployed["observed_as_of"],clock)
        self.assertEqual(deployed["signed"],clock+1)
        self.assertEqual(deployed["window"],3600)
