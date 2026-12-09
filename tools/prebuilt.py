"""Build or reuse the two Ocarina programs shipped in the Launcher's source archive.

The release checks the build inputs before reusing binaries. Players' builds check the manifest's source commit,
binary digests and runtime entitlements. MNG_PREBUILT_ONLY=1 forbids falling back to a local compile.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

FOLDER = '.prebuilt'
SCHEMA = 1
def runtime_name(version):
    """The program games/totk/Makefile makes for a version (build/<name>), and its name in the folder."""
    return 'totk-native' if version == 'v0' else f'totk-native-{version}'


# Ocarina of Time's runtime and its pool sources reader (games/oot/Makefile: made from the repository alone, nothing of
# the game; user 2026-11-22: "时之笛的运行时改成发布时编好"). Its build still compiles the game's shader libraries with
# Xcode's Metal compiler (classify.oot_needs_metal): those are made from the player's game files.
OOT_PROGRAMS = {'oot-native': 'oot-native', 'oot-pool-sources-list': 'pool-sources-list'}   # name here: name in build/
NAMES = tuple(OOT_PROGRAMS)

# The runtimes map the game's code into executable memory at start (games/totk/runtime/loader.c seal: mprotect to
# PROT_EXEC). A process signed with the hardened runtime that does this without the entitlements that permit it is killed
# by macOS (SIGKILL, exit 137), so a runtime signed hardened but without them fails every build's runtime probe: the
# update dies with "the new runtime does not load the app's game files". These are the runtimes (not spirv-cross, the
# warm-up tool, hactool or the pool-sources list, which map no guest code) and the entitlements they need.
RUNTIME_NAMES = ('oot-native',)
RUNTIME_SIGN_OPTIONS = ('--force', '--sign', '-', '--options', 'runtime')
RUNTIME_ENTITLEMENTS = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.security.cs.allow-jit</key><true/>
<key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
</dict></plist>'''

OOT_DIR = 'games/oot'
BUILD_TARGET = 'runtime'
# Hash the bytes clang sees, including symlink targets in the shared graphics and runtime trees.
BUILD_INPUTS = ('Makefile', 'runtime', 'app/launcher.m', 'tools/pool_sources_list.m',
                'third_party/d2r_gfx', 'third_party/smaa', '../totk/third_party/smaa')
CODEC_LIBRARIES = (('OPUS_PREFIX', 'libopus.a'), ('VPX_PREFIX', 'libvpx.a'), ('DAV1D_PREFIX', 'libdav1d.a'))
BUILD_ENV = ('NATIVE_OPT', 'MACOSX_DEPLOYMENT_TARGET', 'SDKROOT', 'DEVELOPER_DIR', 'TOOLCHAINS')
# These can import makefiles, headers, libraries or other tools from outside the input trees.
EXTERNAL_BUILD_ENV = ('MAKEFLAGS', 'MAKEFILES', 'MFLAGS', 'GNUMAKEFLAGS', 'CPATH', 'C_INCLUDE_PATH',
                      'CPLUS_INCLUDE_PATH', 'OBJC_INCLUDE_PATH', 'OBJCPLUS_INCLUDE_PATH', 'LIBRARY_PATH',
                      'COMPILER_PATH', 'CCC_OVERRIDE_OPTIONS', 'LD_PRELOAD', 'LD_LIBRARY_PATH')


class Missing(Exception):
    """A compile MNG_PREBUILT_ONLY=1 forbids."""


def only():
    return os.environ.get('MNG_PREBUILT_ONLY') == '1'


def commit_of(source):
    try:
        return (Path(source) / '.mng-source-commit').read_text().strip() or None
    except (OSError, ValueError):
        return None


def manifest(source):
    """The folder's manifest when it belongs to this source (same commit), else None."""
    try:
        data = json.loads((Path(source) / FOLDER / 'manifest.json').read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('files'), dict):
        return None
    commit = commit_of(source)
    return data if commit and data.get('commit') == commit else None


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


_MACHO_MAGICS = (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca',
                 b'\xfe\xed\xfa\xcf', b'\xfe\xed\xfa\xce')


