"""Ocarina of Time's isolated native build, called by the repository build_app.py."""
import concurrent.futures
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

GAME=Path(__file__).resolve().parent
if str(GAME.parents[1]) not in sys.path:sys.path.append(str(GAME.parents[1]))   # the repository root, after this folder
from tools.port_app.make_path import make_path  # noqa: E402  every port's make WORK= (issue #2284)   # first here (#2045)
from tools.port_app import adapter  # noqa: E402
VERSION='oot'
TITLE='0400486024DEC000'
# Languages with message archives in the v131072 RomFS, declared for macOS per-app language settings.
APP_LOCALIZATIONS=('en','ja','fr','de','es','it','nl','ru','pl','ko','zh-Hans','zh-Hant','pt-BR')

def build_helpers():
    root=str(GAME.parents[1])
    if root not in sys.path:sys.path.insert(0,root)
    import build_app
    return build_app

TREE_SKIP=('__pycache__','*.pyc','.venv','build','extracted','rewritten','analysis','Gen')

def sync_tree(source, tree):
    """Preserve build outputs and remove stale sources that Makefile wildcards could compile."""
    ignore_generated = shutil.ignore_patterns(*TREE_SKIP)
    shutil.copytree(source, tree, dirs_exist_ok=True, ignore=ignore_generated)
    for here, dirs, files in os.walk(tree, topdown=True):
        current = Path(here)
        source_dir = source / current.relative_to(tree)
        ignored = ignore_generated(here, dirs + files)
        kept_dirs = []
        for name in dirs:
            if name in ignored:
                continue
            if (source_dir / name).exists():
                kept_dirs.append(name)
            else:
                shutil.rmtree(current / name)
        dirs[:] = kept_dirs
        for name in files:
            if name not in ignored and not (source_dir / name).exists():
                (current / name).unlink()

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        while data:=f.read(8<<20):h.update(data)
    return h.hexdigest()

# Force a rebuild when the source digest changes. An older checkout can have timestamps that
# would let make keep a newer executable that cannot read the shader seed it is packaged with.
RUNTIME_SOURCE_SUFFIXES=frozenset(('.c','.h','.m','.mm','.S','.inc','.plist','.metal'))
RUNTIME_SOURCE_SKIP=frozenset(('tests','ios','assets','prebuilt','docs','scripts','__pycache__'))   # top-level folders make never reads
RUNTIME_STAMP='runtime-source.sha256'   # in the work folder's build/, beside the program

def runtime_source_digest(root=None):
    """One digest of every file the runtime's make can read under root (sources, headers, Makefile), by path and content;
    symbolic links followed (third_party), each real folder once."""
    root=Path(root or GAME);h=hashlib.sha256();seen=set()
    for top,dirs,files in os.walk(root,followlinks=True):
        real=os.path.realpath(top)
        if real in seen:dirs[:]=[];continue
        seen.add(real)
        rel=Path(top).relative_to(root)
        dirs[:]=sorted(d for d in dirs if not (rel==Path('.') and d in RUNTIME_SOURCE_SKIP))
        for name in sorted(files):
            if name=='Makefile' or Path(name).suffix in RUNTIME_SOURCE_SUFFIXES:
                h.update(f'{rel/name}\0{sha(Path(top)/name)}\n'.encode())
    return h.hexdigest()

def prebuilt_runtime(work):
    """Place the release's prebuilt runtime and pool source reader in the work folder."""
    sys.path.insert(0,str(GAME.parents[1]))
    import tools.prebuilt as prebuilt
    return all(prebuilt.keep_placed(GAME.parents[1],name,work/'build'/made) for name,made in prebuilt.OOT_PROGRAMS.items())

def step_runner(work,env,tree):
    def run(cmd,name,cwd=tree):
        print(name,flush=True)
        adapter.run_logged(cmd,work,name,env=env,cwd=cwd)
    return run

def build_runtime(work,log,jobs,env):
    """make the runtime into work/build; with -B when the sources' content is not the last build's (above). The
    release's prebuilt programs when the source has them: nothing is compiled."""
    stamp=work/'build'/RUNTIME_STAMP
    digest=runtime_source_digest()
    if prebuilt_runtime(work):
        stamp.parent.mkdir(parents=True,exist_ok=True);stamp.write_text(digest+'\n')
        return
    import tools.prebuilt as prebuilt
    prebuilt.compiler_needed('the Ocarina of Time runtime')
    old=stamp.read_text().strip() if stamp.is_file() else ''
    cmd=['make','-C',str(GAME),'WORK='+str(make_path(work,'oot')),'-j'+str(jobs)]
    if old!=digest:
        cmd.append('-B')
        print('runtime: built anew, '+('its sources differ from the last build' if old else 'no record of the sources it was built from'),flush=True)
    adapter.run_to_log(cmd,log,Path(log).stem,env=env,cwd=work)
    stamp.parent.mkdir(parents=True,exist_ok=True);stamp.write_text(digest+'\n')

def binary_chain(program):
    """The translation chain a runtime program was built with: its MNG_SHADER_CHAIN= mark (nvn_mtl.m), None without one."""
    m=re.search(rb'MNG_SHADER_CHAIN=([\x21-\x7e]+)',Path(program).read_bytes())
    return m[1].decode() if m else None

def check_runtime_chain(program,chain):
    """Refuse a runtime of another chain than the seed's before anything is built from them: its pipelines all fail."""
    have=binary_chain(program)
    if have!=chain:
        raise ValueError(f'the runtime {program} is of translation chain {have}, the shader seed of {chain}: '
                         'build the runtime from the same sources as the seed (update again; the runtime is rebuilt when its sources differ)')

def _script(name):
    """games/oot/scripts/<name>.py by its path (games/totk/scripts may hold a module of the same name)."""
    import importlib.util
    spec=importlib.util.spec_from_file_location('oot_'+name,GAME/f'scripts/{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

romfs_pin=_script('romfs_pin')

def imported_romfs(tree):
    """The RomFS image this tree imported (its index.json): the shader seed is translated from it and the game-data marker
    names it. Not a pinned image: two retail dumps of update 131072 pack to different images (#2009, #2011)."""
    index=json.loads((Path(tree)/'extracted/oot/romfs/index.json').read_text())
    return dict(sha256=index['romfs_sha256'],size=index['romfs_size'])

def clone_file(source, destination):
    """APFS copy-on-write keeps the verified game image independent without duplicating disk blocks."""
    import ctypes
    source=Path(source);destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    libc=ctypes.CDLL('/usr/lib/libSystem.B.dylib',use_errno=True)
    clone=libc.clonefile;clone.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int];clone.restype=ctypes.c_int
    if clone(os.fsencode(source),os.fsencode(destination),0):
        if shutil.disk_usage(destination.parent).free<source.stat().st_size+(1<<30):
            raise OSError('APFS cloning unavailable and insufficient space for '+str(source))
        shutil.copy2(source,destination)
    return str(destination)

def bundle_shaders():
    """The App carries the offline seed, the Metal libraries (every shader; OOT_SHADER_SUBSET=listed for test builds:
    shader_subset) and the pipeline archive. User 2026-11-08: no translated shaders while the port changes; 2026-11-09:
    "不要编译全部着色器 … 用我最近玩的 … 管线要全部预热", "只要 我一直用的 我收集的", "为什么不能和以前一样 自动";
    2026-11-10: "用户要编译 预热全部着色器。测试只预热我的". OOT_BUNDLE_SHADERS=0 leaves the shaders out (each translated
    at first use)."""
    return shader_mode()!='none'

SHADER_MODES=('full','title','none')

def shader_mode(app=None):
    """An update keeps the installed shader mode unless OOT_SHADERS overrides it.

    Keep OOT_BUNDLE_SHADERS=0 as a fallback for older test builds.
    """
    want=os.environ.get('OOT_SHADERS','')
    if not want and app is not None:
        try:want=plistlib.loads((Path(app)/'Contents/Info.plist').read_bytes()).get('MNGShaders','')
        except (OSError,ValueError):want=''
    if not want:want='none' if os.environ.get('OOT_BUNDLE_SHADERS','1')=='0' else 'full'
    if want not in SHADER_MODES:raise ValueError(f'OOT_SHADERS={want}: one of '+', '.join(SHADER_MODES))
    return want

def shader_dirs(tree, mode='full'):
    """Keep title-only shader and pipeline caches separate from full builds in the same work folder."""
    suffix='-title' if mode=='title' else ''
    return tree/f'build/shader-seed{suffix}/oot',tree/f'build/shader-libs{suffix}',suffix

def title_shader_file(tree, shared):
    """The shaders of the shared list's title rows and of its compute, tile-read and mesh pipelines (shader_list.py
    quick_keys), written for prepare_ns2_seed.py --only (a 'title' build): the packaging then warms those pipelines too."""
    lst=oot_shader_list().ShaderList.load(shared)
    if not lst.title_keys():raise ValueError(f'{shared} has no title rows (flag t): a quick build has nothing to take; record them first (TOTK_PSO_CAPTURE, shader_list.py merge --title)')
    keys=lst.quick_keys()
    path=tree/'build/shader-seed-title.txt';path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(''.join(k+'\n' for k in sorted(keys)))
    print(f'quick build: the {len(keys)} shaders of the title rows and the compute, tile-read and mesh pipelines; the game translates the rest at first use',flush=True)
    return path

def oot_shader_list():
    """games/oot/scripts/shader_list.py, imported by its path: "import shader_list" can give TOTK's module of the same name
    (another script put games/totk/scripts first, or imported it already), which does not know mesh (M) rows."""
    import importlib.util
    if 'oot_shader_list' not in sys.modules:
        spec=importlib.util.spec_from_file_location('oot_shader_list',GAME/'scripts/shader_list.py')
        module=importlib.util.module_from_spec(spec);sys.modules['oot_shader_list']=module;spec.loader.exec_module(module)
    return sys.modules['oot_shader_list']

def contrib_folder():
    """<clone>/shader-list-contribution (MNG_CONTRIB_FOLDER overrides), as build_app.py contrib_folder: where the launcher
    keeps the contribution file (shader-list-contribution-oot.txt, app/launcher.m contrib_file), which the game contributes
    over HTTPS when the player lets it. Made here if missing."""
    folder=Path(os.environ.get('MNG_CONTRIB_FOLDER') or GAME.parents[1]/'shader-list-contribution')
    folder.mkdir(parents=True,exist_ok=True)
    return folder

# The Mac agent an iOS build installed until 2026-11-10 (ios/tools/shader_contrib_watch.py, Ocarina of Time's own): while
# an iPhone / iPad was connected it asked to send the device's shaders in a GitHub issue. The devices contribute over HTTPS
# on their own now (totk_contrib_upload.h) and the script is gone, so a build takes the agent off (as build_app.py does).
DEVICE_REMINDER_LABEL='org.macnativegames.oot.ios-shader-contrib'

def remove_device_reminder():
    agent=Path.home()/f'Library/LaunchAgents/{DEVICE_REMINDER_LABEL}.plist'
    if not agent.exists():return
    subprocess.run(['launchctl','bootout',f'gui/{os.getuid()}/{DEVICE_REMINDER_LABEL}'],capture_output=True)
    agent.unlink(missing_ok=True)
    print('removed the old Mac reminder for iPhone / iPad shader contributions: the devices contribute on their own now',flush=True)

