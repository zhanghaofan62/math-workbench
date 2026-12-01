(() => {
    'use strict';

    const state = {
        page: 1,
        pageSize: 12,
        total: 0,
        items: [],
        currentId: null,
        selectedLabels: new Map(),
        selectedPlacement: '',
        difficulty: '',
        role: 'primary_concept',
        searchTimer: null,
        issueType: new URLSearchParams(location.search).get('issue_type') || 'all',
        counts: {},
        issueTypes: {},
        catalogNodes: new Map(),
        catalogByType: new Map(),
    };
    const $ = (id) => document.getElementById(id);
    const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[char]);
    const token = () => window.__localToken || localStorage.getItem('local_token') || '';
    const typeNames = {
        single_choice: '单选题', multi_choice: '多选题', fill_in_blank: '填空题',
        detailed_answer: '解答题', true_false: '判断题',
    };
    const difficultyNames = {
        level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难',
    };
    const roleNames = {
        primary_concept: '主知识点', supporting_concept: '辅助知识点', skill: '解题技能',
    };
    const legacyDifficultyNames = {
        basic: '基础', medium: '中等', advanced: '压轴', easy: '容易', hard: '困难',
        challenge: '挑战', qiangji: '强基',
    };
    const actionText = (event) => {
        if (event.action === 'difficulty_low_confidence') return '难度判断需要复核';
        if (event.action === 'curriculum_needs_supplement') return '教材目录位置需要补充';
        if (event.action === 'curriculum_out_of_scope') return '暂未匹配到教材目录';
        const reason = String(event.payload?.reason || '');
        if (/json|valueerror|typeerror|格式|empty|expecting/i.test(reason)) return '模型回复格式异常，标签需要人工判断';
        if (/evidence|依据|证据/i.test(reason)) return '标签依据需要人工确认';
        return '标签置信度较低，需要人工确认';
    };

    async function api(path, options = {}) {
        const headers = new Headers(options.headers || {});
        if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
        if (!['GET', 'HEAD'].includes(String(options.method || 'GET').toUpperCase()) && token()) {
            headers.set('X-Local-Token', token());
        }
        const response = await fetch(path, { ...options, headers, credentials: 'same-origin' });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || `请求失败（${response.status}）`);
        return data;
    }

    function currentItem() {
        return state.items.find((item) => item.id === state.currentId) || state.items[0] || null;
    }

    function renderQueue() {
        const aiCount = Number(state.counts.ai_generated || 0);
        $('remaining-count').textContent = `待人工处理 ${Number(state.counts.all || 0)} 道 · AI 出题 ${aiCount} 道`;
        $('queue-summary').textContent = state.total
            ? `${state.issueTypes[state.issueType] || '全部待审核'} · 共 ${state.total} 道`
            : '当前分类没有待处理题目';
        $('issue-filter').innerHTML = Object.entries(state.issueTypes).map(([key, label]) =>
            `<option value="${esc(key)}">${esc(label)}（${Number(state.counts[key] || 0)}）</option>`).join('');
        $('issue-filter').value = state.issueType;
        $('page-label').textContent = state.total
            ? `第 ${state.page} / ${Math.max(1, Math.ceil(state.total / state.pageSize))} 页`
            : '';
        $('previous-page').disabled = state.page <= 1;
        $('next-page').disabled = state.page >= Math.ceil(state.total / state.pageSize);
        $('queue-list').innerHTML = state.items.map((item) => {
            const preview = String(item.content || '点击查看完整题目')
                .replace(/\\begin\{choices\}|\\end\{choices\}|\\item\b/g, ' ')
                .replace(/\\fillin(?:\{\})?/g, '空格')
                .replace(/\\(?:frac|dfrac|tfrac)\{([^{}]*)\}\{([^{}]*)\}/g, '$1 ÷ $2')
                .replace(/\\(?:left|right|quad|qquad|cdot|times|sqrt)\b/g, ' ')
                .replace(/\\(?:text|mathrm|mathbf)\{/g, '').replace(/[$\\{}]/g, ' ')
                .replace(/\s+/g, ' ').trim().slice(0, 72);
            return `<button class="queue-item ${item.id === state.currentId ? 'active' : ''}" data-question-id="${item.id}">
                <strong>第 ${esc(item.seq_num || item.id)} 题 · ${esc(typeNames[item.question_type] || '数学题')}</strong>
                <span>${esc(item.review_category_label || state.issueTypes[item.review_category] || '标签需要确认')}</span><span>${esc(item.review_reason || '需要人工查看标签')}
                </span><span>${esc(preview || '题干为空')}</span>
            </button>`;
        }).join('');
        $('queue-list').querySelectorAll('[data-question-id]').forEach((button) => {
            button.addEventListener('click', () => selectQuestion(Number(button.dataset.questionId)));
        });
    }

    async function loadQueue(preserveId = null) {
        const data = await api(`/api/labeling/review-queue?page=${state.page}&page_size=${state.pageSize}&issue_type=${encodeURIComponent(state.issueType)}`);
        state.total = Number(data.total || 0);
        state.items = data.items || [];
        state.counts = data.counts || {};
        state.issueTypes = data.issue_types || {};
        const keep = preserveId ?? state.currentId;
        state.currentId = state.items.some((item) => item.id === keep) ? keep : (state.items[0]?.id ?? null);
        renderQueue();
        if (state.currentId) await renderWorkspace(currentItem());
        else $('workspace').innerHTML = '<div class="panel empty"><strong>待审核题目已处理完毕</strong><br>当前队列中没有剩余题目。</div>';
    }

    function selectQuestion(id) {
        state.currentId = id;
        renderQueue();
        renderWorkspace(currentItem());
    }

    function renderMarkdown(raw) {
        let text = String(raw || '');
        const mathChunks = text.split(/(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]*\$)/g);
        text = mathChunks.map((chunk, index) => index % 2
            ? chunk
            : chunk.replace(/\\fillin(?:\{\})?/g, '________')).join('');
        const choices = [];
        text = text.replace(/\\begin\{choices\}([\s\S]*?)\\end\{choices\}/g, (_match, body) => {
            const parts = body.split(/\\item\b/).map((part) => part.trim()).filter(Boolean);
            const index = choices.length;
            choices.push(parts);
            return `\n\nMATHBANK_CHOICES_${index}\n\n`;
        });
        const html = window.marked?.parse ? window.marked.parse(text, { breaks: true }) : `<p>${esc(text).replace(/\n/g, '<br>')}</p>`;
        let safe = window.DOMPurify ? window.DOMPurify.sanitize(html) : String(html).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
        safe = safe.replace(/<p>MATHBANK_CHOICES_(\d+)<\/p>/g, (_match, rawIndex) => {
            const parts = choices[Number(rawIndex)] || [];
            return `<div class="choice-list">${parts.map((part, index) => `<div class="choice-item"><span class="choice-letter">${String.fromCharCode(65 + index)}.</span><span>${renderMarkdown(part)}</span></div>`).join('')}</div>`;
        });
        return safe;
    }

    function renderMath(root) {
        if (typeof window.renderWorkbenchMath !== 'function') return;
        try {
            window.renderWorkbenchMath(root, {
                delimiters: [
                    { left: '$$', right: '$$', display: true }, { left: '$', right: '$', display: false },
                    { left: '\\(', right: '\\)', display: false }, { left: '\\[', right: '\\]', display: true },
                ],
                macros: { '\\fillin': '\\underline{\\hspace{1.5cm}}' },
                throwOnError: false,
                ignoredTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code', 'option'],
            });
        } catch (_) { /* Keep the readable source visible if an isolated formula is malformed. */ }
    }

    function pendingLabels(item) {
        const result = new Map();
        for (const label of item.k12_labels || []) {
            if (!label.node || label.status === 'rejected') continue;
            const key = `${label.node_id}:${label.label_role}`;
            const existing = result.get(key);
            if (!existing || label.status === 'confirmed') {
                result.set(key, {
                    node_id: label.node_id, role: label.label_role, name: label.node.name,
                    status: label.status,
                    shanghai_mapping: label.node.shanghai_mapping || null,
                });
            }
        }
        return [...result.values()];
    }

    function selectedTagsHtml() {
        if (!state.selectedLabels.size) return '<span class="muted">尚未选择知识标签</span>';
        return [...state.selectedLabels.entries()].map(([key, label]) => `<div class="tag"><span><b>${esc(roleNames[label.role] || label.role)}</b> · ${esc(label.name)}${label.role === 'primary_concept' && label.shanghai_mapping ? `<small>上海教材位置：${esc(label.shanghai_mapping.grade)} · ${esc(label.shanghai_mapping.chapter_title)}</small>` : ''}</span><button type="button" title="移除此标签" aria-label="移除此标签" data-remove-label="${esc(key)}">×</button></div>`).join('');
    }

    function selectedPrimaryMapping() {
        return [...state.selectedLabels.values()].find((label) => label.role === 'primary_concept')?.shanghai_mapping || null;
    }

    function updatePlacementPanel() {
        const mapping = selectedPrimaryMapping();
        const controls = $('curriculum-controls');
        if (!controls) return;
        if (mapping) {
            controls.hidden = true;
            state.selectedPlacement = '';
            $('placement-summary').textContent = `已按主知识点自动匹配：${mapping.grade} · ${mapping.chapter_title}`;
            return;
        }
        controls.hidden = false;
        const item = currentItem();
        const placement = (item?.shanghai_placements || []).find((entry) => entry.curriculum_node && entry.status !== 'rejected');
        $('placement-summary').textContent = state.selectedPlacement && placement
            ? `当前选择：${placement.curriculum_node.grade || ''} · ${placement.curriculum_node.title || ''}`
            : '可以留空；没有明确映射的题目仍可手动选择教材位置。';
    }

    async function renderWorkspace(item) {
        if (!item) return;
        state.role = 'primary_concept';
        state.selectedLabels = new Map(pendingLabels(item).map((label) => [`${label.node_id}:${label.role}`, label]));
        const activePlacements = (item.shanghai_placements || []).filter((entry) => entry.curriculum_node && entry.status !== 'rejected');
        const placement = activePlacements.find((entry) => entry.curriculum_node.node_type === 'section') || activePlacements[0];
        state.selectedPlacement = selectedPrimaryMapping() ? '' : (placement?.curriculum_node_id || '');
        state.difficulty = item.difficulty_candidate_level || (difficultyNames[item.difficulty] ? item.difficulty : '');
        const reasons = [...new Set((item.review_events || []).map(actionText))];
        const bodyHtml = renderMarkdown(item.content || '题干内容为空');
        const answerHtml = item.answer_markdown ? renderMarkdown(item.answer_markdown) : '<p class="muted">暂无答案或解析</p>';
        const usedPaths = String(item.content || '').match(/(?:\/static\/uploads\/|!\[[^\]]*\]\()([^\s)]+)/g) || [];
        const figures = (item.image_paths || []).filter((path) => !usedPaths.some((match) => match.includes(path))).map((path) =>
            `<img src="${esc(path.startsWith('/') ? path : `/static/uploads/${path}`)}" alt="题目配图">`).join('');
        if (item.ai_generated) {
            $('workspace').innerHTML = `<article class="panel"><div class="question-panel"><div class="question-title"><h2>第 ${esc(item.seq_num || item.id)} 题 · AI 出题工作台生成</h2><span class="meta">${esc(item.source || '')}</span></div><div class="reason-box"><strong>已跳过 DeepSeek 标注</strong>${esc(item.review_reason || '这类题目不会消耗标注算力。你可以在这里检查题目，并按需删除。')}</div><div id="question-body" class="question-body">${bodyHtml}${figures ? `<div class="figure-row">${figures}</div>` : ''}</div></div><details class="answer"><summary>查看答案与解析</summary><div id="answer-body" class="answer-content">${answerHtml}</div></details><div class="actions" style="padding:14px 20px;margin:0"><div class="actions-left"><button id="delete-question" class="danger">删除这道题</button></div><div class="actions-right"><button id="next-question" class="secondary">下一道</button></div></div></article>`;
            renderMath($('question-body'));
            renderMath($('answer-body'));
            $('delete-question').addEventListener('click', () => deleteQuestion(item));
            $('next-question').addEventListener('click', moveNext);
            return;
        }
        $('workspace').innerHTML = `
            <article class="panel">
                <div class="question-panel">
                    <div class="question-title"><h2>第 ${esc(item.seq_num || item.id)} 题 · ${esc(typeNames[item.question_type] || '数学题')}</h2><span class="meta">${esc(item.source || '未记录来源')}</span></div>
                    <div id="question-body" class="question-body">${bodyHtml}${figures ? `<div class="figure-row">${figures}</div>` : ''}</div>
                </div>
                <details class="answer"><summary>查看答案与解析</summary><div id="answer-body" class="answer-content">${answerHtml}</div></details>
            </article>
            <section class="panel review-panel">
                <div class="section-head"><h3>复核与修改</h3><span class="muted">${esc(item.review_category_label || reasons.join(' · ') || '请判断当前标签是否合适')}</span></div>
                <div class="reason-box"><strong>本题需要复核的原因</strong>${esc(item.review_reason || reasons.join('、') || '标签置信度不足，请结合题干和解析判断。')}</div>
                <div class="label-section">
                    <h4>知识标签</h4>
                    <div id="selected-tags" class="current-tags">${selectedTagsHtml()}</div>
                    <div class="role-picker" role="radiogroup" aria-label="选择标签类别">
                        <label><input type="radio" name="label-role" value="primary_concept" checked><span>主知识点</span></label>
                        <label><input type="radio" name="label-role" value="supporting_concept"><span>辅助知识点</span></label>
                        <label><input type="radio" name="label-role" value="skill"><span>解题技能</span></label>
                    </div>
                    <label class="field-label" for="browse-grade">按上海教材位置浏览已映射标签</label><select id="browse-grade" class="browse-select"><option value="">选择上海教材年级</option></select>
                    <div class="browse-grid">
                        <label class="field-label">主知识点<select id="browse-primary" class="browse-select"><option value="">选择主知识点</option></select></label>
                        <label class="field-label">辅助知识点<select id="browse-supporting" class="browse-select"><option value="">选择辅助知识点</option></select></label>
                        <label class="field-label">解题技能<select id="browse-skill" class="browse-select"><option value="">选择解题技能</option></select></label>
                    </div>
                    <div class="search-row"><input id="label-search" type="search" placeholder="输入知识点名称查找标签" aria-label="搜索知识标签"><button id="search-labels" class="secondary">查找标签</button></div>
                    <div id="label-results" class="search-results" aria-live="polite"><span class="muted">输入关键词后，候选标签会显示在这个宽列表中。</span></div>
                </div>
                <div class="label-section">
                    <h4>上海教材位置</h4>
                    <div id="curriculum-controls" class="select-row">
                        <label class="field-label">年级<select id="curriculum-grade"><option value="">选择年级</option>${[6,7,8,9].map((grade) => `<option value="${['','一','二','三','四','五','六','七','八','九'][grade]}年级">${['','一','二','三','四','五','六','七','八','九'][grade]}年级</option>`).join('')}</select></label>
                        <label class="field-label">册次<select id="curriculum-volume"><option value="上册">上册</option><option value="下册">下册</option></select></label>
                        <label class="field-label">章节<select id="curriculum-chapter"><option value="">先选择年级</option></select></label>
                        <label class="field-label">小节<select id="curriculum-section"><option value="">先选择章节</option></select></label>
                    </div>
                    <div id="placement-summary" class="hint">${placement ? `当前选择：${esc(placement.curriculum_node?.grade || '')} · ${esc(placement.curriculum_node?.title || '')}` : '可以留空；目录外题目无需硬套教材位置。'}</div>
                </div>
                <div class="label-section">
                    <h4>题目难度</h4>
                    <div class="difficulty-picker" role="radiogroup" aria-label="选择五档难度">${Object.entries(difficultyNames).map(([key, label]) => `<label><input type="radio" name="difficulty" value="${key}" ${state.difficulty === key ? 'checked' : ''}><span>${label}</span></label>`).join('')}</div>
                    <div class="hint">${item.difficulty && !difficultyNames[item.difficulty] ? `旧难度“${esc(legacyDifficultyNames[item.difficulty] || '未分类')}”不属于新五档，请选择合适的新难度。` : '可依据题目实际解题步骤调整难度。'}</div>
                </div>
                <div id="reason-wrap" class="reason-wrap" hidden><label class="field-label" for="review-note">不满意原因（选填）</label><textarea id="review-note" class="reason" placeholder="可简单说明哪里不合适，也可以留空。"></textarea></div>
                <div class="notice" id="review-notice" role="status"></div>
                <div class="actions">
                    <div class="actions-left"><button id="dissatisfied" class="quiet">不满意，暂不通过</button><button id="delete-question" class="danger">删除这道题</button></div>
                    <div class="actions-right"><button id="next-question" class="secondary">下一道</button><button id="approve-question" class="good">确认标签并完成</button></div>
                </div>
            </section>`;
        renderMath($('question-body'));
        renderMath($('answer-body'));
        bindWorkspaceEvents(item);
        updatePlacementPanel();
        if (!selectedPrimaryMapping()) await loadCurriculumGradeFromPlacement(placement);
        await loadBrowseGrades();
        await loadBrowseOptions();
    }

    function bindWorkspaceEvents(item) {
        $('workspace').querySelectorAll('input[name="label-role"]').forEach((input) => input.addEventListener('change', () => { state.role = input.value; }));
        $('workspace').querySelectorAll('input[name="difficulty"]').forEach((input) => input.addEventListener('change', () => { state.difficulty = input.value; }));
        $('selected-tags').querySelectorAll('[data-remove-label]').forEach((button) => button.addEventListener('click', () => {
            state.selectedLabels.delete(button.dataset.removeLabel);
            $('selected-tags').innerHTML = selectedTagsHtml();
            bindRemoveLabelEvents();
            updatePlacementPanel();
        }));
        $('search-labels').addEventListener('click', searchLabels);
        $('label-search').addEventListener('keydown', (event) => { if (event.key === 'Enter') searchLabels(); });
        $('label-search').addEventListener('input', (event) => {
            clearTimeout(state.searchTimer);
            if (event.target.value.trim().length >= 2) state.searchTimer = setTimeout(searchLabels, 300);
        });
        $('label-results').addEventListener('click', (event) => {
            const button = event.target.closest('[data-node-id]');
            if (!button) return;
            const role = state.role;
            const selected = [...state.selectedLabels.values()];
            if (role === 'primary_concept') {
                for (const [key, label] of state.selectedLabels) if (label.role === role) state.selectedLabels.delete(key);
            } else if (selected.filter((label) => label.role === role).length >= (role === 'supporting_concept' ? 3 : 3)) {
                $('review-notice').textContent = `${roleNames[role]}最多选择 3 个。`;
                return;
            }
            const data = JSON.parse(button.dataset.node);
            const key = `${data.id}:${role}`;
            state.selectedLabels.set(key, { node_id: data.id, role, name: data.name, grade: data.grade || '' });
            state.selectedLabels.get(key).shanghai_mapping = data.shanghai_mapping || null;
            $('selected-tags').innerHTML = selectedTagsHtml();
            bindRemoveLabelEvents();
            updatePlacementPanel();
        });
        $('browse-grade').addEventListener('change', loadBrowseOptions);
        ['browse-primary', 'browse-supporting', 'browse-skill'].forEach((id) => $(id).addEventListener('change', () => {
            const select = $(id);
            const node = state.catalogNodes.get(select.value);
            if (!node) return;
            const role = id === 'browse-skill' ? 'skill' : id === 'browse-primary' ? 'primary_concept' : 'supporting_concept';
            addSelectedNode(node, role);
            select.value = '';
        }));
        $('curriculum-grade').addEventListener('change', loadChapters);
        $('curriculum-volume').addEventListener('change', loadChapters);
        $('curriculum-chapter').addEventListener('change', loadSections);
        $('curriculum-section').addEventListener('change', () => {
            state.selectedPlacement = $('curriculum-section').value;
            const selected = $('curriculum-section').selectedOptions[0];
            const chapter = $('curriculum-chapter').selectedOptions[0];
            $('placement-summary').textContent = state.selectedPlacement
                ? `当前选择：${$('curriculum-grade').value}${$('curriculum-volume').value} · ${chapter.textContent} · ${selected.textContent}`
                : '可以留空；目录外题目无需硬套教材位置。';
        });
        $('dissatisfied').addEventListener('click', () => {
            $('reason-wrap').hidden = false;
            $('review-note').focus();
            $('approve-question').textContent = '记录说明，暂不通过';
            $('approve-question').classList.remove('good');
            $('approve-question').classList.add('quiet');
            $('approve-question').onclick = () => saveReview(false);
            $('review-notice').textContent = '这道题会留在待审核队列中。';
        });
        $('approve-question').addEventListener('click', () => saveReview(true));
        $('next-question').addEventListener('click', moveNext);
        $('delete-question').addEventListener('click', () => deleteQuestion(item));
    }

    function addSelectedNode(node, role) {
        const selected = [...state.selectedLabels.values()];
        if (role === 'primary_concept') {
            for (const [key, label] of state.selectedLabels) if (label.role === role) state.selectedLabels.delete(key);
        } else if (selected.filter((label) => label.role === role).length >= (role === 'supporting_concept' ? 3 : 3)) {
            $('review-notice').textContent = `${roleNames[role]}最多选择 3 个。`;
            return;
        }
        state.selectedLabels.set(`${node.id}:${role}`, {
            node_id: node.id, role, name: node.name, grade: node.grade || '',
            shanghai_mapping: node.shanghai_mapping || null,
        });
        $('selected-tags').innerHTML = selectedTagsHtml();
        bindRemoveLabelEvents();
        updatePlacementPanel();
    }

    async function loadCatalogNodes(nodeType) {
        if (state.catalogByType.has(nodeType)) return state.catalogByType.get(nodeType);
        const items = [];
        let offset = 0;
        while (true) {
            const query = new URLSearchParams({ node_type: nodeType, limit: '500', offset: String(offset) });
            const data = await api(`/api/labeling/k12-nodes?${query}`);
            const page = data.items || [];
            items.push(...page);
            offset += page.length;
            if (!data.has_more || !page.length) break;
        }
        state.catalogByType.set(nodeType, items);
        for (const node of items) state.catalogNodes.set(node.id, node);
        return items;
    }

    async function loadBrowseGrades() {
        const gradeSelect = $('browse-grade');
        if (!gradeSelect) return;
        try {
            const [concepts, skills] = await Promise.all([
                loadCatalogNodes('Concept'),
                loadCatalogNodes('Skill'),
            ]);
            const grades = [...new Set([...concepts, ...skills].map((node) => node.shanghai_mapping?.grade).filter(Boolean))].sort();
            gradeSelect.innerHTML = '<option value="">选择上海教材年级</option>' + grades.map((grade) => `<option value="${esc(grade)}">${esc(grade)}</option>`).join('');
        } catch (error) {
            $('review-notice').textContent = `读取知识目录失败：${error.message}`;
        }
    }

    async function loadBrowseOptions() {
        const grade = $('browse-grade').value;
        let concepts;
        let skills;
        try {
            [concepts, skills] = await Promise.all([
                loadCatalogNodes('Concept'),
                loadCatalogNodes('Skill'),
            ]);
        } catch (error) {
            $('review-notice').textContent = `读取标签目录失败：${error.message}`;
            return;
        }
        const specs = [
            ['browse-primary', '选择主知识点', concepts],
            ['browse-supporting', '选择辅助知识点', concepts],
            ['browse-skill', '选择解题技能', skills],
        ];
        for (const [id, placeholder, nodes] of specs) {
            const select = $(id);
            const visibleNodes = grade ? nodes.filter((node) => node.shanghai_mapping?.grade === grade) : nodes;
            select.innerHTML = `<option value="">${placeholder}</option>` + visibleNodes.map((node) =>
                `<option value="${esc(node.id)}">${esc(node.name)}${node.shanghai_mapping ? ` · ${node.shanghai_mapping.chapter_title}` : ' · 尚未映射上海章节'}</option>`).join('');
        }
    }

    function bindRemoveLabelEvents() {
        $('selected-tags').querySelectorAll('[data-remove-label]').forEach((button) => button.addEventListener('click', () => {
            state.selectedLabels.delete(button.dataset.removeLabel);
            $('selected-tags').innerHTML = selectedTagsHtml();
            bindRemoveLabelEvents();
        }));
    }

    async function searchLabels() {
        const query = $('label-search').value.trim();
        if (query.length < 1) return;
        $('label-results').innerHTML = '<span class="muted">正在查找标签…</span>';
        try {
            const nodeType = state.role === 'skill' ? 'Skill' : 'Concept';
            const data = await api(`/api/labeling/k12-nodes?q=${encodeURIComponent(query)}&node_type=${nodeType}&limit=80`);
            $('label-results').innerHTML = data.items.length ? data.items.map((node) => {
                const location = node.shanghai_mapping
                    ? `上海教材 · ${node.shanghai_mapping.grade} · ${node.shanghai_mapping.chapter_title}`
                    : `尚未映射上海章节 · ${nodeType === 'Skill' ? '解题技能' : '知识概念'}`;
                return `<button type="button" class="candidate" data-node-id="${esc(node.id)}" data-node='${esc(JSON.stringify(node))}'>${esc(node.name)}<small>${esc(location)}</small></button>`;
            }).join('') : '<span class="muted">没有找到匹配的标签，可以换个关键词。</span>';
        } catch (error) {
            $('label-results').innerHTML = `<span class="error">${esc(error.message)}</span>`;
        }
    }

    function gradeForPlacement(placement) {
        const grade = String(placement?.curriculum_node?.grade || '');
        const match = grade.match(/([一二三四五六七八九]年级)(上册|下册)/);
        if (!match) return;
        $('curriculum-grade').value = match[1];
        $('curriculum-volume').value = match[2];
        return placement.curriculum_node;
    }

    async function loadCurriculumGradeFromPlacement(placement) {
        const node = gradeForPlacement(placement);
        if ($('curriculum-grade').value) {
            await loadChapters();
            if (node) {
                $('curriculum-chapter').value = node.parent_id || '';
                await loadSections();
                $('curriculum-section').value = state.selectedPlacement || placement.curriculum_node_id;
                state.selectedPlacement = placement.curriculum_node_id;
                $('placement-summary').textContent = `当前选择：${esc(node.grade)} · ${esc($('curriculum-chapter').selectedOptions[0]?.textContent || '')} · ${esc(node.title)}`;
            }
        }
    }

    function curriculumGrade() {
        return $('curriculum-grade').value ? `${$('curriculum-grade').value}${$('curriculum-volume').value}` : '';
    }

    async function loadChapters() {
        const grade = curriculumGrade();
        const chapterSelect = $('curriculum-chapter');
        const sectionSelect = $('curriculum-section');
        const keepPlacement = state.selectedPlacement;
        state.selectedPlacement = '';
        sectionSelect.innerHTML = '<option value="">先选择章节</option>';
        if (!grade) { chapterSelect.innerHTML = '<option value="">先选择年级</option>'; return; }
        chapterSelect.innerHTML = '<option value="">正在读取章节…</option>';
        try {
            const data = await api(`/api/labeling/shanghai-nodes?grade=${encodeURIComponent(grade)}&node_type=chapter`);
            chapterSelect.innerHTML = '<option value="">不选择教材位置</option>' + data.items.map((node) => `<option value="${esc(node.id)}">${esc(node.title)}</option>`).join('');
            if (keepPlacement) {
                const current = state.items.flatMap((row) => row.shanghai_placements || []).find((row) => row.curriculum_node_id === keepPlacement);
                if (current?.curriculum_node?.parent_id) chapterSelect.value = current.curriculum_node.parent_id;
            }
            $('placement-summary').textContent = '选择章节后再选择小节；目录外题目可以留空。';
        } catch (error) {
            chapterSelect.innerHTML = '<option value="">目录读取失败</option>';
            $('review-notice').textContent = error.message;
        }
    }

    async function loadSections() {
        const parent = $('curriculum-chapter').value;
        const sectionSelect = $('curriculum-section');
        state.selectedPlacement = '';
        if (!parent) { sectionSelect.innerHTML = '<option value="">先选择章节</option>'; return; }
        sectionSelect.innerHTML = '<option value="">正在读取小节…</option>';
        try {
            const data = await api(`/api/labeling/shanghai-nodes?grade=${encodeURIComponent(curriculumGrade())}&parent_id=${encodeURIComponent(parent)}&node_type=section`);
            sectionSelect.innerHTML = '<option value="">不选择小节</option>' + data.items.map((node) => `<option value="${esc(node.id)}">${esc(node.title)}</option>`).join('');
        } catch (error) {
            sectionSelect.innerHTML = '<option value="">目录读取失败</option>';
            $('review-notice').textContent = error.message;
        }
    }

    async function saveReview(satisfied) {
        const item = currentItem();
        if (!item) return;
        const difficulty = document.querySelector('input[name="difficulty"]:checked')?.value || '';
        if (satisfied && !difficulty) {
            $('review-notice').textContent = '请先选择一道题的五档难度。';
            return;
        }
        $('approve-question').disabled = true;
        $('review-notice').textContent = satisfied ? '正在保存审核结果…' : '正在记录复核说明…';
        const payload = satisfied ? {
            satisfied: true,
            k12_labels: [...state.selectedLabels.values()].map(({ node_id, role }) => ({ node_id, role })),
            shanghai_placements: selectedPrimaryMapping() ? [] : (state.selectedPlacement ? [state.selectedPlacement] : []),
            difficulty,
        } : { satisfied: false, note: $('review-note').value.trim() };
        try {
            await api(`/api/labeling/review-queue/${item.id}`, { method: 'PATCH', body: JSON.stringify(payload) });
            if (satisfied) {
                const nextTotal = Math.max(0, state.total - 1);
                if (!nextTotal && state.page > 1) state.page -= 1;
                await loadQueue(null);
            } else {
                $('review-notice').textContent = '已记录。题目仍留在待审核队列中，没有被标记为通过。';
                $('review-note').value = '';
            }
        } catch (error) {
            $('review-notice').textContent = error.message;
            $('review-notice').className = 'notice error';
        } finally {
            const button = $('approve-question');
            if (button) button.disabled = false;
        }
    }

    async function deleteQuestion(item) {
        const confirmed = window.confirm(`确定删除第 ${item.seq_num || item.id} 题吗？删除后不能从审核台恢复。`);
        if (!confirmed) return;
        $('delete-question').disabled = true;
        try {
            await api(`/api/labeling/review-queue/${item.id}/delete`, {
                method: 'POST', body: JSON.stringify({ confirm: true }),
            });
            if (state.total <= 1 && state.page > 1) state.page -= 1;
            await loadQueue(null);
        } catch (error) {
            $('review-notice').textContent = error.message;
            $('delete-question').disabled = false;
        }
    }

    function moveNext() {
        const index = state.items.findIndex((item) => item.id === state.currentId);
        const next = state.items[index + 1];
        if (next) selectQuestion(next.id);
        else if (state.page < Math.ceil(state.total / state.pageSize)) {
            state.page += 1;
            loadQueue();
        } else $('review-notice').textContent = '已经到当前队列最后一道题。';
    }

    $('issue-filter').addEventListener('change', async () => {
        state.issueType = $('issue-filter').value;
        state.page = 1;
        state.currentId = null;
        await loadQueue(null);
    });
    $('previous-page').addEventListener('click', async () => { if (state.page > 1) { state.page -= 1; await loadQueue(); } });
    $('next-page').addEventListener('click', async () => { if (state.page < Math.ceil(state.total / state.pageSize)) { state.page += 1; await loadQueue(); } });
    loadQueue().catch((error) => {
        $('queue-summary').textContent = '读取审核队列失败';
        $('workspace').innerHTML = `<div class="panel empty error">${esc(error.message)}</div>`;
    });
})();
