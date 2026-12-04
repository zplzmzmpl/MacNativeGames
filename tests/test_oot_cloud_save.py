"""Desktop Ocarina save-folder switches against synthetic saves."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
UID = 'a' * 32


@unittest.skipUnless(sys.platform == 'darwin', 'Foundation requires macOS')
class OcarinaCloudSave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name) / 'oot-cloud-save'
        subprocess.run([
            'xcrun', 'clang', '-std=c11', '-fobjc-arc', '-Wall', '-Wextra', '-Werror',
            '-Wno-deprecated-declarations', '-DGAME_OOT=1',
            str(ROOT / 'tests/oot_cloud_save_probe.m'),
            str(ROOT / 'games/oot/runtime/cloud_save.m'),
            '-framework', 'Foundation', '-o', str(cls.exe),
        ], check=True, timeout=90)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.a = self.root / 'a'
        self.b = self.root / 'b'
        self.profile = self.root / 'profile'
        self.local_save = self.make_profile(self.profile)
        self.state_file = self.profile / f'cloud-sync/{UID}.plist'
        self.run_save(self.a, self.profile, 'first save in A')
        self.run_save(self.a, self.profile, 'second save in A')
        self.assertEqual(self.generation(self.a), 2)

    @staticmethod
    def make_profile(profile):
        save_dir = profile / f'save/{UID}'
        save_dir.mkdir(parents=True)
        return save_dir / 'progress.sav'

    @staticmethod
    def current(folder):
        return folder / f'Ocarina of Time/Users/{UID}/Saves/current'

    def generation(self, folder):
        return plistlib.loads((self.current(folder) / 'sync.plist').read_bytes())['gen']

    def run_save(self, folder, profile, *payload):
        run = subprocess.run([
            str(self.exe), str(folder), str(profile / f'save/{UID}'), str(profile), *payload,
        ], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def seed_b_with_older_save(self):
        other = self.root / 'other-profile'
        self.make_profile(other)
        self.run_save(self.b, other, 'save already in B')
        self.assertEqual(self.generation(self.b), 1)
        meta = plistlib.loads((self.current(self.b) / 'sync.plist').read_bytes())
        newer = meta['time'] + 60
        os.utime(self.local_save, (newer, newer))

    def test_empty_folder_waits_for_a_save_then_starts_at_generation_one(self):
        self.b.mkdir()
        self.run_save(self.b, self.profile)
        self.assertFalse(self.current(self.b).exists())
        self.run_save(self.b, self.profile, 'first save in B')
        self.assertEqual(self.generation(self.b), 1)
        self.assertEqual((self.current(self.b) / 'progress.sav').read_text(), 'first save in B')
        self.assertEqual(self.generation(self.a), 2)
        self.assertEqual((self.current(self.a) / 'progress.sav').read_text(), 'second save in A')
        state = plistlib.loads(self.state_file.read_bytes())
        self.assertEqual(state['folder'], str(self.b / 'Ocarina of Time'))

    def test_legacy_state_keeps_its_generation_and_protects_a_temporarily_missing_save(self):
        original = plistlib.loads(self.state_file.read_bytes())
        original.pop('folder', None)
        original['superseded'] = 9
        self.state_file.write_bytes(plistlib.dumps(original))
        self.current(self.a).rename(self.root / 'offline')
        alias = self.root / 'alias'
        alias.symlink_to(self.a, target_is_directory=True)
        self.run_save(alias, self.profile, 'save while A is offline')
        state = plistlib.loads(self.state_file.read_bytes())
        self.assertEqual(state, dict(original, folder=str(self.a / 'Ocarina of Time')))
        self.assertFalse(self.current(self.a).exists())
        (self.root / 'offline').rename(self.current(self.a))
        self.run_save(self.a, self.profile, 'save after A returns')
        self.assertEqual(self.generation(self.a), 3)
        self.assertEqual((self.current(self.a) / 'progress.sav').read_text(), 'save after A returns')

    def test_existing_folder_is_loaded_and_local_save_is_backed_up(self):
        self.seed_b_with_older_save()
        meta = (self.current(self.b) / 'sync.plist').read_bytes()
        self.run_save(self.b, self.profile)
        self.assertEqual(self.local_save.read_text(), 'save already in B')
        self.assertEqual((self.current(self.b) / 'sync.plist').read_bytes(), meta)
        self.assertEqual((self.current(self.b) / 'progress.sav').read_text(), 'save already in B')
        backups = (self.profile / f'cloud-backups/{UID}').glob('*/progress.sav')
        self.assertEqual([p.read_text() for p in backups], ['second save in A'])

    def test_incomplete_existing_folder_is_protected_even_after_a_local_write(self):
        self.seed_b_with_older_save()
        current = self.current(self.b)
        (current / 'progress.sav').write_text('partial download')
        meta = (current / 'sync.plist').read_bytes()
        self.run_save(self.b, self.profile, 'local progress only')
        self.assertEqual(self.local_save.read_text(), 'local progress only')
        self.assertEqual((current / 'sync.plist').read_bytes(), meta)
        self.assertEqual((current / 'progress.sav').read_text(), 'partial download')
