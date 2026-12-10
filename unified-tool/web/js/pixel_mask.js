/**
 * PixelBitmap - RLE 行程编码像素集 (2026-10-20 卡顿+内存双治改造)
 *
 * 旧实现问题:
 *   1) Set<"x,y">: 20万像素≈23MB(对象头+哈希表) → WebView2 160MB 堆顶满 → OOM 崩溃
 *   2) 稠密位图: 720KB/段 × 120段 = 86MB → 照样顶满 → GC 高频 → 一卡一卡
 * 新实现: RLE 行程(平坦数字数组 [起始线性索引, 长度, ...])
 *   - 内存: 20万像素通常只需几百~几千个行程 → 总计 <1MB (降约 90 倍)
 *   - has/add: 二分查找 O(log n)
 *   - 遍历: 直接出行程, 零字符串生成
 *
 * 接口与 Set 兼容: size/has/add/delete/clear/forEach/[Symbol.iterator]/keys()
 */
if (typeof window.PixelBitmap === "undefined") {
class PixelBitmap {
    static W = 2400;
    static H = 2400;
    static AREA = 2400 * 2400;

    constructor(iterable) {
        this.runs = [];       // 平坦 [s0,len0, s1,len1, ...] 按 s 升序
        this._size = 0;
        this._bbox = null;
        this._centroid = null;
        this.ver = 0;         // 版本号: 外部缓存据此失效
        if (iterable) this._load(iterable);
    }

    static from(iterable) { return new PixelBitmap(iterable); }

    static _idxOf(key) {
        if (typeof key === 'number') return key;
        const ci = key.indexOf(',');
        return (key.slice(ci + 1) | 0) * PixelBitmap.W + (key.slice(0, ci) | 0);
    }

    _load(iterable) {
        if (iterable instanceof PixelBitmap) {
            this.runs = iterable.runs.slice();
            this._size = iterable._size;
            this.ver = iterable.ver + 1;
            return;
        }
        if (iterable instanceof Uint32Array) {
            for (let i = 0; i < iterable.length; i++) {
                let v = iterable[i];
                while (v !== 0) {
                    const bit = v & -v;
                    this._insert((i << 5) + (31 - Math.clz32(bit)));
                    v ^= bit;
                }
            }
            return;
        }
        if (typeof iterable[Symbol.iterator] === 'function') {
            const idxs = [];
            for (const key of iterable) idxs.push(PixelBitmap._idxOf(key));
            idxs.sort((a, b) => a - b);
            this._buildFromSorted(idxs);
        }
    }

    _buildFromSorted(idxs) {
        const runs = [];
        this._size = 0;
        let i = 0;
        while (i < idxs.length) {
            const s = idxs[i];
            let p = s;
            i++;
            while (i < idxs.length && idxs[i] === p + 1) { p = idxs[i]; i++; }
            runs.push(s, p - s + 1);
            this._size += p - s + 1;
        }
        this.runs = runs;
        this._invalidate();
    }

    _invalidate() {
        this._bbox = null;
        this._centroid = null;
        this.ver++;
    }

    _findRun(idx) {
        const r = this.runs;
        let lo = 0, hi = (r.length >> 1) - 1;
        while (lo <= hi) {
            const mid = (lo + hi) >> 1;
            const s = r[mid << 1], len = r[(mid << 1) + 1];
            if (idx < s) hi = mid - 1;
            else if (idx >= s + len) lo = mid + 1;
            else return mid << 1;
        }
        return -1;
    }

    _upperBound(idx) {
        const r = this.runs;
        let lo = 0, hi = (r.length >> 1);
        while (lo < hi) {
            const mid = (lo + hi) >> 1;
            if (r[mid << 1] <= idx) lo = mid + 1;
            else hi = mid;
        }
        return lo << 1;
    }

    _insert(idx) {
        if (idx < 0 || idx >= PixelBitmap.AREA) return;
        const r = this.runs;
        const n = r.length >> 1;
        if (n === 0) { r.push(idx, 1); this._size = 1; this._invalidate(); return; }

        const pos = this._upperBound(idx);
        const prevIdx = pos - 2;
        const prevEnd = prevIdx >= 0 ? r[prevIdx] + r[prevIdx + 1] : -2;
        const nextStart = pos < r.length ? r[pos] : -2;

        if (prevIdx >= 0 && idx < prevEnd) return;
        const touchPrev = (prevIdx >= 0 && idx === prevEnd);
        const touchNext = (pos < r.length && idx + 1 === nextStart);

        if (touchPrev && touchNext) {
            r[prevIdx + 1] = r[pos] + r[pos + 1] - r[prevIdx];
            r.splice(pos, 2);
        } else if (touchPrev) {
            r[prevIdx + 1]++;
        } else if (touchNext) {
            r[pos]--;
            r[pos + 1]++;
        } else {
            r.splice(pos, 0, idx, 1);
        }
        this._size++;
        this._invalidate();
    }

    add(key) {
        if (typeof key === 'number') { this._insert(key); return this; }
        const ci = key.indexOf(',');
        this._insert((key.slice(ci + 1) | 0) * PixelBitmap.W + (key.slice(0, ci) | 0));
        return this;
    }

    has(key) {
        const idx = PixelBitmap._idxOf(key);
        if (idx < 0 || idx >= PixelBitmap.AREA) return false;
        return this._findRun(idx) >= 0;
    }

    _deleteIdx(idx) {
        const at = this._findRun(idx);
        if (at < 0) return;
        const r = this.runs;
        const s = r[at], len = r[at + 1];
        if (len === 1) {
            r.splice(at, 2);
        } else if (idx === s) {
            r[at] = s + 1;
            r[at + 1] = len - 1;
        } else if (idx === s + len - 1) {
            r[at + 1] = len - 1;
        } else {
            r[at + 1] = idx - s;
            r.splice(at + 2, 0, idx + 1, s + len - idx - 1);
        }
        this._size--;
        this._invalidate();
    }

    delete(key) {
        if (typeof key === 'number') { this._deleteIdx(key); return this; }
        const ci = key.indexOf(',');
        this._deleteIdx((key.slice(ci + 1) | 0) * PixelBitmap.W + (key.slice(0, ci) | 0));
        return this;
    }

    clear() {
        this.runs = [];
        this._size = 0;
        this._invalidate();
        return this;
    }

    // 从 BFS visited(Uint8Array) 一次性构建, O(n) 无逐点插入(魔棒用)
    setFromVisited(visited, w, h) {
        const W = w || PixelBitmap.W;
        const H = h || Math.ceil(visited.length / W);
        const runs = [];
        let size = 0;
        for (let y = 0; y < H; y++) {
            const base = y * W;
            let x = 0;
            while (x < W) {
                if (visited[base + x]) {
                    let len = 1;
                    while (x + len < W && visited[base + x + len]) len++;
                    runs.push(base + x, len);
                    size += len;
                    x += len;
                } else x++;
            }
        }
        this.runs = runs;
        this._size = size;
        this._invalidate();
        return this;
    }

    // 追加连续范围(矩形选择/画笔粗线用)
    addRange(start, len) {
        if (len <= 0) return this;
        const r = this.runs;
        const n = r.length >> 1;
        if (n === 0) { r.push(start, len); this._size = len; this._invalidate(); return this; }
        const pos = this._upperBound(start);
        const prevIdx = pos - 2;
        const prevEnd = prevIdx >= 0 ? r[prevIdx] + r[prevIdx + 1] : -2;
        const nextStart = pos < r.length ? r[pos] : -2;

        if (prevIdx >= 0 && start < prevEnd) return this;
        if (prevIdx >= 0 && start === prevEnd && pos < r.length && start + len >= nextStart) {
            r[prevIdx + 1] = r[pos] + r[pos + 1] - r[prevIdx];
            r.splice(pos, 2);
        } else if (prevIdx >= 0 && start === prevEnd) {
            r[prevIdx + 1] += len;
        } else if (pos < r.length && start + len === r[pos]) {
            r[pos] -= len;
            r[pos + 1] += len;
        } else {
            r.splice(pos, 0, start, len);
        }
        this._size += len;
        this._invalidate();
        return this;
    }

    get size() { return this._size; }

    isEmpty() { return this._size === 0; }

    // 行程级遍历(最快): fn(起始线性索引, 长度)
    forEachRun(fn) {
        const r = this.runs;
        for (let i = 0; i < r.length; i += 2) fn(r[i], r[i + 1]);
    }

    // 像素级遍历(零字符串): fn(x, y)
    eachPixel(fn) {
        const W = PixelBitmap.W;
        const r = this.runs;
        for (let i = 0; i < r.length; i += 2) {
            const s = r[i], len = r[i + 1];
            for (let k = 0; k < len; k++) {
                const idx = s + k;
                fn(idx % W, (idx / W) | 0);
            }
        }
    }

    *[Symbol.iterator]() {
        const W = PixelBitmap.W;
        const r = this.runs;
        for (let i = 0; i < r.length; i += 2) {
            const s = r[i], len = r[i + 1];
            for (let k = 0; k < len; k++) {
                const idx = s + k;
                yield `${idx % W},${(idx / W) | 0}`;
            }
        }
    }

    keys() { return this[Symbol.iterator](); }

    forEach(fn, thisArg) {
        for (const key of this) fn.call(thisArg, key, key, this);
    }

    indexArray() {
        const out = new Array(this._size);
        const r = this.runs;
        let o = 0;
        for (let i = 0; i < r.length; i += 2) {
            const s = r[i], len = r[i + 1];
            for (let k = 0; k < len; k++) out[o++] = s + k;
        }
        return out;
    }

    // 边界框 [minX,minY,maxX,maxY] (重叠检测剪枝)
    bbox() {
        if (this._bbox) return this._bbox;
        if (this._size === 0) return null;
        const W = PixelBitmap.W;
        const r = this.runs;
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (let i = 0; i < r.length; i += 2) {
            const s = r[i], len = r[i + 1];
            const y0 = (s / W) | 0, y1 = ((s + len - 1) / W) | 0;
            if (y0 < minY) minY = y0;
            if (y1 > maxY) maxY = y1;
            const x0 = s % W, x1 = (s + len - 1) % W;
            if (y0 !== y1) {
                if (minX > 0) minX = 0;
                if (maxX < W - 1) maxX = W - 1;
            } else {
                if (x0 < minX) minX = x0;
                if (x1 > maxX) maxX = x1;
            }
        }
        return (this._bbox = [minX, minY, maxX, maxY]);
    }

    // 质心(标签用, 带缓存)
    centroid() {
        if (this._centroid) return this._centroid;
        if (this._size === 0) return null;
        const W = PixelBitmap.W;
        const r = this.runs;
        let sx = 0, sy = 0;
        for (let i = 0; i < r.length; i += 2) {
            const s = r[i], len = r[i + 1];
            const y = (s / W) | 0;
            const firstLen = Math.min(len, W - (s % W));
            const startX = s % W;
            sx += (startX + startX + firstLen - 1) * firstLen / 2;
            sy += y * firstLen;
            let restLen = len - firstLen, yy = y + 1;
            while (restLen > 0) {
                const segLen = Math.min(restLen, W);
                sx += (segLen - 1) * segLen / 2;
                sy += yy * segLen;
                restLen -= segLen; yy++;
            }
        }
        return (this._centroid = [sx / this._size, sy / this._size]);
    }

    snapshot() { return new PixelBitmap(this); }

    toSet() { return new Set(this); }
}
window.PixelBitmap = PixelBitmap;
}
