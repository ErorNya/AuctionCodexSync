"""Which Sync this is. The public release (`public`) gets seven days of prices from the site with no account;
the maintainer's build (`full`) also links to a site account for hourly prices, plans, the journal and stock.

tools/build_sync_helper.py bundles edition.txt with the word; running from source is the full build unless
FF_SYNC_EDITION says otherwise. A frozen build without the file is public."""

import os
import pathlib
import sys


def name(environ=os.environ) -> str:
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        try:
            word = (pathlib.Path(bundled) / "edition.txt").read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            word = "public"
    else:
        word = environ.get("FF_SYNC_EDITION", "full")
    return "full" if word == "full" else "public"


FULL = name() == "full"
