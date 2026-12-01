/* 统一错题本页面：闯关游戏错题与作业批改错题分开展示，支持学生版 / 教师版 Word 导出。 */
'use strict';

var wrongBookState = {
  studentId: '',
  students: [],
  detail: null,
  tab: 'game',
  range: 'all',
  // 闯关错题排序：number = 按稳定题号（导出/纸面顺序），time = 今天/昨天/更早。
  // 默认「最新优先」：进错题本先看到最近做错的题；要按纸面题号打印时再切「按题号」。
  gameOrder: 'time',
  // 三类错题各自的勾选集合：闯关的同一份勾选既用于「选入今日练习」也用于批量删除。
  picked: new Set(),
  pickedHomework: new Set(),
  pickedHandout: new Set(),
  busy: false,
  requestSeq: 0,
  // 从「新建讲义 → 错题复习」跳过来时的挑题模式：勾完带着题号返回讲义页。
  pickMode: false,
  issueReports: new Map(),
  issueReportTarget: null,
  issueReportSaving: false,
  finished: null,
  finishedAvailable: false,
  finishedNotice: '',
};

var WRONG_BOOK_GROUPS = [
  { key: 'today', label: '今天' },
  { key: 'yesterday', label: '昨天' },
  { key: 'earlier', label: '更早' },
  { key: 'mastered', label: '已掌握' },
];

var WRONG_BOOK_RANGES = [
  { key: 'all', label: '全部时间' },
  { key: 'today', label: '今天' },
  { key: 'yesterday', label: '昨天' },
  { key: 'week', label: '本周' },
  { key: 'two_weeks', label: '近两周' },
  { key: 'month', label: '近一月' },
];

var BEIJING_OFFSET_MS = 8 * 60 * 60 * 1000;

function beijingTodayString() {
  return new Date(Date.now() + BEIJING_OFFSET_MS).toISOString().slice(0, 10);
}

function beijingDateOfInstant(value) {
  var text = String(value || '').trim();
  if (!text) return '';
  var time = Date.parse(text);
  if (isNaN(time)) return text.slice(0, 10);
  return new Date(time + BEIJING_OFFSET_MS).toISOString().slice(0, 10);
}

function shiftDateString(dateText, days) {
  var parts = String(dateText || '').split('-');
  if (parts.length !== 3) return dateText;
  var base = Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  if (isNaN(base)) return dateText;
  return new Date(base + days * 86400000).toISOString().slice(0, 10);
}

function weekdayOfDate(dateText) {
  var parts = String(dateText || '').split('-');
  return new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]))).getUTCDay();
}

// 「按时间」排序值：优先用毫秒级的最近作答时间，旧数据只有日期时退回日期。
function wrongItemTimeValue(item) {
  var stamp = Number(item && item.last_wrong_at);
  if (stamp > 0) return stamp;
  var date = String((item && item.last_wrong_date) || '').slice(0, 10);
  var parsed = Date.parse(date + 'T00:00:00+08:00');
  return isNaN(parsed) ? 0 : parsed;
}

function sortWrongItemsNewestFirst(items) {
  return (items || []).slice().sort(function (left, right) {
    var diff = wrongItemTimeValue(right) - wrongItemTimeValue(left);
    if (diff) return diff;
    return String(right.wrong_key || '').localeCompare(String(left.wrong_key || ''));
  });
}

function wrongBookRangeLabel(rangeKey) {
  var hit = WRONG_BOOK_RANGES.find(function (item) {
    return item.key === rangeKey;
  });
  return hit ? hit.label : WRONG_BOOK_RANGES[0].label;
}

function rangeStartDate(rangeKey) {
  var key = String(rangeKey || 'all');
  var today = beijingTodayString();
  if (key === 'today') return today;
  if (key === 'yesterday') return shiftDateString(today, -1);
  if (key === 'week') return shiftDateString(today, -((weekdayOfDate(today) + 6) % 7));
  if (key === 'two_weeks') return shiftDateString(today, -13);
  if (key === 'month') return shiftDateString(today, -29);
  return '';
}

function dateWithinRange(dateText, startDate, endDate) {
  if (!startDate) return true;
  var text = String(dateText || '').slice(0, 10);
  return !!text && text >= startDate && text <= endDate;
}

function esc(value) {
  return String(value === null || value === undefined ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function wrongBookToken() {
  return window.__localToken || '';
}

async function wrongBookApi(path, options) {
  var init = options || {};
  var headers = Object.assign({ 'X-Local-Token': wrongBookToken() }, init.headers || {});
  var response = await fetch(path, Object.assign({}, init, { headers: headers }));
  if (!response.ok) {
    var message = '请求失败（' + response.status + '）';
    try {
      var payload = await response.json();
      if (payload && payload.detail) {
        message = typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail);
      }
    } catch (error) {
      /* 保留默认提示 */
    }
    throw new Error(message);
  }
  return response;
}

function normalizeWrongBookQuestionId(value) {
  var text = String(value === null || value === undefined ? '' : value).trim();
  if (text.indexOf('question-') === 0) text = text.slice('question-'.length);
  var id = Number(text);
  return Number.isInteger(id) && id > 0 ? id : 0;
}

var WRONG_BOOK_PANEL_IDS = {
  game: 'gameItems',
  homework: 'homeworkItems',
  handout: 'handoutItems',
};

var WRONG_BOOK_PICK_LABELS = {
  game: '闯关游戏',
  homework: '作业批改',
  handout: '课中讲义',
};

// 挑题模式最多带回讲义的题数（与讲义页 WRONG_REVIEW_MAX 一致），存储键也与讲义页共用。
var WRONG_PICK_MAX = 12;
var WRONG_PICK_STORAGE_KEY = 'handout_wrong_review_pick';

function pickedSetFor(source) {
  if (source === 'homework') return wrongBookState.pickedHomework;
  if (source === 'handout') return wrongBookState.pickedHandout;
  return wrongBookState.picked;
}

function panelHostFor(source) {
  var id = WRONG_BOOK_PANEL_IDS[source];
  return id ? document.getElementById(id) : null;
}

function pickCheckboxHtml(source, key) {
  var text = String(key === null || key === undefined ? '' : key).trim();
  if (!text) return '';
  var checked = pickedSetFor(source).has(text) ? ' checked' : '';
  return '<input type="checkbox" class="wrong-pick" data-pick-source="' + esc(source) + '"' +
    ' value="' + esc(text) + '" aria-label="勾选这道错题"' + checked + '>';
}

// 批量删除按钮文案随勾选数量变化；数量为 0 时禁用，避免误触。
function updateBatchControls(source) {
  var set = pickedSetFor(source);
  var count = set.size;
  var button = document.querySelector('[data-batch-delete="' + source + '"]');
  if (button) {
    button.textContent = count ? '删除选中（' + count + '）' : '删除选中';
    button.disabled = !count || wrongBookState.busy;
  }
  var host = panelHostFor(source);
  var boxes = host ? host.querySelectorAll('.wrong-pick') : [];
  var allChecked = boxes.length > 0;
  Array.prototype.forEach.call(boxes, function (box) {
    if (!box.checked) allChecked = false;
  });
  var selectAll = document.querySelector('[data-select-all="' + source + '"]');
  if (selectAll) {
    selectAll.textContent = allChecked ? '取消全选' : '全选';
    selectAll.disabled = boxes.length === 0;
  }
  updateExportButtons(source, count);
}

// 勾选数量直接写进导出按钮：老师点之前就知道这次导出的是全部还是只导勾选的几道。
function exportButtonBaseLabel(version) {
  return version === 'student' ? '学生版 Word' : '教师版 Word';
}

function updateExportButtons(source, count) {
  var picked = Number(count) || 0;
  Array.prototype.forEach.call(
    document.querySelectorAll('[data-export-source="' + source + '"]'),
    function (button) {
      var base = exportButtonBaseLabel(button.dataset.exportVersion);
      button.textContent = picked ? base + '（已选 ' + picked + ' 道）' : base;
      button.title = picked
        ? '只导出勾选的 ' + picked + ' 道题；清空勾选即恢复导出全部'
        : '没勾选任何题：导出当前来源的全部错题；勾选后只导出勾选的题';
    }
  );
}

function toggleSelectAll(source) {
  var host = panelHostFor(source);
  if (!host) return;
  var set = pickedSetFor(source);
  var boxes = Array.prototype.slice.call(host.querySelectorAll('.wrong-pick'));
  if (!boxes.length) return;
  var allChecked = boxes.every(function (box) { return box.checked; });
  boxes.forEach(function (box) {
    box.checked = !allChecked;
    if (box.checked) set.add(String(box.value));
    else set.delete(String(box.value));
  });
  updatePickedState();
}

function issueReportsFor(questionId) {
  return wrongBookState.issueReports.get(normalizeWrongBookQuestionId(questionId)) || [];
}

async function loadIssueReports() {
  try {
    var response = await wrongBookApi('/api/question-issue-reports?status=open&limit=500');
    var payload = await response.json();
    var items = Array.isArray(payload.items) ? payload.items : [];
    var grouped = new Map();
    items.forEach(function (item) {
      var questionId = Number(item && item.question_id);
      if (!questionId) return;
      if (!grouped.has(questionId)) grouped.set(questionId, []);
      grouped.get(questionId).push(item);
    });
    wrongBookState.issueReports = grouped;
  } catch (error) {
    // 报错列表读取失败不能拖垮错题本主流程。
    wrongBookState.issueReports = new Map();
  }
}

function issueReportButtonHtml(questionId) {
  var id = Number(questionId);
  if (!id) return '';
  var reports = issueReportsFor(id);
  var on = reports.length > 0;
  var types = reports.map(function (report) {
    return String((report && report.report_type_label) || '问题');
  }).filter(Boolean).join('、');
  return '<button type="button" class="link-report' + (on ? ' reported' : '') + '"' +
    ' data-report-question="' + esc(id) + '"' +
    ' title="' + esc(on ? '已报错：' + types + '。再点可补充另一类问题' : '打印或内容有问题？报给题库处理') + '">' +
    esc(on ? '已报错 ' + reports.length : '报错') +
    '</button>';
}

function openIssueReportDialog(questionId, contextLabel) {
  var id = Number(questionId);
  if (!id) return;
  wrongBookState.issueReportTarget = { questionId: id, contextLabel: String(contextLabel || '') };
  var existing = issueReportsFor(id);
  var hint = '#' + id;
  if (existing.length) {
    hint += ' · 已有 ' + existing.length + ' 条待处理报错：' +
      existing.map(function (report) { return report.report_type_label || '问题'; }).join('、');
  }
  var questionNode = document.getElementById('issueReportQuestion');
  if (questionNode) questionNode.textContent = hint;
  var typeNode = document.getElementById('issueReportType');
  if (typeNode) typeNode.value = 'print_garbled';
  var noteNode = document.getElementById('issueReportNote');
  if (noteNode) noteNode.value = '';
  var modal = document.getElementById('issueReportModal');
  if (modal) modal.hidden = false;
  if (noteNode) noteNode.focus();
}

function closeIssueReportDialog() {
  var modal = document.getElementById('issueReportModal');
  if (modal) modal.hidden = true;
  wrongBookState.issueReportTarget = null;
}

async function submitIssueReport() {
  var target = wrongBookState.issueReportTarget;
  if (!target || wrongBookState.issueReportSaving) return;
  var typeNode = document.getElementById('issueReportType');
  var noteNode = document.getElementById('issueReportNote');
  var button = document.getElementById('btnIssueReportSave');
  wrongBookState.issueReportSaving = true;
  if (button) {
    button.disabled = true;
    button.textContent = '提交中…';
  }
  try {
    var response = await wrongBookApi('/api/question-issue-reports', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question_id: target.questionId,
        module: 'wrong_book',
        report_type: typeNode ? typeNode.value : 'print_garbled',
        description: noteNode ? noteNode.value.trim() : '',
        context_id: String(wrongBookState.studentId || ''),
        context_label: target.contextLabel,
      }),
    });
    var payload = await response.json();
    var item = payload && payload.item;
    if (item) {
      var reports = issueReportsFor(target.questionId).slice();
      var exists = reports.some(function (report) {
        return String(report.report_id) === String(item.report_id);
      });
      if (!exists) reports.unshift(item);
      wrongBookState.issueReports.set(Number(target.questionId), reports);
    }
    closeIssueReportDialog();
    renderDetail();
    setStatus(payload && payload.created
      ? '已报错，可在题库模块一的「打印报错题」里处理'
      : '该题已有同类待处理报错，已保留原记录');
    showError('');
  } catch (error) {
    showError(error.message || '提交报错失败');
  } finally {
    wrongBookState.issueReportSaving = false;
    if (button) {
      button.disabled = false;
      button.textContent = '提交报错';
    }
  }
}

