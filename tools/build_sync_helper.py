"""Build the Windows Sync helper and verify its actual frozen TLS/Tk runtime."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def check_runtime(executable):
    with tempfile.TemporaryDirectory(prefix='acx-helper-check-') as folder:
        report = pathlib.Path(folder)/'runtime.json'
        subprocess.run([str(executable), '--self-test', '--self-test-report', str(report)],
                       check=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
        result = json.loads(report.read_text(encoding='utf-8'))
        if not all(result.get(field) is True for field in ('ok', 'tls_verified', 'gui_checked', 'tray')):
            raise RuntimeError(f'Packaged helper runtime failed: {result}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=pathlib.Path, default=ROOT/'dist')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Build the Windows helper on Windows')
    output = args.output.resolve()
    work = output/'helper-build'
    work.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
               '--name', 'AuctionCodexSync', '--paths', str(ROOT), '--distpath', str(output),
               '--workpath', str(work), '--specpath', str(work),
               # the window's images (the Auction Codex Sync asset kit) and the executable's icon
               '--add-data', f'{ROOT/"assets"}{os.pathsep}assets',
               '--icon', str(ROOT/'assets/app-icon.ico'),
               # the tray icon (sync/tray.py): pystray picks its Windows backend at run time
               '--hidden-import', 'pystray._win32']
    # Some Python distributions load this public rejection policy in SSLContext.__new__.
    # Bundle it unchanged next to frozen ssl.py; omitting it breaks even context creation.
    # Standard Python distributions do not require this additional resource.
    policy = pathlib.Path(ssl.__file__).with_name('codex-rejected-cas.pem')
    if policy.is_file():
        command += ['--add-data', f'{policy}{os.pathsep}.']
    command.append(str(ROOT/'auctioncodex_sync.py'))
    subprocess.run(command, cwd=ROOT, check=True)
    executable = output/'AuctionCodexSync.exe'
    check_runtime(executable)
    print(f'Built {executable}; frozen TLS verification, Tk runtime and tray icon support passed.')


if __name__ == '__main__':
    main()
