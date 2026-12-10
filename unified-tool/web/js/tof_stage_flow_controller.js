/**
 * ToF 分段闭环跨页面控制器。
 *
 * 本对象只保存“当前轮次、当前步骤、暂停/停止请求和展示页面”，不实现电压、
 * 滑台、采集或训练算法。实际动作继续由现有 DeviceToolbar、Capture Matrix 和
 * ToF 后端服务完成，避免为了自动跳页复制第二套设备控制逻辑。
 */
(function () {
    'use strict';

    const STORAGE_KEY = 'tof_stage_flow_controller_v1';
    const ACTIVE_STATES = new Set([
        'RUNNING', 'PAUSE_PENDING', 'PAUSED', 'WAIT_MANUAL', 'STOPPING',
    ]);
    const listeners = new Set();

    const freshState = () => ({
        schemaVersion: 1,
        jobId: null,
        status: 'IDLE',
        dataSource: 'history',
        executionMode: 'auto',
        sessionId: null,
        roundIndex: 0,
        maxRounds: 5,
        currentStep: 'idle',
        currentStepLabel: '等待开始',
        displayPage: 'tof_training_platform',
        pauseRequested: false,
        stopRequested: false,
        bestRound: null,
        lastError: null,
        startedAt: null,
        updatedAt: new Date().toISOString(),
    });

    function readPersisted() {
        try {
            const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
            return value && value.schemaVersion === 1 ? { ...freshState(), ...value } : freshState();
        } catch (error) {
            return freshState();
        }
    }

    let state = readPersisted();
    /* 整个浏览器进程重启后不能假装继续控制设备；跨页面导航不会重新执行本脚本。 */
    if (ACTIVE_STATES.has(state.status)) {
        state = {
            ...state,
            status: 'INTERRUPTED',
            pauseRequested: false,
            stopRequested: false,
            lastError: '上位机页面曾在自动流程运行时重新加载，请人工核对设备状态后重新开始。',
            updatedAt: new Date().toISOString(),
        };
    }

    function snapshot() {
        return JSON.parse(JSON.stringify(state));
    }

    function publish() {
        state.updatedAt = new Date().toISOString();
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (error) {}
        const value = snapshot();
        listeners.forEach(listener => {
            try { listener(value); } catch (error) {}
        });
        document.dispatchEvent(new CustomEvent('tof-stage-flow:state', { detail: value }));
        return value;
    }

    function update(patch) {
        state = { ...state, ...(patch || {}) };
        return publish();
    }

    function expectedJobMatches(expectedJobId) {
        return expectedJobId == null || expectedJobId === state.jobId;
    }

    function assertExpectedJob(expectedJobId) {
        if (expectedJobMatches(expectedJobId)) return;
        const error = new Error('分段闭环任务已切换，拒绝旧任务推进新状态');
        error.code = 'STALE_STAGE_FLOW_JOB';
        error.expectedJobId = expectedJobId;
        error.actualJobId = state.jobId;
        throw error;
    }

    function assertCanAdvance(expectedJobId) {
        assertExpectedJob(expectedJobId);
        if (ACTIVE_STATES.has(state.status) && state.status !== 'STOPPING' && !state.stopRequested) return;
        const stopped = state.status === 'STOPPING' || state.stopRequested || state.status === 'STOPPED';
        const error = new Error(stopped ? '用户已请求停止自动闭环' :
            '分段闭环已结束，禁止迟到事件继续推进：' + state.status);
        error.code = stopped ? 'STAGE_FLOW_STOPPING' : 'STAGE_FLOW_NOT_ACTIVE';
        error.expectedJobId = expectedJobId == null ? state.jobId : expectedJobId;
        throw error;
    }

    function configure(context = {}) {
        if (ACTIVE_STATES.has(state.status)) return snapshot();
        return update({
            dataSource: context.dataSource || state.dataSource,
            executionMode: context.executionMode || state.executionMode,
            sessionId: Number(context.sessionId) || null,
        });
    }

    function start(context = {}) {
        const maxRounds = Math.max(1, Math.min(5, Number(context.maxRounds) || 5));
        const roundIndex = Math.max(1, Math.min(maxRounds, Number(context.roundIndex) || 1));
        state = {
            ...freshState(),
            jobId: 'TOF-STAGE-' + Date.now().toString(36).toUpperCase(),
            status: 'RUNNING',
            dataSource: context.dataSource || 'history',
            executionMode: context.executionMode || 'auto',
            sessionId: Number(context.sessionId) || null,
            roundIndex,
            maxRounds,
            currentStep: 'parameter',
            currentStepLabel: '确认初始参数',
            startedAt: new Date().toISOString(),
        };
        return publish();
    }

    function setRound(roundIndex, bestRound = state.bestRound, expectedJobId = null) {
        assertCanAdvance(expectedJobId);
        const maxRounds = Math.max(1, Number(state.maxRounds) || 1);
        return update({
            roundIndex: Math.max(1, Math.min(maxRounds, Number(roundIndex) || 1)),
            bestRound: bestRound == null ? null : Number(bestRound),
        });
    }

    /**
     * 原滑台页会在真正启动采集时创建本轮实时会话。
     * 这里只把该会话身份绑定回当前流程，不创建会话、不写数据库。
     */
    function bindSession(sessionId, expectedJobId = null) {
        assertCanAdvance(expectedJobId);
        const value = Number(sessionId);
        if (!Number.isInteger(value) || value <= 0) {
            throw new Error('滑台采集没有返回有效实时会话ID');
        }
        return update({ sessionId: value });
    }

    function setStep(currentStep, currentStepLabel, displayPage = state.displayPage, expectedJobId = null) {
        assertCanAdvance(expectedJobId);
        return update({ currentStep, currentStepLabel, displayPage, status: 'RUNNING' });
    }

    function waitManual(currentStep, currentStepLabel, displayPage = state.displayPage, expectedJobId = null) {
        assertCanAdvance(expectedJobId);
        return update({
            currentStep, currentStepLabel, displayPage, status: 'WAIT_MANUAL',
            pauseRequested: false,
        });
    }

    function requestPause() {
        if (state.status !== 'RUNNING') return snapshot();
        return update({ status: 'PAUSE_PENDING', pauseRequested: true });
    }

    function resume() {
        if (!state.pauseRequested && state.status !== 'PAUSED') return snapshot();
        return update({ status: 'RUNNING', pauseRequested: false });
    }

    function requestStop() {
        if (!ACTIVE_STATES.has(state.status)) return snapshot();
        return update({ status: 'STOPPING', stopRequested: true, pauseRequested: false });
    }

    async function checkpoint(expectedJobId = null) {
        const guardedJobId = expectedJobId == null ? state.jobId : expectedJobId;
        assertCanAdvance(guardedJobId);
        if (!state.pauseRequested) return snapshot();
        update({ status: 'PAUSED' });
        while (state.pauseRequested && !state.stopRequested) {
            await new Promise(resolve => setTimeout(resolve, 150));
            assertCanAdvance(guardedJobId);
        }
        assertCanAdvance(guardedJobId);
        return update({ status: 'RUNNING' });
    }

    async function navigate(pageName, label, expectedJobId = null) {
        const guardedJobId = expectedJobId == null ? state.jobId : expectedJobId;
        assertCanAdvance(guardedJobId);
        update({ displayPage: pageName, currentStepLabel: label || state.currentStepLabel });
        const app = window.App || (typeof App !== 'undefined' ? App : null);
        if (app && typeof app.navigate === 'function') {
            await app.navigate(pageName);
            assertCanAdvance(guardedJobId);
            return snapshot();
        }
        if (typeof window.switchPage === 'function') {
            window.switchPage(pageName);
            assertCanAdvance(guardedJobId);
            return snapshot();
        }
        throw new Error('主上位机页面导航接口不可用');
    }

    function complete(bestRound = state.bestRound, label = '本阶段闭环完成', expectedJobId = null) {
        assertCanAdvance(expectedJobId);
        return update({
            status: 'COMPLETED',
            currentStep: 'complete',
            currentStepLabel: label || '本阶段闭环完成',
            bestRound: bestRound == null ? null : Number(bestRound),
            pauseRequested: false,
            stopRequested: false,
            lastError: null,
        });
    }

    function fail(error, expectedJobId = error?.expectedJobId ?? null) {
        /* 旧异步任务的异常不能把已经开始的新任务改成 BLOCKED。 */
        if (!expectedJobMatches(expectedJobId)) return snapshot();
        const stopped = state.stopRequested;
        return update({
            status: stopped ? 'STOPPED' : 'BLOCKED',
            currentStepLabel: stopped ? '用户停止' : '流程阻塞',
            pauseRequested: false,
            stopRequested: false,
            lastError: error && error.message ? error.message : String(error || '未知错误'),
        });
    }

    function reset() {
        state = freshState();
        return publish();
    }

    function subscribe(listener) {
        if (typeof listener !== 'function') return () => {};
        listeners.add(listener);
        listener(snapshot());
        return () => listeners.delete(listener);
    }

    window.TofStageFlowController = Object.freeze({
        snapshot, configure, start, setRound, bindSession, setStep, waitManual,
        requestPause, resume, requestStop,
        checkpoint, navigate, complete, fail, reset, subscribe,
    });
    publish();
})();
