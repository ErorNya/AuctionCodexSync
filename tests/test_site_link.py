"""The link to the Auction Codex site: signing in by code, prices and plans into the game, the journal back."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import auctioncodex_sync as helper
import acxscan
import site_link


def pack(scopes, scans):
    """A pack as the site's export.data_file writes it."""
    lines = ["-- Written by the Auction Codex collector.", "local shared = {}", "AuctionCodexShared = shared",
             "local covered = {"]
    lines += [f"    [{acxscan.lua_string(s)}] = {at}," for s, at in scopes]
    lines += ["}", "shared.official = covered", "shared.sales = {", "}", "local kept = {}", "for _ in pairs({}) do",
              "end"]
    lines += [f"kept[#kept + 1] = {acxscan.lua_string(t)}" for t in scans]
    lines.append("shared.scans = kept")
    return "\n".join(lines) + "\n"


SAVED = '''
AuctionCodexData = {
["markets"] = {
["EU Normal-Alliance"] = {
},
},
["chars"] = {
["EU Normal-Lasqa"] = {
["journal"] = {
{
["at"] = 100,
["kind"] = "buy",
["key"] = "c:2589",
["qty"] = 40,
["amount"] = 36000,
["scope"] = "EU Normal-Alliance",
["plan"] = 7,
},
{
["at"] = 200,
["kind"] = "post",
["key"] = "c:2589",
["qty"] = 40,
["amount"] = 60000,
},
{
["at"] = 250,
["kind"] = "expired",
["name"] = "no key, so not sent",
["qty"] = 1,
},
},
},
["Other Server Realm-Lasqa"] = {
["journal"] = {
{
["at"] = 300,
["kind"] = "buy",
["key"] = "i:1",
["qty"] = 1,
["amount"] = 1,
["scope"] = "Other Server Realm-Horde",
},
},
},
},
}
AuctionCodexRaw = {
}
'''


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds

    def __call__(self):
        return self.now


class Houses(unittest.TestCase):
    def test_site_names_of_houses(self):
        self.assertEqual(site_link.house_of("EU Normal-Alliance"), ("eu", 111))
        self.assertEqual(site_link.house_of("US PvP-Neutral"), ("us", 116))
        self.assertEqual(site_link.site_scope("EU Normal (HC)-Horde"), "EU Hardcore-Horde")
        self.assertIsNone(site_link.house_of("CAMWOW EU4 Realm 3 PvE-Alliance"))
        self.assertIsNone(site_link.house_of("EU Unknown-Alliance"))


class SignIn(unittest.TestCase):
    def test_waits_for_the_code_then_takes_the_token(self):
        replies = [{"error": "authorization_pending"}, {"access_token": "t1"}]
        calls, clock = [], Clock()

        def call(site, path, body=None, **_):
            calls.append((path, body))
            return replies.pop(0)
        with patch.object(site_link, "_call", call):
            token = site_link.wait_for_token("https://s", {"device_code": "d", "interval": 1}, sleep=clock.sleep,
                                             clock=clock)
        self.assertEqual(token, "t1")
        self.assertEqual(calls, [("/api/sync/token", {"device_code": "d"})] * 2)

    def test_an_expired_code_ends_the_wait(self):
        with patch.object(site_link, "_call", lambda *a, **k: {"error": "expired_token"}):
            with self.assertRaises(site_link.LinkError):
                site_link.wait_for_token("https://s", {"device_code": "d", "interval": 1}, sleep=Clock().sleep,
                                         clock=Clock())