def runtime_signature_ok(path, *, release=False):
    """True when a runtime binary may map guest code: it is not signed with the hardened runtime without the
    entitlements that permit it (com.apple.security.cs.allow-jit and allow-unsigned-executable-memory). The release signs
    these (build); the Launcher's own Developer ID re-signing of the source it ships must keep the entitlements, else
    every update is killed at its runtime probe (SIGKILL, exit 137). A file that is not a Mach-O (a test's stand-in) is
    left alone."""
    with open(path, 'rb') as f:
        if f.read(4) not in _MACHO_MAGICS:
            return not release
    r = subprocess.run(['codesign', '-d', '--verbose=2', str(path)], capture_output=True, text=True)
    if r.returncode != 0:
        return not release
    flags = next((ln for ln in (r.stdout + r.stderr).splitlines() if 'flags=' in ln), '')
    if 'runtime' not in flags:
        return not release   # A locally built runtime may run without hardened runtime flags.
    if release and 'Signature=adhoc' not in (r.stdout + r.stderr).splitlines():
        return False
    r = subprocess.run(['codesign', '-d', '--xml', '--entitlements', '-', str(path)], capture_output=True)
    if r.returncode:
        return False
    try:
        ents = plistlib.loads(r.stdout)
    except (ValueError, plistlib.InvalidFileException):
        return False
    return isinstance(ents, dict) and all(ents.get(key) is True for key in (
        'com.apple.security.cs.allow-jit', 'com.apple.security.cs.allow-unsigned-executable-memory',
    ))


def program(source, name):
    """The prebuilt program `name` of this source, its digest checked (and a runtime's signature: it must not be the
    hardened runtime without the entitlements its mapped guest code needs), or None."""
    data = manifest(source)
    entry = (data or {}).get('files', {}).get(name)
    path = Path(source) / FOLDER / name
    if not isinstance(entry, dict) or not path.is_file() or _sha256(path) != entry.get('sha256'):
        return None
    if name in RUNTIME_NAMES and not runtime_signature_ok(path):
        return None
    return path


def place(source, name, dest, why=''):
    """Put the prebuilt `name` at dest (executable) and say so; False when there is none, so the caller compiles. With
    MNG_PREBUILT_ONLY=1 a missing one raises Missing instead."""
    path = program(source, name)
    if path is None:
        if only():
            raise Missing(f'{name}: no prebuilt program for this source (MNG_PREBUILT_ONLY=1){": " + why if why else ""}')
        return False
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.prebuilt-partial')
    shutil.copy2(path, tmp)
    os.chmod(tmp, 0o755)
    os.replace(tmp, dest)
    print(f'   {name}: the release\'s prebuilt program (no compile)', flush=True)
    return True


def keep_placed(source, name, dest):
    """place(), but a dest already holding the same bytes is left as it is (its time too, so what make builds from it
    is not made again); True when the release's program is there."""
    path = program(source, name)
    if path is None:
        return place(source, name, dest)
    dest = Path(dest)
    if dest.is_file() and _sha256(dest) == _sha256(path):
        print(f'   {name}: the release\'s prebuilt program (already in place)', flush=True)
        return True
    return place(source, name, dest)


def complete(source):
    """Every program is there for this source: a build of any game needs no compiler (build_app.prerequisites)."""
    return all(program(source, n) is not None for n in NAMES)


def compiler_needed(what):
    """A compile is about to run: allowed, unless MNG_PREBUILT_ONLY=1."""
    if only():
        raise Missing(f'{what}: would compile, which MNG_PREBUILT_ONLY=1 forbids')


def _input_hashes(path):
    if path.is_dir():
        return {child.name: _input_hashes(child) for child in sorted(path.iterdir())}
    return _sha256(path)


def _build_fingerprint(source, libraries, env):
    """Return None if the inputs cannot be established. The build can still proceed without reuse."""
    if (any(env.get(name) for name in EXTERNAL_BUILD_ENV) or any(name.startswith('DYLD_') for name in env)
            or env.get('NATIVE_OPT', '-O2') not in ('', '-O0', '-O1', '-O2', '-O3', '-Os', '-Oz', '-Og', '-Ofast')):
        return None

    def tool(*args):
        return subprocess.check_output(args, env=env, stderr=subprocess.STDOUT, timeout=15, text=True).strip()

    try:
        tools = {}
        for name in ('make', 'xcrun', 'codesign'):
            path = shutil.which(name, path=env.get('PATH'))
            if path is None:
                return None
            tools[name] = [path, _sha256(path)]
        inputs = {
            'source': {name: _input_hashes(source / OOT_DIR / name) for name in BUILD_INPUTS},
            'codecs': {lib.name: [_sha256(lib), _input_hashes(lib.parent.parent / 'include')] for lib in libraries},
            'target': [OOT_DIR, BUILD_TARGET, OOT_PROGRAMS, RUNTIME_NAMES],
            'env': {name: env[name] for name in BUILD_ENV if name in env},
            'architecture': os.uname().machine,
            'tools': tools,
            'xcode': tool('xcodebuild', '-version'),
            'sdk': [tool('xcrun', '--show-sdk-' + field) for field in ('path', 'version', 'build-version')],
            'clang': tool('xcrun', 'clang', '--version'),
            'linker': tool('xcrun', 'ld', '-v'),
            'signing': [RUNTIME_SIGN_OPTIONS, RUNTIME_ENTITLEMENTS],
        }
    except (OSError, subprocess.SubprocessError, RecursionError, UnicodeError):
        return None
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def _verify_release(folder, macho_minos, expected=None):
    files = {}
    for name in NAMES:
        path = folder / name
        info = path.stat()
        entry = {'sha256': _sha256(path), 'bytes': info.st_size}
        if expected is not None and entry != expected.get(name):
            raise ValueError(f'{name}: prebuilt file does not match its manifest')
        signature = subprocess.run(['codesign', '--verify', '--strict', str(path)], capture_output=True)
        if not info.st_mode & 0o111 or signature.returncode:
            raise ValueError(f'{name}: invalid prebuilt executable or signature')
        if name in RUNTIME_NAMES and not runtime_signature_ok(path, release=True):
            raise ValueError(f'{name}: expected an ad hoc hardened runtime signature with guest code entitlements')
        files[name] = entry
    macho_minos.require_supported([folder / name for name in NAMES])
    return files


