from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import build_app


GAME = Path(__file__).resolve().parents[1] / 'games/oot'
spec = importlib.util.spec_from_file_location('oot_build_app_icon', GAME / 'build.py')
oot_build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oot_build)


class AppIcon(unittest.TestCase):
    def setUp(self):
        self.tree = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.icon = self.tree / 'build/AppIcon.icns'
        self.icon.parent.mkdir()

    def test_failed_conversion_discards_a_cached_icon(self):
        self.icon.write_bytes(b'previous icon')
        run = Mock(side_effect=subprocess.CalledProcessError(1, 'extract_app_icon.py'))
        with redirect_stdout(io.StringIO()) as output:
            oot_build.prepare_app_icon(Path('venv/bin/python'), self.tree, run)
        run.assert_called_once_with([Path('venv/bin/python'), GAME/'scripts/extract_app_icon.py', '--original',
                                    GAME/'assets/app-icon-original.json', '--output', 'build/AppIcon.icns'], 'app-icon')
        self.assertFalse(self.icon.exists())
        self.assertIn('logs/app-icon.log', output.getvalue())

    def test_macos_packaging_prefers_the_prepared_local_cover(self):
        installed = self.tree / 'Game.app'
        existing = installed / 'Contents/Resources/AppIcon.icns'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'previous icon')
        cover = self.tree / 'local-assets/covers/oot.icns'
        cover.parent.mkdir(parents=True)
        cover.write_bytes(b'local cover icon')
        with patch.object(oot_build, 'GAME', self.tree / 'games/oot'):
            self.assertEqual(oot_build.mac_app_icon(installed), cover)
            cover.unlink()
            self.assertEqual(oot_build.mac_app_icon(installed), existing)
            self.assertIsNone(oot_build.mac_app_icon(self.tree / 'First.app'))

    @unittest.skipUnless(sys.platform == 'darwin', 'AppKit and iconutil require macOS')
    def test_original_icon_migrates_and_repairs_a_reused_work_folder(self):
        receipt = self.icon.with_suffix('.source.json')
        self.icon.write_bytes(b'old store icon')
        receipt.write_text('{"source_sha256":"old"}')
        command = [sys.executable, '-B', GAME/'scripts/extract_app_icon.py', '--original',
                   GAME/'assets/app-icon-original.json', '--output', self.icon]

        def generate():
            subprocess.run(command, check=True, capture_output=True, timeout=30)
            self.assertEqual(self.icon.read_bytes()[:4], b'icns')
            saved = json.loads(receipt.read_text())
            self.assertEqual(saved['original']['title'], 'Ocarina of Time')
            self.assertEqual(saved['icon_sha256'], build_app.sha256(self.icon))

        generate()
        modified = self.icon.stat().st_mtime_ns
        generate()
        self.assertEqual(self.icon.stat().st_mtime_ns, modified)

        self.icon.write_bytes(b'damaged icon')
        generate()

    def test_device_build_record_omits_a_missing_icon(self):
        out = self.tree / 'OcarinaOfTime.ipa'
        out.touch()
        (self.tree / 'ios/Gen/totk/shader-seed').mkdir(parents=True)
        (self.tree / 'ios/Gen/ios_embed.h').touch()
        seed = self.tree / 'build/shader-seed/oot/seed-manifest.json'
        seed.parent.mkdir(parents=True)
        seed.write_text('{}')
        game = dict(version='oot', expected={}, folder=GAME, depth_mode='runtime-device-state', shader_chain='oot')
        args = build_app.parse_args(['game.nup', '--platform', 'ios'])
        record = out.with_name('OcarinaOfTime-build-record.json')

        build_app.record_ns2_device_build(self.tree, out, game, args)
        self.assertNotIn('app_icon', json.loads(record.read_text()))

        self.icon.write_bytes(b'converted icon')
        build_app.record_ns2_device_build(self.tree, out, game, args)
        icon = json.loads(record.read_text())['app_icon']
        self.assertEqual(icon['original']['title'], 'Ocarina of Time')
        self.assertEqual(icon['icns_sha256'], build_app.sha256(self.icon))