class Files(unittest.TestCase):
    def test_packs_of_two_houses_share_their_neutral_house_once(self):
        a = pack([("EU Normal-Alliance", 10), ("EU Normal-Neutral", 11)], ["FF1|EU Normal-Alliance|a|x", "FF1|N|b|y"])
        h = pack([("EU Normal-Horde", 12), ("EU Normal-Neutral", 11)], ["FF1|EU Normal-Horde|c|z", "FF1|N|b|y"])
        merged = site_link.merge_packs([a, h])
        self.assertEqual(merged.count('"EU Normal-Neutral"'), 1)
        self.assertEqual(merged.count('FF1|N|b|y'), 1)
        self.assertIn('"EU Normal-Horde"', merged)
        self.assertTrue(merged.index("shared.official") > merged.index('"EU Normal-Horde"'))
        self.assertTrue(merged.rstrip().endswith("shared.scans = kept"))
        self.assertEqual(site_link.merge_packs([a]), a)

    def test_plans_file_reads_back_as_lua(self):
        text = site_link.plans_file([{"id": 7, "title": 'Cloth "run"', "state": "active", "scope": "EU Normal-Alliance",
                                      "items": [{"item": 2589, "action": "buy_and_sell", "quantity": 40,
                                                 "max_price": 900, "target": 1500}]}], 1000)
        plans = acxscan.lua_assignment(text, "AuctionCodexPlans")
        self.assertEqual(plans["generated"], 1000)
        first = plans["plans"][0]
        self.assertEqual((first["id"], first["title"], first["scope"]), (7, 'Cloth "run"', "EU Normal-Alliance"))
        self.assertEqual(first["items"][0], {"item": 2589, "action": "buy_and_sell", "quantity": 40, "max": 900,
                                             "target": 1500})

    def test_journal_rows_name_no_character_and_skip_what_the_site_cannot_place(self):
        chars = site_link.read_chars(SAVED)
        self.assertEqual(set(chars), {"EU Normal-Lasqa", "Other Server Realm-Lasqa"})
        rows, newest = site_link.journal_entries(chars, b"k" * 32, {})
        self.assertEqual([(r["kind"], r["scope"], r["item"], r["units"]) for r in rows],
                         [("buy", "EU Normal-Alliance", 2589, 40), ("post", "EU Normal-Alliance", 2589, 40)])
        self.assertEqual(rows[0]["plan"], 7)
        self.assertNotIn("plan", rows[1])
        self.assertEqual(rows[0]["char"], site_link.char_id(b"k" * 32, "EU Normal-Lasqa"))
        self.assertNotEqual(rows[0]["char"], site_link.char_id(b"j" * 32, "EU Normal-Lasqa"))
        self.assertNotIn("Lasqa", repr(rows))
        self.assertEqual(newest, {"EU Normal-Lasqa": 200})
        again, _ = site_link.journal_entries(chars, b"k" * 32, newest)
        self.assertEqual([r["kind"] for r in again], ["post"])  # the newest second again; the site drops repeats


class Exchange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.game, self.folder = root / "game", root / "config"
        self.folder.mkdir()
        saved = self.game / "WTF" / "Account" / "A" / "SavedVariables"
        saved.mkdir(parents=True)
        self.saved = saved / "AuctionCodex.lua"
        self.saved.write_text(SAVED, encoding="utf-8")
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def site(self, _site, path, body=None, token=None, **_):
        self.calls.append((path, body, token))
        if path.startswith("/api/sync/feed"):
            since = int(path.rsplit("since=", 1)[1])
            return {"scope": "EU Normal-Alliance", "at": 50,
                    "official": None if since >= 50 else pack([("EU Normal-Alliance", 50)], ["FF1|x|1|a"]),
                    "plans": [{"id": 7, "title": "Cloth", "state": "active",
                               "items": [{"item": 2589, "action": "buy_and_sell", "quantity": 40, "max_price": 900,
                                          "target": 1500}]}]}
        if path == "/api/sync/journal":
            return {"added": len(body["entries"])}
        raise AssertionError(path)

    def run_pass(self, state):
        with patch.object(site_link, "_call", self.site):
            return site_link.exchange(self.game, self.folder, "https://s", "tok", state, {"EU Normal-Alliance"},
                                      [self.saved])

    def test_prices_and_plans_come_in_and_the_journal_goes_out_once(self):
        state = {}
        done = self.run_pass(state)
        self.assertEqual(done, {"houses": 1, "official": True, "plans": 1, "sent": 2})
        addons = self.game / "Interface" / "AddOns"
        self.assertIn("FF1|x|1|a", (addons / "AuctionCodex_Official" / "Data.lua").read_text(encoding="utf-8"))
        self.assertIn("Data.lua", (addons / "AuctionCodex_Official" / "AuctionCodex_Official.toc").read_text())
        plans = acxscan.lua_assignment((addons / "AuctionCodex_Shared" / "Plans.lua").read_text(encoding="utf-8"),
                                      "AuctionCodexPlans")
        self.assertEqual(plans["plans"][0]["scope"], "EU Normal-Alliance")
        self.assertTrue(all(token == "tok" for _, _, token in self.calls))
        self.assertTrue(any("region=eu&house=111&since=0" in path for path, _, _ in self.calls))

        self.calls.clear()
        done = self.run_pass(state)
        self.assertEqual(done, {"houses": 1, "official": False, "plans": 1, "sent": 0})
        self.assertTrue(any("since=50" in path for path, _, _ in self.calls))
        self.assertFalse(any(path == "/api/sync/journal" for path, _, _ in self.calls))
        self.assertIn("Site: prices, plans and journal exchanged", "\n".join(helper.community_status(state)))

    def test_shared_toc_names_the_plans(self):
        self.assertIn("Plans.lua", acxscan.SHARED_TOC)


if __name__ == "__main__":
    unittest.main()
