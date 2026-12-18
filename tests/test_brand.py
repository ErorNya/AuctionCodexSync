"""Version names: the addon is 0x34 upwards, Forever Flip Sync 0xAB upwards; numbers underneath."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_the_addon_release_tools_load_names_from_the_given_sync_checkout(self):
        # A release checkout owns the rule. Use a deliberately different result so a
        # local copy or the repository beside the addon cannot make this pass.
        with tempfile.TemporaryDirectory() as folder:
            sync = Path(folder)
            (sync / 'addon_update.py').write_text(
                "def brand(version): return 'from-sync-addon-' + version\n"
                "def sync_brand(version): return 'from-sync-helper-' + version\n",
                encoding='utf-8')
            spec = importlib.util.spec_from_file_location(
                'version_names_from_given_sync', ADDON / 'tools' / 'version_names.py')
            names = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, {'FF_SYNC': str(sync)}):
                spec.loader.exec_module(names)
            self.assertEqual(names.brand('3.6.2'), 'from-sync-addon-3.6.2')
            self.assertEqual(names.sync_brand('3.6.2'), 'from-sync-helper-3.6.2')


if __name__ == '__main__':
    unittest.main()
