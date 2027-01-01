const savedLayout = localStorage.getItem('nasAiViewLayout');
const state = {
  token: localStorage.getItem('nasAiToken') || '',
  authReady: false,
  publicMode: location.pathname.startsWith('/share/'),
  kind: '',
  system: null,
  thumbnailUrls: new Map(),
  timelineItems: [],
  timelineOffset: 0,
  organizerMode: 'duplicates',
  preciseSearch: true,
  currentFile: null,
  currentFileUrl: '',
  user: null,
  libraries: [],
  dashboard: null,
  users: [],
  indexStatus: null,
  searchQuery: '',
  searchResults: [],
  searchOffset: 0,
  searchTotal: 0,
  searchHasMore: false,
  searchSequence: 0,
  sceneSearch: false,
  searchRanking: {semantic: false, precise: false},
  libraryItems: [],
  libraryOffset: 0,
  libraryTotal: 0,
  peopleItems: [],
  peopleOffset: 0,
  eventsItems: [],
  eventsOffset: 0,
  currentConversationId: null,
  conversations: [],
  knowledgeSpaces: [],
  currentKnowledgeSpaceId: null,
  artifacts: [],
  currentArtifactId: null,
  agentRuns: [],
  automations: [],
  smartAlbums: [],
  editingAlbum: null,
  currentSmartAlbumId: null,
  currentSearchFeedbackQuery: '',
  bootstrapRequired: false,
  projects: [],
  currentProjectId: null,
  currentProject: null,
  projectDetails: null,
  projectAssets: [],
  projectAssetTotal: 0,
  projectAssetPage: 0,
  projectAssetFilters: new URLSearchParams(),
  projectAssetRequest: 0,
  projectWorkspaceRequest: 0,
  projectAssetLoading: false,
  projectSelectedAssets: new Set(),
  projectSelectionRequest: null,
  projectBatchBusy: false,
  projectFolderId: null,
  projectSearchRules: null,
  projectSmartFolderId: null,
  shareSelection: [],
  assetLayout: 'grid',
  currentAsset: null,
  currentVersionId: null,
  versionCompare: false,
  lookPreviewEnabled: false,
  annotationStrokes: [],
  drawingActive: false,
  reviewAnchor: null,
  placingReviewAnchor: false,
  reviewReply: null,
  reviewReplyPreviousVisibility: false,
  reviewExportTarget: null,
  branding: null,
  activeStroke: null,
  publicAccessCode: '',
  publicVersionIds: {},
  publicShareNextOffset: 0,
  publicShareHasMore: false,
  // 阶段三（布局重构）：浏览 / 搜索工作台的布局模式（grid|list，localStorage 记忆）与右栏检查器状态
  browseLayout: ['compact', 'list'].includes(savedLayout) ? savedLayout : 'grid',
  inspectorFileId: null,
  inspectorSeq: 0,
  // 单击延迟发检查器请求的计时器；双击时取消，快照用于恢复骨架屏前的内容
  inspectorClickTimer: null,
  inspectorRestore: null,
};

const thumbnailQueue = new Set();
let thumbnailFlush = false;
const thumbnailInFlight = new Map();
const THUMBNAIL_CONCURRENCY = 5;
const THUMBNAIL_CACHE_LIMIT = 160;

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

// 外观主题：system（跟随系统）/ light / dark，localStorage 持久化
const themeMedia = matchMedia('(prefers-color-scheme: light)');
let themeChoice = localStorage.getItem('nasAiTheme') || 'system';
function applyTheme(choice) {
  const theme = choice === 'system' ? (themeMedia.matches ? 'light' : 'dark') : choice;
  document.documentElement.dataset.theme = theme;
  $$('#themeSwitch [data-theme-choice]').forEach(button => {
    const active = button.dataset.themeChoice === choice;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
}
themeMedia.addEventListener('change', () => { if (themeChoice === 'system') applyTheme('system'); });
$('#themeSwitch')?.addEventListener('click', event => {
  const button = event.target.closest('[data-theme-choice]');
  if (!button) return;
  themeChoice = button.dataset.themeChoice;
  localStorage.setItem('nasAiTheme', themeChoice);
  applyTheme(themeChoice);
});
applyTheme(themeChoice);

const esc = value => String(value ?? '').replace(/[&<>'"]/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;',
}[character]));

const iconPaths = {
  files: '<path d="M4 7.5h16v11H4z"/><path d="M7 4h10l2 3.5H5z"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/>',
  storage: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
  activity: '<path d="M4 12h3l2-6 4 12 2-6h5"/>',
  library: '<path d="M4 7.5h16v11H4z"/><path d="M7 4h10l2 3.5H5z"/>',
  cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 9h6v6H9M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
  gpu: '<path d="M4 7h16v10H4zM7 10h7v4H7zM17 10v4M8 20v-3m8 3v-3"/>',
  plan: '<path d="M5 5h6v6H5zm8 8h6v6h-6zM14 5h5v4M5 14v5h5"/>',
  model: '<path d="m12 3 1.5 5.5L19 10l-5.5 1.5L12 17l-1.5-5.5L5 10l5.5-1.5z"/><path d="m19 16 .7 2.3L22 19l-2.3.7L19 22l-.7-2.3L16 19l2.3-.7z"/>',
  vector: '<circle cx="6" cy="12" r="2"/><circle cx="18" cy="6" r="2"/><circle cx="18" cy="18" r="2"/><path d="m8 11 8-4m-8 6 8 4"/>',
  document: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h5M9 12h6m-6 4h6"/>',
  audio: '<path d="M9 18V6l10-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/>',
  archive: '<path d="M4 7h16v13H4zM3 3h18v4H3zM9 11h6"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/>',
  task: '<path d="M12 3a9 9 0 1 0 9 9"/><path d="M21 5v7h-7"/>',
  timeline: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  duplicate: '<rect x="4" y="4" width="11" height="11" rx="2"/><path d="M9 15v5h11V9h-5"/>',
  play: '<circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4z"/>',
  people: '<circle cx="9" cy="8" r="3"/><path d="M3.5 20v-2.5A4.5 4.5 0 0 1 8 13h2a4.5 4.5 0 0 1 4.5 4.5V20M16 5.5a3 3 0 0 1 0 5.8M17 14a4.5 4.5 0 0 1 3.5 4.4V20"/>',
  backup: '<path d="M5 4h12l2 2v14H5zM8 4v6h8V4M8 16h8"/>',
  user: '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v2M17 8h4m-2-2v4"/>',
  place: '<path d="M12 21s7-6.2 7-12A7 7 0 0 0 5 9c0 5.8 7 12 7 12Z"/><circle cx="12" cy="9" r="2.5"/>',
  event: '<path d="M5 4h14v16H5zM8 2v4m8-4v4M5 9h14"/><path d="m9 14 2 2 4-4"/>',
  recycle: '<path d="M5 7h14M9 7V4h6v3m-8 0 1 13h8l1-13M10 11v5m4-5v5"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z"/>',
  album: '<path d="M4 6h16v13H4z"/><path d="m7 15 3-3 2 2 2-2 3 3M8 9h.01"/>',
};

const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${iconPaths[name] || iconPaths.files}</svg>`;

const fmtBytes = value => {
  const bytes = Number(value || 0);
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const index = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
};

const fmtCount = value => Number(value || 0).toLocaleString('zh-CN');
// 后端时间戳统一为 UTC（ISO 带时区，或 SQLite 的 "YYYY-MM-DD HH:MM:SS" 无时区形式），
// 显示时一律按设备本地时区渲染；无时区后缀的按 UTC 解析。
const fmtTime = value => {
  if (!value) return '';
  const text = String(value);
  const normalized = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(text) ? `${text.replace(' ', 'T')}Z` : text;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? text : date.toLocaleString('zh-CN', { hour12: false });
};
const fmtPercent = value => {
  const number = Math.max(0, Math.min(100, Number(value || 0)));
  return `${number.toFixed(number >= 99 ? 2 : 1)}%`;
};
const fmtEta = value => {
  if (value === null || value === undefined || value === '') return '估算中';
  const seconds = Number(value);
  if (!Number.isFinite(seconds) || seconds < 0) return '估算中';
  if (seconds === 0) return '已完成';
  if (seconds < 3600) return `约 ${Math.max(1, Math.round(seconds / 60))} 分钟`;
  const hours = seconds / 3600;
  return `约 ${hours < 10 ? hours.toFixed(1) : Math.round(hours)} 小时`;
};
const fmtDuration = value => {
  const seconds = Math.max(0, Number(value || 0));
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
};
const fmtDate = value => value ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: 'short', day: 'numeric' }).format(new Date(value)) : '时间未知';
const taskTitle = task => ({
  scan_library: '扫描并索引资料来源',
  scan_only: '快速扫描资料来源',
  reindex_all: '全量重建索引',
  index_pending: '索引待处理文件',
  index_files: '重新索引文件',
  restore_file: '恢复并重建文件索引',
  upgrade_captions: '升级图片识别描述',
  analyze_duplicates: '分析重复文件',
  analyze_similar: '分析相似照片',
  analyze_people: '识别与聚类人物',
  analyze_places: '整理地点相册',
  analyze_events: '整理事件相册',
  repair_index: '修复部分 AI 索引',
  generate_proxy: '生成审阅代理媒体',
  library_media_proxy: '生成资料来源播放预览',
  comment_video_preview: '生成评论视频预览',
  office_preview: '生成文档排版预览',
  share_cloud_cache: '准备交付视频云缓存',
  project_nas_sync: '同步项目 NAS 目录',
  project_colors: '提取项目颜色',
  generate_look_preview: '生成 LUT 审阅预览',
  collect_project_inbox: '收集 NAS 项目入库箱',
  share_watermark: '生成分享文件水印',
  share_watermark_batch: '安排交付文件水印',
  export_clip: '导出视频片段',
  generate_artifact: '生成工作成果',
  agent_run: '执行 AI 任务',
  automation_run: '运行自动化工作流',
}[task.type] || task.type);
const taskStatus = status => ({ pending: '等待中', running: '处理中', completed: '已完成', failed: '失败', cancelled: '已取消' }[status] || status);
const stageLabel = status => ({
  ready: '完成',
  manual: '人工提供',
  pending: '待处理',
  error: '失败',
  missing: '缺失',
  blocked: '被阻塞',
  not_applicable: '不适用',
}[status] || status || '未知');

const toast = (message, error = false) => {
  const element = $('#toast');
  element.textContent = message;
  element.className = `toast show${error ? ' error' : ''}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { element.className = 'toast'; }, 3200);
};

// ===== 阶段二：弹窗焦点管理与通用对话框 =====
// 打开栈：记录触发元素用于关闭后焦点归位，Escape 只关最上层
const modalStack = [];

function openModal(modal) {
  if (!modal || modal.classList.contains('open')) return;
  modalStack.push({ modal, trigger: document.activeElement });
  modal.classList.add('open');
  const preferred = modal.id === 'tokenModal' && !state.user
    ? $('form:not([hidden]) input[name=username]', modal) : null;
  const target = preferred || $$('input:not([type="hidden"]), select, textarea, button, [tabindex]', modal)
    .find(element => !element.disabled && element.getClientRects().length);
  target?.focus({ preventScroll: true });
}

function closeModal(modal) {
  if (!modal?.classList.contains('open')) return;
  if (modal.id === 'libraryModal') sourceSetup.closePicker();
  if (modal.id === 'imageSearchModal') clearVisualInput();
  if (modal.id === 'projectModal' || modal.id === 'projectNasModal') hideNasPicker();
  if (modal.id === 'projectModal') projectCreateSession++;
  if (modal.id === 'indexProjectsModal') {
    scopeView = null;
    $('#indexScopeList').replaceChildren();
    $('#indexScopeFilter').reset();
  }
  if (modal.id === 'reviewPrintModal') {
    document.documentElement.classList.remove('printing-review');
    $('#reviewPrintSheet').replaceChildren();
  }
  if (modal.id === 'reviewExportModal') {
    clearRoundtrip();
    closeModal($('#reviewPrintModal'));
    reviewExportForm.elements.media_folder.value = '';
    resetReviewPrompt();
    state.reviewExportTarget = null;
  }
  if (modal.id === 'lookModal') {
    lookPickerRequest++;
    lookPickerSession = null;
  }
  if (modal.id === 'watermarkModal') stopDeliveryProgress($('#deliveryWatermarkProgress'));
  if (modal.id === 'deliverySettingsModal') resetDeliverySettings();
  if (modal.id === 'cloudInventoryModal') {
    clearTimeout(inventory.timer);
    inventory.request++;
  }
  if (modal.id === 'projectTagManager') {
    clearTimeout(tagManager.timer);
    tagManager.request++;
    tagManager.project = null;
  }
  if (modal.id === 'shareCloudModal') {
    cloudEditorSession++;
    stopDeliveryProgress($('#deliveryCloudProgress'));
    const row = $(`[data-edit-share-cloud="${$('#shareCloudForm').dataset.share}"]`, $('#deliveryList'));
    if (row?.dataset.cloudQuality) cloudRows.observe(row);
  }
  if (modal.id === 'shareModal') {
    stopCreatedExpiry?.();
    clearShareResult($('#shareCreated'));
    $('#shareForm').elements.access_code.value = '';
    stopDeliveryProgress($('#shareWatermarkProgress'));
    stopDeliveryProgress($('#shareCloudProgress'));
    sharePopupSession++;
    clearTimeout(shareAssetTimer);
    shareAssetRequest++;
    shareVersionRequest++;
  }
  if (modal.id === 'workspaceBrandingModal') {
    brandDraft = null;
    $('#workspaceBrandingForm').reset();
    $$('#workspaceBrandingPreview img').forEach(image => showBrandImage(image, ''));
  }
  if (modal.id === 'integrationKeyModal') $('#integrationKeyValue').value = '';
  if (modal.id === 'addAssetModal') {
    mediaPickers.asset.request++;
    targetRequest++;
    addSession = null;
    resetNasIntake();
  }
  if (modal.id === 'versionModal') mediaPickers.version.request++;
  // 各弹窗的关闭清理：暂停并移除可能仍在播放的媒体
  if (modal.id === 'fileModal') {
    disposeFilePreview();
    fileNavigation = null;
    $('#fileNavigation').hidden = true;
    fileViewerRequest += 1;
    videoMomentRequest += 1;
    state.currentFile = null;
    $('#addFileToProject').disabled = true;
    state.currentFileUrl = '';
    $('#filePreview').innerHTML = '';
  }
  if (modal.id === 'assetReviewModal') {
    closeModal($('#lookModal'));
    lookWatchRequest++;
    assetReviewRequest += 1;
    closeReviewTagPicker();
    $$('#reviewCanvas video, #reviewCanvas audio').forEach(media => media.pause());
    disposeReviewViewer();
    $('#reviewCanvas').innerHTML = '';
    $('#reviewFilmstrip').innerHTML = '';
    resetTeamDrafts();
    state.currentAsset = null;
  }
  if (modal.id === 'dialogModal' && dialogState) {
    // Escape / 遮罩点击 = 取消（与原生 confirm/prompt 行为一致）
    const pending = dialogState;
    dialogState = null;
    pending.resolve(pending.cancelValue);
  }
  modal.classList.remove('open');
  const index = modalStack.findIndex(entry => entry.modal === modal);
  const [entry] = index >= 0 ? modalStack.splice(index, 1) : [];
  if (entry?.trigger?.isConnected) entry.trigger.focus({ preventScroll: true });
}

// 当前 3D 预览的释放函数（mountGltfViewer / mountModelViewer 返回）：
// 关弹窗、切换版本、重新挂载前都要先调用，否则 WebGL 上下文泄漏
let reviewViewerDispose = null;

function disposeReviewViewer() {
  stopLive($('#reviewCanvas'));
  reviewViewerDispose?.();
  reviewViewerDispose = null;
}

// 审阅弹窗统一关闭入口：按钮、Escape、切换视图都走这里
function closeReview() {
  closeModal($('#assetReviewModal'));
}

// 通用确认 / 输入弹窗，替代原生 confirm/prompt，Promise 化
let dialogState = null;

function closeDialog(value) {
  const pending = dialogState;
  dialogState = null;
  closeModal($('#dialogModal'));
  pending?.resolve(value);
}

function openDialog({ eyebrow = '确认操作', title, body = '', label = '', value = '', danger = false, confirmText = '确定', input = false, cancelValue }) {
  // 重入保护：上一个对话框还没 settle 时先以其取消值收尾，避免调用方 await 的 Promise 永远悬挂
  if (dialogState) {
    const pending = dialogState;
    dialogState = null;
    pending.resolve(pending.cancelValue);
  }
  $('#dialogEyebrow').textContent = eyebrow;
  $('#dialogTitle').textContent = title;
  $('#dialogBody').textContent = body;
  $('#dialogBody').hidden = !body;
  const field = $('#dialogField');
  field.hidden = !input;
  $('#dialogLabel').textContent = label;
  const inputElement = $('#dialogInput');
  inputElement.value = value;
  const confirmButton = $('#dialogConfirm');
  confirmButton.textContent = confirmText;
  confirmButton.className = danger ? 'danger' : 'primary';
  openModal($('#dialogModal'));
  if (input) {
    inputElement.focus();
    inputElement.select();
  } else {
    confirmButton.focus();
  }
  return new Promise(resolve => { dialogState = { resolve, cancelValue, input }; });
}

const confirmDialog = options => openDialog({ ...options, cancelValue: false });
const promptDialog = options => openDialog({ ...options, input: true, cancelValue: null });

$('#dialogCancel').addEventListener('click', () => closeDialog(dialogState?.cancelValue));
$('#dialogConfirm').addEventListener('click', () => {
  closeDialog(dialogState?.input ? $('#dialogInput').value : true);
});
$('#dialogInput').addEventListener('keydown', event => {
  if (event.key === 'Enter') {
    event.preventDefault();
    closeDialog($('#dialogInput').value);
  }
});

// Authenticated views hold project details, search results, thumbnails and
// pending requests. Replace the document on a session boundary so a late
// response can never populate the next user's workspace.
const sessionRevisionKey = 'nasAiSessionRevision';
let sessionRevision = localStorage.getItem(sessionRevisionKey);
let leavingWorkspace = false;

function announceSessionChange() {
  sessionRevision = String(Date.now());
  localStorage.setItem(sessionRevisionKey, sessionRevision);
}

function reloadWorkspace(requireLogin = false) {
  if (state.publicMode || leavingWorkspace) return;
  leavingWorkspace = true;
  clearThumbnailUrls();
  document.body.hidden = true;
  if (state.authReady) {
    // Only discard a previous user's route. An unauthenticated visitor may
    // have followed a member link that should open immediately after login.
    history.replaceState(requireLogin ? {signedOut:true} : null, '', location.pathname + location.search);
  }
  state.authReady = false;
  state.user = null;
  state.token = '';
  for (const form of document.forms) form.reset();
  location.reload();
}

function requestLogin() {
  if (state.publicMode || leavingWorkspace) return;
  if (state.token && localStorage.getItem('nasAiToken') === state.token) localStorage.removeItem('nasAiToken');
  if (state.authReady) return reloadWorkspace(true);
  state.token = '';
  state.user = null;
  $('#tokenForm [name=token]').value = '';
  applyRole();
  openModal($('#tokenModal'));
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (options.method && !['GET', 'HEAD', 'OPTIONS'].includes(options.method.toUpperCase())) {
    const csrf = document.cookie.split('; ').find(item => item.startsWith('nas_ai_csrf='))?.split('=').slice(1).join('=');
    if (csrf) headers['X-CSRF-Token'] = decodeURIComponent(csrf);
  }
  if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, { ...options, headers });
  let detail = `请求失败 (${response.status})`;
  if (!response.ok) {
    try { detail = (await response.json()).detail || detail; } catch {}
  }
  if (response.status === 401) {
    const credentialRequest = path === '/api/auth/login' || path === '/api/auth/bootstrap' || path.startsWith('/api/public/');
    if (!credentialRequest) requestLogin();
  }
  if (!response.ok) {
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

const titles = {
  home: ['工作台', '浏览资料与最近进展'],
  search: ['智能搜索', '全文与语义融合检索'],
  ask: ['AI 对话', '限定工作范围，回答均可追溯到原始文件'],
  knowledge: ['知识空间', '按项目、客户或专题建立可复用上下文'],
  agents: ['AI 任务', '预演、确认、执行、审计与撤销'],
  automations: ['自动化', '通过触发器、条件和动作持续运行'],
  artifacts: ['工作成果', '将本地资料转为版本化交付物'],
  library: ['素材库', '统一浏览所有文件与索引状态'],
  albums: ['相册与发现', '按时间、人物、地点与事件浏览素材'],
  timeline: ['时间线', '按拍摄或修改时间浏览各类素材'],
  people: ['人物相册', '本地识别并聚类照片中的人物'],
  places: ['地点相册', '按 GPS 元数据在本机聚类'],
  events: ['事件相册', '按时间与位置自动整理'],
  libraries: ['资料来源', '管理已连接的文件夹'],
  tasks: ['任务中心', '查看本地处理管线'],
  organizer: ['智能整理', '发现重复与相似内容'],
  recycle: ['回收站', '恢复或永久清除重复文件'],
  hardware: ['算力调度', '自动适配 NAS 异构硬件'],
  users: ['用户与权限', '管理本地账号与资料访问权限'],
  operations: ['运维与备份', '数据库健康、存储与审计'],
  projects: ['项目', '素材、版本、协作与交付工作区'],
  project: ['项目工作区', '管理项目素材与审阅流程'],
  reviews: ['待我审阅', '跨项目处理尚未解决的意见'],
  deliveries: ['分享与交付', '管理安全外部审阅链接'],
};

// Hash 路由：从 location.hash 解析视图名，非法时返回空串
function knownView(view) {
  return Object.prototype.hasOwnProperty.call(titles, view);
}

function viewFromHash() {
  const view = location.hash.replace(/^#/, '').split('?')[0];
  return knownView(view) ? view : '';
}

let restoringWorkspaceLink = false;
let workspaceLinkSequence = 0;
let assetReviewRequest = 0;

const compactNavigation = matchMedia('(max-width: 820px)');
const shortcutLabel = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl K';
$$('#nav kbd, .top-search kbd').forEach(key => { key.textContent = shortcutLabel; });

function setNavSection(toggle, expanded) {
  const panel = document.getElementById(toggle.getAttribute('aria-controls'));
  panel.hidden = !expanded;
  toggle.setAttribute('aria-expanded', String(expanded));
  return panel;
}

function setSidebar(open) {
  const sidebar = $('#workspaceSidebar');
  if (!open && !sidebar.classList.contains('open')) return;
  sidebar.classList.toggle('open', open);
  $('#menuButton').setAttribute('aria-expanded', String(open));
  $('.app-shell > main').inert = open;
  if (open) {
    const item = $('#nav [aria-current="page"]');
    const target = item?.closest('[hidden]') ? $('#nav .nav-section-toggle.has-current') : item;
    (target || $('#closeSidebar')).focus();
  } else if (compactNavigation.matches) {
    $('#menuButton').focus({preventScroll:true});
  }
}
function fitSidebar() {
  setSidebar(false);
  // Keep all six primary entries reachable on short displays without hiding
  // the active link when a deep link or a viewport change opens this group.
  const ai = $('#aiNavToggle');
  setNavSection(ai, !compactNavigation.matches || ai.classList.contains('has-current'));
}
fitSidebar();
compactNavigation.addEventListener('change', fitSidebar);

// The project detail view shares the project list's entry. Other deep links
// open the group containing their actual target, even after a back/forward.
function syncNavigation(view) {
  const navView = view === 'project' ? 'projects' : view;
  let selected;
  $$('#nav [data-view]').forEach(item => {
    const active = item.dataset.view === navView;
    item.classList.toggle('active', active);
    if (active) {
      item.setAttribute('aria-current', 'page');
      selected = item;
    } else item.removeAttribute('aria-current');
  });
  const group = selected?.closest('.nav-children');
  $$('#nav .nav-section-toggle').forEach(toggle => {
    const current = toggle.getAttribute('aria-controls') === group?.id;
    toggle.classList.toggle('has-current', current);
    if (current) setNavSection(toggle, true);
  });
  if (!compactNavigation.matches) selected?.scrollIntoView({block:'nearest'});
  $('.top-search').hidden = view === 'home' || view === 'search';
  setSidebar(false);
  // The page heading already names the destination. Use the parent in the top bar.
  return group?.id === 'libraryNav' ? '素材库' : $('#nav .nav-section-toggle.has-current span')?.textContent;
}

const narrowWorkbench = matchMedia('(max-width: 1180px)');
function setWorkbenchRail(workbench, open, focus = false) {
  const toggle = $('[data-rail-toggle]', workbench);
  workbench.classList.toggle('rail-open', open);
  toggle.setAttribute('aria-expanded', String(open));
  toggle.setAttribute('aria-controls', $('.wb-rail', workbench).id);
  if (focus) (open ? $('[data-close-rail]', workbench) : toggle).focus({preventScroll:true});
}
for (const workbench of $$('.workbench')) {
  setWorkbenchRail(workbench, false);
  narrowWorkbench.addEventListener('change', () => setWorkbenchRail(workbench, false));
}

function showView(view, options = {}) {
  if (!knownView(view)) return;
  if (!options.fromLink && restoringWorkspaceLink) { workspaceLinkSequence++; restoringWorkspaceLink = false; }
  if (state.publicMode) return;
  if (!state.authReady) {
    openModal($('#tokenModal'));
    return;
  }
  const needsAccount = !state.user?.id && ['knowledge', 'agents', 'automations', 'artifacts'].includes(view);
  const needsAdmin = !isAdmin() && document.getElementById('view-' + view)?.classList.contains('admin-only');
  if (needsAccount || needsAdmin) {
    toast(needsAccount ? '请使用本地账号登录后使用 AI 工作空间' : '当前账号没有此页面的访问权限', true);
    if (!options.fromLink) return;
    history.replaceState(null, '', '#home');
    view = 'home';
  }
  if (view !== 'search' && state.editingAlbum) editSmartAlbum(null);
  const editingFilters = view === 'search' && $('#view-search').classList.contains('active') &&
    (document.activeElement?.closest('#searchRail, #searchActiveFilters') || $('#searchWorkbench').classList.contains('rail-open'));
  $$('.view').forEach(element => element.classList.toggle('active', element.id === `view-${view}`));
  scheduleThumbnails();
  const section = syncNavigation(view);
  $('#pageTitle').textContent = section || titles[view][0];
  $('#pageSubtitle').textContent = view === 'libraries' && !isAdmin() ? '查看获授权的文件夹' : titles[view][1];
  if (!editingFilters) $$('.workbench.rail-open').forEach(workbench => setWorkbenchRail(workbench, false));
  if (view === 'home') {
    loadDashboard(true);
    sourceSetup.recent();
    loadProjects(true);
    if (state.user?.id) loadProductivityDashboard();
    loadTasks(true);
  }
  if (view === 'knowledge') loadKnowledgeSpaces();
  if (view === 'agents') loadAgentRuns();
  if (view === 'automations') loadAutomations();
  if (view === 'artifacts') loadArtifacts();
  if (view === 'libraries') loadLibraries();
  if (view === 'library') { sourceSetup.refresh(); loadLibraryFiles(true); }
  else sourceSetup.leaveLibrary();
  if (view === 'albums') {
    resetAlbumDetail();
    loadSmartAlbums();
  }
  if (view === 'tasks') {
    loadTasks();
    if (isAdmin()) loadIndexStatus(true);
  }
  if (view === 'timeline') loadTimeline(true);
  if (view === 'people') loadPeople(true);
  if (view === 'places') loadPlaces();
  if (view === 'events') loadEvents(true);
  if (view === 'organizer') loadOrganizer();
  if (view === 'recycle') loadRecycle();
  if (view === 'hardware') loadSystem();
  if (view === 'users') loadUsers();
  if (view === 'operations') { loadOperations(); loadContainers(); loadCloudRetention(); }
  if (view === 'projects') loadProjects();
  const projectLoad = view === 'project' && state.currentProjectId ? loadProjectWorkspace(state.currentProjectId) : null;
  if (view === 'reviews') loadAllReviewTasks();
  if (view === 'deliveries') loadDeliveries();
  else {
    clearTimeout(deliveryExpiryTimer);
    deliveriesRequest++;
  }
  if (view === 'ask') { loadConversations(); refreshProductivitySelects(); }
  if (view === 'search') {
    if (!editingFilters) $('#mainSearchInput').focus({preventScroll:true});
    const picker = $('#visualProjectFilter');
    if (!picker.projectRequest || picker.projectsUpdated < Date.now() - 15000) updateVisualProjects(picker, picker.value);
  }
  // 切换视图时若审阅弹窗仍开着，统一走 closeReview 停掉媒体
  if ($('#assetReviewModal').classList.contains('open')) closeReview();
  // 同步 hash；pushState 不触发 hashchange，避免与路由监听互相循环
  const hash = view === 'project' && state.currentProjectId
    ? `#project?project=${state.currentProjectId}` : `#${view}`;
  if (!restoringWorkspaceLink && location.hash !== hash) history.pushState(null, '', hash);
  if (!editingFilters) window.scrollTo({ top: 0, behavior: 'smooth' });
  return projectLoad;
}

// 浏览器前进 / 后退 / 直接修改 hash 时恢复对应视图（无 hash 回到默认总览）
window.addEventListener('hashchange', () => {
  if (state.publicMode) return;
  restoreWorkspaceLink();
});

async function restoreWorkspaceLink() {
  if (state.publicMode || !state.authReady) return;
  const sequence = ++workspaceLinkSequence;
  const hash = location.hash;
  restoringWorkspaceLink = true;
  try {
    const {parseWorkspaceLink} = await import('/assets/workspace-links.js?v=1');
    const target = parseWorkspaceLink(hash);
    if (sequence !== workspaceLinkSequence) return;
    closeReview();
    closeFileViewer();
    if (target.project) {
      await openProject(target.project, target.folder || null, true);
      if (sequence !== workspaceLinkSequence) return;
      if (!state.projectDetails || state.projectDetails.project.id !== target.project) return;
      if (target.folder && !state.projectDetails.folders.some(item => item.id === target.folder)) {
        throw new Error('这个文件夹已移除或你没有访问权限');
      }
      if (target.asset) await openAssetReview(target.asset, target.time ?? null, target);
    } else {
      // Older project tabs used a hash with no project ID. There is no
      // reliable way to infer which project was meant after a reload.
      if (target.view === 'project') {
        history.replaceState(null, '', '#projects');
        return showView('projects', {fromLink:true});
      }
      await showView(knownView(target.view) ? target.view : 'home', {fromLink:true});
      if (target.file && sequence === workspaceLinkSequence) await openFileViewer(target.file, target.time ?? null);
    }
  } catch (error) { toast(error.message, true); }
  finally { if (sequence === workspaceLinkSequence) restoringWorkspaceLink = false; }
}

async function copyWorkspaceLink(target) {
  try {
    const {makeWorkspaceLink} = await import('/assets/workspace-links.js?v=1');
    const url = makeWorkspaceLink(location.href, target);
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(url);
    } catch {
      const input = document.createElement('textarea');
      input.value = url;
      input.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.append(input); input.select();
      const copied = document.execCommand('copy');
      input.remove();
      if (!copied) {
        await openDialog({title:'复制团队链接', body:'只有已有访问权限的成员可以打开。', input:true, value:url, confirmText:'完成'});
        return;
      }
    }
    toast('团队链接已复制，仅有权限的成员可打开');
  } catch (error) { toast(error.message, true); }
}

function focusReviewComment(comment) {
  if (!comment) return;
  reviewFind.clear();
  $('#reviewCommentStatus').value = 'all';
  $('#reviewCommentScope').value = 'all';
  $('[data-review-tab="comments"]').click();
  renderReviewComments();
  const article = $(`[data-review-comment="${comment.id}"]`);
  article?.classList.add('linked-comment');
  reviewFind.sync();
  article?.scrollIntoView({block:'center'});
  const layer = $('#reviewCanvas .comment-pin-layer');
  if (layer) layer.highlightedComment = comment.id;
  renderReviewPins();
}

function statsCard(label, value, note, iconName) {
  return `<article class="stat-card"><span class="stat-icon">${icon(iconName)}</span><div class="stat-copy"><small>${esc(label)}</small><strong>${esc(value)}</strong><span>${esc(note)}</span></div></article>`;
}

const sourceSetup = createSourceSetup();
const openLibraryPicker = sourceSetup.openPicker;

async function loadDashboard(quiet = false) {
  try {
    const data = await api('/api/dashboard');
    state.dashboard = data;
    const total = Number(data.files.total || 0);
    const ready = Number(data.files.ready || 0);
    const partial = Number(data.files.partial || 0);
    const semanticReady = Number(data.files.semantic_ready || 0);
    const indexing = data.indexing || {};
    const completion = Number.isFinite(Number(indexing.semantic_percent))
      ? Number(indexing.semantic_percent)
      : total ? semanticReady / total * 100 : 0;
    const terminal = Number(data.files.terminal_failures || indexing.terminal_failures || 0);
    const waiting = Number(data.files.retry_waiting || indexing.retry_waiting || 0);
    $('#homeDataSummary').textContent = `${fmtCount(total)} 个文件 · ${fmtBytes(data.files.bytes)}`;
    $('#dashboardStats').innerHTML = [
      statsCard('已发现文件', fmtCount(total), '当前所有资料来源', 'files'),
      statsCard('语义可检索', fmtCount(semanticReady), `${fmtPercent(completion)} 拥有有效内容向量`, 'check'),
      statsCard('部分完成', fmtCount(partial), terminal ? `${fmtCount(terminal)} 个需人工检查` : `${fmtCount(data.files.repairable)} 个可自动修复`, 'activity'),
      statsCard('数据规模', fmtBytes(data.files.bytes), data.active_tasks ? `${fmtCount(data.active_tasks)} 个任务运行中` : `${fmtCount(ready)} 个完整索引`, 'storage'),
    ].join('');
    $('#indexHealthText').textContent = fmtPercent(completion);
    $('#indexHealthBar').style.width = `${completion}%`;
    // 存储概览（仅管理员）：索引数据库 / 备份 / 回收站，补齐资料来源面板信息密度
    if (isAdmin()) {
      api('/api/operations/status').then(ops => {
        const row = $('#homeStorage');
        row.hidden = false;
        row.innerHTML = `<span>索引数据库 <b>${fmtBytes(ops.database.bytes)}</b></span><span>应用备份 <b>${fmtCount(ops.backups.count)}</b></span><span>回收站 <b>${fmtCount(ops.recycle.count)} 个文件</b></span>`;
      }).catch(() => {});
    }
    const active = indexing.active;
    const parts = [];
    if (active) {
      const done = Number(active.work_done || 0);
      const workTotal = Number(active.work_total || 0);
      parts.push(workTotal ? `当前批次 ${fmtCount(done)}/${fmtCount(workTotal)}` : '当前批次正在启动');
    } else if (indexing.status === 'complete') {
      parts.push('全库处理完成');
    } else if (indexing.status === 'degraded') {
      parts.push('全库处理完成，存在需人工检查的文件');
    } else if (indexing.status === 'backoff') {
      parts.push(`${fmtCount(waiting)} 个文件等待退避重试`);
    }
    if (Number(indexing.pending || 0)) parts.push(`待处理 ${fmtCount(indexing.pending)}`);
    if (Number(indexing.repairable || 0)) parts.push(`待修复 ${fmtCount(indexing.repairable)}`);
    if (terminal) parts.push(`人工检查 ${fmtCount(terminal)}`);
    const eta = indexing.runtime?.eta_seconds;
    if (eta !== null && eta !== undefined && Number(indexing.runtime?.remaining_items || 0)) parts.push(fmtEta(eta));
    const updated = indexing.updated_at ? new Date(indexing.updated_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '';
    $('#indexHealthMeta').textContent = `${parts.join(' · ') || '索引状态正常'}${updated ? ` · ${updated} 更新` : ''}`;
  } catch (error) {
    $('#indexHealthMeta').textContent = '实时状态暂时不可用，保留上次数据';
    if (!quiet) toast(error.message, true);
  }
}

const artifactTypeLabel = value => ({
  report: '报告', summary: '摘要', brief: '项目简报', minutes: '会议纪要',
  script: '脚本', checklist: '行动清单',
}[value] || value);

const agentActionLabel = value => ({
  tag: '添加标签', copy_to_output: '复制到成果目录', add_to_space: '加入知识空间',
  generate_artifact: '生成工作成果',
}[value] || value);

function refreshProductivitySelects() {
  const spaceOptions = state.knowledgeSpaces.map(item => `<option value="${item.id}">${esc(item.name)} · ${fmtCount(item.file_count)} 份资料</option>`).join('');
  [
    ['#agentSpace', '<option value="">请选择</option>'],
    ['#automationSpace', '<option value="">请选择</option>'],
    ['#agentArtifactSpace', '<option value="">不归属空间</option>'],
    ['#automationArtifactSpace', '<option value="">不归属空间</option>'],
    ['#artifactSpace', '<option value="">不限定空间</option>'],
    ['#automationScope', '<option value="">由触发文件决定</option>'],
    ['#askSpaceScope', '<option value="">全部可访问资料</option>'],
  ].forEach(([selector, empty]) => {
    const select = $(selector);
    if (!select) return;
    const current = select.value;
    select.innerHTML = empty + spaceOptions;
    if ([...select.options].some(option => option.value === current)) select.value = current;
  });
  const projectOptions = state.projects.map(item => `<option value="${item.id}">${esc(item.name)}</option>`).join('');
  [
    ['#knowledgeProject', '<option value="">不关联项目</option>'],
    ['#askProjectScope', '<option value="">不限定项目</option>'],
  ].forEach(([selector, empty]) => {
    const select = $(selector);
    if (!select) return;
    const current = select.value;
    select.innerHTML = empty + projectOptions;
    if ([...select.options].some(option => option.value === current)) select.value = current;
  });
}

function productivityFeed(items, type) {
  if (!items.length) return '<div class="empty-state compact"><b>暂无内容</b><p>从上方入口开始创建。</p></div>';
  return items.map(item => {
    if (type === 'space') return `<button class="productivity-feed-row" data-space="${item.id}"><b>${esc(item.name)}</b><span>${fmtCount(item.file_count)} 份</span><small>${esc(item.description || '独立工作上下文')}</small></button>`;
    return `<button class="productivity-feed-row" data-artifact="${item.id}"><b>${esc(item.title)}</b><span>${esc(item.status)}</span><small>${esc(artifactTypeLabel(item.artifact_type))} · ${esc(fmtTime(item.updated_at))}</small></button>`;
  }).join('');
}

async function loadProductivityDashboard() {
  if (!state.user?.id) return;
  try {
    const data = await api('/api/productivity/dashboard');
    $('#homeAiSummary').textContent = `${fmtCount(data.counts.spaces)} 个知识空间 · ${fmtCount(data.counts.artifacts)} 份成果`;
    $('#productivityStats').innerHTML = [
      statsCard('知识空间', fmtCount(data.counts.spaces), '可复用工作上下文', 'library'),
      statsCard('工作成果', fmtCount(data.counts.artifacts), '保留生成版本和引用', 'document'),
      statsCard('AI 任务', fmtCount(data.counts.agent_runs), '执行前预演确认', 'task'),
      statsCard('运行中自动化', fmtCount(data.counts.active_automations), '在本机持续执行', 'activity'),
    ].join('');
    $('#homeKnowledgeSpaces').innerHTML = productivityFeed(data.spaces, 'space');
    $('#homeArtifacts').innerHTML = productivityFeed(data.artifacts, 'artifact');
  } catch (error) {
    $('#homeAiSummary').textContent = '';
    $('#productivityStats').innerHTML = '';
  }
}

function pickerMarkup(items) {
  if (!items.length) return '<span>没有找到可用资料</span>';
  return items.map(item => `<label class="file-picker-item"><input type="checkbox" data-picker-file="${item.id}" checked><span><b>${esc(item.name)}</b><small>${esc(item.relative_path || item.path || '')} · ${esc(item.kind || '')}</small></span></label>`).join('');
}

function selectedPickerFiles(container) {
  return $$('[data-picker-file]:checked', container).map(input => Number(input.dataset.pickerFile));
}

async function findPickerFiles(query, container, spaceId = null, limit = 30) {
  const value = String(query || '').trim();
  if (!value && !spaceId) return toast('请输入资料搜索词', true);
  container.innerHTML = '<span>正在查找资料…</span>';
  try {
    let items;
    if (spaceId) {
      const space = await api(`/api/knowledge-spaces/${spaceId}`);
      const lower = value.toLowerCase();
      items = (space.files || [])
        .filter(item => !lower || `${item.name} ${item.relative_path} ${item.manual_caption || item.ai_caption || ''}`.toLowerCase().includes(lower))
        .slice(0, limit);
    } else {
      const data = await api(`/api/search?q=${encodeURIComponent(value)}&limit=${limit}&precise=false`);
      items = data.results || [];
    }
    container.innerHTML = pickerMarkup(items);
  } catch (error) {
    container.innerHTML = '<span>资料查找失败</span>';
    toast(error.message, true);
  }
}

function renderKnowledgeSpaceList() {
  $('#knowledgeSpaceList').innerHTML = state.knowledgeSpaces.length
    ? state.knowledgeSpaces.map(item => `<button class="${Number(item.id) === Number(state.currentKnowledgeSpaceId) ? 'active' : ''}" data-space="${item.id}"><b>${esc(item.name)}</b><small>${fmtCount(item.file_count)} 份资料${item.project_id ? ' · 已关联项目' : ''}</small></button>`).join('')
    : '<div class="empty-state compact"><b>还没有知识空间</b><p>先建立一个可重复使用的工作上下文。</p></div>';
}

async function loadKnowledgeSpaces(openFirst = true) {
  if (!state.user?.id) return;
  try {
    state.knowledgeSpaces = await api('/api/knowledge-spaces');
    refreshProductivitySelects();
    renderKnowledgeSpaceList();
    const target = state.currentKnowledgeSpaceId || (openFirst ? state.knowledgeSpaces[0]?.id : null);
    if (target) await openKnowledgeSpace(target);
  } catch (error) {
    toast(error.message, true);
  }
}

async function openKnowledgeSpace(spaceId) {
  try {
    const data = await api(`/api/knowledge-spaces/${spaceId}`);
    state.currentKnowledgeSpaceId = Number(spaceId);
    renderKnowledgeSpaceList();
    $('#knowledgeSpaceDetail').innerHTML = `
      <div class="space-detail-head"><div><span class="eyebrow">知识空间</span><h2>${esc(data.name)}</h2><p>${esc(data.description || '尚未添加说明')}</p></div><div class="card-actions"><button class="secondary" data-space-ask="${data.id}">在此空间对话</button><button class="danger" data-space-delete="${data.id}">删除</button></div></div>
      <div class="space-file-tools"><div class="inline-field"><input id="spaceFileQuery" placeholder="查找要加入的资料"><button class="secondary" id="spaceFindFiles">查找</button><button class="primary" id="spaceAddFiles">加入所选</button></div><div class="file-picker-results" id="spaceFilePicker"><span>搜索 NAS 资料后加入当前空间</span></div></div>
      <div class="panel-head compact-head"><div><span class="eyebrow">上下文资料</span><h2>${fmtCount(data.files.length)} 份资料</h2></div></div>
      <div class="space-file-list">${data.files.length ? data.files.map(file => `<div class="space-file-row"><b>${esc(file.name)}</b><small>${esc(file.relative_path)} · ${esc(file.kind)}</small><button class="text-danger" data-space-file-remove="${file.id}">移除</button></div>`).join('') : '<div class="empty-state compact"><b>这个空间还是空的</b><p>搜索并加入资料后，即可限定 AI 工作范围。</p></div>'}</div>`;
  } catch (error) {
    toast(error.message, true);
  }
}

function renderAgentPlan(run) {
  $('#agentPlanPreview').innerHTML = `<article class="agent-confirm-card"><span class="eyebrow">执行前预演 · ${esc(run.risk_level)} 风险</span><h3>${esc(run.prompt)}</h3>${run.plan.map((action, index) => `<p>${index + 1}. ${esc(agentActionLabel(action.type))} · ${fmtCount(action.file_ids?.length || 0)} 个文件</p>`).join('')}<p>确认时请输入：</p><code>${esc(run.confirmation)}</code><div class="card-actions"><button class="primary" data-agent-execute="${run.id}" data-confirmation="${esc(run.confirmation)}">确认并执行</button></div></article>`;
}

async function loadAgentRuns() {
  if (!state.user?.id) return;
  try {
    state.agentRuns = await api('/api/agent-runs');
    $('#agentRunList').innerHTML = state.agentRuns.length
      ? state.agentRuns.map(run => `<button class="productivity-feed-row" data-agent-run="${run.id}"><b>${esc(run.prompt)}</b><span class="run-status ${esc(run.status)}">${esc(run.status)}</span><small>${fmtCount(run.plan.length)} 个动作 · ${esc(fmtTime(run.created_at))}</small></button>`).join('')
      : '<div class="empty-state compact"><b>还没有 AI 任务</b><p>创建任务后，执行计划和历史会显示在这里。</p></div>';
  } catch (error) { toast(error.message, true); }
}

async function openAgentRun(runId) {
  try {
    const run = await api(`/api/agent-runs/${runId}`);
    if (run.status === 'draft') return renderAgentPlan(run);
    $('#agentPlanPreview').innerHTML = `<article class="agent-confirm-card"><span class="eyebrow">AI 任务 ${run.id}</span><h3>${esc(run.prompt)}</h3><p>状态：${esc(run.status)} · ${fmtCount(run.actions.length)} 个动作</p>${run.error ? `<p>${esc(run.error)}</p>` : ''}<div class="card-actions">${['completed', 'failed'].includes(run.status) && run.undo?.length ? `<button class="danger" data-agent-undo="${run.id}">撤销已完成变更</button>` : ''}</div></article>`;
  } catch (error) { toast(error.message, true); }
}

function actionFromForm(form) {
  const type = form.elements.action_type.value;
  const action = { type };
  if (type === 'tag') action.tags = form.elements.tags.value.split(/[,，]/).map(value => value.trim()).filter(Boolean);
  if (type === 'copy_to_output') action.target_folder = form.elements.target_folder.value.trim();
  if (type === 'add_to_space') action.space_id = Number(form.elements.space_id.value);
  if (type === 'generate_artifact') Object.assign(action, {
    title: form.elements.artifact_title.value.trim() || 'AI 工作成果',
    artifact_type: form.elements.artifact_type.value,
    prompt: form.elements.artifact_prompt.value.trim() || '根据所选资料生成结构清晰的工作成果',
    space_id: form.elements.artifact_space_id?.value ? Number(form.elements.artifact_space_id.value) : null,
  });
  return action;
}

async function loadAutomations() {
  if (!state.user?.id) return;
  try {
    state.automations = await api('/api/automations');
    $('#automationList').innerHTML = state.automations.length
      ? state.automations.map(item => `<article class="automation-card"><div><b>${esc(item.name)}</b><p>${esc({ manual: '手动触发', file_arrived: '文件进入目录', schedule: '定时触发' }[item.trigger_type] || item.trigger_type)} · ${item.actions.map(action => esc(agentActionLabel(action.type))).join('、')}</p></div><span class="run-status ${item.enabled ? 'completed' : ''}">${item.enabled ? '已启用' : '已停用'}</span><div class="card-actions"><button class="secondary" data-automation-toggle="${item.id}" data-enabled="${item.enabled ? '0' : '1'}">${item.enabled ? '停用' : '启用'}</button><button class="primary" data-automation-run="${item.id}" ${item.enabled ? '' : 'disabled'}>立即运行</button><button class="danger" data-automation-delete="${item.id}">删除</button></div></article>`).join('')
      : '<div class="empty-state"><b>还没有自动化</b><p>创建“触发器 → 条件 → 动作”工作流，让 NAS 持续处理新资料。</p></div>';
  } catch (error) { toast(error.message, true); }
}

async function loadArtifacts() {
  if (!state.user?.id) return;
  try {
    state.artifacts = await api('/api/artifacts');
    $('#artifactList').innerHTML = state.artifacts.length
      ? state.artifacts.map(item => `<button class="artifact-row" data-artifact="${item.id}"><b>${esc(item.title)}</b><span class="run-status ${esc(item.status)}">${esc(item.status)}</span><small>${esc(artifactTypeLabel(item.artifact_type))} · ${item.latest_version ? `V${item.latest_version.version_number} · ${fmtCount(item.latest_version.source_count)} 个来源` : '正在生成'} · ${esc(fmtTime(item.updated_at))}</small></button>`).join('')
      : '<div class="empty-state"><b>还没有工作成果</b><p>选择资料并说明目标，AI 会生成带引用的 Markdown 成果。</p></div>';
    if (state.currentArtifactId) await openArtifact(state.currentArtifactId);
  } catch (error) { toast(error.message, true); }
}

async function openArtifact(artifactId) {
  try {
    const artifact = await api(`/api/artifacts/${artifactId}`);
    state.currentArtifactId = Number(artifactId);
    const version = artifact.versions?.[0];
    const detail = $('#artifactDetail');
    detail.hidden = false;
    detail.innerHTML = `<div class="space-detail-head"><div><span class="eyebrow">${esc(artifactTypeLabel(artifact.artifact_type))} · ${esc(artifact.status)}</span><h2>${esc(artifact.title)}</h2><p>${fmtCount(artifact.versions.length)} 个版本 · ${esc(fmtTime(artifact.updated_at))}</p></div><div class="card-actions">${version ? ['md','docx','pdf','pptx'].map(format=>`<button class="secondary" data-artifact-download="${artifact.id}" data-version="${version.id}" data-format="${format}" data-name="${esc(artifact.title)}-V${version.version_number}.${format}">${{md:'Markdown',docx:'Word',pdf:'PDF',pptx:'PowerPoint'}[format]}</button>`).join('') : ''}<button class="danger" data-artifact-delete="${artifact.id}">删除</button></div></div>${version ? `<div class="artifact-content">${esc(version.content)}</div><div class="citation-list">${(version.sources || []).map((source, index) => `<button data-file="${source.id}">[${index + 1}] ${esc(source.path || source.name)}</button>`).join('')}</div>` : '<div class="empty-state compact"><b>成果正在生成</b><p>完成后会自动出现在这里。</p></div>'}`;
  } catch (error) { toast(error.message, true); }
}

function libraryRow(item) {
  const scanned = Boolean(item.last_scan_at);
  // 空库不显示进度条（0 个文件显示满格条没有意义）
  const bar = Number(item.file_count) ? `<span class="lib-bar"><i style="width:${scanned ? 100 : 0}%"></i></span>` : '';
  return `<div class="library-row"><i class="lib-status${scanned ? ' on' : ''}" title="${scanned ? '已完成扫描' : '尚未扫描'}"></i><div><b>${esc(item.name)}</b><small>${esc(item.path)}</small></div><div class="library-meta"><strong>${fmtCount(item.file_count)} 个文件</strong><span>${fmtBytes(item.total_bytes)}</span></div>${bar}</div>`;
}

let libraryLoad = 0;
async function loadLibraries() {
  const seq = ++libraryLoad, user = state.user;
  try {
    const items = await api('/api/libraries');
    if (seq !== libraryLoad || !state.authReady || user !== state.user) return false;
    state.libraries = items;
    ['#searchLibrary', '#librarySource'].forEach(selector => {
      const select = $(selector);
      if (!select) return;
      const selected = select.value;
      select.innerHTML = `<option value="">全部资料来源</option>${items.map(item => `<option value="${item.id}">${esc(item.name)}</option>`).join('')}`;
      if (selector === '#searchLibrary') restoreSearchOption(select, selected, '资料来源');
      else select.value = items.some(item => String(item.id) === selected) ? selected : '';
    });
    renderLibTrees();
    $('#homeLibraries').innerHTML = items.length
      ? items.slice(0, 4).map(libraryRow).join('')
      : '<div class="empty-state compact"><b>还没有资料来源</b><p>添加只读目录后即可开始索引。</p></div>';
    sourceSetup.loaded();
    return true;
  } catch (error) {
    if (seq === libraryLoad && state.user === user) {
      sourceSetup.unavailable();
      toast(error.message, true);
    }
    return false;
  }
}

// An album may refer to a facet outside the first 200 options. Never turn it
// silently into a search across all tags, libraries, events or people.
function restoreSearchOption(select, value, label) {
  const key = String(value || '');
  if (key && !Array.from(select.options).some(option => option.value === key)) {
    select.add(new Option(label + '（已保存）', key));
  }
  select.value = key;
}

let facetLoad = 0;
async function loadSearchFacets() {
  const request = ++facetLoad, user = state.user;
  try {
    const [people, places, events, tags] = await Promise.all([
      api('/api/people?limit=200'),
      api('/api/places'),
      api('/api/events?limit=200'),
      state.user?.id ? api('/api/tags') : Promise.resolve([]),
    ]);
    if (request !== facetLoad || user !== state.user || !state.authReady) return;
    const replaceOptions = (selector, label, items) => {
      const select = $(selector);
      const selected = select.value;
      select.replaceChildren(new Option(label, ''), ...items.map(item =>
        new Option(`${item.name} · ${fmtCount(item.file_count || 0)}`, String(item.id ?? item.name))));
      if (selector.startsWith('#search')) restoreSearchOption(select, selected, label.replace('全部', ''));
      else select.value = selected;
    };
    replaceOptions('#searchPerson', '全部人物', people.items || []);
    replaceOptions('#searchPlace', '全部地点', places.items || []);
    replaceOptions('#searchEvent', '全部事件', events.items || []);
    // Tag filters accept the tag name. Other facet APIs take numeric identifiers.
    const tagOptions = (tags || []).map(({name, file_count}) => ({name, file_count}));
    replaceOptions('#searchTag', '全部标签', tagOptions);
    replaceOptions('#libraryTag', '全部标签', tagOptions);
    for (const scope of ['search', 'library']) {
      if (!$('#' + scope + 'ActiveFilters').hidden) renderWorkbenchFilters(scope);
    }
  } catch {}
}

function indexSummaryItem(label, value, note) {
  return `<div class="index-summary-item"><span>${esc(label)}</span><b>${esc(value)}</b><span>${esc(note)}</span></div>`;
}

async function loadIndexStatus(refreshForm = false, quiet = false) {
  if (!isAdmin()) return;
  try {
    const data = await api('/api/index/status');
    state.indexStatus = data;
    renderMultimodal(data.multimodal,refreshForm);
    const kinds = Object.fromEntries(data.pending.kinds.map(item => [item.kind, item]));
    const available = Number(data.resources.available_memory_bytes || 0);
    const minimum = Number(data.resources.minimum_memory_bytes || 0);
    const overview = data.overview || {};
    const runtime = overview.runtime || {};
    const terminal = Number(data.stages.terminal_failures || 0);
    const retryWaiting = Number(data.stages.retry_waiting || 0);
    $('#indexControlSummary').innerHTML = [
      indexSummaryItem('描述覆盖率', fmtPercent(overview.semantic_percent), `${fmtCount(overview.semantic_ready)} / ${fmtCount(overview.total)}`),
      indexSummaryItem('待索引', `${fmtCount(data.pending.total)} 个`, fmtBytes(data.pending.bytes)),
      indexSummaryItem('预计剩余', fmtEta(runtime.eta_seconds), runtime.items_per_minute ? `${runtime.items_per_minute} 个/分钟` : '等待采样'),
      indexSummaryItem('待修复', `${fmtCount(data.stages.repairable)} 个`, `等待重试 ${fmtCount(retryWaiting)} · 人工检查 ${fmtCount(terminal)}`),
    ].join('');
    $('#indexResources').innerHTML = [
      indexSummaryItem('图片', `${fmtCount(kinds.image?.count)} 个`, fmtBytes(kinds.image?.bytes)),
      indexSummaryItem('视频', `${fmtCount(kinds.video?.count)} 个`, fmtBytes(kinds.video?.bytes)),
      indexSummaryItem('可用内存', fmtBytes(available), minimum ? `保护线 ${fmtBytes(minimum)}` : '未设置保护线'),
      indexSummaryItem('Swap 剩余', fmtBytes(data.resources.free_swap_bytes), data.resources.minimum_free_swap_bytes ? `保护线 ${fmtBytes(data.resources.minimum_free_swap_bytes)}` : '未设置保护线'),
    ].join('');
    $('#repairCallout').hidden = !Number(data.stages.repairable || 0) && !retryWaiting && !terminal;
    $('#repairCallout span').textContent = data.stages.repairable
      ? `${fmtCount(data.stages.repairable)} 个文件可立即修复；失败会自动退避，达到上限后停止。`
      : retryWaiting
        ? `${fmtCount(retryWaiting)} 个文件正在等待下一次退避重试。`
        : terminal
          ? `${fmtCount(terminal)} 个文件多次失败，已停止自动重试，请在浏览页查看后手动重建。`
          : '当前没有需要修复的部分索引。';
    $('#repairIndex').disabled = !Number(data.stages.repairable || 0);
    const badge = $('#indexPolicyBadge');
    const internal = overview.controller?.source === 'internal';
    const stale = internal && overview.controller.stale;
    badge.title = overview.controller?.message || '';
    if (data.active) {
      badge.textContent = data.active.status === 'running' ? '正在索引' : '等待执行';
    } else if (internal) {
      const hours = String(data.policy.start_hour).padStart(2, '0') + ':00–' + String(data.policy.end_hour).padStart(2, '0') + ':00';
      badge.textContent = stale ? '调度心跳超时' : ({
        manual:'手动模式', starting:'调度启动中', scheduled:'定时 · ' + hours, idle:'自动 · 空闲',
        busy:'任务执行中', waiting_resources:'等待可用资源', submitted:'已提交任务', error:'调度异常',
      }[overview.controller.state] || (data.policy.enabled ? '自动 · ' + hours : '手动模式'));
    } else if (overview.controller && !overview.controller.stale) {
      badge.textContent = {
        complete: '全库完成',
        degraded: '完成 · 有异常',
        waiting: '退避等待',
        recycling: '正在释放资源',
        error: '调度器异常',
      }[overview.controller.state] || '外部调度器在线';
    } else {
      badge.textContent = data.policy.enabled ? `自动 · ${data.policy.start_hour}:00–${data.policy.end_hour}:00` : '手动模式';
    }
    const controller = !data.active && !overview.controller?.stale ? overview.controller?.state : null;
    const waiting = data.active ? data.active.status !== 'running'
      : controller ? ['manual', 'waiting', 'waiting_resources', 'recycling'].includes(controller) : !data.policy.enabled;
    badge.classList.toggle('muted', waiting);
    badge.classList.toggle('warning', Boolean(stale || ['error', 'degraded'].includes(controller)));
    const librarySelect = $('#indexLibrary');
    const selected = librarySelect.value;
    librarySelect.innerHTML = '<option value="">全部资料来源</option>' + data.pending.libraries.map(item => `<option value="${item.id}">${esc(item.name)} · ${fmtCount(item.count)}</option>`).join('');
    librarySelect.value = selected;
    if (refreshForm) {
      const policyForm = $('#indexPolicyForm');
      policyForm.elements.enabled.checked = Boolean(data.policy.enabled);
      policyForm.elements.start_hour.value = String(data.policy.start_hour);
      policyForm.elements.end_hour.value = String(data.policy.end_hour);
      policyForm.elements.batch_size.value = data.policy.batch_size;
      const batchSelect = $('#indexBatchForm').elements.limit;
      if ([...batchSelect.options].some(option => Number(option.value) === Number(data.resources.default_batch_size))) {
        batchSelect.value = String(data.resources.default_batch_size);
      }
    }
  } catch (error) {
    if (!quiet) toast(error.message, true);
  }
}

function hardwareHead(iconName, eyebrow, title) {
  return `<div class="hardware-card-head"><span class="hardware-card-icon">${icon(iconName)}</span><div><span class="eyebrow">${esc(eyebrow)}</span><h2>${esc(title)}</h2></div></div>`;
}

function kv(key, value) {
  return `<div class="kv"><span>${esc(key)}</span><b>${esc(value)}</b></div>`;
}

function runtimeMetricsBody(metrics) {
  const gpu = metrics.gpus?.[0];
  return `${hardwareHead('activity', '实时遥测', '当前资源负载')}`
    + kv('CPU 1 分钟负载', `${metrics.cpu.load_percent}% · ${metrics.cpu.load_1m}`)
    + kv('可用内存', fmtBytes(metrics.memory.available_bytes))
    + kv('Swap 已用', `${fmtBytes(metrics.memory.swap_used_bytes)} / ${fmtBytes(metrics.memory.swap_total_bytes)}`)
    + kv('GPU 利用率', gpu?.utilization_percent!=null ? `${gpu.utilization_percent}%` : '系统未提供利用率')
    + kv('GPU 显存', gpu?.memory_total_bytes!=null ? `${fmtBytes(gpu.memory_used_bytes)} / ${fmtBytes(gpu.memory_total_bytes)}` : gpu?.vendor==='intel'?'共享系统内存':'—')
    + kv('GPU 温度 / 功耗', gpu?.power_watts!=null ? `${gpu.temperature_c}℃ · ${gpu.power_watts.toFixed(1)} W` : '系统未提供'
    ) + (gpu?.frequency_mhz!=null?kv('Intel GPU 当前频率',`${gpu.frequency_mhz} MHz`):'');
}

async function loadRuntimeMetrics() {
  const card = $('#runtimeMetrics');
  if (!card) return;
  try {
    card.innerHTML = runtimeMetricsBody(await api('/api/system/metrics'));
  } catch {}
}

async function loadSystem() {
  try {
    const data = await api('/api/system');
    state.system = data;
    const plan = data.hardware.plan;
    const accelerated = plan.inference_backend !== 'cpu';
    $('#accelBadge').classList.toggle('muted', !accelerated);
    $('#accelBadge').textContent = accelerated ? '硬件加速已启用' : 'CPU 模式';
    $('#accelTitle').textContent = `${plan.inference_backend.toUpperCase()} · ${plan.media_backend.toUpperCase()}`;
    $('#accelDescription').textContent = plan.reasons.join('；');
    const serviceRow = (name, online, note) => `<div class="service-row"><i class="${online == null ? 'neutral' : online ? 'on' : 'off'}"></i><span>${esc(name)}</span><b>${esc(note)}</b></div>`;
    $('#accelServices').innerHTML = [
      serviceRow('推理模型', data.local_ai.configured ? Boolean(data.local_ai.reachable) : null, data.local_ai.configured ? (data.local_ai.reachable ? data.configuration.chat_model || '已连接' : '连接失败') : '未配置'),
      serviceRow('向量库', Boolean(data.vector_store.reachable), data.vector_store.reachable ? 'Qdrant 运行中' : '不可达'),
      serviceRow('媒体后端', null, plan.media_backend.toUpperCase()),
    ].join('');
    $('#accelChips').innerHTML = [
      `${data.hardware.logical_cpus} 线程`,
      `${fmtBytes(data.hardware.memory_bytes)} 内存`,
      `${data.configuration.indexing.index_workers} 个索引线程`,
    ].map(value => `<span class="chip">${esc(value)}</span>`).join('');
    const gpu = data.hardware.gpus.length
      ? data.hardware.gpus.map(item => `${item.vendor.toUpperCase()} · ${item.name}`).join('、')
      : '未检测到 GPU';
    $('#hardwareContent').innerHTML = `
      <article class="hardware-card" id="runtimeMetrics">${runtimeMetricsBody(data.metrics)}</article>
      <article class="hardware-card">${hardwareHead('cpu', '主机', 'NAS 计算资源')}${kv('处理器', data.hardware.cpu)}${kv('架构', data.hardware.arch)}${kv('逻辑核心', data.hardware.logical_cpus)}${kv('物理内存', fmtBytes(data.hardware.memory_bytes))}</article>
      <article class="hardware-card">${hardwareHead('gpu', '加速器', '图形与运行时')}${kv('GPU', gpu)}${kv('ONNX', data.hardware.onnx_providers.join(', ') || 'CPU / 未安装')}${kv('媒体后端', plan.media_backend.toUpperCase())}${kv('推理后端', plan.inference_backend.toUpperCase())}</article>
      <article class="hardware-card wide">${hardwareHead('plan', '调度策略', '自动执行计划')}<div class="plan-list">${plan.reasons.map(value => `<div class="plan-step">${esc(value)}</div>`).join('')}</div>${kv('任务进程', data.configuration.indexing.task_workers)}${kv('文件索引线程', data.configuration.indexing.index_workers)}${kv('媒体处理并发', plan.media_workers)}${kv('模型推理并发', plan.inference_workers)}${kv('内存保护线', fmtBytes(data.configuration.indexing.min_available_memory_bytes))}${kv('Swap 保护线', fmtBytes(data.configuration.indexing.min_free_swap_bytes))}</article>
      <article class="hardware-card">${hardwareHead('model', '本地模型', '推理服务')}${kv('服务状态', data.local_ai.configured ? (data.local_ai.reachable ? '已连接' : '连接失败') : '未配置')}${kv('向量模型', data.configuration.embedding_model || '未配置')}${kv('视觉模型', data.configuration.vision_model || '未配置')}${kv('精准重排', data.configuration.rerank_model || data.configuration.chat_model || '未配置')}${kv('问答模型', data.configuration.chat_model || '未配置')}</article>
      <article class="hardware-card">${hardwareHead('vector', '向量索引', 'Qdrant 数据库')}${kv('运行状态', data.vector_store.reachable ? '运行中' : '不可达')}${kv('检索结构', 'HNSW · On-disk')}${kv('数据位置', 'NAS 本地卷')}</article>`;
  } catch (error) {
    toast(error.message, true);
  }
}

async function authenticatedBlobUrl(path, signal) {
  const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
  const response = await fetch(path, { headers, signal });
  if (response.status === 401) {
    requestLogin();
    const error = new Error('登录已失效，请重新登录');
    error.status = 401;
    throw error;
  }
  if (!response.ok) throw new Error(`文件请求失败 (${response.status})`);
  return URL.createObjectURL(await response.blob());
}

async function downloadAuthenticated(path, filename) {
  try {
    const url = await authenticatedBlobUrl(path);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (error) {
    toast(error.message, true);
  }
}

function clearThumbnailUrls() {
  thumbnailQueue.clear();
  thumbnailObserver?.disconnect();
  cardResizeObserver?.disconnect();
  thumbnailInFlight.forEach(job => job.controller.abort());
  thumbnailInFlight.clear();
  state.thumbnailUrls.forEach(url => URL.revokeObjectURL(url));
  state.thumbnailUrls.clear();
}

function touchThumbnail(path, url) {
  state.thumbnailUrls.delete(path);
  state.thumbnailUrls.set(path, url);
  while (state.thumbnailUrls.size > THUMBNAIL_CACHE_LIMIT) {
    const [oldPath, oldUrl] = state.thumbnailUrls.entries().next().value;
    state.thumbnailUrls.delete(oldPath);
    URL.revokeObjectURL(oldUrl);
  }
}

// An intersection can be reported just before a filter, page or route changes.
// Group by URL and let visible cards run before the off-screen prefetch margin.
function scheduleThumbnails() {
  // Coalesce one observer callback. Waiting for another paint on each free slot
  // pushes cached results one frame later per batch.
  if (thumbnailFlush) return;
  thumbnailFlush = true;
  queueMicrotask(flushThumbnails);
}

function thumbnailDistance(image) {
  if (!image.isConnected) return Infinity;
  let r = image.getBoundingClientRect();
  if ((!r.width || !r.height) && image.parentElement) r = image.parentElement.getBoundingClientRect();
  if (!r.width || !r.height) return Infinity;
  return Math.max(0, -r.bottom, r.top - innerHeight, -r.right, r.left - innerWidth);
}

function paintThumbnail(image, url, path = image.dataset.thumbnail) {
  image.classList.remove('thumbnail-error', 'thumbnail-loading');
  if (path !== image.dataset.thumbnail) {
    image.dataset.compact = 'true';
    cardResizeObserver?.observe(image);
  } else if (image.dataset.compact) {
    delete image.dataset.compact;
    cardResizeObserver?.unobserve(image);
  }
  image.src = url;
}

// Keep the existing pixels on screen while a larger layout fetches the full tile.
function upgradeThumbnail(image) {
  if (image.isConnected && image.dataset.compact && thumbnailDistance(image) !== Infinity &&
      !image.classList.contains('thumbnail-loading') && thumbnailRequest(image) === image.dataset.thumbnail) {
    thumbnailQueue.add(image);
    scheduleThumbnails();
  }
}
const cardResizeObserver = 'ResizeObserver' in window
  ? new ResizeObserver(entries => entries.forEach(entry => upgradeThumbnail(entry.target))) : null;

function compactRequest(path) {
  return path + (path.includes('?') ? '&' : '?') + 'compact=true';
}

// The server can satisfy a small card with a pre-existing full thumbnail.
// Move the URL instead of aliasing it: LRU eviction must revoke it only once.
document.addEventListener('load', ({target: image}) => {
  if (!image.dataset?.compact || Math.max(image.naturalWidth, image.naturalHeight) <= 512) return;
  const path = image.dataset.thumbnail;
  const key = compactRequest(path);
  if (state.thumbnailUrls.get(key) === image.src && !state.thumbnailUrls.has(path)) {
    state.thumbnailUrls.delete(key);
    touchThumbnail(path, image.src);
  }
  delete image.dataset.compact;
  cardResizeObserver?.unobserve(image);
}, true);

function thumbnailRequest(image) {
  const path = image.dataset.thumbnail;
  if (!image.dataset.cardSize || !path) return path;
  const bounds = image.parentElement?.getBoundingClientRect();
  if (!bounds?.width || !bounds.height) return path;
  const [width, height] = image.naturalWidth && image.dataset.compact
    ? [image.naturalWidth, image.naturalHeight] : image.dataset.cardSize.split('x').map(Number);
  const pixels = window.devicePixelRatio || 1;
  // Account for object-fit:cover, including tall images in a wide tile.
  const edge = width && height
    ? Math.max(width, height) * Math.max(bounds.width / width, bounds.height / height)
    : Math.max(bounds.width, bounds.height);
  if (!edge || Math.ceil(edge * pixels) > 512 || state.thumbnailUrls.has(path)) return path;
  return compactRequest(path);
}

function flushThumbnails() {
  thumbnailFlush = false;
  let visibleJobs = 0;
  // Hidden views remain mounted. Observe again so returning to them still works.
  for (const [path, job] of thumbnailInFlight) {
    let visible = false;
    for (const image of job.images) {
      const distance = thumbnailDistance(image);
      if (image.dataset.thumbnail === job.source && distance !== Infinity) {
        if (distance === 0) visible = true;
        continue;
      }
      job.images.delete(image);
      image.classList.remove('thumbnail-loading');
      if (image.isConnected) thumbnailObserver?.observe(image);
    }
    if (visible) visibleJobs++;
    if (!job.images.size) {
      job.controller.abort();
      thumbnailInFlight.delete(path);
    }
  }
  const pending = [...thumbnailQueue].map(image => [image, thumbnailDistance(image)]);
  pending.sort((a, b) => a[1] - b[1]);
  for (const [image, distance] of pending) {
    const path = thumbnailRequest(image);
    const upgrade = image.dataset.compact && path === image.dataset.thumbnail;
    if (!path || (image.src && !upgrade) || (thumbnailObserver && distance > 320) || !image.isConnected) {
      thumbnailQueue.delete(image);
      if (path && (upgrade || !image.src) && image.isConnected) thumbnailObserver?.observe(image);
      continue;
    }
    const url = state.thumbnailUrls.get(path);
    if (url) {
      thumbnailQueue.delete(image);
      touchThumbnail(path, url);
      paintThumbnail(image, url, path);
      continue;
    }
    let job = thumbnailInFlight.get(path);
    if (!job) {
      if (thumbnailInFlight.size >= THUMBNAIL_CONCURRENCY) continue;
      // With a cold cache, prefetching the next row can starve visible
      // decodes on a two-core NAS. Keep a slot for scrolling past slow media.
      if (distance > 0 && visibleJobs && (visibleJobs > 1 || thumbnailInFlight.size >= 2)) continue;
      if (!distance) visibleJobs++;
      job = {images: new Set(), source: image.dataset.thumbnail, controller: new AbortController()};
      thumbnailInFlight.set(path, job);
      let request = path;
      if (path !== job.source) {
        const rect = image.parentElement.getBoundingClientRect();
        const pixels = window.devicePixelRatio || 1;
        request += `&card_width=${Math.ceil(rect.width * pixels)}&card_height=${Math.ceil(rect.height * pixels)}`;
      }
      fetchThumbnail(path, job, request);
    }
    job.images.add(image);
    thumbnailQueue.delete(image);
    image.classList.add('thumbnail-loading');
  }
}

async function fetchThumbnail(path, job, request) {
  try {
    const url = await authenticatedBlobUrl(request, job.controller.signal);
    if (job.controller.signal.aborted) return URL.revokeObjectURL(url);
    touchThumbnail(path, url);
    for (const image of job.images) {
      if (image.isConnected && image.dataset.thumbnail === job.source) paintThumbnail(image, url, path);
    }
  } catch {
    if (!job.controller.signal.aborted) {
      for (const image of job.images) if (!image.src) image.classList.add('thumbnail-error');
    }
  } finally {
    if (thumbnailInFlight.get(path) === job) thumbnailInFlight.delete(path);
    for (const image of job.images) image.classList.remove('thumbnail-loading');
    if (thumbnailQueue.size) scheduleThumbnails();
  }
}

function enqueueThumbnail(image) {
  if (!image.isConnected || image.src || image.classList.contains('thumbnail-loading')) return;
  thumbnailQueue.add(image);
  scheduleThumbnails();
}

const thumbnailObserver = 'IntersectionObserver' in window
  ? new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        thumbnailObserver.unobserve(entry.target);
        if (entry.target.dataset.compact) upgradeThumbnail(entry.target);
        else enqueueThumbnail(entry.target);
      }
    }, {rootMargin:'320px 0px'})
  : null;

function loadResultThumbnails(root) {
  if (thumbnailInFlight.size) scheduleThumbnails();
  $$('img[data-thumbnail]', root).forEach((image, index) => {
    if (image.src) return;
    const path = image.dataset.thumbnail;
    const cached = state.thumbnailUrls.get(path);
    if (cached) {
      touchThumbnail(path, cached);
      paintThumbnail(image, cached);
      return;
    }
    // Seed the first screen immediately. Hidden/offscreen entries go back
    // to the observer in flushThumbnails, including collapsed views.
    if (thumbnailObserver && index >= 16) thumbnailObserver.observe(image);
    else enqueueThumbnail(image);
  });
}

const isLutFile = name => /\.(cube|3dl|look|lut)$/i.test(name || '');
function hasVisualThumbnail(item) {
  return matchPage(item) || ['image', 'video'].includes(item.kind) || isLutFile(item.file_name || item.name);
}
function matchPage(item) {
  return item.kind === 'document' && Number.isInteger(item.match_page) && item.match_page > 0 ? item.match_page : null;
}
function matchThumbnail(item, fileId = item.id) {
  const params = new URLSearchParams();
  if (matchPage(item)) params.set('page', item.match_page);
  if (item.mtime_ns) params.set('rev', `${item.mtime_ns}-${item.size || 0}`);
  return `/api/files/${fileId}/thumbnail${params.size ? '?' + params : ''}`;
}
const fileKindLabel = kind => ({image:'图片', video:'视频', audio:'音频', document:'文档', archive:'压缩包'})[kind] || kind;
function fileKindIcon(kind) {
  return icon({ document: 'document', image: 'album', video: 'play', audio: 'audio', archive: 'archive' }[kind] || 'files');
}
function filePlaceholder(item) {
  const extension = /\.([a-z0-9]{1,6})$/i.exec(item.name || '')?.[1].toUpperCase();
  if (item.kind !== 'document' || !extension) return fileKindIcon(item.kind);
  const color = ({ XLS:'sheet', XLSX:'sheet', CSV:'sheet', PDF:'pdf', PPT:'slide', PPTX:'slide' })[extension] || 'text';
  return `<span aria-hidden="true" class="document-cover ${color}"><b>${esc(extension)}</b></span>`;
}
function resultThumbnail(item) {
  const compact = item.kind === 'image' && /\.jpe?g$/i.test(item.name || '')
    ? `data-card-size="${Number(item.width) || 0}x${Number(item.height) || 0}"` : '';
  return `<img loading="lazy" data-thumbnail="${matchThumbnail(item)}" ${compact} alt="${esc(item.name)}">`;
}
function favoriteButton(item) {
  return item.favorite != null ? `<button class="card-favorite ${item.favorite ? 'active' : ''}" data-favorite-card="${item.id}" data-enabled="${item.favorite ? '1' : '0'}" aria-label="${item.favorite ? '取消收藏' : '收藏'}">${icon('star')}</button>` : '';
}

// Grid, list, inspector and file details can all display the same file at once.
const pendingFavorites = new Set();
async function changeFavorite(fileId, enabled) {
  const id = Number(fileId);
  if (!id || pendingFavorites.has(id)) return;
  pendingFavorites.add(id);
  try {
    const { favorite } = await api(`/api/files/${id}/favorite?enabled=${enabled}`, { method: 'PUT' });
    for (const rows of [state.searchResults, state.libraryItems]) {
      for (const row of rows) {
        if (Number(row.id) === id && row.favorite != null) row.favorite = favorite;
      }
    }
    const controls = $$(`[data-favorite-card="${id}"], [data-inspector-favorite="${id}"]`);
    if (Number(state.currentFile?.id) === id) {
      state.currentFile.favorite = favorite;
      controls.push($('#favoriteFile'));
    }
    for (const control of controls) {
      control.dataset.enabled = favorite ? '1' : '0';
      control.classList.toggle('active', favorite);
      if (control.hasAttribute('data-favorite-card')) {
        control.setAttribute('aria-label', favorite ? '取消收藏' : '收藏');
      } else {
        control.textContent = favorite ? '★ 已收藏' : '☆ 收藏';
      }
    }
    toast(favorite ? '已加入收藏' : '已取消收藏');
  } catch (error) {
    toast(error.message, true);
  } finally {
    pendingFavorites.delete(id);
  }
}

function addToProjectAction(item, labeled = false) {
  return `<button type="button" data-quick-project="${Number(item.id)}" data-name="${esc(item.name)}"
    class="quick-project${labeled ? ' secondary' : ''}" aria-label="添加到项目" title="添加到项目">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/><path d="M9 13h6m-3-3v6"/></svg>${labeled ? '添加到项目' : ''}
  </button>`;
}

function resultCard(item, surface) {
  const detail = surface !== 'libraryResults' && [item.snippet, item.caption, item.ai_caption, item.relative_path]
    .find(text => text && text.trim() !== item.name);
  const visual = hasVisualThumbnail(item)
    ? resultThumbnail(item)
    : filePlaceholder(item);
  const moment = matchPage(item) ? `<span class="moment-badge">第 ${item.match_page} 页</span>` : item.match_time != null ? `<span class="moment-badge">${icon('play')}${fmtDuration(item.match_time)}</span>` : '';
  const confidence = item.confidence != null ? `<span class="match-tag">匹配 ${Math.round(Number(item.confidence) * 100)}%</span>` : '';
  const status = item.status ? `<span class="index-state ${esc(item.status)}">${item.status === 'ready' ? '完整' : item.status === 'partial' ? '部分' : item.status === 'pending' ? '待处理' : '失败'}</span>` : '';
  const matched = item.matched_terms?.length ? `<span class="match-terms">命中：${esc(item.matched_terms.join('、'))}</span>` : '';
  const feedback = surface === 'searchResults' && state.currentSearchFeedbackQuery
    ? `<span class="card-feedback"><button data-card-feedback="relevant" data-feedback-file="${item.id}" title="相关">✓</button><button data-card-feedback="irrelevant" data-feedback-file="${item.id}" title="不相关">×</button></span>`
    : '';
  const clipExport = item.kind==='video' ? `<button class="find-similar" data-video-moments="${item.id}" data-time="${item.match_time ?? ''}">核对片段</button><button class="find-similar" data-export-clip="${item.id}" data-time="${item.match_time ?? 0}">导出片段</button>` : '';
  const similar = similarAction(item);
  return `<article class="result-card" data-file="${item.id}" data-page="${matchPage(item) || ''}"
      data-time="${item.match_time ?? ''}" tabindex="0" role="button">
    <div class="result-thumb">${visual}${moment}${addToProjectAction(item)}${favoriteButton(item)}</div>
    <div class="result-body">
      <h3 title="${esc(item.relative_path || item.name)}">${esc(item.name)}</h3>
      ${detail ? `<p>${esc(detail)}</p>` : ''}${matched}
      <div class="result-meta">
        <span>${status}<span class="file-spec">${esc(fileKindLabel(item.kind))} · ${fmtBytes(item.size)}</span></span>
        <span>${similar}${clipExport}${confidence}<span class="source-tag">${esc((item.sources || []).join(' + '))}</span>${feedback}</span>
      </div>
    </div>
  </article>`;
}

// 阶段三（布局重构）：列表行模式，与网格卡片并列；缩略图复用同一条懒加载管线
function similarAction(item) {
  const label = matchPage(item) ? '按此页找相似' : '找相似';
  return `<button class="find-similar" data-find-similar="${item.id}" type="button" title="${label}" aria-label="${label}">${icon('search')}<span>${label}</span></button>`;
}

function resultRow(item) {
  const thumb = hasVisualThumbnail(item)
    ? resultThumbnail(item)
    : fileKindIcon(item.kind);
  const library = state.libraries.find(entry => entry.id === Number(item.library_id));
  const moment = matchPage(item) ? ` · 第 ${item.match_page} 页` : item.match_time != null ? ` · 命中 ${fmtDuration(item.match_time)}` : '';
  const date = item.captured_at || (item.mtime_ns ? new Date(Number(item.mtime_ns) / 1e6).toISOString() : '');
  const meta = [fileKindLabel(item.kind), fmtBytes(item.size)].join(' · ') + moment;
  const extra = [date ? fmtDate(date) : '', library?.name].filter(Boolean).map(value => ' · ' + value).join('');
  return `<div class="result-row" data-file="${item.id}" data-page="${matchPage(item) || ''}"
    data-time="${item.match_time ?? ''}" tabindex="0" role="button">
    <span class="row-thumb">${thumb}</span>
    <div class="row-body">
      <b title="${esc(item.relative_path || item.name)}">${esc(item.name)}</b>
      <small title="${esc(meta + extra)}">${esc(meta)}<span class="row-extra">${esc(extra)}</span></small>
    </div>
    ${similarAction(item)}${addToProjectAction(item)}${favoriteButton(item)}
  </div>`;
}

// 按当前布局模式渲染结果容器（grid 卡片 / list 行），并恢复选中态
function renderFileList(container, items) {
  container.classList.toggle('as-list', state.browseLayout === 'list');
  container.classList.toggle('compact-grid', state.browseLayout === 'compact');
  container.innerHTML = items.map(item => state.browseLayout === 'list' ? resultRow(item) : resultCard(item, container.id)).join('');
  markSelectedFile(container);
  loadResultThumbnails(container);
}

// 高亮右栏检查器当前选中的文件（重新渲染后调用）
function markSelectedFile(scope = document) {
  $$('.workbench [data-file]', scope).forEach(element => {
    element.classList.toggle('selected', state.inspectorFileId != null && Number(element.dataset.file) === Number(state.inspectorFileId));
  });
}

// 切换网格 / 列表：写入 localStorage，重渲染两个工作台已加载的结果
function applyBrowseLayout(previous) {
  $$('[data-wb-layout]').forEach(button => {
    const active = button.dataset.wbLayout === state.browseLayout;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  });
  if (previous && previous !== 'list' && state.browseLayout !== 'list') {
    // Resizing tiles needs no new image nodes, requests or resets of inspector selection.
    for (const el of $$('#libraryResults, #searchResults')) el.classList.toggle('compact-grid', state.browseLayout === 'compact');
    scheduleThumbnails();
    return;
  }
  if (state.searchResults.length) renderFileList($('#searchResults'), state.searchResults);
  if (state.libraryItems.length) renderFileList($('#libraryResults'), state.libraryItems);
}
applyBrowseLayout();

// 左栏资料来源树：浏览 / 搜索各实例化一份，点击同步到隐藏的原有 select（复用现有筛选逻辑）
function renderLibTrees() {
  [['#searchLibTree', '#searchLibrary'], ['#libraryLibTree', '#librarySource']].forEach(([treeSelector, selectSelector]) => {
    const tree = $(treeSelector);
    const select = $(selectSelector);
    if (!tree || !select) return;
    const total = state.libraries.reduce((sum, item) => sum + Number(item.file_count || 0), 0);
    const items = [{ id: '', name: '全部资料来源', file_count: total }, ...state.libraries];
    if (select.value && !items.some(item => String(item.id) === select.value)) {
      items.push({id: Number(select.value), name: '已保存的资料来源', file_count: 0});
    }
    tree.innerHTML = items.map(item => `<button class="folder-item rail-lib${String(item.id) === String(select.value) ? ' active' : ''}" data-rail-lib="${item.id}">${esc(item.name)}<i>${fmtCount(item.file_count)}</i></button>`).join('');
  });
}

// ===== 阶段三（布局重构）：右栏检查器 =====
// 数据复用现有 /api/files/{id} 详情接口；完整编辑功能仍保留在 fileModal 中
function renderInspector(details) {
  const preview = hasVisualThumbnail(details)
    ? `<img data-thumbnail="${matchThumbnail(details)}" alt="${esc(details.name)}">`
    : fileKindIcon(details.kind);
  const library = state.libraries.find(entry => entry.id === Number(details.library_id));
  const date = details.captured_at || (details.mtime_ns ? new Date(Number(details.mtime_ns) / 1e6).toISOString() : '');
  const statusLabel = details.status === 'ready' ? '完整' : details.status === 'partial' ? '部分完成' : taskStatus(details.status);
  const facts = [
    ['类型', fileKindLabel(details.kind)],
    ['大小', fmtBytes(details.size)],
    details.width ? ['尺寸', `${details.width} × ${details.height}`] : null,
    details.duration ? ['时长', fmtDuration(details.duration)] : null,
    ['日期', date ? fmtDate(date) : '时间未知'],
    ['资料来源', library ? library.name : '—'],
    ['索引', statusLabel],
  ].filter(Boolean).map(item => `<span>${esc(item[0])}</span><b>${esc(item[1])}</b>`).join('');
  const caption = String(details.ai_caption || '').trim();
  const summary = caption.length > 180 ? `${caption.slice(0, 180)}…` : caption;
  const favorite = Boolean(details.favorite);
  const favoriteButton = details.favorite != null
    ? `<button class="secondary personal-only ${favorite ? 'active' : ''}" data-inspector-favorite="${details.id}" data-enabled="${favorite ? '1' : '0'}">${favorite ? '★ 已收藏' : '☆ 收藏'}</button>`
    : '';
  return `<div class="inspector-preview">${preview}</div>
    <h3 class="inspector-name">${esc(details.name)}</h3>
    ${details.relative_path && details.relative_path !== details.name ? `<p class="inspector-path">${esc(details.relative_path)}</p>` : ''}
    <div class="inspector-facts">${facts}</div>
    ${summary ? `<p class="inspector-caption">${esc(summary)}</p>` : ''}
    <div class="inspector-actions">
      ${favoriteButton}
      ${addToProjectAction(details, true)}
      <button class="secondary" data-inspector-detail="${details.id}" data-page="${matchPage(details) || ''}" data-time="${details.match_time ?? ''}">${matchPage(details) ? `打开第 ${details.match_page} 页` : '打开完整详情'}</button>
      <button class="primary" data-inspector-open="${details.id}">打开原文件</button>
    </div>`;
}

// 检查器骨架屏：详情接口返回前先给占位
function inspectorSkeleton() {
  return '<div class="inspector-preview ins-skel"></div><div class="ins-skel ins-skel-line" style="width:72%"></div><div class="ins-skel ins-skel-line" style="width:46%"></div><div class="ins-skel ins-skel-block"></div><div class="ins-skel ins-skel-block"></div>';
}

function setInspectorOpen(workbench, open) {
  workbench.classList.toggle('inspector-open', open);
  $('[data-inspector-toggle]', workbench).setAttribute('aria-pressed', String(open));
}

async function openInspector(fileId, aside, match = {}) {
  setInspectorOpen(aside.closest('.workbench'), true);
  state.inspectorFileId = Number(fileId);
  const sequence = ++state.inspectorSeq;
  markSelectedFile();
  aside.innerHTML = inspectorSkeleton();
  try {
    const details = await api(`/api/files/${fileId}`);
    if (sequence !== state.inspectorSeq) return;
    aside.innerHTML = renderInspector({...details, match_page: Number(match.page), match_time: match.time ? Number(match.time) : null});
    loadResultThumbnails(aside);
  } catch (error) {
    if (sequence !== state.inspectorSeq) return;
    aside.innerHTML = `<div class="inspector-empty"><b>详情加载失败</b><p>${esc(error.message)}</p></div>`;
  }
}

// 工作台内单击文件：宽屏选中并载入右栏检查器；窄屏（右栏隐藏时）直接开模态
// 选中态 / 骨架屏立即出现，详情请求延迟 250ms：随后发生双击则取消这次请求并恢复原内容，
// 避免 click×2 + dblclick 对同一接口连发 3 次
function selectWorkbenchFile(element) {
  const aside = $('.wb-inspector', element.closest('.workbench'));
  if (!aside) return;
  if (innerWidth > 1180) setInspectorOpen(aside.closest('.workbench'), true);
  if (!state.inspectorClickTimer) state.inspectorRestore = { aside, html: aside.innerHTML };
  clearTimeout(state.inspectorClickTimer);
  state.inspectorFileId = Number(element.dataset.file);
  markSelectedFile();
  aside.innerHTML = inspectorSkeleton();
  state.inspectorClickTimer = setTimeout(() => {
    state.inspectorClickTimer = null;
    state.inspectorRestore = null;
    openInspector(element.dataset.file, aside, element.dataset);
  }, 250);
}

// 双击 / 其他需要取消单击延迟请求的场景：停掉计时器并还原检查器内容
function cancelInspectorClick() {
  if (!state.inspectorClickTimer) return;
  clearTimeout(state.inspectorClickTimer);
  state.inspectorClickTimer = null;
  if (state.inspectorRestore?.aside?.isConnected) state.inspectorRestore.aside.innerHTML = state.inspectorRestore.html;
  state.inspectorRestore = null;
}

// 检查器“打开原文件”：走票据接口拿一次性 URL 后新窗口打开
async function openOriginalFileById(fileId) {
  try {
    const ticket = await api(`/api/files/${fileId}/ticket`, { method: 'POST' });
    window.open(ticket.url, '_blank', 'noopener');
  } catch (error) {
    toast(error.message, true);
  }
}

function mediaValues(scope) {
  const fields = $$('[data-media-field]', $('#' + scope + 'Criteria'));
  return Object.fromEntries(fields.filter(field => field.value.trim()).map(field =>
    [field.dataset.mediaField, field.type === 'number' ? Number(field.value) : field.value.trim()]));
}

function restoreMediaValues(scope, values = {}) {
  const box = $('#' + scope + 'Criteria');
  for (const field of $$('[data-media-field]', box)) field.value = values[field.dataset.mediaField] ?? '';
  const count = Object.keys(mediaValues(scope)).length;
  $('summary', box).textContent = count ? `媒体筛选 · ${count}` : '媒体筛选';
}

// Chips describe applied values. A project can have separate unapplied draft fields.
function renderFilterChips(scope, entries) {
  const bar = $('#' + scope + 'ActiveFilters');
  const list = $('.filter-chips', bar);
  const focusIndex = [...list.children].indexOf(document.activeElement);
  const toggle = scope === 'project' ? $('#toggleProjectAssetFilters') : $('[data-rail-toggle]', bar.closest('.workbench'));
  bar.hidden = !entries.length;
  if (scope !== 'project') toggle.dataset.count = entries.length || '';
  list.replaceChildren(...entries.map(({key, label, remove}) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.removeFilter = key;
    button.title = '移除' + label;
    button.setAttribute('aria-label', button.title);
    const text = document.createElement('span');
    text.textContent = label;
    button.append(text);
    button.onclick = remove;
    return button;
  }));
  if (focusIndex >= 0) {
    const next = list.children[Math.min(focusIndex, entries.length - 1)];
    (next || filterFocusTarget(scope)).focus({preventScroll:true});
  }
}

function filterFocusTarget(scope) {
  if (scope === 'project') return $('#toggleProjectAssetFilters');
  const toggle = $('[data-rail-toggle]', $('#' + scope + 'Workbench'));
  return toggle.getClientRects().length ? toggle : (scope === 'search' ? $('#mainSearchInput') : $('#libraryKind'));
}

function filterFieldLabel(key, value, field) {
  const option = field?.tagName === 'SELECT' ? [...field.options].find(opt => opt.value === String(value)) : null;
  const text = option?.textContent || String(value);
  switch (key) {
    case 'status_is_empty': return '无状态';
    case 'favorite': return '仅收藏';
    case 'min_duration': return '时长 ≥ ' + value + ' 秒';
    case 'max_duration': return '时长 ≤ ' + value + ' 秒';
    case 'min_size_mib': return '大小 ≥ ' + value + ' MiB';
    case 'max_size_mib': return '大小 ≤ ' + value + ' MiB';
    case 'min_short_edge': return '短边 ≥ ' + value + ' px';
    case 'min_rating': return '评级 ≥ ' + value + ' 星';
    case 'max_rating': return Number(value) ? '评级 ≤ ' + value + ' 星' : '未评级';
    case 'creator_id': return '创建人 ' + (option ? text : Number(value) ? '#' + value : '未署名');
    case 'assignee_id': return '负责人 ' + (option ? text : Number(value) ? '#' + value : '未分配');
    case 'tag': return '标签 ' + text;
  }
  const title = {q:'关键词', folder_id:'文件夹', library_id:'来源', project_id:'项目', tags:'项目标签',
    file_extensions:'格式', comment_contains:'评论', description_contains:'描述', date_from:'起自', date_to:'截至',
    created_from:'创建自', created_to:'创建至', updated_from:'修改自', updated_to:'修改至'}[key];
  return title ? title + ' ' + text : text;
}

function refreshSearchFilters() {
  if (state.visualQuery) return refreshVisualSearch();
  if (!state.sceneSearch || state.searchQuery) return runSearch($('#mainSearchInput').value);
  syncSearchControls();
}

function renderWorkbenchFilters(scope) {
  const search = scope === 'search';
  const controls = search
    ? {library_id:'searchLibrary', date_from:'searchDateFrom', date_to:'searchDateTo', person_id:'searchPerson',
       place_id:'searchPlace', event_id:'searchEvent', tag:'searchTag', favorite:'searchFavorite',
       project_id:'visualProjectFilter', min_match:'minimumMatch'}
    : {library_id:'librarySource', kind:'libraryKind', status:'libraryStatus', tag:'libraryTag', favorite:'libraryFavorite'};
  const entries = [];
  const add = (key, label, remove) => entries.push({key, label, remove});
  if (search && state.kind) {
    const kind = $$('#kindFilters [data-kind]').find(el => el.dataset.kind === state.kind);
    add('kind', kind?.textContent || state.kind, () => { state.kind = ''; refreshSearchFilters(); });
  }
  for (const [key, id] of Object.entries(controls)) {
    const field = $('#' + id);
    const value = field.type === 'checkbox' ? field.checked : field.value;
    if (!value) continue;
    add(key, filterFieldLabel(key, value, field), () => {
      if (field.type === 'checkbox') field.checked = false;
      else field.value = '';
      if (key === 'library_id') renderLibTrees();
      field.dispatchEvent(new Event('change'));
    });
  }
  const box = $('#' + scope + 'Criteria');
  for (const field of $$('[data-media-field]', box)) {
    const key = field.dataset.mediaField;
    if (field.value.trim()) add(key, filterFieldLabel(key, field.value, field), () => {
      field.value = '';
      field.dispatchEvent(new Event('change', {bubbles:true}));
    });
  }
  if (search && state.projectSearchRules) {
    const matchingProject = Number($('#visualProjectFilter').value) === state.currentProjectId;
    for (const [key, raw] of Object.entries(state.projectSearchRules)) {
      if (key === 'date_timezone') continue;
      for (const value of Array.isArray(raw) ? raw : [raw]) {
        const field = matchingProject || !['creator_id','assignee_id','status'].includes(key) ? $('#projectAssetSearch').elements[key] : null;
        const folder = matchingProject && key === 'folder_id' && state.projectDetails?.folders.find(item => item.id === Number(value));
        add('project-' + key, filterFieldLabel(key, folder?.name ?? value, field), () => {
          const rules = {...state.projectSearchRules};
          if (Array.isArray(raw) && raw.length > 1) rules[key] = raw.filter(item => item !== value);
          else delete rules[key];
          if (!projectDateFields.some(name => rules[name])) delete rules.date_timezone;
          state.projectSearchRules = Object.keys(rules).length ? rules : null;
          refreshSearchFilters();
        });
      }
    }
  }
  renderFilterChips(scope, entries);
}

$('#libraryActiveFilters [data-clear-filters]').onclick = () => {
  for (const name of ['Source', 'Kind', 'Status', 'Tag']) $('#library' + name).value = '';
  $('#libraryFavorite').checked = false;
  restoreMediaValues('library');
  renderLibTrees();
  loadLibraryFiles(true);
  filterFocusTarget('library').focus({preventScroll:true});
};

for (const scope of ['library', 'search']) {
  const box = $('#' + scope + 'Criteria');
  const range = (label, key) => `<fieldset><legend>${label}</legend><div>
      <input aria-label="最低${label}" data-media-field="min_${key}" placeholder="最小" type="number" min="0" step="any">
      <span>至</span><input aria-label="最高${label}" data-media-field="max_${key}" placeholder="最大" type="number" min="0" step="any">
    </div></fieldset>`;
  box.insertAdjacentHTML('beforeend', `
    <label>画面方向<select data-media-field="orientation"><option value="">不限</option><option value="landscape">横屏</option><option value="portrait">竖屏</option><option value="square">方形</option></select></label>
    <label>最短边（像素）<input type="number" min="1" max="1000000" step="1" placeholder="如 1080" data-media-field="min_short_edge"></label>
    <label>文件格式<input data-media-field="file_extensions" placeholder="如 jpg, png, mov" maxlength="200"></label>
    ${range('时长（秒）', 'duration')}${range('大小（MiB）', 'size_mib')}
    <button class="secondary" type="button">重置媒体筛选</button>`);
  const apply = () => {
    const values = mediaValues(scope);
    restoreMediaValues(scope, values);
    if (scope === 'library') return loadLibraryFiles(true);
    return refreshSearchFilters();
  };
  box.addEventListener('change', apply);
  $('button', box).onclick = () => { restoreMediaValues(scope); apply(); };
}

function searchFilterParams() {
  const values = {
    ...mediaValues('search'),
    ...(state.projectSearchRules ? {project_rules: JSON.stringify(state.projectSearchRules)} : {}),
    project_id: $('#visualProjectFilter').value,
    library_id: $('#searchLibrary').value,
    date_from: $('#searchDateFrom').value,
    date_to: $('#searchDateTo').value,
    person_id: $('#searchPerson').value,
    place_id: $('#searchPlace').value,
    event_id: $('#searchEvent').value,
    tag: $('#searchTag').value,
  };
  const params = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value !== '') params.set(key, value);
  });
  if ($('#searchFavorite').checked) params.set('favorite', 'true');
  if (!$('#minimumMatch').hidden && $('#minimumMatch').value) params.set('min_score', $('#minimumMatch').value);
  return params;
}

function currentSmartAlbumFilters() {
  const reference = state.visualQuery;
  return {
    ...mediaValues('search'),
    ...(state.projectSearchRules ? {project_rules: JSON.stringify(state.projectSearchRules)} : {}),
    ...(reference?.sourceId ? {source_id: Number(reference.sourceId), source_page: Number(reference.page) || null} : {}),
    scene: state.sceneSearch,
    min_score: state.sceneSearch || reference ? Number($('#minimumMatch').value) : 0,
    project_id: Number($('#visualProjectFilter').value) || null,
    library_id: $('#searchLibrary').value ? Number($('#searchLibrary').value) : null,
    date_from: $('#searchDateFrom').value,
    date_to: $('#searchDateTo').value,
    person_id: $('#searchPerson').value ? Number($('#searchPerson').value) : null,
    place_id: $('#searchPlace').value ? Number($('#searchPlace').value) : null,
    event_id: $('#searchEvent').value ? Number($('#searchEvent').value) : null,
    favorite: $('#searchFavorite').checked,
    tag: $('#searchTag').value,
  };
}

function syncSearchControls() {
  const reference = state.visualQuery;
  const scene = state.sceneSearch;
  $('#searchMixed').setAttribute('aria-pressed', String(!reference && !scene));
  $('#searchScene').setAttribute('aria-pressed', String(!reference && scene));
  $('#clearVisualSearch').hidden = !reference;
  $('#minimumMatch').hidden = !(reference || scene);
  if ($('#minimumMatch').hidden) $('#minimumMatch').value = '';
  $('#precisionSearch').disabled = Boolean(reference || scene);
  $('#saveSmartAlbum').disabled = Boolean(reference && !reference.sourceId);
  $('#updateSmartAlbum').disabled = $('#saveSmartAlbum').disabled;
  $('#saveSmartAlbum').title = reference && !reference.sourceId ? '临时参考图不会保存在相册中，请选择库内素材' : '';
  $('#kindFilters [data-kind="audio"]').disabled = Boolean((reference && (!reference.sourceId || reference.page)) || scene);
  $('#returnToSearchProject').hidden = !$('#visualProjectFilter').value;
  const button = $('#clearProjectRules');
  button.hidden = !state.projectSearchRules;
  if (state.projectSearchRules) {
    const labels = {folder_id:'文件夹', status:'状态', status_is_empty:'未设状态', tags:'项目标签',
      min_rating:'最低评级', max_rating:'最高评级', creator_id:'创建人', assignee_id:'负责人', color_family:'色系',
      created_from:'创建日期', created_to:'创建日期', updated_from:'修改日期', updated_to:'修改日期',
      comment_contains:'评论', description_contains:'描述'};
    const active = [...new Set(Object.keys(state.projectSearchRules).map(key => labels[key]).filter(Boolean))];
    button.textContent = `项目筛选 · ${active.length} ×`;
    button.title = `取消项目筛选（${active.join('、')}）`;
    button.setAttribute('aria-label', button.title);
  }
  $('#mainSearchInput').placeholder = scene ? '描述画面，例如“夕阳下的海边和帆船”' : '输入关键词，或直接选择筛选条件';
  $$('#kindFilters [data-kind]').forEach(el => {
    el.classList.toggle('active', el.dataset.kind === state.kind);
    el.setAttribute('aria-pressed', String(el.dataset.kind === state.kind));
  });
  renderWorkbenchFilters('search');
}

function resetSearchResults() {
  state.searchSequence++;
  state.searchQuery = state.currentSearchFeedbackQuery = '';
  state.searchHasMore = false;
  state.searchResults = [];
  state.searchOffset = state.searchTotal = 0;
  $('#searchMore').hidden = true;
  $('#searchResults').replaceChildren();
  $('#searchSummary').textContent = '';
  clearInspectorForVisualSearch();
}

function clearCriteria() {
  state.projectSearchRules = null;
  restoreMediaValues('search');
  for (const name of ['Library', 'DateFrom', 'DateTo', 'Person', 'Place', 'Event', 'Tag']) {
    $('#search' + name).value = '';
  }
  $('#searchFavorite').checked = false;
  $('#visualProjectFilter').value = '';
  $('#minimumMatch').value = '';
  state.kind = '';
  renderLibTrees();
  syncSearchControls();
}

function selectTextMode(scene, value = state.visualQuery ? '' : $('#mainSearchInput').value) {
  state.visualQuery = null;
  state.sceneSearch = scene;
  if (scene && state.kind === 'audio') state.kind = '';
  resetSearchResults();
  syncSearchControls();
  $('#mainSearchInput').value = value;
  $('#mainSearchInput').focus();
  if (value.trim() || (!scene && (state.kind || searchFilterParams().size))) return runSearch(value);
  $('#searchResults').innerHTML = scene
    ? '<div class="empty-state"><b>描述你想找的画面</b><p>仅匹配已索引的图片、视频帧和文档页面。选择项目后只查当前版本。</p></div>'
    : '<div class="empty-state"><b>搜索文件名和内容</b><p>可以选择项目或资料来源来缩小范围。</p></div>';
}

function renderSearchResults(data, append, refining = false) {
  state.searchTotal = Number(data.total || 0);
  state.searchHasMore = Boolean(data.has_more);
  state.searchOffset = Number(data.offset || 0) + data.results.length;
  if (append) {
    const seen = new Set(state.searchResults.map(item => item.id));
    state.searchResults.push(...data.results.filter(item => !seen.has(item.id)));
  } else {
    state.searchResults = data.results;
  }
  const visual = Boolean(state.visualQuery || state.sceneSearch);
  const label = data.mode === 'filters' ? '按修改时间排序' : state.visualQuery ? (data.mode === 'similar' ? '相似内容 · 语义索引' : '相似画面')
    : state.sceneSearch ? 'AI 搜画面'
    : [data.precise ? '综合搜索 · 精准重排' : data.semantic ? '全文 + 语义' : '全文索引', data.multimodal ? '素材语义' : ''].filter(Boolean).join(' + ');
  const dateHint = data.applied_filters
    ? ` · 已识别日期 ${esc(data.applied_filters.date_from)} 至 ${esc(data.applied_filters.date_to)}` : '';
  const count = data.mode === 'filters' ? `共 ${fmtCount(data.total)} 个文件 · ` : visual ? '' : `约 ${fmtCount(data.total)} 个候选 · `;
  $('#searchSummary').innerHTML = `${count}已显示 ${fmtCount(state.searchResults.length)} 个 · ${label}${dateHint}${refining ? '<span class="refining"><i></i>正在优化排序</span>' : ''}`;
  if (state.searchResults.length) {
    renderFileList($('#searchResults'), state.searchResults);
  } else {
    const reason = data.empty_reason === 'scope' ? '当前范围没有可搜索的素材。请检查项目当前版本和筛选条件。'
      : data.empty_reason === 'unindexed' ? '参考素材还没有可用的语义索引。'
      : visual && $('#minimumMatch').value ? '试试降低相似度，或清除其他筛选条件。'
      : visual ? '请换一种描述、放宽条件，或在索引管理中确认画面已完成索引。'
      : '试试文件名、其他关键词，或放宽筛选条件。';
    $('#searchResults').innerHTML = `<div class="empty-state"><span class="empty-icon">${icon('search')}</span><b>没有找到相关内容</b><p>${reason}</p></div>`;
  }
  $('#searchMore').hidden = refining || !state.searchHasMore || (data.mode !== 'filters' && state.searchOffset > 1000);
  $('#searchMore').disabled = false;
}

function searchError(error, append) {
  $('#searchMore').disabled = false;
  if (append) return toast(error.message, true);
  $('#searchSummary').textContent = '搜索未完成';
  const retry = state.visualQuery && (!error.status || error.status >= 500);
  const results = $('#searchResults');
  results.innerHTML = `<div class="empty-state" role="alert"><b>暂时无法搜索</b><p>${esc(error.message)}</p>
    ${retry ? '<button type="button" class="secondary" data-retry-visual>重新检索</button>' : ''}</div>`;
  results.querySelector('[data-retry-visual]')?.addEventListener('click', () => refreshVisualSearch());
}

async function runSearch(query, append = false) {
  const value = String(query || '').trim();
  if (!value && (state.sceneSearch || !(state.kind || searchFilterParams().size))) {
    if (!append) {
      state.visualQuery = null;
      resetSearchResults();
      syncSearchControls();
      $('#searchResults').innerHTML = state.sceneSearch
        ? '<div class="empty-state"><b>描述你想找的画面</b></div>'
        : '<div class="empty-state"><b>输入关键词或选择筛选条件</b><p>按类型、来源、项目或媒体属性筛选，也可以把常用条件保存为智能相册。</p></div>';
    }
    return;
  }
  if (append && (state.searchQuery !== value || !state.searchHasMore)) return;
  if (!append) {
    state.visualQuery = null;
    resetSearchResults();
    syncSearchControls();
    showView('search');
    $('#mainSearchInput').value = value;
    state.searchQuery = value;
    state.currentSearchFeedbackQuery = state.sceneSearch ? '' : value;
    state.searchRanking = {semantic: false, precise: false};
    $('#searchSummary').textContent = '正在本地检索…';
    $('#searchResults').innerHTML = state.sceneSearch
      ? '<div class="empty-state"><b>正在匹配已索引的画面…</b></div>'
      : '<div class="empty-state"><b>正在搜索文件名与内容…</b></div>';
  }
  const sequence = ++state.searchSequence;
  const params = searchFilterParams();
  params.set('q', value);
  params.set('kind', state.kind);
  params.set('limit', '20');
  params.set('offset', String(state.searchOffset));
  params.set('precise', String(state.searchRanking.precise));
  params.set('semantic', String(state.searchRanking.semantic));
  if (state.sceneSearch) params.set('scene', 'true');
  $('#searchMore').disabled = true;
  try {
    const fast = await api(`/api/search?${params}`);
    if (sequence !== state.searchSequence) return;
    const refine = value && !state.sceneSearch && !append && (state.preciseSearch || fast.multimodal_available);
    renderSearchResults(fast, append, refine);
    if (!refine) return;
    const precise = Boolean(state.preciseSearch);
    params.set('precise', String(precise));
    params.set('semantic', 'true');
    try {
      const ranked = await api(`/api/search?${params}`);
      if (sequence !== state.searchSequence) return;
      state.searchRanking = {semantic: true, precise};
      renderSearchResults(ranked, false);
    } catch (error) {
      if (sequence !== state.searchSequence) return;
      if ($('#visualProjectFilter').value || [401,403,404].includes(error.status)) throw error;
      renderSearchResults(fast, false);
      toast('暂时无法优化排序，保留全文检索结果');
    }
  } catch (error) {
    if (sequence === state.searchSequence) searchError(error, append);
  }
}

// Only inherit filters from the surface that supplied the reference asset.
function prepareVisualSearch() {
  if ($('#view-search').classList.contains('active')) return;
  clearCriteria();
  if (!$('#view-library').classList.contains('active')) return;
  restoreMediaValues('search', mediaValues('library'));
  restoreSearchOption($('#searchLibrary'), $('#librarySource').value, '资料来源');
  restoreSearchOption($('#searchTag'), $('#libraryTag').value, '标签');
  $('#searchFavorite').checked = $('#libraryFavorite').checked;
  const kind = $('#libraryKind').value;
  if (['image', 'video', 'document', 'audio'].includes(kind)) state.kind = kind;
  renderLibTrees();
}

function runSimilarSearch(fileId, name, page = null) {
  prepareVisualSearch();
  return runVisualSearch(null, {sourceId: fileId, page, label: `相似于：${name}${page ? ' · 第 ' + page + ' 页' : ''}`,
    kind: state.kind || 'visual'});
}

function libraryParams(offset = 0) {
  const params = new URLSearchParams({
    limit: '60',
    offset: String(offset),
    sort: $('#librarySort').value,
  });
  const values = {
    kind: $('#libraryKind').value,
    status: $('#libraryStatus').value,
    library_id: $('#librarySource').value,
    tag: $('#libraryTag').value,
  };
  Object.entries(values).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  for (const [key, value] of Object.entries(mediaValues('library'))) params.set(key, value);
  if ($('#libraryFavorite').checked) params.set('favorite', 'true');
  return params;
}

let fileListRequest = 0;
async function loadLibraryFiles(reset = false) {
  const seq = ++fileListRequest, user = state.user;
  renderWorkbenchFilters('library');
  if (reset) {
    state.libraryItems = [];
    state.libraryOffset = 0;
  }
  $('#librarySummary').textContent = '正在读取资料…';
  try {
    const data = await api(`/api/files?${libraryParams(state.libraryOffset)}`);
    if (seq !== fileListRequest || user !== state.user) return;
    const seen = new Set(state.libraryItems.map(item => item.id));
    state.libraryItems.push(...data.items.filter(item => !seen.has(item.id)));
    state.libraryOffset += data.items.length;
    state.libraryTotal = Number(data.total || 0);
    $('#librarySummary').textContent = state.libraryItems.length === state.libraryTotal
      ? `共 ${fmtCount(data.total)} 个文件` : `已显示 ${fmtCount(state.libraryItems.length)} / ${fmtCount(data.total)} 个文件`;
    if (state.libraryItems.length) {
      renderFileList($('#libraryResults'), state.libraryItems);
    } else {
      $('#libraryResults').innerHTML = '<div class="empty-state"><span class="empty-icon">' + icon('library') + '</span><b>这个筛选下没有文件</b><p>可以调整类型、索引状态或标签。</p></div>';
    }
    $('#libraryMore').hidden = !data.items.length || state.libraryOffset >= state.libraryTotal;
    sourceSetup.refresh();
  } catch (error) {
    if (seq !== fileListRequest || user !== state.user) return;
    toast(error.message, true);
    if (!reset && state.libraryItems.length) {
      $('#librarySummary').textContent = `已显示 ${fmtCount(state.libraryItems.length)} 个 · 加载失败，请重试`;
      return;
    }
    $('#librarySummary').textContent = '读取失败';
    $('#libraryMore').hidden = true;
    $('#libraryResults').innerHTML = '<div class="empty-state"><b>资料加载失败</b></div>';
  }
}

function editSmartAlbum(album) {
  state.editingAlbum = album;
  $('#editSmartAlbum').hidden = !album;
  $('#editingAlbumName').textContent = album ? `编辑「${album.name}」` : '';
  $('#saveSmartAlbum').textContent = album ? '另存为新相册' : '保存为智能相册';
}

function smartAlbumCard(album) {
  const filters = Object.entries(album.filters || {}).filter(([key, value]) =>
    !['scene','source_id','source_page'].includes(key) && (value || value === 0 && key !== 'min_score')).length;
  const kind = {image:'图片', video:'视频', document:'文档', audio:'音频'}[album.kind] || '全部类型';
  return `<article class="smart-album-card" data-smart-album="${album.id}"><span>${icon('album')}</span><div><h3>${esc(album.name)}</h3><p>${esc(album.query || "按条件自动归集")}</p><small>${album.filters?.source_id ? '找相似 · ' : album.filters?.scene ? 'AI 搜画面 · ' : ''}${kind} · ${filters} 个筛选条件</small></div><button class="danger" data-delete-smart-album="${album.id}">删除</button></article>`;
}

async function loadSmartAlbums() {
  const request = state.albumListRequest = Symbol();
  const token = state.token;
  const list = $('#smartAlbumList');
  if (!state.user?.id) {
    list.innerHTML = '<div class="empty-state compact"><b>使用本地账号登录后可创建智能相册</b></div>';
    return;
  }
  try {
    const albums = await api('/api/smart-albums');
    if (token !== state.token || request !== state.albumListRequest) return;
    state.smartAlbums = albums;
    list.innerHTML = state.smartAlbums.length
      ? state.smartAlbums.map(smartAlbumCard).join('')
      : '<div class="empty-state compact"><b>还没有智能相册</b><p>在智能搜索中设置条件，然后点击“保存为智能相册”。</p></div>';
  } catch (error) {
    if (token === state.token && request === state.albumListRequest) toast(error.message, true);
  }
}

function resetAlbumDetail() {
  state.albumRequest = null;
  state.currentSmartAlbumId = null;
  $('#smartAlbumDetail').replaceChildren();
  $('#smartAlbumDetail').hidden = true;
  $('#smartAlbumList').hidden = false;
}

async function openSmartAlbum(albumId, offset = 0) {
  if (!offset) resetAlbumDetail();
  const request = state.albumRequest = Symbol();
  const detail = $('#smartAlbumDetail');
  const load = $('[data-album-more]', detail);
  if (load) load.disabled = true;
  try {
    const data = await api(`/api/smart-albums/${albumId}/items?limit=40&offset=${offset}`);
    if (state.albumRequest !== request) return;
    if (offset && state.smartAlbums.find(a => a.id === Number(albumId))?.updated_at !== data.album.updated_at) {
      toast('相册条件已变更，正在刷新');
      return openSmartAlbum(albumId);
    }
    state.currentSmartAlbumId = Number(albumId);
    state.smartAlbums = state.smartAlbums.map(a => a.id === data.album.id ? data.album : a);
    if (!offset) {
      detail.hidden = false;
      detail.innerHTML = `<div class="person-detail-head"><button class="secondary" data-smart-album-back>返回智能相册</button><div><span class="eyebrow">${data.album.filters?.source_id ? '找相似' : data.album.filters?.scene ? 'AI 搜画面' : '动态结果'}</span><h2>${esc(data.album.name)}</h2><p>${esc(data.album.query || "按条件自动归集")} · <span data-album-count></span></p></div><div class="album-tools"><button class="secondary" data-refresh-album>刷新</button><button class="secondary" data-use-smart-album="${data.album.id}">在搜索中打开并编辑</button></div></div><div class="results-grid"></div><button data-album-more class="secondary load-more">加载更多</button>`;
      $('#smartAlbumList').hidden = true;
    }
    const grid = $('.results-grid', detail);
    const ids = new Set($$('[data-file]', grid).map(el => Number(el.dataset.file)));
    grid.insertAdjacentHTML('beforeend', data.results.filter(r => !ids.has(r.id)).map(item => resultCard(item, detail.id)).join(''));
    const count = $$('[data-file]', grid).length;
    if (!count) grid.innerHTML = '<div class="empty-state compact"><b>当前没有匹配文件</b></div>';
    $('[data-album-count]', detail).textContent = `已显示 ${count} 项`;
    const more = $('[data-album-more]', detail);
    const next = offset + data.results.length;
    more.dataset.albumMore = String(next);
    more.hidden = !data.has_more || next <= offset || (data.mode !== 'filters' && next > 1000);
    more.disabled = false;
    loadResultThumbnails(detail);
  } catch (error) {
    if (state.albumRequest !== request) return;
    if (offset && load) load.disabled = false;
    else resetAlbumDetail();
    toast(error.message, true);
  }
}

function resetConversation() {
  state.currentConversationId = null;
  $('#conversationSelect').value = '';
  $('#deleteConversation').hidden = true;
  $('#conversation').innerHTML = `<div class="assistant-message"><span class="avatar">${icon('model')}</span><div>你可以直接提问。我会先检索本地资料，再给出带来源的回答。</div></div>`;
}

function sourceButton(source, index) {
  const label = source.source_label ? ` · ${source.source_label}` : source.match_time != null ? ` · ${fmtDuration(source.match_time)}` : '';
  return `<button data-file="${source.id}" data-time="${source.match_time ?? ''}">[${index + 1}] ${esc(source.path || source.name)}${esc(label)}</button>`;
}

function renderConversationMessages(messages) {
  const avatar = `<span class="avatar">${icon('model')}</span>`;
  $('#conversation').innerHTML = messages.length
    ? messages.map(message => {
        if (message.role === 'user') return `<div class="user-message"><div>${esc(message.content)}</div></div>`;
        const citations = message.sources?.length
          ? `<div class="citation-list">${message.sources.map(sourceButton).join('')}</div>`
          : '';
        return `<div class="assistant-message">${avatar}<div>${esc(message.content).replace(/\n/g, '<br>')}${citations}</div></div>`;
      }).join('')
    : `<div class="assistant-message">${avatar}<div>这是一个新对话，可以继续提问。</div></div>`;
}

async function loadConversations() {
  if (!state.user?.id) return;
  try {
    state.conversations = await api('/api/conversations');
    $('#conversationSelect').innerHTML = '<option value="">对话记录</option>' + state.conversations.map(item => `<option value="${item.id}">${esc(item.title)} · ${fmtCount(item.message_count)} 条</option>`).join('');
    if (state.currentConversationId) $('#conversationSelect').value = String(state.currentConversationId);
  } catch {}
}

async function openConversation(conversationId) {
  if (!conversationId) return resetConversation();
  try {
    const data = await api(`/api/conversations/${conversationId}`);
    state.currentConversationId = Number(conversationId);
    $('#conversationSelect').value = String(conversationId);
    $('#deleteConversation').hidden = false;
    renderConversationMessages(data.messages || []);
  } catch (error) {
    toast(error.message, true);
  }
}

function timelineCard(item) {
  const visual = hasVisualThumbnail(item)
    ? `<img loading="lazy" data-thumbnail="${matchThumbnail(item)}" alt="${esc(item.name)}">`
    : `<span class="timeline-file-icon">${filePlaceholder(item)}</span>`;
  const duration = item.duration ? `<span>${fmtDuration(item.duration)}</span>` : '';
  return `<article class="timeline-card" data-file="${item.id}" tabindex="0" role="button"><div class="timeline-thumb">${visual}${duration}</div><div><b>${esc(item.name)}</b><small>${esc(fileKindLabel(item.kind))} · ${fmtBytes(item.size)}</small></div></article>`;
}

function renderTimeline() {
  const groups = new Map();
  state.timelineItems.forEach(item => {
    const key = item.timeline_date || '时间未知';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });
  $('#timelineList').innerHTML = groups.size
    ? [...groups.entries()].map(([date, items]) => `<section class="timeline-day"><div class="timeline-day-head"><time>${esc(fmtDate(date))}</time><span>${fmtCount(items.length)} 项</span></div><div class="timeline-grid">${items.map(timelineCard).join('')}</div></section>`).join('')
    : '<div class="empty-state"><span class="empty-icon">' + icon('timeline') + '</span><b>这个时间范围没有文件</b><p>可以切换年份、月份或文件类型。</p></div>';
  loadResultThumbnails($('#timelineList'));
}

let timelineRequest = 0;
async function loadTimeline(reset = false) {
  const request = ++timelineRequest;
  $('#timelineMore').disabled = true;
  if (reset) {
    state.timelineItems = [];
    state.timelineOffset = 0;
  }
  const params = new URLSearchParams({ limit: '120', offset: String(state.timelineOffset) });
  const year = $('#timelineYear').value;
  const month = $('#timelineMonth').value;
  const kind = $('#timelineKind').value;
  if (year) params.set('year', year);
  if (month) params.set('month', month);
  if (kind) params.set('kind', kind);
  try {
    const data = await api(`/api/timeline?${params}`);
    if (request !== timelineRequest) return;
    if (!$('#timelineYear').dataset.ready) {
      $('#timelineYear').insertAdjacentHTML('beforeend', data.years.map(item => `<option value="${item.year}">${item.year} 年 · ${fmtCount(item.count)}</option>`).join(''));
      $('#timelineYear').dataset.ready = '1';
    }
    state.timelineItems.push(...data.items);
    state.timelineOffset = state.timelineItems.length;
    $('#timelineSummary').textContent = `共 ${fmtCount(data.total)} 项 · 已显示 ${fmtCount(state.timelineItems.length)} 项`;
    $('#timelineMore').hidden = state.timelineItems.length >= data.total;
    renderTimeline();
  } catch (error) {
    if (request !== timelineRequest) return;
    $('#timelineSummary').textContent = '读取失败';
    $('#timelineMore').hidden = true;
    toast(error.message, true);
    $('#timelineList').innerHTML = '<div class="empty-state"><b>时间线加载失败</b><p>请稍后重试。</p></div>';
  } finally {
    if (request === timelineRequest) $('#timelineMore').disabled = false;
  }
}

function organizerItem(item, mode) {
  const visual = ['image', 'video'].includes(item.kind)
    ? `<img loading="lazy" data-thumbnail="${matchThumbnail(item)}" alt="${esc(item.name)}">`
    : icon('files');
  const distance = item.distance != null ? `<span class="distance-tag">差异 ${item.distance}</span>` : '';
  const recycle = mode === 'duplicates' && isAdmin()
    ? item.recommended_keep
      ? '<span class="keep-tag">推荐保留</span>'
      : `<label class="duplicate-select"><input type="checkbox" data-duplicate-file="${item.id}" checked><span>批量处理</span></label><button class="recycle-action" data-recycle-file="${item.id}">${icon('recycle')}单独移入回收站</button>`
    : '';
  return `<article class="organizer-item" data-file="${item.id}"><div>${visual}</div><b>${esc(item.name)}</b><small>${fmtBytes(item.size)} · ${esc(item.relative_path)}</small>${distance}${recycle}</article>`;
}

function organizerGroup(group, index, mode) {
  const title = mode === 'duplicates' ? `重复组 ${index + 1}` : `相似组 ${index + 1}`;
  const note = mode === 'duplicates'
    ? `${fmtCount(group.member_count)} 个完全相同文件 · 可回收 ${fmtBytes(group.reclaimable_bytes)}`
    : `${fmtCount(group.member_count)} 张视觉相似照片`;
  return `<section class="organizer-group"><div class="organizer-group-head"><div><h3>${title}</h3><p>${note}</p></div><span>${mode === 'duplicates' ? '内容指纹一致' : '感知哈希相近'}</span></div><div class="organizer-items">${group.items.map(item => organizerItem(item, mode)).join('')}</div></section>`;
}

function updateDuplicateSelection() {
  $('#duplicateSelectedCount').textContent = fmtCount($$('[data-duplicate-file]:checked').length);
  $('#duplicateBulkToolbar').hidden = state.organizerMode !== 'duplicates' || !isAdmin();
}

async function loadOrganizer() {
  try {
    const [duplicates, similar] = await Promise.all([
      api('/api/organizer/duplicates?limit=30'),
      api('/api/organizer/similar?limit=30'),
    ]);
    $('#organizerOverview').innerHTML = [
      statsCard('重复文件组', fmtCount(duplicates.total), `预计可回收 ${fmtBytes(duplicates.reclaimable_bytes)}`, 'duplicate'),
      statsCard('相似照片组', fmtCount(similar.total), '仅展示候选，不自动删除', 'timeline'),
    ].join('');
    const data = state.organizerMode === 'duplicates' ? duplicates : similar;
    $('#organizerGroups').innerHTML = data.groups.length
      ? data.groups.map((group, index) => organizerGroup(group, index, state.organizerMode)).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('duplicate') + '</span><b>还没有分析结果</b><p>' + (isAdmin() ? '点击右上角按钮启动本地分析。' : '请联系管理员启动分析。') + '</p></div>';
    updateDuplicateSelection();
    loadResultThumbnails($('#organizerGroups'));
  } catch (error) {
    toast(error.message, true);
  }
}

function isAdmin() {
  return ['owner', 'admin'].includes(state.user?.role);
}

function applyRole() {
  if (!state.authReady) {
    state.visualQuery = null;
    state.sceneSearch = false;
    resetAlbumDetail();
    state.smartAlbums = [];
    state.albumListRequest = null;
    editSmartAlbum(null);
    $('#smartAlbumList').replaceChildren();
    const select = $('#visualProjectFilter');
    select.projectRequest = null;
    select.replaceChildren(new Option('不限项目', ''));
    if (state.searchQuery || state.searchResults.length || $('#mainSearchInput').value) {
      resetSearchResults();
      $('#mainSearchInput').value = '';
      syncSearchControls();
    }
  }
  if (!state.authReady && $('#imageSearchModal').classList.contains('open')) closeModal($('#imageSearchModal'));
  const admin = isAdmin();
  $$('.admin-only, .organizer-actions').forEach(element => { element.hidden = !admin; });
  $$('.personal-only').forEach(element => { element.hidden = !state.user?.id; });
  sourceSetup.authChanged();
  const shortcut = $('#settingsButton');
  shortcut.title = admin ? '运维与备份' : '资料来源';
  shortcut.setAttribute('aria-label', shortcut.title);
  if (!state.authReady) setSidebar(false);
  const label = state.user?.display_name || '私有空间';
  $('.workspace-pill span').textContent = label;
  $('.workspace-pill i').textContent = state.user?.role?.toUpperCase() || 'LOCAL';
  $('#authTitle').textContent = state.user ? `已连接：${label}` : '连接私有空间';
  $('#authDescription').textContent = state.user
    ? `${state.user.username} · ${state.user.role === 'owner' ? '系统管理员' : state.user.role === 'admin' ? '管理员' : '普通成员'}`
    : '请使用在 NAS AI Space 中创建的账号登录。这里的账号与 NAS 系统账号相互独立。';
  $('#accountChangeHint').hidden = $('#logoutButton').hidden = !state.user;
  renderWorkspaceBranding();
}

function showBrandImage(element, source) {
  element.hidden = !source;
  if (source) element.src = source;
  else element.removeAttribute('src');
}

function renderWorkspaceBranding() {
  const brand = state.branding;
  const name = brand?.name || 'NAS AI Space';
  $('#workspaceBrandName').textContent = name;
  $('.brand').style.setProperty('--site-brand', brand?.color || '');
  showBrandImage($('#workspaceBrandLogo'), brand?.logo);
  $('#workspaceBrandMark').hidden = Boolean(brand?.logo);
  $('#loginBrandName').textContent = name;
  $('#loginBrand').hidden = Boolean(state.user) || (!brand?.poster && !brand?.logo && name === 'NAS AI Space');
  $('#loginBrand').style.setProperty('--site-brand', brand?.color || '');
  showBrandImage($('#loginBrandLogo'), brand?.logo);
  showBrandImage($('#loginBrandPoster'), brand?.poster);
  const mark = $('#workspaceWatermark');
  mark.textContent = state.user ? brand?.internal_watermark || '' : '';
  mark.hidden = !mark.textContent || state.publicMode;
  document.title = name + ' · 本地 AI 生产力平台';
}

let brandDraft = null;
const brandForm = $('#workspaceBrandingForm');
const brandPreview = $('#workspaceBrandingPreview');
$('.brand-mark', brandPreview).append($('#workspaceBrandMark svg').cloneNode(true));

function renderBrandPreview() {
  if (!brandDraft) return;
  const fields = brandForm.elements;
  const name = fields.name.value.trim() || 'NAS AI Space';
  brandPreview.style.setProperty('--site-brand', fields.color.value);
  $$('[data-brand-name]', brandPreview).forEach(node => { node.textContent = name; });
  const {logo, poster} = brandDraft.images;
  for (const image of $$('[data-brand-preview]', brandPreview)) {
    showBrandImage(image, brandDraft.images[image.dataset.brandPreview]);
  }
  $('.brand-mark', brandPreview).hidden = Boolean(logo);
  const showLogin = Boolean(logo || poster || name !== 'NAS AI Space');
  $('.login-brand', brandPreview).hidden = !showLogin;
  $('[data-brand-default]', brandPreview).hidden = showLogin;
  const sample = $('.stamp-sample', brandForm);
  const position = fields.stamp_position.value === 'auto' ? 'br' : fields.stamp_position.value;
  const alignment = {t:'start', l:'start', c:'center', b:'end', r:'end'};
  sample.style.placeItems = alignment[position[0]] + ' ' + alignment[position[1]];
  $('span', sample).style.width = Math.max(12, Math.min(70, Number(fields.stamp_scale.value))) + '%';
  $('b', sample).textContent = fields.stamp_text.value;
  showBrandImage($('img', sample), brandDraft.images.stamp_image);
  const status = $('#brandPreviewStatus');
  const errors = Object.values(brandDraft.errors).filter(Boolean).join(' · ');
  status.textContent = errors || (brandDraft.pending.size ? '正在生成预览…' : '');
  status.hidden = !status.textContent;
  status.classList.toggle('error', Boolean(errors));
  $('button.primary', brandForm).disabled = brandDraft.saving || !status.hidden;
}

for (const key of ['name', 'color','stamp_text','stamp_position','stamp_scale']) brandForm.elements[key].addEventListener('input', renderBrandPreview);
for (const key of ['logo', 'poster', 'stamp_image']) {
  const input = brandForm.elements[key];
  const remove = brandForm.elements[`remove_${key}`];
  remove.addEventListener('change', () => {
    input.value = '';
    brandDraft.pending.delete(key);
    delete brandDraft.errors[key];
    delete brandDraft.uploads[key];
    brandDraft.images[key] = remove.checked ? '' : brandDraft.original[key];
    renderBrandPreview();
  });
  input.addEventListener('change', async () => {
    const draft = brandDraft;
    const file = input.files[0];
    remove.checked = false;
    remove.disabled = !draft.original[key] && !file;
    delete draft.errors[key];
    delete draft.uploads[key];
    draft.images[key] = draft.original[key];
    if (!file) {
      draft.pending.delete(key);
      return renderBrandPreview();
    }
    draft.pending.add(key);
    renderBrandPreview();
    const current = () => draft === brandDraft && file === input.files[0];
    try {
      const data = await readBrandFile(file, key);
      if (!current()) return;
      const result = await api('/api/branding/preview', {method: 'POST', body: JSON.stringify({[key]: data})});
      if (current()) {
        draft.images[key] = result[key];
        draft.uploads[key] = data;
      }
    } catch (error) {
      if (current()) draft.errors[key] = error.message;
    } finally {
      if (current()) {
        draft.pending.delete(key);
        renderBrandPreview();
      }
    }
  });
}

async function openWorkspaceBranding() {
  try {
    const brand = await api('/api/branding/workspace');
    const form = $('#workspaceBrandingForm');
    form.reset();
    for (const key of ['name', 'color', 'share_origin', 'internal_watermark', 'watermark_resolution', 'stamp_text', 'stamp_position']) form.elements[key].value = brand[key];
    updateBrandingAccessAddress();
    form.elements.stamp_scale.value = brand.stamp_scale ?? 55;
    brandDraft = {original: brand, images: {stamp_image: brand.stamp_image, logo: brand.logo, poster: brand.poster}, pending: new Set(), errors: {}, uploads: {}};
    for (const key of ['logo', 'poster', 'stamp_image']) form.elements[`remove_${key}`].disabled = !brand[key];
    renderBrandPreview();
    openModal($('#workspaceBrandingModal'));
    form.closest('.modal-card').scrollTop = 0;
  } catch (error) { toast(error.message, true); }
}

async function readBrandFile(file, key = 'logo') {
  if (!file?.name && !file?.size) return '';
  if (!file.size) throw new Error('图片不能为空，请重新选择');
  if (key === 'poster' && file.size > 512 * 1024) throw new Error('登录海报不能超过 512 KB');
  if (file.size > 1024 * 1024) throw new Error('品牌标识不能超过 1 MB');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = () => reject(new Error('品牌图片读取失败'));
    reader.readAsDataURL(file);
  });
}

const updateBrandingAccessAddress = window.NASAccessAddress.bind($('#workspaceBrandingForm'));
const updateShareAccessAddress = window.NASAccessAddress.bind($('#shareForm'));
$('#openWorkspaceBranding').addEventListener('click', openWorkspaceBranding);
$('#workspaceBrandingForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = form.elements;
  const button = $('button.primary', form);
  const draft = brandDraft;
  if (!draft || button.disabled) return;
  const payload = {...draft.uploads, stamp_scale: Number(fields.stamp_scale.value)};
  for (const key of ['name', 'color', 'share_origin', 'internal_watermark', 'watermark_resolution', 'stamp_text', 'stamp_position']) payload[key] = fields[key].value.trim();
  draft.saving = true;
  button.disabled = true;
  try {
    for (const key of ['logo', 'poster', 'stamp_image']) {
      if (fields[`remove_${key}`].checked) payload[key] = '';
    }
    state.branding = await api('/api/branding/workspace', {method: 'PUT', body: JSON.stringify(payload)});
    renderWorkspaceBranding();
    if (draft === brandDraft) closeModal($('#workspaceBrandingModal'));
    toast('品牌设置已保存');
  } catch (error) { toast(error.message, true); }
  finally {
    draft.saving = false;
    renderBrandPreview();
  }
});

function personCard(person) {
  const visual = person.cover_face_id
    ? `<img loading="lazy" data-thumbnail="/api/faces/${person.cover_face_id}/thumbnail" alt="${esc(person.name)}">`
    : `<span>${icon('people')}</span>`;
  const select = isAdmin() ? `<label class="card-select"><input type="checkbox" data-select-person="${person.id}"><span></span></label>` : '';
  return `<article class="person-card" data-person="${person.id}"><div class="person-cover">${visual}${select}</div><div><h3>${esc(person.name)}</h3><p>${fmtCount(person.file_count)} 张照片 · ${fmtCount(person.face_count)} 张人脸</p></div></article>`;
}

function updatePeopleSelection() {
  const count = $$('[data-select-person]:checked').length;
  $('#peopleSelectedCount').textContent = fmtCount(count);
  $('#mergePeople').disabled = count < 2;
  $('#hidePeople').disabled = !count;
}

async function loadPeople(reset = false) {
  if (reset) {
    state.peopleItems = [];
    state.peopleOffset = 0;
  }
  $('#personDetail').hidden = true;
  $('#peopleGrid').hidden = false;
  try {
    const data = await api(`/api/people?limit=60&offset=${state.peopleOffset}`);
    state.peopleItems.push(...data.items);
    state.peopleOffset = state.peopleItems.length;
    $('#peopleSummary').innerHTML = [
      statsCard('已聚类人物', fmtCount(data.total), '可随时重命名', 'people'),
      statsCard('已归类人脸', fmtCount(data.faces), '特征仅保存在本机', 'check'),
    ].join('');
    $('#peopleGrid').innerHTML = state.peopleItems.length
      ? state.peopleItems.map(personCard).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('people') + '</span><b>还没有人物分组</b><p>管理员运行识别后，系统会自动聚类至少出现两次的人物。</p></div>';
    $('#peopleMore').hidden = !data.has_more;
    updatePeopleSelection();
    loadResultThumbnails($('#peopleGrid'));
  } catch (error) {
    toast(error.message, true);
  }
}

function curationFileCard(item, mode) {
  const visual = ['image', 'video'].includes(item.kind)
    ? `<img loading="lazy" data-thumbnail="${matchThumbnail(item)}" alt="${esc(item.name)}">`
    : icon('files');
  const value = mode === 'person' ? item.face_id : item.id;
  return `<article class="timeline-card curation-file" data-file="${item.id}" tabindex="0" role="button"><div class="timeline-thumb">${visual}<label class="card-select admin-only"><input type="checkbox" data-curation-item="${value}"><span></span></label></div><div><b>${esc(item.name)}</b><small>${esc(fileKindLabel(item.kind))} · ${fmtBytes(item.size)}</small></div></article>`;
}

async function openPerson(personId) {
  try {
    const data = await api(`/api/people/${personId}`);
    $('#peopleGrid').hidden = true;
    const detail = $('#personDetail');
    detail.hidden = false;
    detail.dataset.personId = personId;
    detail.innerHTML = `<div class="person-detail-head"><button class="secondary" data-person-back>返回人物列表</button><div><span class="eyebrow">人物照片</span><h2>${esc(data.person.name)}</h2><p>${fmtCount(data.files.length)} 个文件</p></div>${isAdmin() ? `<div class="detail-actions"><button class="secondary" data-person-rename="${personId}" data-person-name="${esc(data.person.name)}">重命名</button><button class="secondary" id="personSetCover">设为封面</button><button class="secondary" id="personSplit">拆分所选</button></div>` : ''}</div><div class="timeline-grid">${data.files.map(item => curationFileCard(item, 'person')).join('')}</div>`;
    loadResultThumbnails(detail);
  } catch (error) {
    toast(error.message, true);
  }
}

function albumCard(item, type) {
  const visual = item.cover_file_id
    ? `<img loading="lazy" data-thumbnail="/api/files/${item.cover_file_id}/thumbnail" alt="${esc(item.name)}">`
    : `<span>${icon(type === 'place' ? 'place' : 'event')}</span>`;
  const detail = type === 'place'
    ? `${Number(item.latitude).toFixed(3)}, ${Number(item.longitude).toFixed(3)} · 半径 ${Math.max(0, Number(item.radius_m || 0) / 1000).toFixed(1)} km`
    : `${fmtDate(item.start_at)}${item.end_at && item.end_at !== item.start_at ? `－${fmtDate(item.end_at)}` : ''}`;
  const select = type === 'event' && isAdmin()
    ? `<label class="card-select"><input type="checkbox" data-select-event="${item.id}"><span></span></label>`
    : '';
  return `<article class="album-card" data-${type}="${item.id}"><div class="album-cover">${visual}${select}</div><div><h3>${esc(item.name)}</h3><p>${fmtCount(item.file_count)} 个文件</p><small>${esc(detail)}</small></div></article>`;
}

function renderPlaceMap(items) {
  if (!items.length) return '';
  const latitudes = items.map(item => Number(item.latitude));
  const longitudes = items.map(item => Number(item.longitude));
  const minLatitude = Math.min(...latitudes);
  const maxLatitude = Math.max(...latitudes);
  const minLongitude = Math.min(...longitudes);
  const maxLongitude = Math.max(...longitudes);
  const latitudeRange = Math.max(0.001, maxLatitude - minLatitude);
  const longitudeRange = Math.max(0.001, maxLongitude - minLongitude);
  const markers = items.slice(0, 100).map(item => {
    const left = 5 + (Number(item.longitude) - minLongitude) / longitudeRange * 90;
    const top = 95 - (Number(item.latitude) - minLatitude) / latitudeRange * 90;
    const size = Math.min(22, 8 + Math.log2(Number(item.file_count || 1)) * 2);
    return `<button style="left:${left}%;top:${top}%;width:${size}px;height:${size}px" data-place="${item.id}" title="${esc(item.name)} · ${fmtCount(item.file_count)} 项"></button>`;
  }).join('');
  return `<div class="place-map"><div class="place-map-grid"></div>${markers}<span>离线位置分布 · 不加载外部地图</span></div>`;
}

async function loadPlaces() {
  $('#placeDetail').hidden = true;
  $('#placesGrid').hidden = false;
  try {
    const data = await api('/api/places');
    $('#placesSummary').innerHTML = [
      statsCard('地点相册', fmtCount(data.total), `${fmtCount(data.files)} 个定位文件`, 'place'),
      renderPlaceMap(data.items),
    ].join('');
    $('#placesGrid').innerHTML = data.items.length
      ? data.items.map(item => albumCard(item, 'place')).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('place') + '</span><b>还没有地点相册</b><p>运行地点分析后，会聚合带 GPS 元数据的照片和视频。</p></div>';
    await loadResultThumbnails($('#view-places'));
  } catch (error) { toast(error.message, true); }
}

async function openPlace(placeId) {
  try {
    const data = await api(`/api/places/${placeId}`);
    $('#placesGrid').hidden = true;
    const detail = $('#placeDetail');
    detail.hidden = false;
    detail.innerHTML = `<div class="person-detail-head"><button class="secondary" data-place-back>返回地点列表</button><div><span class="eyebrow">地点照片</span><h2>${esc(data.place.name)}</h2><p>${fmtCount(data.files.length)} 个文件 · ${Number(data.place.latitude).toFixed(4)}, ${Number(data.place.longitude).toFixed(4)}</p></div>${isAdmin() ? `<button class="secondary" data-place-rename="${placeId}" data-album-name="${esc(data.place.name)}">重命名</button>` : ''}</div><div class="timeline-grid">${data.files.map(timelineCard).join('')}</div>`;
    await loadResultThumbnails(detail);
  } catch (error) { toast(error.message, true); }
}

function updateEventSelection() {
  const count = $$('[data-select-event]:checked').length;
  $('#eventsSelectedCount').textContent = fmtCount(count);
  $('#mergeEvents').disabled = count < 2;
  $('#hideEvents').disabled = !count;
}

async function loadEvents(reset = false) {
  if (reset) {
    state.eventsItems = [];
    state.eventsOffset = 0;
  }
  $('#eventDetail').hidden = true;
  $('#eventsGrid').hidden = false;
  try {
    const data = await api(`/api/events?limit=60&offset=${state.eventsOffset}`);
    state.eventsItems.push(...data.items);
    state.eventsOffset = state.eventsItems.length;
    $('#eventsSummary').innerHTML = [
      statsCard('自动事件', fmtCount(data.total), `${fmtCount(data.files)} 个媒体文件`, 'event'),
      statsCard('整理依据', '时间 + 位置', '间隔、距离与活动跨度', 'timeline'),
    ].join('');
    $('#eventsGrid').innerHTML = state.eventsItems.length
      ? state.eventsItems.map(item => albumCard(item, 'event')).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('event') + '</span><b>还没有事件相册</b><p>运行事件分析后，会自动整理至少包含 3 个媒体文件的活动。</p></div>';
    $('#eventsMore').hidden = !data.has_more;
    updateEventSelection();
    loadResultThumbnails($('#view-events'));
  } catch (error) { toast(error.message, true); }
}

async function openEvent(eventId) {
  try {
    const data = await api(`/api/events/${eventId}`);
    $('#eventsGrid').hidden = true;
    const detail = $('#eventDetail');
    detail.hidden = false;
    detail.dataset.eventId = eventId;
    detail.innerHTML = `<div class="person-detail-head"><button class="secondary" data-event-back>返回事件列表</button><div><span class="eyebrow">自动事件</span><h2>${esc(data.event.name)}</h2><p>${fmtCount(data.files.length)} 个文件 · ${esc(fmtDate(data.event.start_at))}－${esc(fmtDate(data.event.end_at))}</p></div>${isAdmin() ? `<div class="detail-actions"><button class="secondary" data-event-rename="${eventId}" data-album-name="${esc(data.event.name)}">重命名</button><button class="secondary" id="eventSetCover">设为封面</button><button class="secondary" id="eventSplit">拆分所选</button></div>` : ''}</div><div class="timeline-grid">${data.files.map(item => curationFileCard(item, 'event')).join('')}</div>`;
    loadResultThumbnails(detail);
  } catch (error) { toast(error.message, true); }
}

async function loadRecycle() {
  if (!isAdmin()) return;
  try {
    const data = await api('/api/recycle');
    $('#recycleSummary').innerHTML = [
      statsCard('待处理文件', fmtCount(data.total), '均可恢复到原路径', 'recycle'),
      statsCard('占用空间', fmtBytes(data.bytes), '永久清除后释放', 'storage'),
    ].join('');
    $('#recycleList').innerHTML = data.items.length
      ? data.items.map(item => `<article class="recycle-row"><span class="card-leading">${icon('recycle')}</span><div><h3>${esc(item.name)}</h3><p>${fmtBytes(item.size)} · ${esc(item.relative_path)}</p><small>移入时间 ${esc(fmtTime(item.trashed_at))} · 操作者 ${esc(item.actor)}</small></div><div class="card-actions"><button class="secondary" data-restore-trash="${item.id}">恢复</button><button class="danger" data-purge-trash="${item.id}">永久清除</button></div></article>`).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('recycle') + '</span><b>回收站为空</b><p>从重复文件分析中移入的文件会显示在这里。</p></div>';
  } catch (error) { toast(error.message, true); }
}

function userCard(user) {
  const privileged = ['owner', 'admin'].includes(user.role);
  const canEdit = user.role !== 'owner' || state.user?.role === 'owner';
  const libraries = privileged
    ? '全部资料来源'
    : user.library_ids.map(id => state.libraries.find(item => item.id === id)?.name).filter(Boolean).join('、') || '未授权资料来源';
  const roleLabel = user.role === 'owner' ? '系统所有者' : user.role === 'admin' ? '管理员' : '普通成员';
  const initial = (user.display_name || user.username || '?').trim().charAt(0).toUpperCase() || '?';
  return `<article class="user-card"><span class="user-avatar role-${esc(user.role)}">${esc(initial)}</span><div class="user-card-main"><h3>${esc(user.display_name)}<small>@${esc(user.username)}</small></h3><p><span class="role-badge role-${esc(user.role)}">${roleLabel}</span><span class="user-state ${user.enabled ? 'enabled' : ''}"><i></i>${user.enabled ? '已启用' : '已停用'}</span></p><small class="user-libs">${esc(libraries)}</small></div><div class="user-card-actions"><button class="secondary" data-user-projects="${user.id}">项目权限</button>${canEdit ? `<button class="secondary" data-edit-user="${user.id}">编辑</button>` : '<span class="project-state">受保护</span>'}</div></article>`;
}

let userProjectsRequest = 0;
async function loadUserProjects(offset = 0) {
  const modal = $('#userProjectsModal');
  const request = ++userProjectsRequest;
  const userId = modal.dataset.userId;
  const query = $('#userProjectsSearch').value.trim();
  $('#userProjectsList').innerHTML = '<p class="muted">正在读取项目权限…</p>';
  $('#userProjectsSummary').textContent = '';
  $('#userProjectsPages').hidden = true;
  try {
    const data = await api(`/api/users/${userId}/projects?${new URLSearchParams({q:query, offset, limit:50})}`);
    if (request !== userProjectsRequest || !modal.classList.contains('open')) return;
    $('#userProjectsTitle').textContent = `${data.user.display_name || data.user.username}的项目权限`;
    $('#userProjectsSummary').textContent = data.access_enabled
      ? `${query ? '匹配' : '可访问'} ${fmtCount(data.total)} 个项目 · 修改权限请进入项目的成员管理。`
      : `账号已停用，当前不能访问任何项目。下方保留 ${fmtCount(data.total)} 个${query ? '匹配的' : ''}项目的授权配置。`;
    const sources = {system_admin:'系统管理员权限', project_owner:'项目所有者', membership:'单独授权', all_members:'全员可见'};
    $('#userProjectsList').innerHTML = data.items.length ? data.items.map(item => `<article class="user-project-row"><div><h3>${esc(item.name)}</h3><p>${esc(sources[item.access_source] || '')} · ${esc(projectRoleLabel(item.access_role))}${data.access_enabled ? '' : ' · 暂不生效'}</p></div><button class="secondary" data-user-project-open="${item.id}">查看项目</button></article>`).join('')
      : `<div class="empty-state"><b>${query ? '没有匹配的项目' : '尚未配置项目权限'}</b><p>${query ? '尝试其他项目名称。' : '可在项目的成员管理中添加该用户。'}</p></div>`;
    modal.dataset.offset = data.offset;
    $('#userProjectsPageLabel').textContent = `第 ${Math.floor(data.offset / data.limit) + 1} / ${Math.max(1, Math.ceil(data.total / data.limit))} 页`;
    $('#userProjectsPrevious').disabled = data.offset === 0;
    $('#userProjectsNext').disabled = data.offset + data.items.length >= data.total;
    $('#userProjectsPages').hidden = data.total <= data.limit;
  } catch (error) {
    if (request !== userProjectsRequest || !modal.classList.contains('open')) return;
    $('#userProjectsList').innerHTML = `<div class="empty-state"><b>项目权限读取失败</b><p>${esc(error.message)}</p><button class="secondary" id="userProjectsRetry">重试</button></div>`;
  }
}

function openUserProjects(userId) {
  const modal = $('#userProjectsModal');
  modal.dataset.userId = userId;
  $('#userProjectsTitle').textContent = '项目权限';
  $('#userProjectsSearch').value = '';
  openModal(modal);
  loadUserProjects();
}

async function loadUsers() {
  if (!isAdmin()) return;
  try {
    const [users, libraries] = await Promise.all([api('/api/users'), api('/api/libraries')]);
    state.users = users;
    state.libraries = libraries;
    await loadIntegrationKeys();
    $('#userList').innerHTML = users.length ? users.map(userCard).join('') : '<div class="empty-state"><b>还没有独立账号</b></div>';
  } catch (error) {
    toast(error.message, true);
  }
}

function showSourcePermissions() {
  const role = $('#userForm').elements.role.value;
  const roleName = role === 'owner' ? '系统所有者' : '管理员';
  $('#permissionList').hidden = role !== 'member';
  $('#userForm .perm-group-label').textContent = role === 'member'
    ? '可见资料来源' : roleName + '可访问全部资料来源';
}
$('#userForm').elements.role.addEventListener('change', showSourcePermissions);

function openUserModal(user = null) {
  const form = $('#userForm');
  const owner = user?.role === 'owner';
  form.reset();
  form.elements.id.value = user?.id || '';
  form.elements.username.value = user?.username || '';
  form.elements.username.disabled = Boolean(user);
  form.elements.display_name.value = user?.display_name || '';
  form.elements.password.required = !user;
  form.elements.password.placeholder = user ? '留空则不修改' : '至少 8 位';
  form.elements.role.value = user?.role || 'member';
  form.elements.role.disabled = owner;
  form.elements.enabled.checked = user?.enabled !== 0;
  form.elements.enabled.disabled = owner;
  $('#userModalTitle').textContent = user ? '编辑用户' : '添加用户';
  $('#permissionList').innerHTML = state.libraries.map(library => `<label><input type="checkbox" name="library_ids" value="${library.id}" ${(owner || user?.library_ids.includes(library.id)) ? 'checked' : ''} ${owner ? 'disabled' : ''}><span class="perm-name">${esc(library.name)}</span><small class="perm-path">${esc(library.path)}</small></label>`).join('');
  showSourcePermissions();
  openModal($('#userModal'));
}

const backupPlanForm = $('#backupScheduleForm');
let backupPlan = null;
let backupPlanEdited = false;
let backupPlanSaving = false;
let backupPlanRevision = 0;

function updateBackupPlanFields() {
  const fields = backupPlanForm.elements;
  const calendar = fields.mode.value === 'calendar';
  const repeat = calendar && fields.frequency.value === 'repeat';
  $('#backupCalendarFields').hidden = !calendar;
  for (const input of $('#backupCalendarFields').querySelectorAll('input, select')) input.disabled = !calendar;
  for (const label of $$('#backupScheduleForm [data-backup-repeat]')) {
    label.hidden = !repeat;
    label.querySelector('input').disabled = !repeat;
  }
}

function renderBackupPlan(data) {
  const plan = data.plan;
  let description = '已关闭';
  if (plan.mode === 'installation') description = data.installation_enabled
    ? '沿用部署设置，每 ' + data.installation_interval_hours + ' 小时备份' : '沿用部署设置，已关闭';
  if (plan.mode === 'calendar' && data.next_at) {
    const when = new Date(data.next_at).toLocaleString('zh-CN', {
      timeZone: plan.timezone, month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false});
    description = '下次 ' + when + '（' + plan.timezone + '）';
  }
  $('#backupScheduleSummary').textContent = description + (data.error ? ' · ' + data.error : '');
  if (!backupPlanEdited && JSON.stringify(plan) !== JSON.stringify(backupPlan)) {
    const fields = backupPlanForm.elements;
    fields.mode.value = plan.mode;
    fields.start.value = plan.start;
    fields.end.value = plan.end;
    fields.timezone.value = plan.timezone;
    fields.frequency.value = plan.repeat_minutes ? 'repeat' : 'once';
    fields.interval.value = plan.repeat_minutes || 60;
    for (const day of fields.weekday) day.checked = plan.weekdays.includes(Number(day.value));
    updateBackupPlanFields();
  }
  backupPlan = plan;
  $('#backupScheduleFields').disabled = false;
}

backupPlanForm.addEventListener('input', () => {
  backupPlanEdited = true;
  $('#backupScheduleMessage').textContent = '有未保存的更改';
  updateBackupPlanFields();
});

backupPlanForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!backupPlan) return;
  const fields = backupPlanForm.elements;
  const plan = {...backupPlan, mode: fields.mode.value};
  const message = $('#backupScheduleMessage');
  if (plan.mode === 'calendar') {
    plan.weekdays = [...fields.weekday].filter(day => day.checked).map(day => Number(day.value));
    plan.start = fields.start.value;
    plan.end = fields.end.value;
    plan.timezone = fields.timezone.value.trim();
    plan.repeat_minutes = fields.frequency.value === 'repeat' ? Number(fields.interval.value) : 0;
    if (!plan.weekdays.length) { message.textContent = '请至少选择一个执行日'; return; }
    if (plan.repeat_minutes && plan.end < plan.start) { message.textContent = '当天结束时间应晚于或等于首次备份时间'; return; }
    try { new Intl.DateTimeFormat('zh-CN', {timeZone: plan.timezone}); }
    catch { message.textContent = '请输入有效时区，例如 Asia/Shanghai'; return; }
  }
  backupPlanSaving = true;
  backupPlanRevision++;
  $('#backupScheduleFields').disabled = true;
  try {
    const saved = await api('/api/operations/backups/schedule', {method: 'PUT', body: JSON.stringify(plan)});
    backupPlanEdited = false;
    backupPlan = null;
    renderBackupPlan(saved);
    message.textContent = '计划已保存';
  } catch (error) { message.textContent = error.message; }
  finally {
    backupPlanRevision++;
    backupPlanSaving = false;
    $('#backupScheduleFields').disabled = false;
  }
});

$('#backupExportPoint').addEventListener('change', event => {
  event.target.dataset.expired = 'false';
  $('#downloadSelectedBackup').disabled = !event.target.value;
});

const runtimeHistory = $('#runtimeHistory');
let runtimeReport = null;
function renderRuntimeHistory(report) {
  const {current, samples} = report;
  const uptime = Math.floor(current.uptime / 3600);
  const minutes = Math.floor(current.uptime / 60) % 60;
  const requests = current.hits + current.generated + current.failed;
  const hitRate = requests ? (100 * current.hits / requests).toFixed(1) + '%' : '暂无请求';
  const mean = current.generated ? Math.round(current.render_ms / current.generated) + ' ms' : '暂无生成';
  const memory = value => value ? fmtBytes(value) : '未报告';
  $('#runtimeSummary').innerHTML = `<div class="ops-grid">
    ${statsCard('连续运行', uptime + ' 小时 ' + minutes + ' 分', '启动于 ' + fmtTime(new Date(current.started * 1000).toISOString()), 'activity')}
    ${statsCard('数据盘可用', fmtBytes(current.free), '采样最低 ' + fmtBytes(Math.min(current.free, ...samples.map(x => x.free))), 'backup')}
    ${statsCard('缩略图缓存命中率', hitRate, fmtCount(requests) + ' 次请求 · 修复 ' + fmtCount(current.repaired) + ' 次', 'activity')}
    ${statsCard('平均生成耗时', mean, '成功 ' + fmtCount(current.generated) + ' 次 · 失败 ' + fmtCount(current.failed) + ' 次', 'activity')}
  </div>`;
  const rows = [current, ...samples.slice().reverse()];
  const headings = ['数据盘可用', 'I/O 等待占比', '主机可用内存', '应用内存', '排队中', '运行中', '失败任务', '缩略图失败'];
  $('#runtimeSamples').innerHTML = `<table><thead><tr>
    <th>采样时间</th>${headings.map(title => `<th scope="col">${title}</th>`).join('')}
  </tr></thead><tbody>${rows.map((r,i) => {
    const wait = r.io_wait == null ? '未报告' : (r.io_wait / 100).toFixed(1) + '%';
    const values = [fmtBytes(r.free), wait, memory(r.available_ram), memory(r.rss),
      fmtCount(r.pending), fmtCount(r.running), fmtCount(r.failed_tasks), fmtCount(r.failed)];
    return `<tr><th scope="row">${i ? esc(fmtTime(new Date(r.at * 1000).toISOString())) : '当前'}</th>
      ${values.map((value, col) => `<td data-label="${headings[col]}">${value}</td>`).join('')}</tr>`;
  }).join('')}</tbody></table>`;
  $('#runtimeMessage').textContent = report.history_unavailable ? '本地记录读写异常，请检查数据盘权限和容量。'
    : samples.length ? `已保存 ${samples.length} 条记录` : '首次采样约在服务启动 1 分钟后完成。';
}
async function loadRuntimeHistory() {
  const refresh = $('#refreshRuntime');
  if (refresh.disabled || !isAdmin() || !runtimeHistory.open) return;
  refresh.disabled = true;
  runtimeReport = null;
  $('#downloadRuntime').disabled = true;
  $('#runtimeMessage').textContent = '正在读取…';
  try {
    const report = await api('/api/operations/history');
    if (!isAdmin() || leavingWorkspace) return;
    renderRuntimeHistory(report);
    runtimeReport = report;
    $('#downloadRuntime').disabled = false;
  } catch (error) {
    $('#runtimeSummary').replaceChildren();
    $('#runtimeSamples').replaceChildren();
    $('#runtimeMessage').textContent = error.message;
  } finally { refresh.disabled = false; }
}
runtimeHistory.addEventListener('toggle', loadRuntimeHistory);
$('#refreshRuntime').addEventListener('click', loadRuntimeHistory);
$('#downloadRuntime').addEventListener('click', () => {
  if (!runtimeReport || !isAdmin()) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(runtimeReport, null, 2)], {type:'application/json'}));
  const link = document.createElement('a');
  link.download = `nas-ai-runtime-${runtimeReport.current.at}.json`;
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
});

// Keep the original audit codes in tooltips and as a fallback for newer servers.
const auditActions = {
  'auth.bootstrap':'创建首个账号', 'auth.login':'登录', 'user.create':'创建用户', 'user.update':'更新用户',
  'library.create':'添加资料来源', 'library.delete':'移除资料来源', 'library.scan':'扫描文件夹', 'library.discover':'发现文件',
  'project.create':'创建项目', 'project.update':'修改项目', 'project.delete':'删除项目',
  'project.member.set':'设置项目成员', 'project.member.remove':'移除项目成员',
  'file.upload':'上传文件', 'file.caption':'生成描述', 'file.transcript':'转写音频',
  'asset.create':'添加素材', 'asset.update':'更新素材', 'asset.delete':'移除素材',
  'review.comment.create':'提交评论', 'review.comment.resolve':'处理评论', 'review.comment.delete':'删除评论',
  'share.create':'创建分享', 'share.delete':'删除分享', 'share.settings':'更新分享设置', 'share.enabled':'切换分享状态',
  'index.submit':'提交索引', 'index.policy':'更新索引计划', 'index.repair':'修复索引',
  'multimodal.policy':'更新语义索引策略', 'backup.create':'创建备份', 'backup.schedule':'设置备份计划',
  'ops.container.memory':'调整容器内存', 'ops.container.restart':'重启容器', 'workspace.branding.update':'修改品牌设置',
  'integration.key.create':'创建集成密钥', 'integration.key.revoke':'撤销集成密钥',
};
const auditTargets = {
  user:'用户', library:'资料来源', project:'项目', file:'文件', asset:'素材', asset_version:'素材版本',
  comment:'评论', share:'分享', index:'索引', settings:'设置', backup:'备份', task:'任务', container:'容器',
  workspace:'工作空间', integration_key:'集成密钥', folder:'文件夹', trash:'回收站', snapshot:'快照',
};
function auditRow(item) {
  const action = Object.hasOwn(auditActions, item.action) ? auditActions[item.action] : item.action;
  const target = Object.hasOwn(auditTargets, item.target_type) ? auditTargets[item.target_type] : item.target_type;
  return `<div class="audit-row"><span>${esc(item.actor)}</span><b title="${esc(item.action)}">${esc(action)}</b>
    <small title="${esc(item.target_type)}">${esc(target)} ${esc(item.target_id)}</small><time>${esc(fmtTime(item.created_at))}</time></div>`;
}

async function loadOperations() {
  if (runtimeHistory.open) loadRuntimeHistory();
  loadRecovery();
  if (!isAdmin()) return;
  const scheduleRequest = ++backupPlanRevision;
  try {
    const [data, audit, snapshots] = await Promise.all([
      api('/api/operations/status'),
      api('/api/audit?limit=100'),
      api('/api/operations/vector-snapshots'),
    ]);
    if (!backupPlanSaving && scheduleRequest === backupPlanRevision) renderBackupPlan(data.backups.schedule);
    const incremental = data.backups.format === 'incremental';
    const formatButton = $('#toggleBackupFormat');
    formatButton.dataset.next = incremental ? 'full' : 'incremental';
    formatButton.textContent = incremental ? '切换到完整文件备份' : '启用增量备份';
    formatButton.disabled = false;
    const points = data.backups.points;
    const point = points[0];
    const picker = $('#backupExportPoint');
    const selected = picker.value;
    const options = points.map((item, index) => new Option(
      (index === 0 ? '最新 · ' : '') + new Date(item.mtime * 1000).toLocaleString('zh-CN') + ' · ' + fmtBytes(item.bytes), item.name));
    const previous = points.some(item => item.name === selected);
    const expired = (selected && !previous) || (!selected && picker.dataset.expired === 'true');
    if (!points.length || expired) options.unshift(new Option(points.length ? '原恢复点已清理，请重新选择' : '尚无备份', ''));
    picker.replaceChildren(...options);
    picker.value = previous ? selected : expired ? '' : (point?.name || '');
    picker.dataset.expired = String(Boolean(expired && points.length));
    picker.disabled = !point;
    $('#downloadSelectedBackup').disabled = !picker.value;
    const latestUsage = point?.storage === 'incremental'
      ? ` 上次数据库备份新增 ${fmtBytes(point.added_bytes)}，复用 ${fmtBytes(point.reused_bytes)}（按原始数据计）。` : '';
    $('#backupFormatStatus').textContent = (incremental
      ? '增量备份已启用。手动和定时备份共用已有数据块，可独立恢复每个保留点。'
      : '当前按完整文件保存。启用增量备份后，只为不同的数据块增加存储。') + latestUsage;
    const healthy = data.database.quick_check === 'ok';
    $('#opsStatus').innerHTML = [
      statsCard('索引数据库', healthy ? '正常' : data.database.quick_check, fmtBytes(data.database.bytes), healthy ? 'check' : 'activity'),
      statsCard('应用备份', fmtCount(data.backups.count), point?.mtime ? fmtTime(new Date(point.mtime * 1000)) : data.backups.latest || '尚无备份', 'backup'),
      statsCard('目录监听', data.watcher.mode === 'hybrid' ? '混合监控' : data.watcher.mode === 'polling' ? '属性轮询' : '已关闭', `${fmtCount(data.watcher.watches)} 个 inotify 监听 · ${data.watcher.poll_seconds || 0} 秒校验`, 'activity'),
      statsCard('回收站', fmtCount(data.recycle.count), `${fmtBytes(data.recycle.bytes)} 可恢复`, 'recycle'),
    ].join('');
    const production = data.production || { ready: false, checks: [] };
    const passed = production.checks.filter(check => check.level === 'ok');
    const reminders = production.checks.filter(check => check.level === 'warning');
    const blockers = production.checks.filter(check => check.level !== 'ok' && check.level !== 'warning');
    const issues = [...blockers, ...reminders];
    const badge = $('#productionBadge');
    badge.classList.toggle('muted', !production.checks.length);
    badge.classList.toggle('warning', Boolean(production.checks.length && (issues.length || production.status !== 'healthy')));
    badge.textContent = !production.checks.length ? '暂无检查结果'
      : issues.length ? [blockers.length && `${blockers.length} 项阻塞`, reminders.length && `${reminders.length} 项提醒`].filter(Boolean).join(' · ')
      : production.status === 'healthy' ? '全部通过' : production.ready ? '有提醒' : '存在阻塞项';
    const checkLabels = {
      database: '索引数据库', vector_store: '向量数据库', local_ai: '本地 AI 服务',
      authentication: '访问控制', bootstrap: '管理员初始化', storage: '存储空间',
      memory_headroom: '内存余量', backup: '元数据备份', vector_backup: '向量灾备',
      sensitive_permissions: '敏感文件权限', backup_verification: '备份完整性',
      index_failures: '索引失败项', caption_upgrades: '图片描述版本',
      caption_upgrade_failures: '描述迁移失败', index_controller: '索引调度',
      task_heartbeat: '任务心跳',multimodal_model:'素材语义模型',multimodal_worker:'素材索引服务',multimodal_errors:'素材索引异常',recovery_backup:'双索引恢复备份',
    };
    const renderCheck = check => `<div class="production-check ${esc(check.level)}"><i></i><div><b>${esc(checkLabels[check.name] || check.name)}</b><span>${esc(check.detail)}</span></div><small>${check.level === 'ok' ? '通过' : check.level === 'warning' ? '提醒' : '阻塞'}</small></div>`;
    $('#productionIssues').innerHTML = issues.map(renderCheck).join('');
    $('#productionPassed').hidden = !passed.length;
    $('#productionPassedCount').textContent = `${passed.length} 项`;
    $('#productionPassedList').innerHTML = passed.map(renderCheck).join('');
    const stages = data.indexing.stages;
    const stageCard = (name, values) => {
      const ready = Number(values.ready || 0) + Number(values.manual || 0);
      const trouble = Number(values.error || 0) + Number(values.missing || 0) + Number(values.blocked || 0);
      const pending = Number(values.pending || 0);
      return `<div class="stage-health-card"><span>${esc(name)}</span><b>${fmtCount(ready)} 已完成</b><div class="stage-stack"><i style="--stage:${Math.max(0, ready)}"></i><i class="warning" style="--stage:${Math.max(0, trouble)}"></i><i class="muted" style="--stage:${Math.max(0, pending)}"></i></div><small>${fmtCount(values.not_applicable)} 不适用 · ${fmtCount(trouble)} 需修复 · ${fmtCount(pending)} 待处理</small></div>`;
    };
    $('#stageHealthGrid').innerHTML = [
      stageCard('视觉描述', stages.vision || {}),
      stageCard('语音转写', stages.transcription || {}),
      stageCard('语义向量', stages.embedding || {}),
      `<div class="stage-health-card repair-total"><span>自动修复队列</span><b>${fmtCount(stages.repairable)} 个</b><small>${fmtCount(stages.retry_waiting)} 个退避等待 · ${fmtCount(stages.terminal_failures)} 个人工检查</small></div>`,
    ].join('');
    $('#repairFromOperations').disabled = !Number(stages.repairable || 0);
    $('#snapshotList').innerHTML = snapshots.items.length
      ? snapshots.items.map(item => `<div class="snapshot-row"><span>${icon('vector')}</span><div><b>${esc(item.name)}</b><small>${fmtBytes(item.bytes)} · ${esc(fmtTime(item.created_at))}</small></div><button class="secondary" data-restore-snapshot="${esc(item.name)}">恢复</button><button class="danger" data-delete-snapshot="${esc(item.name)}">删除</button></div>`).join('')
      : '<div class="empty-state compact"><b>尚无向量快照</b><p>完成一批索引后创建，可用于 Qdrant 集合灾难恢复。</p></div>';
    $('#snapshotList').dataset.collection = snapshots.collection;
    const captionRuntime = data.vision_captions.runtime || {};
    const captionScheduler = data.indexing.scheduler || {};
    const throughput = Number(captionRuntime.images_per_hour || 0);
    const runtimeText = throughput ? ` · 最近 ${throughput.toFixed(1)} 张/小时` : '';
    $('#visionUpgradeStatus').innerHTML = `<span>当前描述版本 v${data.vision_captions.version} · ${esc(captionScheduler.reason || '等待调度器采样')}${runtimeText}</span><b>${fmtCount(data.vision_captions.pending_upgrade)} 张旧版图片等待升级</b>`;
    $('#auditLatest').innerHTML = audit.length
      ? audit.slice(0, 3).map(auditRow).join('')
      : '<div class="empty-state compact"><b>暂无操作记录</b></div>';
    $('#auditHistory').hidden = audit.length <= 3;
    $('#auditHistoryCount').textContent = `${Math.max(0, audit.length - 3)} 条`;
    $('#auditOlder').innerHTML = audit.slice(3).map(auditRow).join('');
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadIndexConsistency() {
  const status = $('#indexConsistencyStatus');
  const repair = $('#repairIndexConsistency');
  status.innerHTML = '<span>正在核对 SQLite 与向量索引…</span><small>大规模资料库可能需要几十秒</small>';
  repair.disabled = true;
  try {
    const data = await api('/api/operations/index-consistency');
    const missing = data.missing_vectors.length;
    const stale = data.stale_vectors.length;
    const mismatched = data.count_mismatches.length;
    const issues = missing + stale + mismatched;
    status.innerHTML = data.ok
      ? `<span class="ok">一致性正常</span><small>已核对 ${fmtCount(data.sql_files)} 个资料索引 · ${esc(fmtTime(data.checked_at))}</small>`
      : `<span class="warning">发现 ${fmtCount(issues)} 个异常${data.truncated ? '（仅显示首批）' : ''}</span><small>缺失向量 ${fmtCount(missing)} · 孤立向量 ${fmtCount(stale)} · 分块数量不符 ${fmtCount(mismatched)}</small>`;
    repair.disabled = data.ok;
    repair.dataset.issueCount = String(issues);
    return data;
  } catch (error) {
    status.innerHTML = `<span class="warning">检查失败</span><small>${esc(error.message)}</small>`;
    toast(error.message, true);
    return null;
  }
}

// 阶段八（容器资源）：ops 边车代理的容器面板
const OPS_SERVICE_LABELS = { models:'本地模型', indexer:'素材索引', multimodal:'素材语义模型', 'multimodal-indexer':'素材索引服务', app: '应用', vision: '视觉识别', reranker: '精准重排', embedding: '语义向量', qdrant: '向量数据库', speech: '语音转写' };

// Keep the actual inputs mounted. An edit may arrive between a POST and its
// follow-up GET, even when the user typed the same number as a previous edit.
const memoryDrafts = new WeakMap();
let containerRequest = 0;

function containerRow(service) {
  const row = document.createElement('div');
  row.className = 'container-row';
  row.dataset.service = service;
  row.innerHTML = `<i class="container-dot"></i>
    <div class="container-meta"><b>${esc(OPS_SERVICE_LABELS[service] || service)}</b><small></small></div>
    <div class="container-mem"><div class="container-mem-bar"><span></span></div><small></small></div>
    <span class="container-restarts"></span>
    <label class="container-limit">内存上限（MB）<input type="number" max="8192" step="1" aria-label="内存上限（MB）" data-memory-input="${esc(service)}"></label>
    <button class="secondary" data-apply-memory="${esc(service)}">应用</button>
    <button class="danger" data-restart-container="${esc(service)}">重启</button>`;
  const input = row.querySelector('input');
  input.addEventListener('input', () => memoryDrafts.set(input, {}));
  input.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      memoryDrafts.delete(input);
      input.value = input.defaultValue;
    }
  });
  return row;
}

function setContainerBusy(row, busy) {
  row.setAttribute('aria-busy', String(busy));
  const disabled = busy || row.querySelector('input').disabled;
  row.querySelectorAll('button').forEach(button => { button.disabled = disabled; });
}

function reflectMemoryLimit(input, limit) {
  input.defaultValue = String(limit);
  if (!memoryDrafts.has(input) && input.value !== input.defaultValue) input.value = input.defaultValue;
}

function updateContainerRow(row, item) {
  const input = row.querySelector('input');
  const running = item.status === 'running' && (!item.health || item.health === 'healthy');
  const unavailable = item.status === 'unavailable';
  const label = unavailable ? '暂不可用' : item.health === 'starting' ? '启动中' : item.health === 'unhealthy' ? '健康检查异常' : running ? '运行中' : item.status;
  row.querySelector('.container-dot').classList.toggle('ok', running);
  row.querySelector('.container-meta small').textContent = [item.name, label].filter(Boolean).join(' · ');
  const usage = Number(item.mem_usage_bytes || 0);
  const limit = Number(item.mem_limit_bytes || 0);
  const percent = limit ? Math.min(100, (usage / limit) * 100) : 0;
  row.querySelector('.container-mem-bar span').style.width = percent.toFixed(1) + '%';
  row.querySelector('.container-mem small').textContent = unavailable ? '—' : fmtBytes(usage) + ' / ' + (limit ? fmtBytes(limit) : '无上限');
  const restarts = row.querySelector('.container-restarts');
  restarts.classList.toggle('danger', !!item.oom_killed);
  restarts.classList.toggle('warning', !item.oom_killed && Number(item.restart_count) > 0);
  restarts.title = item.oom_killed ? '曾被 OOM 终止，建议调高内存上限' : '';
  restarts.textContent = unavailable ? '' : '重启 ' + fmtCount(item.restart_count) + (item.oom_killed ? ' · OOM' : '');
  if (!unavailable) {
    input.min = String(Number(item.min_mb) || 256);
    reflectMemoryLimit(input, limit ? Math.round(limit / 1024 / 1024) : '');
  }
  input.disabled = unavailable;
  setContainerBusy(row, row.getAttribute('aria-busy') === 'true');
}

async function loadContainers() {
  if (!isAdmin()) return;
  const list = $('#containerList');
  const badge = $('#containersBadge');
  if (!list) return;
  const request = ++containerRequest;
  try {
    const data = await api('/api/ops/containers');
    if (request !== containerRequest || !isAdmin()) return;
    const rows = new Map(Array.from(list.querySelectorAll('.container-row'), row => [row.dataset.service, row]));
    list.querySelector('.empty-state')?.remove();
    let offline = false;
    for (const item of data.containers) {
      const row = rows.get(item.service) || containerRow(item.service);
      updateContainerRow(row, item);
      if (!row.isConnected) list.append(row);
      rows.delete(item.service);
      if (item.status === 'unavailable') offline = true;
    }
    for (const row of rows.values()) {
      if (memoryDrafts.has(row.querySelector('input')) || row.getAttribute('aria-busy') === 'true') {
        updateContainerRow(row, { status: 'unavailable' });
        offline = true;
      } else row.remove();
    }
    badge.textContent = offline ? '部分服务不可用' : '代理在线';
    badge.classList.remove('muted');
    badge.classList.toggle('warning', offline);
  } catch (error) {
    if (request !== containerRequest || !isAdmin()) return;
    badge.classList.remove('muted');
    badge.textContent = '资源代理不可用';
    badge.classList.add('warning');
    list.querySelectorAll('.container-row').forEach(row => updateContainerRow(row, { status: 'unavailable' }));
    list.querySelector('.empty-state')?.remove();
    list.insertAdjacentHTML('afterbegin', `<div class="empty-state compact"><b>资源代理不可用</b><p>${esc(error.message)}</p></div>`);
  }
}

function uploadOne(file, progress, endpoint = '/api/uploads') {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', endpoint);
    xhr.setRequestHeader('X-Filename', encodeURIComponent(file.name));
    if (state.token) xhr.setRequestHeader('Authorization', `Bearer ${state.token}`);
    const csrf = document.cookie.split('; ').find(item => item.startsWith('nas_ai_csrf='))?.split('=').slice(1).join('=');
    if (csrf) xhr.setRequestHeader('X-CSRF-Token', decodeURIComponent(csrf));
    xhr.upload.addEventListener('progress', event => {
      if (event.lengthComputable) progress(event.loaded / event.total);
    });
    xhr.addEventListener('load', () => {
      let payload = {};
      try { payload = JSON.parse(xhr.responseText || '{}'); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) resolve(payload);
      else reject(new Error(payload.detail || `上传失败 (${xhr.status})`));
    });
    xhr.addEventListener('error', () => reject(new Error('上传连接中断')));
    xhr.send(file);
  });
}

function closeFileViewer() {
  closeModal($('#fileModal'));
}

let fileViewerRequest = 0;
let fileNavigation = null;
let fileRefreshTimer = null;

function disposeFilePreview() {
  clearTimeout(fileRefreshTimer);
  const stage = $('#filePreview');
  stopLive(stage);
  for (const media of $$('video, audio', stage)) {
    media.pause();
    media.removeAttribute('src');
    media.load();
  }
  if (fileModelDispose) { fileModelDispose(); fileModelDispose = null; }
  releasePagePreview();
  $('#filePlayback').replaceChildren();
}

// Keep the actual order and match positions seen when this result was opened.
// A direct workspace link or a citation does not inherit a background list.
function navigationRows(list) {
  return list ? $$('.result-card[data-file], .result-row[data-file]', list) : [];
}

function navigationItem(row) {
  return {id: row.dataset.file, time: row.dataset.time ? Number(row.dataset.time) : null,
    page: Number(row.dataset.page) || null};
}

function navigationMore(list) {
  const button = list?.id === 'libraryResults' ? $('#libraryMore')
    : list?.id === 'searchResults' ? $('#searchMore')
    : list?.id === 'smartAlbumDetail' ? $('[data-album-more]', list) : null;
  return button && !button.hidden && !button.disabled ? button : null;
}

function openFileResult(origin, fileId = origin.dataset.file) {
  const list = origin.closest('#libraryResults, #searchResults, #smartAlbumDetail') ||
    origin.closest('.workbench')?.querySelector('#libraryResults, #searchResults');
  const rows = navigationRows(list);
  const index = rows.indexOf(origin.closest('[data-file]'));
  const position = index >= 0 ? index : rows.findIndex(row => row.dataset.file === String(fileId));
  if (position < 0 || (rows.length < 2 && !navigationMore(list))) {
    return openFileViewer(fileId, origin.dataset.time || null, Number(origin.dataset.page));
  }
  const items = rows.map(navigationItem);
  const item = items[position];
  return openFileViewer(item.id, item.time, item.page, {items, position, list});
}

function showFilePosition(nav) {
  const more = navigationMore(nav.list);
  $('#previousFile').disabled = nav.position === 0 || !!nav.loading;
  $('#nextFile').disabled = !!nav.loading || (nav.position === nav.items.length - 1 && !more);
  $('#filePosition').textContent = nav.loading ? '加载中…'
    : `${nav.position + 1} / ${nav.items.length}${more ? '+' : ''}`;
}

async function extendFileSequence(nav) {
  const button = navigationMore(nav.list);
  if (!button) return;
  const current = () => fileNavigation === nav && modalStack.at(-1)?.modal === $('#fileModal');
  const firstNew = nav.items.length;
  nav.loading = true;
  showFilePosition(nav);
  try {
    if (button.id === 'libraryMore') await loadLibraryFiles(false);
    else if (button.id === 'searchMore') {
      if (state.visualQuery) await refreshVisualSearch(true);
      else await runSearch(state.searchQuery, true);
    } else await openSmartAlbum(state.currentSmartAlbumId, Number(button.dataset.albumMore));
    if (!current()) return;
    const rows = navigationRows(nav.list);
    if (nav.items.some((item, i) => rows[i]?.dataset.file !== item.id)) {
      toast('列表已变化，请重新打开素材', true);
      return;
    }
    if (rows.length > firstNew) nav.items.push(...rows.slice(firstNew).map(navigationItem));
  } finally {
    nav.loading = false;
    if (fileNavigation === nav) showFilePosition(nav);
  }
}

function hasFileEdits() {
  const file = state.currentFile;
  if (!file) return false;
  return $('#manualCaption').value !== (file.manual_caption || '').replace(/\r\n?/g, '\n') ||
    $('#fileTags').value !== (file.tags || []).join(', ') ||
    (!$('#transcriptEditor').hidden && $('#manualTranscript').value !==
      (file.manual_transcript || file.extracted_text || '').replace(/\r\n?/g, '\n')) ||
    (!$('#videoMoments').hidden && $('#confirmedMomentTime').value !== '');
}

async function stepFileViewer(delta) {
  const nav = fileNavigation;
  if (!nav || nav.loading || modalStack.at(-1)?.modal !== $('#fileModal')) return;
  const position = nav.position + delta;
  if (position === nav.items.length) await extendFileSequence(nav);
  if (nav !== fileNavigation || modalStack.at(-1)?.modal !== $('#fileModal')) return;
  const item = nav.items[position];
  if (!item) return;
  if (hasFileEdits()) {
    const discard = await confirmDialog({
      title:'放弃未保存的修改？', body:'当前文件还有未保存的内容，取消可继续编辑。', danger:true, confirmText:'放弃并切换',
    });
    if (!discard || fileNavigation !== nav || modalStack.at(-1)?.modal !== $('#fileModal')) return;
  }
  return openFileViewer(item.id, item.time, item.page, {...nav, position});
}

$('#previousFile').onclick = () => stepFileViewer(-1);
$('#nextFile').onclick = () => stepFileViewer(1);
document.addEventListener('keydown', event => {
  if (!fileNavigation || modalStack.at(-1)?.modal !== $('#fileModal') || document.fullscreenElement ||
      event.defaultPrevented || event.isComposing || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey ||
      !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
  // Focus may be on <body> after the last navigation button became disabled.
  // Leave all editing, seeking, model and document controls to their own keys.
  if (event.target !== document.body && !event.target.closest?.('#fileNavigation, #fileModal .modal-close')) return;
  event.preventDefault();
  if (!event.repeat) stepFileViewer(event.key === 'ArrowLeft' ? -1 : 1);
});
let videoMomentRequest = 0;
let currentMomentRevision = '';

async function loadMomentFrames(root, current) {
  // Original video decoding is more expensive than existing thumbnail reads.
  for (const image of $$('img[data-moment-frame]', root)) {
    if (!current() || !image.isConnected) return;
    const path = image.dataset.momentFrame;
    try {
      let url = state.thumbnailUrls.get(path);
      if (!url) {
        url = await authenticatedBlobUrl(path);
        if (!current() || !image.isConnected) {
          URL.revokeObjectURL(url);
          return;
        }
      }
      touchThumbnail(path, url);
      image.src = url;
    } catch (error) {
      if (!current()) return;
      image.alt = '画面暂不可用，可点击时间点播放原视频';
      image.classList.add('thumbnail-error');
    }
  }
}

async function loadVideoMoments(fileId, query = '', refine = false) {
  const request = ++videoMomentRequest;
  const root = $('#videoMomentResults');
  const button = $('#videoMomentForm button');
  button.disabled = true;
  $('#refineVideoMoment').disabled = true;
  root.innerHTML = `<p class="muted">${refine ? '正在补读实际画面，请稍候…' : '正在查找候选画面…'}</p>`;
  const current = () => request === videoMomentRequest && Number(state.currentFile?.id) === Number(fileId) && $('#fileModal').classList.contains('open');
  try {
    const data = await api(`/api/files/${fileId}/moments?q=${encodeURIComponent(query)}&refine=${refine}`);
    if (!current()) return;
    currentMomentRevision = data.revision || '';
    root.innerHTML = data.moments.length
      ? `${data.manual_confirmation ? `<p class="muted">首位为已观看的人工确认画面；模型原始首位 ${data.unassisted_first_time == null ? '没有可用候选' : Number(data.unassisted_first_time).toFixed(2) + ' 秒'}。${data.moments[0].can_unconfirm ? `<button class="secondary" data-unconfirm-moment="${data.moments[0].annotation_id}">撤销确认</button>` : ''}</p>` : ''}${data.refined ? `<p class="muted">已补查 ${data.sample_count} 个首尾画面，共 ${data.candidate_count} 个候选${data.unavailable_samples ? `，${data.unavailable_samples} 个位置未能读取` : ''}；请播放核对具体细节。</p>` : ''}<div class="moment-grid">${data.moments.map(item => `<button type="button" data-seek="${item.time}" title="跳到 ${item.time.toFixed(2)} 秒"><img data-moment-frame="/api/files/${fileId}/frame?time=${item.time}&revision=${encodeURIComponent(data.revision || '')}" alt="${item.time.toFixed(2)} 秒的实际画面"><span>${item.time.toFixed(2)} 秒${item.human_confirmed ? ' · 人工确认' : ''}</span></button>`).join('')}</div>`
      : '<p class="muted">这段视频暂时没有可用的画面索引，可直接播放原视频核对。</p>';
    loadMomentFrames(root, current);
  } catch (error) {
    if (current()) root.innerHTML = `<p class="muted">${esc(error.message)}。可清空关键词后再次查找，或直接播放原视频。</p>`;
  } finally {
    if (current()) { button.disabled = false; $('#refineVideoMoment').disabled = false; }
  }
}

$('#videoMomentForm').addEventListener('submit', event => {
  event.preventDefault();
  if (state.currentFile?.kind === 'video') loadVideoMoments(state.currentFile.id, $('#videoMomentQuery').value.trim());
});

$('#refineVideoMoment').addEventListener('click', () => {
  const query = $('#videoMomentQuery').value.trim();
  if (!query) { toast('请输入要查找的画面'); return; }
  if (state.currentFile?.kind === 'video') loadVideoMoments(state.currentFile.id, query, true);
});

$('#confirmVideoMoment').addEventListener('click', async () => {
  const file = state.currentFile, query = $('#videoMomentQuery').value.trim();
  const raw = $('#confirmedMomentTime').value;
  if (!file || file.kind !== 'video' || !query || raw === '' || !currentMomentRevision) return toast('请填写画面描述和已核对的时间点', true);
  if (!await confirmDialog({title:'确认已观看此画面', body:'只保存你已实际观看核对的时间点。同一描述下会优先显示它，并明确标记为人工确认。', confirmText:'保存确认'})) return;
  const button = $('#confirmVideoMoment'); button.disabled = true;
  try {
    await api(`/api/files/${file.id}/moments/annotations`, {method:'POST',body:JSON.stringify({query,time:Number(raw),revision:currentMomentRevision})});
    if (state.currentFile !== file) return;
    if ($('#confirmedMomentTime').value === raw) $('#confirmedMomentTime').value = '';
    await loadVideoMoments(file.id,query);
  }
  catch (error) { toast(error.message,true); }
  finally { button.disabled = false; }
});
document.addEventListener('click', async event => {
  const button = event.target.closest('[data-unconfirm-moment]');
  if (!button || !state.currentFile) return;
  const file = state.currentFile;
  try {
    await api(`/api/files/${file.id}/moments/annotations/${button.dataset.unconfirmMoment}`,{method:'DELETE'});
    if (state.currentFile === file) await loadVideoMoments(file.id,$('#videoMomentQuery').value.trim());
  }
  catch (error) { toast(error.message,true); }
});

function renderDocumentPreview(preview, url) {
  const download = `<a class="secondary" href="${esc(url)}" download>下载原文件</a>`;
  if (preview.state !== 'ready') {
    const message = preview.state === 'too_large' ? '文件超过在线预览大小' : '当前文件无法预览';
    return `<div class="empty-state"><p>${message}</p>${download}</div>`;
  }
  const sections = preview.sections.map(section => {
    if (section.rows) {
      return `<div class="document-table-scroll"><table><caption>${esc(section.label)}</caption><tbody>
        ${section.rows.map(row => `<tr><th scope="row">${esc(row.number)}</th>${row.cells.map(cell => `<td>${esc(cell)}</td>`).join('')}</tr>`).join('')}
      </tbody></table>${section.rows.length ? '' : '<p>此工作表为空</p>'}</div>`;
    }
    return `<section>${section.label ? `<h3>${esc(section.label)}</h3>` : ''}<pre>${esc(section.text || '此处没有可显示的文字')}</pre></section>`;
  }).join('');
  return `<article class="document-preview" tabindex="0" aria-label="文档预览">
    <div class="document-preview-header"><span>${preview.truncated ? '仅预览文件中的部分内容' : (preview.format === 'text' ? '源文本' : '内容预览')}</span>${download}</div>
    ${sections || '<p>没有可显示的内容</p>'}
  </article>`;
}

function seekReviewTime(media, value) {
  const seconds = Number(value);
  if (!media || value == null || value === '' || !Number.isFinite(seconds)) return;
  const seek = () => {
    const end = Number.isFinite(media.duration) ? media.duration : Infinity;
    let target = seconds;
    if (media.tagName === 'VIDEO' && seconds > 0) {
      const rate = media.publicFrames?.known ? media.publicFrames.rate
        : media.closest('#reviewCanvas') ? reviewFrameRate() : 0;
      // Comments and shared time links retain millisecond precision. Recover a
      // frame boundary only if it rounds to the requested millisecond.
      const boundary = rate ? Math.round(seconds * rate) / rate : seconds;
      target = videoSeekSeconds(Math.abs(boundary - seconds) <= .0005 ? boundary : seconds);
    }
    media.currentTime = Math.min(end, Math.max(0, target));
  };
  if (media.readyState >= 1) seek();
  else media.addEventListener('loadedmetadata', seek, { once: true });
}

function bindPlaybackQuality(host, video, ticket, endpoint, current) {
  if (!ticket.playback_revision) return;
  const standard = video.src;
  const original = !ticket.preview_url && (!ticket.variant || ticket.variant === 'original');
  host.innerHTML = `<label>画质<select aria-label="播放画质">
    <option value="standard">${original ? '原画' : '标准'}</option>
    <option value="1080p">1080p</option>
    <option value="720p">720p</option><option value="480p">480p</option>
  </select></label><span role="status"></span>
  ${host.id === 'filePlayback' ? '<button type="button" class="secondary">预生成代理</button>' : ''}`;
  host.hidden = false;
  const select = $('select', host);
  const status = $('[role="status"]', host);
  const prepareButton = $('button', host);
  const pathFor = quality => `${endpoint}/playback/${quality}?revision=${encodeURIComponent(ticket.playback_revision)}`;
  if (prepareButton) {
    prepareButton.title = '在后台准备各档播放画质，不切换当前视频';
    prepareButton.onclick = async () => {
      prepareButton.disabled = true;
      let queued = 0;
      try {
        for (const option of select.options) {
          if (!current() || !host.contains(select)) return;
          if (option.value === 'standard') continue;
          const result = await api(`${pathFor(option.value)}&prepare=true`, {method: 'POST'});
          if (result.status === 'processing') queued++;
        }
        if (current()) toast(queued ? `正在后台准备 ${queued} 档画质，可在任务中心查看` : '各档画质已就绪');
      } catch (error) {
        if (current()) toast(error.message, true);
      } finally {
        prepareButton.disabled = false;
      }
    };
  }
  let active = 'standard';
  let sequence = 0;
  select.onchange = async () => {
    const id = ++sequence;
    const quality = select.value;
    const valid = () => id === sequence && current() && video.isConnected && host.contains(select);
    status.textContent = '';
    if (quality === active) return;
    let url = standard;
    try {
      if (quality !== 'standard') {
        const path = pathFor(quality);
        let prepare = true;
        while (valid()) {
          const result = await api(`${path}&prepare=${prepare}`, {method: 'POST'});
          if (!valid()) return;
          if (result.status === 'ready' && result.url) {
            url = result.url;
            break;
          }
          if (result.status !== 'processing') throw new Error('画质准备失败，重新选择可重试');
          status.textContent = '准备中…';
          prepare = false;
          await new Promise(resolve => setTimeout(resolve, 1500));
        }
      }
      if (!valid()) return;
      active = quality;
      status.textContent = '';
      switchPlayback(video, url);
    } catch (error) {
      if (!valid()) return;
      status.textContent = '';
      select.value = active;
      toast(error.message, true);
    }
  };
}

let disposeFilePages = null;
function releasePagePreview() {
  disposeFilePages?.();
  disposeFilePages = null;
  $('#documentPages').hidden = true;
  $('#documentPages').replaceChildren();
}

function bindDocumentPages({name, match, original, bar, stage, current, infoUrl, pageUrl, onSimilar}) {
  let pagePreviewUrl = '';
  bar.hidden = false;
  bar.innerHTML = `<button type="button" class="secondary" data-mode>逐页预览</button>
    <div class="page-actions" hidden>
      <form><button type="button" class="secondary" data-prev aria-label="上一页">‹</button>
        <input type="number" aria-label="页码" min="1" required step="1">
        <span data-count></span><button type="button" class="secondary" data-next aria-label="下一页">›</button>
        <button type="submit" class="secondary">跳转</button></form>
      <button type="button" class="secondary" data-similar>按此页找相似</button>
    </div><span role="status"></span>`;
  const mode = $('[data-mode]', bar), controls = $('.page-actions', bar);
  const input = $('input', bar), status = $('[role=status]', bar);
  const previous = $('[data-prev]', bar), next = $('[data-next]', bar);
  const similar = $('[data-similar]', bar);
  let position = match || 1, available = 0, sequence = 0;
  const active = id => current() && id === sequence && mode.isConnected;
  async function display(page) {
    const id = ++sequence;
    status.textContent = '正在读取第 ' + page + ' 页…';
    previous.disabled = next.disabled = similar.disabled = true;
    try {
      if (!available) {
        const meta = await api(infoUrl);
        if (!active(id)) return;
        available = meta.available;
        input.max = available;
        $('[data-count]', bar).textContent = '/ ' + available + (available < meta.total ? '（共 ' + meta.total + ' 页）' : '');
      }
      if (!Number.isInteger(page) || page < 1 || page > available) throw new Error('页码超出可预览范围');
      const url = await authenticatedBlobUrl(pageUrl(page));
      if (!active(id)) { URL.revokeObjectURL(url); return; }
      if (pagePreviewUrl) URL.revokeObjectURL(pagePreviewUrl);
      pagePreviewUrl = url;
      const image = new Image();
      image.alt = name + ' · 第 ' + page + ' 页';
      image.src = url;
      stage.replaceChildren(image);
      position = page;
      controls.hidden = false;
      mode.textContent = '打开完整排版';
      status.textContent = '';
    } catch (err) {
      if (!active(id)) return;
      status.textContent = err.message || '页面读取失败';
      if (controls.hidden) original();
    } finally {
      if (active(id)) {
        input.value = position;
        previous.disabled = position <= 1;
        next.disabled = position >= available;
        similar.disabled = false;
      }
    }
  }
  previous.onclick = () => display(position - 1);
  next.onclick = () => display(position + 1);
  $('form', bar).onsubmit = event => { event.preventDefault(); display(input.valueAsNumber); };
  similar.onclick = () => onSimilar(position, pagePreviewUrl);
  mode.onclick = () => {
    if (controls.hidden) return display(position);
    ++sequence;
    if (pagePreviewUrl) URL.revokeObjectURL(pagePreviewUrl);
    pagePreviewUrl = '';
    original(position);
    controls.hidden = true;
    mode.textContent = '逐页预览';
    status.textContent = '';
  };
  if (match) display(match);
  else original();
  return () => {
    ++sequence;
    if (pagePreviewUrl) URL.revokeObjectURL(pagePreviewUrl);
    pagePreviewUrl = '';
  };
}

$('#fileTags').addEventListener('keydown', event => {
  if (event.key !== 'Enter' || event.isComposing) return;
  event.preventDefault();
  if (!event.repeat) $('#saveFileTags').click();
});
for (const input of $$('#fileModal .caption-editor textarea')) {
  input.addEventListener('input', () => {
    input.closest('.caption-editor').classList.add('editing');
  });
}

async function openFileViewer(fileId, matchTime = null, page = null, navigation = null) {
  disposeFilePreview();
  fileNavigation = navigation;
  $('#fileNavigation').hidden = !navigation;
  if (navigation) showFilePosition(navigation);
  const fragment = Number.isInteger(page) && page > 0 ? `#page=${page}` : '';
  currentMomentRevision = ''; $('#confirmedMomentTime').value = '';
  const request = ++fileViewerRequest;
  videoMomentRequest += 1;
  const modal = $('#fileModal');
  $('#addFileToProject').disabled = true;
  openModal(modal);
  const inspector = $('.file-inspector', modal);
  inspector.inert = true;
  if (Number(state.currentFile?.id) !== Number(fileId)) {
    for (const section of $$('details.file-section', inspector)) section.open = false;
  }
  for (const editor of $$('.caption-editor', inspector)) editor.classList.remove('editing');
  inspector.scrollTop = $('.file-viewer-grid', modal).scrollTop = $('.file-modal-card', modal).scrollTop = 0;
  state.currentFile = null;
  state.currentFileUrl = '';
  $('#manualCaption').value = $('#manualTranscript').value = $('#fileTags').value = '';
  $('#transcriptEditor').hidden = true;
  $('#favoriteFile').classList.remove('active');
  $('#favoriteFile').textContent = '☆ 收藏';
  $('#fileKind').textContent = '文件详情';
  $('#fileSummary').textContent = $('#fileIndexState').textContent = '';
  $('#filePreview').innerHTML = '<div class="viewer-loading">正在安全读取原文件…</div>';
  $('#fileName').textContent = '正在载入';
  $('#filePlayback').hidden = true;
  $('#filePath').textContent = '';
  $('#filePreviewNote').hidden = true;
  $('#fileFacts').innerHTML = '';
  $('#fileCaption').innerHTML = '';
  $('#fileTimeline').innerHTML = '';
  $('#videoMoments').hidden = true;
  $('#searchFileSimilar').hidden = true;
  $('#searchFileFrame').hidden = true;
  $('#videoMomentResults').innerHTML = '';
  try {
    const [details, ticket] = await Promise.all([
      api(`/api/files/${fileId}`),
      api(`/api/files/${fileId}/ticket?include_document_preview=true&prepare_media_preview=true`, { method: 'POST' }),
    ]);
    if (request !== fileViewerRequest || !modal.classList.contains('open')) return;
    state.currentFile = details;
    inspector.inert = false;
    $('#addFileToProject').disabled = false;
    $('#searchFileSimilar').hidden = details.kind !== 'image';
    state.currentFileUrl = ticket.url;
    $('#fileKind').textContent = details.kind === 'image' ? '照片详情' : details.kind === 'video' ? '视频详情' : '文件详情';
    $('#fileName').textContent = details.name;
    $('#fileSummary').textContent = [fmtBytes(details.size), details.duration && fmtDuration(details.duration)]
      .filter(Boolean).join(' · ');
    const indexState = details.status === 'ready' ? '完整' : details.status === 'partial' ? '部分完成' : taskStatus(details.status);
    $('#fileIndexState').textContent = Number(details.terminal_error) ? '需手动重试' : indexState;
    if (Number(details.terminal_error)) $('#fileInformation').open = true;
    $('#filePath').textContent = details.relative_path === details.name ? '' : details.relative_path;
    $('#filePreviewNote').hidden = !/\.eip$/i.test(details.name || '');
    $('#filePreviewNote').textContent = EIP_PREVIEW_NOTE;
    $('#fileFacts').innerHTML = [
      ['大小', fmtBytes(details.size)],
      ['时间', fmtDate(details.captured_at || new Date(Number(details.mtime_ns) / 1e6).toISOString())],
      details.width ? ['尺寸', `${details.width} × ${details.height}`] : null,
      details.duration ? ['时长', fmtDuration(details.duration)] : null,
      ['整体索引', indexState],
      ['视觉', stageLabel(details.vision_status)],
      ['语音', stageLabel(details.transcription_status)],
      ['向量', stageLabel(details.embedding_status)],
      Number(details.retry_count) ? ['重试次数', fmtCount(details.retry_count)] : null,
      details.next_retry_at ? ['下次重试', fmtTime(details.next_retry_at)] : null,
      Number(details.terminal_error) ? ['自动重试', '已停止，需人工检查'] : null,
    ].filter(Boolean).map(item => `<div><span>${item[0]}</span><b>${esc(item[1])}</b></div>`).join('');
    $('#fileCaption').innerHTML = details.ai_caption
      ? `<h3>${details.manual_caption ? '人工内容描述' : 'AI 内容描述'}</h3><p>${esc(details.ai_caption).replace(/\n/g, '<br>')}</p>${details.vision_error ? `<small class="stage-error">${esc(details.vision_error)}</small>` : ''}`
      : details.vision_error ? `<small class="stage-error">${esc(details.vision_error)}</small>` : '';
    $('#manualCaption').value = details.manual_caption || '';
    $('#transcriptEditor').hidden = !['audio', 'video'].includes(details.kind);
    $('#manualTranscript').value = details.manual_transcript || details.extracted_text || '';
    $('#reindexFile').textContent = Number(details.terminal_error) ? '清除失败状态并手动重试' : '重新建立 AI 索引';
    $('#favoriteFile').classList.toggle('active', Boolean(details.favorite));
    $('#favoriteFile').textContent = details.favorite ? '★ 已收藏' : '☆ 收藏';
    $('#fileTags').value = (details.tags || []).join(', ');
    const timed = details.chunks.filter(chunk => chunk.start_time != null);
    const sourced = details.chunks.filter(chunk => chunk.source_label && chunk.start_time == null);
    $('#fileTimeline').innerHTML = [
      timed.length ? `<h3>音视频时间轴</h3>${timed.map(chunk => `<button data-seek="${chunk.start_time}"><span>${fmtDuration(chunk.start_time)}</span><b>${esc(chunk.source_label || '')}</b>${esc(chunk.content)}</button>`).join('')}` : '',
      sourced.length ? `<h3>文档来源</h3>${sourced.slice(0, 40).map(chunk => `<div class="source-chunk"><span>${esc(chunk.source_label)}</span><p>${esc(chunk.content)}</p></div>`).join('')}` : '',
    ].join('');
    if (ticket.page_preview && (ticket.preview_format === 'pdf' || details.mime_type === 'application/pdf')) {
      const original = (at = page) => {
        const suffix = Number.isInteger(at) && at > 0 ? '#page=' + at : '';
        $('#filePreview').innerHTML = ticket.preview_format === 'pdf'
          ? layoutPreviewMarkup(ticket.preview_url + suffix, details.name)
          : `<iframe src="${esc(ticket.url + suffix)}" title="${esc(details.name)}"></iframe>`;
      };
      disposeFilePages = bindDocumentPages({
        name: details.name, match: page || (details.size > 64 * 1024 * 1024 ? 1 : null), original,
        bar: $('#documentPages'), stage: $('#filePreview'), current: () => request === fileViewerRequest,
        infoUrl: `/api/files/${details.id}/pages`,
        pageUrl: n => `/api/files/${details.id}/thumbnail?page=${n}&large=true`,
        onSimilar: n => {
          closeFileViewer();
          runSimilarSearch(details.id, details.name, n);
        }
      });
    } else if (ticket.preview_format === 'pdf') {
      $('#filePreview').innerHTML = layoutPreviewMarkup(ticket.preview_url + fragment, details.name);
    } else if (ticket.preview_status === 'processing') {
      $('#filePreview').innerHTML = `<div class="empty-state"><b>${ticket.document_preview ? '正在准备排版预览' : '正在准备播放预览'}</b></div>`;
      const refresh = () => {
        if (request !== fileViewerRequest || !modal.classList.contains('open') || $('#filePreview [data-live-preview]')) return;
        if (hasFileEdits() || document.activeElement?.matches('#fileModal input, #fileModal textarea')) {
          fileRefreshTimer = setTimeout(refresh, 2500);
          return;
        }
        openFileViewer(fileId, matchTime, page, navigation).catch(error => toast(error.message, true));
      };
      liveOption($('#filePreview'), ticket, refresh);
      fileRefreshTimer = setTimeout(refresh, 2500);
    } else if (ticket.preview_status === 'error' && ['video', 'audio'].includes(details.kind)) {
      $('#filePreview').innerHTML = '<div class="empty-state"><b>暂时无法生成播放预览</b><p>可下载原文件，或在任务中心查看转换详情。</p></div>';
    } else if (ticket.document_preview) {
      $('#filePreview').innerHTML = renderDocumentPreview(ticket.document_preview, ticket.url);
    } else if (MODEL_PREVIEW_PATTERN.test(details.name||'')) {
      $('#filePreview').innerHTML=modelPreviewMarkup();
      const canvas=$('#filePreview canvas');
      const loader = await modelPreviewLoader(details.name);
      try {
        const dispose=await loader(canvas,ticket.url,details.name);
        if(request===fileViewerRequest&&canvas.isConnected)fileModelDispose=dispose;else dispose();
      } catch(error) {if(request===fileViewerRequest&&canvas.isConnected)$('#filePreview').innerHTML=`<div class="empty-state"><b>模型暂时无法预览</b><p>${esc(error.message)}</p></div>`;}
    } else if (isLutFile(details.name)) {
      $('#filePreview').innerHTML = ticket.preview_url
        ? `<img src="${esc(ticket.preview_url)}" alt="调色表对比：左侧原始色卡，右侧套用效果">`
        : '<div class="empty-state">当前调色表无法生成预览。仍可下载原文件。</div>';
    } else if (details.kind === 'image') {
      $('#filePreview').innerHTML = ticket.preview_unavailable
        ? '<div class="empty-state">当前文件无法生成图片预览。</div>'
        : `<img src="${esc(ticket.preview_url || ticket.url)}" alt="${esc(details.name)}">`;
    } else if (details.kind === 'video') {
      $('#filePreview').innerHTML = `<video controls preload="metadata" src="${esc(ticket.preview_url || ticket.url)}"></video>`;
      const video = $('#filePreview video');
      seekReviewTime(video, matchTime);
      bindPlaybackQuality($('#filePlayback'), video, ticket, `/api/files/${fileId}`,
        () => request === fileViewerRequest && modal.classList.contains('open'));
      $('#videoMoments').hidden = false;
      $('#searchFileFrame').hidden = false;
      $('#videoMomentQuery').value = state.searchQuery || '';
      if (Number(details.duration) > 0) {
        loadVideoMoments(fileId, $('#videoMomentQuery').value);
      } else {
        // Discovery can return a playable video before the indexer has read its duration.
        $('#videoMomentForm button').disabled = false;
        $('#refineVideoMoment').disabled = true;
        $('#videoMomentResults').innerHTML = '<p class="muted">尚未读取视频时长，索引完成后可查找片段。</p>';
      }
    } else if (details.kind === 'audio') {
      $('#filePreview').innerHTML = audioPlayer(ticket.preview_url || ticket.url);
      seekReviewTime($('#filePreview audio'), matchTime);
    } else if (details.mime_type === 'application/pdf') {
      $('#filePreview').innerHTML = `<iframe src="${esc(ticket.url + fragment)}" title="${esc(details.name)}"></iframe>`;
    } else {
      $('#filePreview').innerHTML = `<div class="generic-preview">${icon({ document: 'document', archive: 'archive' }[details.kind] || 'files')}<p>${esc(details.name)}</p></div>`;
    }
  } catch (error) {
    if (request !== fileViewerRequest) return;
    toast(error.message, true);
    closeFileViewer();
  }
}

function renderHomeTasks(tasks) {
  const items = tasks.filter(task=>!(task.type==='scan_only'&&task.status==='completed'&&/新增或变化 0，移除 0/.test(task.message||''))).slice(0,3);
  $('#homeTasks').innerHTML = items.length
    ? items.map(task => `<div class="home-task-row"><i class="${esc(task.status)}"></i><div><b>${esc(taskTitle(task))}</b><small>${esc(task.message || task.error || '等待执行')}</small></div><span>${esc(taskStatus(task.status))}</span></div>`).join('')
    : '<div class="home-task-row"><i></i><div><b>当前没有处理任务</b><small>扫描资料来源后，处理进度会显示在这里</small></div><span>空闲</span></div>';
}

async function loadTasks(quiet = false) {
  try {
    const tasks = await api('/api/tasks');
    const visibleTasks=$('#showScanHistory').checked?tasks:tasks.filter(task=>!(task.type==='scan_only'&&task.status==='completed'&&/新增或变化 0，移除 0/.test(task.message||'')));
    const activeCount = tasks.filter(task => ['pending', 'running'].includes(task.status)).length;
    $('#taskCount').textContent = activeCount;
    renderHomeTasks(tasks);
    $('#taskList').innerHTML = visibleTasks.length
      ? visibleTasks.map(task => {
        const done = Number(task.work_done || 0);
        const total = Number(task.work_total || 0);
        const work = total ? ` · ${fmtCount(done)}/${fmtCount(total)}` : '';
        const heartbeat = task.heartbeat_at && task.status === 'running'
          ? ` · 心跳 ${new Date(task.heartbeat_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`
          : '';
        return `<article class="task-card"><span class="card-leading">${icon('task')}</span><div><h3>${esc(taskTitle(task))}</h3><p>${esc(task.message || task.error || '等待执行')}${esc(work)}${esc(heartbeat)} · ${esc(fmtTime(task.created_at))}</p><div class="progress"><span style="width:${Math.round(task.progress * 100)}%"></span></div></div><div class="card-actions"><span class="task-status ${esc(task.status)}">${esc(taskStatus(task.status))}</span>${task.type==='export_clip'&&task.status==='completed'?`<button class="secondary" data-clip-download="${task.payload.export_id}">下载片段</button>`:''}${['pending', 'running'].includes(task.status) ? `<button class="danger" data-cancel="${task.id}">取消</button>` : ''}${['failed', 'cancelled'].includes(task.status) ? `<button class="secondary" data-retry="${task.id}">重试</button>` : ''}</div></article>`;
      }).join('')
      : '<div class="empty-state"><span class="empty-icon">' + icon('task') + '</span><b>暂无处理任务</b><p>扫描资料来源时，实时进度会显示在这里。</p></div>';
  } catch (error) {
    if (!quiet) toast(error.message, true);
  }
}

async function ask(question) {
  const conversation = $('#conversation');
  const avatar = `<span class="avatar">${icon('model')}</span>`;
  conversation.insertAdjacentHTML('beforeend', `<div class="user-message"><div>${esc(question)}</div></div><div class="assistant-message pending">${avatar}<div>正在检索本地资料并组织答案…</div></div>`);
  conversation.lastElementChild.scrollIntoView({ behavior: 'smooth' });
  try {
    const data = await api('/api/ask', {
      method: 'POST',
      body: JSON.stringify({
        question,
        conversation_id: state.currentConversationId,
        space_id: $('#askSpaceScope').value ? Number($('#askSpaceScope').value) : null,
        project_id: $('#askProjectScope').value ? Number($('#askProjectScope').value) : null,
      }),
    });
    if (data.conversation_id) {
      state.currentConversationId = Number(data.conversation_id);
      $('#deleteConversation').hidden = false;
      await loadConversations();
      $('#conversationSelect').value = String(state.currentConversationId);
    }
    const pending = $('.assistant-message.pending');
    pending.classList.remove('pending');
    const citations = data.sources.length
      ? `<div class="citation-list">${data.sources.slice(0, 8).map(sourceButton).join('')}</div>`
      : '';
    pending.lastElementChild.innerHTML = `${esc(data.answer).replace(/\n/g, '<br>')}${citations}`;
  } catch (error) {
    const pending = $('.assistant-message.pending');
    if (pending) {
      pending.classList.remove('pending');
      pending.lastElementChild.textContent = error.message;
    }
    toast(error.message, true);
  }
}

const projectRoleLabel = role => ({
  owner: '所有者', manager: '项目经理', editor: '编辑',
  reviewer: '审阅者', viewer: '查看者',
}[role] || role);

let projectMembersRequest = 0;
async function loadProjectMemberManagement(offset = 0) {
  const modal = $('#projectMemberModal');
  const projectId = modal.dataset.projectId;
  const request = ++projectMembersRequest;
  const form = $('#projectMemberForm');
  const previous = form.elements.user_id.value;
  form.hidden = true;
  $('#projectVisibilityButton').hidden = true;
  $('#projectMemberPages').hidden = true;
  $('#projectMemberHint').hidden = false;
  $('#projectMemberHint').textContent = '正在读取成员…';
  $('#projectMemberList').innerHTML = '';
  $('#projectMemberAccessNote').textContent = '';
  try {
    const data = await api(`/api/projects/${projectId}/members?${new URLSearchParams({q:$('#projectMemberSearch').value.trim(), offset, limit:100})}`);
    if (request !== projectMembersRequest || !modal.classList.contains('open') || String(state.currentProjectId) !== projectId) return;
    modal.dataset.offset = data.offset;
    modal.dataset.allMembers = data.all_members;
    const visibilityButton = $('#projectVisibilityButton');
    visibilityButton.textContent = data.all_members ? '改为仅授权成员可见' : '设为全员可见';
    visibilityButton.hidden = !isAdmin();
    $('#projectMemberAccessNote').textContent = '系统管理员拥有全部项目的管理权限，在用户管理中调整。' + (data.all_members ? '本项目全员可见；移除单独授权后仍可查看。' : '本项目仅向已授权账号开放。');
    form.elements.user_id.innerHTML = data.candidates.map(item => `<option value="${item.id}">${esc(item.display_name)} · ${esc(item.username)}</option>`).join('');
    if (data.candidates.some(item => String(item.id) === previous)) form.elements.user_id.value = previous;
    form.hidden = !data.candidates.length;
    $('#projectMemberHint').textContent = data.total
      ? `可添加或调整 ${fmtCount(data.total)} 个匹配账号的角色。`
      : $('#projectMemberSearch').value.trim() ? '没有匹配的可授权账号，请尝试其他名称。' : '暂无其他可授权账号。可请系统管理员创建协作者账号。';
    $('#projectMemberList').innerHTML = data.members.map(item => {
      const fixed = item.access_source !== 'membership';
      const source = item.access_source === 'system_admin' ? '系统管理员' : item.access_source === 'project_owner' ? '项目所有者' : '单独授权';
      return `<article class="project-member-row" data-managed-member="${item.id}"><span>${esc((item.display_name || item.username).slice(0, 1))}</span><div><b>${esc(item.display_name)}</b><small>${esc(item.username)} · ${esc(projectRoleLabel(item.role))} · ${source}${item.enabled ? '' : ' · 已停用，授权暂不生效'}</small></div>${fixed ? `<span class="project-state member-fixed">${source}</span>` : `<button class="danger" data-remove-project-member="${item.id}">移除</button>`}</article>`;
    }).join('');
    $('#projectMemberPages').hidden = data.total <= data.limit;
    $('#projectMemberPrevious').disabled = data.offset === 0;
    $('#projectMemberNext').disabled = data.offset + data.candidates.length >= data.total;
    $('#projectMemberPageLabel').textContent = `第 ${Math.floor(data.offset / data.limit) + 1} / ${Math.max(1, Math.ceil(data.total / data.limit))} 页`;
  } catch (error) {
    if (request !== projectMembersRequest || !modal.classList.contains('open')) return;
    $('#projectMemberHint').textContent = error.message;
    $('#projectMemberList').innerHTML = '<button class="secondary" type="button" id="projectMemberRetry">重新读取成员</button>';
  }
}

const teamAccessWarning = '仅通过全员可见获得权限的成员将无法访问此项目。他们负责的素材会改为未分配。';
$('#projectVisibilityButton').addEventListener('click', async event => {
  const button = event.currentTarget;
  const modal = $('#projectMemberModal');
  const projectId = modal.dataset.projectId;
  const allMembers = modal.dataset.allMembers !== 'true';
  button.disabled = true;
  try {
    if (!await confirmDialog({
      title: allMembers ? '让所有成员查看项目？' : '收回全员查看权限？',
      body: allMembers ? '全部已登录账号都可查看此项目的素材。' : teamAccessWarning,
      confirmText: allMembers ? '允许查看' : '收回权限',
    })) return;
    await api(`/api/projects/${projectId}/visibility`, {method:'PUT', body:JSON.stringify({all_members:allMembers})});
    if (String(state.currentProjectId) === projectId) {
      await loadProjectWorkspace(Number(projectId), true);
      await loadProjectMemberManagement();
    }
    toast('项目可见范围已保存');
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

$('#projectMemberSearchForm').addEventListener('submit', event => { event.preventDefault(); loadProjectMemberManagement(); });

const assetStatusName = key => {
  const status = state.projectDetails?.statuses?.find(item => item.key === key);
  return status?.name || key || '无状态';
};

const assetStatusColor = key => {
  const status = state.projectDetails?.statuses?.find(item => item.key === key);
  return status?.color || '#7f8997';
};

const supportsCardThumbnail = item => (
  hasVisualThumbnail(item) || item.mime_type === 'application/pdf'
);

const assetCardPreview = item => (
  item.file_id && supportsCardThumbnail(item)
    ? `<img data-thumbnail="${matchThumbnail(item, item.file_id)}" alt="">`
    : `<span class="asset-file-icon">${icon(item.kind === 'audio' ? 'audio' : item.kind === 'archive' ? 'archive' : 'document')}</span>`
);

async function loadProjects(quiet = false) {
  const user = state.user;
  try {
    const projects = await api('/api/projects');
    if (user !== state.user || !state.authReady) return;
    state.projects = projects;
    refreshProductivitySelects();
    const assets = projects.reduce((sum, item) => sum + Number(item.asset_count || 0), 0);
    const memberSeats = projects.reduce((sum, item) => sum + Number(item.member_count || 0), 0);
    const openComments = projects.reduce((sum, item) => sum + Number(item.open_comment_count || 0), 0);
    $('#reviewCount').textContent = openComments;
    sourceSetup.projects(projects, openComments);
    const active = projects.filter(item => item.status === 'active').length;
    $('#projectOverview').hidden = !projects.length;
    $('#projectOverview').innerHTML = [
      statsCard('进行中项目', fmtCount(active), `已归档 ${fmtCount(projects.length - active)} 个`, 'library'),
      statsCard('项目素材', fmtCount(assets), '原文件保持只读引用', 'files'),
      statsCard('待处理审阅', fmtCount(openComments), openComments ? '需要团队继续处理' : '当前审阅已清空', 'activity'),
      statsCard('协作席位', fmtCount(memberSeats), '按项目累计成员角色', 'people'),
    ].join('');
    renderProjectGrid();
    return projects;
  } catch (error) {
    if (!quiet) toast(error.message, true);
    return [];
  }
}

function renderProjectGrid() {
  const query = $('#projectListQuery').value.trim().toLowerCase();
  const status = $('#projectListStatus').value;
  const pending = $('#projectListPending').checked;
  const order = $('#projectListSort').value;
  const projects = state.projects.filter(item =>
    (!status || item.status === status) && (!pending || item.open_comment_count > 0) &&
    (!query || [item.name, item.description, item.owner_name].some(value => value?.toLowerCase().includes(query))));
  if (order === 'name') {
    projects.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', {numeric: true}));
  } else if (order === 'asset_count' || order === 'open_comment_count') {
    projects.sort((a, b) => b[order] - a[order]);
  }
  $('#projectListTools').hidden = !state.projects.length;
  $('#projectListReset').hidden = !(query || status || pending);
  $('#projectListCount').textContent = projects.length === state.projects.length
    ? `共 ${fmtCount(projects.length)} 个项目`
    : `${fmtCount(projects.length)} / ${fmtCount(state.projects.length)} 个项目`;
  $('#projectGrid').innerHTML = projects.length
    ? projects.map(item => `<article class="project-card" tabindex="0" role="button" data-project="${item.id}" style="--project-color:${esc(item.color)}">
        <div class="project-card-head">
          <i class="project-color"></i><h3 title="${esc(item.name)}">${esc(item.name)}</h3>
          <span class="project-state">${item.status === 'archived' ? '已归档' : esc(projectRoleLabel(item.access_role))}</span>
        </div>
        ${item.description ? `<p title="${esc(item.description)}">${esc(item.description)}</p>` : ''}
        ${item.owner_name ? `<small>负责人 · ${esc(item.owner_name)}</small>` : ''}
        <div class="project-card-foot">
          <div><span>素材</span><b>${fmtCount(item.asset_count)}</b></div>
          <div><span>成员</span><b>${fmtCount(item.member_count)}</b></div>
          <div class="${item.open_comment_count > 0 ? 'pending' : ''}"><span>待审阅</span><b>${fmtCount(item.open_comment_count)}</b></div>
        </div>
      </article>`).join('')
    : state.projects.length ? '<div class="empty-state"><b>没有匹配的项目</b><p>请调整筛选条件或搜索内容。</p></div>'
    : '<div class="empty-state"><b>还没有项目</b><p>创建第一个项目，把素材版本、审阅和交付统一起来。</p></div>';
}

$('#projectListTools').addEventListener('input', renderProjectGrid);
$('#projectListReset').addEventListener('click', () => {
  $('#projectListQuery').value = $('#projectListStatus').value = '';
  $('#projectListPending').checked = false;
  renderProjectGrid();
  $('#projectListQuery').focus();
});
$('#projectGrid').addEventListener('keydown', event => {
  if (!event.target.matches('.project-card') || !['Enter', ' '].includes(event.key)) return;
  event.preventDefault();
  event.target.click();
});

// The API groups by parent ID. Keep each group in its original order while
// walking parents before children, including old orphaned or cyclic entries.
function projectFolderTree(folders) {
  const children = new Map();
  const ids = new Set(folders.map(folder => folder.id));
  for (const folder of folders) {
    const parent = ids.has(folder.parent_id) ? folder.parent_id : null;
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(folder);
  }
  const visited = new Set(), paths = new Map(), entries = [];
  const visit = root => {
    const stack = [{folder:root, prefix:'', depth:0}];
    while (stack.length) {
      const {folder, prefix, depth} = stack.pop();
      if (visited.has(folder.id)) continue;
      visited.add(folder.id);
      const path = prefix ? prefix + ' / ' + folder.name : folder.name;
      const entry = {...folder, path, depth};
      entries.push(entry);
      if (!paths.has(path)) paths.set(path, []);
      paths.get(path).push(entry);
      const group = children.get(folder.id) || [];
      for (let i = group.length - 1; i >= 0; i--) stack.push({folder:group[i], prefix:path, depth:depth+1});
    }
  };
  for (const root of children.get(null) || []) visit(root);
  for (const folder of folders) if (!visited.has(folder.id)) visit(folder);
  for (const same of paths.values()) {
    if (same.length > 1) for (const entry of same) entry.path += ' · #' + entry.id;
  }
  return entries;
}

function projectFolderOptions(folders) {
  return folders.map(folder => `<option value="${folder.id}">${esc(folder.path)}</option>`).join('');
}

const collapsedProjectFolders = new Set();

function renderProjectFolders() {
  const folders = state.projectDetails?.folders || [];
  const canEdit = canEditProjectAssets();
  const query = $('#projectFolderQuery').value.trim().toLowerCase();
  const parents = new Set(folders.map(item => item.parent_id).filter(id => id != null));
  const toggle = $('#foldProjectFolders');
  const fold = ![...parents].some(id => collapsedProjectFolders.has(id));
  $('#projectFolderTools').hidden = !folders.length;
  const folderCount = folders.length + (state.projectDetails?.smart_folders?.length || 0);
  $('#toggleProjectFolders').hidden = !folderCount;
  $('#projectFolderCount').textContent = fmtCount(folderCount);
  toggle.hidden = !!query || !parents.size;
  toggle.title = fold ? '全部折叠' : '全部展开';
  toggle.setAttribute('aria-label', toggle.title);
  toggle.textContent = fold ? '收起' : '展开';
  const hidden = new Set();
  const rows = [];
  for (const folder of folders) {
    if (query) {
      if (!folder.path.toLowerCase().includes(query)) continue;
    } else if (collapsedProjectFolders.has(folder.parent_id) || hidden.has(folder.parent_id)) {
      hidden.add(folder.id);
      continue;
    }
    const path = esc(folder.path);
    const depth = query ? 0 : Math.min(4, folder.depth);
    const branch = !query && parents.has(folder.id);
    const folded = collapsedProjectFolders.has(folder.id);
    rows.push(`<div class="folder-row" style="--depth:${depth}">
      ${branch ? `<button type="button" class="folder-tool" data-folder-fold="${folder.id}" aria-label="${folded ? '展开' : '折叠'} ${path}" aria-expanded="${!folded}">${folded ? '▸' : '▾'}</button>` : ''}
      <button type="button" class="folder-item" data-project-folder="${folder.id}" title="${path}" aria-label="${path}" data-depth="${depth}"><span>${query ? path : esc(folder.name)}</span><i>${fmtCount(folder.asset_count)}</i></button>
      ${canEdit ? `<button type="button" class="folder-tool" data-edit-folder="${folder.id}" aria-label="整理 ${path}" title="重命名、移动或删除空文件夹">⋯</button>` : ''}
    </div>`);
  }
  $('#projectFolderTree').classList.toggle('searching', !!query);
  $('#projectFolderTree').innerHTML = rows.join('') || (query ? '<p class="folder-note">没有匹配的文件夹</p>' : '');
  updateProjectFolderSelection();
}

$('#toggleProjectFolders').addEventListener('click', event => {
  const toggle = event.currentTarget;
  toggle.setAttribute('aria-expanded', String(toggle.getAttribute('aria-expanded') !== 'true'));
});
$('#projectFolderQuery').addEventListener('input', renderProjectFolders);
$('#foldProjectFolders').addEventListener('click', () => {
  const parents = (state.projectDetails?.folders || []).map(folder => folder.parent_id).filter(id => id != null);
  const fold = !parents.some(id => collapsedProjectFolders.has(id));
  collapsedProjectFolders.clear();
  if (fold) for (const id of parents) collapsedProjectFolders.add(id);
  renderProjectFolders();
});

function projectFolderTitle(folder, smart) {
  const title = $('#assetBoardTitle');
  title.textContent = smart?.name || folder?.path || '全部素材';
  if (smart || !folder?.parent_id) return;
  const folders = new Map(state.projectDetails.folders.map(item => [item.id, item]));
  const parents = [];
  let current = folder;
  while (current.depth > 0 && folders.has(current.parent_id)) {
    const parent = folders.get(current.parent_id);
    if (parent.depth >= current.depth) break;
    parents.push(parent);
    current = parent;
  }
  if (!parents.length) return;
  const prefix = parents.reverse().map(item => item.name + ' / ').join('');
  title.innerHTML = parents.map(item =>
    `<button data-folder-jump="${item.id}" title="${esc(item.path)}">${esc(item.name)}</button> / `
  ).join('') + esc(folder.path.slice(prefix.length));
}

function fillFolderSelect(selector, folders, selected = '') {
  const select = $(selector);
  if (!select) return;
  select.innerHTML = '<option value="">项目根目录</option>' + projectFolderOptions(folders);
  select.value = selected == null ? '' : String(selected);
}

async function openProject(projectId, folderId = null, fromLink = false) {
  cancelProjectBox();
  collapsedProjectFolders.clear();
  $('#toggleProjectFolders').setAttribute('aria-expanded', String(!!folderId || !matchMedia('(max-width: 820px)').matches));
  $('#projectFolderQuery').value = '';
  $('#projectFolderTools').hidden = true;
  $('#projectFolderTree').replaceChildren();
  $('#editProjectInfo').hidden = true;
  state.currentProjectId = Number(projectId);
  $('#projectColorStatus').textContent = '';
  $('#prepareProjectColors').hidden = true;
  state.currentProject = null;
  state.projectDetails = null;
  state.projectAssets = [];
  state.projectAssetTotal = 0;
  state.projectAssetPage = 0;
  state.projectAssetRequest++;
  cancelProjectSelectionRequest();
  state.projectAssetLoading = false;
  state.projectFolderId = folderId;
  state.projectSmartFolderId = null;
  state.projectSelectedAssets = new Set();
  state.projectAssetFilters = new URLSearchParams();
  $('#projectActiveFilters').hidden = true;
  $('#projectAssetSearch').reset();
  for (const group of $$('.project-filter-group')) group.open = false;
  $('#projectFilterPreferences').open = false;
  loadProjectFilterLayout();
  $('#projectBatchForm').reset();
  setProjectAssetFilterPanel(false);
  $('#projectTitle').textContent = '正在载入项目…';
  $('#projectDescription').textContent = '';
  $('#projectAssets').replaceChildren();
  $('#assetBoardMeta').textContent = '';
  renderProjectAssetControls();
  return showView('project', {fromLink});
}

// Project status keys are trimmed. This form-only value cannot collide with a custom key.
const NO_STATUS_FILTER = ' [no status] ';

$('#toggleProjectTools').addEventListener('click', ({currentTarget}) => {
  currentTarget.setAttribute('aria-expanded', String(currentTarget.getAttribute('aria-expanded') !== 'true'));
});

async function loadProjectWorkspace(projectId, quiet = false) {
  projectId = Number(projectId);
  const request = ++state.projectWorkspaceRequest;
  try {
    const [details, tasks] = await Promise.all([
      api(`/api/projects/${projectId}`),
      api(`/api/projects/${projectId}/review-tasks`),
    ]);
    if (request !== state.projectWorkspaceRequest || projectId !== state.currentProjectId) return;
    state.currentProject = details.project;
    $('#searchProjectScene').hidden = Boolean(details.nas?.exclude_ai);
    details.folders = projectFolderTree(details.folders);
    state.projectDetails = details;
    $('#projectTitle').textContent = details.project.name;
    $('#projectDescription').textContent = details.project.description || '';
    $('#projectEyebrow').textContent = `${projectRoleLabel(details.access_role)} · ${details.project.status === 'archived' ? '已归档' : '进行中'}`;
    const canEdit = canEditProjectAssets();
    const canManage = ['owner', 'manager'].includes(details.access_role);
    $('#addProjectAsset').hidden = !canEdit;
    if (!quiet) $('#toggleProjectTools').setAttribute('aria-expanded', 'false');
    $('#projectInboxButton').hidden = !canEdit;
    $('#projectEagleButton').hidden = !canEdit;
    $('#projectCaptureButton').hidden = !canEdit || !state.user?.id;
    $('#saveProjectSmartFolder').hidden = !canEdit;
    $('#createProjectFolder').hidden = !canEdit;
    $('#projectMembersButton').hidden = !canManage;
    $('#editProjectInfo').hidden = !canManage;
    $('#projectStatusesButton').hidden = !canManage;
    $('#manageProjectTags').hidden = !canManage;
    $('#projectNasButton').hidden = !isAdmin();
    $('#projectNasSync').hidden = !canEdit || !details.nas?.bound;
    $('#projectNasSync').textContent = details.nas?.online ? '同步目录' : 'NAS 目录离线';
    $('#projectNasSync').disabled = !details.nas?.online;
    $('#projectShareButton').hidden = !canManage;
    $('#allProjectAssetCount').textContent = fmtCount(details.project.asset_count);
    const statusOptions = details.statuses.map(item => `<option value="${esc(item.key)}">${esc(item.name)}</option>`).join('');
    const savedFilters = details.smart_folders.find(folder => folder.id === state.projectSmartFolderId)?.filters;
    const statusFilter = $('#projectStatusFilter');
    statusFilter.innerHTML = `<option value="">全部状态</option><option value="${NO_STATUS_FILTER}">无状态</option>` + statusOptions;
    statusFilter.value = state.projectAssetFilters.has('status_is_empty') || savedFilters?.status_is_empty
      ? NO_STATUS_FILTER : state.projectAssetFilters.get('status') || savedFilters?.status || '';
    if (!statusFilter.value) state.projectAssetFilters.delete('status');
    const creatorSelect = $('#projectAssetSearch').elements.creator_id;
    const selectedCreator = state.projectAssetFilters.get('creator_id') ??
      details.smart_folders.find(folder => folder.id === state.projectSmartFolderId)?.filters.creator_id;
    creatorSelect.replaceChildren(new Option('全部创建人', ''));
    for (const creator of details.asset_creators || []) creatorSelect.add(new Option(creator.name, String(creator.id)));
    restoreProjectCreator(selectedCreator);
    const assigneeFilter = $('#projectAssetSearch').elements.assignee_id;
    const batchAssignee = $('#projectBatchAssignee');
    const assignment = batchAssignee.value;
    assigneeFilter.replaceChildren(new Option('全部负责人', ''), new Option('未分配', '0'));
    batchAssignee.replaceChildren(new Option('保持原负责人', ''), new Option('取消分配', 'none'));
    for (const member of details.members) {
      const label = member.display_name || member.username;
      assigneeFilter.add(new Option(label, member.id));
      if (member.enabled) batchAssignee.add(new Option(label, member.id));
    }
    if ([...batchAssignee.options].some(option => option.value === assignment)) batchAssignee.value = assignment;
    restoreProjectAssignee(state.projectAssetFilters.get('assignee_id') ?? savedFilters?.assignee_id);
    const batchStatus = $('#projectBatchStatus');
    const selectedStatus = batchStatus.value;
    batchStatus.innerHTML = `<option value="">保持原状态</option><option value="${NO_STATUS_FILTER}">清除状态</option>` + statusOptions;
    batchStatus.value = [...batchStatus.options].some(option => option.value === selectedStatus) ? selectedStatus : '';
    const smartFolders = details.smart_folders || [];
    if (!smartFolders.some(folder => folder.id === state.projectSmartFolderId)) state.projectSmartFolderId = null;
    $('#projectSmartFolders').innerHTML = smartFolders.length ? smartFolders.map(folder => `
      <div class="project-smart-row"><button type="button" class="folder-item" data-project-smart="${folder.id}">${esc(folder.name)}</button>
      ${canEdit ? `<button type="button" class="icon-button" data-remove-smart="${folder.id}" aria-label="移除 ${esc(folder.name)}">×</button>` : ''}</div>`).join('')
      : '<p class="project-smart-hint">用「更多筛选」保存团队视图</p>';
    const movePicker = $('#projectBatchFolder');
    const moveTarget = movePicker.value;
    movePicker.innerHTML = '<option value="">保持原位置</option><option value="root">移动到项目根目录</option>' +
      projectFolderOptions(details.folders);
    if ([...movePicker.options].some(option => option.value === moveTarget)) movePicker.value = moveTarget;
    if (!details.folders.some(folder => folder.id === state.projectFolderId)) state.projectFolderId = null;
    renderProjectFolders();
    const workflowStatuses = [...details.statuses];
    if (details.asset_status_counts['']) workflowStatuses.push({key:'', name:'无状态', color:assetStatusColor('')});
    $('#workflowSummary').innerHTML = workflowStatuses.map(status => {
      const count = details.asset_status_counts[status.key] || 0;
      return `<button type="button" class="workflow-row" data-project-status="${esc(status.key)}" style="--status-color:${esc(status.color)}" title="${canEdit ? '点击筛选，拖入素材可修改状态' : '点击筛选'}"><i></i><span>${esc(status.name)}</span><b>${fmtCount(count)}</b></button>`;
    }).join('');
    renderProjectReviewTasks(tasks.items);
    await loadProjectAssets();
  } catch (error) {
    if (!quiet && request === state.projectWorkspaceRequest) toast(error.message, true);
  }
}

async function confirmProxyExport(fields, previous) {
  if (!fields.sidecar.checked) return true;
  if (!fields.directory.value || !fields.editing.value) {
    toast('自动写入需要先关联 NAS 目录并选择 ProRes 档位', true);
    return false;
  }
  if (previous?.ingest?.sidecar && previous.directory === fields.directory.value &&
      previous.ingest.editing === fields.editing.value) return true;
  return confirmDialog({
    title: '自动写入剪辑代理？',
    body: '新入库视频会在关联目录内的原片旁创建 .nasAIProxy 文件夹。ProRes 副本可能比原片更大。原片和同名冲突文件不会被替换。',
    confirmText:'开启自动写入',
  });
}

function ingestOptions(fields) {
  return {auto_sync: Boolean(fields.directory.value && fields.auto_sync.checked),
    editing: fields.editing.value, playback:fields.playback.value, ...(fields.sidecar.checked ? {sidecar:true} : {})};
}
const projectNasForm = $('#projectNasForm');
let projectNasPicker = {path:'', parent:'', next_offset:null};
let directoryRequest = 0;
let projectCreateSession = 0;
function hideNasPicker() {
  directoryRequest++;
  $('#projectNasPicker').hidden = true;
  $('#projectNasFolders').replaceChildren();
  $('#projectNasLocation').textContent = '';
  if ($('#createNasSlot #projectNasPicker') && projectSource) renderProjectSource();
}

function showNasPicker(slot, path = '') {
  const picker = $('#projectNasPicker');
  $(slot).append(picker);
  picker.hidden = false;
  if (slot === '#createNasSlot') renderProjectSource();
  browseProjectNas(path);
}

async function browseProjectNas(path = '', offset = 0) {
  const list = $('#projectNasFolders');
  const request = ++directoryRequest;
  if (!offset) list.replaceChildren();
  $('#projectNasLocation').textContent = '正在读取目录…';
  $('#projectNasMore').hidden = true;
  $('#projectNasChoose').disabled = $('#projectNasUp').disabled = true;
  try {
    const data = await api(`/api/libraries/folders?path=${encodeURIComponent(path)}&offset=${offset}`);
    if (request !== directoryRequest) return;
    projectNasPicker = data;
    $('#projectNasUp').disabled = !data.path;
    $('#projectNasLocation').textContent = data.label;
    $('#projectNasChoose').disabled = !data.path;
    $('#projectNasMore').hidden = data.next_offset == null;
    list.append(...data.folders.map(folder => {
      const item = document.createElement('button');
      item.className = 'secondary';
      item.type = 'button';
      item.textContent = folder.name;
      item.disabled = folder.readable === false;
      if (item.disabled) item.textContent += '（无读取权限）';
      item.onclick = () => browseProjectNas(folder.path);
      return item;
    }));
  } catch (error) {
    if (request === directoryRequest) $('#projectNasLocation').textContent = error.message;
  }
}

$('#projectNasButton').addEventListener('click', () => {
  if (!state.projectDetails?.nas) return;
  const data = state.projectDetails.nas;
  projectNasForm.dataset.project = state.currentProjectId;
  projectNasForm.elements.auto_sync.checked = Boolean(data.ingest?.auto_sync);
  projectNasForm.elements.sidecar.checked = Boolean(data.ingest?.sidecar);
  projectNasForm.elements.playback.value = data.ingest?.playback || '';
  projectNasForm.elements.editing.value = data.ingest?.editing || '';
  projectNasForm.elements.directory.value = data.directory || '';
  projectNasForm.elements.all_members.checked = data.all_members;
  projectNasForm.elements.exclude_ai.checked = data.exclude_ai;
  $('#projectNasState').textContent = data.bound ? data.online ? '目录在线' : '目录离线，请选择已迁移的目录重新关联' : '关联后可同步物理目录里的素材';
  $('#projectNasPicker').hidden = true;
  openModal($('#projectNasModal'));
});
$('#browseProjectNas').onclick = () => showNasPicker('#projectNasSlot');
const projectFields = $('#projectForm').elements;
let projectSource, suggestedProjectName = '', creatingProject = false;

function renderProjectSource() {
  const {path, scanned, preview, error} = projectSource;
  const sync = projectFields.auto_sync.checked;
  const submit = $('#projectForm button.primary');
  const once = scanned && !sync;
  const bound = path && !once;
  const picking = !$('#projectNasPicker').hidden;
  submit.disabled = creatingProject || picking || Boolean(error || (scanned && (!preview || (once && !preview.total))));
  submit.textContent = creatingProject ? '正在创建…' : projectSource.file ? '创建并继续添加' : sync ? '创建并同步' :
    once && preview?.total && !error ? `创建并导入 ${fmtCount(preview.total)} 项` : '创建项目';
  $('#projectAccessHint').textContent = projectFields.all_members.checked ? '所有登录成员可见' : '仅项目成员和管理员可见';
  $('#projectCreateExport').hidden = !bound || !projectFields.editing.value;
  if ($('#projectCreateExport').hidden) projectFields.sidecar.checked = false;
  $('#projectSourceSummary').hidden = !path || picking;
  $('#projectSourcePath').textContent = path;
  $('#projectSourceRefresh').hidden = !error && !(once && preview && !preview.total);
  const scope = $('#projectSourceScope');
  scope.classList.toggle('source-error', Boolean(error));
  scope.textContent = error || (scanned && !preview ? '正在核对素材数量…' :
    sync ? '将关联整个文件夹及子目录。后续扫描也会加入新素材，不会删除原件。' :
    !scanned ? '将关联此目录。创建后点「同步目录」导入，资料来源扫描时也会加入新素材。' :
    preview.total ? `本次导入整个文件夹及子目录的 ${fmtCount(preview.total)} 项已扫描素材，不受筛选影响。不复制原件，也不追加新文件。` :
    '这里还没有已扫描的素材。请选择其他文件夹，或开启定期同步。');
}

async function selectProjectSource(path, file = null) {
  hideNasPicker();
  $('#projectCreateError').hidden = true;
  const select = $('#projectSourceSelect');
  const source = state.libraries.filter(item => path && (path === item.path || path.startsWith(item.path + '/')))
    .sort((a, b) => b.path.length - a.path.length)[0];
  const scanned = Boolean(source?.last_scan_at);
  const pending = projectSource = {path, scanned, source, file};
  if (path !== projectFields.directory.value) {
    projectFields.auto_sync.checked = projectFields.sidecar.checked = false;
  }
  projectFields.directory.value = path;
  select.querySelector('[data-folder]')?.remove();
  const name = file ? file.name.replace(/\.[^.]+$/, '') || file.name :
    path === source?.path ? source.name : path.split('/').pop();
  if (path && !Array.from(select.options).some(option => option.value === path)) {
    const folder = new Option(name, path);
    folder.dataset.folder = '';
    select.add(folder);
  }
  select.value = path;
  if (!projectFields.name.value.trim() || projectFields.name.value === suggestedProjectName) {
    suggestedProjectName = name.slice(0, 120);
    projectFields.name.value = suggestedProjectName;
  }
  $('#browseCreateNas').textContent = scanned ? '选择子目录' : '浏览 NAS';
  if (source && (!source.enabled || source.is_system)) pending.error = '此目录不能用来创建项目，请选择其他文件夹。';
  renderProjectSource();
  if (!scanned || pending.error) return;
  const session = projectCreateSession;
  try {
    pending.preview = await api(`/api/libraries/${source.id}/project-preview?path=${encodeURIComponent(path)}`);
  } catch (error) { pending.error = error.message; }
  if (session === projectCreateSession && projectSource === pending) renderProjectSource();
}

function openProjectCreator(fromLibrary = false, file = null) {
  if (creatingProject) return;
  $('#projectForm').reset();
  $('#projectCreateAdvanced').open = false;
  $('#projectCreateNas').hidden = !isAdmin() || Boolean(file);
  $('#projectCreateProxy').hidden = $('#projectCreateVisibility').hidden = !isAdmin();
  $('#projectFirstFile').hidden = !file;
  $('#projectFirstFile').textContent = file ? `创建后可确认将「${file.name}」添加到项目。` : '';
  const choices = isAdmin() ? state.libraries.filter(item => item.enabled && !item.is_system && item.last_scan_at) : [];
  $('#projectSourceSelect').replaceChildren(new Option('稍后添加素材', ''),
    ...choices.map(item => new Option(item.name, item.path)));
  const chosen = $('#librarySource').value;
  const selected = chosen ? choices.find(item => String(item.id) === chosen) : choices.length === 1 && choices[0];
  suggestedProjectName = '';
  selectProjectSource(fromLibrary && selected ? selected.path : '', file);
  openModal($('#projectModal'));
  $('#projectModal .modal-card').scrollTop = 0;
  if (fromLibrary && isAdmin() && !choices.length) return showNasPicker('#createNasSlot');
  (fromLibrary && !selected ? $('#projectSourceSelect') : projectFields.name).focus();
}

$('#libraryCreateProject').onclick = () => openProjectCreator(true);
$('#projectSourceSelect').onchange = event => selectProjectSource(event.target.value);
$('#browseCreateNas').onclick = () => showNasPicker('#createNasSlot', projectSource.scanned ? projectSource.path : '');
$('#projectNasCancel').onclick = hideNasPicker;
$('#clearCreateNas').onclick = () => selectProjectSource('');
$('#projectSourceRefresh').onclick = () => selectProjectSource(projectSource.path);
for (const field of ['all_members', 'auto_sync', 'editing']) projectFields[field].onchange = renderProjectSource;
$('#projectNasRoot').addEventListener('click', () => browseProjectNas());
$('#projectNasUp').addEventListener('click', () => browseProjectNas(projectNasPicker.parent || ''));
$('#projectNasMore').addEventListener('click', () => browseProjectNas(projectNasPicker.path, projectNasPicker.next_offset));
$('#projectNasChoose').addEventListener('click', () => {
  const form = $('#projectNasPicker').closest('form');
  if (form.id === 'projectForm') return selectProjectSource(projectNasPicker.path);
  form.elements.directory.value = projectNasPicker.path;
  hideNasPicker();
});
$('#clearProjectNas').addEventListener('click', () => { hideNasPicker(); projectNasForm.elements.directory.value = ''; });

projectNasForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!$('#projectNasPicker').hidden) return toast('请先使用当前目录或取消选择', true);
  const project = Number(projectNasForm.dataset.project);
  if (project !== state.currentProjectId) return;
  const button = $('button.primary', projectNasForm);
  button.disabled = true;
  try {
    const fields = projectNasForm.elements;
    if (fields.all_members.checked && !state.projectDetails.nas.all_members && !await openDialog({
      title: '让所有成员查看项目？', body:'当前 NAS AI Space 的全部登录账号都可查看项目已收录的素材。', confirmText:'允许查看',
    })) return;
    if (!fields.all_members.checked && state.projectDetails.nas.all_members && !await confirmDialog({
      title: '收回全员查看权限？', body: teamAccessWarning, confirmText: '收回权限',
    })) return;
    if (!await confirmProxyExport(fields, state.projectDetails.nas)) return;
    if (project !== state.currentProjectId || !$('#projectNasModal').classList.contains('open')) return;
    const data = await api(`/api/projects/${project}/nas`, {method:'PUT', body:JSON.stringify({
      directory:fields.directory.value, all_members:fields.all_members.checked, exclude_ai:fields.exclude_ai.checked,
      ingest:ingestOptions(fields), expected_exclude_ai:Boolean(state.projectDetails.nas.exclude_ai),
    })});
    closeModal($('#projectNasModal'));
    await loadProjectWorkspace(project);
    toast(data.relocated ? `已重新关联 ${data.relocated} 个原有文件` : 'NAS 联动设置已保存');
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});
$('#projectNasSync').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const result = await api(`/api/projects/${state.currentProjectId}/nas/sync`, {method:'POST'});
    toast(result.existing ? '同步正在进行' : '已加入目录同步任务');
    await loadTasks(true);
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

const projectStatusesForm = $('#projectStatusesForm');
const projectStatusRows = $('#projectStatusRows');

function projectStatusRow(status) {
  return `<div class="project-status-row" data-status-key="${esc(status.key)}">
    <label>名称<input name="status_name" maxlength="50" required value="${esc(status.name)}"></label>
    <label>颜色<input name="status_color" type="color" value="${esc(status.color)}"></label>
    <label class="check-row"><input name="status_terminal" type="checkbox"${status.is_terminal ? ' checked' : ''}>完成状态</label>
    <div class="status-row-actions"><button class="secondary" type="button" data-shift-status="-1" aria-label="上移状态">↑</button>
      <button class="secondary" type="button" data-shift-status="1" aria-label="下移状态">↓</button>
      <button class="secondary" type="button" data-remove-status aria-label="移除状态">移除</button></div>
  </div>`;
}

function readProjectStatusRows() {
  return $$('.project-status-row', projectStatusRows).map(row => ({
    key: row.dataset.statusKey,
    name: $('[name=status_name]', row).value.trim(),
    color: $('[name=status_color]', row).value,
    is_terminal: $('[name=status_terminal]', row).checked,
  }));
}

function refreshProjectStatusEditor() {
  if (!state.projectDetails || Number(projectStatusesForm.dataset.project) !== state.currentProjectId) return;
  const rows = [...projectStatusRows.children];
  const current = readProjectStatusRows();
  $('#addProjectStatus').disabled = rows.length >= 20;
  rows.forEach((row, index) => {
    $('[data-shift-status="-1"]', row).disabled = index === 0;
    $('[data-shift-status="1"]', row).disabled = index === rows.length - 1;
    $('[data-remove-status]', row).disabled = rows.length === 1;
  });
  const existing = state.projectDetails.statuses;
  const remaining = new Set(current.map(status => status.key));
  const removedInUse = existing.some(status => !remaining.has(status.key) && state.projectDetails.asset_status_counts[status.key]);
  const field = projectStatusesForm.elements.replacement;
  const before = field.value;
  field.innerHTML = '<option value="">请选择</option>' + current.map(status =>
    `<option value="${esc(status.key)}">${esc(status.name || '新状态')}</option>`).join('');
  field.value = remaining.has(before) ? before : '';
  field.required = removedInUse;
  $('#replaceProjectStatus').hidden = !removedInUse;
  if (!removedInUse) field.value = '';
}

$('#projectStatusesButton').addEventListener('click', () => {
  if (!state.projectDetails) return;
  projectStatusesForm.dataset.project = state.currentProjectId;
  projectStatusRows.innerHTML = state.projectDetails.statuses.map(projectStatusRow).join('');
  projectStatusesForm.elements.replacement.value = '';
  refreshProjectStatusEditor();
  openModal($('#projectStatusesModal'));
});

$('#addProjectStatus').addEventListener('click', () => {
  const key = `status_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  projectStatusRows.insertAdjacentHTML('beforeend', projectStatusRow({key, name: '', color: '#7f8997'}));
  refreshProjectStatusEditor();
  $('[name=status_name]', projectStatusRows.lastElementChild).focus();
});

projectStatusRows.addEventListener('click', event => {
  const button = event.target.closest('[data-shift-status], [data-remove-status]');
  if (!button) return;
  const row = button.closest('.project-status-row');
  if ('removeStatus' in button.dataset) row.remove();
  else if (button.dataset.shiftStatus === '-1') row.previousElementSibling?.before(row);
  else row.nextElementSibling?.after(row);
  refreshProjectStatusEditor();
});
projectStatusRows.addEventListener('change', refreshProjectStatusEditor);

projectStatusesForm.addEventListener('submit', async event => {
  event.preventDefault();
  const project = Number(projectStatusesForm.dataset.project);
  if (project !== state.currentProjectId) return;
  const button = $('button.primary', projectStatusesForm);
  button.disabled = true;
  try {
    await api(`/api/projects/${project}/statuses`, {method: 'PUT', body: JSON.stringify({
      items: readProjectStatusRows(),
      replacement_status: projectStatusesForm.elements.replacement.value || null,
    })});
    closeModal($('#projectStatusesModal'));
    await loadProjectWorkspace(project);
    toast('项目状态已保存');
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

const PROJECT_ASSET_PAGE_SIZE = 48;
const PROJECT_ASSET_SELECTION_LIMIT = 500;

function canEditProjectAssets() {
  return ['owner', 'manager', 'editor'].includes(state.projectDetails?.access_role);
}

function projectTagInput(value) {
  const tags = [...new Set(value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean))];
  if (tags.length > 12 || tags.some(tag => [...tag].length > 40)) {
    throw new Error('一次最多填写 12 个标签，每个标签最多 40 个字符');
  }
  return tags;
}

const tagManager = { project: null, offset: 0, limit: 30, request: 0, timer: null };
async function loadManagedTags(offset = 0) {
  clearTimeout(tagManager.timer);
  const project = tagManager.project;
  if (!project || project !== state.currentProjectId) return;
  const request = ++tagManager.request;
  const list = $('#projectTagList'), status = $('#projectTagStatus');
  const prev = $('#projectTagPrev'), next = $('#projectTagNext');
  const params = new URLSearchParams({
    state: $('#projectTagState').value, q: $('#projectTagSearch').value.trim(), offset, limit: tagManager.limit,
  });
  prev.disabled = next.disabled = true;
  status.textContent = '正在读取标签…';
  list.replaceChildren();
  try {
    const {items, total, counts} = await api(`/api/projects/${project}/tags?${params}`);
    if (request !== tagManager.request || project !== state.currentProjectId) return;
    if (offset > 0 && offset >= total) {
      return loadManagedTags(Math.floor(Math.max(0, total - 1) / tagManager.limit) * tagManager.limit);
    }
    tagManager.offset = offset;
    $('#projectTagCounts').textContent = `共 ${fmtCount(counts.total)} 个标签 · ${fmtCount(counts.unused)} 个未使用`;
    list.innerHTML = items.map(({name, assets, folders}) => `
      <article data-project-tag-row="${esc(name)}">
        <div><b>${esc(name)}</b><small>${assets || folders ? `${fmtCount(assets)} 个素材 · ${fmtCount(folders)} 个智能文件夹` : '未使用'}</small></div>
        <div class="tag-actions">
          <button class="secondary" data-tag-rename>重命名</button>
          <button class="secondary" data-tag-merge ${folders ? 'disabled title="智能文件夹正在使用该标签"' : ''}>合并</button>
          ${assets || folders ? '' : '<button class="secondary" data-tag-delete>删除</button>'}
        </div>
      </article>`).join('');
    list.scrollTop = 0;
    status.textContent = total ? `第 ${offset+1}–${offset+items.length} 项，共 ${fmtCount(total)} 项` : '没有符合条件的标签';
    prev.disabled = !offset;
    next.disabled = offset + items.length >= total;
  } catch (error) {
    if (request === tagManager.request) status.textContent = error.message;
  }
}

function syncProjectTagFilter({matches, target}) {
  if (!matches?.length) return;
  const update = tags => [...new Set(tags.map(tag => matches.includes(tag) ? target : tag))];
  const filters = state.projectAssetFilters;
  const selected = filters.getAll('tag');
  if (selected.some(tag => matches.includes(tag))) {
    filters.delete('tag');
    for (const tag of update(selected)) filters.append('tag', tag);
  }
  const field = $('#projectAssetSearch').elements.tags;
  const typed = field.value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean);
  if (typed.some(tag => matches.includes(tag))) field.value = update(typed).join(', ');
}

$('#manageProjectTags').onclick = () => {
  tagManager.project = state.currentProjectId;
  $('#projectTagState').value = 'all';
  $('#projectTagSearch').value = '';
  $('#projectTagCounts').textContent = state.currentProject.name;
  openModal($('#projectTagManager'));
  loadManagedTags();
  $('#projectTagSearch').focus();
};
$('#projectTagSearch').oninput = () => {
  tagManager.request++;
  clearTimeout(tagManager.timer);
  // A pending search must not detach a row after its confirmation opens.
  $('#projectTagList').replaceChildren();
  $('#projectTagStatus').textContent = '正在读取标签…';
  $('#projectTagPrev').disabled = $('#projectTagNext').disabled = true;
  tagManager.timer = setTimeout(() => loadManagedTags(), 220);
};
$('#projectTagSearch').onkeydown = event => {
  if (event.key === 'Enter' && !event.isComposing) loadManagedTags();
};
$('#projectTagState').onchange = () => loadManagedTags();
$('#refreshProjectTags').onclick = () => loadManagedTags(tagManager.offset);
$('#projectTagPrev').onclick = () => loadManagedTags(Math.max(0, tagManager.offset - tagManager.limit));
$('#projectTagNext').onclick = () => loadManagedTags(tagManager.offset + tagManager.limit);
$('#projectTagList').onclick = async event => {
  const button = event.target.closest('button');
  const row = button?.closest('[data-project-tag-row]');
  const project = tagManager.project;
  if (!row || button.disabled || project !== state.currentProjectId) return;
  const name = row.dataset.projectTagRow;
  const action = button.hasAttribute('data-tag-rename') ? 'rename' : button.hasAttribute('data-tag-merge') ? 'merge' : 'delete';
  let target;
  if (action === 'delete') {
    if (!await confirmDialog({title: '删除未使用的标签？', body: `将从本项目删除「${name}」。`, danger: true, confirmText: '删除'})) return;
  } else {
    const merge = action === 'merge';
    target = await promptDialog({
      title: merge ? `将「${name}」合并到其他标签` : '重命名标签',
      body: merge ? '请输入本项目中已有的标签名称。' : '会同步更新引用此标签的素材和智能文件夹。',
      label: merge ? '合并到' : '新名称', value: merge ? '' : name, confirmText: merge ? '下一步' : '重命名',
    });
    if (target === null) return;
    target = target.trim().replace(/\s+/g, ' ');
    if (!target || [...target].length > 40 || /[,，]/.test(target)) {
      $('#projectTagStatus').textContent = '请填写 1–40 个字符，不能包含逗号';
      return;
    }
    if (merge && !await confirmDialog({
      title: '确认合并标签？', body: `将「${name}」全部替换为「${target}」并去重。合并后无法自动拆分。`,
      danger: true, confirmText: '确认合并',
    })) return;
  }
  if (!row.isConnected || project !== state.currentProjectId || project !== tagManager.project) return;
  row.inert = true;
  const request = tagManager.request;
  try {
    const draft = $('#projectAssetSearch').elements.tags.value.split(/[,，]/).map(tag => tag.trim());
    const filter_tags = [...new Set([...state.projectAssetFilters.getAll('tag'), ...draft])]
      .filter(tag => tag && [...tag].length <= 120).slice(0, 24);
    const result = await api(`/api/projects/${project}/tags/manage`, {
      method:'POST', body:JSON.stringify({action, name, target, filter_tags}),
    });
    if (project !== state.currentProjectId) return;
    if (target) syncProjectTagFilter(result);
    toast({rename:'标签已重命名', merge:'标签已合并', delete:'已删除未使用的标签'}[action]);
    if (project === tagManager.project) loadManagedTags(tagManager.offset);
    await loadProjectWorkspace(project, true);
  } catch (error) {
    if (request === tagManager.request) $('#projectTagStatus').textContent = error.message;
    else toast(error.message, true);
  } finally {
    row.inert = false;
  }
};

function restoreProjectCreator(id) {
  if (id == null || id === '') return;
  const input = $('#projectAssetSearch').elements.creator_id;
  const value = String(id);
  if (![...input.options].some(option => option.value === value)) input.add(new Option(value === '0' ? '未署名' : '原创建人 #' + value, value));
  input.value = value;
}

function restoreProjectAssignee(id) {
  if (id == null || id === '') return;
  const field = $('#projectAssetSearch').elements.assignee_id;
  const value = String(id);
  if (![...field.options].some(option => option.value === value)) field.add(new Option('原负责人 #' + value, value));
  field.value = value;
}

const projectDateFields = ['created_from', 'created_to', 'updated_from', 'updated_to'];

function projectFilterTimezone() {
  const saved = state.projectDetails?.smart_folders?.find(folder => folder.id === state.projectSmartFolderId)?.filters;
  if (saved && projectDateFields.some(key => saved[key])) return saved.date_timezone || 'UTC';
  return state.projectAssetFilters.get('date_timezone') || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
}

const quickFilterArea = $('#projectQuickFilters');
const defaultQuickFields = [...quickFilterArea.querySelectorAll('[name]')].map(field => field.name);
const projectFilterFields = new Map();
for (const field of $$('#projectAssetFilters [form="projectAssetSearch"][name]')) {
  const label = field.closest('label');
  projectFilterFields.set(field.name, {
    label, title: label.firstChild.textContent.trim(),
    home: field.closest('.project-filter-group > div') || $('#projectGeneralFilters > div'),
  });
}
let quickProjectFields = [...defaultQuickFields];
const projectLayoutKey = () => 'nasAiProjectFilterLayout:' + (state.user?.id ?? 'local');

function loadProjectFilterLayout() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(projectLayoutKey())); } catch {}
  quickProjectFields = Array.isArray(saved)
    ? [...new Set(saved.filter(name => projectFilterFields.has(name)))] : [...defaultQuickFields];
  renderProjectFilterLayout();
}

function syncProjectDateHint() {
  const pinnedDate = projectDateFields.some(name => quickProjectFields.includes(name));
  $('#projectFilterZone').hidden = !pinnedDate && !$('#projectDateFilters').open;
  $('#projectFilterZone').textContent = '日期时区 · ' + projectFilterTimezone();
}

function renderProjectFilterLayout() {
  for (const name of quickProjectFields) quickFilterArea.append(projectFilterFields.get(name).label);
  for (const [name, field] of projectFilterFields) {
    if (quickProjectFields.includes(name)) continue;
    field.home.append(field.label);
    if (field.label.querySelector('[name]').value) field.home.closest('details').open = true;
  }
  for (const group of $$('.project-filter-group')) group.hidden = !group.querySelector('label, #projectColorStatus');
  const available = [...projectFilterFields.keys()].filter(name => !quickProjectFields.includes(name));
  $('#projectFilterChoices').innerHTML = [...quickProjectFields, ...available].map((name, index) => {
    const title = esc(projectFilterFields.get(name).title);
    const pinned = index < quickProjectFields.length;
    const arrows = pinned
      ? `<span data-filter-grip aria-hidden="true" title="拖动调整顺序">⠿</span><button type="button" class="secondary" data-shift="-1" aria-label="上移${title}" ${index === 0 ? 'disabled' : ''}>↑</button><button type="button" class="secondary" data-shift="1" aria-label="下移${title}" ${index + 1 === quickProjectFields.length ? 'disabled' : ''}>↓</button>` : '';
    return `<div class="project-filter-choice" data-field="${name}"><label><input type="checkbox" ${pinned ? 'checked' : ''}>${title}</label>${arrows}</div>`;
  }).join('');
  syncProjectDateHint();
}

function storeProjectFilterLayout(name, focusSelector = 'input') {
  try { localStorage.setItem(projectLayoutKey(), JSON.stringify(quickProjectFields)); } catch {}
  renderProjectFilterLayout();
  if (name) {
    const row = $('#projectFilterChoices [data-field="' + name + '"]');
    (row.querySelector(focusSelector + ':not(:disabled)') || row.querySelector('input')).focus();
  }
}

function moveQuickProjectField(name, index, focusSelector) {
  const from = quickProjectFields.indexOf(name);
  if (from < 0 || index < 0 || index >= quickProjectFields.length || from === index) return;
  quickProjectFields.splice(from, 1);
  quickProjectFields.splice(index, 0, name);
  storeProjectFilterLayout(name, focusSelector);
}

const filterChoices = $('#projectFilterChoices');
filterChoices.addEventListener('change', event => {
  if (!event.target.matches('input[type=checkbox]')) return;
  const name = event.target.closest('[data-field]').dataset.field;
  quickProjectFields = quickProjectFields.filter(key => key !== name);
  if (event.target.checked) quickProjectFields.push(name);
  storeProjectFilterLayout(name);
});
filterChoices.addEventListener('click', event => {
  const arrow = event.target.closest('[data-shift]');
  if (!arrow) return;
  const name = arrow.closest('[data-field]').dataset.field;
  moveQuickProjectField(name, quickProjectFields.indexOf(name) + Number(arrow.dataset.shift), '[data-shift="' + arrow.dataset.shift + '"]');
});
let quickFilterDrag = null;
function finishQuickFilterDrag() {
  quickFilterDrag?.target?.classList.remove('filter-drop-target');
  quickFilterDrag = null;
}
filterChoices.addEventListener('pointerdown', event => {
  const grip = event.target.closest('[data-filter-grip]');
  if (!grip || event.button !== 0 || !event.isPrimary) return;
  const name = grip.closest('[data-field]').dataset.field;
  quickFilterDrag = {id:event.pointerId, name, target:null};
  grip.setPointerCapture(event.pointerId);
  event.preventDefault();
});
function quickFilterDropTarget(event) {
  const row = document.elementFromPoint(event.clientX, event.clientY)?.closest('#projectFilterChoices [data-field]');
  return row && quickProjectFields.includes(row.dataset.field) ? row : null;
}
filterChoices.addEventListener('pointermove', event => {
  if (quickFilterDrag?.id !== event.pointerId) return;
  const row = quickFilterDropTarget(event);
  if (row === quickFilterDrag.target) return;
  quickFilterDrag.target?.classList.remove('filter-drop-target');
  quickFilterDrag.target = row;
  if (row && row.dataset.field !== quickFilterDrag.name) row.classList.add('filter-drop-target');
});
filterChoices.addEventListener('pointerup', event => {
  if (quickFilterDrag?.id !== event.pointerId) return;
  const name = quickFilterDrag.name;
  const index = quickProjectFields.indexOf(quickFilterDropTarget(event)?.dataset.field);
  finishQuickFilterDrag();
  moveQuickProjectField(name, index);
});
for (const eventName of ['pointercancel', 'lostpointercapture']) {
  filterChoices.addEventListener(eventName, event => {
    if (quickFilterDrag?.id === event.pointerId) finishQuickFilterDrag();
  });
}
$('#resetProjectFilterLayout').addEventListener('click', () => {
  quickProjectFields = [...defaultQuickFields];
  storeProjectFilterLayout();
});
$('#projectDateFilters').addEventListener('toggle', syncProjectDateHint);

let colorStatusRequest = 0;
let colorStatusTimer;
async function refreshProjectColorStatus(reloadResults = false) {
  clearTimeout(colorStatusTimer);
  const project = state.currentProjectId;
  const request = ++colorStatusRequest;
  if (!project || !$('#view-project').classList.contains('active') || !$('#projectColorFilters').open || $('#projectAssetFilters').hidden) return;
  try {
    const counts = await api(`/api/projects/${project}/colors`);
    if (request !== colorStatusRequest || project !== state.currentProjectId) return;
    $('#projectColorStatus').textContent = [
      `已提取 ${counts.ready} 份`, `待提取 ${counts.pending} 份`,
      counts.empty && `无可见颜色 ${counts.empty} 份`, counts.failed && `读取失败 ${counts.failed} 份`,
      counts.active && '正在处理…',
    ].filter(Boolean).join(' · ');
    const button = $('#prepareProjectColors');
    button.hidden = !canEditProjectAssets() || !(counts.pending || counts.failed || counts.active);
    button.disabled = counts.active;
    if (counts.active && $('#view-project').classList.contains('active') && !document.hidden) {
      colorStatusTimer = setTimeout(() => refreshProjectColorStatus(true), 1500);
    } else if (reloadResults && !counts.active) {
      await loadProjectAssets();
    }
  } catch (error) {
    if (request === colorStatusRequest && project === state.currentProjectId) $('#projectColorStatus').textContent = error.message;
  }
}
$('#projectColorFilters').addEventListener('toggle', () => refreshProjectColorStatus());
$('#prepareProjectColors').addEventListener('click', async () => {
  const project = state.currentProjectId;
  $('#prepareProjectColors').disabled = true;
  try {
    await api(`/api/projects/${project}/colors`, {method: 'POST'});
    if (project === state.currentProjectId) await refreshProjectColorStatus(true);
  } catch (error) {
    if (project === state.currentProjectId) {
      $('#prepareProjectColors').disabled = false;
      toast(error.message, true);
    }
  }
});

function setProjectAssetFilterPanel(open) {
  $('#projectAssetFilters').hidden = !open;
  if (open) { syncProjectDateHint(); refreshProjectColorStatus(); }
  $('#toggleProjectAssetFilters').setAttribute('aria-expanded', String(open));
}

function readProjectAssetFilters() {
  const form = $('#projectAssetSearch');
  if (!form.checkValidity()) {
    setProjectAssetFilterPanel(true);
    const group = [...form.elements].find(field => field.validity && !field.validity.valid)?.closest('details');
    if (group) group.open = true;
    form.reportValidity();
    return null;
  }
  const values = Object.fromEntries(new FormData(form));
  if (values.min_rating && values.max_rating && Number(values.min_rating) > Number(values.max_rating)) {
    toast('最低评级不能高于最高评级', true);
    return null;
  }
  if (values.min_duration !== '' && values.max_duration !== '' && Number(values.min_duration) > Number(values.max_duration)) {
    toast('最短时长不能超过最长时长', true);
    return null;
  }
  if (values.min_size_mib && values.max_size_mib && Number(values.min_size_mib) > Number(values.max_size_mib)) {
    toast('最小文件不能大于最大文件', true);
    return null;
  }
  if ((values.created_from && values.created_to && values.created_from > values.created_to) ||
      (values.updated_from && values.updated_to && values.updated_from > values.updated_to)) {
    toast('开始日期不能晚于结束日期', true);
    return null;
  }
  const filters = new URLSearchParams();
  if (values.status === NO_STATUS_FILTER) {
    filters.set('status_is_empty', 'true');
    delete values.status;
  }
  if (projectDateFields.some(key => values[key])) filters.set('date_timezone', projectFilterTimezone());
  try {
    for (const tag of projectTagInput(values.tags)) filters.append('tag', tag);
  } catch (error) { toast(error.message, true); return null; }
  for (const [key, value] of Object.entries(values)) {
    if (key !== 'tags' && value.trim() && !(key === 'sort' && value === 'updated')) filters.set(key, value.trim());
  }
  return filters;
}

function applyProjectAssetFilters() {
  const filters = readProjectAssetFilters();
  if (!filters) return;
  return commitProjectAssetFilters(filters);
}

function commitProjectAssetFilters(filters) {
  if (!state.projectSmartFolderId && filters.toString() === state.projectAssetFilters.toString()) return loadProjectAssets();
  if (state.projectSmartFolderId) {
    const saved = state.projectDetails.smart_folders.find(folder => folder.id === state.projectSmartFolderId);
    state.projectFolderId = saved?.filters.folder_id || null;
    state.projectSmartFolderId = null;
  }
  state.projectAssetFilters = filters;
  updateProjectFolderSelection();
  clearProjectAssetSelection();
  return loadProjectAssets(0);
}

function appliedProjectFilters() {
  // Derive chips from the applied query, never from unapplied edits in the panel.
  const filters = new URLSearchParams(state.projectAssetFilters);
  const saved = state.projectDetails.smart_folders.find(folder => folder.id === state.projectSmartFolderId);
  for (const [key, value] of Object.entries(saved?.filters || {})) {
    if (key === 'folder_id') continue;
    if (key === 'tags') value.forEach(tag => filters.append('tag', tag));
    else filters.set(key === 'query' ? 'q' : key, value);
  }
  if (saved && projectDateFields.some(key => filters.has(key))) filters.set('date_timezone', projectFilterTimezone());
  return filters;
}

function renderProjectFilters() {
  const filters = appliedProjectFilters();
  const status = filters.has('status_is_empty') ? '' : filters.get('status');
  for (const row of $$('#workflowSummary [data-project-status]')) {
    row.setAttribute('aria-pressed', String(row.dataset.projectStatus === status));
  }
  const entries = [];
  for (const [key, value] of filters) {
    if (key === 'date_timezone' || key === 'sort') continue;
    const name = key === 'status_is_empty' ? 'status' : key === 'tag' ? 'tags' : key;
    const field = $('#projectAssetSearch').elements[name];
    entries.push({key, label:filterFieldLabel(key, value, field), remove:() => {
      const next = new URLSearchParams(filters);
      if (key === 'tag') {
        next.delete(key, value);
        field.value = field.value.split(/[,，]/).filter(tag => tag.trim() !== value).join('，');
      } else {
        next.delete(key);
        if (field && field.value.trim() === (key === 'status_is_empty' ? NO_STATUS_FILTER : value)) field.value = '';
      }
      if (!projectDateFields.some(key => next.has(key))) next.delete('date_timezone');
      commitProjectAssetFilters(next);
    }});
  }
  renderFilterChips('project', entries);
}

function updateProjectFolderSelection() {
  syncProjectDateHint();
  $$('[data-project-folder]', $('#view-project')).forEach(item => item.classList.toggle(
    'active', !state.projectSmartFolderId && (item.dataset.projectFolder === '' ? null : Number(item.dataset.projectFolder)) === state.projectFolderId,
  ));
  $$('[data-project-smart]').forEach(item => item.classList.toggle('active', Number(item.dataset.projectSmart) === state.projectSmartFolderId));
}

function showProjectSmartFolder(folder) {
  state.projectSmartFolderId = folder.id;
  state.projectFolderId = null;
  state.projectAssetFilters = new URLSearchParams();
  const form = $('#projectAssetSearch');
  form.reset();
  restoreProjectCreator(folder.filters.creator_id);
  restoreProjectAssignee(folder.filters.assignee_id);
  for (const [key, value] of Object.entries(folder.filters)) {
    if (key !== 'folder_id' && form.elements[key === 'query' ? 'q' : key]) {
      const field = form.elements[key === 'query' ? 'q' : key];
      field.value = Array.isArray(value) ? value.join('，') : value;
      const group = field.closest('details');
      if (group) group.open = true;
    }
  }
  if (folder.filters.status_is_empty) form.elements.status.value = NO_STATUS_FILTER;
  updateProjectFolderSelection();
  clearProjectAssetSelection();
  return loadProjectAssets(0);
}

function currentProjectRules(query) {
  const filters = Object.fromEntries(query);
  delete filters.sort;
  delete filters.tag;
  if (query.has('q')) {
    filters.query = filters.q;
    delete filters.q;
  }
  if (query.has('tag')) filters.tags = query.getAll('tag');
  const saved = state.projectDetails.smart_folders.find(folder => folder.id === state.projectSmartFolderId);
  const folderId = state.projectFolderId || saved?.filters.folder_id;
  if (folderId) filters.folder_id = folderId;
  return filters;
}

async function saveCurrentProjectSmartFolder() {
  const query = readProjectAssetFilters();
  if (!query) return;
  const filters = currentProjectRules(query);
  if (!Object.keys(filters).length) return toast('请先填写至少一个筛选条件或选择文件夹', true);
  const projectId = state.currentProjectId;
  const name = await openDialog({title: '保存团队智能文件夹', body: '成员打开时会看到当前符合规则的素材。', label: '名称', input: true});
  if (!name?.trim() || projectId !== state.currentProjectId) return;
  try {
    const folder = await api(`/api/projects/${projectId}/smart-folders`, {method: 'POST', body: JSON.stringify({name: name.trim(), filters})});
    if (projectId !== state.currentProjectId) return;
    await loadProjectWorkspace(projectId);
    showProjectSmartFolder(folder);
    toast('团队智能文件夹已保存');
  } catch (error) { toast(error.message, true); }
}

function projectAssetQuery() {
  const params = new URLSearchParams(state.projectAssetFilters);
  if (state.projectFolderId != null) params.set('folder_id', state.projectFolderId);
  if (state.projectSmartFolderId != null) params.set('smart_folder_id', state.projectSmartFolderId);
  return params;
}

// A selected asset can change pages or stop matching after an edit (including
// edits by another member). Recheck IDs against the active filter, not page 1.
async function matchingSelectedIds(projectId, ids) {
  const query = projectAssetQuery();
  query.set('selection_only', 'true');
  const requests = [];
  for (let start = 0; start < ids.length; start += 100) {
    const chunk = new URLSearchParams(query);
    for (const id of ids.slice(start, start + 100)) chunk.append('asset_id', id);
    requests.push(api(`/api/projects/${projectId}/assets?${chunk}`));
  }
  const pages = await Promise.all(requests);
  return new Set(pages.flatMap(data => data.asset_ids));
}

async function checkProjectSelection(projectId, ids) {
  const selection = state.projectSelectedAssets;
  const matches = await matchingSelectedIds(projectId, ids);
  if (projectId !== state.currentProjectId || selection !== state.projectSelectedAssets) {
    throw new Error('当前选区已改变，请重新选择');
  }
  if (ids.some(id => !matches.has(id))) {
    for (const id of ids) if (!matches.has(id)) selection.delete(id);
    await loadProjectAssets();
    throw new Error('已移除不再符合筛选条件的素材，请核对剩余选择后再操作');
  }
}

async function loadProjectAssets(page = state.projectAssetPage) {
  if (!state.currentProjectId || !state.projectDetails) return;
  renderProjectFilters();
  const projectId = state.currentProjectId;
  const request = ++state.projectAssetRequest;
  cancelProjectSelectionRequest();
  const params = projectAssetQuery();
  params.set('limit', PROJECT_ASSET_PAGE_SIZE);
  cancelProjectBox();
  state.projectAssetLoading = true;
  renderProjectAssetControls();
  try {
    params.set('offset', page * PROJECT_ASSET_PAGE_SIZE);
    const data = await api(`/api/projects/${projectId}/assets?${params}`);
    if (request !== state.projectAssetRequest) return;
    const lastPage = Math.max(0, Math.ceil(data.total / PROJECT_ASSET_PAGE_SIZE) - 1);
    if (page > lastPage) return loadProjectAssets(lastPage);
    const selection = state.projectSelectedAssets;
    const offPage = [...selection].filter(id => !data.items.some(asset => asset.id === id));
    if (offPage.length) {
      const matches = await matchingSelectedIds(projectId, offPage);
      if (request !== state.projectAssetRequest) return;
      if (selection === state.projectSelectedAssets) {
        for (const id of offPage) if (!matches.has(id)) selection.delete(id);
      }
    }
    state.projectAssets = data.items;
    state.projectAssetTotal = data.total;
    state.projectAssetPage = page;
    renderProjectAssets();
  } catch (error) {
    if (request !== state.projectAssetRequest) return;
    state.projectAssets = [];
    state.projectAssetTotal = 0;
    state.projectAssetPage = 0;
    renderProjectAssets();
    $('#projectAssets').innerHTML = '<div class="empty-state"><b>素材加载失败</b><p>请重试搜索或重新应用当前筛选。</p></div>';
    toast(error.message, true);
  } finally {
    if (request === state.projectAssetRequest) {
      state.projectAssetLoading = false;
      renderProjectAssetControls();
    }
  }
}

const pendingCardFields = new Map();

function cardWorkflowFields(item) {
  const fields = [
    {key:'rating', label:'评分', choices:[0, 1, 2, 3, 4, 5].map(score => ({
      key:score, name:score ? '★ ' + score : '未评级',
    }))},
    {key:'status', label:'状态', choices:[{key:'', name:'无状态'}, ...state.projectDetails.statuses]},
  ];
  const editable = canEditProjectAssets();
  const wrapper = editable ? 'label' : 'div';
  return '<div class="card-workflow">' + fields.map(({key, label, choices}) => {
    const pending = pendingCardFields.get(item.id + ':' + key);
    const value = pending ?? item[key];
    const name = choices.find(choice => choice.key === value)?.name ?? value;
    const color = key === 'status' ? assetStatusColor(value) : '';
    const control = editable
      ? `<select data-card-field="${key}" aria-label="${esc(item.title)} · ${label}" ${pending !== undefined ? 'disabled aria-busy="true"' : ''}>
           ${choices.map(choice => `<option value="${esc(choice.key)}"${choice.key === value ? ' selected' : ''}>${esc(choice.name)}</option>`).join('')}
         </select>`
      : `<span class="card-field-value">${esc(name)}</span>`;
    return `<${wrapper} class="card-field" ${color ? `style="--status-color:${esc(color)}"` : ''}>
              <span class="card-field-label">${label}</span>${control}</${wrapper}>`;
  }).join('') + '</div>';
}

async function saveCardField(control) {
  const projectId = state.currentProjectId;
  const assetId = Number(control.closest('[data-asset]').dataset.asset);
  const field = control.dataset.cardField;
  const key = assetId + ':' + field;
  if (pendingCardFields.has(key) || !canEditProjectAssets()) return;
  const value = field === 'rating' ? Number(control.value) : control.value;
  const item = state.projectAssets.find(row => row.id === assetId);
  if (!item) return;
  const hadFocus = document.activeElement === control;
  pendingCardFields.set(key, value);
  control.disabled = true;
  control.setAttribute('aria-busy', 'true');
  try {
    await api(`/api/projects/${projectId}/assets/batch`, {
      method:'PATCH', body:JSON.stringify({asset_ids:[assetId], [field]:value}),
    });
    item[field] = value;
  } catch (error) {
    if (projectId === state.currentProjectId) toast(error.message, true);
  } finally {
    pendingCardFields.delete(key);
    if (projectId === state.currentProjectId) {
      control.value = item[field];
      control.disabled = false;
      control.removeAttribute('aria-busy');
      await loadProjectWorkspace(projectId);
      // A refresh can remove the edited card when its rating or status no longer matches a filter.
      if (hadFocus && document.activeElement === document.body && !$('.modal.open') &&
          projectId === state.currentProjectId && $('#view-project').classList.contains('active')) {
        const replacement = $(`#projectAssets [data-asset="${assetId}"] [data-card-field="${field}"]`);
        (replacement || $('#toggleProjectAssetFilters')).focus({preventScroll:true});
      }
    }
  }
}

function projectCardDescription(item) {
  const description = [item.caption, item.file_name].find(value => value && value.trim() !== item.title);
  return description ? `<p>${esc(description)}</p>` : '';
}

function renderProjectAssets() {
  const items = state.projectAssets;
  const folder = state.projectDetails?.folders?.find(item => item.id === Number(state.projectFolderId));
  const smart = state.projectDetails?.smart_folders?.find(item => item.id === state.projectSmartFolderId);
  projectFolderTitle(folder, smart);
  const total = state.projectAssetTotal;
  const start = state.projectAssetPage * PROJECT_ASSET_PAGE_SIZE + 1;
  $('#assetBoardMeta').textContent = items.length && total > PROJECT_ASSET_PAGE_SIZE
    ? `第 ${fmtCount(start)}–${fmtCount(start + items.length - 1)} 项，共 ${fmtCount(total)} 项`
    : `${fmtCount(total)} 个素材`;
  const grid = $('#projectAssets');
  grid.classList.toggle('list', state.assetLayout === 'list');
  grid.classList.toggle('project-grid-selectable', canEditProjectAssets());
  grid.innerHTML = items.length
    ? items.map(item => `<article class="asset-card" data-asset="${item.id}">
        <div class="asset-card-preview">${assetCardPreview(item)}<span class="asset-kind">${esc(fileKindLabel(item.kind))}</span><span class="asset-version">V${fmtCount(item.version_number)}</span>${item.duration ? `<span class="asset-duration">${fmtDuration(item.duration)}</span>` : ''}
        ${canEditProjectAssets() ? `<label class="project-asset-check"><input type="checkbox" data-project-asset-check="${item.id}" aria-label="选择 ${esc(item.title)}"></label>` : ''}
        ${canEditProjectAssets() ? '<button type="button" class="asset-drag-handle" draggable="true" aria-label="拖到项目文件夹" title="拖到项目文件夹">⠿</button>' : ''}
        </div>
        <div class="asset-card-body"><h3>${esc(item.title)}</h3>${projectCardDescription(item)}${cardWorkflowFields(item)}
        ${item.assignee_name ? `<span class="asset-assignee">负责人 · ${esc(item.assignee_name)}</span>` : ''}
        ${item.open_comment_count ? `<span class="card-open-comments">${fmtCount(item.open_comment_count)} 条待处理</span>` : ''}
        ${canEditProjectAssets() && /\.eaglepack$/i.test(item.file_name || '') ? `<button class="secondary" type="button" data-parse-eagle="${item.version_id}">解析 Eagle 素材包</button>` : ''}
        ${item.tags?.length ? `<div class="project-asset-tags" title="${esc(item.tags.join('、'))}">${item.tags.slice(0, 3).map(tag => `<span>${esc(tag)}</span>`).join('')}${item.tags.length > 3 ? `<span>+${item.tags.length - 3}</span>` : ''}</div>` : ''}</div>
      </article>`).join('')
    : '<div class="empty-state"><b>没有符合条件的素材</b><p>调整筛选条件，或从浏览页添加素材。</p></div>';
  renderProjectAssetControls();
  loadResultThumbnails(grid);
}

let projectBatchCollapsed = false;
let projectSelectionAnchor = null;
function renderProjectAssetControls() {
  const loading = state.projectAssetLoading || Boolean(state.projectSelectionRequest);
  const grid = $('#projectAssets');
  grid.inert = loading;
  grid.setAttribute('aria-busy', String(loading));
  const pageCount = Math.ceil(state.projectAssetTotal / PROJECT_ASSET_PAGE_SIZE);
  for (const pager of $$('[data-project-pagination]')) {
    pager.hidden = pageCount <= 1;
    $('[data-project-page-label]', pager).textContent = `${state.projectAssetPage + 1} / ${pageCount}`;
    $('[data-project-page="-1"]', pager).disabled = loading || state.projectAssetPage === 0;
    $('[data-project-page="1"]', pager).disabled = loading || state.projectAssetPage + 1 >= pageCount;
  }
  const selected = state.projectSelectedAssets;
  const visibleCount = state.projectAssets.filter(asset => selected.has(asset.id)).length;
  const editable = canEditProjectAssets();
  $('#projectSelection').hidden = !editable || (!state.projectAssets.length && !selected.size);
  const offPage = selected.size - visibleCount;
  $('#projectSelectionCount').textContent = selected.size ? `已选 ${fmtCount(selected.size)} 项` +
    (offPage ? `（其他页 ${fmtCount(offPage)} 项）` : '') :
    matchMedia('(pointer: coarse)').matches ? '勾选可批量编辑' : '拖动框选 · Shift 连选';
  $('#clearProjectSelection').hidden = !selected.size && !state.projectSelectionRequest;
  $('#clearProjectSelection').disabled = state.projectBatchBusy;
  $('#batchProxyOpen').hidden = !editable || !selected.size;
  $('#batchProxyOpen').disabled = loading || state.projectBatchBusy;
  $('#shareProjectSelection').hidden = !selected.size || !['owner', 'manager'].includes(state.projectDetails?.access_role);
  $('#shareProjectSelection').disabled = loading || state.projectBatchBusy;
  const selectPage = $('#selectProjectPage');
  selectPage.checked = visibleCount > 0 && visibleCount === state.projectAssets.length;
  selectPage.indeterminate = visibleCount > 0 && !selectPage.checked;
  const disabled = loading || state.projectBatchBusy;
  const all = $('#selectProjectMatches');
  const oversized = state.projectAssetTotal > PROJECT_ASSET_SELECTION_LIMIT;
  all.hidden = state.projectAssetTotal <= PROJECT_ASSET_PAGE_SIZE ||
    (selected.size === state.projectAssetTotal && selectPage.checked);
  all.disabled = disabled || oversized;
  all.textContent = state.projectSelectionRequest ? '正在选择…' : oversized
    ? '超过 500 项，请缩小范围' : `跨页全选 ${fmtCount(state.projectAssetTotal)} 项`;
  selectPage.disabled = disabled || !state.projectAssets.length;
  markProjectAssetSelection(selected, disabled);
  const form = $('#projectBatchForm');
  $('button[type=submit]', form).textContent = `应用到 ${fmtCount(selected.size)} 项`;
  if (!selected.size) {
    projectBatchCollapsed = false;
    form.reset();
  }
  const toggle = $('#toggleProjectBatch');
  toggle.hidden = !editable || !selected.size;
  form.hidden = toggle.hidden || projectBatchCollapsed;
  updateProjectBatchButton();
  toggle.setAttribute('aria-expanded', String(!form.hidden));
  for (const control of form.elements) control.disabled = disabled;
}

function markProjectAssetSelection(selected, disabled) {
  for (const checkbox of $$('#projectAssets [data-project-asset-check]')) {
    checkbox.checked = selected.has(Number(checkbox.dataset.projectAssetCheck));
    checkbox.disabled = disabled;
    checkbox.closest('.asset-card').classList.toggle('asset-selected', checkbox.checked);
  }
}

function cancelProjectSelectionRequest() {
  state.projectSelectionRequest?.abort();
  state.projectSelectionRequest = null;
}

function clearProjectAssetSelection() {
  cancelProjectSelectionRequest();
  cancelProjectBox(false);
  projectSelectionAnchor = null;
  state.projectSelectedAssets = new Set();
  renderProjectAssetControls();
}

async function selectProjectMatches() {
  if (!canEditProjectAssets() || state.projectBatchBusy || state.projectAssetLoading ||
      state.projectSelectionRequest || state.projectAssetTotal > PROJECT_ASSET_SELECTION_LIMIT) return;
  const projectId = state.currentProjectId;
  const query = projectAssetQuery();
  query.set('selection_only', 'true');
  const request = state.projectSelectionRequest = new AbortController();
  renderProjectAssetControls();
  try {
    const data = await api(`/api/projects/${projectId}/assets?${query}`, {signal:request.signal});
    if (state.projectSelectionRequest !== request || projectId !== state.currentProjectId || !canEditProjectAssets() ||
        !$('#view-project').classList.contains('active')) return;
    const ids = data.asset_ids;
    const start = state.projectAssetPage * PROJECT_ASSET_PAGE_SIZE;
    if (!ids || ids.length !== state.projectAssetTotal || data.total !== ids.length ||
        state.projectAssets.some((asset, i) => ids[start + i] !== asset.id)) {
      throw new Error('结果已变化，请刷新后重新选择');
    }
    projectSelectionAnchor = null;
    state.projectSelectedAssets = new Set(ids);
  } catch (error) {
    if (state.projectSelectionRequest === request) toast(error.message, true);
  } finally {
    if (state.projectSelectionRequest === request) {
      state.projectSelectionRequest = null;
      renderProjectAssetControls();
    }
  }
}

function selectProjectAssetIds(ids, selected) {
  const selection = state.projectSelectedAssets;
  if (selected) {
    const count = ids.filter(id => !selection.has(id)).length;
    if (selection.size + count > PROJECT_ASSET_SELECTION_LIMIT) {
      toast('一次最多选择 500 项素材', true);
      return renderProjectAssetControls();
    }
    ids.forEach(id => selection.add(id));
  } else {
    ids.forEach(id => selection.delete(id));
  }
  renderProjectAssetControls();
}

let projectBox = null;
let suppressProjectAssetClick = false;

function cancelProjectBox(restore = true) {
  if (!projectBox) return;
  cancelAnimationFrame(projectBox.frame);
  const { base, active } = projectBox;
  projectBox = null;
  $('#projectSelectionBox').hidden = true;
  if (active && restore) {
    state.projectSelectedAssets = base;
    renderProjectAssetControls();
  }
}

function startProjectBox(event) {
  if (event.pointerType !== 'mouse' || event.button !== 0 || !canEditProjectAssets() ||
      state.projectAssetLoading || state.projectBatchBusy || state.projectSelectionRequest || !state.projectAssets.length ||
      event.target.closest('button, a, input, label, select')) return;
  projectBox = {
    pointerId: event.pointerId,
    x: event.clientX,
    y: event.clientY,
    scrollY: window.scrollY,
    base: new Set(state.projectSelectedAssets),
    active: false,
    limited: false,
  };
}

function moveProjectBox(event) {
  const drag = projectBox;
  if (!drag || drag.pointerId !== event.pointerId) return;
  if (!drag.active && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 6) return;
  const grid = $('#projectAssets');
  if (!drag.active) {
    grid.setPointerCapture(event.pointerId);
    drag.active = true;
  }
  event.preventDefault();
  drag.endX = event.clientX;
  drag.endY = event.clientY;
  cancelAnimationFrame(drag.frame);
  paintProjectBox(drag);
}

function paintProjectBox(drag) {
  if (projectBox !== drag) return;
  const grid = $('#projectAssets');
  const originY = drag.y + drag.scrollY - window.scrollY;
  const left = Math.min(drag.x, drag.endX);
  const top = Math.min(originY, drag.endY);
  const right = Math.max(drag.x, drag.endX);
  const bottom = Math.max(originY, drag.endY);
  const box = $('#projectSelectionBox');
  const visibleTop = Math.max(top, 0);
  Object.assign(box.style, { left: `${left}px`, top: `${visibleTop}px`, width: `${right - left}px`,
    height: `${Math.max(0, Math.min(bottom, innerHeight) - visibleTop)}px` });
  box.hidden = false;
  const selected = new Set(drag.base);
  drag.limited = false;
  for (const card of $$('.asset-card', grid)) {
    const rect = card.getBoundingClientRect();
    const id = Number(card.dataset.asset);
    if (selected.has(id) || rect.left >= right || rect.right <= left || rect.top >= bottom || rect.bottom <= top) continue;
    if (selected.size < PROJECT_ASSET_SELECTION_LIMIT) selected.add(id);
    else drag.limited = true;
  }
  state.projectSelectedAssets = selected;
  // Keep the toolbar height fixed until pointerup so cards do not move under the cursor.
  markProjectAssetSelection(selected, false);
  const bounds = grid.getBoundingClientRect();
  const step = drag.endY > innerHeight - 48 && bounds.bottom > innerHeight - 32 ? 16
    : drag.endY < 96 && bounds.top < 80 ? -16 : 0;
  if (step) drag.frame = requestAnimationFrame(() => {
    const before = window.scrollY;
    window.scrollBy({top: step, behavior: 'instant'});
    if (window.scrollY !== before) paintProjectBox(drag);
  });
}

function finishProjectBox(event) {
  if (event.pointerId !== projectBox?.pointerId) return;
  if (projectBox.active) {
    projectSelectionAnchor = null;
    if (projectBox.limited) toast('一次最多选择 500 项素材', true);
    suppressProjectAssetClick = true;
    setTimeout(() => { suppressProjectAssetClick = false; }, 0);
  }
  cancelProjectBox(false);
  renderProjectAssetControls();
}

function renderProjectReviewTasks(items) {
  $('#projectReviewTasks').innerHTML = items.length
    ? items.slice(0, 12).map(item => `<button type="button" class="review-task" data-review-asset="${item.asset_id}" data-review-time="${item.time_start ?? ''}" data-review-comment-id="${item.id}" data-review-version="${item.version_id || ''}"><b>${esc(item.asset_title)}</b><span>${esc(item.body)}</span><small>${item.time_start != null ? fmtDuration(item.time_start) : '整条素材'} · ${esc(item.author)}</small></button>`).join('')
    : '<div class="empty-state compact"><b>没有待处理意见</b></div>';
}

async function loadCurrentProjectReviewTasks(projectId = state.currentAsset?.project_id || state.currentProjectId) {
  if (!projectId) return;
  try {
    const data = await api(`/api/projects/${projectId}/review-tasks`);
    if (Number(state.currentProjectId) === Number(projectId) && $('#view-project').classList.contains('active')) {
      renderProjectReviewTasks(data.items);
    }
    if ($('#view-reviews').classList.contains('active')) await loadAllReviewTasks();
  } catch (error) { toast(error.message, true); }
}

async function loadAllReviewTasks() {
  try {
    const projects = state.projects.length ? state.projects : await loadProjects(true);
    const groups = await Promise.all(projects.map(async project => ({
      project,
      tasks: (await api(`/api/projects/${project.id}/review-tasks`)).items,
    })));
    const tasks = groups.flatMap(group => group.tasks.map(item => ({ ...item, project: group.project })));
    $('#reviewDashboard').innerHTML = [
      statsCard('待处理意见', fmtCount(tasks.length), `${fmtCount(groups.filter(group => group.tasks.length).length)} 个项目涉及`, 'activity'),
      statsCard('时间点意见', fmtCount(tasks.filter(item => item.time_start != null).length), '可直接跳转到画面', 'timeline'),
      statsCard('文字意见', fmtCount(tasks.filter(item => item.time_start == null).length), '整条素材层级', 'document'),
      statsCard('已清空项目', fmtCount(groups.filter(group => !group.tasks.length).length), '当前没有未解决意见', 'check'),
    ].join('');
    $('#reviewCount').textContent = tasks.length;
    $('#reviewInbox').innerHTML = tasks.length
      ? tasks.map(item => `<article class="review-inbox-row"><span>${icon('activity')}</span><div><b>${esc(item.asset_title)}</b><small>${esc(item.project.name)} · ${esc(item.author)} · ${esc(item.body)}</small></div><button class="secondary" data-review-asset="${item.asset_id}" data-review-time="${item.time_start ?? ''}" data-review-comment-id="${item.id}" data-review-version="${item.version_id || ''}">${item.time_start != null ? fmtDuration(item.time_start) : '打开审阅'}</button></article>`).join('')
      : '<div class="empty-state"><b>审阅队列已经清空</b><p>新的项目意见会自动汇总到这里。</p></div>';
  } catch (error) { toast(error.message, true); }
}

function deliveryScopeLabel(link) {
  if (link.asset_id) return link.asset_title || '单个素材';
  switch (link.scope) {
    case 'project': return '整个项目';
    case 'selection': return `已选 ${fmtCount(link.selected_asset_count)} 项素材`;
    case 'folder': return link.folder_name ? `文件夹 · ${link.folder_name}` : '原文件夹已删除';
    case 'smart': return link.smart_folder_name ? `智能文件夹 · ${link.smart_folder_name}` : '原智能文件夹已删除';
    case 'folders': {
      const folders = `${fmtCount(link.folder_count)} 个文件夹`;
      return link.selected_asset_count ? `${folders}及 ${fmtCount(link.selected_asset_count)} 项单独素材` : folders;
    }
    default: return '项目分享';
  }
}

let sharePopupSession = 0;
let stopCreatedExpiry;
const deliverySessions = new WeakMap();

function stopDeliveryProgress(panel) {
  clearTimeout(deliverySessions.get(panel)?.timer);
  deliverySessions.delete(panel);
}

function showWatermarkProgress(panel, shareId) {
  stopDeliveryProgress(panel);
  const session = {};
  deliverySessions.set(panel, session);
  const current = () => deliverySessions.get(panel) === session;
  const path = `/api/shares/${shareId}/watermarks`;
  panel.hidden = false;
  panel.innerHTML = `<div role="status">正在读取水印进度…</div>
    <progress aria-label="已生成水印的版本"></progress><div class="watermark-details"></div>
    <div class="watermark-tools"><button type="button" class="secondary" data-retry-watermarks hidden>重试</button>
    <button type="button" class="secondary" data-reload-watermarks disabled>刷新进度</button></div>`;
  const status = $('[role=status]', panel);
  const bar = $('progress', panel);
  const details = $('.watermark-details', panel);
  const retry = $('[data-retry-watermarks]', panel);
  const refresh = $('[data-reload-watermarks]', panel);
  function allowCopy(enabled) {
    if (panel.id === 'settingsWatermarkProgress') {
      $('#deliveryVerify').hidden = !enabled;
      if (!enabled) resetVerifiedLink();
      return;
    }
    if (panel.id !== 'shareWatermarkProgress') return;
    $('#copyShareLink').disabled = !enabled;
    $('#shareCreated [data-copy-note]').disabled = !enabled;
    if (!enabled) resetShareNote($('#shareCreated'));
    $('#shareCreated [data-preview]').hidden = !enabled;
    $('#shareQr').hidden = !enabled || $('#shareQr').dataset.available !== 'yes';
  }
  async function update(regenerate = false) {
    if (!current() || session.busy) return;
    clearTimeout(session.timer);
    session.busy = retry.disabled = refresh.disabled = true;
    try {
      if (regenerate) {
        allowCopy(false);
        status.textContent = '正在安排生成水印…';
        await api(path, { method: 'POST' });
        if (!current()) return;
      }
      const report = await api(path);
      if (!current()) return;
      const { total, ready, pending, failed, unavailable, active, failures } = report;
      const complete = total > 0 && ready === total;
      const title = !total ? '暂无可交付的版本' : complete ? '文件水印已就绪'
        : active ? '正在生成文件水印' : '部分版本尚未就绪';
      status.textContent = `${title} · ${fmtCount(ready)} / ${fmtCount(total)}`;
      bar.hidden = !total;
      bar.max = total || 1;
      bar.value = ready;
      const counts = [[pending, '待处理'], [failed, '失败'], [unavailable, '暂不可用']]
        .filter(([count]) => count).map(([count, label]) => `${label} ${fmtCount(count)}`).join(' · ');
      details.innerHTML = counts ? `<p>${counts}。访客只能查看已就绪的水印副本。</p>` : '';
      if (failures.length) {
        details.innerHTML += `<ul>${failures.map(row =>
          `<li><strong>${esc(row.title)} · V${Number(row.version_number)}</strong>　${esc(row.reason)}</li>`
        ).join('')}</ul>${failed + unavailable > failures.length ? '<p>仅列出前 10 项</p>' : ''}`;
      }
      allowCopy(complete || (!active && !pending && ready > 0));
      if (complete && (session.waiting || regenerate)) {
        const box = panel.id === 'settingsWatermarkProgress' ? $('#settingsPreflight') :
          panel.id === 'shareWatermarkProgress' ? $('#createdPreflight') : null;
        box?.refreshChecks?.();
      }
      session.waiting = !complete;
      retry.hidden = active || !(failed || pending);
      retry.textContent = failed ? '重试未完成的水印' : '补齐水印';
      if (active && !complete) session.timer = setTimeout(() => update(), total > 200 ? 5000 : 1800);
    } catch (error) {
      if (!current()) return;
      allowCopy(false);
      status.textContent = error.message;
      details.replaceChildren();
      bar.hidden = retry.hidden = true;
    } finally {
      session.busy = retry.disabled = refresh.disabled = false;
    }
  }
  retry.onclick = () => update(true);
  refresh.onclick = () => update();
  return update();
}

// Recheck visible rows even after reload or a folder move, without polling
// every historical share. The open settings panel takes over from its row.
const cloudRows = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
  for (const {target, isIntersecting} of entries) {
    if (!target.isConnected) continue;
    const id = target.dataset.editShareCloud;
    const editing = $('#shareCloudModal').classList.contains('open') && $('#shareCloudForm').dataset.share === id;
    if (!isIntersecting || editing) stopDeliveryProgress(target);
    else observeCloudProgress(id);
  }
}) : {
  observe: button => observeCloudProgress(button.dataset.editShareCloud),
  unobserve() {},
  disconnect() {},
};
let cloudEditorSession = 0;
let deliveriesRequest = 0;
let deliveryExpiryTimer;

function cloudSettingsButton(item) {
  if (!item.cloud_configured) return '';
  const label = item.cloud_quality ? `${item.cloud_quality} 云缓存 · 查询中` : '配置云缓存';
  return `<button class="secondary" data-edit-share-cloud="${item.id}" data-cloud-quality="${esc(item.cloud_quality)}"
    data-watermark-resolution="${esc(item.watermark_resolution || '')}">${esc(label)}</button>`;
}

function observeCloudProgress(shareId, panel = null) {
  const id = String(shareId);
  const row = () => $(`[data-edit-share-cloud="${id}"]`, $('#deliveryList'));
  const target = panel || row();
  if (!target) return;
  stopDeliveryProgress(target);
  const session = {};
  deliverySessions.set(target, session);
  const current = () => deliverySessions.get(target) === session && target.isConnected &&
    (panel || $('#view-deliveries').classList.contains('active'));
  const path = `/api/shares/${id}/cloud-cache`;
  if (panel) {
    panel.hidden = false;
    panel.innerHTML = `<div role="status">正在读取云缓存进度…</div>
      <progress aria-label="云缓存进度" max="1"></progress><div class="watermark-details"></div>
      <div class="cloud-video-list"></div>
      <div class="watermark-tools"><button type="button" class="secondary" data-retry-cloud hidden>补齐云缓存</button>
      <button type="button" class="secondary" data-verify-cloud hidden>核对云端</button>
      <button type="button" class="secondary" data-reload-cloud disabled>刷新进度</button></div>`;
  }
  const status = panel && $('[role=status]', panel);
  const details = panel && $('.watermark-details', panel);
  const bar = panel && $('progress', panel);
  const retry = panel && $('[data-retry-cloud]', panel);
  const refresh = panel && $('[data-reload-cloud]', panel);
  const check = panel && $('[data-verify-cloud]', panel);
  const videos = panel && $('.cloud-video-list', panel);
  async function update(restart = false, versionId = null) {
    if (!current() || session.busy) return;
    session.busy = true;
    clearTimeout(session.timer);
    if (panel) {
      check.disabled = retry.disabled = refresh.disabled = true;
      $$('button', videos).forEach(el => { el.disabled = true; });
    }
    try {
      if (restart) {
        status.textContent = versionId ? '正在安排单条视频重传…' : '正在安排云缓存任务…';
        await api(versionId ? path + '/versions/' + versionId : path, {method: 'POST'});
        session.verify = Boolean(versionId);
        if (!current()) return;
      }
      const verify = session.verify && !session.active;
      const query = panel ? '?details=true' + (verify ? '&verify=true' : '') : '';
      const {quality, total, ready, active, status: state, progress, videos: items = []} = await api(path + query);
      if (!current()) return;
      session.active = active;
      if (session.verify && !active && !verify) {
        session.timer = setTimeout(() => update(), 0);
        return;
      }
      if (!active) session.verify = false;
      const complete = total > 0 && ready === total;
      if (complete && session.waiting && panel?.id === 'shareCloudProgress') $('#createdPreflight').refreshChecks?.();
      session.waiting = !complete;
      const preparing = state === 'queued' ? '等待处理' : '准备中';
      const button = row();
      if (button) {
        button.dataset.cloudQuality = quality;
        const count = !total ? '暂无视频' : complete ? `${ready} 个就绪` : `${ready} / ${total} 就绪`;
        button.textContent = `${quality} 云缓存 · ${active ? preparing : count}`;
      }
      if (panel) {
        const title = active ? `云缓存${preparing}` : !total ? '暂无可缓存的视频' : verify && !complete ? '部分视频未通过核对'
          : state === 'failed' && !verify ? '云缓存未完成' : complete ? '云缓存已就绪'
          : state === 'cancelled' ? '云缓存任务已取消' : state === 'failed' ? '云缓存未完成' : '部分视频尚未缓存';
        status.textContent = `${title} · ${quality} · ${ready} / ${total}`;
        bar.hidden = !total;
        bar.value = progress;
        details.textContent = active ? '客户可以先从 NAS 播放可用的视频。' : !total ? '请检查分享范围和交付版本。'
          : verify ? '已核对云端文件是否存在及大小。缺失或大小异常时，可单独重传。'
          : state === 'failed' ? '上次任务失败。请检查原片、可用空间和对象存储设置后重试。'
          : complete ? '根据本地记录显示。若播放异常，可核对云端文件或单独重传。' : '可补齐缺少的代理，或单独重传某个视频。';
        retry.hidden = active || !items.some(item => item.state === 'absent');
        retry.textContent = state === 'failed' || state === 'cancelled' ? '重试云缓存' : '补齐云缓存';
        check.hidden = active || !items.some(item => item.state !== 'absent');
        const labels = {absent:'尚未缓存', registered:'已登记', verified:'大小一致', missing:'云端缺失',
          mismatch:'大小异常', unknown:'无法核对，请检查存储权限或网络'};
        const scroll = videos.scrollTop;
        videos.innerHTML = items.map(item => `<div class="cloud-video-row" data-cloud-video="${Number(item.version_id)}"
          ${['missing','mismatch','unknown'].includes(item.state) ? 'data-issue' : ''}>
          <div><b>${esc(item.title)}</b><small>V${Number(item.version_number)} · ${esc(labels[item.state])}</small></div>
          <div class="cloud-video-actions">
          ${active || !['registered','verified','unknown'].includes(item.state) ? '' : `<button type="button" class="secondary" data-compare-cloud="${Number(item.version_id)}">比对内容</button>`}
          <button type="button" class="secondary" data-repair-cloud-version="${Number(item.version_id)}"
            ${active ? 'disabled' : ''}>${item.state === 'absent' ? '上传' : '重传'}</button></div></div>`).join('');
        videos.scrollTop = scroll;
      }
      if (active) session.timer = setTimeout(() => update(), 2000);
    } catch (error) {
      if (!current()) return;
      if (panel) {
        status.textContent = error.message;
        details.textContent = '';
        videos.replaceChildren();
        bar.hidden = retry.hidden = check.hidden = true;
      } else target.textContent = '云缓存 · 点击查看进度';
    } finally {
      session.busy = false;
      if (panel) check.disabled = retry.disabled = refresh.disabled = false;
    }
  }
  if (panel) {
    check.onclick = () => {
      session.verify = true;
      status.textContent = '正在核对云端文件…';
      update();
    };
    videos.onclick = async event => {
      const compare = event.target.closest('[data-compare-cloud]');
      if (compare && !session.busy) {
        const video = compare.closest('.cloud-video-row');
        if (!await confirmDialog({title:'比对视频内容',body:'NAS 将完整读取这条云端代理并与本地副本逐字节比对，可能产生云存储下载费用。',confirmText:'开始比对'})) return;
        if (!current() || !video.isConnected || session.busy) return;
        session.busy = true;
        const buttons = [refresh,check,retry,...$$('button', videos)].filter(el=>!el.disabled);
        buttons.forEach(el=>{el.disabled=true;});
        const note = $('small', video);
        const label = note.textContent.split(' · ')[0]+' · ';
        note.textContent = label+'比对中…';
        try {
          const data = await api(path+'/versions/'+compare.dataset.compareCloud+'/verify',{method:'POST'});
          if (!current()) return;
          const ok = data.result === 'identical';
          video.toggleAttribute('data-issue', !ok);
          note.textContent = label+(ok ? '内容一致' : '内容不一致，请重传');
          if (!ok) status.textContent = '云缓存内容不一致，请重传异常视频';
        } catch (error) {
          if (current()) note.textContent = label+error.message;
        } finally {
          session.busy = false;
          buttons.forEach(el=>{el.disabled=false;});
        }
        return;
      }
      const button = event.target.closest('[data-repair-cloud-version]');
      if (button && !button.disabled) update(true, button.dataset.repairCloudVersion);
    };
    retry.onclick = () => update(true);
    refresh.onclick = () => { session.verify = false; update(); };
  }
  return update();
}

function deliveryDeadline(item, sentAt = performance.now()) {
  if (item.expired) return 0;
  if (!item.expires_at) return Infinity;
  // A delayed response must not restart the clock. The first estimate includes
  // time spent preparing previews on the server, the second excludes it.
  const remaining = item.expires_in_ms ?? (Date.parse(item.expires_at) - Date.now());
  const atStart = item.authorized_expires_in_ms ?? remaining;
  if (![remaining, atStart].every(ms => Number.isFinite(ms) && ms > 0)) return 0;
  return Math.min(sentAt + atStart, performance.now() + remaining);
}

function stopPreflight(box) {
  box.runId = null;
  box.refreshChecks = null;
  box.hidden = true;
  box.replaceChildren();
}
async function preflight(box, id, address) {
  const key = box.runId = Symbol();
  const again = document.createElement('button');
  again.type = 'button';
  again.className = 'secondary';
  again.textContent = '重新检查';
  again.onclick = box.refreshChecks = () => preflight(box, id, address);
  delete box.dataset.level;
  const summary = document.createElement('strong');
  summary.textContent = '正在检查交付版本…';
  box.hidden = false;
  box.replaceChildren(summary, again);
  let offset = 0, total = 0, ready = 0, revision = '', blocked = false, issueCount = 0;
  const problems = [];
  try {
    let page;
    do {
      page = await api('/api/shares/' + id + '/preflight?' + new URLSearchParams({offset, revision}));
      if (box.runId !== key) return;
      revision = page.revision;
      const note = box.closest('.share-created')?.shareNote;
      if (note?.id === id) note.revision ??= revision;
      total += page.checked;
      ready += page.ready;
      issueCount += page.issues.length;
      blocked ||= page.issues.some(issue => issue.level === 'block');
      problems.push(...page.issues.slice(0, Math.max(0, 30-problems.length)));
      offset = page.next_offset;
      summary.textContent = '已检查 ' + total + ' 个版本…';
    } while (offset != null);
    const target = window.NASAccessAddress.describe(address);
    let reach = target.hint;
    if (target.origin === location.origin && target.kind === 'custom' && target.origin.startsWith('https:')) {
      try {
        const response = await fetch('/api/health', {credentials:'omit',cache:'no-store',redirect:'error'});
        reach = response.ok && (await response.json()).ok ? '当前网络可连接，仍需异地验证。' : '站点未通过匿名访问检查。';
      } catch { reach = '当前网络无法访问站点。'; }
    }
    if (box.runId !== key) return;
    summary.textContent = (blocked ? '暂缓交付' : issueCount ? '交付前请确认' : '素材检查通过') +
      ' · ' + ready + ' / ' + total + ' 个版本就绪';
    box.dataset.level = blocked ? 'block' : issueCount ? 'warn' : 'ok';
    const info = document.createElement('p');
    info.textContent = [page.protected ? '文件水印' : '无文件水印', page.can_comment ? '可评论' : '禁止评论',
      page.can_download ? '可下载' : '禁止下载'].join(' · ');
    box.append(info);
    if (issueCount) {
      const details = document.createElement('details'), label = document.createElement('summary');
      label.textContent = '查看 ' + issueCount + ' 条提醒' + (issueCount>30 ? '（前 30 条）' : '');
      details.append(label);
      for (const issue of problems) {
        const line = document.createElement('p');
        line.textContent = (issue.level==='block'?'需处理 · ':'') + issue.text;
        details.append(line);
      }
      box.append(details);
    }
    const hint = document.createElement('p');
    hint.textContent = reach + ' ';
    if (target.valid) {
      const test = document.createElement('a');
      test.href = target.checkUrl;
      test.rel = 'noopener noreferrer';
      test.target = '_blank';
      test.textContent = '打开访问检查页 ↗';
      hint.append(test);
    }
    box.append(hint);
    if (page.active && target.valid && target.kind !== 'loopback') {
      const check = document.createElement('button');
      check.type = 'button';
      check.className = 'secondary';
      check.textContent = '用手机验证访问地址';
      check.onclick = async () => {
        check.disabled = true;
        const panel = document.createElement('div');
        check.nextElementSibling?.remove();
        box.append(panel);
        try {
          const path = '/api/shares/' + id + '/probe';
          const probe = await api(path, {method:'POST', body:JSON.stringify({origin:target.origin})});
          if (box.runId !== key) return;
          const image = document.createElement('img'), link = document.createElement('a');
          image.src = probe.qr;
          image.width = 170;
          image.alt = '访问测试二维码';
          link.textContent = '复制此检查地址或用手机扫码。异地测试请关闭 Wi-Fi，3 分钟内有效。';
          link.href = probe.url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          panel.append(image, document.createElement('br'), link);
          for (let i = 0; i < 90; i++) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            if (box.runId !== key) return;
            const status = await api(path + '/' + probe.id);
            if (status.confirmed) {
              panel.textContent = '检查页面已连通本服务。结果仅适用于刚才测试的网络。';
              return;
            }
          }
          panel.textContent = '未收到检查回执，请核对域名、证书和网络。';
        } catch { panel.textContent = '检查未完成或已失效，请重新验证。'; }
        finally { check.disabled = false; }
      };
      box.append(check);
    }
  } catch(error) {
    if (box.runId === key) summary.textContent = '检查未完成 · ' + error.message;
  }
}

function resetShareNote(box) {
  const text = $('[data-share-note]', box);
  text.hidden = true;
  text.value = '';
  if (box.shareNote) box.shareNote.request = null;
}

function clearShareResult(box) {
  resetShareNote(box);
  delete box.shareNote;
  if (box.id === 'shareCreated') stopPreflight($('#createdPreflight'));
  box.hidden = true;
  $('input', box).value = '';
  $('img', box).removeAttribute('src');
  $$('a', box).forEach(link => link.removeAttribute('href'));
}

function watchShareExpiry(deadline, expire) {
  if (deadline === Infinity) return;
  let timer;
  function stop() {
    clearTimeout(timer);
    document.removeEventListener('visibilitychange', check);
    window.removeEventListener('pageshow', check);
  }
  function check() {
    clearTimeout(timer);
    const left = deadline - performance.now();
    if (left > 0) {
      timer = setTimeout(check, Math.min(2147483647, Math.ceil(left)));
      return;
    }
    stop();
    expire();
  }
  document.addEventListener('visibilitychange', check);
  window.addEventListener('pageshow', check);
  check();
  return stop;
}

function schedulePreviewExpiry(deadline) {
  stopCreatedExpiry?.();
  stopCreatedExpiry = watchShareExpiry(deadline, () => {
    for (const panel of [$('#shareWatermarkProgress'), $('#shareCloudProgress')]) {
      stopDeliveryProgress(panel);
      panel.hidden = true;
    }
    clearShareResult($('#shareCreated'));
    toast('链接已过期，请设置新的有效期再创建分享。', true);
  });
}

function displayShareResult(box, share, ready = true) {
  clearShareResult(box);
  const url = new URL(share.public_url || share.url, location.origin);
  $('input', box).value = url.href;
  box.shareNote = {id: share.id, revision: share.revision, href: url.href, protected: Boolean(share.file_watermark)};
  $('[data-copy-note]', box).disabled = !ready;
  // Preview uses the local guest route. Never send a token to an untested customer address.
  const preview = $('[data-preview]', box);
  preview.href = location.origin + url.pathname;
  preview.hidden = !ready;
  const qr = $('.share-qr', box);
  qr.dataset.available = share.qr_image ? 'yes' : 'no';
  qr.hidden = !share.qr_image || !ready;
  if (share.qr_image) {
    $('img', qr).src = share.qr_image;
    $('a', qr).href = share.qr_image;
  }
  box.hidden = false;
  if (box.id === 'shareCreated') preflight($('#createdPreflight'), share.id, url.origin);
}

function customerReviewNote(item, url, local) {
  const lines = [`请查看「${item.name.replace(/\s+/g, ' ').trim()}」`, url];
  if (local) lines.push('这是内网链接，请在同一局域网或连接 VPN 后打开。');
  if (item.access_code_required) lines.push('访问码将单独发送。');
  const deadline = item.expires_at && new Date(item.expires_at).toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
    hourCycle: 'h23', timeZoneName: 'shortOffset',
  });
  lines.push(deadline ? '请在 ' + deadline + ' 前查看。' : '链接未设置到期时间。');
  const actions = [
    item.version_number ? '指定版本 V' + item.version_number : item.can_view_versions ? '可查看历史版本' : '仅当前版本',
    item.can_comment ? '可评论' : '不可评论',
    item.can_download ? (item.file_watermark ? '可下载水印副本' : '可下载原文件') : '不可下载',
  ];
  if (item.editable_fields.includes('rating')) actions.push('可打星选片');
  lines.push(actions.join(' · '));
  return lines.join('\n');
}

async function copyCustomerReviewNote(button) {
  const box = button.closest('.share-created');
  const note = box.shareNote;
  if (!note || note.request || button.disabled || box.hidden) return;
  resetShareNote(box);
  const target = window.NASAccessAddress.describe(new URL(note.href).origin);
  if (!target.valid || target.kind === 'loopback') return toast(target.hint, true);
  const request = note.request = Symbol();
  const current = () => box.shareNote === note && note.request === request && !button.disabled && !box.hidden;
  try {
    // Re-read permissions from this NAS only. Never send the link, code or token to the customer's host.
    if (note.protected) {
      const progress = await api('/api/shares/' + note.id + '/watermarks');
      if (!current()) return;
      if (!progress.total || progress.ready !== progress.total) return toast('水印副本尚未全部就绪，请先查看水印进度。', true);
    }
    const sentAt = performance.now();
    const item = await api('/api/shares/' + note.id + '/settings');
    if (!current()) return;
    const deadline = deliveryDeadline(item, sentAt);
    if (!item.active || deadline <= performance.now() || item.file_watermark !== note.protected ||
        (note.revision && item.revision !== note.revision)) {
      clearShareResult(box);
      return toast('链接已失效或设置已变更，请在「分享与交付」重新核对。', true);
    }
    note.revision = item.revision;
    if (!item.asset_count || (item.version_id && !item.version_number)) return toast('当前没有可审阅的素材，请先核对分享范围。', true);
    const message = customerReviewNote(item, note.href, target.kind === 'local');
    try {
      await navigator.clipboard.writeText(message);
    } catch {
      if (!current() || deadline <= performance.now()) return;
      const text = $('[data-share-note]', box);
      text.value = message;
      text.hidden = false;
      text.focus();
      text.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch {}
      if (!copied) return toast('已选中审阅说明，请手动复制');
      text.hidden = true;
      text.value = '';
    }
    if (current()) toast(item.access_code_required ? '审阅说明已复制，请另发访问码' : '审阅说明已复制');
  } catch (error) {
    if (!current()) return;
    if ([401, 403, 404, 409].includes(error.status)) clearShareResult(box);
    toast('未能核对分享权限，说明未复制', true);
  } finally {
    if (current()) note.request = null;
  }
}

let deliveryEdit = null;
const verifyDeliveryForm = $('#deliveryVerifyForm');
const deliverySettingsForm = $('#deliverySettingsForm');
const refreshDeliveryOrigin = window.NASAccessAddress.bind(verifyDeliveryForm);
deliverySettingsForm.elements.watermark_position.replaceChildren(
  ...Array.from($('#shareForm [name=watermark_position]').options, option => option.cloneNode(true)));

brandForm.elements.stamp_position.replaceChildren(
  ...Array.from(deliverySettingsForm.elements.watermark_position.options, option => option.cloneNode(true)));
deliverySettingsForm.elements.watermark_resolution.replaceChildren(
  ...Array.from(brandForm.elements.watermark_resolution.options, option => option.cloneNode(true)));

function hasStampTemplate() {
  return Boolean(state.branding?.stamp_text || state.branding?.stamp_digest);
}

function applyStampTemplate(form) {
  form.dispatchEvent(new Event('input'));
  const brand = state.branding;
  const fields = form.elements;
  fields.watermark_text.value = brand.stamp_text || '';
  fields.watermark_scale.value = brand.stamp_scale;
  fields.watermark_position.value = brand.stamp_position;
  fields.watermark_resolution.value = brand.watermark_resolution;
  fields.file_watermark.checked = true;
  if (form === deliverySettingsForm) {
    fields.watermark_graphic.value = brand.stamp_digest ? 'workspace' : 'none';
    updateDeliveryStamp();
  } else {
    fields.use_stamp_image.checked = Boolean(brand.stamp_digest);
    fields.watermark_logo.checked = false;
    updateShareOptions();
  }
}
$('#deliveryApplyTemplate').onclick = () => applyStampTemplate(deliverySettingsForm);
$('#shareApplyTemplate').onclick = () => applyStampTemplate($('#shareForm'));

function resetVerifiedLink() {
  if (deliveryEdit) deliveryEdit.verifying = null;
  clearShareResult($('#deliveryVerified'));
  $('#deliveryVerifyStatus').textContent = '';
  $('button', verifyDeliveryForm).disabled = false;
}

function invalidateCreatedShare() {
  stopCreatedExpiry?.();
  clearShareResult($('#shareCreated'));
  for (const panel of [$('#shareWatermarkProgress'), $('#shareCloudProgress')]) {
    stopDeliveryProgress(panel);
    panel.hidden = true;
  }
}

for (const eventName of ['input', 'change']) {
  deliverySettingsForm.addEventListener(eventName, resetVerifiedLink);
  $('#shareForm').addEventListener(eventName, () => {
    if (!$('#shareCreated').hidden) invalidateCreatedShare();
  });
}

function selectionUrl(edit) {
  const [minimum, maximum] = $('#selectionRating').value.split('-');
  const query = $('#selectionMode').value === 'asset'
    ? {group_by:'asset', minimum_average:$('#selectionAverage').value, minimum_votes:$('#selectionVotes').value}
    : {minimum, maximum, ...(edit.focusedVote ? {asset_id: edit.focusedVote.id} : {})};
  return '/api/shares/' + edit.id + '/ratings?' + new URLSearchParams(query);
}

function selectionLine(edit, row, summary) {
  // Internal links never carry visitor credentials or the current page's query string.
  const target = new URLSearchParams({project:edit.item.project_id, asset:row.id});
  if (edit.item.version_id) target.set('version', edit.item.version_id);
  const title = `<a href="/#project?${target}" target="_blank" rel="noopener noreferrer"
    title="在新标签页打开项目素材"><b>${esc(row.title)}</b> ↗</a>`;
  const detail = summary ? [5,4,3,2,1].filter(n => row['stars' + n])
    .map(n => `${n} 星 × ${row['stars' + n]}`).join(' · ')
    : `${esc(row.voter)} · ${row.votes} 票 · 均分 ${row.average ?? '—'}`;
  const score = summary ? `均分 ${row.average} · ${row.votes} 票` : row.rating ? `${row.rating} 星` : '已清除';
  const inspect = summary ? `<button class="secondary" type="button" data-inspect-votes="${row.id}">查看评分</button>` : '';
  return `<div><span>${title}<small>${detail}</small><small>#${row.id} · ${esc(fmtTime(row.updated_at))}</small></span>
    <span>${score}<small>项目 ${row.project_rating ? row.project_rating + ' 星' : '未评级'}</small>${inspect}</span></div>`;
}
async function loadSelections(offset=0) {
  const edit = deliveryEdit;
  if (!edit?.item) return;
  const request = edit.selectionRequest = Symbol();
  const list = $('#selectionRows'), info = $('#selectionInfo');
  const summary = $('#selectionMode').value === 'asset';
  for (const id of ['#selectionAverageLabel', '#selectionVotesLabel', '#selectionSummaryHelp']) $(id).hidden = !summary;
  $('#selectionRating').hidden = $('#selectionHelp').hidden = summary;
  $('#selectionBack').hidden = $('#selectionFocus').hidden = !edit.focusedVote;
  $('#selectionFocus').textContent = edit.focusedVote?.title || '';
  $('#exportSelections').textContent = summary ? '导出汇总 Excel' : '导出 Excel';
  list.replaceChildren();
  info.textContent = '读取中…';
  $('#exportSelections').disabled = $('#selectionPrev').disabled = $('#selectionNext').disabled = true;
  if (summary && !$('#selectionVotes').validity.valid) {
    info.textContent = '请输入 1 至 50000 之间的整数票数';
    return;
  }
  try {
    const result = await api(selectionUrl(edit) + '&limit=20&offset=' + offset);
    if (deliveryEdit !== edit || request !== edit.selectionRequest) return;
    if (offset && !result.items.length && result.total) return loadSelections();
    edit.offset = offset;
    edit.selectionRows = result.items;
    list.innerHTML = result.items.map(row => selectionLine(edit, row, summary)).join('');
    list.scrollTop = 0;
    $('#selectionPrev').disabled = !offset;
    $('#selectionNext').disabled = offset + result.items.length >= result.total;
    $('#exportSelections').disabled = !result.total;
    info.textContent = result.total
      ? (offset+1) + '–' + (offset+result.items.length) + ' / ' + result.total + (summary ? ' 项素材' : ' 条评分')
      : summary ? '没有符合条件的素材' : '没有符合条件的评级';
  } catch(error) {
    if (deliveryEdit === edit && request === edit.selectionRequest) info.textContent = error.message;
  }
}
$('#toggleSelections').onclick = () => {
  const panel = $('#deliverySelections');
  panel.hidden = !panel.hidden;
  $('#toggleSelections').setAttribute('aria-expanded', String(!panel.hidden));
  if (!panel.hidden) loadSelections();
};
$('#selectionMode').onchange = () => {
  deliveryEdit.focusedVote = null;
  loadSelections();
};
$('#selectionRows').onclick = event => {
  const id = event.target.closest('[data-inspect-votes]')?.dataset.inspectVotes;
  const row = id && deliveryEdit?.selectionRows.find(item => item.id === Number(id));
  if (!row) return;
  deliveryEdit.focusedVote = {id:row.id, title:row.title, offset:deliveryEdit.offset};
  $('#selectionMode').value = 'vote';
  $('#selectionRating').value = '1-5';
  loadSelections();
  $('#selectionBack').focus();
};
$('#selectionBack').onclick = () => {
  const offset = deliveryEdit.focusedVote.offset;
  deliveryEdit.focusedVote = null;
  $('#selectionMode').value = 'asset';
  loadSelections(offset);
  $('#selectionMode').focus();
};
$('#selectionVotes').oninput = $('#selectionAverage').onchange = $('#selectionRating').onchange =
  $('#refreshSelections').onclick = () => loadSelections();
$('#selectionPrev').onclick = () => loadSelections(Math.max(0, deliveryEdit.offset - 20));
$('#selectionNext').onclick = () => loadSelections(deliveryEdit.offset + 20);
$('#exportSelections').onclick = () => downloadAuthenticated(selectionUrl(deliveryEdit) + '&export=true', '客户选片-' + deliveryEdit.id + '.xlsx');

function resetDeliverySettings() {
  $('#toggleSelections').hidden = $('#deliverySelections').hidden = true;
  $('#toggleSelections').setAttribute('aria-expanded','false');
  $('#selectionRows').replaceChildren();
  $('#selectionRating').selectedIndex = 0;
  $('#selectionMode').value = 'vote';
  $('#selectionAverage').value = '0';
  $('#selectionVotes').value = '1';
  $('#selectionFocus').textContent = '';
  deliveryEdit?.stopExpiry?.();
  deliveryEdit = null;
  stopDeliveryProgress($('#settingsWatermarkProgress'));
  $('#settingsWatermarkProgress').hidden = true;
  stopPreflight($('#settingsPreflight'));
  $('#deliverySettingsSummary').replaceChildren();
  $('#deliveryVerify').open = false;
  $('#deliveryVerify').hidden = $('#removeDelivery').hidden = $('#reloadDeliverySettings').hidden = true;
  resetVerifiedLink();
  verifyDeliveryForm.reset();
  $('#deliveryOriginWarning').hidden = true;
  deliverySettingsForm.reset();
  deliverySettingsForm.hidden = true;
  $('button.primary', deliverySettingsForm).disabled = $('#removeDelivery').disabled = false;
}

const deliveryFieldNames = {description: '描述', status: '流程状态', rating: '评级', tags: '项目标签', metadata: '文件信息'};
const deliveryFieldLevel = (item, key) => item.editable_fields.includes(key) ? 'edit'
  : item.visible_fields.includes(key) ? 'view' : 'hide';

function renderDeliveryRights(item) {
  const group = $('#deliveryRights');
  group.hidden = group.disabled = !item.active;
  const fields = deliverySettingsForm.elements;
  fields.can_comment.checked = item.can_comment;
  fields.can_download.checked = item.can_download;
  $('#deliveryDownloadLabel').textContent = item.file_watermark ? '允许下载带水印副本' : '允许下载原文件';
  $('#deliveryDownloadHint').textContent = item.file_watermark
    ? '访客只能取得带水印的素材副本。'
    : '关闭下载后，直接播放的视频仍可能使用原文件。敏感素材建议新建带文件水印的链接。';
  const list = $('#deliveryFieldAccess');
  list.replaceChildren();
  for (const [key, title] of Object.entries(deliveryFieldNames)) {
    const label = document.createElement('label');
    label.textContent = title;
    const select = document.createElement('select');
    select.name = 'access_' + key;
    select.add(new Option('隐藏', 'hide'));
    select.add(new Option('只读', 'view'));
    if (['description', 'status', 'rating'].includes(key)) select.add(new Option('可编辑', 'edit'));
    select.value = deliveryFieldLevel(item, key);
    label.append(select);
    list.append(label);
  }
}

function deliveryRightsChanges(item, patch) {
  const changes = [];
  if (!item.active) return changes;
  const fields = deliverySettingsForm.elements;
  const permissions = {visible_fields: [], editable_fields: []};
  for (const key of ['can_comment', 'can_download']) {
    permissions[key] = fields[key].checked;
    if (item[key] !== permissions[key]) {
      const action = key === 'can_comment' ? '评论及附件上传' : item.file_watermark ? '下载水印副本' : '下载原文件';
      changes.push((permissions[key] ? '允许' : '关闭') + action);
    }
  }
  for (const [key, title] of Object.entries(deliveryFieldNames)) {
    const select = fields['access_' + key];
    if (select.value !== 'hide') permissions.visible_fields.push(key);
    if (select.value === 'edit') permissions.editable_fields.push(key);
    if (select.value !== deliveryFieldLevel(item, key)) changes.push(title + '改为' + select.selectedOptions[0].text);
  }
  if (changes.length) patch.permissions = permissions;
  return changes;
}

function renderDeliverySettings(item, deadline) {
  resetDeliverySettings();
  const edit = deliveryEdit = {id: item.id, item, deadline};
  const names = fields => fields.map(key => deliveryFieldNames[key]).filter(Boolean).join('、') || '无';
  const versions = item.version_id ? (item.version_number ? '指定 V' + item.version_number : '指定版本不可用')
    : item.can_view_versions ? '含历史版本' : '仅当前版本';
  const access = [item.access_code_required ? '需访问码' : '无需访问码', item.can_comment ? '可评论' : '不可评论',
    item.can_download ? (item.file_watermark ? '可下载水印副本' : '可下载原件') : '不可下载',
    item.cloud_quality ? '云缓存 ' + item.cloud_quality : ''].filter(Boolean).join(' · ');
  const status = item.expired ? '已过期' : item.enabled ? '已启用' : '已关闭';
  const summary = $('#deliverySettingsSummary');
  for (const [title, value] of [
    [status, item.expires_at ? '有效期至 ' + fmtTime(item.expires_at) : '无到期时间'],
    ['范围', item.scope_label + ' · ' + fmtCount(item.asset_count) + ' 项 · ' + versions],
    ['权限', access], ['可见字段', names(item.visible_fields)], ['允许编辑', names(item.editable_fields)],
  ]) {
    const key = document.createElement('b'), line = document.createElement('span');
    key.textContent = title;
    line.textContent = value;
    summary.append(key, line);
  }
  $('#deliverySettingsStatus').textContent = item.watermark_task_failed || item.cloud_task_failed
    ? '设置已保存，有任务未能启动，请检查水印进度和云缓存。' : '';
  $('#toggleSelections').hidden = false;
  deliverySettingsForm.hidden = false;
  renderDeliveryRights(item);
  for (const key of ['name', 'layout', 'sort', 'watermark_text', 'watermark_position']) {
    deliverySettingsForm.elements[key].value = item[key] || '';
  }
  const stamp = item.active && item.file_watermark;
  const controls = deliverySettingsForm.elements;
  $('#deliveryStampSwitch').hidden = !item.active;
  controls.file_watermark.checked = stamp;
  controls.watermark_scale.value = item.watermark_scale;
  controls.watermark_resolution.value = item.watermark_resolution;
  const graphic = controls.watermark_graphic;
  graphic.replaceChildren(new Option('仅文字', 'none'));
  if (item.has_brand_logo) graphic.add(new Option('链接品牌标识', 'brand'));
  if (item.stamp_digest) graphic.add(new Option('保留已用水印图', 'keep'));
  if (state.branding?.stamp_digest) graphic.add(new Option('当前工作台水印图', 'workspace'));
  graphic.value = item.stamp_digest ? 'keep' : item.watermark_logo ? 'brand' : 'none';
  $('#deliveryApplyTemplate').hidden = !hasStampTemplate();
  $('#deliveryTemplateInfo').textContent = item.stamp_digest && item.stamp_digest !== state.branding?.stamp_digest
    ? '链接保留旧水印图，套用模板可更新。' : '';
  updateDeliveryStamp();
  if (stamp) showWatermarkProgress($('#settingsWatermarkProgress'), item.id);
  $('#removeDelivery').hidden = item.enabled;
  verifyDeliveryForm.elements.share_origin.value = state.branding?.share_origin || location.origin;
  refreshDeliveryOrigin();
  preflight($('#settingsPreflight'), item.id, verifyDeliveryForm.elements.share_origin.value);
  $('#deliveryVerify').hidden = !item.active || stamp;
  if (!item.active || !item.expires_at) return;
  edit.expire = () => {
    if (deliveryEdit !== edit) return;
    renderDeliverySettings({...item, active: false, expired: true}, 0);
    stopPreflight($('#settingsPreflight'));
    $('#deliverySettingsStatus').textContent = '链接已过期，已清除临时预览。';
  };
  edit.stopExpiry = watchShareExpiry(deadline, edit.expire);
}

function updateDeliveryStamp() {
  const fields = deliverySettingsForm.elements;
  const enabled = fields.file_watermark.checked;
  $('#deliveryStampFields').hidden = !enabled;
  for (const control of $$('input,select', $('#deliveryStampFields'))) control.disabled = !enabled;
  fields.watermark_text.required = enabled && fields.watermark_graphic.value === 'none';
  $('#deliveryStampHint').textContent = '保存样式会重新生成文件副本。原链接地址不变。';
  $('#deliveryDownloadHint').textContent = enabled ? '访客只能取得带水印的素材副本。' :
    (deliveryEdit?.item?.file_watermark ? '停止保护后会同时关闭下载，访客可看到未加印预览。' : '关闭下载后，直接播放的视频仍可能使用原文件。');
  $('#deliveryDownloadLabel').textContent = enabled ? '允许下载带水印副本' : '允许下载原文件';
}
deliverySettingsForm.elements.file_watermark.onchange = updateDeliveryStamp;
deliverySettingsForm.elements.watermark_graphic.onchange = updateDeliveryStamp;

function deliveryEditError(error) {
  $('#deliverySettingsStatus').textContent = error.message;
  $('#reloadDeliverySettings').hidden = false;
  $('#deliverySettingsStatus').scrollIntoView({block: 'nearest'});
}

async function openDeliverySettings(id) {
  resetDeliverySettings();
  const edit = deliveryEdit = {id};
  $('#deliverySettingsStatus').textContent = '正在读取分享设置…';
  openModal($('#deliverySettingsModal'));
  try {
    const sentAt = performance.now();
    const item = await api('/api/shares/' + id + '/settings');
    if (deliveryEdit === edit) renderDeliverySettings(item, deliveryDeadline(item, sentAt));
  } catch (error) {
    if (deliveryEdit === edit) deliveryEditError(error);
  }
}

$('#reloadDeliverySettings').onclick = () => openDeliverySettings(deliveryEdit.id);
deliverySettingsForm.onsubmit = async event => {
  event.preventDefault();
  const edit = deliveryEdit;
  if (!edit?.item || edit.busy) return;
  const item = edit.item, patch = {revision: item.revision};
  const keys = ['name', 'layout', 'sort'];
  const controls = deliverySettingsForm.elements;
  const removing = item.active && item.file_watermark && !controls.file_watermark.checked;
  if (removing) {
    patch.file_watermark = false;
    patch.confirm_unprotected = true;
  } else if (item.active && controls.file_watermark.checked) {
    if (!item.file_watermark) patch.file_watermark = true;
    keys.push('watermark_text', 'watermark_position', 'watermark_resolution');
    if (Number(controls.watermark_scale.value) !== item.watermark_scale)
      patch.watermark_scale = Number(controls.watermark_scale.value);
    const choice = controls.watermark_graphic.value;
    if (choice !== (item.stamp_digest ? 'keep' : item.watermark_logo ? 'brand' : 'none')) {
      patch.watermark_graphic = choice;
      if (choice === 'workspace') patch.stamp_digest = state.branding.stamp_digest;
    }
  }
  for (const key of keys) {
    const value = deliverySettingsForm.elements[key].value.trim();
    if (value !== item[key]) patch[key] = value;
  }
  const rightsChanges = deliveryRightsChanges(item, patch);
  if (Object.keys(patch).length === 1) return toast('设置没有变化');
  if (removing && Object.keys(patch).length !== 3) return toast('请单独保存关闭文件水印的操作', true);
  if (rightsChanges.length && !await confirmDialog({
    title: '更新这条链接的访客权限？', confirmText: '确认更改',
    body: rightsChanges.join('，') + '。原链接继续有效，访客需刷新页面。已取得的内容无法收回。'
      + (item.cloud_quality ? '已签发的云端播放地址最多还能使用 5 分钟。' : ''),
  })) return;
  if (edit !== deliveryEdit) return;
  if (removing && !await confirmDialog({
    title: '允许查看未加水印的内容？', danger: true, confirmText: '停止保护并关闭下载',
    body: '原链接将显示无水印预览，部分格式可能直接使用原件。系统会同时关闭下载。已取得的文件无法收回。'
      + (item.cloud_quality ? '云缓存会重新生成。' : ''),
  })) return;
  if (!removing && Object.keys(patch).some(k => k.includes('watermark')) && !await confirmDialog({
    title: '重新生成文件水印？', confirmText: '保存并重新生成',
    body: '原链接继续使用。新副本就绪前，访客暂时无法预览对应文件。已下载的文件无法收回。'
      + (item.cloud_quality ? '云缓存也会重建，已签发的云端地址最多还能使用 5 分钟。' : ''),
  })) return;
  if (edit !== deliveryEdit) return;
  edit.busy = $('button.primary', deliverySettingsForm).disabled = $('#removeDelivery').disabled = true;
  try {
    const sentAt = performance.now();
    const updated = await api('/api/shares/' + item.id + '/settings', {method: 'PATCH', body: JSON.stringify(patch)});
    if (deliveryEdit === edit) {
      renderDeliverySettings(updated, Math.min(edit.deadline, deliveryDeadline(updated, sentAt)));
      toast(removing ? '文件水印与下载已关闭' : rightsChanges.length ? '权限已更新，请通知访客刷新原链接' : '已保存，原链接和访问权限不变');
    }
    await loadDeliveries();
  } catch (error) {
    if (deliveryEdit === edit) deliveryEditError(error);
  } finally {
    if (deliveryEdit === edit) edit.busy = $('button.primary', deliverySettingsForm).disabled = $('#removeDelivery').disabled = false;
  }
};

$('#removeDelivery').onclick = async () => {
  const edit = deliveryEdit;
  if (!edit?.item || edit.item.enabled || edit.busy || !await confirmDialog({
    title: '永久删除已关闭的链接？', confirmText: '永久删除', danger: true,
    body: '删除「' + edit.item.name + '」后无法重新启用。项目素材和审阅意见将保留。',
  }) || deliveryEdit !== edit) return;
  edit.busy = $('button.primary', deliverySettingsForm).disabled = $('#removeDelivery').disabled = true;
  try {
    await api('/api/shares/' + edit.id, {method: 'DELETE', body: JSON.stringify({confirm: true, revision: edit.item.revision})});
    if (deliveryEdit === edit) closeModal($('#deliverySettingsModal'));
    await loadDeliveries();
    toast('已删除关闭的链接');
  } catch (error) {
    if (deliveryEdit === edit) deliveryEditError(error);
  } finally {
    if (deliveryEdit === edit) edit.busy = $('button.primary', deliverySettingsForm).disabled = $('#removeDelivery').disabled = false;
  }
};

verifyDeliveryForm.oninput = () => {
  resetVerifiedLink();
  const fields = verifyDeliveryForm.elements;
  const warning = $('#deliveryOriginWarning');
  try {
    warning.hidden = new URL(fields.original.value).origin === new URL(fields.share_origin.value).origin;
  } catch { warning.hidden = true; }
};
verifyDeliveryForm.onsubmit = async event => {
  event.preventDefault();
  const edit = deliveryEdit;
  if (!edit?.item?.active || edit.busy || edit.verifying) return;
  if (edit.deadline <= performance.now()) return edit.expire();
  resetVerifiedLink();
  const status = $('#deliveryVerifyStatus');
  const raw = verifyDeliveryForm.elements.original.value.trim();
  const match = /^https?:\/\/[^/?#@\s\\]+\/share\/((?:v2\.)?[A-Za-z0-9_-]+)\/?$/i.exec(raw);
  const origin = window.NASAccessAddress.describe(verifyDeliveryForm.elements.share_origin.value);
  if (!match || !origin.valid) {
    status.textContent = '请检查原链接和客户访问地址。原链接不要包含参数或访问码。';
    return;
  }
  const request = edit.verifying = {};
  $('button', verifyDeliveryForm).disabled = true;
  try {
    const result = await api('/api/shares/' + edit.id + '/verify-link', {
      method: 'POST', body: JSON.stringify({token: match[1], share_origin: origin.origin}),
    });
    if (deliveryEdit !== edit || edit.verifying !== request) return;
    if (edit.deadline <= performance.now()) return edit.expire();
    displayShareResult($('#deliveryVerified'), {...edit.item, ...result});
    $('#deliveryVerified').scrollIntoView({block: 'nearest'});
  } catch (error) {
    if (deliveryEdit !== edit || edit.verifying !== request) return;
    if ([404, 409].includes(error.status)) return openDeliverySettings(edit.id);
    status.textContent = error.message;
  } finally {
    if (deliveryEdit === edit && edit.verifying === request) {
      edit.verifying = null;
      $('button', verifyDeliveryForm).disabled = false;
    }
  }
};

function renderDeliveryRow(item) {
  const active = item.enabled && !item.expired;
  const label = item.expired ? (item.enabled ? '已过期' : '已过期 · 已关闭') : active ? '已启用' : '已关闭';
  const expires = item.expires_at ? `有效期至 ${esc(fmtTime(item.expires_at))}` : '长期有效';
  const watermark = item.watermark_resolution ? ` · 带水印视频最高 ${esc(item.watermark_resolution)}` : '';
  return `<article class="delivery-row" data-delivery-id="${item.id}">
    <span>${icon('files')}</span>
    <div><b>${esc(item.name)}</b><small>${esc(item.project.name)} · ${esc(deliveryScopeLabel(item))} · ${expires}${watermark}</small>
      ${item.expired ? '<small>原链接已失效。如需继续分享，请新建链接并重新确认范围。</small>' : ''}</div>
    <div class="delivery-actions">
      <span class="user-state ${active ? 'enabled' : item.expired ? 'expired' : ''}">${label}</span>
      <button class="secondary" data-delivery-settings="${item.id}">分享设置</button>
      ${active && item.file_watermark ? `<button class="secondary" data-delivery-watermark="${item.id}">水印进度</button>` : ''}
      ${active ? cloudSettingsButton(item) : ''}
      ${item.enabled || !item.expired ? `<button class="secondary" data-toggle-delivery="${item.id}" data-delivery-enabled="${Number(item.enabled)}">${item.enabled ? '关闭链接' : '重新启用'}</button>` : ''}
      <button class="secondary" data-open-project-delivery="${item.project_id}">新建链接</button>
    </div></article>`;
}

function trackDeliveryExpiry(shares, request) {
  if (request !== deliveriesRequest) return;
  const now = performance.now();
  let next = Infinity;
  for (const item of shares) {
    if (item.expired) continue;
    if (item.deadline > now) {
      next = Math.min(next, item.deadline);
      continue;
    }
    item.expired = true;
    const row = $(`[data-delivery-id="${item.id}"]`, $('#deliveryList'));
    if (!row) continue;
    const button = $('[data-edit-share-cloud]', row);
    if (button) {
      cloudRows.unobserve(button);
      stopDeliveryProgress(button);
    }
    row.outerHTML = renderDeliveryRow(item);
  }
  const active = shares.filter(item => item.enabled && !item.expired);
  const expired = shares.filter(item => item.expired).length;
  $('#deliverySummary').innerHTML = [
    statsCard('分享链接', fmtCount(shares.length), `${fmtCount(active.length)} 个正在生效 · ${fmtCount(expired)} 个已过期`, 'files'),
    statsCard('允许下载', fmtCount(active.filter(item => item.can_download).length), '仅统计生效链接', 'storage'),
    statsCard('访问码保护', fmtCount(active.filter(item => item.access_code_required).length), '仅统计生效链接', 'check'),
    statsCard('最近访问', fmtCount(shares.filter(item => item.last_access_at).length), '仅记录访问时间，不跟踪访客', 'activity'),
  ].join('');
  if (Number.isFinite(next)) {
    // Timers longer than 2^31-1 ms wrap in browsers.
    deliveryExpiryTimer = setTimeout(() => trackDeliveryExpiry(shares, request),
      Math.min(2147483647, Math.max(1, Math.ceil(next - performance.now()))));
  }
}

async function loadDeliveries() {
  const request = ++deliveriesRequest;
  clearTimeout(deliveryExpiryTimer);
  try {
    const projects = await api('/api/projects');
    if (request !== deliveriesRequest) return;
    const groups = await Promise.all(projects.map(async project => {
      try {
        const detail = await api(`/api/projects/${project.id}`);
        return (detail.shares || []).map(share => ({
          ...share, project, cloud_configured: detail.cloud_video_cache, deadline: deliveryDeadline(share),
        }));
      } catch (error) {
        if ([403, 404].includes(error.status)) return [];
        throw error;
      }
    }));
    if (request !== deliveriesRequest) return;
    const shares = groups.flat();
    cloudRows.disconnect();
    $('#deliveryList').innerHTML = shares.length
      ? shares.map(renderDeliveryRow).join('')
      : '<div class="empty-state"><b>还没有外部分享</b><p>进入项目后创建带权限和水印的审阅链接。</p></div>';
    trackDeliveryExpiry(shares, request);
    for (const button of $$('[data-edit-share-cloud]', $('#deliveryList'))) {
      if (button.dataset.cloudQuality) cloudRows.observe(button);
    }
  } catch (error) {
    if (request !== deliveriesRequest) return;
    cloudRows.disconnect();
    $('#deliverySummary').replaceChildren();
    $('#deliveryList').textContent = error.message;
    toast(error.message, true);
  }
}

const inventory = {offset: 0, limit: 20, request: 0, timer: null};

async function loadCloudInventory(offset = 0) {
  clearTimeout(inventory.timer);
  const request = ++inventory.request;
  const list = $('#cloudInventoryList');
  const status = $('#cloudInventoryStatus');
  const prev = $('#cloudInventoryPrev');
  const next = $('#cloudInventoryNext');
  prev.disabled = next.disabled = true;
  status.textContent = '正在读取缓存明细…';
  const params = new URLSearchParams({
    q: $('#cloudInventorySearch').value.trim(), state: $('#cloudInventoryState').value,
    limit: inventory.limit, offset,
  });
  try {
    const {items, total, counts} = await api('/api/settings/cloud-cache/objects?' + params);
    if (request !== inventory.request) return;
    if (offset && !items.length) {
      return loadCloudInventory(Math.max(0, Math.ceil(total / inventory.limit) - 1) * inventory.limit);
    }
    inventory.offset = offset;
    $('#cloudInventoryCounts').innerHTML = `<span>登记容量<strong>${fmtBytes(counts.bytes)}</strong></span>
      <span>使用中<strong>${fmtCount(counts.active)} 个</strong></span>
      <span>闲置 ${fmtCount(counts.idle)} 个<strong>${fmtBytes(counts.idle_bytes)}</strong></span>`;
    list.innerHTML = items.map(item => {
      const idle = item.state === 'idle';
      const time = idle ? item.idle_at : item.expires_at;
      const date = time && Number.isFinite(Date.parse(time)) ? fmtDate(time) : '';
      const usage = item.state === 'active' ? `${fmtCount(item.references)} 个链接` : '处理中';
      const when = idle ? date ? date + ' 起闲置' : '没有有效引用' : date ? date + ' 到期' : '等待更新';
      return `<article data-cache-row="${esc(item.id)}">
        <div><b>${esc(item.title || '已移除的素材')}</b>
        <small>${esc(item.project || '项目已移除')} · ${item.version_number ? 'V' + Number(item.version_number) + ' · ' : ''}${esc(item.quality)}</small></div>
        <div><b>${fmtBytes(item.size)}</b><small>${esc(when)}</small></div>
        ${idle ? '<button type="button" class="danger" data-remove-cache>清理闲置</button>' : `<span class="cache-usage">${usage}</span>`}
      </article>`;
    }).join('');
    list.scrollTop = 0;
    status.textContent = total ? `第 ${offset + 1}–${offset + items.length} 项，共 ${fmtCount(total)} 项` : '没有符合条件的缓存副本';
    prev.disabled = offset === 0;
    next.disabled = offset + items.length >= total;
  } catch (error) {
    if (request !== inventory.request) return;
    list.replaceChildren();
    status.textContent = error.message;
  }
}

$('#openCloudInventory').onclick = () => {
  $('#cloudInventoryState').value = 'all';
  $('#cloudInventorySearch').value = '';
  $('#cloudInventoryCounts').replaceChildren();
  $('#cloudInventoryList').replaceChildren();
  openModal($('#cloudInventoryModal'));
  loadCloudInventory();
};
$('#cloudInventorySearch').oninput = () => {
  inventory.request++;
  clearTimeout(inventory.timer);
  $('#cloudInventoryList').replaceChildren();
  $('#cloudInventoryStatus').textContent = '正在读取缓存明细…';
  $('#cloudInventoryPrev').disabled = $('#cloudInventoryNext').disabled = true;
  inventory.timer = setTimeout(() => loadCloudInventory(), 240);
};
$('#cloudInventorySearch').onkeydown = event => {
  if (event.key === 'Enter' && !event.isComposing) loadCloudInventory();
};
$('#cloudInventoryState').onchange = () => loadCloudInventory();
$('#refreshCloudInventory').onclick = () => loadCloudInventory(inventory.offset);
$('#cloudInventoryPrev').onclick = () => loadCloudInventory(Math.max(0, inventory.offset - inventory.limit));
$('#cloudInventoryNext').onclick = () => loadCloudInventory(inventory.offset + inventory.limit);
$('#cloudInventoryList').onclick = async event => {
  const button = event.target.closest('[data-remove-cache]');
  if (!button || button.disabled) return;
  const row = button.closest('[data-cache-row]');
  const confirmed = await confirmDialog({
    title: '清理这个闲置副本？', danger: true, confirmText: '清理副本',
    body: `将删除「${$('b', row).textContent}」的云端副本，保留 NAS 原片和本地代理。清理前会再次检查有没有链接在使用它。`,
  });
  if (!confirmed || !row.isConnected) return;
  button.disabled = true;
  try {
    await api('/api/settings/cloud-cache/objects/' + encodeURIComponent(row.dataset.cacheRow), {method: 'DELETE'});
    toast('已清理闲置副本');
  } catch (error) {
    toast(error.message, true);
  } finally {
    if ($('#cloudInventoryModal').classList.contains('open')) loadCloudInventory(inventory.offset);
    loadCloudRetention();
  }
};

function showCloudLimits(limits) {
  const form = $('#cloudLimitsForm');
  form.elements.max_assets.value = limits.max_assets;
  form.elements.object_mib.value = limits.max_object_bytes / 1048576;
  form.elements.share_mib.value = limits.max_share_bytes / 1048576;
  $('#cloudLimitsSummary').textContent = `每条 ${limits.max_assets} 项 · 单文件 ${form.elements.object_mib.value} MiB · 合计 ${form.elements.share_mib.value} MiB`;
}

async function loadCloudRetention() {
  const summary = $('#cloudCacheSummary');
  try {
    const data = await api('/api/settings/cloud-cache');
    $('#cloudRetentionForm').hidden = $('#cloudChecks').hidden = !data.configured;
    $('#cloudRetentionForm').elements.days.value = String(data.idle_days);
    if (data.configured) showCloudLimits(data.limits);
    summary.textContent = data.configured ? `${data.objects} 个副本 · ${fmtBytes(data.bytes)} · ${data.idle} 个闲置` : data.setup_hint || '对象存储尚未配置';
  } catch (error) {
    $('#cloudRetentionForm').hidden = $('#cloudChecks').hidden = true;
    summary.textContent = error.message;
  }
}

$('#checkCloudStore').onclick = async event => {
  const button = event.currentTarget, result = $('#cloudProbeResult');
  button.disabled = true;
  result.hidden = false;
  result.textContent = '正在检查写入、读取、私有访问和清理权限…';
  try {
    const check = await api('/api/settings/cloud-cache/probe', {method:'POST'});
    result.textContent = (check.ok ? '检查通过 · ' : '检查未通过 · ') + check.message;
  } catch (error) { result.textContent = '检查未完成 · ' + error.message; }
  finally { button.disabled = false; }
};

$('#cloudLimitsForm').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget, result = $('#cloudLimitsResult'), save = $('button', form);
  const limits = {max_assets: Number(form.elements.max_assets.value),
    max_object_bytes: Number(form.elements.object_mib.value) * 1048576,
    max_share_bytes: Number(form.elements.share_mib.value) * 1048576};
  if (limits.max_object_bytes > limits.max_share_bytes) {
    form.elements.share_mib.focus();
    result.textContent = '单文件上限不能超过单分享上限';
    return;
  }
  save.disabled = true;
  try {
    showCloudLimits(await api('/api/settings/cloud-cache/limits', {method:'PUT', body:JSON.stringify(limits)}));
    result.textContent = '缓存上限已保存';
  } catch (error) { result.textContent = error.message; }
  finally { save.disabled = false; }
};

$('#cloudRetentionForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    await api('/api/settings/cloud-cache', {method: 'PUT', body: JSON.stringify({idle_days: Number(form.elements.days.value)})});
    await loadCloudRetention();
    toast('已保存闲置清理策略');
  } catch (error) { toast(error.message, true); }
});

function updateCloudSettingsHint() {
  $('#cloudSettingsHint').textContent = $('#shareCloudForm').elements.quality.value
    ? '保存后自动生成缺少的代理，再上传所选画质。原客户链接仍有效。'
    : '关闭后将从 NAS 播放。已签发的云端播放地址最多还可使用 5 分钟。';
}

$('#shareCloudForm select').addEventListener('change', updateCloudSettingsHint);
$('#shareCloudForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = $('button.primary', form);
  const id = form.dataset.share;
  const session = cloudEditorSession;
  button.disabled = true;
  try {
    const result = await api(`/api/shares/${id}/cloud-cache`,
      {method: 'PUT', body: JSON.stringify({quality: form.elements.quality.value})});
    if (session !== cloudEditorSession) return loadDeliveries();
    button.disabled = false;
    closeModal($('#shareCloudModal'));
    toast(result.task_id ? '正在准备云缓存，完成后将自动更新' : '已关闭此链接的云缓存');
    await loadDeliveries();
  } catch (error) { if (session === cloudEditorSession) toast(error.message, true); }
  finally { if (session === cloudEditorSession) button.disabled = false; }
});

function reviewFrameRate() {
  const version = state.currentAsset?.versions?.find(item => Number(item.id) === Number(state.currentVersionId));
  const value = Number(reviewMedia()?.dataset.frameRate || version?.frame_rate || 0);
  return value > 0 && value <= 240 ? value : 25;
}

function reviewMedia() {
  return $('#reviewCanvas video, #reviewCanvas audio');
}

function finalFrame(media, rate) {
  return Number.isFinite(media?.duration) ? Math.max(0, Math.ceil((media.duration - .001) * rate) - 1) : Infinity;
}

function frameAt(seconds, rate, last) {
  // Browser clocks and comment inputs may round frame boundaries to milliseconds.
  return Math.min(last, Math.max(0, Math.floor((seconds + .0005) * rate)));
}

function videoSeekSeconds(seconds) {
  // Chrome truncates some decimal seeks to the previous microsecond.
  return seconds ? (Math.ceil(seconds * 1e6) + 1) / 1e6 : 0;
}

function seekAdjacentFrame(media, rate, direction) {
  if (!media || media.readyState < 1 || !Number.isFinite(media.duration)) return;
  const last = finalFrame(media, rate);
  const target = Math.min(last, Math.max(0, frameAt(media.currentTime, rate, last) + direction));
  media.pause();
  // Repeated fractional additions can turn 0.8 into 0.799999, decoding frame 19
  // instead of 20 at 25 fps. Seek just inside the intended frame in microseconds.
  media.currentTime = videoSeekSeconds(target / rate);
}

function stepReviewFrame(direction) {
  seekAdjacentFrame(reviewMedia(), reviewFrameRate(), direction);
  updateReviewTimecode();
}

function updateReviewTimecode() {
  const media = reviewMedia();
  const seconds = Number(media?.currentTime || 0);
  const fps = reviewFrameRate();
  $('#reviewTimecode').textContent = frameTimecode(frameAt(seconds, fps, finalFrame(media, fps)), fps);
}

function reviewTimeLabel(seconds) {
  const millis = Math.round(Number(seconds) * 1000);
  const fraction = String(millis % 1000).padStart(3, '0').replace(/0+$/, '');
  return fmtDuration(Math.floor(millis / 1000)) + (fraction ? '.' + fraction : '');
}

function commentJumpLabel(comment) {
  const labels = [];
  if (comment.x != null) labels.push('查看画面标记');
  if (comment.time_start != null) {
    let cue = reviewTimeLabel(comment.time_start);
    if (comment.time_end != null) cue += ' – ' + reviewTimeLabel(comment.time_end);
    labels.push(cue);
  }
  return labels.join(' · ');
}

function captureAnnotationTime(form, media) {
  if (media && !form.elements.time_start.value) {
    form.elements.time_start.value = String(Number(media.currentTime.toFixed(3)));
  }
}

function commentAtPlaybackTime(comment, time) {
  if (time == null || comment.time_start == null) return true;
  if (comment.time_end != null) {
    const position = Math.round(time * 1000);
    return position >= Math.round(comment.time_start * 1000) && position <= Math.round(comment.time_end * 1000);
  }
  // Leave instant markers visible briefly while playing.
  return time >= comment.time_start - .12 && time <= comment.time_start + .20;
}

function annotationPlaybackTime(media) {
  if (media?.tagName !== 'VIDEO') return null;
  return !media.paused && !media.seeking && media.reviewFrameClock?.time != null
    ? media.reviewFrameClock.time : media.currentTime;
}

function watchAnnotationFrames(stage, video, comments) {
  if (video?.tagName !== 'VIDEO' || !video.requestVideoFrameCallback) return;
  const cues = comments.filter(item => item.time_start != null && (item.x != null || item.drawing?.length));
  const clock = video.reviewFrameClock;
  if ((!cues.length && !video.publicFrames) || video.paused || video.seeking || video.ended) {
    if (clock) {
      video.cancelVideoFrameCallback(clock.handle);
      delete video.reviewFrameClock;
    }
    return;
  }
  if (clock) {
    clock.cues = cues;
    return;
  }
  const next = {cues, time: null, handle: null};
  video.reviewFrameClock = next;
  function tick(_, frame) {
    if (video.reviewFrameClock !== next) return;
    if (!video.isConnected || video.paused || video.ended) {
      delete video.reviewFrameClock;
      return;
    }
    const previous = next.time;
    next.time = frame.mediaTime;
    if (video.publicFrames) updatePublicFrames(video, frame.mediaTime);
    next.handle = video.requestVideoFrameCallback(tick);
    // Rebuild the SVG only when crossing a cue boundary.
    if (previous != null && !next.cues.some(cue =>
      commentAtPlaybackTime(cue, previous) !== commentAtPlaybackTime(cue, frame.mediaTime))) return;
    if (stage.id === 'reviewCanvas') renderReviewPins();
    else renderPublicPins(stage.closest('[data-public-asset]'));
  }
  next.handle = video.requestVideoFrameCallback(tick);
}

function renderDrawingLayer(stage, comments, drafts = []) {
  const layer = $('#annotationLayer, [data-public-drawing]', stage);
  if (!layer) return;
  const frame = mediaFrame(stage);
  const bounds = stage.getBoundingClientRect();
  watchAnnotationFrames(stage, frame?.media, comments);
  const time = annotationPlaybackTime(frame?.media);
  const strokes = [
    ...comments.filter(item => commentAtPlaybackTime(item, time)).flatMap(item => item.drawing || []),
    ...drafts, ...(stage.activeStroke ? [stage.activeStroke] : []),
  ];
  const markup = strokes.map(stroke => {
    if (stroke.space === 'media' && !frame) return '';
    const points = (stroke.points || []).slice(0,500).filter(point => Number.isFinite(Number(point.x)) && Number.isFinite(Number(point.y))).map(point => {
      let x = Math.max(0,Math.min(1,Number(point.x))), y = Math.max(0,Math.min(1,Number(point.y)));
      if (stroke.space === 'media') {
        x = (frame.left - bounds.left + x * frame.width) / bounds.width;
        y = (frame.top - bounds.top + y * frame.height) / bounds.height;
      }
      return `${x * 1000},${y * 1000}`;
    }).join(' ');
    const color = /^#[a-f0-9]{6}$/i.test(stroke.color) ? stroke.color : '#ffcc57';
    return points ? `<polyline points="${points}" fill="none" stroke="${color}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>` : '';
  }).join('');
  if (layer.drawingMarkup !== markup) { layer.drawingMarkup = markup; layer.innerHTML = markup; }
}

function renderAnnotations(threads) {
  if (!state.currentAsset) return;
  renderDrawingLayer($('#reviewCanvas'), threads || filteredReviewThreads(), state.annotationStrokes);
}

function commentAttachmentHtml(file, allowOriginal) {
  if (!file?.url) return '';
  const label = esc(file.original_name || file.name);
  if ((file.mime || '').startsWith('image/')) return `<a href="${esc(file.url)}" target="_blank" rel="noopener"><img class="comment-attachment-image" src="${esc(file.url)}" alt="${label}" loading="lazy"></a>`;
  if ((file.mime || '').startsWith('video/')) return `<div class="comment-video-attachment">
    <video class="comment-attachment-video" aria-label="${label}" controls playsinline preload="metadata"
      data-original="${esc(file.url)}" src="${esc(file.preview_url || file.url)}"></video>
    <span class="attachment-playback-status" role="status"></span>
    <button type="button" class="secondary" data-retry-comment-video hidden>重试预览</button>
    ${allowOriginal ? `<a class="comment-attachment-link" href="${esc(file.url)}" download="${label}">下载原附件</a>` : ''}</div>`;
  return `<a class="comment-attachment-link" href="${esc(file.url)}" target="_blank" rel="noopener">${label}</a>`;
}

async function prepareCommentVideo(video, retry = false) {
  if (video.dataset.preparing || !video.isConnected) return;
  video.dataset.preparing = 'true';
  const status = $('.attachment-playback-status', video.parentElement);
  const button = $('[data-retry-comment-video]', video.parentElement);
  status.textContent = '正在准备兼容预览…';
  button.hidden = true;
  const audioOnly = video.readyState >= 1 && !video.error && !video.videoWidth;
  try {
    let delay = 1000;
    while (video.isConnected) {
      const query = new URLSearchParams({retry: String(retry), audio_only: String(audioOnly)});
      const endpoint = video.dataset.original + '/comment-preview?' + query;
      const result = await api(endpoint, {method:'POST'});
      if (!video.isConnected) return;
      if (result.status === 'audio_only') {
        status.textContent = '';
        return;
      }
      if (result.status === 'ready') {
        status.textContent = '';
        const time = video.currentTime;
        const playing = !video.paused && !video.ended;
        video.addEventListener('loadedmetadata', () => {
          if (time > 0 && time < video.duration) video.currentTime = time;
          if (playing) video.play().catch(() => {});
        }, {once:true});
        video.src = result.url;
        return;
      }
      if (result.status !== 'processing') throw new Error('无法转换此视频附件');
      retry = false;
      await new Promise(resolve => setTimeout(resolve, delay));
      delay = Math.min(delay * 2, 8000);
    }
  } catch (error) {
    status.textContent = error.message;
    button.hidden = false;
  } finally {
    delete video.dataset.preparing;
  }
}

for (const container of [$('#reviewComments'), $('#publicAssets')]) {
  container.addEventListener('loadedmetadata', event => {
    const video = event.target;
    if (video.matches?.('.comment-attachment-video') && video.getAttribute('src') === video.dataset.original &&
        !video.videoWidth) prepareCommentVideo(video);
  }, true);
  container.addEventListener('error', event => {
    const video = event.target;
    if (!video.matches?.('.comment-attachment-video')) return;
    if (video.getAttribute('src') === video.dataset.original && [3, 4].includes(video.error?.code)) {
      prepareCommentVideo(video);
    } else {
      $('.attachment-playback-status', video.parentElement).textContent = '视频暂时无法播放';
      $('[data-retry-comment-video]', video.parentElement).hidden = false;
    }
  }, true);
  container.addEventListener('click', event => {
    const retry = event.target.closest('[data-retry-comment-video]');
    if (!retry) return;
    const video = $('video', retry.parentElement);
    if (video.error?.code === 2) {
      retry.hidden = true;
      $('.attachment-playback-status', video.parentElement).textContent = '';
      video.load();
    } else {
      prepareCommentVideo(video, true);
    }
  });
}

async function uploadCommentAttachment(url, file, uploadKey, shareAccessCode = '') {
  const headers = { 'X-Filename': encodeURIComponent(file.name), 'X-Attachment-Key': uploadKey };
  if (!state.publicMode && state.token) headers.Authorization = `Bearer ${state.token}`;
  if (shareAccessCode) headers['X-Share-Access-Code'] = shareAccessCode;
  const csrf = document.cookie.split('; ').find(item => item.startsWith('nas_ai_csrf='))?.split('=').slice(1).join('=');
  if (csrf) headers['X-CSRF-Token'] = decodeURIComponent(csrf);
  if (state.publicMode) return guestRequest(url, {headers, body: file});
  const response = await fetch(url, { method: 'POST', headers, body: file });
  if (!response.ok) {
    let detail = `附件上传失败 (${response.status})`;
    try { detail = (await response.json()).detail || detail; } catch {}
    throw new Error(detail);
  }
  return response.json();
}

// Keep only file descriptors in the tab session. A reload asks the author to
// select the local file again and reuses its original upload receipt.
const attachmentStorage = 'nasAiReviewAttachmentRetries.v1';
const pendingAttachments = new Map();
try {
  for (const item of JSON.parse(sessionStorage.getItem(attachmentStorage) || '[]')) {
    if (/^[0-9a-f]{32}$/.test(item.key) && Number.isInteger(item.commentId)) {
      pendingAttachments.set(item.key, {...item, file: null, error: '请重新选择此文件'});
    }
  }
} catch {}
function saveAttachmentRetries() {
  try {
    const items = [...pendingAttachments.values()].map(({key, name, size, commentId, assetId, scope}) =>
      ({key, name, size, commentId, assetId, scope}));
    if (items.length) sessionStorage.setItem(attachmentStorage, JSON.stringify(items));
    else sessionStorage.removeItem(attachmentStorage);
  } catch { /* Files still remain available in this page if storage is full. */ }
}

function attachmentScope(share = state.publicShareData?.share) {
  return state.publicMode ? 'share-' + share?.id : 'member-' + (state.user?.id ?? state.user?.username ?? '');
}

function uploadRows(commentId, scope) {
  const items = [...pendingAttachments.values()].filter(item => item.commentId === commentId && item.scope === scope);
  return items.map(item => {
    const name = esc(item.name);
    const action = !item.error ? '' : item.file
      ? `<button type="button" class="secondary" data-retry-attachment="${item.key}" aria-label="重试 ${name}">重试</button>`
      : `<label class="attachment-reselect">选择文件<input type="file" data-pick-attachment="${item.key}" aria-label="重新选择 ${name}"></label>`;
    return `<div class="attachment-upload-row"><span><b>${name}</b> · ${esc(item.error || item.progress || '等待上传')}</span>
      ${action}${item.error ? `<button type="button" class="secondary" data-drop-attachment="${item.key}" aria-label="放弃补传 ${name}">放弃补传</button>` : ''}</div>`;
  }).join('');
}

function confirmUploadedFiles(comments, scope) {
  if (!pendingAttachments.size) return;
  // The server may have committed a file before its response reached this tab.
  let changed = false;
  for (const comment of comments) {
    for (const file of comment.attachments || []) {
      const item = pendingAttachments.get(file.upload_id);
      if (item && item.scope === scope && item.commentId === comment.id) {
        pendingAttachments.delete(item.key);
        changed = true;
      }
    }
  }
  if (changed) saveAttachmentRetries();
}

function commentUploadStatus(id, scope) {
  return `<div data-review-uploads="${id}" aria-live="polite">${uploadRows(id, scope)}</div>`;
}

function repaintUploads(id) {
  for (const box of $$('[data-review-uploads="' + id + '"]')) box.innerHTML = uploadRows(id, attachmentScope());
}

function submissionKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2,'0')).join('');
}

function queueCommentFiles(comment, files, scope) {
  const queued = files.map(file => {
    const key = submissionKey();
    const item = {key, file, name:file.name, size:file.size, commentId:comment.id, assetId:comment.asset_id, scope};
    pendingAttachments.set(key, item);
    return item;
  });
  if (queued.length) saveAttachmentRetries();
  return queued;
}

async function sendCommentFile(item) {
  if (!item.file || item.progress) return;
  if (item.scope !== attachmentScope()) {
    item.error = '请在原评论下重试';
    return;
  }
  item.progress = '正在上传';
  item.error = '';
  repaintUploads(item.commentId);
  const prefix = state.publicMode ? '/api/public/shares/' + location.pathname.split('/')[2] : '/api';
  try {
    const receipt = await uploadCommentAttachment(`${prefix}/comments/${item.commentId}/attachments`, item.file, item.key,
      state.publicMode ? state.publicAccessCode : '');
    if (!receipt) return;
    pendingAttachments.delete(item.key);
    saveAttachmentRetries();
  } catch (error) {
    item.error = error instanceof TypeError ? '连接中断' : error.message;
  } finally {
    item.progress = '';
    repaintUploads(item.commentId);
  }
}

const commentRefreshes = new Map();

function visibleCommentAsset(assetId) {
  return state.publicMode ? state.publicShareData?.assets.find(item => item.id === assetId)
    : state.currentAsset?.id === assetId ? state.currentAsset : null;
}

function displayCommentList(asset, sync = true) {
  if (!state.publicMode) return renderReviewComments();
  const card = $('[data-public-asset="' + asset.id + '"]');
  if (!card) return;
  $('.public-comment-list', card).innerHTML = publicComments(asset, state.publicVersionIds[asset.id], state.publicShareData.share);
  if (asset.comments.length) $('#publicReviewTools').hidden = $('#publicReviewFilters').hidden = false;
  renderPublicTimeline(card);
  renderPublicPins(card);
  if (sync) publicFind.sync();
}

function showSubmittedComment(comment) {
  commentRefreshes.delete(comment.asset_id);
  const asset = visibleCommentAsset(comment.asset_id);
  if (!asset) return;
  if (!asset.comments.some(item => item.id === comment.id)) asset.comments.push(comment);
  displayCommentList(asset);
}

async function refreshReviewCommentList(assetId, scope) {
  if (attachmentScope() !== scope) return;
  const request = Symbol();
  commentRefreshes.set(assetId, request);
  try {
    let snapshot, share;
    if (state.publicMode) {
      const data = await guestRequest('/api/public/shares/' + location.pathname.split('/')[2], {
        json: {access_code: state.publicAccessCode, asset_id: assetId},
      });
      if (!data) return;
      snapshot = data.assets[0];
      share = data.share;
    } else snapshot = await api('/api/assets/' + assetId);
    if (commentRefreshes.get(assetId) !== request || attachmentScope() !== scope) return;
    if (!snapshot) throw new Error('素材已移出当前审阅范围');
    confirmUploadedFiles(snapshot.comments, scope);
    const asset = visibleCommentAsset(assetId);
    if (!asset) return;
    asset.comments = snapshot.comments;
    if (share && share.can_comment !== state.publicShareData.share.can_comment) {
      await loadPublicShare(state.publicAccessCode);
    } else {
      if (!state.publicMode) asset.access_role = snapshot.access_role;
      displayCommentList(asset);
    }
  } finally {
    if (commentRefreshes.get(assetId) === request) commentRefreshes.delete(assetId);
  }
}

async function finishCommentUploads(comment, files, scope) {
  const queued = queueCommentFiles(comment, files, scope);
  showSubmittedComment(comment);
  for (const item of queued) await sendCommentFile(item);
  if (attachmentScope() !== scope) return;
  let listUnavailable = false;
  try { await refreshReviewCommentList(comment.asset_id, scope); }
  catch { listUnavailable = true; }
  if (attachmentScope() !== scope) return;
  const failed = queued.filter(item => pendingAttachments.has(item.key)).length;
  const filteredOut = state.publicMode
    ? (comment.version_id == null || state.publicVersionIds[comment.asset_id] === comment.version_id) &&
      !$(`[data-public-review="${comment.parent_id || comment.id}"]`)
    : state.currentAsset?.id === comment.asset_id &&
    (comment.version_id == null || state.currentVersionId === comment.version_id) &&
    !$('#reviewComments [data-review-comment="' + comment.id + '"]');
  if (failed && filteredOut && state.publicMode) {
    publicFind.clear();
    $('#publicCommentStatus').value = 'all';
    refreshPublicThreads();
  } else if (failed && filteredOut) {
    reviewFind.clear();
    $('#reviewCommentStatus').value = 'all';
    $('#reviewCommentScope').value = 'all';
    renderReviewComments();
  }
  if (failed) toast(`意见已发布，${failed} 个附件可在原意见下补传`, true);
  else if (filteredOut && !listUnavailable) toast('意见已发布，当前筛选条件下不显示');
  else toast(listUnavailable ? '意见已发布，评论列表暂时无法刷新' : '审阅意见已发布', listUnavailable);
}

function commentThreads(comments, versionId) {
  const shown = comments.filter(item => item.version_id == null || Number(item.version_id) === Number(versionId));
  const replies = new Map();
  for (const item of shown) {
    if (!item.parent_id) continue;
    if (!replies.has(item.parent_id)) replies.set(item.parent_id, []);
    replies.get(item.parent_id).push(item);
  }
  return shown.filter(item => !item.parent_id).map(item => ({...item, replies: replies.get(item.id) || []}));
}

function reviewCommentAuthor(comment) {
  return comment.display_name || comment.guest_name || '成员';
}

function mediaFrame(stage) {
  const media = $(':scope > img, :scope > video', stage);
  const width = media?.videoWidth || media?.naturalWidth;
  const height = media?.videoHeight || media?.naturalHeight;
  if (!media || !width || !height) return null;
  const rect = media.getBoundingClientRect();
  const scale = Math.min(rect.width / width, rect.height / height);
  const contentWidth = width * scale;
  const contentHeight = height * scale;
  return { left: rect.left + (rect.width - contentWidth) / 2, top: rect.top + (rect.height - contentHeight) / 2,
    width: contentWidth, height: contentHeight, media };
}

function pointOnFrame(stage, event) {
  const frame = mediaFrame(stage);
  if (!frame?.width || !frame.height) return null;
  const x = (event.clientX - frame.left) / frame.width;
  const y = (event.clientY - frame.top) / frame.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return null;
  return {x: Number(x.toFixed(5)), y: Number(y.toFixed(5))};
}

function renderCommentPins(stage, items, draft = null) {
  const layer = $('.comment-pin-layer', stage);
  if (!layer) return;
  const frame = mediaFrame(stage);
  layer.hidden = !frame?.width || !frame.height;
  if (layer.hidden) return;
  const bounds = stage.getBoundingClientRect();
  Object.assign(layer.style, {left: (frame.left - bounds.left) + 'px', top: (frame.top - bounds.top) + 'px',
    width: frame.width + 'px', height: frame.height + 'px'});
  const current = annotationPlaybackTime(frame.media);
  const visible = items.filter(item => item.x != null && item.y != null && commentAtPlaybackTime(item, current));
  const markup = visible.map(item => `<button type="button" class="comment-pin${layer.highlightedComment === item.id ? ' highlighted' : ''}" data-focus-comment="${item.id}" style="left:${100 * item.x}%;top:${100 * item.y}%" aria-label="查看 ${esc(reviewCommentAuthor(item))} 的画面标记"></button>`).join('') +
    (draft ? `<span class="comment-pin pending" style="left:${100 * draft.x}%;top:${100 * draft.y}%"></span>` : '');
  if (layer.pinMarkup !== markup) {
    layer.pinMarkup = markup;
    layer.innerHTML = markup;
  }
}

function renderReviewPins() {
  if (!state.currentAsset) return;
  const threads = filteredReviewThreads();
  renderCommentPins($('#reviewCanvas'), threads, state.reviewAnchor);
  renderAnnotations(threads);
}

// Redo belongs to the exact draft, including a guest form parked on another version.
const undoneStrokes = new WeakMap();

function drawingTools(guest) {
  return `<div class="review-ink" role="group" aria-label="调整画笔" hidden>
    <input type="color" aria-label="画笔颜色" title="画笔颜色" value="#ffcc57">
    <button type="button" class="secondary" data-ink="undo" aria-label="撤销上一笔" title="撤销上一笔">撤销</button>
    <button type="button" class="secondary" data-ink="redo" aria-label="重做上一笔" title="重做上一笔">重做</button>
    ${guest ? '<button type="button" class="secondary" data-ink="clear">清除画笔</button>' : ''}
  </div>`;
}

$('#toggleDraw').insertAdjacentHTML('afterend', drawingTools(false));

function syncDrawingTools(form = null) {
  const host = form || $('.review-transport');
  const tools = $('.review-ink', host);
  const toggle = $(form ? '[data-public-draw]' : '#toggleDraw', host);
  const strokes = form ? (form.draftDrawing || []) : state.annotationStrokes;
  const redo = undoneStrokes.get(strokes);
  const active = toggle.getAttribute('aria-pressed') === 'true';
  tools.hidden = toggle.hidden || (!active && !strokes.length && !redo?.length);
  $('[data-ink="undo"]', tools).disabled = !strokes.length;
  $('[data-ink="redo"]', tools).disabled = !redo?.length;
  $('[data-ink="clear"], #clearDrawing', host).disabled = !strokes.length;
}

function setReviewDrawingMode(active) {
  state.drawingActive = active;
  $('#toggleDraw').setAttribute('aria-pressed', String(active));
  $('#toggleDraw').classList.toggle('active', active);
  $('#annotationLayer')?.classList.toggle('drawing', active);
  if (!active) $('#reviewCanvas').activeStroke = null;
  syncDrawingTools();
}

function setReviewAnchorMode(active) {
  state.placingReviewAnchor = active;
  $('#toggleAnchor').setAttribute('aria-pressed', String(active));
  $('#toggleAnchor').textContent = active ? '取消选点' : '标记画面位置';
  $('#reviewCanvas').classList.toggle('placing-pin', active);
}

// Keep the actual file input with its version. Drafts live only in this asset's open review.
const emptyTeamForm = $('#reviewCommentForm').cloneNode(true);
const teamDrafts = new Map();

function resetTeamDrafts() {
  teamDrafts.clear();
  $('#reviewCommentForm').replaceWith(emptyTeamForm.cloneNode(true));
  state.annotationStrokes = [];
  state.reviewReply = state.reviewAnchor = null;
  state.reviewReplyPreviousVisibility = false;
  setReviewDrawingMode(false);
}

function switchTeamDraft(assetId, versionId) {
  const form = $('#reviewCommentForm');
  const previousId = form.reviewDraftVersion;
  if (form.reviewDraftAsset !== assetId) teamDrafts.clear();
  else if (previousId === versionId) return null;
  else {
    const fields = form.elements;
    const strokes = state.annotationStrokes;
    if (fields.body.value || fields.attachments.files.length || fields.external.checked ||
        fields.time_start.value || fields.time_end.value || state.reviewReply || state.reviewAnchor ||
        strokes.length || undoneStrokes.get(strokes)?.length) {
      teamDrafts.set(previousId, {
        form, strokes, reply:state.reviewReply, anchor:state.reviewAnchor,
        visibility:state.reviewReplyPreviousVisibility, time:reviewMedia()?.currentTime,
      });
    }
  }
  const draft = teamDrafts.get(versionId);
  teamDrafts.delete(versionId);
  const next = draft?.form || emptyTeamForm.cloneNode(true);
  next.reviewDraftAsset = assetId;
  next.reviewDraftVersion = versionId;
  next.hidden = form.hidden;
  form.replaceWith(next);
  state.annotationStrokes = draft?.strokes || [];
  state.reviewReply = draft?.reply || null;
  state.reviewAnchor = draft?.anchor || null;
  state.reviewReplyPreviousVisibility = draft?.visibility || false;
  return draft?.time ?? null;
}

function setReviewReply(comment = null) {
  const form = $('#reviewCommentForm');
  if (comment && !state.reviewReply) state.reviewReplyPreviousVisibility = form.elements.external.checked;
  if (!comment && state.reviewReply) form.elements.external.checked = state.reviewReplyPreviousVisibility;
  state.reviewReply = comment;
  $('#reviewReplyContext').textContent = comment ? `回复 ${reviewCommentAuthor(comment)} · ${comment.visibility === 'external' ? '外部可见' : '团队内部'}` : '';
  $('#clearReviewReply').hidden = !comment;
  form.elements.external.disabled = Boolean(comment);
  for (const field of ['time_start', 'time_end']) form.elements[field].disabled = Boolean(comment);
  if (comment) {
    state.annotationStrokes = [];
    setReviewDrawingMode(false);
    setReviewAnchorMode(false);
    state.reviewAnchor = null;
    $('#clearReviewAnchor').hidden = true;
    form.elements.external.checked = comment.visibility === 'external';
    renderReviewPins();
  }
}

// Searching a reply or an attachment keeps the complete conversation and its frame.
function reviewFindBar(host, guest) {
  const label = guest ? '在已显示素材中搜索意见' : '搜索意见、回复、姓名或附件名';
  host.innerHTML = `<input type="search" aria-label="${label}" placeholder="${label}" title="搜索意见、回复、姓名或附件名" maxlength="120" autocomplete="off">
    <span role="status"></span>
    <button type="button" class="secondary" aria-label="上一条意见" title="上一条意见（Shift + Enter）">↑</button>
    <button type="button" class="secondary" aria-label="下一条意见" title="下一条意见（Enter）">↓</button>`;
  const input = $('input', host);
  const counter = $('span', host);
  const [prev, next] = $$('button', host);
  const entries = () => guest ? $$('#publicAssets [data-public-asset]:not([hidden]) [data-public-review]')
    : $$('#reviewComments > [data-review-comment]');
  const focused = row => row.classList.contains('linked-comment') || !!row.querySelector('.linked-comment');
  function sync(selected = null) {
    const rows = entries();
    if (selected) {
      for (const row of $$('.linked-comment', $(guest ? '#publicAssets' : '#reviewComments'))) {
        row.classList.remove('linked-comment');
      }
      selected.classList.add('linked-comment');
    }
    const index = rows.findIndex(focused);
    prev.disabled = next.disabled = !rows.length;
    counter.textContent = index >= 0 ? `${index + 1}/${rows.length}` : `${rows.length} 条`;
  }
  function jump(step) {
    const rows = entries();
    if (!rows.length) return;
    const i = rows.findIndex(focused);
    const start = i < 0 && step < 0 ? 0 : i;
    const row = rows[(start + step + rows.length) % rows.length];
    if (guest) jumpPublicComment(row.closest('[data-public-asset]'), Number(row.dataset.publicReview), true);
    else jumpTeamComment(Number(row.dataset.reviewComment), true);
  }
  prev.onclick = () => jump(-1);
  next.onclick = () => jump(1);
  const refresh = () => guest ? refreshPublicThreads() : renderReviewComments();
  input.oninput = event => { if (!event.isComposing) refresh(); };
  input.oncompositionend = refresh;
  input.onkeydown = event => {
    if (event.isComposing) {event.stopPropagation(); return;}
    if (event.key === 'Enter') {
      event.preventDefault();
      jump(event.shiftKey ? -1 : 1);
    } else if (event.key === 'Escape' && input.value) {
      event.preventDefault();
      event.stopPropagation();
      input.value = '';
      refresh();
    }
  };
  function matching(items) {
    const query = input.value.trim().toLowerCase();
    if (!query) return items;
    const match = comment => [comment.body, reviewCommentAuthor(comment),
      ...(comment.attachments || []).map(file => file.original_name || file.name)]
      .some(value => value?.toLowerCase().includes(query));
    return items.filter(thread => match(thread) || thread.replies.some(match));
  }
  return {sync, matching, clear() { input.value = ''; }, get query() {return input.value.trim();}};
}

const reviewFind = reviewFindBar($('#reviewCommentFind'), false);
const publicFind = reviewFindBar($('#publicCommentFind'), true);

function matchesReviewScope(item, scope, status) {
  return (scope === 'all' || item.visibility === scope) &&
    (status === 'all' || Boolean(item.resolved) === (status === 'resolved'));
}

function filteredReviewThreads() {
  const status = $('#reviewCommentStatus').value;
  const scope = $('#reviewCommentScope').value;
  const threads = commentThreads(state.currentAsset.comments, state.currentVersionId);
  return reviewFind.matching(threads.filter(item => matchesReviewScope(item, scope, status)));
}

function sortCommentThreads(threads, sort) {
  return threads.sort((left, right) => {
    if (sort === 'time') return (left.time_start ?? -1) - (right.time_start ?? -1) || left.id - right.id;
    const order = left.created_at === right.created_at ? left.id - right.id : left.created_at < right.created_at ? -1 : 1;
    return sort === 'newest' ? -order : order;
  });
}

function renderReviewComments() {
  if (!state.currentAsset) return;
  confirmUploadedFiles(state.currentAsset.comments, attachmentScope());
  const threads = sortCommentThreads(filteredReviewThreads(), $('#reviewCommentSort').value);
  const manager = ['owner', 'manager'].includes(state.currentAsset.access_role);
  const canComment = manager || ['editor', 'reviewer'].includes(state.currentAsset.access_role);
  const itemMarkup = (item, isReply = false) => {
    const attachments = (item.attachments || []).map(file => commentAttachmentHtml(file, true)).join('');
    const canDelete = canComment && !item.replies?.length && (manager || (state.user?.username && item.username === state.user.username));
    const jumpLabel = commentJumpLabel(item);
    return `<article class="review-comment${isReply ? ' comment-reply' : ''}${item.resolved ? ' resolved' : ''}" data-review-comment="${item.id}">
      <div class="review-comment-head"><b>${esc(reviewCommentAuthor(item))}</b>${jumpLabel ? `<button type="button" class="secondary" data-jump-review-comment="${item.id}">${esc(jumpLabel)}</button>` : ''}</div>
      <p>${esc(item.body)}</p>${attachments ? `<div class="comment-attachments">${attachments}</div>` : ''}
      ${canComment ? commentUploadStatus(item.id, attachmentScope()) : ''}
      <div class="review-comment-foot"><span>${item.visibility === 'external' ? '外部可见' : '团队内部'} · ${esc(fmtTime(item.created_at))}</span><span>
        ${!isReply && canComment ? `<button type="button" data-reply-review="${item.id}">回复</button>
          <button type="button" data-resolve-comment="${item.id}" data-resolved="${item.resolved ? '1' : '0'}">${item.resolved ? '重新打开' : '标记解决'}</button>` : ''}
        <button type="button" data-copy-comment-link="${item.id}">复制链接</button>
        ${canDelete ? `<button type="button" data-delete-comment="${item.id}">删除</button>` : ''}
      </span></div>
      ${item.replies?.length ? `<div class="review-comment-replies">${item.replies.map(reply => itemMarkup(reply, true)).join('')}</div>` : ''}
    </article>`;
  };
  $('#reviewComments').innerHTML = threads.length ? threads.map(item => itemMarkup(item)).join('')
    : '<div class="empty-state compact"><b>暂无符合条件的审阅意见</b></div>';
  reviewFind.sync();
  renderReviewPins();
}

function jumpTeamComment(id, focusList) {
  const comment = state.currentAsset?.comments.find(item => item.id === id);
  if (!comment) return;
  const media = reviewMedia();
  if (media && comment.time_start != null) {
    media.pause();
    seekReviewTime(media, comment.time_start);
  }
  const layer = $('#reviewCanvas .comment-pin-layer');
  if (layer) layer.highlightedComment = id;
  renderReviewPins();
  const row = $(`[data-review-comment="${id}"]`);
  reviewFind.sync(row);
  if (focusList) {
    $('[data-review-tab="comments"]').click();
    row?.scrollIntoView({block:'nearest'});
  }
}

function openReviewExport(filtered = false) {
  const fields = $('#reviewExportForm').elements;
  const query = filtered ? reviewFind.query : '';
  const matches = query ? reviewFind.matching(commentThreads(state.currentAsset.comments, state.currentVersionId))
    .map(({id, visibility, resolved}) => ({id, visibility, resolved})) : null;
  state.reviewExportTarget = filtered ? {
    query, matches,
    project: state.currentAsset.project_id, asset: state.currentAsset.id, version: state.currentVersionId,
    number: state.currentAsset.versions.find(item => item.id === state.currentVersionId)?.version_number,
  } : null;
  fields.scope.value = filtered ? $('#reviewCommentScope').value : 'all';
  fields.status.value = filtered ? $('#reviewCommentStatus').value : 'all';
  fields.sort.value = filtered ? $('#reviewCommentSort').value : 'time';
  $('#reviewExportContext').hidden = !filtered;
  $('#reviewExportContext').textContent = query ? `仅导出当前版本中匹配“${query}”的讨论，保留整条回复。`
    : '仅导出当前素材版本的筛选结果。';
  fields.media_folder.value = '';
  fields.timeline_origin.value = 'manual';
  updateReviewExportFields();
  openModal($('#reviewExportModal'));
}

function updateReviewActions(version) {
  const canEdit = ['owner', 'manager', 'editor'].includes(state.currentAsset?.access_role);
  const timed = ['video', 'audio'].includes(version.kind);
  const compose = $('#reviewCommentForm');
  for (const field of [compose.elements.time_start, compose.elements.time_end]) {
    field.closest('label').hidden = !timed;
    if (!timed) field.value = '';
  }
  compose.elements.body.placeholder = timed ? '输入审阅意见，自动记录当前播放时间' : '输入审阅意见';
  const canAnnotate = ['image', 'video'].includes(version.kind) &&
    ['owner', 'manager', 'editor', 'reviewer'].includes(state.currentAsset?.access_role);
  $('.review-transport').hidden = !timed && !canAnnotate;
  for (const selector of ['#playPause', '#reviewTimecode']) $(selector).hidden = !timed;
  for (const selector of ['#stepBack', '#stepForward']) $(selector).hidden = version.kind !== 'video';
  for (const selector of ['#toggleAnchor', '#toggleDraw', '#clearDrawing']) $(selector).hidden = !canAnnotate;
  const proxyButton = $('#requestProxy');
  const proxyEligible = canEdit && ['video', 'audio'].includes(version.kind);
  proxyButton.hidden = !proxyEligible || Boolean(version.paired_frames);
  const pair = $('#pairCamera');
  pair.hidden = !['owner','manager'].includes(state.currentAsset?.access_role) || version.kind !== 'video' ||
    !/\.(r3d|xocn|mxf|crm|nev)$/i.test(version.file_name) || (version.proxy_status === 'ready' && !version.paired_frames);
  pair.textContent = version.paired_frames ? '已配对 '+version.paired_frames+' 帧 · 解除' : '配对审阅视频';
  proxyButton.disabled = version.proxy_status === 'processing';
  proxyButton.textContent = version.proxy_status === 'processing'
    ? '代理生成中'
    : version.proxy_status === 'ready'
      ? '重新生成代理'
      : version.proxy_status === 'error' ? '重试生成代理' : '生成代理';
  $('#openEditingProxy').hidden = !canEdit || version.kind !== 'video';
  const lookButton = $('#applyLook');
  lookButton.hidden = !canEdit || !['image', 'video'].includes(version.kind);
  lookButton.disabled = version.look_status === 'processing';
  lookButton.textContent = version.look_status === 'processing' ? 'LUT 生成中'
    : version.look_status === 'error' ? '重试 LUT 预览' : 'LUT 预览';
  $('#compareVersions').hidden = !comparisonGroup(version) || !state.currentAsset?.versions.some(v => v.id !== version.id && comparisonGroup(v) === comparisonGroup(version));
  $('#compareVersions').textContent = state.versionCompare ? '退出对比' : '版本对比';
}

const cameraForm = $('#cameraPairForm');
let cameraChoiceRequest = 0;
const cameraMovies = cameraForm.elements.candidate;
function switchCameraMovie() {
  const upload = cameraForm.elements.movie;
  upload.closest('label').hidden = Boolean(cameraMovies.value);
  upload.required = !cameraMovies.value;
  cameraForm.elements.confirmed.checked = false;
  $('#cameraPairNote').textContent = '';
}
cameraMovies.onchange = switchCameraMovie;
cameraForm.oninput = event => {
  if (event.target !== cameraForm.elements.confirmed) cameraForm.elements.confirmed.checked = false;
};

$('#pairCamera').onclick = async () => {
  const version = state.currentAsset?.versions.find(item => item.id === state.currentVersionId);
  if (!version) return;
  if (version.paired_frames) {
    const assetId = state.currentAsset.id;
    if (!await confirmDialog({title:'解除 V'+version.version_number+' 的审阅配对？', danger:true,
      body:'将删除这份审阅代理及其省流版本，保留原片和评论。已分享的链接可能暂时无法播放。已发出的短期云地址可能仍可用至过期。',
      confirmText:'确认解除配对'})) return;
    try {
      const result = await api('/api/asset-versions/'+version.id+'/camera-review?key='+encodeURIComponent(version.pair_key), {method:'DELETE'});
      if (state.currentAsset?.id === assetId && state.currentVersionId === version.id && $('#assetReviewModal').classList.contains('open'))
        await openAssetReview(assetId,null,{version:version.id});
      toast(result.cache_cleanup_pending ? '已解除配对，部分缓存未能删除' : '已解除审阅配对');
    } catch(error) { toast(error.message); }
    return;
  }
  cameraForm.reset();
  const request = ++cameraChoiceRequest;
  const sourceRate = Number(version.frame_rate);
  if (sourceRate > 0 && sourceRate <= 240) {
    const ntsc = [24000, 30000, 48000, 60000, 120000].find(n => Math.abs(sourceRate - n / 1001) < .0005);
    if (ntsc || Number.isInteger(sourceRate)) cameraForm.elements.fps.value = ntsc ? ntsc + '/1001' : sourceRate;
  }
  cameraMovies.replaceChildren(new Option('手动上传', ''));
  cameraMovies.closest('label').hidden = true;
  switchCameraMovie();
  cameraForm.dataset.version = version.id;
  $('#cameraPairVersion').textContent = 'V'+version.version_number+' · '+version.file_name;
  const hint = $('#cameraMovieHint');
  hint.textContent = '正在查找已入库的相机审阅视频…';
  openModal($('#cameraPairModal'));
  try {
    const matches = await api('/api/asset-versions/'+version.id+'/camera-review/candidates');
    if (request !== cameraChoiceRequest) return;
    for (const match of matches) {
      cameraMovies.add(new Option((match.location || '同目录')+' · '+match.name+' · '+fmtBytes(match.size), match.selection));
    }
    if (matches[0]?.source_frames && !cameraForm.elements.frames.value && !cameraForm.elements.confirmed.checked)
      cameraForm.elements.frames.value = matches[0].source_frames;
    cameraMovies.closest('label').hidden = !matches.length;
    hint.textContent = matches.length
      ? '可直接选用原片旁或相机代理目录中的视频。请核对镜头、帧数和起始时间码。'
      : '未找到可选视频。请手动上传，或将原片和代理目录一起扫描入库。';
  } catch (error) {
    if (request === cameraChoiceRequest) hint.textContent = '无法读取相机审阅视频，仍可手动上传。';
  }
};
cameraForm.onsubmit = async event => {
  event.preventDefault();
  const id = Number(cameraForm.dataset.version), assetId = state.currentAsset?.id;
  const note = $('#cameraPairNote'), submit = $('button[type=submit]',cameraForm);
  if (id !== state.currentVersionId || submit.disabled) return;
  const movie = cameraForm.elements.movie.files[0];
  const selection = cameraMovies.value;
  if (!selection && (!movie?.size || movie.size > 512*1024*1024 || !/\.(mov|mp4)$/i.test(movie.name))) {
    note.textContent = '请选择 512 MB 以内的 MOV 或 MP4';
    return;
  }
  let fps = cameraForm.elements.fps.value.trim();
  fps = ({'23.976':'24000/1001','29.97':'30000/1001','59.94':'60000/1001'})[fps] || fps;
  const frames = Number(cameraForm.elements.frames.value);
  const params = new URLSearchParams({fps,frames});
  const request = cameraChoiceRequest;
  const endpoint = '/api/asset-versions/'+id+'/camera-review';
  submit.disabled = true;
  cameraMovies.disabled = true;
  note.textContent = '正在校验并生成代理。关闭窗口不会取消已提交的任务。';
  try {
    if (selection) await api(endpoint+'/candidates', {
      method:'POST', body:JSON.stringify({selection,fps,frames,confirmed:cameraForm.elements.confirmed.checked}),
    });
    else await api(endpoint+'?'+params, {
      method:'POST',headers:{'Content-Type':'application/octet-stream'},body:movie,
    });
    if (request !== cameraChoiceRequest) return;
    closeModal($('#cameraPairModal'));
    if (state.currentVersionId === id && state.currentAsset?.id === assetId && $('#assetReviewModal').classList.contains('open'))
      await openAssetReview(assetId,null,{version:id});
    toast('审阅视频已配对');
  } catch(error) {
    if (request === cameraChoiceRequest) note.textContent = error.message;
  } finally { submit.disabled = false; cameraMovies.disabled = false; }
};

let editingProxyVersion = null;
let editingProxySequence = 0;
async function refreshEditingProxy(sequence = ++editingProxySequence) {
  const versionId = editingProxyVersion;
  const profile = $('#editingProxyProfile').value;
  try {
    const info = await api(`/api/asset-versions/${versionId}/editing-proxy?profile=${profile}`);
    if (sequence !== editingProxySequence || !$('#editingProxyModal').classList.contains('open')) return;
    const active = ['pending','running'].includes(info.task?.status);
    $('#generateEditingProxy').disabled = active;
    $('#generateEditingProxy').hidden = info.ready;
    $('#downloadEditingProxy').hidden = !info.ready;
    $('#clearEditingProxy').hidden = !info.ready;
    $('#publishEditingProxy').hidden = !info.ready || !info.can_write_sidecar;
    const m = info.manifest;
    const rate=m?.original.fps.split('/').map(Number);
    const fps=rate?Number((rate[0]/(rate[1]||1)).toFixed(2)):0;
    $('#editingProxyStatus').textContent = m
      ? `已校验 · ${fps} fps${m.original.timecode?.includes(';')?'（丢帧时间码）':''} · ${m.original.frames} 帧 · ${m.original.timecode || '原片无时间码'} · ${m.original.audio.map(a=>a.channels+' 声道').join(' / ') || '无音轨'} · ${fmtBytes(m.proxy_bytes)}${m.original.display_matrix ? ' · 已保留原片显示方向' : ''}`
      : active ? (info.task.message || '正在排队准备') : info.task?.status === 'failed' ? (info.task.error || '生成失败，可重试') : '尚未生成此分辨率的剪辑代理';
    if (active) setTimeout(()=>refreshEditingProxy(sequence), 2000);
  } catch (error) {
    if (sequence === editingProxySequence) $('#editingProxyStatus').textContent = error.message;
  }
}
$('#editingProxyProfile').addEventListener('change',()=>refreshEditingProxy());

function comparisonGroup(version) {
  if (!version) return '';
  if (version.kind === 'document' && /\.(pdf|docx|pptx|xlsx|cdr|indd|idml)$/i.test(version.file_name)) return 'pages';
  return ['image','video','audio'].includes(version.kind) ? version.kind : '';
}

async function toggleVersionCompare() {
  if (!state.currentAsset || !state.currentVersionId) return;
  if (state.versionCompare) return loadReviewVersion(state.currentVersionId);
  const current = state.currentAsset.versions.find(item => Number(item.id) === Number(state.currentVersionId));
  const other = state.currentAsset.versions.find(item => item.id !== current?.id && comparisonGroup(item) === comparisonGroup(current));
  if (!comparisonGroup(current) || !other) return toast('需要两个可预览的同类版本', true);
  await renderVersionComparison(other.id, current.id);
}

let versionCompareRequest = 0;
let reviewVersionRequest = 0;
async function renderVersionComparison(leftId, rightId) {
  const request = ++versionCompareRequest;
  const asset = state.currentAsset;
  const current = asset?.versions.find(item => item.id === rightId);
  const other = asset?.versions.find(item => item.id === leftId);
  const group = comparisonGroup(current);
  if (!current || !other || !group || comparisonGroup(other) !== group || leftId === rightId) return;
  reviewVersionRequest += 1;
  $('#reviewPlayback').hidden = true;
  state.versionCompare = true;
  disposeReviewViewer();
  const host = $('#reviewCanvas');
  $$('video, audio', host).forEach(media => media.pause());
  host.innerHTML = '<div class="viewer-loading">正在准备版本对比…</div>';
  $('#reviewFilmstrip').innerHTML = eipPreviewNote([current.file_name, other.file_name].find(name => /\.eip$/i.test(name || '')));
  $('#compareVersions').textContent = '退出对比';
  const active = () => request === versionCompareRequest && state.versionCompare && state.currentAsset === asset && $('#assetReviewModal').classList.contains('open');
  const prepare = async version => {
    const endpoint = '/api/asset-versions/' + version.id;
    if (group === 'pages') {
      const meta = await api(endpoint + '/pages');
      return {...version, kind: group, available: meta.available};
    }
    const ticket = await api(endpoint + '/ticket?variant=best&auto_prepare=true', {method:'POST'});
    if (ticket.preview_status) throw Error('版本预览尚未就绪，请等待代理准备完成后重试');
    return {...version, url:ticket.url};
  };
  try {
    const [left,right,tools] = await Promise.all([prepare(other),prepare(current),import('/assets/video-compare.js?v=3')]);
    if (!active()) return;
    reviewViewerDispose = tools.mountComparison(host, asset.versions.filter(v=>comparisonGroup(v) === group), left, right, {
      audio:audioPlayer, change:renderVersionComparison, onTime:updateReviewTimecode,
      pageImage:(v,n) => authenticatedBlobUrl('/api/asset-versions/'+v.id+'/pages?page='+n),
    });
  } catch (error) {
    if (!active()) return;
    host.innerHTML = `<div class="empty-state"><p>${esc(error.message)}</p><button type="button" class="secondary">重试对比</button></div>`;
    $('button',host).onclick = () => renderVersionComparison(leftId,rightId);
  }
}

async function loadReviewVersion(versionId, seekTime = null) {
  const asset = state.currentAsset;
  const version = asset?.versions.find(item => Number(item.id) === Number(versionId));
  if (!version) return;
  const request = ++reviewVersionRequest;
  const assetRequest = assetReviewRequest;
  const current = () => request === reviewVersionRequest && assetRequest === assetReviewRequest &&
    state.currentAsset === asset && state.currentVersionId === Number(version.id) &&
    !state.versionCompare && $('#assetReviewModal').classList.contains('open');
  const versionChanged = state.currentVersionId !== Number(version.id);
  state.currentVersionId = Number(version.id);
  $('#reviewPlayback').hidden = true;
  $('#searchReviewFrame').hidden = version.kind !== 'video';
  state.versionCompare = false;
  versionCompareRequest += 1;
  $$('#reviewCanvas video, #reviewCanvas audio').forEach(media => media.pause());
  if (versionChanged || !version.look_path) state.lookPreviewEnabled = false;
  const pairAction = $('#pairCamera');
  pairAction.disabled = !version.paired_frames;
  renderLookToggle(version);
  lookWatchRequest++;
  if (version.look_status === 'processing') watchReviewLook(asset, version.id);
  if (versionChanged) {
    const draftTime = switchTeamDraft(asset.id, state.currentVersionId);
    seekTime ??= draftTime;
  }
  updateReviewActions(version);
  setReviewDrawingMode(false);
  setReviewAnchorMode(false);
  $('#clearReviewAnchor').hidden = !state.reviewAnchor;
  $('#reviewVersionSelect').value = String(version.id);
  $('#reviewFilmstrip').innerHTML = eipPreviewNote(version.file_name);
  // 切换版本 / 素材前先释放上一个 3D 查看器的 WebGL 上下文
  disposeReviewViewer();
  $('#reviewCanvas').innerHTML = '<div class="viewer-loading">正在安全读取素材…</div><svg id="annotationLayer" viewBox="0 0 1000 1000" preserveAspectRatio="none"></svg><div class="comment-pin-layer" hidden></div><span class="review-watermark" id="reviewWatermark" hidden></span>';
  // Keep the selected version, visible comments and export target in sync even while the preview loads.
  if (versionChanged) renderReviewComments();
  try {
    const variant = state.lookPreviewEnabled && version.look_path ? 'look' : 'best';
    const ticket = await api(`/api/asset-versions/${version.id}/ticket?variant=${variant}&include_document_preview=true&auto_prepare=true`, { method: 'POST' });
    if (!current()) return;
    if (ticket.preview_status !== 'processing') {
      pairAction.disabled = false;
      if (ticket.variant === 'proxy' && !version.paired_frames) pairAction.hidden = true;
    }
    if (ticket.preview_status === 'processing') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', '<div class="empty-state"><b>正在准备预览</b><p>完成后将自动显示，可在任务中心查看进度。</p></div>');
      liveOption($('#reviewCanvas'), ticket, () => { if (current()) loadReviewVersion(version.id, seekTime); });
      watchAutomaticPreview(asset, Number(version.id), seekTime, current).catch(error => {
        if (current()) toast(error.message, true);
      }).finally(() => { if (current()) pairAction.disabled = false; });
    } else if (ticket.preview_status === 'error') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', '<div class="empty-state"><b>预览生成失败</b><p>请到任务中心查看原因并重试。</p></div>');
    } else if (ticket.page_preview) {
      const panel = document.createElement('div');
      panel.className = 'review-document';
      panel.innerHTML = '<div class="review-sheet"></div><div class="review-pages"></div>';
      $('#reviewCanvas').prepend(panel);
      const stage = $('.review-sheet', panel);
      const infoUrl = `/api/asset-versions/${version.id}/pages`;
      reviewViewerDispose = bindDocumentPages({
        name: version.file_name, stage, bar: $('.review-pages', panel), infoUrl, current,
        match: Number(version.size) > 64 * 1024 * 1024 ? 1 : null,
        pageUrl: n => infoUrl + '?page=' + n,
        original: n => { stage.innerHTML = layoutPreviewMarkup(ticket.url + (n ? '#page=' + n : ''), version.file_name); },
        onSimilar: async (n, url) => {
          try {
            const reference = await (await fetch(url)).blob();
            if (!current()) return;
            closeReview();
            prepareVisualSearch();
            await runVisualSearch(reference, {kind: 'visual', label: '按文档第 ' + n + ' 页找相似'});
          } catch (error) { toast(error.message, true); }
        }
      });
    } else if (ticket.variant === 'office') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', layoutPreviewMarkup(ticket.url, version.file_name));
    } else if (MODEL_PREVIEW_PATTERN.test(version.file_name || '') && Number(version.size || 0) <= 80 * 1024 * 1024) {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', modelPreviewMarkup());
      const modelCanvas = $('.model-review-canvas', $('#reviewCanvas'));
      const mountViewer = await modelPreviewLoader(version.file_name);
      if (!current() || !modelCanvas.isConnected) return;
      const disposeViewer = await mountViewer(modelCanvas, ticket.url, version.file_name);
      // 挂载期间弹窗可能已关闭或又切了版本：画布已不在 DOM 时立即释放，不占用上下文
      if (current() && modelCanvas.isConnected) reviewViewerDispose = disposeViewer;
      else { disposeViewer(); return; }
    } else if (version.kind === 'image' || ticket.variant === 'design') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', `<img src="${esc(ticket.url)}" alt="${esc(version.file_name)}">`);
    } else if (version.kind === 'video' && ticket.variant === 'original' && /\.(mxf|braw|r3d|xocn|dnxhd|dnxhr)$/i.test(version.file_name || '')) {
      const format = version.file_name.split('.').pop().toUpperCase();
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', `<div class="empty-state"><b>${format} 需要先转码</b><p>生成代理媒体后即可在浏览器预览。</p></div>`);
    } else if (version.kind === 'video') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', `<video controls preload="metadata" src="${esc(ticket.url)}"></video>`);
    } else if (version.kind === 'audio') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', audioPlayer(ticket.url));
    } else if (version.mime_type === 'application/pdf') {
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', layoutPreviewMarkup(ticket.url, version.file_name));
    } else {
      const linkLine = version.kind === 'document' && version.mime_type === 'text/plain' &&
        (state.currentAsset.description || '').startsWith('网页链接：');
      let link = '';
      if (linkLine) {
        try {
          const url = new URL(state.currentAsset.description.slice('网页链接：'.length).split('\n', 1)[0]);
          if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) {
            link = `<a class="secondary" href="${esc(url.href)}" target="_blank" rel="noopener noreferrer">打开网页 · ${esc(url.hostname)}</a>`;
          }
        } catch {}
      }
      const body = !link && ticket.document_preview
        ? renderDocumentPreview(ticket.document_preview, ticket.url)
        : `<div class="generic-preview">${icon('document')}<p>${esc(version.file_name)}</p>${link}</div>`;
      $('#reviewCanvas').insertAdjacentHTML('afterbegin', body);
    }
    $('.viewer-loading', $('#reviewCanvas'))?.remove();
    renderReviewPins();
    const media = reviewMedia();
    if (media) {
      media.addEventListener('timeupdate', updateReviewTimecode);
      seekReviewTime(media, seekTime);
      if (variant === 'best' && media.matches('video')) {
        bindPlaybackQuality($('#reviewPlayback'), media, ticket, `/api/asset-versions/${version.id}`, current);
      }
    }
    const artifacts = [];
    if (version.filmstrip_path) artifacts.push('filmstrip');
    if (version.kind !== 'audio' && version.waveform_path) artifacts.push('waveform');
    let artifactUrl = '';
    for (const variant of artifacts) {
      try {
        const artifact = await api(`/api/asset-versions/${version.id}/ticket?variant=${variant}`, { method: 'POST' });
        artifactUrl = artifact.url;
        break;
      } catch {}
    }
    if (!current()) return;
    $('#reviewFilmstrip').innerHTML = eipPreviewNote(version.file_name) + (artifactUrl ? `<img src="${esc(artifactUrl)}" alt="媒体概览">` : '');
  } catch (error) {
    if (!current()) return;
    pairAction.disabled = false;
    disposeReviewViewer();
    $('#reviewCanvas').innerHTML = `<div class="empty-state"><b>素材暂时无法预览</b><p>${esc(error.message)}</p></div><svg id="annotationLayer" viewBox="0 0 1000 1000" preserveAspectRatio="none"></svg>`;
  }
  if (!current()) return;
  if (!versionChanged) renderReviewComments();
}

function renderLookToggle(version) {
  $('#toggleLookPreview').hidden = !version.look_path;
  $('#toggleLookPreview').textContent = state.lookPreviewEnabled ? '查看原片' : `查看 ${version.look_name || 'LUT'}`;
}

let lookWatchRequest = 0;
async function watchReviewLook(asset, versionId) {
  const request = ++lookWatchRequest;
  const current = () => request === lookWatchRequest && state.currentAsset === asset &&
    state.currentVersionId === versionId && $('#assetReviewModal').classList.contains('open');
  let errors = 0;
  for (let attempt = 0; current(); attempt++) {
    await new Promise(resolve => setTimeout(resolve, Math.min(1000 + 500 * attempt, 10000)));
    if (!current()) return;
    let refreshed;
    try {
      refreshed = await api(`/api/assets/${asset.id}`);
    } catch (error) {
      if (!current()) return;
      if (++errors < 3) continue;
      toast('无法读取 LUT 进度，请重新打开素材查看', true);
      return;
    }
    if (!current()) return;
    errors = 0;
    const latest = refreshed.versions.find(item => item.id === versionId);
    const version = asset.versions.find(item => item.id === versionId);
    if (!latest || !version) return;
    if (latest.look_status === 'processing') continue;
    for (const key of ['look_status', 'look_path', 'look_name', 'look_error']) version[key] = latest[key];
    updateReviewActions(version);
    renderLookToggle(version);
    if (version.look_status === 'ready') {
      if (state.lookPreviewEnabled && !state.versionCompare) {
        await loadReviewVersion(versionId, reviewMedia()?.currentTime ?? null);
      }
      toast('LUT 预览已生成');
    } else {
      toast(version.look_status === 'error' ? 'LUT 预览失败，请检查调色表后重试' : 'LUT 预览已取消', true);
    }
    return;
  }
}

const reviewTagPicker = $('#reviewTagPicker');
const reviewTagSearch = $('#reviewTagSearch');
const reviewTagOptions = $('#reviewTagOptions');
let tagNextCursor = null;
let tagSearchRequest = 0;
let tagSearchTimer;
let pendingTagNames = new Set();
let tagWrites = Promise.resolve();
let tagAssignmentRevision = 0;

function canEditReviewTags() {
  return ['owner', 'manager', 'editor'].includes(state.currentAsset?.access_role);
}

function closeReviewTagPicker(returnFocus = false) {
  clearTimeout(tagSearchTimer);
  tagSearchRequest++;
  reviewTagPicker.hidden = true;
  $('#editReviewTags').setAttribute('aria-expanded', 'false');
  if (returnFocus) $('#editReviewTags').focus();
}

function renderAssignedTags() {
  const tags = state.currentAsset?.tags || [];
  const canEdit = canEditReviewTags();
  const applied = $('#reviewAssignedTags');
  const focusedName = document.activeElement?.dataset.removeTag;
  applied.replaceChildren();
  for (const name of tags) {
    const chip = document.createElement(canEdit ? 'button' : 'span');
    chip.className = 'applied-project-tag';
    chip.textContent = name;
    if (canEdit) {
      chip.type = 'button';
      chip.dataset.removeTag = name;
      chip.setAttribute('aria-label', '移除标签 ' + name);
      chip.setAttribute('aria-disabled', String(pendingTagNames.has(name)));
    }
    applied.append(chip);
  }
  if (!tags.length) applied.textContent = '暂无标签';
  $('#editReviewTags').hidden = !canEdit;
  if (focusedName && canEdit) {
    const next = [...applied.children].find(chip => chip.dataset.removeTag === focusedName);
    (next || $('#editReviewTags')).focus({preventScroll:true});
  }
}

function tagOption(name, key, selected, create = false) {
  const button = document.createElement('button');
  button.type = 'button';
  button.dataset.name = name;
  if (create) {
    button.dataset.create = 'true';
    button.textContent = '创建并添加“' + name + '”';
  } else {
    button.dataset.key = key;
    button.setAttribute('aria-label', name);
    button.setAttribute('aria-pressed', String(selected));
    button.textContent = name;
  }
  button.setAttribute('aria-disabled', String(pendingTagNames.has(name)));
  return button;
}

function syncAssignedOptions(assigned) {
  const keys = new Set(assigned.map(tag => tag.tag_key));
  for (const button of reviewTagOptions.querySelectorAll('[data-key]')) {
    button.setAttribute('aria-pressed', String(keys.has(button.dataset.key)));
  }
  state.currentAsset.tags = assigned.map(tag => tag.name);
  renderAssignedTags();
}

async function loadReviewTagOptions(after = '') {
  const assetId = state.currentAsset?.id;
  if (!assetId || reviewTagPicker.hidden) return;
  const request = ++tagSearchRequest;
  const revision = tagAssignmentRevision;
  const params = new URLSearchParams({q: reviewTagSearch.value, after});
  const more = $('#moreReviewTags');
  const fromMore = after && document.activeElement === more;
  more.setAttribute('aria-disabled', 'true');
  try {
    const data = await api(`/api/assets/${assetId}/tag-options?${params}`);
    if (request !== tagSearchRequest || assetId !== state.currentAsset?.id) return;
    if (revision !== tagAssignmentRevision) return loadReviewTagOptions(after);
    const restoreSearchFocus = !after && reviewTagOptions.contains(document.activeElement);
    if (!after) reviewTagOptions.replaceChildren();
    if (!after && data.new_name) reviewTagOptions.append(tagOption(data.new_name, '', false, true));
    const firstNew = reviewTagOptions.childElementCount;
    for (const item of data.items) reviewTagOptions.append(tagOption(item.name, item.tag_key, false));
    syncAssignedOptions(data.assigned);
    tagNextCursor = data.next_cursor;
    more.hidden = !tagNextCursor;
    $('#reviewTagHint').textContent = reviewTagOptions.childElementCount ? '' : '没有匹配的项目标签';
    if (restoreSearchFocus) reviewTagSearch.focus();
    if (fromMore && (document.activeElement === more || document.activeElement === document.body)) reviewTagOptions.children[firstNew]?.focus();
  } catch (error) {
    if (request === tagSearchRequest) $('#reviewTagHint').textContent = error.message;
  } finally {
    if (request === tagSearchRequest) more.setAttribute('aria-disabled', 'false');
  }
}

function setTagPending(name, pending) {
  for (const button of $$('#assetReviewTags button[data-name], #assetReviewTags button[data-remove-tag]')) {
    if ((button.dataset.name ?? button.dataset.removeTag) === name) {
      button.setAttribute('aria-disabled', String(pending));
    }
  }
}

function changeReviewTag(name, add, create = false) {
  const asset = state.currentAsset;
  if (!canEditReviewTags() || pendingTagNames.has(name)) return;
  const review = assetReviewRequest;
  pendingTagNames.add(name);
  setTagPending(name, true);
  // Accept consecutive selections immediately. Persist each delta in click order.
  tagWrites = tagWrites.then(async () => {
    try {
      await api(`/api/projects/${asset.project_id}/assets/batch`, {
        method: 'PATCH',
        body: JSON.stringify({asset_ids:[asset.id], [add ? 'add_tags' : 'remove_tags']:[name]}),
      });
      if (state.currentProjectId === asset.project_id) loadProjectAssets();
      if (state.currentAsset?.id !== asset.id) return;
      const visibleReview = assetReviewRequest;
      const current = await api(`/api/assets/${asset.id}/tag-options?limit=1`);
      if (visibleReview !== assetReviewRequest || state.currentAsset?.id !== asset.id) return;
      tagAssignmentRevision++;
      syncAssignedOptions(current.assigned);
      if (create) await loadReviewTagOptions();
    } catch (error) {
      if (review === assetReviewRequest) toast(error.message, true);
    } finally {
      if (review === assetReviewRequest) {
        pendingTagNames.delete(name);
        setTagPending(name, false);
      }
    }
  });
}

$('#editReviewTags').addEventListener('click', () => {
  if (!reviewTagPicker.hidden) return closeReviewTagPicker(true);
  reviewTagSearch.value = '';
  reviewTagOptions.replaceChildren();
  $('#moreReviewTags').hidden = true;
  $('#reviewTagHint').textContent = '';
  reviewTagPicker.hidden = false;
  $('#editReviewTags').setAttribute('aria-expanded', 'true');
  reviewTagSearch.focus();
  loadReviewTagOptions();
});
reviewTagSearch.addEventListener('input', () => {
  tagSearchRequest++;
  clearTimeout(tagSearchTimer);
  reviewTagOptions.replaceChildren();
  $('#moreReviewTags').hidden = true;
  $('#reviewTagHint').textContent = '';
  tagSearchTimer = setTimeout(() => loadReviewTagOptions(), 120);
});
reviewTagOptions.addEventListener('click', event => {
  const button = event.target.closest('button[data-name]');
  if (button) changeReviewTag(button.dataset.name, button.getAttribute('aria-pressed') !== 'true', Boolean(button.dataset.create));
});
$('#reviewAssignedTags').addEventListener('click', event => {
  const button = event.target.closest('[data-remove-tag]');
  if (button) changeReviewTag(button.dataset.removeTag, false);
});
$('#moreReviewTags').addEventListener('click', event => {
  if (tagNextCursor && event.currentTarget.getAttribute('aria-disabled') !== 'true') loadReviewTagOptions(tagNextCursor);
});
reviewTagPicker.addEventListener('keydown', event => {
  if (event.isComposing) return;
  if (event.key === 'Escape') {
    event.preventDefault(); event.stopPropagation(); closeReviewTagPicker(true);
    return;
  }
  const options = [...reviewTagOptions.children];
  if (!options.length) return;
  if (event.target === reviewTagSearch && event.key === 'Enter') {
    event.preventDefault(); options[0].click();
  } else if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
    event.preventDefault();
    const index = options.indexOf(event.target);
    const next = event.key === 'ArrowDown' ? (index + 1) % options.length : (index <= 0 ? options.length - 1 : index - 1);
    options[next].focus();
  }
});
document.addEventListener('click', event => {
  if (!reviewTagPicker.hidden && !event.target.closest('#assetReviewTags')) closeReviewTagPicker();
});

async function openAssetReview(assetId, seekTime = null, target = {}) {
  const request = ++assetReviewRequest;
  closeReviewTagPicker();
  $('#assetReviewTags').hidden = true;
  pendingTagNames = new Set();
  state.currentAsset = null;
  state.currentVersionId = null;
  $('#reviewCommentForm').hidden = true;
  $('#assetReviewModal').setAttribute('aria-busy', 'true');
  $('#assetQc').replaceChildren();
  disposeReviewViewer();
  $('#reviewCanvas').innerHTML = '<div class="viewer-loading">正在读取素材…</div>';
  $('#reviewComments').replaceChildren();
  reviewFind.clear();
  openModal($('#assetReviewModal'));
  try {
    const asset = await api(`/api/assets/${assetId}`);
    if (request !== assetReviewRequest || !$('#assetReviewModal').classList.contains('open')) return;
    if (target.project && asset.project_id !== target.project) throw new Error('素材不属于链接指定的项目');
    const linkedComment = target.comment ? asset.comments.find(item => item.id === target.comment) : null;
    if (target.comment && !linkedComment) throw new Error('这条评论已移除或你没有访问权限');
    const linkedAnchor = linkedComment?.parent_id ? asset.comments.find(item => item.id === linkedComment.parent_id) : linkedComment;
    const requestedVersion = target.version || linkedComment?.version_id;
    if (requestedVersion && !asset.versions.some(item => item.id === requestedVersion)) throw new Error('这个素材版本已移除或你没有访问权限');
    if (linkedComment?.version_id && requestedVersion !== linkedComment.version_id) throw new Error('评论与素材版本不匹配');
    const details = Number(state.projectDetails?.project.id) === Number(asset.project_id)
      ? state.projectDetails : await api(`/api/projects/${asset.project_id}`);
    if (request !== assetReviewRequest || !$('#assetReviewModal').classList.contains('open')) return;
    details.folders = projectFolderTree(details.folders);
    state.projectDetails = details;
    state.currentAsset = asset;
    $('#reviewProjectName').textContent = asset.project_name;
    $('#reviewAssetTitle').textContent = asset.title;
    $('#reviewAssetStatus').textContent = assetStatusName(asset.status);
    $('#reviewVersionSelect').innerHTML = asset.versions.map(version => `<option value="${version.id}">V${version.version_number} · ${esc(version.label || version.file_name)}</option>`).join('');
    const detailForm = $('#assetDetailForm');
    detailForm.elements.title.value = asset.title;
    detailForm.elements.description.value = asset.description || '';
    detailForm.elements.rating.value = String(asset.rating || 0);
    const palette = $('#assetColorPalette');
    palette.replaceChildren();
    for (const [name, colors] of [['当前封面', asset.cover_colors], ['导入色板', asset.imported_colors ?? asset.colors]]) {
      const valid = (colors || []).filter(color => /^#[\da-f]{6}$/i.test(color));
      if (!valid.length) continue;
      const label = document.createElement('b');
      label.textContent = name;
      palette.append(label);
      for (const color of valid) {
        const swatch = document.createElement('span');
        swatch.style.setProperty('--asset-swatch', color);
        swatch.textContent = color;
        palette.append(swatch);
      }
    }
    palette.hidden = !palette.childElementCount;
    detailForm.elements.status.innerHTML = '<option value="">无状态</option>' + asset.statuses.map(item => `<option value="${esc(item.key)}">${esc(item.name)}</option>`).join('');
    detailForm.elements.status.value = asset.status;
    const assignable = asset.members.filter(item => item.enabled);
    detailForm.elements.assignee_id.innerHTML = '<option value="">未分配</option>' + assignable.map(item => `<option value="${item.id}">${esc(item.display_name)} · ${esc(projectRoleLabel(item.role))}</option>`).join('');
    // A team-wide project can retain an assignee whose explicit role was removed.
    if (asset.assignee_id && !assignable.some(item => item.id === asset.assignee_id)) {
      detailForm.elements.assignee_id.add(new Option(asset.assignee_name || '现有负责人', String(asset.assignee_id)));
    }
    detailForm.elements.assignee_id.value = asset.assignee_id || '';
    fillFolderSelect('#assetDetailForm [name=folder_id]', state.projectDetails?.folders || [], asset.folder_id);
    const canEdit = ['owner', 'manager', 'editor'].includes(asset.access_role);
    $('#openVersionModal').hidden = !canEdit;
    $('#manageReviewVersions').hidden = !canEdit;
    $('#shareReviewVersion').hidden = !['owner', 'manager'].includes(asset.access_role) ||
      Number(asset.project_id) !== Number(state.currentProjectId) || !$('#view-project').classList.contains('active');
    $('#assetReviewTags').hidden = false;
    renderAssignedTags();
    $('#assetDetailForm button').disabled = !canEdit;
    $('#assetDetailForm button').hidden = !canEdit;
    $$('#assetDetailForm input, #assetDetailForm textarea, #assetDetailForm select').forEach(element => { element.disabled = !canEdit; });
    const canComment = ['owner', 'manager', 'editor', 'reviewer'].includes(asset.access_role);
    $('#reviewCommentForm').hidden = !canComment;
    $('#toggleAnchor').hidden = !canComment;
    $('#toggleDraw').hidden = !canComment;
    $('#clearDrawing').hidden = !canComment;
    $('#assetReviewModal').removeAttribute('aria-busy');
    await loadReviewVersion(requestedVersion || asset.cover_version_id || asset.versions[0]?.id, linkedAnchor?.time_start ?? seekTime);
    if (request !== assetReviewRequest || state.currentAsset?.id !== asset.id) return;
    if (linkedComment) focusReviewComment(linkedComment);
    const qc = await api(`/api/assets/${asset.id}/qc`);
    if (request !== assetReviewRequest || state.currentAsset !== asset) return;
    $('#assetQc').innerHTML = qc.checks.map(item => `<div class="qc-check ${esc(item.level)}"><i></i><div><b>${esc(item.name)}</b><span>${esc(item.detail)}</span></div></div>`).join('');
  } catch (error) {
    if (request !== assetReviewRequest) return;
    toast(error.message, true);
    closeModal($('#assetReviewModal'));
  }
}

function stopLive(stage) {
  const player = stage?.querySelector('video[data-live-preview]');
  if (!player) return;
  player.remove();
  player.pause();
  player.removeAttribute('src');
  player.load();
}
function liveOption(stage, ticket, retry) {
  if (!ticket.stream_url) return;
  const box = $('.empty-state', stage);
  const button = document.createElement('button');
  button.className = 'secondary';
  button.textContent = '立即试看 · 边转边播';
  button.title = '从头播放，完整代理就绪后重新打开即可拖动进度';
  button.onclick = () => {
    const player = document.createElement('video');
    player.controls = player.playsInline = true;
    player.dataset.livePreview = 'true';
    player.src = ticket.stream_url;
    player.addEventListener('error', () => {
      if (!player.isConnected) return;
      player.remove();
      toast('即时预览不可用，正在检查完整代理', true);
      retry();
    }, {once:true});
    box.replaceWith(player);
    if (stage.id === 'reviewCanvas') player.addEventListener('timeupdate', updateReviewTimecode);
    player.play().catch(() => {});
  };
  box.append(button);
}

async function watchAutomaticPreview(asset, versionId, seekTime, current) {
  for (let attempt = 0; attempt < 120; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 2500));
    if (!current()) return;
    const ticket = await api(`/api/asset-versions/${versionId}/ticket?auto_prepare=true`, { method: 'POST' });
    if (!current()) return;
    if ($('#reviewCanvas [data-live-preview]')) return;
    if (ticket.preview_status === 'processing') continue;
    const refreshed = await api(`/api/assets/${asset.id}`);
    if (!current()) return;
    if ($('#reviewCanvas [data-live-preview]')) return;
    asset.versions = refreshed.versions;
    await loadReviewVersion(versionId, seekTime);
    return;
  }
}

async function watchReviewProxy(assetId, versionId) {
  for (let attempt = 0; attempt < 120; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 2500));
    if (state.currentAsset?.id !== assetId || state.currentVersionId !== versionId) return;
    const asset = await api(`/api/assets/${assetId}`);
    if (state.currentAsset?.id !== assetId || state.currentVersionId !== versionId) return;
    const version = asset.versions.find(item => item.id === versionId);
    if (!version || version.proxy_status === 'processing') continue;
    const index = state.currentAsset.versions.findIndex(item => item.id === versionId);
    if (index === -1) return;
    state.currentAsset.versions[index] = version;
    if (version.proxy_status === 'ready') {
      if (!reviewMedia() || reviewMedia().paused) await loadReviewVersion(versionId, reviewMedia()?.currentTime ?? null);
      else updateReviewActions(version);
      toast('代理画质已准备好');
    } else {
      updateReviewActions(version);
      toast(version.proxy_status === 'error' ? '代理生成失败，详情见任务中心' : '代理生成已中止', true);
    }
    return;
  }
}

function renderVersionManager() {
  const asset = state.currentAsset;
  if (!asset) return;
  $('#versionManagementList').innerHTML = asset.versions.map((version, index) => `
    <div class="version-management-row" data-managed-version="${version.id}" data-sortable-version>
      <span class="version-drag" title="拖动以调整顺序" aria-hidden="true">⠿</span><b>V${version.version_number} · ${esc(version.label || version.file_name)}${version.id === asset.cover_version_id ? ' · 当前' : ''}</b>
      <button class="secondary" data-version-action="up"${index === 0 ? ' disabled' : ''}>上移</button>
      <button class="secondary" data-version-action="down"${index === asset.versions.length - 1 ? ' disabled' : ''}>下移</button>
      <button class="secondary" data-version-action="rename">重命名</button>
      <button class="secondary" data-version-action="current"${version.id === asset.cover_version_id ? ' disabled' : ''}>设为当前</button>
      <button class="secondary" data-version-action="archive"${asset.versions.length === 1 ? ' disabled' : ''}>移出</button>
    </div>`).join('') + (asset.archived_versions?.length ? '<p class="muted">已移出的版本</p>' + asset.archived_versions.map(version => `
    <div class="version-management-row" data-managed-version="${version.id}">
      <b>V${version.version_number} · ${esc(version.label || version.file_name)}</b>
      <button class="secondary" data-version-action="restore">恢复</button>
    </div>`).join('') : '');
}

const versionList = $('#versionManagementList');
let versionDrag = null;

async function saveVersionOrder(asset, ids) {
  await api(`/api/assets/${asset.id}/version-order`, {method:'PUT', body:JSON.stringify({
    version_ids:ids, expected_order:asset.versions.map(version => version.id),
  })});
}

function clearVersionDrag() {
  versionDrag?.target?.classList.remove('version-drop-target');
  versionDrag = null;
}

function versionDropRow(event) {
  const row = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-sortable-version]');
  return row && versionList.contains(row) ? row : null;
}

versionList.addEventListener('pointerdown', event => {
  const handle = event.target.closest('.version-drag');
  if (!handle || !event.isPrimary || event.button !== 0 || versionList.inert) return;
  event.preventDefault();
  clearVersionDrag();
  versionDrag = {pointerId:event.pointerId, source:handle.closest('[data-managed-version]'), target:null};
  handle.setPointerCapture(event.pointerId);
});
versionList.addEventListener('pointermove', event => {
  if (versionDrag?.pointerId !== event.pointerId) return;
  const panel = versionList.closest('.modal-card');
  const bounds = panel.getBoundingClientRect();
  if (event.clientY > bounds.bottom - 36) panel.scrollBy(0, 16);
  if (event.clientY < bounds.top + 36) panel.scrollBy(0, -16);
  const row = versionDropRow(event);
  if (row === versionDrag.target) return;
  versionDrag.target?.classList.remove('version-drop-target');
  versionDrag.target = row;
  if (row !== versionDrag.source) row?.classList.add('version-drop-target');
});
versionList.addEventListener('pointercancel', clearVersionDrag);
versionList.addEventListener('lostpointercapture', clearVersionDrag);
versionList.addEventListener('pointerup', async event => {
  if (versionDrag?.pointerId !== event.pointerId) return;
  const source = versionDrag.source;
  const target = versionDropRow(event);
  clearVersionDrag();
  const asset = state.currentAsset;
  if (!asset || !target || source === target || !versionList.contains(source)) return;
  const ids = asset.versions.map(v => v.id);
  const from = ids.indexOf(Number(source.dataset.managedVersion));
  const to = ids.indexOf(Number(target.dataset.managedVersion));
  if (from < 0 || to < 0) return;
  ids.splice(to, 0, ids.splice(from, 1)[0]);
  versionList.inert = true;
  try {
    const selected = state.currentVersionId;
    await saveVersionOrder(asset, ids);
    await openAssetReview(asset.id, null, {version:selected});
    renderVersionManager();
  } catch (error) { toast(error.message, true); }
  finally { versionList.inert = false; }
});

$('#versionManagementList').addEventListener('click', async event => {
  const button = event.target.closest('[data-version-action]');
  const asset = state.currentAsset;
  if (!button || !asset) return;
  const versionId = Number(button.closest('[data-managed-version]').dataset.managedVersion);
  const action = button.dataset.versionAction;
  button.disabled = true;
  try {
    if (action === 'up' || action === 'down') {
      const ids = asset.versions.map(version => version.id);
      const index = ids.indexOf(versionId);
      const next = index + (action === 'up' ? -1 : 1);
      [ids[index], ids[next]] = [ids[next], ids[index]];
      await saveVersionOrder(asset, ids);
    } else {
      let changes;
      if (action === 'rename') {
        const old = asset.versions.find(version => version.id === versionId);
        const name = await openDialog({title: '重命名版本', label: '版本名称', input: true, value: old.label});
        if (!name?.trim() || name.trim() === old.label) return;
        changes = {label: name.trim()};
      } else if (action === 'current') {
        changes = {make_current: true};
      } else {
        changes = {archived: action === 'archive'};
      }
      await api(`/api/asset-versions/${versionId}`, {method: 'PATCH', body: JSON.stringify(changes)});
    }
    await openAssetReview(asset.id);
    renderVersionManager();
    if (state.currentProjectId === asset.project_id) await loadProjectWorkspace(asset.project_id, true);
  } catch (error) { toast(error.message, true); }
  finally { if (button.isConnected) button.disabled = false; }
});

const MEDIA_PAGE_SIZE = 50;
const mediaPickers = {
  asset: { request: 0, modal: '#addAssetModal' },
  version: { request: 0, modal: '#versionModal' },
};
let targetRequest = 0;
let addSession;

async function openAssetPicker(file = null) {
  const session = addSession = new Map();
  let projects;
  try { projects = await api('/api/projects'); }
  catch (error) { if (session === addSession) toast(error.message, true); return; }
  if (session !== addSession) return;
  const editable = projects.filter(project => ['owner', 'manager', 'editor'].includes(project.access_role));
  if (!editable.length && file) return openProjectCreator(false, file);
  if (!editable.length) return toast('暂无可编辑的项目，请联系项目管理员', true);
  const target = $('#assetTargetProject');
  target.replaceChildren(...editable.map(project => new Option(project.name, project.id)));
  if (editable.some(item => item.id === state.currentProjectId)) target.value = String(state.currentProjectId);
  $('#assetPickerForm').elements.q.value = '';
  openModal($('#addAssetModal'));
  refreshAssetTargetFolders();
  return loadMediaPage('asset', '', 0, file?.id);
}

function updateAddButtons() {
  const folder = $('#assetTargetFolder');
  const target = `${$('#assetTargetProject').value}:${folder.value}:`;
  $$('#assetPickerResults [data-add-picked-file]').forEach(button => {
    const status = addSession?.get(target + button.dataset.addPickedFile);
    button.disabled = folder.disabled || Boolean(status);
    button.textContent = status || '添加';
  });
}

let intakeRequest = 0;
let intakeEndpoint = '';

function resetNasIntake() {
  intakeRequest++;
  intakeEndpoint = '';
  $('#nasIntakeFiles').value = '';
  $('#nasIntakeStatus').textContent = '';
  $('#nasIntakeFields').hidden = true;
  $('#nasIntakeSubmit').disabled = true;
  $('#nasIntakeSubmit').textContent = '确认上传';
}

async function showNasIntake() {
  resetNasIntake();
  if (!$('#nasIntake').open || $('#nasIntake').hidden || !addSession) return;
  const request = intakeRequest;
  const target = $('#nasIntakePath');
  const base = `/api/projects/${$('#assetTargetProject').value}/nas`;
  const query = new URLSearchParams();
  if ($('#assetTargetFolder').value) query.set('folder_id', $('#assetTargetFolder').value);
  target.textContent = '正在检查 NAS 目录与写入权限…';
  try {
    const result = await api(`${base}/upload-target?${query}`);
    if (request !== intakeRequest) return;
    query.set('revision', result.revision);
    intakeEndpoint = `${base}/uploads?${query}`;
    target.textContent = `保存到 ${result.directory}`;
    $('#nasIntakeFields').hidden = false;
  } catch (error) {
    if (request === intakeRequest) target.textContent = error.message;
  }
}

function setIntakeBusy(busy) {
  for (const id of ['assetTargetProject', 'assetTargetFolder', 'nasIntakeFiles']) $('#' + id).disabled = busy;
  $('#nasIntake').toggleAttribute('data-busy', busy);
  updateAddButtons();
}

$('#nasIntake').addEventListener('toggle', () => {
  if (!$('#nasIntake').hasAttribute('data-busy')) showNasIntake();
});
$('#nasIntakeFiles').addEventListener('change', event => {
  const count = event.target.files.length;
  $('#nasIntakeStatus').textContent = '';
  $('#nasIntakeSubmit').disabled = !count;
  $('#nasIntakeSubmit').textContent = count ? `确认上传 ${count} 个文件` : '确认上传';
});
$('#nasIntakeSubmit').addEventListener('click', async event => {
  const files = Array.from($('#nasIntakeFiles').files);
  let endpoint = intakeEndpoint;
  const session = addSession;
  const folderId = $('#assetTargetFolder').value;
  if (!endpoint || !files.length || !addSession || event.currentTarget.disabled) return;
  const projectId = Number($('#assetTargetProject').value);
  const request = intakeRequest;
  const status = $('#nasIntakeStatus');
  const failures = [];
  event.currentTarget.disabled = true;
  setIntakeBusy(true);
  let saved = 0;
  try {
    for (const [index, file] of files.entries()) {
      if (request !== intakeRequest) break;
      const progress = ratio => {
        if (request === intakeRequest) status.textContent = `${index + 1}/${files.length} · ${file.name} · ${Math.round(ratio * 100)}%（关闭将停止后续文件）`;
      };
      progress(0);
      try {
        const result = await uploadOne(file, progress, endpoint);
        // The first file may have created subfolders. Bind the next file to their actual identities.
        const next = new URL(endpoint, location.origin);
        next.searchParams.set('revision', result.revision);
        endpoint = next.pathname + next.search;
        if (request === intakeRequest) intakeEndpoint = endpoint;
        session.set(`${projectId}:${folderId}:${result.file_id}`, '已添加');
        saved++;
      } catch (err) {
        failures.push(`${file.name} · ${err.message}`);
      }
    }
  } finally {
    if (request === intakeRequest) {
      status.textContent = [`已入库 ${saved} 个，未完成 ${failures.length} 个`, ...failures].join('\n');
      $('#nasIntakeFiles').value = '';
      $('#nasIntakeSubmit').textContent = '确认上传';
      setIntakeBusy(false);
      if (saved) {
        const {query, offset, fileId} = mediaPickers.asset;
        loadMediaPage('asset', query, offset, fileId);
      }
    }
    if (saved && state.currentProjectId === projectId && $('#view-project').classList.contains('active')) {
      await loadProjectWorkspace(projectId, true);
    }
  }
});

async function refreshAssetTargetFolders() {
  resetNasIntake();
  setIntakeBusy(false);
  $('#nasIntake').hidden = true;
  $('#nasIntake').open = false;
  const request = ++targetRequest;
  const projectId = Number($('#assetTargetProject').value);
  const folder = $('#assetTargetFolder');
  $('#retryAssetFolders').hidden = true;
  folder.disabled = true;
  folder.replaceChildren(new Option('正在读取文件夹…', ''));
  updateAddButtons();
  try {
    const current = projectId === state.currentProjectId;
    const details = current && state.projectDetails?.project.id === projectId
      ? state.projectDetails : await api(`/api/projects/${projectId}`);
    if (request !== targetRequest) return;
    const selected = current && details.folders.some(item => item.id === state.projectFolderId) ? state.projectFolderId : '';
    fillFolderSelect('#assetTargetFolder', projectFolderTree(details.folders), selected);
    $('#nasIntake').hidden = !isAdmin() || !details.nas?.bound;
    folder.disabled = false;
    updateAddButtons();
  } catch (error) {
    if (request !== targetRequest) return;
    folder.replaceChildren(new Option('读取失败，请重试', ''));
    $('#retryAssetFolders').hidden = false;
    toast(error.message, true);
  }
}

async function loadMediaPage(kind, query = '', offset = 0, fileId = null) {
  const picker = mediaPickers[kind];
  const request = ++picker.request;
  Object.assign(picker, { query, offset, fileId });
  const results = $(`#${kind}PickerResults`);
  const previous = $(`#${kind}PickerPrevious`);
  const next = $(`#${kind}PickerNext`);
  const retry = $(`#${kind}PickerRetry`);
  const status = $(`#${kind}PickerStatus`);
  const current = () => picker.request === request && $(picker.modal).classList.contains('open');
  previous.hidden = next.hidden = retry.hidden = true;
  status.textContent = '正在查找资料…';
  results.setAttribute('aria-busy', 'true');
  $$('img[data-thumbnail]', results).forEach(image => thumbnailObserver?.unobserve(image));
  results.replaceChildren();
  try {
    const params = new URLSearchParams({ q: query, limit: MEDIA_PAGE_SIZE, offset });
    if (fileId) params.set('file_id', fileId);
    const { items, total } = await api(`/api/project-media?${params}`);
    if (!current()) return;
    if (offset && offset >= total) {
      return loadMediaPage(kind, query, Math.max(0, Math.ceil(total / MEDIA_PAGE_SIZE) - 1) * MEDIA_PAGE_SIZE);
    }
    const selection = $('#versionForm').elements.file_id.value;
    results.innerHTML = items.map(item => {
      const path = `${item.library_name} / ${item.relative_path || item.name}`;
      const active = String(item.id) === selection;
      const action = kind === 'asset'
        ? `<button class="primary" type="button" data-add-picked-file="${item.id}">添加</button>`
        : `<button class="${active ? 'primary' : 'secondary'}" type="button" aria-pressed="${active}" data-version-file="${item.id}" data-version-name="${esc(path)}">${active ? '已选择' : '选择'}</button>`;
      return `<article class="asset-picker-row">${assetCardPreview({...item, file_id:item.id})}<div><b>${esc(item.name)}</b><small>${esc(path)} · ${fmtBytes(item.size)}</small></div>${action}</article>`;
    }).join('');
    results.scrollTop = 0;
    if (kind === 'asset') updateAddButtons();
    loadResultThumbnails(results);
    previous.hidden = !offset;
    next.hidden = offset + items.length >= total;
    status.textContent = total ? `第 ${fmtCount(offset + 1)}–${fmtCount(offset + items.length)} 项，共 ${fmtCount(total)} 项`
      : fileId ? '此文件已离线或无权访问' : query ? '没有匹配文件' : '可访问的资料来源中暂无文件';
  } catch (error) {
    if (!current()) return;
    status.textContent = `读取失败。${error.message}`;
    retry.hidden = false;
  } finally {
    if (current()) results.removeAttribute('aria-busy');
  }
}

for (const [kind, picker] of Object.entries(mediaPickers)) {
  $(`#${kind}PickerPrevious`).addEventListener('click', () => loadMediaPage(kind, picker.query, Math.max(0, picker.offset - MEDIA_PAGE_SIZE)));
  $(`#${kind}PickerNext`).addEventListener('click', () => loadMediaPage(kind, picker.query, picker.offset + MEDIA_PAGE_SIZE));
  $(`#${kind}PickerRetry`).addEventListener('click', () => loadMediaPage(kind, picker.query, picker.offset, picker.fileId));
}

const LOOK_PAGE_SIZE = 50;
let lookPickerRequest = 0;
let lookPickerSession = null;
let lookPickerOffset = 0;
let lookPickerQuery = '';

async function loadLookPickerResults(query = '', offset = 0) {
  const request = ++lookPickerRequest;
  const form = $('#lookForm');
  const results = $('#lookPickerResults');
  const previous = $('#lookPrevious');
  const next = $('#lookNext');
  const status = $('#lookPageStatus');
  lookPickerQuery = query;
  lookPickerOffset = offset;
  previous.hidden = next.hidden = true;
  status.textContent = '正在查找 LUT…';
  results.replaceChildren();
  try {
    const params = new URLSearchParams({ q: query, limit: LOOK_PAGE_SIZE, offset });
    const data = await api(`/api/look-files?${params}`);
    if (request !== lookPickerRequest) return;
    if (offset && offset >= data.total) {
      return loadLookPickerResults(query, Math.max(0, Math.ceil(data.total / LOOK_PAGE_SIZE) - 1) * LOOK_PAGE_SIZE);
    }
    const selected = form.elements.lut_file_id.value;
    results.innerHTML = data.items.map(item => {
      const path = `${item.library_name} / ${item.relative_path || item.name}`;
      const active = String(item.id) === selected;
      return `<article class="asset-picker-row"><span class="lut-file-icon">LUT</span><div><b>${esc(item.name)}</b><small>${esc(path)} · ${fmtBytes(item.size)}</small></div><button class="${active ? 'primary' : 'secondary'}" type="button" aria-pressed="${active}" data-look-file="${item.id}" data-look-name="${esc(path)}">${active ? '已选择' : '选择'}</button></article>`;
    }).join('');
    results.scrollTop = 0;
    previous.hidden = offset === 0;
    next.hidden = offset + data.items.length >= data.total;
    status.textContent = data.total ? `第 ${fmtCount(offset + 1)}–${fmtCount(offset + data.items.length)} 项，共 ${fmtCount(data.total)} 项`
      : query ? '没有匹配的 LUT 文件' : '可访问的资料来源中暂无 LUT 文件';
  } catch (error) {
    if (request === lookPickerRequest) status.textContent = `读取失败，请重新搜索。 ${error.message}`;
  }
}

function getShareFolderPaths(folders) {
  return new Map(folders.map(folder => [folder.id, folder.path]));
}

function renderShareFolderChoices(paths, currentFolderId) {
  const choices = [...paths].sort((a, b) => a[1].localeCompare(b[1], 'zh-CN'));
  $('#shareFolderChoices').innerHTML = choices.map(([id, path]) =>
    `<label class="check-row"><input type="checkbox" name="folder_ids" value="${id}" ${id === currentFolderId ? 'checked' : ''}><span>${esc(path)}</span></label>`).join('');
}

const SHARE_ASSET_PAGE_SIZE = 50;
let shareAssetRequest = 0;
let shareVersionRequest = 0;
let shareAssetTimer;
let shareAssetOffset = 0;
let shareAssetFolderPaths = new Map();

function shareAssetLabel(asset) {
  const parts = [asset.title];
  if (asset.file_name && asset.file_name !== asset.title) parts.push(asset.file_name);
  const folder = shareAssetFolderPaths.get(asset.folder_id);
  if (folder) parts.push(folder);
  return parts.join(' · ');
}

function showShareAssetChoice() {
  const select = $('#shareForm').elements.asset_id;
  const option = select.selectedOptions[0];
  const outside = option?.parentElement.tagName === 'OPTGROUP';
  const note = $('#shareAssetChoice');
  note.classList.toggle('outside-results', outside);
  note.hidden = !select.value;
  note.textContent = select.value ? `${outside ? '保留已选素材' : '当前交付'} · ${option.text}` : '';
}

async function loadShareAssetPage(offset = 0) {
  clearTimeout(shareAssetTimer);
  const request = ++shareAssetRequest;
  const projectId = state.currentProjectId;
  const fields = $('#shareForm').elements;
  if (!projectId || fields.scope.value !== 'asset') return;
  const status = $('#shareAssetPageStatus');
  const previous = $('#shareAssetPrevious');
  const next = $('#shareAssetNext');
  const retry = $('#shareAssetRetry');
  const query = $('#shareAssetSearch').value.trim();
  const select = fields.asset_id;
  const chosen = select.value ? new Option(select.selectedOptions[0].text, select.value, false, true) : null;
  const placeholder = () => new Option('请选择', '');
  select.replaceChildren(placeholder(), ...(chosen ? [chosen] : []));
  if (chosen) select.value = chosen.value;
  showShareAssetChoice();
  previous.hidden = next.hidden = retry.hidden = true;
  status.textContent = '正在读取素材…';
  shareAssetOffset = offset;
  const params = new URLSearchParams({ q: query, limit: SHARE_ASSET_PAGE_SIZE, offset });
  try {
    const page = await api(`/api/projects/${projectId}/assets?${params}`);
    if (request !== shareAssetRequest || projectId !== state.currentProjectId || fields.scope.value !== 'asset') return;
    if (offset && offset >= page.total) {
      return loadShareAssetPage(Math.max(0, Math.ceil(page.total / SHARE_ASSET_PAGE_SIZE) - 1) * SHARE_ASSET_PAGE_SIZE);
    }
    const selected = select.value;
    const options = page.items.map(asset => new Option(shareAssetLabel(asset), String(asset.id)));
    if (selected && !options.some(option => option.value === selected)) {
      const group = document.createElement('optgroup');
      group.label = '已选素材';
      group.append(chosen);
      select.replaceChildren(placeholder(), group, ...options);
    } else {
      select.replaceChildren(placeholder(), ...options);
    }
    select.value = selected;
    showShareAssetChoice();
    previous.hidden = offset === 0;
    next.hidden = offset + page.items.length >= page.total;
    status.textContent = page.total
      ? `第 ${fmtCount(offset + 1)}–${fmtCount(offset + page.items.length)} 项，共 ${fmtCount(page.total)} 项`
      : query ? '没有匹配素材' : '项目暂无素材';
  } catch (error) {
    if (request !== shareAssetRequest || projectId !== state.currentProjectId || fields.scope.value !== 'asset') return;
    status.textContent = `素材读取失败：${error.message}`;
    retry.hidden = false;
  }
}

function updateShareOptions() {
  const form = $('#shareForm');
  const fields = form.elements;
  for (const group of $$('[data-share-scope]', form)) group.hidden = group.dataset.shareScope !== fields.scope.value;
  const locked = fields.version_mode.querySelector('[value=locked]');
  locked.disabled = fields.scope.value !== 'asset';
  if (locked.disabled && fields.version_mode.value === 'locked') fields.version_mode.value = 'current';
  $('#shareVersionPicker').hidden = fields.version_mode.value !== 'locked';
  const eligibleForCloud = state.projectDetails?.cloud_video_cache;
  $('#shareCloudSettings').hidden = !eligibleForCloud;
  fields.cloud_quality.disabled = !eligibleForCloud;
  if (!eligibleForCloud) fields.cloud_quality.value = '';
  const visible = new Set($$('input[name="visible_fields"]:checked', form).map(input => input.value));
  for (const input of $$('input[name="editable_fields"]', form)) {
    input.disabled = !visible.has(input.value);
    if (input.disabled) input.checked = false;
  }
  $('#shareWatermarkHelp').hidden = !fields.file_watermark.checked;
  $('#shareWatermarkResolution').hidden = !fields.file_watermark.checked;
  fields.watermark_resolution.disabled = !fields.file_watermark.checked;
  const resolution = fields.watermark_resolution.value || state.branding?.watermark_resolution;
  const limited = fields.file_watermark.checked && resolution === '480p';
  fields.cloud_quality.querySelector('[value="720p"]').disabled = limited;
  if (limited && fields.cloud_quality.value === '720p') fields.cloud_quality.value = '480p';
  fields.use_stamp_image.disabled = !fields.file_watermark.checked;
  if (!fields.file_watermark.checked) fields.use_stamp_image.checked = false;
  fields.watermark_text.required = fields.file_watermark.checked && !fields.watermark_logo.checked && !fields.use_stamp_image.checked;
  $('#shareDownloadLabel').textContent = fields.file_watermark.checked ? '允许下载带水印副本' : '允许下载原文件';
  $('#sharePlaybackHint').hidden = fields.file_watermark.checked || fields.can_download.checked;
}

async function loadShareVersions(preferredId = '') {
  const request = ++shareVersionRequest;
  const fields = $('#shareForm').elements;
  const assetId = fields.asset_id.value;
  const projectId = state.currentProjectId;
  const select = fields.version_id;
  select.innerHTML = '<option value="">请选择素材</option>';
  if (fields.version_mode.value !== 'locked' || !assetId) return;
  select.innerHTML = '<option value="">正在读取版本…</option>';
  try {
    const asset = await api(`/api/assets/${assetId}`);
    if (request !== shareVersionRequest || fields.asset_id.value !== assetId || fields.version_mode.value !== 'locked' || state.currentProjectId !== projectId) return;
    select.innerHTML = asset.versions.map(version =>
      `<option value="${version.id}">V${version.version_number} · ${esc(version.label || version.file_name)}</option>`).join('');
    select.value = String(preferredId || asset.cover_version_id || '');
    if (select.selectedIndex < 0 && select.options.length) select.selectedIndex = 0;
  } catch (error) {
    if (request !== shareVersionRequest || fields.asset_id.value !== assetId || fields.version_mode.value !== 'locked' || state.currentProjectId !== projectId) return;
    select.innerHTML = '<option value="">版本读取失败</option>';
    toast(error.message, true);
  }
}

async function openShareCreator(assetId = '', scope = '') {
  if (!state.currentProjectId) return;
  const projectId = state.currentProjectId;
  const selectedAtOpen = [...state.projectSelectedAssets];
  try {
    if (!state.projectDetails) await loadProjectWorkspace(projectId, true);
    if (projectId !== state.currentProjectId || !state.projectDetails || !$('#view-project').classList.contains('active')) return;
    const form = $('#shareForm');
    form.reset();
    const fields = form.elements;
    state.shareSelection = selectedAtOpen;
    clearTimeout(shareAssetTimer);
    shareAssetRequest++;
    shareAssetFolderPaths = getShareFolderPaths(state.projectDetails.folders);
    fields.asset_id.replaceChildren(new Option('请选择', ''));
    if (assetId) {
      const chosen = Number(state.currentAsset?.id) === Number(assetId) ? state.currentAsset
        : state.projectAssets.find(asset => asset.id === Number(assetId));
      fields.asset_id.add(new Option(chosen ? shareAssetLabel(chosen) : `素材 #${assetId}`, String(assetId), false, true));
    }
    fields.folder_id.innerHTML = '<option value="">请选择</option>' + projectFolderOptions(state.projectDetails.folders);
    fields.folder_id.value = state.projectFolderId || '';
    renderShareFolderChoices(shareAssetFolderPaths, state.projectFolderId);
    fields.scope.querySelector('[value=folders]').disabled = !state.projectDetails.folders.length;
    $('#shareIncludeSelected').hidden = !selectedAtOpen.length;
    $('#shareIncludeSelected span').textContent = `同时分享已选的 ${fmtCount(selectedAtOpen.length)} 项素材`;
    fields.include_selected.checked = selectedAtOpen.length > 0;
    fields.smart_folder_id.innerHTML = '<option value="">请选择</option>' + state.projectDetails.smart_folders.map(folder =>
      `<option value="${folder.id}">${esc(folder.name)}</option>`).join('');
    fields.smart_folder_id.value = state.projectSmartFolderId || '';
    fields.scope.querySelector('[value=selection]').disabled = !state.shareSelection.length;
    fields.scope.querySelector('[value=folder]').disabled = !state.projectDetails.folders.length;
    fields.scope.querySelector('[value=smart]').disabled = !state.projectDetails.smart_folders.length;
    fields.scope.value = scope || (assetId ? 'asset' : state.projectSmartFolderId ? 'smart' : state.projectFolderId ? 'folder' : 'project');
    fields.share_origin.value = state.branding?.share_origin || location.origin;
    updateShareAccessAddress();
    fields.brand_name.value = state.branding?.name || 'NAS AI Space';
    fields.brand_color.value = state.branding?.color || '#7c8cff';
    $('#shareTemplatePanel').hidden = !hasStampTemplate();
    $('#shareStampImage').hidden = !state.branding?.stamp_digest;
    showBrandImage($('#shareStampImage img'), state.branding?.stamp_image);
    $('#useWorkspaceShareLogo').hidden = !state.branding?.logo;
    fields.version_mode.value = assetId ? 'locked' : 'current';
    $('#shareSelectedSummary').textContent = `已选 ${fmtCount(state.shareSelection.length)} 项素材`;
    updateShareOptions();
    sharePopupSession++;
    $('#shareForm').inert = false;
    $('#shareForm button.primary').disabled = false;
    $('#shareWatermarkProgress').hidden = true;
    $('#shareCloudProgress').hidden = true;
    $('#shareCreated').hidden = true;
    openModal($('#shareModal'));
    if (fields.scope.value === 'asset') loadShareAssetPage();
    await loadShareVersions(Number(state.currentAsset?.id) === Number(assetId) ? state.currentVersionId : '');
  } catch (error) { toast(error.message, true); }
}

async function openProjectInbox() {
  if (!state.currentProjectId) return;
  try {
    const data = await api(`/api/projects/${state.currentProjectId}/inbox`);
    $('#projectInboxPath').textContent = data.relative_path;
    $('#projectInboxStats').innerHTML = [
      `<div><span>已发现文件</span><b>${fmtCount(data.discovered_files)}</b></div>`,
      `<div><span>已加入项目</span><b>${fmtCount(data.collected_files)}</b></div>`,
      `<div><span>当前状态</span><b>${data.active_task ? '正在处理' : '等待投递'}</b></div>`,
    ].join('');
    $('#collectProjectInbox').disabled = Boolean(data.active_task);
    $('#collectProjectInbox').textContent = data.active_task ? '入库任务正在运行' : '扫描并收集入库文件';
    openModal($('#projectInboxModal'));
  } catch (error) { toast(error.message, true); }
}

function openEagleImport() {
  if (!canEditProjectAssets()) return;
  closeModal($('#projectInboxModal'));
  $('#eagleImportForm').reset();
  $('#eaglePackageName').textContent = '在目标位置创建与素材包同名的文件夹';
  fillFolderSelect('#eagleImportForm [name=folder_id]', state.projectDetails?.folders || [], state.projectFolderId || null);
  $('#eagleImportStatus').textContent = '';
  openModal($('#eagleImportModal'));
}

async function parseStoredEagle(button) {
  if (button.disabled || !canEditProjectAssets()) return;
  button.disabled = true;
  try {
    if (!await confirmDialog({title:'解析 Eagle 素材包？', body:'素材将导入包所在的项目文件夹，原包会保留。', confirmText:'开始解析'})) return;
    const result = await api(`/api/asset-versions/${button.dataset.parseEagle}/eagle-import`, {method:'POST'});
    toast(result.existing ? '解析任务已在队列中' : '已提交解析，可在任务中心查看进度');
    await loadTasks(true);
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
}

function openVersionForm(assetId, droppedFile = null) {
  const asset = state.projectAssets.find(item => item.id === Number(assetId))
    || (state.currentAsset?.id === Number(assetId) ? state.currentAsset : null);
  $('#versionModalTitle').textContent = asset ? `为「${asset.title}」添加新版本` : '添加新版本';
  const form = $('#versionForm');
  form.reset();
  form.dataset.assetId = assetId;
  delete form.dataset.versionRequest;
  form.dataset.openCount = String(Number(form.dataset.openCount || 0) + 1);
  form.querySelector('fieldset').disabled = false;
  form.elements.file_id.value = '';
  if (droppedFile) {
    const transfer = new DataTransfer();
    transfer.items.add(droppedFile);
    form.elements.local_file.files = transfer.files;
  }
  $('#versionFileSelection').textContent = '';
  $('#versionFileSelection').hidden = true;
  $('#versionLibraryPicker').open = !droppedFile;
  mediaPickers.version.request++;
  $('#versionPickerStatus').textContent = '';
  $$('#versionPickerPages button').forEach(button => { button.hidden = true; });
  $('#versionPickerResults').removeAttribute('aria-busy');
  $('#versionPickerResults').replaceChildren();
  openModal($('#versionModal'));
  if (!droppedFile) return loadMediaPage('version', '');
}

$('#projectAssets').addEventListener('contextmenu', event => {
  const card = event.target.closest('[data-asset]');
  if (!card || !canEditProjectAssets() || event.target.closest('select')) return;
  event.preventDefault();
  const modal = $('#assetActionsModal');
  modal.dataset.assetId = card.dataset.asset;
  $('#cardParseEagle').hidden = !card.querySelector('[data-parse-eagle]');
  openModal(modal);
});

$('#cardAddVersion').addEventListener('click', () => {
  const modal = $('#assetActionsModal');
  closeModal(modal);
  openVersionForm(modal.dataset.assetId);
});
$('#cardParseEagle').addEventListener('click', () => {
  const modal = $('#assetActionsModal');
  const id = Number(modal.dataset.assetId);
  closeModal(modal);
  const button = $(`#projectAssets [data-asset="${id}"] [data-parse-eagle]`);
  if (button) parseStoredEagle(button);
});

$('#eagleImportForm [name=package]').addEventListener('change', event => {
  const file = event.target.files[0];
  $('#eaglePackageName').textContent = file?.name || '在目标位置创建与素材包同名的文件夹';
  $('#eagleImportStatus').textContent = '';
});
$('#eagleImportForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const file = form.elements.package.files[0];
  const folderId = form.elements.folder_id.value;
  const projectId = state.currentProjectId;
  if (!file || !projectId) return;
  const button = $('button', form);
  const status = $('#eagleImportStatus');
  button.disabled = true;
  try {
    const endpoint = `/api/projects/${projectId}/eagle-import${folderId ? `?folder_id=${encodeURIComponent(folderId)}` : ''}`;
    const task = await uploadOne(file, value => { status.textContent = `正在上传 ${Math.round(value * 100)}%`; }, endpoint);
    form.elements.package.value = '';
    $('#eaglePackageName').textContent = '在目标位置创建与素材包同名的文件夹';
    status.textContent = `已提交导入，可在任务中心查看任务 #${task.task_id}。`;
    await loadTasks(true);
  } catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; }
});

let notificationRequest = 0;
async function loadNotifications() {
  const request = ++notificationRequest;
  const userId = state.user?.id;
  const current = () => request === notificationRequest && userId === state.user?.id;
  const clear = () => {
    $('#notificationCount').hidden = true;
    $('#notificationCount').textContent = '';
    $('#notificationList').replaceChildren();
  };
  if (!userId) return clear();
  try {
    const data = await api('/api/notifications');
    if (!current()) return;
    $('#notificationCount').hidden = !data.unread;
    $('#notificationCount').textContent = data.unread;
    $('#notificationList').innerHTML = data.items.length
      ? data.items.map(item => `<article class="notification-row ${item.read_at ? '' : 'unread'}" data-notification="${item.id}" data-notification-target="${esc(item.target_type)}" data-notification-target-id="${esc(item.target_id)}" data-notification-comment="${esc(item.comment_id || '')}"><b>${esc(item.title)}</b><span>${esc(item.body)}</span><small>${esc(fmtTime(item.created_at))}</small></article>`).join('')
      : '<div class="empty-state compact"><b>暂无协作通知</b></div>';
  } catch {
    if (!current()) return;
    clear();
    $('#notificationList').textContent = '无法读取通知，请稍后重试';
  }
}

async function loadProjectCaptureKeys() {
  const projectId = state.currentProjectId;
  const keys = await api(`/api/projects/${projectId}/capture-keys`);
  if (projectId !== state.currentProjectId) return;
  $('#projectCaptureKeys').innerHTML = keys.map(key => `<div class="project-capture-key">
    <span>${esc(key.name)} · ${esc(fmtTime(key.expires_at))} 到期</span>
    <button class="secondary" data-revoke-capture-key="${key.id}">撤销</button></div>`).join('');
}

const MODEL_PREVIEW_PATTERN = /\.(obj|ply|glb|gltf|stl|3ds|3mf|fbx|pcd|xyz|vtk|vtp|amf|dae|mtl|usd|usda|usdc|usdz|step|stp|iges|igs|brep|brp|3dm|ifc|dxf|dwg|blend)$/i;
let publicModelDispose = null;
let fileModelDispose = null;
async function modelPreviewLoader(name) {
  if (/\.obj$/i.test(name)) return (await import('/assets/model-viewer.js?v=5')).mountModelViewer;
  return (await import('/assets/gltf-viewer.js?v=17')).mountGltfViewer;
}

function modelPreviewMarkup() {
  const help = matchMedia('(pointer: coarse)').matches ? '单指旋转 · 双指缩放或平移' : '拖动旋转 · 滚轮缩放 · 右键或 Shift 拖动平移';
  return `<canvas class="model-review-canvas" aria-label="3D 模型预览"></canvas><span class="model-review-help">${help}</span><div class="model-preview-controls" hidden><label hidden>图纸<select data-cad-layout aria-label="图纸布局"></select></label><button class="secondary" type="button" data-model-rotate aria-pressed="false">自动旋转</button><button class="secondary" type="button" data-model-reset hidden>复位视图</button><label><input type="checkbox" data-model-wire> 线框</label><label>环境光<input type="range" min="0" max="2" step=".1" value="1" data-model-light></label><label hidden>点大小<input type="range" min="1" max="10" step="1" value="3" data-model-points></label></div>`;
}
async function openPublicModel(button) {
  const card = button.closest('[data-public-asset]'), asset=currentPublicAsset(card);
  const version=asset?.versions.find(v=>v.id===state.publicVersionIds[asset.id]);
  if(!version?.media_url || !MODEL_PREVIEW_PATTERN.test(version.file_name||''))return;
  if(publicModelDispose){publicModelDispose();publicModelDispose=null;}
  const stage=$('.public-asset-stage',card);stage.insertAdjacentHTML('afterbegin',modelPreviewMarkup());button.remove();
  const canvas=$('canvas',stage);let dispose=null;
  publicModelDispose=()=>{dispose?.();if(canvas.isConnected)stage.innerHTML=publicStageContent(version,state.publicShareData.share);};
  try {
    const loader = await modelPreviewLoader(version.file_name);
    dispose=await loader(canvas,version.media_url,version.file_name);
    if(!canvas.isConnected){dispose();return;}
  }catch(error){if(canvas.isConnected)stage.innerHTML=`<div class="empty-state"><b>模型暂时无法预览</b><p>${esc(error.message)}</p></div>`;}
}

const EIP_PREVIEW_NOTE = 'EIP 原片预览；未应用 Capture One 的调色、裁剪与图层。最终效果请使用原软件导出的 JPEG / TIFF。';
function eipPreviewNote(name) {
  return /\.eip$/i.test(name || '') ? `<p class="preview-format-note" role="note">${EIP_PREVIEW_NOTE}</p>` : '';
}

function layoutPreviewMarkup(url, name) {
  const extension=String(name||'').split('.').pop().toLowerCase();
  const notes={
    cdr:'CorelDRAW 页面预览；缺失字体可能使用替代字体。',
    idml:'IDML 排版预览；字体可能替换，外部链接图片不读取，请以导出的 PDF 核对最终效果。',
    indd:'INDD 兼容排版预览；字体、外部图片和复杂排版可能有差异，请以原软件导出的 PDF 核对最终效果。',
  };
  const frame=`<iframe src="${esc(url)}" title="${esc(name)}"></iframe>`;
  return notes[extension]?`<div class="design-layout-preview"><p role="note">${esc(notes[extension])}</p>${frame}</div>`:frame;
}

function audioPlayer(url) {
  return `<div class="audio-preview"><audio-waveform></audio-waveform><audio controls preload="metadata" src="${esc(url)}"></audio></div>`;
}

function publicStage(version) {
  if (version?.preview_status === 'processing') return '<div class="empty-state"><b>正在准备预览</b><button class="secondary" type="button" data-refresh-watermark data-auto-preview>刷新预览</button></div>';
  if (version?.preview_status === 'error') return '<div class="empty-state"><b>预览生成失败，请联系项目负责人</b></div>';
  if (version?.watermark_status === 'pending') return '<div class="empty-state"><b>正在生成带水印的预览</b><button class="secondary" type="button" data-refresh-watermark data-auto-preview>刷新预览</button></div>';
  if (version?.watermark_status === 'error') return '<div class="empty-state"><b>水印生成失败，请联系项目负责人</b></div>';
  if (version?.watermark_status === 'unavailable') return '<div class="empty-state"><b>此素材暂无带水印的预览</b></div>';
  if (!version?.media_url) return '<div class="empty-state"><b>媒体暂时离线</b></div>';
  if (version.preview_format === 'pdf_pages') {
    const count = version.page_count;
    const controls = count > 1 ? `<nav aria-label="PDF 翻页"><button type="button" class="secondary" data-page-step="-1" disabled>上一页</button><span aria-live="polite">1 / ${count}</span><button type="button" class="secondary" data-page-step="1">下一页</button></nav>` : '';
    return `<div class="public-pdf-pages" data-total="${count}" data-page="1" data-src="${esc(version.media_url)}"><img src="${esc(version.media_url)}" alt="PDF 第 1 页">${controls}</div>`;
  }
  if (version.preview_format === 'text') {
    return `<iframe class="public-text-preview" sandbox loading="lazy" title="${esc(version.file_name)} · 文本预览" src="${esc(version.media_url)}"></iframe>`;
  }
  if (MODEL_PREVIEW_PATTERN.test(version.file_name||'')) return '<button type="button" class="secondary" data-open-public-model>打开交互式模型预览</button>';
  if (version.kind === 'image') return `<img src="${esc(version.media_url)}" alt="">`;
  if (version.kind === 'video') {
    const cloud = version.cloud_quality && version.qualities?.[version.cloud_quality];
    return `<video controls playsinline preload="metadata" src="${esc(cloud || version.media_url)}"${cloud ? ' data-cloud-playback' : ''}></video>`;
  }
  if (version.kind === 'audio') return audioPlayer(version.media_url);
  if (version.mime_type === 'application/pdf') return layoutPreviewMarkup(version.media_url, version.file_name);
  return `<a class="secondary" href="${esc(version.media_url)}" target="_blank" rel="noopener">打开 ${esc(version.file_name)}</a>`;
}

function publicQuality(version) {
  const labels = { '480p': '480p · 省流', '720p': '720p · 流畅' };
  const variants = Object.entries(version?.qualities || {});
  if (!variants.length) return '';
  const options = variants.map(([quality, url]) => {
    const name = esc(labels[quality] || quality);
    if (quality !== version.cloud_quality) return `<option value="${esc(url)}">${name}</option>`;
    const fallback = new URL(url, location.href);
    fallback.searchParams.set('local', 'true');
    return `<option value="${esc(url)}" selected data-cloud-source>${name} · 云缓存</option>
      <option value="${esc(fallback.pathname + fallback.search)}" data-local-source>${name} · NAS 直连</option>`;
  }).join('');
  return `<label class="public-quality">画质<select data-public-quality><option value="${esc(version.media_url)}">标准</option>${options}</select></label>
    <span role="status" data-playback-route></span>`;
}

// Use the playback origin, not an embedded camera timecode. A frame number here
// is a non-drop count at the nominal rate, even for e.g. 30000/1001 material.
function frameTimecode(frame, rate) {
  const base = Math.max(1, Math.round(rate));
  const seconds = Math.floor(frame / base);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60, frame % base]
    .map(value => String(value).padStart(2, '0')).join(':');
}

function renderPublicTimeline(card) {
  const video = $('.public-asset-stage > video', card);
  const bar = $('.public-frame-controls', card);
  if (!bar || !video || !(video.duration > 0 && Number.isFinite(video.duration))) return;
  const asset = currentPublicAsset(card);
  const cues = publicReviewThreads(asset, state.publicVersionIds[asset.id])
    .filter(item => item.time_start != null && item.time_start >= 0 && item.time_start <= video.duration)
    .sort((a, b) => a.time_start - b.time_start || a.id - b.id);
  const picker = $('[data-public-cue-picker]', bar);
  const previous = picker.value;
  const track = $('.public-comment-track', bar);
  picker.hidden = track.hidden = !cues.length;
  const label = item => esc(commentJumpLabel(item) + ' · ' + (item.body || '').slice(0, 80));
  picker.innerHTML = `<option value="">按时间查看 ${cues.length} 条意见</option>` + cues.map(item =>
    `<option value="${item.id}">${label(item)}</option>`).join('');
  if (cues.some(item => String(item.id) === previous)) picker.value = previous;
  // The picker also reaches overlapping markers on small screens and replies
  // stay attached to their original thread instead of adding duplicate stops.
  track.innerHTML = cues.map(item => {
    const start = item.time_start / video.duration;
    const end = Math.min(video.duration, item.time_end ?? item.time_start) / video.duration;
    const range = end > start ? `<i style="left:${start * 100}%;width:${(end - start) * 100}%"></i>` : '';
    return `${range}<button type="button" data-public-cue="${item.id}" style="left:${start * 100}%"
      aria-label="${label(item)}" title="${label(item)}"></button>`;
  }).join('');
}

function updatePublicFrames(video, seconds = video.currentTime) {
  const tools = video.publicFrames;
  if (!tools) return;
  const {clock, rate, last, back, forward, track} = tools;
  const frame = frameAt(seconds, rate, last);
  const text = tools.known ? frameTimecode(frame, rate) : reviewTimeLabel(seconds);
  if (clock.textContent !== text) clock.textContent = text;
  if (back.disabled !== (frame === 0)) back.disabled = frame === 0;
  if (forward.disabled !== (frame >= last)) forward.disabled = frame >= last;
  if (!track.hidden) track.style.setProperty('--played', Math.min(100, seconds / video.duration * 100) + '%');
}

function initPublicFrames(card, video) {
  if (video.readyState < 1 || !Number.isFinite(video.duration) || video.duration <= 0) return;
  const sourceRate = Number(publicDisplayVersion(currentPublicAsset(card))?.frame_rate);
  const known = sourceRate > 0 && sourceRate <= 240;
  const rate = known ? sourceRate : 25;
  const stage = video.parentElement;
  $('.public-frame-controls', card)?.remove();
  stage.insertAdjacentHTML('afterend', `<div class="public-frame-controls" role="group" aria-label="视频逐帧审阅">
    <div class="public-frame-line">
      <div class="public-frame-buttons">
        <button class="secondary" type="button" data-public-frame-step="-1">上一帧</button>
        <span data-public-timecode></span>
        <button class="secondary" type="button" data-public-frame-step="1">下一帧</button>
      </div>
      <small title="${known ? '平均帧率 ' + rate + ' fps。' : ''}从视频开头计时，按非丢帧时码定位。可变帧率或转码视频可能有偏差。">${known
        ? Number(rate.toFixed(3)) + ' fps · 相对时码' : '帧率未知 · 按 25 fps 估算'}</small>
      <select data-public-cue-picker aria-label="按时间查看评论" hidden></select>
    </div>
    <div class="public-comment-track" role="group" aria-label="评论时间轴" hidden></div>
  </div>`);
  const bar = stage.nextElementSibling;
  video.publicFrames = {
    known, rate, last: finalFrame(video, rate),
    clock: $('[data-public-timecode]', bar), track: $('.public-comment-track', bar),
    back: $('[data-public-frame-step="-1"]', bar), forward: $('[data-public-frame-step="1"]', bar),
  };
  renderPublicTimeline(card);
  updatePublicFrames(video);
}

function stepPublicFrame(video, direction) {
  if (!video?.publicFrames || video.readyState < 1) return;
  seekAdjacentFrame(video, video.publicFrames.rate, direction);
  updatePublicFrames(video);
}

function publicAssetFields(asset, version) {
  const details = [
    asset.status != null ? `状态：${asset.status_label || asset.status || '无状态'}` : '',
    asset.rating != null ? `评级：${asset.rating} / 5` : '',
    version?.width && version.height ? `${version.width} × ${version.height}` : '',
    version?.duration ? fmtDuration(version.duration) : '',
    version?.size ? fmtBytes(version.size) : '',
    ...(asset.tags || []),
  ].filter(Boolean);
  return details.length ? `<div class="project-asset-tags">${details.map(value => `<span>${esc(value)}</span>`).join('')}</div>` : '';
}

// One random capability per link and browser. Never put it in a URL.
const reviewer = (() => {
  if (!location.pathname.startsWith('/share/')) return {};
  const slot = 'pick-' + location.pathname.split('/')[2].slice(0, 16);
  let key = Array.from(crypto.getRandomValues(new Uint8Array(32)), b => b.toString(16).padStart(2,'0')).join('');
  let name = '';
  try {
    key = localStorage.getItem(slot) || key;
    localStorage.setItem(slot, key);
    name = localStorage.getItem(slot+'-name') || '';
  } catch { /* private browser without storage keeps its votes for this page */ }
  return {key, name, slot};
})();
function publicRatingControls(asset) {
  return `<div class="public-stars" role="group" aria-label="我的评级，点击立即提交给分享者">
    ${[1, 2, 3, 4, 5].map(value =>
      `<button type="button" data-public-rate="${value}" aria-label="评 ${value} 星" aria-pressed="${asset.rating === value}" class="${value <= asset.rating ? 'filled' : ''}">★</button>`
    ).join('')}
    <button type="button" data-public-rate="0" aria-label="清除我的评级" ${asset.rating ? '' : 'disabled'}>清除</button>
  </div>`;
}

function publicAssetEditor(asset, share) {
  if (!share.editable_fields?.length) return '';
  const inputs = {
    description: `<label>描述<textarea name="description" maxlength="4000">${esc(asset.description || '')}</textarea></label>`,
    status: `<label>流程状态<select name="status"><option value="">无状态</option>${share.editable_statuses.map(item =>
      `<option value="${esc(item.key)}"${asset.status === item.key ? ' selected' : ''}>${esc(item.name)}</option>`).join('')}</select></label>`,
    rating: `<label>选片署名（可选）<input name="reviewer_name" maxlength="60" value="${esc(reviewer.name || '')}" placeholder="例：小林"></label>
      <label>我的评级 · 当前浏览器独立保存<select name="rating">${[0, 1, 2, 3, 4, 5].map(value =>
      `<option value="${value}"${asset.rating === value ? ' selected' : ''}>${value ? value : '未评级'}</option>`).join('')}</select></label>`,
  };
  const stars = share.editable_fields.includes('rating') && asset.rating != null ? publicRatingControls(asset) : '';
  return `${stars}<details class="public-field-editor"><summary>${stars && share.editable_fields.length === 1 ? '选片署名与评级' : '编辑素材信息'}</summary><form data-public-edit="${asset.id}">
    ${share.editable_fields.map(key => inputs[key] || '').join('')}<button class="secondary">保存</button>
    </form></details>`;
}

function publicDownload(version, share) {
  return version?.download_url
    ? `<a download href="${esc(version.download_url)}" data-public-download="${version.id}"
          data-protected="${!!share.file_watermark}" data-stamp="${esc(share.watermark_revision || 'initial')}">
          ${share.file_watermark ? '下载带水印副本' : '下载原文件'}</a>`
    : '';
}

// A preview poll may finish while the download check is in flight. Keep the
// same busy anchor as the request identity only for an unchanged delivery.
// Replacing it cancels the old request, even if the user later switches back.
function refreshPublicDownload(card, version, share) {
  const slot = $('.public-download', card);
  const pending = $('a[data-public-download][aria-busy]', slot);
  if (pending && version.download_url && share.can_download &&
      Number(pending.dataset.publicDownload) === Number(version.id) &&
      pending.dataset.protected === String(!!share.file_watermark) &&
      pending.dataset.stamp === (share.watermark_revision || 'initial')) {
    pending.href = version.download_url;
    return;
  }
  slot.innerHTML = publicDownload(version, share);
  if (pending && Number(pending.dataset.publicDownload) === Number(version.id)) {
    toast('交付设置已变更，请核对后重新下载', true);
  }
}

// Tickets can expire or disappear on a restart while a customer reviews other
// cards. Re-read only the requested asset, leaving the active viewer and drafts intact.
$('#publicAssets').addEventListener('click', async event => {
  const link = event.target.closest('a[data-public-download]');
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (link.hasAttribute('aria-busy')) return;
  const card = link.closest('[data-public-asset]');
  const assetId = Number(card.dataset.publicAsset), versionId = Number(link.dataset.publicDownload);
  const token = location.pathname.split('/')[2];
  const label = link.textContent.trim();
  link.setAttribute('aria-busy', 'true');
  link.textContent = '核对下载权限…';
  try {
    const data = await guestRequest(`/api/public/shares/${token}`, {
      json: {access_code:state.publicAccessCode, asset_id:assetId, reviewer_key:reviewer.key},
    });
    if (!data || !link.isConnected || card.hidden || state.publicVersionIds[assetId] !== versionId) return;
    if (!data.share.can_download) throw new Error('当前分享不允许下载');
    if (String(!!data.share.file_watermark) !== link.dataset.protected ||
        (data.share.watermark_revision || 'initial') !== link.dataset.stamp) {
      throw new Error('水印设置已变更，请刷新页面确认后再下载');
    }
    const version = data.assets.find(item => item.id === assetId)?.versions.find(item => item.id === versionId);
    if (!version) throw new Error('交付版本已变更，请刷新页面核对');
    if (!version.download_url) throw new Error('该版本暂时无法下载，请稍后重试或联系分享者');
    const anchor = document.createElement('a');
    anchor.href = link.href = version.download_url;
    anchor.download = '';
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
  } catch (error) {
    if (link.isConnected) toast(error instanceof TypeError
      ? '下载检查失败，请确认网络后重试' : error.message, true);
  } finally {
    link.removeAttribute('aria-busy');
    link.textContent = label;
  }
});

function publicWatermark(share) {
  if (share.file_watermark || (!share.watermark_text && !share.watermark_logo)) return '';
  if (!share.watermark_logo && share.watermark_position === 'auto' && share.watermark_scale === 55) {
    return `<span class="review-watermark">${esc(share.watermark_text)}</span>`;
  }
  const position = ['tl', 'tc', 'tr', 'cl', 'cc', 'cr', 'bl', 'bc', 'br'].includes(share.watermark_position)
    ? share.watermark_position : 'cc';
  const scale = Math.max(12, Math.min(70, Number(share.watermark_scale) || 55));
  return `<div class="public-overlay" data-place="${position}" style="--mark-width:${scale}%">
    ${share.watermark_logo && share.brand_logo ? `<img src="${esc(share.brand_logo)}" alt="">` : ''}
    ${share.watermark_text ? `<span>${esc(share.watermark_text)}</span>` : ''}
  </div>`;
}

function publicReviewThreads(asset, versionId) {
  const status = $('#publicCommentStatus').value;
  return publicFind.matching(commentThreads(asset.comments || [], versionId)
    .filter(item => matchesReviewScope(item, 'all', status)));
}

function publicComments(asset, versionId, share) {
  confirmUploadedFiles(asset.comments || [], attachmentScope(share));
  const attachment = file => commentAttachmentHtml(file, share.can_download && !share.file_watermark);
  const threads = publicReviewThreads(asset, versionId);
  const empty = !publicFind.query && $('#publicCommentStatus').value === 'all' ? '还没有外部审阅意见' : '没有符合筛选的意见';
  return sortCommentThreads(threads, $('#publicCommentSort').value).map(item => {
    const replyMarkup = item.replies.map(reply => `<article class="public-comment comment-reply"><b>${esc(reviewCommentAuthor(reply))}</b>
      <p>${esc(reply.body)}</p>${(reply.attachments || []).map(attachment).join('')}${share.can_comment ? commentUploadStatus(reply.id, attachmentScope(share)) : ''}</article>`).join('');
    return `<article class="public-comment" data-public-review="${item.id}"><b>${esc(reviewCommentAuthor(item))}</b>
      <small class="public-comment-state">${item.resolved ? '已解决' : '待处理'}</small>
      ${item.time_start != null || item.x != null ? `<button type="button" class="secondary" data-jump-public-comment="${item.id}">${esc(commentJumpLabel(item))}</button>` : ''}
      <p>${esc(item.body)}</p>${(item.attachments || []).map(attachment).join('')}${share.can_comment ? commentUploadStatus(item.id, attachmentScope(share)) : ''}
      ${share.can_comment ? `<button type="button" class="secondary" data-reply-public="${item.id}">回复</button>` : ''}
      ${replyMarkup ? `<div class="review-comment-replies">${replyMarkup}</div>` : ''}
    </article>`;
  }).join('') || `<div class="empty-state compact"><b>${empty}</b></div>`;
}

function currentPublicAsset(card) {
  return state.publicShareData?.assets.find(item => item.id === Number(card.dataset.publicAsset));
}

function renderPublicPins(card) {
  const asset = currentPublicAsset(card);
  if (!asset) return;
  const form = $('[data-public-comment-form]', card);
  const draft = form?.dataset.anchorX == null ? null : {x: Number(form.dataset.anchorX), y: Number(form.dataset.anchorY)};
  const stage = $('.public-asset-stage', card);
  const threads = publicReviewThreads(asset, state.publicVersionIds[asset.id]);
  renderCommentPins(stage, threads, draft);
  renderDrawingLayer(stage, threads.flatMap(item => [item, ...item.replies]), form?.draftDrawing || []);
}

function resetPublicCommentContext(card, form = $('[data-public-comment-form]', card)) {
  if (!form) return;
  delete form.dataset.replyTo;
  delete form.dataset.anchorX;
  delete form.dataset.anchorY;
  form.draftDrawing = [];
  if (card.contains(form)) {
    const stage = $('.public-asset-stage', card);
    stage.classList.remove('placing-pin');
    stage.activeStroke = null;
    $('[data-public-drawing]', stage)?.classList.remove('drawing');
  }
  $('[data-public-draw]', form)?.setAttribute('aria-pressed', 'false');
  syncDrawingTools(form);
  $('[data-public-anchor]', form).setAttribute('aria-pressed', 'false');
  $('[data-public-cancel-context]', form).hidden = true;
  $('[data-public-comment-context]', form).textContent = '';
  for (const field of [form.elements.time_start, form.elements.time_end]) {
    field.disabled = false;
    field.value = '';
  }
  for (const button of $$('[data-public-current-time], [data-public-end-time]', form)) button.disabled = false;
}

function publicCommentForm(assetId, version) {
  return `<form class="public-comment-form" data-public-comment-form="${assetId}" data-public-form-version="${version?.id || ''}"><input name="guest_name" required maxlength="80" placeholder="你的名字">
    <textarea name="body" rows="3" required maxlength="4000" placeholder="输入审阅意见"></textarea>
    <div class="public-comment-tools">
      <button type="button" class="secondary" data-public-current-time${['audio','video'].includes(version?.kind) ? '' : ' hidden'}>设为开始时间</button>
      <button type="button" class="secondary" data-public-end-time${['audio','video'].includes(version?.kind) ? '' : ' hidden'}>设为结束时间</button>
      <button type="button" class="secondary" data-public-anchor aria-pressed="false"${publicFrameToolsVisible(version) ? '' : ' hidden'}>标记画面位置</button>
      <button type="button" class="secondary" data-public-draw aria-pressed="false"${publicFrameToolsVisible(version) ? '' : ' hidden'}>画笔批注</button>
      ${drawingTools(true)}
      <button type="button" class="secondary" data-public-cancel-context hidden>取消</button><span data-public-comment-context aria-live="polite"></span></div>
    <div class="public-cue-fields" data-public-cue-fields${['audio','video'].includes(version?.kind) ? '' : ' hidden'}><label>开始（秒）<input name="time_start" type="number" min="0" step="0.001"></label><label>结束（秒，可选）<input name="time_end" type="number" min="0" step="0.001"></label></div>
    <label class="attachment-picker"><span class="attach-btn">添加附件</span><input name="attachments" type="file" accept="image/*,video/*" multiple><span class="attach-name">未选择文件</span></label>
    <button class="primary">发布意见</button>
  </form>`;
}

// Keep the form node itself so the browser retains its selected local files.
function switchPublicCommentForm(card, assetId, version) {
  const form = $('[data-public-comment-form]', card);
  if (!form || Number(form.dataset.publicFormVersion) === version.id) return;
  const drafts = card.versionForms ||= new Map();
  rememberPublicForm(card, form, drafts);
  const previous = drafts.get(version.id);
  if (previous) {
    drafts.delete(version.id);
    form.replaceWith(previous);
  } else {
    form.insertAdjacentHTML('afterend', publicCommentForm(assetId, version));
    form.nextElementSibling.elements.guest_name.value = form.elements.guest_name.value;
    form.remove();
  }
}

function rememberPublicForm(card, form, drafts) {
  const media = $('.public-asset-stage video, .public-asset-stage audio', card);
  if (media?.readyState >= 1) form.playbackTime = media.currentTime;
  drafts.set(Number(form.dataset.publicFormVersion), form);
}

function restorePublicDraftTools(card) {
  const form = $('[data-public-comment-form]', card);
  const stage = $('.public-asset-stage', card);
  stage.classList.toggle('placing-pin', form?.querySelector('[data-public-anchor]')?.getAttribute('aria-pressed') === 'true');
  $('[data-public-drawing]', stage).classList.toggle('drawing', form?.querySelector('[data-public-draw]')?.getAttribute('aria-pressed') === 'true');
  if (form?.playbackTime) seekReviewTime($('video, audio', stage), form.playbackTime);
}

function publicDisplayVersion(asset) {
  return asset.versions.find(v => v.id === state.publicVersionIds[asset.id])
    || asset.versions.find(v => v.id === asset.current_version_id) || asset.versions[0];
}

function publicVersionDescription(asset, version) {
  return `<p>${esc(asset.description || version?.caption || '')}</p>${eipPreviewNote(version?.file_name)}`;
}

function guestCompareGroup(version) {
  if (!version?.media_url || version.preview_status || (version.watermark_status && version.watermark_status !== 'ready')) return '';
  if (version.preview_format === 'pdf_pages') return 'pages';
  if (version.mime_type === 'application/pdf') return 'pdf';
  return ['image','audio','video'].includes(version.kind) ? version.kind : '';
}

function guestCompareChoices(asset, current, share = state.publicShareData?.share) {
  const group = guestCompareGroup(current);
  if (!group || !share?.can_view_versions || share.version_locked) return [];
  return asset.versions.filter(v => guestCompareGroup(v) === group);
}

let endGuestComparison = null;
async function compareGuestVersions(card) {
  const data = state.publicShareData;
  const asset = data?.assets.find(a => a.id === Number(card.dataset.publicAsset));
  if (!asset) return;
  const current = publicDisplayVersion(asset);
  const versions = guestCompareChoices(asset, current);
  if (versions.length < 2) return;
  const tools = await import('/assets/video-compare.js?v=3');
  if (!card.isConnected || state.publicShareData !== data || !data.assets.includes(asset) || publicDisplayVersion(asset) !== current) return;
  endGuestComparison?.();
  $$('audio,video', $('#publicAssets')).forEach(el => el.pause());
  const dialog = document.createElement('dialog');
  dialog.className = 'guest-comparison';
  dialog.setAttribute('aria-label','版本对比');
  dialog.innerHTML = '<header><b>版本对比</b><button type="button" class="secondary">退出对比</button></header><div class="guest-compare-host"></div>';
  document.body.append(dialog);
  let dispose;
  const close = () => {
    if (endGuestComparison !== close) return;
    endGuestComparison = null;
    dispose?.();
    dialog.close();
    dialog.remove();
  };
  endGuestComparison = close;
  dialog.onclose = close;
  $('button',dialog).onclick = close;
  const host = $('.guest-compare-host',dialog);
  const pick = async id => {
    const version = versions.find(v => v.id === id);
    const kind = guestCompareGroup(version);
    if (kind === 'video' && version.cloud_quality && version.qualities?.[version.cloud_quality]) {
      return {...version, kind, url:version.qualities[version.cloud_quality], cloud:version.cloud_quality};
    }
    if (kind !== 'pdf') return {...version, url:version.media_url, kind, available:version.page_count};
    const url = version.media_url + '/pages';
    const response = await fetch(url, {cache:'no-store'});
    if (!response.ok) throw Error('暂时无法读取文档，请刷新分享后重试');
    return {...version, url, kind:'pages', available:(await response.json()).available};
  };
  let serial = 0;
  const show = async (l,r) => {
    const request = ++serial;
    dispose?.();
    dispose = null;
    host.textContent = '正在准备版本对比…';
    try {
      const [left,right] = await Promise.all([pick(l), pick(r)]);
      if (request !== serial || endGuestComparison !== close) return;
      dispose = tools.mountComparison(host, versions, left, right, {
        audio:audioPlayer, change:show, watermark:publicWatermark(data.share),
        pageImage:(v,n) => v.url + '?page=' + n,
      });
    } catch {
      if (request === serial && endGuestComparison === close) host.textContent = '暂时无法读取版本，请刷新分享后重试';
    }
  };
  show(versions.find(v=>v.id !== current.id).id, current.id);
  dialog.showModal();
}

function publicVersionButtons(asset, current, share) {
  const compare = guestCompareChoices(asset,current,share).length >= 2 ? '<button type="button" data-guest-compare>版本对比</button>' : '';
  return compare + asset.versions.map(version => `<button data-public-version="${version.id}" data-public-asset-id="${asset.id}" aria-pressed="${version.id === current?.id}">V${version.version_number} · ${esc(version.label || version.file_name)}${asset.versions.length > 1 && version.id === asset.current_version_id ? ' · 当前' : ''}</button>`).join('');
}

function publicStageContent(version, share) {
  return `${publicStage(version)}<svg data-public-drawing viewBox="0 0 1000 1000" preserveAspectRatio="none"></svg>${publicWatermark(share)}<div class="comment-pin-layer" hidden></div>`;
}

function publicFrameToolsVisible(version) {
  return version?.kind !== 'audio' && version?.preview_format !== 'text' && !MODEL_PREVIEW_PATTERN.test(version?.file_name || '');
}

function updatePublicVersion(card, asset, version, share) {
  if(publicModelDispose){publicModelDispose();publicModelDispose=null;}
  switchPublicCommentForm(card, asset.id, version);
  state.publicVersionIds[asset.id] = Number(version.id);
  const stage = $('.public-asset-stage', card);
  stage.activeStroke = null;
  $('.public-frame-controls', card)?.remove();
  stage.innerHTML = publicStageContent(version, share);
  $('.public-comment-list', card).innerHTML = publicComments(asset, version.id, share);
  publicFind.sync();
  const row = $('.public-version-row', card);
  $('[data-guest-compare]', row)?.remove();
  if (guestCompareChoices(asset,version).length >= 2) row.insertAdjacentHTML('afterbegin','<button type="button" data-guest-compare>版本对比</button>');
  for (const button of $$('[data-public-version]', card)) {
    button.setAttribute('aria-pressed', String(Number(button.dataset.publicVersion) === Number(version.id)));
  }
  restorePublicDraftTools(card);
  $('.public-version-description', card).innerHTML = publicVersionDescription(asset, version);
  for (const button of $$('[data-public-anchor], [data-public-draw]', card)) button.hidden = !publicFrameToolsVisible(version);
  const timed = ['video', 'audio'].includes(version.kind);
  for (const control of $$('[data-public-cue-fields], [data-public-current-time], [data-public-end-time]', card)) control.hidden = !timed;
  renderPublicPins(card);
  refreshPublicDownload(card, version, share);
  $('.public-quality-slot', card).innerHTML = publicQuality(version);
  $('.public-visible-fields', card).innerHTML = publicAssetFields(asset, version);
}

async function refreshPublicWatermark(button) {
  const card = button.closest('[data-public-asset]');
  const id = Number(card.dataset.publicAsset);
  const token = decodeURIComponent(location.pathname.split('/').filter(Boolean)[1] || '');
  button.disabled = true;
  try {
    const data = await guestRequest(`/api/public/shares/${encodeURIComponent(token)}`, {
      json: {access_code: state.publicAccessCode, asset_id: id, reviewer_key:reviewer.key},
    });
    if (!data) return;
    const asset = data.assets[0];
    if (!asset) throw new Error('这项素材已移出分享范围');
    if (!card.isConnected || !state.publicShareData) return;
    const index = state.publicShareData.assets.findIndex(item => item.id === id);
    if (index < 0) return;
    state.publicShareData.assets[index] = asset;
    const version = publicDisplayVersion(asset);
    for (const button of $$('[data-public-version],[data-guest-compare]', card)) button.remove();
    $('.public-download', card).insertAdjacentHTML('beforebegin', publicVersionButtons(asset, version));
    if (version) updatePublicVersion(card, asset, version, data.share);
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
}

function updatePublicPicks() {
  const data = state.publicShareData;
  if (!data) return;
  const enabled = data.share.editable_fields?.includes('rating');
  $('#publicPicks').hidden = !enabled;
  $('#publicReviewFilters').hidden = !data.assets.some(asset => asset.comments?.length);
  $('#publicReviewTools').hidden = !enabled && $('#publicReviewFilters').hidden;
  if (!enabled) return publicFind.sync();
  const filter = $('#publicPickFilter').value;
  const ratings = new Map(data.assets.map(asset => [asset.id, asset.rating || 0]));
  let rated = 0;
  let shown = 0;
  for (const card of $$('[data-public-asset]', $('#publicAssets'))) {
    const rating = ratings.get(Number(card.dataset.publicAsset));
    if (rating) rated++;
    const match = filter === 'all' || (filter === 'rated' ? rating > 0 : filter === 'unrated' ? !rating : rating >= Number(filter));
    if (match) shown++;
    if (card.hidden === !match) continue;
    card.hidden = !match;
    if (match) renderPublicPins(card);
    else for (const player of $$('video, audio', card)) player.pause();
  }
  publicFind.sync();
  const counts = data.pagination?.pick_counts;
  const total = counts ? counts.reduce((sum, n) => sum + n, 0) : ratings.size;
  if (counts) rated = total - counts[0];
  const matched = !counts || filter === 'all' ? total : filter === 'rated' ? rated :
    filter === 'unrated' ? counts[0] : counts.slice(Number(filter)).reduce((sum, n) => sum + n, 0);
  const more = counts ? total > ratings.size : state.publicShareHasMore;
  const extra = counts && filter !== 'all' && matched > shown;
  const loading = more ? `已加载 ${ratings.size}/${data.pagination.total} · ` : '';
  const count = extra ? `符合 ${matched} 项 · 已显示 ${shown} 项` : shown ? `显示 ${shown} 项`
    : more && !counts ? '暂无匹配，可加载更多' : '没有符合筛选的素材';
  $('#publicPickProgress').textContent = `${loading}已评 ${rated}/${total} · ${count}`;
  $('#publicNextPick').disabled = !!pickLoading || rated >= total;
  const load = $('#publicLoadMore');
  load.hidden = !more || (!!counts && filter !== 'all' && !extra);
  load.textContent = extra ? '加载更多符合条件的素材' : '加载更多素材';
  load.dataset.pick = extra ? filter : '';
}

function refreshPublicThreads() {
  if (!state.publicShareData) return;
  for (const asset of state.publicShareData.assets) displayCommentList(asset, false);
  publicFind.sync();
}

let pickLoading = false;
let pickChanges = 0;
// Read only the next matching items, without fetching every intervening preview.
// Keep the ordinary page cursor independent of these targeted requests.
async function loadMatchingPicks(filter) {
  const data = state.publicShareData;
  if (!data || publicShareRefreshing || pickLoading || !data.pagination?.pick_counts) return;
  if (data.assets.length > 20000) return loadPublicShare(state.publicAccessCode, state.publicShareNextOffset, true);
  const token = location.pathname.split('/')[2];
  const changes = pickChanges;
  const button = $('#publicLoadMore');
  pickLoading = true;
  button.disabled = $('#publicNextPick').disabled = true;
  button.textContent = '正在加载…';
  try {
    const response = await guestRequest(`/api/public/shares/${token}`, {
      json: { access_code: state.publicAccessCode, reviewer_key: reviewer.key, limit: 24, pick: filter,
        loaded_ids: data.assets.map(item => item.id) },
    });
    if (!response || state.publicShareData !== data || changes !== pickChanges) return;
    const counts = response.pagination.pick_counts;
    if (!counts) return;
    const existing = new Set(data.assets.map(item => item.id));
    const items = response.assets.filter(item => !existing.has(item.id));
    const total = counts.reduce((sum, n) => sum + n, 0);
    renderPublicShare({...response, assets: items, pagination: {...data.pagination, total, pick_counts: counts,
      has_more: total > existing.size + items.length}}, true);
  } catch (error) {
    if (data === state.publicShareData) toast(error.message || '暂时无法读取选片', true);
  } finally {
    pickLoading = false;
    button.disabled = false;
    updatePublicPicks();
  }
}

$('#publicPickFilter').addEventListener('change', () => {
  updatePublicPicks();
  const filter = $('#publicLoadMore').dataset.pick;
  if (filter && !$('#publicAssets [data-public-asset]:not([hidden])')) loadMatchingPicks(filter);
});
$('#publicReviewTools').addEventListener('submit', event => event.preventDefault());
$('#publicReviewFilters').addEventListener('change', event => {
  if (event.target.matches('select')) refreshPublicThreads();
});

let publicPickCursor = 0;
$('#publicNextPick').addEventListener('click', async () => {
  const find = () => {
    const items = state.publicShareData?.assets || [];
    const start = items.findIndex(item => item.id === publicPickCursor) + 1;
    return [...items.slice(start), ...items.slice(0, start)].find(item => !item.rating);
  };
  let next = find();
  if (!next && state.publicShareHasMore) {
    const before = publicShareRevision, filter = $('#publicPickFilter').value;
    await loadMatchingPicks('unrated');
    if (before !== publicShareRevision || filter !== $('#publicPickFilter').value) return;
    next = find();
  }
  if (!next) return;
  publicPickCursor = next.id;
  const card = $(`[data-public-asset="${next.id}"]`);
  if (card.hidden) {
    $('#publicPickFilter').value = 'unrated';
    updatePublicPicks();
  }
  $('[data-public-rate]', card).focus({preventScroll: true});
  card.scrollIntoView({block: 'start'});
});

async function savePublicPick(card, rating) {
  const asset = currentPublicAsset(card);
  const editor = $('[data-public-edit]', card);
  if (publicShareRefreshing || !asset || !editor || $('button', editor).disabled) return;
  const token = location.pathname.split('/')[2];
  const stars = $('.public-stars', card);
  const name = editor.elements.reviewer_name.value.trim();
  if (asset.rating === rating && name === reviewer.name) return;
  $('button', editor).disabled = true;
  stars.setAttribute('aria-busy', 'true');
  for (const button of $$('button', stars)) button.disabled = true;
  try {
    const saved = await guestRequest(`/api/public/shares/${token}/assets/${asset.id}`, {
      method: 'PATCH', json: {rating, reviewer_name: name, reviewer_key: reviewer.key, access_code: state.publicAccessCode},
    });
    if (!saved || !card.isConnected) return;
    if (reviewer.name !== name) {
      for (const input of $$('[data-public-edit] [name=reviewer_name]')) {
        if (input.value === reviewer.name) input.value = name;
      }
      reviewer.name = name;
      try { localStorage.setItem(reviewer.slot + '-name', name); } catch {}
    }
    publicPickCursor = asset.id;
    pickChanges++;
    const counts = state.publicShareData.pagination?.pick_counts;
    if (counts) {
      counts[asset.rating || 0] = Math.max(0, counts[asset.rating || 0] - 1);
      counts[rating]++;
    }
    asset.rating = rating;
    editor.elements.rating.value = String(rating);
    $('.public-visible-fields', card).innerHTML = publicAssetFields(asset, publicDisplayVersion(asset));
    for (const button of $$('[data-public-rate]', stars)) {
      const value = Number(button.dataset.publicRate);
      if (value) button.setAttribute('aria-pressed', String(value === rating));
      button.classList.toggle('filled', value > 0 && value <= rating);
    }
    updatePublicPicks();
    if (saved.refresh) await loadPublicShare(state.publicAccessCode);
  } catch (error) { toast(error.message, true); }
  finally {
    $('button', editor).disabled = false;
    stars.removeAttribute('aria-busy');
    for (const button of $$('button', stars)) button.disabled = !asset.rating && button.dataset.publicRate === '0';
  }
}

function renderPublicShare(data, append = false) {
  if (!append) endGuestComparison?.();
  if(!append&&publicModelDispose){publicModelDispose();publicModelDispose=null;}
  const brand = $('#publicBrand');
  brand.textContent = data.share.brand_name || 'NAS AI Space';
  const header = brand.closest('.public-share-head');
  header.style.setProperty('--share-brand', data.share.brand_color || '');
  const logo = $('#publicBrandLogo');
  logo.hidden = !data.share.brand_logo;
  if (data.share.brand_logo) logo.src = data.share.brand_logo;
  else logo.removeAttribute('src');
  $('#publicAssets').classList.toggle('public-grid', data.share.layout === 'grid');
  $('#publicShareTitle').textContent = data.share.name;
  $('#publicShareDescription').textContent = data.share.project_description || data.share.project_name;
  const markup = data.assets.map(asset => {
    const current = publicDisplayVersion(asset);
    if (current) state.publicVersionIds[asset.id] = Number(current.id);
    return `<article class="public-asset" data-public-asset="${asset.id}">
      <div class="public-asset-stage">${publicStageContent(current, data.share)}</div>
      <div class="public-asset-info"><div><h2>${esc(asset.title)}</h2><div class="public-version-description">${publicVersionDescription(asset, current)}</div><div class="public-visible-fields">${publicAssetFields(asset, current)}</div><div class="public-version-row">${data.share.version_locked ? '<span class="locked-release">指定交付版</span>' : ''}${publicVersionButtons(asset, current, data.share)}<span class="public-download">${publicDownload(current, data.share)}</span><span class="public-quality-slot">${publicQuality(current)}</span></div>${publicAssetEditor(asset, data.share)}</div><div><div class="public-comment-list">${publicComments(asset, current?.id, data.share)}</div>${data.share.can_comment ? publicCommentForm(asset.id, current) : ''}</div></div>
    </article>`;
  }).join('');
  const container = $('#publicAssets');
  if (append) container.insertAdjacentHTML('beforeend', markup);
  else {
    // A guest metadata edit reloads this list. Reattach drafts only for versions
    // still visible and commentable in the same share.
    const previous = new Map();
    if (data.share.can_comment && data.share.id === state.publicShareData?.share.id) {
      for (const card of container.querySelectorAll('[data-public-asset]')) {
        const form = $('[data-public-comment-form]', card);
        if (!form) continue;
        const drafts = card.versionForms || new Map();
        rememberPublicForm(card, form, drafts);
        previous.set(Number(card.dataset.publicAsset), drafts);
      }
    }
    container.innerHTML = markup;
    for (const asset of data.assets) {
      const drafts = previous.get(asset.id);
      if (!drafts) continue;
      const card = $(`[data-public-asset="${asset.id}"]`, container);
      const activeForm = $('[data-public-comment-form]', card);
      card.versionForms = new Map();
      for (const {id} of asset.versions) {
        const saved = drafts.get(id);
        if (!saved) continue;
        if (id === Number(activeForm.dataset.publicFormVersion)) activeForm.replaceWith(saved);
        else card.versionForms.set(id, saved);
      }
      restorePublicDraftTools(card);
    }
  }
  const pagination = data.pagination || { total: data.assets.length, offset: 0, has_more: false };
  state.publicShareHasMore = Boolean(pagination.has_more);
  $('#publicLoadMore').hidden = !state.publicShareHasMore;
  state.publicShareData = append && state.publicShareData
    ? { ...data, assets: [...state.publicShareData.assets, ...data.assets] }
    : data;
  updatePublicPicks();
}

let publicShareRevision = 0;
let publicShareRefreshing = false;
let stopGuestExpiry;
let guestDeadline = Infinity;
const guestExpired = '分享已过期，请联系分享者获取新链接。';

// Every guest action can discover that the whole link has been withdrawn.
// A missing individual version, asset or comment must leave other drafts intact.
async function guestRequest(url, {json, ...options}) {
  const revision = publicShareRevision;
  const sentAt = performance.now();
  if (sentAt >= guestDeadline) return clearGuestView(guestExpired);
  if (json) {
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(json);
  }
  const permissions = state.publicShareData?.share.permission_revision;
  if (permissions) options.headers = {...options.headers, 'X-Share-Permissions': permissions};
  const response = await fetch(url, {method: 'POST', ...options});
  if (revision !== publicShareRevision) return;
  const data = response.ok ? await response.json() : await response.json().catch(() => ({}));
  if (revision !== publicShareRevision) return;
  if (response.status === 401) {
    const notify = state.publicShareData || json?.access_code;
    clearGuestView();
    if (notify) toast('访问码错误，请重新输入', true);
    return;
  }
  if (response.status === 404 && data.detail === '分享不存在、已关闭或已过期') {
    return clearGuestView(data.detail);
  }
  if (response.status === 409 && data.detail === '访客权限已变更，请刷新分享页面') {
    clearGuestView(data.detail);
    clearTimeout(toast.timer);
    $('#toast').className = 'toast';
    const refresh = document.createElement('button');
    refresh.className = 'primary';
    refresh.dataset.refreshRights = '';
    refresh.textContent = '刷新并查看';
    refresh.onclick = () => location.reload();
    $('#publicAssets [role=status]').append(refresh);
    return;
  }
  if (!response.ok) {
    const error = new Error(data.detail || `请求失败 (${response.status})`);
    error.status = response.status;
    throw error;
  }
  const deadline = data.share ? deliveryDeadline(data.share, sentAt) : Infinity;
  if (Math.min(deadline, guestDeadline) <= performance.now()) return clearGuestView(guestExpired);
  if (deadline < guestDeadline) {
    guestDeadline = deadline;
    stopGuestExpiry?.();
    stopGuestExpiry = watchShareExpiry(deadline, () => clearGuestView(guestExpired));
  }
  if (revision === publicShareRevision) return data;
}

function clearGuestView(message = '') {
  endGuestComparison?.();
  // Invalidate in-flight page loads before detaching media and guest drafts.
  publicShareRevision++;
  publicShareRefreshing = false;
  stopGuestExpiry?.();
  stopGuestExpiry = null;
  guestDeadline = Infinity;
  if (state.publicShareData) {
    const scope = attachmentScope();
    for (const [key, item] of pendingAttachments) {
      if (item.scope === scope) pendingAttachments.delete(key);
    }
    saveAttachmentRetries();
  }
  if (publicModelDispose) {
    publicModelDispose();
    publicModelDispose = null;
  }
  const container = $('#publicAssets');
  for (const media of $$('video, audio', container)) {
    media.pause();
    media.removeAttribute('src');
    media.replaceChildren();
    media.load();
  }
  container.replaceChildren();
  if (message) {
    const info = document.createElement('div');
    info.className = 'empty-state';
    info.setAttribute('role', 'status');
    info.textContent = message;
    container.append(info);
  }
  state.publicShareData = null;
  state.publicShareHasMore = false;
  state.publicShareNextOffset = 0;
  state.publicVersionIds = {};
  state.publicAccessCode = '';
  $('#publicAccessForm').reset();
  publicPickCursor = 0;
  $('#publicReviewTools').reset();
  $('#publicReviewTools').hidden = true;
  $('#publicPickProgress').textContent = '';
  $('#publicLoadMore').dataset.pick = '';
  $('#publicAccessForm').hidden = Boolean(message);
  $('#publicLoadMore').hidden = true;
  $('#publicShareTitle').textContent = '素材审阅';
  $('#publicShareDescription').textContent = '';
  $('#publicBrandLogo').hidden = true;
  $('#publicBrandLogo').removeAttribute('src');
  $('#publicBrand').textContent = 'NAS AI Space';
  $('#publicBrand').closest('.public-share-head').style.removeProperty('--share-brand');
}

async function loadPublicShare(accessCode = '', offset = 0, append = false) {
  if (append && (publicShareRefreshing || !state.publicShareData)) return;
  const revision = append ? publicShareRevision : ++publicShareRevision;
  if (!append) publicShareRefreshing = true;
  const token = decodeURIComponent(location.pathname.split('/').filter(Boolean)[1] || '');
  const loaded = !append && state.publicShareData ? state.publicShareNextOffset : 0;
  const existing = new Set(append ? state.publicShareData.assets.map(item => item.id) : []);
  const assets = new Map();
  let next = offset;
  let data;
  try {
    do {
      const limit = next > offset && loaded > next ? Math.min(200, loaded - next) : 200;
      data = await guestRequest(`/api/public/shares/${encodeURIComponent(token)}`, {
        json: { access_code: accessCode, limit, offset: next, reviewer_key:reviewer.key },
      });
      if (!data || revision !== publicShareRevision) return;
      for (const item of data.assets) {
        if (!existing.has(item.id)) assets.set(item.id, item);
      }
      next += data.assets.length;
    } while (data.assets.length && data.pagination?.has_more && (next < loaded || (append && !assets.size)));
    if (performance.now() >= guestDeadline) return clearGuestView(guestExpired);
    state.publicAccessCode = accessCode;
    $('#publicAccessForm').hidden = true;
    renderPublicShare({...data, assets: [...assets.values()]}, append);
    state.publicShareNextOffset = next;
  } catch (error) {
    if (revision !== publicShareRevision) return;
    if (state.publicShareData && (error.status >= 500 || error.status === 429)) {
      toast('暂时无法更新分享，请稍后重试', true);
    } else if (error.status) clearGuestView(error.message);
    else toast(error.message || '暂时无法读取分享', true);
  } finally {
    if (!append && revision === publicShareRevision) publicShareRefreshing = false;
  }
}

function bootPublicShare() {
  $('.app-shell').hidden = true;
  $('#publicShareShell').hidden = false;
  loadPublicShare('');
}

// ❓ 帮助点弹层：原生 title 只在鼠标悬停时可见，触屏完全不可用，
// 点击切换一个跟随的小气泡，点外部 / Escape 关闭
let helpTipEl = null;
function closeHelpTip() {
  helpTipEl?.remove();
  helpTipEl = null;
}
function openHelpTip(dot) {
  closeHelpTip();
  const text = dot.getAttribute('title') || '';
  if (!text) return;
  helpTipEl = document.createElement('div');
  helpTipEl.className = 'help-tip';
  helpTipEl.textContent = text;
  helpTipEl._dot = dot;
  document.body.appendChild(helpTipEl);
  const rect = dot.getBoundingClientRect();
  const left = Math.max(8, Math.min(rect.left - 8, window.innerWidth - helpTipEl.offsetWidth - 8));
  helpTipEl.style.top = `${rect.bottom + window.scrollY + 8}px`;
  helpTipEl.style.left = `${left}px`;
}

// 附件选择器：隐藏原生文件输入后，用自定义文案显示已选文件（审阅评论与公共分享共用）
document.addEventListener('change', event => {
  const input = event.target instanceof Element ? event.target.closest('.attachment-picker input[type=file]') : null;
  if (!input) return;
  const nameEl = input.closest('.attachment-picker')?.querySelector('.attach-name');
  if (!nameEl) return;
  const files = [...input.files];
  nameEl.textContent = files.length ? `${files.length} 个文件 · ${files[0].name}${files.length > 1 ? ' 等' : ''}` : '未选择文件';
});

document.addEventListener('click', async event => {
  if (event.target.closest('#homeImageSearch')) return openReferencePicker(true);
  if (event.target.closest('#openImageSearch')) return openReferencePicker();
  if (event.target.closest('[data-inspector-toggle]')) {
    const workbench = event.target.closest('.workbench');
    cancelInspectorClick();
    setInspectorOpen(workbench, !workbench.classList.contains('inspector-open'));
    return;
  }
  const clip=event.target.closest('[data-export-clip]');if(clip){event.stopPropagation();return openClipModal(clip.dataset.exportClip,clip.dataset.time||0);}
  const clipDownload=event.target.closest('[data-clip-download]');if(clipDownload)return downloadAuthenticated(`/api/clips/${clipDownload.dataset.clipDownload}/download`,`视频片段-${clipDownload.dataset.clipDownload}.mp4`);
  if(event.target.closest('#toggleMultimodal')){try{const policy={...state.indexStatus.multimodal.policy,paused:!state.indexStatus.multimodal.policy.paused};await api('/api/index/multimodal/policy',{method:'PUT',body:JSON.stringify(policy)});await loadIndexStatus(true);}catch(error){toast(error.message,true)}return;}
  if(event.target.closest('#retryMultimodal')){try{const result=await api('/api/index/multimodal/retry',{method:'POST'});toast(`${result.files} 个素材重新加入索引队列`);await loadIndexStatus()}catch(error){toast(error.message,true)}return;}
  if(event.target.closest('#retryCaptionFailures')){try{const result=await api('/api/operations/caption-failures/retry',{method:'POST'});toast(`${result.files} 张失败照片已重新加入无损升级队列`);await loadTasks()}catch(error){toast(error.message,true)}return;}
  const verifyRecovery=event.target.closest('[data-recovery-verify]');if(verifyRecovery){verifyRecovery.disabled=true;try{await api(`/api/operations/recovery/${encodeURIComponent(verifyRecovery.dataset.recoveryVerify)}/verify`,{method:'POST'});toast('恢复包哈希及数据库完整性校验通过')}catch(error){toast(error.message,true)}finally{verifyRecovery.disabled=false}return;}
  const downloadRecovery=event.target.closest('[data-recovery-download]');if(downloadRecovery)return downloadAuthenticated(`/api/operations/recovery/${encodeURIComponent(downloadRecovery.dataset.recoveryDownload)}/download`,downloadRecovery.dataset.recoveryDownload);

  const helpDot = event.target.closest('.help-dot');
  if (helpDot) {
    // 再次点击同一个帮助点 = 收起
    if (helpTipEl && helpTipEl._dot === helpDot) closeHelpTip();
    else openHelpTip(helpDot);
    return;
  }
  if (helpTipEl && !event.target.closest('.help-tip')) closeHelpTip();
  const section = event.target.closest('#nav .nav-section-toggle');
  if (section) {
    const panel = setNavSection(section, section.getAttribute('aria-expanded') !== 'true');
    if (!panel.hidden) {
      const nav = $('#nav');
      const overflow = panel.getBoundingClientRect().bottom - nav.getBoundingClientRect().bottom;
      const space = section.getBoundingClientRect().top - nav.getBoundingClientRect().top;
      nav.scrollTop += Math.max(0, Math.min(overflow, space));
    }
    return;
  }
  if (event.target.closest('.card-select, .duplicate-select')) return;
  const nav = event.target.closest('[data-view]');
  if (nav) return showView(nav.dataset.view);
  const go = event.target.closest('[data-go]');
  if (go) return showView(go.dataset.go);
  if (event.target.closest('#menuButton')) return setSidebar(true);
  if (event.target.closest('#closeSidebar') || event.target.matches('#workspaceSidebar.open')) return setSidebar(false);
  if (event.target.closest('#settingsButton')) {
    return showView(isAdmin() ? 'operations' : 'libraries');
  }
  if (event.target.closest('#tokenButton')) {
    $('#tokenForm [name=token]').value = state.user?.auth_type === 'api_token' ? state.token : '';
    applyRole();
    // 未登录时点开安全设置：登录成功后重新打开账号面板，而不是默默回到首页
    state.reopenAuthAfterLogin = !state.user;
    $('#authTitle').textContent = state.user ? '账号与安全' : '连接私有空间';
    return openModal($('#tokenModal'));
  }
  if (event.target.closest('#uploadButton')) return openModal($('#uploadModal'));
  if (event.target.closest('#clearSearchFilters')) {
    clearCriteria();
    filterFocusTarget('search').focus({preventScroll:true});
    return refreshSearchFilters();
  }
  if (event.target.closest('#cancelSmartAlbum')) return editSmartAlbum(null);
  if (event.target.closest('[data-refresh-album]')) return openSmartAlbum(state.currentSmartAlbumId);
  if (event.target.closest('#saveSmartAlbum, #updateSmartAlbum')) {
    const editing = event.target.closest('#updateSmartAlbum') ? state.editingAlbum : null;
    const query = state.visualQuery?.sourceId ? state.visualQuery.label : $('#mainSearchInput').value.trim();
    if (!query && state.sceneSearch) return toast('请输入画面描述', true);
    if (!query && !state.kind && !searchFilterParams().size) return toast('请设置筛选条件或输入关键词', true);
    const kind = state.kind, filters = currentSmartAlbumFilters();
    const token = state.token;
    const name = await promptDialog({ title: editing ? '更新名称和筛选条件' : '保存为智能相册',
      label: '相册名称', value: editing?.name || query.slice(0, 30) || '我的筛选' });
    if (!name?.trim() || state.token !== token || (editing && editing !== state.editingAlbum)) return;
    try {
      const saved = await api(editing ? `/api/smart-albums/${editing.id}` : '/api/smart-albums', {
        method: editing ? 'PUT' : 'POST',
        body: JSON.stringify({
          name: name.trim(), expected_updated_at: editing?.updated_at,
          query, kind, filters,
        }),
      });
      if (state.token !== token) return;
      if (editing && editing === state.editingAlbum) editSmartAlbum(saved);
      toast(editing ? '相册名称和条件已更新' : '智能相册已保存');
      loadSmartAlbums();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const deleteSmartAlbum = event.target.closest('[data-delete-smart-album]');
  if (deleteSmartAlbum) {
    event.stopPropagation();
    if (!(await confirmDialog({ title: '删除智能相册', body: '删除后不会影响任何原文件。', danger: true, confirmText: '删除' }))) return;
    try {
      await api(`/api/smart-albums/${deleteSmartAlbum.dataset.deleteSmartAlbum}`, { method: 'DELETE' });
      toast('智能相册已删除');
      loadSmartAlbums();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const smartAlbum = event.target.closest('[data-smart-album]');
  if (smartAlbum) return openSmartAlbum(smartAlbum.dataset.smartAlbum);
  if (event.target.closest('[data-smart-album-back]')) return resetAlbumDetail();
  const moreAlbum = event.target.closest('[data-album-more]');
  if (moreAlbum) return openSmartAlbum(state.currentSmartAlbumId, Number(moreAlbum.dataset.albumMore));
  const useSmartAlbum = event.target.closest('[data-use-smart-album]');
  if (useSmartAlbum) {
    const album = state.smartAlbums.find(item => item.id === Number(useSmartAlbum.dataset.useSmartAlbum));
    if (!album) return;
    editSmartAlbum(album);
    state.kind = album.kind || '';
    $$('[data-kind]').forEach(element => element.classList.toggle('active', element.dataset.kind === state.kind));
    const filters = album.filters || {};
    state.projectSearchRules = filters.project_rules ? JSON.parse(filters.project_rules) : null;
    restoreMediaValues('search', filters);
    restoreSearchOption($('#searchLibrary'), filters.library_id, '资料来源');
    $('#searchDateFrom').value = filters.date_from || '';
    $('#searchDateTo').value = filters.date_to || '';
    restoreSearchOption($('#searchPerson'), filters.person_id, '人物');
    restoreSearchOption($('#searchPlace'), filters.place_id, '地点');
    restoreSearchOption($('#searchEvent'), filters.event_id, '事件');
    restoreSearchOption($('#searchTag'), filters.tag, '标签');
    $('#searchFavorite').checked = Boolean(filters.favorite);
    state.sceneSearch = Boolean(filters.scene);
    restoreSearchOption($('#minimumMatch'), filters.min_score, '相似度 ' + Math.round(filters.min_score * 100) + '%');
    updateVisualProjects($('#visualProjectFilter'), String(filters.project_id || ''));
    renderLibTrees();
    if (filters.source_id) return runVisualSearch(null, {sourceId: filters.source_id, page: filters.source_page,
      label: album.query, kind: state.kind || 'visual'});
    return runSearch(album.query);
  }
  if (event.target.closest('#newConversation')) {
    resetConversation();
    return;
  }
  if (event.target.closest('#deleteConversation') && state.currentConversationId) {
    if (!(await confirmDialog({ title: '删除当前对话', body: '对话记录删除后不可恢复。', danger: true, confirmText: '删除' }))) return;
    try {
      await api(`/api/conversations/${state.currentConversationId}`, { method: 'DELETE' });
      resetConversation();
      await loadConversations();
      toast('对话已删除');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#repairIndex') || event.target.closest('#repairFromOperations')) {
    const button = event.target.closest('#repairIndex, #repairFromOperations');
    const limit = Number(button.closest('.repair-callout, .panel-head')?.querySelector('.repair-limit')?.value || 50);
    try {
      const result = await api('/api/index/repair', { method: 'POST', body: JSON.stringify({ limit }) });
      toast(result.existing ? '已有自动修复任务在运行' : limit >= 100000 ? '已加入全部部分索引文件的修复任务' : `已加入 ${limit} 个部分索引修复任务`);
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#mergePeople')) {
    const ids = $$('[data-select-person]:checked').map(input => Number(input.dataset.selectPerson));
    if (ids.length < 2) return toast('至少选择两个人物', true);
    try {
      await api('/api/people/merge', {
        method: 'POST',
        body: JSON.stringify({ target_id: ids[0], source_ids: ids.slice(1) }),
      });
      toast('人物已合并');
      loadPeople(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#hidePeople')) {
    const ids = $$('[data-select-person]:checked').map(input => Number(input.dataset.selectPerson));
    if (!ids.length) return;
    if (!(await confirmDialog({ title: '隐藏所选人物', body: `将隐藏选中的 ${ids.length} 个人物分组，照片本身不受影响。` }))) return;
    try {
      await Promise.all(ids.map(id => api(`/api/people/${id}`, { method: 'DELETE' })));
      toast('所选人物已隐藏');
      loadPeople(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#mergeEvents')) {
    const ids = $$('[data-select-event]:checked').map(input => Number(input.dataset.selectEvent));
    if (ids.length < 2) return toast('至少选择两个事件', true);
    try {
      await api('/api/events/merge', {
        method: 'POST',
        body: JSON.stringify({ target_id: ids[0], source_ids: ids.slice(1) }),
      });
      toast('事件已合并');
      loadEvents(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#hideEvents')) {
    const ids = $$('[data-select-event]:checked').map(input => Number(input.dataset.selectEvent));
    if (!ids.length) return;
    if (!(await confirmDialog({ title: '隐藏所选事件', body: `将隐藏选中的 ${ids.length} 个事件相册，文件本身不受影响。` }))) return;
    try {
      await Promise.all(ids.map(id => api(`/api/events/${id}`, { method: 'DELETE' })));
      toast('所选事件已隐藏');
      loadEvents(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#personSetCover')) {
    const selected = $('[data-curation-item]:checked', $('#personDetail'));
    if (!selected) return toast('请选择一张照片', true);
    try {
      await api(`/api/people/${$('#personDetail').dataset.personId}/cover`, {
        method: 'PUT',
        body: JSON.stringify({ item_id: Number(selected.dataset.curationItem) }),
      });
      toast('人物封面已更新');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#personSplit')) {
    const ids = $$('[data-curation-item]:checked', $('#personDetail')).map(input => Number(input.dataset.curationItem));
    if (!ids.length) return toast('请选择要拆分的人脸', true);
    const name = await promptDialog({ title: '拆分人物', label: '新人物名称', value: '待命名人物' });
    if (name == null) return;
    try {
      await api(`/api/people/${$('#personDetail').dataset.personId}/split`, {
        method: 'POST',
        body: JSON.stringify({ face_ids: ids, name: name.trim() }),
      });
      toast('已拆分为新人物');
      loadPeople(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#eventSetCover')) {
    const selected = $('[data-curation-item]:checked', $('#eventDetail'));
    if (!selected) return toast('请选择一张照片', true);
    try {
      await api(`/api/events/${$('#eventDetail').dataset.eventId}/cover`, {
        method: 'PUT',
        body: JSON.stringify({ item_id: Number(selected.dataset.curationItem) }),
      });
      toast('事件封面已更新');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#eventSplit')) {
    const ids = $$('[data-curation-item]:checked', $('#eventDetail')).map(input => Number(input.dataset.curationItem));
    if (!ids.length) return toast('请选择要拆分的文件', true);
    const name = await promptDialog({ title: '拆分事件', label: '新事件名称', value: '新事件' });
    if (!name?.trim()) return;
    try {
      await api(`/api/events/${$('#eventDetail').dataset.eventId}/split`, {
        method: 'POST',
        body: JSON.stringify({ file_ids: ids, name: name.trim() }),
      });
      toast('已拆分为新事件');
      loadEvents(true);
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#bulkRecycleDuplicates')) {
    const ids = $$('[data-duplicate-file]:checked').map(input => Number(input.dataset.duplicateFile));
    if (!ids.length) return toast('没有选中可清理副本', true);
    if (!(await confirmDialog({ title: '批量移入回收站', body: `将选中的 ${ids.length} 个重复副本移入可恢复回收站。`, danger: true, confirmText: '移入回收站' }))) return;
    try {
      await api('/api/recycle', { method: 'POST', body: JSON.stringify({ file_ids: ids }) });
      toast(`${ids.length} 个重复副本已移入回收站`);
      loadOrganizer();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#analyzePeople')) {
    try {
      await api('/api/people/analyze', { method: 'POST' });
      toast('人物识别任务已加入队列');
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#analyzePlaces')) {
    try {
      await api('/api/places/analyze', { method: 'POST' });
      toast('地点相册分析已加入队列');
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#analyzeEvents')) {
    try {
      await api('/api/events/analyze', { method: 'POST' });
      toast('事件相册分析已加入队列');
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('[data-person-back]')) return loadPeople(true);
  const person = event.target.closest('[data-person]');
  if (person) return openPerson(person.dataset.person);
  const rename = event.target.closest('[data-person-rename]');
  if (rename) {
    const name = await promptDialog({ title: '重命名人物', label: '人物名称', value: rename.dataset.personName });
    if (name?.trim()) {
      try {
        await api(`/api/people/${rename.dataset.personRename}`, { method: 'PUT', body: JSON.stringify({ name: name.trim() }) });
        toast('人物名称已保存');
        openPerson(rename.dataset.personRename);
      } catch (error) { toast(error.message, true); }
    }
    return;
  }
  if (event.target.closest('[data-place-back]')) return loadPlaces();
  const place = event.target.closest('[data-place]');
  if (place) return openPlace(place.dataset.place);
  const renamePlace = event.target.closest('[data-place-rename]');
  if (renamePlace) {
    const name = await promptDialog({ title: '重命名地点', label: '地点名称', value: renamePlace.dataset.albumName });
    if (name?.trim()) {
      try {
        await api(`/api/places/${renamePlace.dataset.placeRename}`, { method: 'PUT', body: JSON.stringify({ name: name.trim() }) });
        toast('地点名称已保存');
        openPlace(renamePlace.dataset.placeRename);
      } catch (error) { toast(error.message, true); }
    }
    return;
  }
  if (event.target.closest('[data-event-back]')) return loadEvents(true);
  const albumEvent = event.target.closest('[data-event]');
  if (albumEvent) return openEvent(albumEvent.dataset.event);
  const renameEvent = event.target.closest('[data-event-rename]');
  if (renameEvent) {
    const name = await promptDialog({ title: '重命名事件', label: '事件名称', value: renameEvent.dataset.albumName });
    if (name?.trim()) {
      try {
        await api(`/api/events/${renameEvent.dataset.eventRename}`, { method: 'PUT', body: JSON.stringify({ name: name.trim() }) });
        toast('事件名称已保存');
        openEvent(renameEvent.dataset.eventRename);
      } catch (error) { toast(error.message, true); }
    }
    return;
  }
  if (event.target.closest('#addUser')) return openUserModal();
  const userProjects = event.target.closest('[data-user-projects]');
  if (userProjects) return openUserProjects(userProjects.dataset.userProjects);
  if (event.target.closest('#userProjectsRetry')) return loadUserProjects();
  if (event.target.closest('#userProjectsPrevious')) return loadUserProjects(Math.max(0, Number($('#userProjectsModal').dataset.offset) - 50));
  if (event.target.closest('#userProjectsNext')) return loadUserProjects(Number($('#userProjectsModal').dataset.offset) + 50);
  const userProject = event.target.closest('[data-user-project-open]');
  if (userProject) {
    closeModal($('#userProjectsModal'));
    return openProject(userProject.dataset.userProjectOpen);
  }
  const editUser = event.target.closest('[data-edit-user]');
  if (editUser) return openUserModal(state.users.find(user => user.id === Number(editUser.dataset.editUser)));
  const formatButton = event.target.closest('#toggleBackupFormat');
  if (formatButton) {
    formatButton.disabled = true;
    try {
      await api('/api/operations/backups/format/' + formatButton.dataset.next, {method: 'PUT'});
      await loadOperations();
    } catch (error) { toast(error.message, true); } finally { formatButton.disabled = false; }
    return;
  }
  if (event.target.closest('#downloadSelectedBackup')) {
    const name = $('#backupExportPoint').value;
    if (!name) return;
    return downloadAuthenticated('/api/operations/backups/' + encodeURIComponent(name) + '/download', name);
  }
  if (event.target.closest('#createBackup')) {
    try {
      const backup = await api('/api/operations/backups', { method: 'POST' });
      toast(backup.recovery?`完整恢复包已完成：${backup.recovery.name}`:`备份已完成：${backup.name}`);
      loadOperations();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#checkIndexConsistency')) {
    await loadIndexConsistency();
    return;
  }
  if (event.target.closest('#repairIndexConsistency')) {
    const count = Number(event.target.closest('#repairIndexConsistency').dataset.issueCount || 0);
    if (!(await confirmDialog({
      title: '修复索引一致性',
      body: `将清理孤立向量，并把 ${fmtCount(count)} 个异常资料加入无损重建队列。继续吗？`,
      confirmText: '开始修复',
    }))) return;
    try {
      const result = await api('/api/operations/index-consistency/repair', { method: 'POST' });
      toast(result.task_id ? '异常索引已加入修复队列' : '孤立向量已清理');
      await loadIndexConsistency();
      if (result.task_id) showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#compactDatabase')) {
    if (!(await confirmDialog({
      title: '压缩索引数据库',
      body: '系统会先创建安全备份，再清理旧版冗余向量并回收空间。压缩期间请勿开始新的索引任务。',
      confirmText: '备份并压缩',
    }))) return;
    try {
      const result = await api('/api/operations/database/compact', { method: 'POST' });
      toast(`数据库已压缩，回收 ${fmtBytes(result.reclaimed_bytes)}`);
      loadOperations();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#addLibrary')) return openLibraryPicker();
  if (event.target.matches('[data-close]') || event.target.classList.contains('modal')) {
    const modal = event.target.closest('.modal');
    if (modal?.id === 'tokenModal' && state.bootstrapRequired) return;
    if (modal) closeModal(modal);
    return;
  }
  const filter = event.target.closest('[data-kind]');
  if (filter) {
    if (state.visualQuery && (!state.visualQuery.sourceId || state.visualQuery.page) && filter.dataset.kind === 'audio') return toast('画面搜索不包含音频，请先退出画面搜索');
    state.kind = filter.dataset.kind;
    if (state.visualQuery) return refreshVisualSearch();
    syncSearchControls();
    const query = $('#mainSearchInput').value;
    if (query || !state.sceneSearch) runSearch(query);
    return;
  }
  const cancel = event.target.closest('[data-cancel]');
  if (cancel) {
    try {
      // 运行中的任务只能在批次检查点停止，等待中的会立即取消
      const running = Boolean(cancel.closest('.task-card')?.querySelector('.task-status.running'));
      await api(`/api/tasks/${cancel.dataset.cancel}/cancel`, { method: 'POST' });
      toast(running ? '已请求取消，将在当前批次结束后停止' : '任务已取消');
      loadTasks();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const retry = event.target.closest('[data-retry]');
  if (retry) {
    try {
      await api(`/api/tasks/${retry.dataset.retry}/retry`, { method: 'POST' });
      toast('任务已重新加入队列');
      loadTasks();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const analysis = event.target.closest('[data-analyze]');
  if (analysis) {
    try {
      await api(`/api/organizer/analyze/${analysis.dataset.analyze}`, { method: 'POST' });
      toast(analysis.dataset.analyze === 'similar' ? '相似照片分析已加入队列' : '重复文件分析已加入队列');
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const organizerMode = event.target.closest('[data-organizer-mode]');
  if (organizerMode) {
    state.organizerMode = organizerMode.dataset.organizerMode;
    $$('[data-organizer-mode]').forEach(element => element.classList.toggle('active', element === organizerMode));
    loadOrganizer();
    return;
  }
  const remove = event.target.closest('[data-delete-library]');
  if (remove) {
    if (!(await confirmDialog({ title: '移除资料来源', body: '移除后将删除此来源的索引记录，不会删除原文件。', danger: true, confirmText: '移除' }))) return;
    try {
      await api(`/api/libraries/${remove.dataset.deleteLibrary}`, { method: 'DELETE' });
      toast('已移除资料来源');
      loadLibraries();
      loadDashboard();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const suggestion = event.target.closest('.suggestions button');
  if (suggestion) {
    showView('ask');
    ask(suggestion.textContent);
    return;
  }
  const seek = event.target.closest('[data-seek]');
  if (seek) {
    const media = $('#filePreview video, #filePreview audio');
    if (media) {
      media.currentTime = Number(seek.dataset.seek);
      media.play().catch(() => {});
    }
    return;
  }
  if (event.target.closest('#createVectorSnapshot')) {
    try {
      const snapshot = await api('/api/operations/vector-snapshots', { method: 'POST' });
      toast(`向量快照已创建：${snapshot.name}`);
      loadOperations();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#upgradeCaptions')) {
    const button = event.target.closest('#upgradeCaptions');
    const limit = Number(button.closest('.panel-head')?.querySelector('.repair-limit')?.value || 50);
    try {
      const result = await api('/api/vision/upgrade', {
        method: 'POST',
        body: JSON.stringify({ limit }),
      });
      toast(result.existing ? '已有图片描述升级任务在运行' : `已加入 ${limit} 张图片的无损描述升级任务`);
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const restoreSnapshot = event.target.closest('[data-restore-snapshot]');
  if (restoreSnapshot) {
    const collection = $('#snapshotList').dataset.collection;
    const confirmation = await promptDialog({ title: '恢复向量快照', body: `恢复会覆盖当前向量集合，且不可撤销。请输入 ${collection} 确认。`, label: '集合名称', danger: true, confirmText: '恢复' });
    if (confirmation !== collection) return;
    try {
      await api(`/api/operations/vector-snapshots/${encodeURIComponent(restoreSnapshot.dataset.restoreSnapshot)}/restore`, {
        method: 'POST',
        body: JSON.stringify({ confirm: confirmation }),
      });
      toast('向量快照已恢复');
      loadOperations();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const deleteSnapshot = event.target.closest('[data-delete-snapshot]');
  if (deleteSnapshot) {
    if (!(await confirmDialog({ title: '删除向量快照', body: '删除这个本地向量快照？', danger: true, confirmText: '删除' }))) return;
    try {
      await api(`/api/operations/vector-snapshots/${encodeURIComponent(deleteSnapshot.dataset.deleteSnapshot)}`, { method: 'DELETE' });
      toast('向量快照已删除');
      loadOperations();
    } catch (error) { toast(error.message, true); }
    return;
  }
  // 阶段八（容器资源）：在线调整内存上限 / 重启容器
  const applyMemory = event.target.closest('[data-apply-memory]');
  if (applyMemory) {
    if (applyMemory.disabled) return;
    const service = applyMemory.dataset.applyMemory;
    const row = applyMemory.closest('.container-row');
    const input = row.querySelector('input');
    const draft = memoryDrafts.get(input);
    const mb = Number(input?.value);
    const min = Number(input?.min) || 256;
    if (!Number.isInteger(mb) || mb < min || mb > 8192) { toast(`内存上限需为 ${min}–8192 之间的整数 MB`, true); return; }
    try {
      setContainerBusy(row, true);
      const result = await api(`/api/ops/containers/${encodeURIComponent(service)}/memory`, {
        method: 'POST',
        body: JSON.stringify({ mb }),
      });
      if (memoryDrafts.get(input) === draft) memoryDrafts.delete(input);
      reflectMemoryLimit(input, result.mem_limit_mb);
      toast(`内存上限已调整为 ${result.mem_limit_mb} MB`);
    } catch (error) {
      toast(error.message, true);
    } finally {
      setContainerBusy(row, false);
      loadContainers();
    }
    return;
  }
  const restartContainer = event.target.closest('[data-restart-container]');
  if (restartContainer) {
    const service = restartContainer.dataset.restartContainer;
    const label = OPS_SERVICE_LABELS[service] || service;
    const self = service === 'app';
    if (!(await confirmDialog({
      title: `重启${label}容器`,
      body: self ? '重启应用容器期间页面将短暂断开，稍后请手动刷新。' : `重启${label}容器？进行中的任务可能中断。`,
      danger: true,
      confirmText: '重启',
    }))) return;
    if (!restartContainer.isConnected || restartContainer.disabled) return;
    const row = restartContainer.closest('.container-row');
    try {
      setContainerBusy(row, true);
      await api(`/api/ops/containers/${encodeURIComponent(service)}/restart`, { method: 'POST' });
      toast(self ? '应用容器正在重启，页面将短暂断开' : `${label}容器正在重启`);
      if (!self) [3000, 16000].forEach(ms => setTimeout(() => {
        if ($('#view-operations')?.classList.contains('active')) loadContainers();
      }, ms));
    } catch (error) {
      toast(error.message, true);
    } finally {
      setContainerBusy(row, false);
      loadContainers();
    }
    return;
  }
  if (event.target.closest('#refreshRecycle')) return loadRecycle();
  const recycleFile = event.target.closest('[data-recycle-file]');
  if (recycleFile) {
    if (!(await confirmDialog({ title: '移入回收站', body: '将这个重复副本移入可恢复回收站？系统会再次确认仍有保留副本。', danger: true, confirmText: '移入回收站' }))) return;
    try {
      await api('/api/recycle', {
        method: 'POST',
        body: JSON.stringify({ file_ids: [Number(recycleFile.dataset.recycleFile)] }),
      });
      toast('重复副本已安全移入回收站');
      await loadOrganizer();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const restoreTrash = event.target.closest('[data-restore-trash]');
  if (restoreTrash) {
    try {
      await api(`/api/recycle/${restoreTrash.dataset.restoreTrash}/restore`, { method: 'POST' });
      toast('文件已恢复，正在重新索引');
      loadRecycle();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const purgeTrash = event.target.closest('[data-purge-trash]');
  if (purgeTrash) {
    if (!(await confirmDialog({ title: '永久清除文件', body: '永久清除后无法恢复，确定继续？', danger: true, confirmText: '永久清除' }))) return;
    try {
      await api(`/api/recycle/${purgeTrash.dataset.purgeTrash}`, { method: 'DELETE' });
      toast('文件已永久清除');
      loadRecycle();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#reindexFile') && state.currentFile) {
    const file = state.currentFile;
    try {
      await api(`/api/files/${state.currentFile.id}/reindex`, { method: 'POST' });
      if (state.currentFile !== file) return;
      toast('该文件已加入重新索引队列');
      closeFileViewer();
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const quickProject = event.target.closest('[data-quick-project]');
  if (quickProject) {
    cancelInspectorClick();
    return openAssetPicker({id: Number(quickProject.dataset.quickProject), name: quickProject.dataset.name});
  }
  const favorite = event.target.closest('[data-favorite-card], [data-inspector-favorite]');
  if (favorite) {
    event.stopPropagation();
    return changeFavorite(favorite.dataset.favoriteCard || favorite.dataset.inspectorFavorite, favorite.dataset.enabled !== '1');
  }
  const cardFeedback = event.target.closest('[data-card-feedback]');
  if (cardFeedback) {
    event.stopPropagation();
    try {
      await api(`/api/files/${cardFeedback.dataset.feedbackFile}/feedback`, {
        method: 'POST',
        body: JSON.stringify({
          query: state.currentSearchFeedbackQuery,
          verdict: cardFeedback.dataset.cardFeedback,
          note: '',
        }),
      });
      toast(cardFeedback.dataset.cardFeedback === 'relevant' ? '已记录：结果相关' : '已记录：结果不相关');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const findSimilar = event.target.closest('[data-find-similar]');
  if (findSimilar) {
    event.stopPropagation();
    const card = findSimilar.closest('[data-file]');
    return runSimilarSearch(findSimilar.dataset.findSimilar, card?.querySelector('h3, .row-body b')?.textContent || '当前文件', card?.dataset.page);
  }
  if (event.target.closest('#favoriteFile') && state.currentFile) {
    return changeFavorite(state.currentFile.id, !state.currentFile.favorite);
  }
  if (event.target.closest('#saveFileTags') && state.currentFile) {
    const file = state.currentFile;
    const value = $('#fileTags').value;
    const tags = value.split(/[,，]/).map(value => value.trim()).filter(Boolean);
    try {
      const data = await api(`/api/files/${state.currentFile.id}/tags`, {
        method: 'PUT',
        body: JSON.stringify({ tags }),
      });
      if (state.currentFile !== file) return;
      state.currentFile.tags = data.tags;
      if ($('#fileTags').value === value) $('#fileTags').value = data.tags.join(', ');
      toast('标签已保存');
      loadSearchFacets();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#saveManualCaption') && state.currentFile) {
    const file = state.currentFile;
    try {
      await api(`/api/files/${state.currentFile.id}/caption`, {
        method: 'PUT',
        body: JSON.stringify({ caption: $('#manualCaption').value.trim() }),
      });
      if (state.currentFile !== file) return;
      toast('人工描述已保存，正在重建向量索引');
      closeFileViewer();
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#saveManualTranscript') && state.currentFile) {
    const file = state.currentFile;
    try {
      await api(`/api/files/${state.currentFile.id}/transcript`, {
        method: 'PUT',
        body: JSON.stringify({ transcript: $('#manualTranscript').value.trim() }),
      });
      if (state.currentFile !== file) return;
      toast('转写校正已保存，正在重建向量索引');
      closeFileViewer();
      showView('tasks');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const fileFeedback = event.target.closest('[data-feedback]');
  if (fileFeedback && state.currentFile) {
    try {
      await api(`/api/files/${state.currentFile.id}/feedback`, {
        method: 'POST',
        body: JSON.stringify({
          query: state.currentSearchFeedbackQuery,
          verdict: fileFeedback.dataset.feedback,
          note: '',
        }),
      });
      toast('反馈已记录，会用于后续排序和质量改进');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#openOriginal') && state.currentFileUrl) {
    window.open(state.currentFileUrl, '_blank', 'noopener');
    return;
  }
  // ===== 阶段三（布局重构）：工作台布局切换、左栏抽屉、资料来源树与检查器操作 =====
  const wbLayout = event.target.closest('[data-wb-layout]');
  if (wbLayout) {
    const previous = state.browseLayout;
    if (previous === wbLayout.dataset.wbLayout) return;
    state.browseLayout = wbLayout.dataset.wbLayout;
    localStorage.setItem('nasAiViewLayout', state.browseLayout);
    applyBrowseLayout(previous);
    return;
  }
  const railToggle = event.target.closest('[data-rail-toggle], [data-close-rail]');
  if (railToggle) {
    const workbench = railToggle.closest('.workbench');
    setWorkbenchRail(workbench, !workbench.classList.contains('rail-open'), true);
    return;
  }
  // 移动端抽屉：点击遮罩（事件目标是 .workbench 本体）时收起左栏
  if (event.target.classList?.contains('workbench') && event.target.classList.contains('rail-open')
    && narrowWorkbench.matches) {
    setWorkbenchRail(event.target, false, true);
    return;
  }
  const railLib = event.target.closest('[data-rail-lib]');
  if (railLib) {
    const workbench = railLib.closest('.workbench');
    const select = workbench.id === 'searchWorkbench' ? $('#searchLibrary') : $('#librarySource');
    select.value = railLib.dataset.railLib;
    $$('.rail-lib', workbench).forEach(item => item.classList.toggle('active', item === railLib));
    select.dispatchEvent(new Event('change'));
    if (workbench.classList.contains('rail-open')) setWorkbenchRail(workbench, false, true);
    return;
  }
  const momentDetail = event.target.closest('[data-video-moments]');
  if (momentDetail) return openFileResult(momentDetail, momentDetail.dataset.videoMoments);
  const inspectorDetail = event.target.closest('[data-inspector-detail]');
  if (inspectorDetail) return openFileResult(inspectorDetail, inspectorDetail.dataset.inspectorDetail);
  const inspectorOpen = event.target.closest('[data-inspector-open]');
  if (inspectorOpen) return openOriginalFileById(inspectorOpen.dataset.inspectorOpen);
  const file = event.target.closest('[data-file]');
  if (file) {
    // 工作台视图且右栏可见（宽屏）：单击进入检查器；其余场景维持原有“单击开模态”
    if (file.closest('.workbench') && !matchMedia('(max-width: 1180px)').matches) {
      selectWorkbenchFile(file);
    } else {
      openFileResult(file);
    }
  }
});

// 工作台内双击卡片 / 列表行：直接打开完整详情模态
// 双击前先取消单击延迟的检查器请求，详情由 openFileViewer 统一拉取，同一接口只发 1 次
document.addEventListener('dblclick', event => {
  const file = event.target.closest('.workbench [data-file]');
  if (!file || event.target.closest('button, input, select, a')) return;
  cancelInspectorClick();
  openFileResult(file);
});

document.addEventListener('click', async event => {
  if (event.target.closest('#copyProjectLocation') && state.currentProjectId) {
    return copyWorkspaceLink({project:state.currentProjectId, folder:state.projectFolderId});
  }
  if (event.target.closest('#copyAssetLocation') && state.currentAsset) {
    return copyWorkspaceLink({project:state.currentAsset.project_id, asset:state.currentAsset.id,
      version:state.currentVersionId, time:reviewMedia() ? Number(reviewMedia().currentTime.toFixed(3)) : null});
  }
  if (event.target.closest('#copyFileLocation') && state.currentFile) {
    const media = $('#filePreview video, #filePreview audio');
    return copyWorkspaceLink({file:state.currentFile.id, time:media ? Number(media.currentTime.toFixed(3)) : null});
  }
  const copyComment = event.target.closest('[data-copy-comment-link]');
  if (copyComment && state.currentAsset) {
    const comment = state.currentAsset.comments.find(item => item.id === Number(copyComment.dataset.copyCommentLink));
    const anchor = comment?.parent_id ? state.currentAsset.comments.find(item => item.id === comment.parent_id) : comment;
    if (comment) return copyWorkspaceLink({project:state.currentAsset.project_id, asset:state.currentAsset.id,
      version:comment.version_id || state.currentVersionId, comment:comment.id, time:anchor?.time_start});
  }
  if (event.target.closest('#createProject, #homeNewProject')) return openProjectCreator();
  const project = event.target.closest('.project-card[data-project]');
  if (project) return openProject(project.dataset.project);
  if (event.target.closest('#backToProjects')) return showView('projects');
  const toggle = event.target.closest('[data-folder-fold]');
  if (toggle) {
    const id = Number(toggle.dataset.folderFold);
    if (!collapsedProjectFolders.delete(id)) collapsedProjectFolders.add(id);
    renderProjectFolders();
    $(`[data-folder-fold="${id}"]`)?.focus({preventScroll:true});
    return;
  }
  const edit = event.target.closest('[data-edit-folder]');
  if (edit) return openFolderEditor(Number(edit.dataset.editFolder));
  const folder = event.target.closest('[data-project-folder], [data-folder-jump]');
  if (folder) {
    const folderId = Number(folder.dataset.projectFolder ?? folder.dataset.folderJump) || null;
    if (folder.dataset.folderJump) {
      revealProjectFolder(folderId);
      renderProjectFolders();
    }
    if (state.projectFolderId === folderId && !state.projectSmartFolderId) return;
    if (state.projectSmartFolderId) $('#projectAssetSearch').reset();
    state.projectSmartFolderId = null;
    state.projectFolderId = folderId;
    updateProjectFolderSelection();
    clearProjectAssetSelection();
    return loadProjectAssets(0);
  }
  const smartFolder = event.target.closest('[data-project-smart]');
  if (smartFolder) {
    const item = state.projectDetails.smart_folders.find(folder => folder.id === Number(smartFolder.dataset.projectSmart));
    if (item) return showProjectSmartFolder(item);
  }
  const removeSmart = event.target.closest('[data-remove-smart]');
  if (removeSmart) {
    const projectId = state.currentProjectId;
    const id = Number(removeSmart.dataset.removeSmart);
    const confirmed = await openDialog({title: '移除这个智能文件夹？', body: '使用此规则的分享链接会显示为空。', danger: true});
    if (!confirmed || projectId !== state.currentProjectId) return;
    try {
      await api(`/api/projects/${projectId}/smart-folders/${id}`, {method: 'DELETE'});
      if (state.projectSmartFolderId === id) {
        state.projectSmartFolderId = null;
        state.projectAssetPage = 0;
        $('#projectAssetSearch').reset();
        clearProjectAssetSelection();
      }
      await loadProjectWorkspace(projectId);
      toast('已移除智能文件夹');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#createProjectFolder')) return openFolderEditor();
  if (event.target.closest('#projectInboxButton')) return openProjectInbox();
  if (event.target.closest('#projectEagleButton')) return openEagleImport();
  if (event.target.closest('#inboxEagleButton')) return openEagleImport();
  if (event.target.closest('#collectProjectInbox')) {
    try {
      const result = await api(`/api/projects/${state.currentProjectId}/inbox/collect`, { method: 'POST' });
      toast(result.existing ? '当前项目已有入库任务' : '入库扫描、AI 索引和项目收集已开始');
      await Promise.all([openProjectInbox(), loadTasks(true)]);
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#projectMembersButton')) {
    const modal = $('#projectMemberModal');
    modal.dataset.projectId = state.currentProjectId;
    $('#projectMemberSearch').value = '';
    openModal(modal);
    return loadProjectMemberManagement();
  }
  if (event.target.closest('#projectMemberRetry')) return loadProjectMemberManagement();
  if (event.target.closest('#projectMemberPrevious')) return loadProjectMemberManagement(Math.max(0, Number($('#projectMemberModal').dataset.offset) - 100));
  if (event.target.closest('#projectMemberNext')) return loadProjectMemberManagement(Number($('#projectMemberModal').dataset.offset) + 100);
  const removeMember = event.target.closest('[data-remove-project-member]');
  if (removeMember) {
    if (!(await confirmDialog({ title: '移除项目成员', body: $('#projectMemberModal').dataset.allMembers === 'true' ? '移除该用户的单独授权？项目仍为全员可见，该用户仍可查看。' : '从当前项目移除该成员？如果该成员失去访问权，其负责的素材将改为未分配。', danger: true, confirmText: '移除' }))) return;
    try {
      await api(`/api/projects/${state.currentProjectId}/members/${removeMember.dataset.removeProjectMember}`, { method: 'DELETE' });
      await loadProjectWorkspace(state.currentProjectId);
      closeModal($('#projectMemberModal'));
      toast('项目单独授权已移除');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#addProjectAsset')) return openAssetPicker();
  if (event.target.closest('#addFileToProject') && state.currentFile) {
    const {id, name} = state.currentFile;
    closeFileViewer();
    return openAssetPicker({id, name});
  }
  const picked = event.target.closest('[data-add-picked-file]');
  if (picked) {
    const projectId = Number($('#assetTargetProject').value);
    const folder = $('#assetTargetFolder');
    const folderId = folder.value ? Number(folder.value) : null;
    const session = addSession;
    const key = `${projectId}:${folder.value}:${picked.dataset.addPickedFile}`;
    if (!session || !projectId || folder.disabled || session.has(key)) return;
    session.set(key, '添加中');
    updateAddButtons();
    try {
      await api(`/api/projects/${projectId}/assets`, {
        method: 'POST',
        body: JSON.stringify({ file_id: Number(picked.dataset.addPickedFile), folder_id: folderId, title: '' }),
      });
      session.set(key, '已添加');
      if (session === addSession) updateAddButtons();
      toast('素材已加入项目');
      if (projectId === state.currentProjectId) await loadProjectWorkspace(projectId, true);
    } catch (error) {
      session.delete(key);
      if (session === addSession) updateAddButtons();
      toast(error.message, true);
    }
    return;
  }
  const parseEagle = event.target.closest('[data-parse-eagle]');
  if (parseEagle) return parseStoredEagle(parseEagle);
  const asset = event.target.closest('[data-asset]');
  if (asset && !event.target.closest('.project-asset-check, .asset-drag-handle, label.card-field')) return openAssetReview(asset.dataset.asset);
  const layout = event.target.closest('[data-asset-layout]');
  if (layout) {
    cancelProjectBox();
    state.assetLayout = layout.dataset.assetLayout;
    for (const button of $$('[data-asset-layout]')) {
      button.classList.toggle('active', button === layout);
      button.setAttribute('aria-pressed', String(button === layout));
    }
    return renderProjectAssets();
  }
  const review = event.target.closest('[data-review-asset]');
  if (review) return openAssetReview(review.dataset.reviewAsset, review.dataset.reviewTime === '' ? null : Number(review.dataset.reviewTime),
    {version:Number(review.dataset.reviewVersion) || null, comment:Number(review.dataset.reviewCommentId) || null});
  if (event.target.closest('#closeAssetReview')) return closeReview();
  if (event.target.closest('#compareVersions')) return toggleVersionCompare();
  if (event.target.closest('#openVersionModal') && state.currentAsset) return openVersionForm(state.currentAsset.id);
  if (event.target.closest('#applyLook')) {
    const form = $('#lookForm');
    lookPickerSession = { asset: state.currentAsset, versionId: state.currentVersionId };
    form.reset();
    form.querySelector('button.primary:not([data-look-file])').disabled = false;
    form.elements.lut_file_id.value = '';
    $('#lookFileSelection').textContent = '尚未选择 LUT';
    openModal($('#lookModal'));
    return loadLookPickerResults('');
  }
  if (event.target.closest('#toggleLookPreview') && state.currentVersionId) {
    state.lookPreviewEnabled = !state.lookPreviewEnabled;
    return loadReviewVersion(state.currentVersionId, reviewMedia()?.currentTime ?? null);
  }
  const versionFile = event.target.closest('[data-version-file]');
  if (versionFile) {
    delete $('#versionForm').dataset.versionRequest;
    $('#versionForm').elements.local_file.value = '';
    $('#versionForm').elements.file_id.value = versionFile.dataset.versionFile;
    $('#versionLibraryPicker').open = false;
    $('#versionFileSelection').hidden = false;
    $('#versionFileSelection').innerHTML = `<b>已选择</b><span>${esc(versionFile.dataset.versionName)}</span>`;
    $$('#versionPickerResults [data-version-file]').forEach(button => {
      button.setAttribute('aria-pressed', String(button === versionFile));
      button.classList.toggle('primary', button === versionFile);
      button.classList.toggle('secondary', button !== versionFile);
      button.textContent = button === versionFile ? '已选择' : '选择';
    });
    return;
  }
  const lookFile = event.target.closest('[data-look-file]');
  if (lookFile) {
    $('#lookForm').elements.lut_file_id.value = lookFile.dataset.lookFile;
    $('#lookFileSelection').innerHTML = `<b>已选择</b><span>${esc(lookFile.dataset.lookName)}</span>`;
    $$('#lookPickerResults [data-look-file]').forEach(button => {
      button.setAttribute('aria-pressed', String(button === lookFile));
      button.classList.toggle('primary', button === lookFile);
      button.classList.toggle('secondary', button !== lookFile);
      button.textContent = button === lookFile ? '已选择' : '选择';
    });
    return;
  }
  if (event.target.closest('#openEditingProxy') && state.currentVersionId) {
    editingProxyVersion = state.currentVersionId;
    $('#editingProxyStatus').textContent = '正在检查…';
    $('#generateEditingProxy').disabled = true;
    $('#downloadEditingProxy').hidden = $('#publishEditingProxy').hidden = $('#clearEditingProxy').hidden = true;
    openModal($('#editingProxyModal')); refreshEditingProxy(); return;
  }
  const publicModel = event.target.closest('[data-open-public-model]');
  if(publicModel){openPublicModel(publicModel);return;}
  const editingAction = event.target.closest('#generateEditingProxy, #downloadEditingProxy, #publishEditingProxy, #clearEditingProxy');
  if (editingAction && editingProxyVersion) {
    const id = editingProxyVersion, profile = $('#editingProxyProfile').value;
    const action = editingAction.id;
    editingAction.disabled = true;
    try {
      const suffix = action === 'downloadEditingProxy' ? '/download' : action === 'publishEditingProxy' ? '/sidecar' : '';
      const result = action === 'clearEditingProxy'
        ? await api(`/api/asset-versions/${id}/editing-proxy?profile=${profile}`,{method:'DELETE'})
        : await api(`/api/asset-versions/${id}/editing-proxy${suffix}`, {method:'POST',body:JSON.stringify({profile})});
      if (result.url) { const a=document.createElement('a');a.href=result.url;a.download='';a.click(); }
      else if (result.relative_path) toast('已写入原片旁：'+result.relative_path);
      else toast(action === 'clearEditingProxy' ? '已清理此规格缓存，原片旁的代理仍保留' : result.existing ? '剪辑代理任务已经在队列中' : '剪辑代理任务已加入队列');
      if (id === editingProxyVersion) refreshEditingProxy();
    } catch (error) { toast(error.message,true); }
    finally { editingAction.disabled = false; }
    return;
  }
  if (event.target.closest('#requestProxy') && state.currentVersionId) {
    const versionId = state.currentVersionId;
    const assetId = state.currentAsset?.id;
    try {
      const result = await api(`/api/asset-versions/${versionId}/proxy`, { method: 'POST' });
      toast(result.existing ? '代理任务已经在运行' : '代理生成任务已加入队列');
      if (assetId !== state.currentAsset?.id || versionId !== state.currentVersionId) return;
      const version = state.currentAsset.versions.find(item => item.id === versionId);
      if (version) {
        version.proxy_status = 'processing';
        updateReviewActions(version);
      }
      watchReviewProxy(assetId, versionId).catch(error => toast(error.message, true));
    } catch (error) { toast(error.message, true); }
    return;
  }
  const reviewTab = event.target.closest('[data-review-tab]');
  if (reviewTab) {
    $$('.review-tabs button').forEach(button => button.classList.toggle('active', button === reviewTab));
    $$('.review-tab').forEach(tab => tab.classList.toggle('active', tab.id === `review-tab-${reviewTab.dataset.reviewTab}`));
    return;
  }
  if (event.target.closest('#exportFilteredReview') && state.currentAsset) return openReviewExport(true);
  const jump = event.target.closest('[data-jump-review-comment]');
  const pin = event.target.closest('#reviewCanvas [data-focus-comment]');
  if (jump || pin) {
    jumpTeamComment(Number(jump?.dataset.jumpReviewComment || pin.dataset.focusComment), Boolean(pin));
    return;
  }
  const reply = event.target.closest('[data-reply-review]');
  if (reply) {
    setReviewReply(state.currentAsset.comments.find(item => item.id === Number(reply.dataset.replyReview)));
    $('#reviewCommentForm textarea').focus();
    return;
  }
  if (event.target.closest('#clearReviewReply')) {
    setReviewReply();
    return;
  }
  if (event.target.closest('#toggleAnchor')) {
    if (!state.placingReviewAnchor && !mediaFrame($('#reviewCanvas'))) return toast('此素材还没有可标记的画面', true);
    if (state.reviewReply) setReviewReply();
    setReviewDrawingMode(false);
    reviewMedia()?.pause();
    setReviewAnchorMode(!state.placingReviewAnchor);
    return;
  }
  if (event.target.closest('#clearReviewAnchor')) {
    state.reviewAnchor = null;
    $('#clearReviewAnchor').hidden = true;
    renderReviewPins();
    return;
  }
  if (state.placingReviewAnchor && event.target.closest('#reviewCanvas')) {
    const point = pointOnFrame($('#reviewCanvas'), event);
    if (!point) return;
    state.reviewAnchor = point;
    const form = $('#reviewCommentForm');
    captureAnnotationTime(form, reviewMedia());
    $('#clearReviewAnchor').hidden = false;
    setReviewAnchorMode(false);
    renderReviewPins();
    form.elements.body.focus();
    return;
  }
  const resolve = event.target.closest('[data-resolve-comment]');
  if (resolve) {
    try {
      await api(`/api/comments/${resolve.dataset.resolveComment}/resolve`, {
        method: 'PUT',
        body: JSON.stringify({ resolved: resolve.dataset.resolved !== '1' }),
      });
      state.currentAsset = await api(`/api/assets/${state.currentAsset.id}`);
      renderReviewComments();
      loadCurrentProjectReviewTasks();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const deleteComment = event.target.closest('[data-delete-comment]');
  if (deleteComment) {
    try {
      await api(`/api/comments/${deleteComment.dataset.deleteComment}`, { method: 'DELETE' });
      state.currentAsset = await api(`/api/assets/${state.currentAsset.id}`);
      renderReviewComments();
      loadCurrentProjectReviewTasks();
      toast('审阅意见已删除');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#playPause')) {
    const media = reviewMedia();
    if (media) media.paused ? media.play().catch(() => {}) : media.pause();
    return;
  }
  if (event.target.closest('#stepBack')) {
    stepReviewFrame(-1);
    return;
  }
  if (event.target.closest('#stepForward')) {
    stepReviewFrame(1);
    return;
  }
  if (event.target.closest('#toggleDraw')) {
    if (!$('#annotationLayer') || !mediaFrame($('#reviewCanvas'))) return toast('此素材还没有可标记的画面', true);
    reviewMedia()?.pause();
    if (state.reviewReply) setReviewReply();
    setReviewAnchorMode(false);
    setReviewDrawingMode(!state.drawingActive);
    return;
  }
  if (event.target.closest('#generateReviewBrief') && state.currentAsset) {
    const button = $('#generateReviewBrief');
    button.disabled = true;
    $('#aiReviewBrief').textContent = '正在结合版本描述和审阅意见生成摘要…';
    try {
      const data = await api(`/api/assets/${state.currentAsset.id}/review-brief`);
      $('#aiReviewBrief').textContent = data.brief;
    } catch (error) {
      $('#aiReviewBrief').textContent = error.message;
    } finally { button.disabled = false; }
    return;
  }
  if (event.target.closest('#projectShareButton')) return openShareCreator();
  const progressButton = event.target.closest('[data-delivery-watermark]');
  if (progressButton) {
    $('#watermarkTitle').textContent = progressButton.closest('.delivery-row').querySelector('b').textContent;
    openModal($('#watermarkModal'));
    return showWatermarkProgress($('#deliveryWatermarkProgress'), progressButton.dataset.deliveryWatermark);
  }
  const manageDelivery = event.target.closest('[data-delivery-settings]');
  if (manageDelivery) return openDeliverySettings(manageDelivery.dataset.deliverySettings);
  const toggleDelivery = event.target.closest('[data-toggle-delivery]');
  if (toggleDelivery) {
    const enabled = toggleDelivery.dataset.deliveryEnabled !== '1';
    if (!enabled && !await openDialog({
      title: '关闭客户链接',
      body: $('.delivery-actions [data-edit-share-cloud]', toggleDelivery.closest('.delivery-row'))?.dataset.cloudQuality
        ? '客户将无法继续访问分享。已签发的云端播放地址最多还可使用 5 分钟。没有其他链接使用的缓存将按闲置策略处理。'
        : '客户将无法继续访问这个链接。',
      confirmText: '关闭链接',
    })) return;
    toggleDelivery.disabled = true;
    try {
      await api(`/api/shares/${toggleDelivery.dataset.toggleDelivery}/enabled?enabled=${enabled}`, {method: 'PUT'});
      toast(enabled ? '链接已启用' : '链接已关闭');
      await loadDeliveries();
    } catch (error) {
      toast(error.message, true);
      if (error.status === 409) await loadDeliveries();
    } finally { toggleDelivery.disabled = false; }
    return;
  }
  const editCloud = event.target.closest('[data-edit-share-cloud]');
  if (editCloud) {
    const form = $('#shareCloudForm');
    cloudEditorSession++;
    form.dataset.share = editCloud.dataset.editShareCloud;
    form.elements.quality.querySelector('[value="720p"]').disabled = editCloud.dataset.watermarkResolution === '480p';
    form.elements.quality.value = editCloud.dataset.cloudQuality || '';
    $('button.primary', form).disabled = false;
    updateCloudSettingsHint();
    cloudRows.unobserve(editCloud);
    stopDeliveryProgress(editCloud);
    const panel = $('#deliveryCloudProgress');
    panel.hidden = !form.elements.quality.value;
    if (!panel.hidden) observeCloudProgress(form.dataset.share, panel);
    return openModal($('#shareCloudModal'));
  }
  if (event.target.closest('#manageReviewVersions') && state.currentAsset) {
    reviewMedia()?.pause();
    renderVersionManager();
    return openModal($('#versionManagerModal'));
  }
  if (event.target.closest('#shareReviewVersion') && state.currentAsset) {
    reviewMedia()?.pause();
    return openShareCreator(state.currentAsset.id);
  }
  if (event.target.closest('#shareProjectSelection')) return openShareCreator('', 'selection');
  if (event.target.closest('#exportReviewFormats')) return openReviewExport();
  if (event.target.closest('#projectCaptureButton')) {
    $('#captureKeyOutput').hidden = true;
    $('#captureKeyOutput input').value = '';
    try {
      await loadProjectCaptureKeys();
      openModal($('#projectCaptureModal'));
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#createProjectCaptureKey')) {
    const button = event.target.closest('#createProjectCaptureKey');
    button.disabled = true;
    try {
      const result = await api(`/api/projects/${state.currentProjectId}/capture-keys`, {method: 'POST', body: JSON.stringify({})});
      $('#captureKeyOutput input').value = result.token;
      $('#captureKeyOutput').hidden = false;
      $('#captureKeyOutput input').select();
      await loadProjectCaptureKeys();
    } catch (error) { toast(error.message, true); }
    finally { button.disabled = false; }
    return;
  }
  const captureKey = event.target.closest('[data-revoke-capture-key]');
  if (captureKey) {
    try {
      await api(`/api/projects/${state.currentProjectId}/capture-keys/${captureKey.dataset.revokeCaptureKey}`, {method: 'DELETE'});
      $('#captureKeyOutput').hidden = true;
      $('#captureKeyOutput input').value = '';
      await loadProjectCaptureKeys();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#refreshReviewTasks')) return loadCurrentProjectReviewTasks();
  if (event.target.closest('#refreshAllReviews')) return loadAllReviewTasks();
  const delivery = event.target.closest('[data-open-project-delivery]');
  if (delivery) {
    await openProject(delivery.dataset.openProjectDelivery);
    // A fresh link must not silently broaden a partial delivery to the whole project.
    return openShareCreator('', 'asset');
  }
  if (event.target.closest('#notificationButton')) {
    // Never reopen a cached list while a later refresh or account switch is pending.
    $('#notificationList').replaceChildren();
    const userId = state.user?.id;
    await loadNotifications();
    if (!userId || state.user?.id !== userId) return;
    return openModal($('#notificationModal'));
  }
  if (event.target.closest('#readAllNotifications')) {
    try {
      await api('/api/notifications/read', { method: 'POST' });
      await loadNotifications();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const notification = event.target.closest('[data-notification]');
  if (notification) {
    try {
      await api(`/api/notifications/read?notification_id=${notification.dataset.notification}`, { method: 'POST' });
      if (notification.dataset.notificationTarget === 'asset') {
        closeModal($('#notificationModal'));
        openAssetReview(notification.dataset.notificationTargetId, null, {
          comment: Number(notification.dataset.notificationComment) || null,
        });
      } else if (notification.dataset.notificationTarget === 'task') {
        closeModal($('#notificationModal'));
        showView('tasks');
      }
      await loadNotifications();
    } catch (error) { toast(error.message, true); }
    return;
  }
  const copyNote = event.target.closest('[data-copy-note]');
  if (copyNote) return copyCustomerReviewNote(copyNote);
  const copyLink = event.target.closest('#copyShareLink, #copyVerifiedLink');
  if (copyLink) {
    const input = $('input', copyLink.closest('.share-created'));
    try {
      await navigator.clipboard.writeText(input.value);
      toast('分享链接已复制');
    } catch {
      input.select();
      if (!document.execCommand('copy')) toast('链接已选中，请手动复制');
      else toast('分享链接已复制');
    }
    return;
  }
  if (event.target.closest('[data-guest-compare]')) {
    return compareGuestVersions(event.target.closest('[data-public-asset]')).catch(err=>toast(err.message,true));
  }
  const publicVersion = event.target.closest('[data-public-version]');
  if (publicVersion && state.publicShareData) {
    const assetData = state.publicShareData.assets.find(item => Number(item.id) === Number(publicVersion.dataset.publicAssetId));
    const version = assetData?.versions.find(item => Number(item.id) === Number(publicVersion.dataset.publicVersion));
    const card = publicVersion.closest('.public-asset');
    if (version && card && state.publicVersionIds[assetData.id] !== Number(version.id)) {
      updatePublicVersion(card, assetData, version, state.publicShareData.share);
    }
  }
  if (event.target.closest('[data-refresh-watermark]')) {
    return refreshPublicWatermark(event.target.closest('[data-refresh-watermark]'));
  }
});

document.addEventListener('click', async event => {
  const spaceButton = event.target.closest('[data-space]');
  if (spaceButton) {
    showView('knowledge');
    await openKnowledgeSpace(spaceButton.dataset.space);
    return;
  }
  const artifactButton = event.target.closest('[data-artifact]');
  if (artifactButton) {
    showView('artifacts');
    await openArtifact(artifactButton.dataset.artifact);
    return;
  }
  const spaceAsk = event.target.closest('[data-space-ask]');
  if (spaceAsk) {
    $('#askSpaceScope').value = spaceAsk.dataset.spaceAsk;
    $('#askProjectScope').value = '';
    showView('ask');
    return;
  }
  const spaceDelete = event.target.closest('[data-space-delete]');
  if (spaceDelete) {
    const confirmed = await confirmDialog({
      title: '删除这个知识空间？',
      body: '原始文件不会删除，但空间范围和关联会被移除。',
      danger: true,
      confirmText: '删除空间',
    });
    if (!confirmed) return;
    try {
      await api(`/api/knowledge-spaces/${spaceDelete.dataset.spaceDelete}`, { method: 'DELETE' });
      state.currentKnowledgeSpaceId = null;
      await Promise.all([loadKnowledgeSpaces(), loadProductivityDashboard()]);
      toast('知识空间已删除');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#spaceFindFiles')) {
    await findPickerFiles($('#spaceFileQuery').value, $('#spaceFilePicker'));
    return;
  }
  if (event.target.closest('#spaceAddFiles')) {
    const fileIds = selectedPickerFiles($('#spaceFilePicker'));
    if (!fileIds.length) return toast('请选择要加入的资料', true);
    try {
      await api(`/api/knowledge-spaces/${state.currentKnowledgeSpaceId}/files`, {
        method: 'POST', body: JSON.stringify({ file_ids: fileIds }),
      });
      await Promise.all([openKnowledgeSpace(state.currentKnowledgeSpaceId), loadKnowledgeSpaces(false)]);
      toast(`已加入 ${fileIds.length} 份资料`);
    } catch (error) { toast(error.message, true); }
    return;
  }
  const spaceRemove = event.target.closest('[data-space-file-remove]');
  if (spaceRemove) {
    try {
      await api(`/api/knowledge-spaces/${state.currentKnowledgeSpaceId}/files/${spaceRemove.dataset.spaceFileRemove}`, { method: 'DELETE' });
      await Promise.all([openKnowledgeSpace(state.currentKnowledgeSpaceId), loadKnowledgeSpaces(false)]);
      toast('资料已移出知识空间');
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest('#agentFindFiles')) {
    await findPickerFiles($('#agentPlanForm').elements.query.value, $('#agentFilePicker'));
    return;
  }
  if (event.target.closest('#artifactFindFiles')) {
    const form = $('#artifactForm');
    await findPickerFiles(
      form.elements.query.value,
      $('#artifactFilePicker'),
      form.elements.space_id.value ? Number(form.elements.space_id.value) : null,
      12,
    );
    return;
  }
  if (event.target.closest('#refreshAgentRuns')) return loadAgentRuns();
  if (event.target.closest('#refreshAutomations')) return loadAutomations();
  if (event.target.closest('#refreshArtifacts')) return loadArtifacts();
  const agentRun = event.target.closest('[data-agent-run]');
  if (agentRun) return openAgentRun(agentRun.dataset.agentRun);
  const executeAgent = event.target.closest('[data-agent-execute]');
  if (executeAgent) {
    const required = executeAgent.dataset.confirmation;
    const value = await promptDialog({
      eyebrow: '高影响操作确认',
      title: '确认执行 AI 任务',
      body: '系统将按照上方计划执行白名单动作，并记录审计日志。',
      label: `请输入：${required}`,
      value: '',
      confirmText: '确认执行',
    });
    if (value === null) return;
    try {
      await api(`/api/agent-runs/${executeAgent.dataset.agentExecute}/execute`, {
        method: 'POST', body: JSON.stringify({ confirmation: value }),
      });
      $('#agentPlanPreview').innerHTML = '';
      await Promise.all([loadAgentRuns(), loadTasks(true)]);
      toast('AI 任务已进入执行队列');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const undoAgent = event.target.closest('[data-agent-undo]');
  if (undoAgent) {
    const confirmed = await confirmDialog({
      title: '撤销这次 AI 任务？', body: '仅撤销仍满足安全校验的变更。已被人工修改的成果文件不会被删除。',
      danger: true, confirmText: '执行撤销',
    });
    if (!confirmed) return;
    try {
      await api(`/api/agent-runs/${undoAgent.dataset.agentUndo}/undo`, { method: 'POST' });
      await Promise.all([openAgentRun(undoAgent.dataset.agentUndo), loadAgentRuns()]);
      toast('可撤销变更已恢复');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const automationToggle = event.target.closest('[data-automation-toggle]');
  if (automationToggle) {
    try {
      await api(`/api/automations/${automationToggle.dataset.automationToggle}/enabled`, {
        method: 'PUT', body: JSON.stringify({ enabled: automationToggle.dataset.enabled === '1' }),
      });
      await Promise.all([loadAutomations(), loadProductivityDashboard()]);
    } catch (error) { toast(error.message, true); }
    return;
  }
  const automationRun = event.target.closest('[data-automation-run]');
  if (automationRun) {
    const workflow = state.automations.find(item => Number(item.id) === Number(automationRun.dataset.automationRun));
    let fileIds = [];
    if (!workflow?.space_id && !workflow?.project_id) {
      const query = await promptDialog({
        title: '选择本次运行资料', label: '输入资料搜索词', value: '', confirmText: '查找并运行',
      });
      if (!query?.trim()) return;
      try {
        const result = await api(`/api/search?q=${encodeURIComponent(query.trim())}&limit=30&precise=false`);
        fileIds = (result.results || []).map(item => Number(item.id));
      } catch (error) { return toast(error.message, true); }
      if (!fileIds.length) return toast('没有找到可用于本次运行的资料', true);
    }
    const confirmed = await confirmDialog({
      title: '立即运行自动化？',
      body: fileIds.length ? `本次将处理 ${fileIds.length} 份资料。` : '本次将使用工作流设定的默认范围。',
      confirmText: '开始运行',
    });
    if (!confirmed) return;
    try {
      await api(`/api/automations/${automationRun.dataset.automationRun}/run`, {
        method: 'POST', body: JSON.stringify({ file_ids: fileIds }),
      });
      await loadTasks(true);
      toast('自动化已进入执行队列');
    } catch (error) { toast(error.message, true); }
    return;
  }
  const automationDelete = event.target.closest('[data-automation-delete]');
  if (automationDelete) {
    const confirmed = await confirmDialog({ title: '删除自动化？', body: '历史运行记录也会一并删除。', danger: true, confirmText: '删除' });
    if (!confirmed) return;
    try {
      await api(`/api/automations/${automationDelete.dataset.automationDelete}`, { method: 'DELETE' });
      await Promise.all([loadAutomations(), loadProductivityDashboard()]);
    } catch (error) { toast(error.message, true); }
    return;
  }
  const artifactDownload = event.target.closest('[data-artifact-download]');
  if (artifactDownload) {
    return downloadAuthenticated(
      `/api/artifacts/${artifactDownload.dataset.artifactDownload}/versions/${artifactDownload.dataset.version}/download?format=${artifactDownload.dataset.format||'md'}`,
      artifactDownload.dataset.name,
    );
  }
  const artifactDelete = event.target.closest('[data-artifact-delete]');
  if (artifactDelete) {
    const confirmed = await confirmDialog({ title: '删除这项工作成果？', body: '所有生成版本将一并删除，原始资料不会变化。', danger: true, confirmText: '删除成果' });
    if (!confirmed) return;
    try {
      await api(`/api/artifacts/${artifactDelete.dataset.artifactDelete}`, { method: 'DELETE' });
      state.currentArtifactId = null;
      $('#artifactDetail').hidden = true;
      await Promise.all([loadArtifacts(), loadProductivityDashboard()]);
    } catch (error) { toast(error.message, true); }
  }
});

function drawingContext(layer) {
  const stage = layer.parentElement;
  const internal = layer.id === 'annotationLayer';
  if (internal) return {stage, internal, drafts: state.annotationStrokes};
  const form = $('[data-public-comment-form]', stage.closest('[data-public-asset]'));
  return {stage, internal, form, drafts: form ? (form.draftDrawing ||= []) : []};
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-ink], #clearDrawing');
  if (!button || button.disabled) return;
  const card = button.closest('[data-public-asset]');
  const layer = card ? $('[data-public-drawing]', card) : $('#annotationLayer');
  if (!layer) return;
  const {stage, form, drafts} = drawingContext(layer);
  if (stage.activeStroke) return;
  const redo = undoneStrokes.get(drafts) || [];
  switch (button.dataset.ink) {
    case 'undo':
      if (drafts.length) redo.push(drafts.pop());
      break;
    case 'redo':
      if (redo.length) drafts.push(redo.pop());
      break;
    default:
      while (drafts.length) redo.push(drafts.pop());
  }
  undoneStrokes.set(drafts, redo);
  syncDrawingTools(form);
  refreshDrawingContext(layer);
});

function refreshDrawingContext(layer) {
  if (layer.id === 'annotationLayer') renderAnnotations();
  else renderPublicPins(layer.closest('[data-public-asset]'));
}

document.addEventListener('pointerdown', event => {
  const layer = event.target.closest?.('#annotationLayer, [data-public-drawing]');
  if (!layer?.classList.contains('drawing') || event.button !== 0 || !event.isPrimary) return;
  const {stage, drafts, form} = drawingContext(layer);
  const point = pointOnFrame(stage, event);
  if (!point) return;
  if (drafts.length >= 200) return toast('一次最多添加 200 笔，请先发布意见', true);
  $('video', stage)?.pause();
  const color = $('.review-ink input', form || $('.review-transport')).value;
  stage.activeStroke = {color, space:'media', points:[point], pointerId:event.pointerId};
  layer.setPointerCapture(event.pointerId);
  event.preventDefault();
});

document.addEventListener('pointermove', event => {
  const layer = event.target.closest?.('#annotationLayer, [data-public-drawing]');
  if (!layer) return;
  const {stage} = drawingContext(layer);
  const stroke = stage.activeStroke;
  if (!stroke || stroke.pointerId !== event.pointerId || stroke.points.length >= 500) return;
  const point = pointOnFrame(stage, event);
  if (point) stroke.points.push(point);
  refreshDrawingContext(layer);
});

for (const name of ['pointerup','pointercancel']) document.addEventListener(name, event => {
  const layer = event.target.closest?.('#annotationLayer, [data-public-drawing]');
  if (!layer) return;
  const {stage, internal, drafts} = drawingContext(layer);
  const stroke = stage.activeStroke;
  if (!stroke || stroke.pointerId !== event.pointerId) return;
  delete stroke.pointerId;
  if (name === 'pointerup' && stroke.points.length > 1) {
    drafts.push(stroke);
    undoneStrokes.delete(drafts);
    syncDrawingTools(internal ? null : $('[data-public-comment-form]', stage.closest('[data-public-asset]')));
    const form = internal ? $('#reviewCommentForm') : $('[data-public-comment-form]', stage.closest('[data-public-asset]'));
    captureAnnotationTime(form, $('video', stage));
  }
  stage.activeStroke = null;
  refreshDrawingContext(layer);
});

document.addEventListener('change', event => {
  if (event.target.matches('[data-select-person]')) updatePeopleSelection();
  if (event.target.matches('[data-select-event]')) updateEventSelection();
  if (event.target.matches('[data-duplicate-file]')) updateDuplicateSelection();
});

$('#timelineMore').addEventListener('click', () => loadTimeline(false));
$('#searchMore').addEventListener('click', () => state.visualQuery ? refreshVisualSearch(true) : runSearch(state.searchQuery, true));
$('#libraryMore').addEventListener('click', () => loadLibraryFiles(false));
$('#peopleMore').addEventListener('click', () => loadPeople(false));
$('#eventsMore').addEventListener('click', () => loadEvents(false));
['#timelineYear', '#timelineMonth', '#timelineKind'].forEach(selector => $(selector).addEventListener('change', () => loadTimeline(true)));
['#libraryKind', '#libraryStatus', '#librarySource', '#libraryTag', '#librarySort', '#libraryFavorite'].forEach(selector => {
  $(selector).addEventListener('change', () => loadLibraryFiles(true));
});
['#searchLibrary', '#searchDateFrom', '#searchDateTo', '#searchPerson', '#searchPlace', '#searchEvent', '#searchTag', '#searchFavorite'].forEach(selector => {
  $(selector).addEventListener('change', refreshSearchFilters);
});
$('#conversationSelect').addEventListener('change', event => openConversation(event.currentTarget.value));
$('#precisionSearch').addEventListener('change', event => {
  state.preciseSearch = event.currentTarget.checked;
  if (state.visualQuery) return;
  const query = $('#mainSearchInput').value.trim();
  if (query) runSearch(query);
});

$$('[data-search-form]').forEach(form => form.addEventListener('submit', event => {
  event.preventDefault();
  const query = new FormData(form).get('q');
  if (state.visualQuery && form.contains($('#mainSearchInput')) && query === state.visualQuery.label) {
    return refreshVisualSearch();
  }
  if (!form.contains($('#mainSearchInput'))) {
    state.sceneSearch = false;
    clearCriteria();
  }
  runSearch(query);
}));

$('#askForm').addEventListener('submit', event => {
  event.preventDefault();
  const input = event.currentTarget.elements.question;
  const question = input.value.trim();
  if (question) {
    input.value = '';
    ask(question);
  }
});

$('#knowledgeSpaceForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  try {
    const space = await api('/api/knowledge-spaces', {
      method: 'POST',
      body: JSON.stringify({
        name: values.name,
        description: values.description,
        project_id: values.project_id ? Number(values.project_id) : null,
      }),
    });
    form.reset();
    state.currentKnowledgeSpaceId = Number(space.id);
    await Promise.all([loadKnowledgeSpaces(false), loadProductivityDashboard()]);
    toast('知识空间已创建');
  } catch (error) { toast(error.message, true); }
});

$('#agentActionType').addEventListener('change', event => {
  $$('[data-agent-field]').forEach(field => { field.hidden = field.dataset.agentField !== event.currentTarget.value; });
});

$('#automationActionType').addEventListener('change', event => {
  $$('[data-automation-field]').forEach(field => { field.hidden = field.dataset.automationField !== event.currentTarget.value; });
});

$('#automationTrigger').addEventListener('change', event => {
  $('#automationSchedule').hidden = event.currentTarget.value !== 'schedule';
});

$('#askSpaceScope').addEventListener('change', event => {
  if (event.currentTarget.value) $('#askProjectScope').value = '';
});

$('#askProjectScope').addEventListener('change', event => {
  if (event.currentTarget.value) $('#askSpaceScope').value = '';
});

$('#artifactSpace').addEventListener('change', () => {
  $('#artifactFilePicker').innerHTML = '<span>工作范围已变化，请重新查找资料</span>';
});

$('#agentPlanForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fileIds = selectedPickerFiles($('#agentFilePicker'));
  if (!fileIds.length) return toast('请至少选择一份目标资料', true);
  try {
    const run = await api('/api/agent-runs', {
      method: 'POST',
      body: JSON.stringify({
        prompt: form.elements.prompt.value.trim(),
        file_ids: fileIds,
        actions: [actionFromForm(form)],
      }),
    });
    renderAgentPlan(run);
    await loadAgentRuns();
    toast('执行计划已生成，请核对后确认');
  } catch (error) { toast(error.message, true); }
});

$('#automationForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const conditionKind = form.elements.condition_kind.value;
  const triggerType = form.elements.trigger_type.value;
  const trigger = triggerType === 'schedule'
    ? { hour: Number(form.elements.hour.value), minute: Number(form.elements.minute.value) }
    : {};
  try {
    await api('/api/automations', {
      method: 'POST',
      body: JSON.stringify({
        name: form.elements.name.value.trim(),
        description: '',
        trigger_type: triggerType,
        trigger,
        conditions: conditionKind ? [{ field: 'kind', value: conditionKind }] : [],
        actions: [actionFromForm(form)],
        enabled: form.elements.enabled.checked,
        space_id: form.elements.workflow_space_id.value ? Number(form.elements.workflow_space_id.value) : null,
      }),
    });
    form.reset();
    $('#automationSchedule').hidden = true;
    $('#automationActionType').dispatchEvent(new Event('change'));
    await Promise.all([loadAutomations(), loadProductivityDashboard()]);
    toast('自动化工作流已保存');
  } catch (error) { toast(error.message, true); }
});

$('#artifactForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fileIds = selectedPickerFiles($('#artifactFilePicker'));
  if (!fileIds.length) return toast('请至少选择一份用于生成的资料', true);
  try {
    const result = await api('/api/artifacts', {
      method: 'POST',
      body: JSON.stringify({
        title: form.elements.title.value.trim(),
        artifact_type: form.elements.artifact_type.value,
        prompt: form.elements.prompt.value.trim(),
        file_ids: fileIds,
        space_id: form.elements.space_id.value ? Number(form.elements.space_id.value) : null,
      }),
    });
    state.currentArtifactId = Number(result.artifact.id);
    await Promise.all([loadArtifacts(), loadTasks(true)]);
    toast('成果生成任务已提交');
  } catch (error) { toast(error.message, true); }
});

const hourOptions = Array.from({ length: 24 }, (_, hour) => `<option value="${hour}">${String(hour).padStart(2, '0')}:00</option>`).join('');
$('#indexPolicyForm').elements.start_hour.innerHTML = hourOptions;
$('#indexPolicyForm').elements.end_hour.innerHTML = hourOptions;

$('#indexBatchForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  const payload = {
    limit: Number(values.limit),
    library_id: values.library_id ? Number(values.library_id) : null,
    kind: values.kind,
    order: values.order,
  };
  const button = $('button', form);
  button.disabled = true;
  try {
    const result = await api('/api/index', { method: 'POST', body: JSON.stringify(payload) });
    toast(result.existing ? '已有索引任务在运行' : payload.limit >= 100000 ? '已加入全部未索引文件的索引任务' : `已加入 ${fmtCount(payload.limit)} 个文件的索引批次`);
    await Promise.all([loadTasks(), loadIndexStatus()]);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
});

$('#indexPolicyForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const saved = state.indexStatus?.policy || {};
  const payload = {
    ...saved,
    enabled: form.elements.enabled.checked,
    start_hour: Number(form.elements.start_hour.value),
    end_hour: Number(form.elements.end_hour.value),
    batch_size: Number(form.elements.batch_size.value),
  };
  const button = $('button', form);
  button.disabled = true;
  try {
    await api('/api/index/policy', { method: 'PUT', body: JSON.stringify(payload) });
    toast(payload.enabled ? '夜间自动索引已启用' : '已切换为手动索引');
    await loadIndexStatus(true);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
});

$('#tokenForm').addEventListener('submit', event => {
  event.preventDefault();
  state.token = new FormData(event.currentTarget).get('token').trim();
  localStorage.setItem('nasAiToken', state.token);
  if (state.authReady) return reloadWorkspace();
  closeModal($('#tokenModal'));
  toast('令牌已保存');
  boot();
});

$('#bootstrapForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  if (data.password !== data.password_confirm) {
    toast('两次输入的密码不一致', true);
    form.elements.password_confirm.focus();
    return;
  }
  data.display_name = data.username.trim();
  delete data.password_confirm;
  try {
    const response = await api('/api/auth/bootstrap', {
      method: 'POST',
      headers: { 'X-Session-Cookie': '1' },
      body: JSON.stringify(data),
    });
    if (!response.cookie_session || !response.user) throw new Error('登录会话创建失败');
    state.bootstrapRequired = false;
    state.token = '';
    state.user = response.user;
    state.authReady = true;
    localStorage.removeItem('nasAiToken');
    form.reset();
    closeModal($('#tokenModal'));
    sourceSetup.firstRun();
    announceSessionChange();
    boot();
  } catch (error) { toast(error.message, true); }
});

$('#loginForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  try {
    const response = await api('/api/auth/login', {
      method: 'POST',
      headers: { 'X-Session-Cookie': '1' },
      body: JSON.stringify(data),
    });
    if (!response.cookie_session || !response.user) throw new Error('登录会话创建失败');
    localStorage.removeItem('nasAiToken');
    announceSessionChange();
    if (state.authReady) return reloadWorkspace();
    state.token = '';
    state.user = response.user;
    state.authReady = true;
    form.reset();
    closeModal($('#tokenModal'));
    toast(`欢迎，${response.user.display_name}`);
    await boot();
    // 从“安全设置”齿轮进入的登录：登录完成后回到账号与安全面板
    if (state.reopenAuthAfterLogin) {
      state.reopenAuthAfterLogin = false;
      $('#tokenForm [name=token]').value = '';
      $('#authTitle').textContent = '账号与安全';
      openModal($('#tokenModal'));
    }
  } catch (error) { toast(error.message, true); }
});

$('#logoutButton').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await api('/api/auth/logout', {method:'POST'});
  } catch (error) {
    if (!leavingWorkspace) toast('退出失败，请检查网络后重试', true);
    return;
  } finally {
    button.disabled = false;
  }
  localStorage.removeItem('nasAiToken');
  announceSessionChange();
  reloadWorkspace(true);
});

$('#uploadForm [name=files]').addEventListener('change', event => {
  const files = [...event.target.files];
  $('#uploadSelection').textContent = files.length ? `${files.length} 个文件 · ${fmtBytes(files.reduce((sum, file) => sum + file.size, 0))}` : '可一次选择多个文件';
});

$('#uploadForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const files = [...form.elements.files.files];
  if (!files.length) return;
  const progressBox = $('#uploadProgress');
  const progressBar = $('#uploadProgress .progress span');
  const progressText = $('#uploadProgress b');
  const button = $('button', form);
  progressBox.hidden = false;
  button.disabled = true;
  try {
    for (let index = 0; index < files.length; index += 1) {
      await uploadOne(files[index], value => {
        const percent = Math.round((index + value) / files.length * 100);
        progressBar.style.width = `${percent}%`;
        progressText.textContent = `${percent}%`;
      });
    }
    progressBar.style.width = '100%';
    progressText.textContent = '100%';
    toast(`已上传 ${files.length} 个文件，正在本地索引`);
    closeModal($('#uploadModal'));
    form.reset();
    $('#uploadSelection').textContent = '可一次选择多个文件';
    showView('tasks');
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    setTimeout(() => { progressBox.hidden = true; progressBar.style.width = '0'; }, 500);
  }
});

$('#userForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const formData = new FormData(form);
  const id = formData.get('id');
  const editingUser = state.users.find(user => Number(user.id) === Number(id));
  const data = {
    username: formData.get('username'),
    display_name: formData.get('display_name'),
    password: formData.get('password'),
    role: form.elements.role.value,
    enabled: form.elements.enabled.checked,
    library_ids: editingUser?.role === 'owner'
      ? editingUser.library_ids
      : $$('[name=library_ids]:checked', form).map(element => Number(element.value)),
  };
  if (id) delete data.username;
  try {
    await api(id ? `/api/users/${id}` : '/api/users', { method: id ? 'PUT' : 'POST', body: JSON.stringify(data) });
    closeModal($('#userModal'));
    toast(id ? '用户权限已更新' : '用户已创建');
    loadUsers();
  } catch (error) { toast(error.message, true); }
});

$('#projectForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = $('button.primary', form);
  if (button.disabled) return;
  const errorBox = $('#projectCreateError');
  const session = projectCreateSession;
  const firstFile = projectSource.file;
  errorBox.hidden = true;
  const fields = form.elements;
  const values = {name: fields.name.value.trim(), description: fields.description.value, color: fields.color.value};
  if (!values.name) {
    errorBox.textContent = '请填写项目名称';
    errorBox.hidden = false;
    return fields.name.focus();
  }
  if (isAdmin()) {
    if (!$('#projectNasPicker').hidden) return toast('请先使用当前目录或取消选择', true);
    values.all_members = fields.all_members.checked;
    values.exclude_ai = fields.exclude_ai.checked;
    if (values.all_members && !await openDialog({
      title:'让所有成员查看项目？', body:'当前 NAS AI Space 的全部登录账号都可查看项目已收录的素材。', confirmText:'允许查看',
    })) return;
    if (!await confirmProxyExport(fields) || session !== projectCreateSession) return;
    const policy = ingestOptions(fields);
    if (policy.auto_sync || policy.playback || policy.editing) values.ingest = policy;
    if (projectSource.scanned && !policy.auto_sync) {
      if (!projectSource.preview?.total || projectSource.error) return;
      values.import_once = {library_id:projectSource.source.id, directory:projectSource.path,
        revision:projectSource.preview.revision};
    } else if (fields.directory.value) values.directory = fields.directory.value;
  }
  if (creatingProject) return;
  creatingProject = true;
  form.inert = true;
  renderProjectSource();
  try {
    const project = await api('/api/projects', { method: 'POST', body: JSON.stringify(values) });
    if (values.directory) loadLibraries();
    if (session !== projectCreateSession) return loadProjects(true);
    closeModal($('#projectModal'));
    form.reset();
    toast(values.import_once ? `已创建项目，导入 ${fmtCount(project.asset_count)} 项素材` :
      values.ingest?.auto_sync ? '项目已创建，即将自动同步' : values.directory ? '项目已创建，点「同步目录」导入素材' : '项目已创建');
    await loadProjects();
    await openProject(project.id);
    if (firstFile && project.id === state.currentProjectId && $('#view-project').classList.contains('active')) {
      await openAssetPicker(firstFile);
    }
  } catch (error) {
    if (session !== projectCreateSession) return;
    if (values.import_once && [400, 403, 404, 409].includes(error.status)) {
      projectSource.error = error.message;
      $('#projectSourceScope').scrollIntoView({block:'nearest'});
    } else {
      errorBox.hidden = false;
      errorBox.textContent = error.message;
    }
  } finally {
    form.inert = false;
    creatingProject = false;
    if (session === projectCreateSession) renderProjectSource();
    else button.disabled = false;
  }
});

let projectInfoEditor = null;
$('#editProjectInfo').addEventListener('click', () => {
  if (!['owner','manager'].includes(state.projectDetails?.access_role)) return;
  const {name, description, color, status} = state.currentProject;
  const expected = {name, description, color, status};
  projectInfoEditor = {projectId:state.currentProjectId, expected};
  const fields = $('#projectInfoForm').elements;
  for (const [key,value] of Object.entries(expected)) fields[key].value = value;
  $('#projectInfoForm .primary').disabled = false;
  openModal($('#projectInfoModal'));
  fields.name.focus();
});
$('#projectInfoForm').addEventListener('submit', async event => {
  event.preventDefault();
  const editor = projectInfoEditor;
  const button = $('#projectInfoForm .primary');
  if (button.disabled || !editor || editor.projectId !== state.currentProjectId) return;
  const values = Object.fromEntries(new FormData(event.currentTarget));
  if (!values.name.trim()) return toast('请填写项目名称', true);
  button.disabled = true;
  try {
    await api(`/api/projects/${editor.projectId}`, {
      method:'PUT', body:JSON.stringify({...values, expected:editor.expected}),
    });
    if (editor.projectId !== state.currentProjectId) return;
    if (editor === projectInfoEditor) closeModal($('#projectInfoModal'));
    toast('项目信息已更新');
    await Promise.all([loadProjectWorkspace(editor.projectId), loadProjects(true)]);
  } catch (error) { toast(error.message, true); }
  finally { if (editor === projectInfoEditor) button.disabled = false; }
});

let folderEditor = null;

function revealProjectFolder(id) {
  $('#projectFolderQuery').value = '';
  const parents = new Map(state.projectDetails.folders.map(item => [item.id, item.parent_id]));
  while (parents.has(id)) {
    collapsedProjectFolders.delete(id);
    const next = parents.get(id);
    parents.delete(id);
    id = next;
  }
}

function openFolderEditor(id = null) {
  if (!canEditProjectAssets()) return;
  const folders = state.projectDetails.folders;
  const folder = folders.find(item => item.id === id);
  if (id && !folder) return;
  folderEditor = {projectId:state.currentProjectId, folder};
  const form = $('#folderForm');
  const excluded = new Set(folder ? [id] : []);
  // The tree is ordered parent first, so descendants can be skipped in one pass.
  const targets = folders.filter(item => {
    if (excluded.has(item.parent_id)) excluded.add(item.id);
    return !excluded.has(item.id);
  });
  $('#folderModalTitle').textContent = folder ? '整理文件夹' : '新建文件夹';
  $('#projectFolderError').hidden = true;
  form.elements.name.value = folder?.name || '';
  fillFolderSelect('#folderForm [name=parent_id]', targets, folder ? folder.parent_id : state.projectFolderId);
  $('#folderForm .primary').textContent = folder ? '保存' : '创建';
  $('#folderForm .primary').disabled = false;
  const occupied = !!folder && (excluded.size > 1 || folder.asset_count > 0);
  $('#deleteProjectFolder').hidden = !folder;
  $('#deleteProjectFolder').disabled = occupied;
  $('#projectFolderNote').textContent = '仅调整项目内的目录，不改动 NAS 原文件。' +
    (occupied ? '请先移出素材和子目录再删除。' : '');
  openModal($('#folderModal'));
  form.elements.name.select();
}

async function saveProjectFolder(remove = false) {
  const editor = folderEditor;
  if (!editor || editor.saving || editor.projectId !== state.currentProjectId || !canEditProjectAssets()) return;
  const {projectId, folder} = editor;
  const form = $('#folderForm');
  if (remove) {
    if (!folder || !await confirmDialog({title:'删除空文件夹？', body:folder.path,
      confirmText:'删除', danger:true}) || editor !== folderEditor || projectId !== state.currentProjectId) return;
  } else if (!form.elements.name.value.trim()) {
    form.elements.name.focus();
    return toast('请填写文件夹名称', true);
  }
  const payload = folder ? {expected_name:folder.name, expected_parent_id:folder.parent_id} : {};
  if (!remove) {
    payload.name = form.elements.name.value.trim();
    payload.parent_id = Number(form.elements.parent_id.value) || null;
  }
  const locked = $('#deleteProjectFolder').disabled;
  $('#projectFolderError').hidden = true;
  editor.saving = $('#deleteProjectFolder').disabled = $('#folderForm .primary').disabled = true;
  try {
    await api(`/api/projects/${projectId}/folders${folder ? '/' + folder.id : ''}`, {
      method: remove ? 'DELETE' : folder ? 'PATCH' : 'POST', body:JSON.stringify(payload),
    });
    if (projectId !== state.currentProjectId) return;
    if (folderEditor === editor) closeModal($('#folderModal'));
    if (!remove) revealProjectFolder(payload.parent_id);
    if (remove && state.projectFolderId === folder.id) {
      state.projectFolderId = folder.parent_id;
      state.projectAssetPage = 0;
      clearProjectAssetSelection();
    }
    toast(remove ? '空文件夹已删除' : folder ? '文件夹已更新' : '项目文件夹已创建');
    await loadProjectWorkspace(projectId);
  } catch (error) {
    if (editor === folderEditor && $('#folderModal').classList.contains('open')) {
      $('#projectFolderError').textContent = error.message;
      $('#projectFolderError').hidden = false;
    } else if (projectId === state.currentProjectId) toast(error.message, true);
  } finally {
    if (folderEditor === editor) {
      editor.saving = $('#folderForm .primary').disabled = false;
      $('#deleteProjectFolder').disabled = locked;
    }
  }
}

$('#folderForm').addEventListener('submit', event => {
  event.preventDefault();
  saveProjectFolder();
});
$('#deleteProjectFolder').addEventListener('click', () => saveProjectFolder(true));

$('#projectMemberForm').addEventListener('submit', async event => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.currentTarget));
  try {
    await api(`/api/projects/${state.currentProjectId}/members`, {
      method: 'PUT',
      body: JSON.stringify({ user_id: Number(values.user_id), role: values.role }),
    });
    toast('项目角色已更新');
    await loadProjectWorkspace(state.currentProjectId);
    closeModal($('#projectMemberModal'));
  } catch (error) { toast(error.message, true); }
});

$('#assetPickerForm').addEventListener('submit', event => {
  event.preventDefault();
  loadMediaPage('asset', new FormData(event.currentTarget).get('q').trim());
});

$('#assetTargetProject').addEventListener('change', refreshAssetTargetFolders);
$('#assetTargetFolder').addEventListener('change', () => { updateAddButtons(); showNasIntake(); });
$('#retryAssetFolders').addEventListener('click', refreshAssetTargetFolders);

$('#projectAssetSearch').addEventListener('submit', event => {
  event.preventDefault();
  applyProjectAssetFilters();
});

for (const selector of ['#projectStatusFilter', '#projectKindFilter', '#projectSort']) {
  $(selector).addEventListener('change', applyProjectAssetFilters);
}
$('#toggleProjectAssetFilters').addEventListener('click', () => setProjectAssetFilterPanel($('#projectAssetFilters').hidden));
$('#resetProjectAssetFilters').addEventListener('click', () => {
  const form = $('#projectAssetSearch');
  const sort = form.elements.sort.value;
  form.reset();
  form.elements.sort.value = sort;
  applyProjectAssetFilters();
});
$('#projectActiveFilters [data-clear-filters]').onclick = () => {
  $('#resetProjectAssetFilters').click();
  filterFocusTarget('project').focus({preventScroll:true});
};
for (const button of $$('[data-project-page]')) {
  button.addEventListener('click', () => {
    loadProjectAssets(state.projectAssetPage + Number(button.dataset.projectPage));
    if (button.closest('.project-asset-pagination-bottom')) {
      $('.asset-board-head').scrollIntoView({ block: 'start' });
    }
  });
}
$('#selectProjectPage').addEventListener('change', event => {
  projectSelectionAnchor = null;
  selectProjectAssetIds(state.projectAssets.map(asset => asset.id), event.target.checked);
});
$('#selectProjectMatches').addEventListener('click', selectProjectMatches);
$('#workflowSummary').addEventListener('click', event => {
  const row = event.target.closest('[data-project-status]');
  if (!row || !state.projectDetails) return;
  const filters = appliedProjectFilters();
  filters.delete('status');
  filters.delete('status_is_empty');
  const status = row.dataset.projectStatus;
  const remove = row.getAttribute('aria-pressed') === 'true';
  if (!remove) filters.set(status ? 'status' : 'status_is_empty', status || 'true');
  $('#projectStatusFilter').value = remove ? '' : status || NO_STATUS_FILTER;
  commitProjectAssetFilters(filters);
});
function updateProjectBatchButton() {
  const form = $('#projectBatchForm');
  const above = !form.hidden && form.getBoundingClientRect().top < 144;
  $('#toggleProjectBatch').textContent = form.hidden ? '批量编辑' : above ? '返回编辑' : '收起编辑';
  return above;
}
if ('IntersectionObserver' in window) {
  // The selection bar sticks while its editor can scroll off the top.
  new IntersectionObserver(updateProjectBatchButton, {rootMargin: '-144px 0px 0px', threshold: [0, 1]})
    .observe($('#projectBatchForm'));
}
$('#toggleProjectBatch').onclick = () => {
  const form = $('#projectBatchForm');
  if (updateProjectBatchButton()) return form.scrollIntoView({ block: 'start' });
  projectBatchCollapsed = !projectBatchCollapsed;
  renderProjectAssetControls();
  if (!form.hidden) form.scrollIntoView({ block: 'nearest' });
};
$('#clearProjectSelection').addEventListener('click', clearProjectAssetSelection);
$('#saveProjectSmartFolder').addEventListener('click', saveCurrentProjectSmartFolder);
const projectAssetGrid = $('#projectAssets');
projectAssetGrid.addEventListener('change', event => {
  if (event.target.matches('[data-card-field]')) return saveCardField(event.target);
});
projectAssetGrid.addEventListener('click', event => {
  let field = event.target.closest('[data-project-asset-check]');
  if (!field) {
    if (!(event.shiftKey || event.metaKey || event.ctrlKey) ||
        event.target.closest('input, label, button, a, select')) return;
    const card = event.target.closest('[data-asset]');
    field = card?.querySelector('[data-project-asset-check]');
    if (!field || field.disabled) return;
    event.preventDefault();
    event.stopPropagation();
    field.checked = event.shiftKey || !field.checked;
  }
  const checks = $$('[data-project-asset-check]', projectAssetGrid);
  const anchor = checks.indexOf(projectSelectionAnchor);
  const index = checks.indexOf(field);
  const range = event.shiftKey && anchor >= 0 ? checks.slice(Math.min(anchor, index), Math.max(anchor, index) + 1) : [field];
  selectProjectAssetIds(range.map(input => Number(input.dataset.projectAssetCheck)), field.checked);
  projectSelectionAnchor = field;
});
projectAssetGrid.addEventListener('pointerdown', startProjectBox);
let projectAssetDrag = null;
projectAssetGrid.addEventListener('dragstart', event => {
  const handle = event.target.closest('.asset-drag-handle');
  if (!handle || !canEditProjectAssets() || state.projectBatchBusy || state.projectAssetLoading) {
    event.preventDefault();
    return;
  }
  const assetId = Number(handle.closest('[data-asset]').dataset.asset);
  const selected = state.projectSelectedAssets;
  projectAssetDrag = {projectId: state.currentProjectId, ids: selected.has(assetId) ? [...selected] : [assetId]};
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('application/x-nas-ai-assets', String(assetId));
});
function clearProjectDrag() {
  projectAssetDrag = null;
  $$('.asset-drop-target').forEach(item => item.classList.remove('asset-drop-target'));
}
projectAssetGrid.addEventListener('dragend', clearProjectDrag);
const assetDropRail = $('#view-project');
function localVersionDrop(event) {
  return event.dataTransfer?.types.includes('Files');
}

function localVersionCard(event) {
  if (!canEditProjectAssets() || state.projectBatchBusy || state.projectAssetLoading) return null;
  return event.target.closest('#projectAssets [data-asset]');
}

assetDropRail.addEventListener('dragover', event => {
  if (localVersionDrop(event)) {
    event.preventDefault();
    const card = localVersionCard(event);
    event.dataTransfer.dropEffect = card ? 'copy' : 'none';
    card?.classList.add('local-version-target');
    return;
  }
  const target = projectAssetDropTarget(event);
  if (!target) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'move';
  target.classList.add('asset-drop-target');
});
assetDropRail.addEventListener('dragleave', event => {
  const target = event.target.closest('.asset-drop-target, .local-version-target');
  if (target && !target.contains(event.relatedTarget)) target.classList.remove('asset-drop-target', 'local-version-target');
});
function projectAssetDropTarget(event) {
  const drag = projectAssetDrag;
  if (!drag || drag.projectId !== state.currentProjectId || !canEditProjectAssets() ||
      state.projectBatchBusy || state.projectAssetLoading || state.projectSelectionRequest) return null;
  const target = event.target.closest('[data-project-folder], [data-project-status]');
  if (target) return target;
  const card = event.target.closest('#projectAssets [data-asset]');
  return card && drag.ids.length === 1 && !drag.ids.includes(Number(card.dataset.asset)) ? card : null;
}
assetDropRail.addEventListener('drop', async event => {
  if (localVersionDrop(event)) {
    event.preventDefault();
    $$('.local-version-target', assetDropRail).forEach(card => card.classList.remove('local-version-target'));
    const card = localVersionCard(event);
    if (!card) return;
    const {files, items} = event.dataTransfer;
    if (files.length !== 1 || Array.from(items).some(item => item.webkitGetAsEntry?.()?.isDirectory)) {
      return toast('请拖入一个文件作为新版本', true);
    }
    return openVersionForm(card.dataset.asset, files[0]);
  }
  const target = projectAssetDropTarget(event);
  if (!target) return;
  event.preventDefault();
  const drag = projectAssetDrag;
  clearProjectDrag();
  if (target.matches('[data-project-status]')) {
    return applyProjectAssetChanges({asset_ids: drag.ids, status: target.dataset.projectStatus});
  }
  if (target.matches('[data-project-folder]')) {
    return applyProjectAssetChanges({asset_ids: drag.ids, folder_id: Number(target.dataset.projectFolder) || null});
  }
  const source = state.projectAssets.find(asset => asset.id === drag.ids[0]);
  const destination = state.projectAssets.find(asset => asset.id === Number(target.dataset.asset));
  if (!source?.file_id || !destination) return;
  const confirm = await openDialog({
    title: '归为新版本',
    body: `将「${source.title}」加入「${destination.title}」的版本历史，原素材继续保留在项目中。`,
    confirmText: '添加版本',
  });
  if (!confirm || drag.projectId !== state.currentProjectId) return;
  try {
    await api(`/api/assets/${destination.id}/versions`, {
      method: 'POST', body: JSON.stringify({file_id: source.file_id, label: source.title}),
    });
    toast('素材已加入版本历史');
    await loadProjectWorkspace(drag.projectId);
  } catch (error) { toast(error.message, true); }
});
projectAssetGrid.addEventListener('click', event => {
  if (!suppressProjectAssetClick) return;
  event.preventDefault();
  event.stopPropagation();
}, true);
window.addEventListener('pointermove', moveProjectBox);
window.addEventListener('pointerup', finishProjectBox);
window.addEventListener('pointercancel', event => {
  if (projectBox?.pointerId === event.pointerId) cancelProjectBox();
});
window.addEventListener('blur', () => cancelProjectBox());
window.addEventListener('keydown', event => {
  if (event.key === 'Escape' && projectBox) return cancelProjectBox();
  if (!$('#view-project').classList.contains('active') || !canEditProjectAssets() ||
      state.projectBatchBusy || state.projectAssetLoading || event.defaultPrevented ||
      event.isComposing || $('.modal.open') || event.target.isContentEditable ||
      event.target.closest?.('input:not([type=checkbox]), textarea, select, [role=textbox]')) return;
  if (event.key === 'Escape' && (state.projectSelectedAssets.size || state.projectSelectionRequest)) {
    clearProjectAssetSelection();
  } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a' &&
             !event.shiftKey && !event.altKey && !$('#selectProjectPage').disabled &&
             (event.target === document.body || event.target.closest?.('.asset-board'))) {
    event.preventDefault();
    projectSelectionAnchor = null;
    selectProjectAssetIds(state.projectAssets.map(asset => asset.id), true);
  }
});

let proxySelection = null;
function setupBatchDownload(panel, snapshot, items, profile) {
  const cells = new Map();
  const rows = panel.querySelectorAll('li');
  items.forEach((item, i) => {
    if (['queued', 'existing', 'ready'].includes(item.status)) cells.set(item.version_id, rows[i].lastElementChild);
  });
  if (!cells.size) return;
  const alive = () => snapshot === proxySelection && state.currentProjectId === snapshot.project &&
    $('#batchProxyModal').classList.contains('open');
  const endpoint = `/api/projects/${snapshot.project}/assets/proxies`;
  panel.insertAdjacentHTML('beforeend', `<p class="hint" id="batchProxyProgress"></p>
    <div class="batch-download"><button class="secondary" id="checkBatchProxies">刷新进度</button>
      <button class="primary" id="downloadBatchProxies" disabled>打包下载</button>
      <button class="secondary" id="writeBatchProxies" hidden>写入原片旁</button></div>`);
  const refresh = $('#checkBatchProxies'), download = $('#downloadBatchProxies');
  const write = $('#writeBatchProxies'), progress = $('#batchProxyProgress');
  let ready = [], writable = [];
  function busy(value) {
    refresh.disabled = write.disabled = value;
    download.disabled = value || !ready.length;
  }
  refresh.onclick = async () => {
    busy(true);
    ready = []; writable = []; write.hidden = true;
    progress.textContent = '正在核对版本和代理文件…';
    download.textContent = '打包下载';
    try {
      const data = await api(endpoint + '/inspect', {method:'POST',
        body:JSON.stringify({profile, version_ids:[...cells.keys()]})});
      if (!alive()) return;
      for (const item of data.items) {
        cells.get(item.version_id).textContent = {ready:'已就绪', pending:'尚未就绪', unavailable:'不可用'}[item.status];
      }
      ready = data.items.filter(item => item.status === 'ready');
      writable = ready.filter(item => item.writable);
      progress.textContent = `已就绪 ${ready.length} / ${cells.size}，仅打包就绪的版本。按素材分目录，附匹配清单。`;
      if (ready.length) download.textContent = `下载 ${ready.length} 项 · ${fmtBytes(ready.reduce((sum, item) => sum + item.size, 0))}`;
      write.hidden = !writable.length;
      write.textContent = `写入原片旁（${writable.length}）`;
    } catch (error) {
      progress.textContent = error.message;
    } finally { busy(false); }
  };
  download.onclick = async () => {
    busy(true);
    try {
      const result = await api(endpoint + '/download', {method:'POST', body:JSON.stringify({
        profile, version_ids:ready.map(r => r.version_id), revisions:ready.map(r => r.revision),
      })});
      if (!alive()) return;
      const link = document.createElement('a');
      link.href = result.url; link.download = ''; link.click();
    } catch (error) { progress.textContent = error.message; }
    finally { busy(false); }
  };
  write.onclick = async () => {
    busy(true);
    try {
      if (!await confirmDialog({title:'写入原片目录？', confirmText:'确认写入',
        body:`将在 ${writable.length} 个可写原片旁的 .nasAIProxy 目录中保存 ${profile} 代理及清单，不覆盖冲突文件。关闭窗口将停止后续写入。`})) return;
      let done = 0, failed = 0;
      for (const item of writable) {
        if (!alive()) return;
        progress.textContent = `正在写入 ${done + failed + 1} / ${writable.length}`;
        const cell = cells.get(item.version_id);
        try {
          const result = await api(`/api/asset-versions/${item.version_id}/editing-proxy/sidecar`,
            {method:'POST', body:JSON.stringify({profile, expected_revision:item.revision})});
          cell.textContent = '已写入 ' + result.relative_path;
          done++;
        } catch (error) { cell.textContent = error.message; failed++; }
      }
      progress.textContent = `写入成功 ${done} 项，失败 ${failed} 项`;
    } finally { busy(false); }
  };
  refresh.click();
}

function explainBatchProxy() {
  const form = $('#batchProxyForm');
  const editing = form.elements.purpose.value === 'editing';
  const low = form.querySelector('[value="480p"]');
  low.disabled = low.hidden = editing;
  if (editing && form.elements.profile.value === '480p') form.elements.profile.value = '720p';
  $('#batchProxyHelp').textContent = editing
    ? '准备完成后可打包下载。管理员还可将代理写到已开启维护权限的原片目录。'
    : '在任务中心查看进度。准备完成后，在素材库或项目审阅中直接选择对应画质。';
}
$('#batchProxyOpen').onclick = () => {
  if (!canEditProjectAssets() || !state.projectSelectedAssets.size || state.projectBatchBusy) return;
  proxySelection = {project: state.currentProjectId, ids: [...state.projectSelectedAssets]};
  $('#batchProxySelection').textContent = `已选 ${proxySelection.ids.length} 项。只处理提交时的当前视频版本，跳过其他素材并复用已有代理。`;
  $('#batchProxyForm').reset();
  $('#batchProxyForm').hidden = false;
  $('#batchProxyResult').hidden = true;
  explainBatchProxy();
  openModal($('#batchProxyModal'));
};
$('#batchProxyForm').elements.purpose.onchange = explainBatchProxy;
$('#batchProxyForm').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const snapshot = proxySelection;
  if (state.projectBatchBusy || !canEditProjectAssets() || snapshot?.project !== state.currentProjectId) return;
  const button = $('button', form);
  const options = Object.fromEntries(new FormData(form));
  state.projectBatchBusy = true;
  renderProjectAssetControls();
  button.textContent = '正在检查版本…';
  for (const control of form.elements) control.disabled = true;
  try {
    await checkProjectSelection(snapshot.project, snapshot.ids);
    if (snapshot !== proxySelection || !$('#batchProxyModal').classList.contains('open')) return;
    const data = await api(`/api/projects/${snapshot.project}/assets/proxies`, {
      method: 'POST', body: JSON.stringify({...options, asset_ids: snapshot.ids}),
    });
    if (snapshot !== proxySelection || snapshot.project !== state.currentProjectId) return;
    const labels = {queued:'新加入队列', existing:'已在队列', ready:'已就绪', skipped:'非视频，已跳过', unavailable:'原片或版本不可用'};
    const summary = Object.entries(data.counts).filter(([, count]) => count)
      .map(([key, count]) => `${labels[key]} ${count}`).join(' · ');
    if (!$('#batchProxyModal').classList.contains('open')) return toast(summary);
    form.hidden = true;
    const panel = $('#batchProxyResult');
    panel.innerHTML = `<strong>${esc(summary)}</strong><p>任务中心可查看转码进度和失败原因。</p><ul>${data.items.map(item =>
      `<li><span>${esc(item.title)}</span><span>${esc(labels[item.status])}${item.task_id ? ' #' + Number(item.task_id) : ''}</span></li>`).join('')}</ul>`;
    panel.hidden = false;
    if (options.purpose === 'editing') setupBatchDownload(panel, snapshot, data.items, options.profile);
  } catch (error) {
    toast(error.message, true);
  } finally {
    state.projectBatchBusy = false;
    for (const control of form.elements) control.disabled = false;
    button.textContent = '开始准备';
    renderProjectAssetControls();
  }
};

$('#projectBatchForm').addEventListener('submit', async event => {
  event.preventDefault();
  const selection = state.projectSelectedAssets;
  if (!canEditProjectAssets() || !selection.size || state.projectBatchBusy || state.projectAssetLoading ||
      state.projectSelectionRequest) return;
  const values = new FormData(event.currentTarget);
  const status = values.get('status');
  const rating = values.get('rating');
  const assignee = values.get('assignee_id');
  let tags, removeTags;
  try {
    tags = projectTagInput(values.get('tags'));
    removeTags = projectTagInput(values.get('remove_tags'));
  } catch (error) { return toast(error.message, true); }
  const folder = values.get('folder');
  if (!status && !rating && !assignee && !tags.length && !removeTags.length && !folder) return toast('请至少填写一项修改', true);
  const changes = {asset_ids: [...selection], add_tags: tags, remove_tags: removeTags};
  if (status) changes.status = status === NO_STATUS_FILTER ? '' : status;
  if (rating) changes.rating = Number(rating);
  if (assignee) changes.assignee_id = assignee === 'none' ? null : Number(assignee);
  if (folder) changes.folder_id = folder === 'root' ? null : Number(folder);
  await applyProjectAssetChanges(changes);
});

async function applyProjectAssetChanges(changes) {
  if (state.projectBatchBusy || !canEditProjectAssets()) return;
  const projectId = state.currentProjectId;
  const selection = state.projectSelectedAssets;
  state.projectBatchBusy = true;
  renderProjectAssetControls();
  try {
    await checkProjectSelection(projectId, changes.asset_ids);
    const data = await api(`/api/projects/${projectId}/assets/batch`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    });
    toast(data.updated ? `已更新 ${fmtCount(data.updated)} 项素材` : '所选素材已符合这次设置');
    if (projectId === state.currentProjectId) {
      if (selection === state.projectSelectedAssets) clearProjectAssetSelection();
      await loadProjectWorkspace(projectId);
    }
  } catch (error) {
    toast(error.message, true);
  } finally {
    state.projectBatchBusy = false;
    renderProjectAssetControls();
  }
}

$('#reviewCommentStatus').addEventListener('change', renderReviewComments);
$('#reviewCommentScope').addEventListener('change', renderReviewComments);
$('#reviewCommentSort').addEventListener('change', renderReviewComments);

$('#reviewVersionSelect').addEventListener('change', event => loadReviewVersion(Number(event.currentTarget.value)));

async function retryCommentFile(item) {
  if (!item?.error || item.scope !== attachmentScope()) return;
  item.progress = '正在核对';
  item.error = '';
  repaintUploads(item.commentId);
  try {
    await refreshReviewCommentList(item.assetId, item.scope);
  } catch (error) {
    if ([401, 403, 404].includes(error.status)) {
      item.error = error.message;
      return;
    }
    // An independent retry receipt also protects a POST if the list is unavailable.
  } finally {
    item.progress = '';
    repaintUploads(item.commentId);
  }
  if (attachmentScope() !== item.scope) return;
  if (!pendingAttachments.has(item.key)) return toast('已确认附件在原意见中');
  await sendCommentFile(item);
  if (!pendingAttachments.has(item.key)) {
    toast('附件已补传');
    try { await refreshReviewCommentList(item.assetId, item.scope); }
    catch (error) { toast('附件已保存，刷新评论时遇到问题：' + error.message, true); }
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-retry-attachment], [data-drop-attachment]');
  if (!button) return;
  const item = pendingAttachments.get(button.dataset.retryAttachment || button.dataset.dropAttachment);
  if (!item?.error || item.scope !== attachmentScope()) return;
  if (button.hasAttribute('data-retry-attachment')) retryCommentFile(item);
  else { pendingAttachments.delete(item.key); saveAttachmentRetries(); repaintUploads(item.commentId); }
});

document.addEventListener('change', event => {
  const input = event.target.closest('[data-pick-attachment]');
  const file = input?.files[0], item = input && pendingAttachments.get(input.dataset.pickAttachment);
  if (!file || !item?.error || item.scope !== attachmentScope()) return;
  if (file.name !== item.name || file.size !== item.size) {
    input.value = '';
    return toast('请选择原先的文件：' + item.name, true);
  }
  item.file = file;
  retryCommentFile(item);
});

// The same form may already contain a new draft when the POST returns.
function sameDrawing(strokes, submitted) {
  return strokes.length === submitted.length && submitted.every((stroke, i) => strokes[i] === stroke);
}

function clearPublishedFields(form, values, selection, sameContext) {
  const body = form.elements.body, input = form.elements.attachments;
  const sameText = body.value === values.body, sameFiles = input.files === selection;
  const reset = sameContext && sameFiles && sameText &&
    ['time_start','time_end','guest_name'].every(name => !form.elements[name] || form.elements[name].disabled ||
      form.elements[name].value === (values[name] || ''));
  if (sameText) body.value = '';
  if (sameFiles) {
    input.value = '';
    const name = $('.attach-name', form);
    if (name) name.textContent = '未选择文件';
  }
  return reset;
}

$('#review-tab-comments').addEventListener('submit', async event => {
  const form = event.target;
  if (!form.matches('#reviewCommentForm')) return;
  event.preventDefault();
  if (!state.currentAsset || !state.currentVersionId || form.hidden) return;
  const assetId = state.currentAsset.id;
  const versionId = state.currentVersionId;
  const button = $('button.primary', form);
  if (button.disabled) return;
  const selection = form.elements.attachments.files;
  const files = [...selection];
  const scope = attachmentScope();
  const values = Object.fromEntries(new FormData(form));
  const media = reviewMedia();
  const automaticTime = media ? Number(media.currentTime.toFixed(3)) : null;
  const timeStart = values.time_start ? Number(values.time_start) : automaticTime;
  const timeEnd = values.time_end ? Number(values.time_end) : null;
  const reply = state.reviewReply;
  const point = state.reviewAnchor;
  const drawing = [...state.annotationStrokes];
  const external = form.elements.external.checked;
  button.disabled = true;
  try {
    const comment = await api(`/api/assets/${assetId}/comments`, {
      method: 'POST',
      body: JSON.stringify({
        version_id: versionId,
        parent_id: reply?.id || null,
        body: values.body,
        comment_type: drawing.length ? 'drawing' : timeEnd != null ? 'range' : timeStart != null || point ? 'point' : 'text',
        time_start: reply ? null : timeStart,
        time_end: reply ? null : timeEnd,
        x: point?.x, y: point?.y,
        drawing,
        visibility: reply?.visibility || (external ? 'external' : 'team'),
      }),
    });
    if (attachmentScope() !== scope) return;
    const parked = teamDrafts.get(versionId);
    const active = form.isConnected && state.currentAsset?.id === assetId && state.currentVersionId === versionId;
    const strokes = active ? state.annotationStrokes : parked?.strokes;
    const sameContext = (active ? state.reviewReply === reply && state.reviewAnchor === point :
      parked?.form === form && parked.reply === reply && parked.anchor === point) &&
      sameDrawing(strokes, drawing) &&
      form.elements.external.checked === external;
    const published = clearPublishedFields(form, values, selection, sameContext);
    if (published && !active) teamDrafts.delete(versionId);
    if (published && active) {
      setReviewReply();
      form.reset();
      state.reviewAnchor = null;
      $('#clearReviewAnchor').hidden = true;
      setReviewAnchorMode(false);
      state.annotationStrokes = [];
      setReviewDrawingMode(false);
    }
    await finishCommentUploads(comment, files, scope);
    await loadCurrentProjectReviewTasks().catch(() => toast('意见已发布，待办列表暂时无法刷新', true));
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

function changedAssetFields(asset, values) {
  return Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== asset[key]));
}

$('#assetDetailForm').addEventListener('submit', async event => {
  event.preventDefault();
  if (!state.currentAsset) return;
  const form = event.currentTarget;
  const asset = state.currentAsset;
  const raw = Object.fromEntries(new FormData(form));
  const values = {...raw, rating:Number(raw.rating), folder_id:raw.folder_id ? Number(raw.folder_id) : null,
                  assignee_id:raw.assignee_id ? Number(raw.assignee_id) : null};
  const changes = changedAssetFields(asset, values);
  const request = assetReviewRequest;
  const button = form.querySelector('button.primary');
  if (button.disabled) return;
  button.disabled = true;
  try {
    const url = `/api/assets/${asset.id}`;
    const changed = Object.keys(changes).length > 0;
    const updated = changed ? await api(url, {method:'PATCH', body:JSON.stringify(changes)}) : await api(url);
    if (request !== assetReviewRequest) return;
    for (const [key, before] of Object.entries(raw)) {
      if (form.elements[key].value === before) form.elements[key].value = updated[key] ?? '';
    }
    Object.assign(state.currentAsset, updated);
    $('#reviewAssetTitle').textContent = state.currentAsset.title;
    $('#reviewAssetStatus').textContent = assetStatusName(state.currentAsset.status);
    toast('素材信息已保存');
    if (state.currentProjectId) await loadProjectWorkspace(state.currentProjectId, true);
  } catch (error) { if (request === assetReviewRequest) toast(error.message, true); }
  finally { if (request === assetReviewRequest) button.disabled = false; }
});

$('#versionForm [name=local_file]').addEventListener('change', event => {
  const file = event.target.files[0];
  if (!file) return;
  delete $('#versionForm').dataset.versionRequest;
  $('#versionForm').elements.file_id.value = '';
  $('#versionLibraryPicker').open = false;
  mediaPickers.version.request++;
  $('#versionPickerResults').removeAttribute('aria-busy');
  $('#versionPickerResults').replaceChildren();
  $('#versionFileSelection').hidden = true;
});

$('#versionForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const assetId = form.dataset.assetId;
  const opened = form.dataset.openCount;
  const requestKey = form.dataset.versionRequest ||= submissionKey();
  const sameForm = () => form.dataset.openCount === opened && $('#versionModal').classList.contains('open');
  const local = form.elements.local_file.files[0];
  const values = Object.fromEntries(new FormData(form));
  if (!values.file_id && !local) return toast('请先选择版本文件', true);
  const fields = form.querySelector('fieldset');
  if (fields.disabled) return;
  fields.disabled = true;
  try {
    if (local) {
      $('#versionFileSelection').hidden = false;
      $('#versionFileSelection').textContent = `${local.name} · 正在上传`;
      const uploaded = await uploadOne(local, fraction => {
        if (sameForm()) $('#versionFileSelection').textContent = `${local.name} · 正在上传 ${Math.round(fraction * 100)}%`;
      });
      values.file_id = uploaded.file.id;
      if (sameForm()) {
        form.elements.file_id.value = values.file_id;
        form.elements.local_file.value = '';
        $('#versionFileSelection').textContent = local.name;
      }
    }
    const version = await api(`/api/assets/${assetId}/versions`, {
      method:'POST', body:JSON.stringify({file_id:Number(values.file_id), label:values.label, notes:values.notes, request_key:requestKey}),
    });
    toast(`V${version.version_number} 已添加`);
    if (sameForm()) {
      closeModal($('#versionModal'));
      form.reset();
      await openAssetReview(assetId);
    }
  } catch (error) { toast(error.message, true); }
  finally { if (form.dataset.openCount === opened) fields.disabled = false; }
});

$('#versionLibraryPicker').addEventListener('toggle', event => {
  const results = $('#versionPickerResults');
  if (event.currentTarget.open && $('#versionModal').classList.contains('open') &&
      !results.childElementCount && !results.hasAttribute('aria-busy')) {
    loadMediaPage('version', $('#versionForm').elements.file_query.value.trim());
  }
});

$('#versionForm [name=file_query]').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) {
    event.preventDefault();
    loadMediaPage('version', event.currentTarget.value.trim());
  }
});

$('#searchVersionFiles').addEventListener('click', () => {
  loadMediaPage('version', $('#versionForm').elements.file_query.value.trim());
});

$('#searchLookFiles').addEventListener('click', () => {
  loadLookPickerResults($('#lookForm').elements.file_query.value.trim());
});

$('#lookForm [name=file_query]').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) {
    event.preventDefault();
    loadLookPickerResults(event.currentTarget.value.trim());
  }
});
$('#lookPrevious').addEventListener('click', () => loadLookPickerResults(lookPickerQuery, Math.max(0, lookPickerOffset - LOOK_PAGE_SIZE)));
$('#lookNext').addEventListener('click', () => loadLookPickerResults(lookPickerQuery, lookPickerOffset + LOOK_PAGE_SIZE));

$('#lookForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const session = lookPickerSession;
  const submit = form.querySelector('button.primary:not([data-look-file])');
  if (!session || submit.disabled) return;
  const { asset, versionId } = session;
  const current = () => lookPickerSession === session && state.currentAsset === asset && state.currentVersionId === versionId;
  if (!current() || !asset || !versionId) return toast('请重新打开要处理的版本', true);
  if (!form.elements.lut_file_id.value) return toast('请先选择 LUT 文件', true);
  submit.disabled = true;
  try {
    const result = await api(`/api/asset-versions/${versionId}/look-preview`, {
      method: 'POST',
      body: JSON.stringify({ lut_file_id: Number(form.elements.lut_file_id.value) }),
    });
    if (state.currentAsset !== asset || state.currentVersionId !== versionId) return;
    if (current()) {
      closeModal($('#lookModal'));
      toast(result.existing ? '该版本的 LUT 任务正在运行' : 'LUT 预览已加入队列');
    }
    const version = asset.versions.find(item => item.id === versionId);
    if (version) {
      version.look_status = 'processing';
      updateReviewActions(version);
      watchReviewLook(asset, versionId);
    }
    await loadTasks(true);
  } catch (error) {
    if (current()) toast(error.message, true);
  } finally {
    if (current()) submit.disabled = false;
  }
});

$('#shareForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const projectId = state.currentProjectId;
  const data = new FormData(form);
  const expires = data.get('expires_at');
  const scope = data.get('scope');
  const versionMode = data.get('version_mode');
  const versionId = data.get('version_id');
  if (versionMode === 'locked' && !versionId) return toast('请选择指定交付版本', true);
  const range = {};
  if (scope === 'selection') range.asset_ids = state.shareSelection;
  if (scope === 'folders') {
    range.folder_ids = data.getAll('folder_ids').map(Number);
    if (!range.folder_ids.length) return toast('请至少选择一个分享文件夹', true);
    if (range.folder_ids.length > 500) return toast('一次最多分享 500 个文件夹', true);
    if (data.has('include_selected') && state.shareSelection.length) range.asset_ids = state.shareSelection;
  }
  for (const [kind, field] of [['asset', 'asset_id'], ['folder', 'folder_id'], ['smart', 'smart_folder_id']]) {
    if (scope !== kind) continue;
    if (!data.get(field)) return toast('请选择具体分享对象', true);
    range[field] = Number(data.get(field));
  }
  const file = data.get('brand_logo');
  const button = $('button.primary', form);
  const session = sharePopupSession;
  invalidateCreatedShare();
  form.inert = true;
  button.disabled = true;
  try {
    const logo = await readBrandFile(file);
    if (session !== sharePopupSession) return;
    if (range.asset_ids?.length) {
      await checkProjectSelection(projectId, range.asset_ids);
      if (session !== sharePopupSession) return;
    }
    const endpoint = `/api/projects/${projectId}/shares${scope === 'folders' ? '/folders' : ''}`;
    const sentAt = performance.now();
    const share = await api(endpoint, {
      method: 'POST',
      body: JSON.stringify({
        name: data.get('name'),
        ...range,
        version_id: versionMode === 'locked' ? Number(versionId) : null,
        access_code: data.get('access_code'),
        expires_at: expires ? new Date(expires).toISOString() : null,
        brand_name: data.get('brand_name'),
        brand_color: data.get('brand_color'),
        brand_logo: logo,
        use_default_logo: form.elements.use_default_logo.checked,
        share_origin: data.get('share_origin')?.trim() || location.origin,
        watermark_text: data.get('watermark_text'),
        stamp_digest: form.elements.use_stamp_image.checked ? state.branding.stamp_digest : '',
        watermark_logo: form.elements.watermark_logo.checked,
        watermark_position: data.get('watermark_position'),
        watermark_scale: Number(data.get('watermark_scale') || 55),
        file_watermark: form.elements.file_watermark.checked,
        watermark_resolution: data.get('watermark_resolution') || null,
        visible_fields: data.getAll('visible_fields'),
        editable_fields: data.getAll('editable_fields'),
        layout: data.get('layout'),
        sort: data.get('sort'),
        cloud_quality: data.get('cloud_quality') || '',
        can_comment: form.elements.can_comment.checked,
        can_view_versions: versionMode === 'all',
        can_download: form.elements.can_download.checked,
      }),
    });
    if (session !== sharePopupSession) return;
    const deadline = deliveryDeadline(share, sentAt);
    schedulePreviewExpiry(deadline);
    if (deadline <= performance.now()) return;
    const panel = $('#shareWatermarkProgress');
    stopDeliveryProgress(panel);
    panel.hidden = !share.file_watermark;
    $('#copyShareLink').disabled = Boolean(share.file_watermark);
    displayShareResult($('#shareCreated'), share, !share.file_watermark);
    if (share.file_watermark) showWatermarkProgress(panel, share.id);
    const cloud = $('#shareCloudProgress');
    stopDeliveryProgress(cloud);
    cloud.hidden = !data.get('cloud_quality');
    if (!cloud.hidden) observeCloudProgress(share.id, cloud);
    (share.file_watermark ? panel : cloud.hidden ? $('#shareCreated') : cloud).scrollIntoView({ block: 'nearest' });
    if (share.cloud_task_failed) toast('分享已创建，云缓存未开始。可到交付页面重试。', true);
    else if (share.watermark_task_failed) toast('链接已创建，请在水印进度中重新生成。', true);
    else toast(share.cloud_task_id ? '分享已创建，正在准备云缓存' : '安全分享已创建');
    if (projectId === state.currentProjectId) await loadProjectWorkspace(projectId, true);
  } catch (error) { if (session === sharePopupSession) toast(error.message, true); }
  finally { if (session === sharePopupSession) form.inert = button.disabled = false; }
});

$('#shareForm [name=scope]').addEventListener('change', () => {
  updateShareOptions();
  loadShareAssetPage();
});
$('#shareAssetSearch').addEventListener('input', () => {
  shareAssetRequest++;
  $('#shareAssetPrevious').hidden = $('#shareAssetNext').hidden = $('#shareAssetRetry').hidden = true;
  $('#shareAssetPageStatus').textContent = '正在读取素材…';
  clearTimeout(shareAssetTimer);
  shareAssetTimer = setTimeout(() => loadShareAssetPage(), 180);
});
$('#shareAssetSearch').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) {
    event.preventDefault();
    loadShareAssetPage();
  }
});
$('#shareAssetPrevious').addEventListener('click', () => loadShareAssetPage(Math.max(0, shareAssetOffset - SHARE_ASSET_PAGE_SIZE)));
$('#shareAssetNext').addEventListener('click', () => loadShareAssetPage(shareAssetOffset + SHARE_ASSET_PAGE_SIZE));
$('#shareAssetRetry').addEventListener('click', () => loadShareAssetPage(shareAssetOffset));
$('#shareForm [name=version_mode]').addEventListener('change', () => {
  updateShareOptions();
  loadShareVersions();
});
$('#shareForm [name=asset_id]').addEventListener('change', () => {
  showShareAssetChoice();
  loadShareVersions();
});
$('#shareForm [name=file_watermark]').addEventListener('change', updateShareOptions);
$('#shareForm [name=can_download]').addEventListener('change', updateShareOptions);
$('#shareForm [name=watermark_resolution]').addEventListener('change', updateShareOptions);
for (const key of ['watermark_logo', 'use_stamp_image']) {
  $('#shareForm').elements[key].addEventListener('change', event => {
    if (event.target.checked) $('#shareForm').elements[key === 'watermark_logo' ? 'use_stamp_image' : 'watermark_logo'].checked = false;
    updateShareOptions();
  });
}
for (const input of $$('#shareForm [name=visible_fields]')) input.addEventListener('change', updateShareOptions);

$('#publicAssets').addEventListener('change', event => {
  if (event.target.matches('[data-public-cue-picker]')) {
    const id = Number(event.target.value);
    if (id) jumpPublicComment(event.target.closest('[data-public-asset]'), id);
    return;
  }
  if (!event.target.matches('[data-public-quality]')) return;
  const video = $('.public-asset-stage > video', event.target.closest('.public-asset'));
  if (!video) return;
  clearTimeout(video.cloudWait);
  video.cloudWait = null;
  const message = $('[data-playback-route]', video.closest('.public-asset'));
  if (message) message.textContent = '';
  video.toggleAttribute('data-cloud-playback', event.target.selectedOptions[0]?.hasAttribute('data-cloud-source'));
  switchPlayback(video, event.target.value);
});

function switchPlayback(video, url) {
  const time = Math.max(video.currentTime, Number(video.dataset.switchTime || 0));
  const playing = (!video.paused && !video.ended) || video.dataset.switchPlaying === 'true';
  const rate = Number(video.dataset.switchRate || video.playbackRate);
  video.dataset.switchRate = rate;
  video.dataset.switchTime = time;
  video.dataset.switchPlaying = playing;
  video.onloadedmetadata = () => {
    video.onloadedmetadata = null;
    delete video.dataset.switchTime;
    delete video.dataset.switchPlaying;
    delete video.dataset.switchRate;
    video.playbackRate = rate;
    if (time > 0) video.currentTime = Math.min(time, video.duration);
    if (playing) video.play().catch(() => {});
  };
  video.src = url;
}

function jumpPublicComment(card, id, focusList = false) {
  const stage = $('.public-asset-stage', card);
  const comment = currentPublicAsset(card)?.comments.find(item => item.id === id);
  const media = $('video, audio', stage);
  if (media && comment?.time_start != null) {
    media.pause();
    seekReviewTime(media, comment.time_start);
  }
  const picker = $('[data-public-cue-picker]', card);
  if (picker) picker.value = String(id);
  const layer = $('.comment-pin-layer', stage);
  if (layer) layer.highlightedComment = id;
  renderPublicPins(card);
  const row = $(`[data-public-review="${id}"]`, card);
  publicFind.sync(row);
  if (focusList) row?.scrollIntoView({block: 'nearest'});
  else stage.scrollIntoView({block: 'nearest'});
}

$('#publicAssets').addEventListener('keydown', event => {
  if (event.altKey || event.ctrlKey || event.metaKey || ![',', '.'].includes(event.key)) return;
  if (!event.target.matches('.public-asset-stage > video, [data-public-frame-step], [data-public-cue]')) return;
  event.preventDefault();
  stepPublicFrame($('.public-asset-stage > video', event.target.closest('[data-public-asset]')), event.key === '.' ? 1 : -1);
});

$('#publicAssets').addEventListener('click', event => {
  const card = event.target.closest('[data-public-asset]');
  if (!card) return;
  const vote = event.target.closest('[data-public-rate]');
  if (vote) return savePublicPick(card, Number(vote.dataset.publicRate));
  const step = event.target.closest('[data-page-step]');
  if (step) {
    const viewer = step.closest('.public-pdf-pages');
    const total = Number(viewer.dataset.total);
    const page = Math.max(1, Math.min(total, Number(viewer.dataset.page) + Number(step.dataset.pageStep)));
    const url = new URL(viewer.dataset.src, location.origin);
    url.searchParams.set('page', page);
    const image = $('img', viewer);
    image.alt = `PDF 第 ${page} 页`;
    image.src = url.href;
    viewer.dataset.page = String(page);
    $('nav span', viewer).textContent = `${page} / ${total}`;
    $('[data-page-step="-1"]', viewer).disabled = page === 1;
    $('[data-page-step="1"]', viewer).disabled = page === total;
    return;
  }
  const form = $('[data-public-comment-form]', card);
  const stage = $('.public-asset-stage', card);
  const reply = event.target.closest('[data-reply-public]');
  const anchor = event.target.closest('[data-public-anchor]');
  const frame = event.target.closest('[data-public-frame-step]');
  if (frame) {
    stepPublicFrame($('video', stage), Number(frame.dataset.publicFrameStep));
    return;
  }
  const jump = event.target.closest('[data-jump-public-comment], [data-focus-comment], [data-public-cue]');
  if (jump) {
    const id = Number(jump.dataset.jumpPublicComment || jump.dataset.focusComment || jump.dataset.publicCue);
    jumpPublicComment(card, id, Boolean(jump.dataset.focusComment));
    return;
  }
  if (!form) return;
  const cueButton = event.target.closest('[data-public-current-time], [data-public-end-time]');
  if (cueButton) {
    const media = $('video, audio', stage);
    if (form.elements.time_start.disabled) return;
    if (!(media?.readyState >= 1) || !Number.isFinite(media.currentTime)) return toast('请在预览就绪后取用播放时间');
    const field = cueButton.hasAttribute('data-public-end-time') ? form.elements.time_end : form.elements.time_start;
    field.value = String(Number(media.currentTime.toFixed(3)));
    return;
  }
  const context = $('[data-public-comment-context]', form);
  const cancel = $('[data-public-cancel-context]', form);
  if (reply) {
    const comment = currentPublicAsset(card)?.comments.find(item => item.id === Number(reply.dataset.replyPublic));
    if (!comment) return;
    resetPublicCommentContext(card);
    form.dataset.replyTo = comment.id;
    form.elements.time_start.disabled = form.elements.time_end.disabled = true;
    for (const button of $$('[data-public-current-time], [data-public-end-time]', form)) button.disabled = true;
    context.textContent = `回复 ${reviewCommentAuthor(comment)}`;
    cancel.hidden = false;
    renderPublicPins(card);
    form.elements.body.focus();
  } else if (event.target.closest('[data-public-draw]')) {
    if (!mediaFrame(stage)) return toast('此素材还没有可标记的画面', true);
    if (form.dataset.replyTo) resetPublicCommentContext(card);
    stage.classList.remove('placing-pin');
    $('[data-public-anchor]', form).setAttribute('aria-pressed','false');
    const layer = $('[data-public-drawing]', stage);
    const enabled = !layer.classList.contains('drawing');
    layer.classList.toggle('drawing', enabled);
    $('[data-public-draw]', form).setAttribute('aria-pressed', String(enabled));
    syncDrawingTools(form);
    $('video', stage)?.pause();
    cancel.hidden = false;
    context.textContent = enabled ? '在画面上拖动绘制，完成后发布意见' : '笔迹已保留，可继续填写意见';
  } else if (anchor) {
    const frame = mediaFrame(stage);
    if (!frame) return toast('此素材还没有可标记的画面', true);
    const wasPlacing = stage.classList.contains('placing-pin');
    if (form.dataset.replyTo) resetPublicCommentContext(card);
    $('[data-public-drawing]', stage)?.classList.remove('drawing');
    $('[data-public-draw]', form).setAttribute('aria-pressed', 'false');
    syncDrawingTools(form);
    if (wasPlacing) {
      stage.classList.remove('placing-pin');
      anchor.setAttribute('aria-pressed', 'false');
      context.textContent = '';
      return;
    }
    if (frame.media.tagName === 'VIDEO') frame.media.pause();
    stage.classList.add('placing-pin');
    anchor.setAttribute('aria-pressed', 'true');
    cancel.hidden = false;
    context.textContent = '点击画面选点';
  } else if (event.target.closest('[data-public-cancel-context]')) {
    resetPublicCommentContext(card);
    renderPublicPins(card);
  } else if (stage.classList.contains('placing-pin') && stage.contains(event.target)) {
    const point = pointOnFrame(stage, event);
    if (!point) return;
    form.dataset.anchorX = point.x;
    form.dataset.anchorY = point.y;
    const video = $('video', stage);
    captureAnnotationTime(form, video);
    stage.classList.remove('placing-pin');
    $('[data-public-anchor]', form).setAttribute('aria-pressed', 'false');
    context.textContent = '已标记画面位置';
    renderPublicPins(card);
    form.elements.body.focus();
  }
});

for (const name of ['load', 'loadedmetadata', 'timeupdate', 'seeking', 'seeked', 'playing', 'pause', 'ended']) {
  $('#publicAssets').addEventListener(name, event => {
    const card = event.target.closest?.('[data-public-asset]');
    if (card && event.target.matches('.public-asset-stage > video')) {
      const video = event.target;
      if (name === 'loadedmetadata') initPublicFrames(card, video);
      else updatePublicFrames(video, annotationPlaybackTime(video));
    }
    if (card && event.target.matches('.public-asset-stage > img, .public-asset-stage > video')) renderPublicPins(card);
  }, true);
  $('#reviewCanvas').addEventListener(name, renderReviewPins, true);
}
for (const name of ['emptied', 'error']) {
  $('#publicAssets').addEventListener(name, event => {
    const video = event.target;
    if (!video.matches('.public-asset-stage > video')) return;
    delete video.publicFrames;
    $('.public-frame-controls', video.closest('[data-public-asset]'))?.remove();
  }, true);
}
window.addEventListener('resize', () => {
  $$('img[data-compact]').forEach(upgradeThumbnail);
  renderReviewPins();
  $$('#publicAssets [data-public-asset]').forEach(renderPublicPins);
});

function fallbackCloudVideo(video, reason) {
  if (!video.isConnected || !video.hasAttribute('data-cloud-playback')) return;
  const card = video.closest('.public-asset');
  const picker = $('[data-public-quality]', card);
  const local = picker?.querySelector('[data-local-source]');
  if (!local || !picker.selectedOptions[0]?.hasAttribute('data-cloud-source')) return;
  const source = new URL(video.src);
  if (source.origin !== location.origin || !source.pathname.startsWith('/api/workspace-media/')) return;
  source.searchParams.set('local', 'true');
  if (source.href !== new URL(local.value, location.href).href) return;
  clearTimeout(video.cloudWait);
  video.removeAttribute('data-cloud-playback');
  picker.value = local.value;
  $('[data-playback-route]', card).textContent = reason + '，已切换至 NAS 直连';
  switchPlayback(video, local.value);
}

for (const name of ['play','waiting','stalled','playing','pause','ended','emptied','error']) {
  $('#publicAssets').addEventListener(name, event => {
    const video = event.target;
    if (!video.matches('video[data-cloud-playback]')) return;
    if (name === 'error') return fallbackCloudVideo(video, '云缓存不可用');
    if (['playing','pause','ended','emptied'].includes(name)) {
      clearTimeout(video.cloudWait);
      video.cloudWait = null;
      return;
    }
    if (video.paused || video.cloudWait || video.readyState >= 3) return;
    const position = video.currentTime, url = video.src;
    video.cloudWait = setTimeout(() => {
      video.cloudWait = null;
      if (!video.paused && !video.ended && video.src === url && video.readyState < 3 &&
          Math.abs(video.currentTime - position) < .05) fallbackCloudVideo(video, '云端缓冲超时');
    }, 10000);
  }, true);
}

$('#publicAssets').addEventListener('submit', async event => {
  const form = event.target.closest('[data-public-edit]');
  if (!form) return;
  event.preventDefault();
  const asset = currentPublicAsset(form.closest('[data-public-asset]'));
  if (!asset) return;
  const values = Object.fromEntries(new FormData(form));
  if ('rating' in values) {
    values.rating = Number(values.rating);
    reviewer.name = values.reviewer_name.trim();
    try { localStorage.setItem(reviewer.slot+'-name', reviewer.name); } catch {}
    delete values.reviewer_name;
  }
  const changes = changedAssetFields(asset, values);
  // Saving an unchanged rating explicitly confirms a second client's identical selection.
  if (!Object.keys(changes).length && 'rating' in values) changes.rating = values.rating;
  const token = decodeURIComponent(location.pathname.split('/').filter(Boolean)[1] || '');
  const endpoint = `/api/public/shares/${encodeURIComponent(token)}/assets/${form.dataset.publicEdit}`;
  const button = $('button', form);
  button.disabled = true;
  try {
    if (Object.keys(changes).length) {
      const result = await guestRequest(endpoint, {method: 'PATCH', json: {...changes, reviewer_key:reviewer.key, reviewer_name:reviewer.name, access_code: state.publicAccessCode}});
      if (!result) return;
      toast('素材信息已保存');
    }
    await loadPublicShare(state.publicAccessCode);
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

const reviewExportForm = $('#reviewExportForm');
let reviewPromptRevision = 0;
let reviewMediaPanel = null;
function updateReviewDownload() {
  const field = reviewExportForm.elements.media_folder;
  const match = !state.reviewExportTarget && !field.disabled && field.value.trim();
  $('button.primary', reviewExportForm).textContent = reviewMediaPanel ? '确认路径并下载' : match ? '核对原片' : '导出';
}
function resetReviewPrompt() {
  reviewPromptRevision += 1;
  reviewMediaPanel?.dispose();
  reviewMediaPanel = null;
  updateReviewDownload();
  $('#reviewPromptText').hidden = true;
  $('#reviewPromptText').value = '';
  $('#reviewPromptStatus').textContent = '';
}
for (const key of ['scope', 'status', 'sort']) {
  reviewExportForm.elements[key].addEventListener('change', resetReviewPrompt);
}
const roundtrip = $('#reviewRoundtrip');
let roundtripRevision = 0;
function clearRoundtrip() {
  roundtripRevision++;
  roundtrip.open = false;
  for (const input of $$('input',roundtrip)) input.value = '';
  $('[role=status]',roundtrip).textContent = '';
}
roundtrip.addEventListener('change',async () => {
  const revision = ++roundtripRevision;
  const status = $('[role=status]',roundtrip);
  const [original,returned] = $$('input',roundtrip).map(el=>el.files[0]);
  if (!original || !returned) {status.textContent='请选择两份文件';return;}
  const format = reviewExportForm.elements.format.value;
  status.textContent = '核对标记中…';
  try {
    const {checkTimeline} = await import('/assets/review-roundtrip.js?v=2');
    const message = await checkTimeline(original,returned,format);
    if (revision === roundtripRevision) status.textContent = message;
  } catch (error) {
    if (revision === roundtripRevision) status.textContent = error.message;
  } finally {
    if (revision === roundtripRevision && roundtrip.open) status.scrollIntoView({block:'nearest'});
  }
});
function updateReviewExportFields() {
  const fields = reviewExportForm.elements;
  const format = fields.format.value;
  clearRoundtrip();
  roundtrip.hidden = !['premiere','fcpxml','edl'].includes(format);
  for (const picker of $$('input', roundtrip)) {
    picker.accept = format === 'edl' ? '.edl' : format === 'premiere' ? '.xml' : '.fcpxml';
  }
  $('#reviewRoundtripHint').textContent = '在剪辑前从软件重新导出同一条时间线。两份文件仅在浏览器内比较，不会上传。' +
    (format === 'edl' ? 'Resolve 请从时间线重新导出标记 EDL。' : format === 'fcpxml' ? '若导出为资源包，请选其中的 Info.fcpxml。' : '');
  $('#reviewExportTiming').hidden = !['premiere', 'edl', 'fcpxml'].includes(format);
  const useSource = fields.timeline_origin.value === 'source';
  $('#reviewExportManualTiming').hidden = useSource;
  $('#reviewExportSourceTiming').hidden = !useSource;
  const importHelp = {
    edl: '在 Resolve 中选中目标时间线，用「从 EDL 导入时间线标记」载入意见。请核对时间线起点和帧率。同一帧有多条意见时，打开标记备注可查看每个人的意见和范围。多个版本会打包为 ZIP。',
    premiere: '在 Premiere Pro 中导入 XML，打开生成的审阅时间线并关联同版原片。多个版本会打包为 ZIP。',
    fcpxml: '在 Final Cut Pro 中导入 FCPXML 并关联同版原片。范围结束时间保存在标记备注中。使用原片起点时，图片和素材级意见从零开始。多个版本会打包为 ZIP。',
  };
  $('#reviewExportImportHelp').textContent = importHelp[format] || '';
  const target = state.reviewExportTarget;
  const version = target && state.currentAsset?.versions?.find(item => item.id === target.version);
  const allowFolder = (!target || version?.kind === 'video') && ['premiere', 'fcpxml'].includes(format);
  $('#reviewExportFolder').hidden = !allowFolder;
  fields.media_folder.disabled = !allowFolder;
  resetReviewPrompt();
}
reviewExportForm.elements.format.addEventListener('change', updateReviewExportFields);
reviewExportForm.elements.timeline_origin.addEventListener('change', updateReviewExportFields);
for (const key of ['timeline_start', 'drop_frame', 'media_folder']) {
  reviewExportForm.elements[key].addEventListener('input', resetReviewPrompt);
}
$('#pickReviewFolder').addEventListener('click', () => $('#reviewMediaPlan input[type=file]').click());
function previewReviewSheet({project, items}) {
  const target = state.reviewExportTarget;
  const context = target ? (target.number ? `当前素材 V${target.number}（含跨版本意见）` : '当前素材') : '全部素材和版本';
  const filters = ['scope', 'status', 'sort'].map(key => reviewExportForm.elements[key].selectedOptions[0].textContent);
  const internal = items.filter(item => item.visibility === 'team').length;
  const stamp = value => {
    const ms = Math.round(value * 1000);
    return `${fmtDuration(ms / 1000)}.${String(ms % 1000).padStart(3, '0')}`;
  };
  const entries = items.map((item, index) => {
    const timing = [item.time_start, item.time_end].filter(t => t != null).map(stamp).join(' – ');
    const version = item.version_number ? 'V' + item.version_number : '跨版本';
    const meta = [item.author, fmtTime(item.created_at), item.visibility === 'team' ? '团队内部' : '对外可见',
      item.resolved ? '已解决' : '待处理', item.file_name].filter(Boolean);
    return `<article>
      <h3><span>${String(index + 1).padStart(2, '0')}</span> ${esc(item.title)} · ${esc(version)}${timing ? ` · <time>${esc(timing)}</time>` : ''}</h3>
      <p>${esc(meta.join(' · '))}</p>
      <div class="review-print-body">${esc(item.body)}</div>
    </article>`;
  }).join('');
  $('#reviewPrintSheet').innerHTML = `
    <div class="review-print-heading">
      <strong>审阅单 · ${fmtCount(items.length)} 条意见</strong>
      <h2>${esc(project)}</h2>
      <p>${esc([context, ...filters].join(' · '))}</p>
      ${internal ? `<b>含 ${fmtCount(internal)} 条团队内部意见，请勿直接对外分发。</b>` : ''}
    </div>
    ${entries || '<p>当前筛选没有审阅意见，请返回调整筛选。</p>'}`;
  $('#printReviewSheet').disabled = !items.length;
  document.documentElement.classList.add('printing-review');
  openModal($('#reviewPrintModal'));
  $('#reviewPrintModal .modal-card').scrollTop = 0;
}
async function exportReview(action = 'download') {
  const fields = reviewExportForm.elements;
  const revision = reviewPromptRevision;
  const currentExport = () => revision === reviewPromptRevision && $('#reviewExportModal').classList.contains('open');
  const project = state.reviewExportTarget?.project || state.currentProjectId;
  if (!project) return;
  const format = action === 'download' ? fields.format.value : action;
  const mediaFolder = action === 'download' && !fields.media_folder.disabled ? fields.media_folder.value.trim() : '';
  const params = new URLSearchParams({format, scope: fields.scope.value,
    status: fields.status.value, sort: fields.sort.value});
  const batch = !!mediaFolder && !state.reviewExportTarget;
  if (batch) params.set('media_manifest', 'true');
  if (state.reviewExportTarget) {
    params.set('asset_id', state.reviewExportTarget.asset);
    if (state.reviewExportTarget.version) params.set('version_id', state.reviewExportTarget.version);
  }
  if (['premiere', 'edl', 'fcpxml'].includes(format)) {
    params.set('timeline_origin', fields.timeline_origin.value);
    if (fields.timeline_origin.value === 'manual') {
      params.set('timeline_start', fields.timeline_start.value.trim());
      params.set('drop_frame', String(fields.drop_frame.checked));
    }
  }
  const buttons = [$('button.primary', reviewExportForm), $('#copyReviewPrompt'), $('#previewReviewPrint')];
  buttons.forEach(button => button.disabled = true);
  if (action !== 'download') {
    $('#reviewPromptText').value = '';$('#reviewPromptText').hidden = true;
    $('#reviewPromptStatus').textContent = action === 'print' ? '正在生成审阅单…' : '正在生成当前筛选的修改提示词…';
  }
  try {
    const matchRevision = reviewMediaPanel?.revision;
    const paths = batch && reviewMediaPanel ? reviewMediaPanel.paths() : null;
    if (batch && reviewMediaPanel && !paths) return;
    const headers = state.token ? {Authorization: `Bearer ${state.token}`} : {};
    const matches = state.reviewExportTarget?.matches;
    const request = {headers};
    if (matches) {
      const ids = matches.filter(item => matchesReviewScope(item, fields.scope.value, fields.status.value)).map(item => item.id);
      if (!ids.length) throw new Error('没有匹配的意见，请调整关键词、范围或状态');
      if (ids.length > 10000) throw new Error('单次导出最多支持 10,000 条意见，请缩小导出范围');
      headers['Content-Type'] = 'application/json';
      request.method = 'POST';
      request.body = JSON.stringify(ids);
    }
    const response = await fetch(`/api/projects/${project}/review-export${matches ? '/selection' : ''}?${params}`, request);
    if (!currentExport()) return;
    if (!response.ok) {
      if (batch && [401, 403, 404].includes(response.status)) {
        reviewMediaPanel?.dispose();
        reviewMediaPanel = null;
        updateReviewDownload();
      }
      const body = await response.json();
      throw new Error(typeof body.detail === 'string' ? body.detail : '审阅导出失败');
    }
    if (action === 'print') {
      const sheet = await response.json();
      if (!currentExport()) return;
      $('#reviewPromptStatus').textContent = '';
      previewReviewSheet(sheet);
      return;
    }
    if (action === 'prompt') {
      const text = await response.text();
      if (!currentExport()) return;
      const input = $('#reviewPromptText');
      input.value = text;input.hidden = false;
      let copied = false;
      try { await navigator.clipboard.writeText(input.value);copied = true; }
      catch {
        if (!currentExport()) return;
        input.focus();input.select();
        try { copied = document.execCommand('copy'); } catch { copied = false; }
      }
      if (!currentExport()) return;
      $('#reviewPromptStatus').textContent = copied ? '已复制当前筛选的修改提示词。发送前可在下方核对。' : '请选中下方内容，按复制快捷键复制。';
      return;
    }
    const encoded = /filename\*=UTF-8''([^;]+)/i.exec(response.headers.get('content-disposition') || '');
    let file = await response.blob();
    let download = encoded ? decodeURIComponent(encoded[1]) : 'project-review';
    if (batch) {
      const {projectMediaPlan} = await import('./review-media-path.js?v=135');
      const {showMediaPlan} = await import('./review-media-panel.js?v=135');
      const plan = await projectMediaPlan(file, mediaFolder);
      if (!currentExport()) return;
      if (paths && matchRevision !== reviewMediaPanel?.revision) {
        toast('路径已修改，请重新确认下载。', true);
        return;
      }
      // Fetch again on confirmation. Permissions and the selected versions may have changed.
      if ((paths && reviewMediaPanel.signature !== JSON.stringify(plan.manifest)) || (!paths && plan.manifest.length)) {
        reviewMediaPanel?.dispose();
        reviewMediaPanel = plan.manifest.length ? showMediaPlan($('#reviewMediaPlan'), {
          manifest: plan.manifest, windows: plan.windows
        }) : null;
        updateReviewDownload();
        if (paths) toast('导出范围已变化，请重新核对原片。', true);
        return;
      }
      const result = plan.download(paths || []);
      file = result.file;
      download = result.name || download;
    } else if (mediaFolder) {
      const {linkReviewMedia} = await import('./review-media-path.js?v=135');
      file = await linkReviewMedia(file, mediaFolder);
    }
    if (!currentExport()) return;
    const url = URL.createObjectURL(file);
    const link = Object.assign(document.createElement('a'), {
      href: url, download,
    });
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    closeModal($('#reviewExportModal'));
  } catch (error) {
    if (!currentExport()) return;
    if (action !== 'download') $('#reviewPromptStatus').textContent = error.message;
    toast(error.message, true);
  }
  finally { buttons.forEach(button => button.disabled = false); }
}
reviewExportForm.addEventListener('submit', event => {
  event.preventDefault();exportReview();
});
$('#copyReviewPrompt').addEventListener('click', () => exportReview('prompt'));
$('#previewReviewPrint').addEventListener('click', () => exportReview('print'));
$('#printReviewSheet').addEventListener('click', () => window.print());
window.addEventListener('hashchange', () => closeModal($('#reviewExportModal')));

$('#publicAccessForm').addEventListener('submit', event => {
  event.preventDefault();
  loadPublicShare(new FormData(event.currentTarget).get('access_code'));
});

$('#publicLoadMore').addEventListener('click', async event => {
  const button = event.currentTarget;
  if (!state.publicShareHasMore || button.disabled) return;
  if (button.dataset.pick) return loadMatchingPicks(button.dataset.pick);
  button.disabled = true;
  button.textContent = '正在加载…';
  try {
    await loadPublicShare(state.publicAccessCode, state.publicShareNextOffset, true);
  } finally {
    button.disabled = false;
    button.textContent = '加载更多素材';
    updatePublicPicks();
  }
});

document.addEventListener('submit', async event => {
  const form = event.target.closest('[data-public-comment-form]');
  if (!form) return;
  event.preventDefault();
  const token = decodeURIComponent(location.pathname.split('/').filter(Boolean)[1] || '');
  const selection = form.elements.attachments.files;
  const files = [...selection];
  const card = form.closest('[data-public-asset]');
  const versionId = Number(form.dataset.publicFormVersion);
  const {replyTo, anchorX, anchorY} = form.dataset;
  const drawing = [...(form.draftDrawing || [])];
  const scope = attachmentScope();
  const values = Object.fromEntries(new FormData(form));
  const start = values.time_start ? Number(values.time_start) : null;
  const end = values.time_end ? Number(values.time_end) : null;
  if (end != null && (start == null || end < start)) {
    (start == null ? form.elements.time_start : form.elements.time_end).focus();
    return toast(start == null ? '请先设置开始时间' : '结束时间不能早于开始时间', true);
  }
  const button = $('button.primary', form);
  if (button.disabled) return;
  button.disabled = true;
  try {
    const comment = await guestRequest(`/api/public/shares/${encodeURIComponent(token)}/comments`, {
      json: {
        access_code: state.publicAccessCode,
        asset_id: Number(form.dataset.publicCommentForm),
        version_id: versionId || null,
        guest_name: values.guest_name,
        body: values.body,
        parent_id: replyTo ? Number(replyTo) : null,
        time_start: start,
        time_end: end,
        x: anchorX == null ? null : Number(anchorX),
        y: anchorY == null ? null : Number(anchorY),
        drawing,
      },
    });
    if (!comment || scope !== attachmentScope()) return;
    const sameContext = replyTo === form.dataset.replyTo && form.dataset.anchorX === anchorX &&
      form.dataset.anchorY === anchorY && sameDrawing(form.draftDrawing || [], drawing);
    if (clearPublishedFields(form, values, selection, sameContext)) {
      form.reset();
      form.elements.guest_name.value = values.guest_name;
      resetPublicCommentContext(form.closest('[data-public-asset]') || card, form);
    }
    await finishCommentUploads(comment, files, scope);
  } catch (error) {
    toast(error.status === 404 && error.message === '分享版本不存在'
      ? '这个版本已移出分享范围。请先复制草稿，刷新页面后核对当前版本。' : error.message, true);
  }
  finally { button.disabled = false; }
});

document.addEventListener('keydown', event => {
  const drawer = !modalStack.length && narrowWorkbench.matches && $('.view.active .workbench.rail-open');
  if (drawer) {
    if (event.key === 'Escape') {
      event.preventDefault();
      setWorkbenchRail(drawer, false, true);
    } else if (event.key === 'Tab') {
      const fields = $$('button, summary, select, input', $('.wb-rail', drawer))
        .filter(node => !node.disabled && node.tabIndex >= 0 &&
          (node.matches('summary') || !node.closest('details:not([open])')) && node.getClientRects().length);
      if (document.activeElement === (event.shiftKey ? fields[0] : fields.at(-1))) {
        event.preventDefault();
        (event.shiftKey ? fields.at(-1) : fields[0]).focus();
      }
    }
    return;
  }
  if (!modalStack.length && state.authReady && !state.publicMode &&
      (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    showView('search');
    return;
  }
  if (event.key === 'Escape' && !modalStack.length && $('#workspaceSidebar').classList.contains('open')) {
    setSidebar(false);
    return;
  }
  // 网格卡片 / 列表行键盘可达：聚焦时 Enter/Space 触发与点击相同的打开逻辑
  if ((event.key === 'Enter' || event.key === ' ') && event.target instanceof Element
    && event.target.matches('.result-card[data-file], .result-row[data-file], .timeline-card[data-file]')) {
    event.preventDefault();
    event.target.click();
    return;
  }
  // Escape 只关闭最上层弹窗；文件详情 / 审阅的媒体清理由 closeModal 统一处理
  if (event.key === 'Escape') closeHelpTip();
  if (event.key === 'Escape' && modalStack.length) {
    const top = modalStack[modalStack.length - 1].modal;
    if (!(top.id === 'tokenModal' && state.bootstrapRequired)) closeModal(top);
    return;
  }
  // 焦点圈定在最上层弹窗内循环（focus trap）
  if (event.key === 'Tab' && modalStack.length) {
    const top = modalStack[modalStack.length - 1].modal;
    const focusables = $$('button, input, select, textarea, a[href], [tabindex]', top)
      .filter(element => !element.disabled && element.getClientRects().length);
    if (focusables.length) {
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && (document.activeElement === first || !top.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !top.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
      }
    }
    return;
  }
  // 审阅弹窗内按 , / . 逐帧步进（输入框聚焦时不拦截）
  if ((event.key === ',' || event.key === '.') && $('#assetReviewModal').classList.contains('open')
    && !(event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]'))) {
    event.preventDefault();
    stepReviewFrame(event.key === '.' ? 1 : -1);
  }
});

setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden && $('#view-tasks').classList.contains('active')) {
    loadTasks(true);
    if (isAdmin()) loadIndexStatus(false, true);
  }
}, 3000);

setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden && $('#view-hardware').classList.contains('active')) loadRuntimeMetrics();
}, 5000);

setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden && $('#view-home').classList.contains('active')) {
    loadDashboard(true);
    if (state.user?.id) loadProductivityDashboard();
    loadTasks(true);
  }
}, 10000);

setInterval(() => {
  if (!state.authReady || state.publicMode || document.hidden || !state.user?.id) return;
  if ($('#view-agents').classList.contains('active')) loadAgentRuns();
  if ($('#view-automations').classList.contains('active')) loadAutomations();
  if ($('#view-artifacts').classList.contains('active')) loadArtifacts();
}, 8000);

setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden && $('#view-operations').classList.contains('active')) loadOperations();
}, 60000);

// 阶段八（容器资源）：运维视图激活且页面可见时 10 秒刷新容器面板
setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden && $('#view-operations').classList.contains('active')) loadContainers();
}, 10000);

setInterval(() => {
  if (state.authReady && !state.publicMode && !document.hidden) loadNotifications();
}, 30000);

setInterval(() => {
  if (state.publicMode && !document.hidden) {
    $$('#publicAssets [data-auto-preview]').forEach(button => {
      if (!button.disabled) refreshPublicWatermark(button).catch(() => {});
    });
  }
}, 3000);

document.addEventListener('visibilitychange', () => {
  if (document.hidden || !state.authReady || state.publicMode) return;
  if ($('#view-project').classList.contains('active')) refreshProjectColorStatus(true);
  if ($('#view-deliveries').classList.contains('active')) loadDeliveries();
  loadNotifications();
  if ($('#view-home').classList.contains('active')) {
    loadDashboard(true);
    if (state.user?.id) loadProductivityDashboard();
    loadTasks(true);
  }
  if ($('#view-tasks').classList.contains('active')) {
    loadTasks(true);
    if (isAdmin()) loadIndexStatus(false, true);
  }
});

function setGreeting() {
  const hour = new Date().getHours();
  $('#dayGreeting').textContent = hour < 6 ? '夜深了' : hour < 12 ? '早上好' : hour < 18 ? '下午好' : '晚上好';
}

async function boot() {
  state.authReady = false;
  try {
    try {
      state.branding = await api('/api/branding');
      renderWorkspaceBranding();
    } catch {}
    const health = await api('/api/health');
    $('.service-card').classList.add('ok');
    $('#serviceStatus').textContent = '本地服务在线';
    state.bootstrapRequired = Boolean(health.bootstrap_required);
    $('#tokenAdvanced').hidden = state.bootstrapRequired;
    if (state.bootstrapRequired) {
      state.user = null;
      applyRole();
      $('#bootstrapForm').hidden = false;
      $('#loginForm').hidden = true;
      $('#tokenForm').hidden = true;
      $('#logoutButton').hidden = true;
      $('#authCloseButton').hidden = true;
      $('#authEyebrow').textContent = '首次启动';
      $('#authTitle').textContent = '设置你的管理员账号';
      $('#authDescription').textContent = '创建账号后，确认哪些文件夹要加入素材库。';
      openModal($('#tokenModal'));
      return;
    }
    $('#bootstrapForm').hidden = true;
    $('#loginForm').hidden = false;
    $('#tokenForm').hidden = false;
    $('#authCloseButton').hidden = false;
    $('#authEyebrow').textContent = '安全登录';
    // Consume the signed-out marker once. A rejected background request
    // should not lead to another automatic session check and reload loop.
    if (history.state?.signedOut) {
      history.replaceState(null, '', location.href);
      requestLogin();
      return;
    }
    state.user = await api('/api/auth/me');
    state.authReady = true;
    applyRole();
    await Promise.all([
      api('/api/branding/workspace').then(brand => {
        if (!state.authReady || !state.user) return;
        state.branding = brand;
        renderWorkspaceBranding();
      }).catch(() => {}),
      loadDashboard(),
      loadLibraries().then(() => sourceSetup.recent()),
      loadSystem(),
      loadTasks(),
      loadSearchFacets(),
      loadProjects(true),
      state.user?.id ? loadKnowledgeSpaces(false) : Promise.resolve(),
      state.user?.id ? loadProductivityDashboard() : Promise.resolve(),
      state.user?.id ? loadNotifications() : Promise.resolve(),
      state.user?.id ? loadConversations() : Promise.resolve(),
      isAdmin() ? loadIndexStatus(true) : Promise.resolve(),
    ]);
    // Hash 路由：刷新或收藏链接进入时恢复对应视图（默认仍是数据总览）
    const initialView = viewFromHash();
    if (initialView) await restoreWorkspaceLink();
  } catch (error) {
    if (error.status === 401) return;
    $('.service-card').classList.remove('ok');
    $('#serviceStatus').textContent = '连接失败';
    toast(error.message, true);
  }
}

const cleanLocation = new URL(location.href);
if (cleanLocation.searchParams.has('token')) {
  cleanLocation.searchParams.delete('token');
  history.replaceState(null, '', `${cleanLocation.pathname}${cleanLocation.search}${cleanLocation.hash}`);
}

// Cookie sessions do not emit storage events themselves. Publish only a
// revision; the receiving tab obtains credentials from its own browser.
function syncWorkspaceSession() {
  if (state.publicMode || leavingWorkspace) return;
  const token = localStorage.getItem('nasAiToken') || '';
  if (token !== state.token || localStorage.getItem(sessionRevisionKey) !== sessionRevision) reloadWorkspace();
}
window.addEventListener('storage', event => {
  if (event.key === 'nasAiToken' || event.key === sessionRevisionKey || event.key === null) syncWorkspaceSession();
});
window.addEventListener('pageshow', event => {
  if (event.persisted) syncWorkspaceSession();
});

if (state.publicMode) {
  bootPublicShare();
} else {
  setGreeting();
  boot();
}

let scopeView = null;
const scopeForm = $('#indexScopeFilter'), scopePanel = $('#indexProjectsModal');
const scopePageSize = 15;
function scopeChecked(item) {
  return scopeView.changes.get(item.id)?.exclude_ai ?? item.exclude_ai;
}
function markScope(item, checked) {
  if (checked === item.exclude_ai) scopeView.changes.delete(item.id);
  else scopeView.changes.set(item.id, {project_id:item.id, revision:item.revision, exclude_ai:checked});
}
function renderIndexScope() {
  const {items, total, excluded, offset, changes, busy} = scopeView;
  const count = changes.size, selected = items.filter(scopeChecked).length;
  $('#indexScopeSummary').textContent = '已排除 ' + excluded + ' 个项目 · 找到 ' + total + ' 个';
  $('#scopePrev').disabled = busy || !offset;
  $('#scopeNext').disabled = busy || offset + items.length >= total;
  $('#scopePage').textContent = (Math.floor(offset / scopePageSize) + 1) + ' / ' + Math.max(1, Math.ceil(total / scopePageSize));
  $('#scopeSave').disabled = busy || !count || count > 200;
  $('#scopeSave').textContent = count > 200 ? '每次最多更改 200 项' : count ? '保存 ' + count + ' 项更改' : '保存范围';
  $('#scopeReload').disabled = busy;
  $('button',scopeForm).disabled = busy;
  const all = $('#scopeSelectPage');
  all.checked = !!items.length && selected === items.length;
  all.indeterminate = selected > 0 && selected < items.length;
  all.disabled = busy || !items.length;
  $('#indexScopeList').innerHTML = items.map((item,i) =>
    '<div><label class="check-row"><input type="checkbox" data-exclude="' + i + '"' +
    (scopeChecked(item) ? ' checked' : '') + (busy ? ' disabled' : '') + '><span>' + esc(item.name) +
    '<small>#' + item.id + (item.bound ? ' · 含关联目录' : '') +
    (changes.has(item.id) ? (scopeChecked(item) ? ' · 将排除' : ' · 将恢复') : item.exclude_ai ? ' · 已排除' : ' · 允许索引') +
    '</small></span></label><button class="secondary" data-reindex="' + i + '"' +
    (busy || count || item.exclude_ai ? ' disabled' : '') + '>重建索引</button></div>'
  ).join('') || '<p class="hint">没有符合条件的项目</p>';
}
async function loadScopePage(offset=0) {
  const view = scopeView;
  if (!view || view.busy) return;
  view.busy = true;
  renderIndexScope();
  try {
    const params = new URLSearchParams({...view.filter, offset, limit:scopePageSize});
    const data = await api('/api/index/projects?' + params);
    if (view !== scopeView) return;
    Object.assign(view, data, {offset});
    $('#indexScopeList').scrollTop = 0;
  } catch(error) {
    if (view === scopeView) toast(error.message, true);
  } finally {
    view.busy = false;
    if (view === scopeView) renderIndexScope();
  }
}
$('#openIndexProjects').onclick = () => {
  scopeView = {filter:{}, items:[], excluded:0, total:0, offset:0, changes:new Map()};
  openModal(scopePanel);
  loadScopePage();
};
scopeForm.onsubmit = event => {
  event.preventDefault();
  if (scopeView.busy) return;
  scopeView.filter = {q:scopeForm.elements.q.value.trim(), excluded_only:scopeForm.elements.excluded_only.checked};
  loadScopePage();
};
scopeForm.elements.excluded_only.onchange = () => scopeForm.requestSubmit();
$('#scopePrev').onclick = () => loadScopePage(Math.max(0, scopeView.offset - scopePageSize));
$('#scopeNext').onclick = () => loadScopePage(scopeView.offset + scopePageSize);
$('#scopeReload').onclick = () => { scopeView.changes.clear(); loadScopePage(); };
$('#scopeSelectPage').onchange = event => {
  scopeView.items.forEach(item => markScope(item,event.target.checked));
  renderIndexScope();
};
$('#indexScopeList').onchange = event => {
  const i = event.target.dataset.exclude;
  if (i == null) return;
  markScope(scopeView.items[i],event.target.checked);
  renderIndexScope();
  $('#indexScopeList [data-exclude="' + i + '"]').focus({preventScroll:true});
};
async function applyScopeAction(item) {
  const view = scopeView;
  if (view.busy) return;
  const changes = [...view.changes.values()], adding = changes.filter(c=>c.exclude_ai).length;
  const agreed = await confirmDialog(item ? {
    title:'重建项目语义索引？', body:'「' + item.name + '」的可用素材将重新分析，长文档从第一页开始。不会改动原件。', confirmText:'确认重建'
  } : {
    title:'更新 AI 索引范围？', body:'新增排除 ' + adding + ' 个项目，恢复 ' + (changes.length-adding) +
      ' 个项目。此设置影响所有成员和共用的文件，不更改项目访问权限。已生成的描述或备份不会被抹除。', confirmText:'确认保存'
  });
  if (!agreed || scopeView !== view) return;
  view.busy = true;
  renderIndexScope();
  try {
    const result = item ? await api('/api/index/projects/' + item.id + '/reset', {method:'POST', body:JSON.stringify({revision:item.revision})})
      : await api('/api/index/projects', {method:'PATCH',body:JSON.stringify({changes})});
    if (scopeView !== view) return;
    view.changes.clear();
    toast(item ? (result.files ? result.files + ' 份素材将按索引策略处理' : '没有符合条件的素材') : '已更新 ' + result.updated + ' 个项目');
    view.busy = false;
    await loadScopePage(item ? view.offset : 0);
    await loadIndexStatus();
  } catch(error) {
    if (scopeView === view) toast(error.message, true);
  } finally {
    view.busy = false;
    if (view === scopeView) renderIndexScope();
  }
}
$('#scopeSave').onclick = () => applyScopeAction();
$('#indexScopeList').onclick = event => {
  const button = event.target.closest('[data-reindex]');
  if (button && !button.disabled) applyScopeAction(scopeView.items[button.dataset.reindex]);
};

function renderMultimodal(data,refresh=false) {
  const panel=$('#multimodalPanel');panel.hidden=!data?.enabled;if(!data?.enabled)return;
  const labels={running:'正在处理',indexing:'正在处理',waiting:'等待新素材',paused:'已暂停',scheduled:'等待处理窗口',interactive:'优先响应查询',low_memory:'等待可用内存',low_swap:'等待可用资源'};
  const indexWarning = !data.worker_alive || (data.queue_complete && data.terminal_errors)
    || ['low_memory', 'low_swap'].includes(data.worker_status);
  $('#multimodalBadge').classList.toggle('warning', Boolean(indexWarning));
  $('#multimodalBadge').classList.toggle('muted', !indexWarning && ['paused','scheduled'].includes(data.worker_status));
  $('#multimodalBadge').textContent=data.worker_alive?(data.queue_complete&&data.terminal_errors?'队列已结束 · 有失败待检查':labels[data.worker_status]||'在线'):'索引服务离线';
  $('#multimodalSummary').innerHTML=[
    indexSummaryItem('已完成',`${fmtCount(data.indexed_files)} / ${fmtCount(data.total_media)}`,fmtPercent(data.total_media?data.indexed_files/data.total_media*100:0)),
    indexSummaryItem('待处理',fmtCount(data.processable_pending_files??data.pending_files),`${fmtCount(data.indexed_points)} 个可检索片段`),
    indexSummaryItem('预计剩余',data.queue_complete?'队列已结束':fmtEta(data.eta_seconds),`近 1 小时处理 ${fmtCount(data.files_per_hour)} 个`),
    indexSummaryItem('失败素材',fmtCount(data.errors),`人工检查 ${fmtCount(data.terminal_errors)} · 部分覆盖 ${fmtCount(data.partial_files)}`),
  ].join('');
  $('#toggleMultimodal').textContent=data.policy?.paused?'继续索引':'暂停索引';
  $('#retryMultimodal').disabled=!data.errors;
  $('#multimodalErrors').innerHTML=(data.document_progress||[]).map(x=>`<p><button class="secondary" data-file="${x.file_id}">${esc(x.name)}</button> 已保存 ${fmtCount(x.pages)} / ${fmtCount(x.total)} 页</p>`).join('')
    +(data.error_files||[]).map(x=>`<p><button class="secondary" data-file="${x.file_id}">查看失败素材 ${x.file_id}</button> ${esc(x.action||'查看失败原因后单独重试')}${isAdmin()?` <button class="secondary" data-mm-retry="${x.file_id}">单独重试</button>`:''}</p>`).join('')
    +(data.warning_files||[]).map(x=>`<p><button class="secondary" data-file="${x.file_id}">查看部分覆盖素材 ${x.file_id}</button> ${esc(x.warning)}</p>`).join('');
  if(refresh||!state.mmPolicyLoaded){
    const form=$('#multimodalPolicyForm');for(const name of ['mode','start_hour','end_hour','order','batch_size'])form.elements[name].value=data.policy[name];state.mmPolicyLoaded=true;
  }
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-mm-retry]');if(!button)return;
 button.disabled=true;
 try{await api(`/api/index/multimodal/${button.dataset.mmRetry}/retry`,{method:'POST'});toast('该素材已加入重试队列');await loadIndexStatus(true);}
 catch(error){toast(error.message,true);}
 finally{button.disabled=false;}
});
$('#multimodalPolicyForm').addEventListener('submit',async event=>{
 event.preventDefault();const form=event.currentTarget;const values={...state.indexStatus.multimodal.policy};
 for(const name of ['mode','start_hour','end_hour','order','batch_size'])values[name]=['mode','order'].includes(name)?form.elements[name].value:Number(form.elements[name].value);
 try{await api('/api/index/multimodal/policy',{method:'PUT',body:JSON.stringify(values)});toast('素材索引策略已保存');await loadIndexStatus(true);}catch(error){toast(error.message,true)}
});
$('#showScanHistory').addEventListener('change',()=>loadTasks());
$('#jumpToTasks').addEventListener('click', () => {
  const title = $('#taskLogTitle');
  title.focus({preventScroll: true});
  title.scrollIntoView({block: 'start'});
});
let visualImage=null,visualFile=null,visualUrl='',visualCrop=null,visualAnchor=null;
function drawVisualReference(){
 const canvas=$('#visualCanvas'),ctx=canvas.getContext('2d');ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(visualImage,0,0,canvas.width,canvas.height);
 if(visualCrop){const [l,t,r,b]=visualCrop;ctx.fillStyle='rgba(0,0,0,.15)';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(visualImage,l*visualImage.width,t*visualImage.height,(r-l)*visualImage.width,(b-t)*visualImage.height,l*canvas.width,t*canvas.height,(r-l)*canvas.width,(b-t)*canvas.height);ctx.strokeStyle='#2563eb';ctx.lineWidth=3;ctx.strokeRect(l*canvas.width,t*canvas.height,(r-l)*canvas.width,(b-t)*canvas.height);}
}
function clearVisualInput() {
  if (visualUrl) URL.revokeObjectURL(visualUrl);
  visualUrl = '';
  visualImage = visualFile = visualCrop = visualAnchor = null;
  $('#visualReference').value = '';
  $('#visualCanvas').hidden = true;
  $('#submitVisualSearch').disabled = true;
  $('#visualDrop').classList.remove('dragging');
}
function chooseReference(file) {
  clearVisualInput();
  if (!file || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) return toast('请选择 JPEG、PNG 或 WebP 图片', true);
  if (file.size > 20 * 1024 * 1024) return toast('参考图片最大 20 MB', true);
  const url = visualUrl = URL.createObjectURL(file);
  const image = new Image();
  image.onload = () => {
    if (visualUrl !== url) return;
    if (image.width * image.height > 40000000) {
      clearVisualInput();
      return toast('参考图片超过 4000 万像素，请缩小后重试', true);
    }
    visualImage = image;
    visualFile = file;
    const canvas = $('#visualCanvas');
    const scale = Math.min(1, 800 / image.width, 420 / image.height);
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    canvas.hidden = false;
    drawVisualReference();
    $('#submitVisualSearch').disabled = false;
  };
  image.onerror = () => {
    if (visualUrl !== url) return;
    clearVisualInput();
    toast('无法打开参考图片', true);
  };
  image.src = url;
}
$('#visualDrop').onclick = () => $('#visualReference').click();
$('#visualReference').onchange = event => chooseReference(event.target.files[0]);
$('#imageSearchModal').ondragover = event => {
  event.preventDefault();
  $('#visualDrop').classList.add('dragging');
};
$('#imageSearchModal').ondragleave = event => {
  if (!event.currentTarget.contains(event.relatedTarget)) $('#visualDrop').classList.remove('dragging');
};
$('#imageSearchModal').ondrop = event => {
  event.preventDefault();
  event.stopPropagation();
  chooseReference(event.dataTransfer.files[0]);
};
function openReferencePicker(fromHome = false) {
  $('#imageSearchModal').fromHome = fromHome;
  $('#visualKind').value = !fromHome && ['image', 'video', 'document'].includes(state.kind) ? state.kind : 'visual';
  updateVisualProjects($('#visualProject'), fromHome ? '' : $('#visualProjectFilter').value);
  openModal($('#imageSearchModal'));
}

// Keep text paste native. Only an explicit search field or the picker accepts an image.
function previewSearchImage(form, file) {
  openReferencePicker(!form.contains($('#mainSearchInput')));
  chooseReference(file);
}
document.addEventListener('paste', event => {
  const file = Array.from(event.clipboardData?.files || []).find(item => item.type.startsWith('image/'));
  if (!file) return;
  if ($('#imageSearchModal').classList.contains('open')) {
    event.preventDefault();
    return chooseReference(file);
  }
  const form = event.target.closest?.('[data-search-form]');
  if (!form || modalStack.length) return;
  event.preventDefault();
  previewSearchImage(form, file);
});
for (const form of $$('[data-search-form]')) {
  form.addEventListener('dragover', event => {
    if (!event.dataTransfer?.types.includes('Files') || modalStack.length) return;
    event.preventDefault();
    form.classList.add('reference-over');
  });
  form.addEventListener('dragleave', event => {
    if (!form.contains(event.relatedTarget)) form.classList.remove('reference-over');
  });
  form.addEventListener('drop', event => {
    form.classList.remove('reference-over');
    const files = event.dataTransfer?.files;
    if (!files?.length || modalStack.length) return;
    event.preventDefault();
    event.stopPropagation();
    if (files.length !== 1) return toast('请一次拖入一张参考图片', true);
    previewSearchImage(form, files[0]);
  });
}

async function updateVisualProjects(select, current) {
  function populate(projects) {
    const options = [new Option('不限项目', '')];
    for (const item of projects) {
      if (!item.exclude_ai) options.push(new Option(item.name, String(item.id)));
    }
    if (current && !options.some(item => item.value === current)) {
      options.push(new Option('已选项目（当前版本）', current));
    }
    select.replaceChildren(...options);
    select.value = current;
  }
  populate([]);
  const request = Symbol();
  select.projectRequest = request;
  const token = state.token;
  try {
    const items = await api('/api/projects');
    if (token === state.token && request === select.projectRequest && select.value === current) {
      populate(items);
      select.projectsUpdated = Date.now();
      if (current && select.id === 'visualProjectFilter') renderWorkbenchFilters('search');
    }
  } catch (error) {
    if (token === state.token && request === select.projectRequest) {
      select.projectRequest = null;
      toast(error.message, true);
    }
  }
}
$('#searchScene').onclick = () => selectTextMode(true);
$('#searchMixed').onclick = $('#clearVisualSearch').onclick = () => selectTextMode(false);
$('#searchProjectScene').onclick = () => {
  if (!state.currentProject || state.projectDetails?.nas?.exclude_ai) return;
  const form = $('#projectAssetSearch');
  const query = readProjectAssetFilters();
  if (!query) return;
  const rules = currentProjectRules(query);
  clearCriteria();
  const kind = $('#projectKindFilter').value;
  restoreMediaValues('search', rules);
  // The description becomes the AI query. Media criteria remain individually editable.
  for (const key of ['query', 'kind', ...Object.keys(mediaValues('search'))]) delete rules[key];
  if (Object.keys(rules).length) state.projectSearchRules = rules;
  if (['image','video','document'].includes(kind)) state.kind = kind;
  updateVisualProjects($('#visualProjectFilter'), String(state.currentProject.id));
  showView('search');
  selectTextMode(true, form.elements.q.value);
};
$('#returnToSearchProject').onclick = () => {
  const id = Number($('#visualProjectFilter').value);
  if (id) openProject(id);
};
$('#clearProjectRules').onclick = () => $('#visualProjectFilter').dispatchEvent(new Event('change'));
$('#minimumMatch').onchange = $('#visualProjectFilter').onchange = event => {
  if (event.target.id === 'visualProjectFilter') state.projectSearchRules = null;
  syncSearchControls();
  if (state.visualQuery) return refreshVisualSearch();
  if (state.searchQuery || !state.sceneSearch) runSearch($('#mainSearchInput').value);
};
function clearInspectorForVisualSearch() {
  cancelInspectorClick();
  state.inspectorSeq++;
  state.inspectorFileId = null;
  setInspectorOpen($('#searchWorkbench'), false);
  $('#searchWorkbench .wb-inspector').replaceChildren();
}
function refreshVisualSearch(append = false) {
  const query = state.visualQuery;
  if (!query) return;
  return runVisualSearch(query.file, {...query, project: $('#visualProjectFilter').value, kind: state.kind || 'visual'}, append);
}
function visualPoint(event){const r=$('#visualCanvas').getBoundingClientRect();return [Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))]}
$('#visualCanvas').addEventListener('pointerdown',event=>{visualAnchor=visualPoint(event);event.currentTarget.setPointerCapture(event.pointerId)});
$('#visualCanvas').addEventListener('pointermove',event=>{if(!visualAnchor)return;const p=visualPoint(event);visualCrop=[Math.min(p[0],visualAnchor[0]),Math.min(p[1],visualAnchor[1]),Math.max(p[0],visualAnchor[0]),Math.max(p[1],visualAnchor[1])];drawVisualReference()});
$('#visualCanvas').addEventListener('pointerup',()=>{visualAnchor=null;if(visualCrop&&(visualCrop[2]-visualCrop[0]<.01||visualCrop[3]-visualCrop[1]<.01))visualCrop=null;drawVisualReference()});
$('#resetVisualCrop').addEventListener('click',()=>{visualCrop=null;if(visualImage)drawVisualReference()});
async function runVisualSearch(file, {crop = null, kind = 'visual', project = $('#visualProjectFilter').value,
    label = '以图搜图', sourceId = null, page = null} = {}, append = false) {
  if (!append) {
    resetSearchResults();
    state.sceneSearch = false;
    state.visualQuery = {file, crop, label, project, sourceId, page};
    state.kind = kind === 'visual' ? '' : kind;
    const picker = $('#visualProjectFilter');
    if (picker.value !== project) {
      state.projectSearchRules = null;
      updateVisualProjects(picker, project);
    }
    syncSearchControls();
    showView('search');
    $('#mainSearchInput').value = label;
    $('#searchSummary').textContent = '正在检索相似素材…';
    $('#searchResults').innerHTML = '<div class="empty-state"><b>正在比较已索引的素材…</b></div>';
  }
  const sequence = ++state.searchSequence;
  const params = searchFilterParams();
  params.set('kind', kind);
  params.set('limit', '20');
  params.set('offset', String(state.searchOffset));
  if (crop) for (const [index, key] of ['left','top','right','bottom'].entries()) params.set(key, crop[index]);
  if (page) params.set('page', String(page));
  $('#searchMore').disabled = true;
  try {
    const data = sourceId
      ? await api(`/api/files/${sourceId}/visual-similar?${params}`)
      : await api('/api/search/image?' + params, {method: 'POST', headers: {'Content-Type': file.type || 'application/octet-stream'}, body: file});
    if (sequence === state.searchSequence) renderSearchResults(data, append);
  } catch (error) {
    if (sequence === state.searchSequence) searchError(error, append);
  }
}

$('#submitVisualSearch').addEventListener('click', () => {
  if (!visualFile) return;
  const file = visualFile, crop = visualCrop, kind = $('#visualKind').value;
  if ($('#imageSearchModal').fromHome) clearCriteria();
  closeModal($('#imageSearchModal'));
  runVisualSearch(file, {crop, kind, project: $('#visualProject').value});
});

async function searchDisplayedFrame(video, close) {
  if (!video || video.readyState < 2 || video.seeking || !video.videoWidth) {
    return toast('画面还在载入，请等播放器停在目标画面后再试', true);
  }
  video.pause();
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 960 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    const frame = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .88));
    if (!frame) throw new Error('无法读取当前画面');
    close();
    prepareVisualSearch();
    await runVisualSearch(frame, {kind: state.kind || 'visual', label: '用当前帧找相似画面'});
  } catch (error) { toast(error.message, true); }
}

async function searchFromFileViewer() {
  const file = state.currentFile;
  if (!file) return;
  if (hasFileEdits()) {
    const discard = await confirmDialog({
      title: '放弃未保存的修改？', body: '查找相似素材会关闭预览，取消可继续编辑。', danger: true, confirmText: '放弃并查找',
    });
    if (!discard || state.currentFile !== file || modalStack.at(-1)?.modal !== $('#fileModal')) return;
  }
  if (file.kind === 'video') return searchDisplayedFrame($('#filePreview video'), closeFileViewer);
  closeFileViewer();
  return runSimilarSearch(file.id, file.name);
}
$('#searchFileFrame').addEventListener('click', searchFromFileViewer);
$('#searchFileSimilar').addEventListener('click', searchFromFileViewer);
$('#searchReviewFrame').addEventListener('click', () =>
  searchDisplayedFrame($('#reviewCanvas video'), closeReview));
async function openClipModal(fileId,moment=0){
 try{const file=await api(`/api/files/${fileId}`);if(file.kind!=='video')return;const form=$('#clipForm');const duration=Number(file.duration||0);form.elements.file_id.value=fileId;form.elements.start.value=Math.max(0,Number(moment)-3).toFixed(2);form.elements.end.value=Math.min(duration,Number(form.elements.start.value)+20).toFixed(2);form.elements.end.max=duration;openModal($('#clipModal'));}catch(error){toast(error.message,true)}
}
$('#clipForm').addEventListener('submit',async event=>{
 event.preventDefault();const form=event.currentTarget;
 try{await api(`/api/files/${form.elements.file_id.value}/clips`,{method:'POST',body:JSON.stringify({start:Number(form.elements.start.value),end:Number(form.elements.end.value)})});closeModal($('#clipModal'));toast('片段导出已加入任务中心，完成后可下载');await loadTasks();}catch(error){toast(error.message,true)}
});
async function loadRecovery(){
 if(!isAdmin())return;
 try{const data=await api('/api/operations/recovery');$('#externalNotifyStatus').classList.toggle('muted', !data.notifications.configured);$('#externalNotifyStatus').textContent=data.notifications.configured?'外部通知已启用':'外部通知未配置';$('#recoveryList').innerHTML=data.items.length?data.items.map(item=>`<div class="snapshot-row"><span>${icon('backup')}</span><div><b>${esc(item.name)}</b><small>${fmtBytes(item.bytes)} · ${fmtTime(item.created_at)} · ${item.verified?'已校验':'需要校验'}</small></div><button class="secondary" data-recovery-verify="${esc(item.name)}">校验</button><button class="secondary" data-recovery-download="${esc(item.name)}">下载</button></div>`).join(''):(data.multimodal_enabled?'<div class="empty-state compact"><b>尚无完整恢复包</b><p>点击立即备份，或等待自动备份。</p></div>':'<p class="hint">轻量模式保存数据库。启用素材语义检索后，备份还会包含双索引恢复包。</p>');}catch(error){toast(error.message,true)}
}


async function loadIntegrationKeys() {
  const keys = await api('/api/integrations/keys');
  $('#integrationKeyLibraries').innerHTML = state.libraries.filter(x => x.enabled).map(x => `<label><input type="checkbox" name="library_ids" value="${x.id}"><span>${esc(x.name)}</span></label>`).join('');
  $('#integrationKeyList').innerHTML = keys.map(x => `<article class="user-card integration-key-card"><div class="user-card-main"><h3>${esc(x.name)}</h3><p>${esc(x.token_prefix)} · ${x.active ? '生效中' : '已失效'}</p><small>${esc(x.library_ids.map(id => state.libraries.find(l => l.id === id)?.name || '已删除').join('、'))} · ${x.expires_at ? esc(fmtTime(x.expires_at)) + '到期' : '直到撤销'}</small></div>${x.active ? `<button class="danger" data-revoke-integration="${x.id}">撤销</button>` : ''}</article>`).join('') || '<p class="hint">尚未创建集成密钥</p>';
}
$('#integrationKeyForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('button');
  const ids = Array.from(form.querySelectorAll('[name="library_ids"]:checked'), x => Number(x.value));
  if (!ids.length) return toast('至少选择一个资料来源', true);
  button.disabled = true;
  try {
    const result = await api('/api/integrations/keys', {method:'POST', body:JSON.stringify({name:form.elements.name.value, library_ids:ids, expires_days:form.elements.expires_days.value ? Number(form.elements.expires_days.value) : null})});
    $('#integrationKeyValue').value = result.token;
    openModal($('#integrationKeyModal'));
    await loadIntegrationKeys();
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});
document.addEventListener('click', async event => {
  const revoke = event.target.closest('[data-revoke-integration]');
  if (revoke) {
    if (!await confirmDialog({title:'撤销集成密钥', body:'该应用将无法继续访问素材。', danger:true, confirmText:'撤销'})) return;
    try { await api('/api/integrations/keys/' + revoke.dataset.revokeIntegration, {method:'DELETE'}); await loadIntegrationKeys(); toast('密钥已撤销'); }
    catch (error) { toast(error.message, true); }
  }
  if (event.target.closest('#copyIntegrationKey')) {
    try { await navigator.clipboard.writeText($('#integrationKeyValue').value); toast('已复制'); }
    catch { $('#integrationKeyValue').select(); toast('请手动复制选中的密钥'); }
  }
});

$("#userProjectsSearchForm").addEventListener("submit", event => { event.preventDefault(); loadUserProjects(); });
