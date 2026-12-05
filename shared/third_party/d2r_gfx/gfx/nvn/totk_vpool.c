// TOTK: NVN physical / virtual memory pools.
// A virtual pool is a host VM range whose 64 KiB pages alias pages of physical pools via mach_vm_remap
// (copy=FALSE), so CPU and GPU writes through either view hit the same physical pages.
// Physical pools marked CPU_NO_ACCESS cannot be observed except through virtual mappings, so they get
// 16 KiB-aligned host storage (game storage may be only 4/8 KiB aligned, which Darwin cannot remap).
// CPU-visible physical pools keep the game storage itself, which may be only 4 KiB aligned: such pages cannot be remapped,
// but a virtual pool mapped whole onto one physical pool takes that pool's storage as its own (totk_vpool_track below).
#include "totk_vpool.h"
#include "nvn_mtl.h"
#include "nvn_dirty.h"
#include "../../host/hle.h"
#include <TargetConditionals.h>
#include <mach/mach.h>
#include "mach_vm_compat.h"
#include <pthread.h>
#include <unistd.h>

#define F_CPU_NO_ACCESS NVN_MEMORY_POOL_FLAGS_CPU_NO_ACCESS
#define F_GPU_NO_ACCESS NVN_MEMORY_POOL_FLAGS_GPU_NO_ACCESS
#define F_PHYSICAL NVN_MEMORY_POOL_FLAGS_PHYSICAL
#define F_VIRTUAL NVN_MEMORY_POOL_FLAGS_VIRTUAL
#define POOL_MAGIC MAGIC('P', 'O', 'O', 'L')

static pthread_mutex_t g_map_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_aliases_used;
int totk_vpool_aliases_used(void) { return __atomic_load_n(&g_aliases_used, __ATOMIC_ACQUIRE); }
/* Keep both views ineligible for address-based tracking, including cached state from earlier mappings. */
typedef struct { uint64_t lo, hi; } alias_range;
static alias_range g_alias[1024]; static int g_nalias; static uint64_t g_alias_lo = UINT64_MAX, g_alias_hi;
static pthread_mutex_t g_alias_mu = PTHREAD_MUTEX_INITIALIZER;
static void alias_note(uint64_t lo, uint64_t len) {
    if (!len) return;
    const uint64_t hi = lo + len;
    pthread_mutex_lock(&g_alias_mu);
    int known = 0;
    for (int i = 0; i < g_nalias; i++) if (g_alias[i].lo <= lo && hi <= g_alias[i].hi) { known = 1; break; }
    if (!known) {
        if (g_nalias < (int)(sizeof g_alias / sizeof *g_alias)) g_alias[g_nalias++] = (alias_range){lo, hi};
        else { g_alias[0].lo = lo < g_alias[0].lo ? lo : g_alias[0].lo; g_alias[0].hi = hi > g_alias[0].hi ? hi : g_alias[0].hi; }   /* full: widen one */
        if (lo < __atomic_load_n(&g_alias_lo, __ATOMIC_RELAXED)) __atomic_store_n(&g_alias_lo, lo, __ATOMIC_RELEASE);
        if (hi > __atomic_load_n(&g_alias_hi, __ATOMIC_RELAXED)) __atomic_store_n(&g_alias_hi, hi, __ATOMIC_RELEASE);
    }
    pthread_mutex_unlock(&g_alias_mu);
}
int totk_vpool_range_aliased(uint64_t addr, uint64_t len) {
    if (!__atomic_load_n(&g_aliases_used, __ATOMIC_ACQUIRE)) return 0;
    if (!len || len > UINT64_MAX - addr) return 1;
    const uint64_t end = addr + len;
    if (end <= __atomic_load_n(&g_alias_lo, __ATOMIC_ACQUIRE) || addr >= __atomic_load_n(&g_alias_hi, __ATOMIC_ACQUIRE)) return 0;
    pthread_mutex_lock(&g_alias_mu);
    int hit = 0;
    for (int i = 0; i < g_nalias && !hit; i++) hit = addr < g_alias[i].hi && g_alias[i].lo < end;
    pthread_mutex_unlock(&g_alias_mu);
    return hit;
}

/* Whole-pool storage sharing follows nxnative 5180ebe0, dm/gfx/nvn/hle_nvn.c MapVirtual (MIT).
   Track fresh virtual pools until they issue an address or complete their first mapping. */
