/**
 * 串口管理模块 - 公共模块
 * 串口扫描控制、连接管理、自动识别逻辑
 */

const Serial = {
    // 状态
    isConnected: false,
    currentPort: '',
    scanEnabled: true,
    pendingPort: '',
    deviceVersion: '',
    
    // 回调函数 (由使用者设置)
    onConnect: null,      // (port, version) => {}
    onDisconnect: null,   // (port) => {}
    onIdentifyFailed: null, // (port, reason, failCount) => {}
    onNewPortDetected: null, // (port) => {}
    onVersionMismatch: null, // (current, expected) => {}
    
    // UI元素ID配置
    elements: {
        portSelect: 'portSelect',
        connectBtn: 'connectBtn',
        statusDot: 'statusDot',
        statusText: 'statusText',
        scanToggleBtn: 'scanToggleBtn'
    },
    
    /**
     * 初始化
     */
    init(options = {}) {
        Object.assign(this.elements, options.elements || {});
        this.onConnect = options.onConnect || null;
        this.onDisconnect = options.onDisconnect || null;
        this.onIdentifyFailed = options.onIdentifyFailed || null;
        this.onNewPortDetected = options.onNewPortDetected || null;
        this.onVersionMismatch = options.onVersionMismatch || null;
        
        // 初始化SocketIO事件
        if (typeof io !== 'undefined') {
            this.initSocketEvents();
        }
        
        return this;
    },
    
    /**
     * 初始化SocketIO事件监听
     */
    initSocketEvents() {
        const socket = io();
        
        socket.on('auto_status', (d) => {
            console.log('auto_status:', d);
            
            if (d.connected) {
                const wasConnected = this.isConnected;
                this.setConnected(true, d.port);
                this.deviceVersion = d.version || '';
                
                if (!wasConnected && this.onConnect) {
                    this.onConnect(d.port, d.version);
                }
            } else if (!d.connected && this.isConnected) {
                this.setConnected(false);
                if (this.onDisconnect) {
                    this.onDisconnect(d.port);
                }
            }
        });
        
        socket.on('identify_failed', (d) => {
            console.log('identify_failed:', d);
            this.pendingPort = d.port;
            if (this.onIdentifyFailed) {
                this.onIdentifyFailed(d.port, d.reason, d.failCount);
            }
        });
        
        socket.on('new_port_detected', (d) => {
            console.log('new_port_detected:', d);
            if (this.onNewPortDetected) {
                this.onNewPortDetected(d.port);
            }
        });
        
        socket.on('connect', () => {
            console.log('SocketIO connected');
        });
        
        socket.on('disconnect', () => {
            console.log('SocketIO disconnected');
        });
        
        this.socket = socket;
    },
    
    /**
     * 刷新串口列表
     */
    async refreshPorts() {
        try {
            const resp = await fetch('/api/ports');
            const ports = await resp.json();
            const sel = document.getElementById(this.elements.portSelect);
            if (sel) {
                sel.innerHTML = '<option value="">选择串口...</option>' + 
                    ports.map(p => `<option value="${p.device}">${p.device}</option>`).join('');
            }
            return ports;
        } catch (e) {
            console.error('刷新串口失败:', e);
            return [];
        }
    },
    
    /**
     * 切换连接状态
     */
    async toggleConnect() {
        if (this.isConnected) {
            await this.disconnect();
        } else {
            const sel = document.getElementById(this.elements.portSelect);
            const port = sel?.value;
            if (!port) {
                console.warn('请选择串口');
                return { success: false, message: '请选择串口' };
            }
            await this.connect(port);
        }
    },
    
    /**
     * 连接指定串口
     */
    async connect(port) {
        try {
            const resp = await fetch('/api/connect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ port })
            });
            const data = await resp.json();
            if (data.success) {
                this.setConnected(true, port);
            }
            return data;
        } catch (e) {
            console.error('连接失败:', e);
            return { success: false, message: e.toString() };
        }
    },
    
    /**
     * 断开连接
     */
    async disconnect() {
        try {
            await fetch('/api/disconnect', { method: 'POST' });
            this.setConnected(false);
            return { success: true };
        } catch (e) {
            console.error('断开失败:', e);
            return { success: false, message: e.toString() };
        }
    },
    
    /**
     * 强制连接
     */
    async forceConnect(port) {
        try {
            const resp = await fetch('/api/force_connect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ port })
            });
            const data = await resp.json();
            if (data.success) {
                this.setConnected(true, port);
            }
            return data;
        } catch (e) {
            console.error('强制连接失败:', e);
            return { success: false, message: e.toString() };
        }
    },
    
    /**
     * 设置连接状态并更新UI
     */
    setConnected(connected, port = '') {
        this.isConnected = connected;
        this.currentPort = connected ? port : '';
        
        // 更新状态指示
        const dot = document.getElementById(this.elements.statusDot);
        const text = document.getElementById(this.elements.statusText);
        const btn = document.getElementById(this.elements.connectBtn);
        
        if (dot) {
            dot.className = 'status-dot' + (connected ? ' connected' : '');
        }
        if (text) {
            text.textContent = connected ? port : '未连接';
        }
        if (btn) {
            btn.textContent = connected ? '断开' : '连接';
            if (btn.classList.contains('connect-btn')) {
                btn.classList.toggle('connected', connected);
            }
        }
    },
    
    /**
     * 切换扫描开关
     */
    async toggleScan() {
        const btn = document.getElementById(this.elements.scanToggleBtn);
        
        if (this.scanEnabled) {
            // 禁用扫描
            try {
                await fetch('/api/disable_scan', { method: 'POST' });
                this.scanEnabled = false;
                if (btn) {
                    btn.innerHTML = '🔴 已禁用';
                    btn.style.background = '#ef4444';
                    if (btn.classList.contains('scan-toggle-btn')) {
                        btn.classList.add('disabled');
                    }
                }
                return { success: true, enabled: false };
            } catch (e) {
                console.error('禁用扫描失败:', e);
                return { success: false, message: e.toString() };
            }
        } else {
            // 启用扫描
            try {
                await fetch('/api/enable_scan', { method: 'POST' });
                this.scanEnabled = true;
                if (btn) {
                    btn.innerHTML = '🟢 扫描中';
                    btn.style.background = '#10b981';
                    if (btn.classList.contains('scan-toggle-btn')) {
                        btn.classList.remove('disabled');
                    }
                }
                return { success: true, enabled: true };
            } catch (e) {
                console.error('启用扫描失败:', e);
                return { success: false, message: e.toString() };
            }
        }
    },
    
    /**
     * 检查当前状态
     */
    async checkStatus() {
        try {
            const resp = await fetch('/api/status');
            const data = await resp.json();
            if (data.connected) {
                this.setConnected(true, data.port);
                this.deviceVersion = data.version || '';
            }
            return data;
        } catch (e) {
            console.error('检查状态失败:', e);
            return { connected: false };
        }
    },
    
    /**
     * 发送HEX命令
     */
    async sendHex(hex, delay = 10) {
        if (!this.isConnected) {
            return { success: false, message: '未连接设备' };
        }
        try {
            const resp = await fetch('/api/send_hex', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ hex, delay })
            });
            return await resp.json();
        } catch (e) {
            console.error('发送命令失败:', e);
            return { success: false, message: e.toString() };
        }
    }
};

// 导出
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Serial;
}
