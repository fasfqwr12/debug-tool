"""一级01分段策略跨页实机桥的无设备事件门。

本门直接从生产页面脚本提取并执行目标函数，使用轻量 DOM/事件夹具替代真实
串口、滑台和转靶。它只证明编排、事件归属和失败关闭，不证明物理测距性能。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGE_JS = ROOT / "web/js/pages/tof_training_platform.js"
CONTROLLER_JS = ROOT / "web/js/tof_stage_flow_controller.js"
SLIPWAY_API_PY = ROOT / "web_api/slipway_api.py"


def _extract_top_level_function(source: str, name: str) -> str:
    """按同级函数边界提取生产函数，避免把测试改写成另一套实现。"""

    import re

    start_match = re.search(
        rf"^    (?:async\s+)?function\s+{re.escape(name)}\s*\(",
        source,
        re.MULTILINE,
    )
    assert start_match, f"未找到生产函数: {name}"
    next_match = re.search(
        r"^    (?:async\s+)?function\s+[A-Za-z_$][\w$]*\s*\(",
        source[start_match.end() :],
        re.MULTILINE,
    )
    end = len(source) if next_match is None else start_match.end() + next_match.start()
    block = source[start_match.start() : end]
    return "\n".join(line[4:] if line.startswith("    ") else line for line in block.splitlines())


def test_stage_live_bridge_event_gate() -> None:
    """一次执行自动成功、错误关闭、停止和诊断采集四条事件路径。"""

    node = shutil.which("node")
    assert node, "缺少 Node.js，无法执行页面事件夹具"
    page_source = PAGE_JS.read_text(encoding="utf-8")
    functions = "\n\n".join(
        _extract_top_level_function(page_source, name)
        for name in (
            "equalIntervalPoints",
            "buildStagePointPlan",
            "summarizeBiasReadback",
            "slipwaySegmentPositions",
            "prepareLiveCaptureInPlace",
            "assertStageExecutionContext",
            "waitForSlipwayPageReady",
            "normalizeSlipwayPlanSegments",
            "verifyExistingSlipwayPlan",
            "configureExistingSlipwayPage",
            "createSlipwayCompletionWaiter",
            "runLiveCaptureVisible",
            "executeAutomaticLiveRound",
            "runStageRegressionBackend",
            "beginManualLiveRound",
            "continueManualStageFlow",
            "runStageOneClick",
        )
    )

    prelude = r"""
'use strict';
const assert = require('assert');

class FakeCustomEvent {
    constructor(type, options = {}) { this.type = type; this.detail = options.detail; }
}
class FakeDocument {
    constructor() { this.listeners = new Map(); this.elements = new Map(); }
    addEventListener(type, callback) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set());
        this.listeners.get(type).add(callback);
    }
    removeEventListener(type, callback) { this.listeners.get(type)?.delete(callback); }
    dispatchEvent(event) {
        [...(this.listeners.get(event.type) || [])].forEach(callback => callback(event));
        return true;
    }
    getElementById(id) { return this.elements.get(id) || null; }
    querySelectorAll() { return []; }
    install(id, patch = {}) {
        const value = { id, value: '', textContent: '', style: { display: 'block' }, ...patch };
        this.elements.set(id, value);
        return value;
    }
}

const window = globalThis;
global.CustomEvent = FakeCustomEvent;
let document = new FakeDocument();
window.document = document;
const storage = new Map();
window.localStorage = {
    getItem: key => storage.has(key) ? storage.get(key) : null,
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: key => storage.delete(key),
};
const navigation = [];
const App = {
    currentPageName: 'tof_training_platform',
    async navigate(pageName) { this.currentPageName = pageName; navigation.push(pageName); },
};
window.App = App;

const controllerSource = __CONTROLLER_SOURCE__;
eval(controllerSource);
const stageFlowController = () => window.TofStageFlowController;

