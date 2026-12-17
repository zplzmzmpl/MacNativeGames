"""Ocarina of Time's express update does not seal, clone and delete what did not change (user 2026-11-16: "极速更新 还是 太慢
看看如何优化"). Measured that day (scratch/runs/2026-11/express-speed): an App clone signed in 68.7 s with the 6.8 GB pipeline
archive in Contents/Resources and in 9.6 s without it, each seal check took 10.9 s against 0.4 s, and the shader data's
193,375 files were cloned into every new App (one App clone: 101-111 s) only to be deleted when install_app moved the
installed, identical bundle in. Now the archive is a signed bundle of its own (pipeline_bundle), signed again only when an
archive file changed, and an unchanged helper bundle goes into the new App as its signature alone (place_helper), the
installed one being moved in (build_app.keep_game_data), as update_runtime.py does for Tears of the Kingdom."""
import hashlib
import importlib.util
import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / 'games/oot'
sys.path.insert(0, str(ROOT))
import build_app  # noqa: E402


def load_build():
    spec = importlib.util.spec_from_file_location('oot_build_pipeline_bundle', GAME / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bundle(path, payload, signature=b'sig-1'):
    """A helper bundle as the packaging makes one: Info.plist, its seal, its resources."""
    (path / 'Contents/_CodeSignature').mkdir(parents=True)
    (path / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'org.macnativegames.oot.pipelines.oot'}))
    (path / 'Contents/_CodeSignature/CodeResources').write_bytes(signature)
    (path / 'Contents/Resources/pipelines').mkdir(parents=True)
    (path / 'Contents/Resources/pipelines/pipelines-a.metalarchive').write_bytes(payload)
    return path


