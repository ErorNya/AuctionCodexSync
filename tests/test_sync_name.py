"""Forever Flip Sync is the only name the helper has had in a release. Auction Codex was a local working
name that never shipped: the helper neither installs, reads nor migrates anything under it."""

__import__('_setup')

import contextlib
import io
import pathlib
import re
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import addon_update as au
import foreverflip_sync as helper
import single_instance

ROOT = pathlib.Path(__file__).resolve().parent.parent
OLD = re.compile(r'(?i)auction[ _-]*codex|\bACX[_ -]')


def release_zip(version, extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        zf.writestr('ForeverFlip/ForeverFlip.toc', f'## Version: {version}\nCore.lua\n')
        zf.writestr('ForeverFlip/Core.lua', '-- core')
        for name, text in (extra or {}).items():
            zf.writestr(name, text)
    return buffer.getvalue()


class NameTests(unittest.TestCase):
    def test_no_old_name_in_the_helpers_code(self):
        for path in sorted(ROOT.glob('*.py')):
            with self.subTest(path=path.name):
                # The GitHub repositories keep their deployed slugs.
                text = re.sub(r'ErorNya/AuctionCodex[\w-]*', '', path.read_text(encoding='utf-8'))
                self.assertIsNone(OLD.search(text))

    def test_a_release_with_any_other_folder_is_refused(self):
        au.check_package(release_zip('3.6.0'), '3.6.0')
        with self.assertRaises(au.UpdateError):
            au.check_package(release_zip('3.6.0', {'AuctionCodex/AuctionCodex.toc': '## Title: x\n'}), '3.6.0')

    def test_only_forever_flip_counts_as_installed_and_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = pathlib.Path(tmp)
            old = game / 'Interface/AddOns/AuctionCodex'
            old.mkdir(parents=True)
            (old / 'AuctionCodex.toc').write_text('## Version: 3.4.0\n', encoding='utf-8')
            saved = game / 'WTF/Account/A/SavedVariables'
            saved.mkdir(parents=True)
            (saved / 'AuctionCodex.lua').write_text('AuctionCodexData = {}\n', encoding='utf-8')
            self.assertIsNone(au.installed_version(game))
            self.assertEqual(helper.saved_variable_files(game), [])
            (saved / 'ForeverFlip.lua').write_text('ForeverFlipData = {}\n', encoding='utf-8')
            self.assertEqual(helper.saved_variable_files(game), [saved / 'ForeverFlip.lua'])

    def test_the_running_helper_is_found_under_the_released_name(self):
        self.assertEqual(single_instance.NAME, 'ForeverFlipSync')

    def test_command_help_uses_the_current_name(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exit_code:
            helper.arguments(['--help'])
        self.assertEqual(exit_code.exception.code, 0)
        with patch.object(helper, 'log') as log, tempfile.TemporaryDirectory() as tmp:
            release = dict(version='3.6.1', beta=False, page=f'https://github.com/{helper.ADDON_REPO}/releases')
            with patch.object(helper, 'check_addon', return_value=dict(release=release, development=False)):
                helper.addon_pass(pathlib.Path(tmp), {}, install=False)
        text = output.getvalue() + '\n'.join(call.args[0] for call in log.call_args_list)
        self.assertIn('Forever Flip Sync', text)
        self.assertIsNone(OLD.search(re.sub(r'https?://\S+', '', text)))


if __name__ == '__main__':
    unittest.main()