const state = {};
let currentRequest = null;
let logs = [];
let analyzeCalls = 0;
let savedProtocolCycle = 'off';
let routedSessionRecordCount = 0;
let routeQueryCalls = 0;
let automaticTabSwitchCalls = 0;
let backendRegressionCalls = 0;
let regressionRenderCalls = 0;
const clone = value => JSON.parse(JSON.stringify(value));
const $ = id => document.getElementById(id);
function resetUiState() {
    Object.keys(state).forEach(key => delete state[key]);
    Object.assign(state, {
        stageDataSource: 'live', stageExecutionMode: 'auto', stageOneClickBusy: false,
        selectedSessionId: null, selectedSession: null, sessionRouteSummary: null,
        stageLatestResult: null, stageLatestRoute: null, stageLatestCapture: null,
        stageBestRound: null, stageRunLog: [], stageCalibrationPlan: null,
    });
    logs = [];
    savedProtocolCycle = 'off';
    routedSessionRecordCount = 0;
    routeQueryCalls = 0;
    automaticTabSwitchCalls = 0;
    backendRegressionCalls = 0;
    regressionRenderCalls = 0;
}
function resetDocument() {
    document = new FakeDocument();
    window.document = document;
    for (const id of [
        'test-plan', 'ss-protocol-cycle', 'protocol-cycle-panel', 'test-remark',
        'tof-stage-history-session', 'tof-stage-session-hint',
    ]) document.install(id);
}
function stageCalibrationRequest() { return clone(currentRequest); }
async function stageRequestSha256(value) { return JSON.stringify(value); }
function appendStageRunLog(message) { logs.push(String(message)); }
function persistSessionContext() {}
function setStageFlowStep(step, label, page, jobId) {
    stageFlowController().setStep(step, label, page, jobId);
}
async function requireLiveStageResources() {}
async function runVoltageCalibrationVisible() { return { success: true, completed: 6 }; }
function setStageCalibrationStatus() {}
function stageToast() {}
function stageBlock() {}
function renderStageFlowState() {}
function discardStageExecutionContext() { state.stageExecutionContext = null; }
function selectStageDataSource(source) { state.stageDataSource = source; }
function stageDataModeLabel() { return '实时新采'; }
function stageExecutionLabel() { return '自动实机'; }
async function buildStageCalibrationPlan() {}
async function analyzeStageRound() { analyzeCalls += 1; return { training_qualified: false }; }
async function querySessionRoutePayload() {
    routeQueryCalls += 1;
    return { range: { success: true, total: routedSessionRecordCount, items: [] }, legacy: {}, fast: {} };
}
function activateWorkbenchSubtab() { automaticTabSwitchCalls += 1; }
function syncStagePlanToMatrix() {}
function renderStageCalibration() { regressionRenderCalls += 1; }
function stageAdmissionView(result) {
    return {
        trainingQualified: result?.training_qualified === true,
        actualGroups: Number(result?.admission?.actual_complete_group_count || 0),
    };
}
function stageAdmissionIssueText() { return 'FIXTURE_TRAINING_BLOCKED'; }
function stageCoverageSatisfied() { return false; }
function nextStageLdCandidate() { return null; }
function recordStageRound() {}
function applyNextStageLdCandidate() {}
window.DebugMeasurePanel = { async openSession() {} };
window.API = {
    settings: {
        async toolProfileGet() {
            return { success: true, profile_id: 'fixture', profile: { slipway: { protocol_cycle: savedProtocolCycle } } };
        },
    },
    slipway: {
        async getStatus() { return { connected: true, reset_done: true, moving: false }; },
        async getTestStatus() { return { running: false }; },
    },
    tofPlatform: {
        async diagnoseStageCalibrationHistory(request) {
            backendRegressionCalls += 1;
            assert.strictEqual(request.history_session_id, 271);
            return {
                success: true, software_flow_completed: true, training_qualified: false,
                admission: { qualified: false, actual_complete_group_count: 45 },
                history: { actual_complete_group_count: 45 },
                plan: { repeat_count: 3, unique_positions_mm: [3000, 14000, 30000, 35000] },
                coverage: [{ stage_id: 'S0' }, { stage_id: 'S1' }, { stage_id: 'S2' }],
                stage_gate_boundaries: [
                    { status: 'H1_CANDIDATE_ONLY' },
                    { status: 'H1_CANDIDATE_ONLY' },
                    { status: 'H1_CANDIDATE_ONLY' },
                ],
                recursive_h1: [{ action: 'S0_TO_S1' }],
            };
        },
    },
};
"""

    postlude = r"""
