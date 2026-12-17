#!/usr/bin/env python3
"""Compile a translation cache's shaders into Metal libraries ahead of time, for a game binary run from a work folder.

The runtime loads <folder of the game binary>/shader-libs/<SHA-256 of the MSL>.metallib instead of compiling a translated
shader's MSL when a draw first needs it (nvn_mtl.m shader_lib_prebuilt; build_app.py step_shader_libs does the same for
the startup shaders it packs into the app, with the same compiler flags). After `seed-shaders` (scripts/ns2_shader_corpus.py)
has translated every shader a Switch 2 game ships, this compiles those variants. Additional binding states and patched
pipeline variants may still need compilation during play.
Each library is named by its source. A run reuses verified libraries built with the same options across compiler upgrades.

  build_shader_libs.py --cache <translation cache (TOTK_SHADER_CACHE)> --out <folder of the game binary>/shader-libs
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from build_app import (METAL_FLAGS as BASE_METAL_FLAGS, file_identity, metal_compiler, read_json_dict,
                       verification_records, write_json_atomic)   # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / 'dev'))
from game_slot import GameSlot

# Match totk_precise_opts: the invariant position attribute requires this option.
# -fwrapv: SPIR-V, GLSL and the Switch's GPUs wrap on signed overflow; spirv-cross writes signed OpIMul / OpIAdd as plain int
# arithmetic, where overflow is undefined in MSL and Metal's front end optimizes as if it cannot happen. Ocarina's mesh
# shader 35785cddc971290c sign-extends a packed 16-bit light-probe coordinate with `as_type<int>(w) * 65536` and a shift;
# the compiler took the sign from the wrong bits and a wall in the Deku Tree (Gohma's room) was lit brightly. From
# seedds/nxnative docs/reference/shaders.md "Signed integer overflow in translated shaders" (MIT, PR #1844), which measured
# no GPU cost. The runtime's own compiles (nvn_mtl.m totk_precise_opts, a variant no library holds) go through
# MTLCompileOptions, which has no such option: a shader first met in play is compiled without it until the next build.
METAL_FLAGS = [*BASE_METAL_FLAGS, "-fpreserve-invariance", "-fwrapv"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lib_identity(path):
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def seed_record(seed):
    """name -> SHA-256 of the seed's files that are still the files its .verified.json recorded (prepare_ns2_seed.py,
    record_verified): same device, inode, size and modification time. Not the change time: the old seed, removed in the
    background after a publish, shares these files' inodes, and each link it drops moves their change time."""
    try:
        record = json.loads(seed.with_name(seed.name + '.verified.json').read_text())
        files = record['files'] if record.get('schema') == 1 else {}
    except (OSError, ValueError, KeyError):
        return {}
    def same(item):   # a stat each, on all cores (2026-11-16: 117 us a stat on the external disk, 42,910 sources)
        name, entry = item
        if not name.endswith('_b.metal') or not isinstance(entry, list) or len(entry) != 6:
            return None
        try:
            return entry[5] if entry[:4] == lib_identity(seed / name) else None
        except OSError:
            return None
    items = list(files.items())
    with concurrent.futures.ThreadPoolExecutor(min(16, (os.cpu_count() or 4) * 2)) as pool:
        return {name: sha for (name, _), sha in zip(items, pool.map(same, items, chunksize=512)) if sha}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cache', type=Path, action='append', required=True,
                   help='translation cache; repeat to include recorded binding variants')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--only', type=Path, help='compile only these shaders (one 64-hex key per line); the rest are compiled by the game at first use')
    a = p.parse_args()
    if not 1 <= a.jobs <= 32:
        p.error('--jobs must be between 1 and 32')
    found = metal_compiler()
    if not found:
        sys.exit('[RED] no Metal compiler (Xcode -> Settings -> Components: Metal Toolchain)')
    metal, compiler, env = found
    source_files = {}
    for cache in a.cache:
        for src in sorted(cache.glob('*_b.metal')):
            previous = source_files.get(src.name)
            if previous and digest(previous) != digest(src):
                sys.exit('conflicting translation caches for ' + src.name)
            source_files[src.name] = src
    if a.only:
        wanted = {line.strip() for line in a.only.read_text().splitlines() if line.strip()}
        source_files = {n: s for n, s in source_files.items() if n.split('-')[0].split('_')[0] in wanted}
    sources = list(source_files.values())
    if not sources:
        sys.exit(f'[RED] {a.cache}: no translated shaders (*_b.metal)')
    identity = ' '.join([compiler, *METAL_FLAGS])
    stamp = a.out/'compiler.txt'
    manifest = a.out/'libraries-manifest.json'
    prior = read_json_dict(manifest)
    manifest_identity = prior.get('compiler')
    if not isinstance(manifest_identity, str):
        manifest_identity = ''
    last_compiler = stamp.read_text().strip() if stamp.is_file() else ''
    # Keep the manifest's original compiler identity for this set of options. The current compiler
    # belongs in compiler.txt, while the manifest's file hashes drive ShaderData and pipeline reuse.
    cache_identity = manifest_identity or last_compiler
    if cache_identity:
        options = [word for word in cache_identity.split() if word.startswith('-')]
        if options != METAL_FLAGS:
            print(f'compiling every shader again: Metal options changed ({options} -> {METAL_FLAGS})', flush=True)
            a.out.rename(a.out.with_name(f'{a.out.name}.previous-{os.getpid()}'))
            manifest_identity, prior = '', {}
        elif last_compiler and last_compiler != identity:
            print(f'Metal compiler changed to {compiler}; checking existing libraries for reuse', flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    stamp.write_text(identity)
    known = prior.get('files') if manifest_identity else {}
    if not isinstance(known, dict):
        known = {}
    depths = prior.get('parser_depths')
    parser_depths = depths.copy() if known and isinstance(depths, dict) else {}
    todo, source_hashes = {}, {}
    # A source the seed recorded as checked (prepare_ns2_seed.py record_verified) keeps that digest; the rest, and every
    # library not recorded as unchanged, are hashed on all cores (one thread took minutes per build).
    seed_known = {}
    for cache in a.cache:
        seed_known.update((cache/name, sha) for name, sha in seed_record(cache).items())
    verification = a.out/'libraries-verified.json'
    lib_record = verification_records(verification)
    read = [0, 0]

    def check_library(name, expected):
        path = a.out/name
        try:
            info = path.stat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        entry = file_identity(info) + [expected]
        if lib_record.get(name) == entry:
            return entry
        read[1] += 1
        return entry if digest(path) == expected else None

    with concurrent.futures.ThreadPoolExecutor(min(16, (os.cpu_count() or 4) * 2)) as pool:
        def source_digest(src):
            if src in seed_known:
                return seed_known[src]
            read[0] += 1
            return digest(src)
        source_digests = list(pool.map(source_digest, sources))
        def lib_ok(sha):
            name = sha + '.metallib'
            return check_library(name, known[name]) if name in known else None
        unique = sorted(set(source_digests))
        lib_states = dict(zip(unique, pool.map(lib_ok, unique)))
    for src, sha in zip(sources, source_digests):
        source_hashes[src.name] = sha
        if not lib_states[sha]:
            todo.setdefault(sha, src)
    print(f'{len(sources)} translated shaders, {len(todo)} to compile with {compiler} '
          f'({read[0]} sources and {read[1]} libraries read; the rest kept the digests recorded with them)', flush=True)

    made = set()   # the libraries compiled now: only they are hashed again for the manifest below

    def compile_one(item):
        digest, src = item
        partial = a.out/f'{digest}.partial'
        r = subprocess.run([metal, *METAL_FLAGS, '-o', partial, src], capture_output=True, text=True, env=env)
        parser_depth = None
        if r.returncode and 'bracket nesting level exceeded maximum of 256' in r.stderr:
            # Two genuine OOT shaders have deeper structured control flow. This
            # changes only the compiler's parser limit, not their code or math.
            partial.unlink(missing_ok=True)
            parser_depth = 1024
            r = subprocess.run([metal, *METAL_FLAGS, '-fbracket-depth=1024', '-o', partial, src],
                               capture_output=True, text=True, env=env)
        if r.returncode:
            partial.unlink(missing_ok=True)
            (a.out/f'{digest}.metallib').unlink(missing_ok=True)
            return digest, parser_depth, f'{src.name}\n{r.stdout}{r.stderr}'
        partial.replace(a.out/f'{digest}.metallib')
        return digest, parser_depth, None

    failed, done = [], 0
    os.environ.setdefault('TOTK_GAME_SLOT_DIR', str(Path.home() / 'Library/Application Support/MacNativeGames/TOTK/game-slot'))
    with GameSlot(owner='build', purpose='OOT offline Metal libraries', expect_seconds=1800):
        with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
            for source_hash, parser_depth, f in pool.map(compile_one, todo.items()):
                done += 1
                if f:
                    failed.append(f)
                else:
                    made.add(source_hash)
                    name = source_hash + '.metallib'
                    if parser_depth:
                        parser_depths[name] = parser_depth
                    else:
                        parser_depths.pop(name, None)
                if done % 250 == 0:
                    print(f'  {done} / {len(todo)}', flush=True)
    log = a.out/'failed.log'
    log.write_text('\n'.join(failed))
    print(f'{len(todo) - len(failed)} compiled, {len(failed)} failed')
    if failed:
        print(f'Metal compiler diagnostics in {log}\n' + failed[-1][-6000:])
    # Preserve verified successes even when another shader failed; a retry only
    # compiles the missing/changed outputs. Incomplete manifests cannot be packed.
    records = {sha + '.metallib': entry for sha, entry in lib_states.items() if entry}

    def new_library(name):
        library = a.out/name
        return file_identity(library.stat()) + [digest(library)]

    # Runtime lookup also uses previously collected binding variants by MSL hash.
    names = {sha + '.metallib' for sha in lib_states}
    variants = [(name, expected) for name, expected in known.items()
                if name not in names and Path(name).name == name and name.endswith('.metallib')]
    compiled = sorted(sha + '.metallib' for sha in made)
    with concurrent.futures.ThreadPoolExecutor(min(16, (os.cpu_count() or 4) * 2)) as pool:
        records.update(zip(compiled, pool.map(new_library, compiled)))
        records.update((name, entry) for (name, _), entry in
                       zip(variants, pool.map(lambda item: check_library(*item), variants)) if entry)
    files = {name: entry[-1] for name, entry in sorted(records.items())}
    report = dict(schema=1, compiler=manifest_identity or identity, complete=not failed, subset=bool(a.only), sources=source_hashes, files=files,
                  parser_depths={k: v for k, v in parser_depths.items() if k in files},
                  preparation_sha256=digest(Path(__file__).resolve()))
    partial = manifest.with_suffix('.partial')
    partial.write_text(json.dumps(report, indent=2) + '\n')
    partial.replace(manifest)
    if records != lib_record:
        write_json_atomic(verification, dict(schema=1, files=records))
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
