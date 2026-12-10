/**
 * Toast 通知系统 - 公共模块
 * 用于显示设备插拔、操作结果等提示
 */

const Toast = {
    containerId: 'toastContainer',
    
    // 图标配置
    icons: {
        success: '✅',
        error: '❌',
        warning: '⚠️',
        info: 'ℹ️',
        device: '🔌'
    },
    
    /**
     * 确保容器存在
     */
    ensureContainer() {
        let container = document.getElementById(this.containerId);
        if (!container) {
            container = document.createElement('div');
            container.id = this.containerId;
            container.className = 'toast-container';
            document.body.appendChild(container);
        }
        return container;
    },
    
    /**
     * 显示Toast通知
     * @param {string} type - 类型: success/error/warning/info
     * @param {string} title - 标题
     * @param {string} msg - 详细消息 (可选)
     * @param {number} duration - 显示时长(ms), 默认2500
     */
    show(type, title, msg = '', duration = 2500) {
        const container = this.ensureContainer();
        const icon = this.icons[type] || this.icons.info;
        
        const toast = document.createElement('div');
        toast.className = `toast ${type}`;
        toast.innerHTML = `
            <span class="toast-icon">${icon}</span>
            <div class="toast-content">
                <div class="toast-title">${title}</div>
                ${msg ? `<div class="toast-msg">${msg}</div>` : ''}
            </div>
            <span class="toast-close" onclick="this.parentElement.remove()">×</span>
        `;
        
        container.appendChild(toast);
        
        // 自动移除
        setTimeout(() => {
            toast.style.animation = 'slideOut 0.3s ease forwards';
            setTimeout(() => toast.remove(), 300);
        }, duration);
        
        return toast;
    },
    
    // 快捷方法
    success(title, msg, duration) { return this.show('success', title, msg, duration); },
    error(title, msg, duration) { return this.show('error', title, msg, duration); },
    warning(title, msg, duration) { return this.show('warning', title, msg, duration); },
    info(title, msg, duration) { return this.show('info', title, msg, duration); },
    
    // 设备相关Toast
    deviceConnected(port) {
        return this.show('success', '设备已连接', port, 2500);
    },
    deviceDisconnected(port) {
        return this.show('warning', '设备已断开', port || '', 2500);
    }
};

// 导出
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Toast;
}
