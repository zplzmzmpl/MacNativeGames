#!/usr/bin/env python3
"""Build Ocarina of Time v131072 from your own Switch 2 export.

The input is a .nup or a directory with base/ and updates/131072/.
Use --work to choose the build cache and -o for the final app.
The macOS build needs Xcode with the Metal toolchain.
See games/oot/docs/install.md for the build and Launcher update instructions.
"""

import argparse, concurrent.futures, contextlib, ctypes, errno, fcntl, glob, hashlib, itertools, json, os, platform, plistlib, shutil, stat, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path

REPO = Path(__file__).resolve().parent
GAME = REPO / 'games/totk'
sys.path.insert(0, str(GAME/'scripts'))
import mod_folder                  # noqa: E402  the player's RomFS mod folder: replaced only when --install-mod-romfs is given
EXPECTED = json.loads((GAME / 'assets/expected-v1.0.0.json').read_text())
UPDATED121 = json.loads((GAME / 'assets/expected-v1.2.1.json').read_text())
UPDATED143 = json.loads((GAME / 'assets/expected-v1.4.3.json').read_text())
VERSIONS = {'v0': EXPECTED, 'v121': UPDATED121, 'v143': UPDATED143}   # 1.1.2 (v112) removed 2026-11-02
UPDATES = ('v121', 'v143')
# Breath of the Wild (games/botw; botw.md in the Tears of the Kingdom project): 1.6.0 as one card image with the base game, the
# update and the add-on content; 1.9.0 as a base NSP plus the 1.9.0 update NSP, or a card image holding that update. The game is
# chosen by the title IDs of the NCAs in the game file, never by its name.
BOTW = REPO / 'games/botw'
BOTW_LIST = BOTW / 'assets/shader_list.tsv'
TITLES = {'0100F2C0115B6000': 'totk', '01007EF00011E000': 'botw'}
# Per game: app name, bundle identifier, executable name (= the player's data folder under
# ~/Library/Application Support/MacNativeGames, games/totk/runtime/game_version.h GAME_FOLDER)
APPS = {'totk': ('Tears of the Kingdom', 'org.macnativegames.totk', 'TOTK'), 'botw': ('Breath of the Wild', 'org.macnativegames.botw', 'BotW')}
# Switch 2 games (docs/ns2-port.md), built from a dump folder (base/, updates/<version>/ with exefs/ and romfs/, as Switch 2
# dumpers write it; no keys): the title ID in its main.npdm picks the game. Per game: the work folder name of its version
# (runtime/game_version.h TOTK_GAME_DIR), its repository folder (expected values, shared shader list) and the defines
# its launcher is compiled with. The app's executable is the player's data folder name (game_version.h GAME_FOLDER).
NS2 = {}


def ns2_game(version):
    """The Switch 2 game of a version folder name, or None."""
    return next((g for g in NS2.values() if g['version'] == version), None)
HACTOOL = ('https://github.com/SciresM/hactool.git', '1d64a83450e025622f3468c28fc4164dad2c5ef6')
APP_NAME = 'Tears of the Kingdom'
IOS_APP_NAME = 'TOTK'   # the iPhone / iPad home screen name: "Tears of the Kingdom" was cut to "Tears of the…" (user 2026-10-22)
BUNDLE_ID = 'org.macnativegames.totk'
# The languages the runtime gives the game (games/totk/runtime/services.c desired_language), as Info.plist
# CFBundleLocalizations: macOS offers a per-app language in System Settings only for an app that lists them.
# pt-BR only where the RomFS has the official USpt text (the 1.4.3 build, Breath of the Wild 1.9.0).
GAME_LANGUAGES = ('en', 'ja', 'fr', 'de', 'es', 'it', 'nl', 'ru', 'ko', 'zh-Hans', 'zh-Hant')
LSREGISTER = '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister'
# Pinned upstream sources fetched at build time (repository, commit)
SPIRV_CROSS = ('https://github.com/KhronosGroup/SPIRV-Cross.git', 'aa217aeb6c9f0ace7a0ab233b28807edf45eb165')
# The spirv-cross program: the sources and flags of SPIRV-Cross's own CMake Release build of it, so no cmake is needed
SPIRV_CROSS_SOURCES = ('main.cpp', 'spirv_cfg.cpp', 'spirv_cpp.cpp', 'spirv_cross.cpp', 'spirv_cross_parsed_ir.cpp',
                       'spirv_cross_util.cpp', 'spirv_glsl.cpp', 'spirv_hlsl.cpp', 'spirv_msl.cpp', 'spirv_parser.cpp',
                       'spirv_reflect.cpp')
SPIRV_CROSS_FLAGS = ('-O3', '-DNDEBUG', '-std=c++11', '-arch', 'arm64', '-Wno-deprecated-declarations')
# Homebrew first; then the folder of the running interpreter (the Python uv selected, or an activated virtual environment),
# last so that a system Python's /usr/bin never shadows the Homebrew tools for the build's subprocesses.
TOOL_PATHS = ['/opt/homebrew/bin', '/usr/local/bin', str(Path(sys.executable).parent)]


def contrib_folder():
    """<clone>/shader-list-contribution (MNG_CONTRIB_FOLDER overrides): the Mac's contribution file (app/launcher.m
    contrib_file), which the game contributes over HTTPS when the player lets it. Made at build time if missing."""
    folder = Path(os.environ.get('MNG_CONTRIB_FOLDER') or REPO / 'shader-list-contribution')
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# The Mac agent an iOS build installed until 2026-11-10 (ios/tools/shader_contrib_watch.py): while an iPhone / iPad was
# connected it asked to send the device's shaders in a GitHub issue. The devices contribute over HTTPS on their own now
# (totk_contrib_upload.h), and the script is gone, so a build takes the agent off.
DEVICE_REMINDER_LABEL = 'org.macnativegames.totk.ios-shader-contrib'
DEVICE_REMINDER = Path.home() / f'Library/LaunchAgents/{DEVICE_REMINDER_LABEL}.plist'


def remove_device_reminder():
    if not DEVICE_REMINDER.exists():
        return
    subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{DEVICE_REMINDER_LABEL}'], capture_output=True)
    DEVICE_REMINDER.unlink(missing_ok=True)
    say('   removed the old Mac reminder for iPhone / iPad shader contributions: the devices contribute on their own now')


# Nintendo's public ACID signing key (generation 0): a dump's main.npdm is genuine when this key verifies
# its ACID signature, which is the check the Horizon loader itself makes before it starts a title
# (Atmosphere libraries/libstratosphere/source/fssystem/fssystem_crypto_configuration.cpp).
NINTENDO_ACID_MODULUS = bytes.fromhex(
    'DDC8DDF24E6DF0CA9EC75DC77BADFE7D238969B6F206A20288E15591ABCB4D50'
    '2EFC9D9476D64CD8FF10FA5E930AB457AC51C71666F41A54C2C5043D1BFE3020'
    '8AAC6F6FF5C7B668B8C9406B42AD1121E78BE9750186E4489B0A0AF87FE887F2'
    '8201E6A30FE466AE833F4E9F5E0130A400B99AAE5F03CC1860E5EF3B5E1516FE'
    '1C8278B52F477C0666885D35A2672010E76C4368D3E45A682A5AE26D73B03153'
    '1C200944F51A9D22BE12A17711E2A1CD409AA28B609BEFA0D34863A2F8A32C08'
    '56522E6019675AA79FDC3F3F692B316AB7884A148480333C9D44B73F4CE175EA'
    '37EAE81E7C77B7C61AA2F09F1061CD7B5B324C37EFB17168530AED517D3522FD'
)


class BuildError(Exception):
    pass


def say(msg):
    print(f'[{time.strftime("%H:%M:%S")}] {msg}', flush=True)


def run(cmd, log, cwd=None, env=None, quiet=True):
    """Run a step with its whole output in log; on failure show the end of it. quiet: a line a minute instead of the output."""
    cmd = [str(c) for c in cmd]
    log.parent.mkdir(parents=True, exist_ok=True)
    done = threading.Event()

    def beat():
        t0 = time.time()
        while not done.wait(60):
            say(f'   ... still running ({(time.time() - t0) / 60:.0f} min)')
    if quiet:
        threading.Thread(target=beat, daemon=True).start()
    try:
        with open(log, 'w') as f:
            p = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
    finally:
        done.set()
    if p.returncode:
        tail = log.read_text(errors='replace').splitlines()[-25:]
        raise BuildError(f'{command_name(cmd)} failed (exit {p.returncode}); '
                         f'full output: {log}\n' + '\n'.join(tail))


def command_name(cmd):
    if isinstance(cmd, (list, tuple)):
        if len(cmd) > 1 and Path(cmd[0]).name.startswith('python'):
            return Path(cmd[1]).name
        cmd = cmd[0]
    return Path(cmd).name


@contextlib.contextmanager
def port_errors():
    """Convert errors from OoT's build and update steps to the Launcher's ERROR line."""
    try:
        yield
    except (ValueError, OSError) as error:
        raise BuildError(str(error)) from error
    except subprocess.CalledProcessError as error:
        raise BuildError(f'{command_name(error.cmd)} failed (exit {error.returncode}); its output is above') from error


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def file_identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def read_json_dict(path):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json_atomic(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}-', delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(json.dumps(value, separators=(',', ':')).encode() + b'\n')
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def verification_records(path):
    record = read_json_dict(path)
    files = record.get('files')
    return files if record.get('schema') == 1 and isinstance(files, dict) else {}


class VerificationStats:
    def __init__(self):
        self.stat_calls = self.hits = self.hashes = self.ctime_only = 0
        self.stat_time = self.hash_time = 0.0


def checked_file_record(path, expected, prior, *, stats=None):
    """A verified identity and digest, or None for a missing or mismatched file."""
    if stats is None:
        stats = VerificationStats()
    try:
        stats.stat_calls += 1
        start = time.monotonic()
        try:
            info = path.stat()
        finally:
            stats.stat_time += time.monotonic() - start
        if not stat.S_ISREG(info.st_mode):
            return None
        entry = file_identity(info) + [expected]
        if entry == prior:
            stats.hits += 1
            return entry
        # Dropping old hard links can change ctime alone. This still needs a full digest.
        if isinstance(prior, list) and prior[:4] == entry[:4] and prior[5:] == entry[5:]:
            stats.ctime_only += 1
        stats.hashes += 1
        start = time.monotonic()
        try:
            return entry if sha256(path) == expected else None
        finally:
            stats.hash_time += time.monotonic() - start
    except FileNotFoundError:
        return None


def verify_files(folder, expected, label, *, record=None):
    record = record or folder.with_name(folder.name + '.verified.json')
    count = len(expected)
    start = time.monotonic()
    known = verification_records(record)
    read_time = time.monotonic() - start
    stats = VerificationStats()
    verified = {}
    write_start = None
    complete = False
    try:
        for name, digest in expected.items():
            if Path(name).name != name:
                raise ValueError(f'damaged {label}: {name}')
            entry = checked_file_record(folder / name, digest, known.get(name), stats=stats)
            if not entry:
                raise ValueError(f'damaged {label}: {name}')
            verified[name] = entry
        if verified != known:
            write_start = time.monotonic()
            write_json_atomic(record, {'schema': 1, 'files': verified})
        complete = True
    finally:
        end = time.monotonic()
        write_time = end - write_start if write_start is not None else 0
        print(f'   {label} verification: files={count} stat={stats.stat_calls} stat_s={stats.stat_time:.3f} '
              f'hits={stats.hits} fallback_sha256={stats.hashes} ctime_only={stats.ctime_only} hash_s={stats.hash_time:.3f} '
              f'record_entries={len(known)} read_s={read_time:.3f} writes={int(complete and write_start is not None)} '
              f'write_s={write_time:.3f} total_s={end-start:.3f} complete={int(complete)}', flush=True)


def seed_digests(seed):
    """name -> SHA-256 for the seed files whose identity (device, inode, size, modification and change time) is still the
    one prepare_shader_seed.py recorded when it checked them (<seed>.verified.json, its verified_digests). Hashing all
    65,436 files in each packaging took tens of seconds (2026-10-21); a changed file is hashed as before."""
    try:
        record = json.loads(seed.with_name(seed.name + '.verified.json').read_text())
        if record.get('schema') != 1:
            return {}
        known = {}
        for name, entry in record['files'].items():
            try:
                s = os.stat(seed / name)
            except OSError:
                continue
            if Path(name).name == name and entry[:-1] == [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]:
                known[name] = entry[-1]
        return known
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def seed_sha256(seed, name, known):
    return known.get(name) or sha256(seed / name)


def check(what, got, want):
    if got != want:
        raise BuildError(f'{what}: SHA-256 {got[:16]}... is not the expected {want[:16]}... '
                         f'(is this the supported game version, and the dump complete?)')