def _reuse_release(previous, data, fingerprint, stage, macho_minos):
    if fingerprint is None or not data or data.get('build_fingerprint') != fingerprint:
        return None
    try:
        for name in NAMES:
            path = previous / name
            if path.is_symlink() or not path.is_file():
                return None
            shutil.copy2(path, stage / name)
        return _verify_release(stage, macho_minos, data['files'])
    except (OSError, ValueError) as error:
        print(f'   Previous prebuilt programs failed verification; rebuilding ({error})', flush=True)
        return None


def _compile_release(source, stage, build_app, env):
    logs = Path(tempfile.mkdtemp(prefix='mng-prebuilt-logs-'))
    jobs = str(os.cpu_count() or 4)
    with tempfile.TemporaryDirectory(prefix='mng-prebuilt-oot-') as work:
        ent = Path(work) / 'runtime.entitlements'
        ent.write_text(RUNTIME_ENTITLEMENTS)
        build_app.run(['make', '-C', source / OOT_DIR, f'-j{jobs}', f'WORK={work}', BUILD_TARGET],
                      logs / 'oot.log', env=env)
        for name, made in OOT_PROGRAMS.items():
            shutil.copy2(Path(work) / 'build' / made, stage / name)
            if name in RUNTIME_NAMES:
                build_app.run(['codesign', *RUNTIME_SIGN_OPTIONS, '--entitlements', ent, stage / name],
                              logs / f'{name}-sign.log', env=env)
    shutil.rmtree(logs)


def build(source, reuse_from=None):
    """Prepare a disposable release source's .prebuilt folder, optionally using a previous source folder."""
    source = Path(source).resolve()
    commit = commit_of(source)
    if not commit:
        raise SystemExit(f'{source}: no .mng-source-commit; build in a copy of the commit the release ships')
    sys.path.insert(0, str(source))
    os.environ['MNG_REPO'] = str(source)
    import build_app   # this source's own build code
    from tools import macho_minos
    build_app.codec_libraries('macos')
    env = dict(os.environ)
    libraries = [Path(env[prefix]) / 'lib' / name for prefix, name in CODEC_LIBRARIES]
    macho_minos.require_supported(libraries)
    fingerprint = _build_fingerprint(source, libraries, env)
    out = source / FOLDER
    with (source / '.mng-source-commit').open() as marker, tempfile.TemporaryDirectory(dir=source) as temp:
        # Serialize rebuilds of one source snapshot without leaving a lock file in the archive.
        fcntl.flock(marker, fcntl.LOCK_EX)
        stage = Path(temp) / FOLDER
        stage.mkdir()
        files = _reuse_release(out, manifest(source), fingerprint, stage, macho_minos)
        if files is None and reuse_from is not None:
            previous = Path(reuse_from)
            files = _reuse_release(previous / FOLDER, manifest(previous), fingerprint, stage, macho_minos)
        if files is None:
            _compile_release(source, stage, build_app, env)
            files = _verify_release(stage, macho_minos)
        else:
            print(f'   Reused {len(files)} verified prebuilt programs (same build inputs)', flush=True)
        data = {'schema': SCHEMA, 'commit': commit, 'files': files, 'build_fingerprint': fingerprint}
        (stage / 'manifest.json').write_text(json.dumps(data, indent=1) + '\n')
        if out.is_symlink() or out.is_file():
            out.unlink()
        elif out.exists():
            shutil.rmtree(out)
        stage.rename(out)
    print(f'{len(files)} prebuilt programs for {commit[:12]} in {out}', flush=True)
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['build'])
    parser.add_argument('source', type=Path)
    parser.add_argument('--reuse-from', type=Path, help='previous source folder carrying .prebuilt')
    args = parser.parse_args()
    try:
        build(args.source, args.reuse_from)
    except ValueError as error:
        raise SystemExit(str(error)) from None
