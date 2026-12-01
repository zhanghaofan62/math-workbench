/* 学生课时规划管理：按周课表（周一到周五 × 本周实际时间段，数学 / 物理同表不同色）。
 * 三个数字：预估目标 goal_percent、实际完成 actual_percent、目标达成度 = 实际 ÷ 预估 × 100。
 * 课表的行由本周实际课次的时间决定：没有课的时间不显示；改时间/删课，行随之变化。
 * 注意：本项目禁用正则后行断言（(?<! / (?<=)），旧 Safari/WebView 会整页死锁。
 */
(function () {
  'use strict';

  var API = '/api/lesson-plan';
  var HEAT_LEVELS = ['none', 'low', 'warn', 'mid', 'good', 'full'];
  var HEAT_LABELS = {
    none: '未评估',
    low: '达成 < 50%',
    warn: '达成 50–69%',
    mid: '达成 70–89%',
    good: '达成 90–99%',
    full: '达成 ≥ 100%'
  };
  var MAX_WEEKS_JS = 40;
  var MAX_TOPIC_LENGTH = 200;
  var MAX_GOAL_LENGTH = 600;
  var VIEW_KEY = 'mathbank.lessonPlanView';
  var LAYOUT_KEY = 'mathbank.lessonPlanLayout';

  var state = {
    payload: null,
    week: 1,
    editing: null,
    busy: false,
    lastSubject: 'math',
    // 视图：timetable = 一屏一周的周课表；all = 全部课程（整学期总览，可动态改内容）。
    view: 'all',
    // 全部课程的展示形式：list = 明细列表（可改内容）；blocks = 方块总览（只写课程名，按周排格）。
    layout: 'list',
    allFilter: 'all',
    allSubject: 'all',
    allQuery: '',
    collapsed: {},
    editingRow: null
  };

  function $(id) { return document.getElementById(id); }

  function esc(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function toast(message, isError) {
    var el = $('toast');
    el.textContent = message;
    el.className = 'toast' + (isError ? ' error' : '');
    window.clearTimeout(toast._timer);
    toast._timer = window.setTimeout(function () {
      el.className = 'toast hidden';
    }, isError ? 5200 : 2600);
  }

  function setSaveState(text, kind) {
    var el = $('saveState');
    el.textContent = text;
    el.className = 'save-state' + (kind ? ' ' + kind : '');
  }

  function api(path, options) {
    var opts = options || {};
    var headers = { 'Content-Type': 'application/json' };
    if (window.__localToken) { headers['X-Local-Token'] = window.__localToken; }
    var request = { cache: 'no-store', method: opts.method || 'GET' };
    if (opts.body !== undefined) { request.body = JSON.stringify(opts.body); }
    request.headers = headers;
    return fetch(path, request).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (!res.ok) {
          var detail = data && (data.detail || data.message);
          if (detail && typeof detail !== 'string') { detail = JSON.stringify(detail); }
          var error = new Error(detail || ('请求失败（HTTP ' + res.status + '）'));
          error.status = res.status;
          throw error;
        }
        return data;
      });
    });
  }

  /* ---------------------------- 数据 ---------------------------- */
  function plan() { return state.payload ? state.payload.plan : null; }
  function weekdays() { return (state.payload && state.payload.weekdays) || []; }
  function allItems() { return (state.payload && state.payload.items) || []; }

  function subjectMeta(key) {
    var list = (state.payload && state.payload.subjects) || [];
    for (var i = 0; i < list.length; i += 1) {
      if (list[i].key === key) { return list[i]; }
    }
    return { key: key, label: key === 'physics' ? '物理' : '数学', color: '#6d28d9' };
  }

  function defaultTimes() {
    var value = plan() && plan().default_times;
    if (value && value.start && value.end) { return value; }
    return { start: '15:30', end: '16:30' };
  }

  function clockMinutes(text) {
    var parts = String(text || '').split(':');
    if (parts.length !== 2) { return null; }
    var hour = Number(parts[0]);
    var minute = Number(parts[1]);
    if (isNaN(hour) || isNaN(minute)) { return null; }
    return hour * 60 + minute;
  }

  function durationText(start, end) {
    var a = clockMinutes(start);
    var b = clockMinutes(end);
    if (a === null || b === null || b <= a) { return ''; }
    var minutes = b - a;
    var hours = Math.round(minutes / 6) / 10;
    var text = hours + ' 小时';
    return minutes >= 60 && minutes % 60 === 0 ? (minutes / 60) + ' 小时' : text;
  }

  function pad2(value) { return value < 10 ? '0' + value : String(value); }

  function isoDate(date) {
    return date.getFullYear() + '-' + pad2(date.getMonth() + 1) + '-' + pad2(date.getDate());
  }

  function parseIsoDate(text) {
    var parts = String(text || '').split('-');
    if (parts.length !== 3) { return null; }
    var date = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    return isNaN(date.getTime()) ? null : date;
  }

  function todayIso() {
    var now = new Date();
    return isoDate(new Date(now.getFullYear(), now.getMonth(), now.getDate()));
  }

  function totalWeeks() {
    var spans = (state.payload && state.payload.week_spans) || [];
    var value = plan() && Number(plan().weeks) || 0;
    return Math.max(1, spans.length, value);
  }

  function spanFor(week) {
    var spans = (state.payload && state.payload.week_spans) || [];
    for (var i = 0; i < spans.length; i += 1) {
      if (Number(spans[i].week_no) === Number(week)) { return spans[i]; }
    }
    return null;
  }

  function weekSummary(week) {
    var rows = (state.payload && state.payload.weeks) || [];
    for (var i = 0; i < rows.length; i += 1) {
      if (Number(rows[i].week_no) === Number(week)) { return rows[i].summary || {}; }
    }
    return null;
  }

  function weekRows(week) {
    var rows = (state.payload && state.payload.weeks) || [];
    for (var i = 0; i < rows.length; i += 1) {
      if (Number(rows[i].week_no) === Number(week)) { return rows[i].rows || []; }
    }
    return [];
  }

  function dateForColumn(week, weekday) {
    var base = parseIsoDate(plan() && plan().start_date);
    if (!base) { return { iso: '', short: '', isToday: false }; }
    var date = new Date(base.getTime() + ((Number(week) - 1) * 7 + (Number(weekday) - 1)) * 86400000);
    return {
      iso: isoDate(date),
      short: pad2(date.getMonth() + 1) + '/' + pad2(date.getDate()),
      isToday: isoDate(date) === todayIso()
    };
  }

  function itemAt(week, weekday, start, end) {
    var items = allItems();
    for (var i = 0; i < items.length; i += 1) {
      var item = items[i];
      if (Number(item.week_no) === Number(week) &&
        Number(item.weekday) === Number(weekday) &&
        item.start_time === start && item.end_time === end) {
        return item;
      }
    }
    return null;
  }

  function itemAtStart(week, weekday, start, excludeId) {
    var items = allItems();
    for (var i = 0; i < items.length; i += 1) {
      var item = items[i];
      if (String(item.id) === String(excludeId)) { continue; }
      if (Number(item.week_no) === Number(week) &&
        Number(item.weekday) === Number(weekday) &&
        item.start_time === start) {
        return item;
      }
    }
    return null;
  }

  function findItem(id) {
    var items = allItems();
    for (var i = 0; i < items.length; i += 1) {
      if (String(items[i].id) === String(id)) { return items[i]; }
    }
    return null;
  }

  function currentWeek() {
    var value = state.payload && Number(state.payload.current_week);
    if (!value) { return 1; }
    return Math.max(1, Math.min(value, totalWeeks()));
  }

  /* ---------------------------- 渲染 ---------------------------- */
  function render() {
    if (!state.payload) { return; }
    state.week = Math.max(1, Math.min(Number(state.week) || 1, totalWeeks()));
    var showingAll = state.view === 'all';
    renderPlanBar();
    renderViewTabs();
    renderStats();
    $('weekbar').classList.toggle('view-hidden', showingAll);
    $('timetablePanel').classList.toggle('view-hidden', showingAll);
    $('allPanel').classList.toggle('view-hidden', !showingAll);
    if (showingAll) {
      renderAllLessons();
      return;
    }
    renderWeekNav();
    renderTimetable();
    renderLegend();
  }

  function savedView() {
    try {
      var value = window.localStorage.getItem(VIEW_KEY);
      return value === 'timetable' || value === 'all' ? value : 'all';
    } catch (err) {
      return 'all';
    }
  }

  function rememberView(view) {
    try { window.localStorage.setItem(VIEW_KEY, view); } catch (err) { /* 隐私模式忽略 */ }
  }

  function setView(view) {
    var next = view === 'timetable' ? 'timetable' : 'all';
    if (next === state.view) { return; }
    state.view = next;
    state.editingRow = null;
    rememberView(next);
    render();
  }

  function savedLayout() {
    try {
      var value = window.localStorage.getItem(LAYOUT_KEY);
      return value === 'blocks' ? 'blocks' : 'list';
    } catch (err) {
      return 'list';
    }
  }

  function rememberLayout(layout) {
    try { window.localStorage.setItem(LAYOUT_KEY, layout); } catch (err) { /* 隐私模式忽略 */ }
  }

  function setLayout(layout) {
    var next = layout === 'blocks' ? 'blocks' : 'list';
    if (next === state.layout) { return; }
    state.layout = next;
    state.editingRow = null;
    rememberLayout(next);
    renderAllLessons();
  }

  function renderLayoutTabs() {
    Array.prototype.forEach.call($('layoutTabs').querySelectorAll('[data-layout]'), function (btn) {
      btn.classList.toggle('active', btn.getAttribute('data-layout') === state.layout);
    });
  }

  function renderViewTabs() {
    var showingAll = state.view === 'all';
    $('viewTimetable').classList.toggle('active', !showingAll);
    $('viewAll').classList.toggle('active', showingAll);
    $('viewTimetable').setAttribute('aria-selected', showingAll ? 'false' : 'true');
    $('viewAll').setAttribute('aria-selected', showingAll ? 'true' : 'false');
    $('viewAllCount').textContent = String(allItems().length);
    $('viewHint').textContent = showingAll
      ? '全部课程：按周列出整学期排课。「列表」看目标/状态、点内容直接改、上下互换顺序；「方块」只看课程名字、每列一周，一眼看出排到哪一周。'
      : '周课表：一屏一周，行 = 本周实际用到的上课时间；点课次改时间与状态。要看整学期排课，点上面的「全部课程」。';
  }

  function renderPlanBar() {
    var value = plan();
    if (!value) { return; }
    var phaseSuffix = state.view === 'all' ? '全部课程（数学 / 物理）' : '周课表（数学 / 物理）';
    var fields = [
      ['studentName', value.student_name || ''],
      ['startDate', value.start_date || ''],
      ['planWeeks', String(value.weeks || '')],
      ['hoursPerWeek', String(value.hours_per_week || '')]
    ];
    fields.forEach(function (pair) {
      var el = $(pair[0]);
      if (el && document.activeElement !== el) { el.value = pair[1]; }
    });
    $('planPhase').textContent = value.student_name
      ? value.student_name + ' · ' + phaseSuffix
      : (state.view === 'all' ? '全部课程 · 数学 / 物理' : '周课表 · 数学 / 物理同表');
    $('planNote').textContent = value.note || '';
    document.title = (value.student_name ? value.student_name + ' · ' : '') + '学生课时规划管理';
  }

  function renderWeekNav() {
    var span = spanFor(state.week) || {};
    $('weekTitle').textContent = '第 ' + state.week + ' 周';
    $('weekRange').textContent = span.range_text || (plan() && plan().start_date ? '' : '未设开始日期');
    var badge = $('weekBadge');
    badge.className = 'week-badge' + (Number(state.week) === currentWeek() ? '' : ' hidden');
    $('prevWeek').disabled = state.week <= 1;
    $('nextWeek').disabled = state.week >= totalWeeks();
    $('todayWeek').disabled = Number(state.week) === currentWeek();
    var summary = weekSummary(state.week) || {};
    $('weekStatsInline').innerHTML =
      '本周已上 <b>' + esc(formatNumber(summary.finished_hours)) + '</b> / 排课 <b>' +
      esc(formatNumber(summary.planned_hours)) + '</b> 小时 · 共 <b>' + esc(String(summary.total || 0)) +
      '</b> 节，已评估 <b>' + esc(String(summary.finished || 0)) + '</b> 节';
  }

  function formatNumber(value) {
    var number = Number(value || 0);
    return Math.round(number * 10) / 10;
  }

  function statCard(card) {
    return '<div class="stat ' + (card.cls || '') + '">' +
      '<div class="label">' + esc(card.label) + '</div>' +
      '<div class="value">' + card.value + '</div>' +
      '<div class="hint">' + esc(card.hint) + '</div>' +
      '</div>';
  }

  function renderStats() {
    var overall = (state.payload && state.payload.summary) || {};
    var math = subjectMeta('math').summary || {};
    var physics = subjectMeta('physics').summary || {};
    var overallWeighted = overall.weighted_completion;
    var firstCard;
    if (state.view === 'all') {
      var counts = allCounts();
      firstCard = {
        label: '后续待上',
        value: counts.upcoming + ' <small>节 / ' + formatNumber(counts.upcomingHours) + ' 小时</small>',
        hint: '已完成 ' + counts.done + ' 节 · 顺延 / 取消 ' + counts.skipped +
          ' 节 · 全学期共 ' + counts.all + ' 节',
        cls: 'accent'
      };
    } else {
      var week = weekSummary(state.week) || {};
      var isCurrent = Number(state.week) === currentWeek();
      firstCard = {
        label: (isCurrent ? '本周已上' : '该周已上') + '课时',
        value: formatNumber(week.finished_hours) + ' <small>/ ' + formatNumber(week.planned_hours) + ' 小时</small>',
        hint: '本周共 ' + (week.total || 0) + ' 节，已评估 ' + (week.finished || 0) + ' 节',
        cls: 'accent'
      };
    }
    var cards = [
      firstCard,
      {
        label: '累计已上 / 总规划',
        value: formatNumber(overall.finished_hours) + ' <small>/ ' + formatNumber(overall.planned_hours) + ' 小时</small>',
        hint: '共 ' + (overall.total || 0) + ' 节课，已评估 ' + (overall.finished || 0) + ' 节' +
          (overallWeighted === null || overallWeighted === undefined ? '' : ' · 加权达成度 ' + overallWeighted + '%'),
        cls: ''
      },
      {
        label: '数学',
        value: formatNumber(math.finished_hours) + ' <small>/ ' + formatNumber(math.planned_hours) + ' 小时</small>',
        hint: '已上 ' + (math.finished || 0) + ' / ' + (math.total || 0) + ' 节' +
          (math.weighted_completion === null || math.weighted_completion === undefined
            ? '' : ' · 加权达成度 ' + math.weighted_completion + '%') +
          (math.beyond_exam > 0 ? ' · ' + math.beyond_exam + ' 节排在一模后' : ''),
        cls: 'math'
      },
      {
        label: '物理',
        value: formatNumber(physics.finished_hours) + ' <small>/ ' + formatNumber(physics.planned_hours) + ' 小时</small>',
        hint: '已上 ' + (physics.finished || 0) + ' / ' + (physics.total || 0) + ' 节' +
          (physics.weighted_completion === null || physics.weighted_completion === undefined
            ? '' : ' · 加权达成度 ' + physics.weighted_completion + '%') +
          (physics.beyond_exam > 0 ? ' · ' + physics.beyond_exam + ' 节排在一模后' : ''),
        cls: 'physics'
      }
    ];
    $('stats').innerHTML = cards.map(statCard).join('');
  }

  function renderTimetable() {
    var days = weekdays();
    var rows = weekRows(state.week);
    var html = '<div class="tt-corner">时间<small>周一到周五</small></div>';
    days.forEach(function (day) {
      var info = dateForColumn(state.week, day.key);
      html += '<div class="tt-day' + (info.isToday ? ' is-today' : '') + '">' +
        esc(day.label) + '<small>' + esc(info.short || '—') + '</small></div>';
    });
    if (!rows.length) {
      html += '<div class="tt-empty" style="grid-column:1/-1">' +
        '<i class="fa-regular fa-calendar" aria-hidden="true"></i>' +
        '<b>本周还没有排课</b>' +
        '<span>点右上角「新增课次」，或从别的周复制安排；只有实际有课的时间才会出现在这里。</span>' +
        '<button class="primary-btn" type="button" data-add-blank="1" style="margin-top:6px">' +
        '<i class="fa-solid fa-plus" aria-hidden="true"></i> 新增本周第一节</button>' +
        '</div>';
      $('ttGrid').innerHTML = html;
      return;
    }
    rows.forEach(function (row) {
      html += '<div class="tt-period"><b>' + esc(row.time_text) + '</b><span>' +
        esc(hoursText(row.minutes)) + '</span></div>';
      days.forEach(function (day) {
        var item = itemAt(state.week, day.key, row.start, row.end);
        html += item ? lessonCard(item)
          : emptyCell(day.key, row.start, row.end);
      });
    });
    $('ttGrid').innerHTML = html;
  }

  function hoursText(minutes) {
    var hours = Math.round(Number(minutes || 0) / 6) / 10;
    return hours + ' 小时';
  }

  function lessonCard(item) {
    var subject = subjectMeta(item.subject);
    var level = item.heat_level || 'none';
    var completion = item.completion_percent;
    var actual = item.actual_percent;
    var heatText = completion === null || completion === undefined ? '未评估' : '达成 ' + completion + '%';
    var fill = actual === null || actual === undefined ? 0 : Math.max(0, Math.min(100, Number(actual)));
    var marker = item.goal_percent === null || item.goal_percent === undefined
      ? 0 : Math.max(0, Math.min(100, Number(item.goal_percent)));
    var note = item.actual_note
      ? '<p class="lesson-note" title="' + esc(item.actual_note) + '">' + esc(item.actual_note) + '</p>'
      : '';
    var label = item.subject_label + ' ' + item.weekday_label + ' ' + item.time_text + '：' +
      (item.topic || '未命名课次') + (completion === null ? '' : '，' + heatText);
    return '<article class="lesson subject-' + esc(item.subject) + (item.reachable === false ? ' beyond-exam' : '') +
      '" data-id="' + esc(item.id) + '" tabindex="0" role="button" aria-label="' + esc(label) + '">' +
      '<div class="lesson-head">' +
      '<span class="subject-tag">' + esc(subject.label) + '</span>' +
      '<span class="heat-pill heat-' + esc(level) + '">' + esc(heatText) + '</span>' +
      '<span class="lesson-status status-' + esc(item.status) + '">' + esc(item.status_label || '') + '</span>' +
      '</div>' +
      '<h4 class="lesson-topic">' + esc(item.topic || '未填写内容') + '</h4>' +
      '<div class="lesson-meta">' +
      '<span>' + esc(item.duration_text || hoursText(item.duration_minutes)) + '</span>' +
      '<span class="dot">·</span><span>' + esc(item.date_text || '') + '</span>' +
      '</div>' +
      '<div class="lesson-metrics">' +
      '<span>实际 <b>' + esc(actual === null || actual === undefined ? '—' : actual + '%') + '</b></span>' +
      '<span>目标 <b>' + esc((item.goal_percent || 0) + '%') + '</b></span>' +
      '</div>' +
      '<div class="lesson-bar" style="color:' + esc(subject.color) + '"><i style="width:' + fill +
      '%"></i><b style="left:' + marker + '%"></b></div>' +
      note +
      '</article>';
  }

  function emptyCell(weekday, start, end) {
    return '<div class="tt-cell empty" data-add="1" data-weekday="' + weekday +
      '" data-start="' + esc(start) + '" data-end="' + esc(end) + '"' +
      ' role="button" tabindex="0" aria-label="添加' + esc(start + '–' + end) + '的课">' +
      '<i class="fa-solid fa-plus" aria-hidden="true"></i>' +
      '<span>添加课次</span>' +
      '<small>' + esc(start + '–' + end) + '</small>' +
      '</div>';
  }

  function renderLegend() {
    var html = '<span class="item"><i class="swatch math"></i>数学</span>' +
      '<span class="item"><i class="swatch physics"></i>物理</span>';
    html += HEAT_LEVELS.map(function (level) {
      return '<span class="item"><i class="heat-swatch heat-' + level + '"></i>' +
        esc(HEAT_LABELS[level]) + '</span>';
    }).join('');
    html += '<span class="hint">行 = 本周实际用到的上课时间；点课次看掌握情况并改时间，点空格子或「新增课次」加课</span>';
    $('legend').innerHTML = html;
  }

  /* ---------------------------- 全部课程（学期总览） ---------------------------- */
  function lessonBucket(item) {
    if (item.status === 'done' || (item.actual_percent !== null && item.actual_percent !== undefined)) {
      return 'done';
    }
    if (item.status === 'skipped') { return 'skipped'; }
    return 'upcoming';
  }

  function allCounts() {
    var counts = {
      all: 0, upcoming: 0, done: 0, skipped: 0,
      allHours: 0, upcomingHours: 0, doneHours: 0, skippedHours: 0
    };
    allItems().forEach(function (item) {
      var bucket = lessonBucket(item);
      var hours = Number(item.duration_minutes || 0) / 60;
      counts.all += 1;
      counts[bucket] += 1;
      counts[bucket + 'Hours'] += hours;
      counts.allHours += hours;
    });
    return counts;
  }

  function matchesAllFilters(item) {
    if (state.allSubject !== 'all' && item.subject !== state.allSubject) { return false; }
    if (state.allFilter !== 'all' && lessonBucket(item) !== state.allFilter) { return false; }
    if (!state.allQuery) { return true; }
    var haystack = [
      item.topic, item.goal_text, item.actual_note,
      item.subject_label, item.weekday_label, item.date_text
    ].join(' ').toLowerCase();
    return haystack.indexOf(state.allQuery) !== -1;
  }

  function hasLessonRecord(item) {
    return item.status === 'done' ||
      (item.actual_percent !== null && item.actual_percent !== undefined);
  }

  function subjectOrder() {
    var map = {};
    ['math', 'physics'].forEach(function (subject) {
      var rows = allItems().filter(function (item) { return item.subject === subject; });
      rows.forEach(function (item, index) {
        var selfBlocked = hasLessonRecord(item);
        map[String(item.id)] = {
          index: index,
          count: rows.length,
          prevBlocked: selfBlocked || (index > 0 && hasLessonRecord(rows[index - 1])),
          nextBlocked: selfBlocked || (index < rows.length - 1 && hasLessonRecord(rows[index + 1]))
        };
      });
    });
    return map;
  }

  function allRowHtml(item, order) {
    var subject = subjectMeta(item.subject);
    var level = item.heat_level || 'none';
    var completion = item.completion_percent;
    var actual = item.actual_percent;
    var position = order[String(item.id)] || { index: 0, count: 1 };
    var editing = state.editingRow && String(state.editingRow.id) === String(item.id);
    var main;
    if (editing) {
      main = '<div class="aw-edit">' +
        '<label>本节课内容 <input type="text" data-edit-field="topic" maxlength="' + MAX_TOPIC_LENGTH +
        '" value="' + esc(item.topic || '') + '"></label>' +
        '<label>预估目标 <input type="text" data-edit-field="goal_text" maxlength="' + MAX_GOAL_LENGTH +
        '" value="' + esc(item.goal_text || '') + '"></label>' +
        '<div class="aw-edit-foot">' +
        '<button class="primary-btn" type="button" data-act="save-edit">保存</button>' +
        '<button class="ghost-btn" type="button" data-act="cancel-edit">取消</button>' +
        '<span class="aw-edit-tip">Enter 保存 · Esc 取消</span>' +
        '</div></div>';
    } else {
      main = '<div class="aw-topic" role="button" tabindex="0" data-act="inline-edit"' +
        ' title="点一下直接改本节课内容">' + esc(item.topic || '未填写内容') + '</div>' +
        (item.goal_text ? '<div class="aw-goal"><b>目标：</b>' + esc(item.goal_text) + '</div>' : '') +
        (item.actual_note ? '<div class="aw-note">批注：' + esc(item.actual_note) + '</div>' : '');
    }
    var heatText = completion === null || completion === undefined ? '未评估' : '达成 ' + completion + '%';
    var actualText = actual === null || actual === undefined ? '实际未填' : '实际 ' + actual + '%';
    if (completion !== null && completion !== undefined) { actualText += ' · 达成 ' + completion + '%'; }
    return '<div class="aw-row subject-' + esc(item.subject) +
      (item.reachable === false ? ' beyond-exam' : '') + (editing ? ' is-editing' : '') +
      '" data-id="' + esc(item.id) + '">' +
      '<div class="aw-when"><b>' + esc(item.weekday_label || '') + '</b><span>' +
      esc(item.date_text || '—') + '</span><small>' + esc(item.time_text || '') + '</small></div>' +
      '<div class="aw-main">' + main + '</div>' +
      '<div class="aw-state">' +
      '<span class="subject-tag">' + esc(subject.label) + '</span>' +
      '<span class="heat-pill heat-' + esc(level) + '">' + esc(heatText) + '</span>' +
      '<span class="lesson-status status-' + esc(item.status) + '">' +
      esc(item.status_label || '') + '</span>' +
      '<span class="aw-actual">' + esc(actualText) + '</span>' +
      '</div>' +
      '<div class="aw-actions">' +
      '<button class="aw-btn" type="button" data-act="shift-up"' +
      ' title="' + (position.prevBlocked
        ? '上一节已经上过课（有完成记录），不能直接换顺序；要改内容请点内容'
        : '和上一节同类课互换内容（顺序提前一节）') + '"' +
      (position.index <= 0 || position.prevBlocked ? ' disabled' : '') + '>↑ 上移</button>' +
      '<button class="aw-btn" type="button" data-act="shift-down"' +
      ' title="' + (position.nextBlocked
        ? '下一节已经上过课（有完成记录），不能直接换顺序；要改内容请点内容'
        : '和下一节同类课互换内容（顺序推后一节）') + '"' +
      (position.index >= position.count - 1 || position.nextBlocked ? ' disabled' : '') +
      '>↓ 下移</button>' +
      '<button class="aw-btn warn" type="button" data-act="postpone"' +
      ' title="这节没上：顺延到下一节同类课，后面的同类课依次后移">顺延</button>' +
      '<button class="aw-btn" type="button" data-act="detail"' +
      ' title="打开完整编辑：改时间 / 状态 / 实际完成 / 批注，也可以删除">详情</button>' +
      '</div></div>';
  }

  function renderAllLessons() {
    var list = $('allList');
    if (!list) { return; }
    var counts = allCounts();
    Array.prototype.forEach.call($('allFilters').querySelectorAll('[data-count]'), function (el) {
      el.textContent = String(counts[el.getAttribute('data-count')] || 0);
    });
    Array.prototype.forEach.call($('allFilters').querySelectorAll('[data-filter]'), function (el) {
      el.classList.toggle('active', el.getAttribute('data-filter') === state.allFilter);
    });
    if ($('allSubject').value !== state.allSubject) { $('allSubject').value = state.allSubject; }
    if (document.activeElement !== $('allSearch') && $('allSearch').value !== state.allQuery) {
      $('allSearch').value = state.allQuery;
    }

    var spans = (state.payload && state.payload.week_spans) || [];
    var planWeeks = Number((plan() && plan().weeks) || 0) || totalWeeks();
    var current = currentWeek();
    var order = subjectOrder();
    var groups = [];
    var shownCount = 0;
    var shownMinutes = 0;
    spans.forEach(function (span) {
      var week = Number(span.week_no);
      var rows = allItems().filter(function (item) {
        return Number(item.week_no) === week && matchesAllFilters(item);
      });
      if (!rows.length) { return; }
      groups.push({ week: week, span: span, rows: rows });
      rows.forEach(function (item) {
        shownCount += 1;
        shownMinutes += Number(item.duration_minutes || 0);
      });
    });

    var beyondCount = allItems().filter(function (item) { return item.reachable === false; }).length;
    $('allSummary').innerHTML =
      '共 <b>' + counts.all + '</b> 节 · <b>' + formatNumber(counts.allHours) + '</b> 小时　｜　' +
      '后续 <b>' + counts.upcoming + '</b> 节 · <b>' + formatNumber(counts.upcomingHours) + '</b> 小时　｜　' +
      '已完成 <b>' + counts.done + '</b> 节　｜　顺延 / 取消 <b>' + counts.skipped + '</b> 节　｜　' +
      (beyondCount ? '超出规划周数（置灰） <b>' + beyondCount + '</b> 节　｜　' : '') +
      '当前显示 <b>' + shownCount + '</b> 节 · <b>' + formatNumber(shownMinutes / 60) + '</b> 小时';

    var blocksMode = state.layout === 'blocks';
    $('allList').classList.toggle('view-hidden', blocksMode);
    $('allBlocksWrap').classList.toggle('view-hidden', !blocksMode);
    $('bwLegend').classList.toggle('view-hidden', !blocksMode);
    $('allHorizon').classList.toggle('view-hidden', !blocksMode);
    renderLayoutTabs();
    if (blocksMode) {
      renderBlocks(groups);
      return;
    }

    if (!groups.length) {
      list.innerHTML = '<div class="aw-empty">' +
        '<i class="fa-regular fa-folder-open" aria-hidden="true"></i><br>' +
        '这个筛选下没有课次。把筛选切回「全部」，或者点右上角「新增课次」。</div>';
      return;
    }

    list.innerHTML = groups.map(function (group) {
      var week = group.week;
      var collapsed = !!state.collapsed[week];
      var mathCount = 0;
      var physicsCount = 0;
      var doneCount = 0;
      var minutes = 0;
      group.rows.forEach(function (item) {
        if (item.subject === 'math') { mathCount += 1; } else { physicsCount += 1; }
        if (lessonBucket(item) === 'done') { doneCount += 1; }
        minutes += Number(item.duration_minutes || 0);
      });
      var tag = '';
      if (week === current) { tag = '<span class="aw-week-tag">本周</span>'; }
      else if (week > planWeeks) {
        tag = '<span class="aw-week-tag outside" title="超出规划周数（例如一模后继续）">规划外</span>';
      }
      return '<section class="aw-group' + (collapsed ? ' collapsed' : '') +
        '" data-week-group="' + week + '">' +
        '<header class="aw-head">' +
        '<b>第 ' + week + ' 周</b>' +
        '<span class="aw-range">' + esc(group.span.range_text || '') + '</span>' + tag +
        '<span class="aw-sum">共 <b>' + group.rows.length + '</b> 节 · 数学 ' + mathCount +
        ' · 物理 ' + physicsCount + ' · 已上 ' + doneCount + ' · <b>' +
        formatNumber(minutes / 60) + '</b> 小时</span>' +
        '<button class="aw-toggle" type="button" data-act="collapse" data-week="' + week + '">' +
        (collapsed ? '展开 ▾' : '收起 ▴') + '</button>' +
        '<button class="aw-btn" type="button" data-act="add-week" data-week="' + week + '">' +
        '<i class="fa-solid fa-plus" aria-hidden="true"></i> 加一节</button>' +
        '</header>' +
        '<div class="aw-body">' +
        group.rows.map(function (item) { return allRowHtml(item, order); }).join('') +
        '</div></section>';
    }).join('');
  }

  /* 方块总览：每列一周，方块里只写课程名字；列头是日期范围，最后一列标「终点」，
   * 顶部一行直接写「排到第几周、最后一节是哪天」，不用滑到底也知道规划到哪。 */
  function blockHtml(item) {
    var done = lessonBucket(item) === 'done';
    var title = [
      item.subject_label, item.weekday_label, item.date_text, item.time_text,
      item.topic || '未填写内容'
    ].join(' · ');
    if (item.status_label) { title += ' · ' + item.status_label; }
    if (item.actual_percent !== null && item.actual_percent !== undefined) {
      title += ' · 实际 ' + item.actual_percent + '%';
    }
    return '<div class="bw-block subject-' + esc(item.subject) + (done ? ' is-done' : '') +
      (item.reachable === false ? ' beyond-exam' : '') + '" role="button" tabindex="0"' +
      ' data-block-id="' + esc(item.id) + '" title="' + esc(title) + '">' +
      esc(item.topic || '未填写内容') + '</div>';
  }

  function horizonText() {
    var items = allItems();
    if (!items.length) { return '还没有排课：点下面任意一周的「＋」加第一节。'; }
    var last = null;
    items.forEach(function (item) {
      if (!last || String(item.lesson_date || '') > String(last.lesson_date || '')) { last = item; }
    });
    var span = spanFor(last.week_no) || {};
    var beyond = items.filter(function (item) { return item.reachable === false; }).length;
    return '左右滑动看整学期：现在排到 <b>第 ' + last.week_no + ' 周</b>（' +
      esc(span.range_text || '') + '），最后一节是 <b>' + esc(last.date_text || '') + ' ' +
      esc(last.weekday_label || '') + '</b>「' + esc(last.topic || '未填写内容') + '」' +
      (beyond > 0 ? '；其中 <b>' + beyond + '</b> 节超出一模规划周数（已淡化）。' : '。') +
      ' <button class="horizon-jump" type="button" data-jump-end="1">看终点 →</button>';
  }

  function renderBlocks(groups) {
    var byWeek = {};
    groups.forEach(function (group) { byWeek[group.week] = group.rows; });
    var lastWeek = 0;
    allItems().forEach(function (item) {
      lastWeek = Math.max(lastWeek, Number(item.week_no) || 0);
    });
    lastWeek = Math.max(1, lastWeek);
    var current = currentWeek();
    var html = '';
    for (var week = 1; week <= lastWeek; week += 1) {
      var span = spanFor(week) || {};
      var rows = byWeek[week] || [];
      var cls = 'bw-col' + (week === current ? ' is-current' : '') +
        (week === lastWeek ? ' is-end' : '');
      var head = '<div class="bw-week"><b>第 ' + week + ' 周' +
        (week === lastWeek ? ' · 终点' : '') + '</b><span>' +
        esc(span.range_text || '') + '</span></div>';
      var cell = rows.length
        ? rows.map(blockHtml).join('')
        : '<div class="bw-empty" role="button" tabindex="0" data-add-week="' + week +
          '" title="这一周没有符合条件的课次；点这里加一节">—</div>';
      html += '<div class="' + cls + '" data-block-week="' + week + '">' + head +
        '<div class="bw-cell">' + cell + '</div></div>';
    }
    $('allBlocks').innerHTML = html;
    $('allHorizon').innerHTML = horizonText();
  }

  function handleBlocksClick(event) {
    var add = event.target.closest('[data-add-week]');
    if (add) {
      addLesson(Number(add.getAttribute('data-add-week')));
      return;
    }
    var block = event.target.closest('[data-block-id]');
    if (block) { openEditor({ mode: 'edit', id: block.getAttribute('data-block-id') }); }
  }

  function handleBlocksKeydown(event) {
    if (event.key !== 'Enter' && event.key !== ' ') { return; }
    var target = event.target.closest('[data-add-week],[data-block-id]');
    if (!target) { return; }
    event.preventDefault();
    target.click();
  }

  function toggleWeekCollapsed(week) {
    state.collapsed[week] = !state.collapsed[week];
    renderAllLessons();
  }

  function locateCurrentWeek() {
    var week = currentWeek();
    var hadState = state.collapsed[week];
    state.collapsed[week] = false;
    if (hadState || !$('allList').querySelector('[data-week-group="' + week + '"]')) {
      renderAllLessons();
    }
    var target = $('allList').querySelector('[data-week-group="' + week + '"]');
    if (!target) {
      toast('当前筛选下第 ' + week + ' 周没有课次，把筛选切回「全部」再看');
      return;
    }
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    target.classList.add('is-current-flash');
    window.setTimeout(function () { target.classList.remove('is-current-flash'); }, 1400);
  }

  function startInlineEdit(id) {
    var item = findItem(id);
    if (!item) { return; }
    state.editingRow = { id: String(item.id) };
    renderAllLessons();
    var row = $('allList').querySelector('.aw-row[data-id="' + item.id + '"]');
    var input = row ? row.querySelector('[data-edit-field="topic"]') : null;
    if (input) {
      input.focus();
      var length = input.value.length;
      try { input.setSelectionRange(length, length); } catch (err) { /* time/type 控件忽略 */ }
    }
  }

  function cancelInlineEdit() {
    state.editingRow = null;
    renderAllLessons();
  }

  function saveInlineEdit(row) {
    if (!row || state.busy) { return; }
    var topicInput = row.querySelector('[data-edit-field="topic"]');
    var goalInput = row.querySelector('[data-edit-field="goal_text"]');
    if (!topicInput) { return; }
    var topic = topicInput.value.trim();
    var goalText = goalInput ? goalInput.value.trim() : '';
    if (!topic) {
      toast('先填本节课内容，再保存', true);
      topicInput.focus();
      return;
    }
    state.busy = true;
    setSaveState('保存中…', 'busy');
    api(API + '/items/' + row.getAttribute('data-id'), {
      method: 'PATCH',
      body: { topic: topic, goal_text: goalText }
    }).then(function (data) {
      state.editingRow = null;
      applyPayload(data);
      setSaveState('已保存', '');
      toast('内容已更新');
    }).catch(function (error) {
      setSaveState('保存失败', 'error');
      toast(error.message, true);
    }).then(function () {
      state.busy = false;
    });
  }

  function shiftItem(id, direction) {
    if (state.busy) { return; }
    state.busy = true;
    setSaveState('调整顺序中…', 'busy');
    api(API + '/items/' + id + '/shift', { method: 'POST', body: { direction: direction } })
      .then(function (data) {
        applyPayload(data);
        setSaveState('已保存', '');
        toast(data.message || '已互换内容');
      }).catch(function (error) {
        setSaveState('调整失败', 'error');
        toast(error.message, true);
      }).then(function () {
        state.busy = false;
      });
  }

  function handleAllListClick(event) {
    var target = event.target.closest('[data-act]');
    if (!target) { return; }
    var act = target.getAttribute('data-act');
    if (act === 'collapse') { toggleWeekCollapsed(Number(target.getAttribute('data-week'))); return; }
    if (act === 'add-week') { addLesson(Number(target.getAttribute('data-week'))); return; }
    var row = target.closest('.aw-row');
    if (!row) { return; }
    var id = row.getAttribute('data-id');
    if (act === 'inline-edit') { startInlineEdit(id); return; }
    if (act === 'save-edit') { saveInlineEdit(row); return; }
    if (act === 'cancel-edit') { cancelInlineEdit(); return; }
    if (act === 'shift-up') { shiftItem(id, 'up'); return; }
    if (act === 'shift-down') { shiftItem(id, 'down'); return; }
    if (act === 'postpone') { postponeLesson(id); return; }
    if (act === 'detail') { openEditor({ mode: 'edit', id: id }); }
  }

  function handleAllListKeydown(event) {
    var editInput = event.target.closest('[data-edit-field]');
    if (editInput) {
      if (event.key === 'Enter') {
        event.preventDefault();
        saveInlineEdit(editInput.closest('.aw-row'));
      } else if (event.key === 'Escape') {
        event.preventDefault();
        cancelInlineEdit();
      }
      return;
    }
    if (event.key !== 'Enter' && event.key !== ' ') { return; }
    var target = event.target.closest('[data-act]');
    if (!target || target.tagName === 'BUTTON') { return; }
    event.preventDefault();
    target.click();
  }

  /* ---------------------------- 编辑器 ---------------------------- */
  function buildWeekdayOptions() {
    $('fWeekday').innerHTML = weekdays().map(function (day) {
      return '<option value="' + day.key + '">' + esc(day.label) + '</option>';
    }).join('');
  }

  function openEditor(options) {
    var opts = options || {};
    var item = null;
    if (opts.mode === 'edit') {
      item = findItem(opts.id);
      if (!item) { return; }
    }
    buildWeekdayOptions();
    state.editing = {
      mode: item ? 'edit' : 'create',
      id: item ? item.id : null,
      subject: item ? item.subject : (opts.subject || state.lastSubject)
    };
    var defaults = defaultTimes();
    var weekday = item ? item.weekday : (opts.weekday || 1);
    $('editorTitle').textContent = item ? '课次详情与编辑' : '新增课次';
    $('fSubject').value = state.editing.subject;
    $('fWeek').value = String(item ? item.week_no : (opts.week || state.week));
    $('fWeekday').value = String(weekday);
    $('fStartTime').value = item ? item.start_time : (opts.start || defaults.start);
    $('fEndTime').value = item ? item.end_time : (opts.end || defaults.end);
    $('fStatus').value = item ? item.status : 'planned';
    $('fTopic').value = item ? item.topic : '';
    $('fGoalText').value = item ? item.goal_text : '';
    $('fGoalPercent').value = String(item ? item.goal_percent : 100);
    $('fActualPercent').value = item && item.actual_percent !== null && item.actual_percent !== undefined
      ? String(item.actual_percent) : '';
    $('fNote').value = item ? item.actual_note : '';
    $('deleteItem').style.display = item ? 'inline-flex' : 'none';
    $('postponeItem').style.display = item ? 'inline-flex' : 'none';
    renderPositionHint();
    updatePreview();
    $('editor').className = 'overlay';
    window.setTimeout(function () { $('fTopic').focus(); }, 40);
  }

  function renderPositionHint() {
    var box = $('positionHint');
    if (!box) { return; }
    var week = Number($('fWeek').value) || 1;
    var weekday = Number($('fWeekday').value) || 1;
    var start = $('fStartTime').value;
    var end = $('fEndTime').value;
    var date = dateForColumn(week, weekday);
    var parts = ['第 ' + week + ' 周 ' + weekdayLabel(weekday)];
    var duration = durationText(start, end);
    if (start && end) { parts.push(start + '–' + end); }
    if (duration) { parts.push('共 ' + duration); }
    if (date.iso) { parts.push(date.short); }
    var text = parts.join(' · ');
    var startMinutes = clockMinutes(start);
    var endMinutes = clockMinutes(end);
    if (startMinutes === null || endMinutes === null || endMinutes <= startMinutes) {
      text += '；结束时间必须晚于开始时间。';
    } else {
      var occupant = itemAtStart(week, weekday, start, state.editing ? state.editing.id : null);
      if (occupant) {
        text += '；这一格已经有「' + (occupant.topic || '未命名课次') + '」，保存会被拒绝，请换一个时间。';
      }
    }
    box.hidden = false;
    box.innerHTML = '<i class="fa-regular fa-calendar" aria-hidden="true"></i> ' + esc(text);
  }

  function weekdayLabel(key) {
    var days = weekdays();
    for (var i = 0; i < days.length; i += 1) {
      if (Number(days[i].key) === Number(key)) { return days[i].label; }
    }
    return '';
  }

  function closeEditor() {
    $('editor').className = 'overlay hidden';
    state.editing = null;
  }

  function updatePreview() {
    var goal = Number($('fGoalPercent').value);
    var raw = $('fActualPercent').value;
    var box = $('previewBox');
    if (raw === '' || raw === null) {
      box.innerHTML = '填了实际完成之后，这里会显示目标达成度。';
      return;
    }
    var actual = Number(raw);
    if (isNaN(goal) || goal <= 0 || isNaN(actual)) {
      box.innerHTML = '数字填完整才能算达成度。';
      return;
    }
    var completion = Math.round((actual / goal) * 100);
    var level = completion < 50 ? 'low' : (completion < 70 ? 'warn' : (completion < 90 ? 'mid' : (completion < 100 ? 'good' : 'full')));
    var verdict = completion >= 100 ? '达到 / 超过预估目标'
      : (completion >= 70 ? '基本达到目标，可小幅回炉' : '未达预期，建议下节课补');
    box.innerHTML = '实际 <strong>' + actual + '%</strong> ÷ 预估目标 <strong>' + goal + '%</strong> = ' +
      '达成 <strong>' + completion + '%</strong>' +
      '<span class="pill heat-' + level + '">' + esc(verdict) + '</span>';
  }

  function editorBody() {
    var rawActual = $('fActualPercent').value;
    var body = {
      subject: $('fSubject').value,
      week_no: Number($('fWeek').value),
      weekday: Number($('fWeekday').value),
      start_time: $('fStartTime').value,
      end_time: $('fEndTime').value,
      status: $('fStatus').value,
      topic: $('fTopic').value,
      goal_text: $('fGoalText').value,
      goal_percent: Number($('fGoalPercent').value),
      actual_note: $('fNote').value
    };
    if (rawActual === '') {
      body.actual_percent = null;
    } else {
      body.actual_percent = Number(rawActual);
    }
    return body;
  }

  function applyPayload(data) {
    if (!data || !data.plan) { return; }
    state.payload = data;
    render();
  }

  function saveItem() {
    if (!state.editing || state.busy) { return; }
    var body = editorBody();
    if (!body.topic.trim()) {
      toast('先填本节课内容，再保存', true);
      $('fTopic').focus();
      return;
    }
    var startMinutes = clockMinutes(body.start_time);
    var endMinutes = clockMinutes(body.end_time);
    if (startMinutes === null || endMinutes === null || endMinutes <= startMinutes) {
      toast('结束时间必须晚于开始时间', true);
      return;
    }
    state.busy = true;
    setSaveState('保存中…', 'busy');
    var request = state.editing.mode === 'edit'
      ? api(API + '/items/' + state.editing.id, { method: 'PATCH', body: body })
      : api(API + '/items', { method: 'POST', body: body });
    request.then(function (data) {
      state.lastSubject = body.subject;
      state.week = Math.max(1, Math.min(Number(body.week_no) || state.week, totalWeeks()));
      applyPayload(data);
      closeEditor();
      setSaveState('已保存', '');
      toast('课次已保存：第 ' + body.week_no + ' 周 ' + weekdayLabel(body.weekday) + ' ' +
        body.start_time + '–' + body.end_time);
    }).catch(function (error) {
      setSaveState('保存失败', 'error');
      toast(error.message, true);
    }).then(function () {
      state.busy = false;
    });
  }

  function deleteItem() {
    if (!state.editing || state.editing.mode !== 'edit' || state.busy) { return; }
    var item = findItem(state.editing.id);
    var name = item ? (item.topic || '这节课') : '这节课';
    if (!window.confirm('确定删除「' + name + '」？\n只删这一节；如果本周没有别的时间有课，这一行也会一起消失。')) { return; }
    state.busy = true;
    setSaveState('删除中…', 'busy');
    api(API + '/items/' + state.editing.id, { method: 'DELETE' }).then(function (data) {
      applyPayload(data);
      closeEditor();
      setSaveState('已保存', '');
      toast('课次已删除');
    }).catch(function (error) {
      setSaveState('删除失败', 'error');
      toast(error.message, true);
    }).then(function () {
      state.busy = false;
    });
  }

  function postponeLesson(id, options) {
    var opts = options || {};
    if (state.busy) { return; }
    var item = findItem(id);
    if (!item) { return; }
    var subject = item.subject_label || '同类';
    var name = item.topic || '这节课';
    var message = '把' + subject + '「' + name + '」顺延？\n\n' +
      '它会移到下一节' + subject + '课的位置，后面的' + subject + '课依次后移一格；' +
      '如果它是最后一节，就往后挪一周。\n\n' +
      '课次内容、目标、实际完成和状态都跟着这节课走；原来那一天就不再排这节课。\n\n' +
      '确定顺延吗？';
    if (!window.confirm(message)) { return; }
    state.busy = true;
    setSaveState('顺延中…', 'busy');
    api(API + '/items/' + id + '/postpone', { method: 'POST', body: {} }).then(function (data) {
      if (data.focus_week) {
        state.week = Math.max(1, Math.min(Number(data.focus_week) || state.week, totalWeeks()));
      }
      applyPayload(data);
      if (opts.fromEditor) { closeEditor(); }
      setSaveState('已保存', '');
      var first = data.moved && data.moved.length ? data.moved[data.moved.length - 1] : null;
      toast('已顺延 ' + (data.shifted || 1) + ' 节课：' +
        (first ? '「' + (first.topic || name) + '」现在在 ' + first.to_label : ''));
    }).catch(function (error) {
      setSaveState('顺延失败', 'error');
      toast(error.message, true);
    }).then(function () {
      state.busy = false;
    });
  }

  function postponeItem() {
    if (!state.editing || state.editing.mode !== 'edit') { return; }
    postponeLesson(state.editing.id, { fromEditor: true });
  }

  /* ---------------------------- 表头操作 ---------------------------- */
  function savePlanField(field, value) {
    var body = {};
    body[field] = value;
    setSaveState('保存中…', 'busy');
    api(API, { method: 'PATCH', body: body }).then(function (data) {
      applyPayload(data);
      setSaveState('已保存', '');
    }).catch(function (error) {
      setSaveState('保存失败', 'error');
      toast(error.message, true);
    });
  }

  function reflowDates() {
    setSaveState('重排中…', 'busy');
    api(API + '/reflow', { method: 'POST', body: {} }).then(function (data) {
      applyPayload(data);
      setSaveState('已保存', '');
      toast('已按开始日期重排 ' + (data.changed || 0) + ' 节课的日期');
    }).catch(function (error) {
      setSaveState('重排失败', 'error');
      toast(error.message, true);
    });
  }

  function resetPlan() {
    var ok = window.confirm('恢复默认排期会清空当前所有课次（包括已填的掌握情况与课堂反馈），再按默认方案重新生成 71 节课。\n确定继续吗？');
    if (!ok) { return; }
    setSaveState('重置中…', 'busy');
    api(API + '/reset', { method: 'POST', body: { confirm: 'reset' } }).then(function (data) {
      state.week = currentWeek();
      applyPayload(data);
      setSaveState('已保存', '');
      toast('已恢复默认排期');
    }).catch(function (error) {
      setSaveState('重置失败', 'error');
      toast(error.message, true);
    });
  }

  function clockText(total) {
    var value = Math.max(0, Math.min(23 * 60 + 59, Math.round(total)));
    return pad2(Math.floor(value / 60)) + ':' + pad2(value % 60);
  }

  function addLesson(weekOverride) {
    var week = Math.max(1, Math.min(
      Number(weekOverride) || Number(state.week) || 1,
      totalWeeks()
    ));
    var defaults = defaultTimes();
    var today = new Date().getDay();
    var weekday = today >= 1 && today <= 5 ? today : 1;
    var start = clockMinutes(defaults.start);
    var end = clockMinutes(defaults.end);
    if (start === null) { start = 15 * 60 + 30; }
    if (end === null || end <= start) { end = start + 60; }
    var minutes = end - start;
    var guard = 0;
    // 默认落在今天；今天这个时间已经有课就往后挪一小时，避免一打开就撞格。
    while (itemAtStart(week, weekday, clockText(start)) && guard < 30) {
      start = Math.min(start + 60, 23 * 60);
      if (start + minutes > 23 * 60 + 59) { break; }
      guard += 1;
    }
    openEditor({
      mode: 'create',
      week: week,
      weekday: weekday,
      start: clockText(start),
      end: clockText(Math.min(start + minutes, 23 * 60 + 59))
    });
  }

  /* ---------------------------- 家长专属二维码 ---------------------------- */
  function renderShare(data) {
    var share = (data && data.share) || {};
    var url = (data && data.url) || '';
    var host = $('shareQrHost');
    var warn = $('shareWarn');
    var off = $('shareOff');
    var active = !!share.active && !!share.token;

    $('shareUrl').textContent = active ? url : '尚未生成';
    if (active) {
      host.innerHTML = '<img class="share-qr" alt="家长专属二维码" src="' +
        esc('/api/lesson-plan/share/qrcode?t=' + encodeURIComponent(share.token)) + '">';
      warn.hidden = false;
      warn.textContent = '这个链接只通往该学生本人的课时规划课表：家长看不到别的学生，也进不了题库其它页面，且没有任何修改入口。';
      off.hidden = true;
    } else {
      host.innerHTML = '<div class="share-qr-fallback">还没有可用的家长链接<br>点下面「重新生成」创建</div>';
      warn.hidden = true;
      off.hidden = !(share.token !== undefined && !share.enabled);
    }
    $('copyShareUrl').disabled = !active;
  }

  function loadShare() {
    api(API + '/share').then(renderShare).catch(function (error) {
      toast(error.message, true);
    });
  }

  function openShare() {
    $('shareModal').className = 'overlay';
    $('shareQrHost').innerHTML = '<div class="share-qr-fallback">正在生成二维码…</div>';
    $('shareUrl').textContent = '—';
    loadShare();
  }

  function closeShare() {
    $('shareModal').className = 'overlay hidden';
  }

  function regenerateShare() {
    if (!window.confirm('重新生成后，之前发出去的二维码和链接会立刻失效，需要重新发给家长。继续吗？')) {
      return;
    }
    api(API + '/share', { method: 'POST', body: {} }).then(function (data) {
      renderShare(data);
      toast('已生成新的家长二维码，旧链接已失效');
    }).catch(function (error) {
      toast(error.message, true);
    });
  }

  function revokeShare() {
    if (!window.confirm('停用后家长打开链接会显示「链接不存在或已失效」。继续吗？')) {
      return;
    }
    api(API + '/share', { method: 'DELETE' }).then(function (data) {
      renderShare(data);
      toast('已停用家长链接');
    }).catch(function (error) {
      toast(error.message, true);
    });
  }

  function copyShareUrl() {
    var text = $('shareUrl').textContent || '';
    if (!text || text === '尚未生成') { return; }
    var done = function () { toast('链接已复制，可以直接发给家长'); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () { toast('复制失败，请手动选中链接', true); });
      return;
    }
    var helper = document.createElement('textarea');
    helper.value = text;
    document.body.appendChild(helper);
    helper.select();
    try { document.execCommand('copy'); done(); }
    catch (err) { toast('复制失败，请手动选中链接', true); }
    document.body.removeChild(helper);
  }

  function bindShare() {
    if (!$('shareBtn')) { return; }
    $('shareBtn').addEventListener('click', openShare);
    $('closeShare').addEventListener('click', closeShare);
    $('doneShare').addEventListener('click', closeShare);
    $('regenShare').addEventListener('click', regenerateShare);
    $('revokeShare').addEventListener('click', revokeShare);
    $('copyShareUrl').addEventListener('click', copyShareUrl);
    $('shareModal').addEventListener('click', function (event) {
      if (event.target === $('shareModal')) { closeShare(); }
    });
  }

  /* ---------------------------- 事件绑定 ---------------------------- */
  function bind() {
    $('ttGrid').addEventListener('click', function (event) {
      var blank = event.target.closest('[data-add-blank]');
      if (blank) {
        addLesson();
        return;
      }
      var addCell = event.target.closest('[data-add]');
      if (addCell) {
        openEditor({
          mode: 'create',
          week: state.week,
          weekday: Number(addCell.getAttribute('data-weekday')),
          start: addCell.getAttribute('data-start'),
          end: addCell.getAttribute('data-end')
        });
        return;
      }
      var cell = event.target.closest('[data-id]');
      if (cell) { openEditor({ mode: 'edit', id: cell.getAttribute('data-id') }); }
    });

    $('ttGrid').addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' && event.key !== ' ') { return; }
      var target = event.target.closest('[data-id],[data-add],[data-add-blank]');
      if (!target) { return; }
      event.preventDefault();
      target.click();
    });

    $('prevWeek').addEventListener('click', function () {
      if (state.week > 1) { state.week -= 1; render(); }
    });
    $('nextWeek').addEventListener('click', function () {
      if (state.week < totalWeeks()) { state.week += 1; render(); }
    });
    $('todayWeek').addEventListener('click', function () {
      state.week = currentWeek();
      render();
    });

    $('viewTabs').addEventListener('click', function (event) {
      var button = event.target.closest('[data-view]');
      if (button) { setView(button.getAttribute('data-view')); }
    });
    $('allFilters').addEventListener('click', function (event) {
      var chip = event.target.closest('[data-filter]');
      if (!chip) { return; }
      state.allFilter = chip.getAttribute('data-filter') || 'all';
      state.editingRow = null;
      renderAllLessons();
    });
    $('allSubject').addEventListener('change', function () {
      state.allSubject = this.value || 'all';
      state.editingRow = null;
      renderAllLessons();
    });
    $('allSearch').addEventListener('input', function () {
      state.allQuery = String(this.value || '').trim().toLowerCase();
      state.editingRow = null;
      renderAllLessons();
    });
    $('allList').addEventListener('click', handleAllListClick);
    $('allList').addEventListener('keydown', handleAllListKeydown);
    $('layoutTabs').addEventListener('click', function (event) {
      var button = event.target.closest('[data-layout]');
      if (button) { setLayout(button.getAttribute('data-layout')); }
    });
    $('allBlocks').addEventListener('click', handleBlocksClick);
    $('allBlocks').addEventListener('keydown', handleBlocksKeydown);
    $('allHorizon').addEventListener('click', function (event) {
      if (!event.target.closest('[data-jump-end]')) { return; }
      var wrap = $('allBlocksWrap');
      wrap.scrollTo({ left: wrap.scrollWidth, behavior: 'smooth' });
    });
    $('allLocateBtn').addEventListener('click', locateCurrentWeek);
    $('allAddBtn').addEventListener('click', function () { addLesson(currentWeek()); });

    bindShare();
    $('addBtn').addEventListener('click', function () { addLesson(state.week); });
    $('reflowBtn').addEventListener('click', reflowDates);
    $('resetBtn').addEventListener('click', resetPlan);

    $('studentName').addEventListener('change', function () {
      savePlanField('student_name', this.value);
    });
    $('startDate').addEventListener('change', function () {
      savePlanField('start_date', this.value || null);
    });
    $('planWeeks').addEventListener('change', function () {
      savePlanField('weeks', Number(this.value));
    });
    $('hoursPerWeek').addEventListener('change', function () {
      savePlanField('hours_per_week', Number(this.value));
    });

    $('saveItem').addEventListener('click', saveItem);
    $('deleteItem').addEventListener('click', deleteItem);
    $('postponeItem').addEventListener('click', postponeItem);
    $('closeEditor').addEventListener('click', closeEditor);
    $('cancelEdit').addEventListener('click', closeEditor);
    $('editor').addEventListener('click', function (event) {
      if (event.target === $('editor')) { closeEditor(); }
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        if ($('editor').className.indexOf('hidden') === -1) { closeEditor(); }
        if ($('shareModal').className.indexOf('hidden') === -1) { closeShare(); }
      }
      if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
        if ($('editor').className.indexOf('hidden') === -1) { saveItem(); }
      }
    });

    $('fGoalPercent').addEventListener('input', updatePreview);
    $('fActualPercent').addEventListener('input', function () {
      if (this.value !== '' && $('fStatus').value === 'planned') {
        $('fStatus').value = 'done';
      }
      updatePreview();
    });
    ['fWeek', 'fWeekday', 'fStartTime', 'fEndTime'].forEach(function (id) {
      $(id).addEventListener('change', renderPositionHint);
    });
    $('fStartTime').addEventListener('change', function () {
      var start = clockMinutes(this.value);
      var end = clockMinutes($('fEndTime').value);
      if (start !== null && (end === null || end <= start)) {
        var total = Math.min(start + 60, 23 * 60 + 59);
        $('fEndTime').value = pad2(Math.floor(total / 60)) + ':' + pad2(total % 60);
      }
      renderPositionHint();
    });
    $('fSubject').addEventListener('change', function () {
      if (!state.editing) { return; }
      state.editing.subject = this.value;
      state.lastSubject = this.value;
    });
  }

  function boot() {
    state.view = savedView();
    state.layout = savedLayout();
    bind();
    setSaveState('加载中…', 'busy');
    api(API).then(function (data) {
      state.payload = data;
      state.week = currentWeek();
      render();
      setSaveState('已同步', '');
    }).catch(function (error) {
      setSaveState('加载失败', 'error');
      $('ttGrid').innerHTML = '<div class="empty-state">课时规划加载失败：' + esc(error.message) + '</div>';
      toast(error.message, true);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();