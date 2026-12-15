"""Integrity and nested-signature checks on small synthetic resource fixtures."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest import mock

GAME=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('oot_package',GAME/'build.py')
package=importlib.util.module_from_spec(spec);spec.loader.exec_module(package)


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.tree=Path(self.temp.name)
        self.seed=self.tree/'build/shader-seed/oot';self.seed.mkdir(parents=True)
        self.libs=self.tree/'build/shader-libs';self.libs.mkdir(parents=True)
        (self.tree/'build/game-data/oot').mkdir(parents=True)
        self.source=self.seed/('a'*64+'-'+'b'*12+'_b.metal')
        self.source.write_text('kernel void main0() {}\n')
        source_hash=package.sha(self.source)
        library=self.libs/(source_hash+'.metallib');library.write_bytes(b'synthetic resource; not executed')
        self.recorded_library=self.libs/('c'*64+'.metallib')
        self.recorded_library.write_bytes(b'synthetic recorded binding variant')
        chain=re.search(r'#define DMSH_CHAIN "([^"]+)"\s*/\* game: oot\b',(GAME/'third_party/d2r_gfx/gfx/nvn/dmsh_chain.h').read_text())[1]
        romfs=self.tree/'extracted/oot/romfs';romfs.mkdir(parents=True)   # the image this tree imported names the seed (#2009)
        (romfs/'index.json').write_text(json.dumps(dict(romfs_sha256='d'*64,romfs_size=16,files=[])))
        self.metadata=dict(schema=1,version='oot',source_romfs_sha256='d'*64,
                           translator_sha256=package.sha(GAME/'prebuilt/macos-arm64/totk_xlate'),
                           chain=chain,all_default=True,nvn_depth_mode='minus-w',corpus_shaders=1,
                           translated_default=1,shaders=1,files={self.source.name:source_hash})
        (self.seed/'seed-manifest.json').write_text(json.dumps(self.metadata))
        self.library_metadata=dict(schema=1,complete=True,compiler='synthetic fixture -fpreserve-invariance',
                                   sources={self.source.name:source_hash},
                                   files={library.name:package.sha(library),self.recorded_library.name:package.sha(self.recorded_library)})
        (self.libs/'libraries-manifest.json').write_text(json.dumps(self.library_metadata))

    def test_changed_bytes_invalidate_identity_receipt(self):
        package.verify_shader_resources(self.tree)
        prior=self.source.stat()
        self.source.write_text('kernel void wrong() {}\n')
        os.utime(self.source,ns=(prior.st_atime_ns,prior.st_mtime_ns))
        with self.assertRaisesRegex(ValueError,'damaged shader seed'):
            package.verify_shader_resources(self.tree)

    def test_recorded_shader_resources_are_checked_once_and_only_changed_content_is_read(self):
        package.verify_shader_resources(self.tree)
        shared=package.build_helpers()
        paths=[self.source,*(self.libs/name for name in self.library_metadata['files'])]
        with mock.patch.object(shared,'checked_file_record',wraps=shared.checked_file_record) as check, \
             mock.patch.object(shared,'sha256',wraps=shared.sha256) as digest:
            package.verify_shader_resources(self.tree)
            self.assertCountEqual([call.args[0] for call in check.call_args_list],paths)
            self.assertFalse([call for call in digest.call_args_list if call.args[0] in paths])
            check.reset_mock();digest.reset_mock()
            self.recorded_library.write_bytes(self.recorded_library.read_bytes())
            package.verify_shader_resources(self.tree)
            self.assertCountEqual([call.args[0] for call in check.call_args_list],paths)
            self.assertEqual([call.args[0] for call in digest.call_args_list if call.args[0] in paths],
                             [self.recorded_library])

    def test_timings_separate_identity_hits_hashes_and_writes_without_changing_the_record(self):
        package.install_translator(self.tree)

        def verify():
            with redirect_stdout(io.StringIO()) as output:
                record = package.verify_shader_resources(self.tree)
                package.check_translator(self.tree, 'full')
            sections = {}
            for line in output.getvalue().splitlines():
                name, fields = line.strip().split(': ', 1)
                sections[name] = {key: float(value) for key, value in (field.split('=') for field in fields.split())}
            return record, sections

        first, cold = verify()
        current, warm = verify()
        self.assertEqual(first, current)
        for label, count in (('shader seed verification', 1), ('Metal library verification', 2)):
            for result, hits, hashes, writes in ((cold, 0, count, 1), (warm, count, 0, 0)):
                values = result[label]
                self.assertEqual([values[k] for k in ('stat', 'hits', 'fallback_sha256', 'writes', 'complete')],
                                 [count, hits, hashes, writes, 1])
                self.assertEqual(values['ctime_only'], 0)
                for key in ('stat_s', 'hash_s', 'read_s', 'write_s', 'total_s'):
                    self.assertGreaterEqual(values[key], 0)
        self.assertIn('repo_translator_sha256_s', warm['shader seed context'])
        self.assertIn('work_translator_sha256_s', warm['shader service check'])
        self.recorded_library.write_bytes(self.recorded_library.read_bytes())
        _, changed = verify()
        libs = changed['Metal library verification']
        self.assertEqual((libs['hits'], libs['fallback_sha256'], libs['writes']), (1, 1, 1))

    def test_seed_ctime_alone_still_requires_a_digest_at_package_time(self):
        package.verify_shader_resources(self.tree)
        receipt = self.seed.with_name('oot.verified.json')
        saved = json.loads(receipt.read_bytes())
        # A link to the old seed can disappear after preparation records the identity.
        saved['files'][self.source.name][4] -= 1
        receipt.write_text(json.dumps(saved))
        shared = package.build_helpers()
        with redirect_stdout(io.StringIO()) as output, mock.patch.object(shared, 'sha256', wraps=shared.sha256) as digest:
            package.verify_shader_resources(self.tree)
            digest.assert_called_once_with(self.source)
        self.assertRegex(output.getvalue(), r'shader seed verification: .*fallback_sha256=1 ctime_only=1 ')
        self.assertEqual(json.loads(receipt.read_bytes())['files'][self.source.name][4], self.source.stat().st_ctime_ns)

    def test_failed_hash_is_reported_and_does_not_replace_the_verification_record(self):
        package.verify_shader_resources(self.tree)
        receipt = self.libs / 'libraries-verified.json'
        old = receipt.read_bytes()
        self.recorded_library.write_bytes(b'corrupt')
        with redirect_stdout(io.StringIO()) as output, self.assertRaisesRegex(ValueError, 'damaged Metal library'):
            package.verify_shader_resources(self.tree)
        self.assertEqual(receipt.read_bytes(), old)
        self.assertRegex(output.getvalue(), r'Metal library verification: .*fallback_sha256=1 .*writes=0 .*complete=0')

    def test_incomplete_libraries_are_not_packaged(self):
        self.library_metadata['complete']=False
        (self.libs/'libraries-manifest.json').write_text(json.dumps(self.library_metadata))
        with self.assertRaisesRegex(ValueError,'incomplete'):
            package.verify_shader_resources(self.tree)

    def test_compiler_without_invariance_cannot_be_packaged(self):
        self.library_metadata['compiler']='synthetic fixture'
        (self.libs/'libraries-manifest.json').write_text(json.dumps(self.library_metadata))
        with self.assertRaisesRegex(ValueError,'lack position invariance'):
            package.verify_shader_resources(self.tree)

    def test_recorded_binding_library_is_also_verified(self):
        package.verify_shader_resources(self.tree)
        self.recorded_library.write_bytes(b'corrupt binding library')
        with self.assertRaisesRegex(ValueError,'damaged Metal library'):
            package.verify_shader_resources(self.tree)

    def test_seed_from_another_romfs_is_rejected(self):
        self.metadata['source_romfs_sha256']='0'*64
        (self.seed/'seed-manifest.json').write_text(json.dumps(self.metadata))
        with self.assertRaisesRegex(ValueError,'translation context'):
            package.verify_shader_resources(self.tree)

    def test_seed_from_another_translator_is_rejected(self):
        self.metadata['translator_sha256']='0'*64
        (self.seed/'seed-manifest.json').write_text(json.dumps(self.metadata))
        with self.assertRaisesRegex(ValueError,'translation context'):
            package.verify_shader_resources(self.tree)

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_shader_bundle_reuses_images_after_a_script_change_and_repackages_changed_bytes(self):
        manifest=self.libs/'libraries-manifest.json'
        self.library_metadata['preparation_sha256']='first script'
        manifest.write_text(json.dumps(self.library_metadata))
        first=package.verify_shader_resources(self.tree)
        bundle=package.shader_bundle(self.tree,first)
        signature=bundle/'Contents/_CodeSignature/CodeResources'
        identity=signature.stat().st_ino
        bundled=bundle/'Contents/Resources/shader-libs/libraries-manifest.json'
        self.assertNotIn('preparation_sha256',json.loads(bundled.read_bytes()))
        self.assertEqual(package.sha(bundled),first['libraries_package_sha256'])

        self.library_metadata['preparation_sha256']='new script'
        manifest.write_text(json.dumps(self.library_metadata,sort_keys=True,indent=2))
        current=package.verify_shader_resources(self.tree)
        self.assertNotEqual(current['libraries_manifest_sha256'],first['libraries_manifest_sha256'])
        self.assertEqual(current['libraries_package_sha256'],first['libraries_package_sha256'])
        with mock.patch.object(package,'write_shader_images',side_effect=AssertionError('unexpected repack')):
            self.assertEqual(package.shader_bundle(self.tree,current),bundle)
        self.assertEqual(signature.stat().st_ino,identity)

        self.recorded_library.write_bytes(b'new compiled bytes')
        self.library_metadata['files'][self.recorded_library.name]=package.sha(self.recorded_library)
        manifest.write_text(json.dumps(self.library_metadata))
        changed=package.verify_shader_resources(self.tree)
        self.assertNotEqual(changed['libraries_package_sha256'],current['libraries_package_sha256'])
        package.shader_bundle(self.tree,changed)
        self.assertNotEqual(signature.stat().st_ino,identity)
        from games.oot.scripts.seed_image import read_part
        self.assertEqual(read_part(bundled.parent.with_suffix('.img.000'))[self.recorded_library.name],
                         b'new compiled bytes')

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_legacy_shader_bundle_keeps_its_images_and_signature_after_a_script_change(self):
        source=self.libs/'libraries-manifest.json'
        self.library_metadata['preparation_sha256']='old script'
        source.write_text(json.dumps(self.library_metadata))
        first=package.verify_shader_resources(self.tree)
        bundle=package.shader_bundle(self.tree,first)
        embedded=bundle/'Contents/Resources/shader-libs/libraries-manifest.json'
        embedded.write_bytes(source.read_bytes())
        subprocess.run(['codesign','--force','--sign','-',bundle],check=True,capture_output=True)
        stamp=bundle.with_name(bundle.name+'.json')
        stamp.write_text(json.dumps({key:first[key] for key in ('seed_manifest_sha256','libraries_manifest_sha256')}
                                    | {'layout':package.IMAGE_LAYOUT}))
        signature=bundle/'Contents/_CodeSignature/CodeResources'
        identity=signature.stat().st_ino
        self.library_metadata['preparation_sha256']='new script'
        source.write_text(json.dumps(self.library_metadata))
        current=package.verify_shader_resources(self.tree)

        with mock.patch.object(package,'write_shader_images',side_effect=AssertionError('unexpected repack')):
            self.assertEqual(package.shader_bundle(self.tree,current),bundle)
        self.assertEqual(signature.stat().st_ino,identity)
        self.assertEqual(package.sha(embedded),first['libraries_manifest_sha256'])
        self.assertEqual(json.loads(stamp.read_bytes())['libraries_package_sha256'],current['libraries_package_sha256'])

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_nested_bundle_reuses_signature_and_relative_links(self):
        record=package.verify_shader_resources(self.tree)
        bundle=package.shader_bundle(self.tree,record)
        signature=bundle/'Contents/_CodeSignature/CodeResources';identity=signature.stat()
        self.assertEqual(package.shader_bundle(self.tree,record),bundle)
        self.assertEqual(signature.stat().st_ino,identity.st_ino)
        parent=self.tree/'SigningFixture.bundle';resources=parent/'Contents/Resources/totk'
        package.build_helpers().place_shader_bundle(bundle,parent,resources)
        (parent/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier='org.macnativegames.tests.shader-parent',CFBundlePackageType='BNDL')))
        subprocess.run(['codesign','--force','--sign','-',parent],check=True,capture_output=True)
        subprocess.run(['codesign','--verify','--strict','--deep',parent],check=True,capture_output=True)
        link=resources/'build/shader-seed'
        self.assertTrue(link.is_symlink())
        self.assertFalse(os.path.isabs(os.readlink(link)))
        from games.oot.scripts.seed_image import read_part
        libraries=resources/'build/shader-libs'
        self.assertEqual(read_part(link.resolve().with_suffix('.img.000'))[self.source.name],self.source.read_bytes())
        self.assertEqual(read_part(libraries.resolve().with_suffix('.img.000'))[self.recorded_library.name],
                         self.recorded_library.read_bytes())

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_seed_manifest_only_change_reuses_both_groups(self):
        bundle=package.shader_bundle(self.tree,package.verify_shader_resources(self.tree))
        warm=self.seed/'pso_title.tsv'
        warm.write_text('# refreshed warm-up list\n')
        self.metadata['files'][warm.name]=package.sha(warm)
        (self.seed/'seed-manifest.json').write_text(json.dumps(self.metadata))
        with mock.patch('games.oot.scripts.seed_image.write_parts') as write:
            self.assertEqual(package.shader_bundle(self.tree,package.verify_shader_resources(self.tree)),bundle)
        write.assert_not_called()
        installed=bundle/'Contents/Resources/shader-seed'/warm.name
        self.assertEqual(installed.read_bytes(),warm.read_bytes())

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_each_image_group_is_rewritten_independently(self):
        from games.oot.scripts import seed_image
        bundle=package.shader_bundle(self.tree,package.verify_shader_resources(self.tree))
        sources=(('shader-seed',self.source,self.metadata,self.seed/'seed-manifest.json'),
                 ('shader-libs',self.recorded_library,self.library_metadata,self.libs/'libraries-manifest.json'))
        for group, path, manifest, manifest_path in sources:
            with self.subTest(group=group):
                if group=='shader-seed':
                    path=self.seed/('e'*64+'.variants')
                path.write_bytes(b'new bytes for the same image group')
                manifest['files'][path.name]=package.sha(path)
                manifest_path.write_text(json.dumps(manifest))
                with mock.patch.object(seed_image,'write_parts',wraps=seed_image.write_parts) as write:
                    package.shader_bundle(self.tree,package.verify_shader_resources(self.tree))
                write.assert_called_once()
                self.assertEqual(write.call_args.args[2].name,group)
                self.assertEqual(seed_image.read_part(bundle/f'Contents/Resources/{group}.img.000')[path.name],path.read_bytes())

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_damaged_or_missing_cached_part_is_rebuilt(self):
        from games.oot.scripts import seed_image
        record=package.verify_shader_resources(self.tree)
        bundle=package.shader_bundle(self.tree,record)
        part=bundle/'Contents/Resources/shader-libs.img.000'
        expected=part.read_bytes()
        for damage in ('bytes','missing'):
            with self.subTest(damage=damage):
                if damage=='bytes':
                    times=part.stat()
                    part.write_bytes(b'bad!'+expected[4:])
                    os.utime(part,ns=(times.st_atime_ns,times.st_mtime_ns))
                else:
                    part.unlink()
                with mock.patch.object(seed_image,'write_parts',wraps=seed_image.write_parts) as write:
                    package.shader_bundle(self.tree,record)
                write.assert_called_once()
                self.assertEqual(write.call_args.args[2].name,'shader-libs')
                self.assertEqual(part.read_bytes(),expected)
                self.assertTrue(package.build_helpers().app_seal_valid(bundle))

        package.shader_bundle_stamp(bundle).unlink()
        with mock.patch.object(seed_image,'write_parts') as write:
            package.shader_bundle(self.tree,record)
        write.assert_not_called()   # reconstruct the receipt by reading and validating both groups

    @unittest.skipUnless(os.uname().sysname=='Darwin','macOS code signing')
    def test_reseal_failure_leaves_bundle_and_receipt_available_for_retry(self):
        record=package.verify_shader_resources(self.tree)
        bundle=package.shader_bundle(self.tree,record)
        stamp=package.shader_bundle_stamp(bundle)
        previous=stamp.read_bytes()
        signature=bundle/'Contents/_CodeSignature/CodeResources'
        identity=signature.stat().st_ino
        self.metadata['runtime_sha256']='another runtime with the same seed image'
        (self.seed/'seed-manifest.json').write_text(json.dumps(self.metadata))
        record=package.verify_shader_resources(self.tree)
        run=subprocess.run
        for flag in ('--sign','--verify'):
            with self.subTest(flag=flag):
                def fail_selected(command, **kwargs):
                    if command[0]=='codesign' and flag in command:
                        kwargs['stdout'].write('codesign fixture diagnostic\n')
                        return subprocess.CompletedProcess(command,1)
                    return run(command,**kwargs)

                with mock.patch.object(package.subprocess,'run',side_effect=fail_selected):
                    with self.assertRaisesRegex(ValueError,'(?s)shaders-oot.log.*codesign fixture diagnostic'):
                        package.shader_bundle(self.tree,record)
                self.assertEqual(stamp.read_bytes(),previous)
                self.assertEqual(signature.stat().st_ino,identity)
                self.assertTrue(package.build_helpers().app_seal_valid(bundle))
                self.assertEqual(list(bundle.parent.glob('.shader-data-*')),[])
        package.shader_bundle(self.tree,record)
        self.assertNotEqual(stamp.read_bytes(),previous)
        self.assertTrue(package.build_helpers().app_seal_valid(bundle))


if __name__=='__main__':
    unittest.main()
