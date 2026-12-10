/**
 * 波形绘制模块 - 公共模块
 * 统一的波形绘制函数
 */

const WaveChart = {
    // 颜色轮换
    colorIdx: 0,
    colors: ['#3b82f6', '#10b981', '#f59e0b', '#8b5cf6', '#ef4444'],
    
    // 默认配置
    config: {
        padding: 40,
        gridLines: 4,
        lineWidth: 1.5,
        bgColor: '#fafafa',
        gridColor: '#e5e7eb',
        textColor: '#6b7280',
        font: '10px sans-serif'
    },
    
    /**
     * 绘制波形图
     * @param {string|HTMLCanvasElement} canvas - Canvas元素或ID
     * @param {number[]} data - 波形数据
     * @param {object} options - 配置选项
     */
    draw(canvas, data, options = {}) {
        if (typeof canvas === 'string') {
            canvas = document.getElementById(canvas);
        }
        if (!canvas) return null;
        
        const ctx = canvas.getContext('2d');
        const rect = canvas.parentElement.getBoundingClientRect();
        canvas.width = rect.width;
        canvas.height = rect.height;
        
        const cfg = { ...this.config, ...options };
        const pad = cfg.padding;
        const w = canvas.width - pad * 2;
        const h = canvas.height - pad * 2;
        
        // 背景
        ctx.fillStyle = cfg.bgColor;
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        
        // 无数据时显示提示
        if (!data || data.length === 0) {
            ctx.fillStyle = '#9ca3af';
            ctx.font = '14px sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText('暂无波形数据', canvas.width / 2, canvas.height / 2);
            return { min: 0, max: 0, range: 0, count: 0 };
        }
        
        // 计算统计值
        const min = Math.min(...data);
        const max = Math.max(...data);
        const range = max - min || 1;
        
        // 获取颜色
        const color = options.color || this.colors[this.colorIdx % this.colors.length];
        if (!options.color) this.colorIdx++;
        
        // 绘制网格
        ctx.strokeStyle = cfg.gridColor;
        ctx.lineWidth = 1;
        for (let i = 0; i <= cfg.gridLines; i++) {
            const y = pad + (h / cfg.gridLines) * i;
            ctx.beginPath();
            ctx.moveTo(pad, y);
            ctx.lineTo(canvas.width - pad, y);
            ctx.stroke();
        }
        
        // 绘制渐变填充
        const grad = ctx.createLinearGradient(0, pad, 0, pad + h);
        grad.addColorStop(0, color + '33');
        grad.addColorStop(1, color + '00');
        
        ctx.beginPath();
        for (let i = 0; i < data.length; i++) {
            const x = pad + (i / (data.length - 1)) * w;
            const y = pad + h - ((data[i] - min) / range) * h;
            i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
        }
        ctx.lineTo(pad + w, pad + h);
        ctx.lineTo(pad, pad + h);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
        
        // 绘制线条
        ctx.strokeStyle = color;
        ctx.lineWidth = cfg.lineWidth;
        ctx.beginPath();
        for (let i = 0; i < data.length; i++) {
            const x = pad + (i / (data.length - 1)) * w;
            const y = pad + h - ((data[i] - min) / range) * h;
            i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
        }
        ctx.stroke();
        
        // 绘制Y轴标签
        ctx.fillStyle = cfg.textColor;
        ctx.font = cfg.font;
        ctx.textAlign = 'right';
        ctx.fillText(max.toFixed(0), pad - 5, pad + 4);
        ctx.fillText(min.toFixed(0), pad - 5, pad + h);
        
        return { min, max, range: max - min, count: data.length };
    },
    
    /**
     * 闪烁效果 (表示数据刷新)
     */
    flash(canvasId, duration = 400) {
        const wrap = document.getElementById(canvasId)?.parentElement;
        if (wrap) {
            wrap.classList.add('flash');
            setTimeout(() => wrap.classList.remove('flash'), duration);
        }
    },
    
    /**
     * 更新图表信息标签
     */
    updateInfo(elementId, stats) {
        const el = document.getElementById(elementId);
        if (el && stats) {
            el.textContent = `${stats.count}点 | 最大${stats.max} | 最小${stats.min} | 极差${stats.range}`;
        }
    },
    
    /**
     * 计算内光路极差 (前200点)
     */
    calcInnerRange(data, count = 200) {
        if (!data || data.length < count) return 0;
        const inner = data.slice(0, count);
        return Math.max(...inner) - Math.min(...inner);
    },
    
    /**
     * 重置颜色索引
     */
    resetColor() {
        this.colorIdx = 0;
    }
};

// 导出
if (typeof module !== 'undefined' && module.exports) {
    module.exports = WaveChart;
}
