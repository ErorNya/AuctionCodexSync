r"""Puts the Sync code and the addon's test helpers on the import path.

Several Sync tests run the addon's real Lua through the addon checkout's tests/test_addon.py.
The addon is looked for in ACX_ADDON, beside this repository (..\addon) and inside it
(addon\, where CI checks it out). Its tests folder goes last on the path, so a module name
both repositories use resolves to this one."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def find_addon():
    for place in (os.environ.get('ACX_ADDON'), ROOT.parent / 'addon', ROOT / 'addon'):
        if place and (pathlib.Path(place) / 'AuctionCodex' / 'AuctionCodex.toc').is_file():
            return pathlib.Path(place).resolve()
    raise ImportError(r'These tests need the Auction Codex addon checkout: clone it beside this '
                      r'repository as ..\addon, or set ACX_ADDON to its folder.')


ADDON = find_addon()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ADDON / 'tests') not in sys.path:
    sys.path.append(str(ADDON / 'tests'))
