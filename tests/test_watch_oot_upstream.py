"""Exercise the monitor with disposable Git repositories and a fake issue API."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github/scripts'))
import watch_oot_upstream as monitor

SLOT = 'shared/runtime/game_slot.c'
TEST = 'tests/test_oot_texture_storage_reuse.py'
SHADERS = 'games/oot/assets/shader_list.tsv'
COLLECTOR = """\
TITLES = {'oot': 'Ocarina of Time'}
OWN_SCRIPT = {'oot': 'oot/scripts/shader_list.py'}
def collect(game):
    return OWN_SCRIPT[game]
"""
SLOT_SOURCE = """\
#if TARGET_OS_IPHONE
static int slot(void) { return 0; }
#else
static int slot_path_is_game(const char *name) { return !strcmp(name, "OcarinaOfTime"); }
#endif
"""


def git(directory, *args):
    return monitor.command('git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                           *args, cwd=directory).strip()


class WatchFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name).resolve()
        self.upstream = directory / 'upstream'
        self.cursor_file = directory / monitor.CURSOR_FILE
        scan = directory / 'scan'
        git(directory, 'init', '-q', '-b', 'main', str(self.upstream))
        git(self.upstream, 'config', 'uploadpack.allowFilter', 'true')
        scan.mkdir()
        self.repo = monitor.Repository(scan, 'example/upstream', 'example/fork')
        self.repo.init()
        self.repo.git('remote', 'set-url', 'upstream', self.upstream.as_uri())
        self.repo.last_notification = Mock(return_value=None)
        self.repo.publish = Mock(return_value='https://example.invalid/issues/1')
        self.baseline = self.commit({
            monitor.COLLECTOR: COLLECTOR, SLOT: SLOT_SOURCE, TEST: 'def test_oot(): ...\n',
            SHADERS: 'V\told\n', 'games/oot/runtime/cloud_save.m': 'static int sync;\n',
        })

    def commit(self, files):
        for name, text in files.items():
            path = self.upstream / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.upstream, 'add', '-A')
        git(self.upstream, 'commit', '-qm', 'Fixture change')
        return git(self.upstream, 'rev-parse', 'HEAD')

    def run_watch(self, dry_run=False):
        summary = []
        with patch.object(monitor, 'classify', side_effect=AssertionError('Monitor called the desktop classifier')):
            self.advanced = monitor.watch(self.repo, 'owner', self.baseline, summary.append, dry_run,
                                          cursor_file=self.cursor_file)
        return '\n'.join(summary)

    def test_shader_list_only_and_dry_run(self):
        registration = self.commit({
            monitor.COLLECTOR: COLLECTOR.replace("'Ocarina of Time'}", "'Ocarina of Time', 'fefw': 'FEFW'}")
                                       .replace("'oot/scripts/shader_list.py'}", "'oot/scripts/shader_list.py', 'fefw': 'own.py'}"),
        })
        test_only = self.commit({TEST: 'def test_oot_and_fefw(): ...\n', 'games/fefw/runtime/metal.m': 'int metal;\n'})
        shared = self.commit({
            SLOT: SLOT_SOURCE.replace('!strcmp(name, "OcarinaOfTime")',
                                      '!strcmp(name, "OcarinaOfTime") || !strcmp(name, "FortunesWeave")'),
            'tools/builder/games.py': "GAMES = ['oot', 'fefw']\n",
        })
        shader = self.commit({SHADERS: 'V\told\nV\tnew\n', 'games/totk/assets/shader_list.tsv': 'V\tother\n'})
        save = self.commit({'games/oot/runtime/cloud_save.m': 'static int sync_root;\n'})

        sources = monitor.runtime_sources(ROOT)
        self.assertIn(SLOT, sources)
        legacy = {sha: monitor.classify(self.repo, sha, sources) for sha in (registration, test_only, shared, shader, save)}
        self.assertEqual(legacy[registration].review[monitor.COLLECTOR], '《时之笛》登记和收集逻辑一致')
        self.assertIn(TEST, legacy[test_only].review)
        self.assertIn('tools/builder/games.py', legacy[shared].review)
        self.assertIn(SLOT, legacy[shared].alerts)
        self.assertIn(SHADERS, legacy[shader].alerts)
        self.assertIn('games/oot/runtime/cloud_save.m', legacy[save].alerts)

        summary = self.run_watch(dry_run=True)
        self.assertIn(SHADERS, summary)
        self.assertIn(f'/commit/{shader}', summary)
        for sha in (registration, test_only, shared, save):
            self.assertNotIn(f'/commit/{sha}', summary)
        self.repo.publish.assert_not_called()
        self.assertFalse(self.cursor_file.exists())
        self.assertFalse(self.advanced)

        self.run_watch()
        self.repo.publish.assert_called_once()
        tip, owner, body = self.repo.publish.call_args.args
        self.assertEqual((tip, owner), (save, 'owner'))
        self.assertIn(SHADERS, body)
        self.assertIn(f'/commit/{shader}', body)
        for sha in (registration, test_only, shared, save):
            self.assertNotIn(f'/commit/{sha}', body)
        self.assertIn(f'<!-- oot-upstream-tip: {save} -->', body)
        self.assertEqual(monitor.read_cached_tip(self.cursor_file), save)
        self.assertTrue(self.advanced)
        self.assertIn('共扫描 0 个首父提交', self.run_watch())
        self.assertFalse(self.advanced)
        self.repo.publish.assert_called_once()

    def test_non_shader_list_windows_advance_without_alerts(self):
        mobile = self.commit({SLOT: SLOT_SOURCE.replace('return 0', 'return 1')})
        uncertain = self.commit({'tools/deps/options.py': 'CONFIG = 1\n'})
        summary = self.run_watch()
        self.assertNotIn(f'/commit/{mobile}', summary)
        self.assertNotIn(f'/commit/{uncertain}', summary)
        self.assertEqual(monitor.read_cached_tip(self.cursor_file), uncertain)

        unrelated = self.commit({
            'games/fefw/assets/shader_list.tsv': 'V\tfefw\n', 'games/oot/ios/main.m': 'int main;\n',
            SHADERS + '.bak': 'V\tbackup\n',
        })
        summary = self.run_watch()
        self.assertIn(f'/compare/{uncertain}...{unrelated}', summary)
        self.assertNotIn(f'/commit/{unrelated}', summary)
        self.assertNotIn(f'/commit/{mobile}', summary)
        self.assertEqual(monitor.read_cached_tip(self.cursor_file), unrelated)
        self.assertIn('共扫描 0 个首父提交', self.run_watch())
        self.repo.publish.assert_not_called()

    def test_issue_marker_recovers_after_lost_create_response(self):
        change = self.commit({SHADERS: 'V\tnew\n'})
        error = subprocess.CalledProcessError(1, 'fixture write')
        self.repo.publish.side_effect = error
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_watch()
        self.assertFalse(self.cursor_file.exists())

        self.repo.last_notification.return_value = change
        self.repo.publish.reset_mock(side_effect=True)

        next_tip = self.commit({'other/README.md': 'No changes to Ocarina\n'})
        summary = self.run_watch()
        self.assertIn(f'/compare/{change}...{next_tip}', summary)
        self.assertEqual(monitor.read_cached_tip(self.cursor_file), next_tip)
        self.repo.publish.assert_not_called()

    def test_baseline_excludes_synced_change_with_older_or_missing_cache(self):
        older = self.baseline
        self.repo.last_notification.return_value = older
        synced = self.commit({SHADERS: 'V\talready synced\n'})
        self.baseline = synced
        next_tip = self.commit({'README.md': 'new tip\n'})
        for cached in (None, older, 'invalid cache'):
            with self.subTest(cached=cached):
                if cached is not None:
                    self.cursor_file.write_text(cached + '\n')
                summary = self.run_watch()
                self.assertIn(f'/compare/{synced}...{next_tip}', summary)
                self.assertNotIn(f'/commit/{synced}', summary)
                self.repo.publish.assert_not_called()
                self.assertEqual(monitor.read_cached_tip(self.cursor_file), next_tip)

    def test_shallow_fetch_recovers_a_missed_window_in_order(self):
        first = self.commit({SHADERS: 'V\tcatch-up\n'})
        for _ in range(128):
            git(self.upstream, 'commit', '--allow-empty', '-qm', 'Missed scheduled run')
        tip = git(self.upstream, 'rev-parse', 'HEAD')
        base, sequence, captured = self.repo.scan_range({self.baseline})
        self.assertEqual((base, captured, len(sequence)), (self.baseline, tip, 129))
        self.assertEqual((sequence[0], sequence[-1]), (first, tip))

    def test_merge_side_parent_does_not_act_as_checkpoint(self):
        git(self.upstream, 'switch', '-qc', 'game-port')
        side = self.commit({'games/fefw/build.py': 'def build(): ...\n'})
        git(self.upstream, 'switch', '-q', 'main')
        git(self.upstream, 'merge', '-q', '--no-ff', '-m', 'Merge port', 'game-port')
        merge = git(self.upstream, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'No checkpoint on the first-parent history'):
            self.repo.scan_range({side})
        self.assertEqual(self.repo.scan_range({side, self.baseline}), (self.baseline, [merge], merge))


class CheckpointAndScope(unittest.TestCase):
    def test_issue_marker_ignores_pull_requests_and_unrelated_actors(self):
        sha = 'a' * 40
        issue = dict(title=monitor.ISSUE_TITLE + sha[:12], user={'login': 'github-actions[bot]'},
                     body=f'<!-- oot-upstream-tip: {sha} -->\r\n')
        pages = [[dict(issue, pull_request={}), dict(issue, user={'login': 'someone'})], [issue]]
        self.assertEqual(monitor.notified_tip(pages), sha)
        with self.assertRaisesRegex(ValueError, 'no unique checkpoint'):
            monitor.notified_tip([[dict(issue, body='')], [issue]])

    def test_shared_translation_unit_requires_proven_desktop_code(self):
        source = '#if defined(GAME_OOT)\nint desktop = 1;\n#elif FEATURE_TOGGLE\nint other;\n#endif\n'
        self.assertEqual(monitor.mac_source(source), ['int desktop = 1;'])
        self.assertEqual(monitor.mac_source(source.replace('int other;', 'int another;')),
                         monitor.mac_source(source))
        self.assertEqual(monitor.mac_source(source.replace('desktop = 1;', 'desktop = 2;')),
                         ['int desktop = 2;'])
        self.assertEqual(monitor.mac_source('const char *url = "https://example.invalid"; // comment'),
                         ['const char *url = "https://example.invalid";'])

    def test_newest_cursor_wins_regardless_of_which_store_it_came_from(self):
        tip, newer, older = 'a' * 40, 'b' * 40, 'c' * 40
        self.assertEqual(monitor.first_parent_range([tip, newer, older], {older, newer}), (newer, [tip]))
        self.assertIsNone(monitor.first_parent_range([tip, newer], {older}))