// ---------------------------------------------------------------------------
// 题下笔记：直接复用 /static/js/question-note.js（文字笔记 + 手写笔记 + 历史笔记）
// 数据仍写 handout_notes（/api/handout/notes），与备课台、组卷共用同一份题目笔记。
// ---------------------------------------------------------------------------
var wrongBookNoteTargets = new Map(); // qid -> [{ host, capture }]
var wrongBookNoteRestore = [];        // DOM 重绘后仍要恢复的展开笔记

function questionNoteAvailable() {
  return Boolean(window.QuestionNote);
}

function noteButtonHtml(questionId) {
  var id = normalizeWrongBookQuestionId(questionId);
  if (!id || !questionNoteAvailable()) return '';
  var isOpen = window.QuestionNote.isOpen(id);
  var hasDraft = window.QuestionNote.hasDraft(id);
  return '<button type="button" class="link-note"' +
    ' data-wrong-note="1" data-note-question="' + esc(id) + '"' +
    ' aria-expanded="' + (isOpen ? 'true' : 'false') + '"' +
    ' title="' + esc(isOpen ? '收起这道题的笔记' : '为这道题写文字 / 手写笔记') + '">' +
    '<i class="fa-solid fa-pen-to-square" aria-hidden="true"></i>' +
    '<span data-note-label>' + (isOpen ? '收起笔记' : '写笔记') + '</span>' +
    '<span class="link-note-dot" data-note-dot' + (hasDraft ? '' : ' hidden') +
    ' title="有未保存的笔记内容"></span>' +
    '</button>';
}

function createNoteMount(questionId) {
  var qid = normalizeWrongBookQuestionId(questionId);
  var capture = document.createElement('div');
  capture.className = 'wrong-note-capture';
  var host = null;
  if (qid && questionNoteAvailable()) {
    host = document.createElement('div');
    host.className = 'wrong-note-host';
    var targets = wrongBookNoteTargets.get(qid);
    if (!targets) {
      targets = [];
      wrongBookNoteTargets.set(qid, targets);
    }
    targets.push({ host: host, capture: capture });
  }
  return { capture: capture, host: host };
}

function syncWrongBookNoteButtons(questionId) {
  var qid = normalizeWrongBookQuestionId(questionId);
  if (!qid) return;
  var isOpen = questionNoteAvailable() && window.QuestionNote.isOpen(qid);
  var hasDraft = questionNoteAvailable() && window.QuestionNote.hasDraft(qid);
  Array.prototype.forEach.call(document.querySelectorAll('[data-wrong-note]'), function (button) {
    if (normalizeWrongBookQuestionId(button.dataset.noteQuestion) !== qid) return;
    button.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    button.title = isOpen ? '收起这道题的笔记' : '为这道题写文字 / 手写笔记';
    var label = button.querySelector('[data-note-label]');
    if (label) label.textContent = isOpen ? '收起笔记' : '写笔记';
    var dot = button.querySelector('[data-note-dot]');
    if (dot) dot.hidden = !hasDraft;
  });
}

function openWrongBookNote(questionId, target, options) {
  if (!questionNoteAvailable() || !target || !target.host) return null;
  var qid = normalizeWrongBookQuestionId(questionId);
  if (!qid) return null;
  var opts = options || {};
  var studentId = Number(wrongBookState.studentId || 0) || null;
  var state = window.QuestionNote.open({
    questionId: qid,
    label: '题库 #' + qid,
    host: target.host,
    captureEl: target.capture || null,
    studentId: studentId,
    kind: 'wrong_book',
    tabStorageKey: 'wrongBookNoteTab',
    penOnlyStorageKey: 'wrongBookPenOnly',
    defaultTab: 'text',
    exclusive: true,
    restore: opts.restore === true,
    onSaved: function () { syncWrongBookNoteButtons(qid); },
    onClosed: function () { syncWrongBookNoteButtons(qid); },
  });
  syncWrongBookNoteButtons(qid);
  return state;
}

function toggleWrongBookNote(button) {
  var qid = normalizeWrongBookQuestionId(button.dataset.noteQuestion);
  var card = button.closest('.card');
  if (!qid || !card || !questionNoteAvailable()) return;
  if (window.QuestionNote.isOpen(qid)) {
    window.QuestionNote.close(qid);
    syncWrongBookNoteButtons(qid);
    return;
  }
  var host = card.querySelector('.wrong-note-host');
  var capture = card.querySelector('.wrong-note-capture');
  if (!host) return;
  openWrongBookNote(qid, { host: host, capture: capture });
}

function handleNoteButtonClick(event) {
  var button = event.target.closest ? event.target.closest('[data-wrong-note]') : null;
  if (!button) return;
  event.preventDefault();
  toggleWrongBookNote(button);
}

function snapshotOpenNotes() {
  if (!questionNoteAvailable()) return;
  var open = window.QuestionNote.snapshotOpen() || [];
  if (!open.length) return;
  var merged = wrongBookNoteRestore.slice();
  open.forEach(function (value) {
    var id = Number(value);
    if (!isNaN(id) && merged.indexOf(id) === -1) merged.push(id);
  });
  wrongBookNoteRestore = merged;
  // 卡片 DOM 即将整体重绘：先收起并暂存未保存草稿，重绘后按题目 ID 重新挂载
  window.QuestionNote.closeAll();
}

function restorePendingNotes() {
  if (!wrongBookNoteRestore.length) return;
  var remaining = [];
  wrongBookNoteRestore.forEach(function (qid) {
    var targets = wrongBookNoteTargets.get(qid) || [];
    var target = null;
    for (var index = 0; index < targets.length; index += 1) {
      var item = targets[index];
      // 当前页签隐藏或卡片已被重绘掉时不恢复，等切回该页签再挂载
      if (item.host && item.host.isConnected && item.host.offsetParent !== null) {
        target = item;
        break;
      }
    }
    if (!target) {
      if (targets.length) remaining.push(qid);
      return;
    }
    openWrongBookNote(qid, target, { restore: true });
  });
  wrongBookNoteRestore = remaining;
}

function normalizeWrongQuestionOptions(options) {
  if (!Array.isArray(options)) return [];
  var keys = ['A', 'B', 'C', 'D', 'E', 'F'];
  var result = [];
  options.forEach(function (option) {
    var text = '';
    var key = '';
    if (typeof option === 'string' || typeof option === 'number') {
      text = String(option).trim();
    } else if (option && typeof option === 'object') {
      key = String(option.key || option.label || '').trim().replace(/[.、)．:：\s]+$/, '');
      text = String(option.text || option.content || option.latex || option.value || '').trim();
      if (text && !key) {
        var match = text.match(/^([A-F])\s*[.、)．:：]\s*/i);
        if (match) {
          key = match[1].toUpperCase();
          text = text.slice(match[0].length).trim();
        }
      }
    }
    if (!text) return;
    result.push({ key: key || keys[result.length] || String(result.length + 1), text: text });
  });
  return result;
}

function wrongQuestionAnswerText(question) {
  var answer = String((question && question.answer) || '').trim();
  var explanation = String((question && question.explanation) || '').trim();
  if (!answer && !explanation) return '';
  if (!answer) return explanation;
  if (!explanation) return '答案：' + answer;
  if (explanation.slice(0, answer.length) === answer) return explanation;
  return '答案：' + answer + '\n\n' + explanation;
}

