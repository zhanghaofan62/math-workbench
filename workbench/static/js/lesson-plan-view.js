/* 家长专属只读页：学生周课表（周一到周五 × 本周实际上课时间）
 * 只调用一个公开只读接口 /api/public/lesson-plan/{token}，不带任何教师令牌。
 * 课表的行由本周实际课次推导：没有课的时间不显示。
 * 手机（≤680px）不横滑：先选星期，再看这一天的时间段。
 * 注意：本项目禁用正则后行断言（(?<! / (?<=)），旧 Safari/WebView 会整页死锁。
 */
(function () {
  'use strict';

  var API_BASE = '/api/public/lesson-plan/';
  var HEAT_LEVELS = ['none', 'low', 'warn', 'mid', 'good', 'full'];
  var HEAT_LABELS = {
    none: '未评估',
    low: '达成 < 50%',
    warn: '达成 50–69%',
    mid: '达成 70–89%',
    good: '达成 90–99%',
    full: '达成 ≥ 100%'
  };

  var VIEW_KEY = 'lessonPlanParentView';
  var LAYOUT_KEY = 'lessonPlanParentLayout';

  var state = {
    payload: null,
    week: 1,
    mobileDay: 1,
    mobileDayTouched: false,
    detailTrigger: null,
    // 家长只读：可以切换「周课表 / 全部课程（整学期总大纲）」与「列表 / 方块」，没有任何写入口。
    view: 'timetable',
    layout: 'list',
    allFilter: 'all',
    allSubject: 'all',
    allQuery: '',
    collapsed: {}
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

  function pad2(value) { return value < 10 ? '0' + value : String(value); }

  function token() { return (window.__shareToken || '').trim(); }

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

  function formatNumber(value) {
    return Math.round(Number(value || 0) * 10) / 10;
  }

  function hoursText(minutes) {
    return (Math.round(Number(minutes || 0) / 6) / 10) + ' 小时';
  }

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

  function currentWeek() {
    var value = state.payload && Number(state.payload.current_week);
    if (!value) { return 1; }
    return Math.max(1, Math.min(value, totalWeeks()));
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

  function detailItem(seq) {
    var items = allItems();
    for (var i = 0; i < items.length; i += 1) {
      if (String(items[i].seq) === String(seq)) { return items[i]; }
    }
    return null;
  }

  function isMobile() {
    return !!(window.matchMedia && window.matchMedia('(max-width: 680px)').matches);
  }

  function lessonNumber(item) {
    var siblings = allItems().filter(function (row) { return row.subject === item.subject; })
      .sort(function (a, b) {
        return (a.week_no - b.week_no) || (a.weekday - b.weekday) ||
          (a.start_time > b.start_time ? 1 : (a.start_time < b.start_time ? -1 : 0)) ||
          (a.seq - b.seq);
      });
    for (var i = 0; i < siblings.length; i += 1) {
      if (String(siblings[i].seq) === String(item.seq)) { return i + 1; }
    }
    return 1;
  }

  function clampPercent(value) {
    var number = Number(value);
    if (!isFinite(number)) { return 0; }
    return Math.max(0, Math.min(100, number));
  }

  /* ---------------------------- 课次详情 ---------------------------- */
  function detailSubText(item) {
    var parts = ['第' + item.week_no + '周'];
    if (item.weekday_label) { parts.push(item.weekday_label); }
    if (item.time_text) { parts.push(item.time_text); }
    if (item.date_text) { parts.push(item.date_text); }
    return parts.join(' · ');
  }

  function detailMetric(label, value, cls) {
    return '<div class="detail-metric' + (cls ? ' ' + cls : '') + '">' +
      '<small>' + esc(label) + '</small>' +
      '<b>' + esc(value) + '</b>' +
      '</div>';
  }

  function detailHtml(item) {
    var goal = item.goal_percent;
    var actual = item.actual_percent;
    var completion = item.completion_percent;
    var goalValue = goal === null || goal === undefined ? '—' : goal + '%';
    var actualValue = actual === null || actual === undefined ? '未填写' : actual + '%';
    var completionValue = completion === null || completion === undefined ? '—' : completion + '%';
    var goalText = String(item.goal_text || '').trim();
    var note = String(item.actual_note || '').trim();
    var emptyNote = item.status === 'planned'
      ? '这节课还没上，老师还没有填写备注反馈。'
      : '老师还没有填写这节课的备注反馈。';

    var chips = '<span class="lesson-status status-' + esc(item.status) + '">' +
      esc(item.status_label || '') + '</span>' +
      '<span class="detail-chip">' + esc(item.subject_label || '') + '</span>' +
      '<span class="detail-chip">' + esc(item.time_text || '') + ' · ' +
      esc(item.duration_text || hoursText(item.duration_minutes)) + '</span>';
    if (item.reachable === false) {
      chips += '<span class="detail-chip is-muted">一模后（计划外）</span>';
    }

    var fill = actual === null || actual === undefined ? 0 : clampPercent(actual);
    var marker = goal === null || goal === undefined ? 0 : clampPercent(goal);

    return '<div class="detail-chips">' + chips + '</div>' +
      '<div class="detail-metrics">' +
      detailMetric('预估目标', goalValue) +
      detailMetric('实际完成', actualValue) +
      detailMetric('目标达成度', completionValue, 'accent') +
      '</div>' +
      '<div class="detail-bar bar lesson-bar" style="color:' + esc(subjectMeta(item.subject).color) + '"><i style="width:' + fill + '%"></i>' +
      '<b style="left:' + marker + '%"></b></div>' +
      '<section class="detail-block">' +
      '<h3>预估目标说明</h3>' +
      '<p' + (goalText ? '' : ' class="detail-empty"') + '>' +
      esc(goalText || '老师暂未填写预估目标说明。') + '</p>' +
      '</section>' +
      '<section class="detail-note">' +
      '<h3>老师备注 / 课堂反馈</h3>' +
      '<p' + (note ? '' : ' class="detail-empty"') + '>' +
      esc(note || emptyNote) + '</p>' +
      '</section>';
  }

  function isDetailOpen() {
    var overlay = $('detailOverlay');
    return !!overlay && !overlay.hidden;
  }

  function openDetail(seq, trigger) {
    var item = detailItem(seq);
    var overlay = $('detailOverlay');
    if (!item || !overlay) { return; }
    state.detailTrigger = trigger || null;
    var badge = $('detailBadge');
    var prefix = item.subject === 'physics' ? 'P' : 'M';
    badge.textContent = prefix + pad2(lessonNumber(item));
    badge.className = 'detail-badge' + (item.subject === 'physics' ? ' is-physics' : '');
    $('detailTitle').textContent = item.topic || '未填写本节课内容';
    $('detailSub').textContent = detailSubText(item);
    $('detailBody').innerHTML = detailHtml(item);
    overlay.hidden = false;
    overlay.setAttribute('aria-hidden', 'false');
    document.body.classList.add('detail-open');
    window.setTimeout(function () {
      var closeButton = $('detailClose');
      if (closeButton) { closeButton.focus(); }
    }, 30);
  }

  function closeDetail() {
    var overlay = $('detailOverlay');
    if (!overlay || overlay.hidden) { return; }
    overlay.hidden = true;
    overlay.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('detail-open');
    var trigger = state.detailTrigger;
    state.detailTrigger = null;
    if (trigger && document.body.contains(trigger)) {
      try { trigger.focus({ preventScroll: true }); }
      catch (error) { trigger.focus(); }
    }
  }

  function trapDetailTab(event) {
    var overlay = $('detailOverlay');
    if (!overlay) { return; }
    var nodes = overlay.querySelectorAll(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
    );
    var focusables = [];
    for (var i = 0; i < nodes.length; i += 1) {
      if (!nodes[i].disabled && nodes[i].offsetParent !== null) { focusables.push(nodes[i]); }
    }
    if (!focusables.length) { return; }
    var first = focusables[0];
    var last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function bindEvents() {
    var overlay = $('detailOverlay');
    if (overlay) {
      overlay.addEventListener('click', function (event) {
        if (event.target === overlay) { closeDetail(); }
      });
    }
    var closeButton = $('detailClose');
    if (closeButton) { closeButton.addEventListener('click', closeDetail); }
    var doneButton = $('detailDone');
    if (doneButton) { doneButton.addEventListener('click', closeDetail); }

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
      renderAllLessons();
    });
    $('allSubject').addEventListener('change', function () {
      state.allSubject = this.value || 'all';
      renderAllLessons();
    });
    $('allSearch').addEventListener('input', function () {
      state.allQuery = String(this.value || '').trim().toLowerCase();
      renderAllLessons();
    });
    $('layoutTabs').addEventListener('click', function (event) {
      var button = event.target.closest('[data-layout]');
      if (button) { setLayout(button.getAttribute('data-layout')); }
    });
    $('allList').addEventListener('click', function (event) {
      var toggle = event.target.closest('[data-act="collapse"]');
      if (toggle) { toggleWeekCollapsed(Number(toggle.getAttribute('data-week'))); }
    });
    $('allHorizon').addEventListener('click', function (event) {
      if (event.target.closest('[data-jump-end]')) { jumpToEnd(); }
    });
    $('allLocateBtn').addEventListener('click', locateCurrentWeek);

    $('dayTabs').addEventListener('click', function (event) {
      var button = event.target.closest('[data-day]');
      if (!button) { return; }
      state.mobileDay = Number(button.getAttribute('data-day'));
      state.mobileDayTouched = true;
      render();
    });

    document.addEventListener('click', function (event) {
      var target = event.target;
      if (!target || !target.closest) { return; }
      var card = target.closest('[data-lesson]');
      if (card) {
        event.preventDefault();
        openDetail(card.getAttribute('data-lesson'), card);
      }
    });

    document.addEventListener('keydown', function (event) {
      var key = event.key;
      if (key === 'Escape' || key === 'Esc') {
        if (isDetailOpen()) {
          event.preventDefault();
          closeDetail();
        }
        return;
      }
      var target = event.target;
      if (!isDetailOpen()) {
        if (!target || !target.closest) { return; }
        var card = target.closest('[data-lesson]');
        if (card && (key === 'Enter' || key === ' ' || key === 'Spacebar')) {
          event.preventDefault();
          openDetail(card.getAttribute('data-lesson'), card);
        }
        return;
      }
      if (key === 'Tab') { trapDetailTab(event); }
    });

    var resizeTimer = null;
    window.addEventListener('resize', function () {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(function () { render(); }, 160);
    });
  }

  /* ---------------------------- 视图切换（只读） ---------------------------- */
  function savedView() {
    try {
      var value = window.localStorage.getItem(VIEW_KEY);
      return value === 'all' || value === 'timetable' ? value : 'timetable';
    } catch (error) {
      return 'timetable';
    }
  }

  function rememberView(view) {
    try { window.localStorage.setItem(VIEW_KEY, view); } catch (error) { /* 隐私模式忽略 */ }
  }

  function setView(view) {
    var next = view === 'all' ? 'all' : 'timetable';
    if (next === state.view) { return; }
    state.view = next;
    rememberView(next);
    render();
  }

  function savedLayout() {
    try {
      var value = window.localStorage.getItem(LAYOUT_KEY);
      return value === 'blocks' ? 'blocks' : 'list';
    } catch (error) {
      return 'list';
    }
  }

  function rememberLayout(layout) {
    try { window.localStorage.setItem(LAYOUT_KEY, layout); } catch (error) { /* 隐私模式忽略 */ }
  }

  function setLayout(layout) {
    var next = layout === 'blocks' ? 'blocks' : 'list';
    if (next === state.layout) { return; }
    state.layout = next;
    rememberLayout(next);
    renderAllLessons();
  }

  function renderViewTabs() {
    var showingAll = state.view === 'all';
    $('viewTimetable').classList.toggle('active', !showingAll);
    $('viewAll').classList.toggle('active', showingAll);
    $('viewTimetable').setAttribute('aria-selected', showingAll ? 'false' : 'true');
    $('viewAll').setAttribute('aria-selected', showingAll ? 'true' : 'false');
    $('viewAllCount').textContent = String(allItems().length);
    $('viewHint').textContent = showingAll
      ? '全部课程：整学期总大纲，按周列出全部排课。「列表」看每节的目标、状态与课堂反馈；「方块」只看课程名字、每列一周，一眼看出排到哪一周。点任意课次看反馈。'
      : '周课表：一屏一周，行 = 本周实际用到的上课时间；点课次看课堂反馈。要看整学期总大纲，点上面的「全部课程」。';
  }

  function renderLayoutTabs() {
    Array.prototype.forEach.call($('layoutTabs').querySelectorAll('[data-layout]'), function (button) {
      button.classList.toggle('active', button.getAttribute('data-layout') === state.layout);
    });
  }

  /* ---------------------------- 全部课程 / 总大纲（只读） ---------------------------- */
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

  function allRowHtml(item) {
    var subject = subjectMeta(item.subject);
    var level = item.heat_level || 'none';
    var completion = item.completion_percent;
    var actual = item.actual_percent;
    var heatText = completion === null || completion === undefined ? '未评估' : '达成 ' + completion + '%';
    var actualText = actual === null || actual === undefined ? '实际未填' : '实际 ' + actual + '%';
    if (completion !== null && completion !== undefined) { actualText += ' · 达成 ' + completion + '%'; }
    var note = String(item.actual_note || '').trim();
    var aria = [
      item.subject_label, '第' + item.week_no + '周', item.weekday_label, item.date_text,
      item.time_text, item.topic || '未填写内容', '查看详情与课堂反馈'
    ].filter(Boolean).join(' ');
    return '<div class="aw-row subject-' + esc(item.subject) +
      (item.reachable === false ? ' beyond-exam' : '') + '" data-lesson="' + esc(item.seq) + '"' +
      ' role="button" tabindex="0" aria-haspopup="dialog" aria-label="' + esc(aria) + '">' +
      '<div class="aw-when"><b>' + esc(item.weekday_label || '') + '</b><span>' +
      esc(item.date_text || '—') + '</span><small>' + esc(item.time_text || '') + ' · ' +
      esc(item.duration_text || hoursText(item.duration_minutes)) + '</small></div>' +
      '<div class="aw-main">' +
      '<div class="aw-topic">' + esc(item.topic || '未填写内容') + '</div>' +
      (item.goal_text ? '<div class="aw-goal"><b>目标：</b>' + esc(item.goal_text) + '</div>' : '') +
      (note ? '<div class="aw-note">反馈：' + esc(note) + '</div>' : '') +
      '</div>' +
      '<div class="aw-state">' +
      '<span class="subject-tag">' + esc(subject.label) + '</span>' +
      '<span class="heat-pill heat-' + esc(level) + '">' + esc(heatText) + '</span>' +
      '<span class="lesson-status status-' + esc(item.status) + '">' +
      esc(item.status_label || '') + '</span>' +
      '<span class="aw-actual">' + esc(actualText) + '</span>' +
      '<span class="aw-more">查看详情 ›</span>' +
      '</div></div>';
  }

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
    title += ' · 点开看课堂反馈';
    return '<div class="bw-block subject-' + esc(item.subject) + (done ? ' is-done' : '') +
      (item.reachable === false ? ' beyond-exam' : '') + '" role="button" tabindex="0"' +
      ' data-lesson="' + esc(item.seq) + '" aria-haspopup="dialog" title="' + esc(title) + '">' +
      esc(item.topic || '未填写内容') + '</div>';
  }

  function horizonText() {
    var items = allItems();
    if (!items.length) { return '还没有排课。'; }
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
      var classes = 'bw-col' + (week === current ? ' is-current' : '') +
        (week === lastWeek ? ' is-end' : '');
      var head = '<div class="bw-week"><b>第 ' + week + ' 周' +
        (week === lastWeek ? ' · 终点' : '') + '</b><span>' +
        esc(span.range_text || '') + '</span></div>';
      var cell = rows.length
        ? rows.map(blockHtml).join('')
        : '<div class="bw-empty">—</div>';
      html += '<div class="' + classes + '" data-block-week="' + week + '">' + head +
        '<div class="bw-cell">' + cell + '</div></div>';
    }
    $('allBlocks').innerHTML = html;
    $('allHorizon').innerHTML = horizonText();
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
    list.classList.toggle('view-hidden', blocksMode);
    $('allBlocksWrap').classList.toggle('view-hidden', !blocksMode);
    $('bwLegend').classList.toggle('view-hidden', !blocksMode);
    $('allHorizon').classList.toggle('view-hidden', !blocksMode);
    renderLayoutTabs();
    if (blocksMode) {
      renderBlocks(groups);
      return;
    }

    if (!groups.length) {
      list.innerHTML = '<div class="aw-empty">这个筛选下没有课次。把筛选切回「全部」，或者清空搜索再看。</div>';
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
        '</header>' +
        '<div class="aw-body">' +
        group.rows.map(allRowHtml).join('') +
        '</div></section>';
    }).join('');
  }

  function toggleWeekCollapsed(week) {
    state.collapsed[week] = !state.collapsed[week];
    renderAllLessons();
  }

  function locateCurrentWeek() {
    var week = currentWeek();
    if (state.layout === 'blocks') {
      var wrap = $('allBlocksWrap');
      var column = wrap ? wrap.querySelector('[data-block-week="' + week + '"]') : null;
      if (column && wrap) {
        wrap.scrollTo({ left: Math.max(0, column.offsetLeft - 12), behavior: 'smooth' });
      }
      return;
    }
    state.collapsed[week] = false;
    if (!$('allList').querySelector('[data-week-group="' + week + '"]')) {
      state.allFilter = 'all';
      state.allSubject = 'all';
      state.allQuery = '';
    }
    renderAllLessons();
    var target = $('allList').querySelector('[data-week-group="' + week + '"]');
    if (!target) { return; }
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    target.classList.add('is-current-flash');
    window.setTimeout(function () { target.classList.remove('is-current-flash'); }, 1400);
  }

  function jumpToEnd() {
    var wrap = $('allBlocksWrap');
    if (!wrap) { return; }
    wrap.scrollTo({ left: wrap.scrollWidth, behavior: 'smooth' });
  }

  /* ---------------------------- 渲染 ---------------------------- */
  function renderMeta() {
    var value = plan();
    if (!value) { return; }
    var name = (value.student_name || '').trim();
    document.title = (name ? name + ' · ' : '') + '课时规划';
    $('pageTitle').textContent = name ? name + ' · 课时规划' : '课时规划';
    $('pagePhase').textContent = [value.title, value.phase].filter(Boolean).join(' · ') || '学习进度';
    var rows = [
      ['学生', value.student_name || '—'],
      ['规划周期', (value.weeks || 0) + ' 周 · 每周 ' + (value.hours_per_week || 0) + ' 小时'],
      ['起始', value.start_date || '—'],
      ['最近更新', (value.updated_at || '').slice(0, 10) || '—']
    ];
    $('planMeta').innerHTML = rows.map(function (pair) {
      return '<div class="meta-item"><div class="k">' + esc(pair[0]) + '</div>' +
        '<div class="v">' + esc(pair[1]) + '</div></div>';
    }).join('');
    var note = value.note || '';
    $('planNote').textContent = note;
    $('planNote').style.display = note ? '' : 'none';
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

  function renderStats() {
    var overall = (state.payload && state.payload.summary) || {};
    var week = weekSummary(state.week) || {};
    var math = subjectMeta('math').summary || {};
    var physics = subjectMeta('physics').summary || {};
    var isCurrent = Number(state.week) === currentWeek();
    var overallWeighted = overall.weighted_completion;
    var cards = [
      {
        label: (isCurrent ? '本周已上' : '该周已上') + '课时',
        value: formatNumber(week.finished_hours) + ' <small>/ ' + formatNumber(week.planned_hours) + ' 小时</small>',
        hint: '本周共 ' + (week.total || 0) + ' 节，已评估 ' + (week.finished || 0) + ' 节',
        cls: 'accent'
      },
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
            ? '' : ' · 加权达成度 ' + math.weighted_completion + '%'),
        cls: 'math'
      },
      {
        label: '物理',
        value: formatNumber(physics.finished_hours) + ' <small>/ ' + formatNumber(physics.planned_hours) + ' 小时</small>',
        hint: '已上 ' + (physics.finished || 0) + ' / ' + (physics.total || 0) + ' 节' +
          (physics.weighted_completion === null || physics.weighted_completion === undefined
            ? '' : ' · 加权达成度 ' + physics.weighted_completion + '%'),
        cls: 'physics'
      }
    ];
    $('stats').innerHTML = cards.map(function (card) {
      return '<div class="stat ' + (card.cls || '') + '">' +
        '<div class="label">' + esc(card.label) + '</div>' +
        '<div class="value">' + card.value + '</div>' +
        '<div class="hint">' + esc(card.hint) + '</div>' +
        '</div>';
    }).join('');
  }

  function renderDayTabs() {
    var host = $('dayTabs');
    if (!isMobile()) { host.innerHTML = ''; return; }
    host.innerHTML = weekdays().map(function (day) {
      var info = dateForColumn(state.week, day.key);
      var active = Number(state.mobileDay) === Number(day.key) ? ' active' : '';
      return '<button class="day-tab' + active + '" type="button" data-day="' + day.key + '" ' +
        'role="tab" aria-selected="' + (active ? 'true' : 'false') + '">' +
        esc(day.label) + '<small>' + esc(info.short || '') + '</small></button>';
    }).join('');
  }

  function renderTimetable() {
    var days = weekdays();
    var rows = weekRows(state.week);
    var mobile = isMobile();
    var html = '';
    if (mobile) {
      var dayKey = Number(state.mobileDay) || 1;
      if (!rows.length) {
        $('ttGrid').style.gridTemplateColumns = 'minmax(0, 1fr)';
        $('ttGrid').style.minWidth = '0';
        $('ttGrid').innerHTML = '<div class="empty-state">本周还没有排课。</div>';
        $('dayTabs').style.display = 'flex';
        return;
      }
      rows.forEach(function (row) {
        html += '<div class="tt-period"><b>' + esc(row.time_text) + '</b><span>' +
          esc(hoursText(row.minutes)) + '</span></div>';
        var item = itemAt(state.week, dayKey, row.start, row.end);
        html += item ? lessonCard(item) : '<div class="tt-cell empty">空着</div>';
      });
      $('ttGrid').style.gridTemplateColumns = '96px minmax(0, 1fr)';
      $('ttGrid').style.minWidth = '0';
      $('ttGrid').innerHTML = html;
      $('dayTabs').style.display = 'flex';
      return;
    }
    $('dayTabs').style.display = 'none';
    $('ttGrid').style.gridTemplateColumns = '96px repeat(5, minmax(150px, 1fr))';
    $('ttGrid').style.minWidth = '880px';
    html = '<div class="tt-corner">时间<small>周一到周五</small></div>';
    days.forEach(function (day) {
      var info = dateForColumn(state.week, day.key);
      html += '<div class="tt-day' + (info.isToday ? ' is-today' : '') + '">' +
        esc(day.label) + '<small>' + esc(info.short || '—') + '</small></div>';
    });
    if (!rows.length) {
      html += '<div class="tt-empty" style="grid-column:1/-1">本周还没有排课。</div>';
      $('ttGrid').innerHTML = html;
      return;
    }
    rows.forEach(function (row) {
      html += '<div class="tt-period"><b>' + esc(row.time_text) + '</b><span>' +
        esc(hoursText(row.minutes)) + '</span></div>';
      days.forEach(function (day) {
        var item = itemAt(state.week, day.key, row.start, row.end);
        html += item ? lessonCard(item) : '<div class="tt-cell empty">—</div>';
      });
    });
    $('ttGrid').innerHTML = html;
  }

  function lessonCard(item) {
    var subject = subjectMeta(item.subject);
    var level = item.heat_level || 'none';
    var completion = item.completion_percent;
    var actual = item.actual_percent;
    var heatText = completion === null || completion === undefined ? '未评估' : '达成 ' + completion + '%';
    var fill = actual === null || actual === undefined ? 0 : clampPercent(actual);
    var marker = item.goal_percent === null || item.goal_percent === undefined ? 0 : clampPercent(item.goal_percent);
    var noteText = String(item.actual_note || '').trim();
    var ariaLabel = (item.subject_label || '') + ' ' + (item.weekday_label || '') + ' ' +
      (item.time_text || '') + '：' + (item.topic || '') + '，查看课次详情' + (noteText ? '和老师备注' : '');
    return '<article class="lesson subject-' + esc(item.subject) +
      (item.reachable === false ? ' beyond-exam' : '') + '" data-lesson="' + esc(item.seq) + '"' +
      ' role="button" tabindex="0" aria-haspopup="dialog" aria-label="' + esc(ariaLabel) + '">' +
      '<div class="lesson-head">' +
      '<span class="subject-tag">' + esc(subject.label) + '</span>' +
      '<span class="heat-pill heat-' + esc(level) + '">' + esc(heatText) + '</span>' +
      '<span class="lesson-status status-' + esc(item.status) + '">' + esc(item.status_label || '') + '</span>' +
      '</div>' +
      '<h3 class="lesson-topic">' + esc(item.topic || '未填写内容') + '</h3>' +
      '<div class="lesson-meta">' +
      '<span>' + esc(item.duration_text || hoursText(item.duration_minutes)) + '</span>' +
      '<span>·</span><span>' + esc(item.weekday_label || '') + '</span>' +
      '<span>·</span><span>' + esc(item.date_text || '') + '</span>' +
      '</div>' +
      '<div class="lesson-metrics">' +
      '<span>实际 <b>' + esc(actual === null || actual === undefined ? '—' : actual + '%') + '</b></span>' +
      '<span>达成 <b>' + esc(completion === null || completion === undefined ? '—' : completion + '%') + '</b></span>' +
      '</div>' +
      '<div class="lesson-bar" style="color:' + esc(subject.color) + '"><i style="width:' + fill +
      '%"></i><b style="left:' + marker + '%"></b></div>' +
      '<p class="lesson-note' + (noteText ? '' : ' is-empty') + '">' +
      esc(noteText || '老师暂未填写备注') + '</p>' +
      '</article>';
  }

  function renderLegend() {
    var items = allItems().filter(function (item) { return Number(item.week_no) === Number(state.week); });
    var counts = { none: 0, low: 0, warn: 0, mid: 0, good: 0, full: 0 };
    items.forEach(function (item) {
      counts[item.heat_level || 'none'] = (counts[item.heat_level || 'none'] || 0) + 1;
    });
    var html = '<span class="item"><i class="swatch math"></i>数学</span>' +
      '<span class="item"><i class="swatch physics"></i>物理</span>';
    html += HEAT_LEVELS.map(function (level) {
      return '<span class="item"><i class="heat-swatch heat-' + level + '"></i>' +
        esc(HEAT_LABELS[level]) + '（' + counts[level] + '）</span>';
    }).join('');
    $('legend').innerHTML = html;
  }

  function defaultMobileDay() {
    var today = new Date();
    var todayKey = today.getDay();
    var items = allItems().filter(function (item) { return Number(item.week_no) === Number(state.week); });
    if (todayKey >= 1 && todayKey <= 5) {
      for (var i = 0; i < items.length; i += 1) {
        if (Number(items[i].weekday) === todayKey) { return todayKey; }
      }
    }
    for (var d = 0; d < weekdays().length; d += 1) {
      var key = weekdays()[d].key;
      for (var j = 0; j < items.length; j += 1) {
        if (Number(items[j].weekday) === Number(key)) { return key; }
      }
    }
    return 1;
  }

  function render() {
    if (!state.payload) { return; }
    state.week = Math.max(1, Math.min(Number(state.week) || 1, totalWeeks()));
    if (!state.mobileDayTouched) { state.mobileDay = defaultMobileDay(); }
    var showingAll = state.view === 'all';
    renderMeta();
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
    renderDayTabs();
    renderTimetable();
    renderLegend();
  }

  /* ---------------------------- 取数 ---------------------------- */
  function boot() {
    var share = token();
    if (!share) {
      $('ttGrid').innerHTML = '<div class="empty-state">链接无效，请联系老师重新发送。</div>';
      return;
    }
    state.view = savedView();
    state.layout = savedLayout();
    fetch(API_BASE + encodeURIComponent(share), { cache: 'no-store' })
      .then(function (res) {
        if (!res.ok) { throw new Error('链接不存在或已失效'); }
        return res.json();
      })
      .then(function (data) {
        state.payload = data;
        state.week = currentWeek();
        state.mobileDayTouched = false;
        render();
        bindEvents();
      })
      .catch(function (error) {
        $('ttGrid').innerHTML = '<div class="empty-state">' +
          esc(error.message || '加载失败') + '，请联系老师重新获取链接。</div>';
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();