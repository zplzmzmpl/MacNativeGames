#!/usr/bin/env python3
"""A draw that writes depth or stencil and samples its pass's depth attachment through a texture slot must read the depth
stored when the draw starts (the console's behaviour). On Apple's GPUs the attachment sampled in the pass that writes it
reads blocks of undefined content (2026-11-10, Ocarina of Time: the seed bed's blended rim, white blocks around the bed).
Consecutive depth-writing readers can reuse the copy until the guest orders another depth read."""
import os
from pathlib import Path
import subprocess
import tempfile

nvn = Path(__file__).resolve().parents[1] / "third_party/d2r_gfx/gfx/nvn"
src = (nvn / "nvn_mtl.m").read_text()
draw = src[src.index("    int ds_reads_att ="):src.index("    id<MTLFunction> fb_fn = att_n")]
assert "has_ser(att_rs, att_n, R.rt.depth->serial)" in draw
assert "if (ds_reads_att && dsnap_draw_writes(skip_ro))" in draw
assert "g_enc && g_dsnap_ser == depth->serial" in draw
assert "else if (dsnap_prepare(depth))" in draw
assert "if (att_rs[i] != ds_tex->serial)" in draw
assert draw.index("dsnap_clear();", draw.index("if (skip_ro && S.ds.st)")) < draw.index("csnap_draw(")
prep = src[src.index("static int dsnap_prepare"):src.index("static int att_store_on")]
assert prep.index("rp_flush();") < prep.index("enc_b_copy_texture("), "the pass must end (its depth stored) before the copy"
assert "args_dirty_all();" in prep, "argument tables encoded with the attachment must be encoded again with the copy"
for signature in ("static void rp_end_from(const char *rp_file", "static void oot_bar_native(uint32_t bits)",
                  "static void clear_ds_quad(const p_clear_ds *c)"):
    body = src[src.index(signature):].split("\n}", 1)[0]
    assert "dsnap_clear();" in body, signature + " leaves a stale snapshot active"
assert "g_sd[i].wrote && (!att_n || (ds_tex && g_sd[i].ser == ds_tex->serial))" in src
for fn in ("tex_fast(int tid)", "tex_fast_rid(int tid, void **out)"):
    body = src[src.index("static inline __attribute__((always_inline)) " + ("void *" if "rid" not in fn else "uint64_t ") + fn):][:400]
    assert "dsnap_hit(tid)" in body, fn + " does not resolve the attachment to the copy"

rule_start = src.index("static int dsnap_draw_writes(")
rule = src[rule_start:src.index("static void dsnap_clear(", rule_start)]
probe = r"""
#include <assert.h>
#include "nvn.h"
static struct {
    struct { int dw, st, fail_f, zfail_f, zpass_f, fail_b, zfail_b, zpass_b; } ds;
    unsigned st_wmask[2];
} S;
""" + rule + r"""
int main(void) {
    S.ds.dw = 1;
    assert(dsnap_draw_writes(1));
    S.ds.dw = 0;
    assert(!dsnap_draw_writes(0));
    S.ds.st = 1;
    S.st_wmask[0] = S.st_wmask[1] = 0xff;
    int *ops[] = {&S.ds.fail_f, &S.ds.zfail_f, &S.ds.zpass_f, &S.ds.fail_b, &S.ds.zfail_b, &S.ds.zpass_b};
    for (unsigned i = 0; i < 6; i++) *ops[i] = NVN_STENCIL_OP_KEEP;
    assert(!dsnap_draw_writes(1));
    assert(dsnap_draw_writes(0));
    for (unsigned i = 0; i < 6; i++) {
        *ops[i] = NVN_STENCIL_OP_REPLACE;
        assert(dsnap_draw_writes(1));
        *ops[i] = NVN_STENCIL_OP_KEEP;
    }
    S.ds.zpass_b = NVN_STENCIL_OP_REPLACE;
    S.st_wmask[0] = S.st_wmask[1] = 0;
    assert(!dsnap_draw_writes(1));
    assert(dsnap_draw_writes(0));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = Path(tmp) / "depth-snapshot-rule"
    subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                    "-I", str(nvn / "include"), "-x", "c", "-", "-o", str(binary)],
                   input=probe, text=True, check=True)
    subprocess.run([binary], check=True)
print("PASSED")