typedef struct { const pool_t *pool, *phys; int64_t offset; int decided; } vtrack;
static vtrack g_vt[64]; static int g_nvt;
static vtrack *vt_find(const pool_t *v) { for (int i = 0; i < g_nvt; i++) if (g_vt[i].pool == v) return &g_vt[i]; return NULL; }
void totk_vpool_track(const pool_t *v) {
    if (!v || (v->flags & (F_VIRTUAL | F_CPU_NO_ACCESS | F_GPU_NO_ACCESS)) != (F_VIRTUAL | F_CPU_NO_ACCESS)) return;
    pthread_mutex_lock(&g_map_mu);
    if (!vt_find(v) && g_nvt < (int)(sizeof g_vt / sizeof *g_vt)) g_vt[g_nvt++] = (vtrack){.pool = v};
    pthread_mutex_unlock(&g_map_mu);
}
void totk_vpool_note_taken(const pool_t *v) {
    if (!v || !(v->flags & F_VIRTUAL)) return;
    pthread_mutex_lock(&g_map_mu);
    vtrack *t = vt_find(v);
    if (t) t->decided = 1;
    pthread_mutex_unlock(&g_map_mu);
}
static void vt_forget(const pool_t *v) {
    pthread_mutex_lock(&g_map_mu);
    vtrack *t = vt_find(v);
    if (t) *t = g_vt[--g_nvt];
    pthread_mutex_unlock(&g_map_mu);
}

static uint64_t host_page(void) { return (uint64_t)getpagesize(); }
static uint64_t round_up(uint64_t v, uint64_t a) { return (v + a - 1) & ~(a - 1); }

static uint8_t *vm_fresh(uint64_t span) {
    mach_vm_address_t a = 0;
    kern_return_t kr = mach_vm_allocate(mach_task_self(), &a, span, VM_FLAGS_ANYWHERE);
    if (kr != KERN_SUCCESS) { LOG("【红】vpool: mach_vm_allocate(%#llx) failed kr=%d", span, kr); return NULL; }
    return (uint8_t *)(uintptr_t)a;
}

int totk_vpool_init(pool_t *o) {
    int phys = (o->flags & F_PHYSICAL) != 0, virt = (o->flags & F_VIRTUAL) != 0;
    o->game_mem = o->mem; o->host = NULL; o->span = 0;
    if (phys == virt) { LOG("【红】vpool: pool flags %#x must be exactly one of PHYSICAL/VIRTUAL", o->flags); return 0; }
    if (!o->size || o->size % TOTK_VPOOL_PAGE) { LOG("【红】vpool: pool size %#llx not a multiple of 64 KiB", o->size); return 0; }
    if (virt && o->mem) { LOG("【红】vpool: virtual pool given storage %p", (void *)o->mem); return 0; }
    if (phys && !o->mem) { LOG("【红】vpool: physical pool without storage"); return 0; }
    if (phys && !(o->flags & F_CPU_NO_ACCESS)) {
        if ((uintptr_t)o->mem % host_page()) {
#if defined(GAME_OOT) && !TARGET_OS_IPHONE
            if (o->flags & F_GPU_NO_ACCESS) return 1;
#endif
            LOG("【红】vpool: CPU-visible physical pool %p not %#llx aligned; cannot remap", (void *)o->mem, host_page());
            return 0;
        }
        return 1;
    }
    o->span = round_up(o->size, host_page());
    o->host = vm_fresh(o->span);
    if (!o->host) return 0;
    o->mem = o->host;
    return 1;
}

int totk_vpool_fini(pool_t *o) {
    if (o->flags & F_VIRTUAL) {
        vt_forget(o);
        if (!o->host) o->mem = o->game_mem;
    }
    if (!o->host) return 0;
    mach_vm_deallocate(mach_task_self(), (mach_vm_address_t)(uintptr_t)o->host, o->span);
    o->host = NULL; o->mem = o->game_mem; o->span = 0;
    return 1;
}

