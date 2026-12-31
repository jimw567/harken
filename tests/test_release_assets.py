"""Offline release-asset staging and native packaging contract checks."""
import hashlib
import importlib.util
import json
from pathlib import Path
import plistlib
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_assets', ROOT / 'scripts/release_assets.py')
assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assets)


class ReleaseAssetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.names = [
            'harken_server-0.5.0-py3-none-any.whl', 'Harken_0.5.0_x64-setup.exe',
            'Harken_0.5.0_aarch64.app.zip', 'Harken_0.5.0_x86_64.app.zip',
            'harken-source.tar.gz',
        ]
        for name in self.names:
            (self.root / name).write_bytes(('synthetic ' + name).encode())

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.root.iterdir() if not p.is_symlink() and p.is_file()}

    def test_exact_five_assets_are_checksummed_after_source_rename(self):
        before = self.snapshot()
        result = assets.stage(self.root, '0.5.0', 'v0.5.0')
        expected = {('harken-0.5.0-source.tar.gz' if k == 'harken-source.tar.gz' else k): v for k, v in before.items()}
        self.assertEqual(result, sorted(expected))
        self.assertFalse((self.root / 'harken-source.tar.gz').exists())
        actual = self.snapshot()
        self.assertEqual({k: v for k, v in actual.items() if k != 'SHA256SUMS.txt'}, expected)
        lines = ''.join(hashlib.sha256(expected[k]).hexdigest() + '  ' + k + '\n' for k in sorted(expected))
        self.assertEqual(actual['SHA256SUMS.txt'].decode('ascii'), lines)

    def test_missing_each_asset_refuses_before_any_write(self):
        for name in self.names:
            with self.subTest(name=name):
                content = (self.root / name).read_bytes()
                (self.root / name).unlink()
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    assets.stage(self.root, '0.5.0', 'v0.5.0')
                self.assertEqual(self.snapshot(), before)
                (self.root / name).write_bytes(content)

    def test_wrong_tags_extra_assets_and_stale_manifest_refuse(self):
        for version, tag in [('0.5.0', 'v0.5.1'), ('0.5.0', 'v0.5.0-beta'), ('1.0.0', 'v1.0.0'), ('0.5.0/other', 'v0.5.0/other')]:
            with self.subTest(tag=tag):
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    assets.stage(self.root, version, tag)
                self.assertEqual(self.snapshot(), before)
        for name in ('extra.log', 'SHA256SUMS.txt', 'Harken_0.3.0_aarch64.app.zip'):
            (self.root / name).write_bytes(b'synthetic')
            before = self.snapshot()
            with self.assertRaises(ValueError):
                assets.stage(self.root, '0.5.0', 'v0.5.0')
            self.assertEqual(self.snapshot(), before)
            (self.root / name).unlink()

    def test_empty_directory_and_symlink_assets_refuse(self):
        target = self.root / self.names[0]
        content = target.read_bytes()
        target.write_bytes(b'')
        with self.assertRaises(ValueError):
            assets.stage(self.root, '0.5.0', 'v0.5.0')
        target.unlink()
        target.mkdir()
        with self.assertRaises(ValueError):
            assets.stage(self.root, '0.5.0', 'v0.5.0')
        target.rmdir()
        if hasattr(__import__('os'), 'symlink'):
            try:
                target.symlink_to(self.root / self.names[1])
            except OSError:
                self.skipTest('Symlinks unavailable')
            with self.assertRaises(ValueError):
                assets.stage(self.root, '0.5.0', 'v0.5.0')
            target.unlink()
        target.write_bytes(content)

    def test_cross_platform_base64_dependency_and_mac_bundle_config(self):
        cargo = tomllib.loads((ROOT / 'src-tauri/Cargo.toml').read_text())
        self.assertEqual(cargo['dependencies']['base64'], '0.22')
        self.assertNotIn('base64', cargo['target']['cfg(target_os = "macos")']['dependencies'])
        config = json.loads((ROOT / 'src-tauri/tauri.macos.conf.json').read_text())
        self.assertEqual(config['bundle']['targets'], ['app'])
        self.assertEqual(config['bundle']['macOS']['signingIdentity'], '-')
        self.assertEqual(config['bundle']['macOS']['minimumSystemVersion'], '10.15')
        self.assertIs(config['bundle']['macOS']['hardenedRuntime'], True)
        entitlements_path = ROOT / 'src-tauri' / config['bundle']['macOS']['entitlements']
        self.assertEqual(plistlib.loads(entitlements_path.read_bytes()), {
            'com.apple.security.device.audio-input': True,
        })
        self.assertIn('icons/icon.icns', config['bundle']['icon'])

    def test_release_workflows_gate_both_architectures_and_all_checks(self):
        release = (ROOT / '.github/workflows/beta-release.yml').read_text()
        self.assertIn('needs: [checks, wheel, windows, macos]', release)
        self.assertIn('./.github/workflows/macos-desktop.yml', release)
        self.assertIn('./.github/workflows/release-checks.yml', release)
        self.assertIn('scripts/release_assets.py', release)
        self.assertIn('--draft --prerelease', release)
        mac = (ROOT / '.github/workflows/macos-desktop.yml').read_text()
        for value in ('macos-15-intel', 'macos-15', 'aarch64-apple-darwin', 'x86_64-apple-darwin', 'GGML_NATIVE:', 'ditto -c -k --sequesterRsrc --keepParent', 'codesign --verify --deep --strict', 'lipo "$app/Contents/MacOS/$executable" -verify_arch "$EXPECTED_MACHINE"', '--locked', '--bundles app', 'NSMicrophoneUsageDescription'):
            self.assertIn(value, mac)
        self.assertIn('codesign -d --xml --entitlements - "$extracted_app/Contents/MacOS/$executable"', mac)
        self.assertIn('Print :com.apple.security.device.audio-input', mac)
        self.assertNotIn('--ignored', mac)
        self.assertNotIn('secrets.', mac)
        checks = (ROOT / '.github/workflows/release-checks.yml').read_text()
        self.assertIn("unittest discover -s tests -p 'test_*.py'", checks)
        self.assertIn('for test in tests/ui-*.cjs', checks)
        self.assertIn('playwright@1.58.2', checks)
        self.assertIn("'websockets>=14,<16'", checks)

    def test_mobile_voice_runs_on_main_prs_and_release_candidates(self):
        workflow = (ROOT / '.github/workflows/release-checks.yml').read_text()
        triggers = workflow.split('permissions:', 1)[0]
        self.assertIn('  pull_request:\n    branches: [main]', triggers)
        self.assertNotRegex(triggers, r'\bpaths(?:-ignore)?:')
        self.assertIn('  workflow_call:', triggers)
        self.assertIn('install --with-deps chromium webkit', workflow)
        self.assertNotIn('continue-on-error:', workflow)
        suite = 'tests/ui-mobile-voice-flow.cjs'
        for engine in ('chromium', 'webkit'):
            self.assertIn(f'HARKEN_BROWSER={engine} node {suite} | tee "$TMPDIR/{engine}.log"', workflow)
        self.assertIn('for width in 320 390 430; do', workflow)
        self.assertIn('grep -q "^PASS: $engine ${width}px "', workflow)
        self.assertTrue((ROOT / suite).is_file())

    def test_recording_limit_has_its_own_cross_engine_pass_gate(self):
        workflow = (ROOT / '.github/workflows/release-checks.yml').read_text()
        step = workflow.split('Check mobile voice', 1)[1].split('      - name:', 1)[0]
        self.assertIn('set -euo pipefail', step)
        self.assertIn('unset CHROME_BIN', step)
        for engine in ('chromium', 'webkit'):
            self.assertIn(f'HARKEN_BROWSER={engine} node tests/ui-recording-limit.cjs '
                          f'| tee "$TMPDIR/limit-{engine}.log"', step)
        self.assertIn('for engine in chromium webkit; do', step)
        self.assertIn('for width in 320 390 430; do', step)
        self.assertIn('grep -q "^PASS: $engine ${width}px " "$TMPDIR/limit-$engine.log"', step)

    def test_every_engine_selectable_suite_runs_in_webkit(self):
        workflow = (ROOT / '.github/workflows/release-checks.yml').read_text()
        step = workflow.split('Check action and layout suites in WebKit', 1)[1].split('      - name:', 1)[0]
        self.assertIn('set -euo pipefail', step)
        self.assertIn('unset CHROME_BIN', step)
        self.assertIn('HARKEN_BROWSER=webkit node "tests/ui-$suite.cjs"', step)
        self.assertNotIn('||', step)
        listed = step.split('for suite in', 1)[1].split('; do', 1)[0].replace('\\', ' ').split()
        selectable = {path.stem.removeprefix('ui-') for path in (ROOT / 'tests').glob('ui-*.cjs')
                      if 'HARKEN_BROWSER' in path.read_text()}
        # These two have their own step with per-width pass gates.
        self.assertEqual(sorted(listed), sorted(selectable - {'mobile-voice-flow', 'recording-limit'}))
        guide = (ROOT / 'docs/release-validation.md').read_text()
        for suite in selectable:
            for engine in ('chromium', 'webkit'):
                self.assertIn(f'HARKEN_BROWSER={engine} node tests/ui-{suite}.cjs', guide)

    def test_wheel_continuity_gate_keeps_private_fixtures_outside_runner_home(self):
        workflows = ROOT / '.github/workflows'
        wheel = (workflows / 'server-wheel.yml').read_text()
        self.assertIn('uses: ./.github/workflows/action-continuity.yml', wheel)
        self.assertIn('needs: continuity', wheel)
        continuity = (workflows / 'action-continuity.yml').read_text()
        self.assertIn('mktemp -d /tmp/', continuity)
        self.assertIn('"$test_tmp" >> "$GITHUB_ENV"', continuity)
        self.assertNotIn('TMPDIR="$RUNNER_TEMP"', continuity)


if __name__ == '__main__':
    unittest.main()