function requestFixture(captureMode = 's0s1s2') {
    return {
        optical_blind_end_mm: 2000, reflectances: [10], repeat_count: 3,
        capture_mode: captureMode,
        stages: {
            s0: { points_mm: [3000, 5750, 8500, 11250, 14000] },
            s1: { points_mm: [12000, 16500, 21000, 25500, 30000] },
            s2: { points_mm: [28000, 29750, 31500, 33250, 35000] },
        },
    };
}

function automaticPointPlan() {
    const plan = buildStagePointPlan({
        blindEndMm: 2000, effectiveStartMm: 3000, pointsPerStage: 5,
        s0AnchorMm: 12000, s0RedundancyMm: 2000,
        s1AnchorMm: 28000, s1RedundancyMm: 2000,
        s2AnchorMm: 35000, s2RedundancyMm: 0,
    });
    assert.deepStrictEqual(plan.stages.s0.points_mm, [3000, 5750, 8500, 11250, 14000]);
    assert.deepStrictEqual(plan.stages.s1.points_mm, [12000, 16500, 21000, 25500, 30000]);
    assert.deepStrictEqual(plan.stages.s2.points_mm, [28000, 29750, 31500, 33250, 35000]);
    assert.deepStrictEqual(plan.unique_positions_mm,
        [3000, 5750, 8500, 11250, 12000, 14000, 16500, 21000, 25500,
            28000, 29750, 30000, 31500, 33250, 35000]);
    assert.ok(plan.unique_positions_mm.every(value => value > 2000));
    const labels = Object.fromEntries(plan.position_labels.map(item => [item.position_mm, item.labels]));
    assert.ok(labels[12000].includes('S0_ANCHOR') && labels[12000].includes('S1_START'));
    assert.ok(labels[28000].includes('S1_ANCHOR') && labels[28000].includes('S2_START'));

    const raised = buildStagePointPlan({
        blindEndMm: 3500, effectiveStartMm: 3000, pointsPerStage: 5,
        s0AnchorMm: 12000, s0RedundancyMm: 2000,
        s1AnchorMm: 28000, s1RedundancyMm: 2000,
        s2AnchorMm: 35000, s2RedundancyMm: 0,
    });
    assert.strictEqual(raised.effective_start_mm, 3501);
    assert.ok(raised.unique_positions_mm.every(value => value > 3500));
}
function biasReadbackSummaryGate() {
    const request = { stages: {
        s0: { candidate_ld_vbr: 11, apd_vbr: 120 },
        s1: { candidate_ld_vbr: 21, apd_vbr: 120 },
        s2: { candidate_ld_vbr: 60, apd_vbr: 120 },
    } };
    const frames = [];
    [11, 21, 60].forEach((ld, slot) => {
        frames.push({ op: 3, slot, channel: 0, rc: 0, pwm: 1000 + slot, fb: 120 });
        frames.push({ op: 3, slot, channel: 1, rc: 0, pwm: 2000 + slot, fb: ld });
        frames.push({ op: 7, slot, channel: 0, rc: 0, pwm: 1100 + slot, fb: 120 });
        frames.push({ op: 7, slot, channel: 1, rc: 0, pwm: 2100 + slot, fb: ld });
    });
    frames.push({ op: 6, slot: 0, channel: 0, rc: 0, pwm: 120, fb: 11 });
    frames.push({ op: 6, slot: 0, channel: 1, rc: 0, pwm: 250, fb: 10 });
    const evidence = summarizeBiasReadback(frames, request);
    assert.strictEqual(evidence.readback_count, 14);
    assert.strictEqual(evidence.saved_values_match, true);
    const mismatch = clone(frames);
    mismatch.find(item => item.op === 3 && item.slot === 1 && item.channel === 1).fb = 22;
    assert.throws(() => summarizeBiasReadback(mismatch, request), /保存值与本轮输入不一致/);
}
function installSlipwayPage(sessionId = 123) {
    const calls = { start: 0, stop: 0, mode: null, captureMode: null };
    const page = {
        testRunning: false, testMode: 'basic', slipwayConnected: true, slipwayResetDone: true,
        _activeDebugSessionId: null, _lastSessionId: null, segments: [],
        async updateStatus() {},
        switchMode(mode) { calls.mode = mode; this.testMode = mode; },
        syncTextareaFromSegments() {}, renderSegments() {},
        validateSegmentsAndSync() { return { valid: true, error: '' }; }, renderSegmentPreview() {},
        async refreshProtocolCyclePanel() {},
        _protocolCycleStages(mode) {
            return ({ s0: [0], s1: [1], s2: [2], s0s1: [0, 1], s0s1s2: [0, 1, 2] })[mode] || [];
        },
        async onProtocolCycleChanged(mode) { calls.captureMode = mode; savedProtocolCycle = mode; },
        saveUiStateToLocal() {},
        async startTest() {
            calls.start += 1;
            this.testRunning = true;
            this._activeDebugSessionId = sessionId;
            setTimeout(() => document.dispatchEvent(new FakeCustomEvent('backend:test_complete', {
                detail: { session_id: sessionId, result_count: 30, failed_points: [] },
            })), 0);
        },
        async stopTest() { calls.stop += 1; },
    };
    window.SlipwayPage = page;
    return { page, calls };
}