function wrongBookImagePath(path) {
  var value = String(path || '').trim();
  if (!value) return '';
  if (/^https?:/i.test(value) || value.charAt(0) === '/') return value;
  if (value.indexOf('static/') === 0) return '/' + value;
  return '/static/uploads/' + value.replace(/^\.?\//, '');
}

function appendWrongBookImages(node, raw, imagePaths) {
  if (!Array.isArray(imagePaths) || !imagePaths.length) return;
  imagePaths.forEach(function (path) {
    var value = String(path || '').trim();
    if (!value) return;
    var name = value.split('/').pop();
    if (name && raw.indexOf(name) !== -1) return;
    var figure = document.createElement('div');
    figure.className = 'stem-figure';
    var image = document.createElement('img');
    image.src = wrongBookImagePath(value);
    image.alt = '题目配图';
    image.loading = 'lazy';
    figure.appendChild(image);
    node.appendChild(figure);
  });
}

function wrongBookNeedsFormulaPreprocess(text) {
  var value = String(text || '');
  return value.indexOf('\\fillin') !== -1 || value.indexOf('$') !== -1;
}

function preprocessWrongBookMath(text) {
  var clean = String(text || '');
  if (!clean) return '';
  // 与题库编辑器同一套安全修正：\fillin 在 KaTeX 没有对应宏，必须先转成
  // $\underline{\hspace{...}}$；否则错题本会把作业填空题原样显示成 "\fillin"。
  clean = clean.replace(
    /(\$[^$]*?\\fillin)\s*([。，,；;！？!?、\.]+)\s*\$/g,
    function (match, prefix, punctuation) {
      return prefix + '$' + punctuation;
    }
  );
  clean = clean.replace(
    /(\$?)\\fillin(?:\{\})?(?:\[([^\]]*?)\])?(?:\[([^\]]*?)\])?(\$?)/g,
    function (match, preDollar, firstArg, secondArg, postDollar, offset, fullString) {
      var prefix = String(fullString || '').substring(0, offset).replace(/\\\$/g, '');
      var insideMath = ((prefix.match(/\$/g) || []).length % 2) !== 0 || preDollar === '$';
      function isLength(value) {
        return /^\s*\d+(?:\.\d+)?\s*(?:cm|mm|in|pt|pc|em|ex)\s*$/i.test(String(value || ''));
      }
      var inner = '\\underline{\\hspace{1.5cm}}';
      if (firstArg !== undefined && secondArg !== undefined) {
        var length = isLength(firstArg) ? firstArg : '1.5cm';
        inner = '\\underline{\\hspace{' + length + '}' + secondArg + '\\hspace{' + length + '}}';
      } else if (firstArg !== undefined) {
        inner = isLength(firstArg)
          ? '\\underline{\\hspace{' + firstArg + '}}'
          : '\\underline{\\quad ' + firstArg + ' \\quad}';
      }
      var suffix = String(fullString || '').substring(offset + match.length).replace(/\\\$/g, '');
      var nextDollar = suffix.indexOf('$');
      var nextNewline = suffix.indexOf('\n');
      var closingLater = nextDollar !== -1 && (nextNewline === -1 || nextDollar < nextNewline);
      if (insideMath) {
        if (postDollar === '$') return inner + '$';
        return closingLater ? inner : inner + '$';
      }
      if (postDollar === '$' || /^\s*\$/.test(suffix)) return '$' + inner;
      return '$' + inner + '$';
    }
  );
  // 数学环境内的 < / > 必须先变成 KaTeX 关系符，避免被 innerHTML 当成 HTML 标签。
  clean = clean.replace(/\$([^$]+?)\$/g, function (match, inner) {
    var safe = inner
      .replace(/\\</g, '@@WRONG_BOOK_LT@@')
      .replace(/</g, '\\lt ')
      .replace(/@@WRONG_BOOK_LT@@/g, '\\<')
      .replace(/\\>/g, '@@WRONG_BOOK_GT@@')
      .replace(/>/g, '\\gt ')
      .replace(/@@WRONG_BOOK_GT@@/g, '\\>');
    return '$' + safe + '$';
  });
  return clean;
}

function renderWrongBookMath(node) {
  if (!window.renderWorkbenchMath) return;
  try {
    window.renderWorkbenchMath(node, {
      delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '$', right: '$', display: false },
        { left: '\\(', right: '\\)', display: false },
        { left: '\\[', right: '\\]', display: true },
      ],
      throwOnError: false,
    });
  } catch (error) {
    /* 公式渲染失败时保留原文 */
  }
}

function renderWrongBookMarkdown(node, text, imagePaths) {
  if (!node) return;
  var raw = String(text || '').trim();
  node.innerHTML = '';
  if (raw) {
    // 与题库题卡 / 作业批改走同一条渲染管线（static/js/question-render.js）：
    // 它先把 $…$ 整段切出来交给 KaTeX，再把数学定界符之外的
    // \textit / \textbf / \begin{choices} / tabular 按语义渲染。
    var html = '';
    if (window.QuestionRender && typeof window.QuestionRender.parseMarkdownWithMath === 'function') {
      try {
        html = window.QuestionRender.parseMarkdownWithMath(raw);
      } catch (error) {
        html = '';
      }
    }
    if (html) {
      node.innerHTML = html;
      renderWrongBookMath(node);
      if (imagePaths) appendWrongBookImages(node, raw, imagePaths);
      return;
    }
    var prepared = wrongBookNeedsFormulaPreprocess(raw) ? preprocessWrongBookMath(raw) : raw;
    html = prepared;
    if (window.marked && typeof window.marked.parse === 'function') {
      try {
        html = window.marked.parse(prepared, { breaks: true, gfm: true });
      } catch (error) {
        html = esc(prepared);
      }
    } else {
      html = esc(prepared);
    }
    if (window.DOMPurify && typeof window.DOMPurify.sanitize === 'function') {
      html = window.DOMPurify.sanitize(html, { ADD_ATTR: ['style', 'target'] });
    } else { html = esc(raw); }
    node.innerHTML = html;
    renderWrongBookMath(node);
    if (imagePaths) appendWrongBookImages(node, raw, imagePaths);
    return;
  }
  if (imagePaths) appendWrongBookImages(node, raw, imagePaths);
}

