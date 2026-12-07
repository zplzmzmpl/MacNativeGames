#ifdef GAME_OOT
static void wb_probe_render_tile(const tex_t *tile, id<MTLTexture> target, MTLClearColor color) {
    mtl_sub_begin();
    op_hdr end = {OP_END, 8};
    mtl_exec((const uint8_t *)&end);
    MTL4RenderPassDescriptor *pass = [MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = color;
    pass.renderTargetWidth = pass.renderTargetHeight = tile->d.width;
    enc_r_end(enc_r_begin(pass));
    wb_note(tile);
    mtl_sub_commit();
}

static int wb_probe_recreated_terrain(void) {
    tex_t tile = {.serial = 0xffffff80, .d = {.target = 1, .format = NVN_FORMAT_RG8, .flags = NVN_TEXTURE_FLAGS_MINIMAL_LAYOUT, .width = 260, .height = 260,
        .depth = 1, .levels = 9, .swizzle_r = 2, .swizzle_g = 3, .swizzle_b = 4, .swizzle_a = 5}};
    nvn_tex_layout(&tile.d, &tile.L);
    size_t page = (size_t)getpagesize(), span = (tile.L.size + page) & ~(page - 1);
    if (tile.L.size > WB_SNAP_MAX || !(tile.L.size % page)) MDIE("terrain recreation probe needs a snapshot and a shared boundary page");
    uint8_t *memory = mmap(NULL, span, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (memory == MAP_FAILED) MDIE("terrain recreation probe mmap");
    pool_t pool = {.mem = memory, .size = span, .flags = NVN_MEMORY_POOL_FLAGS_CPU_CACHED};
    tile.mem = memory;
    tile.pool = &pool;
    mtl_pool_add(memory, span);
    nvn_dirty_add_range(memory, span);
    mtl_reg_tex(1, &tile, NULL);

    id<MTLTexture> latest = nil;
    uint64_t before = nvn_dirty_now();
    uint64_t frame = atomic_load(&g_cur_frame);
    for (unsigned i = 0; i < 2; i++) {
        tex_t render = tile;
        render.serial += i;
        MTLTextureDescriptor *desc = tex_desc(&render, 1);
        desc.usage |= MTLTextureUsageRenderTarget;
        latest = [g_dev newTextureWithDescriptor:desc];
        if (!latest) MDIE("terrain recreation probe texture");
        res_add(latest);
        serial_put(render.serial, latest);
        atomic_store(&g_cur_frame, frame + 2 * i);
        wb_probe_render_tile(&render, latest, MTLClearColorMake(i ? 1 : 0, i ? 0 : 1, 0, 1));
    }
    mtl_finish();
    mtl_wb_fence_done();
    if (g_wb.n != 2 || memory[0] || memory[1]) MDIE("terrain write-back published a superseded rendering");
    atomic_store(&g_cur_frame, frame);
    if (nvn_dirty_now() != before) MDIE("terrain recreation probe needs two renders at the same CPU stamp");
    mtl_tex_release(&tile);
    if (!serial_is_dead(tile.serial)) MDIE("terrain recreation probe dropped the texture slot");

    uint64_t from = 0;
    tex_t mismatch = tile;
    mismatch.d.swizzle_r = 3;
    if (wb_pending_render(&mismatch, &from)) MDIE("terrain recreation ignored a different swizzle");

    dm_guest_write_prepare(memory + tile.L.size, 1);
    memory[tile.L.size] = 23;  // a nearby write marks the page dirty, but leaves the tile itself unchanged
    id<MTLBuffer> pixel = probe_buf(256);
    mtl_sub_begin();
    id<MTLTexture> adopted = (__bridge id<MTLTexture>)tex_mtl_p(&tile);
    NvPkg *wrapper = serial_get(tile.serial);
    if (adopted != latest || !wrapper->owned || memory[0] != 0) MDIE("terrain recreation missed the newest pending GPU render");
    enc_b_copy_texture_buffer(blit(), adopted, 0, 0, MTLOriginMake(0, 0, 0), MTLSizeMake(1, 1, 1), pixel, 0, 256, 256);
    mtl_sub_commit();
    mtl_finish();
    const uint8_t *value = pixel.contents;
    if (value[0] != 255 || value[1] != 0) MDIE("terrain recreation read stale pixels");

    serial_del(tile.serial);
    dm_guest_write_prepare(memory, 1);
    memory[0] = 42;
    if (wb_pending_render(&tile, &from)) MDIE("terrain recreation discarded a newer CPU write");
    if (g_wb.n != 2) MDIE("terrain recreation consumed the pending write-back records");
    memory[0] = 0;
    mtl_wb_storage_reused(memory, tile.L.size);
    if (g_wb.n || memory[0] != 255 || memory[1] != 0) MDIE("terrain recreation wrote the older render back to memory");

    tex_t rerender = tile;
    rerender.serial++;
    dm_guest_write_prepare(memory, tile.L.size);
    memset(memory, 0, tile.L.size);
    wb_probe_render_tile(&rerender, latest, MTLClearColorMake(0, 1, 0, 1));
    mtl_finish();
    atomic_store(&g_cur_frame, frame + 1);
    mtl_wb_fence_done();
    if (g_wb.n != 1 || memory[1]) MDIE("terrain target written back before two quiet frames");
    wb_probe_render_tile(&rerender, latest, MTLClearColorMake(0, 1, 0, 1));
    mtl_finish();
    atomic_store(&g_cur_frame, frame + 2);
    mtl_wb_fence_done();
    if (g_wb.n != 1 || memory[1]) MDIE("terrain rerender did not reset the quiet window");
    atomic_store(&g_cur_frame, frame + 3);
    mtl_wb_fence_done();
    if (g_wb.n || memory[1] != 255) MDIE("quiet terrain target did not reach guest memory");
    wb_probe_render_tile(&rerender, latest, MTLClearColorMake(1, 0, 0, 1));
    mtl_finish();
    dm_guest_write_prepare(memory, 1);
    memory[0] = 42;
    atomic_store(&g_cur_frame, frame + 5);
    mtl_wb_fence_done();
    if (g_wb.n || memory[0] != 42 || memory[1] != 255) MDIE("quiet terrain write-back lost a CPU update");
    atomic_store(&g_cur_frame, frame);
    mtl_reg_tex(1, NULL, NULL);
    serial_del(tile.serial + 1);
    nvn_dirty_remove_range(memory);
    mtl_pool_del(memory);
    res_remove(pixel);
    mtl_finish();
    munmap(memory, span);
    return 13;
}
#endif

/* Production write-back regression: fake-shared pages must not discard a terrain normal map; the CPU's own changes
   must still win. BotW additionally exercises the tiny-target completion path on real GPU clears, without an invalidate,
   and the grass masks that land on completion once learned.
   No game data. Included after the production helpers, as the sampler-border and texel-region probes are. */
int mtl_probe_writeback(void) {
    int checked = 0;
    wb_ent *entry = calloc(1, sizeof *entry);
    uint8_t *memory = calloc(1, 512 * 1024);
    if (!entry || !memory) MDIE("writeback probe allocation");
    entry->t.mem = memory; entry->t.L.size = 214528;   // independently sized 260x260 RG8 mip chain
    wb_snap(entry);
    if (!entry->snap || entry->snap_n != entry->t.L.size) MDIE("terrain writeback probe: no exact snapshot");
    checked++;
    memory[entry->snap_n + 7] = 42;
    if (memcmp(entry->snap, memory, entry->snap_n)) MDIE("writeback probe: neighbour affected snapshot");
    checked++;
    memory[entry->snap_n - 1] = 23;
    if (!memcmp(entry->snap, memory, entry->snap_n)) MDIE("writeback probe: missed CPU write at end of texture");
    checked++;
    wb_snap(entry);
    if (memcmp(entry->snap, memory, entry->snap_n)) MDIE("writeback probe: repeated render kept an old snapshot");
    checked++;
    entry->t.L.size = WB_SNAP_MAX + 1;
    wb_snap(entry);
    if (entry->snap || entry->snap_n) MDIE("writeback probe: oversized target kept a snapshot");
    checked++;
    wb_ent_free(entry); free(memory);
    /* Exercise pool retirement itself: stale GPU renderings must not reach the next owner of its bytes. */
    if (g_wb.n) MDIE("writeback lifetime probe needs an empty table");
    mtl_init();
    size_t page = (size_t)getpagesize();
    uint8_t *backing = mmap(NULL, page * 3, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (backing == MAP_FAILED) MDIE("writeback lifetime probe mmap");
    uintptr_t lo = (uintptr_t)backing + page, hi = lo + page;
    mtl_pool_add((void *)lo, page);
    const uintptr_t starts[] = {lo - 16, lo + page / 2, hi - 16, lo - 32, hi, hi + 32};
    uint64_t keys[6];
    for (unsigned i = 0; i < 6; i++) {
        wb_ent *e = calloc(1, sizeof *e); if (!e) MDIE("writeback lifetime probe allocation");
        keys[i] = 0xfffffff0ull + i;
        e->t.serial = keys[i]; e->t.mem = (uint8_t *)starts[i]; e->t.L.size = 32;
        nvn_hm_put(&g_wb, &keys[i], e);
    }
    mtl_pool_del((void *)lo);
    if (g_wb.n != 3) MDIE("writeback lifetime probe: wrong survivors after pool retirement");
    for (unsigned i = 0; i < 6; i++) {
        if ((nvn_hm_get(&g_wb, &keys[i]) != NULL) != (i >= 3)) MDIE("writeback lifetime probe: overlap/boundary case %u", i);
        checked++;
    }
    mtl_pool_del((void *)lo);
    if (g_wb.n != 3) MDIE("writeback lifetime probe: repeated retirement changed neighbours");
    checked++;
    dm_gfx_set_flag("writeback", 0);
    if (g_wb.n) MDIE("writeback lifetime probe: disabling retained stale entries");
    checked++;
    dm_gfx_set_flag("writeback", 1);
    if (g_wb.n) MDIE("writeback lifetime probe: re-enabling restored stale entries");
    checked++;
    mtl_finish(); munmap(backing, page * 3);
#ifdef GAME_OOT
    checked += wb_probe_recreated_terrain();
#endif
#ifdef GAME_BOTW
    mtl_init();
    tex_t t = {.serial = 0xffffffa9, .d = {.width = 1, .height = 1, .depth = 1, .levels = 1,
        .target = 1, .format = NVN_FORMAT_RGBA32F, .flags = 0x40, .swizzle_r = 2, .swizzle_g = 3, .swizzle_b = 4, .swizzle_a = 5}};
    nvn_tex_layout(&t.d, &t.L);
    size_t bytes = (t.L.size + getpagesize() - 1) & ~((size_t)getpagesize() - 1);
    uint8_t *mem = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (mem == MAP_FAILED) MDIE("tiny writeback probe mmap");
    pool_t pool = {.mem = mem, .size = bytes, .flags = 0x24}; t.mem = mem; t.pool = &pool;
    mtl_pool_add(mem, bytes); nvn_dirty_add_range(mem, bytes);
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:1 height:1 mipmapped:NO];
    d.storageMode = MTLStorageModePrivate; d.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> target = [g_dev newTextureWithDescriptor:d]; if (!target) MDIE("tiny writeback probe texture"); res_add(target);
    for (int scenario = 0; scenario < 3; scenario++) {
        dm_guest_write_prepare(mem, bytes); memset(mem, 0, bytes);
        mtl_sub_begin(); op_hdr end = {OP_END, 8}; mtl_exec((const uint8_t *)&end);
        MTL4RenderPassDescriptor *rp = [MTL4RenderPassDescriptor new];
        rp.colorAttachments[0].texture = target; rp.colorAttachments[0].loadAction = MTLLoadActionClear;
        rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        rp.colorAttachments[0].clearColor = MTLClearColorMake(.25, .5, .75, 1);
        rp.renderTargetWidth = rp.renderTargetHeight = 1;
        id<MTLRenderCommandEncoder> en = enc_r_begin(rp); enc_r_end(en);
        botw_tiny_note(&t, (__bridge const void *)target);
        if (scenario == 1) { dm_guest_write_prepare(mem, bytes); ((float *)mem)[0] = .875f; }
        if (scenario == 2) botw_tiny_note(&t, (__bridge const void *)target);   // re-rendering the same serial is coalesced
        mtl_sub_commit(); mtl_finish();
        const float want[4] = {.25f, .5f, .75f, 1};
        for (int c = 0; c < 4; c++) {
            float expected = scenario == 1 ? (c == 0 ? .875f : 0) : want[c];
            if (((float *)mem)[c] != expected) MDIE("tiny writeback probe scenario %d channel %d: %g != %g", scenario, c, ((float *)mem)[c], expected);
            checked++;
        }
        for (size_t i = 16; i < bytes; i++) { if (mem[i]) MDIE("tiny writeback probe wrote padding"); checked++; }
    }
    res_remove(target); nvn_dirty_remove_range(mem); mtl_pool_del(mem); munmap(mem, bytes);

    /* Exercise the public flush entry with the two CPU-read grass-mask layouts. A tiny requested range must make
       its rendered texture coherent; empty/unrelated ranges must not, and a later CPU write must still win. */
    extern void *nvn_slot_fn(const char *name);
    void (*flush)(const NVNmemoryPool *, ptrdiff_t, size_t) = nvn_slot_fn("nvnMemoryPoolFlushMappedRange");
    for (int layout = 0; layout < 2; layout++) {
        unsigned side = layout ? 512 : 256, bpp = layout ? 4 : 2;
        tex_t mask = {.serial = 0xffffffaa + layout, .d = {.width = side, .height = side, .depth = 1, .levels = 1,
            .target = 1, .format = layout ? NVN_FORMAT_RGBA8 : NVN_FORMAT_RG8, .flags = 0x40,
            .swizzle_r = 2, .swizzle_g = 3, .swizzle_b = 4, .swizzle_a = 5}};
        nvn_tex_layout(&mask.d, &mask.L);
        size_t span = (mask.L.size + getpagesize() * 2 - 1) & ~((size_t)getpagesize() - 1);
        uint8_t *backing = mmap(NULL, span, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
        if (backing == MAP_FAILED) MDIE("mapped flush probe mmap");
        pool_t cached = {.magic = MAGIC('P','O','O','L'), .mem = backing, .size = span, .flags = 0x24};
        mask.mem = backing; mask.pool = &cached;
        mtl_pool_add(backing, span); nvn_dirty_add_range(backing, span);
        MTLTextureDescriptor *md = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:layout ? MTLPixelFormatRGBA8Unorm : MTLPixelFormatRG8Unorm width:side height:side mipmapped:NO];
        md.storageMode = MTLStorageModePrivate; md.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
        id<MTLTexture> rendered = [g_dev newTextureWithDescriptor:md];
        if (!rendered) MDIE("mapped flush probe texture");
        res_add(rendered); serial_put(mask.serial, rendered);
        for (int scenario = 0; scenario < 3; scenario++) {
            dm_guest_write_prepare(backing, span); memset(backing, 0, span);
            mtl_sub_begin(); op_hdr end = {OP_END, 8}; mtl_exec((const uint8_t *)&end);
            MTL4RenderPassDescriptor *rp = [MTL4RenderPassDescriptor new];
            rp.colorAttachments[0].texture = rendered; rp.colorAttachments[0].loadAction = MTLLoadActionClear;
            rp.colorAttachments[0].storeAction = MTLStoreActionStore;
            rp.colorAttachments[0].clearColor = MTLClearColorMake(.25, 1, .75, 1);
            rp.renderTargetWidth = rp.renderTargetHeight = side;
            id<MTLRenderCommandEncoder> en = enc_r_begin(rp); enc_r_end(en);
            wb_note(&mask); mtl_sub_commit();
            if (scenario == 1) { dm_guest_write_prepare(backing, span); backing[mask.L.size - 1] = 77; }
            if (scenario == 2) {
                flush((const NVNmemoryPool *)&cached, 1, 0);
                flush((const NVNmemoryPool *)&cached, mask.L.size + 8, 2);
                if (backing[1]) MDIE("mapped flush probe wrote back an empty/unrelated range");
                checked++;
            }
            flush((const NVNmemoryPool *)&cached, 1, 2);
            for (size_t i = 0; i < (size_t)side * side; i++) {
                uint8_t want = scenario == 1 ? 0 : 255;
                if (scenario == 1 && i * bpp + 1 == mask.L.size - 1) want = 77;
                if (backing[i * bpp + 1] != want) MDIE("mapped flush probe layout %d scenario %d pixel %zu: %u != %u", layout, scenario, i, backing[i * bpp + 1], want);
                checked++;
            }
            if (scenario == 1 && backing[mask.L.size - 1] != 77) MDIE("mapped flush probe lost a later CPU write");
        }
        if (!layout) {   /* a rendering is written back only into a live pool that holds all of it (wb_target_lock, #764) */
            nvn_dirty_remove_range(backing); mtl_pool_del(backing);
            mtl_pool_add(backing, mask.L.size / 2); nvn_dirty_add_range(backing, span);
            dm_guest_write_prepare(backing, span); memset(backing, 0, span);
            mtl_sub_begin(); op_hdr end = {OP_END, 8}; mtl_exec((const uint8_t *)&end);
            MTL4RenderPassDescriptor *rp = [MTL4RenderPassDescriptor new];
            rp.colorAttachments[0].texture = rendered; rp.colorAttachments[0].loadAction = MTLLoadActionClear;
            rp.colorAttachments[0].storeAction = MTLStoreActionStore;
            rp.colorAttachments[0].clearColor = MTLClearColorMake(.25, 1, .75, 1);
            rp.renderTargetWidth = rp.renderTargetHeight = side;
            id<MTLRenderCommandEncoder> en = enc_r_begin(rp); enc_r_end(en);
            wb_note(&mask); mtl_sub_commit();
            flush((const NVNmemoryPool *)&cached, 1, 2);
            for (size_t i = 0; i < mask.L.size; i++) if (backing[i]) MDIE("mapped flush probe wrote back a texture that runs past its pool (byte %zu)", i);
            checked++;
        }
        if (layout) {   /* Grass masks landing on completion (botw_late_*): once learned, the flush frees the record without waiting and
                           the submission's completion writes the rendering. As in the game, the mask starts 4 KiB into a page, so its
                           first and last pages hold neighbour bytes the CPU writes; only its own bytes count there. */
            size_t off = 4096; uint8_t *lm = backing + off; size_t pg = (size_t)getpagesize();
            mask.mem = lm;
            for (int k = 0; k < LATE_LEARN; k++) late_count(mask.serial);
            if (late_ring(mask.serial) < 0) MDIE("late write-back probe: the mask was not learned");
            checked++;
            for (int scenario = 0; scenario < 4; scenario++) {   /* 0 plain, 1 neighbours on the edge pages written, 2 an own byte on an edge page, 3 an own byte on a full page */
                dm_guest_write_prepare(backing, span); memset(backing, 0, span);
                mtl_sub_begin(); op_hdr end = {OP_END, 8}; mtl_exec((const uint8_t *)&end);
                MTL4RenderPassDescriptor *rp = [MTL4RenderPassDescriptor new];
                rp.colorAttachments[0].texture = rendered; rp.colorAttachments[0].loadAction = MTLLoadActionClear;
                rp.colorAttachments[0].storeAction = MTLStoreActionStore;
                rp.colorAttachments[0].clearColor = MTLClearColorMake(.25, 1, .75, 1);
                rp.renderTargetWidth = rp.renderTargetHeight = side;
                id<MTL4RenderCommandEncoder> en = enc_r_begin(rp); enc_r_end(en);
                wb_note(&mask);   /* the CPU writes below come after the rendering and before its submission can complete */
                size_t own = scenario == 2 ? 1 : scenario == 3 ? pg * 4 + 1 : 0;
                if (scenario == 1) { dm_guest_write_prepare(backing, 1); backing[0] = 11; dm_guest_write_prepare(lm + mask.L.size + 5, 1); lm[mask.L.size + 5] = 12; }
                if (own) { dm_guest_write_prepare(lm + own, 1); lm[own] = 77; }
                mtl_sub_commit();
                uint64_t freed = atomic_load(&g_late_freed);
                flush((const NVNmemoryPool *)&cached, off + 1, 2);
                if (atomic_load(&g_late_freed) != freed + 1) MDIE("late write-back probe scenario %d: the flush did not hand the rendering to its completion", scenario);
                mtl_finish();   /* the commit blocks have run */
                for (size_t i = 0; i < (size_t)side * side; i++) {
                    uint8_t want = own ? (i * bpp + 1 == own ? 77 : 0) : 255;
                    if (lm[i * bpp + 1] != want) MDIE("late write-back probe scenario %d pixel %zu: %u != %u", scenario, i, lm[i * bpp + 1], want);
                    checked++;
                }
                if (own && lm[own] != 77) MDIE("late write-back probe scenario %d lost the CPU's own write", scenario);
                if (scenario == 1 && (backing[0] != 11 || lm[mask.L.size + 5] != 12)) MDIE("late write-back probe overwrote a neighbour byte");
                checked++;
            }
            {   /* a learned mask that no live pool holds whole is not written (wb_target_lock, #764) */
                nvn_dirty_remove_range(backing); mtl_pool_del(backing);
                mtl_pool_add(backing, off + mask.L.size / 2); nvn_dirty_add_range(backing, span);
                dm_guest_write_prepare(backing, span); memset(backing, 0, span);
                mtl_sub_begin(); op_hdr end = {OP_END, 8}; mtl_exec((const uint8_t *)&end);
                MTL4RenderPassDescriptor *rp = [MTL4RenderPassDescriptor new];
                rp.colorAttachments[0].texture = rendered; rp.colorAttachments[0].loadAction = MTLLoadActionClear;
                rp.colorAttachments[0].storeAction = MTLStoreActionStore;
                rp.colorAttachments[0].clearColor = MTLClearColorMake(.25, 1, .75, 1);
                rp.renderTargetWidth = rp.renderTargetHeight = side;
                id<MTL4RenderCommandEncoder> en = enc_r_begin(rp); enc_r_end(en);
                wb_note(&mask); mtl_sub_commit();
                uint64_t freed = atomic_load(&g_late_freed), gone = atomic_load(&g_wb_pool_gone);
                flush((const NVNmemoryPool *)&cached, off + 1, 2);
                if (atomic_load(&g_late_freed) != freed + 1) MDIE("late write-back probe: the flush did not hand the rendering to its completion (short pool)");
                mtl_finish();
                for (size_t i = 0; i < mask.L.size; i++) if (lm[i]) MDIE("late write-back probe wrote a mask that runs past its pool (byte %zu)", i);
                if (atomic_load(&g_wb_pool_gone) != gone + 1) MDIE("late write-back probe: the refused landing was not counted");
                checked++;
                nvn_dirty_remove_range(backing); mtl_pool_del(backing); mtl_pool_add(backing, span); nvn_dirty_add_range(backing, span);
            }
            mask.mem = backing;
        }
        mtl_finish(); serial_del(mask.serial); defer_obj_release(rendered);
        nvn_dirty_remove_range(backing); mtl_pool_del(backing); munmap(backing, span);
    }
#endif
    return checked;
}