async function successfulLiveBridge() {
    resetUiState(); resetDocument(); navigation.length = 0;
    currentRequest = requestFixture();
    const allPositions = [...new Set(Object.values(currentRequest.stages).flatMap(x => x.points_mm))]
        .filter(value => value > currentRequest.optical_blind_end_mm).sort((a, b) => a - b);
    state.stageCalibrationPlan = { plan: { unique_positions_mm: clone(allPositions) } };
    stageFlowController().reset();
    const started = stageFlowController().start({ dataSource: 'live', executionMode: 'auto', sessionId: null });
    const { page, calls } = installSlipwayPage(123);

    await executeAutomaticLiveRound(currentRequest, started.jobId);

    assert.deepStrictEqual(navigation, ['slipway', 'tof_training_platform']);
    assert.strictEqual(calls.mode, 'advanced');
    assert.strictEqual(calls.captureMode, 's0s1s2');
    assert.strictEqual(calls.start, 1, '原 SlipwayPage.startTest 必须且只能调用一次');
    assert.strictEqual(state.selectedSessionId, 123);
    assert.strictEqual(stageFlowController().snapshot().sessionId, 123);
    assert.strictEqual(page.segments.length, 3, '1个反射率必须且只能生成3个原滑台高级流程');
    assert.deepStrictEqual(page.segments.slice(0, 3).map(item => ({
        reflectance: item.reflectance, start_pos: item.start_pos,
        end_pos: item.end_pos, step: item.step, samples: item.samples,
    })), [
        { reflectance: 10, start_pos: 3000, end_pos: 14000, step: 2750, samples: 3 },
        { reflectance: 10, start_pos: 12000, end_pos: 30000, step: 4500, samples: 3 },
        { reflectance: 10, start_pos: 28000, end_pos: 35000, step: 1750, samples: 3 },
    ]);
    const routedPositions = [...new Set(page.segments.flatMap(slipwaySegmentPositions))].sort((a, b) => a - b);
    assert.deepStrictEqual(routedPositions, allPositions, '三个原滑台流程展开后必须保持全部冻结点位');
}

async function nestedCompletionEventAccepted() {
    resetUiState(); resetDocument();
    stageFlowController().reset();
    const started = stageFlowController().start({ dataSource: 'live', executionMode: 'auto' });
    const page = { testRunning: true, _activeDebugSessionId: null, _lastSessionId: null };
    window.SlipwayPage = page;
    const waiter = createSlipwayCompletionWaiter(started.jobId, 2000, page,
        { expectedCommandCount: 135 });
    waiter.bindSession(777);
    setTimeout(() => document.dispatchEvent(new FakeCustomEvent('backend:test_complete', {
        detail: { payload: { result: { debug_session_id: 777, result_count: 135, failed_points: [] } } },
    })), 0);
    const complete = await waiter.promise;
    assert.strictEqual(complete.session_id, 777);
    assert.strictEqual(complete.result_count, 135);
    assert.strictEqual(complete.completion_source, 'BACKEND_EVENT');
}

