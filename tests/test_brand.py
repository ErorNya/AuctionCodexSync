"""Version names: the addon is 0x34 upwards, Auction Codex Sync 0xAB upwards; numbers underneath."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import importlib.util
import unittest

from _setup import ADDON
from test_addon import run

import addon_update

NAMES = (('3.4.0', '0x34', '0xAB'), ('3.5.0', '0x35', '0xAC'), ('3.4.1', '0x34.1', '0xAB.1'),
         ('3.6.0-beta.1', '0x36b', '0xADb'), ('4.0.0-beta.2', '0x40b2', '0xAHb2'),
         ('3.5.0-beta.1', '0x35b', '0xACb'), ('9.9.0', '0x99', '0xCO'), ('3.3.0', '3.3.0', '3.3.0'))


class BrandTests(unittest.TestCase):
    def test_names_in_the_helper(self):
        for number, addon, helper in NAMES:
            self.assertEqual((addon_update.brand(number), addon_update.sync_brand(number)), (addon, helper))

    def test_the_addon_names_versions_the_same_way(self):
        for number, addon, _ in NAMES:
            run("assert(AuctionCodex.Util.brand('%s') == '%s')" % (number, addon))

    def test_the_addon_release_tools_name_them_the_same_way(self):
        spec = importlib.util.spec_from_file_location('version_names', ADDON / 'tools' / 'version_names.py')
        names = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(names)
        for number in [n for n, _, _ in NAMES] + ['3.6.2', '5.1.0-beta.12', '1.0.0']:
            self.assertEqual((names.brand(number), names.sync_brand(number)),
                             (addon_update.brand(number), addon_update.sync_brand(number)), number)


if __name__ == '__main__':
    unittest.main()
