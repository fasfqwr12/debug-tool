/**
 * @file flag_lock.c
 * @brief 旗杆锁定算法 —— 多峰即锁 + 突变快路 + 容差带计数兜底
 *
 * ========== 判锁口径 ==========
 *
 *   ① 多峰（最硬证据，单发即锁）
 *      一发里同时有「近处细目标 + 远处背景」：
 *        FLAG_MULTI_GAP_M(3m) <= 远峰-近峰 <= FLAG_MULTI_GAP_MAX_M(8m)
 *      → 直接锁，值取最近峰。依据：Bushnell PinSeeker / Nikon First Target Priority。
 *      用户是"扫过"旗杆（可能只 1 发），所以不要求连续多发。
 *
 *   ② 突变快路（2 发）
 *      背景稳 FLAG_JUMP_OLD_N(2) 发 → 突然变近 >= FLAG_JUMP_LOCK_M(5m) → 记候选
 *      → 再来一发落在 ±FLAG_LOCK_TOL_M(1.5m) 内 → 锁。
 *      只认"由远变近"；确认时还要求离旧目标 >=5m，单发野值进不来。
 *
 *   ③ 容差带计数（兜底：没有多峰、也没有突变时）
 *      以最新有效样本为基准 ref，数窗内 |d-ref| <= FLAG_LOCK_TOL_M 的样本：
 *        · 孤立（窗里有空格）    cnt >= FLAG_ISOLATED_N_MIN(2)
 *        · 慢测距（时间跨 >=1s） cnt >= FLAG_LOCK_N_SLOW(3)
 *        · 快测距               cnt >= FLAG_LOCK_N_FAST(5)
 *      且必须已有"扫进证据"(FLAG_LOCK_REQUIRE_ENTRY)：对墙稳扫永远不锁。
 *
 * ========== 距离取值 ==========
 *
 *   有峰列表时本发代表值用「最近峰」pk[0].d，不用驱动返回的 dm ——
 *   驱动 findDistToDisplay() 在 Flag 模式取历史最小，可能比这发更近。
 *
 * ========== 窗口边界 ==========
 *
 *   收窗：有效 >= FLAG_WIN_N_TARGET / 有效轴 >= 1s / 首样本起 2s / 尾部空样本成形
 *   收窗后：锁了清窗停测；没锁清窗重开，继续连测（不硬锁）。
 */
#include "flag_lock.h"
#include <stdio.h>

typedef struct {
    uint32_t t;      /* 样本时刻 ms */
    uint8_t  ok;     /* 1=有效距离 0=空样本 */
    uint8_t  multi;  /* 1=本发检出多目标（旗杆硬证据） */
    float    d;      /* 距离，米；ok=0 时无意义 */
} flag_smp_t;

static flag_smp_t s_win[FLAG_RING_MAX];
static uint8_t    s_head;        /* 下一格写入下标（环形） */
static uint8_t    s_cnt;         /* 窗内样本数（含空样本） */
static uint32_t   s_now;         /* 时间轴 ms */
static uint8_t    s_has_t0;      /* 窗口首样本时刻有效 */
static uint32_t   s_t0;          /* 窗口首样本时刻（硬超时用） */
static uint8_t    s_has_last;    /* 有上一发有效值 */
static float      s_last_d;      /* 上一发有效距离（跳变清窗基准） */
static uint8_t    s_entered;     /* 扫进证据（REQUIRE_ENTRY=1 时才用） */
static uint8_t    s_jump_has;    /* 突变快路：候选有效 */
static uint8_t    s_jump_cnt;    /* 突变快路：已确认几发（含突变那发） */
static float      s_jump_sum;    /* 突变快路：候选带内累加（锁定时取均值） */
static float      s_jump_pre;    /* 突变快路：突变前的旧目标值（防野值） */
static uint8_t    s_stable_n;    /* 连续多少发跟上一发同带（判"旧目标稳不稳"） */

/* ---------- 小工具 ---------- */

static uint16_t s_fh_id = 0u;   /* 每发自增帧号，日志用来对帧 */

static float fabsf_local(float x) { return (x < 0.0f) ? -x : x; }

/* 按距离分档的容差(m)：近处严、远处松。用户定的表：
 *  <=50 1.5 | 50~100 2 | 100~200 3 | 200~300 3 | 300~400 4 | >400 4.5 */
