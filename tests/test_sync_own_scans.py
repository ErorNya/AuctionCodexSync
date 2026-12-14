"""A scan the player uploaded comes back in the shared data: the addon must not count it twice."""
import time
import unittest

__import__('_setup')  # this repository and the addon's test helpers on the path
import acxscan
from test_addon import runtime
from test_sync import RAW, saved_variables


class OwnScanTests(unittest.TestCase):
    def test_own_uploaded_scans_are_not_merged_as_community_data(self):
        lua = runtime()
        lua.execute(RAW)
        scan = acxscan.scans_from_saved_variables(saved_variables(lua))[0]
        text = acxscan.encode_summary(scan.scope, scan.at, acxscan.summarize(scan))
        lua.execute(acxscan.lua_data_file([text], time.time(), [f'{scan.scope}@{scan.at}']))
        lua.execute('AuctionCodex.Scan.last=nil')  # at login: the last scan is not restored yet
        self.assertEqual(lua.eval('AuctionCodex.Raw.importCommunity()'), 0)
        self.assertIsNone(lua.eval("AuctionCodex.Data.market(AuctionCodex.db,'Realm-Alliance').history['c:10'].shared"))



if __name__ == '__main__':
    unittest.main()
