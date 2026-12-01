/* 成长时间线（教师端）—— 机构学生家长只读成长记录的管理界面。
 *
 * 页面只做三件事：
 *   1. 把「课堂反馈」和「手动补的课」合并成一条竖版时间线，节点折叠时就能看到
 *      本节课内容 + 掌握度小进度条（按热力色阶变色）。
 *   2. 手动补 / 改 / 删没有走 AI 反馈的课。
 *   3. 生成家长只读二维码（只读 /g/{token}，可停用、可重新生成）。
 *
 * 注意：这里不写任何排期逻辑。机构学生不排固定周表，时间线只记已经发生的课；
 * 轴尾的「后三节课」来自最新一条课堂反馈的 next_lesson_topics，老师生成新反馈就整体顶掉。
 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const TOKEN = window.__localToken || '';
  const state = { students: [], studentId: 0, data: null, share: null, editingNodeId: 0 };

  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (char) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]
  ));

  async function api(path, options = {}) {
    const response = await fetch(path, {
      cache: 'no-store',
      ...options,
      headers: { 'Content-Type': 'application/json', 'X-Local-Token': TOKEN, ...(options.headers || {}) },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || '请求失败，请稍后重试');
    return data;
  }

  function setStatus(node, message, tone) {
    if (!node) return;
    node.textContent = message || '';
    node.className = 'status-line' + (tone ? ' ' + tone : '');
  }

  function stars(value) {
    const count = Math.max(0, Math.min(5, Number(value) || 0));
    return '<span class="stars" aria-label="' + count + ' 星">' + '★'.repeat(count) +
      '<span class="empty">' + '☆'.repeat(5 - count) + '</span></span>';
  }

  /* 星级下拉：0 表示这节没打星，不显示。 */
  function starOptions(selected) {
    return [0, 1, 2, 3, 4, 5].map((value) => (
      '<option value="' + value + '"' + (Number(selected) === value ? ' selected' : '') + '>' +
      (value === 0 ? '不填' : value + ' 星') + '</option>'
    )).join('');
  }

  function pctText(node) {
    return node.mastery_percent == null ? '未录入' : node.mastery_percent + '%';
  }

  function barWidth(node) {
    if (node.mastery_percent == null) return 0;
    return Math.max(0, Math.min(100, Number(node.mastery_percent)));
  }

  function tagList(items, extraClass) {
    const list = Array.isArray(items) ? items.filter(Boolean) : [];
    if (!list.length) return '';
    return '<div class="tag-list">' + list.map((item) => (
      '<span class="tag' + (extraClass ? ' ' + extraClass : '') + '">' + esc(item) + '</span>'
    )).join('') + '</div>';
  }

  /* ------------------------------------------------------------------ 学生列表 */

  function renderStudents() {
    const term = $('studentSearch').value.trim().toLowerCase();
    const rows = state.students.filter((item) => !term || item.name.toLowerCase().includes(term));
    $('studentCount').textContent = rows.length + ' / ' + state.students.length;
    $('studentList').innerHTML = rows.length ? rows.map((item) => (
      '<button type="button" class="student-item' + (Number(item.id) === state.studentId ? ' active' : '') +
      '" data-student="' + Number(item.id) + '">' +
      '<span><strong>' + esc(item.name || '未命名') + '</strong><small>' +
      esc([item.grade, item.class_name].filter(Boolean).join(' · ') || '学生档案') + '</small></span>' +
      '<span class="count">' + Number(item.lesson_count || 0) + ' 节</span></button>'
    )).join('') : '<p class="empty-text" style="padding:8px 4px">没有匹配的学生</p>';
    $('studentList').querySelectorAll('[data-student]').forEach((button) => {
      button.addEventListener('click', () => selectStudent(Number(button.dataset.student)));
    });
  }

  async function loadStudents() {
    const data = await api('/api/growth-timeline/students');
    state.students = Array.isArray(data.items) ? data.items : [];
    renderStudents();
    if (!state.students.length) {
      $('placeholder').classList.remove('hidden');
      $('detail').classList.add('hidden');
    }
  }

  async function selectStudent(studentId) {
    state.studentId = studentId;
    renderStudents();
    $('placeholder').classList.add('hidden');
    $('detail').classList.remove('hidden');
    $('studentName').textContent = '正在读取…';
    $('studentMeta').textContent = '';
    $('timeline').innerHTML = '';
    $('planCard').innerHTML = '';
    $('stats').innerHTML = '';
    try {
      const data = await api('/api/growth-timeline/students/' + studentId);
      if (state.studentId !== studentId) return;
      state.data = data;
      renderAll();
    } catch (error) {
      $('studentName').textContent = '读取失败';
      $('studentMeta').textContent = error.message;
    }
  }

  /* ------------------------------------------------------------------ 渲染 */

  function renderAll() {
    const data = state.data;
    if (!data) return;
    const student = data.student || {};
    $('studentName').textContent = student.name || '学生';
    $('studentMeta').textContent = [student.grade, student.class_name].filter(Boolean).join(' · ') || '成长记录';
    $('defaultMinutes').value = (data.settings && data.settings.default_lesson_minutes) || 120;
    renderStats(data.summary || {});
    renderTimeline(data);
    renderPlan(data.next_plan || {});
  }

  function renderStats(summary) {
    const latest = summary.latest_mastery;
    const average = summary.average_mastery;
    const missing = Number(summary.missing_mastery_count || 0);
    $('stats').innerHTML = [
      '<div class="panel stat"><div class="stat-label">累计课次</div><div class="stat-value">' +
        Number(summary.lesson_count || 0) + '<small>节</small></div><div class="stat-note">' +
        'AI 反馈 ' + Number(summary.feedback_count || 0) + ' 节 · 手动补 ' + Number(summary.manual_count || 0) + ' 节</div></div>',
      '<div class="panel stat"><div class="stat-label">累计时长</div><div class="stat-value">' +
        esc(String(summary.total_hours_text || '0 小时').replace(' 小时', '')) + '<small>小时</small></div>' +
        '<div class="stat-note">按每节默认时长累计，可单节覆盖</div></div>',
      '<div class="panel stat"><div class="stat-label">最近掌握度</div><div class="stat-value">' +
        (latest == null ? '<span style="font-size:14px;color:#9aa3b2">未录入</span>' : latest + '<small>%</small>') +
        '</div><div class="stat-note">' + (summary.latest_lesson_date ? '最近一节 ' + esc(summary.latest_lesson_date) : '还没有课次') + '</div></div>',
      '<div class="panel stat"><div class="stat-label">平均掌握度</div><div class="stat-value">' +
        (average == null ? '<span style="font-size:14px;color:#9aa3b2">未录入</span>' : average + '<small>%</small>') +
        '</div><div class="stat-note">' + (missing ? '还有 ' + missing + ' 节待补填' : '每节都已填写') + '</div></div>',
    ].join('');
  }

  function renderNode(node) {
    const heat = 'heat-' + (node.heat_level || 'none');
    const tools = [];
    if (node.kind === 'manual') {
      tools.push('<button type="button" class="btn btn-sm" data-edit-node="' + Number(node.node_id) + '">' +
        '<i class="fa-solid fa-pen-to-square" aria-hidden="true"></i> 编辑这节</button>');
    } else {
      tools.push('<span class="mastery-edit">掌握度' +
        '<input type="number" min="0" max="100" step="1" data-mastery-input="' + Number(node.node_id) +
        '" value="' + (node.mastery_percent == null ? '' : node.mastery_percent) + '" placeholder="未录入"> %' +
        '<button type="button" class="btn btn-sm" data-save-mastery="' + Number(node.node_id) + '">保存</button>' +
        '</span>');
    }
    const blocks = [];
    if (node.parent_feedback) {
      blocks.push('<div class="detail-block"><h4>家长可见反馈</h4><p>' + esc(node.parent_feedback) + '</p></div>');
    } else {
      blocks.push('<div class="detail-block"><h4>家长可见反馈</h4><p class="empty-text">这节课还没有填写家长反馈</p></div>');
    }
    if (node.learning_status || node.classroom_performance) {
      const parts = [];
      if (node.learning_status) parts.push('<div><h4>学习状态</h4><p>' + esc(node.learning_status) + '</p></div>');
      if (node.classroom_performance) parts.push('<div><h4>课堂表现</h4><p>' + esc(node.classroom_performance) + '</p></div>');
      blocks.push('<div class="detail-grid">' + parts.join('') + '</div>');
    }
    if (node.calculation_ability_stars || node.classroom_performance_stars) {
      blocks.push(
        '<div class="detail-grid">' +
        '<div><h4>计算能力</h4>' + stars(node.calculation_ability_stars) + '</div>' +
        '<div><h4>课堂表现</h4>' + stars(node.classroom_performance_stars) + '</div>' +
        '</div>'
      );
    }
    if ((node.focus_points || []).length) {
      blocks.push('<div class="detail-block"><h4>本节重点知识点</h4>' + tagList(node.focus_points) + '</div>');
    }
    if ((node.weak_points || []).length) {
      blocks.push('<div class="detail-block"><h4>薄弱知识点</h4>' + tagList(node.weak_points, 'weak') + '</div>');
    }
    if ((node.weak_question_types || []).length) {
      blocks.push('<div class="detail-block"><h4>薄弱题型</h4>' + tagList(node.weak_question_types, 'weak') + '</div>');
    }
    blocks.push('<div class="node-tools">' + tools.join('') + '</div>');

    return '<li class="tl-node" data-key="' + esc(node.key) + '">' +
      '<span class="tl-dot ' + heat + '" aria-hidden="true"></span>' +
      '<div class="tl-card">' +
        '<button type="button" class="tl-summary" aria-expanded="false">' +
          '<span class="tl-seq">第 ' + Number(node.seq || 0) + ' 节</span>' +
          '<span class="tl-date">' + esc(node.date_text) + (node.weekday ? ' · ' + esc(node.weekday) : '') + '</span>' +
          '<span class="tl-topic">' + esc(node.topic) + '</span>' +
          '<span class="tl-bar"><span class="tl-bar-fill ' + heat + '" style="width:' + barWidth(node) + '%"></span></span>' +
          '<span class="tl-pct ' + heat + (node.mastery_percent == null ? ' none' : '') + '">' + esc(pctText(node)) + '</span>' +
          '<i class="fa-solid fa-chevron-right tl-chev" aria-hidden="true"></i>' +
        '</button>' +
        '<div class="tl-detail hidden">' + blocks.join('') + '</div>' +
      '</div></li>';
  }

  function renderTimeline(data) {
    const nodes = Array.isArray(data.nodes) ? data.nodes : [];
    const hint = $('timelineHint');
    if (!nodes.length) {
      hint.textContent = '';
      $('timeline').innerHTML = '<li class="tl-node" style="padding-left:0"><div class="placeholder-card" style="padding:20px 0">' +
        '还没有任何课次。生成一次课堂反馈，或点右上角「手动加一节」。</div></li>';
      $('planCard').innerHTML = '';
      return;
    }
    hint.textContent = nodes.length + ' 节 · 折叠时看内容与掌握度，展开看完整反馈';
    $('timeline').innerHTML = nodes.map(renderNode).join('');
  }

  function renderPlan(plan) {
    const topics = Array.isArray(plan.topics) ? plan.topics : [];
    if (!topics.length) {
      $('planCard').innerHTML = '<div class="plan-card"><h3><i class="fa-solid fa-calendar-days" aria-hidden="true"></i> 后三节课规划</h3>' +
        '<p class="plan-note">生成课堂反馈后，AI 会给出接下来三节课的内容，自动显示在这里（只有内容，不排日期）。</p></div>';
      return;
    }
    $('planCard').innerHTML = '<div class="plan-card">' +
      '<h3><i class="fa-solid fa-calendar-days" aria-hidden="true"></i> 后三节课规划' +
      '<span class="source-badge">来自 ' + esc(plan.source_date_text || plan.source_date || '') + ' 的反馈</span></h3>' +
      '<p class="plan-note">生成新的课堂反馈会整体顶掉这份预告；预告只有内容，不排日期。</p>' +
      '<ol class="plan-list">' + topics.map((item) => '<li>' + esc(item) + '</li>').join('') + '</ol></div>';
  }

  /* ------------------------------------------------------------------ 节点交互 */

  function bindTimelineEvents() {
    $('timeline').addEventListener('click', (event) => {
      const summary = event.target.closest('.tl-summary');
      if (summary) {
        const card = summary.closest('.tl-card');
        const detail = card.querySelector('.tl-detail');
        const open = !card.classList.contains('open');
        card.classList.toggle('open', open);
        summary.setAttribute('aria-expanded', open ? 'true' : 'false');
        detail.classList.toggle('hidden', !open);
        return;
      }
      const editButton = event.target.closest('[data-edit-node]');
      if (editButton) {
        openNodeModal(Number(editButton.dataset.editNode));
        return;
      }
      const saveButton = event.target.closest('[data-save-mastery]');
      if (saveButton) {
        saveMastery(Number(saveButton.dataset.saveMastery), saveButton);
      }
    });
  }

  async function saveMastery(feedbackId, button) {
    const input = $('timeline').querySelector('[data-mastery-input="' + feedbackId + '"]');
    if (!input) return;
    const raw = input.value.trim();
    button.disabled = true;
    try {
      await api('/api/growth-timeline/students/' + state.studentId + '/feedback/' + feedbackId + '/mastery', {
        method: 'PATCH',
        body: JSON.stringify({ mastery_percent: raw === '' ? null : Number(raw) }),
      });
      await selectStudent(state.studentId);
    } catch (error) {
      window.alert(error.message);
    } finally {
      button.disabled = false;
    }
  }

  /* ------------------------------------------------------------------ 手动节点弹窗 */

  function openNodeModal(nodeId) {
    state.editingNodeId = nodeId || 0;
    const node = nodeId && state.data
      ? (state.data.nodes || []).find((item) => item.kind === 'manual' && Number(item.node_id) === nodeId)
      : null;
    $('nodeModalTitle').textContent = node ? '编辑这节课程' : '手动补一节';
    $('nodeId').value = node ? String(nodeId) : '';
    // 新建时默认今天，老师多半是当天课后补记；编辑时回填原日期。
    $('nodeDate').value = node ? node.lesson_date : new Date().toISOString().slice(0, 10);
    $('nodeDate').max = new Date().toISOString().slice(0, 10);
    $('nodeTopic').value = node ? node.topic : '';
    $('nodeMastery').value = node && node.mastery_percent != null ? node.mastery_percent : '';
    $('nodeDuration').value = node && node.duration_minutes ? node.duration_minutes : '';
    $('nodeFeedback').value = node ? node.parent_feedback : '';
    $('nodeCalcStars').innerHTML = starOptions(node ? node.calculation_ability_stars : 0);
    $('nodePerfStars').innerHTML = starOptions(node ? node.classroom_performance_stars : 0);
    $('nodeDeleteBtn').classList.toggle('hidden', !node);
    setStatus($('nodeStatus'), '');
    $('nodeModal').classList.add('open');
    $('nodeTopic').focus();
  }

  function closeNodeModal() {
    $('nodeModal').classList.remove('open');
    state.editingNodeId = 0;
  }

  async function saveNode() {
    const nodeId = Number($('nodeId').value || 0);
    const payload = {
      lesson_date: $('nodeDate').value,
      topic: $('nodeTopic').value.trim(),
      mastery_percent: $('nodeMastery').value.trim() === '' ? null : Number($('nodeMastery').value),
      duration_minutes: $('nodeDuration').value.trim() === '' ? null : Number($('nodeDuration').value),
      parent_feedback: $('nodeFeedback').value.trim(),
      calculation_ability_stars: Number($('nodeCalcStars').value || 0),
      classroom_performance_stars: Number($('nodePerfStars').value || 0),
    };
    if (!payload.lesson_date) { setStatus($('nodeStatus'), '请选择上课日期', 'error'); return; }
    if (!payload.topic) { setStatus($('nodeStatus'), '请填写本节内容', 'error'); return; }
    const button = $('nodeSaveBtn');
    button.disabled = true;
    try {
      const base = '/api/growth-timeline/students/' + state.studentId + '/nodes';
      if (nodeId) {
        await api(base + '/' + nodeId, { method: 'PATCH', body: JSON.stringify(payload) });
      } else {
        await api(base, { method: 'POST', body: JSON.stringify(payload) });
      }
      closeNodeModal();
      await selectStudent(state.studentId);
      await loadStudents();
    } catch (error) {
      setStatus($('nodeStatus'), error.message, 'error');
    } finally {
      button.disabled = false;
    }
  }

  async function deleteNode() {
    const nodeId = Number($('nodeId').value || 0);
    if (!nodeId) return;
    if (!window.confirm('删除这一节课程记录？删除后家长页也会同步消失。')) return;
    const button = $('nodeDeleteBtn');
    button.disabled = true;
    try {
      await api('/api/growth-timeline/students/' + state.studentId + '/nodes/' + nodeId, { method: 'DELETE' });
      closeNodeModal();
      await selectStudent(state.studentId);
      await loadStudents();
    } catch (error) {
      setStatus($('nodeStatus'), error.message, 'error');
    } finally {
      button.disabled = false;
    }
  }

  /* ------------------------------------------------------------------ 默认时长 */

  async function saveDefaultMinutes() {
    const value = Number($('defaultMinutes').value || 0);
    if (!value) return;
    try {
      await api('/api/growth-timeline/students/' + state.studentId + '/settings', {
        method: 'PATCH',
        body: JSON.stringify({ default_lesson_minutes: value }),
      });
      await selectStudent(state.studentId);
    } catch (error) {
      window.alert(error.message);
    }
  }

  /* ------------------------------------------------------------------ 家长二维码 */

  function renderShare(share) {
    state.share = share;
    if (!share || !share.enabled || !share.url) {
      $('shareContent').innerHTML = '<div class="qr-box"><p style="margin:0;font-size:12px;color:var(--muted)">' +
        '还没有生成家长链接。点下方「生成 / 重新生成」。</p></div>';
      $('shareCopyBtn').disabled = true;
      $('shareRevokeBtn').disabled = true;
      return;
    }
    $('shareContent').innerHTML = '<div class="qr-box">' +
      '<img id="shareQrImage" alt="家长只读二维码" src="' + esc(share.qr_url) + '">' +
      '<div class="qr-url">' + esc(share.url) + '</div>' +
      '<div style="font-size:10.5px;color:var(--muted)">用手机相机或微信扫一扫打开</div></div>';
    $('shareCopyBtn').disabled = false;
    $('shareRevokeBtn').disabled = false;
  }

  async function openShareModal() {
    if (!state.studentId) return;
    $('shareModal').classList.add('open');
    setStatus($('shareStatus'), '正在读取分享状态…');
    try {
      const data = await api('/api/growth-timeline/students/' + state.studentId + '/share');
      renderShare(data.share);
      setStatus($('shareStatus'), '');
    } catch (error) {
      setStatus($('shareStatus'), error.message, 'error');
    }
  }

  async function createShare() {
    if (!state.studentId) return;
    if (state.share && state.share.enabled &&
        !window.confirm('重新生成会让已经发出去的旧二维码立刻失效，家长需要重新扫码。继续？')) {
      return;
    }
    const button = $('shareCreateBtn');
    button.disabled = true;
    setStatus($('shareStatus'), '正在生成…');
    try {
      const data = await api('/api/growth-timeline/students/' + state.studentId + '/share', { method: 'POST' });
      renderShare(data.share);
      setStatus($('shareStatus'), '已生成，旧链接（如果有）已失效。', 'success');
    } catch (error) {
      setStatus($('shareStatus'), error.message, 'error');
    } finally {
      button.disabled = false;
    }
  }

  async function revokeShare() {
    if (!state.studentId) return;
    if (!window.confirm('停用后家长扫码会打不开。确定停用？')) return;
    try {
      const data = await api('/api/growth-timeline/students/' + state.studentId + '/share', { method: 'DELETE' });
      renderShare(data.share);
      setStatus($('shareStatus'), '已停用。', 'success');
    } catch (error) {
      setStatus($('shareStatus'), error.message, 'error');
    }
  }

  async function copyShareUrl() {
    const url = state.share && state.share.url;
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setStatus($('shareStatus'), '链接已复制。', 'success');
    } catch (error) {
      window.prompt('复制下面的链接发给家长：', url);
    }
  }

  /* ------------------------------------------------------------------ 初始化 */

  $('studentSearch').addEventListener('input', renderStudents);
  $('defaultMinutes').addEventListener('change', saveDefaultMinutes);
  $('addNodeBtn').addEventListener('click', () => openNodeModal(0));
  $('shareBtn').addEventListener('click', openShareModal);
  $('nodeSaveBtn').addEventListener('click', saveNode);
  $('nodeCancelBtn').addEventListener('click', closeNodeModal);
  $('nodeModalClose').addEventListener('click', closeNodeModal);
  $('nodeDeleteBtn').addEventListener('click', deleteNode);
  $('nodeModal').addEventListener('click', (event) => { if (event.target === $('nodeModal')) closeNodeModal(); });
  $('shareCreateBtn').addEventListener('click', createShare);
  $('shareRevokeBtn').addEventListener('click', revokeShare);
  $('shareCopyBtn').addEventListener('click', copyShareUrl);
  $('shareModalClose').addEventListener('click', () => $('shareModal').classList.remove('open'));
  $('shareModal').addEventListener('click', (event) => {
    if (event.target === $('shareModal')) $('shareModal').classList.remove('open');
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if ($('nodeModal').classList.contains('open')) closeNodeModal();
    if ($('shareModal').classList.contains('open')) $('shareModal').classList.remove('open');
  });
  bindTimelineEvents();

  loadStudents().catch((error) => {
    $('placeholder').innerHTML = '<p style="margin:0;color:#b42318">' + esc(error.message) + '</p>';
  });
})();