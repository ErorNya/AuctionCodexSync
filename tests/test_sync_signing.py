"""Signing is isolated from the build. No test creates a certificate or contacts a timestamp server."""

__import__('_setup')
import hashlib
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools import sign_sync_helper as sign

PIN = 'AB' * 20


class SigningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.exe = pathlib.Path(temp.name) / 'AuctionCodexSync.exe'
        self.exe.write_bytes(b'local build')
        self.tool = pathlib.Path('sdk') / 'signtool.exe'

    def test_strict_certificate_and_timestamp_arguments(self):
        self.assertEqual(sign.thumbprint(PIN.lower()), PIN)
        self.assertEqual(sign.timestamp_url(sign.TIMESTAMP), sign.TIMESTAMP)
        for value in ('', '1' * 39, 'a' * 41, 'z' * 40, '1' * 40 + ' /a'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sign.thumbprint(value)
        for url in ('http://example.test', 'https://', 'https://user:password@example.test', 'file:///local'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sign.timestamp_url(url)

    def test_sdk_uses_latest_available_tool_by_numeric_version(self):
        root = self.exe.parent / 'Windows Kits/10/bin'
        for version in ('10.0.900.0', '10.0.1000.0', 'old'):
            tool = root / version / 'x64/signtool.exe'
            tool.parent.mkdir(parents=True)
            tool.touch()
        with patch.dict(os.environ, {'ProgramFiles(x86)': str(self.exe.parent)}):
            self.assertEqual(sign.find_sdk(), root / '10.0.1000.0/x64/signtool.exe')

    def test_windows_powershell_uses_its_own_modules_and_a_warning_stops_the_release(self):
        with patch.object(sign.subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
                patch.object(sign.subprocess, 'run') as command, \
                patch.dict(os.environ, {'PSModulePath': 'PowerShell 7 modules'}):
            command.return_value.returncode = 2
            with self.assertRaises(RuntimeError):
                sign.run(sign.CHECK, 'check failed')
            self.assertEqual(command.call_args.kwargs['env']['PSModulePath'], str(sign.POWERSHELL.parent / 'Modules'))

    def test_local_signing_requires_a_selected_certificate(self):
        with patch.object(sign, 'run') as command, self.assertRaises(ValueError):
            sign.process(self.exe, self.tool)
        command.assert_not_called()

    def test_selects_one_machine_certificate_and_requires_strong_digests(self):
        with patch.object(sign, 'run') as run:
            sign.sign_copy(self.exe, self.tool, PIN, 'LocalMachine', 'https://time.example.test')
        probe, signing = run.call_args_list
        self.assertIn(PIN, probe.args[0])
        self.assertIn('LocalMachine', probe.args[0])
        args = signing.args[0]
        self.assertIn('/sm', args)
        self.assertNotIn('/a', args)
        for option, expected in (('/fd', 'SHA256'), ('/td', 'SHA256'), ('/sha1', PIN),
                                 ('/tr', 'https://time.example.test'), ('/s', 'My')):
            self.assertEqual(args[args.index(option) + 1], expected)

    def test_verify_only_checks_windows_trust_and_timestamp_before_runtime(self):
        # Model a Windows runner's short temp alias with a portable noncanonical path.
        self.exe = self.exe.parent / '..' / self.exe.parent.name / self.exe.name
        with patch.object(sign, 'run') as run, patch.object(sign, 'check_runtime') as runtime, \
                patch.object(sign, 'sign_copy') as signing:
            digest = sign.process(self.exe, self.tool, verify_only=True, pin=PIN)
        signing.assert_not_called()
        first, second = run.call_args_list
        self.assertIn(PIN, first.args[0])
        for arg in ('verify', '/pa', '/all', '/tw'):
            self.assertIn(arg, second.args[0])
        runtime.assert_called_once_with(self.exe.resolve())
        self.assertEqual(digest, hashlib.sha256(b'local build').hexdigest())

    def test_no_execution_after_certificate_or_signature_failure(self):
        for errors in ([RuntimeError('invalid signature')], [None, RuntimeError('untrusted')]):
            with self.subTest(errors=errors), patch.object(sign, 'run', side_effect=errors), \
                    patch.object(sign, 'check_runtime') as runtime, self.assertRaises(RuntimeError):
                sign.process(self.exe, self.tool, verify_only=True)
            runtime.assert_not_called()

    def test_failures_preserve_original_and_clean_up_staged_copy(self):
        for failing in ('sign_copy', 'verify_signature', 'check_runtime'):
            with self.subTest(failing=failing), patch.object(sign, 'sign_copy') as signing, \
                    patch.object(sign, 'verify_signature') as verify, patch.object(sign, 'check_runtime') as runtime:
                def modify(path, *args):
                    self.assertNotEqual(path, self.exe)
                    path.write_bytes(b'modified work file')
                    if failing == 'sign_copy':
                        raise RuntimeError(failing)
                signing.side_effect = modify
                if failing == 'verify_signature':
                    verify.side_effect = RuntimeError(failing)
                if failing == 'check_runtime':
                    runtime.side_effect = RuntimeError(failing)
                with self.assertRaisesRegex(RuntimeError, failing):
                    sign.process(self.exe, self.tool, pin=PIN)
                self.assertEqual(self.exe.read_bytes(), b'local build')
                self.assertEqual(list(self.exe.parent.iterdir()), [self.exe])

    def test_only_the_validated_copy_is_installed(self):
        with patch.object(sign, 'sign_copy') as signing, patch.object(sign, 'verify_signature') as verify, \
                patch.object(sign, 'check_runtime') as runtime:
            signing.side_effect = lambda path, *args: path.write_bytes(b'new build')
            digest = sign.process(self.exe, self.tool, pin=PIN)
            staged = signing.call_args.args[0]
            verify.assert_called_once_with(staged, self.tool, PIN)
            runtime.assert_called_once_with(staged)
        self.assertFalse(staged.exists())
        self.assertEqual(self.exe.read_bytes(), b'new build')
        self.assertEqual(digest, hashlib.sha256(b'new build').hexdigest())

    def test_changed_binary_during_check_cannot_replace_the_original(self):
        with patch.object(sign, 'sign_copy'), patch.object(sign, 'verify_signature'), \
                patch.object(sign, 'check_runtime', side_effect=lambda path: path.write_bytes(b'changed')), \
                self.assertRaises(RuntimeError):
            sign.process(self.exe, self.tool, pin=PIN)
        self.assertEqual(self.exe.read_bytes(), b'local build')

    def test_concurrent_rebuild_is_preserved(self):
        with patch.object(sign, 'sign_copy'), patch.object(sign, 'verify_signature'), \
                patch.object(sign, 'check_runtime', side_effect=lambda path: self.exe.write_bytes(b'rebuilt')), \
                self.assertRaises(RuntimeError):
            sign.process(self.exe, self.tool, pin=PIN)
        self.assertEqual(self.exe.read_bytes(), b'rebuilt')