function wrongBookHtmlFragment(raw) {
  var text = String(raw || '').trim();
  if (!text) return '';
  text = text.replace(/src="assets\//g, 'src="/api/homework/assets/');
  if (window.DOMPurify && typeof window.DOMPurify.sanitize === 'function') {
    return window.DOMPurify.sanitize(text, { ADD_ATTR: ['style', 'target'] });
  }
  return esc(text);
}

function setStatus(message) {
  var node = document.getElementById('status');
  if (node) node.textContent = String(message || '');
}

function showError(message) {
  var node = document.getElementById('error');
  if (!node) return;
  node.textContent = String(message || '');
  node.hidden = !message;
}

function filenameFromResponse(response) {
  var header = response.headers.get('Content-Disposition') || '';
  var match = header.match(/filename\*=utf-8''([^;]+)/i);
  if (!match) return '';
  try {
    return decodeURIComponent(match[1].trim().replace(/^"|"$/g, ''));
  } catch (error) {
    return '';
  }
}

function downloadBlob(blob, filename) {
  var url = URL.createObjectURL(blob);
  var link = document.createElement('a');
  link.href = url;
  link.download = filename || '错题本.docx';
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(function () {
    URL.revokeObjectURL(url);
  }, 2000);
}

function currentStudentEntry() {
  var target = String(wrongBookState.studentId || '');
  return wrongBookState.students.find(function (item) {
    return String(item.student_id) === target;
  }) || null;
}

function renderSummary(view) {
  var host = document.getElementById('summary');
  if (!host) return;
  if (!view) {
    host.hidden = true;
    host.innerHTML = '';
    return;
  }
  var gameCount = view.gameCount;
  var masteredCount = view.masteredCount;
  var homeworkCount = view.homeworkCount;
  var handoutCount = view.handoutCount;
  host.hidden = false;
  host.innerHTML =
    '<div class="stat"><b>' + esc(gameCount) + '</b><span>闯关错题</span></div>' +
    '<div class="stat"><b>' + esc(masteredCount) + '</b><span>已掌握</span></div>' +
    '<div class="stat"><b>' + esc(homeworkCount) + '</b><span>作业错题</span></div>' +
    '<div class="stat"><b>' + esc(handoutCount) + '</b><span>课中讲义错题</span></div>' +
    '<div class="stat"><b>' + esc(gameCount + homeworkCount + handoutCount) + '</b><span>合计待处理</span></div>';
  var gameTabCount = document.getElementById('gameTabCount');
  var homeworkTabCount = document.getElementById('homeworkTabCount');
  var handoutTabCount = document.getElementById('handoutTabCount');
  if (gameTabCount) gameTabCount.textContent = String(gameCount);
  if (homeworkTabCount) homeworkTabCount.textContent = String(homeworkCount);
  if (handoutTabCount) handoutTabCount.textContent = String(handoutCount);
}

function buildWrongBookView() {
  var detail = wrongBookState.detail;
  if (!detail) return null;
  var startDate = rangeStartDate(wrongBookState.range);
  var endDate = beijingTodayString();
  var game = detail.game || {};
  var groups = {};
  var gameCount = 0;
  ['today', 'yesterday', 'earlier'].forEach(function (key) {
    var source = (game.groups && game.groups[key]) || [];
    var items = source.filter(function (item) {
      return dateWithinRange(item.last_wrong_date, startDate, endDate);
    });
    groups[key] = items;
    gameCount += items.length;
  });
  var mastered = (game.mastered || []).filter(function (item) {
    return dateWithinRange(item.mastered_at, startDate, endDate);
  });
  var homeworkSource = (detail.homework && detail.homework.items) || [];
  var homeworkItems = homeworkSource.filter(function (item) {
    return dateWithinRange(beijingDateOfInstant(item.submitted_at), startDate, endDate);
  });
  var handoutSource = (detail.handout && detail.handout.items) || [];
  var handoutItems = handoutSource.filter(function (item) {
    return dateWithinRange(String(item.marked_at || '').slice(0, 10), startDate, endDate);
  });
  return {
    startDate: startDate,
    endDate: endDate,
    groups: groups,
    mastered: mastered,
    homeworkItems: homeworkItems,
    handoutItems: handoutItems,
    gameCount: gameCount,
    masteredCount: mastered.length,
    homeworkCount: homeworkItems.length,
    handoutCount: handoutItems.length,
  };
}

function visibleWrongKeys(view) {
  var keys = new Set();
  if (!view) return keys;
  ['today', 'yesterday', 'earlier'].forEach(function (key) {
    (view.groups[key] || []).forEach(function (item) {
      if (item && item.wrong_key) keys.add(String(item.wrong_key));
    });
  });
  return keys;
}

function visibleHomeworkKeys(view) {
  var keys = new Set();
  ((view && view.homeworkItems) || []).forEach(function (item) {
    if (item && item.id !== null && item.id !== undefined) keys.add(String(item.id));
  });
  return keys;
}

function visibleHandoutKeys(view) {
  var keys = new Set();
  ((view && view.handoutItems) || []).forEach(function (item) {
    if (item && item.wrong_mark_id !== null && item.wrong_mark_id !== undefined) {
      keys.add(String(item.wrong_mark_id));
    }
  });
  return keys;
}

function prunePickedKeys() {
  if (
    !wrongBookState.picked.size &&
    !wrongBookState.pickedHomework.size &&
    !wrongBookState.pickedHandout.size
  ) return;
  var view = buildWrongBookView();
  [
    { set: wrongBookState.picked, visible: visibleWrongKeys(view) },
    { set: wrongBookState.pickedHomework, visible: visibleHomeworkKeys(view) },
    { set: wrongBookState.pickedHandout, visible: visibleHandoutKeys(view) },
  ].forEach(function (entry) {
    Array.from(entry.set).forEach(function (key) {
      if (!entry.visible.has(key)) entry.set.delete(key);
    });
  });
}

function renderRangeHint(view) {
  var hint = document.getElementById('rangeHint');
  if (!hint) return;
  if (!view || !view.startDate) {
    hint.hidden = true;
    hint.textContent = '';
    return;
  }
  hint.hidden = false;
  hint.textContent = view.startDate === view.endDate
    ? view.endDate
    : view.startDate + ' 至 ' + view.endDate;
}

function cardShell(className) {
  var card = document.createElement('article');
  card.className = 'card ' + (className || '');
  return card;
}

function renderMetaLine(parts) {
  var text = parts.filter(function (part) {
    return String(part || '').trim() !== '';
  }).join(' · ');
  return text ? '<span class="card-meta">' + esc(text) + '</span>' : '';
}

function renderGameCard(item, number) {
  var question = item.question || {};
  var card = cardShell(item.group === 'mastered' ? 'mastered' : '');
  card.dataset.wrongKey = String(item.wrong_key || '');
  var answerText = wrongQuestionAnswerText(question);
  var questionId = normalizeWrongBookQuestionId(question.source_question_id);

  var head = document.createElement('div');
  head.className = 'card-head';
  var prefix = item.group === 'mastered'
    ? '<span class="tag tag-ok">已掌握</span>'
    : pickCheckboxHtml('game', item.wrong_key);
  // 纸上的题号就是 print_no：删除/掌握/新增都不会改动它，换了页也不变。
  var displayNumber = Number(item.print_no) || number;
  var masterButton = item.group === 'mastered'
    ? '<button type="button" class="link-ok" data-restore-wrong="1" title="回到待处理，题号不变">撤回</button>'
    : '<button type="button" class="link-ok" data-master-wrong="1" title="学生不靠提示就做对了：标已掌握，题号保持不变">标已掌握</button>';
  head.innerHTML =
    prefix +
    '<b class="card-index">第 ' + esc(displayNumber) + ' 题</b>' +
    (questionId ? '<span class="card-code" title="题库题号：纸面题号旁边印的同一个号">#' + esc(questionId) + '</span>' : '') +
    renderMetaLine([
      '错误 ' + (Number(item.wrong_count) || 1) + ' 次',
      item.last_wrong_date ? '最近 ' + item.last_wrong_date : '',
      item.mastered_at ? '掌握于 ' + item.mastered_at : '',
    ]) +
    noteButtonHtml(questionId) +
    (questionId ? issueReportButtonHtml(questionId) : '') +
    masterButton +
    '<button type="button" class="link-danger" data-delete-wrong="1" title="彻底从错题本删除，题号留空洞不回收">彻底删除</button>';
  card.appendChild(head);

  var noteMount = createNoteMount(questionId);
  var stem = document.createElement('div');
  stem.className = 'stem';
  noteMount.capture.appendChild(stem);
  renderWrongBookMarkdown(stem, question.content, question.image_paths);

  var options = normalizeWrongQuestionOptions(question.options);
  if (options.length) {
    var grid = document.createElement('div');
    grid.className = 'options';
    options.forEach(function (option, optionIndex) {
      var optionNode = document.createElement('div');
      optionNode.className = 'option';
      optionNode.setAttribute('data-wrong-option', String(optionIndex));
      optionNode.innerHTML = '<span class="option-key">' + esc(option.key) + '</span>';
      var body = document.createElement('div');
      body.className = 'option-body';
      optionNode.appendChild(body);
      renderWrongBookMarkdown(body, option.text, null);
      grid.appendChild(optionNode);
    });
    noteMount.capture.appendChild(grid);
  }
  card.appendChild(noteMount.capture);

  var knowledge = Array.isArray(question.knowledge_points) ? question.knowledge_points.join(' / ') : '';
  if (knowledge) {
    var kp = document.createElement('div');
    kp.className = 'card-kp';
    kp.textContent = knowledge;
    card.appendChild(kp);
  }

  if (answerText) {
    var details = document.createElement('details');
    details.className = 'wrong-answer';
    var summary = document.createElement('summary');
    summary.textContent = '答案与解析';
    details.appendChild(summary);
    var body = document.createElement('div');
    body.className = 'wrong-answer-body';
    details.appendChild(body);
    renderWrongBookMarkdown(body, answerText, null);
    card.appendChild(details);
  }
  if (noteMount.host) card.appendChild(noteMount.host);
  return card;
}

function renderHomeworkCard(item, number) {
  var card = cardShell('homework-card');
  var noteQuestionId = normalizeWrongBookQuestionId(item.question_id);
  var head = document.createElement('div');
  head.className = 'card-head';
  // 大题作业（written_homeworks）判错/半对的条目也归在「作业批改」里：
  // 用负数 submission_id 与普通作业提交隔开，written_homework_id 指回批改页。
  var writtenHomeworkId = normalizeWrongBookQuestionId(item.written_homework_id);
  var typeLabel = writtenHomeworkId ? '解答' : (item.question_type === 'choice' ? '选择' : '填空');
  var sourceLink = writtenHomeworkId
    ? '<a class="card-link" href="/written-homework?id=' + esc(writtenHomeworkId) + '">查看原卷</a>'
    : (item.submission_id
      ? '<a class="card-link" href="/homework-admin?id=' + esc(item.submission_id) + '">查看原卷</a>'
      : '');
  head.innerHTML =
    pickCheckboxHtml('homework', item.id) +
    '<b class="card-index">第 ' + esc(item.question_number || number) + ' 题</b>' +
    '<span class="tag">' + esc(typeLabel) + '</span>' +
    renderMetaLine([item.district_name, String(item.submitted_at || '').slice(0, 10)]) +
    noteButtonHtml(noteQuestionId) +
    sourceLink;
  card.appendChild(head);

  var noteMount = createNoteMount(noteQuestionId);

  // 每日作业错题带题库原始 Markdown：优先用 KaTeX 渲染，避免 x^(2) 这类伪公式。
  var stemMarkdown = String(item.stem_markdown || '').trim();
  var optionsMarkdown = String(item.options_markdown || '').trim();
  var answerMarkdown = String(item.answer_markdown || '').trim();
  var explanationMarkdown = String(item.explanation_markdown || '').trim();

  var answers = document.createElement('div');
  answers.className = 'answers';
  var studentAnswer = String(item.student_answer || '').trim() || '未作答';
  var studentNode = document.createElement('span');
  studentNode.className = 'answer-wrong';
  studentNode.textContent = '学生答案：' + studentAnswer;
  answers.appendChild(studentNode);
  var rightAnswer = String(item.answer_label || item.answer_text || '').trim() || '见解析';
  var rightNode = document.createElement('span');
  rightNode.className = 'answer-right';
  rightNode.appendChild(document.createTextNode('正确答案：'));
  answers.appendChild(rightNode);
  if (answerMarkdown) {
    var inlineAnswer = document.createElement('span');
    rightNode.appendChild(inlineAnswer);
    renderWrongBookMarkdown(inlineAnswer, answerMarkdown.replace(/\$\$/g, '$'), null);
  } else {
    rightNode.appendChild(document.createTextNode(rightAnswer));
  }
  card.appendChild(answers);

  var stem = document.createElement('div');
  stem.className = 'stem homework-html';
  if (stemMarkdown) {
    // 题干只写「如图」、配图登记在 image_paths 时补画；答案/解析里引用的图属于答案，
    // 由下面的「答案与解析」按 Markdown 自己渲染，不能再画到题干下面。
    var answerText = answerMarkdown + '\n' + explanationMarkdown;
    var stemFigurePaths = (item.image_paths || []).filter(function (path) {
      var name = String(path || '').split('/').pop();
      return name && answerText.indexOf(name) === -1;
    });
    renderWrongBookMarkdown(stem, stemMarkdown, stemFigurePaths);
  } else {
    stem.innerHTML = wrongBookHtmlFragment(item.stem_html);
  }
  noteMount.capture.appendChild(stem);

  if (optionsMarkdown) {
    var options = optionsMarkdown.split(/\r?\n/).map(function (line) {
      return String(line || '').trim();
    }).filter(function (line) { return Boolean(line); });
    if (options.length) {
      var grid = document.createElement('div');
      grid.className = 'options';
      options.forEach(function (option, optionIndex) {
        var optionNode = document.createElement('div');
        optionNode.className = 'option';
        optionNode.innerHTML = '<span class="option-key">' + esc(String.fromCharCode(65 + optionIndex)) + '</span>';
        var body = document.createElement('div');
        body.className = 'option-body';
        optionNode.appendChild(body);
        renderWrongBookMarkdown(body, option, null);
        grid.appendChild(optionNode);
      });
      noteMount.capture.appendChild(grid);
    }
  } else {
    var optionsHtml = wrongBookHtmlFragment(item.options_html);
    if (optionsHtml) {
      var legacyOptions = document.createElement('div');
      legacyOptions.className = 'homework-html options';
      legacyOptions.innerHTML = optionsHtml;
      noteMount.capture.appendChild(legacyOptions);
    }
  }
  card.appendChild(noteMount.capture);

  var detailRows = [];
  function pushDetail(label, markdown, html) {
    if (!markdown && !html) return;
    var row = document.createElement('div');
    row.className = 'detail-row';
    var title = document.createElement('b');
    title.textContent = label;
    row.appendChild(title);
    var body = document.createElement('div');
    body.className = 'detail-body';
    row.appendChild(body);
    if (markdown) {
      renderWrongBookMarkdown(body, markdown, null);
    } else {
      body.innerHTML = html;
    }
    detailRows.push(row);
  }
  pushDetail('答案：', answerMarkdown, wrongBookHtmlFragment(item.answer_html));
  pushDetail('解析：', explanationMarkdown, wrongBookHtmlFragment(item.explanation_html));
  var teacherNote = String(item.teacher_note || '').trim();
  if (teacherNote) {
    var noteBlock = document.createElement('div');
    noteBlock.className = 'card-kp';
    noteBlock.style.color = '#b54708';
    noteBlock.textContent = '教师批注：' + teacherNote;
    card.appendChild(noteBlock);
  }
  if (detailRows.length) {
    var details = document.createElement('details');
    details.className = 'wrong-answer';
    var summary = document.createElement('summary');
    summary.textContent = '答案与解析';
    details.appendChild(summary);
    var body = document.createElement('div');
    body.className = 'wrong-answer-body homework-html';
    detailRows.forEach(function (row) { body.appendChild(row); });
    details.appendChild(body);
    card.appendChild(details);
  }
  if (noteMount.host) card.appendChild(noteMount.host);
  return card;
}

function renderHandoutCard(item, number) {
  var question = item.question || {};
  var card = cardShell('handout-card');
  card.dataset.wrongMarkId = String(item.wrong_mark_id || '');
  var questionId = normalizeWrongBookQuestionId(question.source_question_id);
  var head = document.createElement('div');
  head.className = 'card-head';
  head.innerHTML =
    pickCheckboxHtml('handout', item.wrong_mark_id) +
    '<b class="card-index">第 ' + esc(number) + ' 题</b>' +
    '<span class="tag">课中讲义</span>' +
    renderMetaLine([
      item.lesson_title,
      item.lesson_date,
      item.marked_at ? '标注于 ' + String(item.marked_at).slice(0, 16) : '',
    ]) +
    noteButtonHtml(questionId) +
    (item.lesson_id
      ? '<a class="card-link" href="/handout-prep?lesson=' + esc(item.lesson_id) + '">查看讲义</a>'
      : '') +
    (questionId ? issueReportButtonHtml(questionId) : '') +
    '<button type="button" class="link-danger" data-delete-handout="1">删除</button>';
  card.appendChild(head);

  var noteMount = createNoteMount(questionId);
  var stem = document.createElement('div');
  stem.className = 'stem';
  noteMount.capture.appendChild(stem);
  renderWrongBookMarkdown(stem, question.content, question.image_paths);
  card.appendChild(noteMount.capture);

  var knowledge = Array.isArray(question.knowledge_points) ? question.knowledge_points.join(' / ') : '';
  if (knowledge) {
    var kp = document.createElement('div');
    kp.className = 'card-kp';
    kp.textContent = knowledge;
    card.appendChild(kp);
  }

  var answerText = String(question.answer_markdown || '').trim() ||
    String(question.explanation || '').trim() ||
    wrongQuestionAnswerText(question);
  if (answerText) {
    var details = document.createElement('details');
    details.className = 'wrong-answer';
    var summary = document.createElement('summary');
    summary.textContent = '答案与解析';
    details.appendChild(summary);
    var body = document.createElement('div');
    body.className = 'wrong-answer-body';
    details.appendChild(body);
    renderWrongBookMarkdown(body, answerText, null);
    card.appendChild(details);
  }
  if (noteMount.host) card.appendChild(noteMount.host);
  return card;
}

function renderGroupSection(host, group, items) {
  if (!items.length) return;
  var section = document.createElement('section');
  section.className = 'group';
  var heading = document.createElement('h3');
  heading.className = 'group-head';
  heading.innerHTML = esc(group.label) + ' <span class="group-count">' + items.length + '</span>';
  section.appendChild(heading);
  var list = document.createElement('div');
  list.className = 'cards';
  items.forEach(function (item, index) {
    list.appendChild(renderGameCard(item, index + 1));
  });
  section.appendChild(list);
  host.appendChild(section);
}

function renderGamePanel(view) {
  var host = document.getElementById('gameItems');
  if (!host) return;
  host.innerHTML = '';
  var groups = (view && view.groups) || {};
  var masteredItems = (view && view.mastered) || [];
  if (wrongBookState.gameOrder === 'time') {
    WRONG_BOOK_GROUPS.forEach(function (group) {
      var items = group.key === 'mastered' ? masteredItems : (groups[group.key] || []);
      if (group.key === 'mastered') {
        items = items.slice().sort(function (left, right) {
          return String(right.mastered_at || '').localeCompare(String(left.mastered_at || ''));
        });
      } else {
        items = sortWrongItemsNewestFirst(items);
      }
      renderGroupSection(host, group, items);
    });
  } else {
    // 默认：按稳定题号升序单列表，和导出 Word / 纸面顺序逐题一致。
    var active = [];
    ['today', 'yesterday', 'earlier'].forEach(function (key) {
      (groups[key] || []).forEach(function (item) { active.push(item); });
    });
    active.sort(function (left, right) {
      return (Number(left.print_no) || 0) - (Number(right.print_no) || 0);
    });
    if (active.length) {
      var list = document.createElement('div');
      list.className = 'cards';
      active.forEach(function (item, index) {
        list.appendChild(renderGameCard(item, index + 1));
      });
      host.appendChild(list);
    }
    if (masteredItems.length) {
      var masteredGroup = { key: 'mastered', label: '已掌握' };
      renderGroupSection(host, masteredGroup, masteredItems);
    }
    if (!active.length && !masteredItems.length) {
      var empty = view && view.startDate
        ? '所选时间范围（' + wrongBookRangeLabel(wrongBookState.range) + '）内暂无闯关游戏错题。'
        : '该学生暂无闯关游戏错题。';
      host.innerHTML = '<p class="empty">' + esc(empty) + '</p>';
      return;
    }
  }
  var gameCount = view ? view.gameCount : 0;
  var masteredCount = view ? view.masteredCount : 0;
  if (!gameCount && !masteredCount) {
    var message = view && view.startDate
      ? '所选时间范围（' + wrongBookRangeLabel(wrongBookState.range) + '）内暂无闯关游戏错题。'
      : '该学生暂无闯关游戏错题。';
    host.innerHTML = '<p class="empty">' + esc(message) + '</p>';
  }
}

function renderHomeworkPanel(view) {
  var host = document.getElementById('homeworkItems');
  if (!host) return;
  host.innerHTML = '';
  var items = (view && view.homeworkItems) || [];
  if (!items.length) {
    var message = view && view.startDate
      ? '所选时间范围（' + wrongBookRangeLabel(wrongBookState.range) + '）内暂无作业批改错题。'
      : '该学生暂无作业批改错题。';
    host.innerHTML = '<p class="empty">' + esc(message) + '</p>';
    return;
  }
  var list = document.createElement('div');
  list.className = 'cards';
  items.forEach(function (item, index) {
    list.appendChild(renderHomeworkCard(item, index + 1));
  });
  host.appendChild(list);
}

function renderHandoutPanel(view) {
  var host = document.getElementById('handoutItems');
  if (!host) return;
  host.innerHTML = '';
  var items = (view && view.handoutItems) || [];
  if (!items.length) {
    var message = view && view.startDate
      ? '所选时间范围（' + wrongBookRangeLabel(wrongBookState.range) + '）内暂无课中讲义错题。'
      : '该学生暂无课中讲义错题。在备课台题目上点「标错题」，选择这个学生即可。';
    host.innerHTML = '<p class="empty">' + esc(message) + '</p>';
    return;
  }
  var list = document.createElement('div');
  list.className = 'cards';
  items.forEach(function (item, index) {
    list.appendChild(renderHandoutCard(item, index + 1));
  });
  host.appendChild(list);
}

function updatePickedState() {
  var button = document.getElementById('importSelected');
  var count = wrongBookState.picked.size;
  if (button) {
    button.textContent = count ? '选入今日练习（' + count + '）' : '选入今日练习';
    button.disabled = !count || wrongBookState.busy;
  }
  ['game', 'homework', 'handout'].forEach(updateBatchControls);
  updatePickBar();
}

function pickCount() {
  return wrongBookState.picked.size + wrongBookState.pickedHomework.size +
    wrongBookState.pickedHandout.size;
}

function updatePickBar() {
  if (!wrongBookState.pickMode) return;
  var count = pickCount();
  var text = document.getElementById('pickText');
  var hint = document.getElementById('pickHint');
  var confirm = document.getElementById('pickConfirm');
  if (text) text.textContent = '已选 ' + count + ' 道';
  var convertible = count ? wrongBookPickItems().length : 0;
  var skipped = count - convertible;
  if (confirm) {
    confirm.disabled = count === 0 || count > WRONG_PICK_MAX || wrongBookState.busy;
  }
  if (hint) {
    if (count > WRONG_PICK_MAX) {
      hint.textContent = '最多带 ' + WRONG_PICK_MAX + ' 道，请少选几道';
    } else if (skipped > 0) {
      hint.textContent = '其中 ' + skipped + ' 道缺少题目内容（旧题包 / 题库已删题），带不进讲义';
    } else {
      hint.textContent = '勾好这次课上要重做的错题（最多 ' + WRONG_PICK_MAX + ' 道）。';
    }
  }
}

// 按勾选顺序把三类错题还原成「题库题号 + 出处」；没有题库题号的（图片批改、旧题包）跳过。
function wrongBookPickItems() {
  var items = [];
  var seen = new Set();
  function push(questionId, label) {
    // 题库题号为正；图片批改（一模留档）的错题没有题库题号，用负的错题条目 id 表示，
    // 讲义那边按答案册内容排版，所以这里不能再按「必须 > 0」过滤。
    var id = Number(questionId);
    if (!Number.isInteger(id) || id === 0 || seen.has(id)) return;
    seen.add(id);
    items.push({ question_id: id, label: label });
  }
  var view = buildWrongBookView();
  if (!view) return items;
  ['today', 'yesterday', 'earlier'].forEach(function (groupKey) {
    (view.groups[groupKey] || []).forEach(function (item) {
      if (!wrongBookState.picked.has(String(item.wrong_key || ''))) return;
      var question = item.question || {};
      var day = String(item.last_wrong_date || '').slice(0, 10);
      push(question.source_question_id, day ? '闯关 · ' + day : '闯关');
    });
  });
  (view.homeworkItems || []).forEach(function (item) {
    if (!wrongBookState.pickedHomework.has(String(item.id))) return;
    var bits = ['作业'];
    var day = String(item.submitted_at || '').slice(0, 10);
    if (day) bits.push(day);
    if (item.question_number) bits.push('第 ' + item.question_number + ' 题');
    var pickId = item.pick_id === undefined || item.pick_id === null
      ? item.question_id : item.pick_id;
    push(pickId, bits.join(' · '));
  });
  (view.handoutItems || []).forEach(function (item) {
    if (!wrongBookState.pickedHandout.has(String(item.wrong_mark_id))) return;
    var question = item.question || {};
    var day = String(item.marked_at || '').slice(0, 10);
    push(question.source_question_id, day ? '讲义 · ' + day : '讲义');
  });
  return items;
}

// 点「选中并返回新建讲义」：写回讲义的 LocalStorage 键，再通知打开的窗口并关闭本页。
function confirmHandoutPick() {
  if (!wrongBookState.pickMode) return;
  var items = wrongBookPickItems();
  if (!items.length) {
    setStatus(pickCount() ? '勾选的错题缺少题目内容，排不进讲义' : '请先勾选要带进讲义的错题');
    return;
  }
  if (items.length > WRONG_PICK_MAX) {
    setStatus('最多带 ' + WRONG_PICK_MAX + ' 道，请少选几道');
    return;
  }
  var student = currentStudentEntry();
  var payload = {
    enabled: true,
    student_id: Number(wrongBookState.studentId) || null,
    student_name: student ? String(student.student_name || '') : '',
    question_ids: items.map(function (item) { return item.question_id; }),
  };
  try {
    localStorage.setItem(WRONG_PICK_STORAGE_KEY, JSON.stringify(payload));
  } catch (error) {
    /* 存不进去时仍靠 postMessage 通知讲义页 */
  }
  if (window.opener && !window.opener.closed) {
    try {
      window.opener.postMessage(
        { type: 'handout-wrong-review-pick', payload: payload },
        window.location.origin
      );
    } catch (error) {
      /* 通知失败也照样关窗口：讲义页会收到 storage 事件 */
    }
    window.close();
    return;
  }
  window.location.href = '/handout-intake';
}

function cancelHandoutPick() {
  if (window.opener && !window.opener.closed) {
    window.close();
    return;
  }
  window.location.href = '/handout-intake';
}

function setTab(tab) {
  wrongBookState.tab = tab === 'homework' || tab === 'handout' ||
    (tab === 'finished_handout' && wrongBookState.finishedAvailable) ? tab : 'game';
  Array.prototype.forEach.call(document.querySelectorAll('[data-tab]'), function (button) {
    var active = button.dataset.tab === wrongBookState.tab;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  var gamePanel = document.getElementById('gamePanel');
  var homeworkPanel = document.getElementById('homeworkPanel');
  var handoutPanel = document.getElementById('handoutPanel');
  if (gamePanel) gamePanel.hidden = wrongBookState.tab !== 'game';
  if (homeworkPanel) homeworkPanel.hidden = wrongBookState.tab !== 'homework';
  if (handoutPanel) handoutPanel.hidden = wrongBookState.tab !== 'handout';
  var finishedPanel = document.getElementById('finishedSourcePanel');
  if (finishedPanel) finishedPanel.hidden = wrongBookState.tab !== 'finished_handout';
  // 切到当前页签后，把之前因隐藏而暂缓恢复的笔记面板重新挂上
  restorePendingNotes();
}

function renderDetail() {
  // 卡片 DOM 会整体重绘：先收起展开中的笔记（草稿由组件按题目 ID 暂存），重绘后再挂回
  snapshotOpenNotes();
  wrongBookNoteTargets = new Map();
  var view = buildWrongBookView();
  renderSummary(view);
  renderGamePanel(view);
  renderHomeworkPanel(view);
  renderHandoutPanel(view);
  renderFinishedSource();
  renderRangeHint(view);
  setTab(wrongBookState.tab);
  updatePickedState();
}

function syncWrongBookUrl() {
  var params = new URLSearchParams(window.location.search);
  if (wrongBookState.studentId) params.set('student_id', wrongBookState.studentId);
  else params.delete('student_id');
  if (wrongBookState.range && wrongBookState.range !== 'all') params.set('range', wrongBookState.range);
  else params.delete('range');
  if (wrongBookState.tab && wrongBookState.tab !== 'game') params.set('tab', wrongBookState.tab);
  else params.delete('tab');
  var query = params.toString();
  var url = window.location.pathname + (query ? '?' + query : '');
  if (window.location.search !== (query ? '?' + query : '')) {
    window.history.replaceState(null, '', url);
  }
}

function setRange(rangeKey) {
  var known = WRONG_BOOK_RANGES.some(function (item) {
    return item.key === rangeKey;
  });
  wrongBookState.range = known ? rangeKey : 'all';
  var select = document.getElementById('rangeSelect');
  if (select) select.value = wrongBookState.range;
  syncWrongBookUrl();
  prunePickedKeys();
  renderDetail();
  var view = buildWrongBookView();
  if (view) {
    setStatus(
      wrongBookRangeLabel(wrongBookState.range) + '：闯关 ' + view.gameCount +
      ' 道 · 作业 ' + view.homeworkCount + ' 道 · 课中讲义 ' + view.handoutCount + ' 道'
    );
  }
}

async function loadStudents() {
  var select = document.getElementById('studentSelect');
  setStatus('正在读取学生名单…');
  var response = await wrongBookApi('/api/wrong-book/students');
  var payload = await response.json();
  var items = Array.isArray(payload.items) ? payload.items : [];
  // Optional, separately authorized overview; failures never alter the legacy list.
  var finishedCounts = new Map();
  try {
    var availability = await (await wrongBookApi('/api/finished-handout-wrong-book/status')).json();
    if (availability.available) {
      var extra = await (await wrongBookApi('/api/finished-handout-wrong-book/students')).json();
      (extra.items || []).forEach(function (entry) { finishedCounts.set(String(entry.student_id), entry.finished_handout_wrong_count); });
    }
  } catch (error) { /* inaccessible overview stays separate from existing sources */ }
  wrongBookState.students = items;
  if (select) {
    select.innerHTML = '';
    if (!items.length) {
      var empty = document.createElement('option');
      empty.value = '';
      empty.textContent = '暂无学生';
      select.appendChild(empty);
    }
    items.forEach(function (item) {
      var option = document.createElement('option');
      option.value = String(item.student_id);
      option.textContent = item.student_name + '（闯关 ' + (item.game_wrong_count || 0) +
        ' · 作业 ' + (item.homework_wrong_count || 0) +
        ' · 课中讲义 ' + (item.handout_wrong_count || 0) +
        (finishedCounts.has(String(item.student_id)) ? ' · 成品讲义 ' + finishedCounts.get(String(item.student_id)) : '') + '）';
      select.appendChild(option);
    });
  }
  var requested = new URLSearchParams(window.location.search).get('student_id');
  var preferred = '';
  if (requested && items.some(function (item) { return String(item.student_id) === requested; })) {
    preferred = requested;
  } else {
    var withWrong = items.find(function (item) { return Number(item.total_wrong_count) > 0; });
    preferred = withWrong ? String(withWrong.student_id) : (items.length ? String(items[0].student_id) : '');
  }
  wrongBookState.studentId = preferred;
  if (select) select.value = preferred;
}

async function loadWrongBook() {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId) {
    wrongBookState.detail = null;
    renderDetail();
    setStatus('请先选择学生');
    return;
  }
  var seq = wrongBookState.requestSeq + 1;
  wrongBookState.requestSeq = seq;
  wrongBookState.finished = null;
  wrongBookState.finishedAvailable = false;
  wrongBookState.finishedNotice = '';
  renderFinishedSource();
  setStatus('正在读取错题…');
  var response = await wrongBookApi('/api/wrong-book/' + encodeURIComponent(studentId));
  var detail = await response.json();
  if (seq !== wrongBookState.requestSeq) return;
  wrongBookState.detail = detail;
  wrongBookState.picked.clear();
  wrongBookState.pickedHomework.clear();
  wrongBookState.pickedHandout.clear();
  renderDetail();
  await loadFinishedSource(studentId, seq);
  if (seq !== wrongBookState.requestSeq) return;
  var entry = currentStudentEntry();
  setStatus(entry ? entry.student_name + ' 的错题已载入' : '错题已载入');
}

async function refreshAll(message) {
  showError('');
  try {
    await loadStudents();
    await loadIssueReports();
    await loadWrongBook();
    if (message) setStatus(message);
  } catch (error) {
    showError(error.message || '读取错题本失败');
    setStatus('');
  }
}

// 教师版导出前先问答案版式：每题后（inline）/ 卷末集中（end）。
var pendingTeacherExport = null;

function openAnswerLayoutDialog(source, button) {
  var modal = document.getElementById('answerLayoutModal');
  if (!modal) {
    exportWrongBook(source, 'teacher', button, 'inline');
    return;
  }
  pendingTeacherExport = { source: source, button: button };
  modal.hidden = false;
}

function closeAnswerLayoutDialog() {
  var modal = document.getElementById('answerLayoutModal');
  if (modal) modal.hidden = true;
  pendingTeacherExport = null;
}

function chooseAnswerLayout(layout) {
  var pending = pendingTeacherExport;
  closeAnswerLayoutDialog();
  if (!pending) return;
  exportWrongBook(pending.source, 'teacher', pending.button, layout);
}

async function exportWrongBook(source, version, button, answerLayout) {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId) {
    setStatus('请先选择学生');
    return;
  }
  if (wrongBookState.busy) return;
  wrongBookState.busy = true;
  var sourceLabel = source === 'homework' ? '作业批改' : (source === 'handout' ? '课中讲义' : '闯关游戏');
  var versionLabel = version === 'student' ? '学生版' : '教师版';
  var answersAtEnd = version === 'teacher' && answerLayout === 'end';
  if (answersAtEnd) versionLabel = '教师版（答案卷末）';
  // 勾了题就只导勾选的，没勾才导全部：和页面上的「已选 N 道」一致。
  var pickedKeys = Array.from(pickedSetFor(source));
  var pickedNote = pickedKeys.length ? '（勾选 ' + pickedKeys.length + ' 道）' : '';
  setStatus('正在生成' + sourceLabel + versionLabel + ' Word' + pickedNote + '…');
  if (button) button.disabled = true;
  try {
    var response = await wrongBookApi(
      '/api/wrong-book/' + encodeURIComponent(studentId) +
      '/export.docx?source=' + encodeURIComponent(source) + '&version=' + encodeURIComponent(version) +
      (version === 'teacher'
        ? '&answers=' + encodeURIComponent(answersAtEnd ? 'end' : 'inline')
        : '') +
      (wrongBookState.range && wrongBookState.range !== 'all'
        ? '&range=' + encodeURIComponent(wrongBookState.range)
        : '') +
      (pickedKeys.length ? '&keys=' + encodeURIComponent(pickedKeys.join(',')) : '')
    );
    var blob = await response.blob();
    var filename = filenameFromResponse(response);
    downloadBlob(blob, filename);
    setStatus('已导出' + sourceLabel + versionLabel + ' Word' + pickedNote);
  } catch (error) {
    showError(error.message || 'Word 导出失败');
    setStatus('');
  } finally {
    wrongBookState.busy = false;
    if (button) button.disabled = false;
    updatePickedState();
  }
}

async function deleteGameWrong(wrongKey) {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId || !wrongKey) return;
  if (!window.confirm('确定从错题本删除这道题吗？删除后不再出现在今日练习导入中。')) return;
  try {
    await wrongBookApi(
      '/api/students/' + encodeURIComponent(studentId) + '/wrong-questions/' + encodeURIComponent(wrongKey),
      { method: 'DELETE' }
    );
    await loadStudents();
    await loadWrongBook();
    setStatus('已删除该错题');
  } catch (error) {
    showError(error.message || '删除错题失败');
  }
}

