"""OoT on macOS lets Metal validate archives after an OS update. GPU and archive schema still gate reuse."""
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest

HEADER = Path(__file__).resolve().parents[1] / 'games/totk/third_party/d2r_gfx/gfx/nvn/totk_pipeline_archive.h'


def function(source, name):
    """The text of `static ... name(...) { ... }` (braces balanced)."""
    m = re.search(r'^static [^\n]*\b' + name + r'\(', source, re.M)
    if not m:
        raise AssertionError(f'{name} not found in {HEADER.name}')
    depth, i = 0, source.index('{', m.start())
    for j in range(i, len(source)):
        depth += {'{': 1, '}': -1}.get(source[j], 0)
        if depth == 0:
            return source[m.start():j + 1]
    raise AssertionError(f'{name}: unbalanced braces')


PROGRAM = r'''#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <pthread.h>
#include <sys/file.h>
#define PAR_SCHEMA 6
#define DMSH_CHAIN "chain-new"
#define MLOG(...) ((void)0)
#if defined(GAME_OOT) && !TARGET_OS_IPHONE
#define OTHER_OS YES
#else
#define OTHER_OS NO
#endif
@interface FakeDevice : NSObject
@property(copy) NSString *name;
@end
@implementation FakeDevice
- (id)architecture { return self; }
@end
static BOOL g_par_os_changed;
static NSMutableSet *g_par_have, *g_par_pre;
static NSMutableDictionary *g_par_where, *g_par_bundle_fallback;
static pthread_mutex_t g_par_mu = PTHREAD_MUTEX_INITIALIZER;
static NSString *g_par_pre_base, *root;
static NSString *exe_rel(const char *folder) { return [root stringByAppendingPathComponent:@(folder)]; }
static BOOL par_pub_wipe(NSString *dir, NSString *lock) { return NO; }
static int par_pub_lock(NSString *lock, int op) { return 1; }
static void par_pub_unlock(int fd) {}
%s
%s
%s
%s
%s
%s
int main(int argc, char **argv) { @autoreleasepool {
    FakeDevice *d = [FakeDevice new]; d.name = @"Apple M4";
    NSDictionary *want = par_identity((id<MTLDevice>)d);
    NSString *os = want[@"os"];
    if (want[@"chain"]) { puts("FAIL identity names the chain"); return 1; }
    struct { const char *what; NSDictionary *stamp; BOOL same; } cases[] = {
        {"old stamp, other chain", @{@"chain": @"chain-old", @"gpu": @"Apple M4", @"os": os, @"schema": @6}, YES},
        {"stamp without chain", @{@"gpu": @"Apple M4", @"os": os, @"schema": @6}, YES},
        {"other GPU", @{@"chain": @"chain-new", @"gpu": @"Apple M3", @"os": os, @"schema": @6}, NO},
        {"other OS build", @{@"gpu": @"Apple M4", @"os": [os stringByAppendingString:@" other build"], @"schema": @6}, OTHER_OS},
        {"other OS version", @{@"gpu": @"Apple M4", @"os": @"Version 1 (Build test)", @"schema": @6}, OTHER_OS},
        {"other GPU and OS", @{@"gpu": @"Apple M3", @"os": @"Version 1", @"schema": @6}, NO},
        {"other schema and OS", @{@"gpu": @"Apple M4", @"os": @"Version 1", @"schema": @5}, NO},
        {"unknown OS", @{@"gpu": @"Apple M4", @"os": @"?", @"schema": @6}, NO},
        {"non-text OS", @{@"gpu": @"Apple M4", @"os": @27, @"schema": @6}, NO},
        {"missing OS", @{@"gpu": @"Apple M4", @"schema": @6}, NO},
        {"other archive format", @{@"gpu": @"Apple M4", @"os": os, @"schema": @5}, NO},
        {"stamp missing the GPU", @{@"os": os, @"schema": @6}, NO},
    };
    for (size_t i = 0; i < sizeof cases / sizeof *cases; i++)
        if (par_same_identity(cases[i].stamp, want) != cases[i].same) { printf("FAIL %%s\n", cases[i].what); return 1; }
    if (par_same_identity(nil, want) || par_same_identity((NSDictionary *)@"x", want)) { puts("FAIL no stamp"); return 1; }
    if (OTHER_OS) {
        root = @(argv[1]);
        NSString *identity = [root stringByAppendingPathComponent:@"identity.json"];
        NSDictionary *previous = @{@"gpu": @"Apple M4", @"os": @"previous system", @"schema": @6};
        NSData *old = [NSJSONSerialization dataWithJSONObject:previous options:0 error:nil];
        [old writeToFile:identity atomically:YES];
        for (int attempt = 0; attempt < 2; attempt++) {
            g_par_os_changed = NO;
            if (!par_prepare_identity((id<MTLDevice>)d, root, @"fake.lock", "probe") ||
                !g_par_os_changed || ![old isEqual:[NSData dataWithContentsOfFile:identity]]) return 2;
        }
        NSString *packaged = exe_rel("pipelines");
        [NSFileManager.defaultManager createDirectoryAtPath:packaged withIntermediateDirectories:YES attributes:nil error:nil];
        NSString *base = [packaged stringByAppendingPathComponent:@"pipelines-Apple M4"];
        [@"key\tsame-batch\n" writeToFile:[base stringByAppendingString:@".tsv"]
                              atomically:YES encoding:NSUTF8StringEncoding error:nil];
        for (NSString *build in @[@"previous system", os]) {
            NSDictionary *package = @{@"schema": @6, @"chain": @DMSH_CHAIN, @"arch": @"Apple M4", @"os": build};
            [[NSJSONSerialization dataWithJSONObject:package options:0 error:nil]
                writeToFile:[base stringByAppendingString:@".json"] atomically:YES];
            g_par_have = [NSMutableSet setWithArray:@[@"key", @"device-only"]];
            g_par_where = [@{@"key": @"same-batch", @"device-only": @"same-batch"} mutableCopy];
            BOOL sameBuild = [build isEqual:os];
            if (par_load_prebuilt((id<MTLDevice>)d) || ![g_par_where[@"key"] isEqual:@"same-batch"] ||
                par_retry_bundled(@"key") || [g_par_pre containsObject:g_par_where[@"device-only"]]) return 3;
            [g_par_where removeObjectForKey:@"key"];
            if (par_retry_bundled(@"key") != sameBuild || par_retry_bundled(@"key")) return 4;
            if (sameBuild && ![par_pre_file(g_par_where[@"key"])
                isEqual:[base stringByAppendingString:@"-same-batch.metalarchive"]]) return 5;
        }
    }
    puts("OK"); return 0;
} }
'''

