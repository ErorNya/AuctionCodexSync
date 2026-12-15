"""The Sync helper: one copy at a time, retries that back off, fast reading, the Discord link."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import os
import pathlib
import unittest
from unittest.mock import patch

import acxscan
import auctioncodex_sync as helper
import single_instance
import sync_gui


class OneCopyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows only')
    def test_a_second_start_asks_the_first_to_show(self):
        name = f'AuctionCodexSync-test-{os.getpid()}'
        first = single_instance.Instance(name)
        second = single_instance.Instance(name)
        try:
            self.assertTrue(first.first)
            self.assertFalse(second.first)
            self.assertFalse(first.asked())
            second.ask_to_show()
            self.assertTrue(first.asked())
            self.assertFalse(first.asked(), 'once')
        finally:
            second.close()
            first.close()


class RetryTests(unittest.TestCase):
    def test_each_failure_waits_longer_and_success_starts_over(self):
        session = helper.SyncSession(pathlib.Path('game'), 'o/r', {}, pathlib.Path('state'), None, False)
        waits = []
        offline = patch.object(session, 'site_pass')
        offline.start()
        self.addCleanup(offline.stop)
        with patch.object(helper, 'run_once', side_effect=helper.SyncError('x')), \
                patch.object(helper, 'save_json'), patch.object(helper.time, 'monotonic', return_value=0.0):
            for _ in range(7):
                with self.assertRaises(helper.SyncError):
                    session.sync(force=True)
                waits.append(session.retry_at)
        self.assertEqual(waits, [30, 60, 120, 240, 480, 900, 900])
        with patch.object(helper, 'run_once', return_value=0), patch.object(helper, 'save_json'):
            session.sync(force=True)
        self.assertEqual((session.failures, session.retry_at), (0, 0))


class ReadingTests(unittest.TestCase):
    def test_strings_keep_every_escape(self):
        for lua, text in ((r'"a\nb"', 'a\nb'), (r'"a\\n"', 'a\\n'), (r'"say \"hi\""', 'say "hi"'),
                          (r'"end\\"', 'end\\'), (r"'it\'s\t'", "it's\t"), (r'"\65\n"', 'A\n')):
            self.assertEqual(acxscan.lua_assignment('X = ' + lua, 'X'), text, lua)

    def test_houses_are_found_across_pieces(self):
        data = b''.join(b'["R%d-Alliance"] = {\n},\n' % i for i in range(50))
        self.assertEqual(len(helper.scope_keys(data, piece=40)), 50)


class DiscordTests(unittest.TestCase):
    def test_the_link_opens_the_community(self):
        with patch.object(sync_gui.webbrowser, 'open') as opened:
            sync_gui.SyncWindow.open_discord(None)
        opened.assert_called_once_with('https://discord.gg/6MqMFwWHwx')


if __name__ == '__main__':
    unittest.main()