async function markGameMastered(wrongKey, mastered) {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId || !wrongKey) return;
  var message = mastered
    ? '把这道题标为已掌握？它会移到「已掌握」并保留原题号，之后随时可以撤回。'
    : '把这道题撤回待处理？题号保持不变。';
  if (!window.confirm(message)) return;
  try {
    await wrongBookApi(
      '/api/wrong-book/' + encodeURIComponent(studentId) + '/game/mastered',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ keys: [String(wrongKey)], mastered: !!mastered }),
      }
    );
    await loadStudents();
    await loadWrongBook();
    setStatus(mastered ? '已标为已掌握，题号保持不变' : '已撤回待处理');
  } catch (error) {
    showError(error.message || '更新掌握状态失败');
  }
}

async function renumberGameNumbers(button) {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId) return;
  if (!window.confirm(
    '把闯关错题的题号压回 1、2、3…？\n'
    + '只在已经印完上一轮、准备重新印一份时使用；点完之后纸上的旧题号就作废了。'
  )) return;
  if (button) button.disabled = true;
  try {
    var response = await wrongBookApi(
      '/api/wrong-book/' + encodeURIComponent(studentId) + '/renumber',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: 'game' }),
      }
    );
    var payload = await response.json().catch(function () { return {}; });
    await loadStudents();
    await loadWrongBook();
    setStatus('已重新编号 ' + (Number(payload.renumbered_count) || 0) + ' 道题（1..N 连续）');
  } catch (error) {
    showError(error.message || '重新编号失败');
  } finally {
    if (button) button.disabled = false;
  }
}