float flag_lock_tol_by_dist(float d_m)
{
    if (d_m <= 50.0f)  return 0.8f;  /* 近距收紧：实测帧间波动±0.1m */
    if (d_m <= 100.0f) return 2.0f;
    if (d_m <= 200.0f) return 3.0f;
    if (d_m <= 300.0f) return 3.0f;
    if (d_m <= 400.0f) return 4.0f;
    return 4.5f;
}

/* 窗里第 i 个样本（i=0 最老） */
static const flag_smp_t *smp(uint8_t i)
{
    return &s_win[(uint8_t)((s_head + FLAG_RING_MAX - s_cnt + i) % FLAG_RING_MAX)];
}

void flag_lock_reset(void)
{
    s_head     = 0;
    s_cnt      = 0;
    s_has_t0   = 0;
    s_t0       = 0;
    s_has_last = 0;
    s_last_d   = 0.0f;
    s_entered  = 0;
    s_jump_has = 0;
    s_jump_cnt = 0;
    s_jump_sum = 0.0f;
    s_jump_pre = 0.0f;
    s_stable_n = 0;
}

void flag_lock_tick(uint16_t ms) { s_now = (uint32_t)(s_now + ms); }

/* [END] 统一出口：任何路径锁定都打一行终局报告（距离/样本数/证据） */
/* [END] 详细参数用的旁路上下文（每次 feed 刷新，锁定当刻打印） */
static uint8_t      s_dbg_cls;
static const char  *s_dbg_why = "?";
static float        s_dbg_tol;
static float        s_dbg_gap;
static uint16_t     s_dbg_e0, s_dbg_e1;

static void fh_end(const flag_lock_res_t *r)
{
    /* 一行报全：距离 + 证据位 + 类别 + 容差 + 双峰间距 + 两峰能量 + 原因码 */
    printf("[END] lock=1 src=OURS id=%u res_dm=%u res_m=%.1f n=%u iso=%u multi=%u cls=%u tol=%.1f gap=%.1f e0=%u e1=%u why=%s\r\n",
           (unsigned)s_fh_id, (unsigned)(r->dist * 10.0f), (double)r->dist,
           (unsigned)r->n_valid, (unsigned)r->isolated, (unsigned)r->multi,
           (unsigned)s_dbg_cls, (double)s_dbg_tol, (double)s_dbg_gap,
           (unsigned)s_dbg_e0, (unsigned)s_dbg_e1, s_dbg_why);
}