static int check_request(const pool_t *v, const totk_mapping_request *r, int i) {
    uint64_t end = (uint64_t)r->virtual_offset + r->size;
    if (r->virtual_offset < 0 || r->physical_offset < 0 || !r->size) { LOG("【红】vpool: request %d negative/empty range", i); return 0; }
    if ((r->virtual_offset | r->physical_offset | r->size) % TOTK_VPOOL_PAGE) { LOG("【红】vpool: request %d not 64 KiB aligned (v=%#llx p=%#llx n=%#llx)", i, r->virtual_offset, r->physical_offset, r->size); return 0; }
    if (end < r->size || end > v->size) { LOG("【红】vpool: request %d exceeds virtual pool (%#llx > %#llx)", i, end, v->size); return 0; }
    if (!r->physical_pool) return 1;   // unmap
    const pool_t *p = (const pool_t *)(const void *)r->physical_pool;
    if (p->magic != POOL_MAGIC || !(p->flags & F_PHYSICAL)) { LOG("【红】vpool: request %d source %p is not a physical pool", i, (const void *)p); return 0; }
    uint64_t pend = (uint64_t)r->physical_offset + r->size;
    if (pend < r->size || pend > p->size) { LOG("【红】vpool: request %d exceeds physical pool (%#llx > %#llx)", i, pend, p->size); return 0; }
    return 1;
}
// A remap moves whole host pages: the source must sit on them as the target does.
static int check_remap(const pool_t *v, const totk_mapping_request *r, int i) {
    if (!r->physical_pool) return 1;
    const pool_t *p = (const pool_t *)(const void *)r->physical_pool;
    const uintptr_t src = (uintptr_t)(p->mem + r->physical_offset), dst = (uintptr_t)(v->mem + r->virtual_offset);
    if ((src | dst) % host_page()) {
        LOG("【红】vpool: request %d cannot remap %p to %p (host page size %#llx)", i,
            (void *)src, (void *)dst, (unsigned long long)host_page());
        return 0;
    }
    return 1;
}
/* Darwin remaps host pages, so the 4 KiB-aligned game allocation needs a single shared address.
   Use it only with caller-owned CPU storage and one GPU registration for the range. g_map_mu held. */
static int point_at(pool_t *v, int count, const totk_mapping_request *r) {
    vtrack *t = vt_find(v);
    if (!t) return -1;
    if (t->phys) {
        for (int i = 0; i < count; i++) {
            const pool_t *p = (const pool_t *)(const void *)r[i].physical_pool;
            if (p != t->phys || r[i].physical_offset - r[i].virtual_offset != t->offset ||
                p->mem + r[i].physical_offset != v->mem + r[i].virtual_offset) {
                LOG("【红】vpool: request %d would change the backing of a whole-pool mapping", i);
                return 0;
            }
        }
        return 1;
    }
    if (t->decided || count != 1 || r[0].virtual_offset || r[0].size != v->size) return -1;
    const pool_t *p = (const pool_t *)(const void *)r[0].physical_pool;
    if (!p || p->host || !(p->flags & F_GPU_NO_ACCESS)) return -1;
    uint8_t *base = p->mem + r[0].physical_offset;
    if ((uintptr_t)base % host_page() == 0) return -1;
    for (int i = 0; i < g_nvt; i++) {
        const vtrack *other = &g_vt[i];
        if (!other->phys) continue;
        uintptr_t lo = (uintptr_t)other->pool->mem;
        if ((uintptr_t)base < lo + other->pool->size && lo < (uintptr_t)base + v->size) return -1;
    }
    nvn_dirty_remove_range(v->mem);
    mtl_pool_del(v->mem);
    mach_vm_deallocate(mach_task_self(), (mach_vm_address_t)(uintptr_t)v->host, v->span);
    v->host = NULL;
    v->span = 0;
    v->mem = base;
    mtl_pool_add(base, v->size);
    nvn_dirty_add_range(base, v->size);
    t->phys = p;
    t->offset = r[0].physical_offset;
    t->decided = 1;
    LOG("vpool: virtual pool storage %p (%#llx bytes) shares physical pool %p + %#llx",
        (void *)base, (unsigned long long)v->size, (void *)p->mem, (unsigned long long)t->offset);
    return 1;
}