OPEN_FAILURE = r'''#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <arpa/inet.h>
#include <libkern/OSByteOrder.h>
#include <mach-o/fat.h>
#include <sys/stat.h>
static int maps;
static int opens;
static void arch_map_begin(void) { maps++; }
static void arch_map_end(void) { maps--; }
@interface RejectingDevice : NSObject
@end
@implementation RejectingDevice
- (id<MTL4Archive>)newArchiveWithURL:(NSURL *)url error:(NSError **)error {
    opens++;
    if ([url.lastPathComponent isEqualToString:@"throw.mtl4a"])
        [NSException raise:NSInvalidArgumentException format:@"bad archive"];
    *error = [NSError errorWithDomain:@"archive.test" code:1
                           userInfo:@{NSLocalizedDescriptionKey: @"unreadable archive"}];
    return nil;
}
@end
%s
%s
int main(int argc, char **argv) { @autoreleasepool {
    id<MTLDevice> device = (id<MTLDevice>)[RejectingDevice new];
    NSString *folder = @(argv[1]);
    NSString *reason = nil;
    if (par4_read_file(device, [folder stringByAppendingPathComponent:@"throw.mtl4a"], &reason) || maps ||
        ![reason isEqualToString:@"bad archive"]) return 1;
    if (par4_read_file(device, [folder stringByAppendingPathComponent:@"error.mtl4a"], &reason) || maps ||
        ![reason isEqualToString:@"unreadable archive"]) return 2;
    for (NSString *bad in @[@"text.mtl4a", @"partial.mtl4a", @"partial64.mtl4a", @"bad-offset64.mtl4a"]) {
        if (par4_read_file(device, [folder stringByAppendingPathComponent:bad], &reason) || maps ||
            ![reason isEqualToString:@"invalid or incomplete Metal archive"]) return 3;
    }
    if (opens != 2) return 4;
    puts("OK"); return 0;
} }
'''


class PipelineArchiveIdentity(unittest.TestCase):
    def run_probe(self, program, flags=(), fixtures=None):
        with tempfile.TemporaryDirectory() as folder:
            src, exe = Path(folder) / 'identity.m', Path(folder) / 'identity'
            src.write_text(program)
            for name, data in (fixtures or {}).items():
                (Path(folder) / name).write_bytes(data)
            built = subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-framework', 'Foundation', '-framework', 'Metal',
                                    *flags, str(src), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            ran = subprocess.run([str(exe), folder], capture_output=True, text=True)
            self.assertEqual((ran.returncode, ran.stdout.strip()), (0, 'OK'), ran.stdout + ran.stderr)

    def test_only_mac_oot_can_revalidate_across_os_builds(self):
        source = HEADER.read_text()
        funcs = ('par_identity', 'par_same_identity', 'par_prepare_identity', 'par_pre_file',
                 'par_load_prebuilt', 'par_retry_bundled')
        program = PROGRAM % tuple(function(source, name) for name in funcs)
        for flags in ([], ['-DGAME_OOT']):
            with self.subTest(flags=flags):
                self.run_probe(program, flags)

    def test_metal4_archive_exceptions_allow_a_compile_fallback(self):
        modern = HEADER.with_name('nvn_pso4.h').read_text()
        header = struct.pack('>7I', 0xcbfebabe, 1, 0, 0, 28, 16, 0)
        wide = struct.pack('>4I2Q2I', 0xcafebabf, 1, 0, 0, 40, 16, 0, 0)
        bad_offset = struct.pack('>4I2Q2I', 0xcafebabf, 1, 0, 0, 1 << 63, 16, 0, 0)
        fixtures = {'throw.mtl4a': header + bytes(16), 'error.mtl4a': wide + bytes(16),
                    'partial.mtl4a': header + bytes(8), 'text.mtl4a': b'invalid archive' * 8,
                    'partial64.mtl4a': wide[:32], 'bad-offset64.mtl4a': bad_offset + bytes(16)}
        self.run_probe(OPEN_FAILURE % (function(modern, 'par4_container_ok'), function(modern, 'par4_read_file')),
                       fixtures=fixtures)

    def test_both_archive_formats_gate_reuse_with_the_same_check(self):
        old = HEADER.read_text()
        modern = HEADER.with_name('nvn_pso4.h').read_text()
        self.assertIn('par_same_identity(stamp, want)', function(old, 'par_prepare_identity'))
        self.assertIn('return par_prepare_identity(', function(old, 'par_open_identity'))
        self.assertIn('return par_prepare_identity(', function(modern, 'par4_open_identity'))


if __name__ == '__main__':
    unittest.main()