def resolve_lists(tree, folder, logs, shared=None, mode='full'):
    """The App's warm-up lists beside build/shader-map.tsv, build/pso_manifest.tsv and build/pso_title.tsv: the shared
    list's rows of this game, each variant named as the seed serves its bind state (scripts/shader_list.py resolve), as
    build_app.py resolve_lists makes them for every game it packages. The Mac runtime reads the lists in the shader map's
    folder (nvn_mtl.m warm_start, pso_user_record, pso_contribute) and the launcher prunes the contribution file against them
    (app/launcher.m, totk_shader_contrib.h totk_contrib_prune). With them only in the seed (prepare_ns2_seed.py) every
    pipeline the game drew was written as one the list lacks (2026-11-10: 3,091 rows, 3,040 of them in the list) and the
    title list was never read (user: "要统一").
    Written once per package into folder and returned as (pso_title.tsv, pso_manifest.tsv): the pipeline archive is built
    from these same files and the App carries them (package_app). The seed's own copies are of the list the seed was
    translated with; a fast update keeps that seed, so on 2026-11-11 the archive had 2,957 listed render pipelines of the
    11-09 list while the App's lists named 7,516."""
    seed=shader_dirs(tree,mode)[0];shared=Path(shared) if shared else tree/'assets/shader_list.tsv'   # shared: shader_update.py's download
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    title,manifest=folder/'pso_title.tsv',folder/'pso_manifest.tsv'
    for path in (title,manifest):path.unlink(missing_ok=True)   # never an older package's file
    log=Path(logs)/'shader-list-resolve.log'
    adapter.run_to_log([sys.executable,'-I','-B',GAME/'scripts/shader_list.py','resolve',seed,shared,manifest,title],
                       log,log.stem,cwd=GAME)
    for path in (title,manifest):
        if not path.is_file():raise ValueError(f'the shader list resolve wrote no {path}; see {log}')
    print(log.read_text().strip(),flush=True)
    return title,manifest

def listed_shader_keys(seed, shared, compute):
    """The shaders whose Metal libraries the Mac App carries: every shader the seed's resolved warm-up lists use (a render,
    tile or mesh row names its stages inside its hex key: shader_list.row_variants), the shared list's own variants (its
    V rows) and every compute shader (the compute pipeline archive must be complete). The others are compiled by the game
    at first use. On 2026-11-09 this held all 5,923 shaders picked by hand (the ones played + the warm-up lists)."""
    row_variants=oot_shader_list().row_variants
    keys=set()
    for row in compute:keys.update(name[:64] for name in row_variants(row.split('\t')))
    for path in (Path(seed)/'pso_title.tsv',Path(seed)/'pso_manifest.tsv'):
        if not path.is_file():continue
        for line in path.read_text().splitlines():
            if line and not line.startswith('#'):keys.update(name[:64] for name in row_variants(line.split('\t')))
    if Path(shared).is_file():
        keys.update(line.split('\t')[1] for line in Path(shared).read_text().splitlines() if line.startswith('V\t'))
    return keys

def shader_subset(tree, shared, env=None):
    """Which Metal libraries a full build compiles (user 2026-11-10: "用户要编译 预热全部着色器。测试只预热我的"): a
    player's build compiles every shader (unset); OOT_SHADER_SUBSET=listed, for the test builds, the shaders the list uses
    (listed_shader_file); a path, the keys in that file. None means every shader."""
    want=(os.environ if env is None else env).get('OOT_SHADER_SUBSET','')
    if want in ('','all'):return None
    return listed_shader_file(tree,shared) if want=='listed' else want

def listed_shader_file(tree, shared):
    """listed_shader_keys of this build's seed, written for build_shader_libs.py --only."""
    scripts=str(GAME/'scripts')
    if scripts not in sys.path:sys.path.insert(0,scripts)
    from prepare_compute_pipelines import compute_rows
    seed=tree/'build/shader-seed/oot'
    keys=listed_shader_keys(seed,shared,compute_rows(seed))
    path=tree/'build/shader-libs-listed.txt';path.write_text(''.join(k+'\n' for k in sorted(keys)))
    print(f'Metal libraries: {len(keys)} shaders the list uses (OOT_SHADER_SUBSET=listed; unset compiles every one)',flush=True)
    return str(path)

def packaged_libraries_manifest(manifest):
    """The stable manifest shipped with the library images. The compiler script hash is work-folder provenance."""
    payload={key:value for key,value in manifest.items() if key!='preparation_sha256'}
    return (json.dumps(payload,sort_keys=True,separators=(',',':'))+'\n').encode()


def verify_shader_resources(tree, mode='full'):
    """Check every prepared variant/library and bind both manifests into the normal build record."""
    seed,libraries,_=shader_dirs(tree,mode)
    if not seed.exists():return None   # explicit development packages from before offline preparation
    start=time.monotonic()
    seed_manifest=(seed/'seed-manifest.json').read_bytes()
    metadata=json.loads(seed_manifest)
    seed_read=time.monotonic()
    chain=re.search(r'#define DMSH_CHAIN "([^"]+)"\s*/\* game: oot\b',(GAME/'third_party/d2r_gfx/gfx/nvn/dmsh_chain.h').read_text())[1]   # the shared layer's line for this game
    imported=imported_romfs(tree)   # the seed is translated from this tree's own RomFS image (#2009: images differ by dump)
    context_read=time.monotonic()
    if metadata.get('version')!='oot' or metadata.get('source_romfs_sha256')!=imported['sha256']:
        raise ValueError('OOT shader seed is incomplete or belongs to another translation context')
    translator=sha(GAME/'prebuilt/macos-arm64/totk_xlate')
    translator_read=time.monotonic()
    print(f'   shader seed context: manifest_s={seed_read-start:.3f} context_s={context_read-seed_read:.3f} '
          f'repo_translator_sha256_s={translator_read-context_read:.3f}',flush=True)
    if (metadata.get('translator_sha256')!=translator or
        metadata.get('chain')!=chain or not metadata.get('all_default') or
        metadata.get('nvn_depth_mode')!='minus-w' or not metadata.get('corpus_shaders') or
        metadata.get('translated_default')!=metadata['corpus_shaders']):
        raise ValueError('OOT shader seed is incomplete or belongs to another translation context')
    start=time.monotonic()
    libraries_manifest=(libraries/'libraries-manifest.json').read_bytes()
    libs=json.loads(libraries_manifest)
    libraries_read=time.monotonic()
    if not libs.get('complete'):raise ValueError('OOT Metal libraries are incomplete')
    if '-fpreserve-invariance' not in libs.get('compiler','').split():raise ValueError('OOT Metal libraries lack position invariance')
    shared=build_helpers()
    for name,want in metadata['files'].items():
        if name.endswith('_b.metal'):
            if libs.get('subset') and name not in libs['sources']:continue   # OOT_SHADER_SUBSET builds: compiled by the game at first use
            if libs['sources'].get(name)!=want:raise ValueError('library source differs from seed: '+name)
            library=want+'.metallib'
            if library not in libs['files']:raise ValueError('damaged Metal library: '+library)
    print(f'   Metal library context: manifest_s={libraries_read-start:.3f} '
          f'source_match_s={time.monotonic()-libraries_read:.3f}',flush=True)
    # shader_steps runs before .package.lock. Its cache checks cover different files and can ignore
    # ctime when reusing hard links. Recheck both complete manifests against the current files here.
    shared.verify_files(seed,metadata['files'],'shader seed')
    shared.verify_files(libraries,libs['files'],'Metal library',record=libraries/'libraries-verified.json')
    start=time.monotonic()
    record=dict(schema=1,chain=chain,nvn_depth_mode=metadata['nvn_depth_mode'],
                corpus_shaders=metadata['corpus_shaders'],shaders=metadata['shaders'],
                seed_manifest_sha256=hashlib.sha256(seed_manifest).hexdigest(),
                libraries_manifest_sha256=hashlib.sha256(libraries_manifest).hexdigest(),
                libraries_package_sha256=hashlib.sha256(packaged_libraries_manifest(libs)).hexdigest(),
                compiler=libs['compiler'])
    # record_ns2_device_build already hashes every build/game-data/oot file.
    digested=time.monotonic()
    (tree/'build/game-data/oot/precompiled-shaders.json').write_text(json.dumps(record,indent=2)+'\n')
    print(f'   shader package record: manifest_hash_s={digested-start:.3f} write_s={time.monotonic()-digested:.3f}',flush=True)
    return record

def c1_list(tree,mode='full'):
    """build/c1_bounded<suffix>.tsv: the seed's shaders whose computed c1 indexes are proven inside their shared span
    (tools/c1_bounds.py; 2026-11-16, 7,433 exclusive 64 KiB c1 buffers, 464 MB, in one session before). Made again only
    when the seed manifest changes, so an express update that keeps the seed takes the list as it is."""
    build_helpers()   # the repository on sys.path
    from tools.c1_bounds import write_list
    seed,_,suffix=shader_dirs(tree,mode)
    out=tree/f'build/c1_bounded{suffix}.tsv'
    rows,kept=write_list(str(seed),str(out),sha(seed/'seed-manifest.json'))
    print(f'   c1 list: {rows} shaders proven'+(' (seed unchanged, kept)' if kept else ''),flush=True)
    return out

def pool_list(work,tree,mode='full'):
    """build/pool_sources<suffix>.tsv: the pool proof (nvn_pool_sources.m) of every seed shader with a pooled read, made
    once here by the runtime's own code (tools/pool_sources_list.m, built with the runtime) instead of at every load
    (2026-11-18, user: "a"): one 200 KB shader took 40-70 ms, 99.6 s over the 40,659 translations, at every start's
    warm-up and at the first load in play. Made again only when the seed manifest or nvn_pool_sources.m changes (the
    first line names both). Every row is decoded again before the list is written (--verify)."""
    seed,_,suffix=shader_dirs(tree,mode)
    out=tree/f'build/pool_sources{suffix}.tsv'
    seed_sha,scan_sha=sha(seed/'seed-manifest.json'),sha(GAME/'third_party/d2r_gfx/gfx/nvn/nvn_pool_sources.m')
    if out.is_file():
        with out.open() as f:
            if f.readline().rstrip('\n')==f'# nvn pool sources v1 seed={seed_sha} scan={scan_sha}':
                print('   pool sources: seed and proof unchanged, kept',flush=True);return out
    tool=work/'build/pool-sources-list'
    if not tool.is_file():raise ValueError(f'{tool} is missing: the runtime build makes it (make -C games/oot)')
    adapter.run_logged([tool,seed,out,seed_sha,scan_sha,'--verify'],work,'pool-sources-list')
    return out

# The bundle's shaders as image parts (shader-seed.img.NNN, shader-libs.img.NNN beside the two folders, at most
# IMAGE_PART bytes each; scripts/seed_image.py, read in place by totk_seed_image.h), not 128,674 seed files and 64,699
# libraries (2026-11-17, user: "继续做吧"): from the USB drive the App is on, a library first used in play cost an
# open() of 100 ms or more inside the replay (mtl4-2: 111 ms in lib_from_file), and the first camera turn into a new area
# stalled on batches of them. The folders keep only the other files (the manifests, the lists). IMAGE_LAYOUT is part of
# the bundle's stamp, so a bundle made before is made again once.
IMAGE_LAYOUT=1
IMAGE_PART=1<<30

def shader_bundle_path(tree,suffix):
    return tree/f'build/shader-bundles/ShaderData-oot{suffix}.bundle'


