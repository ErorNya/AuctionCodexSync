"""The link to the Auction Codex site: signing in by code, prices and plans into the game, the journal back."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import tempfile
import time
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

    def test_cancelling_while_the_site_is_replying_does_not_finish_sign_in(self):
        cancelled = False

        def reply(*args, **kwargs):
            nonlocal cancelled
            cancelled = True
            return {"access_token": "temporary-token"}

        with patch.object(site_link, "_call", reply):
            with self.assertRaisesRegex(site_link.LinkError, "cancelled"):
                site_link.wait_for_token("https://s", {"device_code": "d", "interval": 1},
                                         cancelled=lambda: cancelled, sleep=lambda _: None)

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

    def test_merged_sales_follow_latest_coverage_without_losing_other_houses(self):
        from lupa import lua51
        alliance, horde, neutral = "EU Normal-Alliance", "EU Normal-Horde", "EU Normal-Neutral"

        def dated(side, stamp, item, include=True):
            codes = [f"FF3|{scope}|{acxscan.enc36(stamp)}|{item}" for scope in (side, neutral)]
            text = pack([(side, stamp), (neutral, stamp)], codes)
            if include:
                body = f'    ["{side}"] = "{item},3,a",\n    ["{neutral}"] = "{item},4,k",'
                text = text.replace("shared.sales = {", "shared.sales = {\n" + body)
            return text

        a = dated(alliance, 10, "c:1")
        h = dated(horde, 12, "c:2")
        for order in ([a, h], [h, a]):
            lua = lua51.LuaRuntime()
            lua.execute(site_link.merge_packs(order))
            shared = lua.globals().AuctionCodexShared
            self.assertEqual(dict(shared.official.items()), {alliance: 10, horde: 12, neutral: 12})
            self.assertEqual(dict(shared.sales.items()),
                             {alliance: "c:1,3,a", horde: "c:2,3,a", neutral: "c:2,4,k"})
            self.assertCountEqual(list(shared.scans.values()),
                                  [f"FF3|{alliance}|a|c:1", f"FF3|{neutral}|c|c:2", f"FF3|{horde}|c|c:2"])
        # Never attach the older source's sales to a newer legacy pack without them.
        lua.execute(site_link.merge_packs([a, dated(horde, 12, "c:2", include=False)]))
        self.assertEqual(dict(lua.globals().AuctionCodexShared.sales.items()), {alliance: "c:1,3,a"})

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

    def test_journal_never_invents_a_market_for_ambiguous_mail_or_unknown_realms(self):
        buy = dict(at=100, kind="buy", key="c:7", scope="EU Normal-Alliance", qty=1, amount=10)
        sale = dict(at=200, kind="sell", key="c:7", qty=1, amount=20)
        other = dict(buy, at=300, scope="EU Normal-Neutral")
        for entries in [[buy, sale, other], [other, sale, buy]]:
            rows, _ = site_link.journal_entries({"a": {"journal": entries}}, b"s", {})
            self.assertCountEqual([r["scope"] for r in rows], [buy["scope"], other["scope"]])
        rows, _ = site_link.journal_entries({"a": {"journal": [buy, dict(sale, scope="Unknown-Alliance")]}}, b"s", {})
        self.assertEqual([r["kind"] for r in rows], ["buy"])

    def test_journal_distinguishes_same_second_events_and_replays_the_same_ordinals(self):
        sale = dict(at=200, kind="sell", key="c:7", scope="EU Normal-Alliance", qty=1, amount=20)
        entries = [dict(sale, at=100), sale, dict(sale, scope="EU Normal-Neutral"), dict(sale)]
        chars = {"a": {"journal": entries}}
        rows, sent = site_link.journal_entries(chars, b"s", {})
        self.assertEqual([r["occurrence"] for r in rows], [1, 1, 1, 2])
        entries.pop(0)
        entries.append(dict(sale))
        retry, _ = site_link.journal_entries(chars, b"s", sent)
        self.assertEqual(retry[:-1], rows[1:])
        self.assertEqual(retry[-1]["occurrence"], 3)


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
            since = int(path.rsplit("since=", 1)[1].split("&")[0])
            return {"user": getattr(self, "user", "Alice"), "account": getattr(self, "account", "1:123"),
                    "scope": "EU Normal-Alliance", "at": 50, "track_listings": getattr(self, "track", False),
                    "official": None if since >= 50 else pack([("EU Normal-Alliance", 50)], ["FF1|x|1|a"]),
                    "plans": [{"id": 7, "title": "Cloth", "state": "active",
                               "items": [{"item": 2589, "action": "buy_and_sell", "quantity": 40, "max_price": 900,
                                          "target": 1500}]}]}
        if path == "/api/sync/journal":
            return {"added": len(body["entries"])}
        if path == "/api/sync/listings":
            return {"accepted": self.accept}
        raise AssertionError(path)

    def run_pass(self, state, site="https://s", token="tok"):
        with patch.object(site_link, "_call", self.site):
            return site_link.exchange(self.game, self.folder, site, token, state, {"EU Normal-Alliance"},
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
        self.assertTrue(any("since=50&digest=" in path for path, _, _ in self.calls))
        self.assertFalse(any(path == "/api/sync/journal" for path, _, _ in self.calls))
        self.assertIn("Site: prices, plans and journal exchanged", "\n".join(helper.community_status(state)))

    def test_read_only_site_pass_keeps_private_upload_checkpoints(self):
        state = {"site": {"read": {"saved": [10, 20]}, "destination": "old"}}
        with patch.object(site_link, "_call", self.site):
            done = site_link.exchange(self.game, self.folder, "https://s", "token", state, {"EU Normal-Alliance"}, [])
        self.assertEqual(done, {"houses": 1, "official": True, "plans": 1, "sent": 0})
        self.assertEqual(state["site"]["read"], {"saved": [10, 20]})
        self.assertEqual(state["site"]["destination"], "old")
        self.assertFalse((self.folder / site_link.SECRET_FILE).exists())
        self.assertNotIn("journal exchanged", "\n".join(helper.community_status(state)))

    def test_revoked_token_empties_site_plans_on_each_game_and_keeps_market_prices(self):
        other, missing = self.folder / "other", self.folder / "missing"
        config = {"installs": [{"game": str(game)} for game in (self.game, other, missing)]}
        for game in (self.game, other):
            site_link.write_plans(game, [{"title": "Private plans"}], 123)
            (game / "Interface/AddOns/AuctionCodex_Shared/Data.lua").write_text("-- prices")
        session = helper.SyncSession(self.game, "o/r", {}, self.folder / "state.json", None, False, config)
        with patch.object(helper, "config_dir", return_value=self.folder), \
                patch.object(site_link, "load_token", return_value="token"), \
                patch.object(site_link, "exchange", side_effect=site_link.SignedOut("expired")), \
                patch.object(site_link.github_login, "forget") as forget:
            session.site_pass()
            forget.assert_called_once_with(self.folder, site_link.TOKEN_FILE)
        for game in (self.game, other):
            shared = game / "Interface/AddOns/AuctionCodex_Shared"
            self.assertNotIn("Private plans", (shared / "Plans.lua").read_text())
            self.assertEqual((shared / "Data.lua").read_text(), "-- prices")
        self.assertFalse(missing.exists())

    def test_official_pack_survives_restart_and_a_missing_file_is_restored_from_cache(self):
        state = {}
        self.run_pass(state)
        helper.save_json(self.folder / 'state.json', state)
        state = helper.load_json(self.folder / 'state.json', {})
        with patch.object(site_link, 'write_official', wraps=site_link.write_official) as write:
            self.run_pass(state)
            write.assert_not_called()
            data = self.game / 'Interface/AddOns/AuctionCodex_Official/Data.lua'
            original = data.read_bytes()
            data.unlink()
            self.run_pass(state)
            self.assertEqual(data.read_bytes(), original)
            write.assert_called_once()

    def test_cache_repair_with_the_same_time_is_retried_after_a_failed_install(self):
        state = {}
        self.run_pass(state)
        data = self.game / "Interface/AddOns/AuctionCodex_Official/Data.lua"
        revised = pack([("EU Normal-Alliance", 50)], ["FF1|x|1|corrected"])
        with patch.object(site_link, "_call", return_value={"official": revised, "at": 50, "account": "1:123"}), \
                patch.object(site_link, "write_official", side_effect=OSError("busy")), self.assertRaises(OSError):
            site_link.exchange(self.game, self.folder, "https://s", "tok", state, {"EU Normal-Alliance"}, [])
        self.assertNotIn("corrected", data.read_text())
        self.run_pass(state)
        self.assertIn("corrected", data.read_text())

    def test_failure_to_clear_local_plans_does_not_skip_device_revocation(self):
        site_link.write_plans(self.game, [{"title": "Plan"}], 123)
        with patch.object(site_link, "load_token", return_value="token"), \
                patch.object(site_link, "_write", side_effect=OSError("locked")), \
                patch.object(site_link, "_call", return_value={}) as remote:
            with self.assertRaisesRegex(OSError, "locked"):
                site_link.sign_out(self.folder, self.game, "https://s")
            remote.assert_called_once()
            self.assertEqual(remote.call_args.args[1], "/api/sync/logout")

    def test_legacy_journal_checkpoint_replays_saved_history_once(self):
        stamp = self.saved.stat()
        state = {"site": {"read": {str(self.saved): [stamp.st_mtime_ns, stamp.st_size]},
                          "journal": {"EU Normal-Lasqa": 200}}}
        self.assertEqual(self.run_pass(state)["sent"], 2)
        self.assertEqual(self.run_pass(state)["sent"], 0)

    def test_journal_and_listing_checkpoints_follow_the_linked_account_and_site(self):
        state = {}
        self.track = self.accept = True
        raw = '''["ownedSnapshots"] = {
["EU Normal-Alliance"] = {["at"] = %d, ["revision"] = 1, ["complete"] = true,
["rows"] = {["712"] = {["key"]="c:7", ["qty"]=1, ["price"]=55, ["expires"]=%d}}},
},
''' % (int(time.time()), int(time.time()) + 800)
        self.saved.write_text(SAVED.replace('["journal"]', raw + '["journal"]', 1), encoding="utf-8")
        for self.user, self.account, site in [("Alice", "1:123", "https://s"), ("Bob", "2:124", "https://s"),
                                              ("Bob", "2:125", "https://s"), ("Bob", "2:125", "https://other")]:
            with self.subTest(user=self.user, account=self.account, site=site):
                self.calls.clear()
                self.assertEqual(self.run_pass(state, site, "first-token")["sent"], 2)
                self.assertEqual(self.run_pass(state, site, "new-token")["sent"], 0)
                self.assertEqual([path for path, _, _ in self.calls if "feed?" not in path],
                                 ["/api/sync/journal", "/api/sync/listings"])
                for private in (self.user, self.account, "first-token", "new-token"):
                    self.assertNotIn(private, repr(state))

    def test_private_listing_consent_retry_and_empty_snapshot(self):
        now = int(time.time())
        raw = '''["ownedSnapshots"] = {
["EU Normal-Alliance"] = {
["at"] = %d, ["revision"] = 1, ["complete"] = true,
["rows"] = {
["712"] = {["key"]="g:21:#7", ["name"]="Private", ["qty"]=1, ["price"]=55, ["expires"]=%d},
},
},
},
''' % (now, now + 800)
        self.saved.write_text(SAVED.replace('["journal"]', raw + '["journal"]', 1), encoding="utf-8")
        state = {}
        self.run_pass(state)
        def uploads():
            return [body for path, body, _ in self.calls if path == "/api/sync/listings"]
        self.assertFalse(uploads())
        self.track, self.accept = True, False
        with self.assertRaises(site_link.LinkError):
            self.run_pass(state)
        self.accept = True
        self.assertEqual(self.run_pass(state)["sent"], 0)
        self.run_pass(state)
        self.assertEqual(len(uploads()), 2)
        self.assertEqual(uploads()[0], uploads()[1])
        self.assertEqual(uploads()[0]["rows"], [dict(auction=712, key="g:21:#7", qty=1, price=55, expires=now + 800)])
        self.assertNotIn("Lasqa", repr(uploads()))
        self.track = False
        self.run_pass(state)
        self.track = True
        self.run_pass(state)
        self.assertEqual(len(uploads()), 3)
        empty = raw.replace('["revision"] = 1', '["revision"] = 2').split('["712"]')[0] + '},},},\n'
        self.saved.write_text(SAVED.replace('["journal"]', empty + '["journal"]', 1), encoding="utf-8")
        self.run_pass(state)
        self.assertTrue(uploads()[-1]["complete"])
        self.assertEqual(uploads()[-1]["rows"], [])

    def test_partial_snapshot_sends_only_current_numeric_removed_ids(self):
        now = int(time.time())
        snap = dict(at=now, revision=2, complete=False, rows={
            "7": dict(key="c:7", price=100, qty=4, expires=now + 120)},
            removed={"12": now, "7": now, "13": now - 172800, "14": now + 1,
                     "Private": now, "15": True, "16": now - 30})
        chars = {"private": {"ownedSnapshots": {"EU Normal-Alliance": snap}}}
        result, = site_link.listing_snapshots(chars, b"k", now)
        self.assertEqual(result["removed"], [12, 16])
        self.assertNotIn("Private", repr(result))
        snap["complete"] = True
        result, = site_link.listing_snapshots(chars, b"k", now)
        self.assertNotIn("removed", result)

    def test_malformed_listing_keeps_other_rows_and_cannot_clear_a_house(self):
        now = int(time.time())
        row = dict(key="c:7", price=100, qty=4, expires=now + 120)
        snap = dict(at=now, revision=1, complete=True, rows={
            "1": row, "2": {**row, "qty": 10 ** 7 + 1}, "3": {**row, "price": 10 ** 13},
            "4": {**row, "expires": now + 172801}, "5": {**row, "key": "c:7\u0661"}})
        chars = {"private": {"ownedSnapshots": {"EU Normal-Alliance": snap}}}
        result, = site_link.listing_snapshots(chars, b"k", now)
        self.assertEqual(result["rows"], [dict(row, auction=1)])
        self.assertFalse(result["complete"])
        snap["revision"] = 0
        self.assertFalse(list(site_link.listing_snapshots(chars, b"k", now)))

    def test_shared_toc_names_the_plans(self):
        self.assertIn("Plans.lua", acxscan.SHARED_TOC)


if __name__ == "__main__":
    unittest.main()
