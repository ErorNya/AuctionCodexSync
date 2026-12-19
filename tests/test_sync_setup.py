"""Exercise the two setup entry points without modifying the Windows profile."""

__import__('_setup')
import pathlib
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

import foreverflip_sync as helper
import installer
import sync_gui


class SetupTests(unittest.TestCase):
    def test_setup_stays_offline_and_never_opens_the_game_profile(self):
        with patch.object(sync_gui, 'launch_setup', return_value=0) as show, \
                patch.object(helper, 'config_dir', side_effect=AssertionError('profile opened')), \
                patch.object(helper.sys, 'frozen', True, create=True), \
                patch.object(helper.sys, 'executable', 'ForeverFlipSyncSetup.exe'), \
                patch.object(helper.sys, 'argv', ['ForeverFlipSyncSetup.exe']):
            self.assertEqual(helper.main(), 0)
            self.assertEqual(helper.main(['--setup']), 0)
            self.assertEqual(show.call_count, 2)
            self.assertEqual(helper.main(['--destination', 'unused']), 2)

    def make_dialog(self):
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        window.withdraw()
        self.addCleanup(window.destroy)
        return sync_gui.InstallDialog(window, standalone=True)

    def test_browse_and_install_use_the_selected_mode_and_custom_destination(self):
        dialog = self.make_dialog()
        self.assertEqual(dialog.mode.get(), 'full')
        with tempfile.TemporaryDirectory() as temp:
            chosen = pathlib.Path(temp) / 'Ціни на аукціоні'
            with patch.object(sync_gui.filedialog, 'askdirectory', return_value=str(chosen)):
                dialog.browse()
            dialog.inputs[1].invoke()
            self.assertEqual(dialog.path.get(), str(chosen))
            result = installer.InstallResult('portable', chosen, chosen / installer.EXE_NAME, None, None)
            with patch.object(installer, 'install', return_value=result) as install, \
                    patch.object(sync_gui.threading, 'Thread') as thread, patch.object(dialog.window, 'after'):
                dialog.submit.click()
                dialog.submit.click()
                thread.assert_called_once()
                thread.call_args.kwargs['target']()
                dialog.finish()
                install.assert_called_once_with('portable', chosen)
                self.assertIn(str(result.executable), dialog.note.cget('text'))
                self.assertEqual(dialog.cancel.text, 'Done')

    def test_setup_rejects_empty_destination_and_allows_retry_on_failure(self):
        dialog = self.make_dialog()
        with patch.object(sync_gui.threading, 'Thread') as thread, patch.object(dialog.window, 'after'), \
                patch.object(installer, 'install', side_effect=installer.InstallError('destination in use')):
            dialog.path.set('')
            dialog.submit.click()
            thread.assert_not_called()
            dialog.path.set(str(dialog.defaults['full']))
            dialog.submit.click()
            thread.call_args.kwargs['target']()
            dialog.finish()
            self.assertIn('destination in use', dialog.note.cget('text'))
            self.assertFalse(dialog.submit.disabled)
            self.assertFalse(dialog.running)
