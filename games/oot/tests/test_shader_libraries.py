"""A default-only rebuild must preserve verified libraries of recorded bindings."""
import contextlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

GAME=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('oot_libraries',GAME/'scripts/build_shader_libs.py')
libraries=importlib.util.module_from_spec(spec);spec.loader.exec_module(libraries)


class LibraryTests(unittest.TestCase):
    def test_compiler_upgrade_keeps_verified_bytes_and_an_option_change_rebuilds(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cache = root / 'cache'
        cache.mkdir()
        sources = [cache / f'{name}_b.metal' for name in ('a', 'b', 'c')]
        for src in sources:
            src.write_text(f'kernel void {src.stem}() {{}}')
        out = root / 'shader-libs'
        outputs = [out / (libraries.digest(src) + '.metallib') for src in sources]
        manifest = out / 'libraries-manifest.json'
        compiled = []

        def run(compiler, options=libraries.METAL_FLAGS):
            def compile_shader(cmd, **_):
                compiled.append(cmd[-1])
                cmd[-2].write_bytes(f'{compiler} made {cmd[-1].stem}'.encode())
                return subprocess.CompletedProcess(cmd, 0)

            compiled.clear()
            argv = ['build_shader_libs.py', '--cache', str(cache), '--out', str(out), '--jobs', '1']
            with (mock.patch.object(sys, 'argv', argv),
                  mock.patch.object(libraries, 'metal_compiler', return_value=('metal', compiler, {})),
                  mock.patch.object(libraries, 'METAL_FLAGS', options),
                  mock.patch.object(libraries, 'GameSlot', return_value=contextlib.nullcontext()),
                  mock.patch.object(libraries.subprocess, 'run', side_effect=compile_shader),
                  self.assertRaises(SystemExit) as result):
                libraries.main()
            self.assertEqual(result.exception.code, 0)

        run('first compiler')
        self.assertCountEqual(compiled, sources)
        original = manifest.read_bytes()
        unchanged = outputs[0].stat()
        run('new compiler')
        self.assertEqual(compiled, [])
        self.assertEqual(manifest.read_bytes(), original)
        self.assertTrue((out / 'compiler.txt').read_text().startswith('new compiler '))
        self.assertEqual(list(root.glob('shader-libs.previous-*')), [])

        outputs[1].unlink()
        outputs[2].write_bytes(b'corrupt output')
        run('new compiler')
        self.assertCountEqual(compiled, sources[1:])
        files = json.loads(manifest.read_text())['files']
        self.assertEqual(files, {path.name: libraries.digest(path) for path in outputs})
        self.assertEqual(libraries.file_identity(outputs[0].stat()), libraries.file_identity(unchanged))

        run('new compiler', [*libraries.METAL_FLAGS, '-g'])
        self.assertCountEqual(compiled, sources)
        (previous,) = root.glob('shader-libs.previous-*')
        self.assertEqual((previous / outputs[0].name).stat().st_ino, unchanged.st_ino)
        self.assertNotEqual(outputs[0].stat().st_ino, unchanged.st_ino)

        options = [*libraries.METAL_FLAGS, '-g']
        for compiler_field in (42, None):
            with self.subTest(compiler_field=compiler_field):
                data = json.loads(manifest.read_text())
                if compiler_field is None:
                    del data['compiler']
                    (out / 'compiler.txt').unlink()
                else:
                    data['compiler'] = compiler_field
                manifest.write_text(json.dumps(data))
                run('current compiler', options)
                self.assertCountEqual(compiled, sources)
                self.assertEqual(json.loads(manifest.read_text())['compiler'], ' '.join(['current compiler', *options]))

    def test_default_only_rebuild_keeps_verified_recorded_library(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);cache=root/'cache';cache.mkdir();out=root/'libs';out.mkdir()
            source=cache/'fixture_b.metal';source.write_text('kernel void main0() {}')
            base=out/(libraries.digest(source)+'.metallib');base.write_bytes(b'default fixture')
            recorded=out/('a'*64+'.metallib');recorded.write_bytes(b'recorded binding fixture')
            damaged=out/('b'*64+'.metallib');damaged.write_bytes(b'changed after verification')
            identity=' '.join(['fixture',*libraries.METAL_FLAGS])
            (out/'compiler.txt').write_text(identity)
            expected={p.name:libraries.digest(p)for p in (base,recorded)}
            (out/'libraries-manifest.json').write_text(json.dumps(dict(
                compiler=identity,files={**expected,damaged.name:'0'*64})))
            with mock.patch.object(sys,'argv',['build_shader_libs.py','--cache',str(cache),'--out',str(out)]), \
                 mock.patch.object(libraries,'metal_compiler',return_value=('unused','fixture',{})), \
                 mock.patch.object(libraries,'GameSlot',return_value=contextlib.nullcontext()), \
                 mock.patch.object(libraries.subprocess,'run') as compile_call:
                with self.assertRaises(SystemExit) as result:
                    libraries.main()
                self.assertEqual(result.exception.code,0)
                compile_call.assert_not_called()
            manifest=json.loads((out/'libraries-manifest.json').read_text())
            self.assertTrue(manifest['complete'])
            self.assertEqual(manifest['files'],expected)

    def test_an_update_that_compiles_nothing_reads_no_library(self):
        """2026-11-16 (user: "极速更新 还是 太慢"): with nothing to compile, every library was read again for the manifest (most
        of the step's 41 s). A second run over unchanged libraries now reads none and writes the same manifest."""
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);cache=root/'cache';cache.mkdir();out=root/'libs';out.mkdir()
            source=cache/'fixture_b.metal';source.write_text('kernel void main0() {}')
            base=out/(libraries.digest(source)+'.metallib');base.write_bytes(b'default fixture')
            recorded=out/('a'*64+'.metallib');recorded.write_bytes(b'recorded binding fixture')
            identity=' '.join(['fixture',*libraries.METAL_FLAGS])
            (out/'compiler.txt').write_text(identity)
            expected={p.name:libraries.digest(p)for p in (base,recorded)}
            (out/'libraries-manifest.json').write_text(json.dumps(dict(compiler=identity,files=expected)))
            def run():
                with mock.patch.object(sys,'argv',['build_shader_libs.py','--cache',str(cache),'--out',str(out)]), \
                     mock.patch.object(libraries,'metal_compiler',return_value=('unused','fixture',{})), \
                     mock.patch.object(libraries,'GameSlot',return_value=contextlib.nullcontext()), \
                     mock.patch.object(libraries.subprocess,'run') as compile_call, \
                     mock.patch.object(libraries,'digest',side_effect=libraries.digest) as read:
                    with self.assertRaises(SystemExit) as result:
                        libraries.main()
                    self.assertEqual(result.exception.code,0)
                    compile_call.assert_not_called()
                    return [c.args[0].name for c in read.call_args_list if c.args[0].suffix=='.metallib']
            run()   # the first run checks them and records them (libraries-verified.json)
            self.assertEqual(run(),[])   # the second reads none of them
            self.assertEqual(json.loads((out/'libraries-manifest.json').read_text())['files'],expected)


if __name__=='__main__':
    unittest.main()