async function missingCompletionEventUsesBoundSessionDatabase() {
    resetUiState(); resetDocument();
    stageFlowController().reset();
    const started = stageFlowController().start({ dataSource: 'live', executionMode: 'auto' });
    routedSessionRecordCount = 135;
    const page = { testRunning: false, _activeDebugSessionId: null, _lastSessionId: null };
    window.SlipwayPage = page;
    const waiter = createSlipwayCompletionWaiter(started.jobId, 2500, page,
        { expectedCommandCount: 135 });
    waiter.bindSession(888);
    const complete = await waiter.promise;
    assert.strictEqual(complete.session_id, 888);
    assert.strictEqual(complete.result_count, 135);
    assert.strictEqual(complete.completion_source, 'SESSION_DB_COUNT_FALLBACK');
}

async function manualConfigThenStartBridge() {
    resetUiState(); resetDocument(); navigation.length = 0;
    currentRequest = requestFixture();
    const allPositions = [...new Set(Object.values(currentRequest.stages).flatMap(x => x.points_mm))]
        .filter(value => value > currentRequest.optical_blind_end_mm).sort((a, b) => a - b);
    state.stageCalibrationPlan = { plan: { unique_positions_mm: clone(allPositions) } };
    state.stageExecutionMode = 'manual';
    stageFlowController().reset();
    const started = stageFlowController().start({
        dataSource: 'live', executionMode: 'manual', sessionId: null, roundIndex: 1,
    });
    const { calls } = installSlipwayPage(321);

    await beginManualLiveRound(currentRequest, started.jobId);
    assert.strictEqual(stageFlowController().snapshot().currentStep, 'calibration');
    await continueManualStageFlow();
    assert.strictEqual(stageFlowController().snapshot().currentStep, 'capture_ready');
    assert.strictEqual(stageFlowController().snapshot().status, 'WAIT_MANUAL');
    assert.strictEqual(calls.start, 0, '手动第2步只能配置高级计划，禁止启动滑台');
    assert.strictEqual(calls.mode, 'advanced');
    assert.strictEqual(calls.captureMode, 's0s1s2');

    await continueManualStageFlow();
    assert.strictEqual(calls.start, 1, '手动第3步才允许调用一次原 startTest');
    assert.strictEqual(stageFlowController().snapshot().status, 'COMPLETED');
}

async function automaticStartWithoutOldSessionAndDiagnosticClose() {
    resetUiState(); resetDocument(); navigation.length = 0;
    currentRequest = requestFixture('s0');
    state.selectedSessionId = 999;
    state.selectedSession = { id: 999 };
    stageFlowController().reset();
    analyzeCalls = 0;
    const productionExecute = executeAutomaticLiveRound;
    let executeCalls = 0;
    executeAutomaticLiveRound = async (_request, jobId) => {
        executeCalls += 1;
        assert.strictEqual(state.selectedSessionId, null, '实时任务启动前必须清除旧会话');
        assert.strictEqual(stageFlowController().snapshot().sessionId, null);
        assert.strictEqual(stageFlowController().snapshot().jobId, jobId);
    };
    await runStageOneClick();
    executeAutomaticLiveRound = productionExecute;
    assert.strictEqual(executeCalls, 1);
    assert.strictEqual(analyzeCalls, 0, '诊断采集不得调用门限训练/分析入口');
    assert.strictEqual(stageFlowController().snapshot().status, 'COMPLETED');
    assert.match(stageFlowController().snapshot().currentStepLabel, /DIAGNOSTIC_CAPTURE_COMPLETED/);
}

async function completeThreeStageCaptureEntersAnalysis() {
    resetUiState(); resetDocument(); navigation.length = 0;
    currentRequest = requestFixture('s0s1s2');
    stageFlowController().reset();
    analyzeCalls = 0;
    const productionExecute = executeAutomaticLiveRound;
    executeAutomaticLiveRound = async (_request, jobId) => {
        state.selectedSessionId = 271;
        stageFlowController().bindSession(271, jobId);
    };
    await runStageOneClick();
    executeAutomaticLiveRound = productionExecute;
    assert.strictEqual(analyzeCalls, 1,
        '完整S0/S1/S2采集结束后必须进入整理和覆盖分析，不能停在采集页');
}

