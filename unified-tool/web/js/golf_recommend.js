/**
 * 高尔夫推荐杆算法（JS 版，与 golf_recommend.c 同构）
 * 数据来源：E:\tof\xuRxuG\高尔夫球杆距离数据表.xlsx（4 组模型 × 13 根杆）
 * 规则：目标区间 target±tolerance，概率 = Φ(上)-Φ(下)，Q15 整数比较；
 *       均值/标准差按「码×2」定点，θ 表 129 点步长 1/32。
 */
(function (global) {
    'use strict';

    const Q15_ONE = 32768;
    const Z_MAX_Q16 = 262144;
    const STEP_Q16 = 2048;
    const TIE_Q15 = 3;

    /* 标准正态 Φ(z)，z=0~4，步长 1/32，Q15 */
    const CDF = [
        16384,16792,17201,17608,18014,18418,18821,19221,19618,20013,
        20404,20791,21174,21552,21926,22295,22658,23015,23367,23713,
        24052,24385,24711,25030,25342,25647,25944,26234,26516,26791,
        27058,27318,27569,27813,28049,28278,28499,28712,28917,29115,
        29306,29489,29666,29835,29997,30152,30301,30443,30579,30708,
        30832,30950,31061,31168,31269,31365,31455,31541,31623,31699,
        31772,31840,31905,31965,32023,32076,32126,32174,32218,32259,
        32298,32334,32367,32399,32428,32455,32480,32504,32526,32546,
        32565,32582,32598,32612,32626,32639,32650,32661,32670,32679,
        32687,32695,32702,32708,32714,32719,32724,32728,32732,32736,
        32739,32742,32744,32747,32749,32751,32753,32754,32756,32757,
        32758,32759,32760,32761,32762,32763,32763,32764,32764,32765,
        32765,32765,32766,32766,32766,32766,32767,32767,32767
    ];

    /* 13 根杆，顺序与数据表一致：1木 3木 5木 4混 4铁 5铁 6铁 7铁 8铁 9铁 P G SW */
    const CLUB_NAMES = ['DRIVER','3W','5W','H4','4I','5I','6I','7I','8I','9I','PW','GW','SW'];

    /* 数据表杆 → 面板杆号表下标（W1 W3 W5 W7 H3 H4 H5 I4..I9 PW GW SW LW） */
    const CLUB_TO_PANEL = [0, 1, 2, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15];

    const LEVEL_NAME = ['男士专业', '男士标准', '女士专业', '女士标准'];

    /* 四组模型：均值和标准差按「码×2」保存 */
    const MODELS = [
        { /* 男士专业 */
            mean: [540,500,470,440,400,380,350,330,300,270,240,210,180],
            sigma: [20,22,24,26,28,28,30,32,36,40,40,44,46]
        },
        { /* 男士标准（业余） */
            mean: [480,420,390,360,320,300,280,260,230,200,180,156,130],
            sigma: [24,28,30,32,34,36,36,38,40,42,44,46,50]
        },
        { /* 女士专业 */
            mean: [440,420,370,340,310,290,260,240,210,180,160,136,110],
            sigma: [28,30,30,32,34,36,36,38,42,44,46,48,54]
        },
        { /* 女士标准（业余） */
            mean: [360,320,280,260,230,210,190,170,144,120,100,80,64],
            sigma: [32,36,38,40,42,44,44,48,52,56,60,62,66]
        }
    ];

    const CLUB_COUNT = CLUB_NAMES.length;

    function cdfQ15(diffX2, sigmaX2) {
        if (sigmaX2 === 0) return diffX2 < 0 ? 0 : Q15_ONE;
        const abs = diffX2 < 0 ? -diffX2 : diffX2;
        const z = Math.floor((abs * 65536) / sigmaX2);
        let value;
        if (z >= Z_MAX_Q16) {
            value = Q15_ONE;
        } else {
            const idx = Math.floor(z / STEP_Q16);
            const frac = z % STEP_Q16;
            value = CDF[idx] + Math.floor(((CDF[idx + 1] - CDF[idx]) * frac) / STEP_Q16);
        }
        return diffX2 < 0 ? Q15_ONE - value : value;
    }

    function probabilityQ15(target, tol, meanX2, sigmaX2) {
        const center = target * 2;
        const t = tol * 2;
        const a = cdfQ15(center - t - meanX2, sigmaX2);
        const b = cdfQ15(center + t - meanX2, sigmaX2);
        return b > a ? b - a : 0;
    }

    function isCovered(target, tol, meanX2, sigmaX2) {
        const t = tol * 2;
        const tl = target * 2 - t, tu = target * 2 + t;
        const cl = meanX2 - 3 * sigmaX2, cu = meanX2 + 3 * sigmaX2;
        return !(tu < cl || tl > cu);
    }

    function q15ToPermille(q) { return Math.floor((q * 1000 + 16384) / Q15_ONE); }

    function selectCovered(target, tol, level) {
        const m = MODELS[level];
        const out = [];
        for (let club = 0; club < CLUB_COUNT; club++) {
            const mean = m.mean[club], sigma = m.sigma[club];
            if (!mean || !sigma) continue;
            if (!isCovered(target, tol, mean, sigma)) continue;
            out.push({ club, sigma, fallback: 0, p: probabilityQ15(target, tol, mean, sigma), delta: Math.abs(mean - target * 2) });
        }
        /* 严格全序：p 降序 → sigma 升序 → delta 升序 → club 降序
           （原 TIE_Q15 容差比较不满足传递性，V8 的 TimSort 结果与 C 端
             插入排序不一致；去掉容差后两端结果完全可复现） */
        out.sort((a, b) => {
            if (a.p !== b.p) return b.p - a.p;
            if (a.sigma !== b.sigma) return a.sigma - b.sigma;
            if (a.delta !== b.delta) return a.delta - b.delta;
            return b.club - a.club;
        });
        return out;
    }

    function outsideFallback(target, tol, level) {
        const m = MODELS[level];
        let shortest = 0xFF, longest = 0xFF, shortestMean = 0xFFFF, longestMean = 0;
        let globalLower = 0x7FFFFFFF, globalUpper = -1;
        const tl = target * 2 - tol * 2, tu = target * 2 + tol * 2;
        for (let club = 0; club < CLUB_COUNT; club++) {
            const mean = m.mean[club], sigma = m.sigma[club];
            if (!mean || !sigma) continue;
            const lo = mean - 3 * sigma, up = mean + 3 * sigma;
            if (lo < globalLower) globalLower = lo;
            if (up > globalUpper) globalUpper = up;
            if (mean < shortestMean) { shortestMean = mean; shortest = club; }
            if (mean > longestMean) { longestMean = mean; longest = club; }
        }
        if (tu < globalLower) return shortest;
        if (tl > globalUpper) return longest;
        return 0xFF;
    }

    const GolfRecommend = {
        LEVELS: LEVEL_NAME,
        CLUB_NAMES,
        CLUB_TO_PANEL,
        panelIndex(club) { return CLUB_TO_PANEL[club]; },
        meanOf(level, club) { return MODELS[level].mean[club] / 2; },
        sigmaOf(level, club) { return MODELS[level].sigma[club] / 2; },

        recommend(target, level, tol) {
            tol = (tol === undefined) ? 5 : tol;
            if (!(level >= 0 && level < MODELS.length) || target < 0 || target > 500 || !(tol >= 1 && tol <= 50)) {
                return { status: 1, club: 0xFF, panel: -1, name: '', candidates: [] };
            }
            let list = selectCovered(target, tol, level);
            let fallback = 0;
            if (!list.length) {
                const fb = outsideFallback(target, tol, level);
                if (fb === 0xFF) return { status: 2, club: 0xFF, panel: -1, name: '', candidates: [] };
                const m = MODELS[level];
                list = [{ club: fb, sigma: m.sigma[fb], fallback: 1, p: 0, delta: Math.abs(m.mean[fb] - target * 2) }];
                fallback = 1;
            }
            const sum = list.reduce((s, x) => s + x.p, 0);
            let normSum = 0;
            const cands = list.map((x, i) => {
                const norm = sum === 0 ? (x.fallback ? 1000 : 0)
                    : Math.floor((x.p * 1000 + Math.floor(sum / 2)) / sum);
                normSum += norm;
                return {
                    rank: i + 1, club: x.club, name: CLUB_NAMES[x.club], panel: CLUB_TO_PANEL[x.club],
                    fallback: x.fallback, permille: q15ToPermille(x.p), normalized: norm, q15: x.p
                };
            });
            if (cands.length) cands[0].normalized += (1000 - normSum);
            return {
                status: 0, club: list[0].club, panel: CLUB_TO_PANEL[list[0].club],
                name: CLUB_NAMES[list[0].club], fallback, candidates: cands
            };
        }
    };

    global.GolfRecommend = GolfRecommend;
    if (typeof module !== 'undefined' && module.exports) module.exports = GolfRecommend;
})(typeof globalThis !== 'undefined' ? globalThis : window);
