# 公共模块说明

维修上位机的公共前端模块，供 V1 (诊断系统) 和 V2 (维修系统) 共同使用。

## 模块列表

| 文件 | 说明 |
|------|------|
| `common.css` | CSS变量和公共样式 |
| `toast.js` | Toast通知系统 |
| `modal.js` | 弹窗系统 (错误/等待/确认) |
| `serial.js` | 串口管理模块 |
| `chart.js` | 波形绘制模块 |
| `config.js` | 配置管理 + 统计模块 |

## 使用方法

### 1. 引入模块

```html
<!-- CSS -->
<link rel="stylesheet" href="/static/common/common.css">

<!-- JS (在socket.io.min.js之后) -->
<script src="/static/common/toast.js"></script>
<script src="/static/common/modal.js"></script>
<script src="/static/common/chart.js"></script>
<script src="/static/common/config.js"></script>
```

### 2. Toast 通知

```javascript
// 显示通知
Toast.success('设备已连接', 'COM3');
Toast.error('连接失败', '请检查设备');
Toast.warning('版本不一致', '');
Toast.info('操作完成', '');

// 设备专用
Toast.deviceConnected('COM3');
Toast.deviceDisconnected('COM3');
```

### 3. Modal 弹窗

```javascript
// 通用弹窗
Modal.error('通信异常', '设备无响应', '请重新插拔');
Modal.success('操作成功', '校准完成');

// 等待设备
Modal.waiting('请插入设备');

// 识别失败
Modal.identifyFailed('COM3', '无响应', (port) => {
    // 强制连接回调
});

// 版本不一致
Modal.versionMismatch('9544', '9545', () => {
    // 打开设置回调
});

// 确认弹窗
Modal.confirm('确认删除?', '此操作不可恢复', 
    () => { /* 确认回调 */ },
    () => { /* 取消回调 */ }
);

// 关闭弹窗
Modal.close();
```

### 4. 诊断统计 (Stats)

```javascript
// 初始化 - 指定DOM元素ID
Stats.init({
    today: 'statToday',    // 今日诊断数
    pass: 'statPass',      // 通过数
    fail: 'statFail',      // 失败数
    avgTime: 'statAvgTime' // 平均耗时
});

// 记录一次诊断
Stats.record(passed, elapsedMs);

// 获取统计摘要
const summary = Stats.getSummary();
// { today, pass, fail, totalTime, passRate, avgTime }
```

### 5. 波形绘制 (WaveChart)

```javascript
// 绘制波形
const stats = WaveChart.draw('waveChart', data);
// 返回 { min, max, range, count }

// 更新信息标签
WaveChart.updateInfo('chartInfo', stats);

// 计算内光路极差 (前200点)
const innerRange = WaveChart.calcInnerRange(data, 200);

// 闪烁效果
WaveChart.flash('waveChart');

// 重置颜色索引
WaveChart.resetColor();
```

### 6. 日志模块 (Logger)

```javascript
// 初始化
Logger.init('logBox');

// 添加日志
Logger.add('消息内容', 'info');
Logger.success('操作成功');
Logger.error('发生错误');
Logger.warning('警告信息');
Logger.info('提示信息');

// 清空日志
Logger.clear();
```

### 7. 配置模块 (Config)

```javascript
// 加载配置
await Config.load();

// 获取配置项
const apdMin = Config.get('apdMin');

// 设置配置项
Config.set('apdMin', 720);

// 保存配置
await Config.save();
```

## CSS变量

公共CSS定义了以下变量：

```css
:root {
    /* 主色调 */
    --color-primary: #3b82f6;
    --color-success: #10b981;
    --color-warning: #f59e0b;
    --color-error: #ef4444;
    
    /* 间距 */
    --spacing-sm: 8px;
    --spacing-md: 12px;
    --spacing-lg: 16px;
    
    /* 圆角 */
    --radius-sm: 6px;
    --radius-md: 10px;
    --radius-lg: 14px;
}
```

## 兼容性

- 所有模块都是全局对象，无需 ES6 模块导入
- 支持 localStorage 进行数据持久化
- 与 SocketIO 配合实现实时通信