async function deleteHandoutWrong(markId) {
  if (!markId) return;
  if (!window.confirm('从该学生的课中讲义错题里删除这道题？只删标记，题库里的题目不动。')) return;
  try {
    await wrongBookApi(
      '/api/handout/wrong-questions/' + encodeURIComponent(markId),
      { method: 'DELETE' }
    );
    await loadStudents();
    await loadWrongBook();
    setStatus('已删除该课中讲义错题');
  } catch (error) {
    showError(error.message || '删除课中讲义错题失败');
  }
}

var WRONG_BOOK_DELETE_HINTS = {
  game: '只从错题本移除，不影响闯关记录和题库题目。',
  homework: '只删错题本记录，不改原卷批改结果和题库题目。',
  handout: '只删除该学生的讲义错题标记，题库题目和讲义内容都不动。',
};

async function deletePickedWrongItems(source, button) {
  var studentId = String(wrongBookState.studentId || '');
  if (!studentId || wrongBookState.busy) return;
  var set = pickedSetFor(source);
  var keys = Array.from(set);
  if (!keys.length) return;
  var label = WRONG_BOOK_PICK_LABELS[source] || '错题';
  var message = '确定从该学生的错题本删除选中的 ' + keys.length + ' 道' + label + '错题吗？\n\n' +
    (WRONG_BOOK_DELETE_HINTS[source] || '') + '\n删除后不会自动恢复。';
  if (!window.confirm(message)) return;
  wrongBookState.busy = true;
  updatePickedState();
  if (button) button.disabled = true;
  setStatus('正在删除选中的' + label + '错题…');
  try {
    var response = await wrongBookApi(
      '/api/wrong-book/' + encodeURIComponent(studentId) + '/batch-delete',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: source, keys: keys }),
      }
    );
    var result = await response.json();
    var deleted = Number((result && result.deleted_count) || 0);
    var failed = Array.isArray(result && result.failed) ? result.failed.length : 0;
    showError('');
    await loadStudents();
    await loadWrongBook();
    setStatus(
      '已删除 ' + deleted + ' 道' + label + '错题' +
      (failed ? '，另有 ' + failed + ' 道未能删除（可能已被删除或不在当前错题本）' : '')
    );
  } catch (error) {
    showError(error.message || '批量删除错题失败');
    setStatus('');
  } finally {
    wrongBookState.busy = false;
    updatePickedState();
  }
}

