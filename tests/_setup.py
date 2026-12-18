r"""Puts the Sync code and the addon's test helpers on the import path.

Several Sync tests run the addon's real Lua through the addon checkout's tests/test_addon.py.
The addon is looked for in FF_ADDON, beside this repository (..\addon) and inside it
(addon\, where CI checks it out). Its tests folder goes last on the path, so a module name
both repositories use resolves to this one."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def find_addon():
    for place in (os.environ.get('FF_ADDON'), ROOT.parent / 'addon', ROOT / 'addon'):
        if place and (pathlib.Path(place) / 'ForeverFlip' / 'ForeverFlip.toc').is_file():
            return pathlib.Path(place).resolve()
    raise ImportError(r'These tests need the Forever Flip addon checkout: clone it beside this '
                      r'repository as ..\addon, or set FF_ADDON to its folder.')


ADDON = find_addon()
# The addon's release tools read the version names from Sync (its tools/version_names.py): they read
# them from this checkout, wherever the addon sits.
os.environ['FF_SYNC'] = str(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ADDON / 'tests') not in sys.path:
    sys.path.append(str(ADDON / 'tests'))

# Sync keeps files under %APPDATA%\ForeverFlipSync (config.json, houses.json): the tests get a
# folder of their own, so a run never writes into the player's real settings.
import atexit
import shutil
import tempfile

_APPDATA = tempfile.mkdtemp(prefix='ffsync-tests-')
os.environ['APPDATA'] = _APPDATA
atexit.register(shutil.rmtree, _APPDATA, True)

# The maintainer's machine sets FF_WEBSITE_CONTROLS=1 (sync_gui.website_controls): the tests check
# the window players get, so the switch is off for them.
os.environ.pop('FF_WEBSITE_CONTROLS', None)

# A Sync the player has running holds the single-instance lock: the tests take a lock of their own
# name, so the console passes they run are never refused as a second copy.
import single_instance  # noqa: E402

_Instance = single_instance.Instance


class _TestInstance(_Instance):
    def __init__(self, name=single_instance.NAME + 'Tests'):
        super().__init__(name)


single_instance.Instance = _TestInstance
