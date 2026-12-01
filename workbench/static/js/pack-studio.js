/* Standalone admin workbench: the server owns draft membership and revisions. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const el = (tag, cls = '', text = '') => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (text !== '') element.textContent = text;
    return element;
  };
  function button(text, onClick, cls = '') {
    const b = el('button', cls, text);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }
  const list = value => Array.isArray(value) ? value : [];
  const positiveId = n => Number.isSafeInteger(n) && n > 0;
  const draftIdOk = s => typeof s === 'string' && /^[a-zA-Z0-9_-]{1,96}$/.test(s);
  const difficulty = {any:'不限难度', level_1:'1 档 · 容易', level_2:'2 档 · 较易', level_3:'3 档 · 中等', level_4:'4 档 · 较难', level_5:'5 档 · 困难'};
  const types = {choice:'选择题', single_choice:'单选题', multi_choice:'多选题', fill_in_blank:'填空题', fill_blank:'填空题', fill_in:'填空题', detailed_answer:'解答题', true_false:'判断题', short_answer:'简答题'};
  const statuses = {searching:'检索中', ready:'待审核', failed:'生成失败', final:'已定稿'};
  const verdicts = {match:'匹配', review:'需复核', reject:'已排除'};
  const nameOf = (labels, v, fallback) => Object.hasOwn(labels, v) ? labels[v] : fallback;
  const diffLabel = v => nameOf(difficulty, v, '难度未标注');
  const tag = (group, value, fallback = '未知') => el('span', 'tag ' + (Object.hasOwn(group, value) ? value : ''), nameOf(group, value, fallback));
  const hint = text => el('p', 'hint', text);
  const empty = text => el('p', 'empty', text);
  const state = {nodes:[], tree:null, chain:[], selected:null, searchPage:0, draft:null, index:0, byId:new Map(), selectedPage:0, poll:0, editing:false, pool:null};
  const root = '/api/pack-studio';
  const draftPath = id => '/drafts/' + encodeURIComponent(id);
  const draftLink = id => '/pack-studio?' + new URLSearchParams({id});

  async function api(path, body) {
    const headers = {Accept:'application/json'};
    if (window.__localToken) headers['X-Local-Token'] = window.__localToken;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const res = await fetch(root + path, {method:body === undefined ? 'GET' : 'POST', headers, credentials:'same-origin', redirect:'error', cache:'no-store', body:body === undefined ? undefined : JSON.stringify(body)});
    let data;
    try { data = await res.json(); } catch (_) { /* handle non-JSON errors below */ }
    if (!res.ok) {
      const detail = data?.detail || data?.error;
      const msg = typeof detail === 'string' ? detail : list(detail).map(o => o?.msg).filter(Boolean).join('；');
      const err = new Error(msg || ((res.status === 401 || res.status === 403) ? '需要管理员权限。请先从工作台登录，再打开此页。' : `请求失败（${res.status}）`));
      err.status = res.status;
      throw err;
    }
    if (!data || typeof data !== 'object') throw new Error('服务未返回有效的草稿数据。');
    return data;
  }
  function notice(text = '', error = false) {
    const box = $('notice'); box.textContent = text; box.hidden = !text;
    box.dataset.kind = error ? 'error' : 'info';
    if (text && error) box.scrollIntoView({block:'nearest'});
  }
  function pager(host, count, page, size, go) {
    if (count <= size) return;
    const pages = Math.ceil(count / size), nav = el('nav', 'pager');
    const prev = button('上一页', () => go(page - 1)), next = button('下一页', () => go(page + 1));
    prev.disabled = page <= 0; next.disabled = page >= pages - 1;
    nav.append(prev, el('span', '', `${page + 1} / ${pages} 页 · ${count} 项`), next); host.append(nav);
  }
  function branch(title = '') { return {title, children:new Map(), row:null}; }
  function pathParts(path) {
    return (Array.isArray(path) ? path : String(path || '').split(/\s*(?:\/|／|>|＞|›|→)\s*/u)).map(v => String(v).trim()).filter(Boolean);
  }
  function selectNode(row) {
    state.selected = row;
    $('scope-label').textContent = row?.path || '未限定节点';
    $('scope-note').textContent = row ? '只在这个学科网范围内检索。' : '可只填写下方的出题要求。';
    $('clear-node').hidden = !row;
    $('node-picker').open = false;
    $('node-picker').querySelector('summary').focus();
  }
  function renderNodes() {
    const host = $('node-browser'); host.replaceChildren();
    if (!state.tree) return;
    const query = $('node-search').value.trim().toLocaleLowerCase();
    if (query) {
      const terms = query.split(/\s+/), found = state.nodes.filter(row => terms.every(t => row.key.includes(t)));
      $('node-status').textContent = `${found.length} 个匹配节点 · 点完整路径确定范围`;
      const rows = el('div','node-list');
      found.slice(state.searchPage * 20, (state.searchPage + 1) * 20).forEach(row => rows.append(button(row.path, () => selectNode(row))));
      host.append(rows); if (!found.length) host.append(hint('可换个关键词，或收起目录，只填写自定义要求。'));
      pager(host, found.length, state.searchPage, 20, p => { state.searchPage = p; renderNodes(); });
      return;
    }
    $('node-status').textContent = state.nodes.length ? `逐级展开目录；可选中有题库节点的任意层级。共 ${state.nodes.length} 个节点，已排除竞赛。` : '目录暂无可选节点，仍可按自定义要求出题。';
    let current = state.tree;
    const levels = el('div','node-levels');
    for (let level = 0; current && current.children.size; level++) {
      const sel = el('select'); sel.setAttribute('aria-label', `学科网第 ${level + 1} 级`);
      sel.add(new Option(`第 ${level + 1} 级：请选择`, ''));
      for (const title of current.children.keys()) sel.add(new Option(title, title));
      sel.value = state.chain[level] || '';
      sel.addEventListener('change', () => { state.chain = state.chain.slice(0, level); if (sel.value) state.chain.push(sel.value); renderNodes(); });
      levels.append(sel);
      if (!sel.value) break;
      current = current.children.get(sel.value);
    }
    host.append(levels);
    if (current?.row) {
      host.append(hint(current.row.path), button('使用此节点', () => selectNode(current.row), 'node-use soft'));
    }
  }
  async function loadNodes() {
    try {
      const data = await api('/nodes'); state.tree = branch(); state.nodes = [];
      for (const raw of list(data.items)) {
        if (!raw?.id) continue;
        const parts = pathParts(raw.path); if (!parts.length && raw.title) parts.push(raw.title);
        if (!parts.length || parts.some(t => t.includes('竞赛'))) continue;
        const path = parts.join(' / '), row = {id:raw.id, path, title:raw.title || parts.at(-1), key:path.toLocaleLowerCase()};
        state.nodes.push(row);
        let ptr = state.tree;
        parts.forEach(t => { if (!ptr.children.has(t)) ptr.children.set(t, branch(t)); ptr = ptr.children.get(t); });
        ptr.row = row;
      }
      renderNodes();
    } catch (err) {
      $('node-status').textContent = `目录载入失败：${err.message} 仍可仅用自定义要求出题。`;
      $('node-browser').replaceChildren(button('重试目录', loadNodes));
    }
  }
  function addVersion(name, count, tier) {
    const row = el('div','version-row');
    function field(text, control, role) {
      const label = el('label', '', text); control.dataset.field = role;
      label.append(control); row.append(label); return control;
    }
    const n = field('版本名', el('input'), 'name'); n.maxLength = 32; n.required = true; n.value = name;
    const c = field('目标题数', el('input'), 'count'); c.type = 'number'; c.min = '1'; c.max = '60'; c.required = true; c.value = count;
    const s = field('题目难度', el('select'), 'difficulty'); Object.entries(difficulty).forEach(([value,label]) => s.add(new Option(label,value))); s.value = tier;
    const remove = button('移除版本', () => { row.remove(); updateTargets(); });
    row.append(remove); $('versions-input').append(row); updateTargets();
  }
  function inputVersions() {
    return Array.from($('versions-input').children, row => ({name:row.querySelector('[data-field=name]').value.trim(), count:Number(row.querySelector('[data-field=count]').value), difficulty:row.querySelector('select').value}));
  }
  function updateTargets() {
    const rows = $('versions-input').children, total = inputVersions().reduce((n,v) => n + v.count, 0);
    $('add-version').disabled = rows.length >= 4;
    Array.from(rows, r => { r.querySelector('button').disabled = rows.length < 2; });
    $('target-summary').textContent = `${rows.length} 个版本，目标共 ${total} 题 · 最多 4 版，每版 1–60 题，总数不超过 100。`;
  }
  async function createDraft(event) {
    event.preventDefault(); if ($('form-fields').disabled) return;
    const grade = $('grade').value, requirement = [grade && `适用年级：${grade}。`, $('requirement').value.trim()].filter(Boolean).join('\n');
    const versions = inputVersions(), node = state.selected;
    if (requirement.length > 1000) return notice('含年级说明的出题要求不能超过 1000 字。', true);
    if (!node && !$('requirement').value.trim()) { $('requirement').focus(); return notice('请选择学科网节点，或填写自定义出题要求。', true); }
    if (versions.some(v => !v.name) || new Set(versions.map(v => v.name)).size !== versions.length) return notice('请给每个版本填写不同的名称，便于分开审核与导出。', true);
    if (versions.some(v => !Number.isInteger(v.count) || v.count < 1 || v.count > 60) || versions.reduce((n,v) => n + v.count,0) > 100) return notice('每版需 1–60 题，合计最多 100 题。', true);
    const title = $('pack-title').value.trim() || `${node?.title || requirement.slice(0, 20)} · 练习题包`;
    notice(); $('form-fields').disabled = true; $('generate').textContent = '正在提交…';
    try {
      const draft = await api('/drafts', {title:title.slice(0,100), node_id:node?.id || '', requirement, game_only:document.querySelector('[name=pool-mode]:checked').value === 'game', versions});
      checkDraft(draft);
      history.replaceState(null, '', draftLink(String(draft.id))); accept(draft); loadRecent();
      window.scrollTo(0, 0);
    } catch (err) { notice(`未能打开新草稿：${err.message} 可先检查最近草稿，避免重复提交。`, true); loadRecent(); }
    finally { $('form-fields').disabled = false; $('generate').textContent = '生成题包草稿 →'; }
  }
  async function loadRecent() {
    const host = $('recent-list');
    try {
      const data = await api('/drafts'); host.replaceChildren();
      for (const d of list(data.items)) {
        if (!draftIdOk(String(d?.id || ''))) continue;
        const a = el('a', 'recent-link'); a.href = draftLink(d.id);
        if (new URLSearchParams(location.search).get('id') === String(d.id)) a.setAttribute('aria-current','page');
        const details = el('small'); details.append(tag(statuses, d.status));
        if (d.updated_at) {
          const when = new Date(d.updated_at);
          if (!Number.isNaN(when.getTime())) details.append(document.createTextNode('更新 ' + when.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})));
        }
        a.append(el('b','', d.title || '未命名题包'), details); host.append(a);
      }
      if (!host.childElementCount) host.append(empty('还没有草稿。生成后可从这里恢复审核。'));
    } catch (err) { host.replaceChildren(hint(`最近草稿载入失败：${err.message}`),button('重试列表',loadRecent)); }
  }
  function checkDraft(d, expected = null) {
    if (!d || !draftIdOk(String(d.id || '')) || (expected !== null && String(d.id) !== String(expected)) || !Object.hasOwn(statuses, d.status)) throw new Error('草稿标识或状态不正确，请重新读取。');
  }
  function scopeText(config) {
    const path = pathParts(config.node_path || config.path).join(' / ');
    return path || (config.node_id && (state.nodes.find(n => n.id === config.node_id)?.path || `节点 ${config.node_id}`)) || '自定义要求 · 不限节点';
  }
  function accept(d) {
    clearTimeout(state.poll); state.draft = d;
    state.byId = new Map(list(d.items).filter(q => positiveId(q?.id)).map(q => [q.id,q]));
    state.index = Math.min(state.index, Math.max(list(d.versions).length - 1, 0));
    $('builder').hidden = true; $('draft-view').hidden = false; renderDraft();
    if (d.status === 'searching') state.poll = setTimeout(() => readDraft(d.id), 2200);
  }
  async function readDraft(id) {
    clearTimeout(state.poll);
    try {
      const before = state.draft?.status, d = await api(draftPath(id));
      checkDraft(d,id); accept(d);
      if (before && before !== d.status) loadRecent();
    } catch (err) {
      const box = el('div','draft-section'); box.append(el('h2','', '无法读取草稿'),el('p','message error', err.message),hint('请重试读取最新状态。此操作不会重新生成题包。'),button('重试读取',() => readDraft(id)));
      $('draft-view').replaceChildren(box); $('draft-view').hidden = false;
    }
  }
  const versionsOf = d => list(d.versions);
  const idsOf = v => list(v?.ids);
  const gap = v => Math.max(0, Number(v.count || 0) - idsOf(v).length);
  const used = () => new Set(versionsOf(state.draft).flatMap(idsOf));
  const activeVersion = () => versionsOf(state.draft)[state.index];
  function tally(value, fallback = 0) { return Number.isInteger(value) && value >= 0 ? value : fallback; }
  function renderWarnings(host,d) {
    const warnings = list(d.stats?.warnings).filter(v => typeof v === 'string' && v);
    const errors = d.stats?.model_errors, num = Array.isArray(errors) ? errors.length : tally(errors);
    if (num) warnings.unshift(`有 ${num} 次模型调用未成功；未得到证据的题不视为已匹配。`);
    if (d.stats?.candidates_limited) warnings.push('此次候选池受检索上限限制，未覆盖全部题目。');
    for (const msg of new Set(warnings)) host.append(el('p', 'message warn', msg));
  }
  // Reuse criteria, not the failed or empty draft itself. No API writes until the teacher submits.
  function cloneCriteria() {
    const d = state.draft, cfg = d.config || {};
    clearTimeout(state.poll); state.draft = null; state.index = 0; state.selectedPage = 0; state.chain = []; state.searchPage = 0;
    history.replaceState(null,'','/pack-studio'); $('builder').hidden = false; $('draft-view').hidden = true;
    $('pack-title').value = d.title || ''; $('node-search').value = ''; $('grade').value = '';
    let req = String(cfg.requirement || '');
    const grade = /^适用年级：([^。\n]+)。(?:\n|$)/.exec(req);
    if (grade && Array.from($('grade').options).some(o => o.value === grade[1])) { $('grade').value = grade[1]; req = req.slice(grade[0].length); }
    $('requirement').value = req;
    selectNode(cfg.node_id ? {id:cfg.node_id,path:scopeText(cfg),title:pathParts(cfg.node_path).at(-1) || '学科网练习'} : null);
    document.querySelector(`[name=pool-mode][value=${cfg.game_only ? 'game' : 'mixed'}]`).checked = true;
    $('versions-input').replaceChildren();
    for (const v of (list(cfg.versions).length ? cfg.versions : versionsOf(d))) addVersion(v.name,v.count,v.difficulty);
    if (!$('versions-input').childElementCount) addVersion('基础版',10,'any');
    if (!state.tree) loadNodes(); else renderNodes();
    loadRecent(); notice('已复制检索条件。可调整后生成新草稿，原草稿不变。'); $('pack-title').focus();
  }
  function renderDraft() {
    const d = state.draft, host = $('draft-view'), config = d.config || {}, ready = d.status === 'ready', final = d.status === 'final';
    host.replaceChildren();
    const head = el('div','panel-head'), title = el('div'); title.append(el('p','kicker','题包审核'),el('h2','',d.title || '未命名题包')); head.append(title,tag(statuses,d.status)); host.append(head);
    const info = el('div','draft-section');
    info.append(el('b','','检索条件'),el('p','draft-meta', `${scopeText(config)}　·　${config.game_only ? '仅闯关适用' : '混合题型'}`));
    if (config.requirement) info.append(el('p','draft-meta',`出题要求：${config.requirement}`));
    renderWarnings(info,d); host.append(info);
    if (d.status === 'searching') { info.append(el('p','message','正在检索并审核候选题。本页会自动更新；也可稍后从最近草稿继续。')); return; }
    if (d.status === 'failed') info.append(el('p','message error',`生成失败：${d.error || '服务未返回具体原因。'} 此草稿不能定稿。`));
    else if (d.error) info.append(el('p','message warn',String(d.error)));
    const items = [...state.byId.values()], counts = Object.fromEntries(Object.keys(verdicts).map(k => [k,items.filter(q => q.verdict === k).length]));
    const pool = el('div','draft-section'), head2 = el('div','review-tools');
    head2.append(el('h3','', '候选审核结果'), button('查看候选与排除依据', () => openPool('inspect'), 'soft'));
    const chips = el('div','tally');
    for (const [k,label] of Object.entries(verdicts)) chips.append(el('span',`tag ${k}`,`${label} ${counts[k]}`));
    pool.append(head2,chips,hint('匹配题可入版；需复核题须手动确认。排除题仅供查看，不能加入。'));
    if (items.length === 0) pool.append(empty('本次没有可查看的候选，不以其他题目填充。可复制原条件，放宽节点或调整要求。'));
    if (d.status === 'failed' || (ready && !items.length)) pool.append(button('复制条件重新出题',cloneCriteria,'soft'));
    host.append(pool);
    if (!ready && !final) return;
    const versions = versionsOf(d), v = activeVersion();
    if (!v) { host.append(empty('此草稿没有版本，无法定稿或导出。')); return; }
    const section = el('section','draft-section'), tabs = el('div','tabs'); tabs.setAttribute('aria-label','选择题包版本');
    versions.forEach((other,i) => {
      const b = button(`${other.name} · ${idsOf(other).length}/${other.count}${gap(other) ? ' · 缺 ' + gap(other) : ''}`,() => { state.index = i; state.selectedPage = 0; renderDraft(); });
      b.setAttribute('aria-pressed',String(i === state.index)); tabs.append(b);
    });
    section.append(el('h3','','分版题单'),tabs);
    const ids = idsOf(v), summary = el('div','version-summary');
    summary.append(el('b','', `${v.name} · ${diffLabel(v.difficulty)}`), el('span',gap(v) ? 'tag short':'tag match',`已选 ${ids.length} / ${v.count} 题 · ${gap(v) ? '缺 ' + gap(v) + ' 题' : '足量'}`));
    section.append(summary);
    if (ready) {
      const add = button('＋ 从候选池补题', () => openPool('add'),'soft'); add.disabled = gap(v) <= 0;
      section.append(add);
    } else {
      const handoff = button('在模块二打开此版 →', handoffToPaper, 'primary'); handoff.disabled = !ids.length;
      const actions = el('div','actions'); actions.append(handoff);
      if (config.game_only && ids.length) actions.append(button('导出召唤师 JSON', exportSummoner, 'soft'));
      section.append(actions);
      if (config.game_only && ids.length) section.append(hint('召唤师 JSON 仅支持纯文本四选一，文件下载不会发布题包。'));
    }
    const selected = el('div'); section.append(selected); host.append(section);
    if (!ids.length) selected.append(empty('本版还没有题目。' + (ready ? '可查看候选池，或在定稿时明确保留缺口。' : '空版本不能载入模块二。')));
    const size = 10; state.selectedPage = Math.max(0,Math.min(state.selectedPage, Math.ceil(ids.length / size) - 1));
    ids.slice(state.selectedPage * size, (state.selectedPage + 1) * size).forEach((id,i) => {
      const q = state.byId.get(id), card = q ? questionCard(q,`第 ${state.selectedPage * size + i + 1} 题`) : el('article','card',`题号 #${id} 没有对应的候选详情。`);
      if (ready && positiveId(id)) {
        const actions = el('div','actions');
        actions.append(button('换题', () => openPool('replace',id)),button('从本版移除', () => { if (window.confirm(`从「${v.name}」移除 #${id}？不会删除题库原题。`)) editDraft('remove',{question_id:id}); }, 'danger'));
        card.append(actions);
      }
      selected.append(card);
    });
    pager(selected, ids.length, state.selectedPage, size, p => { state.selectedPage = p; renderDraft(); });
    const footer = el('div','form-footer');
    if (ready) {
      const lock = button('全部版本定稿',finalizeDraft,'primary'); lock.disabled = !versions.some(o => idsOf(o).length);
      footer.append(hint(lock.disabled ? '至少选入一道题后才能定稿。' : '一次锁定全部版本；定稿后可分版送入组卷。'),lock);
    } else footer.append(hint('全部版本已锁定。载入模块二只替换卷面，不改此题包，也不向学生发布。'),button('下载审定题单',downloadManifest));
    host.append(footer);
  }
  function renderQuestion(host, question) {
    // Force a safe layout choice; never insert the draft's metadata into renderer attributes.
    if (window.DOMPurify && window.QuestionRender) {
      window.QuestionRender.renderInto(host, question, {figureAlign:'center', figureSize:'auto'});
    } else host.textContent = question.content || '没有题干内容';
  }
  function questionCard(q, prefix = '候选题') {
    const card = el('article','card'), top = el('div','card-head'), meta = el('div','card-meta');
    const kind = nameOf(types,q.question_type,q.question_type || '题型未标注');
    meta.append(tag(verdicts,q.verdict),el('span','',kind),el('span','',diffLabel(q.difficulty)));
    top.append(el('strong','',`${prefix}　#${q.id}`),meta); card.append(top);
    const body = el('div','q-body'); renderQuestion(body,q); card.append(body);
    card.append(el('p','reason',`审核依据：${q.reason || '未提供审核依据，请对照原题核实。'}`));
    if (q.source) card.append(hint(`来源：${q.source}`));
    const answer = el('details','answer'); answer.append(el('summary','', '查看答案与解析'));
    answer.addEventListener('toggle', () => {
      if (!answer.open || answer.childElementCount !== 1) return;
      const text = el('div','q-body'); answer.append(text);
      if (q.answer_markdown) renderQuestion(text,{id:q.id,content:q.answer_markdown});
      else text.textContent = '原题未提供答案或解析。';
    });
    card.append(answer); return card;
  }
  function selectionKeys() {
    const ids = used(), stems = new Set();
    for (const id of ids) {
      const q = state.byId.get(id); if (q) stems.add(stemKey(q));
    }
    return {ids, stems};
  }
  const stemKey = q => String(q.content || '').normalize('NFKC').replace(/\s+/gu,'').toLowerCase();
  function candidateBlock(q, v, keys) {
    if (!positiveId(q.id) || !['match','review'].includes(q.verdict)) return '已排除或未审核，不能加入';
    if (keys.ids.has(q.id) || keys.stems.has(stemKey(q))) return '这道题或相同题面已入版';
    if (v.difficulty !== 'any' && v.difficulty !== q.difficulty) return '不符合本版难度';
    if (state.draft.config?.game_only && !['choice','single_choice'].includes(q.question_type)) return '不属于闯关单选题';
    return '';
  }
  function openPool(mode, oldId = null) {
    if (state.editing || (mode !== 'inspect' && state.draft.status !== 'ready')) return;
    const v = activeVersion();
    if (mode === 'replace' && !idsOf(v).includes(oldId)) return;
    if (mode === 'add' && (!v || !gap(v))) return;
    state.pool = {mode, oldId, filter:mode === 'inspect' ? 'all' : 'match', page:0};
    $('pool-title').textContent = mode === 'inspect' ? '全部候选与审核依据' : mode === 'add' ? `补题给「${v.name}」` : `替换「${v.name}」中的 #${oldId}`;
    $('pool-dialog').showModal(); renderPool();
  }
  function renderPool() {
    const p = state.pool;
    if (!p) return;
    const inspect = p.mode === 'inspect', v = activeVersion(), membership = selectionKeys(), items = [...state.byId.values()];
    const options = inspect ? {all:'全部',...verdicts} : {match:'可选匹配',review:'可选需复核'};
    const candidates = inspect ? items : items.filter(q => !candidateBlock(q,v,membership));
    const controls = $('pool-controls'), rows = $('pool-list'); controls.replaceChildren(); rows.replaceChildren();
    controls.append(el('p','',inspect ? '按审核结论查看原题、来源、理由及答案。' : `${diffLabel(v.difficulty)}；仅列出符合档位且未被其他版本或本版占用的题。`));
    const filters = el('div','pool-filters');
    for (const [key,label] of Object.entries(options)) {
      const count = key === 'all' ? candidates.length : candidates.filter(q => q.verdict === key).length;
      const b = button(`${label} ${count}`, () => { p.filter = key; p.page = 0; renderPool(); });
      b.setAttribute('aria-pressed',String(p.filter === key)); filters.append(b);
    }
    controls.append(filters);
    const visible = candidates.filter(q => p.filter === 'all' || q.verdict === p.filter);
    // In the evidence browser, bring unresolved and excluded records forward instead of burying them behind matches.
    if (inspect && p.filter === 'all') {
      const order = {review:0,reject:1,match:2}; visible.sort((a,b) => (order[a.verdict] ?? 3) - (order[b.verdict] ?? 3));
    }
    const size = 6;
    for (const q of visible.slice(p.page * size,(p.page + 1) * size)) {
      const card = questionCard(q);
      const membershipNames = versionsOf(state.draft).filter(ver => idsOf(ver).includes(q.id)).map(ver => ver.name);
      if (inspect) card.append(hint(membershipNames.length ? `已入版：${membershipNames.join('、')}` : '未入版'));
      else {
        const actions = el('div','actions');
        actions.append(button(p.mode === 'add' ? '加入此版' : '选此题替换', () => {
          if (candidateBlock(q,v,selectionKeys()) || state.draft.status !== 'ready') return;
          if (q.verdict === 'review' && !window.confirm(`这道题仍需复核。\n#${q.id}：${q.reason || '未提供依据'}\n请核对原题与答案。确认仍将它${p.mode === 'add' ? '加入' : '换入'}「${v.name}」？`)) return;
          $('pool-dialog').close();
          editDraft(p.mode, p.mode === 'add' ? {target_id:q.id} : {question_id:p.oldId,target_id:q.id});
        }, q.verdict === 'match' ? 'soft' : ''));
        card.append(actions);
      }
      rows.append(card);
    }
    if (!visible.length) rows.append(empty(inspect ? '这一分类没有候选题。' : '没有符合这一分类的可选题。可查看另一分类，或保留本版缺口。'));
    pager(rows, visible.length, p.page, size, n => { p.page = n; renderPool(); }); rows.scrollTop = 0;
  }
  async function editDraft(action, fields = {}) {
    const d = state.draft;
    if (state.editing || d?.status !== 'ready' || !activeVersion()) return;
    if (!Number.isSafeInteger(d.revision)) return notice('草稿缺少有效修订号，请刷新后再编辑。',true);
    state.editing = true; $('draft-view').inert = true; $('draft-view').setAttribute('aria-busy','true'); notice('正在保存草稿…');
    try {
      const updated = await api(draftPath(d.id) + '/edit', {revision:d.revision, action, version:state.index, ...fields});
      checkDraft(updated,d.id); accept(updated); notice(action === 'finalize' ? '全部版本已定稿。切换版本即可分别送入模块二。' : '题单已保存。'); loadRecent();
    } catch (err) {
      // Never retry an ambiguous mutation. Re-read the canonical revision before enabling another edit.
      await readDraft(d.id);
      notice(`${err.status === 409 ? '草稿已发生变化，请重新核对再操作。' : '未能确认本次修改，请核对最新题单。'} ${err.message}`,true);
    } finally { state.editing = false; $('draft-view').inert = false; $('draft-view').removeAttribute('aria-busy'); }
  }
  function finalizeDraft() {
    const versions = versionsOf(state.draft);
    const shortages = versions.filter(v => gap(v)).map(v => `${v.name}：已选 ${idsOf(v).length}/${v.count}，缺 ${gap(v)} 题`);
    const missing = shortages.length ? `以下版本未满额：\n${shortages.join('\n')}\n确认接受上述缺口并定稿？` : '确认定稿？';
    if (state.draft.status === 'ready' && versions.some(v => idsOf(v).length) && window.confirm(`定稿将锁定全部 ${versions.length} 个版本，之后不能再换题或补题，不会向学生发布。\n${missing}`)) editDraft('finalize');
  }
  async function handoffToPaper() {
    const d = state.draft, v = activeVersion();
    if (d?.status !== 'final' || !v) return;
    const ids = idsOf(v);
    if (!ids.length || new Set(ids).size !== ids.length || ids.some(id => !state.byId.has(id) || !['match','review'].includes(state.byId.get(id).verdict))) return notice('此版有题号不可用，未替换模块二卷面。',true);
    try {
      const raw = localStorage.getItem('mathbank_paper_cart');
      let cart;
      try { cart = raw === null ? [] : JSON.parse(raw); } catch (_) { /* unknown cart is not an empty cart */ }
      if (!Array.isArray(cart)) {
        if (!window.confirm('无法确认模块二现有卷面的内容，继续可能覆盖未保存的题目。确定替换？')) return;
      } else if (cart.length && !window.confirm(`模块二里现在还有 ${cart.length} 道题。打开「${v.name}」会替换当前卷面，不影响题库原题。确定继续？`)) return;
      const result = await api(`${draftPath(d.id)}/paper/${state.index}`), items = result.items;
      if (!Array.isArray(items) || items.length !== ids.length || items.some((q,i)=>q.id!==ids[i])) return notice('原题已变化，未替换模块二卷面。', true);
      sessionStorage.setItem('mathbank_paper_from_homework', JSON.stringify({title:`${d.title} · ${v.name}`, subtitle:`${diffLabel(v.difficulty)} · ${ids.length} 题`, items}));
      location.assign('/');
    } catch (err) { notice(`无法安全交接卷面：${err.message}`,true); }
  }
  function downloadManifest() {
    const d = state.draft;
    if (d?.status !== 'final') return;
    const selected = used(), data = {format:'mathbank-pack-studio/1',id:d.id,title:d.title,status:d.status,revision:d.revision,config:d.config,versions:d.versions,items:[...state.byId.values()].filter(q => selected.has(q.id))};
    saveJSON(data, `审定题单-${d.title || '题包'}`);
  }
  function saveJSON(data, name) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json;charset=utf-8'}));
    const a = el('a'); a.href = url; a.download = name.replace(/[\\/:*?"<>|\u0000-\u001f]/g,'_').slice(0,100) + '.json';
    document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url),1000);
  }
  async function exportSummoner(event) {
    const d = state.draft, v = activeVersion(), b = event.currentTarget;
    if (!d?.config?.game_only || d.status !== 'final' || !idsOf(v).length || b.disabled) return;
    b.disabled = true;
    try {
      const data = await api(`${draftPath(d.id)}/summoner/${state.index}`);
      saveJSON(data,`召唤师-${d.title}-${v.name}`);
      notice(`已下载「${v.name}」的召唤师 JSON，未发布。`);
    } catch (err) { notice(`无法导出召唤师 JSON：${err.message}`,true); }
    finally { b.disabled = false; }
  }
  $('close-pool').addEventListener('click', () => $('pool-dialog').close());
  $('pool-dialog').addEventListener('close', () => { state.pool = null; $('pool-list').replaceChildren(); });
  $('clear-node').addEventListener('click', () => selectNode(null));
  $('node-search').addEventListener('input', () => { state.searchPage = 0; renderNodes(); });
  $('node-search').addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });
  $('builder').addEventListener('submit',createDraft);
  $('versions-input').addEventListener('input',updateTargets);
  $('add-version').addEventListener('click', () => {
    const existing = inputVersions(); if (existing.length >= 4) return;
    const name = ['基础版','标准版','提高版','拓展版','版本 5'].find(n => !existing.some(v => v.name === n));
    addVersion(name, 10, 'any');
  });
  if (window.matchMedia('(max-width:800px)').matches) $('recent-panel').open = false;
  loadRecent();
  const id = new URLSearchParams(location.search).get('id');
  if (id === null) {
    addVersion('基础版',10,'any'); $('builder').hidden = false; loadNodes();
  } else if (!draftIdOk(id)) {
    notice('草稿链接格式不正确，请从最近草稿重新打开。',true); $('recent-panel').open = true;
  } else {
    $('draft-view').hidden = false; $('draft-view').append(empty('正在读取题包草稿…')); readDraft(id);
  }
})();
