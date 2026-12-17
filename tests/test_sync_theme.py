"""The design system in the window: the palette, the SVG icons, the Windows theme and the live switch."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import argparse
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import foreverflip_sync as helper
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
        with patch.dict('os.environ', {'FF_SYNC_THEME': 'light'}):
            self.assertEqual(theme.system_theme(), 'light')
            self.assertEqual(theme.taskbar_theme(), 'light')
        with patch.dict('os.environ', {'FF_SYNC_THEME': 'dark'}):
            self.assertEqual(theme.system_theme(), 'dark')

    def test_windows_light_mode_is_read_from_the_apps_value(self):
        class Key:
            def __enter__(self): return self
            def __exit__(self, *a): return False
        for value, expected in ((1, 'light'), (0, 'dark')):
            fake = type('Reg', (), {'HKEY_CURRENT_USER': 0, 'OpenKey': lambda *a: Key(),
                                    'QueryValueEx': lambda k, name: (value, 4)})
            with patch.dict('sys.modules', {'winreg': fake}), patch.dict('os.environ', {'FF_SYNC_THEME': ''}):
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
        with patch.object(sync_gui.SyncWindow, 'discover'), patch.object(sync_gui.SyncWindow, 'check_account'), \
                patch.object(sync_gui.autostart, 'enabled', return_value=False):
            self.window = sync_gui.SyncWindow(self.root, args, {}, pathlib.Path(self.tmp.name), helper)
        self.window.tray.show = lambda notice=None: True
        self.window.tray.hide = lambda: None
        self.window.set_busy(False)

    def test_house_joins_website_snapshots_and_github_scans_without_losing_neutral(self):
        state = {'site': {'price_times': {'EU Hardcore-Alliance': 3000, 'EU Hardcore-Neutral': 4000},
                          'price_counts': {'EU Hardcore-Alliance': 29057, 'EU Hardcore-Neutral': 6256}},
                 'exchange': {'scopes': {'EU Normal (HC)-Alliance': {'scans': 3, 'own': 1},
                                         'EU Normal (HC)-Neutral': {}}}}
        report = helper.community_report(state)
        rows = sync_gui.market_rows(report, True)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ['EU Hardcore (Alliance)', '29,057 prices', helper._when(3000), '3 scans'])
        self.assertEqual(rows[1], ['EU Hardcore (Neutral)', '6,256 prices', helper._when(4000), 'Nothing published yet'])
        self.assertTrue(all(row[1].startswith('Saved') for row in sync_gui.market_rows(report, False)))
        state['site']['pack_locked'] = True
        rows = sync_gui.market_rows(helper.community_report(state), True)
        self.assertEqual(rows[0][1:], ['Unavailable', '', '3 scans'])
        self.assertEqual(sync_gui.status_tone(rows[0][1]), 'danger')

    def test_source_labels_survive_small_width_and_theme_rebuild(self):
        w = self.window
        w.show_community({'site': {'price_times': {'EU Normal-Neutral': 2000},
                                   'price_counts': {'EU Normal-Neutral': 1000}},
                          'exchange': {'scopes': {'EU Normal-Neutral': {'scans': 2}}, 'shared_at': 2500},
                          'results': {'scope@1': {'outcome': 'refused'}}})

        def labels(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == 'Label':
                    yield child.cget('text')
                yield from labels(child)

        with patch.object(sync_gui.site_link, 'load_token', return_value='token'):
            w.refresh_site_state()
            w.layout()
            wide = list(labels(w.exchange))
            self.assertIn('Website · Hourly prices', wide)
            self.assertIn('GitHub · Community scans', wide)
            self.assertIn('1 refused', wide)
            self.assertEqual(wide.count('EU Normal (Neutral)'), 1)
            self.assertEqual(len({button.winfo_reqwidth() for button in
                                  (w.sync_button, w.update_button, w.prices_button, w.site_button, w.login_button)}), 1)
            w.classic_button.toggle()
            w.layout()
            self.assertEqual(list(labels(w.exchange)), wide)
            self.assertEqual(len({button.winfo_reqwidth() for button in
                                  (w.sync_button, w.update_button, w.prices_button, w.site_button, w.login_button)}), 1)
            w.classic_button.toggle()
            w.apply_theme('light')
        w.exchange.fit(w.s(320))
        narrow = list(labels(w.exchange))
        self.assertEqual(narrow[0:2], ['EU Normal (Neutral)', 'Website'])
        self.assertIn('1,000 prices', narrow[2])
        self.assertEqual(narrow[3:5], ['GitHub', '2 scans'])
        w.refresh_site_state()
        w.layout()
        self.assertIn('Saved · 1,000 prices', list(labels(w.exchange)))

    def test_classic_is_opt_in_and_switches_live_during_sign_in_or_sync(self):
        w = self.window
        self.assertFalse(w.classic.get())
        w.config.update(automatic=False, upload=True)
        original = dict(w.config)
        w.share.set(True)
        w.session = session = object()
        w.picker.set('WoW Forever', 'Game folder', '2 games')
        w.site_running = w.login_running = True
        w.login_button.configure(text='Cancel')
        w.site_code.set('AAA-BBB')
        w.code_text.set('TEST-CODE')
        w.set_busy(True)
        w.toggle_log()
        w.flush_log(['Sample entry'])
        old_menu = w.game_menu
        before = len(w.classic.trace_info())
        with patch.object(theme, 'system_theme', return_value='light'):
            for name in ('classic', 'light'):
                w.classic_button.toggle()
                self.assertEqual(sync_gui.C.name, name)
                self.assertFalse(old_menu.winfo_exists())
                self.assertEqual(len(w.classic.trace_info()), before)
                self.assertEqual(json.loads((w.folder / 'config.json').read_text(encoding='utf-8')),
                                 dict(original, classic_ui=name == 'classic'))
                self.assertIs(w.session, session)
                self.assertTrue(w.busy and w.sync_button.disabled and w.share.get())
                self.assertFalse(w.auto.get())
                self.assertEqual(w.picker.detail, 'Game folder')
                self.assertEqual(w.site_button.text, 'Cancel')
                self.assertEqual(w.login_button.text, 'Cancel')
                self.assertTrue(w.site_code_box.winfo_manager() and w.code_box.winfo_manager())
                self.assertEqual((w.site_code.get(), w.code_text.get()), ('AAA-BBB', 'TEST-CODE'))
                self.assertIn('Sample entry', w.output.get('1.0', 'end'))
                self.assertTrue(w.log_open)
                canvas = w.bg
                w.watch_theme()
                self.assertIs(w.bg, canvas)

    def test_saved_classic_appearance_applies_at_startup_and_wraps_status(self):
        root = sync_gui.tk.Toplevel(self.root)
        root.withdraw()
        with patch.object(sync_gui.autostart, 'enabled', return_value=False), \
                patch.object(sync_gui.SyncWindow, 'discover'), patch.object(sync_gui.SyncWindow, 'check_account'):
            w = sync_gui.SyncWindow(root, self.window.args, {'classic_ui': True}, self.window.folder, helper)
        self.assertTrue(w.classic.get() and sync_gui.C.classic)
        self.assertIsInstance(w.discord, sync_gui.DiscordBanner)
        message = 'Waiting for website authentication. ' * 6
        w.status.set(message)
        w.draw_header(w.s(380))
        statuses = [i for i in w.bg.find_withtag('header') if w.bg.type(i) == 'text'
                    and w.bg.itemcget(i, 'text') == message]
        self.assertEqual(len(statuses), 1)
        x1, y1, x2, y2 = w.bg.bbox(statuses[0])
        self.assertTrue(0 < x1 < x2 < w.s(380))
        self.assertTrue(w.s(65) < y1 < y2 < w.header_bottom)

    def test_failed_appearance_save_keeps_the_current_mode_and_settings(self):
        w = self.window
        canvas, before = w.bg, dict(w.config)
        with patch.object(w.core, 'save_json', side_effect=OSError('read only')):
            w.classic_button.toggle()
        self.assertEqual(w.config, before)
        self.assertFalse(w.classic.get())
        self.assertIs(w.bg, canvas)
        self.assertEqual(w.tone_name, 'warn')
        self.assertIn('read only', w.status.get())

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
        self.assertNotIn('AUCTIONCODEX', words.upper())
        self.assertEqual(len(w.bg.find_withtag('coin')), 1)
        self.assertEqual(len(w.bg.find_withtag('wordmark')) + words.upper().count('FOREVERFLIP'), 1)
        self.assertEqual(w.root.title(), 'Forever Flip Sync')

    def test_header_is_readable_without_the_wordmark_asset(self):
        w = self.window
        with patch.object(w.img, 'wordmark', return_value=None):
            w.draw_header(w.s(380))
        words = ''.join(w.bg.itemcget(i, 'text') for i in w.bg.find_withtag('header') if w.bg.type(i) == 'text')
        self.assertIn('FOREVERFLIP', words)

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
