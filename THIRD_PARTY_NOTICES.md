# Auction Codex Sync

Copyright (c) 2026 Auction Codex contributors

The original code, build scripts, tests and documentation of this version are distributed
under the **GNU General Public License version 3 only** (SPDX `GPL-3.0-only`).
Read [LICENSE](LICENSE) for the full terms, including the warranty disclaimer.
Copies of covered binaries must be distributed with corresponding source, or with
equivalent access to the matching source as specified by GNU GPL section 6.
The source repository is [AuctionCodexSync](https://github.com/ErorNya/AuctionCodexSync).
Use the source revision matching the binary, including its build and packaging scripts.

## Windows package

Run `AuctionCodexSync.exe --export-licenses <new-directory>` to extract the notices
for the installed build. See `RUNTIME.txt` in that directory for its dependency versions.
Bundled components retain their own copyright and license terms, including the Python
runtime and incorporated software, Tcl/Tk, Pillow and its bundled libraries, six,
and the PyInstaller bootloader with its distribution exception.

The Windows tray backend uses pystray, Copyright (C) 2016–2022 Moses Palmér, under the
GNU Lesser General Public License version 3 or later. See `pystray-LGPL.txt` and
`pystray-GPL.txt`. You may modify that library, replace it and reverse engineer the
combination to debug such modifications. To rebuild with a modified library, install
the build dependencies listed in `requirements-helper.txt`, install the modified
[pystray source](https://github.com/moses-palmer/pystray/tree/1907f8681d6d421517c63d94f425f9cdd74d0034) in that environment,
then run `python tools/build_sync_helper.py` from the matching Sync source tree.
Retain upstream notices and supply the corresponding library source when redistributing.

## Other rights

The license covers original project assets to the extent the contributors can license them.
See `assets/LICENSE-NOTES.md` for artwork provenance. Trademarks, third-party designs,
community scans, official game data and user files have separate rights. No rights in
accounts, private journals, credentials or other people's data are granted.
No trademark rights are granted. Do not present an unofficial build as an official release.
Descriptive references and uses permitted by law remain unaffected.
World of Warcraft belongs to Blizzard Entertainment. This project is independent.

## Earlier MIT material

Sync descends from the MIT-licensed `sync/` directory of the ForeverFlip and Auction Codex repository, including tag `v3.4.0` and commit `45f5182`. Rights already granted under MIT continue for the material
covered by those grants. Both historical copyright lines apply to their respective versions.

    MIT License

    Copyright (c) 2026 ForeverFlip contributors
    Copyright (c) 2026 Auction Codex contributors

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