// TOTK diagnostics: mapping table (virtual range -> CPU address of the physical backing) so a watch on a GPU
// address can protect the pages the CPU actually touches (the game reads/writes physical pools through their own view).
typedef struct { uintptr_t va, cpu; uint64_t size; } vmap_ent;
static vmap_ent g_vmap[512]; static int g_nvmap;
static void vmap_note(uintptr_t va, uint64_t size, uintptr_t cpu) {
    for (int i = 0; i < g_nvmap; i++) if (g_vmap[i].va == va) { g_vmap[i] = (vmap_ent){va, cpu, size}; return; }
    if (g_nvmap < 512) g_vmap[g_nvmap++] = (vmap_ent){va, cpu, size};
}
int totk_vpool_backing(uintptr_t va, uint64_t len, uintptr_t *cpu) {
    pthread_mutex_lock(&g_map_mu); int r = 0;
    for (int i = 0; i < g_nvmap; i++) { const vmap_ent *e = &g_vmap[i]; if (e->cpu && va >= e->va && va + len <= e->va + e->size) { *cpu = e->cpu + (va - e->va); r = 1; break; } }
    pthread_mutex_unlock(&g_map_mu); return r;
}
static int apply_request(pool_t *v, const totk_mapping_request *r) {
    mach_vm_address_t dst = (mach_vm_address_t)(uintptr_t)(v->mem + r->virtual_offset);
    kern_return_t kr;
    if (!r->physical_pool) {
        kr = mach_vm_allocate(mach_task_self(), &dst, r->size, VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE);
    } else {
        const pool_t *p = (const pool_t *)(const void *)r->physical_pool;
        vm_prot_t cur, max;
        kr = mach_vm_remap(mach_task_self(), &dst, r->size, 0, VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE, mach_task_self(),
                           (mach_vm_address_t)(uintptr_t)(p->mem + r->physical_offset), FALSE, &cur, &max, VM_INHERIT_NONE);
        if (kr == KERN_SUCCESS && (cur & (VM_PROT_READ | VM_PROT_WRITE)) != (VM_PROT_READ | VM_PROT_WRITE)) { LOG("【红】vpool: alias lost RW (prot=%d)", cur); return 0; }
        if (kr == KERN_SUCCESS) {
            vmap_note((uintptr_t)(v->mem + r->virtual_offset), r->size, (uintptr_t)(p->mem + r->physical_offset));
            alias_note((uint64_t)(uintptr_t)(v->mem + r->virtual_offset), r->size);
            alias_note((uint64_t)(uintptr_t)(p->mem + r->physical_offset), r->size);
            __atomic_store_n(&g_aliases_used, 1, __ATOMIC_RELEASE);
        }
    }
    if (!r->physical_pool && kr == KERN_SUCCESS) vmap_note((uintptr_t)(v->mem + r->virtual_offset), r->size, 0);
    if (kr != KERN_SUCCESS || dst != (mach_vm_address_t)(uintptr_t)(v->mem + r->virtual_offset)) {
        LOG("【红】vpool: remap at %#llx size %#llx failed kr=%d", (unsigned long long)dst, r->size, kr);
        return 0;
    }
    return 1;
}

int totk_vpool_map(pool_t *v, int count, const totk_mapping_request *r) {
    if (!v || v->magic != POOL_MAGIC || !(v->flags & F_VIRTUAL) || !v->mem) { LOG("【红】vpool: MapVirtual target %p is not a virtual pool", (void *)v); return 0; }
    if (count < 0 || (count && !r)) { LOG("【红】vpool: invalid request count %d", count); return 0; }
    if (!count) return 1;
    for (int i = 0; i < count; i++) if (!check_request(v, &r[i], i)) return 0;
    pthread_mutex_lock(&g_map_mu);
    const int shared = point_at(v, count, r);
    if (shared >= 0) { pthread_mutex_unlock(&g_map_mu); return shared; }
    for (int i = 0; i < count; i++) if (!check_remap(v, &r[i], i)) { pthread_mutex_unlock(&g_map_mu); return 0; }
    // GPU page tables of the old zero-copy buffer and dirty-page protections refer to the replaced pages.
    int gpu_visible = !(v->flags & F_GPU_NO_ACCESS);
    if (gpu_visible) { nvn_dirty_remove_range(v->mem); mtl_pool_del(v->mem); }
    int ok = 1;
    for (int i = 0; ok && i < count; i++) ok = apply_request(v, &r[i]);
    if (gpu_visible) { mtl_pool_add(v->mem, v->size); nvn_dirty_add_range(v->mem, v->size); }
    vtrack *t = vt_find(v);
    if (t && ok) t->decided = 1;
    pthread_mutex_unlock(&g_map_mu);
    if (!ok) die("vpool: mapping failed after validation; virtual pool %p is inconsistent", (void *)v);
    return 1;
}