async function backendSingleCallRegressionDoesNotDriveUiRoutes() {
    resetUiState(); resetDocument();
    currentRequest = requestFixture('s0s1s2');
    stageFlowController().reset();
    const result = await runStageRegressionBackend(currentRequest, 271);
    assert.strictEqual(backendRegressionCalls, 1,
        '一次回归只能提交一次后端综合分析调用');
    assert.strictEqual(routeQueryCalls, 0,
        '后台回归不得再由界面查询整份会话路由');
    assert.strictEqual(automaticTabSwitchCalls, 0,
        '后台回归不得通过自动切Tab驱动算法');
    assert.strictEqual(regressionRenderCalls, 1,
        '后台完整结果只允许统一渲染一次');
    assert.strictEqual(result.regression_execution.mode, 'BACKEND_SINGLE_CALL');
    assert.strictEqual(result.regression_execution.ui_route_queries, 0);
    assert.strictEqual(result.regression_execution.automatic_tab_switches, 0);
    assert.strictEqual(state.stageLatestRoute.counts.complete_groups, 45);
}

async function backendErrorClosesFlow() {
    resetUiState(); resetDocument(); navigation.length = 0;
    App.currentPageName = 'tof_training_platform';
    currentRequest = requestFixture();
    stageFlowController().reset();
    const productionExecute = executeAutomaticLiveRound;
    executeAutomaticLiveRound = async (_request, jobId) => {
        const page = { testRunning: true, _activeDebugSessionId: 456, _lastSessionId: null };
        window.SlipwayPage = page;
        const waiter = createSlipwayCompletionWaiter(jobId, 1000, page);
        setTimeout(() => document.dispatchEvent(new FakeCustomEvent('backend:test_error', {
            detail: { session_id: 456, message: 'SIMULATED_SLIPWAY_ERROR' },
        })), 0);
        return waiter.promise;
    };
    await runStageOneClick();
    executeAutomaticLiveRound = productionExecute;
    const result = stageFlowController().snapshot();
    assert.strictEqual(result.status, 'BLOCKED');
    assert.match(result.lastError, /SIMULATED_SLIPWAY_ERROR/);
}

async function stopCallsOriginalSlipwayStop() {
    resetUiState(); resetDocument();
    stageFlowController().reset();
    const started = stageFlowController().start({ dataSource: 'live', executionMode: 'auto' });
    const page = {
        testRunning: true, _activeDebugSessionId: 789, _lastSessionId: null, stopCalls: 0,
        async stopTest() { this.stopCalls += 1; },
    };
    window.SlipwayPage = page;
    const waiter = createSlipwayCompletionWaiter(started.jobId, 2000, page);
    setTimeout(() => stageFlowController().requestStop(), 10);
    await assert.rejects(waiter.promise, /用户停止滑台采集/);
    assert.strictEqual(page.stopCalls, 1, '停止请求必须调用原 SlipwayPage.stopTest');
}