def legacy_libraries_match(bundle,manifest_sha,package_sha):
    """Bind a legacy raw manifest digest to the verified package contents using the previous bundled manifest."""
    try:
        data=(bundle/'Contents/Resources/shader-libs/libraries-manifest.json').read_bytes()
        if hashlib.sha256(data).hexdigest()!=manifest_sha:return False
        manifest=json.loads(data)
    except (OSError,ValueError):
        return False
    return (isinstance(manifest,dict) and
            hashlib.sha256(packaged_libraries_manifest(manifest)).hexdigest()==package_sha)


def image_parts(resources, name):
    """Find consecutive parts with the names the runtime opens, and record their file identities."""
    shared = build_helpers()
    parts = {}
    try:
        for path in resources.glob(f'{name}.img.*'):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or not info.st_size:
                return None
            parts[path.name] = shared.file_identity(info)
    except OSError:
        return None
    names = [f'{name}.img.{i:03d}' for i in range(len(parts))]
    return {part: parts[part] for part in names} if set(names) == parts.keys() else None


def reusable_shader_parts(resources, name, digests, key, receipt):
    from games.oot.scripts.seed_image import parts_match
    if receipt.get('layout', IMAGE_LAYOUT) != IMAGE_LAYOUT:
        return None
    parts = image_parts(resources, name)
    if parts is None or bool(parts) != bool(digests):
        return None
    keys, identities = receipt.get('images'), receipt.get('files')
    if isinstance(keys, dict) and name in keys and isinstance(identities, dict):
        recorded = {p.removeprefix('Contents/Resources/'): identity for p, identity in identities.items()
                    if p.startswith(f'Contents/Resources/{name}.img.')}
        return parts if keys[name] == key and parts == recorded else None
    # Older bundles have no per-image receipt. Check every payload against the current verified manifest so either
    # group can be kept even if the other one changed or its files were damaged.
    return parts if parts_match([resources / part for part in parts], digests, IMAGE_PART) else None


def log_shader_parts(name, reused, written, elapsed):
    print(f'   shader data {name}: {reused} parts reused, {written} parts written ({elapsed:.1f} s)', flush=True)


def write_shader_images(resources, groups, previous, reusable, seed_manifest, library_record, loose_seed):
    from games.oot.scripts.seed_image import write_parts
    for name, (source, digests) in groups.items():
        start = time.monotonic()
        folder = resources / name
        folder.mkdir(parents=True)
        parts = reusable[name]
        if parts is not None:
            try:
                for part in parts:
                    clone_file(previous / part, resources / part)
                if image_parts(previous, name) != parts:
                    raise OSError(f'cached {name} parts changed during cloning')
            except OSError:
                for part in parts:
                    (resources / part).unlink(missing_ok=True)
                parts = None
        written = write_parts(source, digests, folder, IMAGE_PART, digests=digests) if parts is None else []
        if name == 'shader-seed':
            for filename, digest in loose_seed.items():
                clone_file(source / filename, folder / filename)
                if sha(folder / filename) != digest:
                    raise ValueError(f'{source / filename}: shader resource changed after verification')
            (folder / 'seed-manifest.json').write_bytes(seed_manifest)
        else:
            (folder / 'libraries-manifest.json').write_bytes(library_record)
        log_shader_parts(name, len(parts or ()), len(written), time.monotonic() - start)


def shader_bundle_stamp(bundle):
    return bundle.with_name(bundle.name + '.json')

def shader_bundle(tree,record,mode='full'):
    """Seal the large immutable seed once, using the repository's nested-bundle layout."""
    from games.oot.scripts.seed_image import image_names
    start = time.monotonic()
    seed, libraries, suffix = shader_dirs(tree, mode)
    shared = build_helpers()
    bundle = shader_bundle_path(tree, suffix)
    stamp = shader_bundle_stamp(bundle)
    have = shared.read_json_dict(stamp)
    want = {**{key: record[key] for key in ('seed_manifest_sha256', 'libraries_package_sha256')}, 'layout': IMAGE_LAYOUT}
    seed_manifest = (seed / 'seed-manifest.json').read_bytes()
    library_manifest = json.loads((libraries / 'libraries-manifest.json').read_bytes())
    library_record = packaged_libraries_manifest(library_manifest)
    if (hashlib.sha256(seed_manifest).hexdigest() != want['seed_manifest_sha256'] or
            hashlib.sha256(library_record).hexdigest() != want['libraries_package_sha256']):
        raise ValueError('shader manifest changed after verification')
    seed_files = json.loads(seed_manifest)['files']
    library_files = library_manifest['files']
    if len(image_names(library_files)) != len(library_files):
        raise ValueError('an invalid name appears in the Metal library manifest')
    seed_image = {name: seed_files[name] for name in image_names(seed_files)}
    loose_seed = {name: digest for name, digest in seed_files.items() if name not in seed_image}
    groups = {'shader-seed': (seed, seed_image), 'shader-libs': (libraries, library_files)}
    keys = {name: hashlib.sha256(json.dumps([IMAGE_LAYOUT, IMAGE_PART, digests], sort_keys=True,
                                           separators=(',', ':')).encode()).hexdigest()
            for name, (_, digests) in groups.items()}
    previous = bundle / 'Contents/Resources'
    reusable = {name: reusable_shader_parts(previous, name, digests, keys[name], have)
                for name, (_, digests) in groups.items()}
    files = shared.bundle_file_identities(bundle)
    legacy_sha = have.get('libraries_manifest_sha256')
    same_libraries = (have.get('libraries_package_sha256') == want['libraries_package_sha256'] or
                      legacy_sha and legacy_libraries_match(bundle, legacy_sha, want['libraries_package_sha256']))
    if (files and all(files.get(path) for path in shared.HELPER_SIGNATURE) and same_libraries and
            all(have.get(key) == want[key] for key in ('seed_manifest_sha256', 'layout')) and
            all(parts is not None for parts in reusable.values())):
        recorded = have.get('images') == keys and have.get('files') == files
        legacy = ('images' not in have and file_sha(previous / 'shader-seed/seed-manifest.json') == want['seed_manifest_sha256'] and
                  hashlib.sha256(packaged_libraries_manifest(shared.read_json_dict(previous / 'shader-libs/libraries-manifest.json'))).hexdigest()
                  == want['libraries_package_sha256'] and
                  all(file_sha(previous / 'shader-seed' / name) == digest for name, digest in loose_seed.items()) and
                  shared.app_seal_valid(bundle) and shared.bundle_file_identities(bundle) == files)
        if recorded or legacy:
            if legacy:
                shared.write_json_atomic(stamp, {**want, 'images': keys, 'files': files})
            for name, parts in reusable.items():
                log_shader_parts(name, len(parts), 0, 0)
            print(f'   shader data seal kept ({time.monotonic() - start:.1f} s including cache checks)', flush=True)
            return bundle

    bundle.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.shader-data-', dir=bundle.parent))
    temporary = stage / bundle.name
    moves = shared._AppMoves()
    try:
        print(f'   shader data cache checked: {time.monotonic() - start:.1f} s', flush=True)
        write_shader_images(temporary / 'Contents/Resources', groups, previous, reusable,
                            seed_manifest, library_record, loose_seed)
        (temporary / 'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier='org.macnativegames.oot.shaders.oot', CFBundleName='Startup shaders',
            CFBundlePackageType='BNDL', CFBundleShortVersionString='131072', CFBundleVersion='1')))
        start = time.monotonic()
        adapter.run_logged(['codesign', '--force', '--sign', '-', temporary], tree.parent, f'sign-shaders-oot{suffix}')  # nested: not the app
        adapter.run_logged(['codesign', '--verify', '--strict', '-v', temporary], tree.parent, f'verify-shaders-oot{suffix}')
        print(f'   shader data signed and strictly verified ({time.monotonic() - start:.1f} s)', flush=True)
        files = shared.bundle_file_identities(temporary)
        if not files or not all(files.get(name) for name in shared.HELPER_SIGNATURE):
            raise ValueError(f'incomplete signed shader bundle: {temporary}')
        with moves:
            if bundle.exists() or bundle.is_symlink():
                moves.move(bundle, bundle.with_name(f'{bundle.name}.previous-{time.time_ns()}'))
            moves.move(temporary, bundle)
            shared.write_json_atomic(stamp, {**want, 'images': keys, 'files': files})
    finally:
        if not moves.recovery_failed:
            shared.remove_tree(stage)
    return bundle

# The App's pipeline archive as a signed bundle of its own and the helper bundles placed by signature: build_app.py's
# (pipeline_bundle, place_helper), shared with Tears of the Kingdom, Breath of the Wild, Bananza and Pokopia since
# 2026-11-16 (user: "四个游戏 都要支持"). The archive's record (compute-manifest.json, which names this runtime) stays out
# of the bundle: build/compute-manifest.json.
def pipeline_files_stamp(pipelines):
    return build_helpers().pipeline_files_stamp(pipelines)

def pipeline_bundle(tree,pipelines,suffix='',*,digests=None):
    logs=tree.parent/'logs';logs.mkdir(exist_ok=True)
    return build_helpers().pipeline_bundle(pipelines,tree/f'build/pipeline-bundles/Pipelines-oot{suffix}.bundle',
                                           f'org.macnativegames.oot.pipelines.oot{suffix.replace("-",".")}',logs,digests=digests)

def place_helper(bundle,app,installed):
    return build_helpers().place_helper(bundle,app,installed)

def pipeline_cache(folder, suffix):
    """The pipeline-archive tool's folder for one kind of App ('archive' full, 'archive-title' quick), kept from one chain
    to the next (user 2026-11-15: "mac会有同样问题吗？"). It was named after the chain, so every new chain began empty:
    v28's full update compiled all 28,714 pipelines in 2,546 s beside v27's folder, although only 18 of 18,661 shaders
    changed. The tool runs with TOTK_PAR_RECHECK=1 and Metal finds a pipeline only with the functions it was made from,
    so the changed ones are compiled again and the rest come from their files (totk_pipeline_archive.h
    par_same_identity). The first run takes over the newest chain-named folder of the same kind."""
    target=folder/('archive'+suffix)
    if target.exists():return target
    kind=lambda p:p.name.endswith('-title')==bool(suffix)
    old=[p for p in folder.iterdir() if p.is_dir() and p.name.startswith('oot-native-') and kind(p) and (p/'pipelines').is_dir()]
    if old:
        newest=max(old,key=lambda p:(p/'pipelines').stat().st_mtime)
        newest.rename(target)
        print(f'pipeline archive: {target.name} takes over {newest.name} (kept across chains; changed pipelines are compiled again)',flush=True)
    return target

def read_warm_lists(lists):
    return {path: path.read_bytes() for path in lists}


def warm_list_counts(warm):
    render = mesh = 0
    for data in warm.values():
        for line in data.splitlines():
            render += line.startswith((b'R\t', b'B\t', b'T\t'))
            mesh += line.startswith(b'M\t')
    return render, mesh


