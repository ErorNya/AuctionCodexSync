# Auction Codex Sync

The Windows helper that runs next to the game for the [Auction Codex](https://github.com/ErorNya/AuctionCodex)
addon, and the aggregator that builds the community price summaries. The game gives addons no network
access, so this program does the network part:

- **Upload.** Full auction house scans the addon kept are checked (complete, at most 7 days old, seal
  intact) and shared through a secret gist and an issue in the
  [data repository](https://github.com/ErorNya/AuctionCodex-Data). Needs a GitHub sign-in.
- **Download.** The community summaries of your realms are written into the `AuctionCodex_Shared` addon.
  No account needed.
- **Addon updates.** New Auction Codex releases are installed or announced; beta testers also get
  pre-releases.

Players download `AuctionCodexSync.exe` from the
[Auction Codex releases](https://github.com/ErorNya/AuctionCodex/releases). Sync and the addon share a
version number: the addon's release tags both repositories, and the addon's release workflow builds the
exe from this repository at the same tag.

## Files

| File | Role |
|---|---|
| `auctioncodex_sync.py` | Transfer engine, retry state and the command-line entry point |
| `sync_gui.py`, `smooth.py`, `tray.py` | The window, its drawing, the tray icon |
| `acxscan.py` | Formats: SavedVariables reader, FFR1 full scans, the seal, the checks, FF1 summaries, `Data.lua` |
| `game_location.py` | Finding and checking the WoW Forever installation |
| `addon_update.py`, `self_update.py` | Addon updates from GitHub releases; updating the helper itself |
| `github_login.py` | GitHub device-flow sign-in, token kept encrypted for the Windows user |
| `profiles.py`, `autostart.py`, `single_instance.py` | Several game copies, start with Windows, one running copy |
| `aggregate.py` | The aggregator, run by the data repository's workflow |
| `assets/` | The design system "Quiet Terminal 2.0": `theme/` tokens, `icons/` SVG, `app/` and `tray/` icons, `textures/`, `app-icon.ico` |
| `tools/build_sync_helper.py` | Builds `AuctionCodexSync.exe` with PyInstaller and self-tests the frozen build |

## Development

The tests run the addon's own Lua (through lupa) to check that what Python writes the addon reads, so
they need the addon checkout. Clone it beside this repository as `..\addon`, or set `ACX_ADDON` to its
folder.

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -p "test_*.py"
python -m pyflakes (Get-ChildItem *.py) tests tools
```

Running from source: `python auctioncodex_sync.py` (window), `--once`, `--download-only`, or
`--console --upload`. Building the exe:

```powershell
python -m pip install pyinstaller -r requirements-helper.txt
python tools/build_sync_helper.py --output dist
```

Settings read from the environment: `ACX_GITHUB_TOKEN`, `ACX_GAME`, `ACX_SYNC_THEME` (`dark` or
`light`). The `FF_*` names from before the rename still work.

Do not tag or release from here: `python tools/devflow.py release` in the addon writes the version into
`auctioncodex_sync.py`, commits and tags both repositories, and pushes this one first.
