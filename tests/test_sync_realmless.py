"""Scans renamed by the addon on WoW Forever's realmless servers still pass the helper's seal."""
import unittest

__import__('_setup')  # this repository and the addon's test helpers on the path
import acxscan
from test_addon import run

REALMLESS = """
GetRealmName = function() return '' end
GetNormalizedRealmName = function() return '' end
GetCurrentRegionName = function() return 'EU' end
Enum.GameRule = { PvPRuleset = 1, RPRuleset = 2 }
C_GameRules = { IsGameRuleActive = function() return false end }
local F = AuctionCodex
local E, db = F.Engine, F.db
db.realmName = nil
"""


class RealmlessScanTests(unittest.TestCase):
    def test_what_was_saved_without_a_name_moves_there(self):
        scope, at, count, seal, realm = run(REALMLESS + """
        db.markets['?-Alliance'] = { history = { a = { n = 'new' } } }
        db.markets['-Alliance'] = { history = { a = { n = 'old' }, b = { n = 'kept' } } }
        db.cuts = { ['?-Alliance'] = 0.05 }
        db.chars['?-Me'] = { journal = { { at = 20 } }, invoices = { { at = 20 } },
            listings = { { at = 20, scope = '?-Alliance' } }, positions = {} }
        db.chars['-Me'] = { journal = { { at = 10 } }, invoices = { { at = 10 } }, positions = { b = 1 } }
        local rows = '1,1,100,0,0,3,0,c,'
        local old = F.Raw.chain(F.Raw.chain(0, rows), '?-Alliance|500|1')
        AuctionCodexRaw = { scans = { { scope = '?-Alliance', realm = '?', at = 500, count = 1, seal = old, rows = rows } } }
        assert(E.rehome() == true)
        local h = db.markets['EU Normal-Alliance'].history
        assert(h.a.n == 'new' and h.b.n == 'kept', 'the newer record stays, the rest is added')
        assert(db.markets['?-Alliance'] == nil and db.markets['-Alliance'] == nil and db.chars['?-Me'] == nil)
        assert(db.cuts['EU Normal-Alliance'] == 0.05)
        local c = db.chars['EU Normal-Me']
        assert(c.journal[1].at == 10 and c.journal[2].at == 20 and c.invoices[1].at == 20 and c.positions.b == 1)
        assert(c.listings[1].scope == 'EU Normal-Alliance')
        assert(E.rehome() == false, 'once')
        local s = AuctionCodexRaw.scans[1]
        return s.scope, s.at, s.count, s.seal, s.realm""")
        scan = acxscan.RawScan(scope=scope, at=at, realm=realm, faction='Alliance', addon='x',
                              rows=acxscan.parse_rows('1,1,100,0,0,3,0,c,'))
        self.assertEqual((scope, realm, count), ('EU Normal-Alliance', 'EU Normal', 1))
        self.assertEqual(acxscan.compute_seal(scan), seal, 'the renamed scan can still be shared')

    def test_a_scan_refused_for_its_empty_name_is_shared_after_the_move(self):
        """Issue 3: 3.3.0 kept scans of "-Horde", which Sync refused as a bad auction house name."""
        scope, at, seal, realm = run(REALMLESS + """
        local rows = '1,1,100,0,0,3,0,c,'
        local old = F.Raw.chain(F.Raw.chain(0, rows), '-Horde|500|1')
        AuctionCodexRaw = { scans = { { scope = '-Horde', realm = '', at = 500, count = 1, seal = old, rows = rows } } }
        assert(E.rehome() == true)
        local s = AuctionCodexRaw.scans[1]
        return s.scope, s.at, s.seal, s.realm""")
        scan = acxscan.RawScan(scope=scope, at=at, realm=realm, faction='Horde', addon='3.4.0',
                              rows=acxscan.parse_rows('1,1,100,0,0,3,0,c,'))
        scan.seal = seal
        self.assertEqual(scope, 'EU Normal-Horde')
        self.assertEqual(acxscan.compute_seal(scan), seal)
        self.assertNotEqual(acxscan.check(scan, 600), 'bad auction house name')


if __name__ == '__main__':
    unittest.main()
