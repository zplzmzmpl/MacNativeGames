#include "runtime.h"
#include "../third_party/d2r_gfx/gfx/nvn/nvn_mtl.h"
#include <stdio.h>
#include <string.h>

static const struct {
    const char *name;
    int (*run)(void);
    const char *scope;
} gpu_probes[] = {
    {"probe-gpu-draw-barriers", mtl_probe_draw_barriers,
     "game draw ordering: independent passes overlap; recorded NVN dependencies and shader writes in "
     "both directions; compute/copy/helper boundaries preserve GPU pixels and buffer contents"},
    {"probe-gpu-arena-trim", mtl_probe_arena_trim,
     "idle argument blocks released after the idle window and out of residency; the reused block stays"},
    {"probe-gpu-stor-alias", mtl_probe_stor_alias,
     "layouts at one pool address share one placement heap; per-layout GPU clear readback; format and "
     "size boundaries; heap residency and release"},
    {"probe-gpu-memory-demand", mtl_probe_memory_demand,
     "issued address ownership and virtual remap; immutable first-use descriptor inputs, GPU-produced "
     "handles, unknown consumer fallback and upload-only residency"},
    {"probe-gpu-sured", mtl_probe_sured,
     "Ampere surface reduction: native image atomics, concurrent lanes, integer operations, byte/pixel "
     "addressing and ignored out-of-bounds coordinates"},
    {"probe-gpu-mesh-batch", mtl_probe_mesh_batch,
     "immutable GPU count/firstTask snapshots, future-draw batching, tracked CPU/GPU writers and "
     "native mesh ownership"},
    {"probe-gpu-mesh", mtl_probe_mesh,
     "native mesh/fragment linkage, existing primitive varyings and zero-initialized missing "
     "float/integer outputs, production Metal 4 FIFO pixel readback"},
    {"probe-gpu-f2ip", mtl_probe_f2ip,
     "Ampere F2IP: GPU conversion and packing, ties, saturation, infinities, NaN, source/destination "
     "aliasing, register and constant sources"},
    {"probe-gpu-writeback", mtl_probe_writeback,
     "terrain snapshots, pool lifetime, and finalized texture recreation from the newest GPU rendering "
     "with CPU overwrite protection"},
    {"probe-gpu-sampler-border", mtl_probe_sampler_border,
     "production VS/FS sampler border colour switching, mixed addressing and GPU readback"},
    {"probe-gpu-pool-retire", mtl_probe_pool_retire,
     "removed pool wrappers release before outer autorelease drain; seven scope controls and 64 GPU "
     "readback/retirement cycles"},
    {"probe-gpu-tex-slots", mtl_probe_tex_slots,
     "production texture/sampler slot cache: uniform-only changes, program switches, changed handles "
     "and descriptors, resource replacement, 2D-to-array views, typed buffers, unbound slots, "
     "passes/submissions and shadow comparisons"},
    {"probe-gpu-arg-epoch", mtl_probe_arg_epoch,
     "argument epoch reuse across programs; UBO/storage/registry/serial/pass/submission invalidation; "
     "snapshot retirement and shadow validation"},
    {"probe-gpu-anomaly", mtl_probe_anomaly,
     "same-queue GPU readback detects known flash, captures adjacent frames, respects runtime toggles "
     "and ignores nonconsecutive frames"},
    {"probe-gpu-vertex-streams", mtl_probe_vertex_streams,
     "active vertex streams match production descriptors: unused poison bindings, remapped streams, "
     "zero-input fallback, GPU pixel equivalence"},
    {"probe-gpu-vin", mtl_probe_vertex_input_types,
     "vertex inputs read the bits of the bound format whatever type the MSL declares: integer formats "
     "on float inputs, a float format on an integer input, sign extension"},
    {"probe-gpu-fout", mtl_probe_fragment_output_types,
     "colour outputs reach their render targets as the bits the code wrote whatever type the MSL "
     "declares: a float output on RGBA8_UI, a uint output on RGBA8_UNORM"},
    {"probe-gpu-pipeline-archive", mtl_probe_pipeline_archive,
     "delayed startup cleanup preserves live overlapping batches and unrelated/shared folders, a "
     "shared folder made during a batch is kept; pipelines built on 4 threads go into per-thread "
     "archive files, a key added twice is written once, the build folders Metal makes in the binary's "
     "own cache folder are removed and none is made in the shared one, a later start reads the files "
     "back, drops what a cut-short write left and takes every pipeline from its file without "
     "compiling; the same files brought by the app for this GPU (pipelines-<arch>-* in the seed) serve "
     "a start without its own, are dropped once Metal misses more of them than it finds, and are "
     "ignored when stamped for another GPU; the folder's identity is written only under its lock, "
     "otherwise the archive stays off"},
    {"probe-gpu-layer-merge", mtl_probe_layer_merge,
     "layered passes over cube / array layers: face chains, clears and lower layers ending the pass, "
     "partial clear opening it, draws without a layer output, untouched layers preserved"},
    {"probe-gpu-cube-merge", mtl_probe_cube_merge,
     "cube-face pass grouping: ordered draws, mip levels, scissored updates and pixel readback"},
    {"probe-gpu-texture-retire", mtl_probe_texture_retire,
     "descriptor/type views of re-uploaded textures retire after GPU completion; live views and type "
     "changes preserve pixels; finalized CPU-upload wrappers recycle after fences with complete pixel "
     "replacement"},
    {"probe-gpu-texels-region", mtl_probe_texels_region,
     "production texel GPU region read/write, pitch guards, packed/block formats, mip/layer/volume, "
     "overlap fallback and CPU/Metal mirror visibility"},
    {"probe-gpu-linear-rt", mtl_probe_linear_rt_upload,
     "CPU-loaded linear-render-target height textures: cold upload, CPU texel update, GPU rendering "
     "retained across dirty pool writes"},
    {"probe-gpu-storage-view", mtl_probe_storage_view,
     "shared GPU texture content survives format/usage upgrades discovered inside active passes, "
     "across all mips and layers"},
    {"probe-gpu-compressed-alias", mtl_probe_compressed_alias,
     "compressible storage changing format keeps the earlier format's content for its readers; "
     "same-format content persists; non-compressible storage still aliases"},
    {"probe-gpu-upload-batch", mtl_probe_upload_batch,
     "bounded texture-upload staging, retirement before game submit, cross-batch payload ordering"},
    {"probe-gpu-ds-clear", mtl_probe_ds_clear,
     "scissored depth/stencil clears, partial stencil masks, preserved colors and untouched pixels "
     "across passes"},
    {"probe-gpu-ub-rename", mtl_probe_ub_rename,
     "renamed inline uniform updates: old/new/newest reads in one submission, copy ordering, final "
     "memory, argument buffers dirtied"},
    {"probe-gpu-ubo-snapshot", mtl_probe_ubo_snapshot,
     "uniform contents as of the submit call: CPU rewrites during the replay unseen by draws and "
     "pointer reads, close ranges merged, a GPU copy within the submission seen, a range the previous "
     "submission's storage write still produces not copied; copies past the 1 MiB cap disjoint; "
     "translation thread: bytes captured at the submit call used by the later replay, ranges an "
     "earlier submission writes after the capture read on the GPU timeline; pending CPU references "
     "survive prior GPU completion and arena churn; snapshot index collisions and list rebuilds "
     "preserve captured GPU bytes"},
    {"probe-gpu-drv-c0", mtl_probe_drv_c0,
     "driver c0/c2 production cache: direct and GPU-produced indirect dispatch counts, immutable "
     "per-dispatch grids in both SDK layouts, changed storage/uniform/texture/sampler bindings, vertex "
     "point limit, identical-bank reuse and submission epoch; load-time scan"},
    {"probe-gpu-copy-alias", mtl_probe_copy_alias,
     "production buffer copies and fills through two no-copy buffers over one allocation and a virtual "
     "pool's view, 256 dependent steps over 64 KiB across encoder boundaries, match a CPU replay byte "
     "for byte"},
    {"probe-gpu-dispatch-chain", mtl_probe_dispatch_chain,
     "back-to-back dispatches through the production dispatch share one compute encoder (31 of 32) and "
     "stay ordered: 16 alternating rounds of two dependent kernels over 2^20 elements"},
    {"probe-gpu-srgb-view", mtl_probe_srgb_view,
     "linear/sRGB render and texture-clear views preserve alpha and mip/layer selection"},
    {"probe-gpu-depth-output", mtl_probe_depth_output,
     "fragment color preserved without a depth attachment; original fragment depth retained with one"},
    {"probe-gpu-widen", mtl_probe_widen,
     "GPU widening of 8-bit indices at 24 count/offset combinations incl. restart 0xFF"},
    {"probe-gpu-midclear", mtl_probe_midclear,
     "masked, scissored color clears inside a render pass with two color targets and depth"},
    {"probe-gpu-winding", mtl_probe_winding,
     "front-face winding and culling through the Metal 4 render path"},
    {"probe-gpu-tile", mtl_probe_tile,
     "tile-light quad draw replayed through the Metal 4 path"},
    {"probe-gpu-blockrt", mtl_probe_blockrt,
     "block texture <-> BC4 2D/2D mip/3D plane and BC3 copies, clear-rendered blocks into the "
     "compressed texture"},
};

int runtime_gpu_path_probe(const char *name) {
    for (size_t i = 0; i < sizeof gpu_probes / sizeof gpu_probes[0]; i++) {
        if (strcmp(name, gpu_probes[i].name) != 0) continue;
        int checked = gpu_probes[i].run();
        printf("{\"status\":\"pass\",\"probe\":\"%s\",\"checked\":%d,\"scope\":\"%s\"}\n",
               name, checked, gpu_probes[i].scope);
        fflush(stdout);
        return 1;
    }
    return 0;
}