def compute_pipeline_archive(work, tree, lists, mode='full', *, warm=None, inputs=None):
    """Build every seed compute pipeline and, with them, the render pipelines the App's warm-up lists name (lists: the
    pso_title.tsv / pso_manifest.tsv resolve_lists made from the current games/oot/assets/shader_list.tsv, the files the
    App carries), then package only a complete verified archive: every planned compute pipeline must be in the index; the
    render rows are reported."""
    scripts=str(GAME/'scripts')
    if scripts not in sys.path:sys.path.insert(0,scripts)
    from prepare_compute_pipelines import compute_rows
    from dev.game_slot import GameSlot
    seed,libraries,suffix=shader_dirs(tree,mode)
    rows=compute_rows(seed)
    folder=tree/'build/compute-pipelines';folder.mkdir(parents=True,exist_ok=True)
    plan=folder/f'compute{suffix}.tsv'
    plan_data=('\n'.join(rows)+'\n').encode()
    if not plan.is_file() or plan.read_bytes()!=plan_data:plan.write_bytes(plan_data)
    chain=inputs['chain'] if inputs is not None else json.loads((seed/'seed-manifest.json').read_text())['chain']
    check_runtime_chain(work/'build/oot-native',chain)
    cache=pipeline_cache(folder,suffix)   # a title build's own: its pruning never reaches the full build's files
    # Kept from one package to the next, also when the runtime changed: with TOTK_PAR_RECHECK=1 the tool makes every listed
    # pipeline against the archive (Metal compares the functions and state), so one this runtime describes otherwise is
    # compiled and written again and the rest come from their files (nvn_mtl.m mtl_pipeline_archive_tool, par_stale; user
    # 2026-11-11: "如何让 快速更新 不要这么容易失效"). Until then any runtime change threw it away: 17 min for 21,330 pipelines.
    logs=work/'logs';logs.mkdir(exist_ok=True)
    log=logs/'compute-pipelines.log'
    # TOTK_SHADER_LIBS_DIR: the libraries this App carries (a quick App's shader-libs-title), not TOTK_NATIVE_DIR's
    # shader-libs, the full build's: Metal finds an archived pipeline only with the very library binary it was made from
    env=dict(os.environ,TOTK_NATIVE_DIR=str(tree/'build'),TOTK_SHADER_CACHE=str(cache),TOTK_SHADER_LIBS_DIR=str(libraries),
             TOTK_SHADER_SEED_DIR=str(seed),TOTK_PIPELINE_ARCHIVE_HOST='1',TOTK_DEBUG_LOG='1',TOTK_PAR_RECHECK='1')
    warm=warm if warm is not None else read_warm_lists(lists)
    lists_sha256=inputs['lists_sha256'] if inputs is not None else {
        p.name:hashlib.sha256(data).hexdigest() for p,data in warm.items()}
    lists=[p for p,data in warm.items() if any(line and not line.startswith(b'#') for line in data.splitlines())]
    render_rows,mesh_rows=warm_list_counts(warm)
    print(f'Preparing {len(rows)} compute pipelines, {render_rows} listed render pipelines and {mesh_rows} listed mesh pipelines before packaging',flush=True)
    with GameSlot(owner='build',purpose='OOT offline pipelines',expect_seconds=3600),log.open('w') as f:
        tool=subprocess.run([work/'build/oot-native',tree/'rewritten/oot','pipeline-archive',plan,*lists],
                       cwd=tree,env=env,stdout=f,stderr=subprocess.STDOUT)   # exit 1 when any row failed: judged from its report below
    reports=[json.loads(line) for line in log.read_text().splitlines() if line.startswith('{"render":')]
    if not reports:raise ValueError(f'pipeline archive exit {tool.returncode} without a completion report; see {log}')
    report=reports[-1]
    if 'archive_checked' in report:
        checked,hits=report['archive_checked'],report['archive_hits']
        unavailable=report.get('archive_unavailable',0)
        print(f'   pipeline archive: {hits}/{checked} existing keys accepted by Metal; '
              f'{unavailable} existing keys without a descriptor check; see {log}',flush=True)
    check_archive_libraries(report,libraries)
    # A listed render row that cannot be built only misses the warm-up (it is built at its draw); every compute pipeline must be there (the index check below).
    if report['write_failed'] or report['compute']+report['kept']<len(rows) or (report['failed'] and not lists):
        raise ValueError(f'incomplete pipeline archive; see {log}\n{report}')
    if report['failed']:print(f"[RED] {report['failed']} listed pipelines were not built; see {log}",flush=True)
    target=tree/f'build/pipelines{suffix}'

    def validate(owners, digests):
        missing=missing_compute(rows,owners)
        if missing:raise ValueError(missing_compute_message(missing,report['arch'],log))
        mesh_indexed=sum(1 for key in owners if key.startswith(MESH_KEY))
        if mesh_rows and not mesh_indexed:
            raise ValueError(f'the pipeline archive holds none of the {mesh_rows} listed mesh pipelines; see {log}')
        if mesh_indexed<mesh_rows:
            print(f'[RED] {mesh_rows-mesh_indexed} of {mesh_rows} listed mesh pipelines are not in the archive; see {log}',flush=True)
        report.update(planned=len(rows),listed_render=render_rows,listed_mesh=mesh_rows,mesh_indexed=mesh_indexed,
                      lists=[p.name for p in lists],lists_sha256=lists_sha256,indexed=len(owners),chain=chain,
                      plan_sha256=hashlib.sha256(plan_data).hexdigest(),
                      runtime_sha256=inputs['runtime_sha256'] if inputs is not None else sha(work/'build/oot-native'),
                      files=dict(sorted(digests.items())))
        return {'compute-manifest.json':(json.dumps(report,indent=2)+'\n').encode()}

    host=inputs.get('host') if inputs else None
    build_helpers().mac_pipeline_files(cache/'pipelines',target,report['arch'],chain,validate=validate,
                                      host_os=host['os'] if host and host['arch']==report['arch'] else None)
    return target

MESH_KEY='m'                       # their archive keys ('m' + 40 hex; render keys are hex, compute keys 'c' + hex)
WARM_LISTS=('pso_title.tsv','pso_manifest.tsv')
MICROPHONE_USAGE=('With the microphone switched on in the settings panel, you can play the ocarina into it '
                  '(the game\'s Ocarina Mic Input option). Nothing is recorded or sent anywhere.')

def check_archive_libraries(report, libraries):
    """The pipeline archive must be made from the libraries the App carries: Metal takes an archived pipeline only with the
    very library binary it was compiled from. 2026-11-15: the packaging tool loaded the full build's libraries for a quick
    App (494 of its 537 differ in bytes); the game's Metal refused 531 of the 602 archived pipelines ("Unable to find
    function main0") and compiled them all again before the title (134 s). report: the tool's JSON line, which names the
    folder it loaded them from (libs). Raises ValueError when it is not this App's."""
    used=report.get('libs')
    if not used:raise ValueError('the pipeline archive tool did not name the libraries it built from (libs): rebuild the runtime')
    if Path(used).resolve()!=Path(libraries).resolve():
        raise ValueError(f'the pipeline archive was built from the libraries in {used}, not from the ones this App carries ({libraries})')

def check_archive_lists(build):
    """The App's pipeline archive must be built from the warm-up lists the App carries (build/pso_title.tsv,
    build/pso_manifest.tsv). On 2026-11-11 a fast update built it from the seed's older list: 2,957 render pipelines in
    the archive, 7,516 in the App's lists, so 4,559 were compiled at the first start. Raises ValueError naming what
    differs; an App without a pipeline archive has nothing to check. The record is build/compute-manifest.json since the
    archive went into its own bundle (pipeline_bundle, 2026-11-16); build/pipelines/compute-manifest.json in an older App."""
    build=Path(build);record=build/'compute-manifest.json'
    if not record.is_file():record=build/'pipelines/compute-manifest.json'
    if not record.is_file():return
    report=json.loads(record.read_text())
    want=report.get('lists_sha256')
    if not isinstance(want,dict) or sorted(want)!=sorted(WARM_LISTS):
        raise ValueError(f'{record} does not name the warm-up lists it was built from (lists_sha256): package again')
    try:
        warm=read_warm_lists(build/name for name in WARM_LISTS)
    except FileNotFoundError as error:
        raise ValueError(f'the App has no {error.filename}') from error
    for path,data in warm.items():
        if hashlib.sha256(data).hexdigest()!=want[path.name]:
            raise ValueError(f'the pipeline archive was built from another {path.name} than the App carries ({path})')
    render,mesh=warm_list_counts(warm)
    for field,rows,what in (('listed_render',render,'render'),('listed_mesh',mesh,'mesh')):
        if report.get(field)!=rows:
            raise ValueError(f"the pipeline archive planned {report.get(field)} listed {what} pipelines, the App's lists name {rows}")


def pipeline_host_identity(runtime):
    """Ask the same Metal device used by the archive tool, without opening the game."""
    try:
        result=subprocess.run([runtime,'--pipeline-host-identity'],capture_output=True,check=True,timeout=15)
        identity=json.loads(result.stdout)
    except (OSError,subprocess.SubprocessError,ValueError):
        return None
    if (isinstance(identity,dict) and identity.get('schema')==build_helpers().PAR_SCHEMA and
            all(isinstance(identity.get(k),str) and identity[k] not in ('','?') for k in ('arch','gpu','os')) and
            isinstance(identity.get('registry_id'),int) and identity['registry_id']>0):
        return identity
    return None


def pipeline_inputs(work,tree,warm,shader_record,list_sha):
    runtime=work/'build/oot-native'
    build=tree/'build'
    environment={key:value for key,value in os.environ.items()
                 if key.startswith(('TOTK_','OOT_','DM_','NVN_')) and not key.startswith('TOTK_GAME_SLOT_')}
    return {
        'schema':1,
        'host':pipeline_host_identity(runtime),
        'runtime_sha256':sha(runtime),
        'chain':shader_record['chain'],
        'seed_sha256':shader_record['seed_manifest_sha256'],
        'libraries_sha256':shader_record['libraries_package_sha256'],
        'shared_list_sha256':list_sha,
        'lists_sha256':{p.name:hashlib.sha256(data).hexdigest() for p,data in warm.items()},
        'compute_planner_sha256':sha(GAME/'scripts/prepare_compute_pipelines.py'),
        'runtime_data':{name:file_sha(build/name) for name in (
            'shader-map.tsv','game-data/oot/runtime-tables.bin',
            'shader-service/totk_xlate','shader-service/oot_write_proof.dylib')},
        'environment_sha256':hashlib.sha256(json.dumps(environment,sort_keys=True).encode()).hexdigest(),
    }


class PreparedPipelines(NamedTuple):
    bundle: Path
    manifest: Path
    keep_installed: bool
    receipt: Path
    record: dict