async function importPickedToToday() {
  var studentId = String(wrongBookState.studentId || '');
  var keys = Array.from(wrongBookState.picked);
  if (!studentId || !keys.length) {
    setStatus('请先勾选要加入今日练习的错题');
    return;
  }
  var button = document.getElementById('importSelected');
  if (button) button.disabled = true;
  setStatus('正在加入今日练习…');
  try {
    var response = await wrongBookApi(
      '/api/students/' + encodeURIComponent(studentId) + '/wrong-questions/import-to-today',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wrong_keys: keys }),
      }
    );
    var result = await response.json();
    var message = String(result.message || '已加入今日练习草稿');
    setStatus(message + '。请到题库首页的“模块三”打开今日练习草稿。');
    wrongBookState.picked.clear();
    await loadWrongBook();
  } catch (error) {
    showError(error.message || '加入今日练习失败');
  } finally {
    updatePickedState();
  }
}

function bindEvents() {
  var select = document.getElementById('studentSelect');
  if (select) {
    select.addEventListener('change', function () {
      wrongBookState.studentId = select.value;
      showError('');
      syncWrongBookUrl();
      loadWrongBook().catch(function (error) {
        showError(error.message || '读取错题本失败');
      });
    });
  }
  var rangeSelect = document.getElementById('rangeSelect');
  if (rangeSelect) {
    rangeSelect.addEventListener('change', function () {
      setRange(rangeSelect.value);
    });
  }
  var refresh = document.getElementById('refresh');
  if (refresh) {
    refresh.addEventListener('click', function () {
      refreshAll();
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll('[data-tab]'), function (button) {
    button.addEventListener('click', function () {
      setTab(button.dataset.tab);
      syncWrongBookUrl();
    });
  });
  // 题下笔记：三类错题卡片共用同一个轻量入口
  ['gameItems', 'homeworkItems', 'handoutItems'].forEach(function (id) {
    var host = document.getElementById(id);
    if (host) host.addEventListener('click', handleNoteButtonClick);
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-export-version]'), function (button) {
    button.addEventListener('click', function () {
      if (button.dataset.exportVersion === 'teacher') {
        openAnswerLayoutDialog(button.dataset.exportSource, button);
        return;
      }
      exportWrongBook(button.dataset.exportSource, button.dataset.exportVersion, button);
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-answer-layout]'), function (button) {
    button.addEventListener('click', function () {
      chooseAnswerLayout(button.dataset.answerLayout);
    });
  });
  var answerLayoutCancel = document.getElementById('btnAnswerLayoutCancel');
  if (answerLayoutCancel) {
    answerLayoutCancel.addEventListener('click', closeAnswerLayoutDialog);
  }
  var answerLayoutModal = document.getElementById('answerLayoutModal');
  if (answerLayoutModal) {
    answerLayoutModal.addEventListener('click', function (event) {
      if (event.target === answerLayoutModal) closeAnswerLayoutDialog();
    });
  }
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape' || !answerLayoutModal || answerLayoutModal.hidden) return;
    closeAnswerLayoutDialog();
  });
  // 勾选：三类错题卡片共用同一个 checkbox；闯关的勾选也用于「选入今日练习」。
  ['gameItems', 'homeworkItems', 'handoutItems'].forEach(function (id) {
    var host = document.getElementById(id);
    if (!host) return;
    host.addEventListener('change', function (event) {
      var target = event.target;
      if (!target || !target.classList.contains('wrong-pick')) return;
      var source = target.dataset.pickSource || 'game';
      var set = pickedSetFor(source);
      if (target.checked) set.add(String(target.value));
      else set.delete(String(target.value));
      updatePickedState();
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-select-all]'), function (button) {
    button.addEventListener('click', function () {
      toggleSelectAll(button.dataset.selectAll);
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-batch-delete]'), function (button) {
    button.addEventListener('click', function () {
      deletePickedWrongItems(button.dataset.batchDelete, button);
    });
  });
  var gameItems = document.getElementById('gameItems');
  if (gameItems) {
    gameItems.addEventListener('click', function (event) {
      var reportButton = event.target.closest('[data-report-question]');
      if (reportButton) {
        var entry = currentStudentEntry();
        openIssueReportDialog(
          reportButton.dataset.reportQuestion,
          '错题本 · ' + (entry ? entry.student_name : '学生') + ' · 闯关游戏错题'
        );
        return;
      }
      var masterButton = event.target.closest('[data-master-wrong]');
      if (masterButton) {
        var masterCard = masterButton.closest('.card');
        if (masterCard) markGameMastered(masterCard.dataset.wrongKey, true);
        return;
      }
      var restoreButton = event.target.closest('[data-restore-wrong]');
      if (restoreButton) {
        var restoreCard = restoreButton.closest('.card');
        if (restoreCard) markGameMastered(restoreCard.dataset.wrongKey, false);
        return;
      }
      var button = event.target.closest('[data-delete-wrong]');
      if (!button) return;
      var card = button.closest('.card');
      if (!card) return;
      deleteGameWrong(card.dataset.wrongKey);
    });
  }
  var renumberButton = document.getElementById('renumberGame');
  if (renumberButton) {
    renumberButton.addEventListener('click', function () {
      renumberGameNumbers(renumberButton);
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll('[data-game-order]'), function (button) {
    button.addEventListener('click', function () {
      var mode = button.dataset.gameOrder === 'time' ? 'time' : 'number';
      if (wrongBookState.gameOrder === mode) return;
      wrongBookState.gameOrder = mode;
      Array.prototype.forEach.call(document.querySelectorAll('[data-game-order]'), function (other) {
        other.classList.toggle('active', other.dataset.gameOrder === mode);
      });
      renderGamePanel(buildWrongBookView());
      updatePickedState();
    });
  });
  var importButton = document.getElementById('importSelected');
  if (importButton) importButton.addEventListener('click', importPickedToToday);
  var pickConfirm = document.getElementById('pickConfirm');
  if (pickConfirm) pickConfirm.addEventListener('click', confirmHandoutPick);
  var pickCancel = document.getElementById('pickCancel');
  if (pickCancel) pickCancel.addEventListener('click', cancelHandoutPick);
  var handoutItems = document.getElementById('handoutItems');
  if (handoutItems) {
    handoutItems.addEventListener('click', function (event) {
      var reportButton = event.target.closest('[data-report-question]');
      if (reportButton) {
        var entry = currentStudentEntry();
        openIssueReportDialog(
          reportButton.dataset.reportQuestion,
          '错题本 · ' + (entry ? entry.student_name : '学生') + ' · 课中讲义错题'
        );
        return;
      }
      var button = event.target.closest('[data-delete-handout]');
      if (!button) return;
      var card = button.closest('.card');
      if (!card) return;
      deleteHandoutWrong(card.dataset.wrongMarkId);
    });
  }
  var prepLink = document.getElementById('openHandoutPrep');
  if (prepLink) {
    prepLink.addEventListener('click', function () {
      window.open('/handout-library', '_blank', 'noopener');
    });
  }
  var reportCancel = document.getElementById('btnIssueReportCancel');
  if (reportCancel) reportCancel.addEventListener('click', closeIssueReportDialog);
  var reportSave = document.getElementById('btnIssueReportSave');
  if (reportSave) reportSave.addEventListener('click', submitIssueReport);
  var reportModal = document.getElementById('issueReportModal');
  if (reportModal) {
    reportModal.addEventListener('click', function (event) {
      if (event.target === reportModal) closeIssueReportDialog();
    });
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && wrongBookState.issueReportTarget) closeIssueReportDialog();
  });
}

// 成品讲义是独立来源，永不参与旧来源的勾题或按题号去重。
// 接口未配置时不创建来源面板；历史只显示状态，不能选作练习或删除。
function renderFinishedSource() {
  var panel = document.getElementById('handoutPanel');
  if (!panel) return;
  var prior = document.getElementById('finishedSourcePanel');
  if (prior) prior.remove();
  var oldNotice = document.getElementById('finishedSourceNotice');
  if (oldNotice) oldNotice.remove();
  var oldTab = document.getElementById('tabFinishedHandout');
  if (oldTab) oldTab.remove();
  if (!wrongBookState.finishedAvailable || !wrongBookState.finished) {
    if (wrongBookState.tab === 'finished_handout') setTab('game');
    if (wrongBookState.finishedNotice) {
      var notice = document.createElement('p');
      notice.id = 'finishedSourceNotice'; notice.className = 'empty';
      notice.textContent = wrongBookState.finishedNotice;
      panel.appendChild(notice);
    }
    return;
  }
  var book = wrongBookState.finished;
  var tabs = document.querySelector('.tabs');
  if (!tabs) return;
  var tab = document.createElement('button');
  tab.id = 'tabFinishedHandout'; tab.className = 'tab'; tab.type = 'button';
  tab.setAttribute('role', 'tab'); tab.dataset.tab = 'finished_handout';
  tab.textContent = '成品讲义（可用 ' + book.wrong_count + ' · 历史 ' + book.historical_count + '）';
  tab.addEventListener('click', function () { setTab('finished_handout'); syncWrongBookUrl(); });
  tabs.appendChild(tab);
  var section = document.createElement('section');
  section.id = 'finishedSourcePanel'; section.className = 'panel';
  section.setAttribute('aria-label', '成品讲义错题');
  section.hidden = wrongBookState.tab !== 'finished_handout';
  var heading = document.createElement('h3');
  heading.textContent = '成品讲义错题（全部时间）：可用 ' + book.wrong_count + ' · 待核/已撤销历史 ' + book.historical_count;
  section.appendChild(heading);
  var hint = document.createElement('p');
  hint.textContent = '独立来源：活动题当前仅查看、导出或删除，不支持加入练习；历史记录只读，不可用于新练习。此处不受上方时间筛选影响。';
  section.appendChild(hint);
  var items = Array.isArray(book.items) ? book.items : [];
  items.forEach(function (item) {
    var card = cardShell('finished-handout-card');
    if (item.usable === true) {
      var label = document.createElement('label');
      var box = document.createElement('input');
      box.type = 'checkbox'; box.value = String(item.key); box.className = 'finished-delete-pick';
      label.appendChild(box);
      label.appendChild(document.createTextNode(' 标注于 ' + String(item.marked_at || '')));
      card.appendChild(label);
      var stem = document.createElement('div'); stem.className = 'stem';
      var question = item.question || {};
      if (window.DOMPurify && typeof window.DOMPurify.sanitize === 'function' &&
          window.marked && typeof window.marked.parse === 'function') {
        renderWrongBookMarkdown(stem, question.content, question.image_paths);
      } else {
        // No raw HTML fallback when either parser or sanitizer is unavailable.
        stem.textContent = String(question.content || '');
      }
      card.appendChild(stem);
    } else {
      var history = document.createElement('p');
      var labels = { revoked: '已撤销', stale: '关联失效', unverified: '待核' };
      history.textContent = (labels[item.status] || '待核') + ' · 只读历史，不能用于新练习';
      card.appendChild(history);
    }
    section.appendChild(card);
  });
  var remove = document.createElement('button');
  remove.type = 'button'; remove.textContent = '删除勾选的成品讲义标记';
  remove.addEventListener('click', async function () {
    var keys = Array.from(section.querySelectorAll('.finished-delete-pick:checked')).map(function (box) { return box.value; });
    if (!keys.length || !window.confirm('仅删除选中的 ' + keys.length + ' 条成品讲义标记，不影响其他来源和题库。确定删除？')) return;
    remove.disabled = true;
    try {
      await wrongBookApi('/api/finished-handout-wrong-book/' + encodeURIComponent(wrongBookState.studentId) + '/batch-delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ keys: keys })
      });
      await loadWrongBook();
    } catch (error) { showError(error.message || '删除失败'); }
    finally { remove.disabled = false; }
  });
  section.appendChild(remove);
  ['student', 'teacher'].forEach(function (version) {
    var button = document.createElement('button'); button.type = 'button';
    button.textContent = '导出成品讲义' + (version === 'student' ? '学生版' : '教师版');
    button.addEventListener('click', async function () {
      button.disabled = true;
      try {
        var response = await wrongBookApi('/api/finished-handout-wrong-book/' + encodeURIComponent(wrongBookState.studentId) + '/export.docx?version=' + version);
        downloadBlob(await response.blob(), filenameFromResponse(response));
      } catch (error) { showError(error.message || '导出失败'); }
      finally { button.disabled = false; }
    });
    section.appendChild(button);
  });
  panel.insertAdjacentElement('afterend', section);
  tab.classList.toggle('active', wrongBookState.tab === 'finished_handout');
  tab.setAttribute('aria-selected', wrongBookState.tab === 'finished_handout' ? 'true' : 'false');
}

async function loadFinishedSource(studentId, seq) {
  try {
    var status = await (await wrongBookApi('/api/finished-handout-wrong-book/status')).json();
    if (seq !== wrongBookState.requestSeq) return;
    if (!status.available) {
      wrongBookState.finishedNotice = '成品讲义错题暂不可用：' + String(status.reason || '尚未配置');
      renderFinishedSource();
      return;
    }
    var book = await (await wrongBookApi('/api/finished-handout-wrong-book/' + encodeURIComponent(studentId))).json();
    if (seq !== wrongBookState.requestSeq) return;
    wrongBookState.finished = book;
    wrongBookState.finishedAvailable = true;
    renderFinishedSource();
  } catch (error) {
    if (seq === wrongBookState.requestSeq) {
      wrongBookState.finished = null; wrongBookState.finishedAvailable = false;
      renderFinishedSource();
      showError('成品讲义错题暂不可用：' + (error.message || '访问失败'));
    }
  }
}

async function initWrongBookPage() {
  var params = new URLSearchParams(window.location.search);
  // 讲义页「去错题本勾题」带 pick=handout：显示底部返回条，勾完把题号带回讲义页。
  wrongBookState.pickMode = params.get('pick') === 'handout';
  if (wrongBookState.pickMode) {
    document.body.classList.add('pick-mode');
    var pickBanner = document.getElementById('pickBanner');
    if (pickBanner) pickBanner.hidden = false;
    var pickBar = document.getElementById('pickBar');
    if (pickBar) pickBar.hidden = false;
  }

  var requestedRange = params.get('range');
  var knownRange = WRONG_BOOK_RANGES.some(function (item) {
    return item.key === requestedRange;
  });
  wrongBookState.range = knownRange ? requestedRange : 'all';
  var requestedTab = params.get('tab');
  wrongBookState.tab = requestedTab === 'homework' || requestedTab === 'handout' ? requestedTab : 'game';
  var rangeSelect = document.getElementById('rangeSelect');
  if (rangeSelect) rangeSelect.value = wrongBookState.range;
  bindEvents();
  updatePickBar();
  try {
    await loadStudents();
    await loadIssueReports();
    await loadWrongBook();
  } catch (error) {
    showError(error.message || '读取错题本失败');
    setStatus('');
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initWrongBookPage);
} else {
  initWrongBookPage();
}
