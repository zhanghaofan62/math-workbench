(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const pendingStorageKey = 'mathbank.gameMail.pending.v1';
  const MAX_REWARD_ROWS = 20;
  const REQUEST_TIMEOUT_MS = 8000;
  const state = {
    students: [],
    resources: [],
    selectedUuids: new Set(),
    pending: null,
    locked: false,
    studentsLoaded: false,
    resourcesLoaded: false,
    studentsFailed: false,
    resourcesFailed: false,
  };

  function localTokenHeaders() {
    const cookieToken = document.cookie.match(/(?:^|;\s*)local_token=([^;]+)/)?.[1] || '';
    return {'X-Local-Token': decodeURIComponent(cookieToken) || localStorage.getItem('local_token') || ''};
  }

  async function request(url, options) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(url, Object.assign({}, options || {}, {
        headers: Object.assign({}, localTokenHeaders(), (options || {}).headers || {}),
        cache: 'no-store',
        signal: controller.signal,
      }));
      let data = {};
      try { data = await response.json(); } catch (_) {}
      if (!response.ok) {
        const detail = data.detail && typeof data.detail === 'object' ? data.detail : data;
        const error = new Error(detail.message || (typeof data.detail === 'string' ? data.detail : '') || '请求失败');
        error.status = response.status;
        error.code = detail.code || '';
        throw error;
      }
      return data;
    } catch (error) {
      if (error && error.name === 'AbortError') {
        const timeoutError = new Error('读取超时，请确认题库服务正常后重试');
        timeoutError.code = 'TIMEOUT';
        throw timeoutError;
      }
      throw error;
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function requestWithRetry(url, attempts) {
    const total = Math.max(1, Number(attempts) || 2);
    let lastError = null;
    for (let index = 0; index < total; index += 1) {
      try {
        return await request(url);
      } catch (error) {
        lastError = error;
        if (error && error.status >= 400 && error.status < 500) throw error;
        if (index < total - 1) {
          await new Promise((resolve) => window.setTimeout(resolve, 1200));
        }
      }
    }
    throw lastError || new Error('请求失败');
  }

  function updateMailDataRetry() {
    const retry = $('gameMailRetryLoad');
    if (retry) retry.classList.toggle('hidden', !(state.studentsFailed || state.resourcesFailed));
  }

  function setStatus(message, isError) {
    const status = $('gameMailStatus');
    status.textContent = message;
    status.className = `min-w-0 flex-1 text-xs ${isError ? 'text-rose-600' : 'text-slate-500'}`;
  }

  function newRequestId() {
    const bytes = new Uint8Array(16);
    if (window.crypto && typeof window.crypto.getRandomValues === 'function') {
      window.crypto.getRandomValues(bytes);
    } else {
      for (let index = 0; index < bytes.length; index += 1) bytes[index] = Math.floor(Math.random() * 256);
    }
    return `teacher-mail-${Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('')}`;
  }

  function renderStudentList() {
    const container = $('gameMailStudents');
    const query = String($('gameMailStudentSearch').value || '').trim().toLocaleLowerCase();
    container.replaceChildren();
    const students = state.students.filter((student) =>
      [student.studentName, student.grade, student.className].some((value) => String(value || '').toLocaleLowerCase().includes(query))
    );
    if (!students.length) {
      const empty = document.createElement('p');
      empty.className = 'py-3 text-center text-xs text-slate-400';
      empty.textContent = state.students.length ? '没有匹配的学生' : '暂无已绑定云端身份的学生';
      container.append(empty);
    }
    students.forEach((student) => {
      const label = document.createElement('label');
      label.className = 'flex cursor-pointer items-center gap-2 rounded-lg px-2 py-2 text-xs text-slate-700 hover:bg-violet-50';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.className = 'h-4 w-4 accent-violet-700';
      checkbox.checked = state.selectedUuids.has(student.studentUuid);
      checkbox.disabled = state.locked || $('gameMailAllStudents').checked;
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) state.selectedUuids.add(student.studentUuid);
        else state.selectedUuids.delete(student.studentUuid);
        renderSelectionCount();
      });
      const name = document.createElement('span');
      name.className = 'font-semibold';
      name.textContent = student.studentName || '未命名学生';
      const detail = document.createElement('span');
      detail.className = 'ml-auto text-[10px] text-slate-400';
      detail.textContent = [student.grade, student.className].filter(Boolean).join(' · ');
      label.append(checkbox, name, detail);
      container.append(label);
    });
    renderSelectionCount();
  }

  function renderSelectionCount() {
    const all = $('gameMailAllStudents').checked;
    $('gameMailSelectedCount').textContent = all
      ? `全部 ${state.students.length} 人`
      : `已选 ${state.selectedUuids.size} 人`;
  }

  function renderResourceOptions() {
    refreshRewardRowResources();
  }

  function rewardRows() {
    return Array.from($('gameMailRewardRows').children);
  }

  function fillResourceSelect(select, selectedKey) {
    select.replaceChildren();
    if (!state.resources.length) {
      const option = document.createElement('option');
      option.value = selectedKey || '';
      option.textContent = selectedKey || '正在读取资源…';
      select.append(option);
      return;
    }
    state.resources.forEach((resource) => {
      const option = document.createElement('option');
      option.value = resource.resourceKey;
      option.textContent = `${resource.displayName}（${resource.unit || '个'}）`;
      select.append(option);
    });
    if (selectedKey && !state.resources.some((resource) => resource.resourceKey === selectedKey)) {
      const option = document.createElement('option');
      option.value = selectedKey;
      option.textContent = `${selectedKey}（待确认）`;
      select.append(option);
    }
    select.value = selectedKey || state.resources[0].resourceKey;
  }

  function updateRewardRowControls() {
    const rows = rewardRows();
    rows.forEach((row) => {
      const remove = row.querySelector('.gameMailRewardRemove');
      if (remove) remove.disabled = state.locked || rows.length <= 1;
    });
    const add = $('addGameMailReward');
    if (add) add.disabled = state.locked || rows.length >= MAX_REWARD_ROWS;
  }

  function addRewardRow(item) {
    const container = $('gameMailRewardRows');
    const row = document.createElement('div');
    row.className = 'grid items-end gap-2 sm:grid-cols-[minmax(0,1fr)_140px_auto]';

    const resourceLabel = document.createElement('label');
    resourceLabel.className = 'space-y-1 text-xs font-bold text-slate-600';
    resourceLabel.textContent = '奖励资源';
    const select = document.createElement('select');
    select.className = 'gameMailRewardResource glass-input mt-1 block w-full rounded-xl px-3 py-2 text-xs font-normal';
    fillResourceSelect(select, String(item?.resourceKey || ''));
    resourceLabel.append(select);

    const amountLabel = document.createElement('label');
    amountLabel.className = 'space-y-1 text-xs font-bold text-slate-600';
    amountLabel.textContent = '奖励数量';
    const amount = document.createElement('input');
    amount.type = 'number';
    amount.inputMode = 'numeric';
    amount.min = '1';
    amount.max = '1000000';
    amount.step = '1';
    const initialAmount = Number(item?.amount);
    amount.value = String(Number.isInteger(initialAmount) && initialAmount > 0 ? initialAmount : 1);
    amount.className = 'gameMailRewardAmount glass-input mt-1 block w-full rounded-xl px-3 py-2 text-xs font-normal';
    amountLabel.append(amount);

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'gameMailRewardRemove glass-btn rounded-lg px-3 py-2 text-xs font-bold text-rose-600';
    remove.title = '移除这项奖励';
    remove.innerHTML = '<i class="fa-solid fa-xmark mr-1" aria-hidden="true"></i>移除';
    remove.disabled = state.locked;
    remove.addEventListener('click', () => {
      if (state.locked || rewardRows().length <= 1) return;
      row.remove();
      updateRewardRowControls();
    });
    resourceLabel.classList.add('min-w-0');

    row.append(resourceLabel, amountLabel, remove);
    container.append(row);
    updateRewardRowControls();
    return row;
  }

  function renderRewardRows(items) {
    const list = Array.isArray(items) && items.length ? items : [{}];
    $('gameMailRewardRows').replaceChildren();
    list.slice(0, MAX_REWARD_ROWS).forEach((item) => addRewardRow(item));
    updateRewardRowControls();
  }

  function collectRewards() {
    return rewardRows().map((row) => ({
      resourceKey: row.querySelector('.gameMailRewardResource').value,
      amount: Number(row.querySelector('.gameMailRewardAmount').value),
    }));
  }

  function nextRewardResourceKey() {
    const used = new Set(collectRewards().map((item) => item.resourceKey));
    const available = state.resources.find((resource) => !used.has(resource.resourceKey));
    return (available || state.resources[0] || {}).resourceKey || '';
  }

  function refreshRewardRowResources() {
    const values = collectRewards();
    renderRewardRows(values);
  }

  function updateCategory() {
    const reward = $('gameMailCategory').value === 'reward';
    $('gameMailRewardFields').classList.toggle('hidden', !reward);
  }

  function lockForm(locked) {
    state.locked = locked;
    [
      'gameMailCategory', 'gameMailAllStudents', 'gameMailStudentSearch', 'gameMailTitle',
      'gameMailContent',
    ].forEach((id) => { $(id).disabled = locked; });
    $('gameMailRewardRows').querySelectorAll('select, input').forEach((element) => {
      element.disabled = locked;
    });
    updateRewardRowControls();
    $('sendGameMail').disabled = false;
    $('sendGameMail').innerHTML = locked
      ? '<i class="fa-solid fa-rotate mr-1" aria-hidden="true"></i>重试发送'
      : '<i class="fa-solid fa-paper-plane mr-1" aria-hidden="true"></i>发送邮件';
    $('gameMailRecipientPicker').classList.toggle('opacity-60', locked || $('gameMailAllStudents').checked);
    renderStudentList();
  }

  function payloadFromForm() {
    const category = $('gameMailCategory').value;
    const allStudents = $('gameMailAllStudents').checked;
    const reward = category === 'reward';
    const rewards = reward ? collectRewards() : [];
    return {
      category,
      title: $('gameMailTitle').value.trim(),
      content: $('gameMailContent').value.trim(),
      allStudents,
      recipientStudentUuids: allStudents ? [] : Array.from(state.selectedUuids).sort(),
      reward: reward && rewards[0] ? {
        resourceKey: rewards[0].resourceKey,
        amount: rewards[0].amount,
      } : null,
      rewards,
    };
  }

  function restorePending() {
    try {
      const pending = JSON.parse(localStorage.getItem(pendingStorageKey) || 'null');
      if (!pending || !pending.payload || !pending.clientRequestId) return;
      state.pending = pending;
      const payload = pending.payload;
      $('gameMailCategory').value = payload.category === 'reward' ? 'reward' : 'announcement';
      $('gameMailTitle').value = payload.title || '';
      $('gameMailContent').value = payload.content || '';
      $('gameMailAllStudents').checked = Boolean(payload.allStudents);
      state.selectedUuids = new Set(payload.recipientStudentUuids || []);
      const pendingRewards = Array.isArray(payload.rewards) && payload.rewards.length
        ? payload.rewards
        : (payload.reward ? [payload.reward] : []);
      if (payload.category === 'reward') renderRewardRows(pendingRewards);
      updateCategory();
      lockForm(true);
      setStatus('上一封邮件发送结果尚未确认。请重试相同内容以安全确认发送状态。');
    } catch (_) {
      localStorage.removeItem(pendingStorageKey);
    }
  }

  function validate(payload) {
    if (!payload.title || payload.title.length > 160) return '请输入不超过 160 字的标题';
    if (!payload.content || payload.content.length > 5000) return '请输入不超过 5000 字的正文';
    if (payload.allStudents && !state.students.length) return '当前没有已绑定云端身份的学生';
    if (!payload.allStudents && !payload.recipientStudentUuids.length) return '请至少选择一名收件学生';
    if (payload.category === 'reward') {
      const rewards = Array.isArray(payload.rewards) ? payload.rewards : [];
      if (!rewards.length) return '请至少添加一种奖励资源';
      if (rewards.length > MAX_REWARD_ROWS) return `单封邮件最多发放 ${MAX_REWARD_ROWS} 种奖励`;
      const seen = new Set();
      for (const item of rewards) {
        if (!item.resourceKey) return '请选择奖励资源';
        if (seen.has(item.resourceKey)) return '同一种奖励资源只能添加一次';
        seen.add(item.resourceKey);
        if (!Number.isInteger(item.amount) || item.amount < 1 || item.amount > 1000000) {
          return '奖励数量须为 1 至 1000000 的整数';
        }
      }
    }
    return '';
  }

  async function send() {
    let pending = state.pending;
    if (!pending) {
      const payload = payloadFromForm();
      const error = validate(payload);
      if (error) { setStatus(error, true); return; }
      pending = {
        clientRequestId: newRequestId(),
        payload,
      };
      state.pending = pending;
      localStorage.setItem(pendingStorageKey, JSON.stringify(pending));
      lockForm(true);
    }

    $('sendGameMail').disabled = true;
    setStatus('正在向题库云端发送邮件…');
    const payload = Object.assign({}, pending.payload, {clientRequestId: pending.clientRequestId});
    try {
      const result = await request('/api/game/mail', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload),
      });
      state.pending = null;
      localStorage.removeItem(pendingStorageKey);
      lockForm(false);
      $('gameMailTitle').value = '';
      $('gameMailContent').value = '';
      renderRewardRows([{}]);
      state.selectedUuids.clear();
      renderStudentList();
      const count = Number(result.recipientCount || 0);
      setStatus(`已发送给 ${count} 名学生。学生将在游戏邮件中收到。`);
    } catch (error) {
      if (error.status >= 400 && error.status < 500 && error.code !== 'IDEMPOTENCY_CONFLICT') {
        state.pending = null;
        localStorage.removeItem(pendingStorageKey);
        lockForm(false);
        setStatus(error.message, true);
      } else {
        lockForm(true);
        setStatus(`${error.message}；发送结果未确认，重试会沿用同一请求编号。`, true);
      }
    } finally {
      $('sendGameMail').disabled = false;
    }
  }

  async function loadStudents() {
    try {
      const data = await requestWithRetry('/api/game/mail/recipients');
      state.students = Array.isArray(data.items) ? data.items : [];
      state.studentsLoaded = true;
      state.studentsFailed = false;
      $('gameMailRecipientCount').textContent = `可发送学生 ${state.students.length} 人`;
    } catch (error) {
      state.studentsLoaded = false;
      state.studentsFailed = true;
      $('gameMailRecipientCount').textContent = '学生列表读取失败';
      setStatus(`${error.message}；可点击“重新读取”重试。`, true);
    }
    updateMailDataRetry();
    renderStudentList();
  }

  async function loadResources() {
    try {
      const data = await requestWithRetry('/api/game/mail/resources');
      state.resources = Array.isArray(data.items) ? data.items : [];
      state.resourcesLoaded = true;
      state.resourcesFailed = false;
      renderResourceOptions();
    } catch (error) {
      state.resources = [];
      state.resourcesLoaded = false;
      state.resourcesFailed = true;
      renderResourceOptions();
      setStatus(`${error.message}；可点击“重新读取”重试。`, true);
    }
    updateMailDataRetry();
  }

  $('gameMailCategory').addEventListener('change', updateCategory);
  $('gameMailAllStudents').addEventListener('change', () => {
    $('gameMailRecipientPicker').classList.toggle('opacity-60', $('gameMailAllStudents').checked || state.locked);
    renderStudentList();
  });
  $('gameMailStudentSearch').addEventListener('input', renderStudentList);
  $('addGameMailReward').addEventListener('click', () => {
    if (state.locked || rewardRows().length >= MAX_REWARD_ROWS) return;
    addRewardRow({ resourceKey: nextRewardResourceKey() });
    updateRewardRowControls();
  });
  $('sendGameMail').addEventListener('click', send);
  $('gameMailRetryLoad').addEventListener('click', () => {
    state.studentsFailed = false;
    state.resourcesFailed = false;
    updateMailDataRetry();
    $('gameMailRecipientCount').textContent = '正在读取学生…';
    setStatus('');
    Promise.all([loadStudents(), loadResources()]).then(() => {
      if (state.pending) lockForm(true);
      else updateRewardRowControls();
    });
  });

  restorePending();
  if (!rewardRows().length) renderRewardRows([{}]);
  updateCategory();
  Promise.all([loadStudents(), loadResources()]).then(() => {
    if (state.pending) lockForm(true);
    else updateRewardRowControls();
  });
})();
