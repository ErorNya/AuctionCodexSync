"""Scans renamed by the addon on WoW Forever's realmless servers still pass the helper's seal."""
import unittest

__import__('_setup')  # this repository and the addon's test helpers on the path
import ffscan
from test_addon import run
from test_realmless import REALMLESS, REHOME


class RealmlessScanTests(unittest.TestCase):
    def test_what_was_saved_without_a_name_moves_there(self):
        scope, at, count, seal, realm = run(REALMLESS + REHOME + """
        return s.scope, s.at, s.count, s.seal, s.realm""")
        scan = ffscan.RawScan(scope=scope, at=at, realm=realm, faction='Alliance', addon='x',
                              rows=ffscan.parse_rows('1,1,100,0,0,3,0,c,'))
        self.assertEqual((scope, realm, count), ('EU Normal-Alliance', 'EU Normal', 1))
        self.assertEqual(ffscan.compute_seal(scan), seal, 'the renamed scan can still be shared')
    def test_a_scan_refused_for_its_empty_name_is_shared_after_the_move(self):
        """Issue 3: 3.3.0 kept scans of "-Horde", which Sync refused as a bad auction house name."""
        scope, at, seal, realm = run(REALMLESS + """
        local rows = '1,1,100,0,0,3,0,c,'
        local old = F.Raw.chain(F.Raw.chain(0, rows), '-Horde|500|1')
        ForeverFlipRaw = { scans = { { scope = '-Horde', realm = '', at = 500, count = 1, seal = old, rows = rows } } }
        assert(E.rehome() == true)
        local s = ForeverFlipRaw.scans[1]
        return s.scope, s.at, s.seal, s.realm""")
        scan = ffscan.RawScan(scope=scope, at=at, realm=realm, faction='Horde', addon='3.4.0',
                              rows=ffscan.parse_rows('1,1,100,0,0,3,0,c,'))
        scan.seal = seal
        self.assertEqual(scope, 'EU Normal-Horde')
        self.assertEqual(ffscan.compute_seal(scan), seal)
        self.assertNotEqual(ffscan.check(scan, 600), 'bad auction house name')


if __name__ == '__main__':
    unittest.main()
