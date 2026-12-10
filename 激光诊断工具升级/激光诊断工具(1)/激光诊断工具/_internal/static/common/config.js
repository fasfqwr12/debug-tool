/**
 * 配置与统计模块 - 公共模块
 * 配置加载/保存、诊断统计
 */

const Config = {
    // 默认配置
    defaults: {
        apdMin: 720,
        apdMax: 850,
        waveMinDiff: 1000,
        cmdDelay: 10,
        ignoreCheck: false,
        expectedVersion: '9545',
        autoScan: true,
        autoDiag: true,
        customCmds: []
    },
    
    // 当前配置
    current: {},
    
    /**
     * 加载配置
     */
    async load() {
        try {
            const resp = await fetch('/api/config');
            const data = await resp.json();
            this.current = { ...this.defaults, ...data };
            return this.current;
        } catch (e) {
            console.error('加载配置失败:', e);
            this.current = { ...this.defaults };
            return this.current;
        }
    },
    
    /**
     * 保存配置
     */
    async save(config = null) {
        if (config) {
            this.current = { ...this.current, ...config };
        }
        try {
            await fetch('/api/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(this.current)
            });
            return { success: true };
        } catch (e) {
            console.error('保存配置失败:', e);
            return { success: false, message: e.toString() };
        }
    },
    
    /**
     * 获取配置项
     */
    get(key) {
        return this.current[key] ?? this.defaults[key];
    },
    
    /**
     * 设置配置项
     */
    set(key, value) {
        this.current[key] = value;
    }
};

/**
 * 诊断统计模块
 */
const Stats = {
    storageKey: 'diagStats',
    
    // 当前统计
    data: {
        today: 0,
        pass: 0,
        fail: 0,
        totalTime: 0,
        date: ''
    },
    
    // UI元素ID
    elements: {
        today: 'statToday',
        pass: 'statPass',
        fail: 'statFail',
        avgTime: 'statAvgTime'
    },
    
    /**
     * 初始化
     */
    init(elementIds = {}) {
        Object.assign(this.elements, elementIds);
        this.load();
        return this;
    },
    
    /**
     * 从localStorage加载
     */
    load() {
        try {
            const saved = localStorage.getItem(this.storageKey);
            if (saved) {
                this.data = JSON.parse(saved);
                // 日期不同则重置
                const today = new Date().toDateString();
                if (this.data.date !== today) {
                    this.reset();
                }
            } else {
                this.reset();
            }
            this.updateUI();
        } catch (e) {
            console.error('加载统计失败:', e);
            this.reset();
        }
    },
    
    /**
     * 保存到localStorage
     */
    save() {
        try {
            localStorage.setItem(this.storageKey, JSON.stringify(this.data));
            this.updateUI();
        } catch (e) {
            console.error('保存统计失败:', e);
        }
    },
    
    /**
     * 重置统计
     */
    reset() {
        this.data = {
            today: 0,
            pass: 0,
            fail: 0,
            totalTime: 0,
            date: new Date().toDateString()
        };
    },
    
    /**
     * 记录一次诊断
     * @param {boolean} passed - 是否通过
     * @param {number} timeMs - 耗时(ms)
     */
    record(passed, timeMs) {
        this.data.today++;
        if (passed) {
            this.data.pass++;
        } else {
            this.data.fail++;
        }
        this.data.totalTime += timeMs / 1000;
        this.save();
    },
    
    /**
     * 更新UI显示
     */
    updateUI() {
        const setEl = (id, value) => {
            const el = document.getElementById(id);
            if (el) el.textContent = value;
        };
        
        setEl(this.elements.today, this.data.today);
        setEl(this.elements.pass, this.data.pass);
        setEl(this.elements.fail, this.data.fail);
        
        if (this.data.today > 0) {
            const avg = (this.data.totalTime / this.data.today).toFixed(2);
            setEl(this.elements.avgTime, avg + 's');
        } else {
            setEl(this.elements.avgTime, '--');
        }
    },
    
    /**
     * 获取统计摘要
     */
    getSummary() {
        return {
            ...this.data,
            passRate: this.data.today > 0 
                ? ((this.data.pass / this.data.today) * 100).toFixed(1) + '%' 
                : '--',
            avgTime: this.data.today > 0 
                ? (this.data.totalTime / this.data.today).toFixed(2) + 's' 
                : '--'
        };
    }
};

/**
 * 日志模块
 */
const Logger = {
    containerId: 'logBox',
    maxLines: 200,
    
    /**
     * 初始化
     */
    init(containerId = 'logBox') {
        this.containerId = containerId;
        return this;
    },
    
    /**
     * 添加日志
     */
    add(msg, type = 'info') {
        const box = document.getElementById(this.containerId);
        if (!box) return;
        
        const time = new Date().toLocaleTimeString();
        const colors = {
            success: '#10b981',
            error: '#ef4444',
            warning: '#f59e0b',
            info: '#60a5fa'
        };
        const color = colors[type] || colors.info;
        
        box.innerHTML += `<div style="color:${color};"><span style="color:#64748b;">[${time}]</span> ${msg}</div>`;
        box.scrollTop = box.scrollHeight;
        
        // 限制行数
        while (box.childElementCount > this.maxLines) {
            box.removeChild(box.firstChild);
        }
    },
    
    /**
     * 清空日志
     */
    clear() {
        const box = document.getElementById(this.containerId);
        if (box) box.innerHTML = '';
    },
    
    // 快捷方法
    success(msg) { this.add(msg, 'success'); },
    error(msg) { this.add(msg, 'error'); },
    warning(msg) { this.add(msg, 'warning'); },
    info(msg) { this.add(msg, 'info'); }
};

// 导出
if (typeof module !== 'undefined' && module.exports) {
    module.exports = { Config, Stats, Logger };
}
