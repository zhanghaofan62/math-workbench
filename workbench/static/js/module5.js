/* Module 5: local AI question-generation workbench. */
(function () {
    'use strict';

    const state = { session: null, outline: null, sessionsLoaded: false, publishBatchId: '', viewingVersion: null, generationInProgress: false };
    const difficultyLevels = [
        ['level_1', '容易', 'module5Level1'],
        ['level_2', '较易', 'module5Level2'],
        ['level_3', '中等', 'module5Level3'],
        ['level_4', '较难', 'module5Level4'],
        ['level_5', '困难', 'module5Level5'],
    ];
    const legacyDifficultyLabels = {
        basic: '旧标签：基础（待重评）',
        medium: '旧标签：中等（待重评）',
        advanced: '旧标签：压轴（待重评）',
    };
    const difficultyLabels = Object.fromEntries([
        ...difficultyLevels.map(([value, label]) => [value, label]),
        ...Object.entries(legacyDifficultyLabels),
    ]);
    const $ = (id) => document.getElementById(id);
    const tokenHeaders = () => ({ 'X-Local-Token': localStorage.getItem('local_token') || window.__localToken || '' });
    const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));

    function renderDifficultyOptions(current) {
        const legacyLabel = legacyDifficultyLabels[current];
        const legacyOption = legacyLabel
            ? `<option value="${esc(current)}" selected>${esc(legacyLabel)}</option>`
            : '';
        return legacyOption + difficultyLevels.map(([value, label]) =>
            `<option value="${value}" ${current === value ? 'selected' : ''}>${esc(label)}</option>`
        ).join('');
    }

    async function request(url, options) {
        const response = await fetch(url, Object.assign({ headers: tokenHeaders() }, options || {}));
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(data.detail || data.message || '请求失败');
            error.status = response.status;
            error.data = data;
            throw error;
        }
        return data;
    }

    function notify(message, type) {
        if (typeof window.showToast === 'function') window.showToast(message, type || 'info');
        else window.alert(message);
    }

    function setGenerationBusy(busy) {
        state.generationInProgress = busy;
        ['module5Generate', 'module5GenerateBatches', 'module5SaveWorkspace', 'module5Publish', 'module5ApproveAll', 'module5ClearWorkspace', 'module5ChatSend'].forEach((id) => {
            const node = $(id);
            if (node) node.disabled = busy;
        });
        ['module5Count', 'module5Type', ...difficultyLevels.map((item) => item[2]), 'module5BatchCount', 'module5Thinking', 'module5Complexity', 'module5CustomPrompt'].forEach((id) => {
            const node = $(id);
            if (node) node.disabled = busy;
        });
        ['module5NewSession', 'module5NewSessionMobile'].forEach((id) => {
            const node = $(id);
            if (node) node.disabled = busy;
        });
        ['module5Sessions', 'module5SessionsMobile'].forEach((id) => {
            const node = $(id);
            if (node) node.inert = busy;
        });
        const questions = $('module5Questions');
        if (questions) {
            questions.inert = busy;
            if (busy) questions.setAttribute('aria-busy', 'true');
            else questions.removeAttribute('aria-busy');
        }
        const outline = $('module5Outline');
        if (outline) outline.inert = busy;
        const clearKnowledge = $('module5ClearKnowledge');
        if (clearKnowledge) clearKnowledge.disabled = busy;
        const chatInput = $('module5ChatInput');
        if (chatInput) chatInput.disabled = busy;
        const approveAll = $('module5ApproveAll');
        if (approveAll) {
            const hasPending = (state.session?.workspace || []).some((item) => !item.imported_question_id && item.review_status !== 'approved');
            approveAll.disabled = busy || !hasPending;
        }
    }

    function configFromInputs() {
        const count = Math.max(1, Math.min(50, Number($('module5Count')?.value || 0)));
        return {
            count,
            question_type: $('module5Type')?.value || 'single_choice',
            thinking_enabled: Boolean($('module5Thinking')?.checked),
            difficulty_counts: Object.fromEntries(difficultyLevels.map(([key, , id]) => [
                key, Math.max(0, Number($(id)?.value || 0)),
            ])),
            knowledge_point_ids: Array.from(document.querySelectorAll('[data-module5-point]:checked')).map((node) => node.value),
            complexity_constraint: String($('module5Complexity')?.value || '').trim(),
            custom_prompt: String($('module5CustomPrompt')?.value || '').trim(),
        };
    }

    function batchCountFromInput() {
        return Math.max(2, Math.min(10, Number($('module5BatchCount')?.value || 2) || 2));
    }

    function renderBatchSummary() {
        const summary = $('module5BatchSummary');
        if (!summary) return;
        const count = configFromInputs().count;
        const batches = batchCountFromInput();
        summary.textContent = `${count} 道 × ${batches} 批 = ${count * batches} 道`;
    }

    function renderDifficultySummary() {
        const config = configFromInputs();
        const total = Object.values(config.difficulty_counts).reduce((sum, value) => sum + value, 0);
        const node = $('module5DifficultySummary');
        if (!node) return;
        if (total !== config.count) {
            node.textContent = `当前配比 ${total}/${config.count} 道；生成前需配平，工作区仍可保存、删题和发布。`;
            node.className = 'mt-2 text-[10px] text-amber-600';
            return;
        }
        node.textContent = difficultyLevels.map(([key, label]) => `${label} ${config.difficulty_counts[key]}（${Math.round(config.difficulty_counts[key] / config.count * 100)}%）`).join(' · ');
        node.className = 'mt-2 text-[10px] text-slate-400';
    }

    function outlineQuestionCountLabel(node) {
        const counts = node?.difficulty_counts || {};
        return `${Number(node?.question_count) || 0}题 · 容易${Number(counts.level_1) || 0} 较易${Number(counts.level_2) || 0} 中等${Number(counts.level_3) || 0} 较难${Number(counts.level_4) || 0} 困难${Number(counts.level_5) || 0} · 待重评${Number(node?.unregraded_count) || 0} · 单选${Number(node?.single_choice_count) || 0}`;
    }

    function renderOutlineNode(node) {
        const children = Array.isArray(node.children) ? node.children : [];
        if (!children.length) {
            return `<label class="flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs text-slate-600 hover:bg-brand-50 dark:text-slate-300 dark:hover:bg-slate-800"><span class="flex min-w-0 items-center gap-2"><input type="checkbox" data-module5-point value="${esc(node.id)}" class="h-3.5 w-3.5 shrink-0 rounded border-slate-300 text-brand-600"> <span class="min-w-0">${esc(node.title)}</span></span><span class="shrink-0 text-[9px] font-normal text-slate-400" title="该知识点的总题数、各难度题数和单选题数">${esc(outlineQuestionCountLabel(node))}</span></label>`;
        }
        return `<details class="mb-1"><summary class="flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-800"><span class="min-w-0">${esc(node.title)}</span><span class="shrink-0 text-[9px] font-normal text-slate-400" title="该分支的总题数、各难度题数和单选题数">${esc(outlineQuestionCountLabel(node))}</span></summary><div class="ml-3 border-l border-slate-200 pl-2 dark:border-slate-700">${children.map(renderOutlineNode).join('')}</div></details>`;
    }

    function renderOutline() {
        const host = $('module5Outline');
        if (!host || !state.outline) return;
        host.innerHTML = (state.outline.systems || []).map(renderOutlineNode).join('') || '<p class="p-3 text-xs text-slate-400">暂无大纲</p>';
        const selected = new Set((state.session?.config?.knowledge_point_ids || []).map(String));
        host.querySelectorAll('[data-module5-point]').forEach((input) => {
            input.checked = selected.has(input.value);
            input.addEventListener('change', updateKnowledgeHint);
        });
        updateKnowledgeHint();
    }

    function updateKnowledgeHint() {
        const selectedIds = Array.from(document.querySelectorAll('[data-module5-point]:checked')).map((node) => String(node.value));
        const pointMap = new Map((state.outline?.nodes || []).map((item) => [String(item.id), item]));
        const labels = selectedIds.map((id) => String(pointMap.get(id)?.title || id));
        const paths = selectedIds.map((id) => String(pointMap.get(id)?.path_text || pointMap.get(id)?.title || id));
        const hint = $('module5KnowledgeHint');
        if (!hint) return;
        hint.textContent = labels.length
            ? `已选 ${labels.length} 个末级知识点：${labels.join('、')}`
            : '未选择';
        hint.title = paths.join('\n');
        hint.setAttribute('aria-label', labels.length ? `已选择：${paths.join('、')}` : '未选择知识点');
        const clearButton = $('module5ClearKnowledge');
        if (clearButton) clearButton.disabled = !labels.length;
    }

    function clearKnowledgeSelection() {
        document.querySelectorAll('[data-module5-point]:checked').forEach((input) => { input.checked = false; });
        updateKnowledgeHint();
    }

    function applyConfig(config) {
        $('module5Thinking').checked = Boolean(config?.thinking_enabled);
        if (!config || !Object.keys(config).length) return;
        $('module5Count').value = config.count || 5;
        $('module5Type').value = config.question_type || 'single_choice';
        difficultyLevels.forEach(([key, , id]) => { $(id).value = config.difficulty_counts?.[key] ?? 0; });
        $('module5Complexity').value = config.complexity_constraint || $('module5Complexity').value;
        $('module5CustomPrompt').value = config.custom_prompt || '';
        renderDifficultySummary();
    }

    function renderChat() {
        const host = $('module5Chat');
        if (!host) return;
        const messages = state.session?.messages || [];
        host.innerHTML = messages.length ? messages.map((item) => `<div class="rounded-xl ${item.role === 'user' ? 'ml-6 bg-brand-50 text-brand-900 dark:bg-brand-900/30 dark:text-brand-100' : 'mr-6 bg-white text-slate-700 dark:bg-slate-800 dark:text-slate-200'} px-3 py-2 leading-5"><div class="mb-1 text-[10px] font-semibold opacity-60">${item.role === 'user' ? '你' : 'DeepSeek'}</div><div class="whitespace-pre-wrap">${esc(item.content)}</div></div>`).join('') : '<p class="py-8 text-center text-xs text-slate-400">可以先描述你想出的题目风格。</p>';
        host.scrollTop = host.scrollHeight;
    }

    function questionOptions(selected) {
        const ids = state.session?.config?.knowledge_point_ids || [];
        const points = state.outline?.nodes || [];
        const map = new Map(points.map((item) => [item.id, item]));
        const values = ids.includes(selected) ? ids : [selected, ...ids].filter(Boolean);
        return values.map((id) => `<option value="${esc(id)}" ${String(id) === String(selected) ? 'selected' : ''}>${esc(map.get(id)?.path_text || id)}</option>`).join('');
    }

    function formulaErrors(value) {
        if (!window.katex || typeof window.katex.renderToString !== 'function') return [];
        const errors = [];
        const pattern = /(\$\$([\s\S]*?)\$\$|\$([^$\n]+)\$|\\\[([\s\S]*?)\\\]|\\\(([\s\S]*?)\\\))/g;
        let match;
        while ((match = pattern.exec(String(value || ''))) !== null) {
            const formula = match[2] ?? match[3] ?? match[4] ?? match[5] ?? '';
            try {
                window.katex.renderToString(formula, { displayMode: Boolean(match[2] || match[4]), throwOnError: true, macros: { '\\fillin': '\\underline{\\hspace{1.5cm}}' } });
            } catch (error) { errors.push(String(error.rawMessage || error.message || '公式无法渲染')); }
        }
        return errors;
    }

    function closeQuestionPreview() {
        const modal = $('module5PreviewModal');
        if (!modal) return;
        window.MathBankModal?.close(modal);
        modal.classList.add('opacity-0');
        const surface = modal.querySelector('[data-modal-surface]');
        surface?.classList.remove('scale-100');
        surface?.classList.add('scale-95');
        window.setTimeout(() => {
            modal.classList.add('hidden');
            modal.classList.remove('flex');
        }, 200);
    }

    function openQuestionPreview(clientKey) {
        if (!state.session) return;
        state.session.workspace = readWorkspaceFromDom();
        const questions = state.session.workspace || [];
        const index = questions.findIndex((item) => item.client_key === clientKey);
        const item = questions[index];
        const modal = $('module5PreviewModal');
        if (!item || !modal) return;

        const difficulty = difficultyLabels[item.difficulty] || item.difficulty;
        const type = { single_choice: '单选题', fill_in_blank: '填空题', detailed_answer: '解答题' }[item.question_type] || item.question_type;
        $('module5PreviewTitle').textContent = `第 ${index + 1} 题 · 排版预览`;
        $('module5PreviewMeta').textContent = `${type} · ${difficulty}`;
        $('module5PreviewNumber').textContent = `${index + 1}.`;

        const contentNode = $('module5PreviewContent');
        const answerNode = $('module5PreviewAnswer');
        if (typeof window.renderQuestionPreviewContent === 'function') {
            window.renderQuestionPreviewContent(contentNode, item.content, { includeImages: false });
            window.renderQuestionPreviewContent(answerNode, item.answer_markdown, { includeImages: false });
        } else {
            contentNode.textContent = item.content;
            answerNode.textContent = item.answer_markdown;
        }
        const errors = [...formulaErrors(item.content), ...formulaErrors(item.answer_markdown)];
        const formulaStatus = $('module5PreviewFormulaStatus');
        formulaStatus.textContent = errors.length ? `公式检查未通过：${errors[0]}` : 'KaTeX 公式检查通过';
        formulaStatus.className = errors.length ? 'text-[10px] text-rose-600' : 'text-[10px] text-emerald-700';

        const surface = modal.querySelector('[data-modal-surface]');
        modal.classList.remove('hidden');
        modal.classList.add('flex');
        window.requestAnimationFrame(() => {
            modal.classList.remove('opacity-0');
            surface?.classList.remove('scale-95');
            surface?.classList.add('scale-100');
        });
        window.MathBankModal?.open(modal, {
            initialFocus: '#module5PreviewClose',
            onEscape: closeQuestionPreview,
        });
    }

    async function approveAllQuestions() {
        if (!state.session || state.viewingVersion || state.generationInProgress) return;
        state.session.workspace = readWorkspaceFromDom();
        const approvedCount = state.session.workspace.filter((item) => !item.imported_question_id && item.review_status !== 'approved').length;
        if (!approvedCount) {
            notify('没有待审核的题目', 'info');
            return;
        }
        state.session.workspace.forEach((item) => {
            if (!item.imported_question_id && item.review_status !== 'approved') item.review_status = 'pending';
        });
        try {
            await saveWorkspace(true);
            state.session.workspace.forEach((item) => {
                if (!item.imported_question_id && item.review_status !== 'approved') item.review_status = 'approved';
            });
            renderQuestions();
            notify(`已将 ${approvedCount} 道题标记为审核通过，请保存审核或导入`, 'success');
        } catch (error) {
            notify(error.message, 'error');
        }
    }

    function renderQuestions() {
        const host = $('module5Questions');
        const questions = state.session?.workspace || [];
        if (!host) return;
        const approveAllButton = $('module5ApproveAll');
        const pendingCount = questions.filter((item) => !item.imported_question_id && item.review_status !== 'approved').length;
        if (approveAllButton) {
            approveAllButton.classList.toggle('hidden', Boolean(state.viewingVersion) || pendingCount === 0);
            approveAllButton.disabled = state.generationInProgress || pendingCount === 0;
        }
        const clearWorkspaceButton = $('module5ClearWorkspace');
        if (clearWorkspaceButton) {
            clearWorkspaceButton.classList.toggle('hidden', Boolean(state.viewingVersion));
            clearWorkspaceButton.disabled = state.generationInProgress || Boolean(state.viewingVersion) || questions.length === 0;
        }
        if (state.viewingVersion) {
            const snapshot = state.viewingVersion.questions || [];
            $('module5WorkspaceHint').textContent = `历史版本 v${state.viewingVersion.version} · ${snapshot.length} 道题（只读）`;
            host.innerHTML = `<div class="flex items-center justify-between gap-2"><p class="text-xs font-semibold text-slate-600">发布于 ${esc(state.viewingVersion.created_at || '')}</p><button type="button" id="module5ReturnWorkspace" class="glass-btn rounded-lg px-2 py-1 text-[10px]">返回当前工作区</button></div>${snapshot.map((item, index) => `<article class="rounded-xl border border-slate-200 bg-white/80 p-3 dark:border-slate-700 dark:bg-slate-800/70"><div class="mb-2 flex flex-wrap gap-2 text-[10px] text-slate-400"><span>第 ${index + 1} 题</span><span>${esc(difficultyLabels[item.difficulty] || item.difficulty)}</span><span>${esc(item.imported_question_id ? `题库 #${item.imported_question_id}` : '')}</span></div><div data-module5-version-content="${index}" class="student-question-preview text-sm leading-7 text-slate-800 dark:text-slate-100"></div><details class="mt-2"><summary class="cursor-pointer text-[10px] text-slate-500">查看答案与解析</summary><div data-module5-version-answer="${index}" class="student-question-preview mt-2 border-t border-slate-200 pt-2 text-xs leading-6 text-slate-600 dark:border-slate-700 dark:text-slate-300"></div></details></article>`).join('')}`;
            snapshot.forEach((item, index) => {
                const contentNode = host.querySelector(`[data-module5-version-content="${index}"]`);
                const answerNode = host.querySelector(`[data-module5-version-answer="${index}"]`);
                const versionCard = host.querySelectorAll('article')[index];
                const versionDifficulty = versionCard?.querySelector('div > span:nth-child(2)');
                if (versionDifficulty) versionDifficulty.textContent = difficultyLabels[item.difficulty] || item.difficulty;
                if (contentNode && typeof window.renderQuestionPreviewContent === 'function') window.renderQuestionPreviewContent(contentNode, item.content, { includeImages: false });
                if (answerNode && typeof window.renderQuestionPreviewContent === 'function') window.renderQuestionPreviewContent(answerNode, item.answer_markdown, { includeImages: false });
            });
            $('module5ReturnWorkspace')?.addEventListener('click', () => { state.viewingVersion = null; renderQuestions(); });
            return;
        }
        $('module5WorkspaceHint').textContent = questions.length ? `${questions.length} 道题，全部通过后才能发布` : '尚未生成';
        host.innerHTML = questions.length ? questions.map((item, index) => { const locked = Boolean(item.imported_question_id); return `<article class="rounded-2xl border ${item.review_status === 'approved' ? 'border-emerald-200 bg-emerald-50/30' : 'border-slate-200 bg-white/80'} p-3 dark:border-slate-700 dark:bg-slate-800/70" data-module5-card="${esc(item.client_key)}">
            <div class="mb-2 flex flex-wrap items-center justify-between gap-2"><div class="flex flex-wrap items-center gap-2"><span class="text-xs font-bold text-slate-700 dark:text-slate-100">第 ${index + 1} 题</span><label class="relative inline-flex items-center"><span class="sr-only">第 ${index + 1} 题难度</span><select data-module5-difficulty aria-label="第 ${index + 1} 题难度" ${locked ? 'disabled' : ''} class="glass-select min-w-[5rem] appearance-none rounded-lg px-2 py-1 pr-6 text-[10px] font-semibold">${renderDifficultyOptions(item.difficulty)}</select><i class="fa-solid fa-chevron-down pointer-events-none absolute right-2 text-[8px] text-slate-400" aria-hidden="true"></i></label><span class="module5-review-badge rounded-lg px-2 py-1 text-[10px] ${item.review_status === 'approved' ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-700'}">${locked ? `已导入题库 #${item.imported_question_id}` : item.review_status === 'approved' ? '已通过' : '待审核'}</span></div><div class="flex flex-wrap gap-1.5"><button type="button" data-module5-approve="${esc(item.client_key)}" class="glass-btn rounded-lg px-2 py-1 text-[10px]" ${locked ? 'disabled' : ''}>${item.review_status === 'approved' ? '取消通过' : '审核通过'}</button><button type="button" data-module5-replace="${esc(item.client_key)}" class="glass-btn rounded-lg px-2 py-1 text-[10px]" ${locked ? 'disabled' : ''}><i class="fa-solid fa-arrows-rotate mr-1" aria-hidden="true"></i>重新生成替换</button><button type="button" data-module5-delete="${esc(item.client_key)}" class="rounded-lg px-2 py-1 text-[10px] text-rose-600 hover:bg-rose-50" title="从当前工作区删除这道题" aria-label="从当前工作区删除这道题"><i class="fa-solid fa-trash-can" aria-hidden="true"></i><span class="ml-1">删除</span></button></div></div>
            <section class="mb-3 rounded-lg border border-slate-200 bg-white px-3 py-3 dark:border-slate-700 dark:bg-slate-900/50">
                <div class="mb-2 flex flex-wrap items-center justify-between gap-2"><h3 class="text-[10px] font-bold text-slate-500">排版预览</h3><p data-module5-formula-warning role="status" class="text-[10px] text-emerald-700"></p></div>
                <div data-module5-preview-content class="student-question-preview text-sm leading-7 text-slate-800 dark:text-slate-100"></div>
                <div class="mt-3 border-t border-slate-200 pt-3 dark:border-slate-700"><h4 class="mb-1 text-[10px] font-semibold text-slate-500">答案与解析</h4><div data-module5-preview-answer class="student-question-preview text-xs leading-6 text-slate-700 dark:text-slate-200"></div></div>
            </section>
            <details class="mb-2 rounded-lg border border-slate-200/70 px-2 py-1.5 dark:border-slate-700"><summary class="cursor-pointer text-[10px] font-medium text-slate-600 dark:text-slate-300">查看 / 编辑题干原文</summary><label class="mt-2 block text-[10px] text-slate-500">题干<textarea data-module5-content rows="5" ${locked ? 'disabled' : ''} class="glass-input mt-1 w-full rounded-lg px-3 py-2 text-xs leading-5">${esc(item.content)}</textarea></label></details>
            <details class="mb-2 rounded-lg border border-slate-200/70 px-2 py-1.5 dark:border-slate-700"><summary class="cursor-pointer text-[10px] font-medium text-slate-600 dark:text-slate-300">查看 / 编辑答案与解析原文</summary><label class="mt-2 block text-[10px] text-slate-500">答案与解析<textarea data-module5-answer rows="5" ${locked ? 'disabled' : ''} class="glass-input mt-1 w-full rounded-lg px-3 py-2 text-xs leading-5">${esc(item.answer_markdown)}</textarea></label></details>
            <label class="block text-[10px] text-slate-500">知识点<select data-module5-point-select ${locked ? 'disabled' : ''} class="glass-select mt-1 w-full rounded-xl px-2 py-2 text-xs">${questionOptions(item.knowledge_point_id)}</select></label>
            ${locked ? '<p class="mt-2 text-[10px] text-slate-400">已写入模块 1。后续修改请在题库中进行。</p>' : ''}
        </article>`; }).join('') : '<p class="rounded-xl border border-dashed border-slate-200 p-6 text-center text-xs text-slate-400">配置完成后生成题目</p>';
        host.querySelectorAll('[data-module5-card]').forEach((card) => {
            const actions = card.querySelector('[data-module5-approve]')?.parentElement;
            if (!actions) return;
            const previewButton = document.createElement('button');
            previewButton.type = 'button';
            previewButton.className = 'glass-btn rounded-lg px-2 py-1 text-[10px]';
            previewButton.title = '查看题干、选项及答案的渲染效果';
            previewButton.innerHTML = '<i class="fa-solid fa-eye mr-1" aria-hidden="true"></i>排版预览';
            previewButton.addEventListener('click', () => openQuestionPreview(card.dataset.module5Card));
            actions.prepend(previewButton);
        });
        host.querySelectorAll('[data-module5-approve]').forEach((button) => button.addEventListener('click', async () => {
            if (state.generationInProgress || state.viewingVersion) return;
            state.session.workspace = readWorkspaceFromDom();
            const item = state.session.workspace.find((entry) => entry.client_key === button.dataset.module5Approve);
            if (!item || item.imported_question_id) return;
            if (item.review_status === 'approved') {
                item.review_status = 'pending';
                renderQuestions();
                return;
            }
            item.review_status = 'pending';
            try {
                await saveWorkspace(true);
                const savedItem = state.session.workspace.find((entry) => entry.client_key === button.dataset.module5Approve);
                if (savedItem && !savedItem.imported_question_id) savedItem.review_status = 'approved';
                renderQuestions();
                notify('已审核通过，请保存审核或导入', 'success');
            } catch (error) {
                notify(error.message, 'error');
            }
        }));
        host.querySelectorAll('[data-module5-replace]').forEach((button) => button.addEventListener('click', () => replaceQuestion(button.dataset.module5Replace)));
        host.querySelectorAll('[data-module5-delete]').forEach((button) => button.addEventListener('click', () => deleteQuestion(button.dataset.module5Delete)));
        host.querySelectorAll('[data-module5-card]').forEach((card) => updateQuestionPreview(card));
        if (host.dataset.module5EventsAttached !== 'true') {
            host.dataset.module5EventsAttached = 'true';
            host.addEventListener('input', markChangedQuestion);
            host.addEventListener('change', markChangedQuestion);
        }
    }

    function updateQuestionPreview(card) {
        const content = card.querySelector('[data-module5-content]')?.value || '';
        const answer = card.querySelector('[data-module5-answer]')?.value || '';
        const contentPreview = card.querySelector('[data-module5-preview-content]');
        const answerPreview = card.querySelector('[data-module5-preview-answer]');
        if (contentPreview && typeof window.renderQuestionPreviewContent === 'function') window.renderQuestionPreviewContent(contentPreview, content, { includeImages: false });
        if (answerPreview && typeof window.renderQuestionPreviewContent === 'function') window.renderQuestionPreviewContent(answerPreview, answer, { includeImages: false });
        const errors = [...formulaErrors(content), ...formulaErrors(answer)];
        const warning = card.querySelector('[data-module5-formula-warning]');
        if (warning) {
            warning.textContent = errors.length ? `公式检查未通过：${errors[0]}` : '公式检查通过';
            warning.className = errors.length ? 'text-[10px] text-rose-600' : 'text-[10px] text-emerald-700';
        }
        card.dataset.module5FormulaValid = errors.length ? 'false' : 'true';
    }

    function markChangedQuestion(event) {
        const card = event.target.closest('[data-module5-card]');
        if (!card) return;
        const item = state.session?.workspace?.find((entry) => entry.client_key === card.dataset.module5Card);
        if (!item || item.imported_question_id) return;
        updateQuestionPreview(card);
        if (event.target.matches('[data-module5-difficulty]')) {
            const previous = item.difficulty;
            const next = event.target.value;
            if (previous !== next) {
                const ids = Object.fromEntries(difficultyLevels.map(([key, , id]) => [key, id]));
                const previousInput = $(ids[previous]);
                const nextInput = $(ids[next]);
                if (previousInput) previousInput.value = Math.max(0, Number(previousInput.value || 0) - 1);
                if (nextInput) nextInput.value = Number(nextInput.value || 0) + 1;
                item.difficulty = next;
                renderDifficultySummary();
            }
        }
        item.review_status = 'pending';
        const badge = card.querySelector('.module5-review-badge');
        if (badge) { badge.textContent = '待审核'; badge.className = 'module5-review-badge rounded-lg bg-amber-100 px-2 py-1 text-[10px] text-amber-700'; }
        card.classList.remove('border-emerald-200', 'bg-emerald-50/30');
        card.classList.add('border-slate-200', 'bg-white/80');
        const approve = card.querySelector('[data-module5-approve]');
        if (approve) approve.textContent = '审核通过';
    }

    function readWorkspaceFromDom() {
        const current = state.session?.workspace || [];
        return current.map((item) => {
            const card = document.querySelector(`[data-module5-card="${item.client_key}"]`);
            return Object.assign({}, item, {
                content: card?.querySelector('[data-module5-content]')?.value ?? item.content,
                answer_markdown: card?.querySelector('[data-module5-answer]')?.value ?? item.answer_markdown,
                difficulty: card?.querySelector('[data-module5-difficulty]')?.value || item.difficulty,
                knowledge_point_id: card?.querySelector('[data-module5-point-select]')?.value || item.knowledge_point_id,
            });
        });
    }

    async function saveWorkspace(silent, aggregateWorkspace, allowWhileGenerating) {
        if (state.generationInProgress && allowWhileGenerating !== true) throw new Error('生成期间不能保存工作区');
        if (!state.session) return;
        document.querySelectorAll('[data-module5-card]').forEach(updateQuestionPreview);
        const invalidFormula = Array.from(document.querySelectorAll('[data-module5-card]')).find((card) => card.dataset.module5FormulaValid === 'false');
        if (invalidFormula) throw new Error('请先修复所有无法渲染的公式，再保存或发布');
        const config = configFromInputs();
        const questions = readWorkspaceFromDom();
        const payload = { config, questions };
        if (aggregateWorkspace) payload.aggregate_workspace = true;
        const data = await request(`/api/module5/sessions/${state.session.id}/workspace`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(payload) });
        state.session = data;
        applyConfig(data.config);
        renderOutline(); renderQuestions(); renderVersions();
        if (!silent) notify('当前审核已保存', 'success');
    }

    async function replaceQuestion(clientKey) {
        if (state.generationInProgress) return;
        const prompt = window.prompt('可选：给这道替换题补充要求', '') || '';
        setGenerationBusy(true);
        try {
            await saveWorkspace(true, false, true);
            const data = await request(`/api/module5/sessions/${state.session.id}/generate`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config: configFromInputs(), replace_client_key: clientKey, replace_prompt: prompt }) });
            state.session = data;
            applyConfig(data.config); renderOutline(); renderQuestions(); renderChat(); renderVersions();
            notify(data.generation_attempts > 1 ? '替换题已生成，请重新审核；AI 为满足格式和去重要求额外重试了一次' : '已生成替换题，请重新审核', 'success');
        } catch (error) { notify(error.message, 'error'); }
        finally { setGenerationBusy(false); renderQuestions(); }
    }

    async function deleteQuestion(clientKey) {
        if (state.generationInProgress || state.viewingVersion || !state.session) return;
        const item = (state.session.workspace || []).find((entry) => entry.client_key === clientKey);
        if (!item) return;
        if (!window.confirm(`确定从当前工作区删除第 ${(state.session.workspace || []).indexOf(item) + 1} 题吗？已导入题库的原题不会被删除。`)) return;
        setGenerationBusy(true);
        try {
            await saveWorkspace(true, false, true);
            state.session = await request(`/api/module5/sessions/${state.session.id}/workspace/${encodeURIComponent(clientKey)}`, { method: 'DELETE', headers: tokenHeaders() });
            state.viewingVersion = null;
            applyConfig(state.session.config); renderOutline(); renderQuestions(); renderChat(); renderVersions(); renderSessions();
            notify('已从当前工作区删除这道题', 'success');
        } catch (error) { notify(error.message, 'error'); }
        finally { setGenerationBusy(false); renderQuestions(); }
    }

    async function clearWorkspace() {
        if (state.generationInProgress || state.viewingVersion || !state.session?.workspace?.length) return;
        const count = state.session.workspace.length;
        if (!window.confirm(`确定清空当前工作区的 ${count} 道题吗？已导入题库的题目不会被删除，但会从当前工作区移除。`)) return;
        setGenerationBusy(true);
        try {
            const data = await request(`/api/module5/sessions/${state.session.id}/workspace/clear`, { method: 'POST' });
            state.session = data;
            state.publishBatchId = '';
            state.viewingVersion = null;
            applyConfig(data.config);
            renderOutline(); renderQuestions(); renderChat(); renderVersions(); renderSessions();
            notify('当前工作区已清空', 'success');
        } catch (error) {
            notify(error.message, 'error');
        } finally {
            setGenerationBusy(false);
            renderQuestions();
        }
    }

    async function generateQuestions() {
        if (state.generationInProgress) return;
        const config = configFromInputs();
        const total = Object.values(config.difficulty_counts).reduce((sum, value) => sum + value, 0);
        if (total !== config.count) { notify('五档难度数量合计必须等于题目总数', 'error'); return; }
        if (!config.knowledge_point_ids.length) { notify('请先选择至少一个末级知识点', 'error'); return; }
        const button = $('module5Generate');
        const startedAt = Date.now();
        let progressTimer = null;
        setGenerationBusy(true);
        progressTimer = window.setInterval(() => {
            if (!button.disabled) { window.clearInterval(progressTimer); return; }
            const elapsedSeconds = Math.floor((Date.now() - startedAt) / 1000);
            button.innerHTML = `<i class="fa-solid fa-spinner fa-spin mr-1" aria-hidden="true"></i>DeepSeek 生成中 ${elapsedSeconds}s`;
        }, 1000);
        button.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1" aria-hidden="true"></i>DeepSeek 正在出题…';
        try {
            const data = await request(`/api/module5/sessions/${state.session.id}/generate`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config }) });
            state.session = data; state.publishBatchId = '';
            state.viewingVersion = null;
            applyConfig(data.config); renderOutline(); renderQuestions(); renderChat(); renderVersions();
            const retryReasons = Array.isArray(data.generation_retry_reasons) ? data.generation_retry_reasons : [];
            const retryNotices = [];
            if (retryReasons.includes('format')) retryNotices.push('格式校验失败后已重生成');
            if (retryReasons.includes('duplicate')) retryNotices.push('检测到重复题后已重生成并复核');
            const retryNotice = retryNotices.length ? `；${retryNotices.join('；')}` : '';
            notify(`题目已生成${retryNotice}，请逐题审核`, 'success');
        } catch (error) { notify(error.message, 'error'); }
        finally {
            window.clearInterval(progressTimer);
            setGenerationBusy(false);
            button.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles mr-1" aria-hidden="true"></i>单次生成';
        }
    }

    async function generateQuestionsInBatches() {
        if (state.generationInProgress) return;
        const config = configFromInputs();
        const difficultyTotal = Object.values(config.difficulty_counts).reduce((sum, value) => sum + value, 0);
        const batchCount = batchCountFromInput();
        const existingWorkspace = state.session?.workspace || [];
        if (difficultyTotal !== config.count) { notify('五档难度数量合计必须等于每批题目数', 'error'); return; }
        if (!config.knowledge_point_ids.length) { notify('请先选择至少一个末级知识点', 'error'); return; }
        if (existingWorkspace.length + config.count * batchCount > 500) { notify('分批生成后工作区最多保留 500 道题，请减少批数或先发布当前工作区', 'error'); return; }
        if (existingWorkspace.some((item) => item.imported_question_id)) { notify('请先完成当前工作区题目的发布，再开始新的分批生成', 'error'); return; }
        if (existingWorkspace.some((item) => item.question_type !== config.question_type)) { notify('分批追加需要与当前工作区保持相同题型，请新建会话生成其他题型', 'error'); return; }

        const button = $('module5GenerateBatches');
        let completedBatches = 0;
        let generatedQuestionCount = 0;
        let duplicateDetectedCount = 0;
        let initialQuestionCount = 0;
        let currentBatch = 0;
        let batchStartedAt = Date.now();
        let progressTimer = null;
        let generationStarted = false;
        setGenerationBusy(true);
        try {
            state.viewingVersion = null;
            renderQuestions();
            // An empty workspace already has nothing to persist. Saving it here
            // used to run aggregate validation before the first batch and could
            // make the whole loop stop before batch 1 was requested.
            if (existingWorkspace.length) await saveWorkspace(true, true, true);
            initialQuestionCount = state.session?.workspace?.length || 0;
            generationStarted = true;
            progressTimer = window.setInterval(() => {
                const elapsedSeconds = Math.floor((Date.now() - batchStartedAt) / 1000);
                button.innerHTML = `<i class="fa-solid fa-spinner fa-spin mr-1" aria-hidden="true"></i>第 ${currentBatch}/${batchCount} 批生成中 ${elapsedSeconds}s`;
            }, 1000);

            for (let index = 0; index < batchCount; index += 1) {
                currentBatch = index + 1;
                batchStartedAt = Date.now();
                button.innerHTML = `<i class="fa-solid fa-spinner fa-spin mr-1" aria-hidden="true"></i>第 ${currentBatch}/${batchCount} 批生成中`;
                const data = await request(`/api/module5/sessions/${state.session.id}/generate`, {
                    method: 'POST',
                    headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                    body: JSON.stringify({
                        config,
                        append_to_workspace: true,
                        batch_index: currentBatch,
                        batch_total: batchCount,
                    }),
                });
                const previousQuestionCount = state.session?.workspace?.length || 0;
                state.session = data;
                state.publishBatchId = '';
                state.viewingVersion = null;
                completedBatches += 1;
                generatedQuestionCount += Number.isFinite(Number(data.generated_count))
                    ? Math.max(0, Number(data.generated_count))
                    : Math.max(0, (data.workspace?.length || 0) - previousQuestionCount);
                duplicateDetectedCount += Math.max(0, Number(data.duplicate_detected_count || 0));
                applyConfig(data.config); renderOutline(); renderQuestions(); renderChat(); renderVersions();
                renderSessions();
            }
            const duplicateNotice = duplicateDetectedCount
                ? `检测到 ${duplicateDetectedCount} 道疑似重复题，均已保留，请重点审核。`
                : '';
            const requestedQuestionCount = config.count * batchCount;
            notify(`分批生成完成：计划 ${requestedQuestionCount} 道，${completedBatches} 批实际追加 ${generatedQuestionCount} 道。${duplicateNotice}`, 'success');
        } catch (error) {
            if (generationStarted && state.session) {
                try {
                    state.session = await request(`/api/module5/sessions/${state.session.id}`);
                    applyConfig(state.session.config); renderOutline(); renderQuestions(); renderChat(); renderVersions();
                } catch (_) { }
                const addedCount = Math.max(0, (state.session?.workspace?.length || initialQuestionCount) - initialQuestionCount);
                const failedBatch = Math.min(batchCount, currentBatch || completedBatches + 1);
                const progress = addedCount
                    ? `第 ${failedBatch}/${batchCount} 批未能完成；之前追加的 ${addedCount} 道题保留在工作区。`
                    : `第 ${failedBatch}/${batchCount} 批未能完成；此前成功批次和原工作区内容均已保留。`;
                notify(`${progress} ${error.message}`, 'error');
            } else {
                notify(error.message, 'error');
            }
        } finally {
            window.clearInterval(progressTimer);
            setGenerationBusy(false);
            button.innerHTML = '<i class="fa-solid fa-layer-group mr-1" aria-hidden="true"></i>分批生成并逐批追加';
        }
    }

    async function publish() {
        if (state.generationInProgress) return;
        if (!state.session?.workspace?.length) { notify('当前没有可发布的题目', 'error'); return; }
        try {
            await saveWorkspace(true);
            if (state.session.workspace.some((item) => item.review_status !== 'approved')) { notify('请先审核通过全部题目', 'error'); return; }
            const body = { batch_id: state.publishBatchId || `module5-${state.session.id}-${Date.now()}`, duplicate_overrides: {} };
            state.publishBatchId = body.batch_id;
            let data;
            while (!data) {
                try {
                    data = await request(`/api/module5/sessions/${state.session.id}/publish`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(body) });
                } catch (error) {
                    const code = error.data?.code;
                    if (error.status === 409 && code === 'duplicate_review_required') {
                        const duplicates = error.data.items || [];
                        if (!window.confirm(`检测到 ${duplicates.length} 道疑似重复题。是否仍作为独立题导入？`)) return;
                        duplicates.forEach((item) => { body.duplicate_overrides[item.client_key] = 'independent'; });
                        continue;
                    }
                    if (error.status === 409 && code === 'duplicate_index_incomplete') {
                        if (body.duplicate_check_override === 'incomplete_confirmed') throw error;
                        const warning = String(error.data.message || '查重索引尚未覆盖全库。');
                        if (!window.confirm(`${warning}\n\n仍要继续并将本批题目作为独立题导入吗？`)) return;
                        body.duplicate_check_override = 'incomplete_confirmed';
                        continue;
                    }
                    if (error.status === 409 && code === 'duplicate_check_unavailable') {
                        if (body.duplicate_check_override === 'unavailable_confirmed') throw error;
                        if (!window.confirm(`${error.data.message}\n\n确认后将跳过查重并按独立题导入。`)) return;
                        body.duplicate_check_override = 'unavailable_confirmed';
                        continue;
                    }
                    throw error;
                }
            }
            state.session = await request(`/api/module5/sessions/${state.session.id}`);
            state.publishBatchId = '';
            renderQuestions(); renderVersions(); renderChat(); renderSessions();
            notify(`已发布 v${data.version.version}，并导入 ${data.version.imported_question_ids.length} 道题`, 'success');
        } catch (error) {
            if (error.status === 503 && error.data?.code === 'publish_incomplete') {
                try {
                    state.session = await request(`/api/module5/sessions/${state.session.id}`);
                    state.publishBatchId = state.session.publish_batch_id || '';
                    renderQuestions(); renderSessions();
                } catch (_) { }
            }
            notify(error.message, 'error');
        }
    }

    async function sendChat() {
        if (state.generationInProgress) return;
        const input = $('module5ChatInput');
        const message = String(input?.value || '').trim();
        if (!message || !state.session) return;
        input.value = '';
        try {
            const data = await request(`/api/module5/sessions/${state.session.id}/chat`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ message }) });
            state.session.messages = data.messages || [];
            renderChat();
        } catch (error) { notify(error.message, 'error'); input.value = message; }
    }

    function renderVersions() {
        const host = $('module5Versions');
        const versions = state.session?.versions || [];
        if (!host) return;
        host.innerHTML = versions.length ? versions.map((version) => `<div class="flex items-center justify-between gap-2 rounded-xl border border-slate-200/70 bg-white/70 px-3 py-2 dark:border-slate-700 dark:bg-slate-800/70"><div class="min-w-0"><p class="text-xs font-semibold text-slate-700 dark:text-slate-100">v${version.version} · ${version.questions.length} 道题</p><p class="mt-1 text-[10px] text-slate-400">已导入题库</p></div><div class="flex shrink-0 gap-1"><button type="button" data-module5-view-version="${version.id}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">查看</button><button type="button" data-module5-delete-version="${version.id}" class="rounded-lg px-2 py-1 text-[10px] text-rose-500 hover:bg-rose-50" title="删除生成记录" aria-label="删除生成记录"><i class="fa-solid fa-trash" aria-hidden="true"></i></button></div></div>`).join('') : '<p class="text-xs text-slate-400">暂无已发布版本</p>';
        host.querySelectorAll('[data-module5-view-version]').forEach((button) => button.addEventListener('click', () => {
            state.viewingVersion = versions.find((item) => Number(item.id) === Number(button.dataset.module5ViewVersion)) || null;
            renderQuestions();
        }));
        host.querySelectorAll('[data-module5-delete-version]').forEach((button) => button.addEventListener('click', async () => {
            if (!window.confirm('确定删除这份模块 5 生成记录吗？不会影响模块 1 题库。')) return;
            try { await request(`/api/module5/sessions/${state.session.id}/versions/${button.dataset.module5DeleteVersion}`, { method: 'DELETE', headers: tokenHeaders() }); if (Number(state.viewingVersion?.id) === Number(button.dataset.module5DeleteVersion)) state.viewingVersion = null; state.session = await request(`/api/module5/sessions/${state.session.id}`); renderVersions(); renderQuestions(); renderSessions(); notify('生成记录已删除', 'success'); } catch (error) { notify(error.message, 'error'); }
        }));
    }

    function renderSessions() {
        const hosts = [$('module5Sessions'), $('module5SessionsMobile')].filter(Boolean);
        if (!hosts.length) return;
        request('/api/module5/sessions').then((data) => {
            const sessions = data.items || [];
            $('module5SessionHint').textContent = `${sessions.length} 个本地会话`;
            hosts.forEach((host) => {
                host.innerHTML = sessions.length ? sessions.map((item) => `<div class="flex min-w-0 items-center gap-1"><button type="button" data-module5-session="${item.id}" class="min-w-0 flex-1 rounded-xl border ${state.session?.id === item.id ? 'border-brand-400 bg-brand-50/70' : 'border-slate-200/70 bg-white/60'} px-3 py-2 text-left dark:border-slate-700 dark:bg-slate-800/70 lg:w-full"><span class="block truncate text-xs font-semibold text-slate-700 dark:text-slate-100">${esc(item.title || `会话 #${item.id}`)}</span><span class="mt-1 block truncate text-[10px] text-slate-400">工作区 ${item.workspace_count || 0} 题 · ${item.version_count || 0} 个版本</span></button><button type="button" data-module5-delete-session="${item.id}" class="rounded-lg px-2 py-2 text-[10px] text-slate-400 hover:bg-rose-50 hover:text-rose-600" title="删除会话及其版本" aria-label="删除会话及其版本"><i class="fa-solid fa-trash" aria-hidden="true"></i></button></div>`).join('') : '<p class="text-xs text-slate-400">暂无会话</p>';
                host.querySelectorAll('[data-module5-session]').forEach((button) => button.addEventListener('click', () => openSession(Number(button.dataset.module5Session))));
                host.querySelectorAll('[data-module5-delete-session]').forEach((button) => button.addEventListener('click', async () => {
                    if (!window.confirm('确定删除此出题会话及其模块 5 版本记录吗？已导入模块 1 的题目不会删除。')) return;
                    try {
                        const deletingActive = Number(button.dataset.module5DeleteSession) === Number(state.session?.id);
                        await request(`/api/module5/sessions/${button.dataset.module5DeleteSession}`, { method: 'DELETE', headers: tokenHeaders() });
                        if (deletingActive) { state.session = null; state.viewingVersion = null; await activate(); }
                        renderSessions();
                    } catch (error) { notify(error.message, 'error'); }
                }));
            });
        }).catch((error) => notify(error.message, 'error'));
    }

    async function openSession(id) {
        if (state.generationInProgress) return;
        try { state.session = await request(`/api/module5/sessions/${id}`); state.publishBatchId = state.session.publish_batch_id || ''; state.viewingVersion = null; applyConfig(state.session.config); renderOutline(); renderQuestions(); renderChat(); renderVersions(); renderSessions(); } catch (error) { notify(error.message, 'error'); }
    }

    async function newSession() {
        if (state.generationInProgress) return;
        try { state.session = await request('/api/module5/sessions', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ title: 'AI 出题会话' }) }); state.publishBatchId = ''; state.viewingVersion = null; applyConfig(state.session.config); renderOutline(); renderQuestions(); renderChat(); renderVersions(); renderSessions(); } catch (error) { notify(error.message, 'error'); }
    }

    async function activate() {
        if (!state.outline) state.outline = await request('/api/knowledge-outline/stats');
        const data = await request('/api/module5/sessions');
        if (!state.session) {
            state.session = data.items?.[0] ? await request(`/api/module5/sessions/${data.items[0].id}`) : await request('/api/module5/sessions', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ title: 'AI 出题会话' }) });
        }
        applyConfig(state.session.config); renderOutline(); renderQuestions(); renderChat(); renderVersions(); renderSessions();
    }

    function showWorkspace(workspaceId, workspaceName) {
        const original = window.__module5OriginalSelectWorkspace;
        if (original) original(workspaceId, workspaceName);
        document.getElementById('module5WorkspaceSection')?.classList.add('hidden');
        document.getElementById('module5WorkspaceSection')?.classList.remove('flex');
        document.getElementById('ws-check-module5')?.classList.toggle('hidden', workspaceId !== 'module5');
        if (workspaceId === 'module5') {
            ['bankWorkspaceSection', 'paperWorkspaceSection', 'studentWorkspaceSection', 'gameWorkspaceSection'].forEach((id) => document.getElementById(id)?.classList.add('hidden'));
            document.getElementById('module5WorkspaceSection')?.classList.remove('hidden');
            document.getElementById('module5WorkspaceSection')?.classList.add('flex');
            document.getElementById('toggleSidebarBtn')?.classList.add('hidden');
            ['ws-check-bank', 'ws-check-paper', 'ws-check-students', 'ws-check-game'].forEach((id) => document.getElementById(id)?.classList.add('hidden'));
            activate().catch((error) => notify(error.message, 'error'));
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        window.__module5OriginalSelectWorkspace = window.selectWorkspace;
        window.selectWorkspace = showWorkspace;
        $('module5NewSession')?.addEventListener('click', newSession);
        $('module5NewSessionMobile')?.addEventListener('click', newSession);
        $('module5Generate')?.addEventListener('click', generateQuestions);
        $('module5GenerateBatches')?.addEventListener('click', generateQuestionsInBatches);
        $('module5ApproveAll')?.addEventListener('click', approveAllQuestions);
        $('module5ClearWorkspace')?.addEventListener('click', clearWorkspace);
        $('module5SaveWorkspace')?.addEventListener('click', () => saveWorkspace(false).catch((error) => notify(error.message, 'error')));
        $('module5Publish')?.addEventListener('click', publish);
        $('module5PreviewClose')?.addEventListener('click', closeQuestionPreview);
        $('module5PreviewModal')?.addEventListener('click', (event) => {
            if (event.target === $('module5PreviewModal')) closeQuestionPreview();
        });
        $('module5ChatSend')?.addEventListener('click', sendChat);
        $('module5ChatInput')?.addEventListener('keydown', (event) => { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') { event.preventDefault(); sendChat(); } });
        $('module5ClearKnowledge')?.addEventListener('click', clearKnowledgeSelection);
        ['module5Count', 'module5Basic', 'module5Medium', 'module5Advanced'].forEach((id) => $(id)?.addEventListener('input', renderDifficultySummary));
        ['module5Count', 'module5BatchCount'].forEach((id) => $(id)?.addEventListener('input', renderBatchSummary));
        renderDifficultySummary();
        renderBatchSummary();
    });
})();
