"""The design system in the window: the palette, the SVG icons, the Windows theme and the live switch."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import argparse
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import auctioncodex_sync as helper
import svgicon
import sync_gui
import theme


class PaletteTests(unittest.TestCase):
    def test_both_themes_carry_the_tokens_of_the_design(self):
        tokens = theme.load_tokens()
        for name in theme.NAMES:
            for key in ('bg', 'panel', 'panel-edge', 'text', 'muted', 'accent', 'accent-text', 'accent-soft',
                        'control-edge', 'success', 'warning', 'danger', 'focus', 'switch-fill', 'switch-off'):
                self.assertIn(key, tokens[name], f'{name}: {key}')
        self.assertEqual(tokens['dark']['bg'], '#414141')
        self.assertEqual(tokens['light']['panel'], '#f8f8f8')

    def test_the_palette_switches_and_reports_a_change_once(self):
        palette = theme.Palette()
        palette.use('dark')
        self.assertTrue(palette.dark)
        self.assertEqual(palette.panel, '#181818')
        self.assertEqual(palette.cut, 12.0)
        self.assertTrue(palette.use('light'))
        self.assertEqual((palette.name, palette.panel), ('light', '#f8f8f8'))
        self.assertFalse(palette.use('light'), 'already the theme')
        self.assertFalse(palette.use('sepia'), 'unknown')

    def test_the_environment_overrides_windows(self):
        with patch.dict('os.environ', {'ACX_SYNC_THEME': 'light'}):
            self.assertEqual(theme.system_theme(), 'light')
            self.assertEqual(theme.taskbar_theme(), 'light')
        with patch.dict('os.environ', {'ACX_SYNC_THEME': 'dark'}):
            self.assertEqual(theme.system_theme(), 'dark')

    def test_windows_light_mode_is_read_from_the_apps_value(self):
        class Key:
            def __enter__(self): return self
            def __exit__(self, *a): return False
        for value, expected in ((1, 'light'), (0, 'dark')):
            fake = type('Reg', (), {'HKEY_CURRENT_USER': 0, 'OpenKey': lambda *a: Key(),
                                    'QueryValueEx': lambda k, name: (value, 4)})
            with patch.dict('sys.modules', {'winreg': fake}), patch.dict('os.environ', {'ACX_SYNC_THEME': ''}):
                self.assertEqual(theme.system_theme(), expected)


@unittest.skipUnless(svgicon.available(), 'Pillow is not installed')
class IconTests(unittest.TestCase):
    def test_every_icon_of_both_themes_draws(self):
        folder = sync_gui.ASSETS/'icons'
        for mode in theme.NAMES:
            for path in sorted((folder/mode).glob('*.svg')):
                image = svgicon.render(mode, path.stem, 28)
                self.assertIsNotNone(image, f'{mode}/{path.name}')
                self.assertEqual(image.size, (28, 28))
                self.assertIsNotNone(image.getbbox(), f'{mode}/{path.name} is empty')

    def test_a_dot_and_a_colour_override(self):
        image = svgicon.render('dark', 'info', 48, '#ff0000')
        reds = [p for p in image.getdata() if p[3] > 200]
        self.assertTrue(reds and all(p[:3] == (255, 0, 0) for p in reds))

    def test_arcs_close_where_they_should(self):
        points = svgicon.path_points('M0 0a5 5 0 0 1 10 0')
        self.assertEqual(len(points), 1)
        self.assertAlmostEqual(points[0][-1][0], 10, places=3)
        self.assertAlmostEqual(points[0][-1][1], 0, places=3)
        self.assertLess(min(y for _x, y in points[0]), -4.9, 'it bulges upward like a half circle')

    def test_a_missing_icon_is_none(self):
        self.assertIsNone(svgicon.render('dark', 'nothing-here', 24))


class WindowThemeTests(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            self.root = tkinter.Tk()
        except Exception as error:  # no display
            self.skipTest(f'Tk is not available: {error}')
        self.root.withdraw()
        self.addCleanup(lambda: self.root.winfo_exists() and self.root.destroy())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(sync_gui.C.use, sync_gui.C.name)
        sync_gui.C.use('dark')
        args = argparse.Namespace(paused=True, download_only=False, upload=False, game=None, repo=None)
        with patch.object(sync_gui.SyncWindow, 'discover'), patch.object(sync_gui.SyncWindow, 'check_account'):
            self.window = sync_gui.SyncWindow(self.root, args, {}, pathlib.Path(self.tmp.name), helper)
        self.window.tray.show = lambda notice=None: True
        self.window.tray.hide = lambda: None
        self.window.set_busy(False)

    def test_a_windows_theme_change_rebuilds_the_window_without_losing_what_it_shows(self):
        w = self.window
        w.account_text.set('Signed in as Someone')
        w.picker.set('WoW Forever 1.60', 'D:\\Games\\WOW', '2 games')
        w.last_sync.set('12 community scans · checked 10:32')
        w.update_button.configure(text='Install update')
        w.sync_button.state(['!disabled'])
        w.share_button.state(['disabled'])
        old = w.bg
        with patch.object(theme, 'system_theme', return_value='light'):
            w.watch_theme()
        self.assertEqual(sync_gui.C.name, 'light')
        self.assertIsNot(w.bg, old)
        self.assertFalse(old.winfo_exists(), 'the old canvas and its widgets are gone')
        self.assertEqual(w.account_text.get(), 'Signed in as Someone')
        self.assertEqual((w.picker.text, w.picker.detail, w.picker.badge), ('WoW Forever 1.60', 'D:\\Games\\WOW', '2 games'))
        self.assertEqual(w.update_button.cget('text'), 'Install update')
        self.assertTrue(w.sync_button.instate(['!disabled']))
        self.assertTrue(w.share_button.instate(['disabled']))
        self.assertEqual(w.bg.cget('bg'), '#d0d0d0')
        # and back, with the same switch
        with patch.object(theme, 'system_theme', return_value='dark'):
            w.watch_theme()
        self.assertEqual(w.bg.cget('bg'), '#414141')
        self.assertEqual(w.account_text.get(), 'Signed in as Someone')

    def test_the_variables_of_the_old_widgets_leave_no_traces(self):
        w = self.window
        before = len(w.auto.trace_info())
        with patch.object(theme, 'system_theme', return_value='light'):
            w.watch_theme()
        self.assertEqual(len(w.auto.trace_info()), before)

    def test_the_switches_and_buttons_still_work_after_a_change(self):
        w = self.window
        with patch.object(theme, 'system_theme', return_value='light'):
            w.watch_theme()
        with patch.object(w.core, 'save_json'):
            before = w.auto.get()
            w.auto_button.toggle()
        self.assertNotEqual(w.auto.get(), before)
        called = []
        w.login_button.command = lambda: called.append(1)
        w.login_button.click()
        self.assertEqual(called, [1])

    def test_the_header_names_the_product_once_and_has_no_old_brand(self):
        w = self.window
        words = ' '.join(str(w.bg.itemcget(i, 'text')) for i in w.bg.find_withtag('header')
                         if w.bg.type(i) == 'text').replace(' ', '')
        self.assertNotIn('ForeverFlip', words)
        self.assertEqual(w.root.title(), 'Auction Codex Sync')

    def test_the_tray_icon_follows_the_status_and_the_taskbar(self):
        w = self.window
        seen = []
        w.tray.set_icon = lambda paths: seen.append(list(paths)[0].name)
        w.tone('error')
        with patch.object(theme, 'taskbar_theme', return_value='light'):
            w.refresh_tray_icon()
        self.assertEqual(seen[0].split('-')[1], 'error')
        self.assertEqual(seen[-1], 'light-error-64.png')


if __name__ == '__main__':
    unittest.main()