def prepare_pipeline_package(work,tree,out,lists,mode,shader_record,list_sha,c1,pools):
    """Reuse a sealed helper only when the verified inputs and every helper file are still the same."""
    shared=build_helpers()
    warm=read_warm_lists(lists)
    inputs=pipeline_inputs(work,tree,warm,shader_record,list_sha)
    inputs['pipeline_proofs']={p.name:sha(p) for p in (c1,pools)}
    suffix=shader_dirs(tree,mode)[2]
    build=tree/'build'
    manifest=build/f'pipelines{suffix}/compute-manifest.json'
    receipt=build/f'compute-pipelines/verified-package{suffix}.json'
    work_bundle=build/f'pipeline-bundles/Pipelines-oot{suffix}.bundle'
    installed=out/'Contents/Helpers'/work_bundle.name
    prior=shared.read_json_dict(receipt)
    installed_id=prior.get('installed_identity') if prior.get('app')==str(out.resolve()) else None
    installed_intact=bool(installed_id and shared.pipeline_bundle_identity(installed)==installed_id)
    manifest_sha=prior.get('manifest_sha256')
    prior_inputs=prior.get('inputs')
    same_inputs=False
    if inputs['host'] and isinstance(prior_inputs,dict):
        library_sha=inputs['libraries_sha256']
        previous_sha=prior_inputs.get('libraries_sha256')
        same_inputs=(previous_sha and {**prior_inputs,'libraries_sha256':library_sha}==inputs and
                     (previous_sha in (library_sha,shader_record['libraries_manifest_sha256']) or
                      legacy_libraries_match(shader_bundle_path(tree,suffix),previous_sha,library_sha)))
    if same_inputs and manifest_sha and manifest_sha==file_sha(manifest):
        prior={**prior,'inputs':inputs}
        if installed_intact:
            print('   pipeline archive: reusing the verified installed bundle',flush=True)
            return PreparedPipelines(installed,manifest,True,receipt,prior)
        work_id=prior.get('work_identity')
        if not installed_id and work_id and shared.pipeline_bundle_identity(work_bundle)==work_id:
            print('   pipeline archive: reusing the verified work bundle',flush=True)
            return PreparedPipelines(work_bundle,manifest,False,receipt,prior)

    pipelines=compute_pipeline_archive(work,tree,lists,mode,warm=warm,inputs=inputs)
    raw=manifest.read_bytes()
    report=json.loads(raw)
    bundle=pipeline_bundle(tree,pipelines,suffix,digests=report['files'])
    keep=installed_intact and all((installed/name).read_bytes()==(bundle/name).read_bytes()
                                  for name in shared.HELPER_SIGNATURE)
    stamp=shared.read_json_dict(work_bundle.with_name(work_bundle.name+'.json'))
    complete=(inputs['host'] and inputs['host']['arch']==report['arch'] and
              not report['failed'] and report['mesh_indexed']>=report['listed_mesh'])
    record=dict(inputs=inputs,manifest_sha256=hashlib.sha256(raw).hexdigest(),
                work_identity=stamp.get('identity')) if complete else {}
    if keep and record:
        record['installed_identity']=installed_id
    return PreparedPipelines(bundle,manifest,keep,receipt,record)

TRANSLATOR_FILES=(('totk_xlate','totk_xlate.sha256'),('oot_write_proof.dylib','oot_write_proof.dylib.sha256'))

def install_translator(tree):
    """This repository's shader translator and proof analyzer (checked against their .sha256) into the work tree's
    build/shader-service, which package_app copies into the App: the program the game runs to translate a shader or
    variant its seed lacks. Called by every path that packages: the full build, update_runtime and update_shaders.
    2026-11-16 (user: "极速更新 有bug？" / "修 1234"): only the full build installed it, while every update made the seed
    again with the repository's translator (prepare_ns2_seed.py uses its own copy), so the express updates since 11-15
    shipped the seed of translator 9845718d with the in-game translator 3b26a94d of 11-11 (before chain v28's mesh fix
    and the HMMA fix). Unchanged files stay; a changed one is a new file, never written over a program macOS ran."""
    service=tree/'build/shader-service';service.mkdir(parents=True,exist_ok=True)
    prebuilt=GAME/'prebuilt/macos-arm64'
    for name,checksum in TRANSLATOR_FILES:
        want=(prebuilt/checksum).read_text().split()[0]
        if sha(prebuilt/name)!=want:raise ValueError(f'{prebuilt/name} does not match {checksum}: check it out again')
        target=service/name
        if target.is_file() and sha(target)==want:continue
        temporary=service/(name+'.new');temporary.unlink(missing_ok=True)
        shutil.copy2(prebuilt/name,temporary);os.replace(temporary,target)
        print(f'shader translator: {name} installed from this repository ({want[:12]})',flush=True)
    shutil.copy2(prebuilt/'SPIRV-Tools.LICENSE',service/'SPIRV-Tools.LICENSE')

def check_translator(tree,mode):
    """The App's in-game translator (build/shader-service/totk_xlate) is the one its seed was translated with
    (seed-manifest.json translator_sha256); otherwise the seed's shaders and the ones translated in play differ in
    translator, and the device cache named after the seed's translation context holds the other's (install_translator)."""
    manifest=shader_dirs(tree,mode)[0]/'seed-manifest.json'
    start=time.monotonic()
    want=json.loads(manifest.read_text()).get('translator_sha256')
    manifest_read=time.monotonic()
    service=tree/'build/shader-service/totk_xlate'
    have=sha(service) if service.is_file() else None
    print(f'   shader service check: manifest_s={manifest_read-start:.3f} '
          f'work_translator_sha256_s={time.monotonic()-manifest_read:.3f}',flush=True)
    if not want or have!=want:
        raise ValueError(f"the App's shader translator {service} ({(have or 'missing')[:12]}) is not the one its seed was "
                         f"translated with ({(want or 'not recorded')[:12]}, {manifest}): not packaged")

