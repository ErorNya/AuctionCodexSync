"""The rename from ForeverFlip to Auction Codex, on the helper's side: the folders it installs,
its own settings and its autostart entry all come over from the old name."""

import io
import os
import pathlib
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from _setup import ADDON
from test_sync_autostart import FakeRegistry
import addon_update as au
import auctioncodex_sync as helper
import autostart

STUB = (ADDON / 'ForeverFlip' / 'ForeverFlip.toc').read_text(encoding='utf-8')


def release_zip(version, stub=True, extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('AuctionCodex/AuctionCodex.toc', f'## Version: {version}\nCore.lua\n')
        zf.writestr('AuctionCodex/Core.lua', '-- core')
        if stub:
            zf.writestr('ForeverFlip/ForeverFlip.toc', STUB)
        for name, text in (extra or {}).items():
            zf.writestr(name, text)
    return buffer.getvalue()


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.game, self.backups = root / 'game', root / 'backups'
        self.addons = self.game / 'Interface' / 'AddOns'
        old = self.addons / 'ForeverFlip'
        old.mkdir(parents=True)
        (old / 'ForeverFlip.toc').write_text('## Version: 3.4.0\nCore.lua\n', encoding='utf-8')
        (old / 'Core.lua').write_text('-- old addon', encoding='utf-8')

    def install(self, version):
        release = {'version': version}
        with patch.object(au, 'download', return_value=release_zip(version)):
            return au.install(self.game, release, self.backups, 'test')

    def test_the_old_addon_counts_as_installed(self):
        self.assertEqual(au.installed_version(self.game), '3.4.0')

    def test_the_package_may_carry_only_the_old_toc(self):
        au.check_package(release_zip('3.5.0'), '3.5.0')
        with self.assertRaises(au.UpdateError):
            au.check_package(release_zip('3.5.0', extra={'ForeverFlip/Core.lua': 'x'}), '3.5.0')

    def test_the_first_update_puts_the_old_toc_in_place_of_the_old_addon(self):
        result = self.install('3.5.0')
        self.assertEqual((result['previous'], result['restart']), ('3.4.0', True))
        self.assertEqual(sorted(p.name for p in self.addons.iterdir()), ['AuctionCodex', 'ForeverFlip'])
        self.assertEqual([p.name for p in (self.addons / 'ForeverFlip').iterdir()], ['ForeverFlip.toc'])
        self.assertEqual((self.addons / 'ForeverFlip' / 'ForeverFlip.toc').read_text(encoding='utf-8'), STUB)
        kept = list(self.backups.glob('ForeverFlip-3.4.0-*.zip'))
        self.assertEqual(len(kept), 1)
        with zipfile.ZipFile(kept[0]) as zf:
            self.assertEqual(zf.read('ForeverFlip/Core.lua').decode(), '-- old addon')
        self.assertEqual(au.installed_version(self.game), '3.5.0')
        self.install('3.5.1')  # the old folder is a TOC only now: nothing more is backed up
        self.assertEqual(len(list(self.backups.glob('ForeverFlip-*.zip'))), 1)


class HelperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)

    def test_scans_are_read_from_the_old_saved_file_until_it_is_taken_over(self):
        saved = self.root / 'WTF' / 'Account' / 'ACC' / 'SavedVariables'
        saved.mkdir(parents=True)
        (saved / 'ForeverFlip.lua').write_bytes(b'ForeverFlipData = {}\nForeverFlipRaw = {\n["format"] = 1,\n}\n')
        self.assertEqual([p.name for p in helper.saved_variable_files(self.root)], ['ForeverFlip.lua'])
        self.assertTrue(helper.raw_section(saved / 'ForeverFlip.lua').startswith('AuctionCodexRaw = {'))

    def test_the_settings_folder_moves_to_the_new_name(self):
        old = self.root / 'ForeverFlipSync'
        old.mkdir()
        (old / 'config.json').write_text('{}', encoding='utf-8')
        with patch.dict(os.environ, {'APPDATA': str(self.root)}):
            folder = helper.config_dir()
        self.assertEqual(folder.name, 'AuctionCodexSync')
        self.assertTrue((folder / 'config.json').is_file())
        self.assertFalse(old.exists())

    def test_an_old_folder_left_beside_the_new_one_is_merged_and_removed(self):
        old, new = self.root / 'ForeverFlipSync', self.root / 'AuctionCodexSync'
        (old / 'addon-backups' / 'v1').mkdir(parents=True)
        (old / 'addon-backups' / 'v1' / 'a.toc').write_text('old', encoding='utf-8')
        (old / 'state.json').write_text('old', encoding='utf-8')
        new.mkdir()
        (new / 'state.json').write_text('new', encoding='utf-8')
        with patch.dict(os.environ, {'APPDATA': str(self.root)}):
            folder = helper.config_dir()
        self.assertFalse(old.exists())
        self.assertEqual((folder / 'state.json').read_text(encoding='utf-8'), 'new')
        self.assertEqual((folder / 'addon-backups' / 'v1' / 'a.toc').read_text(encoding='utf-8'), 'old')

    def test_the_old_folder_stays_when_its_files_cannot_be_copied(self):
        old, new = self.root / 'ForeverFlipSync', self.root / 'AuctionCodexSync'
        old.mkdir()
        (old / 'config.json').write_text('{}', encoding='utf-8')
        new.mkdir()
        with patch.object(helper.shutil, 'copy2', side_effect=OSError('locked')):
            helper.take_over_old_folder(old, new)
        self.assertTrue((old / 'config.json').is_file())

    def test_the_old_data_addon_is_removed_only_when_it_is_the_helpers(self):
        old = self.root / 'ForeverFlip_Shared'
        old.mkdir()
        (old / 'ForeverFlip_Shared.toc').write_text('', encoding='utf-8')
        (old / 'Mine.lua').write_text('', encoding='utf-8')
        helper.remove_old_shared(self.root)
        self.assertTrue(old.exists(), 'a file the helper did not write')
        (old / 'Mine.lua').unlink()
        (old / 'Data.lua').write_text('', encoding='utf-8')
        helper.remove_old_shared(self.root)
        self.assertFalse(old.exists())


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.reg = FakeRegistry()
        for p in (patch.object(autostart, 'winreg', self.reg), patch.object(autostart, 'available', return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        with self.reg.CreateKey(None, autostart.RUN_KEY) as key:
            self.reg.SetValueEx(key, 'ForeverFlipSync', 0, 1, 'old.exe --tray')

    def test_the_old_entry_counts_and_moves_when_written(self):
        self.assertEqual(autostart.current(), 'old.exe --tray')
        autostart.enable('new.exe --tray')
        self.assertEqual(self.reg.keys[autostart.RUN_KEY], {'AuctionCodexSync': 'new.exe --tray'})

    def test_turning_it_off_removes_the_old_entry_too(self):
        autostart.disable()
        self.assertFalse(autostart.enabled())

    def test_the_packaged_helper_moves_the_entry_even_when_it_already_points_here(self):
        with patch.object(autostart.sys, 'frozen', True, create=True), \
                patch.object(autostart, 'command', return_value='old.exe --tray'):
            self.assertTrue(autostart.refresh())
        self.assertEqual(self.reg.keys[autostart.RUN_KEY], {'AuctionCodexSync': 'old.exe --tray'})


if __name__ == '__main__':
    unittest.main()
