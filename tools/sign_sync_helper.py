"""Sign a staged Sync executable, or check a build signed by a remote signing service."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

if __package__:
    from .build_sync_helper import check_runtime
else:
    from build_sync_helper import check_runtime

# DigiCert's public RFC 3161 endpoint takes a digest and returns a signed timestamp token.
TIMESTAMP = 'http://timestamp.digicert.com'
POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
CHECK = [POWERSHELL, '-NoProfile', '-NonInteractive', '-File', Path(__file__).with_name('check_authenticode.ps1')]


def thumbprint(value):
    if not re.fullmatch('[a-fA-F0-9]{40}', value):
        raise ValueError('Expected a 40-digit hexadecimal certificate thumbprint.')
    return value.upper()


def timestamp_url(value):
    if value == TIMESTAMP:
        return value
    url = urlsplit(value)
    if url.scheme != 'https' or not url.hostname or url.username is not None or any(c.isspace() for c in value):
        raise ValueError('The timestamp service needs an HTTPS URL without credentials.')
    return value


def find_sdk():
    root = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Windows Kits/10/bin'
    versions = sorted((p for p in root.glob('*') if re.fullmatch(r'\d+\.\d+\.\d+\.\d+', p.name)),
                      key=lambda p: tuple(map(int, p.name.split('.'))), reverse=True)
    for version in versions:
        for arch in ('x64', 'x86'):
            tool = version / arch / 'signtool.exe'
            if tool.is_file():
                return tool
    raise RuntimeError('Install the Windows SDK with SignTool.')


def run(command, failure):
    # Keep certificate subjects and provider details out of the release logs.
    # A parent pwsh process can put PowerShell 7 modules first in a Windows PowerShell process.
    env = dict(os.environ, PSModulePath=str(POWERSHELL.parent / 'Modules'))
    result = subprocess.run(command, capture_output=True, timeout=180, env=env,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(f'{failure} (exit {result.returncode})')


def sign_copy(exe, tool, pin, store, tsa):
    run([*CHECK, '-Store', store, '-Thumbprint', pin],
        'The specified certificate needs to be valid for code signing with an accessible private key')
    # /sha1 selects the certificate by thumbprint. /fd and /td specify the two digest algorithms.
    machine = ['/sm'] if store == 'LocalMachine' else []
    run([tool, 'sign', '/s', 'My', *machine, '/sha1', pin, '/fd', 'SHA256', '/tr', tsa, '/td', 'SHA256', exe],
        'SignTool could not sign and timestamp the helper')


def verify_signature(exe, tool, pin=None):
    expected = ['-Thumbprint', pin] if pin else []
    run([*CHECK, '-Executable', exe, *expected],
        'Expected a trusted embedded SHA-256 Authenticode signature with an RFC 3161 timestamp and matching signer')
    run([tool, 'verify', '/pa', '/all', '/tw', exe], 'SignTool could not validate the signature and timestamp')


def digest(path):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def process(exe, tool, *, verify_only=False, pin=None, store='CurrentUser', tsa=TIMESTAMP):
    if pin is not None:
        pin = thumbprint(pin)
    if not verify_only and not pin:
        raise ValueError('Select the signing certificate with --thumbprint or use --verify-only.')
    if exe.is_symlink() or not exe.is_file() or exe.name.lower() != 'auctioncodexsync.exe':
        raise ValueError('Expected the regular file AuctionCodexSync.exe.')
    exe = exe.resolve()

    def checked(path):
        before = digest(path)
        verify_signature(path, tool, pin)
        check_runtime(path)
        if digest(path) != before:
            raise RuntimeError('The executable changed during verification.')
        return before

    if verify_only:
        return checked(exe)

    original = digest(exe)
    with tempfile.TemporaryDirectory(prefix='acx-sign-', dir=exe.parent) as temp:
        staged = Path(temp) / exe.name
        shutil.copyfile(exe, staged)
        sign_copy(staged, tool, pin, store, timestamp_url(tsa))
        result = checked(staged)
        if digest(exe) != original:
            raise RuntimeError('The original executable was replaced during signing.')
        staged.replace(exe)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--verify-only', action='store_true', help='check an existing signed build without modifying it')
    parser.add_argument('--thumbprint', type=thumbprint, help='certificate thumbprint, optional for verification')
    parser.add_argument('--store', choices=('CurrentUser', 'LocalMachine'), default='CurrentUser')
    parser.add_argument('--timestamp-url', type=timestamp_url, default=TIMESTAMP)
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Run the signature check on Windows.')
    try:
        sha = process(args.exe, find_sdk(), verify_only=args.verify_only, pin=args.thumbprint,
                      store=args.store, tsa=args.timestamp_url)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Sync signature check failed. {error}\n')
    print('Verified Authenticode signature, timestamp and offline Sync runtime.')
    print(f'{sha}  {args.exe.name}')


if __name__ == '__main__':
    main()