def package_app(work,tree,out,game_data_mode='app',game_data_folder=None,shared=None,mode=None,*,runtime_commit=None):
    """Stage a sealed App containing its runtime data, then replace the closed App. mode: shader_mode, recorded in the
    App (MNGShaders) for its updates and MNG Launcher."""
    with (work/'.package.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _package_app(work,tree,out,game_data_mode,game_data_folder,shared,mode,runtime_commit)


def _package_app(work,tree,out,game_data_mode,game_data_folder,shared,mode,runtime_commit):
    mode=mode or shader_mode()
    clock=[time.monotonic()]
    def took(what):   # every part's time in the log (user 2026-11-16: "极速更新 还是 太慢 看看如何优化")
        now=time.monotonic();print(f'   {what}: {now-clock[0]:.1f} s',flush=True);clock[0]=now
    shader_record=verify_shader_resources(tree,mode) if mode!='none' else None
    if shader_record:check_translator(tree,mode)   # never an App whose in-game translator is not its seed's
    took('shader resources checked')
    suffix=shader_dirs(tree,mode)[2]
    shared=Path(shared) if shared else tree/'assets/shader_list.tsv'
    list_sha=sha(shared)
    lists=resolve_lists(tree,tree/f'build/warm-lists{suffix}',work/'logs',shared,mode)   # one resolve of the current list: the archive and the App's build/ use it
    took('warm-up lists resolved')
    c1=c1_list(tree,mode) if shader_record else None
    took('c1 list')
    pools=pool_list(work,tree,mode) if shader_record else None
    took('pool sources')
    pipelines=prepare_pipeline_package(work,tree,out,lists,mode,shader_record,list_sha,c1,pools) if shader_record else None
    took('pipeline archive')
    prepared=shader_bundle(tree,shader_record,mode) if shader_record else None
    took('shader data and pipeline bundles')
    opening_overlay=tree/'extracted/oot/opening-patches'
    adapter.run_logged([sys.executable,GAME/'scripts/make_opening_overlay.py','--romfs',tree/'extracted/oot/romfs',
                        '--output',opening_overlay],work,'opening-overlay')
    took('opening overlay')
    temporary=out.with_name('.'+out.name+'.ready')
    if temporary.exists():raise ValueError('unfinished App staging directory exists; left untouched: '+str(temporary))
    mac=temporary/'Contents/MacOS';res=temporary/'Contents/Resources';data=res/'totk'
    mac.mkdir(parents=True);data.mkdir(parents=True)
    clone_file(work/'build/oot-native',mac/'OcarinaOfTime')
    pipeline_identity=None
    if pipelines:
        piped=pipelines.bundle
        kept=place_helper(piped,temporary,out if pipelines.keep_installed else None)
        link=data/'build/pipelines';link.parent.mkdir(parents=True,exist_ok=True)
        helper=Path('Contents/Helpers')/piped.name
        link.symlink_to(os.path.relpath(temporary/helper/'Contents/Resources/pipelines',link.parent))
        clone_file(pipelines.manifest,data/'build/compute-manifest.json')
        pipeline_identity=(pipelines.record.get('installed_identity') if kept else
                           build_helpers().pipeline_bundle_identity(temporary/helper))
        if kept and not pipeline_identity:pipeline_identity=build_helpers().pipeline_bundle_identity(out/helper)
        if not pipeline_identity:raise ValueError('incomplete pipeline bundle during App staging')
        print('   pipeline archive: '+('unchanged, moved in from the installed App' if kept else 'bundle cloned in'),flush=True)
    for rel in ('build/game-data/oot','build/shader-service','extracted/oot/exefs',
                'extracted/firmware/shared-fonts'):
        shutil.copytree(tree/rel,data/rel,copy_function=clone_file)
    # Runtime libraries are addressed by the exact MSL source hash. Carry any
    # libraries prepared by the build so a new translation chain does not make
    # the player's first start compile those sources synchronously again.
    libraries=tree/'build/shader-libs'
    if prepared:
        build_app = build_helpers()
        shader_helper = Path('Contents/Helpers') / prepared.name
        shader_stamp = shader_bundle_stamp(prepared)
        shader_receipt = build_app.read_json_dict(shader_stamp)
        kept=place_helper(prepared,temporary,out)
        if kept:
            before = out / shader_helper
            shader_identity = build_app.bundle_file_identities(before)
            installed = shader_receipt.get('installed', {})
            if not shader_identity or (installed != {'app': str(out.resolve()), 'files': shader_identity}
                                       and not build_app.app_seal_valid(before)):
                place_helper(prepared,temporary,None)
                kept = False
        if not kept:
            shader_identity = build_app.bundle_file_identities(temporary / shader_helper)
        if not shader_identity:
            raise ValueError('incomplete shader data bundle during App staging')
        build_helpers().link_shader_data(temporary,data,prepared.name)
        print('   shader data: '+('unchanged, moved in from the installed App' if kept else 'bundle cloned in'),flush=True)
    elif libraries.is_dir():
        shutil.copytree(libraries,data/'build/shader-libs',copy_function=clone_file)
    shutil.copytree(tree/'extracted/oot/romfs',data/'extracted/oot/romfs',copy_function=clone_file,
                    ignore=shutil.ignore_patterns('romfs.bin','.romfs-verified*'))
    shutil.copytree(opening_overlay,data/'extracted/oot/romfs-patches',copy_function=clone_file)
    # Reuse the repository's existing game-data packaging. Its signed helper
    # avoids hashing an unchanged 26 GB image on every native runtime update.
    build_app=build_helpers()
    if game_data_mode=='library':
        game_data_folder=(Path(game_data_folder) if game_data_folder else Path.home()/'Library/Application Support/MacNativeGames/OcarinaOfTime/GameData').expanduser().resolve()
        repo=GAME.parents[1]
        if game_data_folder==repo or repo in game_data_folder.parents:raise ValueError('game library must remain outside the source checkout')
        build_app.place_library_image(tree,'oot','oot',game_data_folder,expected_romfs=imported_romfs(tree))   # the launcher compares it with romfs-config.txt
    elif game_data_mode=='app':
        logs=work/'logs';logs.mkdir(exist_ok=True)
        bundle=build_app.data_bundle(tree,'oot',logs,bundle_id='org.macnativegames.oot',display_version='131072')
        build_app.place_data_bundle(bundle,temporary,data,'oot',installed=out)
    else:raise ValueError('invalid Mac game-data mode')
    rewrites=data/'rewritten/oot';rewrites.mkdir(parents=True)
    for module in sorted((tree/'rewritten/oot').glob('*.patched.bin')):clone_file(module,rewrites/module.name)
    for name in (MOD_EDITS, MOD_DATA):
        if (tree/'rewritten/oot'/name).is_file():
            clone_file(tree/'rewritten/oot'/name, rewrites/name)
    clone_file(tree/'build/shader-map.tsv',data/'build/shader-map.tsv')
    title,manifest=lists   # the archive's lists, beside the shader map, where the runtime and the launcher look (build_app.py resolve_lists)
    clone_file(title,data/'build/pso_title.tsv');clone_file(manifest,data/'build/pso_manifest.tsv')
    if c1:clone_file(c1,data/'build/c1_bounded.tsv')   # beside the shader map, where nvn_mtl.m c1_bounded_load reads it
    if pools:clone_file(pools,data/'build/pool_sources.tsv')   # beside it too: nvn_mtl.m pool_list_load
    if pipelines:check_archive_lists(data/'build')   # never an App whose archive was built from other lists
    took('App assembled')
    # VideoToolbox is the primary AV1 decoder; the bounded dav1d fallback is linked statically (build_app.codec_libraries
    # builds it from its pinned source), so the App carries no dylib for it, only its license.
    clone_file(GAME/'third_party/dav1d-COPYING',res/'licenses/dav1d-COPYING')
    info=dict(CFBundleDevelopmentRegion='en',CFBundleLocalizations=list(APP_LOCALIZATIONS),
              CFBundleExecutable='OcarinaOfTime',CFBundleIdentifier='org.macnativegames.oot',
              CFBundleName='Ocarina of Time',CFBundleDisplayName='Ocarina of Time',CFBundlePackageType='APPL',
              CFBundleShortVersionString='131072',CFBundleVersion='131072',LSMinimumSystemVersion='26.0',
              NSHighResolutionCapable=True,LSSupportsGameMode=True,GCSupportsControllerUserInteraction=True)
    icon=mac_app_icon(out)
    if icon:clone_file(icon,res/'AppIcon.icns');info['CFBundleIconFile']='AppIcon'
    # The microphone, off unless the settings panel's switch is on (runtime/audio_input.h, app/launcher.m microphone_setting):
    # macOS shows this when it asks; without it the request ends the process
    info['NSMicrophoneUsageDescription']=MICROPHONE_USAGE
    if game_data_mode=='library':info['MNGGameDataFolder']=str(game_data_folder)
    info['MNGShaders']=mode   # shader_mode: 'title' is a quick build, filled in by MNG Launcher's 补全着色器 (update_shaders)
    if shader_record:info['MNGShaderListSHA256']=list_sha
    info['MNGContributionFolder']=str(contrib_folder())   # app/launcher.m contrib_file: where players find it, as build_app.py sets it
    build_app.record_update_source(info,work)   # Settings > Update (#2055): the checkout, the work folder and the Python, as build_app.py records them
    commit=build_app.source_commit() if runtime_commit is None else runtime_commit
    if commit:info['MNGSourceCommit']=commit   # the HUD box and the Update page name the commit the app was built from
    build_app.record_launcher_version(info)    # the HUD's build line: the Launcher that built the app, before the commit
    (temporary/'Contents/Info.plist').write_bytes(plistlib.dumps(info));(temporary/'Contents/PkgInfo').write_bytes(b'APPL????')
    # build_app.sign_app: the designated requirement is the bundle ID, so macOS keeps the player's "removable volume"
    # permission across updates. A plain ad-hoc signature made it this build's code hash: every update asked again, and an
    # app started with open waited in launcher.m running_game's open() until someone clicked (2026-11-15, TCC.db: oot's
    # grant was a cdhash, totk / botw / pokopia's an identifier).
    build_app.sign_app(temporary,work/'logs')
    took('signed')
    # The seal is checked once, by install_app (keep_game_data when it moves the installed bundles in, else itself), before
    # the installed App is touched; a second check here read the 6.8 GB archive again (10.5 s) and could not pass a
    # signature-only bundle, which is only complete once install_app moved the installed one in.
    # The installed .app folder stays and takes the new contents: macOS keeps its first-run check of an app with the folder.
    while app_running(out):time.sleep(5)   # the build may have taken a while: the App is replaced only once it is closed
    def verify(app):
        if pipelines and build_app.pipeline_bundle_identity(app/helper)!=pipeline_identity:
            return False
        if prepared and build_app.bundle_file_identities(app / shader_helper) != shader_identity:
            return False
        return build_app.app_seal_valid(app)
    build_app.install_app(temporary,out,verify=verify)
    if prepared:
        installed = {'app': str(out.resolve()), 'files': shader_identity}
        if shader_receipt.get('installed') != installed:
            try:
                build_app.write_json_atomic(shader_stamp, {**shader_receipt, 'installed': installed})
            except OSError as error:
                print(f'   could not save installed shader data reuse record: {error}', flush=True)
    if pipelines and pipelines.record:
        record={**pipelines.record,'app':str(out.resolve()),'installed_identity':pipeline_identity}
        if build_app.read_json_dict(pipelines.receipt)!=record:
            try:
                build_app.write_json_atomic(pipelines.receipt,record)
            except OSError as error:
                print(f'   could not save verified pipeline reuse record: {error}',flush=True)
    took('installed, its seal checked')
    # What this build replaced and no later one reads (old translation contexts, moved-aside bundles and libraries,
    # chain-named pipeline folders): the work folder had grown to 256 GB by 2026-11-17 (work_prune.py; user: "每次 更新完
    # 要清理 … 不影响极速更新"). Only after the App is in place, so a failed build keeps everything.
    if str(GAME) not in sys.path:sys.path.insert(0,str(GAME))
    from work_prune import prune
    prune(tree,log=lambda line:print('   '+line,flush=True))
    took('superseded work files removed')
    return out

def missing_compute(rows,index_ids):
    """The variants of the planned compute rows ("C\\t<variant>") the archive index lacks (index ids: 'c' + 40 hex of the
    row's SHA-256, as mac_pipeline_files names them)."""
    return [row[2:] for row in rows if 'c'+hashlib.sha256(row[2:].encode()).hexdigest()[:40] not in index_ids]

def missing_compute_message(missing,arch,log):
    """#2070: name the shaders whose compute pipelines this Mac's Metal compiler could not build, instead of a bare error."""
    return (f"{len(missing)} compute pipeline{'s' if len(missing)!=1 else ''} could not be built on this Mac ({arch}): "
            +', '.join(missing[:10])+(' …' if len(missing)>10 else '')
            +f". The Metal compiler failed on {'them' if len(missing)!=1 else 'it'}; the reason is in {log}. "
            'Please report the shader key and the log lines in an issue.')

def app_running(app):
    """The game is running from this App. The Update window runs the same executable as "--update-install <pid>" or
    "--update-check" and waits for this installer, so it is not the game (#1784; build_app.py wait_until_closed, 577e4576).
    The processes are read as build_app.py reads them (libproc and sysctl): /bin/ps is setuid and cannot run under this
    Mac's storage guard (2026-11-15: an update of the quick app stopped at "Operation not permitted: 'ps'")."""
    executable=str((Path(app)/'Contents/MacOS/OcarinaOfTime').resolve())
    build_app=build_helpers()
    for pid,binary in build_app.running_executables():
        if binary!=executable:continue
        command=build_app.process_args(pid)
        if command is None:continue   # it exited between the two queries
        options=command[len(executable)+1:].split() if command.startswith(executable+' ') else []
        if options==['--update-check'] or (len(options)==2 and options[0]=='--update-install' and options[1].isdigit() and int(options[1])>0):continue
        return True
    return False

def seed_context_matches(tree,metadata):
    """The seed (its seed-manifest.json `metadata`) was translated in this repository's translation context: the same chain,
    depth mode and translator code (prepare_ns2_seed.translation_context, schema 4 since 2026-11-18). A seed from before
    names its context by the translator's whole file (schema 3): it still matches when a program it names (the work
    tree's in-game translator, its prebuilt copy or a translation cache's own copy, by whole-file SHA-256) has this
    repository's translator's code and gives that context. So the Launcher's Developer ID copy and this repository's
    ad-hoc one are one translator (user 2026-11-18: an express update after the Launcher's build was refused)."""
    scripts=str(GAME/'scripts')
    if scripts not in sys.path:sys.path.insert(0,scripts)
    from prepare_ns2_seed import translation_context,legacy_translation_context,code_sha256
    repo=GAME/'prebuilt/macos-arm64/totk_xlate';depth=metadata.get('nvn_depth_mode');have=metadata.get('translation_context_sha256')
    if have==translation_context(repo,depth):return True
    named=metadata.get('translator_sha256');code=code_sha256(repo)
    cache=tree/'build/ns2-seed-cache/oot'
    places=[tree/'build/shader-service/totk_xlate',tree/'prebuilt/macos-arm64/totk_xlate',
            *(sorted(cache.glob('*/tool/build/shader-service/totk_xlate')) if cache.is_dir() else [])]
    for program in places:
        if program.is_file() and sha(program)==named and code_sha256(program)==code and legacy_translation_context(program,depth)==have:
            return True
    return False

def update_blocker(work, mode='full', remake=False, *, app=None):
    """Return the reason an update would fail, or an empty string.

    Title-only and fast updates rebuild their shader seed. Both still require the game's extracted files
    and matching rewritten modules.
    """
    work=Path(work);tree=work/'oot';seed,libraries,_=shader_dirs(tree,'title' if mode=='title' else 'full')
    manifest=seed/'seed-manifest.json'
    shaders=() if mode=='title' or remake else (manifest,libraries/'libraries-manifest.json')
    for needed in (*shaders,tree/'extracted/oot/romfs/index.json',tree/'rewritten/oot'):
        if not needed.exists():return f'{needed} is missing: run the full build once with this work folder'
    if mode!='title' and not remake:
        scripts=str(GAME/'scripts')
        if scripts not in sys.path:sys.path.insert(0,scripts)
        try:metadata=json.loads(manifest.read_text())
        except ValueError:return f'{manifest} is not readable: run the full build'
        if not seed_context_matches(tree,metadata):
            return 'the translation chain or the translator changed, or the seed is older than the request checks (2026-11-11): the shaders need the full build'
    expected=json.loads((GAME/'assets/expected-v131072.json').read_text())
    if reason := update_mod_blocker(tree, app, expected['rewritten_sha256']['main.patched.bin']):
        return reason
    for name,want in expected['rewritten_sha256'].items():
        if name != 'main.patched.bin' and file_sha(tree/'rewritten/oot'/name) != want:
            return 'rewritten module differs from this repository: run the full build: '+name
    return ''

def update_runtime(app,work=None,remake=False,shared=None):
    """Wait for the game to close, then update its runtime, shaders and pipelines using the recorded work folder.
    Both plans prepare the requested variants and reuse matching translations and libraries. The fast plan
    (remake=True, --seed) also works with a missing or incompatible seed. Use the bundled list unless given shared."""
    app=Path(app).resolve();work=Path(work).expanduser().resolve() if work else build_helpers().recorded_work_folder(app,'OcarinaOfTime_build')[0]   # the app's own record first
    repo=GAME.parents[1]
    if work==repo or repo in work.parents:raise ValueError('game build data must remain outside the source checkout')
    tree=work/'oot'
    mode=shader_mode(app)
    if mode=='none':mode='full'   # an update always carries shaders, as before (an App of OOT_BUNDLE_SHADERS=0 gets them all)
    blocker=update_blocker(work,mode,remake=remake,app=app)
    if blocker:raise ValueError(blocker)
    if remake and mode!='title':print('fast update (--seed): preparing shaders again from the work folder',flush=True)
    told=False
    while app_running(app):
        if not told:print('waiting for the game to close',flush=True);told=True
        time.sleep(5)
    start=time.monotonic()
    sync_tree(GAME,tree)
    logs=work/'logs';logs.mkdir(exist_ok=True)
    print('building the runtime',flush=True)
    env=dict(os.environ,DM_RULESET='native',DM_PRIVATE_GATES='0')
    build_runtime(work,logs/'native-runtime.log',os.cpu_count() or 4,env)
    run=step_runner(work,env,tree)
    install_translator(tree)   # the seed below is this repository's translator's; so must the App's in-game one be
    # The new runtime asks for every translation again: the ones whose request is the same are kept, the others made again
    # (prepare_ns2_seed.py, totk_shader_rt.m seed_verified), and only the libraries whose source changed are compiled.
    shader_steps(work,tree,logs,run,shared=shared,mode=mode)
    folder=plistlib.loads((app/'Contents/Info.plist').read_bytes()).get('MNGGameDataFolder')
    package_app(work,tree,app,'library' if folder else 'app',folder,shared=shared,mode=mode)
    print(f'updated {app} in {time.monotonic()-start:.0f} s',flush=True)

def update_shaders(app,listfile,work=None):
    """Only the shaders and pipelines of an App this build made, from another shared list (shader_update.py: the newest
    from GitHub; user 2026-11-13): the listed variants the seed lacks translated by the work folder's game binary (the
    translations made before are kept), their libraries compiled, the warm-up lists resolved from that list and the
    pipeline archive checked against them, then the App packaged as update_runtime does. The work folder is used as it
    is: no source sync and no runtime build, so the shaders are of the runtime the App carries."""
    app=Path(app).resolve();work=Path(work).expanduser().resolve() if work else build_helpers().recorded_work_folder(app,'OcarinaOfTime_build')[0]
    tree=work/'oot'
    expected=json.loads((GAME/'assets/expected-v131072.json').read_text())
    if reason := update_mod_blocker(tree, app, expected['rewritten_sha256']['main.patched.bin']):
        raise ValueError(reason)
    # the App's own seed (a quick App's is shader-seed-title): its translations are of this repository's chain and translator
    manifest=shader_dirs(tree,shader_mode(app))[0]/'seed-manifest.json'
    for needed in (manifest,tree/'extracted/oot/romfs/index.json',work/'build/oot-native'):
        if not needed.exists():raise ValueError(f'{needed} is missing: the work folder cannot translate shaders (a full build makes it)')
    metadata=json.loads(manifest.read_text())
    if not seed_context_matches(tree,metadata):
        raise ValueError('this repository translates for another chain or translator than the App\'s shaders: update the App first')
    told=False
    while app_running(app):
        if not told:print('waiting for the game to close',flush=True);told=True
        time.sleep(5)
    start=time.monotonic();logs=work/'logs';logs.mkdir(exist_ok=True)
    env=dict(os.environ,DM_RULESET='native',DM_PRIVATE_GATES='0')
    run=step_runner(work,env,tree)
    install_translator(tree)   # the App's in-game translator is the one the seed is checked against above
    shader_steps(work,tree,logs,run,shared=listfile)   # every shader: a quick App becomes a full one (补全着色器)
    info=plistlib.loads((app/'Contents/Info.plist').read_bytes())
    folder=info.get('MNGGameDataFolder')
    package_app(work,tree,app,'library' if folder else 'app',folder,shared=listfile,mode='full',
                runtime_commit=info.get('MNGSourceCommit') or '')
    print(f'updated the shaders of {app} in {time.monotonic()-start:.0f} s',flush=True)

def shader_steps(work,tree,logs,run,device=False,shared=None,mode='full'):
    """The seed of the full build and of a runtime update: every translation the runtime asks for, a cached one kept when
    the runtime's request for it is the one it was made from (prepare_ns2_seed.py; user 2026-11-11: "如何让 快速更新 不要这么
    容易失效"), and on the Mac the Metal libraries, compiled only where the translation changed (build_shader_libs.py)."""
    py=work/'venv/bin/python'
    shared=Path(shared) if shared else GAME/'assets/shader_list.tsv'   # recorded bind states and pipelines (scripts/shader_list.py merge): listed variants and the warm-up lists; shader_update.py gives the newest from GitHub
    only=title_shader_file(tree,shared) if mode=='title' else None   # a quick build: the title rows' shaders only
    seed,libraries,_=shader_dirs(tree,mode)
    start=time.monotonic()
    run([py,GAME/'scripts/prepare_ns2_seed.py','--version','oot','--depth-mode','minus-w',
        '--binary',work/'build/oot-native','--jobs',str(shader_jobs()),'--logs',logs,'--output',seed,
        *(['--list',shared] if shared.is_file() else []),*(['--only',only] if only else [])],'prepare-shader-seed')
    print(f'   shader seed prepared: {time.monotonic()-start:.1f} s',flush=True)
    if not device:
        start=time.monotonic()
        subset=shader_subset(tree,shared) if mode=='full' else None   # OOT_SHADER_SUBSET (test builds); a title seed holds only its shaders
        run([py,GAME/'scripts/build_shader_libs.py','--cache',seed,
            '--out',libraries,'--jobs',str(shader_jobs()),*(['--only',subset] if subset else [])],'compile-shader-libraries')
        print(f'   Metal libraries prepared: {time.monotonic()-start:.1f} s',flush=True)

def shader_jobs():
    """Translation workers and Metal compiles at once: the cores minus two (the runtime's own threads and the Metal
    compiler service), 8 on this 10-core M4; 4 left most of the machine idle for 9 minutes of translation."""
    return max(4, min(8, (os.cpu_count() or 4) - 2))

def library_image(args,out):
    """The RomFS image an earlier build put in the game library (package_app 'library': <folder>/oot/romfs.bin), to take
    instead of packing the dump's 26 GB again (import_dump.py adopt_image; 2026-11-12): the folder --mac-game-data-folder
    names, else the one the app being replaced records (MNGGameDataFolder), else the default one. None when there is none."""
    folders=[args.mac_game_data_folder]
    try:folders.append(plistlib.loads((out/'Contents/Info.plist').read_bytes()).get('MNGGameDataFolder'))
    except (OSError,ValueError):pass
    folders.append(Path.home()/'Library/Application Support/MacNativeGames/OcarinaOfTime/GameData')
    for folder in folders:
        if folder and (Path(folder).expanduser()/'oot/romfs.bin').is_file():return Path(folder).expanduser()/'oot/romfs.bin'
    return None

def prepare_fonts(fonts, given=None, make=None):
    """The six nn::pl shared fonts in the work folder (fonts: tree/extracted/firmware/shared-fonts), in this order: the
    folder the player gave (--shared-fonts, which must pass build_app.py validate_fonts), the valid ones the work folder
    already has, else the open-source Noto fonts (tools/deps/open_fonts.py; make stands in for it in the tests). A Switch 2
    dump holds no fonts and this build has no --firmware, so until 2026-11-16 a player without an earlier Tears of the
    Kingdom or Breath of the Wild build stopped here after minutes of packaging ("经常有人 安装 oot 缺字体"). In 385 game
    logs of this Mac the game never called nn::pl's font functions (shared_font.c loads them at the first call and logs
    "shared fonts loaded"; Tears of the Kingdom's logs have that line), so the stand-ins have not been seen on screen.
    Returns which fonts it used."""
    fonts=Path(fonts);helpers=build_helpers()
    def copy(folder):
        if fonts.exists():shutil.rmtree(fonts)
        shutil.copytree(folder,fonts)
    if given:
        given=Path(given).expanduser().resolve()
        try:helpers.validate_fonts(given)
        except (helpers.BuildError,OSError) as e:raise ValueError(f'--shared-fonts {given}: {e}') from None
        if given!=fonts.resolve():copy(given)
        return f'the given folder {given}'
    if helpers.fonts_valid(fonts):return f'kept in the work folder ({fonts})'
    if make is None:from tools.deps.open_fonts import open_fonts as make
    made=Path(make())
    helpers.validate_fonts(made)
    copy(made)
    return (f'none given: open-source Noto fonts (SIL OFL 1.1) from {made}; '
            'give --shared-fonts with the firmware fonts of a Tears of the Kingdom or Breath of the Wild build to use those')

def mac_app_icon(installed):
    """Use the Launcher build's converted local cover, or retain an existing icon without rendering it."""
    cover=GAME.parents[1]/'local-assets/covers/oot.icns'
    if cover.is_file():return cover
    previous=installed/'Contents/Resources/AppIcon.icns'
    return previous if previous.is_file() else None

def prepare_app_icon(py, tree, run):
    icon_spec = GAME / 'assets/app-icon-original.json'
    if not icon_spec.is_file():
        return
    try:
        run([py, GAME/'scripts/extract_app_icon.py', '--original', icon_spec, '--output', 'build/AppIcon.icns'], 'app-icon')
    except (OSError, ValueError):
        # A reused work directory may still have the old store image or an incomplete conversion.
        (tree / 'build/AppIcon.icns').unlink(missing_ok=True)
        print('   no app icon, the app gets the default one (logs/app-icon.log says why)', flush=True)

MOD_MAIN = 'extracted/oot/mod-exefs/main'
MOD_REPORT = 'extracted/oot/mod-exefs.json'
MOD_EDITS = 'main.mod-edits.txt'
MOD_DATA = 'main.mod-data.txt'


def merge_mod_code(tree, mod, run, py):
    """Stage the ExeFS edits separately from the last verified rewrite."""
    staged = tree/MOD_MAIN
    report = staged.with_name('merge.json')
    if staged.parent.exists():
        shutil.rmtree(staged.parent)
    run([py, 'scripts/mod_exefs.py', 'apply', '--exefs', tree/'extracted/oot/exefs', '--mod', mod,
         '--version', 'oot', '--output', staged, '--report', report], 'mod-exefs')
    merged = json.loads(report.read_text())
    if merged.get('status') == 'skipped':
        print(f'code mod: {mod.name} has no patches for main', flush=True)
        return None
    if merged.get('status') != 'pass' or merged.get('version') != 'oot':
        raise ValueError(f'{report} is not a merge report for oot')
    merged['rewriter_sha256'] = sha(GAME/'third_party/d2r/patch_nso.py')
    merged['data_map_sha256'] = sha(staged.with_suffix('.data'))
    if not mod_rewrite_current(tree):
        previous = json.loads((tree/MOD_REPORT).read_text())
        if all(previous[key] == merged[key] for key in ('patched_main_sha256', 'data_map_sha256')):
            merged['rewritten_main_sha256'] = previous['rewritten_main_sha256']
    print(f"code mod: merged {merged['edit_bytes']} bytes from {mod.name} before the rewrite", flush=True)
    return merged


def write_mod_edits(path, merged):
    lines = ['# offset size patch']
    for patch in merged['patches']:
        name = patch['file'].replace('\n', ' ').replace('\r', ' ')
        for edit in patch['edits']:
            lines.append(f"{edit['address']} {edit['size']} {name}")
    path.write_text('\n'.join(lines)+'\n')

def file_sha(path):
    return sha(path) if path.is_file() else None


def mod_rewrite_current(tree):
    """Validate the recorded module and edit ranges against the current rewriter."""
    try:merged=json.loads((tree/MOD_REPORT).read_text())
    except (OSError,ValueError):return 'no record of a merged code mod'
    if not isinstance(merged, dict) or merged.get('status') != 'pass' or merged.get('version') != 'oot':
        return 'no record of a merged code mod'
    if merged.get('rewriter_sha256')!=sha(GAME/'third_party/d2r/patch_nso.py'):return 'the rewriter changed since the code mod was merged'
    rewritten = tree/'rewritten/oot'
    if not merged.get('rewritten_main_sha256') or file_sha(rewritten/'main.patched.bin') != merged['rewritten_main_sha256']:
        return 'main is not the recorded rewrite of the merged code mod'
    for name, key in ((MOD_EDITS, 'edits_sha256'), (MOD_DATA, 'data_map_sha256')):
        if not merged.get(key) or file_sha(rewritten/name) != merged[key]:
            return f'rewritten/oot/{name} is missing or differs from the recorded code mod'
    return ''


def update_mod_blocker(tree, app, retail_main_sha):
    """An update must preserve the code installed by the last full build."""
    rewritten = tree/'rewritten/oot'
    main_sha = file_sha(rewritten/'main.patched.bin')
    modded = main_sha != retail_main_sha or any((rewritten/name).exists() for name in (MOD_EDITS, MOD_DATA))
    if modded and (reason := mod_rewrite_current(tree)):
        return f'rewritten module differs from this repository: run the full build: main.patched.bin ({reason})'
    if app is not None:
        installed = Path(app)/'Contents/Resources/totk/rewritten/oot'
        installed_modded = any((installed/name).exists() for name in (MOD_EDITS, MOD_DATA))
        if modded or installed_modded:
            if (file_sha(installed/'main.patched.bin') != main_sha or
                any(file_sha(installed/name) != file_sha(rewritten/name) for name in (MOD_EDITS, MOD_DATA))):
                return 'the work folder has different code mods from the installed app: run the full build'
    return ''


def build(args, source):
    if args.platform not in ('macos','ios'):raise ValueError('Ocarina of Time has macOS and iOS build paths only')
    device=args.platform=='ios'
    if args.update or args.dlc:raise ValueError('use the complete original update 131072 in the dump/NUP')
    mod=Path(args.mod).expanduser().resolve() if args.mod else None
    if mod and device:raise ValueError('--mod requires a macOS build')
    if mod and not mod.is_dir():raise ValueError(f'--mod {mod}: not a folder')
    source=Path(source).resolve()
    out=args.out.expanduser().resolve() if args.out else source.parent/'Ocarina of Time.app'
    # without --work: the folder the app records, else MacNativeGames-work/oot beside the apps folder (build_app.default_work)
    work,why=(args.work.expanduser().resolve(),'given with --work') if args.work else build_helpers().default_work(out,'oot')
    print(f'work folder {work} ({why})',flush=True)
    repo=GAME.parents[1]
    if work==repo or repo in work.parents:raise ValueError('game build data must remain outside the source checkout')
    if out.suffix!='.app' and not (device and out.suffix=='.ipa'):raise ValueError('output must end in .app'+(' or .ipa' if device else ''))
    if out==repo or repo in out.parents:raise ValueError('App must remain outside the source checkout')
    if args.vr or args.native_4k or args.native_5k:raise ValueError('this title currently uses its original rendering options')
    # Nothing to install from Homebrew (2026-11-12): the rewrite check disassembles with Xcode's llvm-objdump
    # (third_party/d2r/structck.py) and the opening overlay cuts its clip in Python (scripts/webm_one_frame.py).
    # Close this title normally before changing its resource workspace or App.
    # The input command follows the same save-safe window close as normal play.
    executable=out/'Contents/MacOS/OcarinaOfTime'
    def running():   # libproc, as app_running: no setuid /bin/ps under this Mac's storage guard
        return str(executable.resolve()) in {path for _,path in build_helpers().running_executables()}
    if running():
        control=Path(os.environ.get('TOTK_INPUT_FILE',str(Path.home()/'Library/Application Support/MacNativeGames/OcarinaOfTime/input.txt')))
        with control.open('a')as f:f.write('close\n')
        deadline=time.monotonic()+120
        while running():
            if time.monotonic()>deadline:raise RuntimeError('game did not finish its normal close; App left untouched')
            time.sleep(1)
    work.mkdir(parents=True,exist_ok=True);tree=work/'oot';logs=work/'logs';logs.mkdir(exist_ok=True)
    sync_tree(GAME,tree)
    env=dict(os.environ,DM_RULESET='native',DM_PRIVATE_GATES='0')
    run=step_runner(work,env,tree)
    py=work/'venv/bin/python'
    if not py.exists():run([sys.executable,'-m','venv',work/'venv'],'python-environment',work)
    dependencies=subprocess.run([py,'-c','import lz4.block,capstone,zbic'],capture_output=True)
    if dependencies.returncode:run([py,'-m','pip','install','-r',GAME/'requirements.txt'],'python-dependencies',work)
    extracted=tree/'extracted/oot';index=extracted/'romfs/index.json'
    expected=json.loads((GAME/'assets/expected-v131072.json').read_text())
    if source.is_file():run([py,'scripts/import_nup.py',source,'--output',extracted],'import-original-nup')
    elif not index.exists():
        print('RomFS: there is no imported game data in this work folder',flush=True)   # a long step says why (2026-11-11)
        library=library_image(args,out)
        if library:
            try:
                run([py,'scripts/import_dump.py',source,'--output',extracted,'--update','131072','--adopted-image',library],'import-original-dump')
                romfs_pin.check(extracted/'romfs')
                print(f'RomFS: taken from the game library ({library}), an earlier pack of this dump: not packed again',flush=True)
            except ValueError as e:
                print(f'RomFS: the game library image {library} is not this dump\'s ({e}): packing the folder',flush=True)
                shutil.rmtree(extracted,ignore_errors=True);library=None
        if not library:run([py,'scripts/import_dump.py',source,'--output',extracted,'--update','131072'],'import-original-dump')
    code=extracted/'exefs'
    for name,digest in expected['exefs_sha256'].items():
        if sha(code/name)!=digest:raise ValueError('unsupported or damaged original ExeFS: '+name)
    check=romfs_pin.check(extracted/'romfs')   # every file of update 131072 by size and hash (#2009, #2011); ValueError names what differs
    print(f"RomFS: the {check['files']} files of update 131072 verified"+(f"; {len(check['extra'])} more files the list does not name: {', '.join(check['extra'][:20])}" if check['extra'] else '')
          +(f"; {len(check['variant'])} of another retail package (listed size, other bytes, checked against the package's own hashes): {', '.join(check['variant'][:20])}" if check['variant'] else ''),flush=True)
    rom=json.loads(index.read_text())
    if 'directories' not in rom:
        folder=source/'updates/131072/romfs'
        if not folder.is_dir():raise ValueError('directory metadata missing from original dump')
        rom['directories']=sorted(str(p.relative_to(folder))for p in folder.rglob('*')if p.is_dir());index.write_text(json.dumps(rom)+'\n')
    run([py,'scripts/prepare_modules.py',code,'--output',extracted/'elf'],'verify-original-modules')
    rewritten=tree/'rewritten/oot';rewritten.mkdir(parents=True,exist_ok=True)
    merged=merge_mod_code(tree,mod,run,py) if mod else None
    def rewrite(name):
        modded = merged is not None and name == 'main'
        source = tree/MOD_MAIN if modded else code/name
        target = rewritten/(name+'.patched.bin')
        want = merged['rewritten_main_sha256'] if modded else expected['rewritten_sha256'][target.name]
        if not want or file_sha(target) != want:
            run([py, 'third_party/d2r/patch_nso.py', source, rewritten, name], 'rewrite-'+name)
        run([py, 'third_party/d2r/structck.py', rewritten, name, source], 'verify-rewrite-'+name)
        if not modded and sha(target) != want:
            raise ValueError('rewrite differs from verified rules: '+name)
    with concurrent.futures.ThreadPoolExecutor(2)as pool:list(pool.map(rewrite,['main','subsdk0','sdk']))
    if merged:
        merged['rewritten_main_sha256'] = sha(rewritten/'main.patched.bin')
        write_mod_edits(rewritten/MOD_EDITS, merged)
        merged['edits_sha256'] = sha(rewritten/MOD_EDITS)
        shutil.copyfile((tree/MOD_MAIN).with_suffix('.data'), rewritten/MOD_DATA)
        report = tree/MOD_REPORT
        temporary = report.with_suffix('.partial')
        temporary.write_text(json.dumps(merged, indent=2)+'\n')
        temporary.replace(report)
    else:
        for path in (rewritten/MOD_EDITS, rewritten/MOD_DATA, tree/MOD_REPORT):
            path.unlink(missing_ok=True)
    hashes={str(p.relative_to(tree)):sha(p)for p in [*(code/n for n in ('main','subsdk0','sdk')),*(rewritten/(n+'.patched.bin')for n in ('main','subsdk0','sdk'))]}
    report=tree/'analysis/oot-port/phase12-validation.json';report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(json.dumps(dict(format=1,status='pass',rom_version='oot',module_file_sha256=hashes,
                                      **({'mod_exefs':{k:merged[k]for k in('folder','folder_sha256','patches','edit_bytes','patched_main_sha256','rewritten_main_sha256','rewriter_sha256','notes')}}if merged else{})),indent=2)+'\n')
    for script in ('prepare_runtime.py','prepare_romfs_backend.py'):run([py,'scripts/'+script,'--version','oot'],script[:-3])
    print('shared fonts: '+prepare_fonts(tree/'extracted/firmware/shared-fonts',args.shared_fonts),flush=True)
    run([py,'scripts/prepare_shared_fonts.py','--version','oot'],'prepare-shared-fonts')
    install_translator(tree)
    (tree/'build/shader-map.tsv').write_text('# TOTK control-code-sha256-v1\n')
    print('native-runtime',flush=True)
    build_runtime(work,logs/'native-runtime.log',2,env)
    mode='full' if device else shader_mode()
    if mode=='none':print('Shaders are not bundled (OOT_BUNDLE_SHADERS=0): translated at first use',flush=True)
    else:
     shader_steps(work,tree,logs,run,device,mode=mode)
    if device:
     prepare_app_icon(py, tree, run)
     # The phone's own Metal libraries and pipeline archive: the seed above is compiled for the device in ios/tools/build_ipa.py.
     run([py,tree/'ios/tools/build_ipa.py','--tree',tree,'--out',out,'--version','oot','--logs',logs,'--app-name','OcarinaOfTime','--bundle-id','org.macnativegames.oot',
         *([] if os.environ.get('OOT_IOS_ALL_SHADERS')=='1' else ['--listed-shaders-only']),   # user 2026-11-09: only the shaders the render pipelines use, for now
         *(['--image-outside'] if args.ios_game_data=='documents' else []),*[x for g in args.device_gpu or [] for x in ('--device-gpu',g)]],'build-ipa')
     remove_device_reminder()
    else:
     package_app(work,tree,out,'library' if args.mac_game_data_folder else args.mac_game_data,args.mac_game_data_folder,mode=mode)
    print(f'Built {out}; native gameplay validation is recorded separately.',flush=True)
    chain=re.search(r'#define DMSH_CHAIN "([^"]+)"\s*/\* game: oot\b',(GAME/'third_party/d2r_gfx/gfx/nvn/dmsh_chain.h').read_text())[1]   # the shared layer's line for this game
    return out,tree,expected,chain