flag_lock_res_t flag_lock_feed_ex(uint8_t ok, float dist_m,
                                  const flag_peak_t *pk, uint8_t npk)
{
    flag_lock_res_t r;
    uint8_t i;
    uint8_t multi = 0u;
    float   d_eff;

    r.locked   = 0;
    r.dist     = 0.0f;
    r.n_valid  = 0;
    r.isolated = 0;

    if (ok && !(dist_m > 0.0f)) ok = 0;      /* 防御：无效距离按空样本记 */

    /* [END] 详细参数的默认值（本次 feed 刷新，锁定当刻原样打印） */
    s_dbg_tol = flag_lock_tol_by_dist(dist_m > 0.0f ? dist_m : 0.0f);
    s_dbg_gap = 0.0f;
    s_dbg_e0  = (pk && npk > 0u) ? pk[0].engy : 0u;
    s_dbg_e1  = (pk && npk > 1u) ? pk[1].engy : 0u;
    s_dbg_cls = 0u;
    s_dbg_why = "?";

    /* 本发代表值：有峰列表就取「最近峰」，没有才用驱动返回值。
     * 驱动 findDistToDisplay() 在 Flag 模式取历史最小，可能比这发更近。 */
    d_eff = dist_m;
    if (ok && pk && npk > 0u && pk[0].d > 0.0f) d_eff = pk[0].d;

    /* 多目标判定（单发）：峰数达标 且 近峰/远峰间距在 [3m, 8m] 内
     * → 近处细目标 + 后方背景。业界做法：检出两个回波即判旗杆，
     * 用户是"扫过"旗杆（只 1 发），所以这里单发即锁，不要求连续多发。 */
    if (ok && pk && npk >= FLAG_MULTI_MIN_N) {
        /* 近簇取 pk[0] 作旗候选，然后在【后续任意峰】里找背景：
         * 旗杆本身会有 2~3 个紧挨的回波（杆+旗面，间距<1m，本轮实测 0.18m），
         * 只比 pk[1] 会把近簇自己的分裂峰当背景，真背景被跳过 → 漏锁。
         * 规则：存在 j>=1 使 gap=pk[j].d-pk[0].d ∈[3,8]m 且 pk[j].engy<=0.75*pk[0].engy */
        uint8_t j;
        for (j = 1u; j < npk; j++) {
            float gap = pk[j].d - pk[0].d;
            if (gap < FLAG_MULTI_GAP_M) continue;              /* 近簇内部分裂峰：跳过 */
            if (gap > FLAG_MULTI_GAP_MAX_M) break;             /* 峰按近→远排序，后面只会更远 */
            /* K5 能量比：远峰能量>0.75*近峰 = 两根树枝（能量接近）→ 不算旗证据 */
            /* K5 能量比（默认关闭）：Engy 是驱动原始能量，量级上千且背景常比旗更亮，
             * 比值判据不可靠 → 由 FLAG_K5_ENERGY_RATIO 控制，0=只认间距 */
#if FLAG_K5_ENERGY_RATIO
            if (!(pk[j].engy > 0.75f * (float)pk[0].engy)) {
#else
            if (1) {
#endif
                multi = 1u;
                s_dbg_gap = gap;
                s_dbg_e0  = pk[0].engy;
                s_dbg_e1  = pk[j].engy;
                break;
            }
        }
    }
    r.multi = multi;

    if (multi) {                          /* 硬证据：直接锁最近峰 */
        r.locked  = 1;
        r.dist    = d_eff;
        r.n_valid = 1u;
        fh_end(&r);
        flag_lock_reset();
        return r;
    }

    /* 旧目标稳定度：本发之前连着几发都在同一个带里（突变快路的准入条件） */
    {
        uint8_t stable_before = s_stable_n;

        if (ok && s_has_last && fabsf_local(d_eff - s_last_d) <= flag_lock_tol_by_dist(d_eff)) s_stable_n++;
        else s_stable_n = (uint8_t)(ok ? 1u : 0u);

        /* ---------- 突变快路 ----------
     * 相邻两发差 >= FLAG_JUMP_LOCK_M：换目标了（典型就是背景扫到旗杆）。
     * 再来 FLAG_JUMP_CONFIRM_N 发落在 ±FLAG_LOCK_TOL_M 内 → 直接锁，
     * 走的是"2 发"这条快路，不等窗口攒满。 */
    if (ok) {
        /* 确认：既要贴着候选值，又要离"突变前的旧目标"足够远。
         * 后半句是关键——单发野值（150→157→150）第二发离旧目标 0m，不算确认。 */
        if (s_jump_has &&
            fabsf_local(d_eff - s_jump_sum / (float)s_jump_cnt) <= flag_lock_tol_by_dist(d_eff) &&
            fabsf_local(d_eff - s_jump_pre) >= FLAG_JUMP_LOCK_M) {
            s_jump_cnt++;
            s_jump_sum += d_eff;
            if (s_jump_cnt >= (uint8_t)(FLAG_JUMP_CONFIRM_N + 1u)) {
                r.locked = 1;
                r.n_valid = s_jump_cnt;
                r.dist   = s_jump_sum / (float)s_jump_cnt;   /* 带内均值 */
                s_dbg_cls = 2u; s_dbg_why = "JUMP";
                fh_end(&r);
                flag_lock_reset();
                return r;
            }
        } else if (s_has_last &&
                   (s_last_d - d_eff) >= FLAG_JUMP_LOCK_M &&      /* 只认"由远变近"：扫进旗杆 */
                   stable_before >= FLAG_JUMP_OLD_N) {            /* 背景得先稳住，野值不算 */
            s_jump_has = 1;                 /* 记录突变候选 */
            s_jump_cnt = 1;
            s_jump_sum = d_eff;
            s_jump_pre = s_last_d;          /* 记住突变前的旧目标，确认时要离它 5m 以上 */
            if (FLAG_JUMP_CONFIRM_N == 0u) {        /* 配置成 0 = 突变即锁 */
                r.locked = 1;
                r.n_valid = 1;
                r.dist   = d_eff;
                fh_end(&r);
                flag_lock_reset();
                return r;
            }
        } else if (s_jump_has) {
            s_jump_has = 0;                 /* 对不上：候选作废 */
            s_jump_cnt = 0;
            s_jump_sum = 0.0f;
        }
        } else {
            s_jump_has = 0;
            s_jump_cnt = 0;
            s_jump_sum = 0.0f;
        }
    }

    /* 事件切段（入窗前判）：跟上一发有效值跳超阈值 = 换目标，旧样本全部作废。
     * 只影响窗口内容，不影响"计数判锁"的口径。 */
    if (ok && s_has_last && fabsf_local(d_eff - s_last_d) > FLAG_SEG_JUMP_M) {
        /* 清窗时把突变候选原样接过去：它刚在上面记下，不能被自己这一步吃掉 */
        uint8_t jh = s_jump_has;
        uint8_t jc = s_jump_cnt;
        float   js = s_jump_sum;
        float   jp = s_jump_pre;

        flag_lock_reset();
        s_entered = 1;
        s_t0      = s_now;
        s_has_t0  = 1;
        s_jump_has = jh;
        s_jump_cnt = jc;
        s_jump_sum = js;
        s_jump_pre = jp;
        s_stable_n = 1u;               /* 清窗=新目标，从这一发重新数稳定度 */
    }
    if (!ok) s_entered = 1;                  /* 空样本 = 扫过天空/空隙 */

    /* 入窗 */
    s_win[s_head].t     = s_now;
    s_win[s_head].ok    = ok;
    s_win[s_head].multi = multi;
    s_win[s_head].d     = d_eff;
    s_head = (uint8_t)((s_head + 1u) % FLAG_RING_MAX);
    if (s_cnt < FLAG_RING_MAX) s_cnt++;

    if (!s_has_t0) { s_t0 = s_now; s_has_t0 = 1; }
    if (ok) { s_has_last = 1; s_last_d = d_eff; }

    /* ---------- 收窗判定（先到先收） ---------- */
    {
        uint8_t  due     = 0;
        uint8_t  nv      = 0;
        uint8_t  tail_gap = 0;
        uint32_t t_win;

        for (i = 0u; i < s_cnt; i++) if (smp(i)->ok) nv++;
        r.n_valid = nv;
        if (nv == 0u) return r;              /* 全空：等着，不判 */

        t_win = smp(s_cnt - 1u)->t - s_t0;

        i = s_cnt;
        while (i > 0u && !smp(i - 1u)->ok) { tail_gap++; i--; }

        if (nv >= FLAG_WIN_N_TARGET)                      due = 1;  /* 攒够目标发数 */
        else if (smp(s_cnt - 1u)->ok && t_win >= FLAG_WIN_VALID_MAX_MS) due = 1;  /* 有效轴 1s */
        else if (t_win >= FLAG_WIN_HARD_MAX_MS)           due = 1;  /* 2s 兜底 */
        else if (tail_gap >= FLAG_ISOLATED_GAP_K && i > 0u) due = 1;  /* 空-有-空成形 */

        if (!due) return r;
    }

    /* ---------- 收窗：按「容差带计数」判锁 ---------- */
    {
        uint8_t newest = (uint8_t)(s_cnt - 1u);
        uint8_t cnt    = 0;
        uint8_t iso    = 0;
        float   ref    = 0.0f;
        float   sum    = 0.0f;

        /* 找最新的有效样本当基准（尾部可能是空样本） */
        while (newest > 0u && !smp(newest)->ok) { iso = 1; newest--; }
        if (!smp(newest)->ok) { flag_lock_reset(); return r; }   /* 窗里没有效值 */
        ref = smp(newest)->d;

        /* 窗内有空样本 = 孤立目标证据（旗杆后面是天空） */
        for (i = 0u; i < s_cnt; i++) if (!smp(i)->ok) { iso = 1; break; }
        r.isolated = iso;

        /* 数落在 ref±tol 内的样本（手晃的单发跳点离 ref 远，自然不计入） */
        for (i = 0u; i < s_cnt; i++) {
            if (!smp(i)->ok) continue;
            if (fabsf_local(smp(i)->d - ref) <= flag_lock_tol_by_dist(ref)) {
                cnt++;
                sum += smp(i)->d;
            }
        }

        if (cnt > 0u) {
            /* 门槛：孤立 2 发 / 慢档 3 发 / 快档 5 发 */
            uint32_t span = smp(newest)->t - smp(0)->t;   /* 窗口时间跨：判快档/慢档 */
            uint8_t  need = iso ? FLAG_ISOLATED_N_MIN
                          : ((span >= FLAG_WIN_VALID_MAX_MS) ? FLAG_LOCK_N_SLOW : FLAG_LOCK_N_FAST);
            /* K6 持续惩罚：窗跨>2.5s 且从未出现空样本 = 延展目标（墙/树枝/栅栏）
             * 赖着不走；旗是点目标，微动就出空。此时孤立降门不算数 */
            if (iso && span >= 2500u && cnt >= s_cnt) need = (span >= FLAG_WIN_VALID_MAX_MS) ? FLAG_LOCK_N_SLOW : FLAG_LOCK_N_FAST;

            if (FLAG_LOCK_REQUIRE_ENTRY && !s_entered) {
                /* 需要「扫进证据」的配置下：一开机怼着墙不给锁 */
            } else if (cnt >= need) {
                r.locked = 1;
                r.dist   = sum / (float)cnt;     /* 锁定值取容差带内均值，比单发稳 */
            }
            /* 每发一行固定字段：帧号 + 场景类别 + 原因码 */
            {
                float tol = flag_lock_tol_by_dist(ref);
                uint8_t cls, mflag = (npk >= 2u) ? 1u : 0u;
                const char *why;
                s_fh_id++;
                if (ok == 0u) {
                    cls = 4u; why = "NOECHO";          /* 真正没回波才判空 */
                } else if (cnt >= need) {
                    if (s_entered) { cls = iso ? 1u : (mflag ? 2u : 3u); why = "SCAN"; }
                    else if (iso)  { cls = 1u; why = "SCAN"; }
                    else           { cls = 5u; why = "WALL"; }
                } else if (s_entered) {
                    cls = 3u; why = "TREE";
                } else {
                    cls = 5u; why = "FEW";
                }
                s_dbg_cls = cls; s_dbg_why = why;
                {
                    /* 每帧峰表：p*_dm 峰距离(分米) e* 峰能量，最多 4 峰，缺省 -1/0 */
                    int p0 = -1, p1 = -1, p2 = -1, p3 = -1;
                    unsigned e0 = 0u, e1 = 0u, e2 = 0u, e3 = 0u;
                    if (pk) {
                        if (npk > 0u) { p0 = (int)(pk[0].d * 10.0f + 0.5f); e0 = pk[0].engy; }
                        if (npk > 1u) { p1 = (int)(pk[1].d * 10.0f + 0.5f); e1 = pk[1].engy; }
                        if (npk > 2u) { p2 = (int)(pk[2].d * 10.0f + 0.5f); e2 = pk[2].engy; }
                        if (npk > 3u) { p3 = (int)(pk[3].d * 10.0f + 0.5f); e3 = pk[3].engy; }
                    }
                    printf("[FH] id=%u d=%.1f dm=%d pk=%u p0=%d p1=%d p2=%d p3=%d e0=%u e1=%u e2=%u e3=%u iso=%u multi=%u ent=%u n=%u need=%u cls=%u tol=%.1f lock=%u why=%s\r\n",
                           (unsigned)s_fh_id, (double)ref, (int)(ref * 10.0f + 0.5f), (unsigned)npk,
                           p0, p1, p2, p3, e0, e1, e2, e3,
                           (unsigned)iso, (unsigned)mflag, (unsigned)s_entered,
                           (unsigned)cnt, (unsigned)need,
                           (unsigned)cls, (double)tol, (unsigned)r.locked, why);
                }
            }
        }

        if (r.locked) fh_end(&r);            /* 收窗锁定也走统一 [END] */
        /* 锁了清窗停测；没锁清窗重开继续连测 */
        flag_lock_reset();
    }
    return r;
}

/* 兼容入口：没有多峰信息时按单值喂（多目标恒 0） */
flag_lock_res_t flag_lock_feed(uint8_t ok, float d_eff)
{
    return flag_lock_feed_ex(ok, d_eff, 0, 0u);
}
