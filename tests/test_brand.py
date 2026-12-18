"""Version names: the addon is 0x34 upwards, Forever Flip Sync 0xAB upwards; numbers underneath."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import importlib.util
import unittest

from _setup import ADDON
from test_addon import run
from test_version_names import NAMES

import addon_update


class BrandTests(unittest.TestCase):
    def test_names_in_the_helper(self):
        for number, addon, helper in NAMES:
            self.assertEqual((addon_update.brand(number), addon_update.sync_brand(number)), (addon, helper))

    def test_the_addon_names_versions_the_same_way(self):
        for number, addon, _ in NAMES:
            run("assert(ForeverFlip.Util.brand('%s') == '%s')" % (number, addon))

    def test_the_addon_release_tools_name_them_the_same_way(self):
        spec = importlib.util.spec_from_file_location('version_names', ADDON / 'tools' / 'version_names.py')
        names = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(names)
        for number in [n for n, _, _ in NAMES] + ['3.6.2', '5.1.0-beta.12', '1.0.0']:
            self.assertEqual((names.brand(number), names.sync_brand(number)),
                             (addon_update.brand(number), addon_update.sync_brand(number)), number)


if __name__ == '__main__':
    unittest.main()
