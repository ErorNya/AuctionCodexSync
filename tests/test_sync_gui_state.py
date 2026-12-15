"""Headless regressions for sharing transitions and the native window icon."""
__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import queue
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sync_gui


class GuiStateTests(unittest.TestCase):
    def test_moved_install_requires_selection_and_explicit_paths_are_never_replaced(self):
        old = 'Old/_forever_'
        new = pathlib.Path('New/_forever_')
        window = SimpleNamespace(args=SimpleNamespace(game=None), config={'game': old}, events=queue.Queue(),
                                 core=SimpleNamespace(find_game=Mock(side_effect=sync_gui.GameNotFound('Missing'))))
        with patch.object(sync_gui.threading, 'Thread') as thread, \
                patch.dict(sync_gui.os.environ, {'ACX_GAME': '', 'FF_GAME': ''}), \
                patch.object(sync_gui, 'moved_candidates', return_value=[new]) as candidates:
            thread.side_effect = lambda target, **kw: SimpleNamespace(start=target)
            sync_gui.SyncWindow.discover(window)
            kind, error = window.events.get_nowait()
            self.assertEqual(kind, 'setup')
            self.assertEqual(error.candidates, [new])
            self.assertEqual(window.config['game'], old)
            window.args.game = old
            sync_gui.SyncWindow.discover(window)
            self.assertEqual(window.events.get_nowait()[0], 'setup')
            candidates.assert_called_once_with(old)

    def test_existing_download_session_starts_uploading_after_account_arrives(self):
        session = SimpleNamespace(upload=False, last_seen={'save': (1, 1)}, retry_at=100,
                                  refresh_credentials=Mock(), sync=Mock(return_value=0))
        core = SimpleNamespace(saved_variable_files=Mock(return_value=['save']))
        window = SimpleNamespace(busy=False, game=pathlib.Path('game'), closing=False,
                                 share=Mock(get=Mock(return_value=True)), account=('user', 'helper'),
                                 status=Mock(), set_busy=Mock(), session=session, core=core,
                                 config={}, events=queue.Queue())
        with patch.object(sync_gui.threading, 'Thread') as thread:
            thread.side_effect = lambda target, **kw: SimpleNamespace(start=target)
            sync_gui.SyncWindow.start_sync(window)
        self.assertTrue(session.upload)
        self.assertEqual(session.last_seen, {}, 'unchanged saved scans must be reconsidered')
        self.assertEqual(session.retry_at, 0)
        session.refresh_credentials.assert_called_once()
        session.sync.assert_called_once()

    def test_signing_out_during_a_sync_does_not_break_it(self):
        window = SimpleNamespace(busy=False, game=pathlib.Path('game'), closing=False,
                                 share=Mock(get=Mock(return_value=False)), account=None,
                                 status=Mock(), set_busy=Mock(), config={}, events=queue.Queue(),
                                 core=SimpleNamespace(saved_variable_files=Mock(return_value=['save']),
                                                      community_status=Mock(return_value={})))
        window.session = SimpleNamespace(
            upload=False, state={}, sync=Mock(return_value=2),
            refresh_credentials=Mock(side_effect=lambda *a, **kw: setattr(window, 'session', None)))
        with patch.object(sync_gui.threading, 'Thread') as thread:
            thread.side_effect = lambda target, **kw: SimpleNamespace(start=target)
            sync_gui.SyncWindow.start_sync(window)
        self.assertEqual([window.events.get_nowait()[0] for _ in range(2)], ['community', 'synced'])

    def test_delayed_account_wakes_automatic_sync_even_with_unchanged_save(self):
        events = queue.Queue()
        events.put(('account', ('user', 'helper')))
        session = SimpleNamespace(upload=False, due=lambda: False)
        window = SimpleNamespace(events=events, account=None, refresh_share_state=Mock(),
                                 updating=False, closing=False, game=pathlib.Path('game'),
                                 next_update=float('inf'), next_check=0, busy=False,
                                 auto=Mock(get=Mock(return_value=True)),
                                 share=Mock(get=Mock(return_value=True)), session=session,
                                 start_sync=Mock(), root=Mock(), poll=Mock())
        sync_gui.SyncWindow.poll(window)
        window.start_sync.assert_called_once()

    def test_title_icon_uses_photos_without_ico_overriding_them(self):
        root, images = Mock(), Mock()
        photos = sync_gui.window_icons(root, images)
        self.assertTrue(photos)
        root.iconphoto.assert_called_once_with(True, *photos)
        root.iconbitmap.assert_not_called()


if __name__ == '__main__':
    unittest.main()
