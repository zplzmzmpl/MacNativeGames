"""#2045: a work folder whose path has spaces (the default sits next to the dump, named after the game) still builds the
runtime; #2055: the app records what the Update page needs (the checkout, the work folder, the Python, the commit)."""
import re
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

GAME = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('oot_build_paths', GAME / 'build.py')
build = importlib.util.module_from_spec(spec); spec.loader.exec_module(build)


class WorkPathTests(unittest.TestCase):
    def test_a_path_with_spaces_gets_an_alias_without_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'The Legend of Zelda Ocarina of Time [NUP]' / 'OcarinaOfTime_build'; work.mkdir(parents=True)
            alias = build.make_path(work, 'oot')   # tools/port_app/make_path.py since issue #2284
            self.assertNotIn(' ', str(alias))
            self.assertEqual(alias.resolve(), work.resolve())
            self.assertEqual(build.make_path(work, 'oot'), alias)   # the same alias each time
            plain = Path(tmp) / 'plain'; plain.mkdir()
            self.assertEqual(build.make_path(plain, 'oot'), plain)

    def test_make_refuses_a_work_path_with_spaces_and_says_why(self):
        result = subprocess.run(['make', '-n', '-C', str(GAME), 'WORK=/tmp/a b'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('WORK must not contain spaces', result.stdout + result.stderr)

    def test_shared_runtime_build_passes_the_alias_to_make(self):
        with (tempfile.TemporaryDirectory() as tmp,
              mock.patch.object(build, 'prebuilt_runtime', return_value=False),
              mock.patch.object(build, 'runtime_source_digest', return_value='digest'),
              mock.patch.object(build.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run):
            work = Path(tmp) / 'work folder'
            work.mkdir()
            build.build_runtime(work, work / 'runtime.log', 2, {})
            self.assertIn('WORK=' + str(build.make_path(work, 'oot')), run.call_args.args[0])
            self.assertNotIn('WORK=' + str(work), run.call_args.args[0])


class AppRunningTests(unittest.TestCase):
    """#1784 (Ocarina of Time, after 577e4576 fixed the other apps): the Update window runs the game's executable with
    --update-install <pid> or --update-check and waits for the installer, so the installer must not wait for it."""
    APP = Path('/Apps/Ocarina of Time.app')

    def running(self, *commands):
        exe = str((self.APP / 'Contents/MacOS/OcarinaOfTime').resolve())
        args = {100 + i: f'{exe} {c}'.rstrip() for i, c in enumerate(commands)}
        helpers = build.build_helpers()
        with (mock.patch.object(helpers, 'running_executables', return_value=[(pid, exe) for pid in args]),
              mock.patch.object(helpers, 'process_args', side_effect=args.get)):
            return build.app_running(self.APP)

    def test_the_update_window_is_not_the_game(self):
        self.assertFalse(self.running('--update-install 4242'))
        self.assertFalse(self.running('--update-check'))

    def test_the_game_is_running(self):
        self.assertTrue(self.running(''))
        self.assertTrue(self.running('--update-check', ''))
        self.assertTrue(self.running('--update-install x'))   # not the helper's form: treated as the game


class ToolCheckTests(unittest.TestCase):
    """#2070 (the reporter's M5 build): without ffmpeg the build ran for minutes and stopped at the opening overlay. Since
    fa394da8 (2026-11-12) the overlay cuts its clip in Python (scripts/webm_one_frame.py, the same bytes as ffmpeg's
    remux), so there is no tool to check: the build and the overlay must not run ffmpeg or ffprobe again."""
    RUNS_FFMPEG = re.compile(r"""['"](ffmpeg|ffprobe)['"]""")

    def test_the_build_and_the_opening_overlay_run_no_ffmpeg(self):
        for name in ('build.py', 'scripts/make_opening_overlay.py', 'scripts/webm_one_frame.py'):
            with self.subTest(name=name):
                self.assertIsNone(self.RUNS_FFMPEG.search((GAME / name).read_text()))

    def test_the_opening_overlay_cuts_its_clip_in_python(self):
        overlay = (GAME / 'scripts/make_opening_overlay.py').read_text()
        self.assertIn('import webm_one_frame', overlay)
        self.assertIn('webm_one_frame.one_frame(', overlay)


class UpdateInfoTests(unittest.TestCase):
    def test_the_app_records_its_checkout_work_folder_python_and_commit(self):
        source = (GAME / 'build.py').read_text()
        self.assertIn('build_app.record_update_source(info,work)', source)
        self.assertIn("info['MNGSourceCommit']=commit", source)


if __name__ == '__main__':
    unittest.main()
