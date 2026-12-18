"""Checks of shared scans that no other test pinned: a mostly unreadable scan, the uploader's own lots
in the summary, and what it takes for one scan to confirm another (lots in common, another uploader,
the cheap lots behind a price that differs)."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import tempfile
import time
import unittest

from test_sync import make_scan, market
from test_sync_pipeline import ArchiveHub

import aggregate
import ffscan


class ScanCheckTests(unittest.TestCase):
    def test_a_scan_mostly_unreadable_is_refused(self):
        now = int(time.time())
        scan = make_scan(now, market())
        scan.rows += [None] * (len(scan.rows) + 1)
        scan.seal = ffscan.compute_seal(scan)
        self.assertIn('unreadable', ffscan.check(scan, now))
        scan.rows = scan.rows[:2 * len(market())]
        scan.seal = ffscan.compute_seal(scan)
        self.assertIsNone(ffscan.check(scan, now))

    def test_the_uploaders_own_lots_are_not_in_the_summary(self):
        scan = make_scan(int(time.time()), market([(1, 5, 50)]))
        scan.rows[-1].own = True
        _, cheapest, units = ffscan.summarize(scan)['c:1']
        self.assertEqual((cheapest, units), (20, 30))


class ConfirmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = pathlib.Path(self.tmp.name)
        (self.data / 'registry').mkdir()
        (self.data / 'registry' / 'uploaders.json').write_text('{"trusted": [], "banned": []}')
        self.now = int(time.time())

    def tearDown(self):
        self.tmp.cleanup()

    def statuses(self, hub):
        aggregate.process(hub, self.data, self.now)
        return {e['issue']: e['status'] for e in aggregate.load_registry(self.data)}

    def test_a_scan_with_no_lots_in_common_confirms_nothing(self):
        hub = ArchiveHub()
        hub.add_upload(make_scan(self.now - 3000, market()), 'Alice', 1)
        other = [(item + 20, count, buyout) for item, count, buyout in market()]
        hub.add_upload(make_scan(self.now - 60, other), 'Bob', 2)
        self.assertEqual(self.statuses(hub), {1: 'pending', 2: 'pending'})

    def test_an_uploader_does_not_confirm_their_own_scan(self):
        hub = ArchiveHub()
        hub.add_upload(make_scan(self.now - 3000, market()), 'Alice', 1)
        hub.add_upload(make_scan(self.now - 60, market([(3, 5, 333)])), 'Alice', 2)
        self.assertEqual(self.statuses(hub), {1: 'pending', 2: 'pending'})


class AgreeingTests(unittest.TestCase):
    def test_a_price_that_differs_needs_its_cheap_lots_in_the_other_scan(self):
        now = int(time.time())
        cheap = [(1, 5, 100)] * 6
        scan = make_scan(now, cheap)
        dear = make_scan(now, [(1, 5, 500)] * 6)
        self.assertNotIn('c:1', aggregate.agreeing_items(scan, dear))
        backed = make_scan(now, cheap + [(1, 5, 500)] * 30)
        self.assertNotEqual(ffscan.summarize(backed)['c:1'][0], ffscan.summarize(scan)['c:1'][0])
        self.assertIn('c:1', aggregate.agreeing_items(scan, backed))


if __name__ == '__main__':
    unittest.main()
