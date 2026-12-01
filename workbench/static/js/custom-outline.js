/* 自定义大纲 · 共享管理弹窗
 *
 * 四个讲义页面（输入卡 / 知识点打磨 / 讲义库 / 备课台）、模块三与题库首页共用：
 * 老师在这里新增节点、改名、删除，并把节点关联到现有 K12 / 学科网知识点。
 *
 * 2026-11-06：层级直接在树里搭。每个节点右侧都有「＋子级 / ＋同级」，
 * 表单底部还有「保存并新增同级 / 保存并新增子级」，保存后自动停在新建表单上，
 * 可以连续添加，不需要每次回到「新增根节点」。
 *
 * 纯原生 JS，不依赖任何构建工具；所有请求都走 /api/handout/custom-outline。
 */
(function () {
  'use strict';

  const state = {
    payload: null,
    editingId: null,
    parentId: '',
    parentLabel: '',
    links: [],
    siblingName: '',
    sourceTrees: {},
    sourceTreePromises: {},
    searchTerm: '',
    searchTimer: null,
    onChange: null,
    overlay: null,
  };

  function esc(value) {
    return String(value == null ? '' : value).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    opts.headers = Object.assign({ 'X-Local-Token': window.__localToken || '' }, opts.headers);
    if (opts.body && !opts.headers['Content-Type']) opts.headers['Content-Type'] = 'application/json';
    const response = await fetch(path, opts);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || ('请求失败 ' + response.status));
    return data;
  }

  async function fetchTree() {
    return api('/api/handout/custom-outline');
  }

  async function fetchSourceTree(scope) {
    const params = new URLSearchParams({ scope: scope || '' });
    return api('/api/handout/custom-outline/source-tree?' + params.toString());
  }

  async function fetchSources(term, scope) {
    const params = new URLSearchParams({ q: term || '', limit: '30' });
    if (scope) params.set('scope', scope);
    return api('/api/handout/custom-outline/sources?' + params.toString());
  }

  function nodeTitle(node) {
    return String(node && (node.title || node.name) || '');
  }

  function flatten(nodes, depth) {
    const out = [];
    (nodes || []).forEach(function (node) {
      out.push({ node: node, depth: depth || 0 });
      out.push.apply(out, flatten(node.children || [], (depth || 0) + 1));
    });
    return out;
  }

  function linkLabel(link) {
    const scope = link.scope === 'k12' ? 'K12' : '学科网';
    return scope + ' · ' + (link.name || link.node_id);
  }

  function ensureOverlay() {
    if (state.overlay && document.body.contains(state.overlay)) return state.overlay;
    const overlay = document.createElement('div');
    overlay.id = 'customOutlineOverlay';
    overlay.className = 'fixed inset-0 z-[80] hidden items-center justify-center bg-slate-900/50 p-3';
    overlay.innerHTML =
      '<style>' +
        '#customOutlineOverlay .co-source-tree { font-size: .72rem; }' +
        '#customOutlineOverlay .co-source-group > summary { display: flex; align-items: center; gap: .35rem; cursor: pointer; padding: .15rem .35rem; border-radius: .35rem; color: #475569; list-style: none; }' +
        '#customOutlineOverlay .co-source-group > summary::-webkit-details-marker { display: none; }' +
        '#customOutlineOverlay .co-source-group > summary::before { content: \'▸\'; flex-shrink: 0; width: 10px; font-size: 10px; color: #94A3B8; }' +
        '#customOutlineOverlay .co-source-section > summary { display: flex; align-items: center; gap: .35rem; cursor: pointer; padding: .25rem .35rem; border-radius: .35rem; font-size: .72rem; font-weight: 600; color: #475569; list-style: none; }' +
        '#customOutlineOverlay .co-source-section > summary::-webkit-details-marker { display: none; }' +
        '#customOutlineOverlay .co-source-section > summary::before { content: \'▸\'; flex-shrink: 0; width: 10px; font-size: 10px; color: #94A3B8; }' +
        '#customOutlineOverlay .co-source-section[open] > summary::before { content: \'▾\'; }' +
        '#customOutlineOverlay .co-source-section { margin-bottom: .25rem; }' +
        '#customOutlineOverlay .co-source-group[open] > summary::before { content: \'▾\'; }' +
        '#customOutlineOverlay .co-source-group > summary:hover { background: #fff; }' +
        '#customOutlineOverlay .co-source-group > div { border-left: 1px solid #F1F5F9; margin-left: .45rem; }' +
        '@media (max-width: 767px) {' +
          '#customOutlineOverlay .co-body { grid-template-rows: minmax(0, 36%) minmax(0, 1fr); }' +
        '}' +
      '</style>' +
      '<div class="flex h-[min(780px,92vh)] w-[min(1080px,96vw)] flex-col overflow-hidden rounded-2xl bg-white shadow-2xl" role="dialog" aria-modal="true" aria-label="自定义大纲">' +
        '<header class="flex items-center justify-between border-b border-slate-100 px-5 py-3">' +
          '<div><h2 class="text-base font-bold text-slate-800">自定义大纲</h2>' +
          '<p class="mt-0.5 text-[11px] text-slate-400">可以独立搭层级，也可以挂在旧大纲节点下（例如「锐角三角函数 → 我的节点」）；再给节点关联知识点。</p></div>' +
          '<button type="button" data-co-close class="flex h-9 w-9 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="关闭">✕</button>' +
        '</header>' +
        '<div class="co-body grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[360px_minmax(0,1fr)]">' +
          '<aside class="flex min-h-0 flex-col border-b border-slate-100 md:border-b-0 md:border-r">' +
            '<div class="flex items-center justify-between gap-2 px-4 pt-3">' +
              '<span class="text-xs font-semibold text-slate-600">大纲节点</span>' +
              '<button type="button" data-co-add-root class="shrink-0 rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-700">＋ 新增根节点</button>' +
            '</div>' +
            '<p class="px-4 pb-2 pt-1 text-[10px] leading-4 text-slate-400">在每个节点右侧点「＋子级」加子标题，点「＋同级」加同级标题。</p>' +
            '<div data-co-tree class="min-h-0 flex-1 overflow-y-auto px-2 pb-3 text-sm"></div>' +
          '</aside>' +
          '<section class="min-h-0 overflow-y-auto px-5 py-4">' +
            '<div class="mb-1 flex items-center justify-between gap-2">' +
              '<h3 data-co-form-title class="text-sm font-semibold text-slate-700">新增节点</h3>' +
              '<span data-co-status class="text-[11px] text-slate-400" role="status"></span>' +
            '</div>' +
            '<p data-co-mode-hint class="mb-3 text-[10px] text-slate-400">填好名称后点「保存节点」；右侧知识点树只负责关联筛题范围，不负责加节点。</p>' +
            '<label class="block text-xs text-slate-500">节点名称' +
              '<input data-co-title maxlength="60" class="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-violet-400 focus:outline-none" placeholder="例：期末复习 / 二次函数专题 / 知二求二">' +
            '</label>' +
            '<label class="mt-3 block text-xs text-slate-500">上级节点' +
              '<select data-co-parent class="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"></select>' +
            '</label>' +
            '<p data-co-parent-hint class="mt-1 text-[10px] text-slate-400">选「（根节点）」就是第一层标题；选某个节点就是它的子标题。</p>' +
            '<div class="mt-4 rounded-xl border border-slate-200 p-3">' +
              '<div class="flex items-center justify-between gap-2">' +
                '<span class="text-xs font-semibold text-slate-600">关联知识点（可多选）</span>' +
                '<span class="text-[10px] text-slate-400">给当前节点挂原版知识点，用于筛题</span>' +
              '</div>' +
              '<p class="mt-1 text-[10px] text-slate-400">右侧是原版 K12 / 学科网知识点，只负责给当前节点圈定筛题范围，不能在这里加节点；加子级请用左侧节点行的「＋子级」。你自己定义的节点不会出现在右侧。</p>' +
              '<div data-co-links class="mt-2 flex flex-wrap gap-1"></div>' +
              '<div class="mt-2 flex gap-2">' +
                '<input data-co-search class="min-w-0 flex-1 rounded-lg border border-slate-200 px-3 py-2 text-xs focus:border-violet-400 focus:outline-none" placeholder="搜索 K12 概念或学科网知识点，例如 二次函数">' +
                '<select data-co-source-scope class="rounded-lg border border-slate-200 bg-white px-2 py-2 text-xs"><option value="">全部</option><option value="k12">K12</option><option value="outline">学科网</option></select>' +
              '</div>' +
              '<div data-co-results class="mt-2 max-h-64 overflow-y-auto rounded-lg border border-slate-100 bg-slate-50/60 p-1 text-xs"></div>' +
            '</div>' +
            '<div class="mt-4 border-t border-slate-100 pt-3">' +
              '<div class="flex flex-wrap items-center gap-2">' +
                '<button type="button" data-co-save class="rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-violet-700">保存节点</button>' +
                '<button type="button" data-co-save-sibling class="rounded-lg border border-violet-200 bg-violet-50 px-3 py-2 text-xs font-semibold text-violet-700 hover:bg-violet-100" title="先保存当前这个节点，再新建它的同级节点；不会把当前节点变成子级">保存，并在同级加节点</button>' +
                '<button type="button" data-co-save-child class="rounded-lg border border-violet-200 bg-violet-50 px-3 py-2 text-xs font-semibold text-violet-700 hover:bg-violet-100" title="先保存当前这个节点，再新建它的子节点；不会把当前节点变成子级">保存，并在它下面加子级</button>' +
                '<button type="button" data-co-reset class="rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-600 hover:bg-slate-50">清空表单</button>' +
                '<button type="button" data-co-delete class="ml-auto rounded-lg border border-rose-200 px-3 py-2 text-xs text-rose-600 hover:bg-rose-50 hidden">删除这个节点</button>' +
              '</div>' +
              '<p class="mt-2 text-[10px] text-slate-400">搭层级不用来回点「新增根节点」：保存后点「保存并新增子级」就会停在这个节点的下一级表单上。</p>' +
            '</div>' +
          '</section>' +
        '</div>' +
      '</div>';
    document.body.appendChild(overlay);
    state.overlay = overlay;
    overlay.addEventListener('click', function (event) {
      if (event.target === overlay) close();
    });
    overlay.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
    });
    overlay.querySelector('[data-co-close]').addEventListener('click', close);
    overlay.querySelector('[data-co-add-root]').addEventListener('click', function () {
      resetForm('', null, '', true);
    });
    overlay.querySelector('[data-co-reset]').addEventListener('click', function () {
      resetForm(state.parentId, null, '', true);
    });
    overlay.querySelector('[data-co-save]').addEventListener('click', function () { void save(''); });
    overlay.querySelector('[data-co-save-sibling]').addEventListener('click', function () { void save('sibling'); });
    overlay.querySelector('[data-co-save-child]').addEventListener('click', function () { void save('child'); });
    overlay.querySelector('[data-co-delete]').addEventListener('click', function () { void remove(); });
    overlay.querySelector('[data-co-title]').addEventListener('input', function () {
      if (state.editingId) {
        const item = flatNodes().find(function (row) { return row.node.id === state.editingId; });
        const row = overlay.querySelector('[data-co-tree-row="' + cssEscape(state.editingId) + '"] .co-name');
        if (row && item) row.textContent = overlay.querySelector('[data-co-title]').value || '（未命名）';
      }
    });
    overlay.querySelector('[data-co-title]').addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        void save('');
      }
    });
    overlay.querySelector('[data-co-search]').addEventListener('input', function (event) {
      clearTimeout(state.searchTimer);
      const term = String(event.target.value || '').trim();
      state.searchTimer = setTimeout(function () {
        if (term) searchSources(term);
        else renderSourceTree();
      }, 220);
    });
    overlay.querySelector('[data-co-source-scope]').addEventListener('change', function () {
      const term = String(overlay.querySelector('[data-co-search]').value || '').trim();
      if (term) searchSources(term);
      else renderSourceTree();
    });
    overlay.querySelector('[data-co-tree]').addEventListener('click', function (event) {
      const action = event.target.closest('[data-co-action]');
      const row = event.target.closest('[data-co-tree-row]');
      if (!row) return;
      const nodeId = row.getAttribute('data-co-tree-row');
      if (action) {
        event.stopPropagation();
        event.preventDefault();
        const kind = action.getAttribute('data-co-action');
        if (kind === 'add-child') {
          resetForm(nodeId, null, '', true);
        } else if (kind === 'add-sibling') {
          const entry = flatNodes().find(function (item) { return item.node.id === nodeId; });
          if (entry && entry.node.base_path_text) state.parentLabel = String(entry.node.base_path_text);
          resetForm(entry ? String(entry.node.parent_id || '') : '', null, '', true,
            entry ? nodeTitle(entry.node) : '');
        } else if (kind === 'edit') {
          editNode(nodeId);
        } else if (kind === 'delete') {
          state.editingId = nodeId;
          void remove();
        }
        return;
      }
      editNode(nodeId);
    });
    overlay.querySelector('[data-co-results]').addEventListener('click', function (event) {
      const button = event.target.closest('[data-co-pick]');
      if (!button) return;
      const payload = JSON.parse(button.getAttribute('data-co-pick'));
      if (!state.links.some(function (item) { return item.scope === payload.scope && item.node_id === payload.node_id; })) {
        state.links.push(payload);
      }
      renderLinks();
      syncSourcePickedState();
    });
    overlay.querySelector('[data-co-links]').addEventListener('click', function (event) {
      const button = event.target.closest('[data-co-unlink]');
      if (!button) return;
      state.links = state.links.filter(function (item) { return item.node_id !== button.getAttribute('data-co-unlink'); });
      renderLinks();
      syncSourcePickedState();
    });
    return overlay;
  }

  function cssEscape(value) {
    return String(value == null ? '' : value).replace(/["\\]/g, '\\$&');
  }

  function flatNodes() {
    const rows = flatten((state.payload && state.payload.outline) || [], 0);
    const overlays = (state.payload && state.payload.overlays) || {};
    Object.keys(overlays).forEach(function (baseId) {
      flatten(overlays[baseId] || [], 1).forEach(function (entry) {
        entry.baseId = baseId;
        entry.isOverlay = true;
        rows.push(entry);
      });
    });
    return rows;
  }

  function baseNodeMap() {
    const bases = {};
    Object.keys((state.payload && state.payload.overlays) || {}).forEach(function (baseId) {
      const roots = state.payload.overlays[baseId] || [];
      const first = roots[0] || {};
      bases[baseId] = {
        id: baseId,
        path: String(first.base_path_text || baseId),
        grade: String(first.grade || ''),
      };
    });
    return bases;
  }

  function parentEntry(parentId) {
    if (!parentId) return null;
    const entry = flatNodes().find(function (item) { return String(item.node.id) === String(parentId); });
    if (entry) return { title: nodeTitle(entry.node), path: entry.node.path_text || '', isBase: false };
    const base = baseNodeMap()[parentId];
    if (base) return { title: base.path, path: base.path, isBase: true };
    if (state.parentLabel) return { title: state.parentLabel, path: state.parentLabel, isBase: true };
    return null;
  }

  function focusTitle() {
    const overlay = ensureOverlay();
    const input = overlay.querySelector('[data-co-title]');
    if (!input) return;
    try { input.focus(); } catch (error) { /* ignore */ }
    try { input.select(); } catch (error) { /* ignore */ }
  }

  function resetForm(parentId, node, prefillTitle, focus, siblingName) {
    const overlay = ensureOverlay();
    state.editingId = node ? node.id : null;
    state.parentId = node ? String(node.parent_id || '') : String(parentId || '');
    if (node && node.base_path_text) state.parentLabel = String(node.base_path_text);
    state.links = node ? (node.links || []).map(function (item) {
      return { scope: item.scope, node_id: item.node_id, name: item.name, path_text: item.path_text, grade: item.grade };
    }) : [];
    state.siblingName = siblingName || '';
    updateFormTitle();
    overlay.querySelector('[data-co-title]').value = node ? nodeTitle(node) : String(prefillTitle || '');
    renderParentOptions();
    renderLinks();
    overlay.querySelector('[data-co-delete]').classList.toggle('hidden', !node);
    overlay.querySelector('[data-co-search]').value = '';
    const status = overlay.querySelector('[data-co-status]');
    status.textContent = '';
    status.className = 'text-[11px] text-slate-400';
    renderTree();
    if (focus) focusTitle();
    void renderSourceTree();
  }

  function updateFormTitle() {
    const overlay = ensureOverlay();
    const formTitle = overlay.querySelector('[data-co-form-title]');
    if (!formTitle) return;
    const hint = overlay.querySelector('[data-co-mode-hint]');
    if (state.editingId) {
      formTitle.textContent = '编辑节点';
      if (hint) hint.textContent = '改好后点「保存节点」；要加子级请点左侧这一行的「＋子级」。';
      return;
    }
    if (state.siblingName) {
      formTitle.textContent = state.parentId
        ? '新增同级节点（与「' + state.siblingName + '」同级）'
        : '新增同级节点（第一层）';
      if (hint) hint.textContent = '保存后会和「' + state.siblingName + '」并列；要加它的子级请点左侧行的「＋子级」。';
      return;
    }
    if (state.parentId) {
      const parent = parentEntry(state.parentId);
      formTitle.textContent = '新增子节点' + (parent
        ? '（上级：' + (parent.isBase ? '旧大纲 · ' + parent.title : parent.title) + '）'
        : '');
      if (hint) hint.textContent = '填好名称点「保存节点」就会挂在这个上级下面；要继续往下加一级，点下面的「保存，并在它下面加子级」。';
      return;
    }
    formTitle.textContent = '新增根节点';
    if (hint) hint.textContent = '（根节点）= 第一层，不挂在任何节点下面。要挂到某个节点下面，请点那一行的「＋子级」。';
  }

  function nodeBadges(node) {
    const baseBadge = node.is_overlay
      ? '<span class="ml-1 rounded bg-violet-100 px-1 py-0.5 text-[9px] text-violet-700" title="' +
        esc(node.base_path_text || '') + '">旧大纲</span>'
      : '';
    return baseBadge + ((node.links || []).length
      ? '<span class="ml-1 rounded bg-violet-50 px-1 py-0.5 text-[9px] text-violet-600">关联 ' + (node.links || []).length + '</span>'
      : '<span class="ml-1 rounded bg-slate-100 px-1 py-0.5 text-[9px] text-slate-400">未关联</span>');
  }

  function actionButtons(node) {
    const name = nodeTitle(node);
    return '<span class="flex shrink-0 items-center gap-0.5">' +
      '<button type="button" data-co-action="add-child" class="rounded px-1 py-0.5 text-[10px] font-medium text-violet-500 hover:bg-white hover:text-violet-700" title="在「' + esc(name) + '」下新增子级" aria-label="在「' + esc(name) + '」下新增子级">＋子级</button>' +
      '<button type="button" data-co-action="add-sibling" class="rounded px-1 py-0.5 text-[10px] font-medium text-violet-500 hover:bg-white hover:text-violet-700" title="新增与「' + esc(name) + '」同级的节点" aria-label="新增与「' + esc(name) + '」同级的节点">＋同级</button>' +
      '<button type="button" data-co-action="edit" class="rounded px-1 py-0.5 text-slate-400 hover:bg-white hover:text-violet-600" title="编辑「' + esc(name) + '」">✎</button>' +
      '<button type="button" data-co-action="delete" class="rounded px-1 py-0.5 text-slate-400 hover:bg-white hover:text-rose-600" title="删除「' + esc(name) + '」">🗑</button>' +
    '</span>';
  }

  function renderTree() {
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-tree]');
    const rows = flatNodes();
    if (!state.payload) {
      host.innerHTML = '<p class="px-3 py-6 text-center text-xs text-slate-400">正在读取自定义大纲…</p>';
      return;
    }
    if (!rows.length) {
      host.innerHTML = '<div class="rounded-lg border border-dashed border-slate-200 px-3 py-8 text-center text-xs text-slate-400">' +
        '<p>还没有独立节点。</p><p class="mt-1">点右上角「＋ 新增根节点」可以建独立大纲；更常用的是去「学科网旧大纲」里点节点右侧的「＋子级」，把节点挂到那一节下面。</p></div>';
      return;
    }
    function rowHTML(entry) {
      const node = entry.node;
      const active = state.editingId === node.id;
      const pad = 8 + entry.depth * 16;
      return '<div data-co-tree-row="' + esc(node.id) + '" class="group flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 ' + (active ? 'bg-violet-50 text-violet-800' : 'hover:bg-slate-50') + '" style="padding-left:' + pad + 'px">' +
        '<span class="co-name min-w-0 flex-1 truncate" title="' + esc(node.path_text || nodeTitle(node)) + '">' + esc(nodeTitle(node)) + '</span>' +
        nodeBadges(node) +
        actionButtons(node) +
      '</div>';
    }
    const rootRows = rows.filter(function (entry) { return !entry.isOverlay; });
    const overlayRows = rows.filter(function (entry) { return entry.isOverlay; });
    host.innerHTML = rootRows.map(rowHTML).join('') +
      (overlayRows.length
        ? '<div class="mt-2 border-t border-slate-100 px-2 pb-1 pt-2 text-[10px] font-semibold text-slate-400">挂在旧大纲下的节点（选它会继承那一节）</div>' +
          overlayRows.map(rowHTML).join('')
        : '');
  }

  function descendantIds(nodeId) {
    const children = {};
    flatNodes().forEach(function (entry) {
      const parentId = String(entry.node.parent_id || '');
      (children[parentId] || (children[parentId] = [])).push(String(entry.node.id));
    });
    const ids = new Set();
    const pending = [String(nodeId)];
    while (pending.length) {
      const current = pending.pop();
      if (!current || ids.has(current)) continue;
      ids.add(current);
      (children[current] || []).forEach(function (child) { pending.push(child); });
    }
    return ids;
  }

  function renderParentOptions() {
    const overlay = ensureOverlay();
    const select = overlay.querySelector('[data-co-parent]');
    const blocked = state.editingId ? descendantIds(state.editingId) : new Set();
    const rows = flatNodes().filter(function (entry) { return !blocked.has(String(entry.node.id)); });
    const bases = baseNodeMap();
    const baseIds = Object.keys(bases).filter(function (baseId) { return !blocked.has(baseId); });
    const customOptions = rows.map(function (entry) {
      return '<option value="' + esc(entry.node.id) + '">' + '　'.repeat(entry.depth) + esc(nodeTitle(entry.node)) + '</option>';
    }).join('');
    let baseOptions = baseIds.map(function (baseId) {
      const path = String(bases[baseId].path || baseId);
      return '<option value="' + esc(baseId) + '" data-path="' + esc(path) + '">旧大纲 · ' + esc(path) + '</option>';
    }).join('');
    if (state.parentId && !bases[state.parentId]
        && !rows.some(function (entry) { return String(entry.node.id) === String(state.parentId); })) {
      // 从旧大纲树直接点「＋子级」进来时，这个上级还没有任何自定义子节点。
      const path = String(state.parentLabel || '旧大纲节点');
      baseOptions = '<option value="' + esc(state.parentId) + '" data-path="' + esc(path) + '">旧大纲 · ' + esc(path) + '</option>' + baseOptions;
    }
    select.innerHTML = '<option value="">（根节点）</option>' + customOptions +
      (baseOptions ? '<optgroup label="旧大纲节点（新增节点会继承这一节）">' + baseOptions + '</optgroup>' : '');
    select.value = state.parentId || '';
    if (state.payload && select.value !== (state.parentId || '')) {
      // 只有树已加载、确认上级节点不存在时才清空；首次打开时树还没到，
      // 不能把外面传进来的 parentId 丢掉。
      state.parentId = '';
      select.value = '';
    }
    select.onchange = function () {
      state.parentId = select.value;
      const option = select.selectedOptions && select.selectedOptions[0];
      state.parentLabel = option && option.getAttribute('data-path') ? option.getAttribute('data-path') : '';
      // 手动改了上级节点，就不再是「与某个节点同级」了。
      state.siblingName = '';
      updateParentHint();
      updateFormTitle();
    };
    updateParentHint();
  }

  function updateParentHint() {
    const overlay = ensureOverlay();
    const hint = overlay.querySelector('[data-co-parent-hint]');
    if (!hint) return;
    const parent = parentEntry(state.parentId);
    hint.textContent = parent
      ? (parent.isBase
        ? '会挂在旧大纲「' + parent.title + '」下面，并继承这一节的题目。'
        : '会作为「' + parent.title + '」的子节点保存。')
      : '选「（根节点）」就是第一层标题；选某个节点就是它的子标题。';
  }

  function renderLinks() {
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-links]');
    if (!state.links.length) {
      host.innerHTML = '<span class="text-[11px] text-slate-400">还没有关联知识点；不关联时这个节点只作为分组，选中它会包含下级节点。</span>';
      return;
    }
    host.innerHTML = state.links.map(function (item) {
      return '<span class="inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2 py-0.5 text-[11px] text-violet-700">' +
        esc(linkLabel(item)) +
        '<button type="button" data-co-unlink="' + esc(item.node_id) + '" class="text-violet-400 hover:text-rose-600" title="移除关联">×</button>' +
      '</span>';
    }).join('');
  }

  function pickActionHTML(picked) {
    return '<span class="co-pick-action shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ' +
      (picked ? 'border-emerald-200 bg-emerald-50 text-emerald-600' : 'border-violet-200 bg-white text-violet-700') +
      '">' + (picked ? '已加' : '＋ 关联') + '</span>';
  }

  function sourceLeafHTML(node, scope, path) {
    const payload = {
      scope: scope,
      node_id: node.id,
      name: node.title,
      path_text: path,
      grade: '',
    };
    const picked = state.links.some(function (link) {
      return link.scope === scope && link.node_id === node.id;
    });
    return '<button type="button" data-co-pick="' + esc(JSON.stringify(payload)) + '"' +
      ' class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-white">' +
      '<span class="min-w-0 flex-1 truncate" title="' + esc(path) + '">' + esc(node.title) + '</span>' +
      (node.count == null ? '' : '<span class="shrink-0 text-[10px] text-slate-400">' + Number(node.count) + ' 题</span>') +
      pickActionHTML(picked) +
    '</button>';
  }

  function sourceTreeHTML(nodes, scope, parentPath, depth) {
    return (nodes || []).map(function (node) {
      const path = parentPath ? parentPath + ' / ' + node.title : node.title;
      const children = node.children || [];
      if (!children.length) return sourceLeafHTML(node, scope, path);
      const open = depth < 1 ? ' open' : '';
      return '<details class="co-source-group" data-co-source-group' + open + '>' +
        '<summary><span class="min-w-0 flex-1 truncate">' + esc(node.title) + '</span>' +
          (node.count == null ? '' : '<span class="text-[10px] font-normal text-slate-400">' + Number(node.count) + ' 题</span>') +
        '</summary>' +
        '<div class="pl-3">' + sourceTreeHTML(children, scope, path, depth + 1) + '</div>' +
      '</details>';
    }).join('');
  }

  async function renderSourceTree() {
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-results]');
    const scope = overlay.querySelector('[data-co-source-scope]').value || '';
    const scopes = scope ? [scope] : ['outline', 'k12'];
    const labels = { k12: 'K12 结构', outline: '学科网旧大纲' };
    let missing = false;
    scopes.forEach(function (item) {
      if (!state.sourceTrees[item]) missing = true;
    });
    if (missing) host.innerHTML = '<p class="px-2 py-3 text-center text-[11px] text-slate-400">正在读取大纲…</p>';
    try {
      for (const item of scopes) {
        if (state.sourceTrees[item]) continue;
        if (!state.sourceTreePromises[item]) {
          state.sourceTreePromises[item] = fetchSourceTree(item).then(function (payload) {
            state.sourceTrees[item] = (payload && payload.tree) || [];
            delete state.sourceTreePromises[item];
            return state.sourceTrees[item];
          }).catch(function (error) {
            delete state.sourceTreePromises[item];
            throw error;
          });
        }
        await state.sourceTreePromises[item];
      }
      // 树加载完之后，如果用户已经切走/开始搜索，就不要覆盖当前内容。
      if (String(overlay.querySelector('[data-co-search]').value || '').trim()) return;
      if ((overlay.querySelector('[data-co-source-scope]').value || '') !== scope) return;
      const blocks = scopes.map(function (item, index) {
        const tree = state.sourceTrees[item] || [];
        const body = '<div class="co-source-tree">' + (sourceTreeHTML(tree, item, '', 0) ||
          '<p class="px-2 py-2 text-[11px] text-slate-400">没有可关联的知识点</p>') + '</div>';
        if (scopes.length === 1) return body;
        // 全部范围时两棵树各自折叠，默认展开学科网，K12 收起来，避免先看到几百个 K12 节点找不到学科网。
        const open = (item === 'outline' ? ' open' : '');
        return '<details class="co-source-section"' + open + '><summary>' + labels[item] + '</summary>' + body + '</details>';
      }).join('');
      host.innerHTML = '<div class="px-2 pb-1 text-[10px] text-slate-400">标题前的 ▸ 逐级展开；末级知识点点右侧「＋ 关联」加入。</div>' + blocks;
    } catch (error) {
      host.innerHTML = '<p class="px-2 py-3 text-center text-[11px] text-rose-500">大纲加载失败：' + esc(error.message) + '</p>';
    }
  }

  function syncSourcePickedState() {
    const overlay = ensureOverlay();
    overlay.querySelectorAll('[data-co-pick]').forEach(function (button) {
      let payload = null;
      try { payload = JSON.parse(button.getAttribute('data-co-pick')); } catch (error) { return; }
      if (!payload) return;
      const picked = state.links.some(function (link) {
        return link.scope === payload.scope && link.node_id === payload.node_id;
      });
      button.classList.toggle('opacity-60', picked);
      const action = button.querySelector('.co-pick-action');
      if (action) {
        action.textContent = picked ? '已加' : '＋ 关联';
        action.className = 'co-pick-action shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ' +
          (picked ? 'border-emerald-200 bg-emerald-50 text-emerald-600' : 'border-violet-200 bg-white text-violet-700');
      }
    });
  }

  function renderResults(items) {
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-results]');
    if (!items || !items.length) {
      host.innerHTML = '<p class="px-2 py-3 text-center text-[11px] text-slate-400">没有匹配的知识点；清空搜索可以按大纲逐级找。</p>';
      return;
    }
    host.innerHTML = items.map(function (item) {
      const picked = state.links.some(function (link) { return link.scope === item.scope && link.node_id === item.node_id; });
      return '<button type="button" data-co-pick="' + esc(JSON.stringify(item)) + '" class="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-white">' +
        '<span class="shrink-0 rounded bg-slate-200 px-1 py-0.5 text-[9px] text-slate-600">' + (item.scope === 'k12' ? 'K12' : '学科网') + '</span>' +
        '<span class="min-w-0 flex-1 truncate" title="' + esc(item.path_text || item.name) + '">' + esc(item.name) + '</span>' +
        '<span class="shrink-0 text-[10px] text-slate-400">' + (Number(item.question_count) || 0) + ' 题</span>' +
        pickActionHTML(picked) +
      '</button>';
    }).join('');
  }

  async function searchSources(term) {
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-results]');
    host.innerHTML = '<p class="px-2 py-3 text-center text-[11px] text-slate-400">正在搜索…</p>';
    try {
      const scope = overlay.querySelector('[data-co-source-scope]').value;
      const data = await fetchSources(term, scope);
      renderResults(data.items || []);
    } catch (error) {
      host.innerHTML = '<p class="px-2 py-3 text-center text-[11px] text-rose-500">搜索失败：' + esc(error.message) + '</p>';
    }
  }

  function setStatus(text, tone) {
    const status = ensureOverlay().querySelector('[data-co-status]');
    status.textContent = text;
    status.className = 'text-[11px] ' + (tone === 'error' ? 'text-rose-500'
      : tone === 'ok' ? 'text-emerald-600' : 'text-slate-400');
  }

  async function save(intent) {
    const overlay = ensureOverlay();
    const title = String(overlay.querySelector('[data-co-title]').value || '').trim();
    if (!title) {
      setStatus('请填写节点名称', 'error');
      focusTitle();
      return;
    }
    const parentKey = String(state.parentId || '');
    const duplicate = flatNodes().some(function (entry) {
      return String(entry.node.id) !== String(state.editingId || '')
        && String(entry.node.parent_id || '') === parentKey
        && nodeTitle(entry.node) === title;
    });
    if (duplicate && intent !== '') {
      // 连续建节点时同名很容易误触：先确认，并说清“同级”是哪一级、已有的是哪一个。
      const parent = parentEntry(parentKey);
      const where = parentKey
        ? '同一级（在「' + (parent ? parent.title : parentKey) + '」下面）'
        : '第一层（根节点）';
      const guide = parentKey
        ? '如果你是想在这个已有节点下面加子级，请点它的「＋子级」。'
        : '如果你是想在它下面加子级，请点它的「＋子级」，不要在这里建同名根节点。';
      if (!window.confirm(where + '已经有「' + title + '」了。\n\n' + guide +
        '\n\n仍要再新增一个同名节点吗？')) return;
    }
    setStatus('正在保存…');
    const body = {
      title: title,
      parent_id: parentKey,
      links: state.links.map(function (item) { return { scope: item.scope, node_id: item.node_id }; }),
    };
    try {
      const data = state.editingId
        ? await api('/api/handout/custom-outline/nodes/' + encodeURIComponent(state.editingId), { method: 'PATCH', body: JSON.stringify(body) })
        : await api('/api/handout/custom-outline/nodes', { method: 'POST', body: JSON.stringify(body) });
      const savedId = String((data.node && data.node.id) || state.editingId || '');
      applyPayload(data, { reason: 'save', nodeId: savedId });
      const saved = flatNodes().find(function (row) { return String(row.node.id) === savedId; });
      if (intent === 'child' && saved) {
        resetForm(savedId, null, '', true);
        setStatus('已保存，正在新增「' + title + '」的子节点', 'ok');
      } else if (intent === 'sibling' && saved) {
        resetForm(String(saved.node.parent_id || ''), null, '', true, title);
        setStatus('已保存，正在新增「' + title + '」的同级节点', 'ok');
      } else if (saved) {
        editNode(savedId);
        setStatus('已保存', 'ok');
      } else {
        resetForm('', null, '', true);
        setStatus('已保存', 'ok');
      }
    } catch (error) {
      setStatus('保存失败：' + error.message, 'error');
    }
  }

  async function remove() {
    if (!state.editingId) return;
    const node = flatNodes().find(function (row) { return row.node.id === state.editingId; });
    const name = node ? nodeTitle(node.node) : state.editingId;
    if (!window.confirm('删除「' + name + '」及其全部下级节点？\n已生成的讲义不受影响，但这个大纲节点会从所有选择列表里消失。')) return;
    try {
      const data = await api('/api/handout/custom-outline/nodes/' + encodeURIComponent(state.editingId), { method: 'DELETE' });
      applyPayload(data, { reason: 'delete' });
      resetForm('', null, '', false);
      setStatus('已删除', 'ok');
    } catch (error) {
      setStatus('删除失败：' + error.message, 'error');
    }
  }

  function editNode(nodeId) {
    const row = flatNodes().find(function (entry) { return entry.node.id === nodeId; });
    if (!row) return;
    resetForm(row.node.parent_id || '', row.node, '', false);
  }

  function applyPayload(payload, meta) {
    if (!payload) return;
    const overlay = ensureOverlay();
    const host = overlay.querySelector('[data-co-tree]');
    const scrollTop = host ? host.scrollTop : 0;
    state.payload = payload;
    renderTree();
    renderParentOptions();
    updateFormTitle();
    if (host) host.scrollTop = scrollTop;
    if (typeof state.onChange === 'function') {
      try { state.onChange(payload, meta || {}); } catch (error) { /* 页面回调失败不影响管理弹窗 */ }
    }
  }

  function open(options) {
    const overlay = ensureOverlay();
    state.onChange = options && options.onChange;
    state.parentId = String((options && options.parentId) || '');
    state.parentLabel = String((options && options.parentLabel) || '');
    const scopeSelect = overlay.querySelector('[data-co-source-scope]');
    if (scopeSelect && options && options.sourceScope) {
      scopeSelect.value = String(options.sourceScope);
    }
    overlay.classList.remove('hidden');
    overlay.classList.add('flex');
    document.body.classList.add('overflow-hidden');
    resetForm(
      state.parentId,
      null,
      (options && options.title) || '',
      Boolean(options && (options.focusTitle || options.title)),
      (options && options.siblingName) || ''
    );
    const host = overlay.querySelector('[data-co-tree]');
    if (host) host.scrollTop = 0;
    fetchTree().then(function (payload) {
      applyPayload(payload, { reason: 'load' });
      if (options && options.editId) {
        editNode(String(options.editId));
      } else if (options && (options.focusTitle || options.title)) {
        focusTitle();
      }
    }).catch(function (error) {
      setStatus('大纲加载失败：' + error.message, 'error');
    });
  }

  function close() {
    if (!state.overlay) return;
    state.overlay.classList.add('hidden');
    state.overlay.classList.remove('flex');
    document.body.classList.remove('overflow-hidden');
  }

  window.CustomOutline = {
    api: api,
    esc: esc,
    fetchTree: fetchTree,
    fetchSources: fetchSources,
    open: open,
    close: close,
    flatten: flatten,
    // 便捷入口：直接打开「新增节点」表单，parentId 决定子级/根节点。
    openCreate: function (options) {
      const opts = options || {};
      open({
        parentId: opts.parentId || '',
        parentLabel: opts.parentLabel || '',
        sourceScope: opts.sourceScope || '',
        title: opts.title || '',
        siblingName: opts.siblingName || '',
        focusTitle: true,
        onChange: opts.onChange,
      });
    },
  };
})();
