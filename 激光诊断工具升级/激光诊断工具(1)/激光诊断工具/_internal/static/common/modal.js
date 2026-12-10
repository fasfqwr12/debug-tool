/**
 * Modal 弹窗系统 - 公共模块
 * 包含错误弹窗、等待弹窗、确认弹窗等
 */

const Modal = {
    modalId: 'commonModal',
    overlayId: 'commonModalOverlay',
    
    // 类型配置
    types: {
        error: { icon: '⚠️', headerClass: '', color: '#ef4444' },
        warning: { icon: '❓', headerClass: 'warning', color: '#f59e0b' },
        waiting: { icon: '🔌', headerClass: 'waiting', color: '#3b82f6' },
        info: { icon: 'ℹ️', headerClass: 'info', color: '#06b6d4' },
        success: { icon: '✅', headerClass: 'success', color: '#10b981' }
    },
    
    /**
     * 确保弹窗DOM存在
     */
    ensureModal() {
        let overlay = document.getElementById(this.overlayId);
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = this.overlayId;
            overlay.className = 'error-modal-overlay';
            overlay.innerHTML = `
                <div class="error-modal" id="${this.modalId}">
                    <div class="error-modal-header" id="modalHeader">
                        <div class="error-modal-icon" id="modalIcon">⚠️</div>
                        <div class="error-modal-title" id="modalTitle">提示</div>
                    </div>
                    <div class="error-modal-body">
                        <div class="error-modal-msg" id="modalMsg">消息内容</div>
                        <div class="error-modal-hint" id="modalHint"></div>
                    </div>
                    <div class="error-modal-footer" id="modalFooter">
                        <button class="error-modal-btn" onclick="Modal.close()">确定</button>
                    </div>
                </div>
            `;
            document.body.appendChild(overlay);
        }
        return overlay;
    },
    
    /**
     * 显示弹窗
     * @param {object} options - 配置选项
     */
    show(options = {}) {
        const overlay = this.ensureModal();
        const {
            type = 'error',
            title = '提示',
            message = '',
            hint = '',
            buttons = null,
            showSpinner = false
        } = options;
        
        const typeConfig = this.types[type] || this.types.error;
        
        // 设置内容
        document.getElementById('modalHeader').className = `error-modal-header ${typeConfig.headerClass}`;
        document.getElementById('modalIcon').innerHTML = showSpinner 
            ? `<span class="waiting-spinner"></span>${typeConfig.icon}`
            : typeConfig.icon;
        document.getElementById('modalTitle').textContent = title;
        document.getElementById('modalMsg').innerHTML = message;
        
        const hintEl = document.getElementById('modalHint');
        if (hint) {
            hintEl.innerHTML = hint;
            hintEl.style.display = 'block';
        } else {
            hintEl.style.display = 'none';
        }
        
        // 设置按钮
        const footer = document.getElementById('modalFooter');
        if (buttons && buttons.length > 0) {
            footer.innerHTML = buttons.map(btn => 
                `<button class="error-modal-btn ${btn.class || ''}" onclick="${btn.onclick || 'Modal.close()'}">${btn.text}</button>`
            ).join('');
        } else {
            footer.innerHTML = '<button class="error-modal-btn" onclick="Modal.close()">我知道了</button>';
        }
        
        overlay.classList.add('show');
        return this;
    },
    
    /**
     * 关闭弹窗
     */
    close() {
        const overlay = document.getElementById(this.overlayId);
        if (overlay) {
            overlay.classList.remove('show');
        }
    },
    
    // ========== 预设弹窗类型 ==========
    
    /**
     * 错误弹窗
     */
    error(title, message, hint) {
        return this.show({ type: 'error', title, message, hint });
    },
    
    /**
     * 等待设备弹窗
     */
    waiting(message = '请插入激光测距仪设备') {
        return this.show({
            type: 'waiting',
            title: '等待设备接入',
            message: message,
            hint: '系统将自动检测并连接设备',
            showSpinner: true,
            buttons: [{ text: '取消', class: 'secondary', onclick: 'Modal.close()' }]
        });
    },
    
    /**
     * 识别失败弹窗
     */
    identifyFailed(port, reason, onForce) {
        const forceHandler = onForce ? `(${onForce.toString()})('${port}')` : `Modal.close()`;
        return this.show({
            type: 'warning',
            title: '设备无响应',
            message: `端口 ${port} 检测到设备，但无法识别`,
            hint: `
                <div style="text-align:left;">
                    <div>• 设备可能未开机或无法开机</div>
                    <div>• 设备可能不是激光测距仪</div>
                    <div>• 尝试重新插拔设备</div>
                    <div style="margin-top:8px;color:#3b82f6;">如果确认是目标设备，可点击"强制连接"</div>
                </div>
            `,
            buttons: [
                { text: '取消', class: 'secondary', onclick: 'Modal.close()' },
                { text: '强制连接', class: 'success', onclick: forceHandler }
            ]
        });
    },
    
    /**
     * 通信异常弹窗
     */
    commError(message = '设备通信失败，可能是连接不稳定') {
        return this.show({
            type: 'error',
            title: '通信异常',
            message: message,
            hint: '请拔出设备，等待2秒后重新插入'
        });
    },
    
    /**
     * 版本不一致弹窗
     */
    versionMismatch(current, expected, onSettings) {
        const settingsHandler = onSettings ? `Modal.close();(${onSettings.toString()})()` : 'Modal.close()';
        return this.show({
            type: 'info',
            title: '固件版本不一致',
            message: `
                <div>当前版本: <b style="color:#ef4444;">${current}</b></div>
                <div>预设版本: <b style="color:#10b981;">${expected}</b></div>
            `,
            hint: `
                <div style="text-align:left;">
                    <div>• 版本不一致可能导致功能差异</div>
                    <div>• 建议升级到预设版本</div>
                    <div>• 如果是新版本，可在设置中更新预设</div>
                </div>
            `,
            buttons: [
                { text: '忽略', class: 'secondary', onclick: 'Modal.close()' },
                { text: '修改预设', class: '', onclick: settingsHandler }
            ]
        });
    },
    
    /**
     * 确认弹窗
     */
    confirm(title, message, onConfirm, onCancel) {
        const confirmHandler = onConfirm ? `Modal.close();(${onConfirm.toString()})()` : 'Modal.close()';
        const cancelHandler = onCancel ? `Modal.close();(${onCancel.toString()})()` : 'Modal.close()';
        return this.show({
            type: 'warning',
            title: title,
            message: message,
            buttons: [
                { text: '取消', class: 'secondary', onclick: cancelHandler },
                { text: '确认', class: '', onclick: confirmHandler }
            ]
        });
    },
    
    /**
     * 成功弹窗
     */
    success(title, message) {
        return this.show({ type: 'success', title, message });
    }
};

// 导出
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Modal;
}
