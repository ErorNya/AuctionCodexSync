"""The public release has no site account; the maintainer's build has everything."""

__import__('_setup')  # this repository and the addon's test helpers on the path
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import edition


class EditionTests(unittest.TestCase):
    def test_source_is_full_unless_told_and_a_frozen_build_reads_its_bundled_word(self):
        self.assertEqual(edition.name({}), "full")
        self.assertEqual(edition.name({"FF_SYNC_EDITION": "public"}), "public")
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(sys, "_MEIPASS", folder, create=True):
                self.assertEqual(edition.name({"FF_SYNC_EDITION": "full"}), "public", "no file: public")
                (pathlib.Path(folder) / "edition.txt").write_text("full", encoding="ascii")
                self.assertEqual(edition.name({}), "full")


if __name__ == "__main__":
    unittest.main()
