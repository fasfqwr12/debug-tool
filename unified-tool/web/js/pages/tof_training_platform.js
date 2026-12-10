/**
 * 统一 ToF 训练平台首版页面。
 * 页面编排采集准入、四类离线训练、公共 DLL 回放与发布门；算法始终位于后端。
 */
(function () {
    'use strict';

    const state = {
        busy: false, scanBusy: false, contractBusy: false, profileBusy: false, firmwareProfileExportBusy: false,
        firmwareProfileInstallBusy: false, firmwareProfileInstallPlan: null, firmwareProfileInstallResult: null,
        previewBusy: false, dryRunBusy: false, matrixSimulationBusy: false,
        matrixDeviceBusy: false, matrixPlanRequestJson: null, matrixPlanTruthGroups: [],
        captureFactsBusy: false,
        deviceSessionBusy: false, deviceSessionPlan: null, deviceSessionResult: null,
        captureFactsResult: null, captureFactsSimulationResult: null,
        captureFactsGeneratedWireB64: '', captureFactsWireFile: null,
        bound: false, inventoryGroups: [], validatedProfile: null,
        profileValidation: null, firmwareProfileExport: null, captureContract: null, capturePreview: null,
        slipwayDryRun: null, ingressResult: null, platformStatus: null,
        workbenchManifest: null, workbenchResponses: {}, workbenchBusy: new Set(),
        trainingResponses: {}, trainingBusy: new Set(),
        oneClickBusy: false, oneClickContractBusy: false, oneClickContract: null,
        oneClickPackage: null, oneClickResult: null,
        realEvidenceImportBusy: false,
        realEvidenceFiles: { TRAIN: null, VALIDATE: null },
        realEvidenceErrors: { TRAIN: null, VALIDATE: null },
        realEvidenceImportResult: null,
        datasetQualificationBusy: false, crossEndTraceBusy: false,
        datasetQualificationResult: null, crossEndTraceResult: null,
        dllTraceEnvelopes: [], dllTraceEnvelopeSource: null,
        selectedDllTraceEnvelopeIndex: -1, firmwareTraceEnvelope: null,
        firmwareTraceImportError: null, crossEndTraceMode: 'auto',
        activeTab: 'capture-admission', stageCalibrationPlan: null, stageCalibrationHistory: null,
        stageDataSource: 'live', stageExecutionMode: 'auto', stageOneClickBusy: false,
        stageRoundHistory: [], stageBestRound: null, stageRoundViewContextKey: null,
        stageFlowUnsubscribe: null,
        stageLatestResult: null, stageLatestRoute: null, stageLatestCapture: null,
        stageFrozenCaptureRequest: null, stageExecutionContext: null,
        stageCaptureWaiter: null,
        stageJobAuthorization: null,
        stageManualContext: null, stageSimulationContext: null, stageLastSimulation: null,
        stageAdvancedMounts: [],
        sessionBusy: false, sessionPreviewBusy: false,
        sessionRegressionBusy: false, regressionSessionId: null,
        /* 同一历史会话和同一参数在当前页面生命周期内只跑一次公共C。 */
        stageRegressionCache: new Map(),
        publicStagePolicySource: null, publicStagePolicyBusy: false,
        sessions: [], activeSession: null, selectedSession: null,
        selectedSessionId: null, selectedDatasetRole: 'TRAIN', sessionRouteSummary: null,
        sessionRejectedCount: 0, activeSubtabs: {
            'capture-admission': 'initial', 'signal-judge': 'training',
            'distance-model': 'fit', 'regression-release': 'dataset',
        },
        stageRunLog: [],
        activeFlowStep: 'data-capture', uiObserver: null, chromeFrame: 0,
    };
    const $ = id => document.getElementById(id);

    const TRACE_ENVELOPE_FIELDS = Object.freeze([
        'schema_version', 'identity', 'modules', 'final_result',
    ]);
    const TRACE_IDENTITY_FIELDS = Object.freeze([
        'frame_identity', 'stage_id', 'profile_hash', 'profile_version',
        'binary_sha256', 'build_id', 'abi_version', 'trace_schema_version',
    ]);
    const TRACE_CONTEXT_FIELDS = Object.freeze([
        'schema_version', 'frame_identity', 'stage_id', 'profile_hash',
        'profile_version', 'public_dll_sha256', 'firmware_sha256',
        'firmware_build_id', 'abi_version', 'trace_schema_version',
    ]);
    const TRACE_MODULES = Object.freeze([
        'FrameCanonicalizer', 'NearFieldGuard', 'WaveProcess', 'SignalJudge',
        'EnvironmentGate', 'TargetSelector', 'DistanceSolver', 'StagePolicy',
        'Compensation', 'Controller',
    ]);
    const REAL_EVIDENCE_MAX_FILE_BYTES = 64 * 1024 * 1024;
    const CAPTURE_FACTS_MAX_FILE_BYTES = 16 * 1024 * 1024;
    const CAPTURE_FACTS_DEVICE_CONFIRMATION =
        'AUTHORIZE_CAPTURE_FACTS_DEVICE_SESSION';
    const CAPTURE_MATRIX_CONFIRMATION = 'AUTHORIZE_CAPTURE_MATRIX_SESSION';
    const FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION = 2;
    const FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION = 1;
    const FIRMWARE_PROFILE_REVIEW_DECISION = 'APPROVED_FOR_READ_ONLY_FIRMWARE_PROVIDER';
    const FIRMWARE_PROFILE_REVIEW_CONFIRMATION =
        '我已核对目标、Profile SHA-256、CRC32 和版本，并批准安装只读固件 Provider';
    const FIRMWARE_PROFILE_INSTALL_REQUEST_SCHEMA_VERSION = 1;
    const FIRMWARE_PROFILE_INSTALL_CONFIRMATION =
        'AUTHORIZE_INSTALL_READ_ONLY_TOF_PROFILE_PROVIDER';
    const PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION =
        '我已核对三条跳段门限，并批准更新统一公共C的Profile参数源';
    const CAPTURE_MATRIX_TEMPLATE_FIELDS = Object.freeze([
        'schema_version', 'profile_snapshot_json', 'expected_profile_sha256',
        'expected_profile_crc32', 'expected_profile_version', 'version_chain',
        'ack_timeout_ms', 'stage_timeout_ms',
    ]);
    const CAPTURE_MATRIX_GROUP_FACT_FIELDS = Object.freeze([
        'truth_group_id', 'repeat_id', 'truth_mm', 'temperature_millic',
        'truth_source', 'temperature_source',
    ]);
    const CAPTURE_MATRIX_VERSION_CHAIN_FIELDS = Object.freeze([
        'device_model', 'mcu_uid', 'hardware_version', 'mcu_firmware_version',
        'fpga_version', 'protocol_version', 'host_version', 'public_c_version',
        'build_hash',
    ]);
    const CAPTURE_FACTS_CONTEXT_FIELDS = Object.freeze([
        'schema_version', 'profile_snapshot_json', 'expected_profile_sha256',
        'expected_profile_crc32', 'expected_profile_version', 'capture_plan',
        'version_chain', 'expected_request_id',
    ]);
    const CAPTURE_FACTS_SAFETY_FLAGS = Object.freeze([
        'command_sent', 'device_connected', 'slipway_moved', 'capture_started',
        'production_database_written', 'flash_written', 'training_started',
        'regression_started', 'release_eligible',
    ]);
    const STAGE_FLOW_STEPS = Object.freeze([
        ['parameter', '确认初始参数'], ['calibration', '三段电压标定'],
        ['capture', '滑台三段采集'], ['organize', '三段数据整理'],
        ['coverage', '覆盖分析'], ['training', '门限训练'],
        ['replay', '状态机回放'], ['compare', '轮次比较'],
    ]);
    const STAGE_FLOW_GUIDE = Object.freeze({
        history: {
            start: '左侧选择完整 S0/S1/S2 历史会话，确认盲区、反射率和关键边界后点击一键历史回放。',
            auto: '只读执行：生成计划 → 跳过电压 → 跳过滑台 → 整理会话 → 覆盖分析 → 训练三条门限 → 递归回放 → 写闭环记录。',
            idle: '下一步：先从左侧选择完整三段会话，再点“一键历史回放”。',
        },
        validation: {
            start: '左侧选择独立验证会话，确认它不是训练集后点击一键验证回放。',
            auto: '只读验证：跳过电压和滑台，只检查候选门限在独立数据上的覆盖、误跳和递归路径。',
            idle: '下一步：选择验证会话，或者先切回历史数据完成训练候选。',
        },
        simulation: {
            start: '仿真演练只验证控制流程：生成计划、模拟电压回执、跳滑台页、运行矩阵仿真、返回训练台。',
            auto: '仿真不连接设备、不移动滑台、不写正式库、不生成可发布门限；只检查按钮、跳页、状态栏和流程记录是否闭环。',
            idle: '下一步：选择“仿真演练”后点开始；不需要串口、滑台或历史会话。',
        },
        live: {
            auto: {
                start: '确认初始参数后点击一键自动执行；原滑台页会自动建立本轮实时会话。',
                auto: '真实联动：填写现有电压工具 → 等六路F8 → 跳转滑台高级模式 → 填计划并启动原测试 → 回绑新会话 → 回训练台分析。',
                idle: '下一步：连接串口、滑台和转靶并完成滑台复位；不需要预先选择旧会话。',
            },
            manual: {
                start: '点击开始手动流程；训练台会填好现有电压工具和滑台高级配置。',
                auto: '手动联动：完成电压后继续，脚本跳到滑台页填好计划；你点击原开始按钮，完成后回训练台继续。',
                idle: '下一步：连接并复位设备后点“开始手动流程”，无需预先选择会话。',
            },
        },
    });
    const STAGE_ACTIVE_STATUSES = new Set([
        'RUNNING', 'PAUSE_PENDING', 'PAUSED', 'WAIT_MANUAL', 'STOPPING',
    ]);

    const WORKBENCH_FACTS = [
        ['capture_scope', '采什么'],
        ['training_scope', '训练什么'],
        ['input_integrity', '输入完整性'],
        ['profile_parameters', '当前 Profile 参数'],
        ['candidate_delta', '候选 Delta'],
        ['replay_result', '回放结果'],
        ['blockers', '阻塞原因'],
    ];

    const OFFLINE_TRAINING_DOMAINS = new Set([
        'near-field', 'signal-judge', 'distance-model', 'compensation',
    ]);

    /* 七步流程与算法训练域一一对应，只导航既有入口，不复制后端算法或改变请求。 */
    const FLOW_STEPS = Object.freeze([
        {
            id: 'data-capture', number: '01', label: '试验编排与数据采集', domain: 'capture-admission',
            targetId: 'tof-stage-calibration-plan',
            goal: '排除物理盲区后，按三段关键边界自动生成等距原子采集矩阵',
            input: '物理盲区、有效起点、反射率、S0/S1/S2锚点、冗余、点数、重复次数与LD基准',
            output: '只读采集计划；每个有效位置强制S0/S1/S2',
        },
        {
            id: 'near-field', number: '02', label: 'S2盲区与前部杂散峰', domain: 'capture-admission',
            targetId: 'tof-training-status-near-field',
            goal: '在有效远距离完整S2波形中识别固定前部干扰峰，不采集物理盲区',
            input: '冻结硬件工作点下的S2远端自动等距点完整波形与坐标事实',
            output: 'S2静态搜索屏蔽候选及其未发布原因',
        },
        {
            id: 'stage-policy', number: '03', label: '三段硬件覆盖确认', domain: 'capture-admission',
            targetId: 'tof-stage-calibration-coverage',
            goal: '确认S0/S1覆盖不足、合理或过度；S2保持最高资源档',
            input: '同位置强制S0/S1/S2配对波形、锚点、冗余、LD基准和候选值',
            output: '覆盖结论、S0/S1正负20范围内的LD调整建议与H1递归路径',
        },
        {
            id: 'signal-judge', number: '04', label: '信号判别', domain: 'signal-judge',
            targetId: 'tof-training-status-signal-judge',
            goal: '用同一判别器区分真实、噪声、饱和可算和环境疑似候选',
            input: '候选峰、幅值/脉宽/信噪比/频率、饱和与环境标签',
            output: '判真门限/权重、原因码与独立分类验证结果',
        },
        {
            id: 'distance-fit', number: '05', label: '精度拟合', domain: 'distance-model',
            targetId: 'tof-training-status-distance-model',
            goal: '在信号判别和分段策略冻结后建立普通与饱和距离模型',
            input: '已判真候选、真值距离、阶段/产品/信号类别与特征版本',
            output: 'NORMAL / SATURATED 模型 Delta、残差与模型覆盖结论',
        },
        {
            id: 'environment-target', number: '06', label: '环境与目标选择', domain: 'compensation',
            targetId: 'tof-training-status-compensation',
            goal: '在基础模型冻结后补偿温压漂移并验证雨雾与 B/L 目标选择',
            input: '温度/电压网格、残差、判真候选、环境及 FIRST/LAST 模式',
            output: 'COMPENSATION Delta、环境门与 B/L 选择验证结果',
        },
        {
            id: 'regression-release', number: '07', label: '整体回归发布', domain: 'regression-release',
            targetId: 'tof-one-click-status',
            goal: '用独立数据回放完整状态机并受控生成可追溯候选参数',
            input: '冻结 Profile、四类训练 Delta、独立 T1/V1、跨端 Trace 与 F1',
            output: '候选 Profile/C99 包、回归结论、阻塞项与发布资格',
        },
    ]);

    /* 固定命令条只转发到既有按钮，避免产生第二套 API、事件或业务顺序。 */
    const FLOW_COMMANDS = Object.freeze({
        'data-capture': {
            primary: { label: '生成等距计划', targetId: 'tof-stage-calibration-build' },
            secondary: { label: '刷新准入事实', selector: '[data-tof-workbench-refresh="capture-admission"]' },
            next: '设置物理盲区、反射率和三段关键边界，其余点自动等距生成',
        },
        'distance-fit': {
            primary: { label: '执行精度拟合', selector: '[data-tof-training-run="distance-model"]' },
            secondary: { label: '刷新模型事实', selector: '[data-tof-workbench-refresh="distance-model"]' },
            next: '导入普通 / 饱和矩阵并执行离线拟合',
        },
        'near-field': {
            primary: { label: '历史H1回放', targetId: 'tof-stage-calibration-history' },
            secondary: { label: '生成等距计划', targetId: 'tof-stage-calibration-build' },
            next: '在有效远距离S2完整波形中确认固定前部干扰峰',
        },
        'signal-judge': {
            primary: { label: '执行判别训练', selector: '[data-tof-training-run="signal-judge"]' },
            secondary: { label: '刷新判别事实', selector: '[data-tof-workbench-refresh="signal-judge"]' },
            next: '导入候选特征与标签并训练判别门限',
        },
        'stage-policy': {
            primary: { label: '历史H1回放', targetId: 'tof-stage-calibration-history' },
            secondary: { label: '生成等距计划', targetId: 'tof-stage-calibration-build' },
            next: '确认覆盖后才冻结LD，并进入信号判别和分段门限训练',
        },
        'environment-target': {
            primary: { label: '执行补偿训练', selector: '[data-tof-training-run="compensation"]' },
            secondary: { label: '刷新环境事实', selector: '[data-tof-workbench-refresh="compensation"]' },
            next: '导入温压网格并验证环境与目标选择依赖',
        },
        'regression-release': {
            primary: { label: '执行一键闭环', targetId: 'tof-run-one-click-closure' },
            secondary: { label: '刷新发布事实', selector: '[data-tof-workbench-refresh="regression-release"]' },
            next: '汇合 T1 / V1 / Trace / F1 后执行整体回归',
        },
    });

    /* 一级01只保留四类工作内容；采集、协议和Profile技术区继续作为隐藏资源复用。 */
    const SUBTAB_LAYOUTS = Object.freeze({
        'capture-admission': [
            ['initial', '1 初始参数'], ['coverage', '2 数据与覆盖分析'],
            ['training', '3 门限训练与同步'], ['history', '4 闭环记录'],
        ],
        'signal-judge': [['training', '判别训练'], ['evidence', '参数与证据']],
        'distance-model': [['fit', '普通/饱和拟合'], ['compensation', '温度/电压补偿']],
        'regression-release': [
            ['dataset', '数据资格'], ['trace', '跨端Trace'],
            ['closure', '一键软件闭环'], ['replay', '状态机回放'], ['gate', '发布门禁'],
        ],
    });

    const DOMAIN_MAIN_TAB = Object.freeze({
        'near-field': 'capture-admission', 'stage-policy': 'capture-admission',
        'compensation': 'distance-model',
    });

    const DOMAIN_SUBTAB = Object.freeze({
        'capture-admission': 'initial', 'near-field': 'coverage',
        'stage-policy': 'training', 'signal-judge': 'training',
        'distance-model': 'fit', 'compensation': 'compensation',
        'regression-release': 'dataset',
    });

    /* 一级01的四个子Tab共享同一分段业务域，不再跳到盲区或Profile独立页面。 */
    const SUBTAB_DOMAIN = Object.freeze({
        'capture-admission': Object.freeze({
            initial: 'capture-admission', coverage: 'capture-admission',
            training: 'capture-admission', history: 'capture-admission',
        }),
        'distance-model': Object.freeze({ compensation: 'compensation' }),
    });

    const SUBTAB_FLOW_STEP = Object.freeze({
        'capture-admission': Object.freeze({
            initial: 'data-capture', coverage: 'stage-policy',
            training: 'stage-policy', history: 'stage-policy',
        }),
        'signal-judge': Object.freeze({ training: 'signal-judge', evidence: 'signal-judge' }),
        'distance-model': Object.freeze({ fit: 'distance-fit', compensation: 'environment-target' }),
        'regression-release': Object.freeze({
            dataset: 'regression-release', trace: 'regression-release',
            closure: 'regression-release', replay: 'regression-release', gate: 'regression-release',
        }),
    });

    const FLOW_STEP_SUBTAB = Object.freeze({
        'data-capture': 'initial', 'near-field': 'coverage',
        'stage-policy': 'training', 'signal-judge': 'training',
        'distance-fit': 'fit', 'environment-target': 'compensation',
        'regression-release': 'dataset',
    });

    const WORKBENCH_FALLBACK_DOMAINS = [
        {
            id: 'capture-admission', label: '采集/导入与数据准入', operation: 'capture-admission.read',
            capture_scope: '新采同组原子 S0/S1/S2 FrameBundle；导入时保留 StageConfigSnapshot、VersionChain、Profile 与真值坐标。H0/H1 只用于诊断。',
            training_scope: '本域只做完整性、来源和 TRAIN/VALIDATE/FINAL_TEST 隔离准入，不在页面训练算法。',
            input_requirements: ['FrameBundle(S0/S1/S2)', 'StageConfigSnapshot', 'VersionChain', 'Profile identity', 'dataset_role + truth coordinate'],
            profile_sections: ['STAGE_RUNTIME'], delta_kind: 'ADMISSION_ARTIFACT / 无算法参数 Delta',
            replay_scope: '离线事务预演与 DataRouter 准入事实；不创建真实 T1。',
            default_blockers: ['真实 T1 必须由获授权的新三段原子采集产生', 'V1/F1 尚未执行'],
        },
        {
            id: 'near-field', label: '盲区/近端保护', operation: 'near-field.read',
            capture_scope: '采集近端边界、前盖/桌面、有效近目标与动态尾迹样本，覆盖 S0/S1/S2 和产品模式。',
            training_scope: '训练/标定近端保护参数；验证盲区、协议最小输出、物理 skip/delay、逻辑窗口和动态尾迹保护保持独立。',
            input_requirements: ['T1 三段波形', '真实距离/姿态标签', '物理时序快照', '产品与 Profile 身份'],
            profile_sections: ['STAGE_RUNTIME', 'NEAR_FIELD'], delta_kind: 'NEAR_FIELD Delta',
            replay_scope: '公共 NearFieldGuard 输出和保护原因回放；不得由 UI 重判。',
            default_blockers: ['等待已准入近端训练输入', '缺少真实近端 T1/V1 覆盖'],
        },
        {
            id: 'signal-judge', label: '信号判别', operation: 'signal-judge.read',
            capture_scope: '采集有目标、无目标、弱信号、饱和、雨雾/前缀散射及干扰三段波形。',
            training_scope: '固定消费 NearFieldGuard → WaveProcess → SignalJudge → EnvironmentGate 事实；B/L 只消费已判真候选。',
            input_requirements: ['T1 三段波形与标签', '候选/特征有效位', '环境标签', 'feature_schema_version'],
            profile_sections: ['WAVE_PROCESS', 'SIGNAL_JUDGE', 'ENVIRONMENT', 'STAGE_FEATURES'], delta_kind: 'SIGNAL_JUDGE / ENVIRONMENT Delta',
            replay_scope: '回放公共判真状态、原因码和环境门，不在 JavaScript/Python 重做找峰或判真。',
            default_blockers: ['等待公共 C 候选特征和受控标签', '独立 V1 信号类别覆盖未闭合'],
        },
        {
            id: 'stage-policy', label: '分段策略', operation: 'stage-policy.read',
            capture_scope: '采集可触发 ACCEPT/RETRY/跳段/NO_TARGET 的同组三段序列与五维策略输入。',
            training_scope: 'S0=ACCEPT/RETRY/GOTO_S1/GOTO_S2；S1=ACCEPT/RETRY/GOTO_S2；S2=ACCEPT/RETRY/NO_TARGET。',
            input_requirements: ['判真后候选', '五维归一化特征及有效位', '累加 Trace', '同组 S0→S1→S2 标签'],
            profile_sections: ['STAGE_POLICY', 'ACCUMULATION', 'REFINE', 'STAGE_FEATURES'], delta_kind: 'STAGE_POLICY STP1 Delta',
            replay_scope: '公共 DLL RangeController Trace；强制采集只显示 would_action，不执行跳段。',
            default_blockers: ['合成 STP1 不等于真实 T1/V1/F1', '候选 Delta 默认不可发布'],
        },
        {
            id: 'distance-model', label: '精度拟合（普通/饱和）', operation: 'distance-model.read',
            capture_scope: '按产品、S0/S1/S2、普通/饱和信号类采集独立距离与反射率矩阵。',
            training_scope: '按 product_mode + stage_id + signal_class + feature_schema_version 路由拟合；页面不计算距离。',
            input_requirements: ['T1 真值距离', '判真后模型输入特征', '普通/饱和标签', '独立 V1 距离矩阵'],
            profile_sections: ['REFINE', 'STAGE_FEATURES', 'MODELS'], delta_kind: 'NORMAL / SATURATED MODEL Delta',
            replay_scope: '分别显示 model_coverage、distance_valid 和 output_range，不把三者合并。',
            default_blockers: ['等待普通/饱和训练矩阵', '真实普通/饱和 T1/V1 未汇合'],
        },
        {
            id: 'compensation', label: '温度/电压补偿', operation: 'compensation.read',
            capture_scope: '采集温度/电压网格下的三段波形、真值距离、实际温度和调频/调压现场量。',
            training_scope: '仅由后端拟合温度/电压补偿及适用域；不在页面拼接补偿公式。',
            input_requirements: ['T1 温度/电压矩阵', '实际现场量', '距离模型身份', '独立 V1'],
            profile_sections: ['STAGE_RUNTIME', 'COMPENSATION'], delta_kind: 'COMPENSATION Delta',
            replay_scope: '显示补偿前后后端回放事实、适用域和越界阻塞。',
            default_blockers: ['等待基础模型身份和温压训练网格', '真实温度/电压覆盖与 V1 未完成'],
        },
        {
            id: 'regression-release', label: '整体回归与发布', operation: 'regression-release.read',
            capture_scope: '汇合同身份 T1、独立 V1、授权 F1 与同组 S0→S1→S2 Trace。',
            training_scope: '本域不训练；聚焦检查 Profile + Delta + 公共 C 回放 + 资格链并生成发布阻塞事实。',
            input_requirements: ['冻结 Profile/Delta 身份', 'T1/V1/F1 证据', '公共 DLL/固件版本链', '完整 Controller Trace'],
            profile_sections: ['ALL FROZEN SECTIONS', 'MODELS'], delta_kind: '汇合后的只读候选 Delta 集',
            replay_scope: '汇合后只跑一次聚焦集成门；失败只重跑失败影响面。',
            default_blockers: ['WAIT_AUTH', '训练器缺口与真实 T1/V1/F1 尚未闭合', '设备/Flash/发布授权未提供'],
        },
    ];

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function setRunStatus(text, kind) {
        const element = $('tof-run-status');
        if (!element) return;
        element.textContent = text || '';
        element.className = ('tof-status ' + (kind || '')).trim();
    }

    function setIngressStatus(text, kind) {
        const element = $('tof-ingress-status');
        if (!element) return;
        element.textContent = text || '';
        element.className = ('tof-ingress-status ' + (kind || '')).trim();
    }

    function firstValue(...values) {
        return values.find(value => value !== undefined && value !== null && value !== '');
    }

    function objectValue(source, keys) {
        if (!source || typeof source !== 'object') return undefined;
        for (const key of keys) {
            if (source[key] !== undefined && source[key] !== null) return source[key];
        }
        return undefined;
    }

    function displayItem(value) {
        if (value == null || value === '') return '--';
        if (typeof value !== 'object') return String(value);
        const code = firstValue(value.code, value.reason_code, value.field, value.name);
        const message = firstValue(value.message, value.reason, value.detail, value.suggestion);
        if (code && message && String(code) !== String(message)) return code + '：' + message;
        return String(firstValue(message, code, JSON.stringify(value)));
    }

    function displayList(value) {
        if (Array.isArray(value)) return value.length ? value.map(displayItem).join('；') : '--';
        if (value && typeof value === 'object') {
            const entries = Object.entries(value);
            return entries.length ? entries.map(([key, item]) => key + '：' + displayItem(item)).join('；') : '--';
        }
        return displayItem(value);
    }

    function flowStep(stepId = state.activeFlowStep) {
        return FLOW_STEPS.find(item => item.id === stepId) || FLOW_STEPS[0];
    }

    /* 侧栏七步是唯一业务导航；旧 Tab 只保留为内部面板路由。 */
    const DOMAIN_FLOW_STEP = Object.freeze({
        'capture-admission': 'data-capture',
        'distance-model': 'distance-fit',
        'near-field': 'near-field',
        'signal-judge': 'signal-judge',
        'stage-policy': 'stage-policy',
        'compensation': 'environment-target',
        'regression-release': 'regression-release',
    });

    function statusTone(value) {
        const text = String(value || '').toUpperCase();
        if (/BLOCKED|FAILED|FAIL\b|ERROR|REJECT|MISMATCH|MISSING|UNAVAILABLE/.test(text)) return 'bad';
        if (/NOT_RUN|NOT_READY|NOT_BOUND|NOT_CREATED|NOT_GENERATED|UNVERIFIED|WAIT|PENDING|SYNTHETIC|READ_ONLY/.test(text)) return 'warn';
        if (/READY|COMPLETE|DONE|PASS|MATCH|QUALIFIED|AVAILABLE/.test(text)) return 'good';
        return 'info';
    }

    function setTone(element, baseClass, tone) {
        if (!element) return;
        element.className = (baseClass + ' tone-' + tone).trim();
    }

    function qualificationFacts() {
        const imported = state.realEvidenceImportResult || {};
        const qualified = firstValue(
            imported.qualification_result?.qualification,
            imported.qualification_result,
            imported.qualification,
        ) || {};
        return firstValue(
            state.oneClickResult?.qualification,
            qualified,
            state.platformStatus?.qualification,
        ) || {};
    }

    function qualificationPassed(value) {
        const text = String(value || '').toUpperCase();
        if (!text || /NOT_|BLOCK|FAIL|REJECT|WAIT|UNVERIFIED/.test(text)) return false;
        return /PASS|READY|QUALIFIED|COMPLETE|CREATED/.test(text);
    }

    function flowStepTone(stepId) {
        const trainingTone = domainId => {
            const result = state.trainingResponses[domainId];
            if (!result) return 'warn';
            const status = String(result.status || '').toUpperCase();
            return result.success === false || /BLOCK|FAIL|ERROR|REJECT/.test(status)
                ? 'bad' : 'good';
        };
        if (stepId === 'data-capture') {
            const values = [state.captureContract, state.slipwayDryRun, state.capturePreview]
                .filter(Boolean);
            const failed = state.ingressResult?.success === false || values.some(item =>
                item?.success === false || /BLOCK|FAIL|ERROR|REJECT/.test(
                    String(item?.status || '').toUpperCase(),
                )
            );
            if (failed) return 'bad';
            return state.slipwayDryRun?.success === true && state.validatedProfile
                ? 'good' : 'warn';
        }
        if (stepId === 'distance-fit') return trainingTone('distance-model');
        if (stepId === 'near-field') return trainingTone('near-field');
        if (stepId === 'signal-judge') return trainingTone('signal-judge');
        if (stepId === 'stage-policy') return trainingTone('stage-policy');
        if (stepId === 'environment-target') return trainingTone('compensation');
        if (stepId === 'regression-release') {
            if (state.oneClickResult?.release_eligible === true) return 'good';
            if (!state.oneClickResult) return 'warn';
            return state.oneClickResult.success === false ? 'bad' : 'warn';
        }
        return 'warn';
    }

    function compactIdentity(value, fallback = '--') {
        const text = String(value || fallback);
        return text.length > 18 ? text.slice(0, 8) + '…' + text.slice(-8) : text;
    }

    /* 顶部状态单元固定保留标签，只替换数值，避免刷新时破坏仪器化结构。 */
    function setTopState(id, value, tone) {
        const root = $(id);
        const valueNode = root?.querySelector('.tof-state-value');
        if (valueNode) valueNode.textContent = String(value);
        setTone(root, 'tof-state-pill', tone);
    }

    function flowCommandTarget(command) {
        if (!command) return null;
        return command.targetId ? $(command.targetId) : document.querySelector(command.selector || '');
    }

    function runFlowCommand(kind) {
        const command = FLOW_COMMANDS[state.activeFlowStep]?.[kind];
        const target = flowCommandTarget(command);
        if (!target || target.disabled) return;
        target.click();
    }

    function renderFlowCommands(statusText, blockers, releaseEligible) {
        const commands = FLOW_COMMANDS[state.activeFlowStep] || FLOW_COMMANDS['data-capture'];
        const resultCode = String(statusText || 'NOT_REFRESHED')
            .split(/[\n/：:]/)[0].trim() || 'NOT_REFRESHED';
        const resultNode = $('tof-command-result');
        if (resultNode) resultNode.textContent = resultCode;
        setTone(resultNode?.parentElement, 'tof-command-result', statusTone(statusText));
        if ($('tof-command-blocker')) {
            $('tof-command-blocker').textContent = '阻塞：' + (blockers[0] || '无新增阻塞');
        }
        const nextText = '下一动作：' + commands.next;
        if ($('tof-command-next')) $('tof-command-next').textContent = nextText;
        if ($('tof-side-next-action')) $('tof-side-next-action').textContent = commands.next;

        for (const kind of ['secondary', 'primary']) {
            const button = $('tof-command-' + kind);
            const command = commands[kind];
            const target = flowCommandTarget(command);
            if (!button) continue;
            button.textContent = command.label;
            button.disabled = !target || target.disabled;
            button.title = target?.title || ('转发既有操作：' + command.label);
        }

        const releaseGate = $('tof-side-release')?.closest('.tof-side-release-gate');
        releaseGate?.classList.toggle('is-eligible', releaseEligible);
        if ($('tof-side-gate-reason')) {
            $('tof-side-gate-reason').textContent = releaseEligible
                ? 'T1 / V1 / Trace / F1 已闭合'
                : 'T1 / V1 / Trace / F1 未闭合';
        }
    }

    function activeEvidenceBlockers() {
        const blockers = [];
        const response = state.workbenchResponses[state.activeTab];
        const responseBlockers = firstValue(response?.blockers, response?.payload?.blockers, []);
        if (Array.isArray(responseBlockers)) blockers.push(...responseBlockers.map(displayItem));
        else if (responseBlockers) blockers.push(displayItem(responseBlockers));
        if (state.activeFlowStep === 'regression-release') {
            const releaseValues = firstValue(state.oneClickResult?.release_blockers, state.oneClickResult?.blockers, []);
            if (Array.isArray(releaseValues)) blockers.push(...releaseValues.map(displayItem));
            else if (releaseValues) blockers.push(displayItem(releaseValues));
            blockers.push(...realEvidenceLocalBlockers());
            const traceValues = firstValue(state.crossEndTraceResult?.blockers, state.crossEndTraceResult?.issues, []);
            if (Array.isArray(traceValues)) blockers.push(...traceValues.map(displayItem));
            else if (traceValues) blockers.push(displayItem(traceValues));
        }
        if (!state.validatedProfile) blockers.push('PROFILE_NOT_BOUND：尚未校验权威 Profile');
        if (state.oneClickResult?.release_eligible !== true) blockers.push('RELEASE_FALSE：T1/V1/Trace/F1 尚未全部闭合');
        blockers.push('WAIT_AUTH：设备、滑台、正式数据库与 Flash 写入保持禁用');
        return Array.from(new Set(blockers.filter(Boolean))).slice(0, 6);
    }

    function renderInstrumentChrome() {
        const step = flowStep();
        const domain = workbenchDomain(state.activeTab);
        const qualification = qualificationFacts();
        const runtime = firstValue(
            state.oneClickResult?.runtime_identity,
            state.oneClickContract?.fixed_runtime,
            state.platformStatus?.runtime,
            {},
        );
        const runtimeSha = firstValue(runtime.dll_sha256, runtime.runtime_dll_sha256, state.platformStatus?.dll_sha256);
        const runtimeReady = Boolean(firstValue(runtimeSha, runtime.dll_path, state.platformStatus?.runtime_available));
        const profileHash = firstValue(
            state.oneClickResult?.candidate_profile?.content_sha256,
            state.validatedProfile?.expectedProfileSha256,
        );
        const candidate = firstValue(
            state.oneClickResult?.candidate_profile?.content_sha256,
            state.platformStatus?.delta?.sha256,
            state.oneClickResult?.profile_binding?.candidate_assembly_sha256,
        );
        const releaseEligible = state.oneClickResult?.release_eligible === true;
        const sourceStatus = $(step.targetId) || $('tof-workbench-status-' + state.activeTab);
        const statusText = sourceStatus?.textContent?.trim() || 'NOT_REFRESHED / 等待后端事实';

        setTopState('tof-top-device', '未授权', 'warn');
        setTopState('tof-top-data', state.ingressResult ? '已准入' : '待准入', state.ingressResult ? 'good' : 'warn');
        setTopState('tof-top-profile', profileHash ? '已绑定' : '未绑定', profileHash ? 'good' : 'warn');
        setTopState('tof-top-runtime', runtimeReady ? 'READY' : '检查中', runtimeReady ? 'good' : 'info');
        setTopState('tof-top-task', step.number + ' ' + step.label, flowStepTone(step.id));

        document.querySelectorAll('[data-tof-flow-step]').forEach(button => {
            const active = button.dataset.tofFlowStep === step.id;
            button.setAttribute('aria-current', active ? 'step' : 'false');
            button.classList.remove('tone-good', 'tone-warn', 'tone-bad', 'tone-info');
            button.classList.add('tone-' + flowStepTone(button.dataset.tofFlowStep));
        });

        if ($('tof-side-step')) $('tof-side-step').textContent = step.number + ' · ' + step.label;
        if ($('tof-side-domain')) $('tof-side-domain').textContent = domain?.label || state.activeTab;
        if ($('tof-current-task-title')) $('tof-current-task-title').textContent = step.number + ' · ' + step.label + ' / ' + (domain?.label || state.activeTab);
        if ($('tof-current-task-detail')) $('tof-current-task-detail').textContent = statusText;
        if ($('tof-step-goal')) $('tof-step-goal').textContent = step.goal;
        if ($('tof-step-input')) $('tof-step-input').textContent = step.input;
        if ($('tof-step-output')) $('tof-step-output').textContent = step.output;
        const sideStatus = $('tof-side-status');
        if (sideStatus) sideStatus.textContent = statusText;
        setTone(sideStatus, 'tof-side-status', statusTone(statusText));
        if ($('tof-side-runtime')) $('tof-side-runtime').textContent = runtimeReady ? compactIdentity(runtimeSha || runtime.dll_path, 'READY') : 'NOT_READY';
        if ($('tof-side-profile')) $('tof-side-profile').textContent = profileHash ? compactIdentity(profileHash) : 'NOT_BOUND';
        if ($('tof-side-role')) $('tof-side-role').textContent = state.ingressResult ? 'READ_ONLY_DIAGNOSTIC' : 'NOT_QUALIFIED';
        if ($('tof-side-t1')) $('tof-side-t1').textContent = displayItem(qualification.T1 || 'NOT_RUN');
        if ($('tof-side-v1')) $('tof-side-v1').textContent = displayItem(qualification.V1 || 'NOT_RUN');
        if ($('tof-side-f1')) $('tof-side-f1').textContent = displayItem(qualification.F1 || 'NOT_RUN');
        if ($('tof-side-candidate')) $('tof-side-candidate').textContent = candidate ? compactIdentity(candidate) : 'NOT_GENERATED';
        if ($('tof-side-release')) $('tof-side-release').textContent = String(releaseEligible);
        const blockerRoot = $('tof-side-blockers');
        const blockers = activeEvidenceBlockers();
        if (blockerRoot) blockerRoot.innerHTML = blockers.map(item => '<li>' + esc(item) + '</li>').join('');
        renderFlowCommands(statusText, blockers, releaseEligible);
    }

    function scheduleInstrumentChrome() {
        if (state.chromeFrame) return;
        const schedule = typeof requestAnimationFrame === 'function'
            ? requestAnimationFrame : callback => setTimeout(callback, 0);
        state.chromeFrame = schedule(() => {
            state.chromeFrame = 0;
            renderInstrumentChrome();
        });
    }

    function markFlowSection(stepId, ...elementIds) {
        for (const id of elementIds) {
            const section = $(id)?.closest('.tof-section');
            if (section) section.dataset.tofFlowScope = stepId;
        }
    }

    function applyFlowVisibility() {
        document.querySelectorAll('.tof-section[data-tof-flow-scope]').forEach(section => {
            const scopes = String(section.dataset.tofFlowScope || '').split(',').map(value => value.trim());
            section.hidden = !scopes.includes(state.activeFlowStep);
        });
    }

    function enhanceSections() {
        document.querySelectorAll('.tof-section').forEach((section, index) => {
            const head = Array.from(section.children).find(child => child.classList?.contains('tof-section-head'));
            if (!head || head.querySelector('.tof-section-toggle')) return;
            const toggle = document.createElement('button');
            toggle.type = 'button';
            toggle.className = 'tof-section-toggle';
            const initiallyCollapsed = section.classList.contains('is-collapsed');
            toggle.textContent = initiallyCollapsed ? '展开' : '收起';
            toggle.setAttribute('aria-expanded', String(!initiallyCollapsed));
            toggle.addEventListener('click', () => {
                const collapsed = section.classList.toggle('is-collapsed');
                toggle.textContent = collapsed ? '展开' : '收起';
                toggle.setAttribute('aria-expanded', String(!collapsed));
            });
            head.appendChild(toggle);
        });
        document.querySelectorAll('.tof-tab-overview').forEach(overview => {
            const head = overview.querySelector('.tof-tab-overview-head');
            if (!head || head.querySelector('.tof-inline-action')) return;
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'tof-inline-action';
            button.textContent = '查看参数与证据';
            button.setAttribute('aria-expanded', 'false');
            button.addEventListener('click', () => {
                const expanded = overview.classList.toggle('is-expanded');
                button.textContent = expanded ? '收起参数与证据' : '查看参数与证据';
                button.setAttribute('aria-expanded', String(expanded));
            });
            head.appendChild(button);
        });
    }

    function activateFlowStep(stepId, scroll = true) {
        const step = flowStep(stepId);
        state.activeFlowStep = step.id;
        const mainTab = DOMAIN_MAIN_TAB[step.domain] || step.domain;
        activateWorkbenchSubtab(
            mainTab,
            FLOW_STEP_SUBTAB[step.id] || DOMAIN_SUBTAB[step.domain],
            false,
            true
        );
        applyFlowVisibility();
        renderInstrumentChrome();
        if (!scroll) return;
        const schedule = typeof requestAnimationFrame === 'function'
            ? requestAnimationFrame : callback => setTimeout(callback, 0);
        schedule(() => {
            const target = $(step.targetId);
            const section = target?.closest('.tof-section');
            if (section) {
                section.hidden = false;
                section.classList.remove('is-collapsed');
                const toggle = section.querySelector(':scope > .tof-section-head .tof-section-toggle');
                if (toggle) { toggle.textContent = '收起'; toggle.setAttribute('aria-expanded', 'true'); }
            }
            (section || target)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
    }

    function initializeInstrumentWorkbench() {
        /*
         * 采集页优先呈现日常操作链。这里只移动既有 DOM 节点，不复制节点、不改变
         * 任何事件 ID；Profile、契约和原始数据仍保留为后续支撑区。
         */
        const capturePanel = $('tof-tab-capture-admission');
        const captureOverview = capturePanel?.querySelector(':scope > .tof-tab-overview');
        const matrixWorkspace = capturePanel?.querySelector(':scope > .tof-matrix-workspace');
        const deviceSession = capturePanel?.querySelector(':scope > .tof-device-session');
        if (capturePanel && matrixWorkspace) {
            capturePanel.prepend(matrixWorkspace);
            if (deviceSession) matrixWorkspace.after(deviceSession);
            if (captureOverview) (deviceSession || matrixWorkspace).after(captureOverview);
        }
        capturePanel?.querySelectorAll(':scope > .tof-section').forEach(section => {
            section.dataset.tofFlowScope = 'data-capture';
            if (!section.classList.contains('tof-matrix-workspace')) section.classList.add('is-collapsed');
        });
        const stageCalibration = $('tof-stage-calibration-plan');
        if (stageCalibration) {
            stageCalibration.dataset.tofFlowScope = 'data-capture,near-field,stage-policy';
            stageCalibration.classList.remove('is-collapsed');
        }
        markFlowSection('distance-fit', 'tof-training-status-distance-model');
        markFlowSection('near-field', 'tof-training-status-near-field');
        markFlowSection('signal-judge', 'tof-training-status-signal-judge');
        markFlowSection('stage-policy', 'tof-workflow');
        markFlowSection('environment-target', 'tof-training-status-compensation');
        const releasePanel = $('tof-tab-regression-release');
        releasePanel?.querySelectorAll(':scope > .tof-section').forEach(section => {
            section.dataset.tofFlowScope = 'regression-release';
        });
        enhanceSections();
        const flowButtons = Array.from(document.querySelectorAll('[data-tof-flow-step]'));
        flowButtons.forEach(button => {
            button.addEventListener('click', () => activateFlowStep(button.dataset.tofFlowStep));
            /* 纵向步骤轨同时支持上下键；左右键兼容窄屏横向步骤轨。 */
            button.addEventListener('keydown', event => {
                const index = flowButtons.indexOf(button);
                let next = null;
                if (event.key === 'ArrowDown' || event.key === 'ArrowRight') next = (index + 1) % flowButtons.length;
                else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') next = (index - 1 + flowButtons.length) % flowButtons.length;
                else if (event.key === 'Home') next = 0;
                else if (event.key === 'End') next = flowButtons.length - 1;
                if (next == null) return;
                event.preventDefault();
                activateFlowStep(flowButtons[next].dataset.tofFlowStep, false);
                flowButtons[next].focus();
            });
        });
        $('tof-primary-shortcut')?.addEventListener('click', () => activateFlowStep('regression-release'));
        $('tof-command-primary')?.addEventListener('click', () => runFlowCommand('primary'));
        $('tof-command-secondary')?.addEventListener('click', () => runFlowCommand('secondary'));
        const main = document.querySelector('.tof-main');
        if (main && !state.uiObserver && typeof MutationObserver !== 'undefined') {
            state.uiObserver = new MutationObserver(scheduleInstrumentChrome);
            state.uiObserver.observe(main, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class'] });
        }
        applyFlowVisibility();
        renderInstrumentChrome();
    }

    function boundedJson(value, limit = 1800) {
        let text;
        try { text = typeof value === 'string' ? value : JSON.stringify(value, null, 2); }
        catch (error) { text = displayItem(value); }
        if (!text) return '--';
        return text.length > limit ? text.slice(0, limit) + '\n…（仅截断页面显示）' : text;
    }

    function normalizedSectionName(value) {
        return String(value || '').replace(/[^A-Za-z0-9]/g, '').toUpperCase();
    }

    function findProfileSections(root, names) {
        if (!root || typeof root !== 'object') return {};
        const targets = new Map(names.map(name => [normalizedSectionName(name), name]));
        const found = {};
        const queue = [{ value: root, depth: 0 }];
        const seen = new WeakSet();
        let visited = 0;
        while (queue.length && visited < 3000 && Object.keys(found).length < targets.size) {
            const current = queue.shift();
            const value = current.value;
            if (!value || typeof value !== 'object' || seen.has(value)) continue;
            seen.add(value);
            visited += 1;
            for (const [key, item] of Object.entries(value)) {
                const requested = targets.get(normalizedSectionName(key));
                if (requested && found[requested] === undefined) found[requested] = item;
                if (current.depth < 6 && item && typeof item === 'object') {
                    queue.push({ value: item, depth: current.depth + 1 });
                }
            }
        }
        return found;
    }

    function workbenchDomains() {
        const domains = state.workbenchManifest?.domains;
        return Array.isArray(domains) && domains.length ? domains : WORKBENCH_FALLBACK_DOMAINS;
    }

    function workbenchDomain(domainId) {
        return workbenchDomains().find(item => item.id === domainId) ||
            WORKBENCH_FALLBACK_DOMAINS.find(item => item.id === domainId);
    }

    function profileParametersFact(domain) {
        if (!state.validatedProfile) {
            return 'NOT_BOUND\n待权威 Profile 内存校验后自动注入 SHA-256 / CRC32 / version / snapshot。\n期望 section：' +
                displayList(domain?.profile_sections || []);
        }
        const identity = [
            'sha256=' + state.validatedProfile.expectedProfileSha256,
            'crc32=' + state.validatedProfile.expectedProfileCrc32,
            'version=' + state.validatedProfile.expectedProfileVersion,
        ].join('\n');
        const sections = findProfileSections(
            state.validatedProfile.parsedSnapshot,
            Array.isArray(domain?.profile_sections) ? domain.profile_sections : []
        );
        const sectionText = Object.keys(sections).length
            ? boundedJson(sections, 1200)
            : 'section scope=' + displayList(domain?.profile_sections || []) + '\n当前校验服务未返回该域参数明细；保持身份绑定。';
        return identity + '\n' + sectionText;
    }

    function workbenchResponsePayload(response) {
        if (!response || typeof response !== 'object') return {};
        return response.payload && typeof response.payload === 'object' ? response.payload : response;
    }

    function firstWorkbenchFact(response, key, aliases = []) {
        const payload = workbenchResponsePayload(response);
        const facts = response?.facts && typeof response.facts === 'object' ? response.facts : {};
        const payloadFacts = payload?.facts && typeof payload.facts === 'object' ? payload.facts : {};
        return firstValue(facts[key], payloadFacts[key], ...aliases.map(alias => firstValue(facts[alias], payloadFacts[alias], payload?.[alias])));
    }

    function domainEvidence(domainId, response) {
        const payload = workbenchResponsePayload(response);
        if (domainId === 'capture-admission') {
            return {
                input: {
                    profile_bound: Boolean(state.validatedProfile),
                    capture_contract: state.captureContract?.status || 'NOT_RUN',
                    dry_run_package: state.slipwayDryRun?.status || 'NOT_RUN',
                    transaction_preview: state.capturePreview?.status || 'NOT_RUN',
                    inventory_scan: state.ingressResult ? 'READ_ONLY_RESULT_AVAILABLE' : 'NOT_RUN',
                },
                replay: firstValue(state.capturePreview, payload?.capture_preview, payload?.replay_result),
            };
        }
        if (domainId === 'regression-release' && state.oneClickResult) {
            return {
                delta: firstValue(
                    state.oneClickResult.candidate_profile,
                    state.oneClickResult.profile_binding,
                ),
                replay: firstValue(
                    state.oneClickResult.recursive_replay,
                    state.oneClickResult.steps?.['dll-replay'],
                ),
                input: firstValue(
                    state.oneClickResult.training_dataset,
                    state.oneClickResult.input_summary,
                ),
            };
        }
        if (domainId === 'stage-policy' || domainId === 'regression-release') {
            const current = state.platformStatus || payload;
            return {
                delta: firstValue(current?.delta, payload?.delta, payload?.candidate_delta),
                replay: firstValue(current?.recursive_replay, payload?.recursive_replay, payload?.replay_result),
                input: firstValue(payload?.input_integrity, current?.qualification),
            };
        }
        return {
            delta: firstValue(payload?.candidate_delta, payload?.delta),
            replay: firstValue(payload?.replay_result, payload?.replay, payload?.recursive_replay),
            input: firstValue(payload?.input_integrity, payload?.admission, payload?.qualification),
        };
    }

    function blockersFact(domain, response) {
        const payload = workbenchResponsePayload(response);
        const values = [];
        const serviceBlockers = firstValue(response?.blockers, payload?.blockers, payload?.issues);
        if (serviceBlockers !== undefined) values.push(displayList(serviceBlockers));
        if (response?.status === 'SERVICE_NOT_AVAILABLE') {
            values.push('SERVICE_NOT_AVAILABLE：' + displayItem(response?.expected_provider));
        }
        if (Array.isArray(domain?.default_blockers)) values.push(...domain.default_blockers);
        values.push('安全门：device/command/slipway/capture/database/Flash/release 均为 false');
        return values.filter(Boolean).join('\n');
    }

    function renderWorkbenchDomain(domainId) {
        const domain = workbenchDomain(domainId);
        const root = $('tof-workbench-facts-' + domainId);
        if (!domain || !root) return;
        const response = state.workbenchResponses[domainId];
        const evidence = domainEvidence(domainId, response);
        const facts = {
            capture_scope: firstWorkbenchFact(response, 'capture_scope') || domain.capture_scope,
            training_scope: firstWorkbenchFact(response, 'training_scope') || domain.training_scope,
            input_integrity: firstWorkbenchFact(response, 'input_integrity') || evidence.input || {
                status: response?.status || 'NOT_REFRESHED', required: domain.input_requirements || [],
            },
            profile_parameters: firstWorkbenchFact(response, 'profile_parameters') || profileParametersFact(domain),
            candidate_delta: firstWorkbenchFact(response, 'candidate_delta') || evidence.delta || (domain.delta_kind + '：NOT_AVAILABLE'),
            replay_result: firstWorkbenchFact(response, 'replay_result') || evidence.replay || (domain.replay_scope + '\nstatus=NOT_RUN'),
            blockers: blockersFact(domain, response),
        };
        root.innerHTML = WORKBENCH_FACTS.map(([key, label]) =>
            '<article class="tof-fact-card ' + (key === 'blockers' ? 'blockers' : '') + '">' +
            '<h3>' + esc(label) + '</h3><p>' + esc(boundedJson(facts[key])) + '</p></article>'
        ).join('');

        const status = $('tof-workbench-status-' + domainId);
        if (status) {
            const name = response?.status || 'NOT_REFRESHED';
            const provider = response?.provider || response?.expected_provider || domain.operation;
            status.textContent = name + ' / provider=' + displayItem(provider) +
                ' / READ_ONLY / device_connected=false / flash_written=false / release_eligible=false';
            const good = response?.service_available === true && response?.success !== false;
            status.className = 'tof-workbench-status ' + (good ? 'good' : (response ? 'warn' : ''));
        }
    }

    function renderAllWorkbenchDomains() {
        for (const domain of workbenchDomains()) renderWorkbenchDomain(domain.id);
    }

    function subtabExists(mainTab, subtabId) {
        return (SUBTAB_LAYOUTS[mainTab] || []).some(([id]) => id === subtabId);
    }

    function subtabDomain(mainTab, subtabId) {
        return SUBTAB_DOMAIN[mainTab]?.[subtabId] || mainTab;
    }

    function markSubtabSection(element, owner, section) {
        if (!element) return;
        element.dataset.tofSubtabOwner = owner;
        element.dataset.tofSubtabSection = section;
    }

    function initializeSubtabSections() {
        const capture = $('tof-tab-capture-admission');
        /* 一级01主体自身始终可见；旧技术区只通过“高级配置”抽屉人工查看。 */
        markSubtabSection(capture?.querySelector(':scope > .tof-tab-overview'), 'capture-admission', 'support');
        capture?.querySelectorAll(':scope > .tof-section').forEach(section => {
            if (section.id !== 'tof-stage-calibration-plan') {
                markSubtabSection(section, 'capture-admission', 'support');
            }
        });

        const signal = $('tof-tab-signal-judge');
        markSubtabSection(signal?.querySelector(':scope > .tof-tab-overview'), 'signal-judge', 'evidence');
        markSubtabSection($('tof-training-status-signal-judge')?.closest('.tof-section'), 'signal-judge', 'training');

        const distance = $('tof-tab-distance-model');
        markSubtabSection(distance?.querySelector(':scope > .tof-tab-overview'), 'distance-model', 'fit');
        markSubtabSection($('tof-training-status-distance-model')?.closest('.tof-section'), 'distance-model', 'fit');

        const regression = $('tof-tab-regression-release');
        markSubtabSection($('tof-real-evidence-status')?.closest('.tof-section'), 'regression-release', 'dataset');
        markSubtabSection($('tof-dataset-qualification-status')?.closest('.tof-section'), 'regression-release', 'dataset');
        markSubtabSection($('tof-cross-end-trace-status')?.closest('.tof-section'), 'regression-release', 'trace');
        markSubtabSection($('tof-one-click-status')?.closest('.tof-section'), 'regression-release', 'closure');
        markSubtabSection($('tof-recursive-status')?.closest('.tof-section'), 'regression-release', 'replay');
        markSubtabSection(regression?.querySelector(':scope > .tof-section:last-of-type'), 'regression-release', 'gate');
    }

    function renderSubtabs(mainTab, activeSubtab) {
        const root = $('tof-subtabs');
        if (!root) return;
        const layout = SUBTAB_LAYOUTS[mainTab] || [];
        root.dataset.tofSubtabOwner = mainTab;
        root.innerHTML = layout.map(([id, label]) => {
            const active = id === activeSubtab;
            return '<button class="tof-subtab' + (active ? ' active' : '') + '" type="button" role="tab"' +
                ' data-tof-subtab="' + esc(id) + '" aria-selected="' + String(active) + '"' +
                ' tabindex="' + (active ? '0' : '-1') + '">' + esc(label) + '</button>';
        }).join('');
    }

    function applySubtabVisibility(mainTab, activeSubtab) {
        let visiblePanel = mainTab;
        if (mainTab === 'capture-admission' && activeSubtab === 'near-field') visiblePanel = 'near-field';
        else if (mainTab === 'capture-admission' && activeSubtab === 'stage-policy') visiblePanel = 'stage-policy';
        else if (mainTab === 'distance-model' && activeSubtab === 'compensation') visiblePanel = 'compensation';
        document.querySelectorAll('[data-tof-tab-panel]').forEach(panel => {
            panel.hidden = panel.dataset.tofTabPanel !== visiblePanel;
        });
        document.querySelectorAll('[data-tof-subtab-owner]').forEach(element => {
            if (element.id === 'tof-subtabs') return;
            const owned = element.dataset.tofSubtabOwner === mainTab;
            const mountedInAdvanced = Boolean(element.closest('#tof-stage-config-slot'));
            element.classList.toggle(
                'is-subtab-hidden',
                owned && element.dataset.tofSubtabSection !== activeSubtab && !mountedInAdvanced
            );
        });
        if (mainTab === 'capture-admission') {
            document.querySelectorAll('[data-tof-stage-section]').forEach(section => {
                section.hidden = section.dataset.tofStageSection !== activeSubtab;
            });
        }
    }

    function activateWorkbenchSubtab(mainTab, requestedSubtab, focus = false, preserveFlow = false) {
        const fallback = SUBTAB_LAYOUTS[mainTab]?.[0]?.[0];
        const activeSubtab = subtabExists(mainTab, requestedSubtab) ? requestedSubtab : fallback;
        if (!activeSubtab) return;
        const domainId = subtabDomain(mainTab, activeSubtab);
        state.activeSubtabs[mainTab] = activeSubtab;
        state.activeTab = domainId;
        if (!preserveFlow) {
            state.activeFlowStep = SUBTAB_FLOW_STEP[mainTab]?.[activeSubtab] ||
                DOMAIN_FLOW_STEP[domainId] || 'data-capture';
        }
        document.querySelectorAll('[data-tof-tab]').forEach(button => {
            const active = button.dataset.tofTab === mainTab;
            button.setAttribute('aria-selected', String(active));
            button.tabIndex = active ? 0 : -1;
            if (active && focus) button.focus();
        });
        renderSubtabs(mainTab, activeSubtab);
        applySubtabVisibility(mainTab, activeSubtab);
        renderWorkbenchDomain(domainId);
        applyFlowVisibility();
        applySubtabVisibility(mainTab, activeSubtab);
        renderInstrumentChrome();
    }

    function activateWorkbenchTab(domainId, focus = false, preserveFlow = false) {
        if (!workbenchDomain(domainId)) return;
        const mainTab = DOMAIN_MAIN_TAB[domainId] || domainId;
        const requestedSubtab = DOMAIN_SUBTAB[domainId] || state.activeSubtabs[mainTab];
        activateWorkbenchSubtab(mainTab, requestedSubtab, focus, preserveFlow);
    }

    async function refreshWorkbenchDomain(domainId) {
        if (!workbenchDomain(domainId) || state.workbenchBusy.has(domainId)) return;
        state.workbenchBusy.add(domainId);
        const buttons = Array.from(document.querySelectorAll('[data-tof-workbench-refresh="' + domainId + '"]'));
        buttons.forEach(button => { button.disabled = true; });
        const status = $('tof-workbench-status-' + domainId);
        if (status) { status.textContent = 'READING_BACKEND_FACTS / 只读；不会启动扫描、训练、回归或设备动作'; status.className = 'tof-workbench-status'; }
        try {
            const context = {
                schema_version: 1,
                profile_identity: state.validatedProfile ? {
                    expected_profile_sha256: state.validatedProfile.expectedProfileSha256,
                    expected_profile_crc32: state.validatedProfile.expectedProfileCrc32,
                    expected_profile_version: state.validatedProfile.expectedProfileVersion,
                } : null,
                execution_policy: {
                    read_only: true, allow_device: false, allow_capture: false,
                    allow_database_scan: false, allow_training: false,
                    allow_regression: false, allow_flash: false, allow_release: false,
                },
            };
            const response = await API.tofPlatform.readWorkbenchDomain(domainId, context);
            state.workbenchResponses[domainId] = response?.result && typeof response.result === 'object' ? response.result : response;
        } catch (error) {
            state.workbenchResponses[domainId] = {
                success: false, status: 'SERVICE_NOT_AVAILABLE', service_available: false,
                expected_provider: workbenchDomain(domainId)?.operation,
                blockers: [{ code: 'WORKBENCH_READ_FAILED', detail: error?.message || String(error) }],
            };
        } finally {
            state.workbenchBusy.delete(domainId);
            buttons.forEach(button => { button.disabled = false; });
            renderWorkbenchDomain(domainId);
        }
    }

    async function loadWorkbenchManifest() {
        try {
            const response = await API.tofPlatform.workbenchManifest();
            const payload = response?.result && typeof response.result === 'object' ? response.result : response;
            if (payload?.success && Array.isArray(payload.domains) && payload.domains.length === 7) {
                state.workbenchManifest = payload;
            }
        } catch (error) {
            state.workbenchManifest = null;
        }
        renderAllWorkbenchDomains();
    }

    function unwrapApiResult(response) {
        return response?.result && typeof response.result === 'object'
            ? response.result : response;
    }

    function setTrainingStatus(domainId, text, kind = '') {
        const element = $('tof-training-status-' + domainId);
        if (!element) return;
        element.textContent = text || '';
        element.className = ('tof-ingress-status ' + kind).trim();
    }

    function trainingRequestTemplate(domainId, contractPayload) {
        const contract = contractPayload?.contract || contractPayload || {};
        const explicit = firstValue(
            contract.request_template,
            contract.example_request,
            contract.request_example,
        );
        if (explicit && typeof explicit === 'object') return explicit;
        return {
            schema_version: 1,
            domain_id: domainId,
            dataset_role: 'TRAIN',
            profile_identity: state.validatedProfile ? {
                expected_profile_sha256: state.validatedProfile.expectedProfileSha256,
                expected_profile_crc32: state.validatedProfile.expectedProfileCrc32,
                expected_profile_version: state.validatedProfile.expectedProfileVersion,
            } : null,
            admission_identity: {
                admission_artifact_sha256: null,
                dataset_manifest_sha256: null,
            },
            observations: [],
            constraints: {},
        };
    }

    async function loadTrainingTemplate(domainId) {
        if (!OFFLINE_TRAINING_DOMAINS.has(domainId) || state.trainingBusy.has(domainId)) return;
        state.trainingBusy.add(domainId);
        setTrainingStatus(domainId, 'READING_CONTRACT / 不启动训练或设备动作');
        try {
            const response = unwrapApiResult(await API.tofPlatform.trainingContract(domainId));
            if (!response || response.success === false) {
                throw new Error(displayList(response?.blockers || response?.error || '训练契约不可用'));
            }
            const editor = $('tof-training-request-' + domainId);
            if (editor) editor.value = JSON.stringify(
                trainingRequestTemplate(domainId, response.contract), null, 2
            );
            state.trainingResponses[domainId] = { contract: response.contract };
            setTrainingStatus(domainId, 'CONTRACT_READY / 请导入或填写已准入训练数据', 'good');
        } catch (error) {
            setTrainingStatus(domainId, 'BLOCKED / ' + (error?.message || String(error)), 'bad');
        } finally {
            state.trainingBusy.delete(domainId);
        }
    }

    async function importTrainingRequest(domainId, file) {
        if (!OFFLINE_TRAINING_DOMAINS.has(domainId) || !file) return;
        try {
            const text = await file.text();
            const parsed = JSON.parse(text);
            if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
                throw new Error('训练文件根节点必须是 JSON 对象');
            }
            const editor = $('tof-training-request-' + domainId);
            if (editor) editor.value = JSON.stringify(parsed, null, 2);
            setTrainingStatus(domainId, 'INPUT_IMPORTED / 尚未训练；不会自动写库或发布', 'good');
        } catch (error) {
            setTrainingStatus(domainId, 'IMPORT_BLOCKED / ' + (error?.message || String(error)), 'bad');
        }
    }

    function renderTrainingResult(domainId, response) {
        const output = $('tof-training-result-' + domainId);
        if (output) output.textContent = boundedJson(response, 16000);
        const success = response?.success !== false && !String(response?.status || '').includes('BLOCKED');
        setTrainingStatus(
            domainId,
            (response?.status || (success ? 'TRAINING_COMPLETE' : 'TRAINING_BLOCKED')) +
                ' / release_eligible=false / T1=' + displayItem(response?.qualification?.T1 || 'UNVERIFIED'),
            success ? 'good' : 'bad',
        );
        state.trainingResponses[domainId] = response;
        state.workbenchResponses[domainId] = {
            success,
            status: response?.status || 'TRAINING_COMPLETE',
            service_available: true,
            provider: 'core.tof_platform.training_execution_service.run_offline_training',
            payload: firstValue(response?.result, response),
            blockers: response?.blockers,
        };
        renderWorkbenchDomain(domainId);
    }

    async function runOfflineTraining(domainId) {
        if (!OFFLINE_TRAINING_DOMAINS.has(domainId) || state.trainingBusy.has(domainId)) return;
        const editor = $('tof-training-request-' + domainId);
        let request;
        try {
            request = JSON.parse(editor?.value || '');
            if (!request || Array.isArray(request) || typeof request !== 'object') {
                throw new Error('训练请求根节点必须是 JSON 对象');
            }
        } catch (error) {
            setTrainingStatus(domainId, 'INPUT_REJECTED / ' + (error?.message || String(error)), 'bad');
            return;
        }
        state.trainingBusy.add(domainId);
        document.querySelectorAll('[data-tof-training-run="' + domainId + '"]').forEach(
            button => { button.disabled = true; }
        );
        setTrainingStatus(domainId, 'TRAINING / 仅离线搜索与拟合；无设备和正式数据库副作用');
        try {
            const response = unwrapApiResult(await API.tofPlatform.runTraining(domainId, request));
            renderTrainingResult(domainId, response || { success: false, status: 'EMPTY_RESPONSE' });
        } catch (error) {
            renderTrainingResult(domainId, {
                success: false,
                status: 'TRAINING_BLOCKED',
                blockers: [{ code: 'TRAINING_API_FAILED', detail: error?.message || String(error) }],
                release_eligible: false,
            });
        } finally {
            state.trainingBusy.delete(domainId);
            document.querySelectorAll('[data-tof-training-run="' + domainId + '"]').forEach(
                button => { button.disabled = false; }
            );
        }
    }

    function setOneClickStatus(text, kind = '') {
        const element = $('tof-one-click-status');
        if (!element) return;
        element.textContent = text || '';
        element.className = ('tof-ingress-status ' + kind).trim();
    }

    function oneClickObject(value, name) {
        if (!value || Array.isArray(value) || typeof value !== 'object') {
            throw new Error(name + '必须是 JSON 对象');
        }
        return value;
    }

    function parseOneClickEditor() {
        let value;
        try { value = JSON.parse($('tof-one-click-request')?.value || ''); }
        catch (error) { throw new Error('一键闭环请求 JSON 无法解析：' + error.message); }
        return oneClickObject(value, '一键闭环请求根节点');
    }

    function cloneJson(value) {
        return value == null ? value : JSON.parse(JSON.stringify(value));
    }

    function requestFromOneClickPackage(value) {
        const root = oneClickObject(value, '闭环包根节点');
        const candidates = [
            root.request, root.one_click_request, root.closure_request,
            root.request_template, root,
        ];
        for (const item of candidates) {
            if (item && !Array.isArray(item) && typeof item === 'object' &&
                    ('profile_snapshot_json' in item || 'bundle_manifests' in item)) {
                return cloneJson(item);
            }
        }
        throw new Error('闭环包中没有 request/one_click_request 或一键请求顶层字段');
    }

    function nonEmptyArray(...values) {
        return values.find(value => Array.isArray(value) && value.length) || [];
    }

    function oneClickInputBlockers(request) {
        const blockers = [];
        const required = Array.isArray(state.oneClickContract?.required_top_level_fields)
            ? state.oneClickContract.required_top_level_fields : [
                'schema_version', 'profile_snapshot_json', 'profile_identity',
                'bundle_manifests', 'route_context', 'training_requests',
                'stage_policy_labels', 'stage_policy_search_spaces',
                'replay_selector', 'replay_options',
            ];
        const missing = required.filter(name => !(name in request));
        if (missing.length) blockers.push('TOP_LEVEL_MISSING：' + missing.join(', '));
        if (!String(request.profile_snapshot_json || '').trim()) blockers.push('PROFILE_SNAPSHOT_MISSING：缺权威 Profile 原文');
        if (!request.profile_identity || typeof request.profile_identity !== 'object') blockers.push('PROFILE_IDENTITY_MISSING：缺 SHA/CRC/version');
        if (!Array.isArray(request.bundle_manifests) || !request.bundle_manifests.length) blockers.push('BUNDLE_MANIFESTS_MISSING：至少需要一组原子 S0/S1/S2');
        const training = request.training_requests;
        for (const domainId of OFFLINE_TRAINING_DOMAINS) {
            if (!training?.[domainId] || !Array.isArray(training[domainId].observations) || !training[domainId].observations.length) {
                blockers.push('TRAINING_INPUT_MISSING：' + domainId + ' 缺 observations');
            }
        }
        if (!Array.isArray(request.stage_policy_labels) || !request.stage_policy_labels.length) blockers.push('STAGE_POLICY_LABELS_MISSING：缺分段动作标签');
        if (!request.stage_policy_search_spaces || typeof request.stage_policy_search_spaces !== 'object' || !Object.keys(request.stage_policy_search_spaces).length) blockers.push('STAGE_POLICY_SEARCH_SPACE_MISSING：缺 S0/S1/S2 参数搜索空间');
        return blockers;
    }

    function renderOneClickBlockers(values) {
        const element = $('tof-one-click-blockers');
        if (!element) return;
        const blockers = Array.isArray(values) ? values : (values ? [values] : []);
        element.innerHTML = blockers.length
            ? '<strong>当前阻塞：</strong><ul>' + blockers.map(item => '<li>' + esc(displayItem(item)) + '</li>').join('') + '</ul>'
            : '<strong style="color:#86efac">软件输入已闭合：</strong>可执行固定 DLL 离线闭环；真实 T1/V1/F1 仍保持独立门禁。';
    }

    function renderOneClickSummary(rows) {
        const element = $('tof-one-click-summary');
        if (!element) return;
        element.innerHTML = rows.map(([name, value]) =>
            '<dt>' + esc(name) + '</dt><dd>' + esc(displayItem(value)) + '</dd>'
        ).join('');
    }

    function renderOneClickRequest(request, blockers) {
        const fixed = state.oneClickContract?.fixed_runtime || {};
        const observations = request?.training_requests || {};
        renderOneClickSummary([
            ['请求状态', blockers.length ? 'INPUT_INCOMPLETE' : 'REQUEST_READY'],
            ['Profile', (request?.profile_identity?.content_sha256 || '--') + ' / v' + displayItem(request?.profile_identity?.profile_version)],
            ['三段事务组', Array.isArray(request?.bundle_manifests) ? request.bundle_manifests.length : 0],
            ['训练观测', Array.from(OFFLINE_TRAINING_DOMAINS).map(id => id + '=' + (observations[id]?.observations?.length || 0)).join('；')],
            ['分段标签', Array.isArray(request?.stage_policy_labels) ? request.stage_policy_labels.length : 0],
            ['固定 DLL', (fixed.dll_path || '--') + ' / ' + (fixed.dll_sha256 || '--')],
            ['发布资格', 'false / 软件闭环不替代 T1、V1、F1'],
        ]);
        renderOneClickBlockers(blockers);
    }

    async function ensureOneClickContract(overwriteEditor = false) {
        if (state.oneClickContract) {
            if (overwriteEditor && state.oneClickContract.request_template && $('tof-one-click-request')) {
                $('tof-one-click-request').value = JSON.stringify(state.oneClickContract.request_template, null, 2);
                const request = parseOneClickEditor();
                const blockers = oneClickInputBlockers(request);
                renderOneClickRequest(request, blockers);
                setOneClickStatus('CONTRACT_READY / 固定 DLL 不允许页面覆盖；请导入数据或汇集当前 Tab', 'good');
            }
            return state.oneClickContract;
        }
        if (state.oneClickContractBusy) return null;
        state.oneClickContractBusy = true;
        const button = $('tof-load-one-click-contract');
        if (button) button.disabled = true;
        setOneClickStatus('READING_CONTRACT / 只读取 DTO 与固定 DLL 身份');
        try {
            const response = unwrapApiResult(await API.tofPlatform.oneClickClosureContract());
            if (!response || response.success === false) throw new Error(displayList(response?.blockers || response?.error || '一键契约不可用'));
            state.oneClickContract = response;
            const editor = $('tof-one-click-request');
            if (editor && (overwriteEditor || !editor.value.trim())) editor.value = JSON.stringify(response.request_template || {}, null, 2);
            if (editor?.value.trim()) {
                const request = parseOneClickEditor();
                renderOneClickRequest(request, oneClickInputBlockers(request));
            }
            setOneClickStatus('CONTRACT_READY / caller_can_override=false / 尚未执行算法', 'good');
            return response;
        } catch (error) {
            setOneClickStatus('CONTRACT_BLOCKED / ' + (error?.message || String(error)), 'bad');
            renderOneClickBlockers([{ code: 'ONE_CLICK_CONTRACT_FAILED', detail: error?.message || String(error) }]);
            return null;
        } finally {
            state.oneClickContractBusy = false;
            if (button) button.disabled = false;
        }
    }

    async function importOneClickPackage(file) {
        if (!file) return;
        try {
            const parsed = JSON.parse(await file.text());
            const request = requestFromOneClickPackage(parsed);
            state.oneClickPackage = parsed;
            if ($('tof-one-click-request')) $('tof-one-click-request').value = JSON.stringify(request, null, 2);
            const blockers = oneClickInputBlockers(request);
            renderOneClickRequest(request, blockers);
            setOneClickStatus((blockers.length ? 'PACKAGE_IMPORTED_WITH_GAPS' : 'PACKAGE_READY') + ' / 尚未执行后端', blockers.length ? 'bad' : 'good');
        } catch (error) {
            setOneClickStatus('IMPORT_BLOCKED / ' + (error?.message || String(error)), 'bad');
            renderOneClickBlockers([{ code: 'ONE_CLICK_PACKAGE_INVALID', detail: error?.message || String(error) }]);
        }
    }

    function currentOneClickPackageRequest() {
        if (!state.oneClickPackage) return {};
        try { return requestFromOneClickPackage(state.oneClickPackage); } catch (error) { return {}; }
    }

    async function assembleOneClickRequest() {
        const contract = await ensureOneClickContract(false);
        if (!contract) return;
        let current = {};
        try { if ($('tof-one-click-request')?.value.trim()) current = parseOneClickEditor(); }
        catch (error) { current = {}; }
        const imported = currentOneClickPackageRequest();
        const request = {
            ...cloneJson(contract.request_template || {}),
            ...cloneJson(imported),
            ...cloneJson(current),
        };
        if (state.validatedProfile) {
            request.profile_snapshot_json = state.validatedProfile.snapshotJson;
            request.profile_identity = {
                content_sha256: state.validatedProfile.expectedProfileSha256,
                content_crc32: state.validatedProfile.expectedProfileCrc32,
                profile_version: state.validatedProfile.expectedProfileVersion,
            };
        }
        request.bundle_manifests = nonEmptyArray(
            current.bundle_manifests, imported.bundle_manifests,
            state.capturePreview?.bundle_manifests,
            state.slipwayDryRun?.bundle_manifests,
        );
        request.training_requests = { ...(request.training_requests || {}) };
        for (const domainId of OFFLINE_TRAINING_DOMAINS) {
            const editor = $('tof-training-request-' + domainId);
            if (editor?.value.trim()) {
                try { request.training_requests[domainId] = oneClickObject(JSON.parse(editor.value), domainId + ' 训练请求'); }
                catch (error) {
                    setOneClickStatus('ASSEMBLE_BLOCKED / ' + error.message, 'bad');
                    renderOneClickBlockers([{ code: 'TRAINING_REQUEST_INVALID', detail: error.message }]);
                    return;
                }
            }
        }
        if ($('tof-one-click-request')) $('tof-one-click-request').value = JSON.stringify(request, null, 2);
        const blockers = oneClickInputBlockers(request);
        renderOneClickRequest(request, blockers);
        setOneClickStatus(
            (blockers.length ? 'ASSEMBLED_WITH_GAPS' : 'REQUEST_READY') +
                ' / 已汇集 Profile、三段事务、四类训练和 STP1 输入；未计算算法',
            blockers.length ? 'bad' : 'good',
        );
    }

    function renderOneClickResult(response) {
        const data = unwrapApiResult(response) || {};
        state.oneClickResult = data;
        adoptOneClickDllTraceEnvelopes(data);
        const success = data.success !== false && data.status === 'ONE_CLICK_SOFTWARE_CLOSURE_READY';
        const dataset = data.training_dataset || {};
        const binding = data.profile_binding || {};
        const candidate = data.candidate_profile || {};
        const runtime = data.runtime_identity || state.oneClickContract?.fixed_runtime || {};
        const input = data.input_summary || {};
        const qualification = data.qualification || {};
        renderOneClickSummary([
            ['执行状态', data.status || 'CLOSED_ON_FAILURE'],
            ['输入汇总', 'bundle=' + displayItem(input.bundle_count) + '；capture=' + displayItem(input.capture_count) + '；truth_group=' + displayItem(input.truth_group_count)],
            ['训练集合', firstValue(dataset.canonical_sha256, dataset.training_dataset_collection_sha256, dataset.identity?.training_dataset_collection_sha256, '--')],
            ['采集 Profile', firstValue(binding.acquisition_profile_hash, input.profile_sha256, '--')],
            ['候选 Profile', firstValue(candidate.content_sha256, candidate.profile_hash, binding.applied_profile_hash, '--')],
            ['候选汇合', firstValue(binding.candidate_assembly_sha256, binding.assembly_sha256, '--')],
            ['回滚 Profile', firstValue(binding.rollback_profile_hash, binding.acquisition_profile_hash, '--')],
            ['公共 DLL', firstValue(runtime.dll_sha256, runtime.runtime_dll_sha256, binding.runtime_dll_sha256, '--')],
            ['资格', 'T1=' + displayItem(qualification.T1) + '；V1=' + displayItem(qualification.V1) + '；F1=' + displayItem(qualification.F1)],
            ['发布资格', String(Boolean(data.release_eligible))],
        ]);
        const blockers = firstValue(data.release_blockers, data.blockers, data.issues, []);
        renderOneClickBlockers(Array.isArray(blockers) ? blockers : [blockers]);
        if ($('tof-one-click-result')) $('tof-one-click-result').textContent = boundedJson(data, 60000);
        setOneClickStatus(
            success ? 'ONE_CLICK_SOFTWARE_CLOSURE_READY / 软件链已闭合；真实性能门仍未证明' : (data.status || 'CLOSED_ON_FAILURE') + ' / 见阻塞原因',
            success ? 'good' : 'bad',
        );
        state.workbenchResponses['regression-release'] = {
            success, status: data.status || 'CLOSED_ON_FAILURE', service_available: true,
            provider: 'core.tof_platform.one_click_closure_request_service.run_one_click_closure_request',
            payload: data, blockers,
        };
        renderRecursiveReplay(data);
        renderWorkbenchDomain('regression-release');
    }

    async function runOneClickClosure() {
        if (state.oneClickBusy) return;
        let request;
        try {
            request = parseOneClickEditor();
            const blockers = oneClickInputBlockers(request);
            renderOneClickRequest(request, blockers);
            if (blockers.length) throw new Error('请求仍有 ' + blockers.length + ' 个输入缺口，请先导入完整包或汇集各 Tab');
        } catch (error) {
            setOneClickStatus('INPUT_BLOCKED / ' + (error?.message || String(error)), 'bad');
            return;
        }
        state.oneClickBusy = true;
        for (const id of ['tof-run-one-click-closure', 'tof-assemble-one-click-request', 'tof-load-one-click-contract']) { if ($(id)) $(id).disabled = true; }
        setOneClickStatus('RUNNING / 后端正在准入、训练、汇合候选并调用固定公共 DLL');
        try {
            const response = await API.tofPlatform.runOneClickClosure(request);
            renderOneClickResult(response || { success: false, status: 'EMPTY_RESPONSE', blockers: ['后端未返回结果'] });
        } catch (error) {
            renderOneClickResult({ success: false, status: 'CLOSED_ON_FAILURE', blockers: [{ code: 'ONE_CLICK_API_FAILED', detail: error?.message || String(error) }], release_eligible: false });
        } finally {
            state.oneClickBusy = false;
            for (const id of ['tof-run-one-click-closure', 'tof-assemble-one-click-request', 'tof-load-one-click-contract']) { if ($(id)) $(id).disabled = false; }
        }
    }

    function parseOfflineGateRequest(editorId, label) {
        const editor = $(editorId);
        if (!editor?.value.trim()) throw new Error(label + '请求为空，请先导入完整 JSON 证据包');
        let value;
        try { value = JSON.parse(editor.value); }
        catch (error) { throw new Error(label + '请求 JSON 无法解析：' + error.message); }
        if (!value || Array.isArray(value) || typeof value !== 'object') {
            throw new Error(label + '请求根节点必须是对象');
        }
        return value;
    }

    async function importOfflineGateRequest(file, editorId, statusId, label) {
        if (!file) return;
        try {
            const text = await file.text();
            const value = JSON.parse(text);
            if (!value || Array.isArray(value) || typeof value !== 'object') {
                throw new Error('根节点必须是对象');
            }
            if ($(editorId)) $(editorId).value = JSON.stringify(value, null, 2);
            const status = $(statusId);
            if (status) {
                status.textContent = 'INPUT_LOADED / ' + label + '证据包已载入，尚未执行';
                status.className = 'tof-ingress-status';
            }
        } catch (error) {
            const status = $(statusId);
            if (status) {
                status.textContent = 'INPUT_BLOCKED / ' + (error?.message || String(error));
                status.className = 'tof-ingress-status bad';
            }
        }
    }

    function renderOfflineGateResult(statusId, resultId, data, successStatus) {
        const status = $(statusId);
        const passed = data?.success !== false && data?.status === successStatus;
        if (status) {
            status.textContent = (data?.status || 'BLOCKED') + ' / ' +
                (passed ? '证据链通过；仍不替代 F1 与发布授权' : displayList(data?.blockers || data?.mismatches || data?.issues || '见结构化结果'));
            status.className = ('tof-ingress-status ' + (passed ? 'good' : 'bad')).trim();
        }
        if ($(resultId)) $(resultId).textContent = boundedJson(data, 60000);
    }

    function traceObject(value, name) {
        if (!value || Array.isArray(value) || typeof value !== 'object') {
            throw new Error(name + '必须是 JSON 对象');
        }
        return value;
    }

    function traceExactFields(value, expected, name) {
        const object = traceObject(value, name);
        const actual = Object.keys(object);
        const missing = expected.filter(field => !Object.prototype.hasOwnProperty.call(object, field));
        const extras = actual.filter(field => !expected.includes(field));
        if (missing.length || extras.length) {
            throw new Error(name + '字段不符合冻结契约：missing=' + displayList(missing) + '；extras=' + displayList(extras));
        }
        return object;
    }

    function traceText(value, name) {
        if (typeof value !== 'string' || !value.trim()) throw new Error(name + '必须是非空文本');
        return value.trim();
    }

    function tracePositiveInteger(value, name) {
        if (!Number.isInteger(value) || value <= 0) throw new Error(name + '必须是正整数');
        return value;
    }

    function traceStageId(value, name) {
        if (!Number.isInteger(value) || value < 0 || value > 2) throw new Error(name + '只能为 0、1、2');
        return value;
    }

    function traceSha256(value, name) {
        const normalized = traceText(value, name).toUpperCase();
        if (!/^[0-9A-F]{64}$/.test(normalized) || /^0+$/.test(normalized)) {
            throw new Error(name + '必须是非零 64 位 SHA-256');
        }
        return normalized;
    }

    function validateTraceEnvelope(value, name) {
        const envelope = traceExactFields(value, TRACE_ENVELOPE_FIELDS, name);
        const schemaVersion = tracePositiveInteger(envelope.schema_version, name + '.schema_version');
        const rawIdentity = traceExactFields(envelope.identity, TRACE_IDENTITY_FIELDS, name + '.identity');
        const identity = {
            frame_identity: traceText(rawIdentity.frame_identity, name + '.identity.frame_identity'),
            stage_id: traceStageId(rawIdentity.stage_id, name + '.identity.stage_id'),
            profile_hash: traceSha256(rawIdentity.profile_hash, name + '.identity.profile_hash'),
            profile_version: tracePositiveInteger(rawIdentity.profile_version, name + '.identity.profile_version'),
            binary_sha256: traceSha256(rawIdentity.binary_sha256, name + '.identity.binary_sha256'),
            build_id: traceText(rawIdentity.build_id, name + '.identity.build_id'),
            abi_version: tracePositiveInteger(rawIdentity.abi_version, name + '.identity.abi_version'),
            trace_schema_version: tracePositiveInteger(rawIdentity.trace_schema_version, name + '.identity.trace_schema_version'),
        };
        if (schemaVersion !== identity.trace_schema_version) {
            throw new Error(name + '.schema_version 与 identity.trace_schema_version 不一致');
        }
        const modules = traceExactFields(envelope.modules, TRACE_MODULES, name + '.modules');
        for (const moduleName of TRACE_MODULES) {
            const module = traceObject(modules[moduleName], name + '.modules.' + moduleName);
            if (!Object.prototype.hasOwnProperty.call(module, 'status') ||
                    !Object.prototype.hasOwnProperty.call(module, 'reason')) {
                throw new Error(name + '.modules.' + moduleName + '缺 status/reason');
            }
            if ((moduleName === 'StagePolicy' || moduleName === 'Controller') &&
                    (!Object.prototype.hasOwnProperty.call(module, 'action') ||
                     !Object.prototype.hasOwnProperty.call(module, 'next_stage'))) {
                throw new Error(name + '.modules.' + moduleName + '缺 action/next_stage');
            }
        }
        return { envelope: cloneJson(envelope), identity, schemaVersion };
    }

    function traceEnvelopeItem(value) {
        if (!value || Array.isArray(value) || typeof value !== 'object') return value;
        for (const field of ['dll_trace', 'dll_trace_envelope', 'trace_envelope', 'envelope']) {
            if (value[field] && !Array.isArray(value[field]) && typeof value[field] === 'object') return value[field];
        }
        return value;
    }

    function traceEnvelopeEntries(value) {
        if (Array.isArray(value)) return value.map((item, index) => [String(index), traceEnvelopeItem(item)]);
        if (!value || typeof value !== 'object') return [];
        if (TRACE_ENVELOPE_FIELDS.every(field => Object.prototype.hasOwnProperty.call(value, field))) {
            return [['0', value]];
        }
        return Object.entries(value).map(([key, item]) => [key, traceEnvelopeItem(item)]);
    }

    function explicitDllTraceEnvelopeSource(data) {
        const candidates = [
            ['dll_trace_envelopes', data?.dll_trace_envelopes],
            ['recursive_replay.dll_trace_envelopes', data?.recursive_replay?.dll_trace_envelopes],
            ['recursive_replay.trace.dll_trace_envelopes', data?.recursive_replay?.trace?.dll_trace_envelopes],
            ['steps.dll-replay.dll_trace_envelopes', data?.steps?.['dll-replay']?.dll_trace_envelopes],
            ['steps.dll-replay.trace.dll_trace_envelopes', data?.steps?.['dll-replay']?.trace?.dll_trace_envelopes],
        ];
        for (const [path, value] of candidates) {
            const entries = traceEnvelopeEntries(value);
            if (entries.length) return { path, entries };
        }
        return null;
    }

    function firstTraceSha(values, name) {
        for (const value of values) {
            if (value !== undefined && value !== null && String(value).trim()) return traceSha256(value, name);
        }
        return null;
    }

    function traceIdentityMatches(left, right) {
        return left.frame_identity === right.frame_identity &&
            left.stage_id === right.stage_id &&
            left.profile_hash === right.profile_hash &&
            left.profile_version === right.profile_version &&
            left.abi_version === right.abi_version &&
            left.trace_schema_version === right.trace_schema_version;
    }

    function autoSelectDllTraceEnvelope() {
        const valid = state.dllTraceEnvelopes.filter(record => !record.error);
        if (!valid.length) {
            state.selectedDllTraceEnvelopeIndex = -1;
            return;
        }
        if (state.firmwareTraceEnvelope?.identity) {
            const matches = valid.filter(record =>
                traceIdentityMatches(record.identity, state.firmwareTraceEnvelope.identity)
            );
            state.selectedDllTraceEnvelopeIndex = matches.length === 1 ? matches[0].index : -1;
            return;
        }
        state.selectedDllTraceEnvelopeIndex = valid[0].index;
    }

    function adoptOneClickDllTraceEnvelopes(data) {
        const source = explicitDllTraceEnvelopeSource(data);
        state.dllTraceEnvelopes = [];
        state.dllTraceEnvelopeSource = {
            path: source?.path || null,
            resultStatus: data?.status || 'CLOSED_ON_FAILURE',
            expectedPublicDllSha256: null,
            runtimeIdentityError: null,
        };
        try {
            state.dllTraceEnvelopeSource.expectedPublicDllSha256 = firstTraceSha([
                data?.runtime_identity?.dll_sha256,
                data?.runtime_identity?.runtime_dll_sha256,
                data?.profile_binding?.runtime_dll_sha256,
                data?.recursive_replay?.runtime_identity?.dll_sha256,
                data?.recursive_replay?.dll_sha256,
                data?.steps?.['dll-replay']?.runtime_identity?.dll_sha256,
                data?.steps?.['dll-replay']?.dll_sha256,
            ], '一键闭环固定 DLL SHA-256');
        } catch (error) {
            state.dllTraceEnvelopeSource.runtimeIdentityError = error?.message || String(error);
        }
        if (source) {
            source.entries.forEach(([key, raw], index) => {
                const record = { index, key, envelope: null, identity: null, schemaVersion: null, error: null };
                try { Object.assign(record, validateTraceEnvelope(raw, source.path + '[' + key + ']')); }
                catch (error) { record.error = error?.message || String(error); }
                state.dllTraceEnvelopes.push(record);
            });
            state.crossEndTraceMode = 'auto';
        }
        autoSelectDllTraceEnvelope();
        renderCrossEndTraceAutoState();
    }

    function selectedDllTraceEnvelope() {
        return state.dllTraceEnvelopes.find(record =>
            record.index === state.selectedDllTraceEnvelopeIndex
        ) || null;
    }

    function traceMismatchBlockers(dllRecord, firmwareRecord) {
        if (!dllRecord?.identity || !firmwareRecord?.identity) return [];
        const blockers = [];
        const fields = [
            ['frame_identity', 'FRAME_IDENTITY_MISMATCH'],
            ['stage_id', 'STAGE_ID_MISMATCH'],
            ['profile_hash', 'PROFILE_HASH_MISMATCH'],
            ['profile_version', 'PROFILE_VERSION_MISMATCH'],
            ['abi_version', 'ABI_VERSION_MISMATCH'],
            ['trace_schema_version', 'TRACE_SCHEMA_VERSION_MISMATCH'],
        ];
        for (const [field, code] of fields) {
            if (dllRecord.identity[field] !== firmwareRecord.identity[field]) {
                blockers.push(code + '：DLL=' + displayItem(dllRecord.identity[field]) +
                    '；firmware=' + displayItem(firmwareRecord.identity[field]));
            }
        }
        if (dllRecord.schemaVersion !== firmwareRecord.schemaVersion) {
            blockers.push('ENVELOPE_SCHEMA_VERSION_MISMATCH：DLL=' + dllRecord.schemaVersion +
                '；firmware=' + firmwareRecord.schemaVersion);
        }
        return blockers;
    }

    function autoCrossEndTraceFacts() {
        const blockers = [];
        const dllRecord = selectedDllTraceEnvelope();
        const firmwareRecord = state.firmwareTraceEnvelope;
        const validDllRecords = state.dllTraceEnvelopes.filter(record => !record.error);
        if (!state.dllTraceEnvelopeSource?.path) {
            blockers.push('DLL_TRACE_ENVELOPES_MISSING：最近一次一键闭环结果未返回逐帧 dll_trace_envelopes');
        }
        if (state.dllTraceEnvelopeSource?.runtimeIdentityError) {
            blockers.push('DLL_RUNTIME_IDENTITY_INVALID：' + state.dllTraceEnvelopeSource.runtimeIdentityError);
        }
        if (!validDllRecords.length && state.dllTraceEnvelopes.length) {
            blockers.push('DLL_TRACE_ENVELOPES_INVALID：所有 DLL envelope 均违反冻结 schema');
        }
        if (!dllRecord) {
            const matching = firmwareRecord ? validDllRecords.filter(record =>
                traceIdentityMatches(record.identity, firmwareRecord.identity)
            ).length : 0;
            blockers.push(matching > 1
                ? 'DLL_TRACE_MATCH_AMBIGUOUS：同一固件身份匹配到多个 DLL envelope，请显式选择并核对 DLL 二进制身份'
                : 'DLL_TRACE_NOT_SELECTED：没有唯一可用的同帧 DLL envelope');
        } else if (dllRecord.error) {
            blockers.push('DLL_TRACE_ENVELOPE_INVALID：' + dllRecord.error);
        }
        if (!firmwareRecord) {
            blockers.push('FIRMWARE_TRACE_MISSING：请导入同帧固件 Trace envelope');
        }
        if (state.firmwareTraceImportError) {
            blockers.push('FIRMWARE_TRACE_INVALID：' + state.firmwareTraceImportError);
        }
        let firmwareSha256 = null;
        let firmwareBuildId = null;
        try { firmwareSha256 = traceSha256($('tof-firmware-sha256')?.value || '', '固件 SHA-256'); }
        catch (error) { blockers.push('FIRMWARE_SHA256_INVALID：' + (error?.message || String(error))); }
        try { firmwareBuildId = traceText($('tof-firmware-build-id')?.value || '', '固件 build_id'); }
        catch (error) { blockers.push('FIRMWARE_BUILD_ID_INVALID：' + (error?.message || String(error))); }
        if (dllRecord && firmwareRecord) blockers.push(...traceMismatchBlockers(dllRecord, firmwareRecord));
        if (firmwareRecord && firmwareSha256 && firmwareRecord.identity.binary_sha256 !== firmwareSha256) {
            blockers.push('FIRMWARE_SHA256_MISMATCH：外部 SHA 与 firmware_trace.identity.binary_sha256 不一致');
        }
        if (firmwareRecord && firmwareBuildId && firmwareRecord.identity.build_id !== firmwareBuildId) {
            blockers.push('FIRMWARE_BUILD_ID_MISMATCH：外部 build_id 与 firmware_trace.identity.build_id 不一致');
        }
        const expectedDllSha = state.dllTraceEnvelopeSource?.expectedPublicDllSha256;
        if (dllRecord?.identity && expectedDllSha && dllRecord.identity.binary_sha256 !== expectedDllSha) {
            blockers.push('PUBLIC_DLL_SHA256_MISMATCH：DLL envelope 与一键闭环固定运行时身份不一致');
        }
        let request = null;
        if (!blockers.length) {
            request = {
                schema_version: 1,
                context: {
                    schema_version: 1,
                    frame_identity: dllRecord.identity.frame_identity,
                    stage_id: dllRecord.identity.stage_id,
                    profile_hash: dllRecord.identity.profile_hash,
                    profile_version: dllRecord.identity.profile_version,
                    public_dll_sha256: dllRecord.identity.binary_sha256,
                    firmware_sha256: firmwareSha256,
                    firmware_build_id: firmwareBuildId,
                    abi_version: dllRecord.identity.abi_version,
                    trace_schema_version: dllRecord.identity.trace_schema_version,
                },
                dll_trace: cloneJson(dllRecord.envelope),
                firmware_trace: cloneJson(firmwareRecord.envelope),
                ignore_paths: [],
            };
        }
        return { blockers, dllRecord, firmwareRecord, firmwareSha256, firmwareBuildId, request };
    }

    function renderDllTraceEnvelopeSelector() {
        const select = $('tof-dll-trace-envelope-select');
        if (!select) return;
        if (!state.dllTraceEnvelopes.length) {
            select.innerHTML = '<option value="">最近闭环无 dll_trace_envelopes</option>';
            select.value = '';
            select.disabled = true;
            return;
        }
        select.disabled = false;
        select.innerHTML = '<option value="">请选择 DLL envelope</option>' + state.dllTraceEnvelopes.map(record => {
            const identity = record.identity;
            const label = record.error
                ? ('BLOCKED #' + record.key + ' / ' + record.error)
                : ('#' + record.key + ' / frame=' + identity.frame_identity + ' / S' + identity.stage_id +
                    ' / profile=v' + identity.profile_version + ' ' + identity.profile_hash.slice(0, 12) +
                    '… / ABI=' + identity.abi_version + ' / schema=' + identity.trace_schema_version);
            return '<option value="' + record.index + '"' + (record.error ? ' disabled' : '') + '>' + esc(label) + '</option>';
        }).join('');
        select.value = state.selectedDllTraceEnvelopeIndex >= 0
            ? String(state.selectedDllTraceEnvelopeIndex) : '';
    }

    function renderCrossEndTraceIdentity(rows) {
        const element = $('tof-cross-end-trace-identity');
        if (!element) return;
        element.innerHTML = rows.map(([name, value]) =>
            '<dt>' + esc(name) + '</dt><dd>' + esc(displayItem(value)) + '</dd>'
        ).join('');
    }

    function renderCrossEndTraceBlockers(blockers, readyText) {
        const element = $('tof-cross-end-trace-blockers');
        if (!element) return;
        element.innerHTML = blockers.length
            ? '<strong>失败关闭：</strong><ul>' + blockers.map(item => '<li>' + esc(item) + '</li>').join('') + '</ul>'
            : '<strong style="color:#86efac">身份已闭合：</strong>' + esc(readyText);
    }

    function renderCrossEndTraceAutoState() {
        renderDllTraceEnvelopeSelector();
        if (state.crossEndTraceMode === 'manual') return;
        const facts = autoCrossEndTraceFacts();
        const dll = facts.dllRecord?.identity;
        const firmware = facts.firmwareRecord?.identity;
        const invalidDllCount = state.dllTraceEnvelopes.filter(record => record.error).length;
        renderCrossEndTraceIdentity([
            ['输入模式', 'AUTO / 最近一键闭环 DLL envelope + 独立固件证据'],
            ['DLL envelope 来源', state.dllTraceEnvelopeSource?.path || 'NOT_AVAILABLE'],
            ['Envelope 数量', state.dllTraceEnvelopes.length + '；invalid=' + invalidDllCount],
            ['Frame', dll?.frame_identity || firmware?.frame_identity || '--'],
            ['Stage', dll ? ('S' + dll.stage_id + ' (' + dll.stage_id + ')') : '--'],
            ['Profile', dll ? (dll.profile_hash + ' / v' + dll.profile_version) : '--'],
            ['ABI / Trace schema', dll ? (dll.abi_version + ' / ' + dll.trace_schema_version) : '--'],
            ['Envelope schema', facts.dllRecord?.schemaVersion ?? '--'],
            ['公共 DLL SHA / build_id', dll ? (dll.binary_sha256 + ' / ' + dll.build_id) : '--'],
            ['固件 SHA / build_id', firmware ? (firmware.binary_sha256 + ' / ' + firmware.build_id) : '--'],
            ['证据资格', 'T1=NOT_RUN；V1=NOT_RUN；F1=NOT_RUN；release=false'],
            ['动作安全位', 'device=false；slipway=false；capture=false；database=false；flash=false'],
        ]);
        renderCrossEndTraceBlockers(facts.blockers,
            '同帧、同 Stage、同 Profile、同 ABI/schema；ignore_paths=[]，可提交后端精确比较。');
        const editor = $('tof-cross-end-trace-request');
        if (editor) {
            editor.value = JSON.stringify(facts.request || {
                mode: 'AUTO_FAIL_CLOSED',
                blockers: facts.blockers,
                dll_trace: facts.dllRecord?.envelope || null,
                firmware_trace: facts.firmwareRecord?.envelope || null,
                note: '仅搬运 Trace 与身份；前端未找峰、判真、算距离/补偿或决定跳段。',
            }, null, 2);
        }
        const status = $('tof-cross-end-trace-status');
        if (status) {
            status.textContent = facts.request
                ? 'AUTO_REQUEST_READY / DLL envelope 已按固件 frame/stage/profile/ABI/schema 自动带入'
                : 'AUTO_PAIR_BLOCKED / 缺证据或身份不一致时不调用后端';
            status.className = 'tof-ingress-status ' + (facts.request ? 'good' : 'bad');
        }
    }

    function firmwareTraceEnvelopeFromImport(value) {
        const root = traceObject(value, '固件 Trace 文件根节点');
        const candidates = [
            ['firmware_trace', root.firmware_trace],
            ['firmware_trace_envelope', root.firmware_trace_envelope],
            ['trace_envelope', root.trace_envelope],
            ['envelope', root.envelope],
            ['root', root],
        ];
        const errors = [];
        for (const [name, candidate] of candidates) {
            if (!candidate || Array.isArray(candidate) || typeof candidate !== 'object') continue;
            try { return validateTraceEnvelope(candidate, name); }
            catch (error) { errors.push(error?.message || String(error)); }
        }
        throw new Error(errors[0] || '文件中没有完整 firmware Trace envelope');
    }

    async function importFirmwareTraceEnvelope(file) {
        if (!file) return;
        state.crossEndTraceMode = 'auto';
        state.firmwareTraceEnvelope = null;
        state.firmwareTraceImportError = null;
        try {
            state.firmwareTraceEnvelope = firmwareTraceEnvelopeFromImport(JSON.parse(await file.text()));
            autoSelectDllTraceEnvelope();
        } catch (error) {
            state.firmwareTraceImportError = error?.message || String(error);
            state.selectedDllTraceEnvelopeIndex = -1;
        }
        renderCrossEndTraceAutoState();
    }

    function validateTraceComparisonRequest(request) {
        const root = traceExactFields(request,
            ['schema_version', 'context', 'dll_trace', 'firmware_trace', 'ignore_paths'],
            '跨端 Trace 请求');
        if (root.schema_version !== 1) throw new Error('跨端 Trace 请求 schema_version 只支持 1');
        const contextRaw = traceExactFields(root.context, TRACE_CONTEXT_FIELDS, 'context');
        const context = {
            schema_version: tracePositiveInteger(contextRaw.schema_version, 'context.schema_version'),
            frame_identity: traceText(contextRaw.frame_identity, 'context.frame_identity'),
            stage_id: traceStageId(contextRaw.stage_id, 'context.stage_id'),
            profile_hash: traceSha256(contextRaw.profile_hash, 'context.profile_hash'),
            profile_version: tracePositiveInteger(contextRaw.profile_version, 'context.profile_version'),
            public_dll_sha256: traceSha256(contextRaw.public_dll_sha256, 'context.public_dll_sha256'),
            firmware_sha256: traceSha256(contextRaw.firmware_sha256, 'context.firmware_sha256'),
            firmware_build_id: traceText(contextRaw.firmware_build_id, 'context.firmware_build_id'),
            abi_version: tracePositiveInteger(contextRaw.abi_version, 'context.abi_version'),
            trace_schema_version: tracePositiveInteger(contextRaw.trace_schema_version, 'context.trace_schema_version'),
        };
        if (context.schema_version !== 1) throw new Error('context.schema_version 只支持 1');
        const dllRecord = validateTraceEnvelope(root.dll_trace, 'dll_trace');
        const firmwareRecord = validateTraceEnvelope(root.firmware_trace, 'firmware_trace');
        const mismatches = traceMismatchBlockers(dllRecord, firmwareRecord);
        const expected = dllRecord.identity;
        for (const field of ['frame_identity', 'stage_id', 'profile_hash', 'profile_version', 'abi_version', 'trace_schema_version']) {
            if (context[field] !== expected[field]) mismatches.push('CONTEXT_' + field.toUpperCase() + '_MISMATCH');
        }
        if (context.public_dll_sha256 !== dllRecord.identity.binary_sha256) mismatches.push('CONTEXT_PUBLIC_DLL_SHA256_MISMATCH');
        if (context.firmware_sha256 !== firmwareRecord.identity.binary_sha256) mismatches.push('CONTEXT_FIRMWARE_SHA256_MISMATCH');
        if (context.firmware_build_id !== firmwareRecord.identity.build_id) mismatches.push('CONTEXT_FIRMWARE_BUILD_ID_MISMATCH');
        if (mismatches.length) throw new Error(mismatches.join('；'));
        if (!Array.isArray(root.ignore_paths) || root.ignore_paths.some(item => typeof item !== 'string' || !item.trim())) {
            throw new Error('ignore_paths 必须是文本数组');
        }
        if (new Set(root.ignore_paths).size !== root.ignore_paths.length) throw new Error('ignore_paths 不得重复');
        return { request: root, context, dllRecord, firmwareRecord };
    }

    function renderManualCrossEndTraceState(request) {
        let checked = null;
        let blockers = [];
        try { checked = validateTraceComparisonRequest(request); }
        catch (error) { blockers = ['MANUAL_REQUEST_INVALID：' + (error?.message || String(error))]; }
        const context = checked?.context || request?.context || {};
        renderCrossEndTraceIdentity([
            ['输入模式', 'MANUAL_DIAGNOSTIC_JSON / 诊断后备'],
            ['Frame', context.frame_identity || '--'],
            ['Stage', Number.isInteger(context.stage_id) ? ('S' + context.stage_id + ' (' + context.stage_id + ')') : '--'],
            ['Profile', context.profile_hash ? (context.profile_hash + ' / v' + displayItem(context.profile_version)) : '--'],
            ['ABI / Trace schema', displayItem(context.abi_version) + ' / ' + displayItem(context.trace_schema_version)],
            ['Envelope schema', displayItem(request?.dll_trace?.schema_version) + ' / ' + displayItem(request?.firmware_trace?.schema_version)],
            ['公共 DLL SHA', context.public_dll_sha256 || '--'],
            ['固件 SHA / build_id', context.firmware_sha256 ? (context.firmware_sha256 + ' / ' + displayItem(context.firmware_build_id)) : '--'],
            ['忽略字段', Array.isArray(request?.ignore_paths) ? displayList(request.ignore_paths) : '--'],
            ['证据资格', 'T1=NOT_RUN；V1=NOT_RUN；F1=NOT_RUN；release=false'],
            ['动作安全位', 'device=false；slipway=false；capture=false；database=false；flash=false'],
        ]);
        renderCrossEndTraceBlockers(blockers,
            '手工请求身份契约已闭合；该入口仅用于诊断，不提升任何 T1/V1/F1 或发布资格。');
        const status = $('tof-cross-end-trace-status');
        if (status) {
            status.textContent = blockers.length
                ? 'MANUAL_INPUT_BLOCKED / 手工 JSON 身份不完整或不一致'
                : 'MANUAL_DIAGNOSTIC_READY / 将原样提交完整请求，不使用自动 DLL envelope';
            status.className = 'tof-ingress-status ' + (blockers.length ? 'bad' : 'good');
        }
    }

    async function importManualCrossEndTraceRequest(file) {
        if (!file) return;
        try {
            const value = JSON.parse(await file.text());
            traceObject(value, '手工跨端 Trace 请求根节点');
            state.crossEndTraceMode = 'manual';
            if ($('tof-cross-end-trace-request')) $('tof-cross-end-trace-request').value = JSON.stringify(value, null, 2);
            renderManualCrossEndTraceState(value);
        } catch (error) {
            state.crossEndTraceMode = 'manual';
            renderManualCrossEndTraceState({});
            const status = $('tof-cross-end-trace-status');
            if (status) status.textContent = 'MANUAL_IMPORT_BLOCKED / ' + (error?.message || String(error));
        }
    }

    function closedTraceFailure(code, detail) {
        return {
            success: false, status: 'INPUT_BLOCKED',
            blockers: [{ code, detail }],
            release_eligible: false,
            qualification: { T1: 'NOT_RUN', V1: 'NOT_RUN', F1: 'NOT_RUN' },
            command_sent: false, device_connected: false, slipway_moved: false,
            capture_started: false, production_database_written: false, flash_written: false,
        };
    }

    function bytesToBase64(bytes) {
        const chunkSize = 0x8000;
        let binary = '';
        for (let offset = 0; offset < bytes.length; offset += chunkSize) {
            binary += String.fromCharCode.apply(
                null, bytes.subarray(offset, Math.min(offset + chunkSize, bytes.length))
            );
        }
        return window.btoa(binary);
    }

    async function sha256Bytes(bytes) {
        if (!window.crypto?.subtle) {
            throw new Error('当前 WebView 不支持 Web Crypto，无法在提交前计算文件 SHA-256');
        }
        const digest = await window.crypto.subtle.digest('SHA-256', bytes);
        return Array.from(new Uint8Array(digest), value =>
            value.toString(16).padStart(2, '0')
        ).join('').toUpperCase();
    }

    /*
     * TCF1 页面只透明传输字节和展示后端事实。Profile 按钮只复制已经校验的
     * 快照身份；采集计划、版本链、request_id 与所有 actual 字段始终显式存在。
     */
    function captureFactsContextTemplate() {
        const profile = state.validatedProfile;
        return {
            schema_version: 1,
            profile_snapshot_json: profile?.snapshotJson || '',
            expected_profile_sha256: profile?.expectedProfileSha256 || '',
            expected_profile_crc32: profile?.expectedProfileCrc32 ?? 0,
            expected_profile_version: profile?.expectedProfileVersion ?? 0,
            capture_plan: {
                experiment_id: 'replace-experiment-id',
                recipe_id: 'replace-recipe-id',
                truth_group_id: 'replace-truth-group-id',
                repeat_id: 'replace-repeat-id',
                dataset_role: 'TRAIN',
                hardware_param_set_id: 'A'.repeat(64),
                truth_mm: 10000,
                reflectance_percent: 10.0,
                temperature_millic: 25000,
                range_mode: 'FORCED_STAGE',
                target_mode: 'B',
                environment_mode: 'NORMAL',
                waveform_semantics: 'RAW_SUM',
                metadata_prefix_layout: 'NONE',
                capture_id_prefix: 'replace-capture-id',
                capture_sequence_start: 1,
                labels: { source: 'EXPLICIT_USER_CONTEXT' },
            },
            version_chain: {
                device_model: 'replace-device-model',
                mcu_uid: 'replace-mcu-uid',
                hardware_version: 'replace-hardware-version',
                mcu_firmware_version: 'replace-mcu-firmware-version',
                fpga_version: 'replace-fpga-version',
                protocol_version: 'replace-protocol-version',
                host_version: 'replace-host-version',
                public_c_version: 'replace-public-c-version',
                build_hash: 'B'.repeat(64),
            },
            expected_request_id: 1001,
        };
    }

    function captureFactsEditorObject(elementId, label) {
        const editor = $(elementId);
        let value;
        try { value = JSON.parse(editor?.value || ''); }
        catch (error) { throw new Error(label + ' JSON 无法解析：' + error.message); }
        if (!value || Array.isArray(value) || typeof value !== 'object') {
            throw new Error(label + '根节点必须是对象');
        }
        return value;
    }

    function assertExplicitCaptureFactsContext(value) {
        for (const field of ['capture_plan', 'version_chain', 'expected_request_id']) {
            if (!Object.prototype.hasOwnProperty.call(value, field)) {
                throw new Error(field + ' 必须由用户显式填写，页面不会从 Profile 推导');
            }
        }
        if (!value.capture_plan || Array.isArray(value.capture_plan) ||
            typeof value.capture_plan !== 'object') {
            throw new Error('capture_plan 必须是显式对象');
        }
        if (!value.version_chain || Array.isArray(value.version_chain) ||
            typeof value.version_chain !== 'object') {
            throw new Error('version_chain 必须是显式对象');
        }
        if (!Number.isInteger(value.expected_request_id) ||
            value.expected_request_id < 1 || value.expected_request_id > 0xFFFFFFFF) {
            throw new Error('expected_request_id 必须是 1..U32_MAX 的显式整数');
        }
        return value;
    }

    function captureFactsSimulationTemplate() {
        let context;
        try { context = captureFactsEditorObject('tof-capture-facts-context', 'TCF1 上下文'); }
        catch (error) { context = captureFactsContextTemplate(); }
        context = cloneJson(context);
        context.schema_version = 1;
        context.capture_plan = {
            ...(context.capture_plan || captureFactsContextTemplate().capture_plan),
            dataset_role: 'SYNTHETIC',
            labels: {
                ...((context.capture_plan && context.capture_plan.labels) || {}),
                provenance: 'SYNTHETIC_ONLY',
                release_policy: 'NEVER_RELEASE',
                actual_values: 'EXPLICIT_SYNTHETIC_PLACEHOLDERS_REVIEW_REQUIRED',
            },
        };
        const profileSummary = state.validatedProfile?.profileSummary || {};
        const snapshotStages = state.validatedProfile?.parsedSnapshot?.profile?.stage_configs;
        const summaryStages = Array.isArray(profileSummary.stage_configs)
            ? profileSummary.stage_configs : [];
        const productMode = Number(profileSummary.product_mode) === 1 ? 1 : 2;
        const i2Mode = productMode === 1;
        context.capture_plan.waveform_semantics = 'RAW_SUM';
        context.capture_plan.metadata_prefix_layout = i2Mode
            ? 'FREQ_CONTROL_AND_ACCUMULATION' : 'NONE';
        const buildHash = String(context.version_chain?.build_hash || '').toUpperCase();
        const firmwareBuildHash = /^[0-9A-F]{64}$/.test(buildHash) && !/^0+$/.test(buildHash)
            ? buildHash : 'B'.repeat(64);
        const sequenceStart = Number(context.capture_plan.capture_sequence_start);
        const firstSequence = Number.isInteger(sequenceStart) &&
            sequenceStart >= 1 && sequenceStart <= 0xFFFFFFFD ? sequenceStart : 1;
        const observations = {};
        for (let stageId = 0; stageId < 3; stageId += 1) {
            const snapshotStage = Array.isArray(snapshotStages)
                ? snapshotStages.find(item => Number(item?.stage_config?.stage_id) === stageId)
                : null;
            const config = snapshotStage?.stage_config || {};
            const summary = summaryStages.find(item =>
                Number(item.stage_id) === stageId || item.stage_name === 'S' + stageId
            ) || {};
            const configuredCount = Number(config.wave_sample_count ?? summary.wave_sample_count);
            const logicalCount = Number.isInteger(configuredCount) &&
                configuredCount >= 1 && configuredCount <= 2702 ? configuredCount : 64;
            const center = Math.min(logicalCount - 2,
                Math.max(2, Math.floor(logicalCount * (0.28 + stageId * 0.16))));
            const logicalWave = Array.from({ length: logicalCount }, (_, index) => {
                const shoulder = Math.max(0, 7 - Math.abs(index - center));
                return 80 + stageId * 20 + shoulder * (120 + stageId * 40);
            });
            const actualAccumulation = Number(config.accumulation_budget || 1);
            const controlCode = Number(config.frequency_set_control_code || 1);
            const frequencyHz = Number(
                config.frequency_set_hz ?? config.frequency_low_hz ?? 1
            );
            const sampleWords = i2Mode
                ? [controlCode, actualAccumulation, ...logicalWave]
                : logicalWave;
            observations['S' + stageId] = {
                valid_fields: 0x000FFFFF,
                capture_sequence: firstSequence + stageId,
                request_id: context.expected_request_id || 1001,
                product_mode: productMode,
                stage_id: stageId,
                waveform_semantics: 1,
                metadata_layout: i2Mode ? 1 : 0,
                metadata_prefix_words: i2Mode ? 2 : 0,
                actual_accumulation: actualAccumulation,
                actual_frequency_hz: frequencyHz,
                actual_frequency_control_code: controlCode,
                ld_feedback_mv: 10000 + stageId * 1000,
                apd_feedback_mv: 120000 + stageId * 1000,
                temperature_mdeg_c: Number(context.capture_plan.temperature_millic || 25000),
                sample_window_start_bins: Number(config.sample_window_start_bins || 0),
                physical_bin_offset_q16: Number(config.physical_bin_offset_q16 || 0),
                delay_q16_bins: Number(config.delay_q16_bins || 0),
                acquisition_flags: 0,
                stage_config_hash: String(
                    config.stage_config_hash || summary.stage_config_hash ||
                    String(stageId + 1).padStart(64, '0')
                ).toUpperCase(),
                firmware_build_hash: firmwareBuildHash,
                boot_session_id: 'C'.repeat(32),
                sample_words: sampleWords,
            };
        }
        return {
            ...context,
            synthetic_observations: observations,
            fault: { kind: 'none', stage: 'S0', field: 'actual_ld_feedback_mv' },
        };
    }

    function initializeCaptureFactsEditors() {
        const contextEditor = $('tof-capture-facts-context');
        if (contextEditor && !contextEditor.value.trim()) {
            contextEditor.value = JSON.stringify(captureFactsContextTemplate(), null, 2);
        }
        const simulationEditor = $('tof-capture-facts-simulation');
        if (simulationEditor && !simulationEditor.value.trim()) {
            simulationEditor.value = JSON.stringify(captureFactsSimulationTemplate(), null, 2);
        }
    }

    /*
     * 设备会话编辑器只保存事实上下文和超时，不保存授权。授权必须在每次真实执行时
     * 从三个复选框与固定确认文本重新构造，避免复制 JSON 或旧页面状态绕过人工门。
     */
    function deviceSessionRequestTemplate() {
        let context;
        try {
            context = assertExplicitCaptureFactsContext(
                captureFactsEditorObject('tof-capture-facts-context', 'TCF1 上下文')
            );
        } catch (error) {
            context = captureFactsContextTemplate();
        }
        const request = {};
        for (const field of CAPTURE_FACTS_CONTEXT_FIELDS) {
            const value = context[field];
            request[field] = value && typeof value === 'object' ? cloneJson(value) : value;
        }
        request.ack_timeout_ms = 1500;
        request.stage_timeout_ms = 15000;
        return request;
    }

    function initializeDeviceSessionEditor() {
        const editor = $('tof-device-session-request');
        if (editor && !editor.value.trim()) {
            editor.value = JSON.stringify(deviceSessionRequestTemplate(), null, 2);
        }
        updateDeviceSessionAuthorizationGate();
    }

    function useCurrentContextForDeviceSession() {
        const editor = $('tof-device-session-request');
        if (!editor) return;
        let previous = {};
        try { previous = JSON.parse(editor.value || '{}'); } catch (error) { previous = {}; }
        const request = deviceSessionRequestTemplate();
        if (Number.isInteger(previous.ack_timeout_ms)) {
            request.ack_timeout_ms = previous.ack_timeout_ms;
        }
        if (Number.isInteger(previous.stage_timeout_ms)) {
            request.stage_timeout_ms = previous.stage_timeout_ms;
        }
        editor.value = JSON.stringify(request, null, 2);
        const status = $('tof-device-session-status');
        if (status) {
            status.textContent = 'CONTEXT_READY / 已带入当前 TCF1 上下文；仍未发送设备命令';
            status.className = 'tof-ingress-status warn';
        }
    }

    function deviceSessionAuthorization() {
        return {
            allow_device: Boolean($('tof-device-allow-device')?.checked),
            allow_command: Boolean($('tof-device-allow-command')?.checked),
            allow_capture: Boolean($('tof-device-allow-capture')?.checked),
            confirmation: String($('tof-device-session-confirmation')?.value || '').trim(),
        };
    }

    function deviceSessionAuthorizationGranted() {
        const auth = deviceSessionAuthorization();
        return auth.allow_device && auth.allow_command && auth.allow_capture &&
            auth.confirmation === CAPTURE_FACTS_DEVICE_CONFIRMATION;
    }

    function updateDeviceSessionAuthorizationGate() {
        const granted = deviceSessionAuthorizationGranted();
        const runButton = $('tof-run-device-session');
        if (runButton) runButton.disabled = state.deviceSessionBusy || !granted;
        const badge = $('tof-device-session-badge');
        if (badge && !state.deviceSessionBusy && !state.deviceSessionResult) {
            badge.textContent = granted ? 'READY_TO_RUN' : 'WAIT_AUTH';
            badge.className = 'tof-device-session-badge ' +
                (granted ? 'tone-info' : 'tone-warn');
        }
    }

    function explicitDeviceSessionRequest(includeAuthorization) {
        const value = assertExplicitCaptureFactsContext(
            captureFactsEditorObject('tof-device-session-request', '设备会话请求')
        );
        const request = {};
        for (const field of CAPTURE_FACTS_CONTEXT_FIELDS) {
            if (!Object.prototype.hasOwnProperty.call(value, field)) {
                throw new Error(field + ' 是设备会话必填字段');
            }
            const item = value[field];
            request[field] = item && typeof item === 'object' ? cloneJson(item) : item;
        }
        for (const field of ['ack_timeout_ms', 'stage_timeout_ms']) {
            const timeout = value[field];
            if (!Number.isInteger(timeout) || timeout < 10 || timeout > 120000) {
                throw new Error(field + ' 必须是 10..120000 ms 的整数');
            }
            request[field] = timeout;
        }
        if (includeAuthorization) {
            const authorization = deviceSessionAuthorization();
            if (!deviceSessionAuthorizationGranted()) {
                throw new Error('三项授权和固定确认文本必须全部满足');
            }
            request.authorization = authorization;
        }
        return request;
    }

    function setDeviceSessionBusy(busy, operation = '') {
        state.deviceSessionBusy = busy;
        for (const id of ['tof-device-session-use-context', 'tof-plan-device-session']) {
            if ($(id)) $(id).disabled = busy;
        }
        const badge = $('tof-device-session-badge');
        if (busy && badge) {
            badge.textContent = operation || 'RUNNING';
            badge.className = 'tof-device-session-badge tone-info';
        }
        updateDeviceSessionAuthorizationGate();
    }

    function deviceSessionIssueText(item) {
        if (!item || typeof item !== 'object') return displayItem(item);
        return [item.code, item.path, item.detail].filter(Boolean).join(' / ');
    }

    function deviceSessionAcceptedRecords(data) {
        const records = Array.isArray(data?.records) ? data.records : [];
        return records.filter(item => item && item.accepted !== false &&
            (Number.isInteger(Number(item.stage_id)) || /^S[0-2]$/.test(String(item.stage_name || ''))));
    }

    function deviceSessionActionTruth(data) {
        const safety = data?.safety && typeof data.safety === 'object' ? data.safety : {};
        const cleanup = data?.cleanup && typeof data.cleanup === 'object' ? data.cleanup : {};
        return {
            commandSent: data?.command_sent === true || safety.device_write_attempted === true ||
                Number(safety.command_write_attempts || 0) > 0,
            captureStarted: data?.capture_started === true || safety.capture_started === true,
            zeroWrite: data?.command_sent === false || safety.zero_write === true,
            cleanupComplete: cleanup.complete === true || safety.cleanup_complete === true,
            deviceLeftSafe: safety.device_left_safe !== false,
        };
    }

    function deviceSessionCaptureFactsView(data) {
        const facts = data?.capture_facts && typeof data.capture_facts === 'object'
            ? data.capture_facts : {};
        const records = deviceSessionAcceptedRecords(data);
        const issues = Array.isArray(facts.issues) ? facts.issues : [];
        const truth = deviceSessionActionTruth(data);
        return {
            success: data?.success === true,
            status: String(facts.status || data?.status || 'BLOCKED_BY_CAPTURE_FACTS'),
            ready: facts.ready === true,
            provenance: 'DEVICE_TCF1',
            never_release: true,
            qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
            issues,
            missing_fields: issues
                .filter(item => String(item?.code || '') === 'MISSING_FIELD')
                .map(item => item.path),
            records,
            artifact: facts.artifact || null,
            wire: { record_count: records.length },
            command_sent: truth.commandSent,
            device_connected: true,
            device_connection_created: false,
            slipway_moved: false,
            capture_started: truth.captureStarted,
            production_database_written: false,
            flash_written: false,
            training_started: false,
            regression_started: false,
            release_eligible: false,
        };
    }

    function renderDeviceSessionTimeline(data, mode) {
        const records = deviceSessionAcceptedRecords(data);
        const serialized = JSON.stringify([
            data.timeline, data.session_trace, data.events, data.steps,
            data.command_plan, data.commands, data.cleanup,
        ].filter(Boolean)).toUpperCase();
        const explicit = {
            ENTER_AF: /ENTER_AF|\"AF\"|CMD_AF/.test(serialized),
            ENABLE_E9: /ENABLE_E9|E9_ENABLE/.test(serialized),
            CAPTURE_S0: records.some(item => Number(item.stage_id) === 0 || item.stage_name === 'S0') || /CAPTURE_S0|CC_S0/.test(serialized),
            CAPTURE_S1: records.some(item => Number(item.stage_id) === 1 || item.stage_name === 'S1') || /CAPTURE_S1|CC_S1/.test(serialized),
            CAPTURE_S2: records.some(item => Number(item.stage_id) === 2 || item.stage_name === 'S2') || /CAPTURE_S2|CC_S2/.test(serialized),
            DISABLE_E9: /DISABLE_E9|E9_DISABLE/.test(serialized),
            EXIT_EB: /EXIT_EB|\"EB\"|CMD_EB/.test(serialized),
        };
        document.querySelectorAll('[data-device-session-step]').forEach(element => {
            const key = element.dataset.deviceSessionStep;
            const label = element.querySelector('em');
            let stateName = 'NOT_RUN';
            if (mode === 'plan') stateName = explicit[key] ? 'PLANNED' : 'NOT_REPORTED';
            else if (explicit[key]) stateName = key.startsWith('CAPTURE_') ? 'RECEIVED' : 'DONE';
            else if (data.success === false) stateName = 'NOT_REACHED';
            element.dataset.state = stateName;
            if (label) label.textContent = stateName;
        });
    }

    function renderDeviceSession(response, mode) {
        const data = unwrapApiResult(response) || {};
        if (mode === 'plan') state.deviceSessionPlan = data;
        else state.deviceSessionResult = data;
        const records = deviceSessionAcceptedRecords(data);
        const issues = Array.isArray(data.issues) ? data.issues : [];
        const truth = deviceSessionActionTruth(data);
        const statusName = String(data.status || (mode === 'plan' ? 'PLAN_RETURNED' : 'BLOCKED'));
        const ready = mode === 'plan'
            ? data.success === true
            : data.success === true && data.capture_facts?.ready === true;
        const status = $('tof-device-session-status');
        if (status) {
            const prefix = mode === 'plan' ? 'READ_ONLY_PLAN' : 'DEVICE_SESSION';
            status.textContent = prefix + ' / ' + statusName + '；request=' +
                displayItem(data.expected_request_id ?? data.request_id ?? 'NOT_REPORTED') +
                '；三段=' + records.length + '/3；command_sent=' +
                String(truth.commandSent) + '；capture_started=' +
                String(truth.captureStarted);
            status.className = 'tof-ingress-status ' + (ready ? (mode === 'plan' ? 'warn' : 'good') : 'bad');
        }
        const badge = $('tof-device-session-badge');
        if (badge) {
            badge.textContent = mode === 'plan' ? 'PLAN_READY' : statusName;
            badge.className = 'tof-device-session-badge ' +
                (ready ? (mode === 'plan' ? 'tone-info' : 'tone-good') : 'tone-bad');
        }
        const cleanup = mode === 'plan' ? 'NOT_REQUIRED' :
            (truth.cleanupComplete ? 'COMPLETE' : 'INCOMPLETE');
        const summary = $('tof-device-session-summary');
        if (summary) {
            const rows = [
                ['会话模式', mode === 'plan' ? 'READ_ONLY / ZERO_WRITE' : 'AUTHORIZED_DEVICE_SESSION'],
                ['Request / 三段', displayItem(data.expected_request_id ?? data.request_id ?? 'NOT_REPORTED') + ' / ' + records.length + ' of 3'],
                ['命令与采集', 'command_sent=' + String(truth.commandSent) + ' / capture_started=' + String(truth.captureStarted)],
                ['清理与发布', 'cleanup=' + cleanup + ' / device_safe=' + String(truth.deviceLeftSafe) + ' / release=false'],
            ];
            summary.innerHTML = rows.map(([name, value]) =>
                '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>'
            ).join('');
        }
        captureFactsIssueList(
            'tof-device-session-issues',
            issues.map(deviceSessionIssueText),
            ready ? '后端未报告问题' : '后端未返回具体问题'
        );
        const raw = $('tof-device-session-result');
        if (raw) raw.textContent = JSON.stringify(data, null, 2);
        renderDeviceSessionTimeline(data, mode);
        scheduleInstrumentChrome();
    }

    async function planDeviceSession() {
        if (state.deviceSessionBusy) return;
        setDeviceSessionBusy(true, 'PLANNING');
        try {
            const request = explicitDeviceSessionRequest(false);
            const response = await API.tofPlatform.planCaptureFactsDeviceSession(request);
            renderDeviceSession(response || { success: false, status: 'EMPTY_RESPONSE', issues: [] }, 'plan');
        } catch (error) {
            renderDeviceSession({
                success: false, status: 'PLAN_INPUT_BLOCKED', read_only: true,
                command_sent: false, capture_started: false, release_eligible: false,
                issues: [{ code: 'DEVICE_SESSION_PLAN_UI_INVALID', path: 'request', detail: error?.message || String(error) }],
            }, 'plan');
        } finally {
            setDeviceSessionBusy(false);
        }
    }

    async function runDeviceSession() {
        if (state.deviceSessionBusy || !deviceSessionAuthorizationGranted()) return;
        setDeviceSessionBusy(true, 'CAPTURING');
        try {
            const request = explicitDeviceSessionRequest(true);
            const response = await API.tofPlatform.runCaptureFactsDeviceSession(request);
            renderDeviceSession(response || { success: false, status: 'EMPTY_RESPONSE', issues: [] }, 'run');
            const data = unwrapApiResult(response) || {};
            if (Array.isArray(data.records) && data.capture_facts) {
                renderCaptureFactsResult(deviceSessionCaptureFactsView(data), { deviceSession: true });
            }
        } catch (error) {
            renderDeviceSession({
                success: false, status: 'DEVICE_SESSION_UI_BLOCKED', ready: false,
                command_sent: false, capture_started: false, release_eligible: false,
                issues: [{ code: 'DEVICE_SESSION_UI_INVALID', path: 'request', detail: error?.message || String(error) }],
            }, 'run');
        } finally {
            setDeviceSessionBusy(false);
        }
    }

    function loadCaptureFactsSimulationTemplate() {
        const editor = $('tof-capture-facts-simulation');
        if (editor) editor.value = JSON.stringify(captureFactsSimulationTemplate(), null, 2);
        const status = $('tof-capture-facts-status');
        if (status) {
            status.textContent = 'SYNTHETIC_TEMPLATE_READY / NEVER_RELEASE；actual 字段为显式合成占位值，运行前必须按当前 Profile 人工复核';
            status.className = 'tof-ingress-status warn';
        }
    }

    function useValidatedProfileForCaptureFacts() {
        const status = $('tof-capture-facts-status');
        try {
            if (!state.validatedProfile) throw new Error('请先在 Profile 区完成权威快照校验');
            const context = captureFactsEditorObject('tof-capture-facts-context', 'TCF1 上下文');
            context.schema_version = 1;
            context.profile_snapshot_json = state.validatedProfile.snapshotJson;
            context.expected_profile_sha256 = state.validatedProfile.expectedProfileSha256;
            context.expected_profile_crc32 = state.validatedProfile.expectedProfileCrc32;
            context.expected_profile_version = state.validatedProfile.expectedProfileVersion;
            $('tof-capture-facts-context').value = JSON.stringify(context, null, 2);
            if (status) {
                status.textContent = 'PROFILE_IDENTITY_BOUND / 仅带入快照、SHA、CRC、version；capture_plan、version_chain、request_id 与 actual 未修改';
                status.className = 'tof-ingress-status good';
            }
        } catch (error) {
            if (status) {
                status.textContent = 'PROFILE_IDENTITY_BLOCKED / ' + (error?.message || String(error));
                status.className = 'tof-ingress-status bad';
            }
        }
    }

    async function selectCaptureFactsWire(file) {
        const fileStatus = $('tof-capture-facts-file-status');
        state.captureFactsWireFile = null;
        try {
            if (!file) throw new Error('未选择 .bin 文件');
            if (!file.name || /[\\/]/.test(file.name) || !file.name.toLowerCase().endsWith('.bin')) {
                throw new Error('只接受不含路径的 .bin 文件');
            }
            if (!Number.isInteger(file.size) || file.size < 1 || file.size > CAPTURE_FACTS_MAX_FILE_BYTES) {
                throw new Error('TCF1 文件大小必须位于 1 byte..16 MiB');
            }
            const bytes = new Uint8Array(await file.arrayBuffer());
            state.captureFactsWireFile = {
                name: file.name,
                size: bytes.byteLength,
                wireB64: bytesToBase64(bytes),
            };
            if (fileStatus) {
                fileStatus.textContent = file.name + ' / ' + formatBytes(bytes.byteLength) +
                    ' / READY_TO_TRANSFER（浏览器未解码 TCF1）';
                fileStatus.className = 'tof-capture-facts-file good';
            }
        } catch (error) {
            if (fileStatus) {
                fileStatus.textContent = 'FILE_BLOCKED / ' + (error?.message || String(error));
                fileStatus.className = 'tof-capture-facts-file bad';
            }
        }
    }

    function captureFactsIssueList(elementId, values, emptyText) {
        const root = $(elementId);
        if (!root) return;
        const items = Array.isArray(values) ? values : [];
        root.innerHTML = items.length ? items.map(item => {
            const text = item && typeof item === 'object'
                ? [item.code, item.path, item.detail].filter(Boolean).join(' / ')
                : displayItem(item);
            return '<li>' + esc(text) + '</li>';
        }).join('') : '<li>' + esc(emptyText) + '</li>';
    }

    function captureFactsClosedResult(code, path, detail, synthetic = false) {
        return {
            success: false,
            status: 'BLOCKED_BY_CAPTURE_FACTS',
            ready: false,
            provenance: synthetic ? 'SYNTHETIC_ONLY' : 'EXTERNAL_TCF1',
            never_release: true,
            qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
            issues: [{ code, path, detail }],
            missing_fields: [],
            records: [],
            read_only: true,
            ...Object.fromEntries(CAPTURE_FACTS_SAFETY_FLAGS.map(name => [name, false])),
        };
    }

    function renderCaptureFactsResult(response, options = {}) {
        const data = unwrapApiResult(response) || {};
        const synthetic = options.synthetic === true || data.provenance === 'SYNTHETIC_ONLY';
        const deviceSession = options.deviceSession === true;
        if (synthetic) state.captureFactsSimulationResult = data;
        else state.captureFactsResult = data;
        if (synthetic && typeof data.wire_b64 === 'string') {
            state.captureFactsGeneratedWireB64 = data.wire_b64;
        } else if (!options.keepGeneratedWire) {
            state.captureFactsGeneratedWireB64 = '';
        }

        const statusName = String(data.status || 'BLOCKED_BY_CAPTURE_FACTS');
        const ready = data.ready === true && statusName === 'READY';
        const safetyClosed = deviceSession
            ? data.device_connection_created === false && data.slipway_moved === false &&
                data.production_database_written === false && data.flash_written === false &&
                data.training_started === false && data.regression_started === false &&
                data.release_eligible === false
            : CAPTURE_FACTS_SAFETY_FLAGS.every(name => data[name] === false);
        const neverRelease = data.never_release === true && data.release_eligible === false;
        const status = $('tof-capture-facts-status');
        if (status) {
            status.textContent = (synthetic ? 'SYNTHETIC_ONLY / NEVER_RELEASE / ' : '') +
                statusName + '；三段=' + (Array.isArray(data.records) ? data.records.length : 0) +
                '；动作边界=' + (safetyClosed
                    ? (deviceSession ? 'CONTROLLED_DEVICE_CAPTURE' : 'ALL_FALSE')
                    : 'INCOMPLETE') +
                '；T1=' + displayItem(data.qualification?.T1 || 'NOT_CREATED') + '。';
            status.className = 'tof-ingress-status ' +
                (ready ? (synthetic ? 'warn' : 'good') : 'bad');
        }

        const summary = $('tof-capture-facts-summary');
        if (summary) {
            const wire = data.wire || {};
            const rows = [
                ['准入状态', statusName + ' / ready=' + String(Boolean(data.ready))],
                ['证据等级', synthetic ? 'SYNTHETIC_ONLY / NEVER_RELEASE' : displayItem(data.provenance || 'EXTERNAL_TCF1')],
                ['Wire', wire.size_bytes != null
                    ? formatBytes(wire.size_bytes) + ' / ' + displayItem(wire.sha256) +
                        ' / records=' + displayItem(wire.record_count)
                    : 'NOT_AVAILABLE'],
                ['安全与发布', 'actions=' + (safetyClosed
                    ? (deviceSession ? 'controlled capture only' : 'all false')
                    : 'not closed') +
                    ' / never_release=' + String(neverRelease)],
            ];
            summary.innerHTML = rows.map(([name, value]) =>
                '<div><dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd></div>'
            ).join('');
        }

        const records = Array.isArray(data.records) ? data.records : [];
        const body = $('tof-capture-facts-stage-body');
        if (body) {
            body.innerHTML = [0, 1, 2].map(stageId => {
                const item = records.find(record =>
                    Number(record.stage_id) === stageId || record.stage_name === 'S' + stageId
                );
                if (!item) {
                    return '<tr><td>S' + stageId + '</td><td colspan="5">NOT_RECEIVED</td></tr>';
                }
                const crc = [item.sample_payload_crc32, item.header_crc32, item.record_crc32]
                    .map(value => displayItem(value)).join(' / ');
                return '<tr><td>' + esc(item.stage_name || 'S' + stageId) + '</td>' +
                    '<td>' + esc(displayItem(item.capture_sequence)) + '</td>' +
                    '<td>' + esc(displayItem(item.request_id)) + '</td>' +
                    '<td>' + esc(displayItem(item.waveform_semantics)) + '</td>' +
                    '<td>' + esc(displayItem(item.sample_count)) + '</td>' +
                    '<td>' + esc(crc) + '</td></tr>';
            }).join('');
        }
        captureFactsIssueList('tof-capture-facts-missing-fields', data.missing_fields, '无缺失字段');
        captureFactsIssueList('tof-capture-facts-issues', data.issues, ready ? '无问题' : '后端未返回具体问题');
        const download = $('tof-download-capture-facts-wire');
        if (download) download.disabled = !state.captureFactsGeneratedWireB64;
        scheduleInstrumentChrome();
    }

    function setCaptureFactsBusy(busy) {
        state.captureFactsBusy = busy;
        for (const id of ['tof-import-capture-facts', 'tof-run-capture-facts-simulation']) {
            if ($(id)) $(id).disabled = busy;
        }
    }

    async function importCaptureFacts() {
        if (state.captureFactsBusy) return;
        setCaptureFactsBusy(true);
        try {
            if (!state.captureFactsWireFile?.wireB64) {
                throw new Error('请先选择 1 byte..16 MiB 的 .bin 文件');
            }
            const context = assertExplicitCaptureFactsContext(
                captureFactsEditorObject('tof-capture-facts-context', 'TCF1 上下文')
            );
            const request = { ...context, wire_b64: state.captureFactsWireFile.wireB64 };
            const response = await API.tofPlatform.importCaptureFacts(JSON.stringify(request));
            renderCaptureFactsResult(
                response || captureFactsClosedResult('EMPTY_RESPONSE', 'api', '后端未返回结果')
            );
        } catch (error) {
            renderCaptureFactsResult(captureFactsClosedResult(
                'CAPTURE_FACTS_UI_INPUT_INVALID', 'request', error?.message || String(error)
            ));
        } finally {
            setCaptureFactsBusy(false);
        }
    }

    async function runCaptureFactsSimulation() {
        if (state.captureFactsBusy) return;
        setCaptureFactsBusy(true);
        try {
            const request = assertExplicitCaptureFactsContext(
                captureFactsEditorObject('tof-capture-facts-simulation', 'TCF1 合成观测')
            );
            if (request.capture_plan.dataset_role !== 'SYNTHETIC') {
                throw new Error('合成仿真 capture_plan.dataset_role 必须显式为 SYNTHETIC');
            }
            const response = await API.tofPlatform.runCaptureFactsSimulation(JSON.stringify(request));
            renderCaptureFactsResult(
                response || captureFactsClosedResult(
                    'EMPTY_RESPONSE', 'api', '后端未返回结果', true
                ),
                { synthetic: true }
            );
        } catch (error) {
            renderCaptureFactsResult(captureFactsClosedResult(
                'SYNTHETIC_CAPTURE_FACTS_UI_INVALID',
                'simulation',
                error?.message || String(error),
                true
            ), { synthetic: true });
        } finally {
            setCaptureFactsBusy(false);
        }
    }

    function downloadCaptureFactsWire() {
        const encoded = state.captureFactsGeneratedWireB64;
        if (!encoded) return;
        try {
            const binary = window.atob(encoded);
            const bytes = new Uint8Array(binary.length);
            for (let index = 0; index < binary.length; index += 1) {
                bytes[index] = binary.charCodeAt(index);
            }
            const blob = new Blob([bytes], { type: 'application/octet-stream' });
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = 'tof_capture_facts_synthetic_' +
                new Date().toISOString().replace(/[:.]/g, '-') + '.bin';
            document.body.appendChild(link);
            link.click();
            link.remove();
            URL.revokeObjectURL(url);
        } catch (error) {
            renderCaptureFactsResult(captureFactsClosedResult(
                'WIRE_DOWNLOAD_FAILED', 'wire_b64', error?.message || String(error), true
            ), { synthetic: true, keepGeneratedWire: true });
        }
    }

    function realEvidencePackagePreview(root, expectedRole) {
        const value = traceObject(root, expectedRole + ' 外部证据包根节点');
        if (value.schema_version !== 1) throw new Error(expectedRole + ' 包 schema_version 必须为 1');
        if (value.dataset_role !== expectedRole) {
            throw new Error(expectedRole + ' 文件内 dataset_role 必须固定为 ' + expectedRole);
        }
        if (!Array.isArray(value.bundle_manifests) || !value.bundle_manifests.length) {
            throw new Error(expectedRole + ' 包至少需要一个 bundle_manifest');
        }
        const profile = traceObject(value.profile_identity, expectedRole + ' profile_identity');
        const profileSha = String(profile.content_sha256 || '').trim().toUpperCase();
        if (!/^[0-9A-F]{64}$/.test(profileSha) || /^0+$/.test(profileSha)) {
            throw new Error(expectedRole + ' profile_identity.content_sha256 非法');
        }
        if (!Number.isInteger(profile.profile_version) || profile.profile_version <= 0) {
            throw new Error(expectedRole + ' profile_identity.profile_version 必须是正整数');
        }
        if (!Number.isInteger(profile.content_crc32) ||
            profile.content_crc32 < 0 || profile.content_crc32 > 0xFFFFFFFF) {
            throw new Error(expectedRole + ' profile_identity.content_crc32 必须是 U32');
        }
        return {
            role: expectedRole,
            groupCount: value.bundle_manifests.length,
            profileSha256: profileSha,
            profileCrc32: profile.content_crc32,
            profileVersion: profile.profile_version,
        };
    }

    async function readRealEvidenceFile(file, expectedRole) {
        if (!file) throw new Error(expectedRole + ' 文件未选择');
        if (!file.name || /[\\/]/.test(file.name) || !file.name.toLowerCase().endsWith('.json')) {
            throw new Error(expectedRole + ' 必须选择不含路径的 .json 文件');
        }
        if (!Number.isInteger(file.size) || file.size <= 0 || file.size > REAL_EVIDENCE_MAX_FILE_BYTES) {
            throw new Error(expectedRole + ' 文件大小必须位于 1 byte 到 64 MiB');
        }
        const bytes = new Uint8Array(await file.arrayBuffer());
        const sha256 = await sha256Bytes(bytes);
        let text;
        try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes).replace(/^\uFEFF/, ''); }
        catch (error) { throw new Error(expectedRole + ' 必须是 UTF-8 JSON：' + error.message); }
        let root;
        try { root = JSON.parse(text); }
        catch (error) { throw new Error(expectedRole + ' JSON 无法解析：' + error.message); }
        return {
            descriptor: {
                file_name: file.name,
                size_bytes: bytes.byteLength,
                sha256,
                content_base64: bytesToBase64(bytes),
            },
            preview: realEvidencePackagePreview(root, expectedRole),
        };
    }

    function realEvidenceLocalBlockers() {
        const blockers = [];
        for (const role of ['TRAIN', 'VALIDATE']) {
            if (state.realEvidenceErrors[role]) blockers.push(role + '_FILE_INVALID：' + state.realEvidenceErrors[role]);
            else if (!state.realEvidenceFiles[role]) blockers.push(role + '_FILE_MISSING：请独立选择 ' + role + ' 外部 JSON 文件');
        }
        const train = state.realEvidenceFiles.TRAIN;
        const validate = state.realEvidenceFiles.VALIDATE;
        if (train && validate) {
            if (train.descriptor.sha256 === validate.descriptor.sha256) {
                blockers.push('TRAIN_VALIDATE_FILE_REUSED：两侧文件 SHA-256 相同');
            }
            if (train.preview.profileSha256 !== validate.preview.profileSha256 ||
                train.preview.profileCrc32 !== validate.preview.profileCrc32 ||
                train.preview.profileVersion !== validate.preview.profileVersion) {
                blockers.push('PROFILE_MISMATCH：两侧文件绑定的 Profile 身份不一致');
            }
        }
        return blockers;
    }

    function renderRealEvidenceImportState() {
        const result = state.realEvidenceImportResult;
        const precheck = result?.import_precheck || {};
        const serverFiles = precheck.files || {};
        const train = state.realEvidenceFiles.TRAIN;
        const validate = state.realEvidenceFiles.VALIDATE;
        const trainFacts = serverFiles.TRAIN || {};
        const validateFacts = serverFiles.VALIDATE || {};
        const profile = precheck.profile || (train && validate &&
            train.preview.profileSha256 === validate.preview.profileSha256 &&
            train.preview.profileCrc32 === validate.preview.profileCrc32 &&
            train.preview.profileVersion === validate.preview.profileVersion ? {
                content_sha256: train.preview.profileSha256,
                content_crc32: train.preview.profileCrc32,
                profile_version: train.preview.profileVersion,
                cross_file_match: true,
            } : null);
        const isolation = precheck.split_isolation || {};
        const isolationDimensions = [
            'truth_group_id', 'session_id', 'device_id', 'temperature_batch_id',
        ];
        const isolationReady = isolationDimensions.every(key =>
            isolation[key] && Array.isArray(isolation[key].overlap)
        );
        const rows = [
            ['TRAIN/T1 文件', trainFacts.file_name || train?.descriptor.file_name || 'NOT_SELECTED'],
            ['TRAIN SHA-256', trainFacts.computed_sha256 || train?.descriptor.sha256 || '--'],
            ['TRAIN 角色 / 组数', (trainFacts.package_role || train?.preview.role || '--') + ' / ' +
                displayItem(trainFacts.group_count ?? train?.preview.groupCount)],
            ['VALIDATE/V1 文件', validateFacts.file_name || validate?.descriptor.file_name || 'NOT_SELECTED'],
            ['VALIDATE SHA-256', validateFacts.computed_sha256 || validate?.descriptor.sha256 || '--'],
            ['VALIDATE 角色 / 组数', (validateFacts.package_role || validate?.preview.role || '--') + ' / ' +
                displayItem(validateFacts.group_count ?? validate?.preview.groupCount)],
            ['共同 Profile SHA/CRC/version', profile ? (profile.content_sha256 + ' / ' +
                profile.content_crc32 + ' / v' + profile.profile_version +
                ' / match=' + String(profile.cross_file_match)) : 'NOT_BOUND'],
            ['资格请求 SHA-256', precheck.qualification_request_sha256 || 'NOT_CREATED'],
            ['四维隔离', isolationReady ? displayList(Object.fromEntries(
                isolationDimensions.map(key =>
                    [key, isolation[key].overlap.length ?
                        ('LEAK=' + displayList(isolation[key].overlap)) : 'NO_OVERLAP']
                ))) : '等待后端复验'],
            ['动作安全位', result ?
                'T1身份=' + displayItem(result.real_t1_identity_created) +
                '；V1身份=' + displayItem(result.real_v1_identity_created) +
                '；device=' + displayItem(result.device_connected) +
                '；slipway=' + displayItem(result.slipway_moved) +
                '；database read/write=' + displayItem(result.production_database_read) +
                '/' + displayItem(result.production_database_written) +
                '；flash=' + displayItem(result.flash_written) : '等待后端只读安全位'],
        ];
        const summary = $('tof-real-evidence-summary');
        if (summary) summary.innerHTML = rows.map(([name, value]) =>
            '<dt>' + esc(name) + '</dt><dd>' + esc(displayItem(value)) + '</dd>'
        ).join('');

        const localBlockers = realEvidenceLocalBlockers();
        const safetyFields = [
            'real_t1_identity_created', 'real_v1_identity_created', 'command_sent',
            'device_connected', 'slipway_moved', 'capture_started',
            'production_database_read', 'production_database_written',
            'flash_written', 'release_eligible',
        ];
        const safetyClosed = !!result && safetyFields.every(key => result[key] === false);
        const passed = result?.success === true &&
            result?.status === 'T1_V1_QUALIFIED' && safetyClosed;
        const serverBlockers = [
            ...(Array.isArray(precheck.blockers) ? precheck.blockers : []),
            ...(Array.isArray(result?.qualification_result?.blockers) ? result.qualification_result.blockers : []),
        ].map(displayItem);
        if (result && !passed && !serverBlockers.length) {
            serverBlockers.push('QUALIFICATION_NOT_PROVEN：导入或资格结果未形成一致的通过状态');
        }
        const blockers = result ? serverBlockers : localBlockers;
        const blockerElement = $('tof-real-evidence-blockers');
        if (blockerElement) {
            blockerElement.innerHTML = blockers.length
                ? '<strong>失败关闭：</strong><ul>' + blockers.map(item => '<li>' + esc(item) + '</li>').join('') + '</ul>'
                : passed
                    ? '<strong style="color:#86efac">复验与资格通过：</strong>文件 SHA、Profile、角色、真实来源、三段原子性与四维隔离均已由后端执行。'
                    : '<strong style="color:#86efac">输入可执行：</strong>两份文件已独立选择；后端仍将复验字节 SHA、Profile、角色、真实来源、三段原子性和四维隔离。';
        }
        const status = $('tof-real-evidence-status');
        if (status) {
            if (state.realEvidenceImportBusy) {
                status.textContent = 'RUNNING / 正在复算两份文件 SHA 并执行资格服务';
                status.className = 'tof-ingress-status';
            } else if (result) {
                status.textContent = (result.status || 'BLOCKED') + ' / ' +
                    (passed ? '导入预检与数据资格通过；未创建持久 T1/V1 身份' : '见阻塞与结构化结果');
                status.className = 'tof-ingress-status ' + (passed ? 'good' : 'bad');
            } else if (!localBlockers.length) {
                status.textContent = 'FILES_READY / 两份独立文件已计算 SHA，等待后端复验与资格执行';
                status.className = 'tof-ingress-status good';
            } else {
                status.textContent = 'INPUT_BLOCKED / ' + localBlockers.join('；');
                status.className = 'tof-ingress-status bad';
            }
        }
        const button = $('tof-run-real-evidence-import');
        if (button) button.disabled = state.realEvidenceImportBusy || !!localBlockers.length;
    }

    async function selectRealEvidenceFile(file, role) {
        state.realEvidenceImportResult = null;
        state.realEvidenceFiles[role] = null;
        state.realEvidenceErrors[role] = null;
        const status = $('tof-real-evidence-status');
        if (status) status.textContent = 'HASHING / 正在读取 ' + role + ' 原始字节并计算 SHA-256';
        try { state.realEvidenceFiles[role] = await readRealEvidenceFile(file, role); }
        catch (error) { state.realEvidenceErrors[role] = error?.message || String(error); }
        renderRealEvidenceImportState();
    }

    async function runRealEvidenceImport() {
        if (state.realEvidenceImportBusy) return;
        const blockers = realEvidenceLocalBlockers();
        if (blockers.length) {
            renderRealEvidenceImportState();
            return;
        }
        state.realEvidenceImportBusy = true;
        state.realEvidenceImportResult = null;
        renderRealEvidenceImportState();
        if ($('tof-real-evidence-result')) $('tof-real-evidence-result').textContent =
            '正在执行离线导入预检和既有 qualification 服务；不会读取正式数据库或连接设备。';
        try {
            const request = {
                schema_version: 1,
                train_file: state.realEvidenceFiles.TRAIN.descriptor,
                validate_file: state.realEvidenceFiles.VALIDATE.descriptor,
            };
            state.realEvidenceImportResult = unwrapApiResult(
                await API.tofPlatform.importRealT1V1Evidence(request)
            ) || { success: false, status: 'BLOCKED', import_precheck: { blockers: [
                { code: 'EMPTY_RESPONSE', detail: '后端未返回离线导入结果' }
            ] } };
        } catch (error) {
            state.realEvidenceImportResult = {
                success: false, status: 'BLOCKED',
                import_precheck: { blockers: [
                    { code: 'REAL_EVIDENCE_API_FAILED', detail: error?.message || String(error) }
                ] },
                qualification_request: null, qualification_result: null,
            };
        } finally {
            state.realEvidenceImportBusy = false;
            renderRealEvidenceImportState();
            if ($('tof-real-evidence-result')) $('tof-real-evidence-result').textContent =
                boundedJson(state.realEvidenceImportResult, 60000);
        }
    }

    async function runDatasetQualification() {
        if (state.datasetQualificationBusy) return;
        let request;
        try { request = parseOfflineGateRequest('tof-dataset-qualification-request', 'T1/V1 资格'); }
        catch (error) {
            renderOfflineGateResult('tof-dataset-qualification-status', 'tof-dataset-qualification-result', { status: 'INPUT_BLOCKED', blockers: [{ code: 'INPUT_INVALID', detail: error.message }] }, 'T1_V1_QUALIFIED');
            return;
        }
        state.datasetQualificationBusy = true;
        if ($('tof-run-dataset-qualification')) $('tof-run-dataset-qualification').disabled = true;
        if ($('tof-dataset-qualification-status')) $('tof-dataset-qualification-status').textContent = 'RUNNING / 后端正在复验三段原子性、角色等级和集合隔离';
        try {
            const data = unwrapApiResult(await API.tofPlatform.qualifyT1V1Datasets(request)) || {};
            state.datasetQualificationResult = data;
            renderOfflineGateResult('tof-dataset-qualification-status', 'tof-dataset-qualification-result', data, 'T1_V1_QUALIFIED');
        } catch (error) {
            renderOfflineGateResult('tof-dataset-qualification-status', 'tof-dataset-qualification-result', { status: 'BLOCKED', blockers: [{ code: 'T1_V1_API_FAILED', detail: error?.message || String(error) }] }, 'T1_V1_QUALIFIED');
        } finally {
            state.datasetQualificationBusy = false;
            if ($('tof-run-dataset-qualification')) $('tof-run-dataset-qualification').disabled = false;
        }
    }

    async function runCrossEndTraceCompare() {
        if (state.crossEndTraceBusy) return;
        let request;
        try {
            if (state.crossEndTraceMode === 'auto') {
                const facts = autoCrossEndTraceFacts();
                if (!facts.request) {
                    throw new Error(facts.blockers.join('；'));
                }
                request = facts.request;
                if ($('tof-cross-end-trace-request')) {
                    $('tof-cross-end-trace-request').value = JSON.stringify(request, null, 2);
                }
            } else {
                request = parseOfflineGateRequest('tof-cross-end-trace-request', '跨端 Trace');
                validateTraceComparisonRequest(request);
            }
        }
        catch (error) {
            renderOfflineGateResult(
                'tof-cross-end-trace-status', 'tof-cross-end-trace-result',
                closedTraceFailure('TRACE_IDENTITY_INPUT_BLOCKED', error?.message || String(error)),
                'CROSS_END_TRACE_MATCH'
            );
            return;
        }
        state.crossEndTraceBusy = true;
        if ($('tof-run-cross-end-trace')) $('tof-run-cross-end-trace').disabled = true;
        if ($('tof-cross-end-trace-status')) $('tof-cross-end-trace-status').textContent = 'RUNNING / 后端正在核对身份并逐模块精确比较';
        try {
            const data = unwrapApiResult(await API.tofPlatform.compareCrossEndTraces(request)) || {};
            state.crossEndTraceResult = data;
            renderOfflineGateResult('tof-cross-end-trace-status', 'tof-cross-end-trace-result', data, 'CROSS_END_TRACE_MATCH');
        } catch (error) {
            renderOfflineGateResult(
                'tof-cross-end-trace-status', 'tof-cross-end-trace-result',
                closedTraceFailure('TRACE_API_FAILED', error?.message || String(error)),
                'CROSS_END_TRACE_MATCH'
            );
        } finally {
            state.crossEndTraceBusy = false;
            if ($('tof-run-cross-end-trace')) $('tof-run-cross-end-trace').disabled = false;
        }
    }

    function formatBytes(value) {
        const size = Number(value);
        if (!Number.isFinite(size) || size < 0) return displayItem(value);
        if (size < 1024) return size + ' bytes';
        if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KiB';
        return (size / (1024 * 1024)).toFixed(1) + ' MiB';
    }

    function ingressParts(data) {
        const summary = data?.summary || data?.scan_summary || {};
        const counts = data?.classification_counts || data?.status_counts || data?.counts || summary.classification_counts || summary.counts || {};
        const groups = firstValue(data?.groups, data?.candidate_groups, data?.group_results, data?.group_diagnostics, []);
        return { summary, counts, groups: Array.isArray(groups) ? groups : [] };
    }

    function ingressCount(data, summary, counts, names) {
        return firstValue(
            objectValue(counts, names),
            objectValue(summary, names),
            objectValue(data, names),
            0
        );
    }

    function stringList(value) {
        if (!Array.isArray(value)) return [];
        return value.filter(item => item !== undefined && item !== null && item !== '').map(String);
    }

    function setFilterOptions(elementId, values, emptyLabel) {
        const element = $(elementId);
        if (!element) return;
        const selected = element.value;
        const unique = Array.from(new Set(stringList(values))).sort((left, right) =>
            left.localeCompare(right, undefined, { numeric: true })
        );
        element.innerHTML = '<option value="">' + esc(emptyLabel) + '</option>' + unique.map(value =>
            '<option value="' + esc(value) + '">' + esc(value) + '</option>'
        ).join('');
        if (unique.includes(selected)) element.value = selected;
    }

    function populateInventoryFilters(data, groups) {
        const facets = data?.filter_facets || {};
        const fromGroups = key => groups.flatMap(group => stringList(group[key]));
        setFilterOptions('tof-inventory-session-filter', firstValue(facets.session_ids, groups.map(group => group.session_id)), '全部 Session');
        setFilterOptions('tof-inventory-classification-filter', firstValue(facets.classifications, groups.map(group => group.classification)), '全部分级');
        setFilterOptions('tof-inventory-reason-filter', firstValue(facets.reason_codes, fromGroups('reason_codes')), '全部原因码');
        setFilterOptions('tof-inventory-missing-filter', firstValue(facets.missing_fields, fromGroups('missing_fields')), '全部缺失字段');
        setFilterOptions('tof-inventory-reflectance-filter', firstValue(facets.reflectances, groups.map(group => group.condition?.reflectance)), '全部反射率');
    }

    function inventorySearchText(group) {
        const condition = group.condition || {};
        return [
            group.inventory_id, group.legacy_pair_id, group.truth_group_id,
            group.session_id, condition.target_mm, condition.actual_pos_mm,
            condition.reflectance, condition.sample_repeat,
            ...(group.frame_ids || []), ...(group.stage_sequence || []),
            ...(group.reason_codes || []), ...(group.missing_fields || []),
        ].filter(value => value !== undefined && value !== null).join(' ').toLowerCase();
    }

    function filteredInventoryGroups() {
        const session = $('tof-inventory-session-filter')?.value || '';
        const classification = $('tof-inventory-classification-filter')?.value || '';
        const reason = $('tof-inventory-reason-filter')?.value || '';
        const missing = $('tof-inventory-missing-filter')?.value || '';
        const reflectance = $('tof-inventory-reflectance-filter')?.value || '';
        const query = ($('tof-inventory-search')?.value || '').trim().toLowerCase();
        return state.inventoryGroups.filter(group => {
            if (session && String(group.session_id) !== session) return false;
            if (classification && String(group.classification) !== classification) return false;
            if (reason && !stringList(group.reason_codes).includes(reason)) return false;
            if (missing && !stringList(group.missing_fields).includes(missing)) return false;
            if (reflectance && String(group.condition?.reflectance ?? '') !== reflectance) return false;
            return !query || inventorySearchText(group).includes(query);
        });
    }

    function renderIngressIdentity(data) {
        const root = $('tof-ingress-identity');
        if (!root) return;
        const database = firstValue(data?.database_identity, data?.database, data?.db_identity, {});
        const db = (database && typeof database === 'object') ? database : { identity: database };
        const path = firstValue(db.path, db.resolved_path, db.db_path, data?.db_path, data?.database_path, '--');
        const digest = firstValue(db.sha256, db.database_sha256, db.fingerprint, db.identity, data?.database_sha256, '--');
        const size = firstValue(db.size_bytes, db.file_size_bytes, data?.database_size_bytes);
        const modified = firstValue(db.modified_at, db.mtime, db.last_modified, data?.database_modified_at, '--');
        const mode = (data?.read_only === false || db.read_only === false) ? '后端未确认只读' : 'READ_ONLY / 不连接设备';
        const rows = [
            ['数据库路径', path],
            ['身份摘要', digest],
            ['文件大小', size == null ? '--' : formatBytes(size)],
            ['最后修改', modified],
            ['扫描模式', mode],
            ['库存契约', 'v' + displayItem(data?.inventory_schema_version || '--')],
            ['旧表可进入 T1', data?.truthfulness?.legacy_range_snapshots_can_be_t1 === false ? 'false / 必须新采原子三段事务' : '未确认'],
        ];
        root.innerHTML = rows.map(([name, value]) =>
            '<dt>' + esc(name) + '</dt><dd>' + esc(displayItem(value)) + '</dd>'
        ).join('');
    }

    function renderIssueList(elementId, value, emptyText) {
        const root = $(elementId);
        if (!root) return;
        let items = [];
        if (Array.isArray(value)) items = value.map(displayItem);
        else if (value && typeof value === 'object') {
            items = Object.entries(value).map(([key, item]) => key + '：' + displayItem(item));
        } else if (value != null && value !== '') items = [displayItem(value)];
        root.innerHTML = (items.length ? items : [emptyText]).map(item => '<li>' + esc(item) + '</li>').join('');
    }

    function renderIngressGroups(groups, totalCount) {
        const body = $('tof-ingress-group-body');
        const count = $('tof-inventory-visible-count');
        if (count) count.textContent = '当前可见 ' + groups.length + ' / ' + totalCount + ' 组；旧库存禁止训练和发布';
        if (!body) return;
        if (!groups.length) {
            body.innerHTML = '<tr><td colspan="7">当前筛选没有匹配组；可清空筛选，未写数据库。</td></tr>';
            return;
        }
        body.innerHTML = groups.map((group, index) => {
            const id = firstValue(group.inventory_id, group.legacy_pair_id, group.truth_group_id, group.group_id, group.group_key, group.candidate_group_id, group.id, '候选组 ' + (index + 1));
            const condition = group.condition || {};
            const stages = firstValue(group.stage_sequence, group.stages, group.frame_ids, group.frame_count, '--');
            const grade = firstValue(group.classification, group.admission_class, group.grade, group.status, group.level, '--');
            const route = firstValue(group.inventory_route, group.route, '--');
            const reasons = firstValue(group.reason_codes, group.reasons, group.reason, group.diagnostics, '--');
            const missing = firstValue(group.missing_fields, group.missing_field_paths, group.missing, '--');
            const recapture = firstValue(group.recapture_action, group.recapture_suggestions, group.recapture_advice, group.suggestions, group.next_actions, '--');
            return '<tr>' +
                '<td>' + esc(displayItem(id)) + '<br>Session ' + esc(displayItem(group.session_id)) + '</td>' +
                '<td class="tof-inventory-condition">目标=' + esc(displayItem(condition.target_mm)) + ' mm；实到=' + esc(displayItem(condition.actual_pos_mm)) + ' mm；反射率=' + esc(displayItem(condition.reflectance)) + '；重复=' + esc(displayItem(condition.sample_repeat)) + '</td>' +
                '<td>' + esc(displayList(stages)) + '<br>' + esc(displayList(group.frame_ids || [])) + '</td>' +
                '<td><span class="tof-action">' + esc(displayItem(grade)) + '</span><br>' + esc(displayItem(route)) + '<br>TRAINING_DISABLED</td>' +
                '<td class="tof-inventory-detail">' + esc(displayList(reasons)) + '</td>' +
                '<td class="tof-inventory-detail">' + esc(displayList(missing)) + '</td>' +
                '<td class="tof-inventory-detail">' + esc(displayList(recapture)) + '<br>必须新采 S0/S1/S2 原子事务</td></tr>';
        }).join('');
    }

    function applyInventoryFilters() {
        renderIngressGroups(filteredInventoryGroups(), state.inventoryGroups.length);
    }

    function renderIngress(data) {
        state.ingressResult = data || {};
        const { summary, counts, groups } = ingressParts(data || {});
        const total = ingressCount(data, summary, counts, ['total_frames', 'total_frame_count', 'frame_count']);
        const candidateCount = ingressCount(data, summary, counts, ['three_stage_candidate_groups', 'candidate_group_count', 'three_stage_groups']);
        const h1 = ingressCount(data, summary, counts, ['H1_DIAGNOSTIC_ONLY', 'H1_REPLAY_DIAGNOSTIC_ONLY', 'H1', 'h1_count', 'h1']);
        const t1 = ingressCount(data, summary, counts, ['T1_READY', 'T1_READY_FOR_REVIEW', 'T1', 't1_count', 't1']);
        const reject = ingressCount(data, summary, counts, ['REJECT_STRUCTURAL', 'REJECT', 'reject_count', 'reject']);
        if ($('tof-ingress-total-frames')) $('tof-ingress-total-frames').textContent = total;
        if ($('tof-ingress-candidate-groups')) $('tof-ingress-candidate-groups').textContent = candidateCount;
        if ($('tof-ingress-h1')) $('tof-ingress-h1').textContent = h1;
        if ($('tof-ingress-t1')) $('tof-ingress-t1').textContent = t1;
        if ($('tof-ingress-reject')) $('tof-ingress-reject').textContent = reject;
        state.inventoryGroups = groups.slice();
        populateInventoryFilters(data || {}, state.inventoryGroups);
        renderIngressIdentity(data || {});
        applyInventoryFilters();
        renderIssueList('tof-ingress-missing-fields', firstValue(data?.missing_fields, data?.missing_field_counts, summary?.missing_fields, summary?.missing_field_counts), '未汇总缺失字段');
        renderIssueList('tof-ingress-recapture', firstValue(data?.recapture_suggestions, data?.recapture_advice, data?.suggestions, summary?.recapture_suggestions), '未返回补采建议');
        setIngressStatus('只读扫描完成：' + candidateCount + ' 个三段候选组；H1=' + h1 + '，T1=' + t1 + '，REJECT=' + reject + '。老数据诊断仍不等于 T1。', 'good');
        renderWorkbenchDomain('capture-admission');
    }

    function renderIngressError(message) {
        setIngressStatus(message || 'i2 数据只读扫描失败', 'bad');
        const body = $('tof-ingress-group-body');
        if (body) body.innerHTML = '<tr><td colspan="7">扫描服务不可用；页面其他功能不受影响，未写数据库、未连接设备。</td></tr>';
    }

    function renderCaptureContract(data) {
        state.captureContract = data || {};
        const status = $('tof-capture-contract-status');
        if (status) {
            status.textContent = '代码链=' + (data?.status || '--') + '；T1=' + (data?.qualification?.T1 || 'NOT_CREATED') + '；未连接设备。';
            status.className = 'tof-ingress-status ' + (data?.success ? 'good' : 'bad');
        }
        const flow = $('tof-capture-contract-flow');
        const rows = Array.isArray(data?.flow) ? data.flow : [];
        if (flow) flow.innerHTML = rows.length ? rows.map(item => '<tr>' +
            '<td>' + esc(item.step + '. ' + item.name) + '</td>' +
            '<td>' + esc(item.implementation) + '</td>' +
            '<td>' + esc(item.runtime) + '</td>' +
            '<td>' + esc(item.output) + '</td></tr>').join('') : '<tr><td colspan="4">未返回流程</td></tr>';
        renderIssueList('tof-capture-contract-blockers', data?.blockers, '无阻塞项');
        renderIssueList('tof-capture-contract-actual', data?.required_actual_stage_fields, '未返回现场字段契约');
        renderWorkbenchDomain('capture-admission');
    }

    function renderProfileSnapshot(data) {
        state.profileValidation = data || {};
        const status = $('tof-profile-status');
        const profile = data?.profile || {};
        if (status) {
            status.textContent = 'Profile=' + (profile.content_sha256 || '--') + '；冻结候选=' + String(Boolean(data?.eligible_for_capture_freeze)) + '；尚未选择到采集配方。';
            status.className = 'tof-ingress-status ' + (data?.success ? 'good' : 'bad');
        }
        const identity = $('tof-profile-identity');
        if (identity) {
            const rows = [
                ['冻结资格', data?.eligible_for_capture_freeze ? 'IDENTITY_BOUND_PROFILE_READY' : 'BLOCKED'],
                ['Profile SHA-256', profile.content_sha256 || '--'],
                ['Profile版本', profile.profile_version ?? '--'],
                ['产品模式', profile.product_mode ?? '--'],
                ['三段配置', (profile.stage_configs || []).map(item => item.stage_name + ':' + item.stage_config_hash).join('；') || '--'],
                ['来源/发布策略', (profile.provenance_scope || '--') + ' / ' + (profile.release_policy || '--')],
            ];
            identity.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }
        const models = $('tof-profile-models');
        const rows = Array.isArray(profile.models) ? profile.models : [];
        if (models) models.innerHTML = rows.length ? rows.map(item => '<tr>' +
            '<td>' + esc(item.stage_name + ' / ' + item.signal_class) + '</td>' +
            '<td>' + esc(item.model_id + ' v' + item.model_version) + '</td>' +
            '<td>' + esc(item.required_input_mask) + '</td>' +
            '<td>' + esc(item.parameter_section) + '</td>' +
            '<td>' + esc(item.parameter_sha256) + '</td></tr>').join('') : '<tr><td colspan="5">Profile 未注册距离模型</td></tr>';
        renderAllWorkbenchDomains();
    }

    function renderFirmwareProfileExport(data) {
        state.firmwareProfileExport = data?.success ? data : null;
        const status = $('tof-firmware-profile-export-status');
        const summary = $('tof-firmware-profile-export-summary');
        const files = $('tof-firmware-profile-files');
        if (!data) {
            if (status) { status.textContent = '请先完成上方权威 Profile 校验。'; status.className = 'tof-ingress-status'; }
            if (summary) summary.innerHTML = '<dt>候选状态</dt><dd>NOT_GENERATED</dd>';
            if (files) files.innerHTML = '<li>未生成 C/H/INC/Manifest</li>';
            return;
        }
        const profile = data.profile || {};
        if (status) {
            status.textContent = data.success
                ? '候选包=' + (data.status || 'READY') + '；目标=' + (data.target_label || data.target || '--') + '；仅下载，尚未写入固件工程或设备。'
                : (data.error || '候选包生成失败');
            status.className = 'tof-ingress-status ' + (data.success ? 'good' : 'bad');
        }
        if (summary) {
            const rows = [
                ['候选状态', data.status || 'BLOCKED'],
                ['目标 / Provider', (data.target || '--') + ' / ' + (data.provider_symbol || '--')],
                ['Profile SHA-256', profile.content_sha256 || '--'],
                ['Profile版本 / Payload数', (profile.profile_version ?? '--') + ' / ' + (data.payload_count ?? 0)],
                ['安全位', 'firmware=false；device=false；slipway=false；database=false；flash=false'],
            ];
            summary.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }
        const entries = Array.isArray(data.files) ? data.files : [];
        if (files) files.innerHTML = entries.length
            ? entries.map(item => '<li><button class="tof-run-btn" type="button" data-tof-firmware-profile-download="' + esc(item.relative_path || '') + '">下载 ' + esc(item.relative_path || 'unknown') + '</button> <span>' + esc(String(item.size_bytes ?? 0)) + ' B / ' + esc(item.sha256 || '--') + '</span></li>').join('')
            : '<li>' + esc(data.error || '未返回候选文件') + '</li>';
    }

    function firmwareProfileInstallPlanHash(data) {
        return firstValue(data?.install_plan_sha256, data?.plan?.install_plan_sha256, data?.plan_sha256, '');
    }

    /* 安装计划是候选包与当前工程摘要的组合；任一输入变化都必须重新只读预检。 */
    function invalidateFirmwareProfileInstall(message = 'WAIT_PREFLIGHT / 请先执行只读预检') {
        state.firmwareProfileInstallPlan = null;
        state.firmwareProfileInstallResult = null;
        const approved = $('tof-firmware-profile-install-approved');
        if (approved) approved.checked = false;
        const status = $('tof-firmware-profile-install-status');
        if (status) { status.textContent = message; status.className = 'tof-ingress-status warn'; }
        const summary = $('tof-firmware-profile-install-summary');
        if (summary) summary.innerHTML = '<dt>安装状态</dt><dd>NOT_PREFLIGHTED</dd>';
        renderFirmwareProfileInstallGate();
    }

    function renderFirmwareProfileInstall(data, installed = false) {
        const status = $('tof-firmware-profile-install-status');
        const summary = $('tof-firmware-profile-install-summary');
        const success = data?.success === true;
        const planHash = firmwareProfileInstallPlanHash(data);
        if (!installed) state.firmwareProfileInstallPlan = success && planHash ? data : null;
        else state.firmwareProfileInstallResult = success ? data : null;
        if (status) {
            status.textContent = success
                ? (installed ? 'INSTALLED_NOT_BUILT / 已写入并复验；尚未编译或烧录' : 'PREFLIGHT_READY / 零写入；安装计划已冻结')
                : (data?.error || (installed ? '安装失败并保持失败关闭' : '安装预检失败'));
            status.className = 'tof-ingress-status ' + (success ? 'good' : 'bad');
        }
        if (summary) {
            const rows = [
                ['安装状态', data?.status || (success ? (installed ? 'INSTALLED_NOT_BUILT' : 'PREFLIGHT_READY') : 'BLOCKED')],
                ['安装计划 SHA-256', planHash || '--'],
                ['工程 SHA-256', firstValue(data?.project_sha256, data?.plan?.project_sha256, '--')],
                ['目标 / 文件数', firstValue(data?.target, data?.plan?.target, '--') + ' / ' + displayItem(firstValue(data?.planned_writes?.length, data?.plan?.planned_writes?.length, '--'))],
                ['备份 / 回滚', displayItem(firstValue(data?.backup_created, false)) + ' / ' + displayItem(firstValue(data?.rollback_performed, false))],
                ['安全位', 'build=false；device=false；flash=false；T1/V1/F1=NOT_RUN'],
            ];
            summary.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }
        renderFirmwareProfileInstallGate();
    }

    function renderFirmwareProfileInstallGate() {
        const preflight = $('tof-preflight-firmware-profile-install');
        const install = $('tof-install-firmware-profile-package');
        const operator = $('tof-firmware-profile-install-operator')?.value.trim() || '';
        const approved = $('tof-firmware-profile-install-approved')?.checked === true;
        const candidateReady = state.firmwareProfileExport?.success === true;
        const planReady = Boolean(candidateReady && firmwareProfileInstallPlanHash(state.firmwareProfileInstallPlan));
        if (preflight) preflight.disabled = state.firmwareProfileInstallBusy || !candidateReady;
        if (install) install.disabled = state.firmwareProfileInstallBusy || !planReady || !operator || !approved;
        renderStageCandidateActions();
    }

    async function preflightFirmwareProfileInstall() {
        if (state.firmwareProfileInstallBusy || !state.firmwareProfileExport?.success) return;
        state.firmwareProfileInstallBusy = true;
        renderFirmwareProfileInstallGate();
        const status = $('tof-firmware-profile-install-status');
        if (status) status.textContent = '正在只读核对候选四件套、Keil 工程摘要和唯一源条目...';
        try {
            const response = await API.tofPlatform.preflightFirmwareProfileInstall({
                schema_version: FIRMWARE_PROFILE_INSTALL_REQUEST_SCHEMA_VERSION,
                candidate_package: state.firmwareProfileExport,
            });
            renderFirmwareProfileInstall(response || { success: false, error: '预检服务未返回结果。' }, false);
        } catch (error) {
            renderFirmwareProfileInstall({ success: false, error: error?.message || String(error) }, false);
        } finally {
            state.firmwareProfileInstallBusy = false;
            renderFirmwareProfileInstallGate();
        }
    }

    async function installFirmwareProfilePackage() {
        if (state.firmwareProfileInstallBusy) return;
        const planHash = firmwareProfileInstallPlanHash(state.firmwareProfileInstallPlan);
        const operator = $('tof-firmware-profile-install-operator')?.value.trim() || '';
        const approved = $('tof-firmware-profile-install-approved')?.checked === true;
        if (!state.firmwareProfileExport?.success || !planHash || !operator || !approved) return;
        state.firmwareProfileInstallBusy = true;
        renderFirmwareProfileInstallGate();
        const status = $('tof-firmware-profile-install-status');
        if (status) status.textContent = '正在复验计划并原子写入目标固件工程；失败将回滚...';
        try {
            const response = await API.tofPlatform.installFirmwareProfilePackage({
                schema_version: FIRMWARE_PROFILE_INSTALL_REQUEST_SCHEMA_VERSION,
                candidate_package: state.firmwareProfileExport,
                expected_install_plan_sha256: planHash,
                authorization: {
                    allow_project_write: true,
                    confirmation: FIRMWARE_PROFILE_INSTALL_CONFIRMATION,
                    operator,
                    authorized_at_utc: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'),
                },
            });
            renderFirmwareProfileInstall(response || { success: false, error: '安装服务未返回结果。' }, true);
            /* 工程写入授权一次性消费；再次安装必须重新核对操作者和固定确认。 */
            if (response?.success) {
                const approved = $('tof-firmware-profile-install-approved');
                if (approved) approved.checked = false;
            }
        } catch (error) {
            renderFirmwareProfileInstall({ success: false, error: error?.message || String(error) }, true);
        } finally {
            state.firmwareProfileInstallBusy = false;
            renderFirmwareProfileInstallGate();
        }
    }

    /*
     * 固件候选包只接受“已校验 Profile + 明确目标 + 审核人 + 固定确认”四项输入。
     * SHA/CRC/版本始终从 validatedProfile 自动带入，避免用户重复抄写造成身份漂移。
     */
    function renderFirmwareProfileReviewGate() {
        const button = $('tof-build-firmware-profile-export');
        const status = $('tof-firmware-profile-export-status');
        const reviewer = $('tof-firmware-profile-reviewer')?.value.trim() || '';
        const approved = $('tof-firmware-profile-review-approved')?.checked === true;
        const target = $('tof-firmware-profile-target')?.value || '';
        const ready = Boolean(state.validatedProfile && target && reviewer && approved);
        if (button && !state.firmwareProfileExportBusy) button.disabled = !ready;
        if (state.firmwareProfileExport || !status) return ready;
        if (!state.validatedProfile) status.textContent = '请先完成上方权威 Profile 校验。';
        else if (!reviewer) status.textContent = 'Profile 身份已自动带入；请填写审核人。';
        else if (!approved) status.textContent = '请核对目标与 Profile 身份后勾选固定审核确认。';
        else status.textContent = '审核门已闭合；可生成只读 C/H/INC/Manifest 候选包。';
        status.className = 'tof-ingress-status ' + (ready ? 'good' : 'warn');
        return ready;
    }

    /* 目标、审核人或确认变化后，旧 Manifest 的审核身份立即失效。 */
    function invalidateFirmwareProfileExport() {
        state.firmwareProfileExport = null;
        renderFirmwareProfileExport(null);
        invalidateFirmwareProfileInstall('WAIT_CANDIDATE / 候选身份已变化，请重新生成并预检');
        renderFirmwareProfileReviewGate();
    }

    function downloadFirmwareProfileFile(relativePath) {
        const files = state.firmwareProfileExport?.files;
        const entry = Array.isArray(files) ? files.find(item => item?.relative_path === relativePath) : null;
        if (!entry || typeof entry.content !== 'string') throw new Error('候选下载文件不存在或内容不完整。');
        const mime = relativePath.endsWith('.json') ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8';
        const blob = new Blob([entry.content], { type: mime });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = relativePath;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
    }

    async function buildFirmwareProfileExport() {
        if (state.firmwareProfileExportBusy) return;
        const button = $('tof-build-firmware-profile-export');
        const target = $('tof-firmware-profile-target')?.value || '';
        state.firmwareProfileExportBusy = true;
        if (button) button.disabled = true;
        try {
            if (!state.validatedProfile) throw new Error('请先完成权威 Profile 校验。');
            const reviewer = $('tof-firmware-profile-reviewer')?.value.trim() || '';
            const approved = $('tof-firmware-profile-review-approved')?.checked === true;
            if (!reviewer) throw new Error('请填写审核人（姓名或工号）。');
            if (!approved) throw new Error('请先核对目标与 Profile 身份，并勾选固定审核确认。');
            const productMode = Number(state.validatedProfile.profileSummary?.product_mode);
            const expectedTarget = productMode === 1 ? 'i2' : (productMode === 2 ? 'j58' : '');
            if (expectedTarget && target !== expectedTarget) {
                throw new Error('当前 Profile 产品模式与目标固件不一致。');
            }
            const request = {
                schema_version: FIRMWARE_PROFILE_EXPORT_SCHEMA_VERSION,
                target,
                profile_snapshot_json: state.validatedProfile.snapshotJson,
                expected_sha256: state.validatedProfile.expectedProfileSha256,
                expected_crc32: state.validatedProfile.expectedProfileCrc32,
                expected_profile_version: state.validatedProfile.expectedProfileVersion,
                review: {
                    schema_version: FIRMWARE_PROFILE_INSTALL_SCHEMA_VERSION,
                    decision: FIRMWARE_PROFILE_REVIEW_DECISION,
                    confirmation: FIRMWARE_PROFILE_REVIEW_CONFIRMATION,
                    reviewer,
                    reviewed_at_utc: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'),
                    profile_sha256: state.validatedProfile.expectedProfileSha256,
                    profile_crc32: state.validatedProfile.expectedProfileCrc32,
                    profile_version: state.validatedProfile.expectedProfileVersion,
                },
            };
            const response = await API.tofPlatform.buildFirmwareProfileExport(request);
            renderFirmwareProfileExport(response || { success: false, error: '后端未返回候选包结果。' });
            invalidateFirmwareProfileInstall(response?.success
                ? 'WAIT_PREFLIGHT / 候选包已生成，请执行只读安装预检'
                : 'WAIT_CANDIDATE / 候选包生成失败');
        } catch (error) {
            renderFirmwareProfileExport({ success: false, error: error?.message || String(error), files: [] });
        } finally {
            state.firmwareProfileExportBusy = false;
            renderFirmwareProfileReviewGate();
        }
    }

    function previewRequestTemplate() {
        return {
            schema_version: 1,
            capture_plan: {
                experiment_id: 'experiment-preview-001', recipe_id: 'recipe-preview-001',
                truth_group_id: 'truth-preview-001', repeat_id: 'repeat-preview-001',
                dataset_role: 'TRAIN', hardware_param_set_id: 'A'.repeat(64),
                truth_mm: 10000, reflectance_percent: 10.0, temperature_millic: 25000,
                range_mode: 'FORCED_STAGE', target_mode: 'B', environment_mode: 'NORMAL',
                waveform_semantics: 'RAW_SUM', metadata_prefix_layout: 'NONE',
                capture_id_prefix: 'preview-001', capture_sequence_start: 1, labels: {},
            },
            version_chain: {
                device_model: 'replace-device-model', mcu_uid: 'replace-mcu-uid',
                hardware_version: 'replace-hardware-version',
                mcu_firmware_version: 'replace-mcu-firmware-version',
                fpga_version: 'replace-fpga-version', protocol_version: 'replace-protocol-version',
                host_version: 'replace-host-version', public_c_version: 'replace-public-c-version',
                build_hash: 'B'.repeat(64),
            },
            stage_payloads: { S0: {}, S1: {}, S2: {} },
            training_item_id: 'signal-judge',
        };
    }

    function initializePreviewEditor() {
        const editor = $('tof-capture-preview-request');
        if (editor && !editor.value.trim()) editor.value = JSON.stringify(previewRequestTemplate(), null, 2);
    }

    function slipwayDryRunRequestTemplate() {
        return {
            schema_version: 1,
            experiment_id: 'experiment-t1-dry-run-001',
            recipe_id: 'recipe-three-stage-001',
            dataset_role: 'TRAIN',
            hardware_param_set_id: 'A'.repeat(64),
            training_item_id: 'stage-policy',
            device_id: 'replace-device-id',
            version_chain_candidate: {
                device_model: 'replace-device-model', mcu_uid: 'replace-mcu-uid',
                hardware_version: 'replace-hardware-version',
                mcu_firmware_version: 'replace-mcu-firmware-version',
                fpga_version: 'replace-fpga-version', protocol_version: 'replace-protocol-version',
                host_version: 'replace-host-version', public_c_version: 'replace-public-c-version',
                build_hash: 'B'.repeat(64),
            },
            capture_matrix: {
                positions_mm: [1000, 10000, 25000],
                reflectances_percent: [10, 90],
                repeats: 3,
            },
            range_mode: 'FORCED_STAGE',
            target_mode: 'B',
            environment_mode: 'NORMAL',
            waveform_semantics: 'RAW_SUM',
            metadata_prefix_layout: 'NONE',
            capture_id_prefix: 't1-dry-run',
            capture_sequence_start: 1,
            labels: { evidence_scope: 'DRY_RUN_ONLY' },
        };
    }

    function initializeSlipwayDryRunEditor() {
        const editor = $('tof-slipway-dry-run-request');
        if (editor && !editor.value.trim()) editor.value = JSON.stringify(slipwayDryRunRequestTemplate(), null, 2);
        syncMatrixInputsFromEditor();
        initializeMatrixContractEditors();
    }

    function initializeMatrixContractEditors() {
        const versionEditor = $('tof-matrix-version-chain');
        if (versionEditor && !versionEditor.value.trim()) {
            versionEditor.value = JSON.stringify(Object.fromEntries(
                CAPTURE_MATRIX_VERSION_CHAIN_FIELDS.map(name => [name, ''])
            ), null, 2);
        }
        const factsEditor = $('tof-matrix-group-facts');
        if (factsEditor && !factsEditor.value.trim()) factsEditor.value = '[]';
        renderMatrixContractGate();
    }

    function exactObject(value, fields, label) {
        if (!value || Array.isArray(value) || typeof value !== 'object') {
            throw new Error(label + ' 必须是对象');
        }
        const actual = Object.keys(value).sort();
        const expected = [...fields].sort();
        if (actual.length !== expected.length || actual.some((name, index) => name !== expected[index])) {
            const missing = expected.filter(name => !actual.includes(name));
            const unknown = actual.filter(name => !expected.includes(name));
            throw new Error(label + ' 字段不匹配：缺少=' + displayList(missing) + '；多余=' + displayList(unknown));
        }
        return value;
    }

    function matrixPlanGroups() {
        if (Array.isArray(state.matrixPlanTruthGroups) && state.matrixPlanTruthGroups.length) {
            return state.matrixPlanTruthGroups;
        }
        return Array.isArray(state.slipwayDryRun?.truth_groups)
            ? state.slipwayDryRun.truth_groups : [];
    }

    function invalidateMatrixPlan(reason = '', announce = false) {
        state.matrixPlanRequestJson = null;
        state.matrixPlanTruthGroups = [];
        state.stageJobAuthorization = null;
        clearMatrixAuthorizationControls(false);
        if (announce) {
            const status = $('tof-slipway-dry-run-status');
            if (status) {
                status.textContent = 'PLAN_INVALIDATED / ' + (reason || '采集条件已变化，请重新生成只读采集计划。');
                status.className = 'tof-ingress-status warn';
            }
        }
        renderMatrixContractGate();
    }

    function reportMatrixContractError(error, prefix = 'CONTRACT_BLOCKED') {
        const status = $('tof-slipway-dry-run-status');
        if (status) {
            status.textContent = prefix + ' / ' + (error?.message || String(error));
            status.className = 'tof-ingress-status bad';
        }
        renderMatrixContractGate();
    }

    function parseMatrixVersionChain() {
        let value;
        try { value = JSON.parse($('tof-matrix-version-chain')?.value || '{}'); }
        catch (error) { throw new Error('现场 VersionChain JSON 无法解析：' + error.message); }
        exactObject(value, CAPTURE_MATRIX_VERSION_CHAIN_FIELDS, '现场 VersionChain');
        for (const name of CAPTURE_MATRIX_VERSION_CHAIN_FIELDS) {
            if (typeof value[name] !== 'string' || !value[name].trim()) {
                throw new Error('现场 VersionChain.' + name + ' 必须是非空 actual 文本');
            }
            value[name] = value[name].trim();
        }
        if (!/^[0-9A-Fa-f]{64}$/.test(value.build_hash)) {
            throw new Error('现场 VersionChain.build_hash 必须是 64 位十六进制摘要');
        }
        return value;
    }

    function parseMatrixGroupFacts() {
        let value;
        try { value = JSON.parse($('tof-matrix-group-facts')?.value || '[]'); }
        catch (error) { throw new Error('group_facts JSON 无法解析：' + error.message); }
        if (!Array.isArray(value)) throw new Error('group_facts 必须是数组');
        return value.map((raw, index) => {
            const fact = exactObject(raw, CAPTURE_MATRIX_GROUP_FACT_FIELDS, 'group_facts[' + index + ']');
            for (const name of ['truth_group_id', 'repeat_id', 'truth_source', 'temperature_source']) {
                if (typeof fact[name] !== 'string' || !fact[name].trim()) {
                    throw new Error('group_facts[' + index + '].' + name + ' 必须是非空文本');
                }
                fact[name] = fact[name].trim();
            }
            if (!Number.isInteger(fact.truth_mm) || fact.truth_mm < 0 || fact.truth_mm > 10000000) {
                throw new Error('group_facts[' + index + '].truth_mm 必须是 0..10000000 的显式整数真值');
            }
            if (!Number.isInteger(fact.temperature_millic) || fact.temperature_millic < -100000 || fact.temperature_millic > 200000) {
                throw new Error('group_facts[' + index + '].temperature_millic 必须是 -100000..200000 的整数');
            }
            return fact;
        });
    }

    function syncMatrixGroupFactsFromPlan() {
        const groups = matrixPlanGroups();
        if (!state.slipwayDryRun?.task_package_ready || !groups.length) {
            throw new Error('请先生成有效采集计划');
        }
        let existing = [];
        try { existing = JSON.parse($('tof-matrix-group-facts')?.value || '[]'); }
        catch (error) { existing = []; }
        const byIdentity = new Map((Array.isArray(existing) ? existing : []).map(item => [
            String(item?.truth_group_id) + '\u0000' + String(item?.repeat_id), item,
        ]));
        const facts = groups.map(group => {
            const key = String(group.truth_group_id) + '\u0000' + String(group.repeat_id);
            const old = byIdentity.get(key) || {};
            return {
                truth_group_id: group.truth_group_id,
                repeat_id: group.repeat_id,
                truth_mm: Number.isInteger(old.truth_mm) ? old.truth_mm : null,
                temperature_millic: Number.isInteger(old.temperature_millic) ? old.temperature_millic : null,
                truth_source: typeof old.truth_source === 'string' ? old.truth_source : '',
                temperature_source: typeof old.temperature_source === 'string' ? old.temperature_source : '',
            };
        });
        if ($('tof-matrix-group-facts')) $('tof-matrix-group-facts').value = JSON.stringify(facts, null, 2);
        renderMatrixContractGate();
    }

    function applyMatrixFactBatch() {
        let facts;
        try {
            const parsed = JSON.parse($('tof-matrix-group-facts')?.value || '[]');
            if (!Array.isArray(parsed) || !parsed.length) throw new Error('请先按计划同步组身份');
            facts = parsed;
        } catch (error) { throw new Error('无法批量应用：' + error.message); }
        const temperatureRaw = ($('tof-matrix-batch-temperature')?.value || '').trim();
        const truthSource = ($('tof-matrix-batch-truth-source')?.value || '').trim();
        const temperatureSource = ($('tof-matrix-batch-temperature-source')?.value || '').trim();
        if (!temperatureRaw && !truthSource && !temperatureSource) {
            throw new Error('至少显式填写一个批量字段');
        }
        if (temperatureRaw) {
            const temperature = Number(temperatureRaw);
            if (!Number.isInteger(temperature) || temperature < -100000 || temperature > 200000) {
                throw new Error('批量温度必须是 -100000..200000 的整数 millic');
            }
            facts.forEach(item => { item.temperature_millic = temperature; });
        }
        if (truthSource) facts.forEach(item => { item.truth_source = truthSource; });
        if (temperatureSource) facts.forEach(item => { item.temperature_source = temperatureSource; });
        // truth_mm 故意不提供批量计划位置复制；每组必须由操作者明确填写或导入。
        $('tof-matrix-group-facts').value = JSON.stringify(facts, null, 2);
        renderMatrixContractGate();
    }

    function evaluateMatrixContract(authorizationOverride = null) {
        const blockers = [];
        const groups = matrixPlanGroups();
        const planReady = Boolean(
            state.slipwayDryRun?.task_package_ready && groups.length && state.matrixPlanRequestJson
        );
        if (!planReady) blockers.push('等待与当前采集计划绑定的 dry_run_request');
        if (!state.validatedProfile) blockers.push('等待已校验 Profile 四项身份');
        const activeSessionId = sessionIdOf(state.activeSession);
        if (!state.selectedSessionId) blockers.push('等待左侧选择调试会话');
        else if (!activeSessionId || activeSessionId !== state.selectedSessionId) {
            blockers.push('真实采集只能绑定左侧所选的当前活动会话');
        }

        let versionChain = null;
        try { versionChain = parseMatrixVersionChain(); }
        catch (error) { blockers.push(error.message); }
        if (!$('tof-matrix-version-chain-confirmed')?.checked) {
            blockers.push('现场 VersionChain 尚未勾选 actual 确认');
        }
        const ackTimeout = Number($('tof-matrix-ack-timeout')?.value);
        const stageTimeout = Number($('tof-matrix-stage-timeout')?.value);
        if (!Number.isInteger(ackTimeout) || ackTimeout < 10 || ackTimeout > 10000) {
            blockers.push('ACK 超时必须是 10..10000 ms');
        }
        if (!Number.isInteger(stageTimeout) || stageTimeout < 100 || stageTimeout > 120000) {
            blockers.push('阶段超时必须是 100..120000 ms');
        }

        let facts = [];
        try { facts = parseMatrixGroupFacts(); }
        catch (error) { blockers.push(error.message); }
        if (facts.length !== groups.length) {
            blockers.push('group_facts 数量必须与计划组数一致：' + facts.length + '/' + groups.length);
        } else if (groups.length) {
            const expected = new Set(groups.map(group => String(group.truth_group_id) + '\u0000' + String(group.repeat_id)));
            const actual = new Set(facts.map(fact => String(fact.truth_group_id) + '\u0000' + String(fact.repeat_id)));
            if (actual.size !== facts.length || expected.size !== actual.size || [...expected].some(key => !actual.has(key))) {
                blockers.push('group_facts 的 truth_group_id + repeat_id 必须与计划一一对应且唯一');
            }
        }

        const authorization = authorizationOverride ? JSON.parse(JSON.stringify(authorizationOverride)) : {
            allow_device: $('tof-matrix-allow-device')?.checked === true,
            allow_command: $('tof-matrix-allow-command')?.checked === true,
            allow_capture: $('tof-matrix-allow-capture')?.checked === true,
            allow_slipway: $('tof-matrix-allow-slipway')?.checked === true,
            allow_database_write: $('tof-matrix-allow-database-write')?.checked === true,
            confirmation: ($('tof-matrix-confirmation')?.value || '').trim(),
        };
        if (!authorization.allow_device || !authorization.allow_command ||
            !authorization.allow_capture || !authorization.allow_slipway ||
            !authorization.allow_database_write) {
            blockers.push('设备、命令、采集、滑台、数据库写入五项授权必须全部显式勾选');
        }
        if (authorization.confirmation !== CAPTURE_MATRIX_CONFIRMATION) {
            blockers.push('固定确认文本必须逐字匹配 ' + CAPTURE_MATRIX_CONFIRMATION);
        }

        const template = state.validatedProfile && versionChain ? {
            schema_version: 1,
            profile_snapshot_json: state.validatedProfile.snapshotJson,
            expected_profile_sha256: state.validatedProfile.expectedProfileSha256,
            expected_profile_crc32: state.validatedProfile.expectedProfileCrc32,
            expected_profile_version: state.validatedProfile.expectedProfileVersion,
            version_chain: versionChain,
            ack_timeout_ms: ackTimeout,
            stage_timeout_ms: stageTimeout,
        } : null;
        return { ready: blockers.length === 0, blockers, facts, template, authorization, groups };
    }

    function renderMatrixContractGate() {
        const contract = evaluateMatrixContract();
        const status = $('tof-matrix-contract-status');
        if (status) {
            status.textContent = contract.ready ? 'READY_TO_EXECUTE' : 'BLOCKED';
            status.className = 'tof-device-session-badge ' + (contract.ready ? 'tone-good' : 'tone-warn');
        }
        if ($('tof-matrix-template-profile')) {
            $('tof-matrix-template-profile').textContent = state.validatedProfile
                ? state.validatedProfile.expectedProfileSha256.slice(0, 12) + '… / v' + state.validatedProfile.expectedProfileVersion
                : 'NOT_BOUND';
        }
        if ($('tof-matrix-version-chain-state')) {
            $('tof-matrix-version-chain-state').textContent = contract.template && $('tof-matrix-version-chain-confirmed')?.checked
                ? 'ACTUAL_CONFIRMED' : 'NOT_CONFIRMED';
        }
        if ($('tof-matrix-group-fact-count')) {
            const complete = contract.facts.length === contract.groups.length && contract.groups.length
                ? contract.facts.length : 0;
            $('tof-matrix-group-fact-count').textContent = '完整事实 ' + complete + ' / ' + contract.groups.length + ' 组';
        }
        const blockerRoot = $('tof-matrix-contract-blockers');
        if (blockerRoot) blockerRoot.innerHTML = (contract.blockers.length ? contract.blockers : ['合同、现场事实与独立授权已闭合']).map(item => '<li>' + esc(item) + '</li>').join('');
        const button = $('tof-run-matrix-device');
        if (button) {
            button.disabled = state.matrixDeviceBusy || !contract.ready;
            button.title = contract.ready ? '执行真实滑台 × 转靶 × S0/S1/S2 整批采集' : contract.blockers[0] || '等待合同闭合';
        }
        const gate = $('tof-matrix-gate');
        if (gate && !['COMPLETED', 'STOPPED'].includes(String(state.slipwayDryRun?.status || '').toUpperCase())) {
            gate.textContent = contract.ready ? 'READY_TO_EXECUTE' : 'WAIT_CONTRACT';
            gate.className = 'tof-device-session-badge ' + (contract.ready ? 'tone-good' : 'tone-warn');
        }
        return contract;
    }

    /*
     * 五项设备授权只允许消费一次。冻结请求后立即清空页面控件；后续跨页执行
     * 只使用内存中的当前 job 冻结副本，失败、停止或参数变化都会销毁该副本。
     */
    function clearMatrixAuthorizationControls(render = true) {
        for (const id of ['tof-matrix-allow-device', 'tof-matrix-allow-command',
            'tof-matrix-allow-capture', 'tof-matrix-allow-slipway',
            'tof-matrix-allow-database-write']) {
            if ($(id)) $(id).checked = false;
        }
        if ($('tof-matrix-confirmation')) $('tof-matrix-confirmation').value = '';
        if (render && $('tof-matrix-contract-status')) renderMatrixContractGate();
    }

    function discardStageExecutionContext(reason = '', preserveManual = false) {
        state.stageFrozenCaptureRequest = null;
        if (!preserveManual) {
            state.stageExecutionContext = null;
            state.stageManualContext = null;
            state.stageJobAuthorization = null;
        }
        clearMatrixAuthorizationControls(true);
        if (reason) appendStageRunLog(reason, 'bad');
    }

    async function stageRequestSha256(value) {
        const bytes = new TextEncoder().encode(JSON.stringify(value));
        return sha256Bytes(bytes);
    }

    function buildPhysicalMatrixRequest(authorizationOverride = null) {
        const contract = authorizationOverride
            ? evaluateMatrixContract(authorizationOverride) : renderMatrixContractGate();
        requireSelectedSession();
        const activeId = sessionIdOf(state.activeSession);
        if (!activeId || activeId !== state.selectedSessionId) {
            throw new Error('真实采集只能写入左侧已选择的当前活动会话');
        }
        if (!contract.ready) throw new Error(contract.blockers.join('；'));
        return {
            schema_version: 1,
            debug_session_id: state.selectedSessionId,
            dry_run_request: JSON.parse(state.matrixPlanRequestJson),
            resume_group_index: Number(state.slipwayDryRun?.resume?.group_index || 0),
            motion_timeout_ms: 30000,
            reflectance_timeout_ms: 30000,
            position_tolerance_mm: 1.0,
            authorization: contract.authorization,
            simulation_actuals: null,
            capture_session_template: contract.template,
            group_facts: contract.facts,
        };
    }

    async function runCaptureMatrixDevice(frozenRequest = null) {
        const detached = Boolean(frozenRequest && typeof frozenRequest === 'object' &&
            Number(frozenRequest.schema_version) === 1 && frozenRequest.debug_session_id);
        if (state.matrixDeviceBusy) return;
        state.matrixDeviceBusy = true;
        const button = $('tof-run-matrix-device');
        if (button) button.disabled = true;
        const status = $('tof-slipway-dry-run-status');
        try {
            /* 跨页自动流程必须使用跳页前冻结的完整请求，不能再读取已销毁页面的DOM。 */
            const request = detached ? frozenRequest : buildPhysicalMatrixRequest();
            if (status) {
                status.textContent = 'RUNNING / 正在按计划逐组控制转靶、滑台并严格采集 S0/S1/S2…';
                status.className = 'tof-ingress-status warn';
            }
            const response = await API.tofPlatform.runCaptureMatrixSession(request);
            const payload = response?.result && typeof response.result === 'object' ? response.result : response;
            const result = payload || {
                success: false, status: 'EMPTY_RESPONSE', issues: [{ code: 'EMPTY_RESPONSE', path: 'matrix_device', detail: '后端未返回真实矩阵结果' }],
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false, production_database_written: false, flash_written: false, release_eligible: false,
            };
            if (detached) state.slipwayDryRun = result;
            else renderSlipwayDryRunPackage(result);
            return result;
        } catch (error) {
            const result = {
                success: false, status: 'DEVICE_UI_BLOCKED', state: 'STOPPED_BEFORE_ACTION',
                issues: [{ code: 'DEVICE_UI_BLOCKED', path: 'request', detail: error?.message || String(error) }],
                truth_groups: detached ? state.matrixPlanTruthGroups : matrixPlanGroups(), group_results: [],
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false, production_database_written: false, flash_written: false, release_eligible: false,
            };
            if (detached) state.slipwayDryRun = result;
            else renderSlipwayDryRunPackage(result);
            return result;
        } finally {
            state.matrixDeviceBusy = false;
            if (!detached) {
                for (const id of ['tof-matrix-allow-device', 'tof-matrix-allow-command', 'tof-matrix-allow-capture', 'tof-matrix-allow-slipway', 'tof-matrix-allow-database-write']) {
                    if ($(id)) $(id).checked = false;
                }
                if ($('tof-matrix-confirmation')) $('tof-matrix-confirmation').value = '';
                renderMatrixContractGate();
            }
        }
    }

    function parseMatrixNumberList(raw, label, minimum, maximum) {
        const tokens = String(raw || '').split(/[，,;；\s]+/).filter(Boolean);
        if (!tokens.length) throw new Error(label + '不能为空');
        const values = tokens.map((token, index) => {
            const value = Number(token);
            if (!Number.isFinite(value) || value < minimum || value > maximum) {
                throw new Error(label + '第 ' + (index + 1) + ' 项超出 ' + minimum + '..' + maximum);
            }
            return Number.isInteger(value) ? value : Number(value.toFixed(6));
        });
        if (new Set(values).size !== values.length) throw new Error(label + '不能包含重复值');
        return values;
    }

    function matrixRequestFromEditor() {
        const editor = $('tof-slipway-dry-run-request');
        try {
            const value = JSON.parse(editor?.value || '{}');
            if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error('根节点必须是对象');
            return value;
        } catch (error) {
            throw new Error('高级计划 JSON 无法解析：' + error.message);
        }
    }

    function syncMatrixInputsFromEditor() {
        let request;
        try { request = matrixRequestFromEditor(); } catch (error) { return; }
        const matrix = request.capture_matrix && typeof request.capture_matrix === 'object'
            ? request.capture_matrix : {};
        if ($('tof-matrix-positions') && Array.isArray(matrix.positions_mm)) {
            $('tof-matrix-positions').value = matrix.positions_mm.join(', ');
        }
        if ($('tof-matrix-reflectances') && Array.isArray(matrix.reflectances_percent)) {
            $('tof-matrix-reflectances').value = matrix.reflectances_percent.join(', ');
        }
        if ($('tof-matrix-repeats') && Number.isInteger(Number(matrix.repeats))) {
            $('tof-matrix-repeats').value = String(matrix.repeats);
        }
    }

    function applyMatrixInputsToEditor(announce = true) {
        const request = matrixRequestFromEditor();
        const positions = parseMatrixNumberList(
            $('tof-matrix-positions')?.value, '位置', 0, 10000000
        );
        const reflectances = parseMatrixNumberList(
            $('tof-matrix-reflectances')?.value, '反射率', 0, 100
        );
        const repeats = Number($('tof-matrix-repeats')?.value);
        if (!Number.isInteger(repeats) || repeats < 1 || repeats > 1000) {
            throw new Error('每点重复必须是 1..1000 的整数');
        }
        request.capture_matrix = {
            positions_mm: positions,
            reflectances_percent: reflectances,
            repeats,
        };
        const editor = $('tof-slipway-dry-run-request');
        if (editor) editor.value = JSON.stringify(request, null, 2);
        const groupCount = positions.length * reflectances.length * repeats;
        if (groupCount > 10000) throw new Error('矩阵真值组不得超过 10000 组');
        if (announce) {
            const status = $('tof-slipway-dry-run-status');
            if (status) {
                status.textContent = 'MATRIX_READY / ' + positions.length + ' 个位置 × ' +
                    reflectances.length + ' 个反射率 × ' + repeats + ' 次 = ' + groupCount +
                    ' 个真值组；尚未发送命令。';
                status.className = 'tof-ingress-status warn';
            }
            renderCaptureMatrixState({
                status: 'MATRIX_READY', truth_groups: [],
                matrix_summary: {
                    truth_group_count: groupCount,
                    positions_mm: positions,
                    reflectances_percent: reflectances,
                    repeat_count: repeats,
                },
            });
        }
        return request;
    }

    function explicitActual(group, names) {
        for (const name of names) {
            if (group && Object.prototype.hasOwnProperty.call(group, name) && group[name] != null) {
                return group[name];
            }
        }
        return null;
    }

    function renderCaptureMatrixState(data) {
        const payload = data && typeof data === 'object' ? data : {};
        const groups = Array.isArray(payload.group_results) && payload.group_results.length
            ? payload.group_results
            : (Array.isArray(payload.truth_groups) ? payload.truth_groups : []);
        const matrix = payload.matrix_summary && typeof payload.matrix_summary === 'object'
            ? payload.matrix_summary : {};
        const total = Number(firstValue(
            payload.group_count, matrix.truth_group_count, matrix.group_count, groups.length, 0
        )) || 0;
        const completed = Number(firstValue(
            payload.completed_group_count,
            groups.filter(item => ['COMPLETED', 'READY', 'ACCEPTED'].includes(String(item?.status || '').toUpperCase())).length,
            0
        )) || 0;
        const cursor = Math.max(0, Math.min(total, Number(firstValue(payload.group_cursor, completed, 0)) || 0));
        const current = payload.current_group && typeof payload.current_group === 'object'
            ? payload.current_group
            : (groups[Math.min(cursor, Math.max(0, groups.length - 1))] || null);
        const synthetic = payload.synthetic === true;
        const stateName = String(payload.status || (total ? 'PLAN_READY' : 'NOT_PLANNED'));
        const percent = total ? Math.max(0, Math.min(100, Math.round(completed * 100 / total))) : 0;

        if ($('tof-matrix-state')) {
            $('tof-matrix-state').textContent = synthetic
                ? stateName + ' / SYNTHETIC_ONLY'
                : stateName;
        }
        if ($('tof-matrix-progress-text')) $('tof-matrix-progress-text').textContent = completed + ' / ' + total + ' 组';
        const progress = $('tof-matrix-progress-bar');
        if (progress) progress.style.width = percent + '%';
        const progressRoot = progress?.parentElement;
        if (progressRoot) progressRoot.setAttribute('aria-valuenow', String(percent));

        const plannedPosition = firstValue(current?.planned_target_mm, current?.planned_position_mm, null);
        const plannedReflectance = firstValue(current?.planned_reflectance_percent, null);
        const actualPosition = explicitActual(current, ['actual_position_mm', 'actual_pos_mm']);
        const actualReflectance = explicitActual(current, [
            'actual_reflectance_percent', 'confirmed_reflectance_percent',
        ]);
        const actualReflectanceFact = current?.actual_reflectance_fact &&
            typeof current.actual_reflectance_fact === 'object'
            ? current.actual_reflectance_fact : null;
        const actualReflectanceSemantics = firstValue(
            current?.actual_reflectance_semantics, actualReflectanceFact?.source, null
        );
        if ($('tof-matrix-planned-position')) $('tof-matrix-planned-position').textContent = plannedPosition == null ? '-- mm' : plannedPosition + ' mm';
        if ($('tof-matrix-planned-reflectance')) $('tof-matrix-planned-reflectance').textContent = plannedReflectance == null ? '-- %' : plannedReflectance + ' %';
        if ($('tof-matrix-actual-position')) {
            $('tof-matrix-actual-position').textContent = actualPosition == null
                ? '等待滑台回读'
                : (synthetic ? 'SYN ' : '') + actualPosition + ' mm';
        }
        if ($('tof-matrix-actual-reflectance')) {
            $('tof-matrix-actual-reflectance').textContent = actualReflectance == null
                ? '等待反馈/人工确认'
                : (synthetic ? 'SYN ' : '') + actualReflectance + ' %' +
                    (actualReflectanceSemantics ? ' · ' + actualReflectanceSemantics : '');
        }
        const provenance = $('tof-matrix-fact-provenance');
        if (provenance) {
            if (actualReflectanceFact) {
                provenance.textContent = '反射率 actual：source=' +
                    displayItem(actualReflectanceFact.source) + '；physical_feedback=' +
                    displayItem(actualReflectanceFact.physical_feedback) + '；pulse=' +
                    displayItem(actualReflectanceFact.pulse) + '；optical_feedback=' +
                    displayItem(actualReflectanceFact.optical_feedback) +
                    '。POSITION_MAPPED 只表示物理转靶位置映射，不是光学实测。';
            } else {
                provenance.textContent = synthetic
                    ? '事实来源：SYNTHETIC_ONLY，仅验证接口与状态机，不代表物理反射率。'
                    : '事实来源：等待滑台、转靶与逐组现场事实；POSITION_MAPPED 仅表示转靶脉冲位置映射，不是光学实测。';
            }
        }

        const stages = dryRunStageEntries(current || {});
        document.querySelectorAll('[data-matrix-stage]').forEach(element => {
            const stageName = element.dataset.matrixStage;
            const entry = stages.find(([key, stage, index]) => dryRunStageName(stage, key, index) === stageName);
            const stage = entry?.[1];
            const stageState = String(firstValue(
                stage?.status, stage?.capture_status, stage?.state,
                total && current ? 'PLANNED' : 'WAIT'
            )).toUpperCase();
            element.dataset.state = stageState;
            const strong = element.querySelector('strong');
            if (strong) strong.textContent = stageState;
        });

        const gate = $('tof-matrix-gate');
        if (gate) {
            const completedAll = total > 0 && completed === total && stateName === 'COMPLETED';
            const stopped = /^(STOPPED|FAILED)/.test(stateName);
            if (synthetic) {
                gate.textContent = 'SYNTHETIC_ONLY';
                gate.className = 'tof-device-session-badge tone-info';
            } else if (completedAll) {
                gate.textContent = 'COMPLETED';
                gate.className = 'tof-device-session-badge tone-good';
            } else if (stopped) {
                gate.textContent = stateName;
                gate.className = 'tof-device-session-badge tone-bad';
            } else {
                const contract = evaluateMatrixContract();
                gate.textContent = contract.ready ? 'READY_TO_EXECUTE' : 'WAIT_CONTRACT';
                gate.className = 'tof-device-session-badge ' +
                    (contract.ready ? 'tone-good' : 'tone-warn');
            }
        }
    }

    function dryRunStageEntries(group) {
        const stages = group?.stages;
        if (Array.isArray(stages)) return stages.map((item, index) => [null, item, index]);
        if (stages && typeof stages === 'object') return Object.entries(stages).map(([key, item], index) => [key, item, index]);
        return ['S0', 'S1', 'S2']
            .filter(key => group && group[key] && typeof group[key] === 'object')
            .map((key, index) => [key, group[key], index]);
    }

    function dryRunStageName(stage, key, index) {
        const raw = firstValue(stage?.stage_name, stage?.stage, key, stage?.stage_id);
        if (typeof raw === 'string' && /^S[012]$/i.test(raw)) return raw.toUpperCase();
        const numeric = Number(raw);
        if (Number.isInteger(numeric) && numeric >= 0 && numeric <= 2) return 'S' + numeric;
        return raw == null || raw === '' ? 'S' + index : String(raw);
    }

    function dryRunStageCommand(stage) {
        return displayList(firstValue(
            stage?.command_intent,
            stage?.command_hex,
            stage?.protocol_command,
            stage?.forced_stage_command,
            stage?.command,
            stage?.commands
        ));
    }

    function dryRunPendingText(group, entries) {
        const values = [];
        const groupFields = firstValue(
            group?.pending_actual_fields,
            group?.pending_fields,
            group?.fields_to_backfill,
            group?.awaiting_capture_fields
        );
        if (groupFields !== undefined) values.push(displayList(groupFields));
        for (const [key, stage, index] of entries) {
            const fields = firstValue(
                stage?.pending_actual_fields,
                stage?.pending_fields,
                stage?.fields_to_backfill,
                stage?.awaiting_capture_fields
            );
            if (fields !== undefined) values.push(dryRunStageName(stage, key, index) + '：' + displayList(fields));
        }
        return values.filter(value => value && value !== '--').join('；') || '--';
    }

    function qualificationText(qualification) {
        if (!qualification || typeof qualification !== 'object') return displayItem(qualification);
        const entries = Object.entries(qualification);
        return entries.length ? entries.map(([key, value]) => key + '=' + displayItem(value)).join('；') : '--';
    }

    function renderSlipwayDryRunPackage(data) {
        const payload = data && typeof data === 'object' ? data : {};
        state.slipwayDryRun = payload;
        const groups = Array.isArray(payload.group_results) && payload.group_results.length
            ? payload.group_results
            : (Array.isArray(payload.truth_groups) ? payload.truth_groups : []);
        const matrix = payload.matrix_summary && typeof payload.matrix_summary === 'object' ? payload.matrix_summary : {};
        const packageId = payload.dry_run_package_id || '--';
        const groupCount = firstValue(matrix.truth_group_count, matrix.group_count, payload.truth_group_count, groups.length, 0);
        const commandCount = firstValue(
            matrix.command_intent_count,
            matrix.command_count,
            matrix.stage_command_intent_count,
            payload.command_intent_count,
            groups.reduce((total, group) => total + dryRunStageEntries(group).length, 0),
            0
        );
        const safetyNames = [
            'command_sent', 'device_connected', 'slipway_moved', 'capture_started',
            'production_database_written', 'release_eligible',
        ];
        const hasSafety = name => Object.prototype.hasOwnProperty.call(payload, name);
        const statusName = String(payload.status || 'BLOCKED').toUpperCase();
        const operation = String(payload.operation || '').toUpperCase();
        const physicalRun = operation === 'RUN_CAPTURE_MATRIX_SESSION' ||
            payload.command_sent === true || payload.capture_started === true ||
            payload.slipway_moved === true || payload.production_database_written === true;
        const physicalCompleted = physicalRun && payload.success === true &&
            statusName === 'COMPLETED' && payload.production_database_written === true &&
            payload.flash_written === false && payload.release_eligible === false;
        const readOnlySafe = safetyNames.every(name => hasSafety(name) && payload[name] === false);
        const safetyPassed = physicalRun ? physicalCompleted : readOnlySafe;
        const safety = $('tof-slipway-dry-run-safety');
        if (safety) {
            safety.innerHTML = '<strong>' + (physicalRun ? '真实执行事实：' : '安全边界：') + '</strong>' + safetyNames.map(name =>
                esc(name) + '=' + (hasSafety(name) ? esc(String(payload[name])) : '--')
            ).join('；') + '。';
            safety.className = 'tof-ingress-boundary tof-dry-run-safety ' + (safetyPassed ? 'good' : 'bad');
        }

        const ready = physicalRun
            ? physicalCompleted
            : payload.task_package_ready === true && Boolean(payload.dry_run_package_id) && safetyPassed;
        const simulationButton = $('tof-run-matrix-simulation');
        if (simulationButton) {
            simulationButton.disabled = state.matrixSimulationBusy || physicalRun || !ready;
        }
        const status = $('tof-slipway-dry-run-status');
        if (status) {
            status.textContent = (physicalRun ? '真实执行=' : '任务包=') + statusName + '；ID=' + packageId +
                '；真值组=' + groupCount + '；命令意图=' + commandCount +
                (physicalRun ? '；三段已原子入库=' + String(payload.production_database_written === true) : '') + '。';
            status.className = 'tof-ingress-status ' + (ready ? (physicalRun ? 'good' : 'warn') : 'bad');
        }

        const summary = $('tof-slipway-dry-run-summary');
        if (summary) {
            const matrixText = 'positions_mm=' + displayList(matrix.positions_mm) +
                '；reflectances_percent=' + displayList(matrix.reflectances_percent) +
                '；repeats=' + displayItem(firstValue(matrix.repeats, matrix.repeat_count));
            const rows = [
                ['Profile绑定', payload?.profile?.content_sha256 || state.validatedProfile?.expectedProfileSha256 || 'NOT_VALIDATED'],
                ['任务包ID', packageId],
                ['组数 / 命令意图数', groupCount + ' / ' + commandCount],
                ['矩阵摘要', matrixText],
                ['资格', qualificationText(payload.qualification)],
            ];
            summary.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }

        renderIssueList('tof-slipway-dry-run-issues', payload.issues, ready ? '无任务包问题' : '未返回问题明细');
        const body = $('tof-slipway-dry-run-groups');
        if (body) body.innerHTML = groups.length ? groups.map((group, groupIndex) => {
            const entries = dryRunStageEntries(group);
            const commands = entries.length ? entries.map(([key, stage, index]) =>
                '<strong>' + esc(dryRunStageName(stage, key, index)) + '</strong> ' + esc(dryRunStageCommand(stage))
            ).join('<br>') : '--';
            const actualPosition = explicitActual(group, ['actual_position_mm', 'actual_pos_mm']);
            const actualReflectance = explicitActual(group, [
                'actual_reflectance_percent', 'confirmed_reflectance_percent',
            ]);
            const actualFact = group?.actual_reflectance_fact &&
                typeof group.actual_reflectance_fact === 'object'
                ? group.actual_reflectance_fact : null;
            const actualText = actualPosition != null || actualReflectance != null || actualFact
                ? '滑台=' + displayItem(actualPosition) + ' mm；反射率=' +
                    displayItem(actualReflectance) + ' %；source=' +
                    displayItem(firstValue(group?.actual_reflectance_semantics, actualFact?.source)) +
                    '；physical=' + displayItem(actualFact?.physical_feedback) +
                    '；optical=' + displayItem(actualFact?.optical_feedback)
                : dryRunPendingText(group, entries);
            return '<tr>' +
                '<td>' + esc(firstValue(group.truth_group_id, group.group_id, 'group-' + (groupIndex + 1))) + '</td>' +
                '<td>' + esc(firstValue(group.planned_target_mm, group.position_mm, '--')) + '</td>' +
                '<td>' + esc(firstValue(group.planned_reflectance_percent, group.reflectance_percent, '--')) + '</td>' +
                '<td>' + esc(firstValue(group.repeat_id, group.repeat_index, '--')) + '</td>' +
                '<td class="tof-dry-run-command">' + commands + '</td>' +
                '<td class="tof-inventory-detail">' + esc(actualText) + '</td></tr>';
        }).join('') : '<tr><td colspan="6">未返回真值组任务</td></tr>';
        renderCaptureMatrixState(payload);
        renderMatrixContractGate();
        renderWorkbenchDomain('capture-admission');
    }

    function buildSlipwayCaptureDryRunRequest() {
        if (!state.validatedProfile) throw new Error('请先完成权威 Profile 校验并保留四项 Profile 身份。');
        const request = applyMatrixInputsToEditor(false);
        return {
            ...request,
            schema_version: 1,
            dataset_role: 'TRAIN',
            profile_snapshot_json: state.validatedProfile.snapshotJson,
            expected_profile_sha256: state.validatedProfile.expectedProfileSha256,
            expected_profile_crc32: state.validatedProfile.expectedProfileCrc32,
            expected_profile_version: state.validatedProfile.expectedProfileVersion,
        };
    }

    async function buildSlipwayCaptureDryRunPackage() {
        if (state.dryRunBusy) return;
        const button = $('tof-build-slipway-dry-run-package');
        state.dryRunBusy = true;
        if (button) button.disabled = true;
        if ($('tof-slipway-dry-run-status')) $('tof-slipway-dry-run-status').textContent = '正在复验 Profile 并生成不发命令的滑台三段离线任务包...';
        try {
            const request = buildSlipwayCaptureDryRunRequest();
            const response = await API.tofPlatform.planCaptureMatrixSession(request);
            const payload = response?.result && typeof response.result === 'object' ? response.result : response;
            if (payload?.task_package_ready === true &&
                    Array.isArray(payload.truth_groups) && payload.truth_groups.length) {
                state.matrixPlanRequestJson = JSON.stringify(request);
                state.matrixPlanTruthGroups = payload.truth_groups;
            } else {
                state.matrixPlanRequestJson = null;
                state.matrixPlanTruthGroups = [];
            }
            const result = payload || {
                status: 'BLOCKED', issues: [{ code: 'EMPTY_RESPONSE', path: 'dry_run_package', detail: '后端未返回任务包' }],
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
                production_database_written: false, release_eligible: false,
            };
            renderSlipwayDryRunPackage(result);
            return result;
        } catch (error) {
            state.matrixPlanRequestJson = null;
            state.matrixPlanTruthGroups = [];
            const result = {
                status: 'BLOCKED', issues: [{ code: 'DRY_RUN_UI_INPUT_INVALID', path: 'request', detail: error?.message || String(error) }],
                truth_groups: [], qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
                production_database_written: false, release_eligible: false,
            };
            renderSlipwayDryRunPackage(result);
            return result;
        } finally {
            state.dryRunBusy = false;
            if (button) button.disabled = false;
        }
    }

    function buildSyntheticMatrixRequest() {
        const plan = state.slipwayDryRun;
        const groups = Array.isArray(plan?.truth_groups) ? plan.truth_groups : [];
        if (!plan?.task_package_ready || !groups.length) {
            throw new Error('请先生成有效采集计划');
        }
        const dryRunRequest = buildSlipwayCaptureDryRunRequest();
        return {
            schema_version: 1,
            dry_run_request: dryRunRequest,
            resume_group_index: 0,
            motion_timeout_ms: 30000,
            reflectance_timeout_ms: 30000,
            position_tolerance_mm: 1.0,
            authorization: null,
            simulation_actuals: groups.map(group => ({
                truth_group_id: group.truth_group_id,
                // 这里只构造显式 synthetic actual；核心会保留 synthetic 标志，
                // 绝不把这两个值作为物理滑台或反射率反馈。
                actual_position_mm: Number(firstValue(
                    group.planned_position_mm, group.planned_target_mm
                )),
                actual_reflectance_percent: Number(
                    group.planned_reflectance_percent
                ),
                capture_result: {
                    success: true,
                    status: 'SYNTHETIC_THREE_STAGE_COMPLETE',
                    records: [0, 1, 2].map(stageId => ({
                        stage_id: stageId,
                        stage_name: 'S' + stageId,
                        accepted: true,
                        provenance: 'SYNTHETIC_ONLY',
                    })),
                },
            })),
        };
    }

    async function runCaptureMatrixSimulation(frozenRequest = null) {
        if (state.matrixSimulationBusy) return;
        state.matrixSimulationBusy = true;
        const button = $('tof-run-matrix-simulation');
        if (button) button.disabled = true;
        const status = $('tof-slipway-dry-run-status');
        if (status) {
            status.textContent = 'SIMULATING / 使用显式 synthetic actual 运行组级状态机；不连接设备。';
            status.className = 'tof-ingress-status warn';
        }
        try {
            const response = await API.tofPlatform.simulateCaptureMatrixSession(
                frozenRequest || buildSyntheticMatrixRequest()
            );
            const payload = response?.result && typeof response.result === 'object'
                ? response.result : response;
            const result = payload && typeof payload === 'object' ? {
                ...payload,
                /* 后端 API 是正式仿真入口；把回执来源保留下来，供流程记录区分。 */
                simulation_source: 'BACKEND_API',
                backend_api_status: payload.success === true &&
                    String(payload.status || '').toUpperCase() === 'COMPLETED'
                    ? 'COMPLETED' : String(payload.status || 'REJECTED').toUpperCase(),
            } : {
                success: false, status: 'EMPTY_RESPONSE', synthetic: true,
                simulation_source: 'BACKEND_API', backend_api_status: 'EMPTY_RESPONSE',
                issues: [{ code: 'EMPTY_RESPONSE', path: 'matrix_simulation', detail: '后端未返回仿真结果' }],
                command_sent: false, device_connected: false, slipway_moved: false,
                capture_started: false, production_database_written: false,
                release_eligible: false,
            };
            renderSlipwayDryRunPackage(result);
            return result;
        } catch (error) {
            const result = {
                success: false, status: 'SIMULATION_UI_BLOCKED', synthetic: true,
                simulation_source: 'BACKEND_API', backend_api_status: 'REQUEST_FAILED',
                issues: [{ code: 'SIMULATION_UI_BLOCKED', path: 'request', detail: error?.message || String(error) }],
                truth_groups: [], group_results: [],
                command_sent: false, device_connected: false, slipway_moved: false,
                capture_started: false, production_database_written: false,
                release_eligible: false,
            };
            renderSlipwayDryRunPackage(result);
            return result;
        } finally {
            state.matrixSimulationBusy = false;
            if (button) button.disabled = !state.slipwayDryRun?.task_package_ready;
        }
    }

    function renderCapturePreview(data) {
        state.capturePreview = data || {};
        const status = $('tof-capture-preview-status');
        const ready = data?.status === 'READY' && data?.ready === true;
        if (status) {
            status.textContent = '预演=' + (data?.status || 'BLOCKED') +
                '；真实T1=' + (data?.qualification?.T1 || 'NOT_CREATED') +
                '；正式库写入=' + String(Boolean(data?.production_database_written)) +
                '；可发布=' + String(Boolean(data?.release_eligible)) + '。';
            status.className = 'tof-ingress-status ' + (ready ? 'good' : 'bad');
        }
        const temporary = data?.temporary_store || {};
        const router = data?.data_router || {};
        const summary = $('tof-capture-preview-summary');
        if (summary) {
            const rows = [
                ['Profile绑定', data?.profile?.content_sha256 || state.validatedProfile?.expectedProfileSha256 || '--'],
                ['临时事务', temporary.created ? ('1组/' + (temporary.frame_count || 0) + '帧；已删除=' + String(Boolean(temporary.database_deleted_after_preview))) : '未创建'],
                ['DataRouter', router.executed ? ('accepted=' + (router.accepted_count || 0) + '；integrity=' + String(Boolean(router.integrity_verified))) : '未执行'],
                ['证据范围', router.evidence_scope || 'PREVIEW_CONTRACT_ONLY'],
                ['资格', 'T1=' + (data?.qualification?.T1 || 'NOT_CREATED') + '；V1=' + (data?.qualification?.V1 || 'NOT_RUN') + '；F1=' + (data?.qualification?.F1 || 'NOT_RUN')],
                ['安全边界', 'device_connected=' + String(Boolean(data?.device_connected)) + '；production_database_written=' + String(Boolean(data?.production_database_written)) + '；release_eligible=' + String(Boolean(data?.release_eligible))],
            ];
            summary.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }
        renderIssueList('tof-capture-preview-issues', data?.issues, ready ? '无契约问题' : '未返回问题明细');
        const stageBody = $('tof-capture-preview-stages');
        const stages = Array.isArray(data?.stage_results) ? data.stage_results : [];
        if (stageBody) stageBody.innerHTML = stages.length ? stages.map(item => '<tr>' +
            '<td>' + esc(item.stage_name || ('S' + item.stage_id)) + '</td>' +
            '<td><span class="tof-action">' + esc(item.status || 'BLOCKED') + '</span></td>' +
            '<td class="tof-inventory-detail">' + esc(displayList(item.missing_fields || [])) + '</td>' +
            '<td class="tof-inventory-detail">' + esc(displayList(item.issues || [])) + '</td></tr>').join('') : '<tr><td colspan="4">未返回逐段结果</td></tr>';
        renderWorkbenchDomain('capture-admission');
    }

    function buildCapturePreviewRequest() {
        if (!state.validatedProfile) throw new Error('请先完成权威 Profile 校验并保留外部 SHA 身份。');
        const editor = $('tof-capture-preview-request');
        let request;
        try { request = JSON.parse(editor?.value || ''); } catch (error) { throw new Error('预演请求 JSON 无法解析：' + error.message); }
        if (!request || Array.isArray(request) || typeof request !== 'object') throw new Error('预演请求根节点必须是对象。');
        return {
            ...request,
            profile_snapshot_json: state.validatedProfile.snapshotJson,
            expected_profile_sha256: state.validatedProfile.expectedProfileSha256,
            expected_profile_crc32: state.validatedProfile.expectedProfileCrc32,
            expected_profile_version: state.validatedProfile.expectedProfileVersion,
        };
    }

    async function previewCaptureTransaction() {
        if (state.previewBusy) return;
        const button = $('tof-preview-capture-transaction');
        state.previewBusy = true;
        if (button) button.disabled = true;
        if ($('tof-capture-preview-status')) $('tof-capture-preview-status').textContent = '正在复验 Profile、绑定三段现场字段并预演临时原子事务...';
        try {
            const request = buildCapturePreviewRequest();
            const response = await API.tofPlatform.previewCaptureTransaction(JSON.stringify(request));
            renderCapturePreview(response || { status: 'BLOCKED', issues: [{ code: 'EMPTY_RESPONSE', path: 'preview', detail: '后端未返回结果' }] });
        } catch (error) {
            renderCapturePreview({
                status: 'BLOCKED', ready: false, issues: [{ code: 'PREVIEW_UI_INPUT_INVALID', path: 'request', detail: error?.message || String(error) }],
                stage_results: [], qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                device_connected: false, production_database_written: false, release_eligible: false,
            });
        } finally {
            state.previewBusy = false;
            if (button) button.disabled = false;
        }
    }

    async function validateProfileSnapshot() {
        if (state.profileBusy) return;
        const file = $('tof-profile-file')?.files?.[0];
        const expectedSha = ($('tof-profile-sha256')?.value || '').trim().toUpperCase();
        const status = $('tof-profile-status');
        if (!file || !/^[0-9A-F]{64}$/.test(expectedSha)) {
            if (status) { status.textContent = '请选择 JSON，并输入配方单保存的 64 位 SHA-256。'; status.className = 'tof-ingress-status bad'; }
            return;
        }
        state.profileBusy = true;
        invalidateMatrixPlan('Profile 正在重新校验，旧采集计划身份已失效。');
        const button = $('tof-validate-profile');
        if (button) button.disabled = true;
        if (status) status.textContent = '正在内存校验快照、版本链、三段配置、参数块和模型路由...';
        try {
            const snapshotJson = await file.text();
            const response = await API.tofPlatform.validateProfileSnapshot(snapshotJson, expectedSha);
            if (!response?.success) throw new Error(response?.error || 'Profile 校验失败');
            if (!response?.eligible_for_capture_freeze || response?.profile?.content_sha256 !== expectedSha) throw new Error('Profile 未形成外部身份绑定的冻结候选。');
            state.validatedProfile = {
                snapshotJson, expectedProfileSha256: expectedSha,
                expectedProfileCrc32: response.profile.content_crc32,
                expectedProfileVersion: response.profile.profile_version,
                parsedSnapshot: (() => { try { return JSON.parse(snapshotJson); } catch (error) { return null; } })(),
                profileSummary: response.profile,
            };
            /* 新 Profile 必须重新审核；目标由已校验产品模式自动选择，避免人工选错固件。 */
            const firmwareTarget = $('tof-firmware-profile-target');
            const productMode = Number(response.profile.product_mode);
            if (firmwareTarget && (productMode === 1 || productMode === 2)) {
                firmwareTarget.value = productMode === 1 ? 'i2' : 'j58';
            }
            const reviewApproved = $('tof-firmware-profile-review-approved');
            if (reviewApproved) reviewApproved.checked = false;
            renderProfileSnapshot(response);
            renderFirmwareProfileExport(null);
            invalidateFirmwareProfileInstall('WAIT_CANDIDATE / Profile 已变化，请重新审核并生成候选包');
            renderFirmwareProfileReviewGate();
            renderCapturePreview({
                status: 'BLOCKED', ready: false, issues: [{ code: 'STAGE_PAYLOADS_REQUIRED', path: 'stage_payloads', detail: 'Profile 已绑定；请补齐 S0/S1/S2 现场载荷后预演。' }],
                profile: response.profile, qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                device_connected: false, production_database_written: false, release_eligible: false,
            });
            renderSlipwayDryRunPackage({
                status: 'PROFILE_BOUND', profile: response.profile,
                issues: [{ code: 'CAPTURE_MATRIX_REVIEW_REQUIRED', path: 'capture_matrix', detail: 'Profile 已绑定；请复核位置、反射率和重复矩阵后生成离线任务包。' }],
                truth_groups: [], qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
                production_database_written: false, release_eligible: false,
            });
        } catch (error) {
            state.validatedProfile = null;
            state.matrixPlanRequestJson = null;
            state.matrixPlanTruthGroups = [];
            renderProfileSnapshot({ success: false, eligible_for_capture_freeze: false, profile: {} });
            renderFirmwareProfileExport(null);
            invalidateFirmwareProfileInstall('WAIT_CANDIDATE / Profile 校验失败，旧安装计划已失效');
            const reviewApproved = $('tof-firmware-profile-review-approved');
            if (reviewApproved) reviewApproved.checked = false;
            renderFirmwareProfileReviewGate();
            renderSlipwayDryRunPackage({
                status: 'BLOCKED', issues: [{ code: 'PROFILE_NOT_BOUND', path: 'profile', detail: error?.message || String(error) }],
                truth_groups: [], qualification: { T1: 'NOT_CREATED', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
                production_database_written: false, release_eligible: false,
            });
            if (status) status.textContent = error?.message || String(error);
        } finally {
            state.profileBusy = false;
            if (button) button.disabled = false;
            renderAllWorkbenchDomains();
            renderMatrixContractGate();
        }
    }

    async function checkCaptureContract() {
        if (state.contractBusy) return;
        state.contractBusy = true;
        const button = $('tof-check-capture-contract');
        if (button) button.disabled = true;
        const status = $('tof-capture-contract-status');
        if (status) status.textContent = '正在执行只读契约预检...';
        try {
            const response = await API.tofPlatform.captureContractStatus();
            if (!response?.success) throw new Error(response?.error || '契约预检失败');
            renderCaptureContract(response);
        } catch (error) {
            renderCaptureContract({ success: false, status: error?.message || String(error), flow: [], blockers: [] });
        } finally {
            state.contractBusy = false;
            if (button) button.disabled = false;
        }
    }

    function renderRuntime(data) {
        const element = $('tof-runtime');
        if (!element) return;
        const path = data?.runtime?.dll_path || data?.dll_path || '--';
        const sha = data?.runtime?.dll_sha256 || data?.dll_sha256 || '--';
        element.innerHTML = '公共 DLL：<code>' + esc(path) + '</code><br>SHA-256：<code>' + esc(sha) + '</code>';
    }

    function renderWorkflow(data) {
        const workflow = data?.workflow || [];
        const root = $('tof-workflow');
        if (root) {
            root.innerHTML = workflow.map((step, index) => {
                const pending = step.status !== 'DONE';
                return '<div class="tof-step">' +
                    '<span class="tof-step-index">' + (index + 1) + '</span>' +
                    '<span class="tof-step-name">' + esc(step.name) + '</span>' +
                    '<span class="tof-step-detail">' + esc(step.detail) + '</span>' +
                    '<span class="tof-step-state ' + (pending ? 'pending' : '') + '">' + esc(step.status) + '</span>' +
                    '</div>';
            }).join('');
        }

        const qualification = data?.qualification || {};
        const qRoot = $('tof-qualification');
        if (qRoot) {
            qRoot.innerHTML = ['T1', 'V1', 'F1'].map(name =>
                '<div class="tof-q-item"><b>' + name + '</b><span>' +
                esc(qualification[name] || 'NOT_RUN') + '</span></div>'
            ).join('');
        }
    }

    function renderSamples(data) {
        const body = $('tof-sample-body');
        if (!body) return;
        const samples = data?.samples || [];
        if (!samples.length) {
            body.innerHTML = '<tr><td colspan="9">尚未运行合成 STP1</td></tr>';
            return;
        }
        body.innerHTML = samples.map(sample => {
            const expected = sample.expected_action?.name || '--';
            const actual = sample.actual_action?.name || '--';
            return '<tr>' +
                '<td>' + esc(sample.sample_id) + '</td>' +
                '<td>' + esc(sample.strength_norm_q16) + '</td>' +
                '<td>' + esc(sample.snr_norm_q16) + '</td>' +
                '<td>' + esc(sample.width_energy_norm_q16) + '</td>' +
                '<td>' + esc(sample.frequency_position_norm_q16) + '</td>' +
                '<td>' + esc(sample.stability_norm_q16) + '</td>' +
                '<td><span class="tof-action">' + esc(expected) + '</span></td>' +
                '<td><span class="tof-action">' + esc(actual) + '</span></td>' +
                '<td class="' + (sample.label_match ? 'tof-match' : '') + '">' +
                (sample.label_match ? 'PASS' : 'FAIL') + '</td></tr>';
        }).join('');
    }

    function renderWinner(data) {
        const element = $('tof-winner');
        if (!element) return;
        const winner = data?.winner;
        if (!winner) {
            element.textContent = '尚未产生 winner';
            return;
        }
        const lines = Object.entries(winner.parameters || {})
            .map(([name, value]) => name + ' = ' + value);
        lines.push('parameter_tuple = [' + (winner.parameter_tuple || []).join(', ') + ']');
        lines.push('label_error_count = ' + winner.label_error_count);
        element.textContent = lines.join('\n');
    }

    function renderDelta(data) {
        const element = $('tof-delta');
        if (!element) return;
        const delta = data?.delta;
        if (!delta) {
            element.innerHTML = '<dt>状态</dt><dd>尚未产生 Delta</dd>';
            return;
        }
        const rows = [
            ['目标阶段', 'S' + delta.target_stage],
            ['SHA-256', delta.sha256],
            ['CRC32', delta.crc32],
            ['大小', delta.size_bytes + ' bytes'],
            ['数据来源', delta.provenance_scope],
            ['发布策略', delta.release_policy],
            ['可发布', String(delta.release_eligible)],
        ];
        element.innerHTML = rows.map(([name, value]) =>
            '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>'
        ).join('');
    }

    function stageActionName(code) {
        const names = { 0: 'NONE', 1: 'ACCEPT', 2: 'RETRY_S0', 3: 'RETRY_S1', 4: 'RETRY_S2', 5: 'GOTO_S1', 6: 'GOTO_S2', 7: 'NO_TARGET', 255: 'ERROR' };
        const value = Number(code);
        return Object.prototype.hasOwnProperty.call(names, value) ? names[value] : String(code ?? '--');
    }

    function renderRecursiveReplay(data) {
        const replay = firstValue(data?.recursive_replay, data?.steps?.['dll-replay'], data?.replay_result);
        const status = $('tof-recursive-status');
        const frameBody = $('tof-recursive-frame-body');
        const controllerBody = $('tof-recursive-controller-body');
        if (!replay) {
            if (status) { status.textContent = '尚未运行完整三段回放'; status.className = 'tof-ingress-status'; }
            if ($('tof-recursive-state')) $('tof-recursive-state').textContent = 'NOT_RUN';
            if ($('tof-recursive-consumed')) $('tof-recursive-consumed').textContent = '--';
            if ($('tof-recursive-pipeline-steps')) $('tof-recursive-pipeline-steps').textContent = '--';
            if ($('tof-recursive-final')) $('tof-recursive-final').textContent = '--';
            if (frameBody) frameBody.innerHTML = '<tr><td colspan="8">尚未运行完整三段回放</td></tr>';
            if (controllerBody) controllerBody.innerHTML = '<tr><td colspan="8">尚未运行完整三段回放</td></tr>';
            return;
        }

        const controller = replay.controller || {};
        const done = replay.status === 'DONE' || controller.done === true || controller.status === 'DONE' || replay.status === 'SOFTWARE_REPLAY_READY';
        const consumed = replay.consumed_frames || {};
        const finalResult = replay.final_result || controller.result || {};
        const trace = replay.trace || {};
        const pipelineSteps = Array.isArray(replay.pipeline_steps)
            ? replay.pipeline_steps.length : firstValue(replay.pipeline_steps, trace.step_count, '--');
        if (status) {
            status.textContent = '公共状态机=' + (replay.status || controller.status || '--') + '；Controller=' + (controller.state || '--') + '；证据=' + (replay.evidence_scope || '--') + '；可发布=' + String(Boolean(replay.release_eligible)) + '。';
            status.className = 'tof-ingress-status ' + (done ? 'good' : 'bad');
        }
        if ($('tof-recursive-state')) { $('tof-recursive-state').textContent = replay.status || controller.status || '--'; $('tof-recursive-state').className = done ? 'good' : 'warn'; }
        if ($('tof-recursive-consumed')) $('tof-recursive-consumed').textContent = [0, 1, 2].map(stage => 'S' + stage + '=' + Number(firstValue(consumed['S' + stage], consumed[String(stage)], consumed[stage], 0))).join('；');
        if ($('tof-recursive-pipeline-steps')) $('tof-recursive-pipeline-steps').textContent = String(pipelineSteps);
        if ($('tof-recursive-final')) $('tof-recursive-final').textContent = 'stage=S' + firstValue(finalResult.final_stage, finalResult.stage_id, controller.stage, '--') + '；valid=' + String(Boolean(firstValue(finalResult.target_valid, finalResult.valid, false))) + '；status=' + firstValue(finalResult.status, controller.status, '--');

        const binding = replay.profile_binding || replay.profile_binding_identity || data?.profile_binding || {};
        const identity = $('tof-recursive-identity');
        if (identity) {
            const rows = [
                ['采集 Profile', (binding.acquisition_profile_hash || '--') + ' / v' + (binding.acquisition_profile_version ?? '--')],
                ['应用 Profile', (binding.applied_profile_hash || '--') + ' / v' + (binding.applied_profile_version ?? '--')],
                ['训练 Delta', binding.training_delta_sha256 || '--'],
                ['回放 Delta', binding.replay_delta_sha256 || '--'],
                ['训练集合', binding.training_dataset_collection_sha256 || '--'],
                ['候选汇合', binding.candidate_assembly_sha256 || '--'],
                ['公共 DLL', binding.runtime_dll_sha256 || binding.public_c_sha256 || '--'],
                ['回放基线', binding.replay_baseline_kind || '--'],
            ];
            identity.innerHTML = rows.map(([name, value]) => '<dt>' + esc(name) + '</dt><dd>' + esc(value) + '</dd>').join('');
        }

        const frameTraces = Array.isArray(replay.frame_traces) ? replay.frame_traces : [];
        if (frameBody) frameBody.innerHTML = frameTraces.length ? frameTraces.map(item => {
            const selected = item.selected_target || item.target || {};
            const policy = item.policy_input || item.stage_policy_input || {};
            const accum = 'step=' + displayItem(item.accumulation_step_index) + '；total=' + displayItem(item.accumulation_total) + '；action=' + displayItem(item.accumulation_action);
            const signal = 'state=' + displayItem(firstValue(item.signal_state, item.signal?.state)) + '；usable=' + displayItem(firstValue(item.online_usable, item.signal?.online_usable)) + '；coverage=' + displayItem(firstValue(item.model_coverage, item.distance?.model_coverage));
            const candidate = 'valid=' + displayItem(selected.valid) + '；peak=' + displayItem(selected.peak_index) + '；physicalQ16=' + displayItem(selected.physical_peak_q16_bins);
            const distance = 'raw=' + displayItem(firstValue(item.raw_distance_mm, item.distance?.raw_mm)) + '；solved=' + displayItem(firstValue(item.solved_distance_mm, item.distance_mm, item.distance?.solved_mm)) + ' mm';
            const features = 'mask=' + displayItem(policy.feature_valid_mask) + '；strength=' + displayItem(policy.strength_norm_q16) + '；snr=' + displayItem(policy.snr_norm_q16) + '；width=' + displayItem(policy.width_energy_norm_q16) + '；freq=' + displayItem(policy.frequency_position_norm_q16) + '；stable=' + displayItem(policy.stability_norm_q16);
            return '<tr>' +
                '<td>#' + esc(firstValue(item.frame_index, item.sequence, '--')) + ' / S' + esc(firstValue(item.stage_id, item.stage, '--')) + '.' + esc(firstValue(item.stage_frame_index, '--')) + '</td>' +
                '<td class="tof-trace-cell">' + esc(firstValue(item.capture_id, item.frame?.capture_id, '--')) + '<br>seq=' + esc(firstValue(item.capture_sequence, item.frame?.capture_sequence, '--')) + '</td>' +
                '<td class="tof-trace-cell">' + esc(accum) + '</td>' +
                '<td class="tof-trace-cell">' + esc(signal) + '</td>' +
                '<td class="tof-trace-cell">' + esc(candidate) + '</td>' +
                '<td class="tof-trace-cell">' + esc(distance) + '</td>' +
                '<td class="tof-trace-cell">' + esc(features) + '</td>' +
                '<td><span class="tof-action">' + esc(firstValue(item.controller_action?.name, item.controller_action, item.action?.name, item.action, '--')) + '</span><br>reason=' + esc(firstValue(item.controller_reason, item.reason, '--')) + '</td></tr>';
        }).join('') : '<tr><td colspan="8">回放未返回逐帧事实，不能宣称 Trace 闭合</td></tr>';

        const controllerTrace = Array.isArray(replay.controller_trace) ? replay.controller_trace : (Array.isArray(trace.steps) ? trace.steps : []);
        if (controllerBody) controllerBody.innerHTML = controllerTrace.length ? controllerTrace.map((item, index) => {
            const action = firstValue(item.action?.name, item.action_name, item.controller_action?.name, item.controller_action, item.action?.code != null ? stageActionName(item.action.code) : undefined, '--');
            const stage = firstValue(item.stage_id, item.stage, item.controller_stage, '--');
            const actualNext = firstValue(item.actual_next_stage, item.next_stage, '--');
            return '<tr>' +
                '<td>#' + esc(firstValue(item.sequence, item.index, index)) + ' / S' + esc(stage) + '</td>' +
                '<td><span class="tof-action">' + esc(action) + '</span></td>' +
                '<td>reason=' + esc(firstValue(item.reason, item.reason_code, '--')) + '；policy=' + esc(firstValue(item.policy_reason, '--')) + '</td>' +
                '<td>' + esc(firstValue(item.controller_state_before, item.state_before, '--')) + ' → ' + esc(firstValue(item.controller_state_after, item.state_after, item.state, '--')) + '</td>' +
                '<td>' + (actualNext === '--' ? '--' : 'S' + esc(actualNext)) + '</td>' +
                '<td>signal=' + esc(firstValue(item.signal_state, '--')) + '；coverage=' + esc(firstValue(item.model_coverage, '--')) + '；usable=' + esc(firstValue(item.online_usable, '--')) + '</td>' +
                '<td>' + esc(firstValue(item.distance_mm, '--')) + ' mm；valid=' + esc(firstValue(item.distance_valid, '--')) + '</td>' +
                '<td>step=' + esc(firstValue(item.accumulation_step_index, '--')) + '；total=' + esc(firstValue(item.accumulation_total, '--')) + '；action=' + esc(firstValue(item.accumulation_action, '--')) + '</td></tr>';
        }).join('') : '<tr><td colspan="8">公共 Controller 未返回 Trace</td></tr>';
    }

    function render(data) {
        state.platformStatus = data || {};
        renderRuntime(data || {});
        renderWorkflow(data || {});
        renderSamples(data || {});
        renderWinner(data || {});
        renderDelta(data || {});
        renderRecursiveReplay(data || {});
        const truth = data?.truthfulness;
        if (truth) {
            if ($('tof-truth-title')) $('tof-truth-title').textContent = truth.banner;
            if ($('tof-truth-detail')) $('tof-truth-detail').textContent = truth.claim;
        }
        renderWorkbenchDomain('stage-policy');
        renderWorkbenchDomain('regression-release');
    }

    async function loadStatus() {
        setRunStatus('正在读取平台状态');
        try {
            const response = await API.tofPlatform.status();
            if (!response?.success) throw new Error(response?.error || '状态接口失败');
            render(response);
            setRunStatus(response.runtime_available ? '公共 DLL 已就绪' : '公共 DLL 不存在', response.runtime_available ? 'good' : 'bad');
        } catch (error) {
            setRunStatus(error?.message || String(error), 'bad');
        }
    }

    async function runSynthetic() {
        if (state.busy) return;
        state.busy = true;
        const button = $('tof-run-synthetic');
        if (button) button.disabled = true;
        setRunStatus('真实公共 C 正在分析、训练并回放...');
        try {
            const response = await API.tofPlatform.runSyntheticStp1();
            if (!response?.success) throw new Error(response?.error || '合成 STP1 运行失败');
            render(response);
            const matches = (response.samples || []).filter(item => item.label_match).length;
            setRunStatus('完成：' + matches + '/' + (response.samples || []).length + ' 动作匹配；仍不可发布', 'good');
        } catch (error) {
            setRunStatus(error?.message || String(error), 'bad');
        } finally {
            state.busy = false;
            if (button) button.disabled = false;
        }
    }

    async function scanI2Data() {
        if (state.scanBusy) return;
        state.scanBusy = true;
        const button = $('tof-scan-i2-data');
        if (button) button.disabled = true;
        setIngressStatus('正在只读扫描正式 i2 数据库；不会写库或连接设备...');
        try {
            const response = await API.call('tof_platform_scan_i2_data');
            if (!response || response.success === false) {
                throw new Error(response?.error || 'i2 数据只读扫描接口失败');
            }
            renderIngress(response);
        } catch (error) {
            renderIngressError(error?.message || String(error));
        } finally {
            state.scanBusy = false;
            if (button) button.disabled = false;
        }
    }

    function sessionIdOf(session) {
        const value = Number(session?.id ?? session?.session_id);
        return Number.isInteger(value) && value > 0 ? value : null;
    }

    function sessionCountOf(session) {
        return Number(session?.count || 0) ||
            Number(session?.range_snapshot_count || 0) +
            Number(session?.fast_range_count || 0) +
            Number(session?.legacy_count || 0);
    }

    function sessionLabelOf(session) {
        const id = sessionIdOf(session);
        const name = String(session?.project_name || session?.name || '未命名会话').trim();
        return '#' + (id || '--') + ' ' + name;
    }

    const STAGE_INPUT_MEMORY_KEY = 'tof_stage_input_preferences_v1';
    const STAGE_POINT_PREFERENCE_IDS = Object.freeze([
        'tof-stage-blind-end', 'tof-stage-effective-start', 'tof-stage-points-per-stage',
        'tof-stage-reflectance', 'tof-stage-repeat', 'tof-stage-capture-mode',
        'tof-stage-s0-anchor', 'tof-stage-s0-redundancy',
        'tof-stage-s1-anchor', 'tof-stage-s1-redundancy',
        'tof-stage-s2-anchor', 'tof-stage-s2-redundancy',
    ]);
    const STAGE_HARDWARE_PREFERENCE_IDS = Object.freeze(['s0', 's1', 's2'].flatMap(key => [
        'tof-stage-' + key + '-base-ld',
        'tof-stage-' + key + '-candidate-ld',
        'tof-stage-' + key + '-apd',
    ]));
    const STAGE_INPUT_PREFERENCE_IDS = Object.freeze([
        ...STAGE_POINT_PREFERENCE_IDS, ...STAGE_HARDWARE_PREFERENCE_IDS,
    ]);

    /** 保存一级01的人工输入；滑台三流程仍由这些输入实时派生，不单独保存第二份计划。 */
    function persistStageInputPreferences() {
        try {
            const values = {};
            STAGE_INPUT_PREFERENCE_IDS.forEach(id => {
                const input = $(id);
                if (input) values[id] = String(input.value ?? '');
            });
            localStorage.setItem(STAGE_INPUT_MEMORY_KEY, JSON.stringify({ version: 1, values }));
        } catch (error) {}
    }

    /** 页面切换或重开后恢复上次输入；缺失字段继续使用HTML内置默认值。 */
    function restoreStageInputPreferences() {
        try {
            const saved = JSON.parse(localStorage.getItem(STAGE_INPUT_MEMORY_KEY) || 'null');
            if (!saved?.values || typeof saved.values !== 'object') return;
            STAGE_INPUT_PREFERENCE_IDS.forEach(id => {
                const input = $(id);
                if (input && Object.prototype.hasOwnProperty.call(saved.values, id)) {
                    input.value = String(saved.values[id]);
                }
            });
        } catch (error) {}
    }

    function persistSessionContext() {
        try {
            localStorage.setItem('tof_training_selected_session_id', String(state.selectedSessionId || ''));
            localStorage.setItem('tof_training_data_source', state.stageDataSource);
            localStorage.setItem('tof_training_execution_mode', state.stageExecutionMode);
        } catch (error) {}
    }

    function restoreStagePreferences() {
        const flow = stageFlowController()?.snapshot() || {};
        try {
            const savedSource = localStorage.getItem('tof_training_data_source');
            const savedMode = localStorage.getItem('tof_training_execution_mode');
            const hasFlowContext = Boolean(flow.jobId || flow.sessionId ||
                (flow.status && flow.status !== 'IDLE'));
            state.stageDataSource = hasFlowContext && ['live', 'history', 'validation'].includes(flow.dataSource)
                ? flow.dataSource : (['live', 'history', 'validation'].includes(savedSource) ? savedSource : 'history');
            state.stageExecutionMode = hasFlowContext && ['auto', 'manual', 'simulation'].includes(flow.executionMode)
                ? flow.executionMode : (['manual', 'simulation'].includes(savedMode) ? savedMode : 'auto');
            /* 主按钮只负责新一轮实机或仿真；历史数据统一从左侧“回归当前数据”进入。 */
            if (state.stageExecutionMode === 'auto' || state.stageExecutionMode === 'manual') {
                state.stageDataSource = 'live';
            }
        } catch (error) {
            state.stageDataSource = 'live';
            state.stageExecutionMode = 'auto';
        }
    }

    function restoreSelectedSessionId() {
        try {
            const value = Number(localStorage.getItem('tof_training_selected_session_id'));
            return Number.isInteger(value) && value > 0 ? value : null;
        } catch (error) {
            return null;
        }
    }

    function renderSessionList() {
        const root = $('tof-session-list');
        if (!root) return;
        const keyword = String($('tof-session-search')?.value || '').trim().toLowerCase();
        const sessions = state.sessions.filter(session => {
            if (!keyword) return true;
            return sessionLabelOf(session).toLowerCase().includes(keyword);
        });
        root.innerHTML = sessions.length ? sessions.map(session => {
            const id = sessionIdOf(session);
            const active = id === sessionIdOf(state.activeSession);
            const selected = id === state.selectedSessionId;
            const route = session.routeSummary || {};
            const counts = route.counts || {};
            const boundId = Number(stageFlowController()?.snapshot()?.sessionId) || null;
            const role = active ? '采集中' : id === boundId ? '本轮采集' :
                (explicitSessionRole(session) === 'VALIDATE' ? '验证数据' : '历史数据');
            return '<button class="list-item tof-data-node' + (selected ? ' is-active' : '') +
                '" type="button" role="option" aria-selected="' + String(selected) +
                '" data-tof-session-id="' + id + '"><span>' + esc(sessionLabelOf(session)) +
                (active ? ' <em>实时</em>' : '') + ' <b>' + role + '</b></span><small>完整组 ' +
                Number(counts.complete_groups || 0) + ' · S0/S1/S2 ' + Number(counts.s0 || 0) + '/' +
                Number(counts.s1 || 0) + '/' + Number(counts.s2 || 0) + '</small></button>';
        }).join('') : '<div class="tof-session-empty">统一数据池中暂无完整 S0/S1/S2 会话</div>';
        const current = $('tof-session-current');
        if (current) current.innerHTML = '<strong>三段会话准入</strong><span>可用 ' +
            state.sessions.length + ' · 排除 ' + state.sessionRejectedCount + ' 个普通/不完整会话</span>';
        updateSelectedSessionActions();
    }

    function stageIdFromRecord(record) {
        const raw = firstValue(
            record?.force_stage, record?.aaee_force_stage, record?.stage_id,
            record?.stage, record?.stage_name
        );
        const text = String(raw ?? '').trim().toUpperCase();
        if (/^S?[012]$/.test(text)) return Number(text.replace('S', ''));
        const match = text.match(/(?:STAGE|FORCESTAGE|S)[_ -]?([012])/);
        return match ? Number(match[1]) : null;
    }

    function recordHasWave(record) {
        return Boolean(record?.wave_b64 || record?.wave_hex || record?.wave_data ||
            Number(record?.wave_count || record?.sample_count || record?.point_count) > 0);
    }

    function recordTruthKey(record) {
        const position = firstValue(
            record?.actual_pos_mm, record?.actual_position_mm, record?.target_mm,
            record?.truth_mm, record?.planned_target_mm
        );
        const reflectance = firstValue(
            record?.reflectance, record?.reflectance_percent,
            record?.actual_reflectance_percent, record?.planned_reflectance_percent
        );
        if (position == null || reflectance == null) return null;
        let truthGroup = firstValue(record?.truth_group_id, record?.group_id);
        let repeat = firstValue(
            record?.repeat_id, record?.repeat_index, record?.sample_repeat,
            record?.cycle_index
        );
        const userTag = String(record?.user_tag || '').trim();
        if ((!truthGroup || repeat == null) && userTag.toUpperCase().startsWith('TCF1:')) {
            const parts = userTag.split(':');
            if (parts.length >= 3) {
                const taggedRepeat = parts.pop();
                parts.shift();
                if (!truthGroup) truthGroup = parts.join(':');
                if (repeat == null) repeat = taggedRepeat;
            }
        }
        /* 没有重复号就失败关闭，绝不把同一位置的多次采集拼成伪三段组。 */
        if (repeat == null || String(repeat).trim() === '') return null;
        const identity = truthGroup ? 'group:' + String(truthGroup) : 'legacy';
        return identity + '|' + String(position) + '|' + String(reflectance) + '|' + String(repeat);
    }

    /* 手动续跑只接受冻结矩阵中明确的 truth_group_id + repeat_id。 */
    function recordPlannedGroupKey(record) {
        let truthGroup = firstValue(record?.truth_group_id, record?.group_id);
        let repeat = firstValue(
            record?.repeat_id, record?.repeat_index, record?.sample_repeat,
            record?.cycle_index
        );
        const userTag = String(record?.user_tag || '').trim();
        if ((!truthGroup || repeat == null) && userTag.toUpperCase().startsWith('TCF1:')) {
            const parts = userTag.split(':');
            if (parts.length >= 3) {
                const taggedRepeat = parts.pop();
                parts.shift();
                if (!truthGroup) truthGroup = parts.join(':');
                if (repeat == null) repeat = taggedRepeat;
            }
        }
        if (!truthGroup || repeat == null || String(repeat).trim() === '') return null;
        return String(truthGroup) + '\u0000' + String(repeat);
    }

    function captureEvidenceSnapshot(rangePayload, expectedKeys = [], afterRecordId = 0) {
        const items = Array.isArray(rangePayload?.items) ? rangePayload.items : [];
        const expected = new Set(expectedKeys);
        const groups = new Map();
        let maxRecordId = 0;
        for (const record of items) {
            const recordId = Number(record?.id) || 0;
            maxRecordId = Math.max(maxRecordId, recordId);
            if (recordId <= Number(afterRecordId || 0) || !isForcedThreeStageRecord(record)) continue;
            const key = recordPlannedGroupKey(record);
            const stage = stageIdFromRecord(record);
            if (!key || stage == null || (expected.size && !expected.has(key))) continue;
            if (!groups.has(key)) groups.set(key, new Map());
            groups.get(key).set(stage, record);
        }
        const completeKeys = [...groups.entries()].filter(([, stages]) =>
            [0, 1, 2].every(stage => stages.has(stage) && recordHasWave(stages.get(stage)))
        ).map(([key]) => key);
        return {
            maxRecordId,
            completeKeys,
            complete: expected.size > 0 && completeKeys.length === expected.size &&
                [...expected].every(key => completeKeys.includes(key)),
        };
    }

    function isForcedThreeStageRecord(record) {
        const recordType = String(record?.record_type || '').trim().toLowerCase();
        const functionName = String(record?.function_name || '').trim().toLowerCase();
        const protocolCycle = String(record?.protocol_cycle || '').trim().toUpperCase();
        const userTag = String(record?.user_tag || '').trim().toUpperCase();
        return recordType === 'slipway_aaee' || /^i2_aaee_stage[012]$/.test(functionName) ||
            (protocolCycle === 'S0S1S2' && Number(record?.stage_cycle_count) === 3) ||
            userTag.startsWith('TCF1:');
    }

    function summarizeSessionRoute(session, payloads) {
        const rangeResponse = payloads.range || {};
        const legacyResponse = payloads.legacy || {};
        const fastResponse = payloads.fast || {};
        const rangeAll = Array.isArray(rangeResponse.items) ? rangeResponse.items : [];
        const range = rangeAll.filter(isForcedThreeStageRecord);
        const legacy = Array.isArray(legacyResponse.items) ? legacyResponse.items : [];
        const fast = Array.isArray(fastResponse.items) ? fastResponse.items : [];
        const all = range.concat(legacy, fast);
        const stageCounts = [0, 0, 0];
        const groups = new Map();
        let waveCount = 0;
        let truthCount = 0;
        let labelledCount = 0;
        for (const record of all) {
            if (recordHasWave(record)) waveCount += 1;
            if (recordTruthKey(record)) truthCount += 1;
            if (record?.category || record?.expected || record?.trial_mode || record?.label) labelledCount += 1;
        }
        for (const record of range) {
            const stage = stageIdFromRecord(record);
            if (stage == null) continue;
            stageCounts[stage] += 1;
            const key = recordTruthKey(record);
            if (!key) continue;
            if (!groups.has(key)) groups.set(key, new Map());
            groups.get(key).set(stage, record);
        }
        const completeGroups = Array.from(groups.values()).filter(stages =>
            stages.has(0) && stages.has(1) && stages.has(2) &&
            [0, 1, 2].every(stage => recordHasWave(stages.get(stage)))
        ).length;
        const stageReasons = [];
        if (!completeGroups) stageReasons.push('缺少同一位置、反射率和重复号内三段波形齐全的强制 S0/S1/S2 组');
        if (!truthCount) stageReasons.push('缺少位置或反射率标签');
        if (!waveCount) stageReasons.push('缺少可回放波形');
        const signalReasons = [];
        if (!waveCount) signalReasons.push('缺少波形');
        if (!labelledCount) signalReasons.push('缺少有目标/无目标/倒扣/对空等标签');
        const fitReasons = [];
        if (!truthCount) fitReasons.push('缺少真值距离');
        if (!waveCount) fitReasons.push('缺少波形或公共特征');
        const datasetRole = sessionDatasetRole(session);
        const regressionReasons = [];
        if (datasetRole !== 'VALIDATE') regressionReasons.push('当前数据角色不是独立 VALIDATE');
        regressionReasons.push('还需冻结候选 Profile 后才能整体回归');
        return {
            session_id: sessionIdOf(session), session_label: sessionLabelOf(session),
            source: state.stageDataSource, dataset_role: datasetRole,
            counts: {
                total: all.length, range_snapshots: range.length, legacy: legacy.length, fast: fast.length,
                waves: waveCount, labelled: labelledCount, truth_rows: truthCount,
                s0: stageCounts[0], s1: stageCounts[1], s2: stageCounts[2], complete_groups: completeGroups,
            },
            truncated: Number(rangeResponse.total || 0) > range.length ||
                Number(legacyResponse.total || 0) > legacy.length || Number(fastResponse.total || 0) > fast.length,
            tabs: {
                'capture-admission': { available: stageReasons.length === 0, reasons: stageReasons },
                'signal-judge': { available: signalReasons.length === 0, reasons: signalReasons },
                'distance-model': { available: fitReasons.length === 0, reasons: fitReasons },
                'regression-release': { available: regressionReasons.length === 0, reasons: regressionReasons },
            },
        };
    }

    /*
     * 历史会话列表只消费后端聚合摘要，禁止为了显示 S0/S1/S2 数量而拉取波形明细。
     * 这里保持与明细版 summarizeSessionRoute 相同的输出结构，避免 UI 出现两套准入口径。
     */
    function summarizeSessionRouteFromAggregate(session, aggregate) {
        const source = aggregate?.counts || {};
        const counts = {
            total: Number(source.total || 0),
            range_snapshots: Number(source.range_snapshots || 0),
            legacy: Number(source.legacy || 0),
            fast: Number(source.fast || 0),
            waves: Number(source.waves || 0),
            labelled: Number(source.labelled || 0),
            truth_rows: Number(source.truth_rows || 0),
            s0: Number(source.s0 || 0),
            s1: Number(source.s1 || 0),
            s2: Number(source.s2 || 0),
            complete_groups: Number(source.complete_groups || 0),
        };
        const stageReasons = [];
        if (!counts.complete_groups) stageReasons.push('缺少同一位置、反射率和重复号内三段波形齐全的强制 S0/S1/S2 组');
        if (!counts.truth_rows) stageReasons.push('缺少位置或反射率标签');
        if (!counts.waves) stageReasons.push('缺少可回放波形');
        const signalReasons = [];
        if (!counts.waves) signalReasons.push('缺少波形');
        if (!counts.labelled) signalReasons.push('缺少有目标/无目标/倒扣/对空等标签');
        const fitReasons = [];
        if (!counts.truth_rows) fitReasons.push('缺少真值距离');
        if (!counts.waves) fitReasons.push('缺少波形或公共特征');
        const datasetRole = sessionDatasetRole(session);
        const regressionReasons = [];
        if (datasetRole !== 'VALIDATE') regressionReasons.push('当前数据角色不是独立 VALIDATE');
        regressionReasons.push('还需冻结候选 Profile 后才能整体回归');
        return {
            session_id: sessionIdOf(session), session_label: sessionLabelOf(session),
            source: state.stageDataSource, dataset_role: datasetRole, counts,
            truncated: Boolean(aggregate?.truncated),
            tabs: {
                'capture-admission': { available: stageReasons.length === 0, reasons: stageReasons },
                'signal-judge': { available: signalReasons.length === 0, reasons: signalReasons },
                'distance-model': { available: fitReasons.length === 0, reasons: fitReasons },
                'regression-release': { available: regressionReasons.length === 0, reasons: regressionReasons },
            },
        };
    }

    function explicitSessionRole(session) {
        const direct = String(firstValue(session?.dataset_role, session?.evidence_role, '')).trim().toUpperCase();
        if (direct === 'VALIDATE' || direct === 'V1') return 'VALIDATE';
        if (direct === 'TRAIN' || direct === 'T1') return 'TRAIN';
        const text = [session?.project_name, session?.name, session?.note].filter(Boolean).join(' ');
        if (/(^|[^A-Z0-9])(VALIDATE|VALIDATION|V1)([^A-Z0-9]|$)|验证集|独立验证/i.test(text)) return 'VALIDATE';
        if (/(^|[^A-Z0-9])(TRAIN|T1)([^A-Z0-9]|$)|训练集/i.test(text)) return 'TRAIN';
        return null;
    }

    function sessionDatasetRole(session) {
        if (state.stageDataSource === 'validation') return explicitSessionRole(session) || 'H1';
        if (state.stageDataSource === 'live') return 'CAPTURE';
        return 'H1';
    }

    async function querySessionRoutePayload(sessionId, includeAuxiliary = false) {
        const filters = { session_id: sessionId };
        const safe = async (name, args) => {
            try {
                const response = await API.call(name, ...args);
                return response?.success === false
                    ? { items: [], total: 0, error: response.error } : (response || {});
            } catch (error) {
                return { items: [], total: 0, error: error?.message || String(error) };
            }
        };
        const rangePromise = safe('debug_db_query_range_snapshots', [filters, 10000, 0, false]);
        if (!includeAuxiliary) return { range: await rangePromise, legacy: {}, fast: {} };
        const [range, legacy, fast] = await Promise.all([
            rangePromise,
            safe('debug_db_query', [filters, 3000, 0, 'id_desc', false]),
            safe('debug_db_query_fast_range', [filters, 3000, 0]),
        ]);
        return { range, legacy, fast };
    }

    async function loadSessionRouteSummaries(sessionIds) {
        const ids = (sessionIds || []).map(Number).filter(id => Number.isInteger(id) && id > 0);
        if (!ids.length) return {};
        const response = await API.call('debug_db_session_stage_route_summary', ids);
        if (!response?.success) throw new Error(response?.error || '历史会话摘要读取失败');
        return response.summaries || {};
    }

    async function mapConcurrent(items, limit, worker) {
        const output = new Array(items.length);
        let cursor = 0;
        const run = async () => {
            while (cursor < items.length) {
                const index = cursor++;
                output[index] = await worker(items[index], index);
            }
        };
        await Promise.all(Array.from({ length: Math.min(limit, items.length) }, run));
        return output;
    }

    function updateSelectedSessionActions() {
        const ready = Boolean(state.selectedSessionId &&
            Number(state.selectedSession?.routeSummary?.counts?.complete_groups ||
                state.sessionRouteSummary?.counts?.complete_groups || 0) > 0);
        if ($('tof-session-preview')) $('tof-session-preview').disabled =
            !ready || state.sessionPreviewBusy;
        if ($('tof-session-regress')) $('tof-session-regress').disabled =
            !ready || state.sessionRegressionBusy;
    }

    function renderSessionRouteSummary(summary) {
        const root = $('tof-session-route-summary');
        const names = {
            'capture-admission': '01 分段策略', 'signal-judge': '02 信号判别',
            'distance-model': '03 拟合补偿', 'regression-release': '04 整体回归',
        };
        if (!summary) {
            if (root) root.textContent = '选择会话后显示四个训练 Tab 的数据路由结果。';
            if ($('tof-stage-route-state')) $('tof-stage-route-state').textContent = 'WAIT_SESSION';
            return;
        }
        if (root) root.innerHTML = '<strong>会话路由</strong>' + Object.entries(summary.tabs).map(([id, route]) =>
            '<div class="' + (route.available ? 'is-ready' : 'is-blocked') + '"><span>' + names[id] +
            '</span><small>' + (route.available ? '可用' : esc(route.reasons.join('；'))) + '</small></div>'
        ).join('');
        for (const [id, route] of Object.entries(summary.tabs)) {
            const button = document.querySelector('[data-tof-tab="' + id + '"]');
            if (!button) continue;
            button.dataset.routeState = route.available ? 'ready' : 'blocked';
            button.title = route.available ? '所选会话满足当前 Tab 输入' : route.reasons.join('；');
        }
        const stageRoute = summary.tabs['capture-admission'];
        if ($('tof-stage-route-state')) $('tof-stage-route-state').textContent =
            stageRoute.available ? 'READY' : 'BLOCKED';
        if ($('tof-stage-current-session')) $('tof-stage-current-session').textContent = summary.session_label;
        if ($('tof-stage-session-hint')) $('tof-stage-session-hint').textContent =
            summary.dataset_role + ' / ' + summary.source;
        if ($('tof-data-tree-summary')) {
            const count = summary.counts;
            $('tof-data-tree-summary').innerHTML = '<div><strong>三段记录</strong><span>S0 ' + count.s0 +
                ' / S1 ' + count.s1 + ' / S2 ' + count.s2 + '</span></div><div><strong>完整真值组</strong><span>' +
                count.complete_groups + '</span></div><div><strong>波形 / 标签</strong><span>' + count.waves +
                ' / ' + count.labelled + '</span></div>' + (summary.truncated ? '<small>摘要达到查询上限；训练时由后端按会话完整读取。</small>' : '');
        }
    }

    async function loadSelectedSessionRoute() {
        const sessionId = state.selectedSessionId;
        if (!sessionId) {
            state.sessionRouteSummary = null;
            renderSessionRouteSummary(null);
            return null;
        }
        if ($('tof-stage-route-state')) $('tof-stage-route-state').textContent = 'QUERYING';
        const payloads = await querySessionRoutePayload(sessionId, true);
        const summary = summarizeSessionRoute(state.selectedSession, payloads);
        state.selectedSession.routeSummary = summary;
        state.selectedDatasetRole = summary.dataset_role;
        state.sessionRouteSummary = summary;
        renderSessionRouteSummary(summary);
        updateSelectedSessionActions();
        return summary;
    }

    async function selectTrainingSession(sessionId, options = {}) {
        const id = Number(sessionId);
        const session = state.sessions.find(item => sessionIdOf(item) === id);
        if (!session) return null;
        /* 回归提交后冻结左侧输入，避免后台返回前切换会话造成“显示对象”和“计算对象”不一致。 */
        if (state.sessionRegressionBusy && Number(state.regressionSessionId) !== id) {
            stageToast('后台正在回归会话 #' + state.regressionSessionId + '，完成后再切换数据',
                'warning', 2800);
            return state.selectedSession;
        }
        const flow = stageFlowController()?.snapshot() || {};
        if (STAGE_ACTIVE_STATUSES.has(String(flow.status || '')) &&
                Number(state.selectedSessionId) !== id) {
            throw new Error('分段闭环运行期间会话已锁定，停止当前任务后才能切换');
        }
        if (Number(state.selectedSessionId) !== id) {
            state.stageJobAuthorization = null;
            /* 切换左侧会话后，旧会话的覆盖、门限和闭环记录不得串到新会话。 */
            state.stageRoundViewContextKey = null;
            state.stageLatestResult = null;
            clearMatrixAuthorizationControls(false);
        }
        state.selectedSession = session;
        state.selectedSessionId = id;
        const input = $('tof-stage-history-session');
        if (input) input.value = String(id);
        persistSessionContext();
        stageFlowController()?.configure({
            dataSource: state.stageDataSource, executionMode: state.stageExecutionMode,
            sessionId: state.selectedSessionId,
        });
        renderStageFlowState();
        renderSessionList();
        renderMatrixContractGate();
        if (options.loadRoute === false) {
            state.selectedDatasetRole = session.routeSummary?.dataset_role || sessionDatasetRole(session);
            state.sessionRouteSummary = session.routeSummary || null;
            renderSessionRouteSummary(state.sessionRouteSummary);
            updateSelectedSessionActions();
            return session;
        }
        await loadSelectedSessionRoute();
        renderMatrixContractGate();
        return session;
    }

    async function refreshTrainingSessions() {
        if (state.sessionBusy) return;
        state.sessionBusy = true;
        const button = $('tof-session-refresh');
        if (button) button.disabled = true;
        try {
            const [active, listed] = await Promise.all([
                API.call('debug_db_session_active'),
                API.call('debug_db_session_list', null, 300),
            ]);
            if (!listed?.success) throw new Error(listed?.error || '实时面板会话列表读取失败');
            state.activeSession = active?.success ? active.session || null : null;
            let candidates = (listed.sessions || []).filter(session => sessionIdOf(session));
            const activeId = sessionIdOf(state.activeSession);
            if (state.activeSession && !candidates.some(session => sessionIdOf(session) === activeId)) {
                candidates.unshift(state.activeSession);
            }
            const sourceTotal = candidates.length;
            const boundSessionId = Number(stageFlowController()?.snapshot()?.sessionId) ||
                Number(state.selectedSessionId) || null;
            candidates = candidates.filter(session => Number(session.slipway_aaee_count || 0) >= 3 ||
                sessionIdOf(session) === boundSessionId);
            /* 一次批量读取轻量摘要，列表刷新不再逐会话拉取最多一万条波形明细。 */
            const summaries = await loadSessionRouteSummaries(candidates.map(sessionIdOf));
            const routed = candidates.map(session => {
                const id = sessionIdOf(session);
                const aggregate = summaries[String(id)] || summaries[id] || {};
                return { ...session, routeSummary: summarizeSessionRouteFromAggregate(session, aggregate) };
            });
            state.sessions = routed.filter(session =>
                session.routeSummary?.tabs?.['capture-admission']?.available === true
            );
            state.sessionRejectedCount = Math.max(0, sourceTotal - state.sessions.length);
            let preferred = boundSessionId || restoreSelectedSessionId();
            if (state.stageDataSource === 'live' && !preferred && activeId) preferred = activeId;
            if (!state.sessions.some(session => sessionIdOf(session) === preferred)) {
                preferred = sessionIdOf(state.sessions[0]);
            }
            renderSessionList();
            if (preferred) await selectTrainingSession(preferred, { loadRoute: false });
            else {
                state.selectedSession = null;
                state.selectedSessionId = null;
                state.sessionRouteSummary = null;
                renderSessionRouteSummary(null);
                updateSelectedSessionActions();
            }
        } catch (error) {
            const root = $('tof-session-list');
            if (root) root.innerHTML = '<div class="tof-session-empty">读取失败：' + esc(error?.message || String(error)) + '</div>';
        } finally {
            state.sessionBusy = false;
            if (button) button.disabled = false;
            renderMatrixContractGate();
        }
    }

    function stageNumber(id) {
        const value = Number($(id)?.value);
        if (!Number.isFinite(value)) throw new Error(id + ' 必须是有效数值');
        return Math.round(value);
    }

    /*
     * 关键边界只由用户输入一次，其余滑台位置按区间端点等距生成。
     * 端点强制保留，取整后若产生重复点则失败关闭，禁止静默减少采样密度。
     */
    function equalIntervalPoints(startMm, endMm, count) {
        const start = Math.round(Number(startMm));
        const end = Math.round(Number(endMm));
        const pointCount = Number(count);
        if (![start, end, pointCount].every(Number.isFinite) || !Number.isInteger(pointCount)) {
            throw new Error('自动等距区间必须使用有效整数');
        }
        if (pointCount < 3 || pointCount > 20) throw new Error('每区间点数必须在3..20之间');
        if (end <= start) throw new Error('自动等距区间终点必须大于起点');
        const points = Array.from({ length: pointCount }, (_, index) => {
            if (index === 0) return start;
            if (index === pointCount - 1) return end;
            return Math.round(start + (end - start) * index / (pointCount - 1));
        });
        if (new Set(points).size !== pointCount) throw new Error('区间过短，毫米取整后产生重复点');
        return points;
    }

    function buildStagePointPlan(input) {
        const integer = (value, label, minimum = 0) => {
            const number = Number(value);
            if (!Number.isFinite(number) || !Number.isInteger(number) || number < minimum) {
                throw new Error(label + ' 必须是不小于' + minimum + '的整数');
            }
            return number;
        };
        const blindEndMm = integer(input.blindEndMm, '物理盲区终点');
        const requestedStartMm = integer(input.effectiveStartMm, '有效采集起点');
        const pointsPerStage = integer(input.pointsPerStage, '每区间点数', 3);
        if (pointsPerStage > 20) throw new Error('每区间点数不能超过20');

        const anchors = {
            s0: integer(input.s0AnchorMm, 'S0覆盖锚点'),
            s1: integer(input.s1AnchorMm, 'S1覆盖锚点'),
            s2: integer(input.s2AnchorMm, 'S2远端锚点'),
        };
        const redundancy = {
            s0: integer(input.s0RedundancyMm, 'S0冗余'),
            s1: integer(input.s1RedundancyMm, 'S1冗余'),
            s2: integer(input.s2RedundancyMm, 'S2冗余'),
        };
        const effectiveStartMm = Math.max(requestedStartMm, blindEndMm + 1);
        if (!(effectiveStartMm < anchors.s0 && anchors.s0 < anchors.s1 && anchors.s1 < anchors.s2)) {
            throw new Error('距离边界必须满足：有效起点 < S0锚点 < S1锚点 < S2远端锚点');
        }

        const definitions = [
            { key: 's0', start_mm: effectiveStartMm, anchor_mm: anchors.s0,
                redundancy_mm: redundancy.s0, end_mm: anchors.s0 + redundancy.s0 },
            { key: 's1', start_mm: anchors.s0, anchor_mm: anchors.s1,
                redundancy_mm: redundancy.s1, end_mm: anchors.s1 + redundancy.s1 },
            { key: 's2', start_mm: anchors.s1, anchor_mm: anchors.s2,
                redundancy_mm: redundancy.s2, end_mm: anchors.s2 + redundancy.s2 },
        ];
        const labels = new Map();
        const addLabel = (position, label) => {
            const values = labels.get(position) || [];
            if (!values.includes(label)) values.push(label);
            labels.set(position, values);
        };
        const stages = Object.fromEntries(definitions.map(definition => {
            const points = equalIntervalPoints(definition.start_mm, definition.end_mm, pointsPerStage);
            if (points.some(position => position <= blindEndMm)) {
                throw new Error(definition.key.toUpperCase() + ' 自动点位仍落入物理盲区');
            }
            points.forEach(position => addLabel(position, definition.key.toUpperCase() + '_INTERVAL'));
            addLabel(definition.start_mm, definition.key.toUpperCase() + '_START');
            addLabel(definition.anchor_mm, definition.key.toUpperCase() + '_ANCHOR');
            addLabel(definition.end_mm, definition.key.toUpperCase() + '_END');
            return [definition.key, { ...definition, points_mm: points }];
        }));
        const uniquePositions = [...labels.keys()].filter(position => position > blindEndMm).sort((a, b) => a - b);
        return {
            mode: 'EQUAL_INTERVAL_ENDPOINTS_V1', blind_end_mm: blindEndMm,
            requested_effective_start_mm: requestedStartMm, effective_start_mm: effectiveStartMm,
            start_adjusted: effectiveStartMm !== requestedStartMm, points_per_stage: pointsPerStage,
            stages, unique_positions_mm: uniquePositions,
            position_labels: uniquePositions.map(position => ({ position_mm: position, labels: labels.get(position) })),
        };
    }

    function stagePointPlanFromInputs() {
        return buildStagePointPlan({
            blindEndMm: stageNumber('tof-stage-blind-end'),
            effectiveStartMm: stageNumber('tof-stage-effective-start'),
            pointsPerStage: stageNumber('tof-stage-points-per-stage'),
            s0AnchorMm: stageNumber('tof-stage-s0-anchor'),
            s0RedundancyMm: stageNumber('tof-stage-s0-redundancy'),
            s1AnchorMm: stageNumber('tof-stage-s1-anchor'),
            s1RedundancyMm: stageNumber('tof-stage-s1-redundancy'),
            s2AnchorMm: stageNumber('tof-stage-s2-anchor'),
            s2RedundancyMm: stageNumber('tof-stage-s2-redundancy'),
        });
    }

    function renderStagePointPreview(plan, reflectanceCount = 1, repeatCount = 1, captureMode = 's0s1s2') {
        ['s0', 's1', 's2'].forEach(key => {
            const stage = plan.stages[key];
            const values = {
                ['tof-stage-' + key + '-start-preview']: stage.start_mm,
                ['tof-stage-' + key + '-end-preview']: stage.end_mm,
                ['tof-stage-' + key + '-points-preview']: stage.points_mm.join(', '),
            };
            Object.entries(values).forEach(([id, value]) => {
                const target = $(id);
                if (target) target.textContent = String(value);
            });
        });
        const stageCount = ({ s0: 1, s1: 1, s2: 1, s0s1: 2, s0s1s2: 3 })[captureMode] || 3;
        const groupCount = plan.unique_positions_mm.length * Math.max(1, reflectanceCount) * Math.max(1, repeatCount);
        const shared = plan.position_labels.filter(item => item.labels.length > 1)
            .map(item => item.position_mm + 'mm[' + item.labels.join('/') + ']').join('；');
        const target = $('tof-stage-position-preview');
        if (target) target.textContent = '滑台执行预览：' + plan.unique_positions_mm.length + '个去重位置 = ' +
            plan.unique_positions_mm.join(', ') + ' mm；' + groupCount + '个truth_group / ' +
            (groupCount * stageCount) + '次分段采集' + (shared ? '；关键标签：' + shared : '') +
            (plan.start_adjusted ? '；有效起点已自动抬升到盲区外' : '');
    }

    function refreshStagePointPreview() {
        try {
            const plan = stagePointPlanFromInputs();
            const reflectanceCount = String($('tof-stage-reflectance')?.value || '').split(/[,\s，、;；]+/)
                .map(Number).filter(Number.isFinite).length || 1;
            renderStagePointPreview(plan, reflectanceCount,
                Math.max(1, Number($('tof-stage-repeat')?.value) || 1),
                String($('tof-stage-capture-mode')?.value || 's0s1s2'));
        } catch (error) {
            const target = $('tof-stage-position-preview');
            if (target) target.textContent = '滑台执行预览：配置未通过 / ' + (error?.message || String(error));
        }
    }

    /*
     * 分段准入必须与已校验 Profile 的三段 StageConfig 使用同一身份。
     * 没有绑定 Profile 时仍允许 H1 诊断，但后端会按缺身份失败关闭。
     */
    function validatedStageIdentity(stageId) {
        const profile = state.validatedProfile;
        if (!profile) return {};
        const snapshotStages = profile.parsedSnapshot?.profile?.stage_configs;
        const summaryStages = Array.isArray(profile.profileSummary?.stage_configs)
            ? profile.profileSummary.stage_configs : [];
        let entry = null;
        if (Array.isArray(snapshotStages)) {
            entry = snapshotStages.find(item =>
                Number(item?.stage_config?.stage_id ?? item?.stage_id) === stageId ||
                String(item?.stage_name || '').toUpperCase() === 'S' + stageId
            ) || null;
        } else if (snapshotStages && typeof snapshotStages === 'object') {
            entry = snapshotStages['S' + stageId] ?? snapshotStages[String(stageId)] ?? null;
        }
        const config = entry?.stage_config && typeof entry.stage_config === 'object'
            ? entry.stage_config : (entry && typeof entry === 'object' ? entry : null);
        const summary = summaryStages.find(item =>
            Number(item?.stage_id) === stageId ||
            String(item?.stage_name || '').toUpperCase() === 'S' + stageId
        ) || {};
        const hash = String(config?.stage_config_hash || entry?.stage_config_hash ||
            summary?.stage_config_hash || '').trim().toUpperCase();
        return {
            ...(hash ? { expected_stage_config_hash: hash } : {}),
            ...(config ? { stage_config_snapshot: JSON.parse(JSON.stringify(config)) } : {}),
        };
    }

    function stageCalibrationRequest() {
        const reflectances = String($('tof-stage-reflectance')?.value || '').split(/[,\s，、;；]+/)
            .map(value => Number(value.trim())).filter(Number.isFinite);
        if (!reflectances.length) throw new Error('请填写至少一个反射率');
        const pointPlan = stagePointPlanFromInputs();
        const spec = key => {
            const stageId = Number(key.slice(1));
            const generated = pointPlan.stages[key];
            return ({
            anchor_mm: stageNumber('tof-stage-' + key + '-anchor'),
            redundancy_mm: stageNumber('tof-stage-' + key + '-redundancy'),
            interval_start_mm: generated.start_mm,
            interval_end_mm: generated.end_mm,
            points_mm: [...generated.points_mm],
            base_ld_vbr: stageNumber('tof-stage-' + key + '-base-ld'),
            candidate_ld_vbr: stageNumber('tof-stage-' + key + '-candidate-ld'),
            /* APD是本轮冻结硬件参数，只在初始配置中设置，不进入自动调参。 */
            apd_vbr: stageNumber('tof-stage-' + key + '-apd'),
            ...validatedStageIdentity(stageId),
        });
        };
        const captureMode = String($('tof-stage-capture-mode')?.value || 's0s1s2').trim().toLowerCase();
        if (!['s0', 's1', 's2', 's0s1', 's0s1s2'].includes(captureMode)) {
            throw new Error('采集模式无效');
        }
        const request = {
            optical_blind_end_mm: stageNumber('tof-stage-blind-end'),
            reflectances,
            repeat_count: stageNumber('tof-stage-repeat'),
            capture_mode: captureMode,
            point_generation: {
                mode: pointPlan.mode,
                points_per_stage: pointPlan.points_per_stage,
                requested_effective_start_mm: pointPlan.requested_effective_start_mm,
                effective_start_mm: pointPlan.effective_start_mm,
                unique_positions_mm: [...pointPlan.unique_positions_mm],
                position_labels: pointPlan.position_labels,
            },
            /* 数据库路径归实时面板所有；训练台只传共享会话身份。 */
            history_session_id: state.stageDataSource === 'live' ? null : state.selectedSessionId,
            history_tolerance_mm: 1500,
            distance_error_limit_mm: 500,
            stages: { s0: spec('s0'), s1: spec('s1'), s2: spec('s2') },
        };
        if (state.validatedProfile) {
            /* 历史波形回归必须携带权威 Profile 原文及三项外部身份，
             * 后端才能严格物化同一运行图；只传 SHA 不能证明频率轴和 StageConfig。 */
            request.profile_snapshot_json = state.validatedProfile.snapshotJson;
            request.expected_profile_sha256 = state.validatedProfile.expectedProfileSha256;
            request.expected_profile_crc32 = state.validatedProfile.expectedProfileCrc32;
            request.expected_profile_version = state.validatedProfile.expectedProfileVersion;
            request.profile_identity = {
                content_sha256: state.validatedProfile.expectedProfileSha256,
                content_crc32: state.validatedProfile.expectedProfileCrc32,
                profile_version: state.validatedProfile.expectedProfileVersion,
            };
        }
        renderStagePointPreview(pointPlan, reflectances.length, request.repeat_count, captureMode);
        return request;
    }

    function setStageCalibrationStatus(text, tone = '') {
        const target = $('tof-stage-calibration-status');
        if (!target) return;
        target.textContent = text;
        target.className = 'tof-ingress-status' + (tone ? ' ' + tone : '');
    }

    /*
     * 后端 success 只表示请求执行成功，不能等价为数据可训练。
     * 这里统一拆开软件流程、训练准入和数据组数三种口径，避免把
     * 左侧路由统计（可能包含整个会话）误写成本次计划实际使用的数据。
     */
    function stageAdmissionView(result, route = state.stageLatestRoute) {
        const admission = result?.admission || {};
        const history = result?.history || {};
        const positions = Array.isArray(history.complete_pair_positions)
            ? history.complete_pair_positions : [];
        const numberOr = (value, fallback) => {
            const parsed = Number(value);
            return Number.isFinite(parsed) ? parsed : fallback;
        };
        const requiredRepeat = numberOr(admission.required_repeat_count,
            numberOr(result?.plan?.repeat_count, 0));
        const minRepeat = numberOr(admission.min_complete_repeat_count,
            numberOr(history.min_complete_repeat_count, 0));
        const actualGroups = numberOr(admission.actual_complete_group_count,
            numberOr(history.actual_complete_group_count, positions.length));
        /* 后台一键回归不再为显示而重复查询整份会话，缺省沿用本次实际组数。 */
        const routeGroups = numberOr(route?.counts?.complete_groups, actualGroups);
        const issues = Array.isArray(admission.issues) ? admission.issues : [];
        return {
            softwareFlowCompleted: result?.software_flow_completed === true,
            trainingQualified: result?.training_qualified === true && admission.qualified === true,
            admissionQualified: admission.qualified === true,
            repeatQualified: admission.repeat_count_qualified === true,
            uniqueMappingQualified: admission.unique_mapping_qualified === true,
            stageConfigQualified: admission.stage_config_identity_qualified === true,
            coverageQualified: admission.coverage_qualified === true,
            requiredRepeat,
            minRepeat,
            actualGroups,
            routeGroups,
            selectedPositionCount: numberOr(admission.selected_position_count, positions.length),
            issues,
        };
    }

    function stageAdmissionIssueText(result, limit = 3) {
        const issues = stageAdmissionView(result).issues;
        if (!issues.length) return '后端未给出可训练资格';
        return issues.slice(0, limit).map(item => {
            if (typeof item === 'string') return item;
            return item?.code ? item.code + (item.detail ? '：' + item.detail : '')
                : (item?.detail || '未知准入问题');
        }).join('；');
    }

    function renderStageCalibration(result) {
        const plan = result?.plan || {};
        const admission = stageAdmissionView(result);
        const summary = $('tof-stage-calibration-summary');
        if (summary) {
            summary.innerHTML = '<dt>证据等级</dt><dd>' + esc(result?.evidence_level || 'PLAN_ONLY') +
                '</dd><dt>软件流程 / 训练资格</dt><dd>' +
                esc((admission.softwareFlowCompleted ? '已完成' : '未完成') + ' / ' +
                    (admission.trainingQualified ? '合格' : '不合格')) +
                '</dd><dt>本次完整组 / 路由完整组</dt><dd>' +
                esc(admission.actualGroups + ' / ' + admission.routeGroups) +
                '</dd><dt>完整重复</dt><dd>' +
                esc(admission.minRepeat + ' / ' + admission.requiredRepeat +
                    (admission.repeatQualified ? ' · 通过' : ' · 不足')) +
                '</dd><dt>有效位置 / 计划真值组</dt><dd>' +
                esc((plan.unique_positions_mm || []).join(', ') || '--') + ' / ' +
                esc(plan.truth_group_count ?? '--') + '</dd><dt>采集规则</dt><dd>' +
                esc(plan.capture_rule || '每个有效位置强制S0/S1/S2') + '</dd>';
        }
        const coverage = $('tof-stage-calibration-coverage');
        if (coverage) {
            const rows = result?.coverage || [];
            coverage.innerHTML = rows.length ? rows.map(row => {
                const points = Array.isArray(row.points) ? row.points : [];
                const anchor = row.anchor_point || points.find(item => Number(item.planned_mm) === Number((plan.stages || []).find(spec => spec.stage_id === row.stage_id)?.anchor_mm));
                const margin = row.margin_point || points[points.length - 1];
                const pointText = '锚点=' + (anchor?.history_mm ?? '--') + 'mm；余量=' + (margin?.history_mm ?? '--') + 'mm';
                return '<tr><td>' + esc(row.stage_id) + '</td><td>' + esc(row.coverage_status) +
                    '</td><td>' + esc((row.allowed_ld_range_vbr || []).join('..')) +
                    '</td><td>' + esc(pointText) + '</td><td>' + esc(row.advice || '') + '</td></tr>';
            }).join('') : '<tr><td colspan="5">计划已生成；等待历史H1回放或真实采集</td></tr>';
        }
        const detail = $('tof-stage-calibration-detail');
        if (detail) {
            detail.textContent = result?.success === false
                ? String(result.error || '请求失败')
                : JSON.stringify({
                    software_flow_completed: result?.software_flow_completed === true,
                    training_qualified: result?.training_qualified === true,
                    admission: result?.admission || {},
                    s2_front_peak: result?.s2_front_peak || 'NOT_RUN',
                    h1_gate_candidates: result?.h1_gate_candidates || [],
                    recursive_h1: result?.recursive_h1 || [],
                    common_c: result?.common_c || 'NOT_EXECUTED',
                    blockers: result?.blockers || [],
                }, null, 2);
        }
        renderStagePublicCExecution(result);
        renderStageTrainingWorkbench(result);
    }

    function renderStagePublicCExecution(result, failureText = '') {
        const common = result?.common_c || {};
        const summary = $('tof-stage-public-c-summary');
        const detail = $('tof-stage-public-c-detail');
        const pipeline = common.stage_consumption || {};
        const controller = common.controller_stage_consumption || {};
        const frames = Array.isArray(common.frames) ? common.frames : [];
        const paths = Array.isArray(common.recursive_replay) ? common.recursive_replay : [];
        const blocked = String(failureText || result?.error || '').trim();
        if (summary) {
            const span = summary.querySelector('span');
            const small = summary.querySelector('small');
            if (span) span.textContent = blocked
                ? 'PUBLIC_C_REGRESSION_BLOCKED'
                : String(common.status || 'NOT_EXECUTED');
            if (small) small.textContent = blocked || (
                'Pipeline消费 S0=' + Number(pipeline.S0 || 0) +
                ' / S1=' + Number(pipeline.S1 || 0) +
                ' / S2=' + Number(pipeline.S2 || 0) +
                '；Controller消费 S0=' + Number(controller.S0 || 0) +
                ' / S1=' + Number(controller.S1 || 0) +
                ' / S2=' + Number(controller.S2 || 0) +
                '；原生证明 ' + Number(common.native_proof_count || 0) +
                '/' + Number(common.frame_count || 0)
            );
        }
        if (detail) detail.textContent = blocked
            ? JSON.stringify({ status: 'PUBLIC_C_REGRESSION_BLOCKED', reason: blocked }, null, 2)
            : JSON.stringify({
                runtime_identity: common.runtime_identity || {},
                profile: {
                    source: common.authority_profile_source || 'UNKNOWN',
                    sha256: common.authority_profile_sha256 || null,
                },
                pipeline_stage_consumption: pipeline,
                controller_stage_consumption: controller,
                frame_count: common.frame_count || 0,
                native_proof_count: common.native_proof_count || 0,
                modules_by_frame: frames.map(frame => ({
                    stage_id: frame.stage_id, truth_group_id: frame.truth_group_id,
                    capture_id: frame.capture_id, height_adc: frame.height_adc,
                    freq_raw: frame.freq_raw, pipeline_status: frame.pipeline_status,
                    pipeline_reason: frame.pipeline_reason, modules: frame.modules || {},
                    native_pipeline_proof_sha256: frame.native_pipeline_proof_sha256,
                })),
                controller_paths: paths,
                trace_overflow: paths.map(path => ({
                    truth_group_id: path.truth_group_id,
                    overflowed: Boolean(path?.range_trace?.overflowed),
                })),
            }, null, 2);
    }

    function stageFeatureValue(point, metric) {
        const features = point?.features || {};
        if (metric === 'usable') return {
            value: point?.usable ? 1 : 0,
            text: point?.status === 'MISSING_HISTORY_POINT' ? '缺点' : (point?.usable ? '可用' : '不可用'),
        };
        if (metric === 'freq_raw') {
            const value = Number(firstValue(features.freq_raw, point?.freq_raw));
            return { value: Number.isFinite(value) ? value : null, text: Number.isFinite(value) ? String(value) : '缺freq' };
        }
        const height = Number(firstValue(features.height_adc, point?.height_adc));
        if (Number.isFinite(height)) return { value: height, text: String(height) };
        const margin = Number(features.signal_margin);
        return {
            value: Number.isFinite(margin) ? margin : null,
            text: Number.isFinite(margin) ? ('旧字段margin ' + margin) : '缺height_adc',
            fallback: Number.isFinite(margin),
        };
    }

    /* 覆盖图只把后端结构化特征映射成条形刻度，不在浏览器计算判波或训练门限。 */
    function renderStageCoverageGrid(result) {
        const root = $('tof-stage-coverage-grid');
        if (!root) return;
        const metric = $('tof-stage-coverage-metric')?.value || 'height_adc';
        const reports = Array.isArray(result?.coverage) ? result.coverage : [];
        const reportMap = new Map(reports.map(item => [String(item.stage_id || '').toUpperCase(), item]));
        root.querySelectorAll('[data-stage]').forEach(article => {
            const stageId = String(article.dataset.stage || '').toUpperCase();
            const report = reportMap.get(stageId);
            const header = article.querySelector('header span');
            const body = article.querySelector('.tof-coverage-placeholder');
            if (!report || !body) {
                if (header) header.textContent = '等待数据';
                if (body) body.textContent = '距离 × 结构化特征';
                return;
            }
            if (header) header.textContent = report.coverage_status || 'NOT_RUN';
            const points = Array.isArray(report.points) ? report.points : [];
            const values = points.map(point => ({ point, metric: stageFeatureValue(point, metric) }));
            const finite = values.map(item => item.metric.value).filter(Number.isFinite);
            const maximum = finite.length ? Math.max(...finite) : 0;
            const usesFallback = values.some(item => item.metric.fallback);
            body.innerHTML = (usesFallback && metric === 'height_adc'
                ? '<div class="tof-coverage-note">覆盖旧表缺公共C height_adc，仅作旧字段对比；三条正式诊断候选只取common_c波形结果。</div>' : '') +
                (values.length ? values.map(({ point, metric: value }) => {
                    const width = Number.isFinite(value.value) && maximum > 0
                        ? Math.max(4, Math.round(value.value * 100 / maximum)) : 0;
                    const stateClass = point?.status === 'MISSING_HISTORY_POINT'
                        ? 'is-missing' : (point?.usable ? 'is-usable' : 'is-rejected');
                    return '<div class="tof-coverage-point ' + stateClass + '"><span>' +
                        esc(point?.planned_mm ?? '--') + ' mm</span><i><b style="width:' + width +
                        '%"></b></i><em>' + esc(value.text) + '</em></div>';
                }).join('') : '<div class="tof-coverage-note">没有结构化覆盖点</div>');
        });
    }

    function renderStagePolicyResult(result) {
        const boundaries = Array.isArray(result?.stage_gate_boundaries) ? result.stage_gate_boundaries : [];
        const admission = stageAdmissionView(result);
        const labels = {
            S0_ACCEPT_TO_S1: 'S0接受 / 转S1临界',
            S0_DIRECT_TO_S2: 'S0直跳S2临界',
            S1_ACCEPT_TO_S2: 'S1接受 / 转S2临界',
        };
        const currentByBoundary = Object.fromEntries(
            (state.publicStagePolicySource?.gates || []).map(item => [item.boundary, item])
        );
        const sourceBoundary = {
            S0_ACCEPT_TO_S1: 'S0_TO_S1',
            S0_DIRECT_TO_S2: 'S0_TO_S2',
            S1_ACCEPT_TO_S2: 'S1_TO_S2',
        };
        const policyRows = boundaries.map(item => {
            const support = [
                item?.planned_mm == null ? null : ('计划' + item.planned_mm + 'mm'),
                item?.history_mm == null ? null : ('数据' + item.history_mm + 'mm'),
                item?.support_sample_count == null ? null :
                    (item.support_sample_count + '个公共C重复'),
            ].filter(Boolean).join(' / ') || '--';
            const current = currentByBoundary[sourceBoundary[item?.boundary_id]];
            const currentText = current
                ? ('height ' + current.height_gate_adc + ' / freq ' + current.freq_gate_raw)
                : '未建立公共参数源';
            const candidateText = 'height ' + String(item?.height_gate_adc ?? '--') +
                ' / freq ' + String(item?.freq_gate_raw ?? '--');
            return '<tr><td>' + esc(labels[item?.boundary_id] || item?.boundary_id || '--') +
                '</td><td>' + esc(currentText) + '</td><td>' + esc(candidateText) +
                '</td><td>' + esc(support) + '</td><td>' +
                esc(item?.status || 'NOT_READY') + '</td></tr>';
        });
        const body = $('tof-stage-policy-body');
        if (body) body.innerHTML = policyRows.length
            ? policyRows.join('') : '<tr><td colspan="5">尚未形成三条边界</td></tr>';
        const front = result?.s2_front_peak || {};
        const maskRaw = front.static_mask_end_exclusive;
        const maskEnd = Number(maskRaw);
        const maskReady = maskRaw != null && Number.isInteger(maskEnd) && maskEnd >= 0;
        const maskText = maskReady
            ? (maskEnd > 0 ? '忽略 bin 0～' + (maskEnd - 1) + '；从 bin ' + maskEnd + ' 开始搜索'
                : '不屏蔽前部bin；从 bin 0 开始搜索')
            : '未形成候选：' + String(front.reason || front.status || '缺少有效S2远端波形');
        const paramRows = boundaries.map(item => '<tr><td>' +
            esc(labels[item?.boundary_id] || item?.boundary_id || '--') + '</td><td>' +
            esc(item?.height_gate_adc ?? '--') + '</td><td>' + esc(item?.freq_boundary_raw ?? '--') +
            '</td><td>' + esc(item?.freq_gate_raw ?? '--') + '</td></tr>');
        paramRows.push('<tr><td>S2前部杂散屏蔽</td><td colspan="3">' + esc(maskText) +
            ' · ' + esc(front.status || 'NOT_RUN') + '</td></tr>');
        if ($('tof-stage-param-body')) $('tof-stage-param-body').innerHTML = paramRows.length
            ? paramRows.join('') : '<tr><td colspan="4">尚未回放</td></tr>';

        const recursive = Array.isArray(result?.recursive_h1) ? result.recursive_h1 : [];
        const pathCounts = recursive.reduce((counts, item) => {
            const key = String(item?.would_path || 'UNKNOWN');
            counts[key] = (counts[key] || 0) + 1;
            return counts;
        }, {});
        if ($('tof-stage-replay-summary')) {
            const replaySummary = result?.recursive_replay_summary || {};
            $('tof-stage-replay-summary').innerHTML = recursive.length
                ? '<strong>' + recursive.length + ' 个完整三段组已递归回放</strong><span>' +
                    esc(Object.entries(pathCounts).map(([key, count]) => key + ' × ' + count).join('；')) +
                    '</span><small>首动作匹配 ' + esc(replaySummary.first_action_match_count ?? '--') +
                    '/' + esc(replaySummary.sample_count ?? recursive.length) + '（' +
                    esc(replaySummary.first_action_match_rate ?? '--') + '%） · ' +
                    esc(result?.common_c?.status || 'NOT_EXECUTED') + ' · ' +
                    esc(result?.common_c?.reason || '等待完整公共C输入') + '</small>'
                : 'NOT_RUN / 等待后端递归路径';
        }
        if ($('tof-stage-boundary-view')) {
            $('tof-stage-boundary-view').innerHTML = boundaries.length
                ? '<div class="tof-boundary-chip-row">' + boundaries.map(item =>
                    '<span><b>' + esc(labels[item?.boundary_id] || item?.boundary_id) + '</b>' +
                    '<small>height ' + esc(item?.height_gate_adc ?? '--') + ' · freq ' +
                    esc(item?.freq_boundary_raw ?? '--') + ' → ' + esc(item?.freq_gate_raw ?? '--') +
                    '</small></span>').join('') + '</div>'
                : '<span>等待三段数据</span><small>距离和反射率只用于离线标签，在线输入为幅值与频率。</small>';
        }
        const fieldCandidateCount = boundaries.filter(item =>
            String(item?.status || '').includes('CANDIDATE')).length;
        const candidateProfileReady = state.validatedProfile?.source ===
            'STAGE_REGRESSION_CANDIDATE';
        const candidateReady = admission.trainingQualified && boundaries.length === 3 &&
            boundaries.every(item => item?.training_ready === true);
        if ($('tof-stage-sync-status')) $('tof-stage-sync-status').textContent = candidateReady
            ? '三条门限已进入候选Profile；可生成Provider、预览Diff，人工确认后同步到Git固件副本。'
            : fieldCandidateCount === 3
                ? (candidateProfileReady
                    ? 'H1诊断候选已绑定；允许生成和同步Git候选Provider，但不可发布、烧录或写Flash。'
                    : '三条H1诊断候选已形成，正在等待候选Profile身份绑定。')
                : '三条字段候选尚未齐全，禁止生成或同步候选。';
        renderPublicStagePolicyGate();
    }

    async function refreshPublicStagePolicySource() {
        const target = Number(state.validatedProfile?.profileSummary?.product_mode) === 2
            ? 'j58' : 'i2';
        const response = await API.tofPlatform.readPublicStagePolicySource(target);
        state.publicStagePolicySource = response?.success ? response : null;
        const derived = $('tof-stage-derived-status');
        if (derived) {
            const i2 = response?.derivatives?.i2 || {};
            const j58 = response?.derivatives?.j58 || {};
            const span = derived.querySelector('span');
            const small = derived.querySelector('small');
            if (span) span.textContent = response?.success
                ? ('i2：' + String(i2.status || 'NOT_READY') +
                    '；J58：' + String(j58.status || 'NOT_READY'))
                : '公共参数源读取失败';
            if (small) small.textContent = response?.success
                ? ('权威SHA ' + String(response?.profile?.content_sha256 || '--') +
                    '；i2=' + (i2.frequency_axis || '--') +
                    '，J58=' + (j58.frequency_axis || '--') +
                    '；J58完整Provider=' + (j58.complete_provider_ready ? 'READY' : '等待调压基础Profile'))
                : String(response?.error || '无法读取派生状态');
        }
        if (state.stageLatestResult) renderStagePolicyResult(state.stageLatestResult);
        renderPublicStagePolicyGate();
        return response;
    }

    function renderPublicStagePolicyGate() {
        const button = $('tof-stage-commit-public-policy');
        const reviewer = $('tof-stage-public-reviewer')?.value.trim() || '';
        const approved = $('tof-stage-public-approved')?.checked === true;
        const candidateReady = state.validatedProfile?.source ===
            'STAGE_REGRESSION_CANDIDATE';
        if (button) button.disabled = state.publicStagePolicyBusy ||
            !candidateReady || !reviewer || !approved;
    }

    async function commitPublicStagePolicySource() {
        if (state.publicStagePolicyBusy ||
                state.validatedProfile?.source !== 'STAGE_REGRESSION_CANDIDATE') return;
        const reviewer = $('tof-stage-public-reviewer')?.value.trim() || '';
        const approved = $('tof-stage-public-approved')?.checked === true;
        if (!reviewer || !approved) return;
        const status = $('tof-stage-sync-status');
        state.publicStagePolicyBusy = true;
        renderPublicStagePolicyGate();
        if (status) status.textContent =
            '正在用冻结候选回归271训练集和272独立验证集；通过后才更新公共参数源...';
        try {
            const profile = state.validatedProfile;
            const stageRequest = stageCalibrationRequest();
            delete stageRequest.profile_snapshot_json;
            delete stageRequest.expected_profile_sha256;
            delete stageRequest.expected_profile_crc32;
            delete stageRequest.expected_profile_version;
            delete stageRequest.profile_identity;
            const response = await API.tofPlatform.commitPublicStagePolicySource({
                schema_version: 1,
                target: Number(profile.profileSummary?.product_mode) === 2 ? 'j58' : 'i2',
                candidate_profile_snapshot_json: profile.snapshotJson,
                expected_profile_sha256: profile.expectedProfileSha256,
                expected_profile_crc32: profile.expectedProfileCrc32,
                expected_profile_version: profile.expectedProfileVersion,
                training_session_id: 271, validation_session_id: 272,
                stage_request: stageRequest,
                review: { reviewer, confirmation: PUBLIC_STAGE_POLICY_UPDATE_CONFIRMATION },
            });
            if (!response?.success) throw new Error(response?.error || '公共参数源更新失败');
            if (status) status.textContent =
                '公共C参数源已更新；271/272动作回归均为0不匹配。未编译、未烧录、未写Flash。';
            const checkbox = $('tof-stage-public-approved');
            if (checkbox) checkbox.checked = false;
            await refreshPublicStagePolicySource();
            appendStageRunLog('审核更新公共C参数成功：' +
                response.current_gates.map(item => item.boundary + '=' +
                    item.height_gate_adc + '/' + item.freq_gate_raw).join('；'), 'good');
        } catch (error) {
            if (status) status.textContent = 'PUBLIC_PROFILE_UPDATE_BLOCKED / ' +
                (error?.message || String(error));
            appendStageRunLog(status?.textContent || '公共参数源更新失败', 'bad');
        } finally {
            state.publicStagePolicyBusy = false;
            renderPublicStagePolicyGate();
        }
    }

    /* 回归服务已经生成并复验候选快照；这里只绑定身份，不在浏览器重算门限。 */
    function bindStageCandidateProfile(result) {
        const common = result?.common_c || {};
        const snapshot = common.candidate_profile_snapshot;
        const profile = common.candidate_profile;
        const identity = snapshot?.identity;
        if (!snapshot?.canonical_json || !profile || !identity?.content_sha256) return false;
        const sameCandidate = state.validatedProfile?.source === 'STAGE_REGRESSION_CANDIDATE' &&
            state.validatedProfile.expectedProfileSha256 === identity.content_sha256;
        state.validatedProfile = {
            snapshotJson: snapshot.canonical_json,
            expectedProfileSha256: identity.content_sha256,
            expectedProfileCrc32: identity.content_crc32,
            expectedProfileVersion: identity.profile_version,
            parsedSnapshot: (() => {
                try { return JSON.parse(snapshot.canonical_json); } catch (error) { return null; }
            })(),
            profileSummary: profile, source: 'STAGE_REGRESSION_CANDIDATE',
        };
        const firmwareTarget = $('tof-firmware-profile-target');
        const productMode = Number(profile.product_mode);
        if (firmwareTarget && (productMode === 1 || productMode === 2)) {
            firmwareTarget.value = productMode === 1 ? 'i2' : 'j58';
        }
        if (!sameCandidate) {
            renderFirmwareProfileExport(null);
            invalidateFirmwareProfileInstall(
                'WAIT_CANDIDATE / 新分段候选已绑定，请审核并生成Provider');
            const reviewApproved = $('tof-firmware-profile-review-approved');
            if (reviewApproved) reviewApproved.checked = false;
        }
        renderFirmwareProfileReviewGate();
        return true;
    }

    function renderStageCandidateActions() {
        const candidate = $('tof-stage-generate-candidate');
        const preview = $('tof-stage-preview-diff');
        const install = $('tof-stage-sync-candidate');
        const candidateReady = state.validatedProfile?.source ===
            'STAGE_REGRESSION_CANDIDATE';
        const planReady = Boolean(state.firmwareProfileExport?.success &&
            firmwareProfileInstallPlanHash(state.firmwareProfileInstallPlan));
        const operator = $('tof-firmware-profile-install-operator')?.value.trim() || '';
        const approved = $('tof-firmware-profile-install-approved')?.checked === true;
        if (candidate) candidate.disabled = !candidateReady || state.firmwareProfileExportBusy;
        if (preview) preview.disabled = !state.firmwareProfileExport?.success ||
            state.firmwareProfileInstallBusy;
        if (install) install.disabled = !planReady || !operator || !approved ||
            state.firmwareProfileInstallBusy;
    }

    async function buildStageCandidateProvider() {
        const status = $('tof-stage-sync-status');
        if (status) status.textContent =
            '候选身份已绑定；生成前请填写审核人并勾选下方固定审核确认。';
        await buildFirmwareProfileExport();
        if (status) status.textContent = state.firmwareProfileExport?.success
            ? '候选Provider已生成；下一步只读预览Diff。'
            : ($('tof-firmware-profile-export-status')?.textContent || '候选Provider生成失败。');
        renderStageCandidateActions();
    }

    async function previewStageCandidateDiff() {
        await preflightFirmwareProfileInstall();
        const status = $('tof-stage-sync-status');
        if (status) status.textContent = firmwareProfileInstallPlanHash(
            state.firmwareProfileInstallPlan)
            ? 'Diff预检通过；填写安装操作者并勾选授权后可人工同步Git副本。'
            : ($('tof-firmware-profile-install-status')?.textContent || 'Diff预检失败。');
        renderStageCandidateActions();
    }

    async function syncStageCandidateProvider() {
        await installFirmwareProfilePackage();
        const status = $('tof-stage-sync-status');
        if (status) status.textContent = state.firmwareProfileInstallResult?.success
            ? 'Provider已同步到Git固件副本；未编译、未烧录、未写Flash。'
            : ($('tof-firmware-profile-install-status')?.textContent || 'Provider同步失败。');
        renderStageCandidateActions();
    }

    /* 当前Tab只编排既有能力；浏览器不重新计算固件算法。 */
    function renderStageTrainingWorkbench(result) {
        state.stageLatestResult = result || null;
        const history = result?.history || {};
        const positions = Array.isArray(history.complete_pair_positions) ? history.complete_pair_positions : [];
        const boundaries = Array.isArray(result?.stage_gate_boundaries) ? result.stage_gate_boundaries : [];
        const front = result?.s2_front_peak || {};
        const admission = stageAdmissionView(result);
        if ($('tof-metric-groups')) {
            $('tof-metric-groups').textContent = admission.actualGroups + ' / ' +
                admission.routeGroups + ' · 重复 ' + admission.minRepeat + '/' + admission.requiredRepeat;
            $('tof-metric-groups').title = '本次诊断实际完整组 / 左侧会话路由完整组；最小完整重复 / 计划重复';
        }
        const maskRaw = front.static_mask_end_exclusive;
        const maskEnd = Number(maskRaw);
        const maskReady = maskRaw != null && Number.isInteger(maskEnd) && maskEnd >= 0;
        const maskText = maskReady
            ? (maskEnd > 0 ? '忽略 0～' + (maskEnd - 1) + '，从 ' + maskEnd + ' 搜索'
                : '不忽略，从0搜索')
            : '未形成：' + String(front.status || 'NOT_RUN');
        if ($('tof-metric-s2-mask')) {
            $('tof-metric-s2-mask').textContent = maskText;
            $('tof-metric-s2-mask').title = String(front.reason || '');
        }
        if ($('tof-stage-s2-mask-result')) {
            $('tof-stage-s2-mask-result').innerHTML = maskReady
                ? '<strong>S2搜索屏蔽候选：</strong><span>' + esc(maskText) + '</span><small>' +
                    esc(front.status || 'H1_CANDIDATE_ONLY') + ' · 稳定点 ' +
                    esc((front.stable_front_indices || []).join(', ') || '--') + '；' +
                    esc(front.reason || '') + '</small>'
                : '<strong>S2搜索屏蔽未形成：</strong><span>' + esc(front.status || 'NOT_RUN') +
                    '</span><small>' + esc(front.reason || '缺少有效S2远端完整波形') + '</small>';
        }
        if ($('tof-metric-gates')) {
            const fieldCount = boundaries.filter(item =>
                String(item?.status || '').includes('CANDIDATE')).length;
            const readyCount = boundaries.filter(item => item?.training_ready === true).length;
            $('tof-metric-gates').textContent = fieldCount + ' 字段 / ' + readyCount + ' 可训练';
        }
        if ($('tof-metric-evidence')) $('tof-metric-evidence').textContent =
            (result?.evidence_level || 'PLAN_ONLY') +
            (admission.trainingQualified ? ' / QUALIFIED' : ' / TRAINING_BLOCKED');
        if ($('tof-data-tree-summary')) {
            $('tof-data-tree-summary').innerHTML = positions.length
                ? positions.map(mm => '<div><strong>' + esc(mm) + ' mm</strong><span>S0 ✓ &nbsp; S1 ✓ &nbsp; S2 ✓</span></div>').join('')
                : '等待回放后展开：距离 → 重复号 → S0/S1/S2';
        }
        renderStageCoverageGrid(result);
        renderStagePolicyResult(result);
    }

    function setStageProgress(step, text, skippedIndexes = []) {
        const items = Array.from(document.querySelectorAll('.tof-stage-progress li'));
        items.forEach((item, index) => {
            item.classList.toggle('is-current', index === step);
            item.classList.toggle('is-skipped', skippedIndexes.includes(index) && index < step);
            item.classList.toggle('is-done', index < step && !skippedIndexes.includes(index));
        });
        if ($('tof-stage-progress-copy')) $('tof-stage-progress-copy').textContent = text;
    }

    function stageToast(message, type = 'info', duration = 3000) {
        const text = String(message || '').trim();
        if (!text) return;
        if (window.Utils && typeof Utils.toast === 'function') {
            Utils.toast(text, type, duration);
        }
    }

    function stageToastType(tone) {
        if (tone === 'good') return 'success';
        if (tone === 'bad') return 'warning';
        return 'info';
    }

    function stageBlock(message, tone = 'bad') {
        const text = String(message || '流程阻塞');
        const flowState = stageFlowController()?.snapshot?.() || {};
        const skipped = state.stageExecutionMode === 'simulation' ? [] :
            (state.stageDataSource === 'history' || state.stageDataSource === 'validation' ? [1, 2] : []);
        setStageCalibrationStatus('FLOW_BLOCKED / ' + text, tone);
        setStageProgress(stageFlowStepIndex(flowState.currentStep), text, skipped);
        appendStageRunLog(text, tone);
        stageToast(text, stageToastType(tone), 4500);
    }

    function stageFlowGuideFor(source = state.stageDataSource, mode = state.stageExecutionMode) {
        if (mode === 'simulation') return STAGE_FLOW_GUIDE.simulation;
        if (source === 'live') return STAGE_FLOW_GUIDE.live[mode === 'manual' ? 'manual' : 'auto'];
        return STAGE_FLOW_GUIDE[source] || STAGE_FLOW_GUIDE.history;
    }

    function stageNextHint(flowState, status, active, guide) {
        if (status === 'WAIT_MANUAL') return flowState.currentStepLabel || '等待人工完成外部步骤后继续。';
        if (status === 'BLOCKED') return '流程阻塞：' + (flowState.lastError || '查看流程记录中的失败原因。');
        if (status === 'COMPLETED') return flowState.currentStepLabel || '本阶段已完成；到闭环记录查看最佳轮。';
        if (status === 'STOPPED') return '已停止：如需重跑，确认设备和会话状态后重新开始。';
        if (active) return flowState.currentStepLabel || '自动闭环正在执行。';
        if (state.stageExecutionMode === 'simulation') return guide.idle;
        if (!state.selectedSessionId) return guide.idle;
        return state.stageDataSource === 'live'
            ? '下一步：确认实时活动会话和初始参数，再启动联动流程。'
            : '下一步：点击一键历史回放，自动跑完计划、覆盖、门限、回放和记录。';
    }

    function renderStageFlowGuide(flowState, status, active) {
        const guide = stageFlowGuideFor(state.stageDataSource, state.stageExecutionMode);
        if ($('tof-stage-start-hint')) $('tof-stage-start-hint').textContent = guide.start;
        if ($('tof-stage-auto-hint')) $('tof-stage-auto-hint').textContent = guide.auto;
        if ($('tof-stage-next-hint')) $('tof-stage-next-hint').textContent = stageNextHint(flowState, status, active, guide);
    }

    function appendStageRunLog(text, tone = '') {
        const now = new Date().toLocaleTimeString('zh-CN', { hour12: false });
        state.stageRunLog.push({ time: now, text: String(text || ''), tone });
        if (state.stageRunLog.length > 120) state.stageRunLog = state.stageRunLog.slice(-120);
        const root = $('tof-stage-run-log');
        if (root) {
            root.innerHTML = state.stageRunLog.map(item => '<li class="' + esc(item.tone) +
                '"><time>' + esc(item.time) + '</time><span>' + esc(item.text) + '</span></li>').join('');
        }
        if ($('tof-stage-current-action')) $('tof-stage-current-action').textContent = String(text || '--');
    }

    function stageFlowController() {
        return window.TofStageFlowController || null;
    }

    function stageFlowStepIndex(stepId) {
        const index = STAGE_FLOW_STEPS.findIndex(([id]) => id === stepId);
        return index < 0 ? 0 : index;
    }

    function stageResultMetrics(result, route = state.stageLatestRoute) {
        const coverage = Array.isArray(result?.coverage) ? result.coverage : [];
        const points = coverage.flatMap(item => Array.isArray(item?.points) ? item.points : []);
        const present = points.filter(item => item?.status !== 'MISSING_HISTORY_POINT');
        const usable = present.filter(item => item?.usable === true).length;
        const boundaries = Array.isArray(result?.stage_gate_boundaries) ? result.stage_gate_boundaries : [];
        const admission = stageAdmissionView(result, route);
        return {
            completeGroups: admission.actualGroups,
            routeCompleteGroups: admission.routeGroups,
            usablePoints: usable,
            totalPoints: present.length,
            coverageRate: present.length ? usable / present.length : null,
            boundaryCount: boundaries.filter(item => String(item?.status || '').includes('CANDIDATE')).length,
            trainingBoundaryCount: boundaries.filter(item => item?.training_ready === true).length,
            trainingQualified: admission.trainingQualified,
            softwareFlowCompleted: admission.softwareFlowCompleted,
            requiredRepeat: admission.requiredRepeat,
            minRepeat: admission.minRepeat,
        };
    }

    function stageRoundScore(metrics) {
        if (!metrics?.trainingQualified || metrics.coverageRate == null) return null;
        return metrics.coverageRate * 1000000 + metrics.boundaryCount * 1000 +
            Math.min(999, metrics.completeGroups || 0);
    }

    function stageRoundContextKey(request = null) {
        let value = request;
        try { value = value || stageCalibrationRequest(); } catch (error) { value = null; }
        if (!value) return null;
        const flow = stageFlowController()?.snapshot?.() || {};
        const contextSession = state.stageDataSource === 'live'
            ? (flow.jobId || 'LIVE_PENDING') : state.selectedSessionId;
        if (!contextSession) return null;
        return JSON.stringify({
            source: state.stageDataSource,
            sessionId: contextSession,
            profileSha256: state.validatedProfile?.expectedProfileSha256 || null,
            opticalBlindEndMm: value.optical_blind_end_mm,
            pointGeneration: value.point_generation,
            reflectances: value.reflectances,
            repeatCount: value.repeat_count,
            captureMode: value.capture_mode || 's0s1s2',
            stages: ['s0', 's1', 's2'].map(key => ({
                stage: key,
                anchorMm: value.stages?.[key]?.anchor_mm,
                redundancyMm: value.stages?.[key]?.redundancy_mm,
                pointsMm: value.stages?.[key]?.points_mm,
                baseLdVbr: value.stages?.[key]?.base_ld_vbr,
                apdVbr: value.stages?.[key]?.apd_vbr,
            })),
        });
    }

    function stageRoundDisplayContextKey() {
        return state.stageRoundViewContextKey || stageRoundContextKey();
    }

    function stageRoundsForContext(contextKey = stageRoundDisplayContextKey()) {
        if (!contextKey && state.stageExecutionMode === 'simulation') {
            return state.stageRoundHistory.filter(item => String(item?.contextKey || '').includes('"source":"simulation"'))
                .sort((a, b) => Number(a.roundIndex) - Number(b.roundIndex));
        }
        if (!contextKey) return [];
        return state.stageRoundHistory.filter(item => item?.contextKey === contextKey)
            .sort((a, b) => Number(a.roundIndex) - Number(b.roundIndex));
    }

    function selectStageBestRound(contextKey = stageRoundDisplayContextKey()) {
        const scored = stageRoundsForContext(contextKey).map(item => ({
            item, score: stageRoundScore(item?.metrics),
        })).filter(item => item.score != null).sort((a, b) => b.score - a.score);
        state.stageBestRound = scored[0]?.item?.roundIndex || null;
        return state.stageBestRound;
    }

    function persistStageRounds() {
        try {
            localStorage.setItem('tof_stage_round_history_v1', JSON.stringify({
                rounds: state.stageRoundHistory.slice(-50),
            }));
        } catch (error) {}
    }

    function restoreStageRounds() {
        try {
            const value = JSON.parse(localStorage.getItem('tof_stage_round_history_v1') || 'null');
            state.stageRoundHistory = Array.isArray(value?.rounds) ? value.rounds.slice(-50) : [];
            /* 旧版本会把0%覆盖的H1诊断轮选为最佳；升级后只从明确合格轮重算。 */
            selectStageBestRound();
        } catch (error) {
            state.stageRoundHistory = [];
            state.stageBestRound = null;
        }
    }

    function renderStageRoundHistory() {
        const contextKey = stageRoundDisplayContextKey();
        const rows = stageRoundsForContext(contextKey);
        selectStageBestRound(contextKey);
        const body = $('tof-closure-round-body');
        if (body) body.innerHTML = rows.length ? rows.map(item => {
            const isBest = item.roundIndex === state.stageBestRound &&
                item?.metrics?.trainingQualified === true;
            return '<tr class="' + (isBest ? 'is-best' : '') + '"><td>' +
            esc(item.roundIndex) + (isBest ? ' · 合格最佳' : ' · 诊断') +
            '</td><td>' + esc(item.sessionLabel) + '</td><td>' + esc(item.ldText) +
            '</td><td>' + esc((item.metrics?.completeGroups ?? 0) + ' / ' +
                (item.metrics?.routeCompleteGroups ?? '--')) + '</td><td>' +
            esc(item.coverageText) + '</td><td>' + esc(item.thresholdText) + '</td><td>' +
            esc(item.improvementText) + '</td><td>' + esc(item.decision) + '</td></tr>';
        }).join('')
            : '<tr><td colspan="8">尚无闭环轮次</td></tr>';
        const latest = rows[rows.length - 1];
        if ($('tof-closure-current-round')) $('tof-closure-current-round').textContent = latest
            ? latest.roundIndex + ' / 5' : '0 / 5';
        if ($('tof-closure-best-round')) $('tof-closure-best-round').textContent =
            state.stageBestRound || '无合格轮';
        if ($('tof-closure-improvement')) $('tof-closure-improvement').textContent = latest?.improvementText || '--';
        if ($('tof-closure-trend')) $('tof-closure-trend').textContent = rows.length < 2
            ? '当前只有基线轮；两轮及以上才比较同口径覆盖率，不虚构改善值。'
            : rows.map(item => 'R' + item.roundIndex + ' ' + item.coverageText).join(' → ');
    }

    function stageExecutionLabel() {
        if (state.stageExecutionMode === 'simulation') return '仿真演练';
        if (state.stageExecutionMode === 'manual') return '手动单步';
        return '自动实机';
    }

    function stageDataModeLabel(flowState = {}) {
        if (state.stageExecutionMode === 'simulation') return '仿真演练 / 不写设备';
        const source = flowState.dataSource || state.stageDataSource;
        if (source === 'live') return '实时新采 / 原滑台新建并回绑会话';
        if (source === 'validation') return '历史验证 / 独立验证集';
        return '历史训练 / 完整三段组';
    }

    function recordStageRound(result, decision, requestOverride = null, expectedJobId = null) {
        const request = requestOverride || stageCalibrationRequest();
        const metrics = stageResultMetrics(result);
        const contextKey = stageRoundContextKey(request);
        const contextRounds = stageRoundsForContext(contextKey);
        const previous = contextRounds[contextRounds.length - 1];
        let improvementText = '基线 / 无比较';
        if (previous?.contextKey === contextKey && previous?.metrics?.coverageRate != null &&
                metrics.coverageRate != null) {
            const delta = (metrics.coverageRate - previous.metrics.coverageRate) * 100;
            improvementText = (delta > 0 ? '+' : '') + delta.toFixed(1) + ' 个百分点';
        }
        const boundaries = Array.isArray(result?.stage_gate_boundaries) ? result.stage_gate_boundaries : [];
        const roundIndex = Math.max(1, Number(stageFlowController()?.snapshot()?.roundIndex) ||
            state.stageRoundHistory.length + 1);
        const record = {
            roundIndex,
            sessionId: state.selectedSessionId,
            sessionLabel: state.selectedSession ? sessionLabelOf(state.selectedSession) : ('#' + state.selectedSessionId),
            ldText: ['s0', 's1', 's2'].map(key => key.toUpperCase() + ' LD ' +
                request.stages[key].candidate_ld_vbr + ' / APD ' +
                request.stages[key].apd_vbr).join('；'),
            metrics,
            coverageText: metrics.totalPoints
                ? (metrics.usablePoints + '/' + metrics.totalPoints + ' · ' +
                    (metrics.coverageRate * 100).toFixed(1) + '%') : '无同口径覆盖点',
            thresholdText: metrics.boundaryCount + '字段 / ' + metrics.trainingBoundaryCount +
                '可训练 · ' + boundaries.map(item =>
                (item?.height_gate_adc ?? '--') + '/' + (item?.freq_gate_raw ?? '--')).join('，'),
            improvementText,
            decision: decision || '等待决策',
            evidenceLevel: result?.evidence_level || 'NOT_RUN',
            contextKey,
            createdAt: new Date().toISOString(),
        };
        /*
         * 历史回归结束后，顶部入口仍恢复为“实时新采”。这里单独冻结结果查看上下文，
         * 保证覆盖、门限和闭环记录三个子页继续显示同一会话，而不被实时入口清空。
         */
        state.stageRoundViewContextKey = contextKey;
        const existing = state.stageRoundHistory.findIndex(item =>
            item.contextKey === contextKey && item.roundIndex === roundIndex);
        if (existing >= 0) state.stageRoundHistory.splice(existing, 1, record);
        else state.stageRoundHistory.push(record);
        const otherContexts = state.stageRoundHistory.filter(item => item.contextKey !== contextKey);
        const currentContext = state.stageRoundHistory.filter(item => item.contextKey === contextKey)
            .sort((a, b) => Number(a.roundIndex) - Number(b.roundIndex)).slice(-5);
        state.stageRoundHistory = [...otherContexts, ...currentContext].slice(-50);
        selectStageBestRound(contextKey);
        /*
         * 左侧历史回归是独立只读动作，不属于正在运行的设备闭环。若旧闭环已经
         * COMPLETED/BLOCKED，禁止再调用 setRound，否则会把成功回归追加成假失败。
         */
        const flowState = stageFlowController()?.snapshot?.() || {};
        if (STAGE_ACTIVE_STATUSES.has(String(flowState.status || ''))) {
            stageFlowController()?.setRound(roundIndex, state.stageBestRound, expectedJobId);
        }
        persistStageRounds();
        renderStageRoundHistory();
        return record;
    }

    function renderStageFlowState(flowState = stageFlowController()?.snapshot() || {}) {
        const status = String(flowState.status || 'IDLE');
        const active = STAGE_ACTIVE_STATUSES.has(status);
        const stepIndex = status === 'COMPLETED' ? STAGE_FLOW_STEPS.length :
            stageFlowStepIndex(flowState.currentStep);
        const admission = stageAdmissionView(state.stageLatestResult);
        /* 仿真完成只表示后端矩阵状态机/页面链已走通，绝不能借用历史训练状态。 */
        const diagnosticCaptureCompleted = status === 'COMPLETED' &&
            String(flowState.currentStepLabel || '').startsWith('DIAGNOSTIC_CAPTURE_COMPLETED');
        const displayStatus = diagnosticCaptureCompleted
            ? 'DIAGNOSTIC_CAPTURE_COMPLETED'
            : status === 'COMPLETED' && state.stageExecutionMode === 'simulation'
            ? (state.stageLastSimulation?.source === 'BACKEND_API'
                ? 'SIM_BACKEND_DONE / SYNTHETIC_ONLY'
                : 'SIM_LOCAL_DONE / UI_ONLY')
            : status === 'COMPLETED' && state.stageLatestResult
                ? (admission.trainingQualified
                    ? 'FLOW_COMPLETED / TRAINING_QUALIFIED'
                    : 'DIAGNOSTIC_DONE / TRAINING_BLOCKED')
                : status;
        if ($('tof-stage-flow-status')) $('tof-stage-flow-status').textContent = displayStatus;
        if ($('tof-stage-round')) $('tof-stage-round').textContent =
            (Number(flowState.roundIndex) || 0) + ' / ' + (Number(flowState.maxRounds) || 5);
        if ($('tof-stage-current-best')) $('tof-stage-current-best').textContent =
            (Number(flowState.roundIndex) || '--') + ' / ' +
            (state.stageBestRound || '无合格轮');
        if ($('tof-stage-current-session')) $('tof-stage-current-session').textContent =
            state.stageExecutionMode === 'simulation' ? 'SIM / 无需会话' :
                (state.selectedSession ? sessionLabelOf(state.selectedSession) : (flowState.sessionId ? '#' + flowState.sessionId : '--'));
        if ($('tof-stage-current-action')) $('tof-stage-current-action').textContent =
            flowState.currentStepLabel || '等待执行';
        if ($('tof-closure-state')) $('tof-closure-state').textContent = displayStatus;
        const source = $('tof-stage-exec-source');
        if (source && source.value !== (flowState.dataSource || state.stageDataSource)) {
            source.value = flowState.dataSource || state.stageDataSource;
        }
        if (source) source.disabled = active;
        if ($('tof-stage-data-mode')) $('tof-stage-data-mode').textContent = stageDataModeLabel(flowState);
        const mode = $('tof-stage-exec-mode');
        if (mode && mode.value !== (flowState.executionMode || state.stageExecutionMode)) {
            mode.value = flowState.executionMode || state.stageExecutionMode;
        }
        if (mode) mode.disabled = active;
        document.querySelectorAll('#tof-stage-config-fields input, #tof-stage-config-fields select, #tof-session-list [data-tof-session-id]')
            .forEach(control => { control.disabled = active; });
        const pause = $('tof-stage-pause');
        if (pause) {
            pause.disabled = !['RUNNING', 'PAUSE_PENDING', 'PAUSED'].includes(status);
            pause.textContent = ['PAUSE_PENDING', 'PAUSED'].includes(status) ? '继续' : '暂停';
        }
        if ($('tof-stage-stop')) $('tof-stage-stop').disabled = !active;
        const run = $('tof-stage-one-click');
        if (run) {
            run.disabled = state.stageOneClickBusy || (active && status !== 'WAIT_MANUAL');
            run.textContent = status === 'WAIT_MANUAL' ? '继续手动流程' :
                state.stageExecutionMode === 'simulation' ? '开始仿真演练' :
                    state.stageExecutionMode === 'manual' ? '开始手动流程' : '一键自动执行';
        }
        const skippedSteps = state.stageExecutionMode === 'simulation' ? [] :
            (state.stageDataSource === 'history' || state.stageDataSource === 'validation' ? [1, 2] : []);
        setStageProgress(stepIndex, flowState.currentStepLabel ||
            (state.stageExecutionMode === 'simulation'
                ? '仿真模式：模拟电压与滑台矩阵，只验证交互闭环'
                : (state.stageDataSource === 'history'
                    ? '历史模式：电压标定与滑台采集均为 SKIP'
                    : '等待开始分段策略闭环')), skippedSteps);
        renderStageFlowGuide(flowState, status, active);
        const metrics = stageResultMetrics(state.stageLatestResult);
        const blockers = Array.isArray(state.stageLatestResult?.blockers)
            ? state.stageLatestResult.blockers.length : 0;
        const contextRounds = stageRoundsForContext();
        const latest = contextRounds[contextRounds.length - 1];
        if ($('tof-stage-key-summary')) $('tof-stage-key-summary').textContent =
            metrics.completeGroups + '/' + metrics.routeCompleteGroups + '组 · ' +
            (metrics.trainingQualified ? '训练合格' : '训练阻塞') + ' / ' +
            (blockers ? blockers + '项' : '无') + ' / ' + (latest?.improvementText || '--');
        renderStageRoundHistory();
    }

    function subscribeStageFlow() {
        if (state.stageFlowUnsubscribe) state.stageFlowUnsubscribe();
        const controller = stageFlowController();
        state.stageFlowUnsubscribe = controller ? controller.subscribe(renderStageFlowState) : null;
        renderStageFlowState();
    }

    function requireSelectedSession() {
        if (!state.selectedSessionId || !state.selectedSession) {
            const message = state.stageDataSource === 'live' ? '请先从左侧选择当前实时采集会话' :
                state.stageDataSource === 'validation' ? '请先从左侧选择独立验证会话' :
                    '请先从左侧选择完整 S0/S1/S2 历史会话';
            throw new Error(message);
        }
        return state.selectedSession;
    }

    function createBiasCompletionWaiter(timeoutMs = 180000) {
        let timer = null;
        let settled = false;
        let resolvePromise;
        let rejectPromise;
        const completed = new Set();
        const cleanup = () => {
            if (timer) clearTimeout(timer);
            timer = null;
            document.removeEventListener('device-toolbar:i2-bias-frame', onFrame);
        };
        const finish = (ok, value) => {
            if (settled) return;
            settled = true;
            cleanup();
            if (ok) resolvePromise(value);
            else rejectPromise(value instanceof Error ? value : new Error(String(value || '电压标定失败')));
        };
        const onFrame = event => {
            const frame = event?.detail || {};
            if (Number(frame.op) !== 0x82) return;
            if (Number(frame.rc) !== 0) {
                finish(false, new Error('电压标定失败：slot=' + frame.slot +
                    ' channel=' + frame.channel + ' rc=' + frame.rc));
                return;
            }
            completed.add(String(frame.slot) + ':' + String(frame.channel));
            appendStageRunLog('电压标定进度 ' + completed.size + '/6：槽位' + frame.slot +
                (Number(frame.channel) === 1 ? ' LD' : ' APD') + ' 完成');
            setStageCalibrationStatus('BIAS_CALIBRATING / 固件F8完成回执 ' + completed.size +
                '/6；未到6/6前禁止进入滑台');
            if (completed.size >= 6) finish(true, { success: true, completed: completed.size });
        };
        const promise = new Promise((resolve, reject) => {
            resolvePromise = resolve;
            rejectPromise = reject;
            document.addEventListener('device-toolbar:i2-bias-frame', onFrame);
            timer = setTimeout(() => finish(false,
                new Error('电压标定等待超时；请手动打开电压标定工具查看 F8 进度')), timeoutMs);
        });
        return {
            promise,
            cancel(reason) { finish(false, new Error(reason || '电压标定未启动')); },
        };
    }

    /**
     * 标定完成后核对保存值、运行PWM和现场值，避免把“查询已发送”误报成已读回。
     * 这里仍然只消费工具栏公开的真实F8事件，不复制串口解析。
     */
    function createBiasReadbackWaiter(timeoutMs = 30000) {
        let timer = null;
        let settled = false;
        let resolvePromise;
        let rejectPromise;
        const frames = new Map();
        const expected = new Set();
        for (let slot = 0; slot < 3; slot += 1) {
            for (let channel = 0; channel < 2; channel += 1) {
                expected.add('3:' + slot + ':' + channel);
                expected.add('7:' + slot + ':' + channel);
            }
        }
        expected.add('6:0:0');
        expected.add('6:0:1');
        const cleanup = () => {
            if (timer) clearTimeout(timer);
            timer = null;
            document.removeEventListener('device-toolbar:i2-bias-frame', onFrame);
        };
        const finish = (ok, value) => {
            if (settled) return;
            settled = true;
            cleanup();
            (ok ? resolvePromise : rejectPromise)(value);
        };
        const onFrame = event => {
            const frame = event?.detail || {};
            const key = Number(frame.op) + ':' + Number(frame.slot) + ':' + Number(frame.channel);
            if (!expected.has(key)) return;
            if (Number(frame.rc) !== 0) {
                finish(false, new Error('电压读回失败：' + key + ' rc=' + frame.rc));
                return;
            }
            frames.set(key, { ...frame });
            appendStageRunLog('电压读回 ' + frames.size + '/' + expected.size + '：' + key);
            setStageCalibrationStatus('BIAS_READBACK / 保存值、运行PWM、现场反馈 ' +
                frames.size + '/14；未到14/14前禁止进入滑台');
            if (frames.size === expected.size) {
                finish(true, { success: true, completed: frames.size, frames: [...frames.values()] });
            }
        };
        const promise = new Promise((resolve, reject) => {
            resolvePromise = resolve;
            rejectPromise = reject;
            document.addEventListener('device-toolbar:i2-bias-frame', onFrame);
            timer = setTimeout(() => finish(false,
                new Error('电压标定已完成，但保存值/运行值/现场值读回未达到14/14')), timeoutMs);
        });
        return {
            promise,
            cancel(reason) { finish(false, new Error(reason || '电压读回未启动')); },
        };
    }

    /** 把14条真实F8读回整理成可审核摘要，不使用工具栏DOM文本冒充设备证据。 */
    function summarizeBiasReadback(frames, request) {
        const byKey = new Map((Array.isArray(frames) ? frames : []).map(frame => [
            Number(frame.op) + ':' + Number(frame.slot) + ':' + Number(frame.channel), frame,
        ]));
        const value = (op, slot, channel) => {
            const frame = byKey.get(op + ':' + slot + ':' + channel);
            if (!frame) throw new Error('电压读回证据缺少 ' + op + ':' + slot + ':' + channel);
            return frame;
        };
        const stages = ['s0', 's1', 's2'].map((key, slot) => {
            const savedApd = value(3, slot, 0);
            const savedLd = value(3, slot, 1);
            const runtimeApd = value(7, slot, 0);
            const runtimeLd = value(7, slot, 1);
            const requestedApd = Number(request?.stages?.[key]?.apd_vbr);
            const requestedLd = Number(request?.stages?.[key]?.candidate_ld_vbr);
            return {
                stage: key.toUpperCase(), requested_apd_vbr: requestedApd,
                requested_ld_vbr: requestedLd,
                saved_apd: { pwm: Number(savedApd.pwm), vbr: Number(savedApd.fb) },
                saved_ld: { pwm: Number(savedLd.pwm), vbr: Number(savedLd.fb) },
                runtime_apd: { pwm: Number(runtimeApd.pwm), vbr: Number(runtimeApd.fb) },
                runtime_ld: { pwm: Number(runtimeLd.pwm), vbr: Number(runtimeLd.fb) },
            };
        });
        const liveVoltage = value(6, 0, 0);
        const liveTemperature = value(6, 0, 1);
        const mismatches = stages.flatMap(item => {
            const issues = [];
            if (item.saved_apd.vbr !== item.requested_apd_vbr) {
                issues.push(item.stage + ' APD请求/保存=' + item.requested_apd_vbr + '/' + item.saved_apd.vbr);
            }
            if (item.saved_ld.vbr !== item.requested_ld_vbr) {
                issues.push(item.stage + ' LD请求/保存=' + item.requested_ld_vbr + '/' + item.saved_ld.vbr);
            }
            return issues;
        });
        if (mismatches.length) {
            throw new Error('电压保存值与本轮输入不一致：' + mismatches.join('；'));
        }
        const signed16 = raw => {
            const number = Number(raw) & 0xFFFF;
            return number & 0x8000 ? number - 0x10000 : number;
        };
        return {
            completion_count: 6, readback_count: 14, saved_values_match: true, stages,
            live: {
                apd_vbr: Number(liveVoltage.pwm), ld_vbr: Number(liveVoltage.fb),
                temperature_c: signed16(liveTemperature.pwm) / 10,
                delta_temperature_c: signed16(liveTemperature.fb) / 10,
            },
            stage_text: stages.map(item => item.stage + ' 请求APD/LD=' +
                item.requested_apd_vbr + '/' + item.requested_ld_vbr +
                '，保存=' + item.saved_apd.vbr + '/' + item.saved_ld.vbr +
                '，运行=' + item.runtime_apd.vbr + '/' + item.runtime_ld.vbr).join('；'),
        };
    }

    function syncStageHardwareToToolbar() {
        const request = stageCalibrationRequest();
        ['s0', 's1', 's2'].forEach((key, slot) => {
            const ldInput = document.getElementById('toolbar-bias-ld-' + slot);
            const apdInput = document.getElementById('toolbar-bias-apd-' + slot);
            if (!ldInput || !apdInput) {
                throw new Error('三段电压工具缺少 S' + slot + ' LD/APD 输入框');
            }
            ldInput.value = String(request.stages[key].candidate_ld_vbr);
            apdInput.value = String(request.stages[key].apd_vbr);
            ldInput.dispatchEvent(new Event('change', { bubbles: true }));
            apdInput.dispatchEvent(new Event('change', { bubbles: true }));
        });
        appendStageRunLog('已把本轮三段硬件参数带入原电压工具：候选LD按轮次变化，APD按初始配置冻结');
        return request;
    }

    async function runVoltageCalibrationVisible(options = {}) {
        if (!window.DeviceToolbar || typeof DeviceToolbar.i2BiasWriteAll !== 'function') {
            throw new Error('现有三段电压标定工具未加载');
        }
        let calibrationSucceeded = false;
        await openVoltageCalibrationTools();
        const calibrationRequest = syncStageHardwareToToolbar();
        const route = await DeviceToolbar.i2BiasAcquireRxRoute?.('ToF训练电压标定');
        if (!route?.success) {
            throw new Error(route?.error || route?.status || 'F8 回包路由未就绪');
        }
        appendStageRunLog('F8 回包已路由到全局电压解析器；无需切换调试助手', 'good');
        try {
            appendStageRunLog('已展开现有三段电压工具；自动调用标定并等待六路F8真实回执');
            const waiter = createBiasCompletionWaiter();
            const started = await DeviceToolbar.i2BiasWriteAll({ confirm: options.confirm !== false });
            if (!started?.success) {
                waiter.cancel(started?.error || started?.status || '电压标定未启动');
                try { await waiter.promise; } catch (error) {}
                throw new Error(started?.error || started?.status || '电压标定未启动');
            }
            await waiter.promise;
            const readbackWaiter = createBiasReadbackWaiter();
            await DeviceToolbar.i2BiasQueryAll?.();
            await DeviceToolbar.i2BiasQueryRuntimeAll?.();
            await DeviceToolbar.i2BiasReadLive?.();
            let readback;
            try {
                readback = await readbackWaiter.promise;
            } catch (error) {
                readbackWaiter.cancel(error?.message || String(error));
                throw error;
            }
            const evidence = summarizeBiasReadback(readback.frames, calibrationRequest);
            state.stageLastBiasEvidence = evidence;
            appendStageRunLog('BIAS_VERIFY_PASS / 固件标定完成6/6；保存值6/6、运行PWM6/6、现场反馈2/2，共14/14', 'good');
            appendStageRunLog('电压读回：' + evidence.stage_text, 'good');
            appendStageRunLog('现场读回：APD=' + evidence.live.apd_vbr + 'VBR，LD=' +
                evidence.live.ld_vbr + 'VBR，温度=' + evidence.live.temperature_c.toFixed(1) +
                'C，温差=' + evidence.live.delta_temperature_c.toFixed(1) + 'C', 'good');
            setStageCalibrationStatus('BIAS_VERIFY_PASS / 6/6完成 + 14/14读回；现场APD/LD=' +
                evidence.live.apd_vbr + '/' + evidence.live.ld_vbr + 'VBR', 'good');
            calibrationSucceeded = true;
            return { success: true, completed: 6, readback_completed: readback.completed,
                frames: readback.frames, evidence };
        } finally {
            await DeviceToolbar.i2BiasReleaseRxRoute?.();
            /* 仅在完整成功后自动收起；失败时保留现场，方便人工查看错误和读回值。 */
            if (calibrationSucceeded && DeviceToolbar.visible) {
                try {
                    DeviceToolbar.toggle();
                    appendStageRunLog('电压标定证据完整，已自动收起电压工具', 'good');
                } catch (error) {
                    appendStageRunLog('电压标定已完成，但自动收起工具失败：' +
                        (error?.message || String(error)), 'bad');
                }
            }
        }
    }

    async function runVoltageCalibrationSimulation(expectedJobId = null) {
        const controller = stageFlowController();
        setStageFlowStep('calibration', 'SIM：模拟三段电压标定六路F8回执，不发送真实F8',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        ['S0 LD', 'S0 APD', 'S1 LD', 'S1 APD', 'S2 LD', 'S2 APD'].forEach(name => {
            appendStageRunLog('SIM_BIAS_DONE / ' + name + ' 模拟回执已到齐');
        });
        setStageCalibrationStatus('SIM_BIAS_DONE / 六路模拟回执已到齐；未发送真实F8', 'warn');
        stageToast('仿真：电压标定回执已模拟完成', 'info', 1800);
        return { success: true, synthetic: true, completed: 6, command_sent: false };
    }

    function slipwaySegmentPositions(segment) {
        const start = Number(segment?.start_pos);
        const end = Number(segment?.end_pos);
        const step = Number(segment?.step);
        if (![start, end, step].every(Number.isFinite) || step <= 0 || end < start) {
            throw new Error('高级流程必须使用有效的正向起点、终点和步进');
        }
        const span = end - start;
        const intervals = Math.round(span / step);
        if (Math.abs(start + intervals * step - end) > 1e-6) {
            throw new Error('高级流程终点无法由固定步进精确到达');
        }
        return Array.from({ length: intervals + 1 }, (_, index) => start + index * step);
    }

    async function prepareLiveCaptureInPlace(stageRequest = stageCalibrationRequest()) {
        const controllerState = stageFlowController()?.snapshot() || {};
        if (!controllerState.jobId || controllerState.status !== 'RUNNING') {
            throw new Error('当前没有可绑定设备动作的运行中闭环任务');
        }
        const reflectances = (stageRequest.reflectances || []).map(Number).filter(Number.isFinite);
        const repeatCount = Math.max(1, Number(stageRequest.repeat_count) || 1);
        /*
         * 训练台只把三组等距点翻译为原滑台的三个高级流程，不复制运动执行器。
         * 每个流程的 samples 是同一真值点的重复组数；S0/S1/S2循环由原协议控件展开。
         */
        const flowSpecs = ['s0', 's1', 's2'].map((key, flowIndex) => {
            const points = (stageRequest.stages?.[key]?.points_mm || []).map(Number);
            if (points.length < 2 || points.some(value => !Number.isFinite(value))) {
                throw new Error(key.toUpperCase() + '必须提供至少2个有效等距点');
            }
            const step = points[1] - points[0];
            if (!(step > 0) || points.some((value, index) => index > 0 &&
                    Math.abs(value - points[index - 1] - step) > 1e-6)) {
                throw new Error(key.toUpperCase() + '点位不能转换成原滑台的固定步进流程');
            }
            if (points.some(value => value <= Number(stageRequest.optical_blind_end_mm || 0))) {
                throw new Error(key.toUpperCase() + '流程仍包含物理盲区点位');
            }
            return {
                key, flowIndex, points, start_pos: points[0], end_pos: points[points.length - 1], step,
            };
        });
        if (!reflectances.length) throw new Error('高级滑台计划没有有效反射率');
        const segments = reflectances.flatMap((reflectance, reflectanceIndex) =>
            flowSpecs.map(spec => ({
                reflectance,
                start_pos: spec.start_pos,
                end_pos: spec.end_pos,
                step: spec.step,
                samples: repeatCount,
                tof_training_flow: true,
                tof_flow_stage: spec.key.toUpperCase(),
                tof_flow_index: spec.flowIndex + 1,
                tof_flow_count: flowSpecs.length,
                tof_reflectance_index: reflectanceIndex + 1,
                tof_reflectance_count: reflectances.length,
            })));
        const routedPositions = segments.flatMap(slipwaySegmentPositions);
        const uniquePositions = [...new Set(routedPositions)].sort((a, b) => a - b);
        const declaredPositions = [...new Set(flowSpecs.flatMap(spec => spec.points))].sort((a, b) => a - b);
        if (JSON.stringify(uniquePositions) !== JSON.stringify(declaredPositions)) {
            throw new Error('三流程展开点位与训练台冻结点位不一致');
        }
        const frozenStageRequest = JSON.parse(JSON.stringify(stageRequest));
        const executionContext = {
            jobId: controllerState.jobId,
            roundIndex: controllerState.roundIndex,
            sessionId: null,
            stageRequest: frozenStageRequest,
            stageRequestSha256: await stageRequestSha256(frozenStageRequest),
            captureMode: stageRequest.capture_mode || 's0s1s2',
            plannedPositionCount: uniquePositions.length,
            plannedGroupCount: routedPositions.length * repeatCount,
            plannedFlowCount: segments.length,
        };
        state.stageExecutionContext = executionContext;
        appendStageRunLog('已生成原滑台高级模式计划：' + reflectances.length +
            '个反射率 × 3个流程 × 每流程5点；共' + routedPositions.length +
            '个到位点，每点' + repeatCount + '组；采集模式=' + executionContext.captureMode, 'good');
        return { segments, executionContext };
    }

    async function assertStageExecutionContext(context, checkDomRequest = true) {
        const current = stageFlowController()?.snapshot() || {};
        if (!context || current.jobId !== context.jobId) {
            throw new Error('冻结任务身份已失效，旧异步分支禁止继续');
        }
        if (current.stopRequested || current.status === 'STOPPING') {
            throw new Error('用户已请求停止，冻结任务禁止继续进入下一原子动作');
        }
        if (checkDomRequest) {
            const currentHash = await stageRequestSha256(stageCalibrationRequest());
            if (currentHash !== context.stageRequestSha256) {
                throw new Error('分段参数已在任务运行期间变化，冻结请求失效');
            }
        }
        return current;
    }

    async function waitForSlipwayPageReady(timeoutMs = 12000) {
        const started = Date.now();
        while (Date.now() - started < timeoutMs) {
            const app = window.App || (typeof App !== 'undefined' ? App : null);
            if (app?.currentPageName === 'slipway' && window.SlipwayPage &&
                    document.getElementById('test-plan') && document.getElementById('ss-protocol-cycle')) {
                return window.SlipwayPage;
            }
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        throw new Error('滑台页面或原高级模式控件加载超时');
    }

    function normalizeSlipwayPlanSegments(segments) {
        return (Array.isArray(segments) ? segments : []).map(item => ({
            reflectance: Number(item?.reflectance),
            start_pos: Number(item?.start_pos),
            end_pos: Number(item?.end_pos),
            step: Number(item?.step),
            samples: Number(item?.samples),
        }));
    }

    async function verifyExistingSlipwayPlan(prepared, page) {
        const expected = normalizeSlipwayPlanSegments(prepared?.segments);
        const actual = normalizeSlipwayPlanSegments(page?.segments);
        if (page?.testMode !== 'advanced') throw new Error('滑台页没有进入高级模式');
        if (!expected.length || JSON.stringify(actual) !== JSON.stringify(expected)) {
            throw new Error('滑台高级计划与训练台冻结计划不一致');
        }
        if (actual.some(item => item.step <= 0 || item.samples <= 0)) {
            throw new Error('高级计划必须由合法区间、正步进和正重复次数组成');
        }
        const expectedPointCount = prepared.segments.reduce((sum, item) =>
            sum + slipwaySegmentPositions(item).length, 0);
        const actualPointCount = page.segments.reduce((sum, item) =>
            sum + slipwaySegmentPositions(item).length, 0);
        if (actualPointCount !== expectedPointCount ||
                actualPointCount !== prepared.executionContext.plannedPositionCount *
                    prepared.executionContext.stageRequest.reflectances.length) {
            throw new Error('滑台高级流程展开后的总点位数量不正确');
        }

        const mode = String(prepared?.executionContext?.captureMode || 's0s1s2');
        const cycleSelect = document.getElementById('ss-protocol-cycle');
        const stages = page?._protocolCycleStages?.(cycleSelect?.value || mode) || [];
        const expectedStages = ({ s0: [0], s1: [1], s2: [2], s0s1: [0, 1], s0s1s2: [0, 1, 2] })[mode];
        if (!expectedStages || cycleSelect?.value !== mode ||
                JSON.stringify(stages) !== JSON.stringify(expectedStages)) {
            throw new Error('强制采集模式没有正确映射到阶段循环：' + mode);
        }

        if (!window.API?.settings?.toolProfileGet || !window.API?.slipway?.getStatus ||
                !window.API?.slipway?.getTestStatus) {
            throw new Error('滑台高级计划核对API未加载');
        }
        const [profileResult, slipwayResult, testResult] = await Promise.all([
            API.settings.toolProfileGet(null), API.slipway.getStatus(), API.slipway.getTestStatus(),
        ]);
        if (!profileResult?.success) throw new Error('无法读回当前工位的滑台配置');
        const savedMode = String(profileResult?.profile?.slipway?.protocol_cycle || 'off');
        if (savedMode !== mode) throw new Error('工装配置中的阶段循环未保存：' + savedMode);

        const slipwayStatus = slipwayResult?.slipway || slipwayResult?.status?.slipway ||
            slipwayResult?.status || slipwayResult?.data || slipwayResult || {};
        const testStatus = testResult?.status || testResult?.data || testResult || {};
        const connected = slipwayStatus.connected ?? slipwayStatus.is_connected ?? page?.slipwayConnected;
        const resetDone = slipwayStatus.reset_done ?? slipwayStatus.home_done ?? page?.slipwayResetDone;
        const moving = slipwayStatus.moving ?? slipwayStatus.is_moving ?? false;
        const running = testStatus.running ?? testStatus.test_running ?? page?.testRunning;
        if (connected !== true) throw new Error('滑台API读回为未连接');
        if (resetDone !== true) throw new Error('滑台API尚未确认回零');
        if (moving === true || running === true) throw new Error('滑台或测试任务不是空闲状态');

        const evidence = {
            mode: 'advanced', capture_mode: mode, stage_cycle: stages.slice(),
            segment_count: actual.length, point_count: actualPointCount,
            connected: true, reset_done: true, idle: true,
        };
        page._tofStagePlanEvidence = evidence;
        appendStageRunLog('高级计划核对通过：' + actual.length + '个流程 / ' +
            actualPointCount + '个到位点，' + mode.toUpperCase() +
            '，滑台已连接/回零/空闲', 'good');
        return evidence;
    }

    async function configureExistingSlipwayPage(prepared) {
        const page = await waitForSlipwayPageReady();
        await page.updateStatus?.();
        if (page.testRunning) throw new Error('滑台页已有测试正在运行');
        page.switchMode('advanced');
        page.segments = JSON.parse(JSON.stringify(prepared.segments || []));
        page._activeRunSegments = null;
        page.syncTextareaFromSegments?.();
        page.renderSegments?.();
        const validation = page.validateSegmentsAndSync?.(true);
        if (validation?.valid === false) throw new Error('高级计划无效：' + validation.error);
        page.renderSegmentPreview?.();

        await page.refreshProtocolCyclePanel?.();
        const cyclePanel = document.getElementById('protocol-cycle-panel');
        const cycleSelect = document.getElementById('ss-protocol-cycle');
        if (!cycleSelect || (cyclePanel && cyclePanel.style.display === 'none')) {
            throw new Error('当前测距协议没有开放现有强制分段采集控件');
        }
        const mode = prepared.executionContext.captureMode || 's0s1s2';
        cycleSelect.value = mode;
        await page.onProtocolCycleChanged?.(mode);
        const remark = document.getElementById('test-remark');
        if (remark) remark.value = 'ToF分段闭环 ' + prepared.executionContext.jobId +
            ' R' + prepared.executionContext.roundIndex + ' mode=' + mode;
        page.saveUiStateToLocal?.();
        await verifyExistingSlipwayPlan(prepared, page);
        appendStageRunLog('已像人工操作一样填写原滑台高级模式并选择 ' + mode, 'good');
        return page;
    }

    function createSlipwayCompletionWaiter(expectedJobId, timeoutMs, page = window.SlipwayPage, options = {}) {
        let settled = false;
        let timer = null;
        let monitorTimer = null;
        let monitorBusy = false;
        let runBound = false;
        let resolvePromise;
        let rejectPromise;
        const cleanup = () => {
            document.removeEventListener('backend:test_complete', onComplete);
            document.removeEventListener('backend:test_error', onError);
            if (timer) clearTimeout(timer);
            if (monitorTimer) clearInterval(monitorTimer);
        };
        const finish = (ok, value) => {
            if (settled) return;
            settled = true;
            cleanup();
            (ok ? resolvePromise : rejectPromise)(value);
        };
        const previousSessionId = Number(page?._lastSessionId) || null;
        let expectedSessionId = Number(page?._activeDebugSessionId) || null;
        const expectedCommandCount = Math.max(0, Number(options.expectedCommandCount) || 0);
        /* 后端事件在不同运行壳中可能包在 data/payload/progress/result 内，统一逐层取值。 */
        const eventObjectsOf = data => {
            const queue = data && typeof data === 'object' ? [data] : [];
            const output = [];
            const seen = new Set();
            while (queue.length && output.length < 24) {
                const item = queue.shift();
                if (!item || typeof item !== 'object' || Array.isArray(item) || seen.has(item)) continue;
                seen.add(item);
                output.push(item);
                ['data', 'payload', 'progress', 'result', 'stats'].forEach(key => {
                    if (item[key] && typeof item[key] === 'object') queue.push(item[key]);
                });
            }
            return output;
        };
        const eventFieldOf = (data, keys) => {
            for (const item of eventObjectsOf(data)) {
                for (const key of keys) {
                    if (item[key] !== undefined && item[key] !== null && item[key] !== '') return item[key];
                }
            }
            return null;
        };
        const eventSessionIdsOf = data => [...new Set(eventObjectsOf(data).flatMap(item =>
            ['session_id', 'debug_session_id'].map(key => Number(item[key]))
                .filter(value => Number.isInteger(value) && value > 0)))];
        const eventSessionIdOf = data => {
            const values = eventSessionIdsOf(data);
            return values.length === 1 ? values[0] : null;
        };
        const currentRunSessionId = () => {
            if (expectedSessionId) return expectedSessionId;
            const activeSessionId = Number(page?._activeDebugSessionId) || null;
            if (activeSessionId) return activeSessionId;
            const latestSessionId = Number(page?._lastSessionId) || null;
            return latestSessionId && latestSessionId !== previousSessionId ? latestSessionId : null;
        };
        const belongsToCurrentSlipwayRun = data => {
            if (eventSessionIdsOf(data).length > 1) return false;
            const eventSessionId = eventSessionIdOf(data);
            const runSessionId = currentRunSessionId();
            if (eventSessionId) return !!(runSessionId && eventSessionId === runSessionId);
            /* 无会话号完成事件只能在本轮已绑定且滑台已从运行转为空闲时认领。 */
            return !!(runSessionId && runBound && page?.testRunning === false);
        };
        const normalizeCompletion = (data, source) => {
            const objects = eventObjectsOf(data);
            const merged = objects.slice().reverse().reduce((result, item) => ({ ...result, ...item }), {});
            const count = Number(eventFieldOf(data, ['result_count', 'completed_count', 'count']));
            const failed = eventFieldOf(data, ['failed_points']);
            return {
                ...merged,
                session_id: eventSessionIdOf(data) || currentRunSessionId(),
                result_count: Number.isFinite(count) ? count : 0,
                failed_points: Array.isArray(failed) ? failed : [],
                completion_source: source,
            };
        };
        const onComplete = event => {
            const data = event?.detail && typeof event.detail === 'object'
                ? { ...event.detail } : {};
            /* 页面可能同时收到其他测试事件；只消费原滑台本轮新建的会话。 */
            if (!belongsToCurrentSlipwayRun(data)) return;
            finish(true, normalizeCompletion(data, 'BACKEND_EVENT'));
        };
        const onError = event => {
            const data = event?.detail || {};
            if (!belongsToCurrentSlipwayRun(data)) return;
            finish(false, new Error(data.message || data.error || data?.progress?.error ||
                '原滑台测试异常'));
        };
        const promise = new Promise((resolve, reject) => {
            resolvePromise = resolve;
            rejectPromise = reject;
            document.addEventListener('backend:test_complete', onComplete);
            document.addEventListener('backend:test_error', onError);
            timer = setTimeout(() => finish(false, new Error('等待原滑台测试完成超时')), timeoutMs);
            monitorTimer = setInterval(async () => {
                const flow = stageFlowController()?.snapshot?.() || {};
                if (flow.jobId !== expectedJobId) return;
                if (flow.stopRequested || flow.status === 'STOPPING') {
                    window.SlipwayPage?.stopTest?.();
                    finish(false, new Error('用户停止滑台采集'));
                    return;
                }
                if (settled || monitorBusy || !runBound || !expectedSessionId) return;
                monitorBusy = true;
                try {
                    const status = await API.slipway.getTestStatus?.();
                    const running = status?.running ?? status?.test_running;
                    if (running === true) return;
                    if (running !== false && page?.testRunning !== false) return;
                    /* 完成事件可能丢失；只用本轮绑定会话的正式数据库条数做兜底。 */
                    const summaries = await loadSessionRouteSummaries([expectedSessionId]);
                    const aggregate = summaries[String(expectedSessionId)] || summaries[expectedSessionId] || {};
                    const counts = aggregate.counts || {};
                    const storedCount = Math.max(Number(counts.range_snapshots || 0), Number(counts.total || 0));
                    if (storedCount <= 0 || (expectedCommandCount > 0 && storedCount < expectedCommandCount)) return;
                    finish(true, {
                        session_id: expectedSessionId,
                        result_count: storedCount,
                        failed_points: [],
                        completion_source: 'SESSION_DB_COUNT_FALLBACK',
                    });
                } catch (error) {
                    /* 查询瞬时失败继续等待，不把一次状态抖动误报为测试失败。 */
                } finally {
                    monitorBusy = false;
                }
            }, 500);
        });
        return {
            promise,
            bindSession(sessionId) {
                const value = Number(sessionId);
                if (Number.isInteger(value) && value > 0) {
                    expectedSessionId = value;
                    runBound = true;
                }
            },
            cancel(reason) { finish(false, new Error(reason || '原滑台测试未启动')); },
        };
    }

    async function runLiveCaptureVisible(preparation = null, options = {}) {
        const prepared = preparation || await prepareLiveCaptureInPlace();
        const page = options.page || await configureExistingSlipwayPage(prepared);
        if (options.page) await verifyExistingSlipwayPlan(prepared, page);
        if (options.configureOnly || options.autoStart === false) {
            await options.onReady?.(page);
            appendStageRunLog('原滑台高级计划已配置并核对；尚未启动测试', 'good');
            return { ready: true, page, evidence: page._tofStagePlanEvidence };
        }
        const stageCount = ({ s0: 1, s1: 1, s2: 1, s0s1: 2, s0s1s2: 3 })
            [prepared.executionContext.captureMode] || 1;
        const commandCount = prepared.segments.reduce((sum, item) =>
            sum + slipwaySegmentPositions(item).length *
                Math.max(1, Number(item.samples) || 1) * stageCount, 0);
        const arrivalCount = prepared.segments.reduce((sum, item) =>
            sum + slipwaySegmentPositions(item).length, 0);
        const timeoutMs = Math.min(4 * 60 * 60 * 1000,
            Math.max(5 * 60 * 1000, commandCount * 30000 + arrivalCount * 120000));
        const waiter = createSlipwayCompletionWaiter(
            prepared.executionContext.jobId, timeoutMs, page,
            { expectedCommandCount: commandCount });
        state.stageCaptureWaiter = waiter;
        let complete;
        try {
            appendStageRunLog('触发原滑台页“开始测试”，会话、转靶、滑台和采集均由原模块负责');
            await page.startTest();
            if (!page.testRunning) {
                throw new Error('原滑台页未进入运行态；请查看页面连接、复位或计划提示');
            }
            const activeSessionId = Number(page._activeDebugSessionId);
            if (!Number.isInteger(activeSessionId) || activeSessionId <= 0) {
                await page.stopTest?.();
                throw new Error('原滑台页已启动，但没有建立本轮实时会话，已停止采集');
            }
            waiter.bindSession(activeSessionId);
            page.hideResumeBar?.();
            state.selectedSessionId = activeSessionId;
            state.selectedSession = null;
            if ($('tof-stage-history-session')) $('tof-stage-history-session').value = String(activeSessionId);
            if ($('tof-stage-session-hint')) $('tof-stage-session-hint').textContent =
                '本轮实时会话 #' + activeSessionId + ' / 正在采集';
            persistSessionContext();
            stageFlowController()?.bindSession(activeSessionId, prepared.executionContext.jobId);
            prepared.executionContext.sessionId = activeSessionId;
            appendStageRunLog('原滑台已自动建立并回绑实时会话 #' + activeSessionId, 'good');
        } catch (error) {
            waiter.cancel(error?.message || String(error));
            try { await waiter.promise; } catch (ignored) {}
            if (state.stageCaptureWaiter === waiter) state.stageCaptureWaiter = null;
            throw error;
        }
        try {
            complete = await waiter.promise;
        } finally {
            if (state.stageCaptureWaiter === waiter) state.stageCaptureWaiter = null;
        }
        const sessionId = Number(complete.session_id || complete.debug_session_id ||
            prepared.executionContext.sessionId || page._lastSessionId);
        if (!Number.isInteger(sessionId) || sessionId <= 0) {
            throw new Error('原滑台测试已完成，但没有返回本轮实时会话ID');
        }
        if (sessionId !== prepared.executionContext.sessionId) {
            throw new Error('滑台完成事件会话与启动时绑定会话不一致');
        }
        state.selectedSessionId = sessionId;
        state.selectedSession = null;
        const sessionInput = $('tof-stage-history-session');
        if (sessionInput) sessionInput.value = String(sessionId);
        if ($('tof-stage-session-hint')) $('tof-stage-session-hint').textContent =
            '本轮新会话 / 等待三段组路由';
        persistSessionContext();
        stageFlowController()?.bindSession(sessionId, prepared.executionContext.jobId);
        prepared.executionContext.sessionId = sessionId;
        state.stageLatestCapture = {
            success: true, status: 'COMPLETED_BY_EXISTING_SLIPWAY', session_id: sessionId,
            result_count: Number(complete.result_count || 0), failed_points: complete.failed_points || [],
            capture_mode: prepared.executionContext.captureMode, command_count: commandCount,
        };
        appendStageRunLog('原滑台测试完成并回绑新会话 #' + sessionId +
            '；结果=' + state.stageLatestCapture.result_count + '，失败点=' +
            state.stageLatestCapture.failed_points.length, 'good');
        return state.stageLatestCapture;
    }

    async function waitForSessionRefresh(timeoutMs = 10000) {
        const started = Date.now();
        while (state.sessionBusy && Date.now() - started < timeoutMs) {
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        if (state.sessionBusy) throw new Error('会话列表刷新超时');
    }

    function setStageFlowStep(stepId, text, pageName = 'tof_training_platform', expectedJobId = null) {
        stageFlowController()?.setStep(stepId, text, pageName, expectedJobId);
        appendStageRunLog(text);
    }

    function stageCoverageSatisfied(result) {
        if (result?.training_qualified !== true || result?.admission?.qualified !== true) return false;
        const reports = Array.isArray(result?.coverage) ? result.coverage : [];
        const active = reports.filter(item => ['S0', 'S1'].includes(String(item?.stage_id).toUpperCase()));
        return active.length === 2 && active.every(item =>
            /CONFIRMED/.test(String(item?.coverage_status || '').toUpperCase())
        );
    }

    function nextStageLdCandidate(result) {
        const source = firstValue(
            result?.next_ld_candidate, result?.hardware_adjustment?.next_ld_candidate,
            result?.next_round?.ld_candidate,
        );
        if (!source || typeof source !== 'object') return null;
        const request = stageCalibrationRequest();
        const values = {
            s0: Number(firstValue(source.s0, source.S0, source.s0_ld_vbr)),
            s1: Number(firstValue(source.s1, source.S1, source.s1_ld_vbr)),
            s2: Number(firstValue(source.s2, source.S2, source.s2_ld_vbr,
                request.stages.s2.candidate_ld_vbr)),
        };
        for (const key of ['s0', 's1']) {
            const base = request.stages[key].base_ld_vbr;
            if (!Number.isInteger(values[key]) || Math.abs(values[key] - base) > 20) return null;
        }
        if (!Number.isInteger(values.s2) || values.s2 !== request.stages.s2.base_ld_vbr) return null;
        return values;
    }

    function applyNextStageLdCandidate(candidate) {
        for (const key of ['s0', 's1', 's2']) {
            const input = $('tof-stage-' + key + '-candidate-ld');
            if (input) input.value = String(candidate[key]);
        }
        appendStageRunLog('后端给出合法下一轮LD：S0 ' + candidate.s0 + ' / S1 ' +
            candidate.s1 + ' / S2 ' + candidate.s2, 'good');
        persistStageInputPreferences();
    }

    async function returnToTrainingWorkbench(expectedJobId = null) {
        const controller = stageFlowController();
        if (controller?.snapshot()?.displayPage !== 'tof_training_platform' ||
                (window.App || (typeof App !== 'undefined' ? App : null))?.currentPageName !== 'tof_training_platform') {
            await controller?.navigate('tof_training_platform', '返回ToF训练平台并整理本轮数据', expectedJobId);
        }
        const boundSessionId = Number(controller?.snapshot()?.sessionId || state.selectedSessionId);
        if (!Number.isInteger(boundSessionId) || boundSessionId <= 0) {
            throw new Error('当前轮没有回绑原滑台创建的新会话');
        }
        const deadline = Date.now() + 15000;
        while (Date.now() < deadline) {
            await waitForSessionRefresh();
            await refreshTrainingSessions();
            await waitForSessionRefresh();
            if (state.sessions.some(item => sessionIdOf(item) === boundSessionId)) {
                await selectTrainingSession(boundSessionId, { loadRoute: false });
                return;
            }
            await new Promise(resolve => setTimeout(resolve, 300));
        }
        throw new Error('新会话 #' + boundSessionId + ' 已回绑，但数据库尚未形成完整S0/S1/S2原子组');
    }

    function stageRegressionCacheKey(sessionId, request) {
        const session = state.sessions.find(item => sessionIdOf(item) === Number(sessionId));
        const counts = session?.routeSummary?.counts || {};
        return JSON.stringify({
            sessionId: Number(sessionId),
            request,
            /* 活动会话继续写入时，组数变化会自动形成新键，避免复用旧结果。 */
            routeCounts: {
                completeGroups: Number(counts.complete_groups || 0),
                s0: Number(counts.s0 || 0), s1: Number(counts.s1 || 0),
                s2: Number(counts.s2 || 0), waves: Number(counts.waves || 0),
            },
        });
    }

    function rememberStageRegression(cacheKey, result) {
        state.stageRegressionCache.delete(cacheKey);
        state.stageRegressionCache.set(cacheKey, result);
        while (state.stageRegressionCache.size > 4) {
            state.stageRegressionCache.delete(state.stageRegressionCache.keys().next().value);
        }
    }

    function stagePublicCReady(result) {
        const boundaries = Array.isArray(result?.stage_gate_boundaries)
            ? result.stage_gate_boundaries : [];
        const common = result?.common_c || {};
        const consumption = common.stage_consumption || {};
        return result?.software_flow_completed === true &&
            ['EXECUTED_STRICT_PUBLIC_C',
                'EXECUTED_LEGACY_RECONSTRUCTED_PUBLIC_C'].includes(
                String(common.status || '').toUpperCase()) &&
            Number(common.frame_count || 0) > 0 &&
            Number(common.native_proof_count || 0) === Number(common.frame_count || 0) &&
            ['S0', 'S1', 'S2'].every(stage => Number(consumption[stage] || 0) > 0) &&
            boundaries.filter(item =>
                String(item?.status || '').includes('CANDIDATE')).length === 3;
    }

    async function runStageRegressionBackend(stageRequestOverride = null, sessionIdOverride = null) {
        const controller = stageFlowController();
        const sessionId = Number(sessionIdOverride || controller?.snapshot()?.sessionId ||
            state.selectedSessionId);
        if (!Number.isInteger(sessionId) || sessionId <= 0) {
            throw new Error('后台回归缺少本轮会话ID');
        }
        const request = stageRequestOverride
            ? JSON.parse(JSON.stringify(stageRequestOverride)) : stageCalibrationRequest();
        request.history_session_id = sessionId;
        /* 工作台只接收计数、门限、路径摘要和候选身份；逐帧模块详情由实时数据页承载。 */
        request.compact_response = true;
        const startedAt = performance.now();
        const cacheKey = stageRegressionCacheKey(sessionId, request);
        let result = state.stageRegressionCache.get(cacheKey) || null;
        const cacheHit = Boolean(result);
        setStageCalibrationStatus(cacheHit
            ? 'REGRESSION_CACHE / 正在复用同会话、同参数的公共C回归结果...'
            : 'REGRESSION_RUNNING / 后台一次执行数据整理、覆盖、门限和递归回放...');
        if (!result) {
            result = await API.tofPlatform.regressStageCalibrationPublicC(request);
            if (result?.success) rememberStageRegression(cacheKey, result);
        }
        if (!result?.success) throw new Error(result?.error || '后台分段回归失败');
        const common = result?.common_c || {};
        bindStageCandidateProfile(result);

        state.selectedSessionId = sessionId;
        state.stageCalibrationHistory = result;
        state.stageCalibrationPlan = result;
        state.stageLatestResult = result;
        const actualGroups = Number(result?.admission?.actual_complete_group_count ||
            result?.history?.actual_complete_group_count || 0);
        state.stageLatestRoute = {
            counts: { complete_groups: actualGroups },
            source: 'BACKEND_STAGE_REGRESSION',
        };
        syncStagePlanToMatrix(result.plan);
        renderStageCalibration(result);
        const admission = stageAdmissionView(result, state.stageLatestRoute);
        const elapsedMs = Math.max(0, Math.round(performance.now() - startedAt));
        const backendCacheHit = result?.regression_cache?.status === 'HIT';
        result.regression_execution = {
            mode: cacheHit ? 'FRONTEND_MEMORY_CACHE' :
                (backendCacheHit ? 'BACKEND_IDENTITY_CACHE' : 'BACKEND_PUBLIC_C_COMPUTE'),
            cache_hit: cacheHit || backendCacheHit, session_id: sessionId, elapsed_ms: elapsedMs,
            ui_route_queries: 0, automatic_tab_switches: 0,
        };
        if ($('tof-stage-session-hint')) $('tof-stage-session-hint').textContent =
            '会话 #' + sessionId + ' / ' +
            (cacheHit ? '页面缓存' : (backendCacheHit ? '后端缓存复用' : '公共C首次计算')) +
            ' ' + elapsedMs + 'ms';
        const publicCReady = stagePublicCReady(result);
        if (!publicCReady) throw new Error(
            '公共C返回结果不完整：必须包含三段Pipeline消费、逐帧原生证明和3条门限候选');
        const legacyReconstructed = String(common.status || '').toUpperCase() ===
            'EXECUTED_LEGACY_RECONSTRUCTED_PUBLIC_C';
        setStageCalibrationStatus(legacyReconstructed
            ? 'REGRESSION_DONE / H1_LEGACY_RECONSTRUCTED；旧三段原始波形已进入当前公共C，参数身份为重建且不可发布'
            : 'REGRESSION_DONE / D1_PUBLIC_C；三段原始波形已进入当前公共C，候选不可发布',
            'good');
        appendStageRunLog((cacheHit || backendCacheHit ? '复用回归结果' : '后台回归完成') + '：会话 #' +
            sessionId + '，完整三段组 ' + actualGroups + '，耗时 ' + elapsedMs +
            'ms；当前公共C三段Pipeline已消费，候选3/3已生成', 'good');
        appendStageRunLog('Profile来源：' +
            String(result?.common_c?.authority_profile_source || 'UNKNOWN') +
            '；本阶段只验证桌面公共C，不发布Profile', 'good');
        if (legacyReconstructed) appendStageRunLog(
            '旧会话适配：实际波形/累加/freq_raw来自数据库；窗口、坐标和Profile来自明确的Legacy i2重建基线，不冒充采集时同帧身份',
            'warn');
        return result;
    }

    async function analyzeStageRound(stageRequestOverride = null, expectedJobId = null) {
        const controller = stageFlowController();
        if (controller?.snapshot()?.displayPage !== 'tof_training_platform' ||
                (window.App || (typeof App !== 'undefined' ? App : null))?.currentPageName !== 'tof_training_platform') {
            await controller?.navigate('tof_training_platform', '采集完成，返回训练平台执行后台回归', expectedJobId);
        }
        setStageFlowStep('organize', '后台一键回归：整理、覆盖、门限训练和递归回放一次完成',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        const diagnostic = await runStageRegressionBackend(stageRequestOverride,
            controller?.snapshot()?.sessionId || state.selectedSessionId);

        const boundaryCount = (diagnostic?.stage_gate_boundaries || []).filter(item =>
            String(item?.status || '').includes('CANDIDATE')).length;
        if (boundaryCount !== 3) {
            throw new Error('只形成 ' + boundaryCount + '/3 条边界；缺少波形处理特征或临界点数据');
        }
        if (!Array.isArray(diagnostic?.recursive_h1) || !diagnostic.recursive_h1.length) {
            throw new Error('后端未返回可追溯的递归选段路径');
        }
        setStageFlowStep('compare', '后台回归完成，记录本轮并与当前最佳轮比较',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        return diagnostic;
    }

    function slipwayStatusConnected(status) {
        return !!(status?.connected || status?.is_connected || status?.status?.connected ||
            status?.data?.connected || status?.slipway?.connected);
    }

    async function requireLiveStageResources() {
        const blockers = [];
        if (!window.DeviceToolbar || typeof DeviceToolbar.i2BiasWriteAll !== 'function') {
            blockers.push('三段电压工具未加载');
        }
        try {
            if (window.DeviceHub && typeof DeviceHub.refreshSerialReady === 'function') {
                await DeviceHub.refreshSerialReady();
            } else if (window.DeviceHub && typeof DeviceHub.refresh === 'function') {
                await DeviceHub.refresh();
            }
        } catch (error) {
            blockers.push('串口状态刷新失败：' + (error?.message || String(error)));
        }
        const serialConnected = !!(window.DeviceHub &&
            typeof DeviceHub.isSerialConnected === 'function' && DeviceHub.isSerialConnected());
        if (!serialConnected) blockers.push('串口未连接，不能调电压和采集波形');

        if (window.DeviceHub?.simulationEnabled) {
            blockers.push('设备中心仍处于仿真模式；真实闭环请关闭仿真，或改用“仿真演练”');
        }
        let slipwayConnected = false;
        let slipwayStatus = null;
        try {
            if (window.DeviceHub && typeof DeviceHub.isSlipwayConnected === 'function') {
                slipwayConnected = !!DeviceHub.isSlipwayConnected();
            }
            if (window.API?.slipway?.getStatus) {
                slipwayStatus = await API.slipway.getStatus();
                slipwayConnected = slipwayConnected || slipwayStatusConnected(slipwayStatus);
            }
        } catch (error) {
            blockers.push('滑台状态查询失败：' + (error?.message || String(error)));
        }
        if (!slipwayConnected) blockers.push('滑台未连接，不能自动移动距离点');
        const resetDone = slipwayStatus?.reset_done ?? window.SlipwayPage?.slipwayResetDone;
        if (slipwayConnected && resetDone !== true) {
            blockers.push('滑台尚未确认复位（reset_done=true）');
        }

        let rotaryConnected = false;
        try {
            if (window.DeviceHub && typeof DeviceHub.isRotaryConnected === 'function') {
                rotaryConnected = !!DeviceHub.isRotaryConnected();
            }
            if (window.API?.slipway?.rotaryGetStatus) {
                const rotaryStatus = await API.slipway.rotaryGetStatus();
                rotaryConnected = rotaryConnected || !!rotaryStatus?.connected;
            }
        } catch (error) {
            blockers.push('转靶状态查询失败：' + (error?.message || String(error)));
        }
        if (!rotaryConnected) blockers.push('转靶未连接，不能按反射率执行试验矩阵');
        if (blockers.length) throw new Error(blockers.join('；'));
        appendStageRunLog('实时资源预检通过：串口、电压工具、滑台、转靶和复位状态均可用；会话由原滑台页新建', 'good');
        stageToast('实时资源预检通过，开始自动闭环', 'success', 1800);
    }

    async function executeAutomaticLiveRound(stageRequest, expectedJobId) {
        const controller = stageFlowController();
        await requireLiveStageResources();
        await controller?.checkpoint(expectedJobId);
        const preparation = await prepareLiveCaptureInPlace(stageRequest);
        const executionContext = preparation.executionContext;
        const jobId = executionContext.jobId;
        await assertStageExecutionContext(executionContext, true);
        setStageFlowStep('calibration', '展开三段电压工具，执行标定并等待六路F8回执',
            'tof_training_platform', jobId);
        await controller?.checkpoint(jobId);
        await assertStageExecutionContext(executionContext, true);
        await runVoltageCalibrationVisible({ confirm: false });
        await controller?.checkpoint(jobId);

        setStageFlowStep('capture', '跳转滑台测试页并执行反射率×距离×强制S0/S1/S2矩阵',
            'tof_training_platform', jobId);
        await controller?.checkpoint(jobId);
        await assertStageExecutionContext(executionContext, true);
        await controller?.navigate('slipway', '滑台测试正在执行冻结的三段矩阵', jobId);
        await controller?.checkpoint(jobId);
        await assertStageExecutionContext(executionContext, false);
        await runLiveCaptureVisible(preparation);
        await controller?.checkpoint(jobId);
        try {
            await window.DebugMeasurePanel?.openSession?.(
                state.selectedSessionId, 'slipway_aaee', { follow: true });
            appendStageRunLog('已打开实时数据面板并筛选当前滑台三段会话', 'good');
        } catch (error) {
            appendStageRunLog('采集已完成，但实时面板打开失败：' + (error?.message || String(error)), 'bad');
        }
        await controller?.navigate('tof_training_platform', '采集完成，返回训练平台', jobId);
        await controller?.checkpoint(jobId);
        await assertStageExecutionContext(executionContext, true);
    }

    function localSimulationMatrixResult(stageRequest, reason = '') {
        const reflectances = Array.isArray(stageRequest?.reflectances) ? stageRequest.reflectances : [];
        const positions = ['s0', 's1', 's2'].flatMap(key =>
            Array.isArray(stageRequest?.stages?.[key]?.points_mm) ? stageRequest.stages[key].points_mm : []);
        const unique = [...new Set(positions)].sort((a, b) => a - b);
        const repeat = Math.max(1, Number(stageRequest?.repeat_count) || 1);
        const truthGroups = [];
        unique.forEach(position => {
            reflectances.forEach(reflectance => {
                for (let index = 0; index < repeat; index += 1) {
                    const groupId = 'SIM_' + position + 'MM_' + reflectance + 'P_R' + (index + 1);
                    truthGroups.push({
                        truth_group_id: groupId, repeat_id: 'R' + (index + 1),
                        planned_position_mm: position, planned_target_mm: position,
                        planned_reflectance_percent: reflectance, synthetic: true,
                        stages: [0, 1, 2].map(stageId => ({
                            stage_id: stageId, stage_name: 'S' + stageId,
                            accepted: true, provenance: 'LOCAL_SIMULATION_ONLY',
                        })),
                    });
                }
            });
        });
        return {
            success: true, status: 'LOCAL_SIMULATION_COMPLETED', synthetic: true,
            simulation_source: 'LOCAL_UI_ONLY', backend_api_status: 'NOT_REQUESTED',
            backend_api_reason: reason || '尚未提供可校验的 Profile，未调用后端矩阵仿真 API',
            task_package_ready: true, dry_run_package_id: 'LOCAL_SIM_' + Date.now(),
            truth_groups: truthGroups, group_results: truthGroups,
            matrix_summary: {
                positions_mm: unique, reflectances_percent: reflectances, repeat_count: repeat,
                truth_group_count: truthGroups.length, command_intent_count: truthGroups.length * 3,
            },
            qualification: { T1: 'SYNTHETIC_ONLY', V1: 'NOT_RUN', F1: 'NOT_RUN' },
            command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
            production_database_written: false, release_eligible: false, flash_written: false,
            issues: [{
                code: 'LOCAL_SIMULATION_ONLY', path: 'tof_stage_flow',
                detail: '仅验证UI和状态机跳转；未连接设备、未写数据库、未训练门限',
            }],
        };
    }

    function recordStageSimulationRound(simResult, stageRequest, expectedJobId) {
        const roundIndex = Math.max(1, Number(stageFlowController()?.snapshot()?.roundIndex) || 1);
        const groups = Array.isArray(simResult?.group_results) && simResult.group_results.length
            ? simResult.group_results.length : (Array.isArray(simResult?.truth_groups) ? simResult.truth_groups.length : 0);
        const commandCount = Number(simResult?.matrix_summary?.command_intent_count ||
            simResult?.matrix_summary?.stage_command_intent_count || groups * 3 || 0);
        const backendSimulation = simResult?.simulation_source === 'BACKEND_API';
        const backendStatus = String(simResult?.backend_api_status ||
            (backendSimulation ? simResult?.status : 'NOT_REQUESTED'));
        const contextKey = JSON.stringify({ source: 'simulation', executionMode: 'simulation', request: stageRequest });
        const record = {
            roundIndex, sessionId: null, sessionLabel: 'SIM / 无真实会话',
            ldText: ['s0', 's1', 's2'].map(key => key.toUpperCase() + ' ' +
                stageRequest.stages[key].candidate_ld_vbr).join(' / '),
            metrics: {
                coverageRate: null, totalPoints: 0, usablePoints: 0, completeGroups: groups,
                routeCompleteGroups: groups, boundaryCount: 0, trainingBoundaryCount: 0,
                trainingQualified: false, simulationOnly: true, backendSimulation, backendStatus,
            },
            coverageText: 'SIM组=' + groups + ' / 命令=' + commandCount,
            thresholdText: backendSimulation ? '后端仿真不训练门限' : '本地演练不训练门限',
            improvementText: backendSimulation ? '后端矩阵仿真 / 无性能比较' : '页面流程演练 / 无性能比较',
            decision: backendSimulation
                ? 'BACKEND_API_SYNTHETIC：后端矩阵状态机已完成；未连接设备、未写数据库、未生成可发布参数'
                : 'LOCAL_UI_ONLY：仅页面跳转与状态演练；后端 API 已保留但本轮未调用',
            evidenceLevel: backendSimulation ? 'SYNTHETIC_BACKEND_API' : 'LOCAL_UI_ONLY',
            contextKey, createdAt: new Date().toISOString(),
        };
        const existing = state.stageRoundHistory.findIndex(item =>
            item.contextKey === contextKey && item.roundIndex === roundIndex);
        if (existing >= 0) state.stageRoundHistory.splice(existing, 1, record);
        else state.stageRoundHistory.push(record);
        state.stageRoundHistory = state.stageRoundHistory.slice(-50);
        state.stageBestRound = null;
        stageFlowController()?.setRound(roundIndex, state.stageBestRound, expectedJobId);
        persistStageRounds();
        renderStageRoundHistory();
        return record;
    }

    /*
     * 仿真请求在训练页一次性冻结：Profile、矩阵和三段组均来自当前 DOM。
     * 跳转到滑台页后 DOM 会卸载，后续只能消费这份冻结请求，不能重新拼接。
     */
    async function freezeStageSimulationContext(stageRequest, expectedJobId) {
        const dryRun = await buildSlipwayCaptureDryRunPackage();
        const ready = dryRun?.task_package_ready === true &&
            Array.isArray(dryRun.truth_groups) && dryRun.truth_groups.length > 0;
        if (!ready) {
            const issue = dryRun?.issues?.[0];
            return {
                source: 'LOCAL_UI_ONLY',
                reason: issue?.detail || '未提供可校验 Profile 或后端任务包未就绪',
            };
        }
        const context = {
            jobId: expectedJobId,
            source: 'BACKEND_API',
            dryRunPackageId: dryRun.dry_run_package_id || null,
            request: JSON.parse(JSON.stringify(buildSyntheticMatrixRequest())),
            stageRequest: JSON.parse(JSON.stringify(stageRequest)),
        };
        state.stageSimulationContext = context;
        appendStageRunLog('SIM_REQUEST_FROZEN / 后端矩阵仿真请求已冻结：' +
            (context.dryRunPackageId || '无任务包ID'), 'good');
        return context;
    }

    async function runStageSimulationRound(stageRequest, expectedJobId) {
        const controller = stageFlowController();
        await runVoltageCalibrationSimulation(expectedJobId);
        setStageFlowStep('capture', 'SIM：冻结三段矩阵请求，准备跳转滑台测试页',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        const simulationContext = await freezeStageSimulationContext(stageRequest, expectedJobId);
        setStageFlowStep('capture', simulationContext.source === 'BACKEND_API'
            ? 'SIM：已冻结后端矩阵请求，跳转滑台页执行仿真，不移动滑台'
            : 'SIM：无可校验 Profile，仅跳转滑台页演练页面流程，不调用后端矩阵 API',
        'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        await controller?.navigate('slipway', 'SIM：滑台矩阵演练，不移动设备', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        /*
         * 两条仿真路径刻意不混淆：
         * 1. 有可校验 Profile 时，必须走后端矩阵状态机；后端拒绝就停止。
         * 2. 没有 Profile 时，仅演练页面跳转，明确标记为 LOCAL_UI_ONLY。
         * 不能再把后端失败伪装成本地仿真完成。
         */
        let simResult;
        if (simulationContext.source === 'BACKEND_API') {
            simResult = await runCaptureMatrixSimulation(simulationContext.request);
            if (simResult?.simulation_source !== 'BACKEND_API' || simResult?.success !== true ||
                    String(simResult?.status || '').toUpperCase() !== 'COMPLETED') {
                throw new Error('后端矩阵仿真未完成：' +
                    (simResult?.issues?.[0]?.detail || simResult?.backend_api_status ||
                        simResult?.status || '未知失败'));
            }
            appendStageRunLog('SIM_BACKEND_DONE / 后端矩阵仿真 API 已完成，结果仅作 synthetic 控制验证', 'good');
        } else {
            const reason = simulationContext.reason;
            appendStageRunLog('SIM_LOCAL_ONLY / 后端矩阵 API 未调用：' + reason + '；仅演练页面流程', 'bad');
            simResult = localSimulationMatrixResult(stageRequest, reason);
            renderSlipwayDryRunPackage(simResult);
        }
        await controller?.navigate('tof_training_platform', 'SIM：仿真采集完成，返回训练平台', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        state.stageLastSimulation = {
            source: simResult?.simulation_source || 'LOCAL_UI_ONLY',
            backendApiStatus: simResult?.backend_api_status || 'NOT_REQUESTED',
        };
        setStageCalibrationStatus(state.stageLastSimulation.source === 'BACKEND_API'
            ? 'SIM_BACKEND_DONE / 后端矩阵状态机已完成；未连接设备、未写数据库'
            : 'SIM_LOCAL_DONE / 已完成页面流程演练；后端矩阵 API 未调用', 'warn');
        setStageFlowStep('organize', 'SIM：整理仿真矩阵结果；不读取历史会话、不写训练数据',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        setStageFlowStep('coverage', 'SIM：展示组级闭环结果；真实覆盖率等待历史或实机数据',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        setStageFlowStep('training', 'SIM：跳过门限训练；仿真数据不能生成归一化幅值/频率门限',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        setStageFlowStep('replay', 'SIM：回放控制状态，不冒充测距性能回归',
            'tof_training_platform', expectedJobId);
        await controller?.checkpoint(expectedJobId);
        setStageFlowStep('compare', 'SIM：记录本次演练，作为UI流程证据',
            'tof_training_platform', expectedJobId);
        const record = recordStageSimulationRound(simResult, stageRequest, expectedJobId);
        appendStageRunLog(record.decision, 'good');
        return { simResult, record };
    }

    async function beginManualLiveRound(stageRequest, expectedJobId) {
        const controller = stageFlowController();
        await requireLiveStageResources();
        await controller?.checkpoint(expectedJobId);
        const preparation = await prepareLiveCaptureInPlace(stageRequest);
        const executionContext = preparation.executionContext;
        await assertStageExecutionContext(executionContext, true);
        state.stageManualContext = {
            phase: 'calibration', preparation, executionContext,
            calibrationEvidence: 'RUNNING',
        };
        setStageFlowStep('calibration', '已打开三段电压工具；确认后执行标定并等待6/6及14/14读回',
            'tof_training_platform', executionContext.jobId);
        const calibration = await runVoltageCalibrationVisible({ confirm: true });
        state.stageManualContext.calibration = calibration;
        state.stageManualContext.phase = 'calibration_done';
        state.stageManualContext.calibrationEvidence = 'F8_6_OF_6_READBACK_14_OF_14';
        controller?.waitManual('calibration',
            '三段电压标定6/6、读回14/14完成；点击“继续手动流程”才进入滑台',
            'tof_training_platform', executionContext.jobId);
        setStageCalibrationStatus('WAIT_MANUAL / 电压标定6/6、读回14/14完成；尚未移动滑台', 'good');
        appendStageRunLog('手动单步第1步完成：电压标定与读回已证明；等待进入滑台', 'good');
    }

    async function continueManualStageFlow() {
        const controller = stageFlowController();
        const current = controller?.snapshot() || {};
        const manual = state.stageManualContext;
        if (!manual?.executionContext || manual.executionContext.jobId !== current.jobId) {
            throw new Error('手动任务冻结上下文已丢失，禁止用旧会话数据续跑');
        }
        await assertStageExecutionContext(manual.executionContext, current.currentStep !== 'capture_ready');
        if (current.currentStep === 'calibration') {
            manual.phase = 'capture_config';
            if (manual.calibrationEvidence !== 'F8_6_OF_6_READBACK_14_OF_14') {
                throw new Error('电压标定没有形成6/6完成和14/14读回证据，禁止进入滑台');
            }
            setStageFlowStep('capture', '跳转原滑台页并填入冻结的高级模式计划',
                'tof_training_platform', manual.executionContext.jobId);
            await controller?.navigate('slipway', '请在滑台页执行冻结矩阵和三段强制采集',
                manual.executionContext.jobId);
            await controller?.checkpoint(manual.executionContext.jobId);
            await assertStageExecutionContext(manual.executionContext, false);
            const ready = await runLiveCaptureVisible(manual.preparation, {
                configureOnly: true,
                onReady: () => controller?.waitManual('capture',
                    '高级计划与S0/S1/S2循环已核对；返回训练台点击“继续手动流程”才启动',
                    'slipway', manual.executionContext.jobId),
            });
            manual.capturePage = ready.page;
            manual.planEvidence = ready.evidence;
            manual.phase = 'capture_ready';
            controller?.waitManual('capture_ready',
                '高级计划与S0/S1/S2循环已核对；点击“继续手动流程”才启动滑台',
                'slipway', manual.executionContext.jobId);
            setStageCalibrationStatus('WAIT_MANUAL / 高级计划已核对；滑台尚未启动', 'good');
            appendStageRunLog('手动单步第2步完成：高级模式、离散点和三段循环已核对；startTest=0', 'good');
            return;
        }
        if (current.currentStep === 'capture_ready') {
            if (!manual.planEvidence || manual.planEvidence.capture_mode !==
                    manual.executionContext.captureMode) {
                throw new Error('高级计划核对证据丢失，禁止启动滑台');
            }
            manual.phase = 'capture';
            setStageFlowStep('capture', '启动原滑台高级计划：每个位置循环采集S0/S1/S2',
                'slipway', manual.executionContext.jobId);
            const capture = await runLiveCaptureVisible(manual.preparation, { page: manual.capturePage });
            manual.capture = capture;
            if (manual.executionContext.captureMode !== 's0s1s2') {
                await controller?.navigate('tof_training_platform',
                    '诊断采集完成，返回训练平台', manual.executionContext.jobId);
                const decision = 'DIAGNOSTIC_CAPTURE_COMPLETED / 已保存' +
                    manual.executionContext.captureMode.toUpperCase() +
                    '诊断数据；非完整三段，不进入门限训练';
                setStageCalibrationStatus(decision, 'warn');
                appendStageRunLog(decision, 'warn');
                controller?.complete(null, decision, manual.executionContext.jobId);
                state.stageManualContext = null;
                return;
            }
            const result = await analyzeStageRound(
                manual.executionContext.stageRequest, manual.executionContext.jobId);
            const decision = result?.training_qualified === true
                ? '手动轮数据已证明且训练准入通过；仍等待独立验证与人工同步'
                : '手动轮新增三段组已证明，但训练准入未通过；只记录诊断和复采依据';
            recordStageRound(result, decision, manual.executionContext.stageRequest,
                manual.executionContext.jobId);
            controller?.complete(state.stageBestRound, decision, manual.executionContext.jobId);
            state.stageManualContext = null;
            appendStageRunLog(decision, result?.training_qualified === true ? 'good' : 'bad');
            return;
        }
        throw new Error('当前没有可继续的手动外部步骤');
    }

    async function runStageOneClick() {
        if (state.stageOneClickBusy) {
            stageToast('正在执行，请勿重复点击', 'warning', 2000);
            return;
        }
        const controller = stageFlowController();
        if (!controller) {
            const message = '跨页面状态控制器未加载，自动闭环不能启动';
            setStageCalibrationStatus('FLOW_BLOCKED / ' + message, 'bad');
            appendStageRunLog(message, 'bad');
            stageToast(message, 'warning', 4500);
            return;
        }
        const current = controller.snapshot();
        let expectedJobId = current.jobId || null;
        state.stageOneClickBusy = true;
        renderStageFlowState(current);
        try {
            const simulation = state.stageExecutionMode === 'simulation';
            if (!simulation && state.stageDataSource !== 'live') {
                selectStageDataSource('live');
                appendStageRunLog('自动/手动入口已切换为实时新采；历史数据请使用左侧“回归当前数据”');
            }
            const startingText = current.status === 'WAIT_MANUAL' ? '继续手动闭环流程...' :
                simulation ? '开始仿真演练：验证跳页、状态和记录...' :
                    state.stageDataSource === 'live' ? '开始检查实时闭环前置条件...' : '开始只读历史/验证回放...';
            setStageCalibrationStatus('FLOW_STARTING / ' + startingText);
            stageToast(startingText, 'info', 2200);
            if (current.status === 'WAIT_MANUAL') {
                await continueManualStageFlow();
                return;
            }
            state.stageRunLog = [];
            state.stageLatestResult = null;
            state.stageLatestRoute = null;
            state.stageLatestCapture = null;
            if (!simulation) {
                /* 实时任务必须从空会话开始；真正的ID由原滑台页创建后回绑。 */
                state.selectedSessionId = null;
                state.selectedSession = null;
                state.sessionRouteSummary = null;
                if ($('tof-stage-history-session')) $('tof-stage-history-session').value = '';
                if ($('tof-stage-session-hint')) $('tof-stage-session-hint').textContent =
                    '自动实机会新建；历史回归从左侧选择';
                persistSessionContext();
            }
            const initialRequest = stageCalibrationRequest();
            const nextRound = 1;
            const startedFlow = controller.start({
                dataSource: state.stageDataSource, executionMode: state.stageExecutionMode,
                sessionId: null, maxRounds: 5, roundIndex: nextRound,
            });
            expectedJobId = startedFlow.jobId;
            appendStageRunLog((simulation ? '锁定仿真演练；无需会话' :
                '锁定实时新采任务；会话将由原滑台页建立') +
                '；数据来源=' + stageDataModeLabel(startedFlow) + '；执行方式=' + stageExecutionLabel());

            while (true) {
                const roundRequest = stageCalibrationRequest();
                setStageFlowStep('parameter', '确认初始硬件参数、物理盲区和自动等距关键边界',
                    'tof_training_platform', expectedJobId);
                await buildStageCalibrationPlan(true, roundRequest);
                appendStageRunLog('参数与计划已冻结；物理盲区不进入采集矩阵', 'good');

                if (simulation) {
                    const outcome = await runStageSimulationRound(roundRequest, expectedJobId);
                    controller.complete(null, outcome.record.decision, expectedJobId);
                    stageToast(outcome.simResult?.simulation_source === 'BACKEND_API'
                        ? '后端矩阵仿真完成：未写设备/未写库'
                        : '本地流程演练完成：后端 API 未调用', 'success', 4500);
                    break;
                } else if (state.stageDataSource !== 'live') {
                    setStageFlowStep('calibration', 'SKIP：历史/验证数据不执行电压标定',
                        'tof_training_platform', expectedJobId);
                    await controller.checkpoint(expectedJobId);
                    setStageFlowStep('capture', 'SKIP：历史/验证数据不移动滑台、不采集、不写数据库',
                        'tof_training_platform', expectedJobId);
                    await controller.checkpoint(expectedJobId);
                } else if (state.stageExecutionMode === 'manual') {
                    await beginManualLiveRound(roundRequest, expectedJobId);
                    return;
                } else {
                    await executeAutomaticLiveRound(roundRequest, expectedJobId);
                }
                if (state.stageDataSource === 'live' && roundRequest.capture_mode !== 's0s1s2') {
                    const decision = 'DIAGNOSTIC_CAPTURE_COMPLETED / 已保存' +
                        roundRequest.capture_mode.toUpperCase() +
                        '诊断数据；非完整三段，不进入门限训练';
                    setStageCalibrationStatus(decision, 'warn');
                    appendStageRunLog(decision, 'warn');
                    controller.complete(null, decision, expectedJobId);
                    stageToast('诊断采集完成；未进入三段门限训练', 'warning', 4200);
                    break;
                }

                const result = await analyzeStageRound(roundRequest, expectedJobId);
                const historical = state.stageDataSource !== 'live';
                const covered = stageCoverageSatisfied(result);
                const candidate = nextStageLdCandidate(result);
                const round = controller.snapshot().roundIndex;
                let decision;
                if (historical) {
                    decision = result?.training_qualified === true
                        ? '只读诊断流程完成且训练准入通过；仍不调压、不发布，等待独立验证'
                        : '只读诊断流程完成但训练准入未通过；不调压、不发布，只保留字段候选和复采依据';
                } else if (covered) {
                    decision = '三段覆盖与三条边界满足本轮规则；等待独立验证和人工同步';
                } else if (!candidate) {
                    decision = '覆盖未闭合，后端未提供机器可证明的下一轮LD；停止且不猜测步长';
                } else if (round >= 5) {
                    decision = '已达到最多5轮；保留最佳轮并停止';
                } else {
                    decision = '采用后端合法LD候选进入下一轮真实标定和复采';
                }
                recordStageRound(result, decision, roundRequest, expectedJobId);
                appendStageRunLog(decision,
                    covered || (historical && result?.training_qualified === true) ? 'good' : 'bad');

            if (historical || covered || round >= 5) {
                    controller.complete(state.stageBestRound, decision, expectedJobId);
                    stageToast('分段策略闭环完成：' + decision,
                        (covered || (historical && result?.training_qualified === true)) ? 'success' : 'warning', 4500);
                    break;
                }
                if (!candidate) {
                    controller.fail(new Error('WAIT_LD_CANDIDATE / ' + decision), expectedJobId);
                    break;
                }
                applyNextStageLdCandidate(candidate);
                controller.setRound(round + 1, state.stageBestRound, expectedJobId);
            }
        } catch (error) {
            controller.fail(error, expectedJobId);
            stageBlock('自动闭环停止：' + (error?.message || String(error)), 'bad');
            try {
                if (controller.snapshot().jobId === expectedJobId &&
                        (window.App || (typeof App !== 'undefined' ? App : null))?.currentPageName !== 'tof_training_platform') {
                    await controller.navigate('tof_training_platform',
                        '流程阻塞，返回训练平台查看原因', expectedJobId);
                }
            } catch (navigateError) {}
        } finally {
            state.stageOneClickBusy = false;
            const finalState = controller.snapshot();
            if (finalState.jobId === expectedJobId && finalState.status !== 'WAIT_MANUAL') {
                discardStageExecutionContext('', false);
            }
            renderStageFlowState(finalState);
        }
    }

    function selectStageDataSource(source) {
        if (!['live', 'history', 'validation'].includes(source)) source = 'history';
        state.stageDataSource = source;
        /* 明确切回实时新采时退出历史结果查看；回归 finally 的直接恢复不触发本规则。 */
        if (source === 'live') state.stageRoundViewContextKey = null;
        state.selectedDatasetRole = source === 'validation' ? 'VALIDATE' : 'TRAIN';
        document.querySelectorAll('[data-tof-data-source]').forEach(button => {
            const selected = button.dataset.tofDataSource === source;
            button.setAttribute('aria-selected', selected ? 'true' : 'false');
            button.classList.toggle('active', selected);
        });
        if ($('tof-stage-exec-source')) $('tof-stage-exec-source').value = source;
        stageFlowController()?.configure({
            dataSource: source, executionMode: state.stageExecutionMode,
            sessionId: state.selectedSessionId,
        });
        renderStageFlowState();
        persistSessionContext();
        refreshTrainingSessions();
    }

    function selectStageExecutionMode(mode) {
        state.stageExecutionMode = ['auto', 'manual', 'simulation'].includes(mode) ? mode : 'auto';
        if (state.stageExecutionMode !== 'simulation' && state.stageDataSource !== 'live') {
            selectStageDataSource('live');
        }
        if ($('tof-stage-exec-mode')) $('tof-stage-exec-mode').value = state.stageExecutionMode;
        stageFlowController()?.configure({
            dataSource: state.stageDataSource, executionMode: state.stageExecutionMode,
            sessionId: state.selectedSessionId,
        });
        renderStageFlowState();
        persistSessionContext();
    }

    function toggleStageLayer(id, visible) {
        const target = $(id);
        if (target) target.hidden = !visible;
    }

    function openStageConfig() {
        const slot = $('tof-stage-config-slot');
        if (!slot) return;
        if (!state.stageAdvancedMounts.length) {
            const resources = [
                $('tof-profile-validation-section'),
                $('tof-slipway-dry-run-status')?.closest('.tof-section'),
            ].filter(Boolean);
            state.stageAdvancedMounts = resources.map(node => ({
                node, parent: node.parentElement, next: node.nextSibling,
            }));
            resources.forEach(node => {
                node.classList.remove('is-subtab-hidden');
                slot.appendChild(node);
            });
        }
        toggleStageLayer('tof-stage-config-drawer', true);
    }

    function closeStageConfig() {
        for (const mount of state.stageAdvancedMounts.slice().reverse()) {
            if (!mount?.node || !mount?.parent) continue;
            if (mount.next && mount.next.parentElement === mount.parent) {
                mount.parent.insertBefore(mount.node, mount.next);
            } else {
                mount.parent.appendChild(mount.node);
            }
        }
        state.stageAdvancedMounts = [];
        toggleStageLayer('tof-stage-config-drawer', false);
        applySubtabVisibility('capture-admission', state.activeSubtabs['capture-admission']);
    }

    function openExistingModule(pageName) {
        const app = window.App || (typeof App !== 'undefined' ? App : null);
        if (app && typeof app.navigate === 'function') app.navigate(pageName);
        else if (typeof window.switchPage === 'function') window.switchPage(pageName);
        else setStageProgress(0, '当前独立页面无法导航；请从统一上位机打开“' + pageName + '”模块。');
    }

    async function openVoltageCalibrationTools() {
        if (window.DeviceToolbar) {
            if (typeof DeviceToolbar.openI2BiasPanel === 'function') {
                const result = await DeviceToolbar.openI2BiasPanel();
                appendStageRunLog('已打开工具栏“机型控制 / 三段电压配置”，F8回包路由已就绪', 'good');
                return result;
            }
            if (!DeviceToolbar.visible) DeviceToolbar.toggle();
            await DeviceToolbar.refreshCompetitorControls?.();
            DeviceToolbar.switchTab?.('competitor');
            appendStageRunLog('已打开现有机型控制工具；自动流程状态保持');
            return { success: true, legacy: true };
        }
        openExistingModule('calibration');
        throw new Error('全局机型控制工具未加载');
    }

    async function openLiveSessionData() {
        if (!state.selectedSessionId) {
            if (window.DebugMeasurePanel?.show) {
                DebugMeasurePanel.show();
                appendStageRunLog('已打开实时数据浮窗；当前未绑定会话，实时采集后会显示最新数据', 'good');
                stageToast('已打开实时数据浮窗，当前未绑定会话', 'info', 2200);
                return;
            }
            appendStageRunLog('实时面板模块未加载，且当前没有可预览会话', 'bad');
            stageToast('实时面板模块未加载', 'warning', 3000);
            return;
        }
        if (state.sessionPreviewBusy) return;
        if (window.DebugMeasurePanel?.openSession) {
            const frozenSessionId = Number(state.selectedSessionId);
            const button = $('tof-session-preview');
            const oldLabel = button?.textContent || '预览选中数据';
            state.sessionPreviewBusy = true;
            if (button) button.textContent = '正在打开…';
            updateSelectedSessionActions();
            try {
                await DebugMeasurePanel.openSession(
                    frozenSessionId, 'slipway_aaee', { follow: false });
                appendStageRunLog('已单次加载会话 #' + frozenSessionId +
                    ' 的滑台AAEE数据；需要更新时请在面板内手动刷新', 'good');
            } catch (error) {
                appendStageRunLog('实时数据打开失败：' + (error?.message || String(error)), 'bad');
            } finally {
                state.sessionPreviewBusy = false;
                if (button) button.textContent = oldLabel;
                updateSelectedSessionActions();
            }
        } else if (window.DebugMeasurePanel?.show) {
            DebugMeasurePanel.show();
            appendStageRunLog('实时面板已打开，但当前版本不能自动筛选会话', 'bad');
        } else {
            appendStageRunLog('实时面板模块未加载', 'bad');
        }
    }

    function syncStagePlanToMatrix(plan) {
        if (!plan) return;
        if ($('tof-matrix-positions')) $('tof-matrix-positions').value = (plan.unique_positions_mm || []).join(', ');
        if ($('tof-matrix-reflectances')) $('tof-matrix-reflectances').value = (plan.reflectances || []).join(', ');
        if ($('tof-matrix-repeats')) $('tof-matrix-repeats').value = String(plan.repeat_count || 1);
    }

    async function buildStageCalibrationPlan(strict = false, requestOverride = null) {
        try {
            const request = requestOverride
                ? JSON.parse(JSON.stringify(requestOverride)) : stageCalibrationRequest();
            request.history_session_id = state.stageDataSource === 'live'
                ? null : state.selectedSessionId;
            setStageCalibrationStatus('正在校验物理盲区和三段自动等距计划...');
            const result = await API.tofPlatform.buildStageCalibrationPlan(request);
            if (!result?.success) throw new Error(result?.error || '自动等距计划生成失败');
            state.stageCalibrationPlan = result;
            syncStagePlanToMatrix(result.plan);
            renderStageCalibration(result);
            setStageCalibrationStatus('PLAN_READY / 已排除物理盲区；已同步到下方三段采集矩阵', 'good');
            return result;
        } catch (error) {
            setStageCalibrationStatus('PLAN_BLOCKED / ' + (error?.message || String(error)), 'bad');
            if (strict) throw error;
            return null;
        }
    }

    async function diagnoseStageCalibrationHistory(strict = false, requestOverride = null) {
        try {
            requireSelectedSession();
            return await runStageRegressionBackend(requestOverride, state.selectedSessionId);
        } catch (error) {
            const message = error?.message || String(error);
            setStageCalibrationStatus('PUBLIC_C_REGRESSION_BLOCKED / ' + message, 'bad');
            renderStagePublicCExecution(null, message);
            if (strict) throw error;
            return null;
        }
    }

    async function regressSelectedSession() {
        if (state.sessionRegressionBusy) return;
        const button = $('tof-session-regress');
        const oldLabel = button?.textContent || '一键回归选中数据';
        let frozenSession = null;
        let frozenSessionId = null;
        try {
            frozenSession = requireSelectedSession();
            frozenSessionId = sessionIdOf(frozenSession);
            if (!frozenSessionId || frozenSessionId !== Number(state.selectedSessionId)) {
                throw new Error('左侧选中会话身份不一致，请重新选择后回归');
            }
        } catch (error) {
            appendStageRunLog('当前数据回归失败：' + (error?.message || String(error)), 'bad');
            stageToast(error?.message || String(error), 'warning', 3200);
            return;
        }
        state.sessionRegressionBusy = true;
        state.regressionSessionId = frozenSessionId;
        if (button) button.textContent = '正在回归…';
        updateSelectedSessionActions();
        const previousSource = state.stageDataSource;
        try {
            /* 回归按钮独立决定只读数据角色，不改变“一键自动执行=实时新采”的入口语义。 */
            state.stageDataSource = explicitSessionRole(frozenSession) === 'VALIDATE'
                ? 'validation' : 'history';
            appendStageRunLog('锁定左侧选中数据并提交后台一键回归：' +
                sessionLabelOf(frozenSession));
            /* 显式传入点击瞬间冻结的会话号，不再从可变化的页面状态二次取值。 */
            const result = await runStageRegressionBackend(null, frozenSessionId);
            const completeGroups = Number(result?.admission?.actual_complete_group_count ||
                result?.history?.actual_complete_group_count || 0);
            const boundaries = (result?.stage_gate_boundaries || []).filter(item =>
                String(item?.status || '').includes('CANDIDATE')
            ).length;
            const admission = stageAdmissionView(result);
            const publicCReady = stagePublicCReady(result);
            appendStageRunLog('当前数据回归执行完成：路由完整组 ' + completeGroups +
                '；本次实际组 ' + admission.actualGroups + '；公共C候选 ' + boundaries +
                '/3；正式发布资格=' + (admission.trainingQualified ? '通过' : '未通过') +
                '；桌面公共C证据=' + (publicCReady ? '完整' : '不完整'),
            publicCReady ? 'good' : 'bad');
            recordStageRound(
                result,
                '历史同帧三段波形已进入当前公共C；三条门限为桌面候选，禁止发布',
                null,
                null
            );
            /* 结果已先完整渲染到2/3/4三个子Tab；完成后按用户工作顺序打开门限页。 */
            activateWorkbenchSubtab('capture-admission', 'training', false, true);
            setStageProgress(5, '回归完成：已更新覆盖分析、三条门限候选和闭环记录；当前显示门限页。', [1, 2]);
            stageToast('回归完成，已打开“3 门限训练与同步”', 'success', 3200);
        } catch (error) {
            const message = error?.message || String(error);
            setStageCalibrationStatus('PUBLIC_C_REGRESSION_BLOCKED / ' + message, 'bad');
            renderStagePublicCExecution(null, message);
            appendStageRunLog('当前数据回归失败：' + message, 'bad');
            stageToast(message, 'warning', 4200);
        } finally {
            state.stageDataSource = previousSource;
            state.regressionSessionId = null;
            renderStageFlowState();
            renderSessionList();
            persistSessionContext();
            state.sessionRegressionBusy = false;
            if (button) button.textContent = oldLabel;
            updateSelectedSessionActions();
        }
    }

    function exportStageRoundHistory() {
        const contextKey = stageRoundDisplayContextKey();
        const payload = {
            schema_version: 1,
            exported_at: new Date().toISOString(),
            source: state.stageDataSource,
            context_key: contextKey,
            best_round: state.stageBestRound,
            rounds: stageRoundsForContext(contextKey),
            safety: { flash_written: false, firmware_modified: false, release_eligible: false },
        };
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = 'tof-stage-rounds-' + new Date().toISOString().replace(/[:.]/g, '-') + '.json';
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
        appendStageRunLog('已导出分段闭环记录；导出文件不包含波形和设备写入动作', 'good');
    }

    function bindEvents() {
        if (state.bound) return;
        state.bound = true;
        $('tof-run-synthetic')?.addEventListener('click', runSynthetic);
        $('tof-stage-calibration-build')?.addEventListener('click', () => buildStageCalibrationPlan(false));
        $('tof-stage-calibration-history')?.addEventListener('click', () => diagnoseStageCalibrationHistory(false));
        $('tof-stage-one-click')?.addEventListener('click', runStageOneClick);
        $('tof-stage-exec-source')?.addEventListener('change', event => selectStageDataSource(event.currentTarget.value));
        $('tof-stage-exec-mode')?.addEventListener('change', event => selectStageExecutionMode(event.currentTarget.value));
        $('tof-stage-pause')?.addEventListener('click', () => {
            const controller = stageFlowController();
            const status = controller?.snapshot()?.status;
            if (['PAUSE_PENDING', 'PAUSED'].includes(status)) controller?.resume();
            else controller?.requestPause();
        });
        $('tof-stage-stop')?.addEventListener('click', () => {
            const controller = stageFlowController();
            const waitingManual = controller?.snapshot()?.status === 'WAIT_MANUAL';
            controller?.requestStop();
            const waiter = state.stageCaptureWaiter;
            if (waiter) {
                Promise.resolve(window.SlipwayPage?.stopTest?.()).catch(() => {});
                waiter.cancel('用户停止滑台采集');
            } else if (waitingManual) {
                discardStageExecutionContext('用户停止手动闭环；冻结请求与一次性授权已销毁', false);
                controller?.fail(new Error('用户停止手动闭环'));
            }
        });
        $('tof-stage-open-voltage')?.addEventListener('click', () => {
            openVoltageCalibrationTools().catch(error => {
                const message = error?.message || String(error);
                appendStageRunLog('机型控制打开失败：' + message, 'bad');
                setStageCalibrationStatus('VOLTAGE_TOOL_BLOCKED / ' + message, 'bad');
                stageToast('机型控制打开失败：' + message, 'error', 4200);
            });
        });
        $('tof-stage-open-slipway')?.addEventListener('click', () => openExistingModule('slipway'));
        $('tof-stage-open-live-data')?.addEventListener('click', openLiveSessionData);
        $('tof-stage-show-config')?.addEventListener('click', openStageConfig);
        $('tof-stage-show-params')?.addEventListener('click', () => toggleStageLayer('tof-stage-param-dialog', true));
        $('tof-stage-coverage-metric')?.addEventListener('change', () => renderStageCoverageGrid(state.stageLatestResult));
        $('tof-stage-export-history')?.addEventListener('click', exportStageRoundHistory);
        for (const id of STAGE_INPUT_PREFERENCE_IDS) {
            const remember = () => {
                persistStageInputPreferences();
                if (STAGE_POINT_PREFERENCE_IDS.includes(id)) refreshStagePointPreview();
            };
            $(id)?.addEventListener('input', remember);
            $(id)?.addEventListener('change', remember);
        }
        document.querySelectorAll('[data-tof-stage-close]').forEach(button => button.addEventListener('click', closeStageConfig));
        document.querySelectorAll('[data-tof-param-close]').forEach(button => button.addEventListener('click', () => toggleStageLayer('tof-stage-param-dialog', false)));
        document.querySelectorAll('[data-tof-data-source]').forEach(button => button.addEventListener('click', () => selectStageDataSource(button.dataset.tofDataSource)));
        $('tof-session-refresh')?.addEventListener('click', refreshTrainingSessions);
        $('tof-session-preview')?.addEventListener('click', openLiveSessionData);
        $('tof-session-regress')?.addEventListener('click', regressSelectedSession);
        let sessionSearchTimer = null;
        $('tof-session-search')?.addEventListener('input', () => {
            clearTimeout(sessionSearchTimer);
            sessionSearchTimer = setTimeout(renderSessionList, 160);
        });
        $('tof-session-list')?.addEventListener('click', event => {
            const button = event.target.closest('[data-tof-session-id]');
            if (button) selectTrainingSession(button.dataset.tofSessionId, { loadRoute: false });
        });
        $('tof-scan-i2-data')?.addEventListener('click', scanI2Data);
        $('tof-check-capture-contract')?.addEventListener('click', checkCaptureContract);
        $('tof-validate-profile')?.addEventListener('click', validateProfileSnapshot);
        $('tof-build-firmware-profile-export')?.addEventListener('click', buildFirmwareProfileExport);
        $('tof-firmware-profile-target')?.addEventListener('change', invalidateFirmwareProfileExport);
        $('tof-firmware-profile-reviewer')?.addEventListener('input', invalidateFirmwareProfileExport);
        $('tof-firmware-profile-review-approved')?.addEventListener('change', invalidateFirmwareProfileExport);
        $('tof-preflight-firmware-profile-install')?.addEventListener('click', preflightFirmwareProfileInstall);
        $('tof-install-firmware-profile-package')?.addEventListener('click', installFirmwareProfilePackage);
        $('tof-firmware-profile-install-operator')?.addEventListener('input', () => {
            const approved = $('tof-firmware-profile-install-approved');
            if (approved) approved.checked = false;
            renderFirmwareProfileInstallGate();
        });
        $('tof-firmware-profile-install-approved')?.addEventListener('change', renderFirmwareProfileInstallGate);
        $('tof-stage-fast-regression')?.addEventListener('click', () =>
            diagnoseStageCalibrationHistory(false));
        $('tof-stage-commit-public-policy')?.addEventListener(
            'click', commitPublicStagePolicySource);
        $('tof-stage-public-reviewer')?.addEventListener('input', renderPublicStagePolicyGate);
        $('tof-stage-public-approved')?.addEventListener('change', renderPublicStagePolicyGate);
        $('tof-firmware-profile-files')?.addEventListener('click', event => {
            const button = event.target.closest('[data-tof-firmware-profile-download]');
            if (!button) return;
            try { downloadFirmwareProfileFile(button.dataset.tofFirmwareProfileDownload); }
            catch (error) { renderFirmwareProfileExport({ success: false, error: error?.message || String(error), files: [] }); }
        });
        renderFirmwareProfileReviewGate();
        renderFirmwareProfileInstallGate();
        $('tof-build-slipway-dry-run-package')?.addEventListener('click', buildSlipwayCaptureDryRunPackage);
        $('tof-run-matrix-simulation')?.addEventListener('click', runCaptureMatrixSimulation);
        $('tof-run-matrix-device')?.addEventListener('click', () => runCaptureMatrixDevice());
        $('tof-matrix-sync-group-facts')?.addEventListener('click', () => {
            try { syncMatrixGroupFactsFromPlan(); }
            catch (error) { reportMatrixContractError(error, 'GROUP_FACT_SYNC_BLOCKED'); }
        });
        $('tof-matrix-apply-fact-batch')?.addEventListener('click', () => {
            try { applyMatrixFactBatch(); }
            catch (error) { reportMatrixContractError(error, 'GROUP_FACT_BATCH_BLOCKED'); }
        });
        for (const id of [
            'tof-matrix-version-chain', 'tof-matrix-ack-timeout',
            'tof-matrix-stage-timeout', 'tof-matrix-group-facts',
            'tof-matrix-version-chain-confirmed',
        ]) {
            $(id)?.addEventListener('input', () => clearMatrixAuthorizationControls(true));
            $(id)?.addEventListener('change', () => clearMatrixAuthorizationControls(true));
        }
        for (const id of [
            'tof-matrix-allow-device',
            'tof-matrix-allow-command', 'tof-matrix-allow-capture',
            'tof-matrix-allow-slipway', 'tof-matrix-allow-database-write',
            'tof-matrix-confirmation',
        ]) {
            $(id)?.addEventListener('input', renderMatrixContractGate);
            $(id)?.addEventListener('change', renderMatrixContractGate);
        }
        $('tof-apply-matrix-inputs')?.addEventListener('click', () => {
            try {
                applyMatrixInputsToEditor(true);
                invalidateMatrixPlan('采集矩阵已修改，请重新生成只读采集计划。', true);
            }
            catch (error) {
                const status = $('tof-slipway-dry-run-status');
                if (status) {
                    status.textContent = 'MATRIX_INPUT_BLOCKED / ' + (error?.message || String(error));
                    status.className = 'tof-ingress-status bad';
                }
            }
        });
        $('tof-slipway-dry-run-request')?.addEventListener('change', () => {
            syncMatrixInputsFromEditor();
            invalidateMatrixPlan('高级计划 JSON 已修改，请重新生成只读采集计划。', true);
        });
        $('tof-preview-capture-transaction')?.addEventListener('click', previewCaptureTransaction);
        $('tof-capture-facts-wire-file')?.addEventListener('change', async event => {
            await selectCaptureFactsWire(event.currentTarget.files?.[0]);
        });
        $('tof-capture-facts-use-profile')?.addEventListener('click', useValidatedProfileForCaptureFacts);
        $('tof-import-capture-facts')?.addEventListener('click', importCaptureFacts);
        $('tof-load-capture-facts-simulation-template')?.addEventListener(
            'click', loadCaptureFactsSimulationTemplate
        );
        $('tof-run-capture-facts-simulation')?.addEventListener(
            'click', runCaptureFactsSimulation
        );
        $('tof-download-capture-facts-wire')?.addEventListener('click', downloadCaptureFactsWire);
        $('tof-device-session-use-context')?.addEventListener('click', useCurrentContextForDeviceSession);
        $('tof-plan-device-session')?.addEventListener('click', planDeviceSession);
        $('tof-run-device-session')?.addEventListener('click', runDeviceSession);
        for (const id of [
            'tof-device-allow-device', 'tof-device-allow-command',
            'tof-device-allow-capture', 'tof-device-session-confirmation',
        ]) {
            $(id)?.addEventListener('input', updateDeviceSessionAuthorizationGate);
            $(id)?.addEventListener('change', updateDeviceSessionAuthorizationGate);
        }
        $('tof-load-one-click-contract')?.addEventListener('click', () => ensureOneClickContract(true));
        $('tof-assemble-one-click-request')?.addEventListener('click', assembleOneClickRequest);
        $('tof-run-one-click-closure')?.addEventListener('click', runOneClickClosure);
        $('tof-run-real-evidence-import')?.addEventListener('click', runRealEvidenceImport);
        $('tof-run-dataset-qualification')?.addEventListener('click', runDatasetQualification);
        $('tof-run-cross-end-trace')?.addEventListener('click', runCrossEndTraceCompare);
        $('tof-use-auto-cross-end-trace')?.addEventListener('click', () => {
            state.crossEndTraceMode = 'auto';
            autoSelectDllTraceEnvelope();
            renderCrossEndTraceAutoState();
        });
        $('tof-dll-trace-envelope-select')?.addEventListener('change', event => {
            state.crossEndTraceMode = 'auto';
            const value = event.currentTarget.value;
            state.selectedDllTraceEnvelopeIndex = value === '' ? -1 : Number(value);
            renderCrossEndTraceAutoState();
        });
        for (const id of ['tof-firmware-sha256', 'tof-firmware-build-id']) {
            $(id)?.addEventListener('input', () => {
                state.crossEndTraceMode = 'auto';
                renderCrossEndTraceAutoState();
            });
        }
        $('tof-firmware-trace-file')?.addEventListener('change', event => {
            const input = event.currentTarget;
            importFirmwareTraceEnvelope(input.files?.[0]);
            input.value = '';
        });
        for (const [id, role] of [
            ['tof-real-evidence-train-file', 'TRAIN'],
            ['tof-real-evidence-validate-file', 'VALIDATE'],
        ]) {
            $(id)?.addEventListener('change', async event => {
                const input = event.currentTarget;
                await selectRealEvidenceFile(input.files?.[0], role);
                input.value = '';
            });
        }
        $('tof-dataset-qualification-file')?.addEventListener('change', event => {
            const input = event.currentTarget;
            importOfflineGateRequest(input.files?.[0], 'tof-dataset-qualification-request', 'tof-dataset-qualification-status', 'T1/V1 资格');
            input.value = '';
        });
        $('tof-cross-end-trace-file')?.addEventListener('change', event => {
            const input = event.currentTarget;
            importManualCrossEndTraceRequest(input.files?.[0]);
            input.value = '';
        });
        $('tof-cross-end-trace-request')?.addEventListener('input', event => {
            state.crossEndTraceMode = 'manual';
            let request = {};
            try { request = JSON.parse(event.currentTarget.value || '{}'); }
            catch (error) {
                renderManualCrossEndTraceState({});
                const status = $('tof-cross-end-trace-status');
                if (status) status.textContent = 'MANUAL_INPUT_BLOCKED / JSON 无法解析：' + error.message;
                return;
            }
            renderManualCrossEndTraceState(request);
        });
        $('tof-one-click-package-file')?.addEventListener('change', event => {
            const input = event.currentTarget;
            importOneClickPackage(input.files?.[0]);
            input.value = '';
        });
        document.querySelectorAll('[data-tof-tab]').forEach(button => {
            button.addEventListener('click', () => activateWorkbenchTab(button.dataset.tofTab));
            button.addEventListener('keydown', event => {
                const tabs = Array.from(document.querySelectorAll('[data-tof-tab]'));
                const index = tabs.indexOf(button);
                let next = null;
                if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
                else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
                else if (event.key === 'Home') next = 0;
                else if (event.key === 'End') next = tabs.length - 1;
                if (next != null) {
                    event.preventDefault();
                    activateWorkbenchTab(tabs[next].dataset.tofTab, true);
                }
            });
        });
        $('tof-subtabs')?.addEventListener('click', event => {
            const button = event.target.closest('[data-tof-subtab]');
            if (button) activateWorkbenchSubtab(
                $('tof-subtabs').dataset.tofSubtabOwner,
                button.dataset.tofSubtab
            );
        });
        $('tof-subtabs')?.addEventListener('keydown', event => {
            const button = event.target.closest('[data-tof-subtab]');
            if (!button) return;
            const tabs = Array.from($('tof-subtabs').querySelectorAll('[data-tof-subtab]'));
            const index = tabs.indexOf(button);
            let next = null;
            if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
            else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
            else if (event.key === 'Home') next = 0;
            else if (event.key === 'End') next = tabs.length - 1;
            if (next == null) return;
            event.preventDefault();
            activateWorkbenchSubtab(
                $('tof-subtabs').dataset.tofSubtabOwner,
                tabs[next].dataset.tofSubtab
            );
            $('tof-subtabs').querySelector('[data-tof-subtab][aria-selected="true"]')?.focus();
        });
        document.querySelectorAll('[data-tof-workbench-refresh]').forEach(button => {
            button.addEventListener('click', () => refreshWorkbenchDomain(button.dataset.tofWorkbenchRefresh));
        });
        document.querySelectorAll('[data-tof-training-template]').forEach(button => {
            button.addEventListener('click', () => loadTrainingTemplate(button.dataset.tofTrainingTemplate));
        });
        document.querySelectorAll('[data-tof-training-run]').forEach(button => {
            button.addEventListener('click', () => runOfflineTraining(button.dataset.tofTrainingRun));
        });
        document.querySelectorAll('[data-tof-training-file]').forEach(input => {
            input.addEventListener('change', () => {
                const file = input.files?.[0];
                importTrainingRequest(input.dataset.tofTrainingFile, file);
                input.value = '';
            });
        });
        for (const id of ('tof-inventory-session-filter tof-inventory-classification-filter tof-inventory-reason-filter tof-inventory-missing-filter tof-inventory-reflectance-filter').split(' ')) {
            $(id)?.addEventListener('change', applyInventoryFilters);
        }
        $('tof-inventory-search')?.addEventListener('input', applyInventoryFilters);
        $('tof-inventory-reset')?.addEventListener('click', () => {
            for (const id of ('tof-inventory-session-filter tof-inventory-classification-filter tof-inventory-reason-filter tof-inventory-missing-filter tof-inventory-reflectance-filter').split(' ')) {
                if ($(id)) $(id).value = '';
            }
            if ($('tof-inventory-search')) $('tof-inventory-search').value = '';
            applyInventoryFilters();
        });
    }

    window.TofTrainingPlatformPage = {
        async init() {
            restoreStagePreferences();
            restoreStageInputPreferences();
            restoreStageRounds();
            bindEvents();
            selectStageDataSource(state.stageDataSource);
            selectStageExecutionMode(state.stageExecutionMode);
            initializeInstrumentWorkbench();
            initializeSubtabSections();
            refreshStagePointPreview();
            activateFlowStep(state.activeFlowStep, false);
            subscribeStageFlow();
            initializePreviewEditor();
            initializeSlipwayDryRunEditor();
            initializeCaptureFactsEditors();
            initializeDeviceSessionEditor();
            /* 页面跨页重建后，保留本轮冻结任务包或后端仿真回执。 */
            renderSlipwayDryRunPackage(state.slipwayDryRun || {
                status: 'NOT_RUN', truth_groups: [], qualification: { T1: 'NOT_RUN', V1: 'NOT_RUN', F1: 'NOT_RUN' },
                command_sent: false, device_connected: false, slipway_moved: false, capture_started: false,
                production_database_written: false, release_eligible: false,
            });
            render({ workflow: [], qualification: { T1: 'NOT_RUN', V1: 'NOT_RUN', F1: 'NOT_RUN' } });
            renderAllWorkbenchDomains();
            renderRealEvidenceImportState();
            renderCrossEndTraceAutoState();
            await Promise.all([loadWorkbenchManifest(), loadStatus(),
                ensureOneClickContract(false), refreshPublicStagePolicySource()]);
        },
        destroy() {
            persistStageInputPreferences();
            if (state.uiObserver) state.uiObserver.disconnect();
            state.uiObserver = null;
            state.stageAdvancedMounts = [];
            if (state.stageFlowUnsubscribe) state.stageFlowUnsubscribe();
            state.stageFlowUnsubscribe = null;
            /* 页面采用noCache重建DOM，销毁时必须允许下一次重新绑定新节点。 */
            state.bound = false;
        },
    };
})();
