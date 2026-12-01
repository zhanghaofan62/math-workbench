(() => {
    'use strict';

    const state = {
        page: 1,
        pageSize: 24,
        totalPages: 1,
        selected: new Set(),
        items: [],
        activeBatch: null,
        taskId: '',
        pollTimer: null,
    };

    const byId = (id) => document.getElementById(id);
    const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[character]);
    const readable = (value) => String(value || '').replace(/\s+/g, ' ').trim();
    const localToken = () => window.__localToken || localStorage.getItem('local_token') || '';

    async function api(path, options = {}) {
        const headers = new Headers(options.headers || {});
        if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
        if (!['GET', 'HEAD'].includes(String(options.method || 'GET').toUpperCase()) && localToken()) {
            headers.set('X-Local-Token', localToken());
        }
        const response = await fetch(path, { ...options, headers, credentials: 'same-origin' });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || data.message || `请求失败（${response.status}）`);
        return data;
    }

    function setMessage(text, kind = '') {
        const el = byId('task-status');
        el.textContent = text;
        el.className = `${kind || 'muted'}`;
    }

    function updateSelection() {
        byId('selected-count').textContent = `已选 ${state.selected.size}`;
        byId('start-batch').disabled = state.selected.size === 0 || state.selected.size > 100;
        byId('start-batch').textContent = state.selected.size > 100
            ? '单次最多选择 100 道题'
            : `单模型标注所选题目（${state.selected.size}）`;
    }

    async function loadQuestions() {
        const search = byId('question-search').value.trim();
        const params = new URLSearchParams({
            page: String(state.page),
            page_size: String(state.pageSize),
            sort: 'asc',
        });
        if (search) params.set('q', search);
        const data = await api(`/api/questions?${params}`);
        state.items = data.items || [];
        state.totalPages = Math.max(1, Number(data.total_pages || 1));
        byId('question-total').textContent = `共 ${Number(data.total || 0).toLocaleString()} 道题`;
        byId('page-label').textContent = `第 ${state.page} / ${state.totalPages} 页`;
        byId('prev-page').disabled = state.page <= 1;
        byId('next-page').disabled = state.page >= state.totalPages;
        const list = byId('question-list');
        if (!state.items.length) {
            list.innerHTML = '<div class="empty">没有找到题目。</div>';
            return;
        }
        list.innerHTML = state.items.map((item) => {
            const selected = state.selected.has(Number(item.id));
            return `<label class="question">
                <input type="checkbox" data-question-id="${Number(item.id)}" ${selected ? 'checked' : ''}>
                <span><span class="question-meta">#${escapeHtml(item.seq_num)} · 题库编号 ${Number(item.id)} · ${escapeHtml(item.question_type || '题目')}</span>
                <span class="question-content">${escapeHtml(readable(item.content).slice(0, 190) || '（题干为空）')}</span></span>
            </label>`;
        }).join('');
        list.querySelectorAll('input[data-question-id]').forEach((input) => {
            input.addEventListener('change', () => {
                const id = Number(input.dataset.questionId);
                if (input.checked) state.selected.add(id); else state.selected.delete(id);
                updateSelection();
            });
        });
    }

    async function loadCatalog() {
        const data = await api('/api/labeling/catalog');
        const k12 = data.active?.k12_math;
        const shanghai = data.active?.shanghai_math_6_9;
        byId('catalog-stats').innerHTML = `
            <div class="stat"><strong>${Number(k12?.item_count || 0).toLocaleString()}</strong><span>K12 节点</span></div>
            <div class="stat"><strong>${Number(k12?.relation_count || 0).toLocaleString()}</strong><span>图谱关系</span></div>
            <div class="stat"><strong>${Number(shanghai?.details?.chapter_count || 0)}</strong><span>上海章节</span></div>
            <div class="stat"><strong>${Number(shanghai?.details?.section_count || 0)}</strong><span>上海小节</span></div>
            <div class="stat"><strong>${escapeHtml((k12?.version || '').slice(7, 19) || '未导入')}</strong><span>K12 版本</span></div>`;
    }

    async function loadBatches(selectId = '') {
        const data = await api('/api/labeling/batches?limit=60');
        const select = byId('batch-select');
        const previous = selectId || select.value;
        select.innerHTML = '<option value="">选择一个批次</option>' + (data.items || []).map((batch) => {
            const created = (batch.created_at || '').replace('T', ' ').slice(0, 16);
            return `<option value="${escapeHtml(batch.id)}">${escapeHtml(created)} · ${escapeHtml(batch.status)} · ${escapeHtml(batch.id.slice(0, 8))}</option>`;
        }).join('');
        if (previous && [...select.options].some((option) => option.value === previous)) select.value = previous;
    }

    async function startAnnotation() {
        const questionIds = [...state.selected];
        if (!questionIds.length || questionIds.length > 100) return;
        byId('start-batch').disabled = true;
        setMessage('正在创建标注批次…');
        try {
            const batch = await api('/api/labeling/batches', {
                method: 'POST', body: JSON.stringify({ target: 'k12_and_shanghai' })
            });
            state.activeBatch = batch.id;
            await loadBatches(batch.id);
            const task = await api(`/api/labeling/batches/${encodeURIComponent(batch.id)}/run`, {
                method: 'POST', body: JSON.stringify({ question_ids: questionIds })
            });
            state.taskId = task.task_id;
            byId('cancel-task').hidden = false;
            state.selected.clear();
            updateSelection();
            await loadQuestions();
            setMessage(`任务已排队：${questionIds.length} 道题。DeepSeek V4 Flash 将逐题标注，置信度低于 0.6 的题目进入人工审核。`);
            pollTask(state.taskId, batch.id);
        } catch (error) {
            setMessage(error.message, 'error');
            updateSelection();
        }
    }

    function pollTask(taskId, batchId) {
        if (state.pollTimer) clearInterval(state.pollTimer);
        state.pollTimer = setInterval(async () => {
            try {
                const task = await api(`/api/labeling/tasks/${encodeURIComponent(taskId)}`);
                const counts = task.counts || {};
                setMessage(`标注进度 ${task.completed || 0}/${task.requested || 0}；待核 ${counts.reviewing || 0}；失败 ${counts.failed || 0}。`, 'muted');
                if (['completed', 'error', 'cancelled'].includes(task.status)) {
                    clearInterval(state.pollTimer);
                    state.pollTimer = null;
                    state.taskId = '';
                    byId('cancel-task').hidden = true;
                    setMessage(`任务${task.status === 'completed' ? '完成' : task.status === 'cancelled' ? '已取消' : '异常结束'}。请逐条审核候选标签。`, task.status === 'completed' ? 'success' : 'error');
                    await loadBatches(batchId);
                    byId('batch-select').value = batchId;
                    await loadBatch(batchId);
                }
            } catch (error) {
                setMessage(`读取任务状态失败：${error.message}`, 'error');
            }
        }, 1600);
    }

    function renderBatch(data) {
        state.activeBatch = data.batch.id;
        const batch = data.batch;
        const stats = batch.stats || {};
        const counts = stats.counts || {};
        byId('batch-summary').textContent = `批次 ${batch.id} · ${batch.status} · 已处理 ${stats.completed || stats.questions_with_proposals || 0} 道 · 自动确认 ${counts.confirmed || 0} · 待人工审核 ${counts.reviewing || 0} · 失败 ${counts.failed || 0}`;
        byId('rollback-batch').disabled = batch.status === 'rolled_back';

        const labelsByQuestion = new Map();
        const placementsByQuestion = new Map();
        const eventsByQuestion = new Map();
        const addToMap = (map, key, item) => map.set(key, [...(map.get(key) || []), item]);
        for (const item of data.k12_labels || []) addToMap(labelsByQuestion, Number(item.question_id), item);
        for (const item of data.shanghai_placements || []) addToMap(placementsByQuestion, Number(item.question_id), item);
        for (const item of data.review_events || []) addToMap(eventsByQuestion, Number(item.question_id), item);
        const questionIds = [...new Set([...labelsByQuestion.keys(), ...placementsByQuestion.keys(), ...eventsByQuestion.keys()])].sort((a, b) => a - b);
        byId('confirm-visible').disabled = !(data.k12_labels || []).some((item) => item.status === 'proposed')
            && !(data.shanghai_placements || []).some((item) => item.status === 'proposed');
        if (!questionIds.length) {
            byId('review-results').innerHTML = '<div class="empty">这个批次还没有候选结果。</div>';
            return;
        }
        byId('review-results').innerHTML = questionIds.map((questionId) => {
            const question = data.questions?.[questionId] || {};
            const labels = labelsByQuestion.get(questionId) || [];
            const placements = placementsByQuestion.get(questionId) || [];
            const events = eventsByQuestion.get(questionId) || [];
            const difficultyReview = question.difficulty_review_status === 'reviewing' && question.difficulty_candidate_level
                ? `<div class="label-row"><span class="pill">难度</span><strong>当前：${escapeHtml(({ level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难' })[question.difficulty] || question.difficulty || '未设置')} · 候选：${escapeHtml(({ level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难' })[question.difficulty_candidate_level] || question.difficulty_candidate_level)}${question.difficulty_candidate_solve_rate == null ? '' : ` · 预计答对率 ${Number(question.difficulty_candidate_solve_rate).toFixed(2)}`}${question.difficulty_model_confidence == null ? '' : ` · 置信度 ${Number(question.difficulty_model_confidence).toFixed(2)}`}</strong><span class="muted">${escapeHtml(question.difficulty_review_reason || '置信度低于 0.6')}</span><div class="decision"><button class="ok" data-review-entity="difficulty" data-review-id="${questionId}" data-review-status="confirmed">采用候选难度</button><button class="danger" data-review-entity="difficulty" data-review-id="${questionId}" data-review-status="rejected">保留当前难度</button></div></div>`
                : '';
            const labelRows = labels.map((label) => {
                const title = label.node?.name || label.node_id;
                const role = ({ primary_concept: '主概念', supporting_concept: '辅助概念', skill: '解题技能' })[label.label_role] || label.label_role;
                const evidence = (label.evidence || []).join('；');
                return `<div class="label-row"><span class="pill">${escapeHtml(role)}</span><strong>${escapeHtml(title)}</strong>
                    <span class="muted">参考分 ${Number(label.confidence).toFixed(2)} · ${escapeHtml(label.status)}</span>
                    <div class="evidence">证据：${escapeHtml(evidence || '无')}</div>
                    ${label.status === 'proposed' || label.status === 'reviewing' ? `<div class="decision"><button class="ok" data-review-entity="k12" data-review-id="${label.id}" data-review-status="confirmed">确认</button><button class="danger" data-review-entity="k12" data-review-id="${label.id}" data-review-status="rejected">拒绝</button></div>` : ''}</div>`;
            }).join('');
            const placementRows = placements.map((placement) => {
                const node = placement.curriculum_node || {};
                const evidence = (placement.evidence || []).join('；');
                return `<div class="label-row"><span class="pill">${node.node_type === 'section' ? '上海小节' : '上海章节'}</span><strong>${escapeHtml(node.grade || '')} · ${escapeHtml(node.title || node.id || '')}</strong>
                    <span class="muted">${placement.is_primary ? '主要位置' : '章节归属'} · 参考分 ${Number(placement.confidence).toFixed(2)} · ${escapeHtml(placement.status)}</span>
                    <div class="evidence">证据：${escapeHtml(evidence || '无')}</div>
                    ${placement.status === 'proposed' || placement.status === 'reviewing' ? `<div class="decision"><button class="ok" data-review-entity="shanghai" data-review-id="${placement.id}" data-review-status="confirmed">确认</button><button class="danger" data-review-entity="shanghai" data-review-id="${placement.id}" data-review-status="rejected">拒绝</button></div>` : ''}</div>`;
            }).join('');
            const eventRows = events.map((event) => {
                const payload = event.payload || {};
                const title = event.action === 'low_confidence' ? '低置信度，需人工审核'
                    : event.action === 'low_confidence_reviewed' ? '低置信度，已人工处理'
                    : event.action === 'curriculum_needs_supplement' ? '目录待补充'
                    : event.action === 'curriculum_out_of_scope' ? '目录范围外'
                    : event.action === 'model_disagreement' ? '旧批次模型分歧记录' : event.action;
                const reviewActions = ['low_confidence', 'curriculum_needs_supplement', 'curriculum_out_of_scope'].includes(event.action)
                    ? `<div class="decision"><button class="ok" data-review-entity="event" data-review-id="${event.id}" data-review-status="confirmed">标记已人工处理</button></div>`
                    : '';
                return `<details class="result-group"><summary>${escapeHtml(title)}</summary><pre class="raw">${escapeHtml(JSON.stringify(payload, null, 2))}</pre>${reviewActions}</details>`;
            }).join('');
            return `<article class="result-group" data-question-group="${questionId}">
                <div class="row space"><h3 class="title">题目 #${escapeHtml(question.seq_num || '—')}（编号 ${questionId}）</h3><span class="muted">${escapeHtml(question.question_type || '')}</span></div>
                <div class="question-content">${escapeHtml(readable(question.content).slice(0, 700) || '没有候选标签；查看下面的分歧记录。')}</div>
                ${difficultyReview}${labelRows || ''}${placementRows || ''}${eventRows || ''}
                ${question.answer_markdown ? `<details class="small" style="margin-top:8px"><summary>查看答案与解析证据</summary><div class="evidence">${escapeHtml(String(question.answer_markdown).slice(0, 1600))}</div></details>` : ''}
                ${!labels.length && !placements.length && !events.length ? '<div class="empty">未生成可审核标签。</div>' : ''}
            </article>`;
        }).join('');
        byId('review-results').querySelectorAll('[data-review-id]').forEach((button) => {
            button.addEventListener('click', () => reviewOne(button));
        });
    }

    async function loadBatch(batchId = byId('batch-select').value) {
        if (!batchId) return;
        const data = await api(`/api/labeling/batches/${encodeURIComponent(batchId)}`);
        renderBatch(data);
    }

    async function reviewOne(button) {
        button.disabled = true;
        try {
            await api(`/api/labeling/batches/${encodeURIComponent(state.activeBatch)}/review`, {
                method: 'PATCH',
                body: JSON.stringify({ decisions: [{
                    entity: button.dataset.reviewEntity,
                    id: Number(button.dataset.reviewId),
                    status: button.dataset.reviewStatus,
                }] }),
            });
            await loadBatch(state.activeBatch);
        } catch (error) {
            button.disabled = false;
            setMessage(error.message, 'error');
        }
    }

    async function confirmVisible() {
        if (!state.activeBatch) return;
        const data = await api(`/api/labeling/batches/${encodeURIComponent(state.activeBatch)}`);
        const decisions = [];
        for (const item of data.k12_labels || []) if (item.status === 'proposed') decisions.push({ entity: 'k12', id: item.id, status: 'confirmed' });
        for (const item of data.shanghai_placements || []) if (item.status === 'proposed') decisions.push({ entity: 'shanghai', id: item.id, status: 'confirmed' });
        if (!decisions.length) return;
        if (!window.confirm(`确认本批 ${decisions.length} 条候选标签？确认后会立即用于模块二、模块三的 K12 筛选和练习。`)) return;
        await api(`/api/labeling/batches/${encodeURIComponent(state.activeBatch)}/review`, {
            method: 'PATCH', body: JSON.stringify({ decisions }),
        });
        await loadBatch(state.activeBatch);
    }

    async function rollbackBatch() {
        if (!state.activeBatch || !window.confirm('将本批所有候选和确认结果标为已回滚？审核记录会保留。')) return;
        try {
            await api(`/api/labeling/batches/${encodeURIComponent(state.activeBatch)}/rollback`, { method: 'POST', body: '{}' });
            await loadBatches(state.activeBatch);
            await loadBatch(state.activeBatch);
        } catch (error) {
            setMessage(error.message, 'error');
        }
    }

    async function importCatalog() {
        byId('import-catalog').disabled = true;
        try {
            await api('/api/labeling/catalog/import', { method: 'POST', body: '{}' });
            await loadCatalog();
            await loadBatches();
            setMessage('K12 图谱与上海教材目录已导入。', 'success');
        } catch (error) {
            setMessage(error.message, 'error');
        } finally {
            byId('import-catalog').disabled = false;
        }
    }

    function bindEvents() {
        byId('search-button').addEventListener('click', () => { state.page = 1; loadQuestions().catch((error) => setMessage(error.message, 'error')); });
        byId('question-search').addEventListener('keydown', (event) => {
            if (event.key === 'Enter') { state.page = 1; loadQuestions().catch((error) => setMessage(error.message, 'error')); }
        });
        byId('prev-page').addEventListener('click', () => { state.page -= 1; loadQuestions().catch((error) => setMessage(error.message, 'error')); });
        byId('next-page').addEventListener('click', () => { state.page += 1; loadQuestions().catch((error) => setMessage(error.message, 'error')); });
        byId('select-page').addEventListener('click', () => {
            for (const item of state.items) state.selected.add(Number(item.id));
            updateSelection(); loadQuestions().catch((error) => setMessage(error.message, 'error'));
        });
        byId('start-batch').addEventListener('click', () => startAnnotation());
        byId('import-catalog').addEventListener('click', () => importCatalog());
        byId('refresh-batches').addEventListener('click', () => loadBatches().catch((error) => setMessage(error.message, 'error')));
        byId('load-batch').addEventListener('click', () => loadBatch().catch((error) => setMessage(error.message, 'error')));
        byId('batch-select').addEventListener('change', () => { state.activeBatch = byId('batch-select').value; });
        byId('rollback-batch').addEventListener('click', () => rollbackBatch());
        byId('confirm-visible').addEventListener('click', () => confirmVisible().catch((error) => setMessage(error.message, 'error')));
        byId('cancel-task').addEventListener('click', async () => {
            if (!state.taskId) return;
            try {
                await api(`/api/labeling/tasks/${encodeURIComponent(state.taskId)}/cancel`, { method: 'POST', body: '{}' });
                setMessage('已请求在当前题目处理完成后取消。');
            } catch (error) {
                setMessage(error.message, 'error');
            }
        });
    }

    async function init() {
        bindEvents();
        updateSelection();
        try {
            await Promise.all([loadCatalog(), loadQuestions(), loadBatches()]);
        } catch (error) {
            setMessage(error.message, 'error');
        }
    }

    document.addEventListener('DOMContentLoaded', init);
})();
