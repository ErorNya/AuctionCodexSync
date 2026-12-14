"""T31 with Sync: a scan of the house brought by the Sync helper counts as fresh data for the
tooltip block, as a Full scan in the game does (the addon's test_stale_tooltip.py)."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import re
import time
import unittest

from test_addon import runtime
from test_sync import RAW, acxscan, saved_variables

TIP = """
    tooltipLines = {}
    GameTooltip:AddLine('Linen Cloth from the game')
    GameTooltip.itemLink = link(10)
    for _, fn in ipairs(tooltipCalls) do fn(GameTooltip) end
    return table.concat(tooltipLines, ' ## ')"""


def clean(text):
    return re.sub(r'\|c[0-9a-fA-F]{8}|\|r', '', text)


# The own full scan of RAW, made `scan_age` seconds old; then a Sync file holding a scan of the
# house taken `sync_age` seconds ago (none when None), imported as at login.
def with_sync(scan_age, sync_age, scans=True):
    lua = runtime()
    lua.execute(RAW)
    scan = acxscan.scans_from_saved_variables(saved_variables(lua))[0]
    lua.execute(f'''local F = AuctionCodex
    F.Data.market(F.db, F.Engine.scope()).scannedAt = F.Engine.clock() - {scan_age}''')
    if sync_age is not None:
        clock = lua.eval('AuctionCodex.Engine.clock()')
        at = int(clock - sync_age)
        text = acxscan.encode_summary(scan.scope, at, acxscan.summarize(scan))
        lua.execute(acxscan.lua_data_file([text] if scans else [], time.time()))
        lua.eval('AuctionCodex.Raw.importCommunity()')
    return lua


def sync_tip(lua):
    return clean(lua.execute(TIP))


class SyncTests(unittest.TestCase):
    def test_fresh_sync_data_need_no_full_scan(self):
        text = sync_tip(with_sync(scan_age=3 * 86400, sync_age=3600))
        self.assertIn('Median AH price', text)
        self.assertNotIn('out of date', text)

    def test_old_scan_data_from_sync_do_not_count_as_fresh(self):
        lua = with_sync(scan_age=3 * 86400, sync_age=25 * 3600)
        text = sync_tip(lua)
        self.assertIn('Last auction scan data: 25 h ago.', text)

    def test_running_sync_without_new_scans_does_not_reset_the_timer(self):
        # The helper wrote its file just now (generated = now) but brought no scan.
        text = sync_tip(with_sync(scan_age=2 * 86400, sync_age=0, scans=False))
        self.assertIn('Last auction scan data: 2 d ago.', text)
        self.assertNotIn('Median AH price', text)

    def test_the_newest_data_win_whichever_way_they_came(self):
        # Sync's scan is old, the own scan fresh: the tooltip works.
        text = sync_tip(with_sync(scan_age=60, sync_age=30 * 3600))
        self.assertIn('Median AH price', text)

    def test_a_sync_scan_read_at_an_earlier_login_still_counts(self):
        lua = with_sync(scan_age=3 * 86400, sync_age=3600)
        lua.execute('''local F = AuctionCodex
        F.Data.market(F.db, F.Engine.scope()).syncScanAt = nil''')
        lua.eval('AuctionCodex.Raw.importCommunity()')  # the same file at the next login: a duplicate
        self.assertIn('Median AH price', sync_tip(lua))


if __name__ == '__main__':
    unittest.main()