class PipelineBundle(unittest.TestCase):
    def setUp(self):
        self.build = load_build()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def archive(self):
        p = self.base / 'pipelines'
        p.mkdir()
        (p / 'pipelines-arch-1-8.metalarchive').write_bytes(b'archive')
        (p / 'pipelines-arch.tsv').write_text('k\t1-8\n')
        (p / 'pipelines-arch.json').write_text('{"schema": 1}\n')
        (p / 'compute-manifest.json').write_text('{"runtime_sha256": "a", "seconds": 95.0}\n')
        return p

    def test_the_stamp_follows_the_archive_not_its_record(self):
        p = self.archive()
        first = self.build.pipeline_files_stamp(p)
        (p / 'compute-manifest.json').write_text('{"runtime_sha256": "b", "seconds": 91.2}\n')   # every update rewrites it
        (p / 'pipelines-arch.tsv').write_text('k\t1-8\n')                                     # rewritten, same bytes
        self.assertEqual(self.build.pipeline_files_stamp(p), first)
        (p / 'pipelines-arch.tsv').write_text('k\t1-8\nk2\t1-8\n')                            # the index changed
        second = self.build.pipeline_files_stamp(p)
        self.assertNotEqual(second, first)
        st = (p / 'pipelines-arch-1-8.metalarchive').stat()
        os.utime(p / 'pipelines-arch-1-8.metalarchive', ns=(st.st_atime_ns, st.st_mtime_ns + 1000))   # the tool wrote it again
        self.assertNotEqual(self.build.pipeline_files_stamp(p), second)

    def test_an_unchanged_bundle_goes_in_as_its_signature(self):
        work = bundle(self.base / 'work/Pipelines-oot.bundle', b'archive')
        installed = self.base / 'Installed.app'
        bundle(installed / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        new = self.base / 'New.app'
        self.assertTrue(self.build.place_helper(work, new, installed))
        placed = new / 'Contents/Helpers/Pipelines-oot.bundle'
        self.assertEqual((placed / 'Contents/_CodeSignature/CodeResources').read_bytes(), b'sig-1')
        self.assertFalse((placed / 'Contents/Resources').exists())   # no clone of the files: the installed bundle moves in

    def test_a_changed_or_missing_bundle_is_cloned_whole(self):
        work = bundle(self.base / 'work/Pipelines-oot.bundle', b'new archive', signature=b'sig-2')
        installed = self.base / 'Installed.app'
        bundle(installed / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        for target, old in ((self.base / 'New.app', installed), (self.base / 'First.app', self.base / 'None.app')):
            with self.subTest(target=target.name):
                self.assertFalse(self.build.place_helper(work, target, old))
                self.assertEqual((target / 'Contents/Helpers/Pipelines-oot.bundle/Contents/Resources/pipelines/pipelines-a.metalarchive').read_bytes(), b'new archive')

    def test_install_moves_the_installed_pipeline_bundle_into_a_signature_only_one(self):
        work = bundle(self.base / 'work/Pipelines-oot.bundle', b'archive')
        installed = self.base / 'Installed.app'
        bundle(installed / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        new = self.base / 'New.app'
        self.build.place_helper(work, new, installed)
        build_app.keep_game_data(new, installed, verify=lambda app: True)
        moved = new / 'Contents/Helpers/Pipelines-oot.bundle/Contents/Resources/pipelines/pipelines-a.metalarchive'
        self.assertEqual(moved.read_bytes(), b'archive')
        self.assertFalse((installed / 'Contents/Helpers/Pipelines-oot.bundle').exists())

    def test_a_seal_that_does_not_verify_leaves_the_installed_app_as_it_was(self):
        work = bundle(self.base / 'work/Pipelines-oot.bundle', b'archive')
        installed = self.base / 'Installed.app'
        bundle(installed / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        new = self.base / 'New.app'
        self.build.place_helper(work, new, installed)
        with self.assertRaisesRegex(build_app.BuildError, 'pipeline archive could not be moved'):
            build_app.keep_game_data(new, installed, verify=lambda app: False)
        self.assertTrue((installed / 'Contents/Helpers/Pipelines-oot.bundle/Contents/Resources/pipelines/pipelines-a.metalarchive').is_file())

    def test_install_checks_once_when_only_the_pipeline_bundle_is_kept(self):
        installed = self.base / 'Installed.app'
        old = bundle(installed / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        archive = old / 'Contents/Resources/pipelines/pipelines-a.metalarchive'
        identity = build_app.file_identity(archive.stat())
        new = self.base / 'New.app'
        self.build.place_helper(old, new, installed)
        verify = mock.Mock(return_value=True)
        build_app.install_app(new, installed, verify=verify, remove=mock.Mock())
        verify.assert_called_once_with(new)
        self.assertEqual(build_app.file_identity(archive.stat()), identity)

    def test_the_record_is_read_beside_the_lists(self):
        build = self.base / 'App/build'
        build.mkdir(parents=True)
        (build / 'pso_title.tsv').write_text('R\tt\n')
        (build / 'pso_manifest.tsv').write_text('R\tm\n')
        record = {'lists_sha256': {'pso_title.tsv': self.build.sha(build / 'pso_title.tsv'), 'pso_manifest.tsv': 'stale'},
                  'listed_render': 2, 'listed_mesh': 0}
        (build / 'compute-manifest.json').write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'pso_manifest.tsv'):
            self.build.check_archive_lists(build)


class ArchivePublication(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.made = self.base / 'cache/pipelines'
        self.made.mkdir(parents=True)
        modern = self.made.with_name('pipelines-mtl4')
        modern.mkdir()
        self.old = self.made / 'a.metalarchive'
        self.new = modern / 'b.mtl4a'
        self.target = self.base / 'published'
        for i, (archive, keys) in enumerate(((self.old, 'shared\nold\nold\n'), (self.new, 'shared\nnew\n')), 1):
            archive.write_bytes(b'archive-' + bytes([i]))
            keyfile = archive.with_suffix('.keys')
            keyfile.write_text(keys)
            os.utime(keyfile, ns=(i * 10**9, i * 10**9))

    def publish(self, validate=None, *, host_os=None):
        return build_app.mac_pipeline_files(self.made, self.target, 'arch', 'chain', validate=validate, host_os=host_os)

    def snapshot(self):
        return {path.name: (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
                for path in self.target.iterdir() if path.name != '.archive-sources.json'}

    def test_newest_key_wins_and_unchanged_files_are_not_replaced(self):
        reads = []
        original = Path.read_text

        def read(path, *args, **kwargs):
            reads.append(path.name)
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, 'read_text', read):
            self.assertEqual(self.publish(), 3)
        self.assertCountEqual(reads, ['a.keys', 'b.keys'])
        self.assertEqual((self.target / 'pipelines-arch.tsv').read_text(), 'old\ta\nshared\tm4-b\nnew\tm4-b\n')
        before = self.snapshot()
        with mock.patch.object(build_app, 'clone') as clone, mock.patch.object(build_app, 'sha256') as digest:
            self.publish()
        clone.assert_not_called()
        digest.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_only_the_changed_archive_is_replaced(self):
        self.publish()
        before = self.snapshot()
        info = self.new.stat()
        self.new.write_bytes(b'archive-X')
        os.utime(self.new, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.publish()
        after = self.snapshot()
        self.assertEqual(after.pop('pipelines-arch-m4-b.mtl4a')[2], b'archive-X')
        before.pop('pipelines-arch-m4-b.mtl4a')
        self.assertEqual(after, before)

    def test_host_os_is_published_without_replacing_the_archives(self):
        self.publish()
        before = self.snapshot()
        build = 'Version 27.3 (Build 26C62)'
        self.publish(host_os=build)
        after = self.snapshot()
        self.assertEqual(json.loads(after.pop('pipelines-arch.json')[2])['os'], build)
        before.pop('pipelines-arch.json')
        self.assertEqual(after, before)

    def test_rejected_and_interrupted_publications_leave_the_old_package_intact(self):
        self.publish(lambda owners, digests: {'compute-manifest.json': b'previous'})
        before = self.snapshot()
        self.new.write_bytes(b'changed')
        self.new.with_suffix('.keys').write_text('shared\nnew\nmore\n')
        with self.assertRaisesRegex(ValueError, 'coverage'):
            self.publish(mock.Mock(side_effect=ValueError('coverage')))
        self.assertEqual(self.snapshot(), before)

        move = build_app._AppMoves.move

        def interrupted(moves, source, destination):
            if source.parent.name == 'new' and source.suffix == '.tsv':
                raise OSError('interrupted')
            return move(moves, source, destination)

        with mock.patch.object(build_app._AppMoves, 'move', interrupted):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                self.publish(lambda owners, digests: {'compute-manifest.json': b'changed'})
        self.assertEqual(self.snapshot(), before)


class VerifiedPipelineReuse(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.game = load_build()
        self.work, self.tree, self.out = root / 'work', root / 'work/oot', root / 'Game.app'
        runtime = self.work / 'build/oot-native'
        runtime.parent.mkdir(parents=True)
        runtime.write_bytes(b'runtime')
        self.runtime = runtime
        build = self.tree / 'build'
        self.manifest = build / 'pipelines/compute-manifest.json'
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text('{}\n')
        self.receipt = build / 'compute-pipelines/verified-package.json'
        self.receipt.parent.mkdir()
        self.lists = [build / 'pso_title.tsv', build / 'pso_manifest.tsv']
        self.proofs = [build / 'c1_bounded.tsv', build / 'pool_sources.tsv']
        for path in self.lists + self.proofs:
            path.write_text('baseline\n')
        self.installed = bundle(self.out / 'Contents/Helpers/Pipelines-oot.bundle', b'archive')
        self.archive = self.installed / 'Contents/Resources/pipelines/pipelines-a.metalarchive'
        self.host = dict(arch='arch', gpu='Apple GPU', os='macOS build', schema=6, registry_id=1)
        self.shader = dict(chain='chain', seed_manifest_sha256='seed', libraries_manifest_sha256='raw libs',
                           libraries_package_sha256='packaged libs')
        with mock.patch.object(self.game, 'pipeline_host_identity', return_value=self.host):
            inputs = self.game.pipeline_inputs(self.work, self.tree, self.game.read_warm_lists(self.lists), self.shader, 'shared')
        inputs['pipeline_proofs'] = {path.name: self.game.sha(path) for path in self.proofs}
        record = dict(inputs=inputs, manifest_sha256=self.game.sha(self.manifest),
                      app=str(self.out.resolve()), installed_identity=build_app.pipeline_bundle_identity(self.installed))
        build_app.write_json_atomic(self.receipt, record)

    def prepare(self):
        with mock.patch.object(self.game, 'pipeline_host_identity', return_value=self.host):
            return self.game.prepare_pipeline_package(self.work, self.tree, self.out, self.lists, 'full',
                                                      self.shader, 'shared', *self.proofs)

    def assert_rechecks(self):
        with mock.patch.object(self.game, 'compute_pipeline_archive', side_effect=RuntimeError('native recheck')):
            with self.assertRaisesRegex(RuntimeError, 'native recheck'):
                self.prepare()

    def test_exact_inputs_reuse_the_installed_bundle_without_recheck_or_sign(self):
        with mock.patch.object(self.game, 'compute_pipeline_archive') as reviewer, \
                mock.patch.object(self.game, 'pipeline_bundle') as signer:
            prepared = self.prepare()
        self.assertEqual(prepared.bundle, self.installed)
        self.assertTrue(prepared.keep_installed)
        reviewer.assert_not_called()
        signer.assert_not_called()

    def test_build_script_provenance_does_not_invalidate_a_pipeline_receipt(self):
        self.shader['libraries_manifest_sha256'] = 'updated raw libs'
        with mock.patch.object(self.game, 'compute_pipeline_archive') as reviewer:
            self.assertTrue(self.prepare().keep_installed)
        reviewer.assert_not_called()

    def test_legacy_pipeline_receipt_migrates_using_its_old_library_manifest(self):
        manifest = self.game.shader_bundle_path(self.tree, '') / 'Contents/Resources/shader-libs/libraries-manifest.json'
        manifest.parent.mkdir(parents=True)
        libraries = {'files': {'test.metallib': 'digest'}, 'preparation_sha256': 'old script'}
        manifest.write_text(json.dumps(libraries))
        digest = self.game.sha(manifest)
        libraries.pop('preparation_sha256')
        self.shader['libraries_package_sha256'] = hashlib.sha256(
            self.game.packaged_libraries_manifest(libraries)).hexdigest()
        receipt = build_app.read_json_dict(self.receipt)
        receipt['inputs']['libraries_sha256'] = digest
        build_app.write_json_atomic(self.receipt, receipt)
        with mock.patch.object(self.game, 'compute_pipeline_archive') as reviewer:
            result = self.prepare()
        reviewer.assert_not_called()
        self.assertTrue(result.keep_installed)
        self.assertEqual(result.record['inputs']['libraries_sha256'], self.shader['libraries_package_sha256'])
        manifest.write_text(json.dumps(libraries))
        self.assert_rechecks()

    def test_changes_to_host_runtime_shader_and_resolved_list_trigger_recheck(self):
        for name, value in (('arch', 'other'), ('gpu', 'other GPU'), ('os', 'other build'), ('schema', 7), ('registry_id', 2)):
            with self.subTest(field=name), mock.patch.dict(self.host, {name: value}):
                self.assert_rechecks()
        for path in [self.runtime, *self.lists]:
            with self.subTest(path=path.name):
                previous = path.read_bytes()
                path.write_bytes(previous + b'changed')
                self.assert_rechecks()
                path.write_bytes(previous)
        for name in ('seed_manifest_sha256', 'libraries_package_sha256'):
            with self.subTest(manifest=name), mock.patch.dict(self.shader, {name: 'changed'}):
                self.assert_rechecks()

    def test_same_size_damage_and_missing_files_trigger_recheck(self):
        info = self.archive.stat()
        self.archive.write_bytes(b'changed')
        os.utime(self.archive, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assert_rechecks()
        self.archive.unlink()
        self.assert_rechecks()


class PackageAppWiring(unittest.TestCase):
    body = (GAME / 'build.py').read_text()
    start = body.index('def _package_app')
    package = body[start:body.index('\ndef ', start + 1)]

    def test_the_archive_is_a_bundle_read_through_build_pipelines(self):
        self.assertIn('piped=pipelines.bundle', self.package)
        self.assertIn('kept=place_helper(piped,temporary,out if pipelines.keep_installed else None)', self.package)
        self.assertIn("link=data/'build/pipelines'", self.package)
        self.assertIn("/'Contents/Resources/pipelines',link.parent))", self.package)
        self.assertIn("clone_file(pipelines.manifest,data/'build/compute-manifest.json')", self.package)
        self.assertNotIn("shutil.copytree(pipelines,data/'build/pipelines'", self.package)

    def test_the_shader_data_goes_in_by_signature_when_unchanged(self):
        self.assertIn('kept=place_helper(prepared,temporary,out)', self.package)
        self.assertIn('link_shader_data(temporary,data,prepared.name)', self.package)
        self.assertNotIn('place_shader_bundle(prepared', self.package)

    def test_the_seal_is_checked_once_by_install_app(self):
        tail = self.package[self.package.index('build_app.sign_app(temporary'):]
        self.assertNotIn("'codesign','--verify'", tail[:tail.index('install_app(temporary,out,verify=verify)')])

    def test_every_part_is_timed(self):
        for part in ('pipeline archive', 'shader data and pipeline bundles', 'App assembled', 'signed', 'installed, its seal checked'):
            self.assertIn(f"took('{part}')", self.package)

    def test_keep_game_data_moves_pipeline_bundles(self):
        source = (ROOT / 'build_app.py').read_text()
        keep = source[source.index('def keep_game_data'):source.index('\ndef ', source.index('def keep_game_data') + 1)]
        self.assertIn("helpers.glob('Pipelines-*.bundle')", keep)


if __name__ == '__main__':
    unittest.main()
