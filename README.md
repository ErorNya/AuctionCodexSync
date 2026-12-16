# Auction Codex Sync

[GNU GPL version 3 only](LICENSE) · [Earlier MIT and third-party terms](THIRD_PARTY_NOTICES.md)

**Testing 0xADb with Auction Codex 0x36b** (both 3.6.0-beta.1). Close the game and exit
Sync from the tray. Back up the addon folders, saved variables and Sync profile before
replacing the executable. Use only one copy of Sync. Check the selected game folder,
update channel and sharing choices before the first sync. Start the game afresh and
confirm 0x36b with `/acx diag`. To test the private journal, link a test account and
verify that two passes over the same save show the same totals.

The Windows helper that runs next to the game for the [Auction Codex](https://github.com/ErorNya/AuctionCodex)
addon, and the aggregator that builds the community price summaries. The game gives addons no network
access, so this program does the network part:

- **Upload.** Full auction house scans the addon kept are checked (complete, at most 7 days old, seal
  intact) and shared through a secret gist and an issue in the
  [data repository](https://github.com/ErorNya/AuctionCodex-Data). Needs a GitHub sign-in.
- **Download.** The community summaries of your realms are written into the `AuctionCodex_Shared` addon.
  No account needed.
- **Linked site account.** Enter Sync's device code on the site to receive plans and official
  price packs, and upload your private journal. Overlapping packs keep the latest scan and its
  matching hourly sales for each house, including the neutral house.
  Journal entries use their recorded auction house. A missing house can be inferred only when
  the character's saved journal names one supported house and no others. Ambiguous mail and
  entries from unsupported realms stay local. Identical sales in one second receive separate
  occurrence numbers within their market, so retries preserve the weekly totals. After upgrading,
  Sync replays each previously synced file once to recover duplicates still in the addon's last
  500 entries per character. Older history and previously inferred houses cannot be reconstructed.
  Linking a different account or site sends it the available journal and, if enabled there, the
  current listings. Renewing a token for the same account preserves the upload checkpoints.
  Sync records a local fingerprint of the destination in its state file.
  A GitHub outage leaves site downloads and private uploads available. Signing out clears
  site plans in every configured installation that Sync can reach. Use `/reload` afterwards.
  If Sync cannot reach the site during sign-out, revoke the device on the site when back online.
- **Optional listing alerts.** Enable tracking in the site's profile. After logout or `/reload`,
  Sync reads the saved buyouts and posts a separate snapshot per character and house to
  `/api/sync/listings`. The site receives a pseudonymous character number, house, revision, time,
  completeness flag, auction IDs, numeric variants, unit prices, quantities and expiry times.
  A complete empty snapshot clears the house for that character. An incomplete one updates observed
  rows and explicitly removes confirmed cancelled or sold IDs. Unseen rows stay until expiry or a full refresh.
  Sync retries unacknowledged snapshots independently of the journal. Turning tracking off
  removes active rows on the site. Re-enabling it refreshes saved listings once, even if Sync was
  offline for both changes and the game file is unchanged. Private listings, character names, Auctionator prices and
  TSM data never enter the community repository.
- **Addon updates.** New Auction Codex releases are installed or announced; beta testers also get
  pre-releases.

If a saved installation moves, the game picker offers detected clients of the same type.
Choose the new folder before syncing. Sync never switches from Forever to Retail on its own.
An explicit command-line or environment path takes priority and is never replaced automatically.

Players download `AuctionCodexSync.exe` from the
[Auction Codex releases](https://github.com/ErorNya/AuctionCodex/releases). Sync and the addon share a
version number: the addon's release tags both repositories, and the addon's release workflow builds the
exe from this repository at the same tag.

## Files

| File | Role |
|---|---|
| `auctioncodex_sync.py` | Transfer engine, retry state and the command-line entry point |
| `site_link.py` | Device linking, official packs, plans, journal and private listing snapshots |
| `sync_gui.py`, `smooth.py`, `tray.py` | The window, its drawing, the tray icon |
| `acxscan.py` | Formats: SavedVariables reader, FFR1 full scans, the seal, the checks, FF1 summaries, `Data.lua` |
| `game_location.py` | Finding and checking the WoW Forever installation |
| `addon_update.py`, `self_update.py` | Addon updates from GitHub releases; updating the helper itself |
| `github_login.py` | GitHub device-flow sign-in, token kept encrypted for the Windows user |
| `profiles.py`, `autostart.py`, `single_instance.py` | Several game copies, start with Windows, one running copy |
| `aggregate.py` | The aggregator, run by the data repository's workflow |
| `assets/` | The design system "Quiet Terminal 2.0": `theme/` tokens, `icons/` SVG, `app/` and `tray/` icons, `textures/`, `app-icon.ico` |
| `tools/build_sync_helper.py` | Builds `AuctionCodexSync.exe` with PyInstaller and self-tests the frozen build |
| `tools/sign_sync_helper.py` | Signs a copy or verifies a remotely signed release on Windows |

## Development

The tests run the addon's own Lua (through lupa) to check that what Python writes the addon reads, so
they need the addon checkout. Clone it beside this repository as `..\addon`, or set `ACX_ADDON` to its
folder.

```powershell
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -p "test_*.py"
python -m pyflakes (Get-ChildItem *.py) tests tools
```

Run `python auctioncodex_sync.py` for the window. Use `--once` for one pass or `--console --upload`
for continuous sharing. For a single pass without uploading scans, private journal entries or listings,
run `python auctioncodex_sync.py --once --download-only`. A linked account still receives prices
and plans. The flag applies only to this run and preserves the saved sharing preference.
Turning off community scan sharing alone still allows a linked account to sync its journal
and any opted-in listings. A one-off pass returns a nonzero exit code when either exchange
fails. Sync keeps any successful downloads so the next pass can resume.

For a paired CI run, dispatch the Sync CI workflow on the candidate branch with the
`addon_ref` input set to the matching addon commit SHA. Leaving it blank tests against
the default addon branch. CI builds a test executable without signing or publishing it.

Build the Windows executable with the following commands. The Windows test suite and the build
use the same versions of Pillow and pystray. Windows CI also builds the executable and runs its
offline self-test before the release workflow signs a separate build from the approved tag.

```powershell
python -m pip install -r requirements-helper.txt
python tools/build_sync_helper.py --output dist
```

The build checks the Windows version resource, bundled licenses and offline self-test.
In Windows Explorer, open Properties and select Details to see the release version
and Sync name under Product version. A beta also carries the Windows prerelease flag.

Settings read from the environment: `ACX_GITHUB_TOKEN`, `ACX_GAME`, `ACX_SYNC_THEME` (`dark` or
`light`). The `FF_*` names from before the rename still work.

Do not tag or release from here: `python tools/devflow.py release` in the addon writes the version into
`auctioncodex_sync.py`, commits and tags both repositories, and pushes this one first.

## License and source

The original code in this version uses [GPL version 3 only](LICENSE).
Redistributors must preserve notices and provide the corresponding source under the GPL.
Clearly identify modifications and their dates. Submit code only when you can license it on
these terms. Third-party components retain the permissions described in
[the notices](THIRD_PARTY_NOTICES.md). No trademark license or endorsement is implied.

The Windows package includes dependency licenses. To read them, choose a new directory
under an existing writable parent. No account, game installation or network is needed.

```powershell
.\AuctionCodexSync.exe --export-licenses .\Sync-Licenses
```

Source checkouts export the project notices and the checked-in license texts.
The packaged program also includes the terms from the exact installed dependencies.
For a release, use the matching source archive and the instructions above to rebuild.
The GPL for code does not change rights to community scans, private journals or game data.

## Windows signing

The build script creates an unsigned local test build. For a public Windows signature you need
the Windows SDK with SignTool and a trusted code signing certificate with a private key in
the Windows personal certificate store. The signing tool uses the selected certificate in
place. Keep the key with its provider or hardware token.

From the Sync checkout, set `$thumbprint` to the 40 hexadecimal digits of your certificate
and run the following command on the release build before copying it to any other location.

```powershell
python tools/sign_sync_helper.py --exe dist/AuctionCodexSync.exe --thumbprint $thumbprint
```

The default store is `CurrentUser\My`. Use `--store LocalMachine` for `LocalMachine\My`.
The thumbprint selects the certificate. SignTool uses SHA-256 for the file and timestamp.
The default DigiCert RFC 3161 endpoint receives a digest over HTTP and returns a signed
timestamp. To use your signing provider's HTTPS endpoint, pass `--timestamp-url` with that URL.
Signing takes place on a temporary copy. Verification and the offline runtime test must both
succeed before the new file replaces the original.

For a build signed by a remote service, verify the result on Windows before uploading it.

```powershell
python tools/sign_sync_helper.py --exe dist/AuctionCodexSync.exe --verify-only
```

This checks Windows trust, an embedded SHA-256 signature, an RFC 3161 timestamp and the
frozen helper runtime, then prints the SHA-256 of the final file. Use `--thumbprint` to
require a particular signer when its certificate is fixed. With rotating certificates,
restrict the signing service to the intended publisher profile. On failure, stop the release.
Copy the verified bytes for the legacy helper filename and regenerate any local checksums.