(async () => {
    automaticPointPlan();
    biasReadbackSummaryGate();
    await successfulLiveBridge();
    await nestedCompletionEventAccepted();
    await missingCompletionEventUsesBoundSessionDatabase();
    await manualConfigThenStartBridge();
    await automaticStartWithoutOldSessionAndDiagnosticClose();
    await completeThreeStageCaptureEntersAnalysis();
    await backendSingleCallRegressionDoesNotDriveUiRoutes();
    await backendErrorClosesFlow();
    await stopCallsOriginalSlipwayStop();
    process.stdout.write('TOF_STAGE_LIVE_BRIDGE_EVENT_GATE_PASS\n');
})().catch(error => {
    console.error(error && error.stack ? error.stack : error);
    process.exitCode = 1;
});
"""

    controller_source = CONTROLLER_JS.read_text(encoding="utf-8")
    script = (
        prelude.replace("__CONTROLLER_SOURCE__", repr(controller_source))
        + "\n"
        + functions
        + "\n"
        + postlude
    )
    with tempfile.TemporaryDirectory(prefix="tof_stage_bridge_") as temp_dir:
        fixture = Path(temp_dir) / "event_gate.js"
        fixture.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            [node, str(fixture)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert "TOF_STAGE_LIVE_BRIDGE_EVENT_GATE_PASS" in completed.stdout


def test_stage_automatic_point_plan_backend_contract() -> None:
    """后端接受同一套自动点位，并保留全局锚点与三段原子采集标签。"""

    from core.tof_platform.stage_calibration_service import build_stage_calibration_plan

    request = {
        "optical_blind_end_mm": 2000,
        "reflectances": [10],
        "repeat_count": 3,
        "point_generation": {
            "mode": "EQUAL_INTERVAL_ENDPOINTS_V1",
            "points_per_stage": 5,
            "requested_effective_start_mm": 3000,
            "effective_start_mm": 3000,
            "unique_positions_mm": [
                3000, 5750, 8500, 11250, 12000, 14000, 16500, 21000,
                25500, 28000, 29750, 30000, 31500, 33250, 35000,
            ],
        },
        "stages": {
            "s0": {
                "anchor_mm": 12000, "redundancy_mm": 2000,
                "interval_start_mm": 3000, "interval_end_mm": 14000,
                "points_mm": [3000, 5750, 8500, 11250, 14000],
                "base_ld_vbr": 11, "candidate_ld_vbr": 11, "apd_vbr": 120,
            },
            "s1": {
                "anchor_mm": 28000, "redundancy_mm": 2000,
                "interval_start_mm": 12000, "interval_end_mm": 30000,
                "points_mm": [12000, 16500, 21000, 25500, 30000],
                "base_ld_vbr": 21, "candidate_ld_vbr": 21, "apd_vbr": 120,
            },
            "s2": {
                "anchor_mm": 35000, "redundancy_mm": 0,
                "interval_start_mm": 28000, "interval_end_mm": 35000,
                "points_mm": [28000, 29750, 31500, 33250, 35000],
                "base_ld_vbr": 60, "candidate_ld_vbr": 60, "apd_vbr": 120,
            },
        },
    }
    result = build_stage_calibration_plan(request)
    plan = result["plan"]
    assert result["success"] is True
    assert [stage["apd_vbr"] for stage in plan["stages"]] == [120, 120, 120]
    assert plan["unique_positions_mm"] == request["point_generation"]["unique_positions_mm"]
    assert plan["truth_group_count"] == 45
    assert all(group["force_stages"] == ["S0", "S1", "S2"] for group in plan["groups"])
    labels = {item["position_mm"]: item["labels"] for item in plan["position_labels"]}
    assert {"S0_ANCHOR", "S1_START"}.issubset(labels[12000])
    assert {"S1_ANCHOR", "S2_START"}.issubset(labels[28000])
    assert all(position > request["optical_blind_end_mm"] for position in plan["unique_positions_mm"])


def test_completed_command_progress_is_not_resumable() -> None:
    """命令级135/135完成时，15个真值点不能再制造假中断。"""

    import ast

    progress = {
        "mode": "plan",
        "resume_from": 15,
        "completed_points": 15,
        "measure_resume_from": 135,
        "total_points": 135,
        "total_steps": 135,
    }
    clears: list[bool] = []
    source = SLIPWAY_API_PY.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SLIPWAY_API_PY))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_slipway_test_get_progress_patch"
    )
    namespace = {
        "_slipway_resume_load": lambda _self: dict(progress),
        "_slipway_resume_total_points": lambda value: int(value.get("total_points") or 0),
        "_slipway_resume_save": (
            lambda _self, _progress=None, *, clear=False: clears.append(bool(clear))
        ),
    }
    executable = ast.Module(body=[function], type_ignores=[])
    exec(compile(executable, str(SLIPWAY_API_PY), "exec"), namespace)

    result = namespace["_slipway_test_get_progress_patch"](object())

    assert result == {"has_progress": False, "progress": {}, "can_resume": False}
    assert clears == [True]
