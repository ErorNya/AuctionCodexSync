"""Progress strip regressions without requiring a network or a real display."""

__import__('_setup')
import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import site_link
import sync_gui


class ProgressTests(unittest.TestCase):
    def test_stage_order_advances_from_upload_to_site_save(self):
        value = 0.0
        for stage in (
            'Uploading scans and journal entries…',
            'Downloading community scans…',
            'Downloading EU Normal-Alliance prices…',
            'Preparing EU Normal-Alliance prices…',
            'Downloading EU Normal-Alliance prices… 70%',
            'Downloading EU Normal-Alliance prices… 100%',
            'Checking EU Normal-Alliance prices…',
            'Saving prices…',
        ):
            newer = sync_gui.progress_fraction(stage, value)
            self.assertGreater(newer, value)
            value = newer
        self.assertGreater(value, 0.9)

    def test_known_length_reports_real_bytes_and_rejects_truncation(self):
        body = b'x' * (512 * 1024)
        response = io.BytesIO(body)
        response.headers = {'Content-Length': str(len(body))}
        percentages = []
        self.assertEqual(site_link._read_response(response, len(body), percentages.append), body)
        self.assertEqual(percentages, [25, 50, 75, 100])
        response.seek(0)
        response.headers = {'Content-Length': str(len(body) + 1)}
        with self.assertRaisesRegex(site_link.LinkError, 'Incomplete'):
            site_link._read_response(response, len(body) + 1, percentages.append)
        response.seek(0)
        response.headers = {}
        self.assertEqual(site_link._read_response(response, len(body), self.fail), body)

    def test_unknown_stage_does_not_move_a_completed_or_later_stage_backwards(self):
        self.assertEqual(sync_gui.progress_fraction('Contacting the site…', 0.92), 0.92)
        self.assertEqual(sync_gui.progress_fraction('', 1.0), 1.0)

    def test_update_progress_updates_text_and_fill_without_tk_widgets(self):
        text = Mock()
        window = SimpleNamespace(progress_text=text, progress_bar=None, progress_value=0.0,
                                 progress_message='Ready')
        window.update_progress_display = lambda: text.set(window.progress_message)
        sync_gui.SyncWindow.update_progress(window, 'Downloading community scans…')
        text.set.assert_called_once_with('Downloading community scans…')
        self.assertEqual(window.progress_value, 0.30)

    def test_finish_progress_resets_after_success_and_does_not_fill_on_failure(self):
        root = Mock()
        root.after.return_value = 'reset-job'
        text = Mock()
        window = SimpleNamespace(root=root, progress_text=text, progress_bar=None, progress_value=0.78,
                                 progress_message='Downloading…', closing=False, busy=False,
                                 helper_running=False, progress_reset_job=None,
                                 update_progress_display=Mock())
        window.reset_progress = lambda: sync_gui.SyncWindow.reset_progress(window)
        sync_gui.SyncWindow.finish_progress(window, True)
        self.assertEqual(window.progress_value, 1.0)
        self.assertEqual(window.progress_reset_job, 'reset-job')
        sync_gui.SyncWindow.reset_progress(window)
        self.assertEqual(window.progress_value, 0.0)
        sync_gui.SyncWindow.finish_progress(window, False)
        self.assertEqual(window.progress_value, 0.0)


if __name__ == '__main__':
    unittest.main()
