"""Get site prices automatically: when Sync asks the site for a new hourly snapshot."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import unittest

import foreverflip_sync as helper


class AutomaticSitePrices(unittest.TestCase):
    def test_asks_once_the_newest_snapshot_is_over_an_hour_old(self):
        state = {"site": {"price_times": {"EU Normal-Alliance": 10_000, "EU Normal-Neutral": 9_000},
                          "price_check": 10_100}}
        self.assertFalse(helper.site_prices_due(state, 10_000 + 3000))
        self.assertTrue(helper.site_prices_due(state, 10_000 + 3900))

    def test_waits_ten_minutes_after_a_try(self):
        state = {"site": {"price_times": {"EU Normal-Alliance": 0}, "price_check": 20_000}}
        self.assertFalse(helper.site_prices_due(state, 20_300))
        self.assertTrue(helper.site_prices_due(state, 20_600))

    def test_a_house_with_no_site_prices_yet_is_asked(self):
        self.assertTrue(helper.site_prices_due({}, 50_000))
        self.assertTrue(helper.site_prices_due({"site": "broken"}, 50_000))


    def test_a_wrong_pc_clock_is_named_in_the_website_line(self):
        report = helper.community_report({"site": {"ok_at": 100, "clock_skew": 3660}})
        self.assertIn("this PC's clock is 61 min behind the site", report["website"])
        report = helper.community_report({"site": {"ok_at": 100, "clock_skew": 30}})
        self.assertNotIn("clock", report["website"])


if __name__ == "__main__":
    unittest.main()