# ---- genuine dumps ----
def _mgf1_sha256(seed, length):
    blocks = b''
    for counter in range((length + 31) // 32):
        blocks += hashlib.sha256(seed + counter.to_bytes(4, 'big')).digest()
    return blocks[:length]


def _pss_sha256_valid(signature, modulus, message):
    """RSA-2048 PSS/SHA-256 (32-byte salt, MGF1-SHA256), the scheme of an ACID block's signature."""
    size = len(modulus)
    if size < 256 or len(signature) != size:
        return False
    modulus_number = int.from_bytes(modulus, 'big')
    number = int.from_bytes(signature, 'big')
    if number >= modulus_number:
        return False
    encoded = pow(number, 0x10001, modulus_number).to_bytes(size, 'big')
    if encoded[-1] != 0xBC:
        return False
    hashed, mask = encoded[size - 33:size - 1], _mgf1_sha256(encoded[size - 33:size - 1], size - 33)
    db = bytes([(encoded[0] ^ mask[0]) & 0x7F]) + bytes(a ^ b for a, b in zip(encoded[1:size - 33], mask[1:]))
    if db[:-33].strip(b'\x00') or db[-33] != 0x01:
        return False
    return hashlib.sha256(b'\x00' * 8 + hashlib.sha256(message).digest() + db[-32:]).digest() == hashed


def npdm_signed(path):
    """True when the npdm's ACID block carries a valid Nintendo signature over its own access control.

    The pinned SHA-256 identifies the reference dump; the signature identifies every genuine dump of the
    version, which is why this is the one ExeFS file that does not have to match byte for byte.
    """
    data = path.read_bytes()
    if len(data) < 0x80 or data[:4] != b'META' or int.from_bytes(data[0x04:0x08], 'little') != 0:
        return False
    acid, acid_size = struct.unpack_from('<II', data, 0x78)
    if acid_size < 0x200 or acid + acid_size > len(data) or data[acid + 0x200:acid + 0x204] != b'ACID':
        return False
    size = struct.unpack_from('<I', data, acid + 0x204)[0]
    if size < 0x100 or acid + 0x100 + size > len(data):
        return False
    return _pss_sha256_valid(data[acid:acid + 0x100], NINTENDO_ACID_MODULUS, data[acid + 0x100:acid + 0x100 + size])


def npdm_program_id(path):
    """The program ID in a well-formed npdm's ACI0 block (16 upper-case hex digits), else None."""
    data = path.read_bytes()
    if len(data) < 0x80 or data[:4] != b'META':
        return None
    aci, aci_size = struct.unpack_from('<II', data, 0x70)
    if aci_size < 0x20 or aci + aci_size > len(data) or data[aci:aci + 4] != b'ACI0':
        return None
    return f'{struct.unpack_from("<Q", data, aci + 0x10)[0]:016X}'


def npdm_kind(path, title):
    """How a main.npdm that is not the reference dump's file is accepted: 'signed' (Nintendo's ACID signature: another
    genuine dump), 'resigned' (a well-formed npdm of this title whose ACID a dump tool signed again, as tools that change
    an NCA's key generation do), else None. The game never reads main.npdm here, and the code modules are checked by
    hash, so a re-signed one is accepted only alongside matching code (exefs_matches, step_code)."""
    if npdm_signed(path):
        return 'signed'
    return 'resigned' if npdm_program_id(path) == title.upper() else None


def exefs_matches(exefs, expected, title):
    """True when the extracted ExeFS holds the expected code modules and a main.npdm of this version (npdm_kind)."""
    for name, digest in expected.items():
        if name != 'main.npdm' and (not (exefs / name).is_file() or sha256(exefs / name) != digest):
            return False
    npdm = exefs / 'main.npdm'
    return 'main.npdm' not in expected or (npdm.is_file() and (sha256(npdm) == expected['main.npdm'] or npdm_kind(npdm, title) is not None))


def _bfttf_valid(path):
    """A structurally valid shared font, by the same size check scripts/extract_shared_fonts.py makes."""
    data = path.read_bytes()
    if len(data) < 12:
        return False
    magic, size = struct.unpack_from('>II', data)
    key = magic ^ 0x7f9a0218
    if (size ^ key) + 8 != len(data):
        return False
    return struct.unpack_from('>I', data, 8)[0] ^ key in (0x00010000, 0x4F54544F)


# ---- prerequisites ----
def sdk_major(version):
    """26 for '26.0' (xcrun --show-sdk-version); 0 when it says nothing readable."""
    head = version.split('.')[0]
    return int(head) if head.isdigit() else 0


def prerequisites(args):
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise BuildError('needs a Mac with Apple silicon')
    major = int(platform.mac_ver()[0].split('.')[0] or 0)
    if major < 26:
        raise BuildError(f'needs macOS 26 or later (Metal 4); this is macOS {platform.mac_ver()[0]}')
    if compile_free(args):
        say('   this source has the release\'s prebuilt programs (tools/prebuilt.py): no developer tools needed')
    else:
        developer_tools(args)
    py = next((p for p in (shutil.which(n, path=os.pathsep.join(TOOL_PATHS)) for n in ('python3.14', 'python3.15')) if p), None)
    if not py:
        raise BuildError('Python 3.14 not found (the build reads zstd with the standard library): install it from '
                         'https://www.python.org/downloads/macos/ (or brew install python@3.14)')
    return Path(py)


def compile_free(args):
    """A Mac build of this source compiles nothing (tools/prebuilt.py: every program is the release's): it needs no
    command line tools, and none of their programs (xcrun, git, make) is run, since on a Mac without them each asks to
    install them."""
    return getattr(args, 'platform', 'macos') == 'macos' and prebuilt.complete(REPO)


def developer_tools(args):
    """The command line tools a build that compiles needs, and the codec libraries it links."""
    if subprocess.run(['xcrun', '--find', 'clang'], capture_output=True).returncode:
        raise BuildError('the Xcode command line tools are missing: xcode-select --install')
    # Metal 4 and MetalFX frame interpolation come with the macOS 26 SDK: an older Xcode on macOS 26 passes the checks
    # here and the build stops minutes later at "cannot find protocol declaration for 'MTL4CommandBuffer'" (#2250)
    sdk = subprocess.run(['xcrun', '--show-sdk-version'], capture_output=True, text=True).stdout.strip()
    if sdk_major(sdk) < 26:
        raise BuildError(f'the developer tools use the macOS {sdk or "?"} SDK, which has no Metal 4; the build needs the macOS 26 '
                         'SDK or later. Update Xcode from the App Store, or use the command line tools: sudo xcode-select -s '
                         '/Library/Developer/CommandLineTools (if they are old too: sudo rm -rf /Library/Developer/CommandLineTools '
                         '&& xcode-select --install). xcode-select -p and xcrun --show-sdk-version show what is used')
    # SPIRV-Cross is C++: without the SDK's libc++ headers the build stops much later at "'string' file not found" (#41)
    cxx = subprocess.run(['xcrun', 'clang++', '-std=c++11', '-x', 'c++', '-fsyntax-only', '-'], input='#include <string>\n',
                         capture_output=True, text=True)
    if cxx.returncode:
        raise BuildError('clang++ finds no C++ standard library headers, so the developer tools or their SDK are incomplete. '
                         'With Xcode: sudo xcode-select -s /Applications/Xcode.app/Contents/Developer; with the command line '
                         'tools only: sudo rm -rf /Library/Developer/CommandLineTools && xcode-select --install '
                         f'(xcode-select -p and xcrun --show-sdk-path show what is used). clang++ said: {cxx.stderr.strip()[:300]}')
    if not shutil.which('git', path=os.pathsep.join(TOOL_PATHS + ['/usr/bin'])):
        raise BuildError('git not found: xcode-select --install')
    # update_runtime.py passes its own arguments, which have no --platform: a Mac update (fa394da8 read args.platform and
    # every express update of Tears of the Kingdom and Breath of the Wild stopped with AttributeError)
    codec_libraries(getattr(args, 'platform', 'macos'))


# The runtime links opus (the games' audio), libvpx (VP8 / VP9 videos) and, for Ocarina of Time, dav1d statically. The
# repository's tools/deps makes them from pinned sources once per Mac (pins in tools/deps/pins.py), the same for every
# game, so a build needs no Homebrew (user 2026-11-12: "玩家完全不用装 Homebrew", "全部 24 款，用共用的 tools/deps").
sys.path.insert(0, str(REPO))
import tools.deps as deps  # noqa: E402
import tools.prebuilt as prebuilt  # noqa: E402   the release's programs of this source: no compiler needed for them


def codec_libraries(target='macos'):
    """OPUS_PREFIX, VPX_PREFIX and DAV1D_PREFIX (installed static libraries and headers) in this process's environment,
    where every make of the build and of update_runtime.py reads them (games/totk/Makefile, games/oot/Makefile), and the
    pinned build tools first on its PATH (cmake too for an iPhone / iPad build, whose build_deps.py runs them). Made by
    tools/deps the first time (about two minutes), under its lock so two builds do not make them at once."""
    try:
        with deps.locked():
            tools = deps.build_tools(('meson', 'ninja') if target == 'macos' else ('meson', 'ninja', 'cmake'))
            os.environ.update(deps.env('opus', 'libvpx', 'dav1d'))
    except deps.DepsError as e:
        raise BuildError(str(e)) from None
    path = os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin').split(os.pathsep)
    os.environ['PATH'] = os.pathsep.join([str(tools)] + [part for part in path if part != str(tools)])
    return Path(os.environ['OPUS_PREFIX']), Path(os.environ['VPX_PREFIX'])


# ---- work folder ----
def git_fetch(url, commit, dst, log):
    if (dst / '.git').is_dir() and subprocess.run(['git', '-C', dst, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip() == commit:
        return
    if dst.is_symlink():
        dst.unlink()   # replace only the cache link, never its external target
    elif dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    run(['git', '-C', dst, 'init', '-q'], log)
    run(['git', '-C', dst, 'fetch', '-q', '--depth', '1', url, commit], log)
    run(['git', '-C', dst, 'checkout', '-q', 'FETCH_HEAD'], log)


def link(path, target):
    if path.is_symlink() or path.exists():
        if path.is_symlink() and path.resolve() == Path(target).resolve():
            return
        path.unlink() if path.is_symlink() else shutil.rmtree(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


# Game containers and keys a player keeps in a game folder of the checkout (games/botw/botw.xci, games/totk/prod.keys):
# the copy into the work folder leaves them out. They are read from where they are given, never from the copy, and a
# copy of a card image is 16 GB more on the disk and 16 GB more to checksum on every build. The extensions of the
# commit guard (.githooks), less the code modules.
GAME_FILE_SUFFIXES = ('.keys', '.nsp', '.nsz', '.xci', '.xcz', '.nca', '.ncz', '.tik')
# The build's own output in the work folder copy, which the source sync (prepare_work, rsync --delete) must leave alone:
# ios/Gen and the generated Xcode project are the iOS build's (ios/tools/build_ipa.py: its shader seed, the compiled
# library cache and the deps; 2026-11-13: deleted at every sync, so every iOS build compiled all its libraries again).
WORK_COPY_SKIP = ('extracted', 'rewritten', 'build', 'analysis', '.venv', 'tooling', 'user-data',
                  'ios/Gen', 'ios/project.generated.yml', 'ios/TOTKIOS.xcodeproj')


def game_file_excludes():
    """rsync patterns for GAME_FILE_SUFFIXES in any folder and any case (rsync matches case-sensitively)."""
    return [f'--exclude=*.{"".join(f"[{c.lower()}{c.upper()}]" for c in suffix[1:])}' for suffix in GAME_FILE_SUFFIXES]


def left_game_files(copy):
    """Game containers and keys in a work-folder copy, left there by a build before the copy skipped them."""
    found = []
    for root, dirs, files in os.walk(copy):
        if Path(root) == copy:
            dirs[:] = [d for d in dirs if d not in WORK_COPY_SKIP]   # the build's own output, not copied from the checkout
        found += [Path(root) / f for f in files if f.lower().endswith(GAME_FILE_SUFFIXES)]
    return sorted(found)


def say_left_game_files(copy):
    left = left_game_files(copy)
    if left:
        size = sum(p.stat().st_size for p in left) / 2**30
        say(f'note: {copy} holds {len(left)} game file(s), {size:.1f} GB, that an earlier build copied there '
            f'({", ".join(p.name for p in left[:4])}{", ..." if len(left) > 4 else ""}). The build no longer copies them '
            'and reads the game files from where you pass them, so these copies can be deleted (unless you pass them from there).')


def outside_links(folder):
    """The files in folder (relative paths) that are links to a file outside it, as the checkout's shared/ (b7048211)."""
    inside, found = folder.resolve(), []
    for root, dirs, files in os.walk(folder):
        if Path(root) == folder:
            dirs[:] = [d for d in dirs if d not in WORK_COPY_SKIP]   # the build's own output, never copied
        for name in files:
            path = Path(root) / name
            if path.is_symlink() and path.is_file() and not path.resolve().is_relative_to(inside):
                found.append(path.relative_to(folder))
    return found


def sync_folder(source, copy, excludes, log):
    """copy mirrors source (prepare_work). A link out of source arrives as the file it names: from the work folder its
    relative path points beside it (#2270, 19 links into shared/ dangled and every build and express update stopped
    at the runtime's make). rsync leaves those paths alone, as macOS's rsync (openrsync) cannot follow a link while it
    compares by --checksum ("Too many levels of symbolic links", for --copy-unsafe-links and -L alike); they are
    written here by the same rule: a changed file gets the time of this copy, an unchanged one keeps its own."""
    links = outside_links(source)
    run(['rsync', '-rlpD', '--checksum', '--delete', *excludes, *(f'--exclude=/{rel}' for rel in links),
         f'{source}/', f'{copy}/'], log)
    for rel in links:
        data, out = (source / rel).read_bytes(), copy / rel
        if out.is_symlink() or not out.is_file() or out.read_bytes() != data:
            out.unlink(missing_ok=True)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)


def prepare_work(work, py, logs):
    """work/totk: the game folder of this repository with the generated files inside it (the build scripts write
    extracted/, rewritten/, build/ and analysis/ next to themselves); its tooling/ points at the fetched sources."""
    tree = work / 'totk'
    tree.mkdir(parents=True, exist_ok=True)
    # Match both directories AND symlinks to directories. A trailing slash
    # allows rsync -a to copy a tooling symlink from a development checkout.
    excludes = [f'--exclude=/{name}' for name in WORK_COPY_SKIP] + game_file_excludes()
    # Files are compared by content and a changed file gets the time of this copy, not its own: make decides by times, and
    # a checkout older than the objects of the last build (another branch built in this folder after it was checked out)
    # would otherwise keep the stale objects. 2026-10-25: nvn_mtl.m.o of one branch linked with nvn_refl.m.o of another
    # (different nvn_rbind layouts) aborted every start in the shader warm-up ("参数块布局异常"). Unchanged files keep
    # their times, so nothing is rebuilt needlessly.
    # --delete: the tree mirrors the checkout. A source file this checkout does not have (deleted since, or another branch's
    # that built here before) was compiled by the Makefile's wildcards with this checkout's headers (2026-11-13: an express
    # update from main stopped on a branch's nvn_pool_sources.m). The excluded folders (WORK_COPY_SKIP: the build's own
    # output) and game files are never deleted: rsync leaves excluded paths alone.
    sync_folder(GAME, tree, excludes, logs / 'sources.log')
    # games/botw: its scripts find the shared ones at ../totk/scripts (work/botw next to work/totk)
    sync_folder(BOTW, work / 'botw', excludes, logs / 'sources-botw.log')
    for g in NS2.values():   # the Switch 2 games' expected values and shared lists (games/totk/Makefile: ../pokopia/assets/...)
        sync_folder(g['folder'], work / g['folder'].name, excludes, logs / f'sources-{g["folder"].name}.log')
    for copy in (tree, work / 'botw', *(work / g['folder'].name for g in NS2.values())):
        say_left_game_files(copy)
    tooling = tree / 'tooling'
    # Migrate a work folder made by the old copier before writing child links:
    # link(tooling/spirv-cross, ...) must not traverse into a shared checkout.
    if tooling.is_symlink():
        tooling.unlink()
    tooling.mkdir(exist_ok=True)
    if prebuilt.program(REPO, 'spirv-cross') is None:   # the release's program needs no sources (tools/prebuilt.py)
        spirv_cross_sources(tree, logs)
    venv = work / 'venv'
    if not (venv / 'bin/python').exists():
        say('Python environment for the build tools')
        run([py, '-m', 'venv', venv], logs / 'venv.log')
    run([venv / 'bin/python', '-m', 'pip', 'install', '-q', '-r', tree / 'requirements.txt'], logs / 'pip.log')
    link(tree / '.venv', venv)
    (tree / 'analysis').mkdir(exist_ok=True)
    (tree / 'build').mkdir(exist_ok=True)
    return tree


# ---- steps ----
def input_kind(game):
    with game.open('rb') as f:
        if f.read(4) == b'PFS0':
            return 'nsz' if game.suffix.lower() == '.nsz' else 'nsp'
        f.seek(0x100)
        if f.read(4) == b'HEAD':
            return 'xci'
    raise BuildError('expected an XCI or NSP (PFS0) game file, or a supported NSZ update')


def source_matches(manifest, game):
    try:
        data = json.loads(manifest.read_text())
        stat = game.stat()
        return (data['source'] == str(game.resolve()) and data['source_size'] == stat.st_size
                and data['source_mtime_ns'] == stat.st_mtime_ns)
    except (OSError, ValueError, KeyError):
        return False


def source_mismatch(manifest, game):
    """Why the extraction recorded in manifest was not made from game, in words for the log, or None when it was
    (source_matches). A long step that is done again says why (2026-11-11: a work folder that had only seen express
    updates extracted and translated everything again, and nothing in the log said it had nothing to reuse)."""
    try:
        data = json.loads(manifest.read_text())
    except FileNotFoundError:
        return 'nothing was extracted in this work folder yet'
    except (OSError, ValueError):
        return f'its record ({manifest.name}) cannot be read'
    try:
        stat = game.stat()
    except OSError as e:
        return f'{game} cannot be read ({e.strerror})'
    if data.get('source') != str(game.resolve()):
        return f'the last extraction was made from {data.get("source")}, this build reads {game.resolve()}'
    if data.get('source_size') != stat.st_size:
        return f'{game.name} changed size since the last extraction ({data.get("source_size")} -> {stat.st_size} bytes)'
    if data.get('source_mtime_ns') != stat.st_mtime_ns:
        return f'{game.name} was modified since the last extraction'
    return None


def romfs_mismatch(folder, expected, *, need_pass=False):
    """Why the RomFS image in folder (romfs.bin and its index.json) is not the verified one of expected, or None."""
    index, image = folder / 'index.json', folder / 'romfs.bin'
    if not index.is_file() or not image.is_file():
        return 'there is no extracted image in this work folder'
    try:
        report = json.loads(index.read_text())
    except (OSError, ValueError):
        return 'its index.json cannot be read'
    if need_pass and report.get('status') != 'pass':
        return 'the last extraction did not finish'
    if report.get('romfs_sha256') != expected['romfs']['sha256']:
        return 'the image there is another version (its SHA-256 differs)'
    if image.stat().st_size != expected['romfs']['size']:
        return 'the image there has another size'
    return None


def app_game_data(app, version):
    """The game data bundle the app at `app` carries for version (data_bundle), or None."""
    return Path(app) / f'Contents/Helpers/GameData-{version}.bundle' if app else None


def adopt_game_data(tree, app, version, folder, logs, *, index=None):
    """The verified RomFS image of version taken from the app this build replaces (-o), instead of extracting it from the
    game file again: the app carries it in Contents/Helpers/GameData-<version>.bundle. Taken only when its size and SHA-256
    are the verified ones (expected-<version>.json), so folder ends with the image an extraction makes; it is indexed by
    scripts/index_romfs.py, which records where it came from, so data_bundle can take the app's signed bundle too.
    Returns True when folder holds it. 2026-11-11: a work folder that had only seen express updates extracted 17 GB and
    merged the update again (9.5 min on the external disk) although the app it replaced carried the same image.
    index(image, digest, source): the command that writes the staged image's index.json in its game's format; by default
    scripts/index_romfs.py (a RomFS: Tears of the Kingdom, Breath of the Wild); a Switch 2 dump's packed image is indexed
    by import_dump.py from the dump folder's listing."""
    bundle = app_game_data(app, version)
    image = bundle / 'Contents/Resources/romfs.bin' if bundle else None
    want = VERSIONS[version]['romfs']
    try:
        if image is None or not image.is_file() or image.stat().st_size != want['size']:
            return False
    except OSError:
        return False
    say(f'2/4 data: {Path(app).name} already carries this version\'s game data: checking its SHA-256 (17 GB read, '
        'instead of extracting it again)')
    t1 = time.time()
    with image.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    if digest != want['sha256']:
        say(f'2/4 data: the game data in {Path(app).name} is not the verified image, so it is extracted from the game file')
        return False
    staging = folder.with_name(folder.name + '.adopt')
    if staging.exists():
        shutil.rmtree(staging)
    clone(image, staging / 'romfs.bin')
    run(index(staging / 'romfs.bin', digest, image) if index else
        [tree / '.venv/bin/python', 'scripts/index_romfs.py', staging / 'romfs.bin', '--sha256', digest, '--source', image],
        logs / f'adopt-romfs-{version}.log', cwd=tree)
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    say(f'   the verified image, taken in {time.time() - t1:.0f} s')
    return True


def prepare_update_container(tree, game, keys, logs):
    """Expand and cache a compressed update using NSZ's hash-verified NCA conversion."""
    if game.suffix.lower() != '.nsz':
        return game
    folder = tree / 'extracted/containers'
    output = folder / f'{game.stem}.nsp'
    manifest = folder / f'{game.stem}.json'
    if source_matches(manifest, game) and output.is_file():
        return output
    folder.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    if manifest.exists():
        manifest.unlink()
    say('1/4 code: decompressing the NSZ update and verifying its NCA hashes')
    run([tree / '.venv/bin/nsz', '-D', '--keys', keys, '-o', folder, game],
        logs / f'decompress-{game.stem}.log', cwd=tree)
    generated = folder / f'{game.stem}.nsp'
    if not generated.is_file():
        raise BuildError(f'NSZ decompressor did not produce an NSP: {generated}')
    if generated != output:
        generated.replace(output)
    stat = game.stat()
    manifest.write_text(json.dumps(dict(source=str(game.resolve()), source_size=stat.st_size,
                                        source_mtime_ns=stat.st_mtime_ns), indent=2) + '\n')
    return output


def identify_update(tree, game, keys, logs):
    """Choose the runtime by verified module bytes, never by the package filename."""
    source = prepare_update_container(tree, game, keys, logs)
    for version in UPDATES:
        exefs = tree / f'extracted/{version}/exefs'
        if source_matches(exefs.parent / 'extraction-manifest.json', source) and exefs_matches(
                exefs, VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id']):
            return version, source
    staging = tree / 'extracted/update-detection'
    if staging.exists(): shutil.rmtree(staging)
    run([tree / '.venv/bin/python', 'scripts/extract_exefs.py', source, '--keys', keys,
         '--update', '--output', staging / 'exefs'], logs / 'identify-update.log', cwd=tree)
    version = next((version for version in UPDATES
                    if exefs_matches(staging / 'exefs', VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id'])), None)
    if version is None:
        raise BuildError('unsupported update module hashes; expected 1.2.1 or 1.4.3 (the file name is not used to choose a version)')
    target = tree / f'extracted/{version}'
    target.mkdir(parents=True, exist_ok=True)
    if (target / 'exefs').exists(): shutil.rmtree(target / 'exefs')
    (staging / 'exefs').rename(target / 'exefs')
    (staging / 'extraction-manifest.json').replace(target / 'extraction-manifest.json')
    staging.rmdir()
    say(f'update identified by verified ExeFS hashes: {VERSIONS[version]["display_version"]}')
    return version, source


def identify_botw_update(tree, update, keys, logs):
    """Breath of the Wild 1.6.0 or 1.9.0, by the verified ExeFS hashes of the update (never by the file name)."""
    for version in ('botw160', 'botw190'):
        exefs = tree / f'extracted/{version}/exefs'
        if source_matches(exefs.parent / 'extraction-manifest.json', update) and exefs_matches(
                exefs, VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id']):
            return version
    staging = tree / 'extracted/update-detection-botw'
    if staging.exists(): shutil.rmtree(staging)
    run([tree / '.venv/bin/python', tree.parent / 'botw/scripts/extract_exefs.py', update, '--keys', keys,
         '--output', staging / 'exefs'], logs / 'identify-update-botw.log', cwd=tree)
    version = next((version for version in ('botw160', 'botw190')
                    if exefs_matches(staging / 'exefs', VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id'])), None)
    if version is None:
        shutil.rmtree(staging)
        raise BuildError('unsupported Breath of the Wild update module hashes; expected 1.6.0 or 1.9.0 (the file name is not used to choose a version)')
    target = tree / f'extracted/{version}'   # the verified ExeFS is kept, as identify_update does: step_code_botw reuses it
    target.mkdir(parents=True, exist_ok=True)
    if (target / 'exefs').exists(): shutil.rmtree(target / 'exefs')
    (staging / 'exefs').rename(target / 'exefs')
    (staging / 'extraction-manifest.json').replace(target / 'extraction-manifest.json')
    staging.rmdir()
    say(f'update identified by verified ExeFS hashes: Breath of the Wild {VERSIONS[version]["display_version"]}')
    return version


def identify_botw_card(tree, game, keys, logs):
    """Breath of the Wild 1.6.0 or 1.9.0 from a combined card image, by the verified ExeFS hashes of its update Program NCA
    (the one with a BKTR section; never by the file name)."""
    for version in ('botw160', 'botw190'):
        exefs = tree / f'extracted/{version}/exefs'
        if source_matches(exefs.parent / 'extraction-manifest.json', game) and exefs_matches(
                exefs, VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id']):
            return version
    staging = tree / 'extracted/update-detection-botw'
    if staging.exists(): shutil.rmtree(staging)
    run([tree / '.venv/bin/python', tree.parent / 'botw/scripts/extract_exefs.py', game, '--keys', keys,
         '--output', staging / 'exefs'], logs / 'identify-card-botw.log', cwd=tree)
    version = next((version for version in ('botw160', 'botw190')
                    if exefs_matches(staging / 'exefs', VERSIONS[version]['exefs_sha256'], VERSIONS[version]['title_id'])), None)
    if version is None:
        shutil.rmtree(staging)
        raise BuildError('unsupported Breath of the Wild card module hashes; expected 1.6.0 or 1.9.0 (the file name is not used to choose a version)')
    target = tree / f'extracted/{version}'   # the verified ExeFS is kept, as identify_update does: step_code_botw reuses it
    target.mkdir(parents=True, exist_ok=True)
    if (target / 'exefs').exists(): shutil.rmtree(target / 'exefs')
    (staging / 'exefs').rename(target / 'exefs')
    (staging / 'extraction-manifest.json').replace(target / 'extraction-manifest.json')
    staging.rmdir()
    say(f'card image identified by verified ExeFS hashes: Breath of the Wild {VERSIONS[version]["display_version"]}')
    return version


def font_report(folder):
    """The fonts bound into the runtime: the pinned hashes identify the reference dump, and a valid font from
    another firmware version is bound by the SHA-256 of its actual bytes (the manifest keeps that value, so
    scripts/prepare_shared_fonts.py writes the real bytes into the runtime)."""
    rows = []
    for kind, (name, expected) in enumerate(EXPECTED['shared_fonts_sha256'].items()):
        path = folder / f'{kind}-{name}.bfttf'
        if not path.is_file():
            raise BuildError(f'missing shared font: {path}')
        digest = sha256(path)
        if digest != expected:
            if not _bfttf_valid(path):
                raise BuildError(f'shared font {name}: not the expected bytes and not a valid BFTTF font '
                                 f'(SHA-256 {digest[:16]}...)')
            say(f'2/4 data: shared font {name} comes from another firmware version; its bytes are bound instead')
        size = path.stat().st_size
        rows.append(dict(type=kind, name=name, bfttf_bytes=size, font_bytes=size - 8, sha256=digest))
    return dict(status='pass', integrity='Each shared font is a valid BFTTF; the reference dump matches its pinned SHA-256',
                fonts=rows)


def validate_fonts(folder):
    report = font_report(folder)
    try:
        manifest = json.loads((folder / 'manifest.json').read_text())
        rows = manifest['fonts']
        if manifest['status'] != 'pass' or len(rows) != 6 or any(
                any(row.get(k) != value for k, value in expected.items())
                for row, expected in zip(rows, report['fonts'])):
            raise ValueError('font manifest differs from its files')
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise BuildError(f'invalid shared-font manifest in {folder}: {e}') from None


def fonts_valid(folder):
    try:
        validate_fonts(folder)
        return True
    except (BuildError, OSError):
        return False


def merge_mod_exefs(tree, mod, version, logs):
    """Merge a mod's main-module code patches into a copy of the verified retail main (scripts/mod_exefs.py): the
    game's own patch sites are checked first, and the merged module is what the rewrite and the app are built from.
    The retail extracted/<version>/exefs is never touched, so version identification and its pinned hashes stay put."""
    py = tree / '.venv/bin/python'
    staged = tree / f'extracted/{version}/mod-exefs'
    if staged.exists():
        shutil.rmtree(staged)
    main, report_path = staged / 'main', tree / f'extracted/{version}/mod-exefs.json'
    previous = {}                      # the report of the last build: the same patches keep the same rewrite
    if report_path.is_file():
        try:
            previous = json.loads(report_path.read_text())
        except ValueError:
            previous = {}
    run([py, 'scripts/mod_exefs.py', 'apply', '--exefs', tree / f'extracted/{version}/exefs', '--mod', mod,
         '--version', version, '--output', main, '--report', report_path],
        logs / f'mod-exefs-{version}.log', cwd=tree)
    merged = json.loads(report_path.read_text())
    if merged.get('status') == 'skipped':           # an exefs/ with nothing to merge into main (a code module the app
        for note in merged.get('notes', []):        # does not load, a main.npdm): the romfs/ half still goes in
            say(f'1/4 code: {note}')
        say(f'1/4 code: nothing to merge for {mod.name}; {version} is built from the retail main')
        return None, None
    if merged.get('status') != 'pass' or merged.get('version') != version:
        raise BuildError(f'{report_path} is not a merge report for {version}')
    # The rewrite of the merged module is cached on the patched module's hash, and on the rewriter itself: a changed
    # patch_nso.py (a new GAME_ADDR patch, a new cut) makes a different rewrite out of the same bytes. patch_nso.py
    # records the same digest in build_src.sha256 next to each image.
    rewriter = sha256(tree/'third_party/d2r/patch_nso.py')
    if previous.get('patched_main_sha256') == merged['patched_main_sha256'] \
            and previous.get('rewritten_main_sha256') and previous.get('rewriter_sha256') == rewriter:
        merged['rewritten_main_sha256'] = previous['rewritten_main_sha256']     # same patches: the rewrite still holds
    merged['rewriter_sha256'] = rewriter
    report_path.write_text(json.dumps(merged, indent=2) + '\n')
    edits = sum(p['edit_count'] for p in merged['patches'])
    say(f"1/4 code: merging {mod.name}'s main-module patch ({edits} edits, {merged['edit_bytes']} bytes of main) "
        f"before the rewrite")
    for note in merged.get('notes', []):
        say(f'   {note}')
    return merged, report_path


def step_code(tree, game, keys, env, logs, *, version="v0", mod=None):
    expected = VERSIONS[version]
    update_args = [] if version == "v0" else ["--update"]
    py = tree / '.venv/bin/python'
    exefs = tree / f'extracted/{version}/exefs'
    want = expected['exefs_sha256']
    manifest = exefs.parent / 'extraction-manifest.json'
    why = source_mismatch(manifest, game) or (None if exefs_matches(exefs, want, expected['title_id']) else
                                               'the extracted ExeFS is not the verified one')
    if why:
        say(f'1/4 code: extracting the ExeFS from the game file ({why})')
        if exefs.exists():
            shutil.rmtree(exefs)
        source = prepare_update_container(tree, game, keys, logs) if update_args else game
        run([py, 'scripts/extract_exefs.py', source, '--keys', keys, '--output', exefs, *update_args], logs / f'extract_exefs-{version}.log', cwd=tree)
    for n, h in want.items():
        if not (exefs / n).is_file():
            raise BuildError(f'ExeFS {n} is missing; not the supported version')
        got = sha256(exefs / n)
        if got == h:
            continue
        kind = npdm_kind(exefs / n, expected['title_id']) if n == 'main.npdm' else None
        if kind == 'signed':
            say(f"1/4 code: main.npdm is a Nintendo-signed {expected['display_version']} file from another dump; using it")
            continue
        if kind == 'resigned':   # the code modules are checked in this same loop: any mismatch there still stops the build
            say(f"1/4 code: main.npdm of this dump was signed again by a dump tool (not Nintendo's signature, e.g. a changed "
                f"key generation); the game does not use it and the code must match {expected['display_version']}; using it")
            continue
        check(f'ExeFS {n}', got, h)
    merged, merged_path = merge_mod_exefs(tree, mod, version, logs) if mod else (None, None)
    if not (tree / f'extracted/{version}/elf/main-inventory.json').exists():
        run([py, 'scripts/prepare_modules.py', exefs, '--output', tree / f'extracted/{version}/elf'], logs / 'prepare_modules.log', cwd=tree)
    out = tree / f'rewritten/{version}'
    out.mkdir(parents=True, exist_ok=True)
    for name in ('sdk', 'subsdk0', 'main'):
        image = out / f'{name}.patched.bin'
        modded = merged is not None and name == 'main'
        source = tree / f'extracted/{version}/mod-exefs/main' if modded else exefs / name
        target = merged['rewritten_main_sha256'] if modded else expected['rewritten_sha256'][f'{name}.patched.bin']
        if image.exists() and target and sha256(image) == target:
            continue
        say(f'1/4 code: rewriting {name} for Apple silicon' + (' (the big one: about a minute)' if name == 'main' else ''))
        run([py, 'third_party/d2r/patch_nso.py', source, out, name], logs / f'rewrite_{version}_{name}.log', cwd=tree,
            env=dict(env, DM_RULESET='native', DM_PRIVATE_GATES='0'))
        if modded:
            # The rewrite of the merged module is not the verified retail rewrite any more: the mod's own edits are
            # bound by the module's hash instead (the report says so, and the loader binds itself to this digest).
            merged['rewritten_main_sha256'] = sha256(image)
            merged_path.write_text(json.dumps(merged, indent=2) + '\n')
        else:
            check(f'rewritten {name}', sha256(image), target)
    # The loader binds itself to these images (scripts/prepare_runtime.py): they are the same bytes as the rewrite that
    # was verified site by site (python3 games/totk/scripts/verify_rewrites.py re-runs that verification, hours) unless
    # --mod merged a patch into main, which the report records.
    digests = {f'{name}.patched.bin': sha256(out / f'{name}.patched.bin') for name in ('main', 'sdk', 'subsdk0')}
    scope = f'hash match with verified {expected["display_version"]} rewrite'
    if merged:
        scope = (f'verified {expected["display_version"]} rewrite, with the main-module patches of {merged["folder"]} '
                 f'merged before it ({merged["patched_main_sha256"][:16]}...); the mod\u2019s bytes are bound by hash')
    report = dict(format=1, status='pass', rom_version=version, scope=scope,
                  module_file_sha256={**{f'extracted/{version}/exefs/{n}': want[n] for n in ('main', 'sdk', 'subsdk0')},
                                      **{f'rewritten/{version}/{n}': digests[n] for n in digests}},
                  **({'mod_exefs': {key: merged[key] for key in
                                    ('folder', 'folder_sha256', 'build_id', 'patches', 'edit_bytes', 'reserved_sites',
                                     'retail_main_sha256', 'patched_main_sha256', 'rewritten_main_sha256',
                                     'rewriter_sha256', 'notes')}} if merged else {}))
    report_path = tree / ('analysis/phase12-validation.json' if version == 'v0' else f'analysis/{version}-port/phase12-validation.json')
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + '\n')


HEAPDEF = 'System/HeapSize/Product.Nin_NX_NVN.HeapDef.byml.zs'


def mod_heapdef(mod):
    """The mod's replacement of the heap-size table, when it has one: the 2K overlay is then built on top of it, so the
    mod's own heap sizes and the 2K texture heaps both hold. The player's manifest must leave that file to the app."""
    path = mod / 'romfs' / HEAPDEF if mod else None
    return path if path and path.is_file() else None


def mergeable_overlays(version):
    """The app's own overlay files a mod's copy is merged with instead of being left out (scripts/make_mod_manifest.py,
    merge_build_patch): the UI archive whose quick-menu edit the build applies to the mod's own copy (#73)."""
    try:
        from make_romfs_patches import common_archive
        return {common_archive(version)}
    except (ImportError, KeyError):
        return set()


def check_mod_overlays(tree, mod, version):
    """A mod folder may hold files the app replaces itself. They are not a build problem - the player's manifest leaves
    such paths out by itself (games/totk/scripts/make_mod_manifest.py), so the app's version is the one loaded - but say
    so, instead of leaving somebody wondering why the mod's version of a file does nothing. The heap table is the one the
    build folds in (see mod_heapdef), so it is not reported."""
    if not (mod and (mod / 'romfs').is_dir()):
        return []
    replaced = set()
    folders = [tree / f'extracted/{version}/romfs-patches']
    folders += sorted(p for p in (tree / f'extracted/{version}/romfs-patches-out').glob('*') if p.is_dir())
    for folder in folders:
        manifest = folder / 'manifest.tsv'
        if manifest.is_file():
            for line in manifest.read_text().splitlines():
                name = line.split('\t', 1)[0]
                if name and not name.startswith('#'):
                    replaced.add(name)
    mergeable = mergeable_overlays(version)
    clashes = sorted(name for name in replaced
                     if name != HEAPDEF and name not in mergeable and (mod / 'romfs' / name).is_file())
    folded = sorted(name for name in replaced if name in mergeable and (mod / 'romfs' / name).is_file())
    if folded:
        say(f"1/4 code: {mod.name}/romfs also holds {folded[0]}, which the app replaces itself: the build's edit is "
            f"merged into the mod's copy, so both apply (#73)")
    if clashes:
        say(f"1/4 code: {mod.name}/romfs also holds {clashes[0]}, which the app replaces itself; a player's manifest "
            f"leaves it out, so the app's version of it is the one loaded")
    return clashes


OVERLAY_RECORD = 'overlay.json'
# The bigger outputs whose heap overlays the app carries: the settings panel's 2K. The game sizes its swapchain and heaps
# for the largest one present and starts at 1080p. Not 4K yet: its heaps need one memory pool above the graphics layer's
# 1 GiB zero-copy limit (games/totk/runtime/game_patches_v143.c, 2026-10-25: the game stopped at the start).
OUTPUT_SIZES = ('2560x1440',)


def overlay_record(path):
    """The record a 2K output overlay leaves next to its manifest (scripts/make_output_res_overlay.py), or {}: what it
    was built from."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def overlay_stale(out_dir, heapdef, tree):
    """Why the 2K output overlay has to be built again, '' when the one there is current: it is missing, it has no
    record, it was made from another heap table (a --mod build chains the mod's sizes into that table, so without this a
    later build without --mod kept the mod's heap sizes), or the overlay script itself changed."""
    if not (out_dir/'manifest.tsv').is_file():
        return 'missing'
    record = overlay_record(out_dir/OVERLAY_RECORD)
    if not record:
        return 'no record of what it was built from'
    if record.get('heapdef_sha256') != (sha256(heapdef) if heapdef else None):
        return 'built from another heap table'
    if record.get('script_sha256') != sha256(tree/'scripts/make_output_res_overlay.py'):
        return 'built by another version of scripts/make_output_res_overlay.py'
    return ''


def install_mod_romfs(mod, tree, version, out, py, logs):
    """--mod --install-mod-romfs: replace the player's mod folder for this version with the mod's RomFS files, and write
    its manifest against the app just built (games/totk/scripts/mod_folder.py). The replacement is copied and given its
    manifest in a folder next to the player's first, so the player's files are only moved aside for a copy that is
    complete - and not at all when the mod would replace nothing the game loads. They are kept as a backup next to the
    folder, never deleted. The manifest leaves out the paths the
    app replaces itself, the heap table included: mod_heapdef (see above) folded its sizes into the 2K overlay."""
    log = logs / f'mod-manifest-{version}.log'
    try:
        installed = mod_folder.install(mod, version, out, py, tree, say=say)
    except mod_folder.InstallError as e:
        log.write_text(e.output + '\n')
        for line in e.output.splitlines()[-3:]:
            say(f'   {line}')
        raise BuildError(f'the app itself is built, but {mod_folder.mods_folder(version)} was not replaced: {e} '
                         f'(it holds what it held before; fix {mod.name}/romfs, then write the manifest again with '
                         f'scripts/make_mod_manifest.py)') from None
    if installed is None:
        return None
    log.write_text('\n'.join(installed.manifest) + '\n')
    say(f'4/4 app: {installed.folder} holds {installed.copied} files from {mod.name}/romfs now'
        + (f' (what it held before: {installed.backup}; delete that folder once you no longer need it)'
           if installed.backup else ''))
    for line in installed.manifest:                 # the notes and the summary; a mod's notes are a handful
        say(f'   {line}')
    return installed.folder


def say_mod_copy_steps(mod, tree, version, out):
    """--mod without --install-mod-romfs: the version's mod folder is the player's own, so the build leaves it alone and
    only says how to fill it."""
    if not (mod/'romfs').is_dir():
        say(f'4/4 app: {mod.name} has no romfs/: its code patches are in the app, and there is no data half to copy')
        return
    folder = mod_folder.mods_folder(version)
    say(f'4/4 app: {mod.name}/romfs was not installed: {folder} is your folder, and a build only replaces it when you '
        f'pass --install-mod-romfs (which keeps what it held as a backup next to it). To do it by hand:')
    say(f'   rsync -a --exclude=\'.DS_Store\' --exclude=\'manifest.tsv\' "{mod}/romfs/" "{folder}/"')
    say(f'   "{tree / ".venv/bin/python"}" "{tree}/scripts/make_mod_manifest.py" "{folder}" --app "{out}" --version {version}')


def copy_shared_fonts(shared_fonts, fonts):
    """A previously extracted shared-font folder into the work folder: the actual bytes are checked, not just its manifest."""
    report = font_report(shared_fonts)
    if shared_fonts.resolve() != fonts.resolve():
        if fonts.exists():
            shutil.rmtree(fonts)
        fonts.mkdir(parents=True)
        for f in report['fonts']:
            name = f"{f['type']}-{f['name']}.bfttf"
            shutil.copy2(shared_fonts / name, fonts / name)
    (fonts / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')


def step_data(tree, game, keys, logs, *, firmware=None, shared_fonts=None, mod=None, update=False, app=None):
    """1.0.0's RomFS, the shared fonts and 1.0.0's overlays. An update build needs only the fonts: its merge reads the base
    game file itself (extract_update_romfs.py without --base-romfs) and its overlays are made from the merged image
    (step_update_data); 1.0.0's image and overlays were 4.5 minutes and 17 GB of nothing in each fresh 1.4.3 build."""
    py = tree / '.venv/bin/python'
    romfs = tree / 'extracted/v0/romfs'
    why = None if update else romfs_mismatch(romfs, EXPECTED)
    if update:
        say('2/4 data: the 1.0.0 RomFS is not extracted: the update\'s merge reads the base game file itself')
    if why and not adopt_game_data(tree, app, 'v0', romfs, logs):
        say(f'2/4 data: extracting and verifying the RomFS (17 GB, a minute or two): {why}')
        if romfs.exists():
            shutil.rmtree(romfs)
        run([py, 'scripts/extract_romfs.py', '--keys', keys], logs / 'extract_romfs.log', cwd=tree)
        r = json.loads(index.read_text())
        check('RomFS', r['romfs_sha256'], EXPECTED['romfs']['sha256'])
    fonts = tree / 'extracted/firmware/shared-fonts'
    if not fonts_valid(fonts):
        if shared_fonts:
            copy_shared_fonts(shared_fonts, fonts)
        else:
            if not firmware and input_kind(game) == 'nsp':
                raise BuildError('NSP needs --firmware or --shared-fonts because no valid shared fonts are cached')
            say('2/4 data: extracting the system shared fonts')
            if fonts.exists():
                shutil.rmtree(fonts)
            source_args = ['--firmware', firmware] if firmware else ['--xci', game]
            run([py, 'scripts/extract_shared_fonts.py', '--keys', keys, *source_args, '--output', fonts],
                logs / 'shared_fonts.log', cwd=tree)
        validate_fonts(fonts)
    if update:
        return
    if not (tree / 'extracted/v0/romfs-patches/manifest.tsv').exists():
        say('2/4 data: RomFS overlays (quick-menu capture timing, game-over retry)')
        run([py, 'scripts/make_romfs_patches.py'], logs / 'romfs_patches.log', cwd=tree)
    heapdef = mod_heapdef(mod)
    for size in OUTPUT_SIZES:   # the game takes the largest one present (runtime/game_patches.c output_res_auto)
        overlay = tree / f'extracted/v0/romfs-patches-out/{size}'
        why = overlay_stale(overlay, heapdef, tree)
        if why:
            say(f'2/4 data: RomFS overlay for the {size} output (the settings panel\'s resolution): {why}'
                + ('; built on top of the mod\'s heap sizes' if heapdef else ''))
            run([py, 'scripts/make_output_res_overlay.py', size, *(['--heapdef', heapdef] if heapdef else [])],
                logs / f'output_res_overlay-{size}.log', cwd=tree)


def build_hactool(tree, logs):
    placed = tree.parent / 'src/hactool-prebuilt/hactool'
    if prebuilt.place(REPO, 'hactool', placed):   # the release's, from the same pinned commit and hooks (tools/prebuilt.py)
        return placed
    prebuilt.compiler_needed('hactool')
    source = tree.parent / 'src/hactool'
    git_fetch(*HACTOOL, source, logs/'fetch-hactool.log')
    # Add an explicit private title-key file, so base NSP and update tickets do not
    # need command-line keys or changes to the player's HOME/.switch files.
    main = source/'main.c'
    text = main.read_text()
    old = 'FILE *titlekeyfile = open_key_file("title");'
    new = 'FILE *titlekeyfile = getenv("MNG_TITLE_KEYS") ? fopen(getenv("MNG_TITLE_KEYS"), "rb") : open_key_file("title");'
    if new not in text:
        if text.count(old) != 1:
            raise BuildError('pinned hactool title-key hook changed')
        main.write_text(text.replace(old, new))
    # Expose only the bounded Program NCA inside the original XCI/NSP as a
    # seekable FILE. This avoids a second 17 GB base copy during BKTR merging.
    text = main.read_text()
    if '#define _DARWIN_C_SOURCE 1' not in text:
        text = '#define _DARWIN_C_SOURCE 1\n' + text
        main.write_text(text)
    hook = 'static FILE *mng_open_base(const char *path)'
    if hook not in text:
        helper = r'''
typedef struct { FILE *file; off_t start, size, position; } mng_base_range;
static int mng_base_read(void *cookie, char *buffer, int count) {
    mng_base_range *range = cookie;
    off_t left = range->size - range->position;
    if (left < count) count = (int)left;
    if (!count) return 0;
    if (fseeko(range->file, range->start + range->position, SEEK_SET)) return -1;
    int got = (int)fread(buffer, 1, count, range->file);
    if (!got && ferror(range->file)) return -1;
    range->position += got;
    return got;
}
static fpos_t mng_base_seek(void *cookie, fpos_t offset, int whence) {
    mng_base_range *range = cookie;
    off_t base = whence == SEEK_SET ? 0 : whence == SEEK_CUR ? range->position : whence == SEEK_END ? range->size : -1;
    if (base < 0 || offset < -base || offset > range->size - base) return (fpos_t)-1;
    return (fpos_t)(range->position = base + offset);
}
static int mng_base_close(void *cookie) {
    mng_base_range *range = cookie;
    int result = fclose(range->file); free(range); return result;
}
static FILE *mng_open_base(const char *path) {
    const char *start = getenv("MNG_BASE_RANGE_OFFSET"), *size = getenv("MNG_BASE_RANGE_SIZE");
    if (!start && !size) return fopen(path, "rb");
    if (!start || !size) return NULL;
    char *end1, *end2;
    unsigned long long a = strtoull(start, &end1, 10), n = strtoull(size, &end2, 10);
    if (!*start || !*size || *end1 || *end2 || a > INT64_MAX || !n || n > INT64_MAX - a) return NULL;
    mng_base_range *range = calloc(1, sizeof(*range));
    if (!range) return NULL;
    range->file = fopen(path, "rb"); range->start = (off_t)a; range->size = (off_t)n;
    if (!range->file) { free(range); return NULL; }
    if (fseeko(range->file, 0, SEEK_END) || ftello(range->file) < (off_t)(a + n)) { mng_base_close(range); return NULL; }
    FILE *view = funopen(range, mng_base_read, NULL, mng_base_seek, mng_base_close);
    if (!view) mng_base_close(range);
    return view;
}
'''
        marker = 'int main(int argc, char **argv)'
        if text.count(marker) != 1 or text.count('nca_ctx.tool_ctx->base_file = fopen(optarg, "rb")') != 2:
            raise BuildError('pinned hactool bounded base-file hook changed')
        text = text.replace(marker, helper + '\n' + marker)
        text = text.replace('nca_ctx.tool_ctx->base_file = fopen(optarg, "rb")',
                            'nca_ctx.tool_ctx->base_file = mng_open_base(optarg)')
        main.write_text(text)
    # Some newer cumulative update NCAs leave sector-aligned padding after the
    # BKTR subsection table. The relocation and subsection tables still have to
    # be contiguous and remain inside the section; IVFC verification below
    # validates the reconstructed RomFS data. Keep hactool's strict default for
    # the table boundary and permit only this unused trailing section space.
    nca = source/'nca.c'
    text = nca.read_text()
    old = ('sb->relocation_header.offset + sb->relocation_header.size != sb->subsection_header.offset ||\n'
           '            sb->subsection_header.offset + sb->subsection_header.size != ctx->size')
    new = ('sb->relocation_header.offset + sb->relocation_header.size != sb->subsection_header.offset ||\n'
           '            sb->subsection_header.offset + sb->subsection_header.size > ctx->size ||\n'
           '            (ctx->size - (sb->subsection_header.offset + sb->subsection_header.size)) % 0x200 != 0')
    if new not in text:
        if text.count(old) != 1:
            raise BuildError('pinned hactool BKTR layout check changed')
        nca.write_text(text.replace(old, new))
    text = nca.read_text()
    old = 'if (ctx->bktr_ctx.subsection_block->total_size != sb->subsection_header.offset) {'
    new = ('if (ctx->bktr_ctx.subsection_block->total_size != sb->subsection_header.offset &&\n'
           '            (sb->relocation_header.size > sb->subsection_header.offset ||\n'
           '             ctx->bktr_ctx.subsection_block->total_size != sb->subsection_header.offset - sb->relocation_header.size)) {')
    if new not in text:
        if text.count(old) != 1:
            raise BuildError('pinned hactool BKTR total-size check changed')
        nca.write_text(text.replace(old, new))
    config = source/'config.mk'
    if not config.exists():
        shutil.copy2(source/'config.mk.template', config)
    run(['make', '-j2', 'CC=clang'], logs/'hactool-build.log', cwd=source)
    return source/'hactool'


def remove_large_output_overlays(tree, version):
    """The 4K and 5K canvas overlays (with or without a scene size) left by an earlier build are removed before each
    build: without either option the runtime keeps 2560x1440 as its largest output size (its swapchain and heaps;
    runtime/game_patches_v143.c), with the options the build makes the current set again."""
    # Discard cached overlays for the retired headset canvases when reusing a work folder.
    large_sizes = ('3840x2160', '5120x2880', '3056x2720', '4576x4080', '4096x4416')
    for folder in (tree / f'extracted/{version}/romfs-patches-out').glob('*'):
        if not folder.name.startswith(large_sizes):
            continue
        if folder.is_dir():
            shutil.rmtree(folder)


NATIVE_4K_MEMORY = 16 << 30   # a Mac with this much memory or more builds native 4K by default (user 2026-10-30)


def native_4k_default(memory=None):
    """Native 4K unless asked otherwise: on a Mac with 16 GB of memory or more (the build runs on the Mac that plays).
    A native 4K app reserves its heaps for a 3840x2160 scene: about 1.4 GiB more than a 2K one, whatever is shown."""
    if memory is None:
        try:
            memory = int(subprocess.check_output(['sysctl', '-n', 'hw.memsize'], text=True).strip())
        except (OSError, subprocess.CalledProcessError, ValueError):
            return False
    return memory >= NATIVE_4K_MEMORY - (256 << 20)   # 16 GB Macs report exactly 16 GiB; a little slack


NATIVE_5K_MEMORY = 32 << 30   # default 5K on 32 GB-plus Macs; an explicit --native-5k still works below this


def native_5k_default(memory=None):
    """Include the 5K canvas on 32 GB-plus Macs; unknown memory keeps the smaller build."""
    if memory is None:
        try:
            memory = int(subprocess.check_output(['sysctl', '-n', 'hw.memsize'], text=True).strip())
        except (OSError, subprocess.CalledProcessError, ValueError):
            return False
    return memory >= NATIVE_5K_MEMORY - (256 << 20)


def native_5k_enabled(platform, version, requested=None, native_4k=None):
    """The build's capability, not its selected resolution. Explicit choices take priority over memory."""
    if platform != 'macos' or version not in ('v143', 'botw160', 'botw190'):
        return False
    if requested is not None:
        return requested
    return native_4k is not False and native_5k_default()


def native_5k_roomy(memory=None):
    """Whether this Mac has the memory native 5K is meant for (a 5120x2880 canvas and scene, opt-in)."""
    if memory is None:
        try:
            memory = int(subprocess.check_output(['sysctl', '-n', 'hw.memsize'], text=True).strip())
        except (OSError, subprocess.CalledProcessError, ValueError):
            return True   # unknown: no warning
    return memory >= NATIVE_5K_MEMORY - (256 << 20)


def large_output_overlay_args(native_4k=False, native_5k=False):
    """The canvas/scene resource sets shared by a full build and a 5K runtime-update promotion."""
    steps = []
    for canvas, scenes, enabled in (
            ('3840x2160', ('1920x1080', '2560x1440', '3840x2160'), native_4k or native_5k),
            ('5120x2880', ('1920x1080', '2560x1440', '3840x2160', '5120x2880'), native_5k)):
        if enabled:
            steps.append([canvas])
            steps.extend([canvas, '--scene', scene] for scene in scenes)
    return steps


def step_update_data(tree, game, update, keys, logs, *, version, mod=None, native_4k=False, native_5k=False, app=None):
    expected = VERSIONS[version]
    folder = tree/f'extracted/{version}/romfs'
    index = folder/'index.json'
    why = romfs_mismatch(folder, expected, need_pass=True)
    if why and not adopt_game_data(tree, app, version, folder, logs):
        hactool = build_hactool(tree, logs)
        if folder.exists():
            shutil.rmtree(folder)
        say(f'2/4 update: merging base + {expected["display_version"]} and verifying all IVFC levels: {why}')
        run([tree/'.venv/bin/python', 'scripts/extract_update_romfs.py', game, update,
             '--keys', keys, '--hactool', hactool, '--output', folder], logs/'update-romfs.log', cwd=tree)
        report = json.loads(index.read_text())
        check(f'{expected["display_version"]} RomFS', report['romfs_sha256'], expected['romfs']['sha256'])
        check(f'{expected["display_version"]} RomFS size', report['romfs_size'], expected['romfs']['size'])
    heapdef = mod_heapdef(mod)
    if heapdef:
        say(f'2/4 update: the overlays are built on the mod\'s heap sizes ({heapdef})')
    steps = [('make_romfs_patches.py', [])] + [('make_output_res_overlay.py', [size]) for size in OUTPUT_SIZES]
    if version in ('v143', 'v121'):   # a TOTK_RENDER_RES scene above 1600x900 grows the same heaps (runtime/game_patches*.c)
        steps += [('make_output_res_overlay.py', [canvas, '--scene', scene])
                  for canvas in ('1920x1080', *OUTPUT_SIZES) for scene in ('1920x1080', *OUTPUT_SIZES)]
    remove_large_output_overlays(tree, version)   # remove stale 4K/5K overlays even when a later build disables them
    steps += [('make_output_res_overlay.py', args) for args in large_output_overlay_args(native_4k, native_5k)]
    for i, (script, arguments) in enumerate(steps):
        if heapdef and script == 'make_output_res_overlay.py':   # every variant of the file keeps the mod's heap sizes
            arguments = [*arguments, '--heapdef', heapdef]
        run([tree/'.venv/bin/python', 'scripts/'+script, *arguments, '--version', version],
            logs/(version+'-'+script+(f'-{i}' if i > 1 else '')+'.log'), cwd=tree)


def spirv_cross_sources(tree, logs):
    """The pinned SPIRV-Cross sources at tree/tooling/spirv-cross (git; for compiling the program, or an iPhone / iPad
    build's in-app translator)."""
    if (tree / 'tooling/spirv-cross').exists():
        return
    (tree / 'tooling').mkdir(exist_ok=True)
    say('fetching the pinned SPIRV-Cross sources')
    git_fetch(*SPIRV_CROSS, tree.parent / 'src/SPIRV-Cross', logs / 'fetch-spirv-cross.log')
    link(tree / 'tooling/spirv-cross', tree.parent / 'src/SPIRV-Cross')


def build_spirv_cross(tree, logs):
    """The spirv-cross program with clang (the sources and flags of SPIRV-Cross's CMake Release build of it), or the
    release's prebuilt one of this source (tools/prebuilt.py)."""
    if prebuilt.place(REPO, 'spirv-cross', tree / 'build/spirv-cross/spirv-cross'):
        return
    prebuilt.compiler_needed('SPIRV-Cross')
    spirv_cross_sources(tree, logs)
    src, out = tree / 'tooling/spirv-cross', tree / 'build/spirv-cross'
    objs = out / 'obj'
    objs.mkdir(parents=True, exist_ok=True)

    def compile_one(name):
        run(['xcrun', 'clang++', *SPIRV_CROSS_FLAGS, '-c', src / name, '-o', objs / (name + '.o')],
            logs / 'spirv-cross' / (name + '.log'), quiet=False)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        list(pool.map(compile_one, SPIRV_CROSS_SOURCES))
    run(['xcrun', 'clang++', '-arch', 'arm64', *[objs / (n + '.o') for n in SPIRV_CROSS_SOURCES], '-o', out / 'spirv-cross'],
        logs / 'spirv-cross' / 'link.log', quiet=False)


def build_device_translator(tree, logs):
    """The iPhone / iPad app's shader translator (totk_shader_rt.m DEVICE_XLATE): the Mac's totk_xlate service as a
    NativeAOT static library from this repository (prebuilt/ios-arm64/libtotk_xlate.a, made by
    tools/totk_xlate/publish_ios_lib.sh, checked against its .sha256) and SPIRV-Cross for the device from the pinned
    sources (the program's sources without main.cpp, and spirv_cross_inproc.cpp, which includes it). build_ipa.py links
    both from build/ios-xlate when they are there; the app then translates a variant its startup shaders lack in the
    background instead of skipping its draws until the Mac fills it in."""
    prebuilt = [tree / 'prebuilt/ios-arm64' / name for name in ('libtotk_xlate.a', 'libtotk_xlate_bootstrap.o')]
    for lib in prebuilt:
        want = (lib.parent / (lib.name + '.sha256')).read_text().split()[0]
        if not lib.is_file() or sha256(lib) != want:
            raise BuildError(f'{lib}: not the file this repository ships (its SHA-256 differs from {lib.name}.sha256); '
                             f'check it out again, or rebuild both with games/totk/tools/totk_xlate/publish_ios_lib.sh')
    spirv_cross_sources(tree, logs)
    src, out = tree / 'tooling/spirv-cross', tree / 'build/ios-xlate'
    objs = out / 'obj'
    objs.mkdir(parents=True, exist_ok=True)
    flags = [*SPIRV_CROSS_FLAGS, '-target', 'arm64-apple-ios26.0']
    jobs = [(src / n, objs / (n + '.o'), []) for n in SPIRV_CROSS_SOURCES if n != 'main.cpp']
    jobs.append((tree / 'tools/totk_xlate/spirv_cross_inproc.cpp', objs / 'spirv_cross_inproc.o', ['-I', src]))

    def compile_one(job):
        source, obj, extra = job
        run(['xcrun', '--sdk', 'iphoneos', 'clang++', *flags, *extra, '-c', source, '-o', obj],
            logs / 'ios-spirv-cross' / (obj.name + '.log'), quiet=False)
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        list(pool.map(compile_one, jobs))
    (out / 'libtotk_spirv_cross.a').unlink(missing_ok=True)
    run(['xcrun', 'ar', 'rcs', out / 'libtotk_spirv_cross.a', *[obj for _, obj, _ in jobs]], logs / 'ios-spirv-cross' / 'ar.log', quiet=False)
    for lib in prebuilt:
        clone(lib, out / lib.name)


def check_translator(tree):
    """The shader translation service: a native program in this repository (no .NET needed to build or to play)."""
    translator = tree / 'prebuilt/macos-arm64/totk_xlate'
    want = (translator.parent / 'totk_xlate.sha256').read_text().split()[0]
    if not translator.is_file() or sha256(translator) != want:
        raise BuildError(f'{translator}: not the shader translator this repository ships (its SHA-256 differs from '
                         f'totk_xlate.sha256); check it out again, or rebuild it with games/totk/tools/totk_xlate/publish_native.sh')
    return translator


def step_shaders(tree, logs, *, version='v0', shader_list=None):
    """shader_list: another shared list than the work folder's games/totk/assets copy (shader_update.py: the newest from
    GitHub)."""
    if not (tree / 'build/spirv-cross/spirv-cross').exists():
        say('3/4 shaders: building SPIRV-Cross with clang')
        build_spirv_cross(tree, logs)
    translator = check_translator(tree)
    say('3/4 shaders: discovering and translating startup shaders from your game data')
    run([tree/'.venv/bin/python', 'scripts/prepare_shader_seed.py',
         '--romfs', tree/f'extracted/{version}/romfs', '--output', tree/f'build/shader-seed/{version}',
         '--translator', translator, '--spirv-cross', tree/'build/spirv-cross/spirv-cross',
         '--version', version, '--modules', tree/f'rewritten/{version}', *(['--shader-list', shader_list] if shader_list else [])],
        logs/'prepare-shader-seed.log', cwd=tree)


def xcodes_on_volumes(volumes):
    """Xcode*.app at the top of each volume or one folder down. Symlinks are skipped: 'Macintosh HD' links to /, where
    one folder down is /home, an automount whose open can block forever."""
    disks = [v for v in sorted(volumes.iterdir()) if not v.is_symlink()] if volumes.is_dir() else []
    return [p for pattern in ('Xcode*.app', '*/Xcode*.app') for v in disks for p in sorted(v.glob(pattern))]


def developer_dirs():
    """Developer folders that may hold the Metal toolchain: DEVELOPER_DIR, the one xcode-select points at, Xcode*.app in
    /Applications, then any Xcode Spotlight knows (one kept outside /Applications, for example next to the game)."""
    found = [os.environ['DEVELOPER_DIR']] if os.environ.get('DEVELOPER_DIR') else []
    try:
        found.append(subprocess.check_output(['xcode-select', '-p'], text=True, stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.CalledProcessError):
        pass
    found += [str(p / 'Contents/Developer') for p in sorted(Path('/Applications').glob('Xcode*.app'))]
    found += [str(p / 'Contents/Developer') for p in sorted(Path.home().glob('Applications/Xcode*.app'))]
    # An Xcode kept on another volume, at its top or one folder down (Spotlight may not index it)
    found += [str(p / 'Contents/Developer') for p in xcodes_on_volumes(Path('/Volumes'))]
    try:
        spotlight = subprocess.check_output(['mdfind', "kMDItemCFBundleIdentifier == 'com.apple.dt.Xcode'"], text=True,
                                            stderr=subprocess.DEVNULL)
        found += [line + '/Contents/Developer' for line in spotlight.splitlines() if line.endswith('.app')]
    except (OSError, subprocess.CalledProcessError):
        pass
    return list(dict.fromkeys(d for d in found if d))


def metal_compiler():
    """(compiler, its version, the environment to run it with), or None. Apple's offline shader compiler comes with an
    Xcode's optional Metal toolchain, not the command line tools, so when the selected folder has none the other Xcodes
    on this Mac are tried."""
    for developer in developer_dirs():
        env = dict(os.environ, DEVELOPER_DIR=developer)
        found = subprocess.run(['xcrun', '--find', 'metal'], capture_output=True, text=True, env=env)
        metal = found.stdout.strip()
        if found.returncode or not metal:
            continue
        version = subprocess.run([metal, '--version'], capture_output=True, text=True, env=env)
        if not version.returncode and version.stdout:
            return metal, version.stdout.splitlines()[0], env
    return None


# The options of totk_precise_opts() in nvn_mtl.m: the translated shaders need exactly rounded float arithmetic.
METAL_FLAGS = ['-fmetal-math-mode=safe']
# Adapted from stan69b/nxnative oot-clean 56b73f21 (seedds, MIT); see THIRD_PARTY_NOTICES.md.
METAL_BRACKET_LIMIT = 256
_BRACKETS = bytes.maketrans(b'([{)]}', b'((()))')
_NOT_BRACKETS = bytes(c for c in range(256) if c not in b'([{)]}')


def bracket_depth(msl):
    """Count the combined nesting of all three bracket kinds in generated MSL."""
    # shortcut: comments/literals count too; use a lexer if this accepts arbitrary handwritten MSL.
    marks = Path(msl).read_bytes().translate(_BRACKETS, _NOT_BRACKETS)
    return max(itertools.accumulate(1 if c == 0x28 else -1 for c in marks), default=0)


def metal_flags(msl):
    """Raise the parser limit only for deeply nested generated sources (unrolled early-exit loops)."""
    # A higher parser limit changes no code generation: keep it out of METAL_FLAGS and the shared cache stamp.
    if bracket_depth(msl) > METAL_BRACKET_LIMIT:
        return [*METAL_FLAGS, '-fbracket-depth=1024']
    return METAL_FLAGS


def variant_folder(game):
    """Where the game keeps the source of each patched shader variant it compiled while it was played (nvn_mtl.m
    variant_library: sampler border colours, missing varyings, the layer index, no depth output, MetalFX roles), named by
    its SHA-256: the player's shader cache, ~/Library/Application Support/MacNativeGames/<game>/shader-cache/rt-<chain>."""
    return Path.home()/'Library/Application Support/MacNativeGames'/APPS[game][2]/'shader-cache/rt-totk-native-v9-unverified/variants'


def variant_sources(game):
    """The recorded variant sources whose name is their SHA-256 (anything else is left out). Compiled ahead with the
    startup shaders, they are loaded by the game instead of compiled when a draw first needs them: 80-225 ms each on the
    submit thread with a cold Metal cache, and most of those draws cannot be deferred (2026-10-22)."""
    folder = variant_folder(game)
    found = sorted(folder.glob('*.metal')) if folder.is_dir() else []
    return [p for p in found if len(p.stem) == 64 and sha256(p) == p.stem]


NO_METAL_COMPILER = ('no Metal shader compiler was found: it comes with an Xcode\'s Metal toolchain (Xcode > Settings > '
                     'Components > Metal Toolchain, or xcodebuild -downloadComponent MetalToolchain), not with the command '
                     'line tools xcode-select may point at; with an Xcode elsewhere, run with '
                     'DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer (its path)')


REFUSED_LIBS = 'refused.json'   # build/shader-libs/: the digests the compiler of compiler.txt did not compile


def refused_shader_libs(tree, compiler):
    """The startup shaders (by their source's SHA-256) the Metal compiler `compiler` (metal_compiler()'s second item)
    refused in the work folder's last step_shader_libs; empty when another compiler made those libraries or none did."""
    libs = tree/'build/shader-libs'
    try:
        if (libs/'compiler.txt').read_text() != ' '.join([compiler, *METAL_FLAGS]):
            return frozenset()
        return frozenset(json.loads((libs/REFUSED_LIBS).read_text()))
    except (OSError, ValueError, TypeError):
        return frozenset()


def step_shader_libs(tree, logs, *, version='v0', required=False):
    """Compile the startup shaders ahead of time. Metal's own cache of shaders compiled at launch does not follow the
    app to a folder whose path has another length (step_warm_metal); these files go inside the app. Each is named by the
    SHA-256 of its source, so the game loads only an exact match, and a rebuild reuses every shader that did not change.
    required: no compiler is an error (update_runtime.py --seed / --shader-libs), not a skip. A new seed without its
    libraries leaves the game compiling its shaders from source at every cold start: an app updated that way had
    libraries for 1,890 of the 17,884 shaders its warm-up loads (2026-11-18)."""
    sources = sorted((tree/f'build/shader-seed/{version}').glob('*.metal'))
    found = metal_compiler()
    if not found:
        if required:
            raise BuildError(f'{NO_METAL_COMPILER}; the app was not changed')
        say('3/4 shaders: WARNING: no Metal toolchain (xcodebuild -downloadComponent MetalToolchain), so the startup shaders '
            "go into Metal's cache for the app's location at the end of the build instead; moving the app makes them cold again")
        return
    metal, compiler, metal_env = found
    libs = tree/'build/shader-libs'
    stamp = libs/'compiler.txt'
    identity = ' '.join([compiler, *METAL_FLAGS])
    if stamp.is_file() and stamp.read_text() != identity:
        shutil.rmtree(libs)
    libs.mkdir(parents=True, exist_ok=True)
    stamp.write_text(identity)
    todo = {}
    known = seed_digests(tree/f'build/shader-seed/{version}')   # the digests the seed's preparation checked
    for src in sources:
        digest = seed_sha256(src.parent, src.name, known)
        if not (libs/f'{digest}.metallib').is_file():
            todo.setdefault(digest, src)
    variants = [] if ns2_game(version) else variant_sources('botw' if version.startswith('botw') else 'totk')   # patched variants: TOTK / BotW only
    for src in variants:
        if not (libs/f'{src.stem}.metallib').is_file():
            todo.setdefault(src.stem, src)
    say(f'3/4 shaders: compiling {len(todo)} of {len(sources)} startup shaders and {len(variants)} patched variants ahead of time')

    def compile_one(item):
        digest, src = item
        partial = libs/f'{digest}.partial'
        flags = metal_flags(src) if ns2_game(version) else METAL_FLAGS
        r = subprocess.run([metal, *flags, '-o', partial, src], capture_output=True, text=True, env=metal_env)
        if r.returncode:
            partial.unlink(missing_ok=True)
            return digest, f'{src.name}\n{r.stdout}{r.stderr}'
        partial.replace(libs/f'{digest}.metallib')
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        refused = [f for f in pool.map(compile_one, todo.items()) if f]
    failed = [text for _, text in refused]
    # the sources this compiler (compiler.txt) refused: update_runtime.py does not count them as libraries to complete,
    # so one shader the compiler cannot take does not send every later express update through the completion
    (libs/REFUSED_LIBS).write_text(json.dumps(sorted(digest for digest, _ in refused)))
    log = logs/'shader-libs.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('\n'.join(failed))
    (libs/f'variants-{version}.json').write_text(json.dumps([p.stem for p in variants if (libs/f'{p.stem}.metallib').is_file()]))
    if failed:   # the game compiles these from source at launch, as before
        say(f'   {len(failed)} shaders did not compile ahead of time; they are compiled at launch ({log})')


def build_launcher(tree, version, logs, env):
    """Compatibility entry for runtime updates: the launcher now links into the game binary."""
    binary = tree / ('build/totk-native' if version == 'v0' else f'build/totk-native-{version}')
    if not binary.is_file():
        raise BuildError(f'{binary}: build the runtime before placing its embedded launcher')


def build_warm_tool(tree, logs, env):
    """build/warm-metal-cache: used only while packaging (step_warm_metal); not part of the app. The release's prebuilt
    one of this source when there is one (tools/prebuilt.py)."""
    if prebuilt.place(REPO, 'warm-metal-cache', tree / 'build/warm-metal-cache'):
        return
    prebuilt.compiler_needed('the warm-up tool')
    run(['xcrun', 'clang', '-fobjc-arc', '-O2', '-Wall', '-Wextra', 'tools/warm_metal_cache.m', '-framework', 'Metal',
         '-framework', 'Foundation', '-o', 'build/warm-metal-cache'], logs / 'warm-metal-cache-build.log', cwd=tree, env=env)


# games/totk/Makefile's SHADER_LIST ?= of each version (the list its pso_manifest.tsv / pso_title.tsv come from)
SHADER_LISTS = {'botw160': '../botw/assets/shader_list.tsv', 'botw190': '../botw/assets/shader_list.tsv',
                'dkb': '../dkb/assets/shader_list.tsv', 'pkp': '../pokopia/assets/shader_list.tsv'}


def make_game_data(tree, version, logs, env):
    """make game-data-<version> (games/totk/Makefile GAME_DATA, and Breath of the Wild's aoc-config.txt rule): its Python
    steps, so no make is needed (tests/test_prebuilt.py checks them against the Makefile for every version)."""
    py = tree / '.venv/bin/python'
    steps = [('prepare_runtime.py',), ('prepare_romfs_backend.py',), ('prepare_shared_fonts.py',)]
    if 'aoc-config.txt' in game_data_files(version) + game_data_optional(version):   # the add-on content volumes, none given or not
        steps.append(('prepare_romfs_backend.py', '--aoc'))
    for script, *extra in steps:
        log = logs / f'game-data-{script[:-3]}{"".join(extra).replace("--", "-")}.log'
        run([py, f'scripts/{script}', '--version', version, *extra], log, cwd=tree, env=env)


def make_runtime(tree, version, logs, env, *, data=True):
    """make runtime-<version> (data) or binary-<version>: the game binary and its pso lists (and the game data folder).
    The binary is the release's prebuilt one of this source when there is one (tools/prebuilt.py: a player needs no
    command line tools); the rest are Python steps, run here without make then."""
    name = prebuilt.runtime_name(version)
    if not prebuilt.place(REPO, name, tree / 'build' / name):
        prebuilt.compiler_needed(f'the {version} runtime')
        target = ('runtime' if data else 'binary') + ('' if version == 'v0' else f'-{version}')
        run(['make', f'-j{os.cpu_count() or 4}', target], logs / 'runtime.log', cwd=tree, env=env)
        return
    shader_list = (env or {}).get('SHADER_LIST') or SHADER_LISTS.get(version, 'assets/shader_list.tsv')
    run([tree / '.venv/bin/python', 'scripts/shader_list.py', 'export', shader_list, 'build/pso_manifest.tsv',
         'build/pso_title.tsv'], logs / 'pso-lists.log', cwd=tree, env=env)
    if data:
        make_game_data(tree, version, logs, env)


def step_binary(tree, game, keys, env, logs, *, version="v0", title='0100f2c0115b6000'):
    say('4/4 app: building the game binary (the launcher, app/launcher.m, is part of it)')
    make_runtime(tree, version, logs, env)
    build_warm_tool(tree, logs, env)
    if game is not None and not (tree / 'build/AppIcon.icns').exists():   # the game's own icon from its control data; optional (none from a dump folder yet)
        try:
            run([tree / '.venv/bin/python', 'scripts/extract_app_icon.py', game, '--keys', keys, '--title', title, '--output', 'build/AppIcon.icns'],
                logs / 'app_icon.log', cwd=tree)
        except BuildError as e:
            say(f'   no app icon, the app gets the default one ({str(e).splitlines()[0]})')


_libc = None


def clonefile(src, dst):
    """macOS clonefile(2): an APFS clone of a file or a whole folder (no extra space) in one call, without starting a
    program for it (an app holds about 50,000 shader files per version: one cp each took minutes, 2026-10-19). False
    when it cannot: another volume or file system, or dst exists."""
    global _libc
    if _libc is None:
        import ctypes
        _libc = ctypes.CDLL(None, use_errno=True)
        _libc.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    return _libc.clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0


def clone(src, dst):
    """APFS clone when on the same volume (no extra space), else a copy; an existing dst is replaced."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    if not clonefile(src, dst):
        shutil.copy2(src, dst)


def copy_tree(src, dst):
    """The files of src in dst: one clone of the whole folder when dst does not exist yet, else file by file."""
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if clonefile(src, dst):
            return
    for p in sorted(src.rglob('*')):
        if p.is_file():
            clone(p, dst / p.relative_to(src))


class run_outside_bundle:
    """A program of an app being assembled, run without running anything inside that app: its first program run makes macOS
    check the whole bundle once (Gatekeeper / XProtect read all 17 GB, 237 s measured 2026-11-03; the check stays with
    the folder, which is why install_app keeps the installed one), and the app being assembled is a new folder
    (update_runtime.py's .partial clone, a build's work copy) whose check is thrown away with it. The program is cloned
    to `outside` (a folder of the work tree, in no bundle) and run through a link at `link` inside the app: it finds its
    neighbours by the path it was started by (nvn_mtl.m exe_rel: shader-libs, the shader map), while macOS assesses the
    file the link points to. The link and the clone go once the run is over; nothing of it stays in the app or its seal.
        with run_outside_bundle(src, link, outside) as program: run([program, ...], ...)"""
    def __init__(self, src, link, outside):
        self.src, self.link, self.real = Path(src), Path(link), Path(outside) / Path(link).name   # the same name: the process's
    def __enter__(self):                                                                          # (game_slot.c pid_is_game)
        self.real.parent.mkdir(parents=True, exist_ok=True)
        clone(self.src, self.real)
        self.link.unlink(missing_ok=True)
        self.link.symlink_to(self.real)
        return self.link
    def __exit__(self, *exc):
        self.link.unlink(missing_ok=True)
        self.real.unlink(missing_ok=True)
        return False


def remove_tree(path):
    """Remove a bundle. Finder can put .DS_Store back while it is being deleted, which makes the last rmdir fail."""
    for _ in range(5):
        try:
            shutil.rmtree(path)
            return
        except OSError as error:
            if error.errno != 66 or not path.exists():
                raise
            time.sleep(0.2)
    shutil.rmtree(path)


def data_bundle_info(bundle_id, version, display_version=None):
    """The Info.plist of a game data bundle, as data_bundle writes it (an adopted bundle must have the same)."""
    return plistlib.dumps(dict(
        CFBundleIdentifier=f'{bundle_id}.data.{version}', CFBundleName='Game data', CFBundlePackageType='BNDL',
        CFBundleShortVersionString=display_version or VERSIONS[version]['display_version'], CFBundleVersion='1'))


def adoptable_bundle(image, app, version, info):
    """The app's signed game data bundle when the work folder's image was taken from it (adopt_game_data recorded where
    from, its size and modification time) and the bundle is unchanged since and has this build's Info.plist, else None."""
    source = app_game_data(app, version)
    if source is None:
        return None
    try:
        report = json.loads((image.parent / 'index.json').read_text())
        st = (source / 'Contents/Resources/romfs.bin').stat()
        if (report.get('adopted_from') == str(source / 'Contents/Resources/romfs.bin')
                and report.get('adopted_size') == st.st_size and report.get('adopted_mtime_ns') == st.st_mtime_ns
                and (source / 'Contents/_CodeSignature/CodeResources').is_file()
                and (source / 'Contents/Info.plist').read_bytes() == info):
            return source
    except (OSError, ValueError):
        pass
    return None


def data_bundle(tree, version, logs, *, bundle_id=BUNDLE_ID, display_version=None, app=None):
    """The RomFS image (16 GB) as a bundle of its own, signed once and kept in the work folder (build/data-bundles). The
    app carries a clone of it in Contents/Helpers, and the app's seal records only its signature: sealing the image
    inside the app hashed all 16 GB on every packaging (88 s on an M4 Mac mini, 2026-10-20), now only when the image
    changed (the stamp names the image: size, mtime and the SHA-256 the extraction verified, extracted/<version>/romfs/
    index.json). Not its inode, which an APFS clone of the work folder changes: a clone signed all 16 GB again (8 min on
    the external disk, 2026-10-22). The game opens the image through a link at its usual place,
    extracted/<version>/romfs/romfs.bin, and checks its SHA-256 itself as before (runtime/romfs.c)."""
    image = tree / f'extracted/{version}/romfs/romfs.bin'
    bundle = tree / f'build/data-bundles/GameData-{version}.bundle'
    stamp = bundle.with_name(bundle.name + '.json')
    st = image.stat()
    try:
        sha = json.loads((image.parent / 'index.json').read_text()).get('romfs_sha256')
    except (OSError, ValueError):
        sha = None
    want = dict(format=2, size=st.st_size, mtime_ns=st.st_mtime_ns, sha256=sha) if sha else \
        dict(format=1, size=st.st_size, mtime_ns=st.st_mtime_ns, inode=st.st_ino)
    try:
        have = json.loads(stamp.read_text())
        if (bundle / 'Contents/_CodeSignature/CodeResources').is_file():
            if have == want:
                return bundle
            if (want['format'] == 2 and have.get('format') == 1 and have.get('size') == st.st_size
                    and have.get('mtime_ns') == st.st_mtime_ns):   # an older stamp (or a clone's: other inode, same file)
                stamp.write_text(json.dumps(want))
                return bundle
    except (OSError, ValueError):
        pass
    info = data_bundle_info(bundle_id, version, display_version)
    tmp = bundle.with_name(bundle.name + '.partial')
    if tmp.exists():
        shutil.rmtree(tmp)
    source = adoptable_bundle(image, app, version, info)
    if source:   # the image came from this bundle and is the verified one: its signature is this image's
        say(f'4/4 app: the game data bundle is the one {Path(app).name} carries, signed for this same image: not signed again')
        copy_tree(source, tmp)
    else:
        why = ('there is no signed game data bundle in this work folder' if not bundle.exists() else
               'the image changed since the bundle was signed (it was extracted again)')
        say(f'4/4 app: signing the game data once (a minute or two; later builds reuse it): {why}')
        clone(image, tmp / 'Contents/Resources/romfs.bin')
        (tmp / 'Contents/Info.plist').write_bytes(info)
        run(['codesign', '--force', '--sign', '-', tmp], logs / f'sign-data-{version}.log')   # nested: not the app
        # Checked once here, where the 16 GB are hashed anyway; an app carrying this bundle checks only its own seal (which
        # records this bundle's signature), not --deep (55 s on each packaging, 2026-10-21).
        run(['codesign', '--verify', '--strict', tmp], logs / f'verify-data-{version}.log')
    stamp.unlink(missing_ok=True)
    if bundle.exists():
        shutil.rmtree(bundle)
    tmp.rename(bundle)
    write_stamp = stamp.with_name(stamp.name + '.tmp')
    write_stamp.write_text(json.dumps(want))
    write_stamp.replace(stamp)
    return bundle


GAME_DATA = ('runtime-tables.bin', 'romfs-config.txt', 'shared-fonts.txt', 'rewriter.txt')   # games/totk/runtime/game_data.h


def game_data_files(version):
    return GAME_DATA + (('aoc-config.txt',) if version.startswith('botw') else ()) + \
        (('process.txt',) if ns2_game(version) else ())   # GAME_NS2 reads the NPDM's system resource size (runtime/services.c)


def game_data_optional(version):
    """Game data files an app may lack: Bananza's add-on configuration, which an app packed before 2026-11-23 does not have
    (runtime/aoc_romfs.c then lists no add-on), so its express update still needs no full rebuild."""
    return ('aoc-config.txt',) if version == 'dkb' else ()


def place_game_data(tree, res, version):
    """build/game-data/<version>: what the runtime reads from the player's files at start instead of having it compiled in
    (module tables, RomFS / add-on content / font sizes and hashes; games/totk/runtime/game_data.h), at the same place in
    the app."""
    data, dst = tree / f'build/game-data/{version}', res / f'build/game-data/{version}'
    missing = [name for name in game_data_files(version) if not (data / name).is_file()]
    if missing:
        raise BuildError(f'{data}: {", ".join(missing)} missing (games/totk/Makefile game-data-{version})')
    for name in game_data_files(version) + tuple(n for n in game_data_optional(version) if (data / n).is_file()):
        clone(data / name, dst / name)


def resolve_lists(tree, res, game, logs, shared=None):
    """The warm-up lists of the app (build/pso_manifest.tsv, pso_title.tsv): the shared shader list's rows of this game
    version, each variant named as the app's seed serves its bind state (shader_list.py resolve). shared: another list
    than the work folder's copy (update_runtime.py: the newest from GitHub)."""
    ns2 = ns2_game(game)
    shared = shared or (tree.parent / 'botw/assets/shader_list.tsv' if game == 'botw' else
                        tree.parent / ns2['folder'].name / 'assets/shader_list.tsv' if ns2 else tree / 'assets/shader_list.tsv')
    run([tree/'.venv/bin/python', 'scripts/shader_list.py', 'resolve', res/'build/shader-seed', shared,
         res/'build/pso_manifest.tsv', res/'build/pso_title.tsv'], logs/'shader-list-resolve.log', cwd=tree)


def romfs_runtime_index(tree, version, logs):
    """extracted/<version>/romfs/runtime-index.bin, the runtime's index of the image, made from its index.json by
    scripts/prepare_romfs_backend.py as make game-data makes it: again when it is missing or older than index.json. True
    when the folder then holds romfs.bin, index.json and that index. #2303: an image an express update took from the app
    (adopt_game_data, which writes romfs.bin and index.json) had no index, and prepare_prompt_hud.py stopped on it."""
    folder = tree / f'extracted/{version}/romfs'
    image, listing, index = folder / 'romfs.bin', folder / 'index.json', folder / 'runtime-index.bin'
    if not image.is_file() or not listing.is_file():
        return False
    if not index.is_file() or index.stat().st_mtime_ns < listing.stat().st_mtime_ns:
        say(f'   the work folder\'s {version} game data has no runtime index of its own yet: made from its index.json')
        run([tree / '.venv/bin/python', 'scripts/prepare_romfs_backend.py', '--version', version],
            logs / f'romfs-index-{version}.log', cwd=tree)
    return index.is_file()


def prepare_prompt_assets(tree, app, version, logs, *, prompt_app=None):
    """Bind the live HUD masks to this player's verified game image, without packaging pixels."""
    res = app / 'Contents/Resources/totk'
    if version == 'v143':
        # A fresh app has not received its GameData bundle yet. Runtime updates
        # can instead read the installed app when no extraction cache is kept.
        # The work folder's image is read only with its runtime index (#2303).
        romfs = tree / f'extracted/{version}/romfs'
        source = ['--romfs', romfs] if romfs_runtime_index(tree, version, logs) else ['--app', prompt_app or app]
        run([tree / '.venv/bin/python', tree / 'scripts/prepare_prompt_hud.py', *source,   # Python 3.14: compression.zstd (#2099)
             '--version', version, '--output', res / 'build/prompt-hud.tsv'], logs / 'prompt-hud.log')


def place_runtime(tree, app, version, logs, *, game='totk', lists=True, prompt_app=None, shared=None):
    """The parts of the app made from this repository alone, which update_runtime.py replaces in an installed app: the
    game binary, the launcher, the shader tools and the warm-up lists exported from the shared shader list. Everything
    else in the app comes from the player's game files (place_game_data, the rewritten modules, the RomFS, the seed).
    lists=False keeps the app's warm-up lists (update_runtime.py, when the app's seed predates its shader-keys.json);
    else resolve_lists makes them anew, from shared when given (update_runtime.py: the newest list)."""
    res = app / 'Contents/Resources/totk'   # the launcher's game folder, for both games (app/launcher.m)
    # The FXAA reference requires its notice in binary distributions; runtime updates use this same packaging path.
    for name in ('fxaa', 'smaa'):
        notice = tree / f'third_party/{name}/LICENSE.txt'
        if notice.is_file():
            clone(notice, res / f'licenses/{name}.txt')
    clone(tree / ('build/totk-native' if version == 'v0' else f'build/totk-native-{version}'), res / 'build/totk-native')
    clone(tree / 'build/spirv-cross/spirv-cross', res / 'build/spirv-cross/spirv-cross')
    clone(tree / 'prebuilt/macos-arm64/totk_xlate', res / 'build/shader-service/totk_xlate')   # where totk_shader_rt.m looks for it
    prepare_prompt_assets(tree, app, version, logs, prompt_app=prompt_app)
    if lists:
        resolve_lists(tree, res, game, logs, shared=shared)
    clone(res / 'build/totk-native', app / f'Contents/MacOS/{APPS[game][2]}')


def same_game_data(before, bundle):
    """Whether the installed bundle can stand in for the signed copy from the work folder."""
    if before.is_symlink():
        return False
    image = 'Contents/Resources/romfs.bin'
    try:
        old, wanted = (before / image).lstat(), (bundle / image).lstat()
        return (stat.S_ISREG(old.st_mode) and stat.S_ISREG(wanted.st_mode)
                and (old.st_size, old.st_mtime_ns) == (wanted.st_size, wanted.st_mtime_ns)
                and all((before / name).read_bytes() == (bundle / name).read_bytes() for name in HELPER_SIGNATURE))
    except OSError:
        return False


def place_data_bundle(bundle, app, res, version, *, installed=None):
    """Place the signed data and its relative link, favoring a same-volume clone of unchanged installed data."""
    target = app / 'Contents/Helpers' / bundle.name
    reused = False
    if installed is not None:
        before = installed / 'Contents/Helpers' / bundle.name
        if same_game_data(before, bundle):
            target.parent.mkdir(parents=True, exist_ok=True)
            reused = clonefile(before, target)
    if reused:
        say('   game data: APFS clone from the installed app')
    else:
        copy_tree(bundle, target)
    link = res / f'extracted/{version}/romfs/romfs.bin'
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(os.path.relpath(target / 'Contents/Resources/romfs.bin', link.parent))


def library_game_data(game, version, base=None):
    """--mac-game-data library: where the launcher looks for the RomFS image of an app that carries none (app/launcher.m):
    <base>/<version>, base being the folder --mac-game-data-folder names (the app's Info.plist MNGGameDataFolder), else the
    game's data folder's GameData. One base can hold both games: their versions are named apart."""
    base = base or Path.home() / 'Library/Application Support/MacNativeGames' / APPS[game][2] / 'GameData'
    return base / version


def place_library_image(tree, game, version, base=None, *, expected_romfs=None):
    """--mac-game-data library: the RomFS image in library_game_data instead of the app, put there once per image (an APFS
    clone when the work folder is on the same volume, else a 16 GB copy). romfs.sha256 is written last, so the launcher
    never takes a half-copied image; the image is not hashed here (the extraction checked it against the pin, and the
    runtime checks it once more at its first start). Returns whether it was put there now."""
    image, sha = tree / f'extracted/{version}/romfs/romfs.bin', (expected_romfs or VERSIONS[version]['romfs'])['sha256']
    folder = library_game_data(game, version, base)
    target, mark = folder / 'romfs.bin', folder / 'romfs.sha256'
    try:
        if mark.read_text().strip() == sha and target.stat().st_size == image.stat().st_size:
            return False
    except OSError:
        pass
    mark.unlink(missing_ok=True)
    partial = folder / 'romfs.bin.partial'
    clone(image, partial)
    partial.replace(target)
    written = mark.with_name(mark.name + '.tmp')
    written.write_text(sha + '\n')
    written.replace(mark)
    return True


def seal_problem(app):
    """Verify the app's own seal and return codesign's diagnostic on failure."""
    result = subprocess.run(['codesign', '--verify', '--strict', '-v', app], capture_output=True,
                            text=True, errors='replace')
    if result.returncode == 0:
        return None
    lines = [line.strip() for line in (result.stderr + '\n' + result.stdout).splitlines() if line.strip()]
    return '; '.join(lines[:6]) or f'codesign exited with status {result.returncode}'


def app_seal_valid(app):
    """The app's own seal records each helper bundle's signature."""
    return seal_problem(app) is None


class _AppMoves:
    """Keep rename inverses until publication finishes; do not discard the fresh data before then."""
    def __init__(self):
        self.done = []
        self.discard = []
        self.recovery_failed = False

    def move(self, source, target):
        source.rename(target)
        self.done.append((source, target))

    def restore(self, checkpoint=0):
        while len(self.done) > checkpoint:
            source, target = self.done[-1]
            try:
                if source.exists() or source.is_symlink():
                    raise OSError(f'recovery destination already exists: {source}')
                target.rename(source)
            except OSError as error:
                self.recovery_failed = True
                raise BuildError(f'App update rollback could not restore {target} to {source}: {error}. '
                                 'Files have been retained; recover them before rebuilding.') from error
            self.done.pop()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if kind is not None and not self.recovery_failed:
            self.restore()
        elif kind is None:
            for path in self.discard:
                try:
                    remove_tree(path)
                except OSError as cleanup_error:
                    say(f'Could not remove temporary game data {path}: {cleanup_error}')
        return False


def keep_game_data(new, old, *, verify=app_seal_valid, _moves=None):
    """When the app being replaced carries the same signed game data as the new one (the same signature, which names the
    image's SHA-256, the same Info.plist and image size), move its data bundle into the new app in place of the fresh
    clone. The image keeps its inode and times, so the runtime's RomFS verification record (runtime/romfs.c, keyed by
    them) still matches and the first start after a packaging does not hash 16 GB again (19.5 s, 2026-10-21). An image
    changed since keeps nothing either: its modification time moved, so the runtime hashes it and refuses it. Called when
    the old app no longer runs, just before it is replaced; if the new app's seal does not verify, the clone goes back."""
    if _moves is None:
        with _AppMoves() as moves:
            return keep_game_data(new, old, verify=verify, _moves=moves)
    image = 'Contents/Resources/romfs.bin'
    swapped, start = [], len(_moves.done)
    helpers = new / 'Contents/Helpers'
    for bundle in sorted([*helpers.glob('GameData-*.bundle'), *helpers.glob('ShaderData-*.bundle'), *helpers.glob('Pipelines-*.bundle')]):
        # ShaderData (shader_bundle) the same way: 117,000 files moved instead of cloned, sealed and deleted (2026-11-03);
        # in update_runtime.py's new app it is only its signature (Info.plist, _CodeSignature), what the app's seal records.
        # Pipelines: Ocarina of Time's pipeline archive (games/oot/build.py pipeline_bundle, 6.8 GB), the same way (2026-11-16)
        before = old / 'Contents/Helpers' / bundle.name
        if bundle.name.startswith('Pipelines-') and (bundle / 'Contents/Resources').is_dir():
            continue  # a complete staged archive must not be replaced with the installed copy
        if not all((before / rel).is_file() and (before / rel).read_bytes() == (bundle / rel).read_bytes()
                   for rel in ('Contents/_CodeSignature/CodeResources', 'Contents/Info.plist')):
            continue
        if bundle.name.startswith('GameData-'):
            if bundle.name in ('GameData-ss.bundle', 'GameData-worldend.bundle'):
                # SS and Worldend store verified directory trees, whose complete file hashes are
                # sealed in files.json (ss_bundle.signed_bundle), rather than romfs.bin.
                manifest = 'Contents/Resources/files.json'
                if not (before/manifest).is_file() or (before/manifest).read_bytes() != (bundle/manifest).read_bytes():
                    continue
            elif not (before / image).is_file() or (before / image).stat().st_size != (bundle / image).stat().st_size:
                continue
        fresh = new.with_name(f'{new.name}.{bundle.name}.fresh')   # outside the app: anything extra in it fails the seal
        if fresh.exists():
            remove_tree(fresh)
        checkpoint = len(_moves.done)
        _moves.move(bundle, fresh)
        try:
            _moves.move(before, bundle)
        except OSError:
            _moves.restore(checkpoint)
            continue
        swapped.append((bundle, fresh))
    seal_error = None
    if swapped and not verify(new):   # one check of the seal for every bundle moved (16 s each)
        if any(not (fresh / 'Contents/Resources').is_dir() for _, fresh in swapped):
            try:
                seal_error = seal_problem(new)
            except OSError as error:
                seal_error = str(error)
        _moves.restore(start)
        swapped = []
    _moves.discard.extend(fresh for _, fresh in swapped)
    for bundle in [*helpers.glob('ShaderData-*.bundle'), *helpers.glob('Pipelines-*.bundle')]:   # a signature-only bundle must have been replaced
        if not (bundle / 'Contents/Resources').is_dir():
            detail = f' ({seal_error})' if seal_error else ''
            raise BuildError(f'{bundle.name}: the installed app\'s {"pipeline archive" if bundle.name.startswith("Pipelines-") else "shader data"} could not be moved into the new app{detail}; the installed app is unchanged')
    return any(bundle.name.startswith('GameData-') for bundle, _ in swapped)


def sign_app(app, logs):
    # Seal the bundle, including Info.plist and game resources. Copied helper
    # executables keep their existing signatures and byte identity. Checked once by install_app.
    # The designated requirement is the bundle ID alone, not the ad-hoc default (this build's code hash): macOS keeps what
    # the player allowed the app (Privacy & Security: a removable volume or Documents, where the checkout may be) by
    # that requirement, so a grant survives the next build or update instead of
    # being asked again (user 2026-10-31).
    bundle_id = plistlib.loads((Path(app) / 'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier')
    requirement = [f'-r=designated => identifier "{bundle_id}"'] if bundle_id else []
    run(['codesign', '--force', '--sign', '-', *requirement, app], logs / 'sign-app.log')


def remove_in_background(path):
    """Delete a replaced app after the new one is in place, without waiting: its 90,000 shader files took 25 s."""
    subprocess.Popen(['rm', '-rf', str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def install_app(new, out, *, verify=None, remove=None):
    """Put the signed app `new` at `out`. Its seal is checked before it is installed: by keep_game_data when it moves
    installed helpers, else here (a seal that does not verify stops the build and leaves the installed
    app as it is). The installed .app folder stays and takes the new contents; the replaced contents go to a folder whose
    name is not an app's, deleted in the background with any left by an earlier packaging. Returns whether the installed
    game data was kept."""
    verify, remove = verify or app_seal_valid, remove or remove_in_background
    verified = False

    def check(app):
        nonlocal verified
        verified = verify(app)
        return verified

    with _AppMoves() as moves:
        kept = out.exists() and keep_game_data(new, out, verify=check, _moves=moves)
        if not verified and not verify(new):
            problem = seal_problem(new)
            detail = f' (codesign --verify --strict: {problem})' if problem else ''
            raise BuildError(f'{new}: verification of the new app failed{detail}; the installed app is unchanged')
        leftovers = sorted(out.parent.glob(f'{glob.escape(out.name)}.replaced-*'))
        if out.exists():
            # The .app folder itself stays: macOS keeps its first-run check of an app (Gatekeeper / XProtect read the whole
            # bundle, 185-200 s for the 17 GB one) with the folder. A new folder with the same contents was scanned again,
            # new Contents in the same folder were not (2026-10-22). Everything in it moves out, the new Contents move in.
            old = out.with_name(f'{out.name}.replaced-{os.getpid()}')
            if old.exists():
                remove_tree(old)
            old.mkdir()
            for entry in list(out.iterdir()):
                moves.move(entry, old / entry.name)
            for entry in list(new.iterdir()):
                moves.move(entry, out / entry.name)
            new.rmdir()
            leftovers.append(old)
        else:
            moves.move(new, out)
    for path in leftovers:
        remove(path)
    return kept


def check_seed(tree, version, *, game='totk'):
    """The prepared startup shader seed (version, translation chain, size, every file's SHA-256); its manifest."""
    seed = tree/f'build/shader-seed/{version}'
    if not (seed/'seed-manifest.json').is_file():
        raise BuildError('startup shader seed was not prepared; refusing an app without first-launch warm-up data')
    try:
        report = json.loads((seed/'seed-manifest.json').read_text())
        known = seed_digests(seed)
        if (report['version'] != version or report['chain'] != 'totk-native-v9-unverified' or
                report['shaders'] < (8000 if game == 'totk' else 2000) or not report['files'] or any(
                    Path(name).name != name or seed_sha256(seed, name, known) != digest for name, digest in report['files'].items())):
            raise ValueError('version, translation chain or file hash differs')
    except (ValueError, KeyError, OSError, TypeError) as error:
        raise BuildError(f'invalid prepared startup shader seed: {error}') from None
    return report


def shader_libs_of(tree, version, report):
    """The compiled libraries the app carries: the startup shaders' (step_shader_libs, named in the seed's manifest) and
    the recorded variants' (variants-<version>.json)."""
    libs = []
    for src in sorted((tree/f'build/shader-seed/{version}').glob('*.metal')):   # each named in the manifest, its hash checked
        lib = tree/f'build/shader-libs/{report["files"][src.name]}.metallib'
        if lib.is_file():
            libs.append(lib)
    listed = tree/f'build/shader-libs/variants-{version}.json'
    for digest in json.loads(listed.read_text()) if listed.is_file() else []:
        lib = tree/f'build/shader-libs/{digest}.metallib'
        if len(digest) == 64 and all(c in '0123456789abcdef' for c in digest) and lib.is_file() and lib not in libs:
            libs.append(lib)
    return libs


SHADER_DATA = ('shader-seed', 'shader-libs')   # build/<name> in the app: links into its ShaderData-<version>.bundle


def shader_bundle(tree, version, logs, *, game='totk', bundle_id=BUNDLE_ID):
    """The startup shader seed (about 85,000 files) and the compiled libraries (about 29,000) as a bundle of their own,
    signed once and kept in the work folder (build/shader-bundles), like the game data (data_bundle): the app carries it
    in Contents/Helpers and its seal records only the bundle's signature. Inside the app the 117,000 files were cloned,
    sealed (54 s), and deleted again on every packaging (2026-11-03); update_runtime.py now moves the installed app's
    bundle into the new app instead (keep_game_data). The game reads them through links at their usual places
    (build/shader-seed, build/shader-libs; place_shader_bundle), and still reads the seed in place: the bundle is inside a
    sealed app (totk_shader_seed.h totk_seed_sealed). The Mac's pipeline files, which every new game binary makes again,
    are not in it (build/pipelines, mac_pipelines). Made again when a file of the seed or the list of libraries changed."""
    report = check_seed(tree, version, game=game)
    seed, libs = tree/f'build/shader-seed/{version}', shader_libs_of(tree, version, report)
    bundle = tree/f'build/shader-bundles/ShaderData-{version}.bundle'
    stamp = bundle.with_name(bundle.name + '.json')
    files = sorted(p for p in seed.iterdir() if p.is_file())
    want = dict(format=1, seed=hashlib.sha256(''.join(f'{p.name} {p.stat().st_size} {p.stat().st_mtime_ns}\n' for p in files).encode()).hexdigest(),
                libs=hashlib.sha256(''.join(f'{p.name}\n' for p in libs).encode()).hexdigest())
    try:
        have = json.loads(stamp.read_text()) if (bundle / 'Contents/_CodeSignature/CodeResources').is_file() else None
    except (OSError, ValueError):
        have = None
    if have == want:
        return bundle
    say('4/4 app: the shader data bundle is made again: ' + (
        'there is none in this work folder' if have is None else
        'files of the startup shader seed changed' if have.get('seed') != want['seed'] else
        'the list of shader libraries changed' if have.get('libs') != want['libs'] else 'its record is of another format'))
    stamp.unlink(missing_ok=True)
    seal_shader_bundle(bundle, seed, libs, version, logs, bundle_id)
    stamp.write_text(json.dumps(want))
    return bundle


def seal_shader_bundle(bundle, seed, libs, version, logs, bundle_id):
    """A ShaderData bundle at `bundle` from the seed folder and the library files, signed and checked. The Mac's pipeline
    files an older app kept in its seed (pipelines-*) stay out: build/pipelines holds them now."""
    say('4/4 app: signing the startup shaders once (about a minute; later builds and updates reuse them)')
    tmp = bundle.with_name(bundle.name + '.partial')
    if tmp.exists():
        shutil.rmtree(tmp)
    res = tmp / 'Contents/Resources'
    copy_tree(seed, res / 'shader-seed')
    for old in (res / 'shader-seed').glob('pipelines-*'):
        old.unlink()
    (res / 'shader-libs').mkdir(parents=True, exist_ok=True)
    for lib in libs:
        clone(lib, res / 'shader-libs' / lib.name)
    import plistlib
    (tmp / 'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
        CFBundleIdentifier=f'{bundle_id}.shaders.{version}', CFBundleName='Startup shaders', CFBundlePackageType='BNDL',
        CFBundleShortVersionString=VERSIONS[version]['display_version'], CFBundleVersion='1')))
    run(['codesign', '--force', '--sign', '-', tmp], logs / f'sign-shaders-{version}.log')   # nested: not the app
    run(['codesign', '--verify', '--strict', tmp], logs / f'verify-shaders-{version}.log')
    if bundle.exists():
        shutil.rmtree(bundle)
    tmp.rename(bundle)
    return bundle


def app_shader_bundle(app, version):
    """The app's ShaderData bundle (shader_bundle), or None for an app made before it (seed and libraries in build/)."""
    bundle = Path(app) / f'Contents/Helpers/ShaderData-{version}.bundle'
    return bundle if (bundle / 'Contents/Resources/shader-seed').is_dir() and not bundle.is_symlink() else None


def clone_app_except(src, dst, skip):
    """src cloned to dst as copy_tree does, but for `skip` (a folder inside src, or several), which becomes a link to
    src's: what update_runtime.py assembles beside the installed app, with the installed shader data and pipeline archive
    read through the link (the probe, the pipeline tool) instead of 117,000 files cloned (31 s) and deleted again."""
    skips = (skip,) if isinstance(skip, (str, os.PathLike)) else tuple(skip)
    dst.mkdir(parents=True)
    for child in src.iterdir():
        target = dst / child.name
        if child in skips:
            target.symlink_to(child.resolve())
        elif child.is_symlink():
            target.symlink_to(os.readlink(child))
        elif child.is_dir() and any(s.is_relative_to(child) for s in skips):
            clone_app_except(child, target, skips)
        elif child.is_dir():
            copy_tree(child, target)
        else:
            clone(child, target)


def app_pipeline_bundle(app, version):
    """The app's Pipelines bundle (pipeline_bundle), or None for an app made before it (build/pipelines in its Resources)."""
    bundle = Path(app) / f'Contents/Helpers/Pipelines-{version}.bundle'
    return bundle if (bundle / 'Contents/Resources/pipelines').is_dir() and not bundle.is_symlink() else None


HELPER_SIGNATURE = ('Contents/_CodeSignature/CodeResources', 'Contents/Info.plist')


def pipeline_files_stamp(folder):
    """What an app's pipeline archive is (pipeline_bundle): each pipelines-* file's name and size, an archive file also by
    its modification time (mac_pipeline_files clones it, keeping the time of the file the tool wrote, so an archive the
    tool did not write again keeps its stamp), the small index files by their bytes (written on every packaging)."""
    h = hashlib.sha256()
    for p in sorted(p for p in Path(folder).iterdir() if p.is_file() and p.name.startswith('pipelines-')):
        st = p.stat()
        h.update(f'{p.name} {st.st_size} {st.st_mtime_ns if p.suffix in (".metalarchive", ".mtl4a") else sha256(p)}\n'.encode())
    return h.hexdigest()


def bundle_file_identities(bundle):
    """Identities of all regular files and paths of all directories in a bundle."""
    identities = {}
    try:
        if not stat.S_ISDIR(bundle.lstat().st_mode):
            return None
        pending = [bundle]
        while pending:
            for path in pending.pop().iterdir():
                info = path.lstat()
                name = path.relative_to(bundle).as_posix()
                if stat.S_ISDIR(info.st_mode):
                    identities[name] = None
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode):
                    identities[name] = file_identity(info)
                else:
                    return None
    except OSError:
        return None
    return identities


def pipeline_bundle_identity(bundle):
    """Identities of all files in a verified pipeline bundle, including its seal."""
    identities = bundle_file_identities(bundle)
    if not identities:
        return None
    if all(identities.get(name) for name in HELPER_SIGNATURE) and any(
        identity and identity[2] and name.startswith('Contents/Resources/pipelines/pipelines-')
        and name.endswith(('.metalarchive', '.mtl4a')) for name, identity in identities.items()
    ):
        return identities
    return None


def pipeline_bundle(files, bundle, bundle_id, logs, *, digests=None):
    """The Mac's pipeline archive (mac_pipelines; the files mac_pipeline_files wrote into `files`) as a signed bundle of its
    own at `bundle` in the work folder, like the shader data (shader_bundle), signed again only when an archive file
    changed. In the app's Resources it was sealed on every update: Ocarina of Time's 6.8 GB took 59 of its 69 s of
    signing and 10.5 s of every seal check, Tears of the Kingdom's 2.3 GB 25 s (2026-11-16,
    scratch/runs/2026-11/express-speed). The app reads it through build/pipelines (link_pipelines)."""
    stamp = bundle.with_name(bundle.name + '.json')
    want = {'format': 2, 'files': digests if digests is not None else pipeline_files_stamp(files),
            'bundle_id': bundle_id}
    have = read_json_dict(stamp)
    if have.get('inputs') == want and have.get('identity') and pipeline_bundle_identity(bundle) == have['identity']:
        return bundle
    say('   signing the pipeline archive bundle')
    bundle.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.pipelines-', dir=bundle.parent))
    tmp = stage / bundle.name
    moves = _AppMoves()
    try:
        dest = tmp / 'Contents/Resources/pipelines'
        dest.mkdir(parents=True)
        names = sorted(digests) if digests is not None else sorted(p.name for p in files.glob('pipelines-*') if p.is_file())
        for name in names:
            clone(files / name, dest / name)
        (tmp / 'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier=bundle_id, CFBundleName='Pipelines', CFBundlePackageType='BNDL',
            CFBundleShortVersionString='1', CFBundleVersion='1')))
        run(['codesign', '--force', '--sign', '-', tmp], logs / 'sign-pipelines.log')   # nested: not the app
        run(['codesign', '--verify', '--strict', tmp], logs / 'verify-pipelines.log')
        identity = pipeline_bundle_identity(tmp)
        if not identity:
            raise BuildError(f'incomplete signed pipeline bundle: {tmp}')
        with moves:
            if bundle.exists() or bundle.is_symlink():
                moves.move(bundle, stage / 'previous')
            moves.move(tmp, bundle)
            write_json_atomic(stamp, {'inputs': want, 'identity': identity})
    finally:
        if not moves.recovery_failed:
            remove_tree(stage)
    return bundle


def place_helper(bundle, app, installed):
    """A signed helper bundle (shader data, pipelines) in the new app's Contents/Helpers. When the installed app
    (`installed`, or None) carries the same one (the same signature and Info.plist), only its signature goes in and
    install_app moves the installed bundle in (keep_game_data), as update_runtime.py does for the shader data
    (shader_signature_only); else the whole bundle is cloned. Whatever was at its place (a link clone_app_except left, an
    older copy) is replaced. Returns whether only the signature went in."""
    target = Path(app) / 'Contents/Helpers' / bundle.name
    before = Path(installed) / 'Contents/Helpers' / bundle.name if installed else None
    same = before is not None and not before.is_symlink() and all(
        (before / rel).is_file() and (before / rel).read_bytes() == (bundle / rel).read_bytes() for rel in HELPER_SIGNATURE)
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        remove_tree(target)
    if same:
        shader_signature_only(app, bundle)
    else:
        copy_tree(bundle, target)
    return same


def link_pipelines(app, res, name):
    """build/pipelines: a link to the app's Pipelines bundle (relative: the app moves), where the game reads its archive
    (totk_pipeline_archive.h par_load_prebuilt, exe_rel("pipelines")). An older app's own folder goes out of the app and
    is deleted later, as link_shader_data does."""
    link = res / 'build/pipelines'
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.is_file():
        link.unlink()
    elif link.is_dir():
        aside = app.with_name(f'{app.name}.pipelines.old')
        if aside.exists():
            remove_tree(aside)
        link.rename(aside)
        remove_in_background(aside)
    link.symlink_to(os.path.relpath(app / 'Contents/Helpers' / name / 'Contents/Resources/pipelines', link.parent))


def shader_signature_only(app, installed):
    """In place of the link clone_app_except left, the installed ShaderData bundle's signature alone (Info.plist and
    _CodeSignature): the app's seal records only that (2026-11-03: a seal made so verifies once the whole bundle is moved
    in), and install_app moves the installed bundle in (keep_game_data), which refuses an app it could not complete."""
    bundle = Path(app) / 'Contents/Helpers' / installed.name
    if bundle.is_symlink():
        bundle.unlink()
    (bundle / 'Contents').mkdir(parents=True)
    clone(installed / 'Contents/Info.plist', bundle / 'Contents/Info.plist')
    copy_tree(installed / 'Contents/_CodeSignature', bundle / 'Contents/_CodeSignature')


def link_shader_data(app, res, name):
    """build/shader-seed and build/shader-libs: links to the app's ShaderData bundle (relative: the app moves)."""
    target = app / 'Contents/Helpers' / name / 'Contents/Resources'
    for rel in SHADER_DATA:
        link = res / 'build' / rel
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.is_file():
            link.unlink()
        elif link.is_dir():   # an older app's own folder (update_runtime.py migrate_shader_data): out of the app, deleted later
            aside = app.with_name(f'{app.name}.{rel}.old')
            if aside.exists():
                remove_tree(aside)
            link.rename(aside)
            remove_in_background(aside)
        link.symlink_to(os.path.relpath(target / rel, link.parent))


def place_shader_bundle(bundle, app, res):
    """The signed shader data in the app (Contents/Helpers), and the links the game reads it by."""
    copy_tree(bundle, app / 'Contents/Helpers' / bundle.name)
    link_shader_data(app, res, bundle.name)


def place_seed(tree, app, res, version, logs, *, game='totk', bundle_id=BUNDLE_ID):
    """The startup shader seed, checked, with the libraries step_shader_libs compiled for it and for the recorded variants,
    as the app's shader data bundle (shader_bundle). Also update_runtime.py --seed."""
    place_shader_bundle(shader_bundle(tree, version, logs, game=game, bundle_id=bundle_id), app, res)


_LIBPROC = None


def _libproc():
    global _LIBPROC
    if _LIBPROC is None:
        lib = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        _LIBPROC = lib
    return _LIBPROC


def running_executables():
    """(pid, executable path) of the processes this user can see. Not through ps: /bin/ps is setuid and cannot run under
    this machine's storage guard (2026-11-15: "Operation not permitted: 'ps'"); games/oot/scripts/dev/game_slot.py reads
    processes the same way. A failed listing raises, so a query error is never taken for "no game running"."""
    lib = _libproc()
    n = lib.proc_listallpids(None, 0)
    if n <= 0:
        raise OSError(ctypes.get_errno(), 'cannot list processes')
    cap = n + 64
    pids = (ctypes.c_int * cap)()
    n = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    if n <= 0:
        raise OSError(ctypes.get_errno(), 'cannot list processes')
    found, path = [], ctypes.create_string_buffer(4096)
    for pid in pids[:min(n, cap)]:
        if pid > 0 and lib.proc_pidpath(pid, path, 4096) > 0:
            found.append((pid, path.value.decode(errors='replace')))
    return found


def process_args(pid):
    """A process's command line (its arguments joined by spaces, as ps -o args prints them), or None when it has exited.
    sysctl KERN_PROCARGS2: an int argc, the executable path, padding zeros, then argv. Any other failure raises."""
    libc = ctypes.CDLL(None, use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)   # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(0)
    for buf in (None, True):
        if buf:
            buf = ctypes.create_string_buffer(size.value)
        if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            error = ctypes.get_errno()
            if error in (errno.ESRCH, errno.EINVAL):
                return None   # gone (EINVAL is what the kernel answers for a pid that has exited)
            raise OSError(error, f'cannot read the arguments of process {pid}')
    raw = buf.raw[:size.value]
    argc, rest = int.from_bytes(raw[:4], 'little'), raw[4:]
    start = rest.find(b'\0')
    while 0 <= start < len(rest) and rest[start] == 0:
        start += 1
    return ' '.join(a.decode(errors='replace') for a in rest[start:].split(b'\0')[:argc])


def wait_until_closed(out, prefix=''):
    """Preparing/signing a replacement is safe while playing; replacing the resources of an active game is not. Wait
    without closing the player."""
    old_binaries = [out/'Contents/Resources/totk/build/totk-native'] + [out/f'Contents/MacOS/{a[2]}' for a in APPS.values()]
    old_binaries = [b for b in old_binaries if b.is_file()]   # the game runs as the app's executable (Contents/MacOS)
    notified = 0
    while old_binaries:
        binaries = {str(b.resolve()) for b in old_binaries}
        running = False
        for pid, binary in running_executables():
            if binary not in binaries:
                continue
            command = process_args(pid)
            if command is None:
                continue   # the process exited between the two queries
            options = command[len(binary) + 1:].split() if command.startswith(binary + ' ') else []
            # The update window of an app built before 13 November 2026 (the settings panel's Update page, removed
            # since: updates go through MNG Launcher) uses the game's executable and waits for this installer.
            if options == ['--update-check'] or (len(options) == 2 and options[0] == '--update-install'
                                                and options[1].isdigit() and int(options[1]) > 0):
                continue
            running = True
            break
        if not running:
            break
        if time.monotonic()-notified >= 60:
            say(f'{prefix}replacement is ready; waiting for the running game to close before updating it')
            notified = time.monotonic()
        time.sleep(2)


def record_update_source(info, work):
    """Where an update (MNG Launcher, update_runtime.py) finds what made the app: this checkout, the work folder
    (update_runtime.py --work) and the Python that runs update_runtime.py. update_runtime.py writes them again."""
    info['MNGSourceRepo'] = str(REPO)
    info['MNGWorkFolder'] = str(Path(work).resolve())
    info['MNGBuildPython'] = sys.executable


WORK_FOLDERS = 'MacNativeGames-work'   # docs/install.md, Folders; MNG Launcher (tools/builder_jobs) uses the same


def default_work(out, game):
    """The work folder of a build run without --work, and why, one rule for build_app.py, update_runtime.py and MNG Launcher
    (user 2026-11-12: "目录规范要和 launcher 统一"): the one the app at out records, when there is one (a rebuild then
    reuses that build's files, and an express update finds them); else <the folder above the apps folder>/MacNativeGames-work/
    <game>, on the app's volume (the game data is cloned, not copied) and outside the folder that holds the apps; with the
    apps in a folder whose parent cannot be written (/Applications), ~/MacNativeGames-work/<game>. Until then the default
    was a TOTK_build next to the game file, and the Launcher used a third place."""
    out = Path(out)
    work = _recorded_work_path(out)
    if work is not None:
        return work, f'recorded by {out.name}'
    base = out.parent.parent
    if base == Path(base.anchor) or not os.access(base, os.W_OK):
        base = Path.home()
    return base / WORK_FOLDERS / game, f'{WORK_FOLDERS}/{game} beside the folder of the app'


def _recorded_work_path(app, *, volumes=Path('/Volumes'), mounted=os.path.ismount):
    """Find the recorded path, checking its volume before trusting its directories."""
    try:
        recorded = plistlib.loads((app / 'Contents/Info.plist').read_bytes()).get('MNGWorkFolder')
    except (OSError, ValueError, plistlib.InvalidFileException, AttributeError):
        recorded = None
    if not isinstance(recorded, str) or not recorded:
        return None
    work = Path(recorded)
    if work.is_relative_to(volumes):
        parts = work.relative_to(volumes).parts
        if parts:
            volume = volumes / parts[0]
            if not mounted(volume):
                raise BuildError(f'the work folder {app.name} records, {work}, is on {volume}, a volume that is not mounted. '
                                 f'Connect or mount the volume and try again, or pass --work <a folder of your choice>.')
    return work


def recorded_work_folder(app, name):
    """Reuse or recreate the app's recorded folder, with the legacy fallback for apps without a record."""
    app = Path(app)
    work = _recorded_work_path(app)
    if work is None:
        return app.parent / name, f'the app records no work folder; using {name} next to the app'
    if work.is_dir():
        return work.resolve(), 'recorded by the app'
    return work, 'recorded by the app; it is missing, so it is made again there'


def source_commit():
    """The short hash of the commit this checkout is on (user 2026-10-25: the HUD shows it, to tell which commit an app
    was built from; uncommitted changes are not shown), or '' outside a git checkout."""
    # GitHub Release launchers use a verified source snapshot, with no .git directory.
    marker = REPO / '.mng-source-commit'
    if marker.is_file():
        return marker.read_text().strip()[:7]
    result = subprocess.run(['git', '-C', REPO, 'rev-parse', '--short=7', 'HEAD'], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ''


LAUNCHER_BUNDLE_ID = 'org.macnativegames.launcher'


def launcher_app():
    """The MNG Launcher that runs this build, or None: the app bundled_job.py names (MNG_LAUNCHER_APP), else the one
    whose bundled Python runs this script (an express update started from a terminal with the Python an app recorded)."""
    named = os.environ.get('MNG_LAUNCHER_APP')
    candidates = [Path(named)] if named else []
    for python in (Path(sys.executable).absolute(), Path(sys.executable).resolve()):   # a virtual environment's links to it
        candidates += [folder for folder in python.parents if folder.suffix == '.app']
    for app in candidates:
        try:
            info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
        if info.get('CFBundleIdentifier') == LAUNCHER_BUNDLE_ID:
            return info
    return None


def launcher_version():
    """For the HUD's build line (user 2026-11-18: "版本号 旁边 显示 launcher的版本号（launcher版本号放第一）"): the version of
    the released MNG Launcher that runs this build (it carries its source archive, as the Launcher's own isRelease).
    'dev' for a development build: a Launcher made from a checkout runs it (its version string is a placeholder, and the
    Launcher's own label says 开发版 there), or it is run from a git checkout without a Launcher. '' otherwise."""
    info = launcher_app()
    if info is not None and isinstance(info.get('MNGSourceArchiveSHA256'), str):
        return str(info.get('CFBundleShortVersionString') or '')
    return 'dev' if info is not None or (REPO / '.git').exists() else ''


def record_launcher_version(info):
    """MNGLauncherVersion in an app's Info.plist (app/launcher.m -> TOTK_LAUNCHER_VERSION, shared/runtime/hud_box.h):
    the Launcher of this build, not of an earlier one."""
    version = launcher_version()
    if version:
        info['MNGLauncherVersion'] = version
    else:
        info.pop('MNGLauncherVersion', None)


def write_main_build_id(nso, target):
    if not nso.is_file():
        return
    with nso.open('rb') as f:
        f.seek(0x40)
        build_id = f.read(20)
    if len(build_id) != 20:
        raise BuildError(f'{nso}: too short to hold a build ID')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(build_id.hex().upper() + '\n')


def app_modules(version):
    """The rewritten modules an app of this version carries: the ones its verified values name (rewritten_sha256), which the
    rewrite made and checked. Not a fixed main / sdk / subsdk0: Bananza has no subsdk0 (2026-11-12: its first app build
    stopped copying rewritten/dkb/subsdk0.patched.bin)."""
    return [f'rewritten/{version}/{name}' for name in sorted(VERSIONS[version]['rewritten_sha256'])]


def step_app(tree, out, logs, *, version="v0", game='totk', game_data='app', game_data_folder=None, native_4k=False, native_5k=None):
    expected = VERSIONS[version]
    app_name, bundle_id, executable = APPS[game]
    tmp = out.with_name(out.name + '.partial')
    if tmp.exists():
        remove_tree(tmp)
    res = tmp / 'Contents/Resources/totk'   # the launcher's game folder, for both games (app/launcher.m)
    files = app_modules(version) + [f'extracted/{version}/romfs/runtime-index.bin']   # romfs.bin: data_bundle
    for index in expected.get('aoc', {}):   # Only installed, verified expansion pass volumes.
        if not (tree / f'extracted/{version}/aoc/{index}/index.json').is_file():
            continue
        files += [f'extracted/{version}/aoc/{index}/romfs.bin', f'extracted/{version}/aoc/{index}/runtime-index.bin']
    for rel in files:
        clone(tree / rel, res / rel)
    write_main_build_id(tree / f'extracted/{version}/exefs/main', res / f'extracted/{version}/exefs/main.build-id')
    for rel in (f'extracted/{version}/romfs-patches', f'extracted/{version}/romfs-patches-out', 'extracted/firmware/shared-fonts'):
        if (tree / rel).is_dir():   # Breath of the Wild has no RomFS overlays
            copy_tree(tree / rel, res / rel)
    botw_5k = game == 'botw' and native_5k_enabled('macos', version, native_5k, native_4k)
    if game == 'botw' and (native_4k or botw_5k):   # the runtime sizes the code-owned heaps for this capability
        (res / f'extracted/{version}/native-4k').write_text('3840x2160\n')   # game_patches_botw.c native_4k_app
    if botw_5k:
        (res / f'extracted/{version}/native-5k').write_text('5120x2880\n')
    place_seed(tree, tmp, res, version, logs, game=game, bundle_id=bundle_id)
    # after the checks above: signing it is slow
    place_game_data(tree, res, version)
    place_runtime(tree, tmp, version, logs, game=game)
    mac_pipelines(tree, res, version, logs, installed=out if out.exists() else None)   # before the seal: the Pipelines bundle (build/pipelines)
    if game_data == 'library':
        folder = library_game_data(game, version, game_data_folder)
        say(f'4/4 app: the game data goes to {folder}, not into the app (put there once; later builds reuse it)')
        place_library_image(tree, game, version, game_data_folder)
    else:
        place_data_bundle(data_bundle(tree, version, logs, bundle_id=bundle_id, app=out), tmp, res, version)
    info = dict(CFBundleDevelopmentRegion='en', CFBundleExecutable=executable, CFBundleIdentifier=bundle_id, CFBundleName=app_name,
                CFBundleDisplayName=app_name, CFBundlePackageType='APPL', CFBundleShortVersionString=expected['display_version'],
                CFBundleVersion=str(expected['version'] + 1), LSMinimumSystemVersion='26.0', NSHighResolutionCapable=True,
                LSApplicationCategoryType='public.app-category.action-games', LSSupportsGameMode=True,
                GCSupportsControllerUserInteraction=True,
                CFBundleLocalizations=list(GAME_LANGUAGES) + (['pt-BR'] if version in ('v143', 'botw190') else []))
    icon = tree / 'build/AppIcon.icns'
    if icon.exists():
        clone(icon, tmp / 'Contents/Resources/AppIcon.icns')
        info['CFBundleIconFile'] = 'AppIcon'
    info['MNGContributionFolder'] = str(contrib_folder())   # app/launcher.m contrib_file: where players find it
    if game_data == 'library' and game_data_folder:
        info['MNGGameDataFolder'] = str(game_data_folder)   # app/launcher.m: where the image is, before the data folder's GameData
    commit = source_commit()
    if commit:
        info['MNGSourceCommit'] = commit   # app/launcher.m -> TOTK_SOURCE_COMMIT: the HUD box shows which commit the app is
    record_launcher_version(info)          # and, before it, the Launcher that built it
    record_update_source(info, tree.parent)
    if version in ('v143', 'botw160', 'botw190') and native_5k is not None:
        info['MNGNative5K'] = native_5k   # explicit on/off survives runtime updates; absent means automatic
    import plistlib
    (tmp / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    (tmp / 'Contents/PkgInfo').write_bytes(b'APPL????')
    sign_app(tmp, logs)  # A failed seal must not remove the previous working app.
    wait_until_closed(out, '4/4 app: ')
    if install_app(tmp, out):
        say('4/4 app: the game data is unchanged; kept the installed copy, so the first start need not verify it again')


PAR_SCHEMA = 6   # games/totk/third_party/d2r_gfx/gfx/nvn/totk_pipeline_archive.h PAR_SCHEMA


def mac_pipeline_files(made, seed, arch, chain, *, validate=None, host_os=None):
    """Publish the selected archive files and index after validating the proposed result."""
    batches = []
    for folder, ext, prefix in ((made, 'metalarchive', ''), (made.parent / 'pipelines-mtl4', 'mtl4a', 'm4-')):
        for archive in folder.glob(f'*.{ext}'):
            keys = archive.with_suffix('.keys')
            try:
                modified = keys.stat().st_mtime_ns
            except FileNotFoundError:
                continue
            name = prefix + archive.stem
            batches.append((modified, name, archive, keys))
    # A key belongs to the newest file that lists it, across both archive formats.
    owners = {}
    batches.sort()
    batch_keys = []
    for _, name, archive, keys in batches:
        unique = dict.fromkeys(key for key in keys.read_text().split('\n') if key)
        owners.update(dict.fromkeys(unique, name))
        batch_keys.append((name, archive, unique))
    archives, index = {}, []
    for name, archive, keys in batch_keys:
        rows = [f'{key}\t{name}' for key in keys if owners[key] == name]
        if rows:
            archives[f'pipelines-{arch}-{name}{archive.suffix}'] = archive
            index.extend(rows)
    generated = {}
    lowered = made / 'float-rmw-lowered.txt'
    keys = sorted({c[1] for c in (line.split('\t') for line in lowered.read_text().splitlines()) if len(c) == 2 and c[0] == arch and c[1]}
                  ) if lowered.is_file() else []
    if index:
        generated[f'pipelines-{arch}.tsv'] = ('\n'.join(index) + '\n').encode()
        identity = {
            'schema': PAR_SCHEMA, 'chain': chain, 'arch': arch, 'pipelines': len(index),
        }
        if host_os:
            identity['os'] = host_os
        generated[f'pipelines-{arch}.json'] = (json.dumps(identity, indent=1) + '\n').encode()
        if keys:
            generated[f'pipelines-{arch}-lowered.txt'] = ('\n'.join(keys) + '\n').encode()
    seed.mkdir(parents=True, exist_ok=True)
    with (seed.parent / f'.{seed.name}.publish.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _publish_pipeline_files(seed, archives, generated, owners, validate)
    return len(index)


def _publish_pipeline_files(seed, archives, generated, owners, validate):
    sidecar = '.archive-sources.json'
    known = verification_records(seed / sidecar)
    stage = Path(tempfile.mkdtemp(prefix=f'.{seed.name}.publish-', dir=seed.parent))
    new, before = stage / 'new', stage / 'before'
    new.mkdir()
    before.mkdir()
    moves = _AppMoves()
    try:
        records, digests = {}, {}
        for name, source in archives.items():
            target = seed / name
            source_info = source.lstat()
            if not stat.S_ISREG(source_info.st_mode) or not source_info.st_size:
                raise BuildError(f'invalid pipeline archive: {source}')
            source_id = file_identity(source_info)
            previous = known.get(name, [])
            pinned = previous[2] if isinstance(previous, list) and len(previous) == 3 else None
            digest = pinned if pinned and previous[0] == source_id else sha256(source)
            try:
                target_info = target.lstat()
            except FileNotFoundError:
                target_info = None
            target_id = file_identity(target_info) if target_info and stat.S_ISREG(target_info.st_mode) else None
            target_digest = (pinned if pinned and target_id == previous[1] else sha256(target)) if target_id else None
            if target_digest != digest:
                staged = new / name
                clone(source, staged)
                if sha256(staged) != digest:
                    raise BuildError(f'pipeline archive changed during publication: {source}')
            records[name] = [source_id, target_id, digest]
            digests[name] = digest
        digests.update((name, hashlib.sha256(content).hexdigest()) for name, content in generated.items())
        if validate is not None:
            generated.update(validate(owners, digests))
        # A rename can update a file's ctime. Capture the new identity once the
        # transaction is in place, so the next run can reuse the verified digest.
        for name, content in generated.items():
            target = seed / name
            if target.is_symlink() or not target.is_file() or target.read_bytes() != content:
                (new / name).write_bytes(content)
        wanted = set(archives) | set(generated)
        obsolete = sorted(path.name for path in seed.glob('pipelines-*') if path.name not in wanted)
        staged_names = sorted(path.name for path in new.iterdir())
        with moves:
            for name in (*staged_names, *obsolete):
                old = seed / name
                if old.exists() or old.is_symlink():
                    moves.move(old, before / name)
                if (new / name).exists():
                    moves.move(new / name, old)
            for name in set(staged_names) & archives.keys():
                records[name][1] = file_identity((seed / name).lstat())
            if known != records:
                write_json_atomic(seed / sidecar, {'schema': 1, 'files': records})
    finally:
        if not moves.recovery_failed:
            remove_tree(stage)


def mac_pipelines(tree, res, version, logs, installed=None):
    """The Mac's pipeline archive, made while packaging (user 2026-10-29: "mac的 管线 预热 和iPhone 一样 放在打包阶段做 不在app里做了"):
    the game binary's pipeline-archive mode (TOTK_PIPELINE_ARCHIVE_HOST=1) makes every pipeline of the warm-up lists from
    the libraries the game itself loads (the app's shader-libs) on this Mac's GPU, so the first start takes them from the
    app instead of filling its archive before the title (par_load_prebuilt). They are kept in build/mac-pipelines/<version>;
    when the lists, the seed or the game binary changed, every listed pipeline is made against them (TOTK_PAR_RECHECK=1:
    Metal compares the functions and state), so only the ones described otherwise now are compiled and written again
    (nvn_mtl.m mtl_pipeline_archive_tool, par_stale; user 2026-11-11: "如何让 快速更新 不要这么容易失效"). Until then any
    such change threw them all away. The tool runs from the app's build folder
    (where the game finds shader-libs and the seed) under its own name: the game lock takes any totk-native* process for
    a game (runtime/game_slot.c pid_is_game). On another Mac's GPU the files are not used and that Mac fills its own, as
    before; nothing here can make the build fail."""
    build = res / 'build'
    seed = build / 'shader-seed'
    lists = [p for p in (build / 'pso_title.tsv', build / 'pso_manifest.tsv', seed / 'pso_manifest.tsv') if p.is_file()]
    manifest = seed / 'seed-manifest.json'
    if not lists or not manifest.is_file():
        say('4/4 app: no warm-up lists or no seed, so the first start fills the pipeline archive itself')
        return
    work = tree / f'build/mac-pipelines/{version}'
    # The compiled libraries the tool loads (shader-libs, named by their source's SHA-256) are inputs too: pipelines made
    # while a shader was compiled from source may not match the function its offline library holds (a wrong file is a
    # miss, totk_pipeline_archive.h), so a new library set checks the archive against them (TOTK_PAR_RECHECK).
    libs = ''.join(f'{p.name}\n' for p in sorted((build / 'shader-libs').glob('*.metallib'))).encode()
    want = hashlib.sha256(b''.join(p.read_bytes() for p in [manifest, *lists, build / 'totk-native']) + libs).hexdigest()
    stamp = work / 'inputs.txt'
    was = stamp.read_text().split() if stamp.is_file() else []
    kept = was == [want]
    recheck = was[:1] != [want]   # other shaders, lists or binary: checked against the archive, not thrown away
    work.mkdir(parents=True, exist_ok=True)
    tool = build / 'mac-pipeline-archive'
    tool.unlink(missing_ok=True)   # left by an interrupted build (a link since 2026-11-03, a copy before)
    say("4/4 app: making the pipeline archive for this Mac's GPU, so the first start needs no warm-up before the title"
        + (' (kept from the last build)' if kept else ' (checking the last build\'s against this one)' if (work / 'cache/pipelines').is_dir()
           else ' (a few minutes the first time)'))
    t0 = time.time()
    try:
        with run_outside_bundle(build / 'totk-native', tool, tree / 'build/outside-bundle') as program:
            run([program, f'rewritten/{version}', 'pipeline-archive', *lists], logs / 'mac-pipelines.log', cwd=res,
                env=dict(os.environ, TOTK_SHADER_CACHE=str(work / 'cache'), TOTK_SHADER_SEED_DIR=str(seed),
                         TOTK_PIPELINE_ARCHIVE_HOST='1', TOTK_DEBUG_LOG='1', TOTK_PAR_RECHECK='1' if recheck else '0'))
    except (BuildError, OSError) as e:
        report = last_json(logs / 'mac-pipelines.log') or {}
        if not report.get('write_failed') or not report.get('render'):
            say(f'   not done, the first start fills it instead: {str(e).splitlines()[0]}')
            return
        # Some files could not be written (another program removed Metal's work folder, 2026-10-29: 21 of 3,400): the
        # rest go in, the first start makes the missing ones, the next build retries them (the stamp says partial).
        say(f"   {report['write_failed']} archive files not written, the first start makes those pipelines")
        stamp.write_text(want + ' partial\n')
    else:
        stamp.write_text(want + '\n')
        report = last_json(logs / 'mac-pipelines.log') or {}
    finally:
        tool.unlink(missing_ok=True)
    arch, chain = report.get('arch'), json.loads(manifest.read_text()).get('chain')
    if not arch or not chain:
        say(f'   no GPU architecture or chain in the report, the first start fills it instead (see {logs / "mac-pipelines.log"})')
        return
    # Into the work folder, then the app as a signed bundle of its own (pipeline_bundle), read through build/pipelines
    # (link_pipelines): unchanged, it goes in as its signature and the installed app's bundle is moved in (place_helper,
    # install_app). `installed`: the app being replaced (update_runtime.py, shader_update.py, a rebuild over it), or None.
    files = work / 'files'
    n = mac_pipeline_files(work / 'cache/pipelines', files, arch, chain)
    app = res.parents[2]
    if not n:   # no archive: none in the app either, as before (its build/pipelines held no pipelines-* then)
        for old in (app / 'Contents/Helpers').glob('Pipelines-*.bundle'):
            old.unlink() if old.is_symlink() else remove_tree(old)
        if (build / 'pipelines').is_symlink():
            (build / 'pipelines').unlink()
    else:
        bundle = pipeline_bundle(files, tree / f'build/pipeline-bundles/Pipelines-{version}.bundle',
                                 f'org.macnativegames.pipelines.{version}', logs)
        kept = place_helper(bundle, app, installed)
        link_pipelines(app, res, bundle.name)
        say('   pipeline archive: ' + ('unchanged, the installed app\'s bundle is moved in' if kept else 'its bundle goes into the app'))
    say(f"   {n:,} pipelines for {arch} in {time.time() - t0:.0f} s ({report.get('failed', 0)} failed); "
        "another Mac's GPU fills its own on the first start")


def say_device_pipelines(logs):
    """What build_ipa.py did about the device's pipeline archive (its "pipelines:" lines), for the player."""
    log = logs / 'build-ipa.log'
    for line in log.read_text(errors='replace').splitlines() if log.is_file() else []:
        if line.startswith('pipelines: '):
            say('   ' + line)


def last_json(log):
    """The tool's report: its last line that is a JSON object."""
    for line in reversed(log.read_text(errors='replace').splitlines()):
        if line.startswith('{'):
            try: return json.loads(line)
            except ValueError: pass
    return None


def metal_cache_users():
    """Programs that have the Metal library cache of programs without an app bundle open, as 'name (pid)'. Whatever a
    program compiles there while another program that opened it first is running is lost when that other program quits
    (2026-10-18: 20 new libraries found while it ran, 2 after it quit; a packaging run with a short-lived probe running at
    its start kept 1 of 64)."""
    try:
        cache = subprocess.run(['getconf', 'DARWIN_USER_CACHE_DIR'], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return []
    files = sorted(str(f) for f in Path(cache, 'com.apple.metal').glob('*/libraries.*'))
    if not files:
        return []
    try:
        listed = subprocess.run(['lsof', '-F', 'pc', '--', *files], capture_output=True, text=True).stdout
    except OSError:
        return []
    users, pid = set(), None
    for line in listed.splitlines():
        if line.startswith('p'):
            pid = line[1:]
        elif line.startswith('c') and pid:
            users.add(f'{line[1:]} ({pid})')
    return sorted(users)


def step_warm_metal(tree, out, logs):
    """Compile the app's startup shaders once into this Mac's Metal cache (2026-10-18). The game compiles each of them from
    source when it first meets it, and Metal keeps the result keyed by the source text, the compile options and the length
    of the path of the compiling program's folder (only its length: another folder with a path as long finds them too);
    on a Mac that has never compiled them (a new Mac, after the system purged its cache, or after the app moved) the game's
    background warm-up spends about 3 minutes (M4, 8 threads) compiling them, and the world stutters if the player goes
    in before it is done. The tool (games/totk/tools/warm_metal_cache.m) compiles the same files with the same options from
    the game binary's own folder, and is removed again afterwards (the app's signature seals that folder). It runs only
    while no other program has Metal's cache open (what it compiled would be lost when that program quits), and the
    result is checked in a new process. Nothing here can make the build fail: without it the game compiles the shaders
    itself, as before."""
    build = out / 'Contents/Resources/totk/build'
    seed = build / 'shader-seed'
    tool = build / 'warm-metal-cache'   # next to the game binary: Metal matches the length of the program's folder path
    tool.unlink(missing_ok=True)        # left by an interrupted build
    sources = sorted(seed.glob('*_b.metal'))
    if sources and all((build / 'shader-libs' / f'{sha256(src)}.metallib').is_file() for src in sources):
        say('4/4 app: the startup shaders are compiled into the app (step_shader_libs), so Metal\'s cache needs no warming')
        return
    users = metal_cache_users()
    if users or subprocess.run(['pgrep', '-q', 'totk-native']).returncode == 0 or \
            subprocess.run(['pgrep', '-qf', '/Contents/MacOS/(TOTK|BotW)$']).returncode == 0:
        who = ', '.join(users) if users else 'a game'
        say(f"4/4 app: {who} has Metal's shader cache open, so the startup shaders are compiled on the first start instead "
            '(what this build compiled now would be lost when that program quits)')
        return
    # about 46 a second on an M4 Max (#410: 1.4.3's 33,266 in 720 s); 8 GB Macs swap and take much longer
    say(f"4/4 app: compiling the {len(sources):,} prepared shaders for this Mac's GPU once (about {max(1, round(len(sources) / 46 / 60))} "
        "minutes on an M4 Max, much longer on an 8 GB Mac; saved on the first start)")
    t0 = time.time()
    try:
        clone(tree / 'build/warm-metal-cache', tool)
        run([tool, seed], logs / 'warm-metal-cache.log')
        run([tool, seed, '--verify', '64'], logs / 'warm-metal-cache-verify.log', quiet=False)
    except (BuildError, OSError) as e:
        say(f'   not done, the first start compiles them instead: {str(e).splitlines()[0]}')
        return
    finally:
        tool.unlink(missing_ok=True)
    done, sample = last_json(logs / 'warm-metal-cache.log'), last_json(logs / 'warm-metal-cache-verify.log')
    if not done or not sample:
        say(f'   no report from the tool, the first start compiles them instead (see {logs / "warm-metal-cache.log"})')
        return
    if done.get('failed'):
        say(f"   {done['failed']} shaders do not compile on this Mac (the game reports them in its log too); see {logs / 'warm-metal-cache.log'}")
    if sample['sampled'] and sample['hits'] * 10 >= sample['sampled'] * 9:
        say(f"   {done['compiled']} shaders compiled in {time.time() - t0:.0f} s; a new program finds them in Metal's cache "
            f"({sample['hits']} of {sample['sampled']} sampled, median {sample['median_ms']:.1f} ms). Moving the app makes them "
            f"cold again.")
    else:
        users = metal_cache_users()
        why = (f"{', '.join(users)} has Metal's cache open now" if users else
               'another program probably used Metal\'s cache meanwhile; build again with no other program running to retry')
        say(f"   compiled, but Metal did not keep them ({sample['hits']} of {sample['sampled']} sampled found, median "
            f"{sample['median_ms']:.0f} ms; {why}); the first start compiles them instead")


# ---- Switch 2 games from a dump folder (docs/ns2-port.md) ----
def ns2_dump_exefs(dump, update=None):
    """The ExeFS folder of a dump: updates/<update>/exefs (the highest update when none is named), else base/exefs."""
    updates = dump / 'updates'
    found = sorted((p for p in updates.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name)) if updates.is_dir() else []
    if update:
        found = [p for p in found if p.name == update]
    return (found[-1] if found else dump / 'base') / 'exefs'


def ns2_source_title(source):
    """The application a Switch 2 source holds: a .nup's package table, a dump folder's NPDM; None when it has neither."""
    if source.is_file():
        from tools import nup_title
        return nup_title.read(source)[0]
    exefs = ns2_dump_exefs(source)
    return npdm_program_id(exefs / 'main.npdm') if (exefs / 'main.npdm').is_file() else None


def ns2_source_args(source):
    """What import_dump.py needs for this source: the .nup reader, which the work folder (a copy of games/totk) does not hold."""
    return ['--nup-lib', REPO / 'games/oot/third_party/nup'] if source.is_file() else []


def step_aoc_ns2(tree, source, g, logs):
    """The add-on content of a Switch 2 game, from its .nup or its dump folder's dlc/, into extracted/<version>/aoc/<index>
    for runtime/aoc_romfs.c. A pack goes in only when it is the one this version pins; any other leaves the build going
    without it, as a dump folder's dlc/ was ignored before 2026-11-23. A pack the source no longer holds is removed."""
    v = g['version']
    pins = VERSIONS[v].get('aoc') or {}
    if not pins:
        return
    py, aoc = tree / '.venv/bin/python', tree / f'extracted/{v}/aoc'
    title = next(t for t, x in NS2.items() if x['version'] == v)
    source_args = [*ns2_source_args(source), '--title', title]
    log = logs / f'addons-{v}.log'
    run([py, 'scripts/import_dump.py', source, '--list-addons', *source_args], log, cwd=tree)
    held = (last_json(log) or {}).get('addons', {})
    staging, keep = aoc.with_name('aoc-import'), set()
    for index, pack in sorted(held.items()):
        pin = pins.get(index)
        if pin is None or pack['title_id'] != pin['title_id']:
            say(f'2/4 data: add-on content {pack["title_id"]} is not a pack of this version: left out')
        elif dlc_pack_valid(aoc / index, pin):
            keep.add(index)
        elif ns2_import_addon(py, tree, source, source_args, index, pin, aoc, staging, logs / f'addon-{v}-{index}.log'):
            keep.add(index)
    stale = [p for p in aoc.iterdir() if p.name not in keep] if aoc.is_dir() else []
    for p in stale:
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    if stale:   # the Makefile only sees packs that appear, so the old mask goes with the pack
        (tree / 'build/game-data' / v / 'aoc-config.txt').unlink(missing_ok=True)


def ns2_import_addon(py, tree, source, source_args, index, pin, aoc, staging, log):
    """One add-on pack through staging into aoc/<index>; False (and said) when it is not the pinned one."""
    say(f'2/4 data: importing the add-on content {pin["title_id"]} ({pin["size"] / 2**30:.1f} GB)')
    shutil.rmtree(staging, ignore_errors=True)
    try:
        run([py, 'scripts/import_dump.py', source, '--addons', staging, '--only', index, *source_args], log, cwd=tree)
        report = json.loads((staging / index / 'index.json').read_text())
        if report['romfs_sha256'] != pin['sha256'] or report['romfs_size'] != pin['size']:
            say(f'2/4 data: add-on content {pin["title_id"]} is not the verified one '
                f'(SHA-256 {report["romfs_sha256"][:12]}…): the app is built without it')
            return False
        shutil.rmtree(aoc / index, ignore_errors=True)
        aoc.mkdir(parents=True, exist_ok=True)
        (staging / index).rename(aoc / index)
        return True
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def step_code_ns2(tree, dump, g, env, logs, app=None):
    """The dump's ExeFS and RomFS into the work folder (import_dump.py), checked against the verified values, and the code
    rewritten for Apple silicon as for Tears of the Kingdom, the result checked against the verified rewrite."""
    v = g['version']; expected = VERSIONS[v]
    py = tree / '.venv/bin/python'
    exefs, romfs = tree / f'extracted/{v}/exefs', tree / f'extracted/{v}/romfs'
    def imported():
        try:
            index = json.loads((romfs / 'index.json').read_text())
        except (OSError, ValueError):
            return False
        return (index.get('romfs_sha256') == expected['romfs']['sha256'] and (romfs / 'romfs.bin').is_file() and
                (romfs / 'romfs.bin').stat().st_size == expected['romfs']['size'] and
                all((exefs / n).is_file() and sha256(exefs / n) == h for n, h in expected['exefs_sha256'].items()))
    if not imported() and not adopt_game_data(
            tree, app, v, romfs, logs, index=lambda image, digest, source: [
                py, 'scripts/import_dump.py', dump, '--output', tree / f'extracted/{v}', '--update', g['update'],
                *ns2_source_args(dump), '--adopted-image', source, '--sha256', digest, '--romfs-output', image.parent]):
        say(f'1/4 code: importing the dump (its code and the {expected["romfs"]["size"] / 2**30:.1f} GB of game data; a few minutes)'
            + ('' if romfs_mismatch(romfs, expected) is None else f': {romfs_mismatch(romfs, expected)}'))
        run([py, 'scripts/import_dump.py', dump, '--output', tree / f'extracted/{v}', '--update', g['update'],
             *ns2_source_args(dump)], logs / f'import_dump-{v}.log', cwd=tree)
    for n, h in expected['exefs_sha256'].items():
        if not (exefs / n).is_file():
            raise BuildError(f'ExeFS {n} is missing from the dump; not the supported version')
        check(f'ExeFS {n}', sha256(exefs / n), h)
    index = json.loads((romfs / 'index.json').read_text())
    check('RomFS', index.get('romfs_sha256'), expected['romfs']['sha256'])
    if not (tree / f'extracted/{v}/elf/main-inventory.json').exists():
        run([py, 'scripts/prepare_modules.py', exefs, '--output', tree / f'extracted/{v}/elf'], logs / f'prepare_modules-{v}.log', cwd=tree)
    out = tree / f'rewritten/{v}'
    out.mkdir(parents=True, exist_ok=True)
    names = sorted(n.removesuffix('.patched.bin') for n in expected['rewritten_sha256'])
    for name in names:
        image, target = out / f'{name}.patched.bin', expected['rewritten_sha256'][f'{name}.patched.bin']
        if image.exists() and sha256(image) == target:
            continue
        say(f'1/4 code: rewriting {name} for Apple silicon' + (' (the big one: about a minute)' if name == 'main' else ''))
        run([py, 'third_party/d2r/patch_nso.py', exefs / name, out, name], logs / f'rewrite_{v}_{name}.log', cwd=tree,
            env=dict(env, DM_RULESET='native', DM_PRIVATE_GATES='0'))
        check(f'rewritten {name}', sha256(image), target)
    digests = {f'{n}.patched.bin': sha256(out / f'{n}.patched.bin') for n in names}
    report = dict(format=1, status='pass', rom_version=v, scope=f'hash match with verified {expected["display_version"]} rewrite',
                  module_file_sha256={**{f'extracted/{v}/exefs/{n}': expected['exefs_sha256'][n] for n in names},
                                      **{f'rewritten/{v}/{n}': digests[n] for n in digests}})
    path = tree / f'analysis/{v}-port/phase12-validation.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + '\n')


def step_shaders_ns2(tree, g, logs):
    """The game's shader seed (scripts/prepare_ns2_seed.py: every shader it ships, translated by its own binary for the
    default bind state and for the bind states its shared list names). Needs the game binary, so it runs after make."""
    v = g['version']
    if not (tree / 'build/spirv-cross/spirv-cross').exists():
        say('3/4 shaders: building SPIRV-Cross with clang')
        build_spirv_cross(tree, logs)
    check_translator(tree)
    say('3/4 shaders: finding and translating every shader of the game (a minute or two)')
    run([tree / '.venv/bin/python', 'scripts/prepare_ns2_seed.py', '--version', v, '--binary', f'build/totk-native-{v}',
         '--depth-mode', g['depth_mode'], '--list', tree.parent / g['folder'].name / 'assets/shader_list.tsv', '--logs', logs], logs / f'prepare-ns2-seed-{v}.log', cwd=tree)


def record_ns2_device_build(tree, out, g, args):
    """Bind the new NS2 device path to its inputs, exact build sources, options and exported signed-code sections."""
    v = g['version']
    roots = ('runtime', 'ios/Sources', 'ios/tools', 'scripts', 'tools/totk_xlate', 'third_party/d2r',
             'third_party/d2r_gfx/gfx')
    suffixes = {'.c', '.h', '.m', '.S', '.inc', '.py', '.cs', '.csproj', '.cpp', '.patch'}
    sources = [p for root in roots for p in (tree / root).rglob('*') if p.is_file() and p.suffix in suffixes]
    sources += [tree / 'Makefile', tree / 'ios/project.yml', tree / 'ios/project.generated.yml',
                tree / 'prebuilt/ios-arm64/libtotk_xlate.a', tree / 'prebuilt/macos-arm64/totk_xlate']
    if args.platform == 'macos':
        import plistlib
        app_info = plistlib.loads((out / 'Contents/Info.plist').read_bytes())
        sources = [p for p in sources + [tree / 'build.py', tree / 'tools/build_shader_service.py',
                   tree / 'tools/shader_pins.py', tree / 'tools/totk_xlate/publish_native.sh'] if p.is_file()]
        outputs = [out / 'Contents/MacOS' / g['executable'], out / 'Contents/Info.plist',
                   out / 'Contents/_CodeSignature/CodeResources']
        outputs += list((tree / f'build/game-data/{v}').glob('*'))
        outputs += list((tree / f'rewritten/{v}').glob('*.patched.bin'))
        record = dict(schema=1, game=v, platform='macos', input=g['expected'],
                      options=dict(nvn_depth_mode=g['depth_mode'], cpu_execution='static-arm64-native',
                                   shader_chain=g['shader_chain'],
                                   mac_game_data='library' if app_info.get('MNGGameDataFolder') else 'app',
                                   game_data_folder=app_info.get('MNGGameDataFolder')),
                      build_app_sha256=sha256(Path(__file__)),
                      source_sha256={str(p.relative_to(tree)): sha256(p) for p in sorted(set(sources))},
                      output_sha256={str(p): sha256(p) for p in sorted(outputs) if p.is_file()})
        out.with_name(out.stem + '-build-record.json').write_text(json.dumps(record, indent=2) + '\n')
        return
    seed = tree / f'build/shader-seed/{v}/seed-manifest.json'
    outputs = [p for p in out.rglob('*') if p.is_file()] if out.is_dir() else [out]
    outputs += [p for p in (tree / 'ios/Gen/modules').glob('*.bin')]
    outputs += [tree / 'ios/Gen/ios_embed.h', seed]
    device_seed = out.with_name(out.stem + '-shader-seed') if args.ios_game_data == 'documents' else tree / 'ios/Gen/totk/shader-seed'
    outputs += [p for p in device_seed.iterdir() if p.is_file()]
    record = dict(schema=1, game=v, platform=args.platform, input=VERSIONS.get(v) or g['expected'],
                  options=dict(ios_game_data=args.ios_game_data, device_gpu=args.device_gpu or ['auto'],
                               nvn_depth_mode=g['depth_mode']),
                  build_app_sha256=sha256(Path(__file__)),
                  source_sha256={str(p.relative_to(tree)): sha256(p) for p in sorted(sources) if p.is_file()},
                  output_sha256={str(p): sha256(p) for p in sorted(set(outputs))})
    icon = tree / 'build/AppIcon.icns'
    if icon.is_file():
        for kind, file in (('original', 'app-icon-original.json'), ('source', 'app-icon.json')):
            icon_spec = g['folder'] / 'assets' / file
            if icon_spec.is_file():
                record['app_icon'] = {kind: json.loads(icon_spec.read_text()), 'source_spec_sha256': sha256(icon_spec),
                                      'icns_sha256': sha256(icon)}
                break
    out.with_name(out.stem + '-build-record.json').write_text(json.dumps(record, indent=2) + '\n')


def ns2_shared_fonts(fonts, shared_fonts=None, make=None):
    """The six shared fonts of a Switch 2 game's work folder (a dump holds none): the given folder (--shared-fonts), else
    the valid ones already there, else the open-source stand-ins of tools/deps/open_fonts.py (make stands in for it in the
    tests), as Ocarina of Time does (games/oot/build.py prepare_fonts; user 2026-11-16: "一样处理"). In this Mac's 18 Bananza
    and 4 Pokopia game logs the game never called nn::pl's font functions (games/totk/runtime/shared_font.c loads them at
    the first call and logs "shared fonts loaded"). Returns which fonts it used."""
    if shared_fonts:
        copy_shared_fonts(shared_fonts, fonts)
        used = f'the given folder {shared_fonts}'
    elif fonts_valid(fonts):
        used = f'kept in the work folder ({fonts})'
    else:
        if make is None:
            from tools.deps.open_fonts import open_fonts as make
        made = Path(make())
        validate_fonts(made)
        if fonts.exists():
            shutil.rmtree(fonts)
        shutil.copytree(made, fonts)
        used = (f'none given: open-source Noto fonts (SIL OFL 1.1) from {made}; --shared-fonts <the shared-fonts folder of '
                'a Tears of the Kingdom or Breath of the Wild build> uses those instead')
    validate_fonts(fonts)
    say(f'shared fonts: {used}')
    return used


def main_ns2(args, dump):
    """A Mac app of a Switch 2 game from its dump folder (no keys: the dump holds the decrypted ExeFS and RomFS)."""
    if args.platform == 'visionos':
        raise BuildError('Switch 2 games currently support macOS and iOS')
    device_app = args.platform == 'ios'
    if args.update or args.dlc or args.mod:
        raise BuildError('a Switch 2 dump folder holds its update itself: leave out --update, --dlc and --mod')
    title = ns2_source_title(dump)
    if title == '0400486024DEC000':
        return build_oot(args, dump)
    g = NS2.get(title or '')
    if not g:
        raise BuildError(f'{dump}: not a supported Switch 2 dump (title {title or "unknown"}); supported: '
                         + ', '.join(f'{APPS[x["version"]][0]} ({t}, update {x["update"]})' for t, x in NS2.items()))
    if dump.is_dir() and not (dump / 'updates' / g['update'] / 'exefs').is_dir():
        raise BuildError(f'{dump}: needs updates/{g["update"]} ({VERSIONS[g["version"]]["display_version"]}); this dump has '
                         + ', '.join(p.name for p in sorted((dump / 'updates').glob('*'))) if (dump / 'updates').is_dir() else 'no updates/')
    v = g['version']; app_name, bundle_id, executable = APPS[v]
    out = args.out.expanduser().resolve() if args.out else dump.parent / f'{app_name}.app'
    work, why = (args.work.expanduser().resolve(), 'given with --work') if args.work else default_work(out, v)
    if out.suffix.lower() not in (('.app', '.ipa') if device_app else ('.app',)):
        raise BuildError('the output must end in .app' + (' or .ipa' if device_app else '') + f': {out}')
    shared_fonts = args.shared_fonts.expanduser().resolve() if args.shared_fonts else None
    py = prerequisites(args)
    logs = work / 'logs'
    env = dict(os.environ, PATH=os.pathsep.join(TOOL_PATHS + [os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')]))
    t0 = time.time()
    tree = prepare_work(work, py, logs)
    say(f'{app_name} {VERSIONS[v]["display_version"]} from {dump}; work folder {work} ({why})')
    ns2_shared_fonts(tree / 'extracted/firmware/shared-fonts', shared_fonts)
    step_code_ns2(tree, dump, g, env, logs, app=out if out.suffix == '.app' else None)
    step_aoc_ns2(tree, dump, g, logs)
    if v == 'dkb':
        for size in ('2560x1440', '3840x2160'):
            run([py, 'scripts/make_output_res_overlay.py', size, '--version', v],
                logs / f'output_res_overlay-{v}-{size}.log', cwd=tree, env=env)
    icon_spec = g['folder'] / 'assets/app-icon.json'
    if icon_spec.is_file():
        # the work tree's Python: extract_app_icon imports extract_exefs, which needs cryptography (only in the venv)
        run([tree / '.venv/bin/python', 'scripts/extract_app_icon.py', '--source-spec', icon_spec, '--output', 'build/AppIcon.icns'],
            logs / 'app_icon.log', cwd=tree, env=env)
    say('2/4 data and 4/4 binary: building the game binary, its tables and the launcher')
    step_binary(tree, None, None, {**env, 'SHADER_LIST': f'../{g["folder"].name}/assets/shader_list.tsv'}, logs, version=v)
    step_shaders_ns2(tree, g, logs)
    if device_app:
        build_device_translator(tree, logs)
        run([py, 'ios/tools/build_ipa.py', '--tree', tree, '--out', out, '--version', v,
             '--logs', logs, '--app-name', executable, '--bundle-id', bundle_id,
             *(['--image-outside'] if args.ios_game_data == 'documents' else []),
             *[x for gpu in args.device_gpu or [] for x in ('--device-gpu', gpu)]], logs / 'build-ipa.log', cwd=tree, env=env)
        say_device_pipelines(logs)
        record_ns2_device_build(tree, out, g, args)
        say(f'done in {(time.time() - t0) / 60:.0f} min: {out}; unsigned, install with ios/tools/install_device.py')
        return
    step_shader_libs(tree, logs, version=v)
    step_app(tree, out, logs, version=v, game=v, game_data=args.mac_game_data or 'app')
    run([LSREGISTER, '-f', out], logs / 'register-app.log')
    say('4/4 app: macOS checks the app once (seconds when this app folder was checked before, a few minutes for a new one)')
    t1 = time.time()
    r = subprocess.run([out / f'Contents/MacOS/{executable}', '--check'], capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise BuildError(f'the app does not start: {(r.stdout + r.stderr).strip()}')
    say(f'   checked in {time.time() - t1:.0f} s')
    step_warm_metal(tree, out, logs)
    say(f'done in {(time.time() - t0) / 60:.0f} min: {out}')
    say(f'Open it from Finder. Saves, the shader cache and the log go to ~/Library/Application Support/MacNativeGames/{executable} '
        f'and ~/Library/Logs/MacNativeGames/. Experimental: docs/ns2-port.md says what works.')


# ---- Breath of the Wild (games/botw) ----
def identify_game(tree, game, keys, logs):
    """'totk' or 'botw' from the title IDs of the NCAs in the game file (scripts/identify_game.py); the name is not used."""
    log = logs / 'identify-game.log'
    run([tree / '.venv/bin/python', 'scripts/identify_game.py', game, '--keys', keys], log, cwd=tree, quiet=False)
    report = last_json(log)
    if not report:
        raise BuildError(f'could not read the game file (see {log})')
    found = sorted({TITLES[t] for t in report['titles'] if t in TITLES})
    if not found:
        for title_id in ticket_title_ids(game):
            application, kind = title_kind(title_id)
            if kind == 'dlc' and application in TITLES:
                raise BuildError(f'{game.name} is {APPS[TITLES[application]][0]} add-on content (DLC), not the game' +
                                 (': pass the base NSP as the game file with --update <update.nsp>, and this file with --dlc'
                                  if TITLES[application] == 'botw' else ', which this build does not support'))
    if len(found) != 1:
        raise BuildError(f'the game file holds {report["titles"]}: expected Tears of the Kingdom (0100F2C0115B6000) or '
                         f'Breath of the Wild (01007EF00011E000)')
    return found[0]


# Ticket body offsets by signature type, as common_tickets in games/totk/scripts/extract_exefs.py (little-endian type:
# RSA-4096, RSA-2048, ECDSA with SHA-1 at 0x10000-0x10002, the same three with SHA-256 at 0x10003-0x10005). Only the rights ID is read here, never the title key.
TICKET_BODIES = {0x10000: 0x240, 0x10001: 0x140, 0x10002: 0x80, 0x10003: 0x240, 0x10004: 0x140, 0x10005: 0x80}


def ticket_title_ids(path):
    """The title IDs (16 hex digits, uppercase) in the rights IDs of the .tik files of a PFS0 package; [] for an XCI,
    a package without tickets and a file that is not readable as PFS0."""
    ids = []
    try:
        with path.open('rb') as f:
            head = f.read(16)
            if len(head) < 16 or head[:4] != b'PFS0':
                return []
            count, strings_size = struct.unpack_from('<II', head, 4)
            table = f.read(count * 24)
            strings = f.read(strings_size)
            if len(table) < count * 24 or len(strings) < strings_size:
                return []
            data_start = 16 + count * 24 + strings_size
            for i in range(count):
                offset, size, name_at, _ = struct.unpack_from('<QQII', table, i * 24)
                name = strings[name_at:strings.find(b'\0', name_at)] if name_at < len(strings) else b''
                if not name.lower().endswith(b'.tik') or size < 4:
                    continue
                f.seek(data_start + offset)
                sig = f.read(4)
                body = TICKET_BODIES.get(struct.unpack('<I', sig)[0]) if len(sig) == 4 else None
                if body is None or size < body + 0x168:
                    continue
                f.seek(data_start + offset + body + 0x160)
                rights = f.read(8)
                if len(rights) == 8:
                    ids.append(rights.hex().upper())
    except (OSError, struct.error):
        return []
    return ids


def title_kind(title_id):
    """(application ID, 'base' | 'update' | 'dlc') of a title ID: base ends in 000, update in 800, DLC is the rest
    and belongs to the application 0x1000 below its 4096-title block."""
    value = int(title_id, 16)
    low = value & 0xFFF
    if low == 0x000:
        return f'{value:016X}', 'base'
    if low == 0x800:
        return f'{value & ~0xFFF:016X}', 'update'
    return f'{(value & ~0xFFF) - 0x1000:016X}', 'dlc'


def check_package(path, game, role):
    """Stop early when a ticketed package is of the other game or of another kind than its role ('base' or 'update').
    An XCI, a rights-free package and a title of no known game pass: the NCA checks of the extraction scripts follow."""
    flags = {'base': 'the game file', 'update': '--update', 'dlc': '--dlc'}   # where each kind belongs on the command line
    for title_id in ticket_title_ids(path):
        application, kind = title_kind(title_id)
        owner = TITLES.get(application)
        if owner is None:
            continue
        if owner != game:
            raise BuildError(f'{path.name} is {APPS[owner][0]} ({kind}), but this build is for {APPS[game][0]}: use the files of one game')
        if kind != role:
            raise BuildError(f'{path.name} is {APPS[game][0]} {kind} content, not the {role}: pass it as {flags[kind]}')


def check_dlc(paths, expected):
    """Stop early when a --dlc package is not an add-on pack this version pins, or when two files are the same pack."""
    pins = {pack['title_id']: i for i, pack in expected['aoc'].items()}
    owner = {}
    for path in paths:
        check_package(path, 'botw', 'dlc')
        for title_id in ticket_title_ids(path):
            if title_id not in pins:
                raise BuildError(f'{path.name} is add-on content {title_id}, but the packs of this version are {", ".join(pins)}')
            if owner.setdefault(title_id, path) != path:
                raise BuildError(f'{owner[title_id].name} and {path.name} are the same DLC pack ({title_id}): pass one of them')


def dlc_pack_valid(folder, pin):
    try:
        report = json.loads((folder / 'index.json').read_text())
        return (report.get('status') == 'pass' and report['romfs_sha256'] == pin['sha256'] and (folder / 'runtime-index.bin').is_file()
                and (folder / 'romfs.bin').stat().st_size == pin['size'])
    except (OSError, ValueError, KeyError):
        return False


def step_dlc_botw(tree, botw, dlc, keys, logs, pins, aoc):
    """Add-on content of a base game with its separate 1.6.0 or 1.9.0 update: import each --dlc NSP (games/botw/scripts/extract_dlc.py) into aoc/<index> and check it against its
    pin. A valid pack from an earlier run is reused; a pack that is not given this time is removed, so the app holds the given
    packs only (the runtime takes the packs it finds: AOC_PRESENT_MASK)."""
    titles = {pack['title_id']: i for i, pack in pins.items()}
    staging = aoc.with_name('aoc-import')
    keep = set()
    for nsp in dlc:
        index = next((titles[t] for t in ticket_title_ids(nsp) if t in titles), None)
        if index is not None and dlc_pack_valid(aoc / index, pins[index]):
            keep.add(index)
            continue
        say(f'2/4 data: importing the add-on content {nsp.name}')
        shutil.rmtree(staging, ignore_errors=True)
        try:
            run([tree / '.venv/bin/python', botw / 'scripts/extract_dlc.py', nsp, '--keys', keys, '--output', staging], logs / f'botw-dlc-{nsp.stem}.log', cwd=tree)
            (pack,) = list(staging.iterdir())
            report = json.loads((pack / 'index.json').read_text())
            index = str(report['index'])
            check(f'add-on content {index}', report['romfs_sha256'], pins[index]['sha256'])
            if report['romfs_size'] != pins[index]['size']:
                raise BuildError(f'add-on content {index}: size {report["romfs_size"]} is not the expected {pins[index]["size"]}')
            shutil.rmtree(aoc / index, ignore_errors=True)
            aoc.mkdir(parents=True, exist_ok=True)
            pack.rename(aoc / index)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        keep.add(index)
    stale = [p for p in aoc.iterdir() if p.name not in keep] if aoc.is_dir() else []
    if stale:
        say(f'2/4 data: removing the add-on content not given with --dlc this time ({", ".join(sorted(p.name for p in stale))})')
    for p in stale:
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    if stale:   # the Makefile only sees packs that appear, so the old mask goes with the pack
        (tree / 'build/game-data' / aoc.parent.name / 'aoc-config.txt').unlink(missing_ok=True)


def step_code_botw(tree, botw, game, keys, env, logs, *, version='botw160', mod=None):
    """The ExeFS of the card image or of the separate 1.6.0 or 1.9.0 update given as game (games/botw/scripts/extract_exefs.py
    reads the update's Program NCA, the one with a BKTR section), the three modules rewritten with the same rewriter as Tears of the Kingdom (it learnt
    this game's jump tables), each file checked against expected-v<version>.json. With a mod (1.9.0 or 1.6.0), its main-module
    code patches are merged into a copy of the verified main first (merge_mod_exefs) and that copy is what main is rewritten from."""
    expected = VERSIONS[version]
    py = tree / '.venv/bin/python'
    exefs = tree / f'extracted/{version}/exefs'
    want = expected['exefs_sha256']
    manifest = exefs.parent / 'extraction-manifest.json'
    if not source_matches(manifest, game) or not all((exefs / n).is_file() and sha256(exefs / n) == h for n, h in want.items()):
        say(f'1/4 code: extracting the {expected["display_version"]} ExeFS from the game file')
        if exefs.exists():
            shutil.rmtree(exefs)
        run([py, botw / 'scripts/extract_exefs.py', game, '--keys', keys, '--output', exefs], logs / f'extract_exefs-{version}.log', cwd=tree)
    for n, h in want.items():
        if not (exefs / n).is_file():
            raise BuildError(f'ExeFS {n} is missing; not Breath of the Wild {expected["display_version"]}')
        check(f'ExeFS {n}', sha256(exefs / n), h)
    merged, merged_path = merge_mod_exefs(tree, mod, version, logs) if mod else (None, None)
    if not (tree / f'extracted/{version}/elf/main-inventory.json').exists():
        run([py, 'scripts/prepare_modules.py', exefs, '--output', tree / f'extracted/{version}/elf'], logs / f'prepare_modules-{version}.log', cwd=tree)
    out = tree / f'rewritten/{version}'
    out.mkdir(parents=True, exist_ok=True)
    for name in ('sdk', 'subsdk0', 'main'):
        image, h = out / f'{name}.patched.bin', expected['rewritten_sha256'][f'{name}.patched.bin']
        modded = merged is not None and name == 'main'
        if modded:      # the rewrite of the merged module is bound by its own hash (step_code does the same for Tears of the Kingdom)
            h = merged['rewritten_main_sha256']
        if image.exists() and h and sha256(image) == h:
            continue
        say(f'1/4 code: rewriting {name} for Apple silicon' + (' (the big one: about a minute)' if name == 'main' else ''))
        run([py, 'third_party/d2r/patch_nso.py', tree / f'extracted/{version}/mod-exefs/main' if modded else exefs / name, out, name],
            logs / f'rewrite_{version}_{name}.log', cwd=tree, env=dict(env, DM_RULESET='native', DM_PRIVATE_GATES='0'))
        if modded:
            merged['rewritten_main_sha256'] = sha256(image)
            merged_path.write_text(json.dumps(merged, indent=2) + '\n')
        else:
            check(f'rewritten {name}', sha256(image), h)
    # scripts/prepare_runtime.py binds the loader to these images (verify_rewrites.py --version <version> re-runs the site-by-site check)
    scope = f'hash match with verified {expected["display_version"]} rewrite'
    digests = {n: sha256(out / f'{n}.patched.bin') if merged and n == 'main' else expected['rewritten_sha256'][f'{n}.patched.bin']
               for n in ('main', 'sdk', 'subsdk0')}
    if merged:
        scope = (f'verified {expected["display_version"]} rewrite, with the main-module patches of {merged["folder"]} '
                 f'merged before it ({merged["patched_main_sha256"][:16]}...); the mod\u2019s bytes are bound by hash')
    report = dict(format=1, status='pass', rom_version=version, scope=scope,
                  module_file_sha256={**{f'extracted/{version}/exefs/{n}': want[n] for n in ('main', 'sdk', 'subsdk0')},
                                      **{f'rewritten/{version}/{n}.patched.bin': digests[n] for n in digests}},
                  **({'mod_exefs': {key: merged[key] for key in
                                    ('folder', 'folder_sha256', 'build_id', 'patches', 'edit_bytes', 'reserved_sites',
                                     'retail_main_sha256', 'patched_main_sha256', 'rewritten_main_sha256',
                                     'rewriter_sha256', 'notes')}} if merged else {}))
    report_path = tree / f'analysis/{version}-port/phase12-validation.json'
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + '\n')


def step_data_botw(tree, botw, game, keys, logs, *, version='botw160', update=None, dlc=(), firmware=None, shared_fonts=None, app=None):
    """The base + update RomFS merged from the card image, or from a base game and its separate 1.6.0 or 1.9.0 update
    (games/botw/scripts/extract_romfs.py, hactool BKTR); the add-on content: the card image's volumes (extract_aoc_romfs.py),
    or with a separate 1.6.0 or 1.9.0 update the packs of the --dlc NSPs (extract_dlc.py; none is needed); and the shared fonts: neither the card's system update
    partition nor an NSP holds them, so they come from --shared-fonts, from --firmware or from a previous build in
    the work folder."""
    expected = VERSIONS[version]
    py = tree / '.venv/bin/python'
    folder = tree / f'extracted/{version}/romfs'
    index = folder / 'index.json'
    why = romfs_mismatch(folder, expected, need_pass=True)
    hactool = None
    if why and not adopt_game_data(tree, app, version, folder, logs):
        hactool = build_hactool(tree, logs)
        if folder.exists():
            shutil.rmtree(folder)
        say(f'2/4 data: merging the base RomFS with the {expected["display_version"]} update and verifying all IVFC levels (15 GB, about 5 minutes): {why}')
        run([py, botw / 'scripts/extract_romfs.py', game, *(['--update', update] if update else []), '--keys', keys, '--hactool', hactool, '--output', folder], logs / 'botw-romfs.log', cwd=tree)
        report = json.loads(index.read_text())
        check(f'{expected["display_version"]} RomFS', report['romfs_sha256'], expected['romfs']['sha256'])
        check(f'{expected["display_version"]} RomFS size', report['romfs_size'], expected['romfs']['size'])
    aoc = tree / f'extracted/{version}/aoc'
    if update:   # a separate update: add-on content comes from the --dlc NSPs, and only from them (cached card packs go)
        step_dlc_botw(tree, botw, dlc, keys, logs, expected['aoc'], aoc)
    else:
        aoc_valid = True
        for i, want in expected['aoc'].items():
            try:
                report = json.loads((aoc / i / 'index.json').read_text())
                aoc_valid = aoc_valid and report.get('status') == 'pass' and report['romfs_sha256'] == want['sha256'] and \
                    (aoc / i / 'romfs.bin').stat().st_size == want['size']
            except (OSError, ValueError, KeyError):
                aoc_valid = False
        if not aoc_valid:
            hactool = hactool or build_hactool(tree, logs)
            if aoc.exists():
                shutil.rmtree(aoc)
            say('2/4 data: extracting the add-on content (the expansion pass, 1.4 GB)')
            run([py, botw / 'scripts/extract_aoc_romfs.py', game, '--keys', keys, '--hactool', hactool, '--output', aoc,
                 '--expected', botw / 'assets/expected-v1.6.0.json'], logs / 'botw-aoc.log', cwd=tree)
            for i, want in expected['aoc'].items():
                report = json.loads((aoc / i / 'index.json').read_text())
                check(f'add-on content {i}', report['romfs_sha256'], want['sha256'])
    fonts = tree / 'extracted/firmware/shared-fonts'
    if not fonts_valid(fonts):
        if shared_fonts:
            report = font_report(shared_fonts)
            if shared_fonts.resolve() != fonts.resolve():
                if fonts.exists():
                    shutil.rmtree(fonts)
                fonts.mkdir(parents=True)
                for f in report['fonts']:
                    name = f"{f['type']}-{f['name']}.bfttf"
                    shutil.copy2(shared_fonts / name, fonts / name)
            (fonts / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
        elif firmware:
            say('2/4 data: extracting the system shared fonts from the firmware')
            if fonts.exists():
                shutil.rmtree(fonts)
            run([py, 'scripts/extract_shared_fonts.py', '--keys', keys, '--firmware', firmware, '--output', fonts],
                logs / 'shared_fonts.log', cwd=tree)
        else:
            raise BuildError('Breath of the Wild needs --firmware <unpacked firmware NCA directory> or --shared-fonts <folder with '
                             'the six verified .bfttf files> (a Tears of the Kingdom build extracts them into its work folder, '
                             'extracted/firmware/shared-fonts); this card has no system update partition to take them from')
        validate_fonts(fonts)


def step_shaders_botw(tree, botw, logs, *, version='botw160', shader_list=None):
    """SPIRV-Cross and the translator as for Tears of the Kingdom; the startup seed from this game's archives and its
    shared shader list (games/botw/scripts/prepare_shader_seed.py, games/botw/assets/shader_list.tsv, or shader_list:
    shader_update.py's download)."""
    if not (tree / 'build/spirv-cross/spirv-cross').exists():
        say('3/4 shaders: building SPIRV-Cross with clang')
        build_spirv_cross(tree, logs)
    translator = tree / 'prebuilt/macos-arm64/totk_xlate'
    want = (translator.parent / 'totk_xlate.sha256').read_text().split()[0]
    if not translator.is_file() or sha256(translator) != want:
        raise BuildError(f'{translator}: not the shader translator this repository ships (its SHA-256 differs from '
                         f'totk_xlate.sha256); check it out again, or rebuild it with games/totk/tools/totk_xlate/publish_native.sh')
    seed = tree / f'build/shader-seed/{version}'
    say('3/4 shaders: preparing the startup shaders from the game data and the shared shader list (a few minutes)')
    run([tree / '.venv/bin/python', botw / 'scripts/prepare_shader_seed.py', '--romfs', tree / f'extracted/{version}/romfs',
         '--output', seed, '--translator', translator, '--spirv-cross', tree / 'build/spirv-cross/spirv-cross',
         '--version', version, '--modules', tree / f'rewritten/{version}', '--shader-list', shader_list or BOTW_LIST],
        logs / 'prepare-shader-seed-botw.log', cwd=tree)


def mac_game_data(args, device_app):
    """--mac-game-data and --mac-game-data-folder: 'app' or 'library', and the folder the image goes in (None: the default,
    library_game_data). Naming the folder is enough for 'library'."""
    folder = args.mac_game_data_folder.expanduser().resolve() if args.mac_game_data_folder else None
    mode = 'library' if folder else args.mac_game_data
    if mode != 'app' and device_app:
        raise BuildError('--mac-game-data is for the Mac app; an iPhone / iPad build keeps its game data outside the app with '
                         '--ios-game-data documents')
    if folder and not (folder.is_dir() or folder.parent.is_dir()):
        raise BuildError(f'--mac-game-data-folder {folder}: neither it nor the folder it would be made in is there '
                         f'(a disk that is not connected?)')
    return mode, folder


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('game', type=Path, help='Ocarina of Time .nup or an extracted Switch 2 dump directory, including v131072')
    ap.add_argument('-o', '--out', type=Path, help='the app or IPA to write')
    ap.add_argument('--work', type=Path, help='build work folder (defaults to the work folder recorded by the app)')
    ap.add_argument('--platform', choices=('macos', 'ios'), default='macos')
    ap.add_argument('--ios-game-data', choices=('app', 'documents'), default='app')
    ap.add_argument('--device-gpu', action='append', metavar='ARCH')
    ap.add_argument('--mac-game-data', choices=('app', 'library'), default='app',
                    help='keep the 26 GB RomFS in the app (default) or in the user Library')
    ap.add_argument('--mac-game-data-folder', type=Path, metavar='FOLDER',
                    help='keep the RomFS in a custom folder outside the app')
    ap.add_argument('--shared-fonts', type=Path, help='folder containing the six verified shared fonts')
    # Keep the existing Ocarina input validation for arguments from older front ends.
    ap.add_argument('--update', type=Path, help=argparse.SUPPRESS)
    ap.add_argument('--dlc', type=Path, action='append', help=argparse.SUPPRESS)
    ap.add_argument('--mod', type=Path, help=argparse.SUPPRESS)
    ap.add_argument('--native-4k', action=argparse.BooleanOptionalAction, help=argparse.SUPPRESS)
    ap.add_argument('--native-5k', action=argparse.BooleanOptionalAction, help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def build_oot(args, source):
    # OOT carries its own runtime, GPU backend, rewriter and build inputs.
    codec_libraries(args.platform)   # its Makefile links opus, libvpx and dav1d; an iOS build's build_deps.py runs cmake
    import importlib.util
    spec = importlib.util.spec_from_file_location('oot_build', REPO / 'games/oot/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with port_errors():
        out, tree, expected, shader_chain = module.build(args, source)
    record_ns2_device_build(tree, out, dict(version='oot', expected=expected, folder=REPO / 'games/oot',
                           executable='OcarinaOfTime', depth_mode='runtime-device-state',
                           shader_chain=shader_chain), args)


def check_nup(source):
    """Identify the supported Ocarina of Time version from the package table."""
    from tools import nup_title
    try:
        title, versions = nup_title.read(source)
    except nup_title.READ_ERRORS as e:
        raise BuildError(f'{source.name}: cannot read this .nup: {e}') from e
    if not nup_title.builds(title, versions):
        have = ', '.join(nup_title.version_name(v, title) for v in versions)
        raise BuildError(f'{source.name}: title {title} version {have}; this fork builds only Ocarina of Time '
                         f'{nup_title.version_name(nup_title.OOT_VERSION)} from a .nup')
    return title


def main(argv):
    from tools import nup_title
    args = parse_args(argv)
    source = args.game.expanduser().resolve()
    if source.suffix.lower() == '.nup':
        check_nup(source)
    elif not source.is_dir() or ns2_source_title(source) != nup_title.OOT_TITLE:
        raise BuildError(f'{source}: choose an Ocarina of Time .nup or Switch 2 dump folder')
    return build_oot(args, source)


if __name__ == '__main__':
    sys.modules.setdefault('build_app', sys.modules[__name__])
    try:
        main(sys.argv[1:])
    except BuildError as e:
        print(f'\nERROR: {e}', file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
