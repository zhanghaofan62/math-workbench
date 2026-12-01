// Sidebar Pagination & Sorting Global State
let currentBankPage = 1;
let currentDraftPage = 1;
const PAGE_LIMIT = 20;
let bankQuestionsLoadController = null;
let bankQuestionsLoadSequence = 0;
let bankQuestionsRetryTimer = null;
let activeFormatErrorFilter = '';
let questionReportFilterActive = false;
let issueReportFilterActive = false;

const FORMAT_ERROR_LABELS = Object.freeze({
    formula: '公式渲染错误',
    formula_review_marker: '公式待核对',
    consecutive_question_marks: '连续问号待核对',
    image_missing: '图片缺失',
    image_corrupt: '图片损坏',
    figure_without_image: '图示引用无图',
    diagram_instruction_review: '作图/图示待核',
    image_unreferenced: '配图未引用',
    choice_empty_option: '选项内容为空',
    choice_duplicate_label: '选项标号重复',
    choice_repeated_labels: '选项标号异常',
    manual_format_issue: '人工标记格式问题'
});

const FORMAT_FILTER_BUTTONS = Object.freeze({
    any: { id: 'formatErrorFilterBtn', idle: '一键筛选格式错误题', active: '格式错误题' },
    image_unreferenced: { id: 'imageUnreferencedFilterBtn', idle: '未引用配图题', active: '未引用配图题' }
});

const QUESTION_REPORT_TYPE_LABELS = Object.freeze({
    answer_error: '答案错误',
    format_error: '格式错误',
    image_error: '图片问题',
    unclear: '题目不清晰',
    other: '其他问题'
});

const QUESTION_ISSUE_TYPE_LABELS = Object.freeze({
    print_garbled: '打印乱码',
    print_missing: '打印缺字/缺图',
    formula_error: '公式显示异常',
    content_error: '题目内容错误',
    other: '其他问题'
});

const QUESTION_ISSUE_MODULE_LABELS = Object.freeze({
    wrong_book: '错题本',
    handout_prep: '备课台'
});

const QUESTION_ISSUE_STATUS_LABELS = Object.freeze({
    open: '待处理',
    fixed: '已修复',
    dismissed: '已忽略'
});

const QUESTION_REPORT_STATUS_LABELS = Object.freeze({
    open: '待处理',
    reviewing: '处理中',
    fixed: '已修复',
    dismissed: '已忽略'
});

function updateFormatErrorFilterButton(total) {
    Object.entries(FORMAT_FILTER_BUTTONS).forEach(([code, meta]) => {
        const button = document.getElementById(meta.id);
        if (!button) return;
        const active = activeFormatErrorFilter === code;
        button.setAttribute('aria-pressed', active ? 'true' : 'false');
        button.classList.toggle('glass-btn-primary', active);
        button.classList.toggle('glass-btn', !active);
        const label = button.querySelector('span');
        if (label) {
            const hasTotal = active && total !== null && Number.isFinite(Number(total));
            label.textContent = active
                ? `${meta.active}（${hasTotal ? Number(total) : '…'}）`
                : meta.idle;
        }
    });
    const reviewLink = document.getElementById('formatReviewLink');
    if (reviewLink) {
        reviewLink.title = '题目格式问题处理：格式错误、副本报错、打印报错、未引用配图、一题多图与重录对比都在这里逐题核对，勾选保留，取消勾选删除';
    }
}

function toggleFormatErrorFilter() {
    activeFormatErrorFilter = activeFormatErrorFilter === 'any' ? '' : 'any';
    currentBankPage = 1;
    updateFormatErrorFilterButton(null);
    loadQuestions();
}

function toggleImageUnreferencedFilter() {
    activeFormatErrorFilter = activeFormatErrorFilter === 'image_unreferenced' ? '' : 'image_unreferenced';
    currentBankPage = 1;
    updateFormatErrorFilterButton(null);
    loadQuestions();
}

window.toggleFormatErrorFilter = toggleFormatErrorFilter;
window.toggleImageUnreferencedFilter = toggleImageUnreferencedFilter;

function updateQuestionReportFilterButton(total) {
    const button = document.getElementById('questionReportFilterBtn');
    if (!button) return;
    button.setAttribute('aria-pressed', questionReportFilterActive ? 'true' : 'false');
    button.classList.toggle('glass-btn-primary', questionReportFilterActive);
    button.classList.toggle('glass-btn', !questionReportFilterActive);
    const label = button.querySelector('span');
    if (label) {
        const hasTotal = total !== null && Number.isFinite(Number(total));
        label.textContent = questionReportFilterActive
            ? `副本报错题（${hasTotal ? Number(total) : '…'}）`
            : '副本报错题';
    }
}

function toggleQuestionReportFilter() {
    questionReportFilterActive = !questionReportFilterActive;
    currentBankPage = 1;
    updateQuestionReportFilterButton(null);
    loadQuestions();
}

window.toggleQuestionReportFilter = toggleQuestionReportFilter;

function updateIssueReportFilterButton(total) {
    const button = document.getElementById('issueReportFilterBtn');
    if (!button) return;
    button.setAttribute('aria-pressed', issueReportFilterActive ? 'true' : 'false');
    button.classList.toggle('glass-btn-primary', issueReportFilterActive);
    button.classList.toggle('glass-btn', !issueReportFilterActive);
    const label = button.querySelector('span');
    if (label) {
        const hasTotal = total !== null && Number.isFinite(Number(total));
        label.textContent = issueReportFilterActive
            ? `打印报错题（${hasTotal ? Number(total) : '…'}）`
            : '打印报错题';
    }
}

function toggleIssueReportFilter() {
    issueReportFilterActive = !issueReportFilterActive;
    currentBankPage = 1;
    updateIssueReportFilterButton(null);
    loadQuestions();
}

window.toggleIssueReportFilter = toggleIssueReportFilter;

async function updateQuestionIssueReport(reportId, status, expectedRevision, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
        const localToken = window.__localToken || localStorage.getItem('local_token') || '';
        const response = await fetch(
            `/api/question-issue-reports/${encodeURIComponent(reportId)}`,
            {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json', 'X-Local-Token': localToken },
                body: JSON.stringify({ status: status, expectedRevision: Number(expectedRevision) })
            }
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(result.detail || result.message || '更新报错记录失败');
        }
        showToast(status === 'fixed' ? '已标记为修复，打印报错题列表已更新' : '已忽略该报错', 'success');
        loadQuestions();
    } catch (error) {
        showToast(error.message || '更新报错记录失败', 'error');
    } finally {
        if (button) button.disabled = false;
    }
}

window.updateQuestionIssueReport = updateQuestionIssueReport;

async function dismissQuestionGameReport(questionId, reportId, expectedRevision, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
        const response = await fetch(
            `/api/questions/${Number(questionId)}/game-reports/${encodeURIComponent(reportId)}`,
            {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: 'dismissed', expectedRevision: Number(expectedRevision) })
            }
        );
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(result.detail || result.message || '移除报错标记失败');
        }
        showToast('已移除报错标记，历史记录已保留', 'success');
        loadQuestions();
    } catch (error) {
        showToast(error.message || '移除报错标记失败', 'error');
    } finally {
        if (button) button.disabled = false;
    }
}

async function resolveQuestionGameReport(reportId, expectedRevision, button) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
        const localToken = window.__localToken || localStorage.getItem('local_token') || '';
        const response = await fetch(`/api/game/question-reports/${encodeURIComponent(reportId)}/resolve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Local-Token': localToken },
            body: JSON.stringify({ expectedRevision: Number(expectedRevision), clientRequestId: `resolve:${reportId}` }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            const detail = result.detail;
            throw new Error(typeof detail === 'string' ? detail : (detail?.message || result.message || '确认报错并发放奖励失败'));
        }
        showToast('已确认报错属实，10 颗钻石和 100 金币已由云端发放', 'success');
        loadQuestions();
    } catch (error) {
        showToast(error.message || '确认报错并发放奖励失败', 'error');
    } finally {
        if (button) button.disabled = false;
    }
}

window.resolveQuestionGameReport = resolveQuestionGameReport;

window.isCurrentFormatErrorQuestion = function (questionId) {
    if (!activeFormatErrorFilter) return false;
    const list = document.getElementById('questionsList');
    return Boolean(list && list.querySelector(`.question-card[data-id="${Number(questionId)}"]`));
};

function setFormatErrorBulkActionBusy(buttonId, busy) {
    const button = document.getElementById(buttonId);
    if (!button) return;
    button.disabled = Boolean(busy);
    button.setAttribute('aria-busy', busy ? 'true' : 'false');
    button.classList.toggle('pointer-events-none', Boolean(busy));
    button.classList.toggle('opacity-60', Boolean(busy));
}

function refreshFormatErrorResults() {
    currentBankPage = 1;
    updateFormatErrorFilterButton(null);
    loadQuestions();
}

async function repairAllFormulaErrors() {
    const buttonId = 'repairAllFormulaErrorsBtn';
    const button = document.getElementById(buttonId);
    if (button && button.disabled) return;
    if (!confirm('将尝试安全修复公式异常，并清除候选题中的 [公式结构待核对] 标记。无法可靠修复的公式仍需人工核对，是否继续？')) {
        return;
    }

    setFormatErrorBulkActionBusy(buttonId, true);
    try {
        const response = await fetch('/api/questions/format-errors/repair-formulas', {
            method: 'POST'
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || data.message || '批量公式修复失败');
        const repaired = Number(data.repaired_count || 0);
        const markersCleared = Number(data.review_marker_cleared_count || 0);
        const remaining = Number(data.remaining_count || 0);
        const failed = Array.isArray(data.failed) ? data.failed.length : 0;
        showToast(
            `公式处理完成：修复 ${repaired} 题，清除待核对标记 ${markersCleared} 题，仍需人工核对 ${remaining} 题${failed ? `，失败 ${failed} 题` : ''}`,
            remaining || failed ? 'info' : 'success'
        );
        refreshFormatErrorResults();
    } catch (error) {
        showToast(error.message || '批量公式修复失败', 'error');
    } finally {
        setFormatErrorBulkActionBusy(buttonId, false);
    }
}

async function deleteRemainingFormatErrors() {
    if (!activeFormatErrorFilter) {
        showToast('请先打开格式错误筛选，再删除本轮剩余题目。', 'info');
        return;
    }
    const buttonId = 'deleteRemainingFormatErrorsBtn';
    const button = document.getElementById(buttonId);
    if (button && button.disabled) return;
    const imageScope = activeFormatErrorFilter === 'image_unreferenced';
    const confirmMessage = imageScope
        ? '将永久删除当前筛选范围内所有「题干未引用图示、却挂着未使用图片」的题目，且无法撤销。请先核对卡片缩略图，确认这些图片确实不属于题目（尤其只有一张大图时）。是否继续？'
        : '将永久删除本轮筛选中尚未保存确认的所有剩余格式错误题目，且无法撤销。是否继续？';
    if (!confirm(confirmMessage)) {
        return;
    }

    setFormatErrorBulkActionBusy(buttonId, true);
    try {
        const params = new URLSearchParams();
        const filters = [
            ['q', document.getElementById('searchInput')?.value],
            ['qtype', document.getElementById('filterType')?.value],
            ['difficulty', document.getElementById('filterDifficulty')?.value],
            ['compulsory', document.getElementById('filterCompulsory')?.value],
            ['chapter', document.getElementById('filterChapter')?.value],
            ['source', document.getElementById('filterSource')?.value],
            ['format_error', activeFormatErrorFilter]
        ];
        filters.forEach(([key, value]) => {
            if (value) params.append(key, String(value));
        });
        const response = await fetch(
            `/api/questions/format-errors/delete-remaining?${params.toString()}`,
            {
            method: 'POST'
            }
        );
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || data.message || '删除剩余格式错误题失败');
        const deleted = Number(data.deleted_count || 0);
        const failed = Array.isArray(data.failed) ? data.failed.length : 0;
        showToast(
            `${imageScope ? '未引用配图题' : '剩余题目'}处理完成：已删除 ${deleted} 题${failed ? `，失败 ${failed} 题` : ''}`,
            failed ? 'info' : 'success'
        );
        refreshFormatErrorResults();
    } catch (error) {
        showToast(error.message || '删除剩余格式错误题失败', 'error');
    } finally {
        setFormatErrorBulkActionBusy(buttonId, false);
    }
}

window.repairAllFormulaErrors = repairAllFormulaErrors;
window.deleteRemainingFormatErrors = deleteRemainingFormatErrors;

let formulaRepairState = null;

function formulaRepairFieldLabel(field) {
    return field === 'answer_markdown' ? '解析' : '题干';
}

function formulaRepairIssueKey(issue) {
    return `${issue.field}:${issue.start}:${issue.end}`;
}

function collectKaTeXFormulaIssues(data) {
    const diagnostics = data && data.diagnostics ? data.diagnostics : {};
    const serverIssues = Array.isArray(diagnostics.issues) ? diagnostics.issues.slice() : [];
    const known = new Set(serverIssues.map(formulaRepairIssueKey));
    if (typeof window.katex === 'undefined' || typeof window.katex.renderToString !== 'function') {
        return serverIssues;
    }

    const fields = diagnostics.fields || {};
    const formulas = [];
    ['content', 'answer_markdown'].forEach(field => {
        const fieldData = fields[field] || {};
        (Array.isArray(fieldData.blocks) ? fieldData.blocks : []).forEach((block, index) => {
            formulas.push({ ...block, field, index: index + 1 });
        });
    });

    formulas.forEach(block => {
        try {
            window.katex.renderToString(String(block.latex || ''), {
                displayMode: Boolean(block.display),
                throwOnError: true,
                macros: {
                    '\\fillin': '\\underline{\\hspace{1.5cm}}'
                }
            });
        } catch (error) {
            const issue = {
                field: block.field,
                index: block.index,
                start: Number(block.start),
                end: Number(block.end),
                source: String(block.source || ''),
                error_code: 'katex_render_error',
                message: `KaTeX：${String(error && (error.rawMessage || error.message) || '公式无法渲染')}`,
                replacement: null,
                safe: false
            };
            if (!known.has(formulaRepairIssueKey(issue))) {
                known.add(formulaRepairIssueKey(issue));
                serverIssues.push(issue);
            }
        }
    });
    return serverIssues;
}

function closeFormulaRepair() {
    const modal = document.getElementById('formulaRepairModal');
    if (!modal) return;
    window.MathBankModal.close(modal);
    modal.classList.add('opacity-0');
    const surface = modal.querySelector('[data-modal-surface]');
    if (surface) {
        surface.classList.remove('scale-100');
        surface.classList.add('scale-95');
    }
    setTimeout(() => modal.classList.add('hidden'), 200);
}

function setFormulaRepairBusy(busy, message) {
    const list = document.getElementById('formulaRepairList');
    const applyButton = document.getElementById('formulaRepairApplyBtn');
    const saveButton = document.getElementById('formulaRepairSaveBtn');
    const ignoreButton = document.getElementById('formulaRepairIgnoreBtn');
    if (list && message) list.innerHTML = `<div class="py-12 text-center text-xs text-slate-500"><i class="fa-solid fa-spinner animate-spin mr-1.5"></i>${window.MathBankSafe.escapeText(message)}</div>`;
    [applyButton, saveButton, ignoreButton].forEach(button => {
        if (!button) return;
        button.disabled = Boolean(busy);
        button.classList.toggle('pointer-events-none', Boolean(busy));
    });
}

function renderFormulaRepairPreview(container, value) {
    if (!container) return;
    container.textContent = String(value || '');
    if (typeof window.renderWorkbenchMath !== 'function') return;
    try {
        window.renderWorkbenchMath(container, {
            delimiters: [
                {left: '$$', right: '$$', display: true},
                {left: '$', right: '$', display: false},
                {left: '\\(', right: '\\)', display: false},
                {left: '\\[', right: '\\]', display: true}
            ],
            throwOnError: false
        });
    } catch (_) {
        // The strict diagnostic above remains the source of truth. The small
        // preview must stay usable even when the candidate is still invalid.
    }
}

function renderFormulaRepairDialog(data) {
    const list = document.getElementById('formulaRepairList');
    const status = document.getElementById('formulaRepairStatus');
    const applyButton = document.getElementById('formulaRepairApplyBtn');
    const saveButton = document.getElementById('formulaRepairSaveBtn');
    const ignoreButton = document.getElementById('formulaRepairIgnoreBtn');
    if (!list || !status) return;

    const issues = collectKaTeXFormulaIssues(data);
    const report = data.format_report || {};
    if (ignoreButton) ignoreButton.disabled = Boolean(data.formula_error_ignored);
    formulaRepairState = {
        questionId: Number(data.question_id),
        content: String(data.content || ''),
        answer_markdown: String(data.answer_markdown || ''),
        issues
    };

    list.innerHTML = '';
    if (issues.length === 0) {
        const reportDetails = Array.isArray(report.details) ? report.details : [];
        status.className = 'rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs leading-5 text-emerald-700';
        status.textContent = reportDetails.length
            ? `未定位到具体 KaTeX 公式：${reportDetails.join('；')}。请检查公式待核对标记或原题图片。`
            : '当前公式已通过结构和 KaTeX 校验，可能是视觉或题意问题，请人工核对原题。';
        list.innerHTML = '<div class="py-10 text-center text-xs text-slate-500">没有可直接定位的公式。可以关闭窗口后在编辑器中人工核对。</div>';
        if (applyButton) applyButton.disabled = true;
        if (saveButton) saveButton.disabled = true;
        return;
    }

    const safeCount = issues.filter(issue => issue.safe && issue.replacement !== null).length;
    status.className = 'rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-800';
    status.textContent = safeCount
        ? `发现 ${issues.length} 处公式问题，其中 ${safeCount} 处可按已知规则修复；其余问题需要人工或原图确认。`
        : `发现 ${issues.length} 处公式问题，暂时没有可以安全猜测的修复，请修改下方公式后再应用。`;

    issues.forEach((issue, index) => {
        const card = document.createElement('article');
        card.className = 'rounded-2xl border border-slate-200 bg-white/80 p-4 shadow-sm';

        const heading = document.createElement('div');
        heading.className = 'flex flex-wrap items-center justify-between gap-2';
        const title = document.createElement('div');
        title.className = 'text-xs font-bold text-slate-700';
        title.textContent = `${formulaRepairFieldLabel(issue.field)} · 公式 ${issue.index}`;
        const badge = document.createElement('span');
        badge.className = issue.safe
            ? 'rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700'
            : 'rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700';
        badge.textContent = issue.safe ? '可安全补齐' : '需要确认';
        heading.append(title, badge);

        const message = document.createElement('p');
        message.className = 'mt-2 text-[11px] leading-5 text-rose-600';
        message.textContent = issue.message || '公式需要核对';

        const originalLabel = document.createElement('div');
        originalLabel.className = 'mt-3 text-[10px] font-semibold text-slate-500';
        originalLabel.textContent = '原公式片段';
        const original = document.createElement('pre');
        original.className = 'mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-950 px-3 py-2 text-[11px] leading-5 text-slate-100';
        original.textContent = issue.source || '';

        const replacementLabel = document.createElement('label');
        replacementLabel.className = 'mt-3 block text-[10px] font-semibold text-slate-500';
        replacementLabel.textContent = issue.safe ? '建议修复（可修改）' : '修复后公式（请人工填写）';
        const replacement = document.createElement('textarea');
        replacement.className = 'mt-1 min-h-20 w-full resize-y rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-[11px] leading-5 text-slate-700 outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-500/20';
        replacement.spellcheck = false;
        replacement.value = issue.replacement !== null && issue.replacement !== undefined
            ? String(issue.replacement)
            : String(issue.source || '');
        replacement.dataset.formulaRepairIndex = String(index);
        const preview = document.createElement('div');
        preview.className = 'mt-2 min-h-10 overflow-x-auto rounded-lg border border-indigo-100 bg-indigo-50/50 px-3 py-2 text-xs text-slate-700';
        const previewLabel = document.createElement('div');
        previewLabel.className = 'mb-1 text-[10px] font-semibold text-indigo-600';
        previewLabel.textContent = '实时预览';
        replacement.addEventListener('input', () => {
            renderFormulaRepairPreview(preview, replacement.value);
            updateFormulaRepairButtons();
        });
        replacementLabel.appendChild(replacement);
        renderFormulaRepairPreview(preview, replacement.value);
        card.append(heading, message, originalLabel, original, replacementLabel, previewLabel, preview);
        list.appendChild(card);
    });
    updateFormulaRepairButtons();
}

function buildFormulaRepairTexts() {
    if (!formulaRepairState) return null;
    const replacements = { content: [], answer_markdown: [] };
    const list = document.getElementById('formulaRepairList');
    if (!list) return null;
    list.querySelectorAll('[data-formula-repair-index]').forEach(textarea => {
        const index = Number(textarea.dataset.formulaRepairIndex);
        const issue = formulaRepairState.issues[index];
        if (!issue || !Number.isInteger(issue.start) || !Number.isInteger(issue.end) || issue.start < 0) return;
        if (textarea.value === String(issue.source || '')) return;
        replacements[issue.field].push({
            start: issue.start,
            end: issue.end,
            replacement: textarea.value
        });
    });

    const result = {
        content: formulaRepairState.content,
        answer_markdown: formulaRepairState.answer_markdown
    };
    for (const field of ['content', 'answer_markdown']) {
        const edits = replacements[field].sort((left, right) => right.start - left.start);
        let previousStart = Number.POSITIVE_INFINITY;
        for (const edit of edits) {
            if (edit.end > previousStart) {
                throw new Error('修复片段发生重叠，请逐处处理公式');
            }
            result[field] = result[field].slice(0, edit.start)
                + edit.replacement
                + result[field].slice(edit.end);
            previousStart = edit.start;
        }
    }
    return { ...result, changed: replacements.content.length + replacements.answer_markdown.length > 0 };
}

function validateFormulaRepairCandidate(source) {
    if (typeof window.katex === 'undefined' || typeof window.katex.renderToString !== 'function') {
        throw new Error('KaTeX 尚未加载，暂时不能应用公式修复');
    }
    const value = String(source || '').trim();
    let latex = value;
    let displayMode = false;
    if (value.startsWith('$$') && value.endsWith('$$') && value.length >= 4) {
        latex = value.slice(2, -2);
        displayMode = true;
    } else if (value.startsWith('\\[') && value.endsWith('\\]')) {
        latex = value.slice(2, -2);
        displayMode = true;
    } else if (value.startsWith('\\(') && value.endsWith('\\)')) {
        latex = value.slice(2, -2);
    } else if (value.startsWith('$') && value.endsWith('$') && value.length >= 2) {
        latex = value.slice(1, -1);
    }
    try {
        window.katex.renderToString(latex, {
            displayMode,
            throwOnError: true,
            macros: {
                '\\fillin': '\\underline{\\hspace{1.5cm}}'
            }
        });
    } catch (error) {
        throw new Error(`修复后的公式仍无法渲染：${String(error && (error.rawMessage || error.message) || 'KaTeX 校验失败')}`);
    }
}

function updateFormulaRepairButtons() {
    const buttons = [
        document.getElementById('formulaRepairApplyBtn'),
        document.getElementById('formulaRepairSaveBtn')
    ];
    if (!formulaRepairState) {
        buttons.forEach(button => { if (button) button.disabled = true; });
        return;
    }
    try {
        const result = buildFormulaRepairTexts();
        buttons.forEach(button => { if (button) button.disabled = !result || !result.changed; });
    } catch (_) {
        buttons.forEach(button => { if (button) button.disabled = true; });
    }
}

async function applyFormulaRepair(saveAfter = false) {
    if (!formulaRepairState) return false;
    let repaired;
    try {
        repaired = buildFormulaRepairTexts();
    } catch (error) {
        showToast(error.message, 'error');
        return false;
    }
    if (!repaired || !repaired.changed) {
        showToast('请先修改至少一处公式', 'info');
        return false;
    }
    try {
        const list = document.getElementById('formulaRepairList');
        list.querySelectorAll('[data-formula-repair-index]').forEach(textarea => {
            const index = Number(textarea.dataset.formulaRepairIndex);
            const issue = formulaRepairState.issues[index];
            if (issue && textarea.value !== String(issue.source || '')) {
                validateFormulaRepairCandidate(textarea.value);
            }
        });
    } catch (error) {
        showToast(error.message, 'error');
        return false;
    }

    const questionId = formulaRepairState.questionId;
    if (!window.EditorState || Number(window.EditorState.questionId) !== questionId) {
        if (typeof window.checkAndSwitch !== 'function' || typeof window.selectQuestion !== 'function') {
            showToast('当前编辑器尚未准备好，请重新打开题目后再试', 'error');
            return false;
        }
        const loaded = await window.checkAndSwitch(() => window.selectQuestion({ id: questionId }));
        if (!loaded) return false;
    }
    if (!window.EditorState || Number(window.EditorState.questionId) !== questionId) {
        showToast('题目载入状态已变化，本次修复未应用', 'error');
        return false;
    }

    const contentInput = document.getElementById('editContent');
    const answerInput = document.getElementById('editAnswerMarkdown');
    if (!contentInput || !answerInput) return false;
    contentInput.value = repaired.content;
    answerInput.value = repaired.answer_markdown;
    if (typeof window.updateContentPreview === 'function') window.updateContentPreview();
    if (typeof window.updateAnswerPreview === 'function') window.updateAnswerPreview();

    closeFormulaRepair();
    showToast(saveAfter ? '公式修复已应用，正在保存题目…' : '公式修复已应用到编辑器，请核对后保存', 'success');
    if (saveAfter && typeof window.saveQuestion === 'function') {
        return Boolean(await window.saveQuestion());
    }
    return true;
}

async function ignoreFormulaError() {
    if (!formulaRepairState) return false;
    const button = document.getElementById('formulaRepairIgnoreBtn');
    if (button && button.disabled) return false;
    if (!confirm('确认本题公式实际正确，并从今后的公式错误筛选中移除？修改题干或解析后会自动恢复检查。')) {
        return false;
    }
    setFormulaRepairBusy(true, '正在保存人工确认…');
    try {
        const response = await fetch(`/api/questions/${formulaRepairState.questionId}/ignore-formula-error`, {
            method: 'POST'
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || data.message || '保存公式确认失败');
        formulaRepairState = null;
        closeFormulaRepair();
        showToast('已确认公式正确，今后不再提示', 'success');
        refreshFormatErrorResults();
        return true;
    } catch (error) {
        showToast(error.message || '保存公式确认失败', 'error');
        return false;
    } finally {
        setFormulaRepairBusy(false);
    }
}

async function openFormulaRepair(questionId) {
    const id = Number(questionId);
    const modal = document.getElementById('formulaRepairModal');
    const surface = modal && modal.querySelector('[data-modal-surface]');
    if (!modal || !Number.isSafeInteger(id) || id <= 0) return;
    formulaRepairState = null;
    setFormulaRepairBusy(true, '正在读取公式并进行 KaTeX 校验…');
    modal.classList.remove('hidden');
    requestAnimationFrame(() => {
        modal.classList.remove('opacity-0');
        if (surface) {
            surface.classList.remove('scale-95');
            surface.classList.add('scale-100');
        }
    });
    window.MathBankModal.open(modal, { onEscape: closeFormulaRepair });
    try {
        const response = await fetch(`/api/questions/${id}/formula_diagnostics`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '公式诊断失败');
        setFormulaRepairBusy(false);
        renderFormulaRepairDialog(data);
    } catch (error) {
        setFormulaRepairBusy(false);
        const list = document.getElementById('formulaRepairList');
        const status = document.getElementById('formulaRepairStatus');
        if (status) {
            status.className = 'rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs leading-5 text-rose-700';
            status.textContent = error.message || '公式诊断失败';
        }
        if (list) list.innerHTML = '<div class="py-10 text-center text-xs text-rose-600">无法完成诊断，请关闭后重试。</div>';
    }
}

window.openFormulaRepair = openFormulaRepair;
window.closeFormulaRepair = closeFormulaRepair;
window.applyFormulaRepair = applyFormulaRepair;
window.ignoreFormulaError = ignoreFormulaError;

        function initResizers() {
            const sidebar = document.getElementById('sidebarSection');
            const editor = document.getElementById('editorSection');
            const preview = document.getElementById('previewSection');
            const resizer1 = document.getElementById('resizer-1');
            const resizer2 = document.getElementById('resizer-2');
            const resizerV = document.getElementById('sidebar-resizer-v');
            const sidebarTopPanel = document.getElementById('sidebarTopPanel');
            const mainContainer = document.querySelector('main');

            let isResizingLeft = false;
            let isResizingRight = false;
            let isResizingV = false;

            resizer1.addEventListener('mousedown', function(e) {
                e.preventDefault();
                isResizingLeft = true;
                document.body.style.cursor = 'col-resize';
                document.body.classList.add('select-none');
            });

            resizer2.addEventListener('mousedown', function(e) {
                e.preventDefault();
                isResizingRight = true;
                document.body.style.cursor = 'col-resize';
                document.body.classList.add('select-none');
            });

            if (resizerV && sidebarTopPanel) {
                resizerV.addEventListener('mousedown', function(e) {
                    e.preventDefault();
                    isResizingV = true;
                    document.body.style.cursor = 'row-resize';
                    document.body.classList.add('select-none');
                });
            }

            document.addEventListener('mousemove', function(e) {
                if (!isResizingLeft && !isResizingRight && !isResizingV) return;

                const containerRect = mainContainer.getBoundingClientRect();

                if (isResizingLeft) {
                    let newWidth = e.clientX - containerRect.left;
                    if (newWidth < 45) {
                        newWidth = 0;
                        sidebar.style.width = '0px';
                        sidebar.style.minWidth = '0px';
                        sidebar.style.borderRightWidth = '0px';
                    } else {
                        sidebar.style.borderRightWidth = '1px';
                        if (newWidth > containerRect.width * 0.5) {
                            newWidth = containerRect.width * 0.5;
                        }
                        sidebar.style.width = newWidth + 'px';
                    }
                }

                if (isResizingRight) {
                    let newWidth = containerRect.right - e.clientX;
                    if (newWidth < 45) {
                        newWidth = 0;
                        preview.style.width = '0px';
                        preview.style.minWidth = '0px';
                        preview.style.borderLeftWidth = '0px';
                    } else {
                        preview.style.borderLeftWidth = '1px';
                        if (newWidth > containerRect.width * 0.5) {
                            newWidth = containerRect.width * 0.5;
                        }
                        preview.style.width = newWidth + 'px';
                    }
                }

                if (isResizingV && sidebar && sidebarTopPanel) {
                    const sidebarRect = sidebar.getBoundingClientRect();
                    let newHeight = e.clientY - sidebarRect.top;
                    const minHeight = 100;
                    const maxHeight = sidebarRect.height * 0.85;

                    if (newHeight < minHeight) {
                        newHeight = minHeight;
                    } else if (newHeight > maxHeight) {
                        newHeight = maxHeight;
                    }
                    sidebarTopPanel.style.height = newHeight + 'px';
                }
            });

            document.addEventListener('mouseup', function() {
                if (isResizingLeft || isResizingRight || isResizingV) {
                    isResizingLeft = false;
                    isResizingRight = false;
                    isResizingV = false;
                    document.body.style.cursor = '';
                    document.body.classList.remove('select-none');
                    window.dispatchEvent(new Event('resize'));
                }
            });
        }

        // Copy Original LaTeX content to Clipboard
        function copyPaperContent() {
            const text = document.getElementById('editContent').value;
            if (!text || !text.trim()) {
                showToast('题干内容为空，无法复制！', 'error');
                return;
            }
            navigator.clipboard.writeText(text).then(() => {
                const btn = document.getElementById('copyContentBtn');
                const originalHTML = btn.innerHTML;
                btn.innerHTML = `<i class="fa-solid fa-check text-green-500"></i><span class="text-[9px] font-bold text-green-500">已复制</span>`;
                showToast('题干 LaTeX 代码已成功复制！', 'success');
                setTimeout(() => {
                    btn.innerHTML = originalHTML;
                }, 2000);
            }).catch(err => {
                console.error('Failed to copy: ', err);
                showToast('复制失败，请手动选择复制。', 'error');
            });
        }

        function copyPaperAnalysis() {
            const text = document.getElementById('editAnswerMarkdown').value;
            if (!text || !text.trim()) {
                showToast('解析内容为空，无法复制！', 'error');
                return;
            }
            navigator.clipboard.writeText(text).then(() => {
                const btn = document.getElementById('copyAnalysisBtn');
                const originalHTML = btn.innerHTML;
                btn.innerHTML = `<i class="fa-solid fa-check text-green-500"></i><span class="text-[9px] font-bold text-green-500">已复制</span>`;
                showToast('答案解析 LaTeX 代码已成功复制！', 'success');
                setTimeout(() => {
                    btn.innerHTML = originalHTML;
                }, 2000);
            }).catch(err => {
                console.error('Failed to copy: ', err);
                showToast('复制失败，请手动选择复制。', 'error');
            });
        }

        // Save callbacks may arrive after the user has typed more text. Accepting
        // an explicit request snapshot keeps those later edits dirty instead of
        // accidentally treating the current DOM as the server-confirmed state.
        function backupEditorState(id = null, draftId = null, requestSnapshot = null) {
            const snapshot = requestSnapshot || {
                content: document.getElementById('editContent').value,
                answer_markdown: document.getElementById('editAnswerMarkdown').value,
                review: document.getElementById('editReview').value,
                question_type: document.getElementById('editQType').value,
                difficulty: document.getElementById('editDifficulty').value,
                expected_solve_rate: document.getElementById('editExpectedSolveRate')?.value || '',
                source: document.getElementById('editSource').value,
                category_compulsory: document.getElementById('editCompulsory').value,
                category_chapter: document.getElementById('editChapter').value,
                category_knowledge: document.getElementById('editKnowledge').value,
                knowledge_point_ids: JSON.stringify(typeof window.getSelectedKnowledgePointIds === 'function' ? window.getSelectedKnowledgePointIds() : []),
                related_question_id: document.getElementById('editRelatedQuestion').value,
                image_paths: JSON.stringify(uploadedImages),
                tikz_code: TikzState.contentAssets[0] ? TikzState.contentAssets[0].tikz_code : '',
                tikz_reference_image_path: TikzState.contentAssets[0]
                    ? (TikzState.contentAssets[0].reference_image_path || '')
                    : '',
                content_tikz_assets: JSON.stringify(TikzState.contentAssets),
                answer_tikz_assets: JSON.stringify(TikzState.answerAssets),
                figure_align: FigureLayoutState.align,
                figure_size: FigureLayoutState.size,
                figure_align_custom: FigureLayoutState.customAlign,
                tags: document.getElementById('editTags') ? document.getElementById('editTags').value : ''
            };
            originalQuestionState = {
                id: id,
                draftId: draftId,
                content: snapshot.content,
                answer_markdown: snapshot.answer_markdown,
                review: snapshot.review,
                question_type: snapshot.question_type,
                difficulty: snapshot.difficulty,
                expected_solve_rate: snapshot.expected_solve_rate || '',
                source: snapshot.source,
                category_compulsory: snapshot.category_compulsory,
                category_chapter: snapshot.category_chapter,
                category_knowledge: snapshot.category_knowledge,
                knowledge_point_ids: snapshot.knowledge_point_ids || '[]',
                related_question_id: snapshot.related_question_id || '',
                image_paths: snapshot.image_paths,
                tikz_code: snapshot.tikz_code || '',
                tikz_reference_image_path: snapshot.tikz_reference_image_path || '',
                content_tikz_assets: snapshot.content_tikz_assets || '[]',
                answer_tikz_assets: snapshot.answer_tikz_assets || '[]',
                figure_align: snapshot.figure_align || 'right',
                figure_size: snapshot.figure_size || 'auto',
                figure_align_custom: Boolean(snapshot.figure_align_custom),
                tags: snapshot.tags
            };
        }
        window.backupEditorState = backupEditorState;

        function commitEditorFigureLayoutBaseline(
            questionId,
            figureAlign,
            figureSize,
            figureAlignCustom = true
        ) {
            const normalizedId = Number(questionId);
            if (!originalQuestionState || !window.EditorState
                    || EditorState.questionId !== normalizedId
                    || Number(originalQuestionState.id) !== normalizedId) {
                return false;
            }
            if (!['right', 'bottom_left', 'center', 'bottom_right'].includes(figureAlign)) return false;
            if (!['auto', 'small', 'medium', 'large'].includes(figureSize)) return false;
            originalQuestionState.figure_align = figureAlign;
            originalQuestionState.figure_size = figureSize;
            originalQuestionState.figure_align_custom = Boolean(figureAlignCustom);
            return true;
        }
        window.commitEditorFigureLayoutBaseline = commitEditorFigureLayoutBaseline;

        function commitEditorKnowledgeBaseline(questionId, knowledge) {
            const normalizedId = Number(questionId);
            if (!originalQuestionState || !window.EditorState
                    || EditorState.questionId !== normalizedId
                    || Number(originalQuestionState.id) !== normalizedId
                    || !knowledge) {
                return false;
            }
            const ids = Array.isArray(knowledge.knowledge_point_ids)
                ? knowledge.knowledge_point_ids.map(value => String(value || '').trim()).filter(Boolean).slice(0, 4)
                : [];
            originalQuestionState.category_compulsory = String(knowledge.category_compulsory || '');
            originalQuestionState.category_chapter = String(knowledge.category_chapter || '');
            originalQuestionState.category_knowledge = String(knowledge.category_knowledge || '');
            originalQuestionState.knowledge_point_ids = JSON.stringify(ids);
            return true;
        }
        window.commitEditorKnowledgeBaseline = commitEditorKnowledgeBaseline;

        function reconcileEditorFigureLayout(questionId, confirmed, requested, succeeded) {
            const normalizedId = Number(questionId);
            if (!originalQuestionState || !window.EditorState || !window.FigureLayoutState
                    || EditorState.questionId !== normalizedId
                    || Number(originalQuestionState.id) !== normalizedId
                    || typeof FigureLayoutState.snapshot !== 'function') {
                return false;
            }
            const validAlign = value => ['right', 'bottom_left', 'center', 'bottom_right'].includes(value);
            const validSize = value => ['auto', 'small', 'medium', 'large'].includes(value);
            const confirmedAlign = confirmed && confirmed.figure_align;
            const confirmedSize = confirmed && confirmed.figure_size;
            const confirmedCustom = Boolean(confirmed && confirmed.figure_align_custom);
            const requestedAlign = requested && requested.figure_align;
            const requestedSize = requested && requested.figure_size;
            const requestedCustom = Boolean(requested && requested.figure_align_custom);
            if (!validAlign(confirmedAlign) || !validSize(confirmedSize)
                    || !validAlign(requestedAlign) || !validSize(requestedSize)) {
                return false;
            }

            const current = FigureLayoutState.snapshot();
            const baselineAlign = originalQuestionState.figure_align || 'right';
            const baselineSize = originalQuestionState.figure_size || 'auto';
            const baselineCustom = Boolean(originalQuestionState.figure_align_custom);
            const wasClean = current.figure_align === baselineAlign
                && current.figure_size === baselineSize
                && Boolean(current.figure_align_custom) === baselineCustom;
            const matchesRequested = current.figure_align === requestedAlign
                && current.figure_size === requestedSize
                && Boolean(current.figure_align_custom) === requestedCustom;

            if (succeeded) {
                originalQuestionState.figure_align = confirmedAlign;
                originalQuestionState.figure_size = confirmedSize;
                originalQuestionState.figure_align_custom = confirmedCustom;
                if (wasClean || matchesRequested) {
                    FigureLayoutState.setAlign(confirmedAlign);
                    FigureLayoutState.setSize(confirmedSize);
                    FigureLayoutState.setCustomAlign(confirmedCustom);
                }
            } else if (matchesRequested) {
                FigureLayoutState.setAlign(baselineAlign);
                FigureLayoutState.setSize(baselineSize);
                FigureLayoutState.setCustomAlign(baselineCustom);
            }
            return true;
        }
        window.reconcileEditorFigureLayout = reconcileEditorFigureLayout;

        function editorMatchesBackupSnapshot(snapshot) {
            if (!snapshot) return false;
            const currentContent = document.getElementById('editContent').value;
            const currentAnswer = document.getElementById('editAnswerMarkdown').value;
            const currentReview = document.getElementById('editReview').value;
            const currentType = document.getElementById('editQType').value;
            const currentDifficulty = document.getElementById('editDifficulty').value;
            const currentExpectedSolveRate = document.getElementById('editExpectedSolveRate')?.value || '';
            const currentSource = document.getElementById('editSource').value;
            const currentComp = document.getElementById('editCompulsory').value;
            const currentChap = document.getElementById('editChapter').value;
            const currentKnow = document.getElementById('editKnowledge').value;
            const currentKnowledgeIds = JSON.stringify(typeof window.getSelectedKnowledgePointIds === 'function' ? window.getSelectedKnowledgePointIds() : []);
            const currentRelatedQuestionId = document.getElementById('editRelatedQuestion').value;
            const currentImages = JSON.stringify(uploadedImages);
            const currentTikzCode = TikzState.contentAssets[0]
                ? TikzState.contentAssets[0].tikz_code
                : '';
            const currentTikzReferencePath = TikzState.contentAssets[0]
                ? (TikzState.contentAssets[0].reference_image_path || '')
                : '';
            const currentContentTikzAssets = JSON.stringify(TikzState.contentAssets);
            const currentAnswerTikzAssets = JSON.stringify(TikzState.answerAssets);
            const currentFigureAlign = FigureLayoutState.align;
            const currentFigureSize = FigureLayoutState.size;
            const currentFigureAlignCustom = FigureLayoutState.customAlign;
            const currentTags = document.getElementById('editTags') ? document.getElementById('editTags').value : '';

            return currentContent === snapshot.content &&
                   currentAnswer === snapshot.answer_markdown &&
                   currentReview === snapshot.review &&
                   currentType === snapshot.question_type &&
                   currentDifficulty === snapshot.difficulty &&
                   currentExpectedSolveRate === (snapshot.expected_solve_rate || '') &&
                   currentSource === snapshot.source &&
                   currentComp === snapshot.category_compulsory &&
                   currentChap === snapshot.category_chapter &&
                   currentKnow === snapshot.category_knowledge &&
                   currentKnowledgeIds === (snapshot.knowledge_point_ids || '[]') &&
                   currentRelatedQuestionId === (snapshot.related_question_id || '') &&
                   currentImages === snapshot.image_paths &&
                   currentTikzCode === (snapshot.tikz_code || '') &&
                   currentTikzReferencePath === (snapshot.tikz_reference_image_path || '') &&
                   currentContentTikzAssets === (snapshot.content_tikz_assets || '[]') &&
                   currentAnswerTikzAssets === (snapshot.answer_tikz_assets || '[]') &&
                   currentFigureAlign === (snapshot.figure_align || 'right') &&
                   currentFigureSize === (snapshot.figure_size || 'auto') &&
                   currentFigureAlignCustom === Boolean(snapshot.figure_align_custom) &&
                   currentTags === snapshot.tags;
        }
        window.editorMatchesBackupSnapshot = editorMatchesBackupSnapshot;

        // Helper to check if the current question has been modified from its original loaded state
        function isEditorModified() {
            if (!originalQuestionState) return false;
            return !editorMatchesBackupSnapshot(originalQuestionState);
        }
        window.isEditorModified = isEditorModified;

        // Custom Premium Confirmation Modal for Unsaved Changes (3 Options)
        function showUnsavedChangesModal() {
            return new Promise((resolve) => {
                const modalDiv = document.createElement('div');
                modalDiv.className = "fixed inset-0 bg-slate-900/60 backdrop-blur-sm z-50 flex items-center justify-center select-none";
                modalDiv.setAttribute('role', 'dialog');
                modalDiv.setAttribute('aria-modal', 'true');
                modalDiv.setAttribute('aria-labelledby', 'unsavedChangesModalTitle');
                modalDiv.innerHTML = `
                    <div class="bg-white rounded-2xl w-full max-w-sm shadow-2xl p-6 space-y-4 transform scale-100 transition-all border border-slate-100">
                        <div class="flex items-center space-x-2 pb-2 border-b">
                            <i class="fa-solid fa-circle-question text-brand-600 text-base animate-pulse"></i>
                            <h3 id="unsavedChangesModalTitle" class="font-bold text-sm text-slate-800">当前编辑内容有未保存的修改</h3>
                        </div>
                        <p class="text-xs text-slate-500 leading-relaxed">
                            您刚才编辑的题目尚未存入正式题库。请选择您希望如何处理这些修改？
                        </p>
                        <div class="flex flex-col space-y-2 pt-2">
                            <button id="saveToBankBtn" type="button" class="w-full px-4 py-2 bg-brand-600/80 hover:bg-brand-600 text-white rounded-xl font-semibold transition-all text-xs flex items-center justify-center space-x-1.5 backdrop-blur-sm border border-brand-500/20 shadow-sm">
                                <i class="fa-solid fa-cloud-arrow-up"></i>
                                <span>存入本地库 (正式题库)</span>
                            </button>
                            <button id="saveToDraftsBtn" type="button" class="w-full px-4 py-2 bg-emerald-50 hover:bg-emerald-100 text-emerald-700 rounded-xl font-semibold transition-all text-xs flex items-center justify-center space-x-1.5 active:scale-[0.98]">
                                <i class="fa-solid fa-box-archive"></i>
                                <span>暂存至草稿箱</span>
                            </button>
                            <button id="discardBtn" type="button" class="w-full px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-xl font-semibold transition-all text-xs flex items-center justify-center space-x-1.5 active:scale-[0.98]">
                                <i class="fa-solid fa-trash-can"></i>
                                <span>直接离开 (不保存)</span>
                            </button>
                        </div>
                        <div class="flex justify-end pt-2 border-t">
                            <button id="cancelBtn" type="button" class="px-4 py-1.5 border border-slate-300 rounded-xl text-slate-600 hover:bg-slate-50 transition-all text-[10px] font-medium">
                                返回编辑
                            </button>
                        </div>
                    </div>
                `;
                document.body.appendChild(modalDiv);

                const finish = (result) => {
                    window.MathBankModal.close(modalDiv);
                    if (modalDiv.isConnected) modalDiv.remove();
                    resolve(result);
                };
                window.MathBankModal.open(modalDiv, { onEscape: () => finish('cancel') });

                document.getElementById('saveToBankBtn').onclick = () => {
                    finish('bank');
                };

                document.getElementById('saveToDraftsBtn').onclick = () => {
                    finish('drafts');
                };

                document.getElementById('discardBtn').onclick = () => {
                    finish('discard');
                };

                document.getElementById('cancelBtn').onclick = () => {
                    finish('cancel');
                };
            });
        }

        // Custom Premium Confirmation Modal for Missing School Phase (Compulsory)
        function showMissingCompulsoryModal() {
            return new Promise((resolve) => {
                const modalDiv = document.createElement('div');
                modalDiv.className = "fixed inset-0 bg-slate-900/60 backdrop-blur-sm z-50 flex items-center justify-center select-none opacity-0 transition-opacity duration-300";
                modalDiv.setAttribute('role', 'dialog');
                modalDiv.setAttribute('aria-modal', 'true');
                modalDiv.setAttribute('aria-labelledby', 'missingClassificationModalTitle');
                modalDiv.innerHTML = `
                    <div class="bg-white rounded-2xl w-full max-w-md shadow-2xl p-6 space-y-4 transform scale-95 transition-all duration-300 border border-slate-100/55">
                        <div class="flex items-center space-x-2.5 pb-2.5 border-b border-slate-100">
                            <div class="w-8 h-8 rounded-xl bg-brand-50 flex items-center justify-center">
                                <i class="fa-solid fa-wand-magic-sparkles text-brand-600 text-sm animate-pulse"></i>
                            </div>
                            <div>
                                <h3 id="missingClassificationModalTitle" class="font-bold text-sm text-slate-800">题目分类信息不完整</h3>
                                <p class="text-[10px] text-slate-400">题库分类指引</p>
                            </div>
                        </div>
                        <p class="text-xs text-slate-500 leading-relaxed">
                             为了确保题目能够被精准定位和检索，每道题都需要确认一个<strong>末级知识点</strong>。您可以手动选择，也可以先让 AI 推荐后再人工确认。
                        </p>
                        <div class="flex flex-col space-y-2 pt-1">
                            <button id="manualCompulsoryBtn" type="button" class="w-full px-4 py-2.5 bg-slate-50 hover:bg-slate-100 active:scale-[0.99] text-slate-700 rounded-xl font-semibold transition-all text-xs flex items-center justify-center space-x-2 border border-slate-200/50">
                                <i class="fa-solid fa-pen-to-square text-slate-500"></i>
                                 <span>手动选择知识点</span>
                            </button>
                            <button id="autoSaveClassifyBtn" type="button" class="w-full px-4 py-2.5 bg-indigo-600 hover:bg-indigo-500 active:scale-[0.99] text-white rounded-xl font-bold transition-all text-xs flex items-center justify-center space-x-2 shadow-sm">
                                <i class="fa-solid fa-wand-magic-sparkles"></i>
                                <span>交给系统自动分析并定位</span>
                            </button>
                        </div>
                        <div class="flex justify-end pt-2 border-t border-slate-100">
                            <button id="cancelCompulsoryBtn" type="button" class="px-4 py-2 border border-slate-200 rounded-xl text-slate-500 hover:bg-slate-50 transition-all text-[11px] font-medium active:scale-[0.98]">
                                取消保存
                            </button>
                        </div>
                    </div>
                `;
                document.body.appendChild(modalDiv);

                // Add fade-in transition
                setTimeout(() => {
                    modalDiv.classList.remove('opacity-0');
                    modalDiv.querySelector('div').classList.remove('scale-95');
                    modalDiv.querySelector('div').classList.add('scale-100');
                }, 50);

                const closeModal = (result) => {
                    window.MathBankModal.close(modalDiv);
                    modalDiv.classList.add('opacity-0');
                    modalDiv.querySelector('div').classList.remove('scale-100');
                    modalDiv.querySelector('div').classList.add('scale-95');
                    setTimeout(() => {
                        document.body.removeChild(modalDiv);
                        resolve(result);
                    }, 300);
                };
                window.MathBankModal.open(modalDiv, { onEscape: () => closeModal('cancel') });

                document.getElementById('manualCompulsoryBtn').onclick = () => closeModal('manual');
                document.getElementById('autoSaveClassifyBtn').onclick = () => closeModal('ai');
                document.getElementById('cancelCompulsoryBtn').onclick = () => closeModal('cancel');
            });
        }

        // Check if editor has unsaved changes, show modal if needed, then run callback
        async function checkAndSwitch(actionCallback) {
            if (window.isQuestionSaveInFlight && window.isQuestionSaveInFlight()) {
                showToast('题目正在保存，请等待完成后再切换', 'info');
                return;
            }
            if (isEditorModified()) {
                const choice = await showUnsavedChangesModal();
                
                if (choice === 'bank') {
                    // Try to save to SQLite database
                    const saveSuccess = await saveQuestion();
                    if (saveSuccess) {
                        return await actionCallback();
                    }
                } else if (choice === 'drafts') {
                    // Save to Drafts Box in LocalStorage
                    saveCurrentToDrafts();
                    return await actionCallback();
                } else if (choice === 'discard') {
                    // Directly leave
                    return await actionCallback();
                } else {
                    // 'cancel' -> do nothing!
                }
            } else {
                return await actionCallback();
            }
            return false;
        }
        window.checkAndSwitch = checkAndSwitch;

        // ==========================================
        //         LOCALSTORAGE DRAFTS SYSTEM
        // ==========================================

        function getLocalStorageDrafts() {
            try {
                return JSON.parse(localStorage.getItem('mathbank_local_drafts')) || [];
            } catch(e) {
                return [];
            }
        }

        function setLocalStorageDrafts(drafts) {
            localStorage.setItem('mathbank_local_drafts', JSON.stringify(drafts));
        }

        function updateDraftCountBadge() {
            const drafts = getLocalStorageDrafts();
            const badge = document.getElementById('draftCount');
            if (badge) {
                badge.textContent = drafts.length;
            }
        }

        function saveCurrentToDrafts() {
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return false;
            }
            const content = document.getElementById('editContent').value;
            const qtype = document.getElementById('editQType').value;
            const compulsory = document.getElementById('editCompulsory').value;
            const chapter = document.getElementById('editChapter').value;
            const knowledge = document.getElementById('editKnowledge').value;
            const difficulty = document.getElementById('editDifficulty').value;
            const expectedSolveRate = document.getElementById('editExpectedSolveRate')?.value || '';
            const source = document.getElementById('editSource').value;
            const answerMarkdown = document.getElementById('editAnswerMarkdown').value;
            const review = document.getElementById('editReview').value;
            const tags = document.getElementById('editTags') ? document.getElementById('editTags').value.trim() : '';
            
            const draft = {
                id: EditorState.draftId || ('draft-' + Date.now()),
                content: content,
                question_type: qtype,
                category_compulsory: compulsory,
                category_chapter: chapter,
                category_knowledge: knowledge,
                knowledge_point_ids: JSON.stringify(typeof window.getSelectedKnowledgePointIds === 'function' ? window.getSelectedKnowledgePointIds() : []),
                difficulty: difficulty,
                expected_solve_rate: expectedSolveRate,
                source: source,
                answer_markdown: answerMarkdown,
                review: review,
                tags: tags,
                image_paths: Array.from(new Set([
                    ...uploadedImages,
                    ...(typeof uploadedAnswerImages !== 'undefined' ? uploadedAnswerImages : []),
                    ...TikzState.referencePaths()
                ])),
                tikz_code: TikzState.contentAssets[0]
                    ? TikzState.contentAssets[0].tikz_code
                    : '',
                tikz_reference_image_path: TikzState.contentAssets[0]
                    ? (TikzState.contentAssets[0].reference_image_path || '')
                    : '',
                content_tikz_assets: TikzState.contentAssets,
                answer_tikz_assets: TikzState.answerAssets,
                figure_align: FigureLayoutState.align,
                figure_size: FigureLayoutState.size,
                figure_align_custom: FigureLayoutState.customAlign,
                isDraft: true,
                updated_at: new Date().toISOString()
            };
            
            let drafts = getLocalStorageDrafts();
            const index = drafts.findIndex(d => d.id === draft.id);
            if (index > -1) {
                drafts[index] = draft;
            } else {
                drafts.unshift(draft);
            }
            
            setLocalStorageDrafts(drafts);
            EditorState.setDraftId(draft.id);
            
            // Backup the new draft state as the "original state" so the editor is no longer modified
            backupEditorState(null, draft.id);
            
            updateDraftCountBadge();
            showToast('已暂存至草稿箱！');
            
            // Reload drafts if active
            if (activeSidebarTab === 'drafts') {
                loadDrafts();
            }
        }

        function selectDraft(draft) {
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return;
            }
            if (typeof window.invalidatePendingQuestionDetailLoad === 'function') {
                window.invalidatePendingQuestionDetailLoad();
            }
            EditorState.useDraft(draft);
            
            // Populate form fields
            document.getElementById('editContent').value = draft.content || '';
            document.getElementById('editQType').value = draft.question_type || 'single_choice';
            document.getElementById('editDifficulty').value = draft.difficulty || 'level_3';
            if (document.getElementById('editExpectedSolveRate')) {
                document.getElementById('editExpectedSolveRate').value = draft.expected_solve_rate ?? '';
            }
            document.getElementById('editSource').value = draft.source || '';
            document.getElementById('editAnswerMarkdown').value = draft.answer_markdown || '';
            document.getElementById('editReview').value = draft.review || '';
            if (document.getElementById('editTags')) {
                document.getElementById('editTags').value = draft.tags || '';
            }
            
            // Load the saved path into the dynamic cascade.
            let draftKnowledgeIds = [];
            try { draftKnowledgeIds = JSON.parse(draft.knowledge_point_ids || '[]'); } catch (_error) { draftKnowledgeIds = []; }
            const draftPrimary = draftKnowledgeIds[0] || '';
            window.knowledgeSelection = {
                primaryId: draftPrimary,
                secondaryIds: draftKnowledgeIds.slice(1, 4)
            };
            populateCategoryDropdowns();
            
            // Load images
            const allDraftImages = Array.isArray(draft.image_paths)
                ? draft.image_paths.map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean)
                : [];
            uploadedAnswerImages = typeof window.collectAnswerImagePaths === 'function'
                ? window.collectAnswerImagePaths(draft.answer_markdown || '')
                : [];
            uploadedImages = allDraftImages.filter(path => !uploadedAnswerImages.includes(path));
            window.hydrateTikzState(draft);
            FigureLayoutState.hydrate(draft);
            const hiddenTikzReferencePaths = new Set(TikzState.referencePaths());
            uploadedImages = uploadedImages.filter(path => !hiddenTikzReferencePaths.has(path));
            renderIllustrationBadges();
            if (typeof window.renderAnswerImageBadges === 'function') {
                window.renderAnswerImageBadges();
            }
            if (typeof window.renderAnswerTikzAssets === 'function') {
                window.renderAnswerTikzAssets();
            }
            if (typeof window.renderContentTikzAssets === 'function') {
                window.renderContentTikzAssets();
            }
            
            // Update preview and side panels
            if (typeof window.updateContentPreview === 'function') {
                window.updateContentPreview();
            } else {
                document.getElementById('editContent').dispatchEvent(new Event('input'));
            }
            if (typeof window.updateAnswerPreview === 'function') {
                window.updateAnswerPreview();
            } else {
                document.getElementById('editAnswerMarkdown').dispatchEvent(new Event('input'));
            }
            if (typeof window.updateReviewPreview === 'function') {
                window.updateReviewPreview();
            } else {
                document.getElementById('editReview').dispatchEvent(new Event('input'));
            }
            renderEditorPaperMeta();
            
            document.getElementById('editorTitle').textContent = `编辑草稿 - 暂存中`;
            
            // Backup draft state
            backupEditorState(null, draft.id);
            
            // Active highlighting in sidebar drafts list
            if (activeSidebarTab === 'drafts') {
                highlightActiveDraftCard(draft.id);
            }
        }

        function highlightActiveDraftCard(id) {
            const cards = document.querySelectorAll('#questionsList > div');
            cards.forEach(c => {
                if (c.getAttribute('data-draft-id') === id) {
                    c.className = "p-3.5 mx-1.5 rounded-xl border glass-card bg-white cursor-pointer transition-all duration-200 shadow-md ring-2 ring-emerald-100 border-emerald-500 flex flex-col space-y-2 select-none group relative";
                } else {
                    c.className = "p-3.5 mx-1.5 rounded-xl border glass-card hover:bg-white cursor-pointer transition-all duration-200 shadow-sm flex flex-col space-y-2 select-none group relative border-slate-200";
                }
            });
        }

        function loadDrafts() {
            const qListContainer = document.getElementById('questionsList');
            const q = document.getElementById('searchInput').value.trim().toLowerCase();
            const qtype = document.getElementById('filterType').value;
            const difficulty = document.getElementById('filterDifficulty').value;
            const compulsory = document.getElementById('filterCompulsory').value;
            const chapter = document.getElementById('filterChapter').value;
            const source = document.getElementById('filterSource') ? document.getElementById('filterSource').value.trim().toLowerCase() : '';
            
            let drafts = getLocalStorageDrafts();
            
            // Filter by type
            if (qtype) {
                drafts = drafts.filter(item => item.question_type === qtype);
            }
            
            // Filter by difficulty
            if (difficulty) {
                drafts = drafts.filter(item => item.difficulty === difficulty);
            }
            
            // Filter by compulsory
            if (compulsory) {
                drafts = drafts.filter(item => item.category_compulsory === compulsory);
            }
            
            // Filter by chapter
            if (chapter) {
                drafts = drafts.filter(item => item.category_chapter === chapter);
            }
            
            // Filter by source
            if (source) {
                drafts = drafts.filter(item => (item.source || '').toLowerCase().includes(source));
            }
            
            // Search filter for drafts
            if (q) {
                const terms = q.split(/\s+/).filter(Boolean);
                drafts = drafts.filter(item => {
                    const searchableText = [
                        item.content,
                        item.source,
                        item.answer_markdown,
                        item.review,
                        item.tags,
                        item.category_compulsory,
                        item.category_chapter,
                        item.category_knowledge
                    ].map(value => String(value || '').toLowerCase());
                    return terms.every(term => searchableText.some(value => value.includes(term)));
                });
            }
            
            // Sort Drafts by time (updated_at)
            const sortOrder = document.getElementById('filterSort') ? document.getElementById('filterSort').value : 'desc';
            drafts.sort((a, b) => {
                let dateA = a.updated_at ? new Date(a.updated_at).getTime() : 0;
                let dateB = b.updated_at ? new Date(b.updated_at).getTime() : 0;
                
                if (!dateA && a.id && String(a.id).startsWith('draft-')) {
                    const parts = String(a.id).split('-');
                    if (parts.length > 1) {
                        dateA = parseInt(parts[1], 10) || 0;
                    }
                }
                if (!dateB && b.id && String(b.id).startsWith('draft-')) {
                    const parts = String(b.id).split('-');
                    if (parts.length > 1) {
                        dateB = parseInt(parts[1], 10) || 0;
                    }
                }
                
                if (dateA !== dateB) {
                    return sortOrder === 'asc' ? dateA - dateB : dateB - dateA;
                }
                return sortOrder === 'asc' ? String(a.id).localeCompare(String(b.id)) : String(b.id).localeCompare(String(a.id));
            });

            const totalItems = drafts.length;
            const totalPages = Math.ceil(totalItems / PAGE_LIMIT) || 1;
            if (currentDraftPage > totalPages) {
                currentDraftPage = totalPages;
            }
            if (currentDraftPage < 1) {
                currentDraftPage = 1;
            }
            
            qListContainer.innerHTML = '';
            
            if (totalItems === 0) {
                qListContainer.innerHTML = `
                    <div class="p-6 text-center text-slate-400 text-xs">
                        <i class="fa-solid fa-box-open text-2xl mb-1 text-slate-400"></i>
                        <p>草稿箱空空如也</p>
                    </div>`;
                renderSidebarPagination(0, 1, 'drafts');
                return;
            }
            
            const pageItems = drafts.slice((currentDraftPage - 1) * PAGE_LIMIT, currentDraftPage * PAGE_LIMIT);
            
            pageItems.forEach(item => {
                const difficultyBadge = getDifficultyBadge(item.difficulty);
                const typeText = getTypeText(item.question_type);
                
                const itemCard = document.createElement('div');
                itemCard.setAttribute('data-draft-id', item.id);
                
                const isActive = EditorState.draftId === item.id;
                itemCard.className = `p-3.5 mx-1.5 rounded-xl border glass-card hover:bg-white cursor-pointer transition-all duration-200 shadow-sm flex flex-col space-y-2 select-none group relative ${isActive ? 'border-emerald-500 bg-white ring-2 ring-emerald-100 shadow-md' : 'border-slate-200'}`;
                
                const cleanContent = parseMarkdownWithMath(item.content || '');
                
                let tagsHtml = '';
                if (item.tags) {
                    const tagList = item.tags.split(/[,，]+/).map(t => t.trim()).filter(t => t.length > 0);
                    if (tagList.length > 0) {
                        const displayTags = tagList.slice(0, 2);
                        const hiddenCount = tagList.length - 2;
                        
                        displayTags.forEach(tag => {
                            tagsHtml += `<span class="text-[9px] font-bold text-amber-600 bg-amber-50 border border-amber-300/60 px-1.5 py-0.5 rounded-full flex items-center space-x-0.5"><i class="fa-solid fa-tag text-[7px] text-amber-500 mr-0.5"></i><span class="max-w-[80px] truncate">${window.MathBankSafe.escapeText(tag)}</span></span>`;
                        });
                        
                        if (hiddenCount > 0) {
                            const fullTagsHtml = tagList.map(tag => `<span class="inline-flex items-center whitespace-nowrap"><i class="fa-solid fa-tag text-[7px] text-amber-500/80 mr-1"></i>${window.MathBankSafe.escapeText(tag)}</span>`).join('<span class="mx-1.5 text-amber-300/50">|</span>');
                            tagsHtml += `
                            <div class="relative flex items-center" onclick="event.stopPropagation()">
                                <span class="peer text-[9px] font-bold text-amber-600 bg-amber-100 border border-amber-300/60 px-1.5 py-0.5 rounded-full cursor-default flex items-center shadow-sm hover:bg-amber-200 transition-colors">+${hiddenCount}</span>
                                <div class="absolute top-full right-0 mt-1.5 w-max max-w-[220px] bg-amber-50 border border-amber-200/80 text-amber-800 text-[10px] px-2.5 py-1.5 rounded-lg shadow-md opacity-0 pointer-events-none peer-hover:opacity-100 transition-opacity duration-150 z-50 font-medium invisible peer-hover:visible">
                                    <div class="flex flex-wrap items-center leading-relaxed">
                                        ${fullTagsHtml}
                                    </div>
                                </div>
                            </div>`;
                        }
                    }
                }

                itemCard.innerHTML = `
                    <div class="flex items-start justify-between">
                        <span class="text-[10px] font-bold px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 shrink-0 mt-0.5">草稿 • ${window.MathBankSafe.escapeText(typeText)}</span>
                        <div class="flex items-center gap-1.5 justify-end flex-wrap flex-1 ml-2">
                            ${tagsHtml}
                            ${difficultyBadge}
                            <!-- Delete Button -->
                            <button type="button" aria-label="删除草稿" class="delete-draft-btn text-slate-400 hover:text-red-500 p-0.5 rounded hover:bg-slate-100 transition-all opacity-0 group-hover:opacity-100" title="删除草稿">
                                <i class="fa-solid fa-trash-can text-[10px]"></i>
                            </button>
                        </div>
                    </div>
                    <div class="text-xs text-slate-700 leading-relaxed font-medium line-clamp-2 card-formula-render">${cleanContent || '[未填题干]'}</div>
                    <div class="flex justify-between items-center text-[9px] text-slate-400 border-t pt-1.5">
                        <span class="truncate max-w-[120px] font-semibold text-emerald-600"><i class="fa-solid fa-box mr-0.5"></i>${window.MathBankSafe.escapeText(item.category_knowledge || item.category_chapter || '未分类')}</span>
                        <span class="font-mono text-slate-400">${window.MathBankSafe.escapeText(item.source ? item.source.substring(0, 12) : '草稿暂存')}</span>
                    </div>
                `;

                const deleteButton = itemCard.querySelector('.delete-draft-btn');
                if (deleteButton) {
                    deleteButton.addEventListener('click', (event) => {
                        event.stopPropagation();
                        deleteDraft(item.id);
                    });
                }
                
                // Render KaTeX inline for this card
                try {
                    renderWorkbenchMath(itemCard.querySelector('.card-formula-render'), {
                        delimiters: [
                            {left: '$$', right: '$$', display: false},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: false}
                        ],
                        throwOnError: false
                    });
                } catch(e) {
                    console.error('KaTeX sidebar rendering error: ', e);
                }
                
                itemCard.onclick = () => {
                    checkAndSwitch(() => selectDraft(item));
                };
                
                qListContainer.appendChild(itemCard);
            });
            
            renderSidebarPagination(totalItems, currentDraftPage, 'drafts');
        }

        function deleteDraft(id) {
            if (window.blockEditorSessionChangeWhileSaving && window.blockEditorSessionChangeWhileSaving()) {
                return;
            }
            if (confirm('确认要删除这篇草稿吗？')) {
                let drafts = getLocalStorageDrafts();
                drafts = drafts.filter(d => d.id !== id);
                setLocalStorageDrafts(drafts);
                
                showToast('草稿已删除！');
                updateDraftCountBadge();
                
                if (EditorState.draftId === id) {
                    // Reset current draft state
                    EditorState.clearDraft();
                    startNewQuestionWithoutPrompt();
                }
                
                if (activeSidebarTab === 'drafts') {
                    loadDrafts();
                }
            }
        }

        function openStatsModal() {
            const modal = document.getElementById('statsModal');
            const triggerButton = document.getElementById('statsOpenBtn');
            if (triggerButton && triggerButton.disabled) return;
            const triggerButtonContent = triggerButton ? triggerButton.innerHTML : '';
            if (triggerButton) {
                triggerButton.disabled = true;
                triggerButton.setAttribute('aria-busy', 'true');
                triggerButton.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin" aria-hidden="true"></i><span>加载统计</span>';
            }
            
            // 🟢 先拉取并渲染数据，让弹窗内部 DOM 完全静态就绪后再显示弹窗，完美消除毛玻璃背景下的二次重绘闪烁冲突
            fetch('/api/stats')
                .then(r => r.json())
                .then(data => {
                    if (data.status === 'success') {
                        globalStatsData = data;
                        
                        // Render total counters
                        document.getElementById('statsTotalCount').textContent = data.total_count;
                        const difficultyCounts = data.difficulty_counts || {};
                        ['level_1', 'level_2', 'level_3', 'level_4', 'level_5'].forEach((level, index) => {
                            const counter = document.getElementById(`statsLevel${index + 1}Count`);
                            if (counter) counter.textContent = Number(difficultyCounts[level]) || 0;
                        });
                        const unregradedCounter = document.getElementById('statsUnregradedCount');
                        if (unregradedCounter) unregradedCounter.textContent = Number(data.unregraded_difficulty_count) || 0;
                        
                        // Populate compulsory stages for stats query
                        populateStatsQueryCompulsory();
                        
                        // Set current local Year and Month
                        const now = new Date();
                        document.getElementById('statsYearSelect').value = now.getFullYear().toString();
                        document.getElementById('statsMonthSelect').value = (now.getMonth() + 1).toString();
                        
                        // Render increments calendar
                        renderStatsCalendar();
                        
                        // Reset query selections
                        document.getElementById('statsQueryCompulsory').value = '';
                        const chapSelect = document.getElementById('statsQueryChapter');
                        chapSelect.innerHTML = '<option value="">-- 先选择学段 --</option>';
                        chapSelect.disabled = true;
                        document.getElementById('statsQueryResultEmpty').classList.remove('hidden');
                        document.getElementById('statsQueryResultData').classList.add('hidden');
                        
                        // 数据和图表完全就绪，再顺滑滑入弹窗并淡化背景
                        document.body.classList.add('modal-active');
                        modal.classList.remove('hidden');
                        window.MathBankModal.open(modal, { onEscape: closeStatsModal });
                        setTimeout(() => {
                            modal.classList.remove('opacity-0');
                            modal.querySelector('div').classList.remove('scale-95');
                            modal.querySelector('div').classList.add('scale-100');
                        }, 50);
                    } else {
                        showToast('获取统计大屏数据失败: ' + data.message, 'error');
                    }
                })
                .catch(err => {
                    showToast('请求统计数据出错: ' + err, 'error');
                })
                .finally(() => {
                    if (!triggerButton) return;
                    triggerButton.disabled = false;
                    triggerButton.removeAttribute('aria-busy');
                    triggerButton.innerHTML = triggerButtonContent;
                });
        }

        function closeStatsModal() {
            const modal = document.getElementById('statsModal');
            window.MathBankModal.close(modal);
            document.body.classList.remove('modal-active');
            
            modal.classList.add('opacity-0');
            modal.querySelector('div').classList.remove('scale-100');
            modal.querySelector('div').classList.add('scale-95');
            setTimeout(() => {
                modal.classList.add('hidden');
            }, 300);
        }

        function populateStatsQueryCompulsory() {
            const compSelect = document.getElementById('statsQueryCompulsory');
            compSelect.innerHTML = '<option value="">-- 选择学段 --</option>';
            if (globalStatsData && globalStatsData.compulsory_chapter_counts) {
                Object.keys(globalStatsData.compulsory_chapter_counts).forEach(comp => {
                    compSelect.innerHTML += `<option value="${window.MathBankSafe.escapeAttribute(comp)}">${window.MathBankSafe.escapeText(comp)}</option>`;
                });
            }
        }

        function onStatsQueryCompulsoryChange() {
            const compVal = document.getElementById('statsQueryCompulsory').value;
            const chapSelect = document.getElementById('statsQueryChapter');
            
            chapSelect.innerHTML = '<option value="">-- 选择章节 --</option>';
            document.getElementById('statsQueryResultEmpty').classList.remove('hidden');
            document.getElementById('statsQueryResultData').classList.add('hidden');
            
            if (compVal && globalStatsData && globalStatsData.compulsory_chapter_counts[compVal]) {
                chapSelect.disabled = false;
                Object.keys(globalStatsData.compulsory_chapter_counts[compVal]).forEach(chap => {
                    chapSelect.innerHTML += `<option value="${window.MathBankSafe.escapeAttribute(chap)}">${window.MathBankSafe.escapeText(chap)}</option>`;
                });
            } else {
                chapSelect.disabled = true;
            }
        }

        async function onStatsQueryChapterChange() {
            const compVal = document.getElementById('statsQueryCompulsory').value;
            const chapVal = document.getElementById('statsQueryChapter').value;
            
            const emptyPanel = document.getElementById('statsQueryResultEmpty');
            const dataPanel = document.getElementById('statsQueryResultData');
            
            if (!compVal || !chapVal) {
                emptyPanel.classList.remove('hidden');
                dataPanel.classList.add('hidden');
                return;
            }
            
            emptyPanel.classList.add('hidden');
            dataPanel.classList.remove('hidden');
            
            // Get count for selected chapter
            const count = globalStatsData.compulsory_chapter_counts[compVal][chapVal] || 0;
            document.getElementById('statsQueryCount').textContent = count;
            
            // Query local questions list to get knowledge point distributions
            const params = new URLSearchParams();
            params.append('compulsory', compVal);
            params.append('chapter', chapVal);
            
            const listContainer = document.getElementById('statsQueryKnowledgeList');
            listContainer.innerHTML = '<div class="text-[10px] text-slate-400 py-4 text-center"><i class="fa-solid fa-spinner animate-spin mr-1"></i>正在计算知识点分布...</div>';
            
            try {
                const response = await fetch(`/api/questions?${params.toString()}`);
                const questions = await response.json();
                
                // Group by knowledge
                const knowStats = {};
                questions.forEach(q => {
                    const know = q.category_knowledge || '未细分知识点';
                    knowStats[know] = (knowStats[know] || 0) + 1;
                });
                
                listContainer.innerHTML = '';
                if (Object.keys(knowStats).length === 0) {
                    listContainer.innerHTML = '<div class="text-[10px] text-slate-500 text-center py-4">本章暂无细分知识点</div>';
                } else {
                    Object.entries(knowStats).forEach(([know, knCount]) => {
                        const pct = Math.round((knCount / count) * 100);
                        listContainer.innerHTML += `
                            <div class="space-y-1 bg-slate-50/70 dark:bg-slate-800/50 p-2 rounded-lg border border-slate-100 dark:border-slate-700/60">
                                <div class="flex justify-between items-center text-[10px] font-semibold text-slate-700 dark:text-slate-200">
                                    <span class="truncate pr-2">${window.MathBankSafe.escapeText(know)}</span>
                                    <span class="font-mono text-slate-600 dark:text-slate-400 text-[10px]">${knCount} 题 (${pct}%)</span>
                                </div>
                                <div class="w-full bg-slate-200 dark:bg-slate-700 h-1.5 rounded-full overflow-hidden">
                                    <div class="bg-brand-500 h-1.5 rounded-full" style="width: ${pct}%"></div>
                                </div>
                            </div>
                        `;
                    });
                }
            } catch (err) {
                listContainer.innerHTML = '<div class="text-[10px] text-red-500 py-4 text-center">加载失败</div>';
            }
        }

        function renderStatsCalendar() {
            const year = parseInt(document.getElementById('statsYearSelect').value);
            const month = parseInt(document.getElementById('statsMonthSelect').value);
            const grid = document.getElementById('statsCalendarGrid');
            
            grid.innerHTML = '';
            
            // Get first day of month (0 = Sunday, 6 = Saturday)
            const firstDayIndex = new Date(year, month - 1, 1).getDay();
            // Get total days in month
            const daysInMonth = new Date(year, month, 0).getDate();
            
            // Pre-fill empty days for previous month alignment
            for (let i = 0; i < firstDayIndex; i++) {
                const emptyCell = document.createElement('div');
                emptyCell.className = "bg-slate-100/30 dark:bg-slate-800/20 rounded-lg border border-transparent";
                grid.appendChild(emptyCell);
            }
            
            // Daily additions data
            const dailyAdds = (globalStatsData && globalStatsData.daily_adds) ? globalStatsData.daily_adds : {};
            
            // Generate cells
            for (let day = 1; day <= daysInMonth; day++) {
                const dayCell = document.createElement('div');
                
                // Format YYYY-MM-DD
                const mStr = String(month).padStart(2, '0');
                const dStr = String(day).padStart(2, '0');
                const dateStr = `${year}-${mStr}-${dStr}`;
                
                const count = dailyAdds[dateStr] || 0;
                
                const isToday = (new Date().getFullYear() === year && new Date().getMonth() + 1 === month && new Date().getDate() === day);
                
                if (count > 0) {
                    dayCell.className = `p-1 bg-rose-50/80 dark:bg-rose-500/15 border border-rose-200/60 dark:border-rose-500/30 hover:bg-rose-100/80 dark:hover:bg-rose-500/25 rounded-lg flex flex-col justify-between items-center transition-all shadow-sm cursor-help select-none ${isToday ? 'ring-2 ring-rose-400 dark:ring-rose-400' : ''}`;
                    dayCell.title = `当天最终录入：${count} 道题目`;
                    dayCell.innerHTML = `
                        <span class="text-[10px] font-bold text-rose-800 dark:text-rose-200 ${isToday ? 'bg-rose-200 dark:bg-rose-500/30 px-1 py-0.5 rounded-md' : ''}">${day}</span>
                        <span class="text-[10px] font-extrabold text-rose-600 dark:text-rose-400 font-mono animate-[bounce_1.5s_infinite]">+${count}</span>
                    `;
                } else {
                    dayCell.className = `p-1 bg-white dark:bg-slate-900/50 border border-slate-200/40 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/60 rounded-lg flex flex-col justify-start items-center transition-all select-none ${isToday ? 'ring-2 ring-brand-500 border-brand-200 dark:ring-brand-500' : ''}`;
                    dayCell.innerHTML = `
                        <span class="text-[10px] font-medium text-slate-600 dark:text-slate-300 ${isToday ? 'bg-brand-100 dark:bg-brand-900/60 text-brand-700 dark:text-brand-200 px-1 py-0.5 rounded-md font-bold' : ''}">${day}</span>
                    `;
                }
                
                grid.appendChild(dayCell);
            }
            
            // Fill remaining grid spaces to keep calendar layout perfect
            const totalCellsUsed = firstDayIndex + daysInMonth;
            const remainingCells = 42 - totalCellsUsed;
            if (remainingCells > 0 && remainingCells < 7) {
                const limit = totalCellsUsed <= 35 ? 35 : 42;
                const pad = limit - totalCellsUsed;
                for (let i = 0; i < pad; i++) {
                    const emptyCell = document.createElement('div');
                    emptyCell.className = "bg-slate-100/30 dark:bg-slate-800/20 rounded-lg border border-transparent";
                    grid.appendChild(emptyCell);
                }
            } else {
                for (let i = 0; i < remainingCells; i++) {
                    const emptyCell = document.createElement('div');
                    emptyCell.className = "bg-slate-100/30 dark:bg-slate-800/20 rounded-lg border border-transparent";
                    grid.appendChild(emptyCell);
                }
            }
        }

        function populateCategoryDropdowns() {
            const compSelect = document.getElementById('editCompulsory');
            const host = document.getElementById('editKnowledgeCascade');
            const secondaryHost = document.getElementById('editSecondaryKnowledgeCascade');
            if (!compSelect || !host || !secondaryHost || !window.knowledgeOutline) return;
            // 其他模块（保存、AI 分类、getSelectedKnowledgePointIds）直接读这个全局对象，
            // 必须在所有提前返回之前保证它是个对象。
            window.knowledgeSelection = window.knowledgeSelection || { primaryId: '', secondaryIds: [] };
            const systems = window.knowledgeOutline.systems || [];
            const nodes = window.knowledgeOutline.nodes || [];
            // api.js 初始化时 window.knowledgeOutline 是 { systems: [], leaf_points: [] } 这个
            // truthy 占位对象，而题目详情往往比 /api/knowledge-outline（1.6MB）先到。此时如果
            // 继续往下渲染，会得到一份空级联，syncPrimary 随即把刚回填的主知识点 id 覆盖成空串，
            // 等大纲数据到达后再调用本函数也拿不回原值（页面停留在"请选择知识点路径"）。
            // 因此数据没到位时整体跳过，保留 knowledgeSelection，等 loadCategories 完成后再渲染。
            if (!systems.length || !nodes.length) {
                // 给老师一个明确的"还在加载"信号，避免把空级联误当成"这题没打标签"。
                const pathEl = document.getElementById('editKnowledgePath');
                if (pathEl) pathEl.textContent = '大纲数据加载中，加载完成后会自动回填知识点…';
                return;
            }
            const nodeMap = new Map(nodes.map(node => [node.id, node]));
            const childrenOf = parentId => parentId
                ? nodes.filter(node => node.parent_id === parentId)
                : systems.map(system => nodeMap.get(system.id) || system);
            const nodeByPath = path => nodes.find(node => node.path_text === path);
            const htmlOptions = (items, label) => `<option value="">${label}</option>` + items.map(item =>
                `<option value="${window.MathBankSafe.escapeAttribute(item.id)}">${window.MathBankSafe.escapeText(item.title)}</option>`
            ).join('');

            window.knowledgeSelection = window.knowledgeSelection || { primaryId: '', secondaryIds: [] };
            compSelect.innerHTML = htmlOptions(childrenOf(''), '-- 选择大纲体系 --');
            const renderPath = (container, targetId, secondary = false) => {
                container.innerHTML = '';
                const target = nodeMap.get(targetId);
                const fullTargetPath = target ? target.path : [];
                const targetPath = target
                    ? (secondary ? target.path : target.path.slice(1))
                    : [];
                let parentId = secondary ? '' : compSelect.value;
                let level = secondary ? 0 : 1;
                if (!secondary && !parentId) return;
                while (true) {
                    const children = childrenOf(parentId);
                    if (!children.length) break;
                    const select = document.createElement('select');
                    select.className = secondary ? 'knowledge-secondary-select glass-select w-full px-2 py-1.5 rounded-lg text-[10px]' : 'knowledge-cascade-select glass-select w-full px-2.5 py-1.5 rounded-xl text-[10px]';
                    select.innerHTML = htmlOptions(children, `-- 第 ${level + 1} 级 --`);
                    const wanted = targetPath[level - (secondary ? 0 : 1)];
                    const prefixLength = secondary ? level + 1 : level + 1;
                    const targetNode = wanted ? nodeByPath(fullTargetPath.slice(0, prefixLength).join(' / ')) : null;
                    if (targetNode && children.some(item => item.id === targetNode.id)) select.value = targetNode.id;
                    const wrap = document.createElement('div');
                    const label = document.createElement('span'); label.className = 'block text-[9px] text-slate-400 mb-0.5'; label.textContent = `第 ${level + 1} 级`;
                    wrap.append(label, select); container.appendChild(wrap);
                    parentId = select.value;
                    level += 1;
                    if (!parentId) break;
                }
            };
            const syncPrimary = () => {
                const selected = Array.from(host.querySelectorAll('select')).map(select => select.value).filter(Boolean);
                window.knowledgeSelection.primaryId = selected[selected.length - 1] || compSelect.value || '';
                const node = nodeMap.get(window.knowledgeSelection.primaryId);
                const chapter = document.getElementById('editChapter'); if (chapter) chapter.value = node?.path?.[1] || '';
                const knowledge = document.getElementById('editKnowledge'); if (knowledge) knowledge.value = node?.path_text || '';
                const path = document.getElementById('editKnowledgePath'); if (path) path.textContent = node?.path_text || '请选择知识点路径';
            };
            const syncSecondary = () => {
                window.knowledgeSelection.secondaryIds = Array.from(secondaryHost.querySelectorAll('.knowledge-secondary-group')).map(group => {
                    const selected = Array.from(group.querySelectorAll('select')).map(select => select.value).filter(Boolean); return selected[selected.length - 1] || '';
                }).filter(Boolean).slice(0, 3);
            };
            const rebuildPrimary = () => { renderPath(host, window.knowledgeSelection.primaryId); syncPrimary(); };
            compSelect.onchange = () => { window.knowledgeSelection.primaryId = compSelect.value; rebuildPrimary(); };
            host.onchange = event => { renderPath(host, event.target.value); syncPrimary(); };
            const addSecondary = targetId => {
                if (secondaryHost.querySelectorAll('.knowledge-secondary-group').length >= 3) return;
                const group = document.createElement('div'); group.className = 'knowledge-secondary-group grid grid-cols-1 sm:grid-cols-4 gap-2 items-end';
                const pathTarget = nodeMap.get(targetId); let parentId = ''; let level = 0;
                while (true) {
                    const children = childrenOf(parentId); if (!children.length) break;
                    const select = document.createElement('select'); select.className = 'knowledge-secondary-select glass-select w-full px-2 py-1.5 rounded-lg text-[10px]'; select.innerHTML = htmlOptions(children, `-- 第 ${level + 1} 级 --`);
                    const wanted = pathTarget?.path?.[level]; const wantedNode = wanted ? nodeByPath(pathTarget.path.slice(0, level + 1).join(' / ')) : null; if (wantedNode) select.value = wantedNode.id;
                    const wrap = document.createElement('div'); const label = document.createElement('span'); label.className = 'block text-[9px] text-slate-400 mb-0.5'; label.textContent = `第 ${level + 1} 级`; wrap.append(label, select); group.appendChild(wrap); parentId = select.value; level += 1; if (!parentId) break;
                }
                const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'text-[10px] text-rose-500 h-8'; remove.textContent = '删除'; remove.onclick = () => { group.remove(); syncSecondary(); }; group.appendChild(remove);
                group.onchange = event => { const selects = Array.from(group.querySelectorAll('select')); const index = selects.indexOf(event.target); selects.slice(index + 1).forEach(select => select.closest('div')?.remove()); syncSecondary(); };
                secondaryHost.appendChild(group); syncSecondary();
            };
            const addButton = document.getElementById('addSecondaryKnowledgeBtn'); if (addButton) addButton.onclick = () => addSecondary('');
            const initialNode = nodeMap.get(window.knowledgeSelection.primaryId);
            const initialSystem = initialNode?.path?.[0];
            compSelect.value = systems.find(system => system.title === initialSystem)?.id || '';
            rebuildPrimary();
            secondaryHost.innerHTML = '';
            (window.knowledgeSelection.secondaryIds || []).slice(0, 3).forEach(id => addSecondary(id));
        }

        // Populate Categories in Filters
        function populateFilterDropdowns() {
            const compSelect = document.getElementById('filterCompulsory');
            const chapSelect = document.getElementById('filterChapter');
            
            if (!compSelect || !chapSelect) return;
            if (!categoryTree || typeof categoryTree !== 'object') {
                console.warn('[Security Shield] 分类数据未准备完毕，跳过过滤框分类级联填充');
                return;
            }
            
            compSelect.innerHTML = '<option value="">所有学段/必选修</option>';
            Object.keys(categoryTree).forEach(c => {
                compSelect.innerHTML += `<option value="${window.MathBankSafe.escapeAttribute(c)}">${window.MathBankSafe.escapeText(c)}</option>`;
            });
            
            compSelect.onchange = () => {
                const comp = compSelect.value;
                chapSelect.innerHTML = '<option value="">所有章节</option>';
                
                if (comp && categoryTree[comp]) {
                    chapSelect.classList.remove('hidden');
                    Object.keys(categoryTree[comp]).forEach(ch => {
                        chapSelect.innerHTML += `<option value="${window.MathBankSafe.escapeAttribute(ch)}">${window.MathBankSafe.escapeText(ch)}</option>`;
                    });
                } else {
                    chapSelect.classList.add('hidden');
                }
                
                // Reset page numbers
                currentBankPage = 1;
                currentDraftPage = 1;
                
                if (activeSidebarTab === 'bank') {
                    loadQuestions(); // Refilter
                } else {
                    loadDrafts(); // Refilter
                }
            };
            
            chapSelect.onchange = () => {
                // Reset page numbers
                currentBankPage = 1;
                currentDraftPage = 1;
                
                if (activeSidebarTab === 'bank') {
                    loadQuestions(); // Refilter
                } else {
                    loadDrafts(); // Refilter
                }
            };
        }

        // Load and List Saved Questions
        function loadQuestions(retryCount = 0) {
            const loadSequence = ++bankQuestionsLoadSequence;
            if (bankQuestionsRetryTimer) {
                clearTimeout(bankQuestionsRetryTimer);
                bankQuestionsRetryTimer = null;
            }
            if (bankQuestionsLoadController) {
                bankQuestionsLoadController.abort();
            }
            const requestController = typeof AbortController !== 'undefined'
                ? new AbortController()
                : null;
            bankQuestionsLoadController = requestController;

            const q = document.getElementById('searchInput').value;
            const qtype = document.getElementById('filterType').value;
            const difficulty = document.getElementById('filterDifficulty').value;
            const compulsory = document.getElementById('filterCompulsory').value;
            const chapter = document.getElementById('filterChapter').value;
            const source = document.getElementById('filterSource') ? document.getElementById('filterSource').value : '';
            const sortOrder = document.getElementById('filterSort') ? document.getElementById('filterSort').value : 'desc';
            const requestedPage = Math.max(1, currentBankPage);
            
            const params = new URLSearchParams();
            if (q) params.append('q', q);
            if (qtype) params.append('qtype', qtype);
            if (difficulty) params.append('difficulty', difficulty);
            if (compulsory) params.append('compulsory', compulsory);
            if (chapter) params.append('chapter', chapter);
            if (source) params.append('source', source);
            if (activeFormatErrorFilter) params.append('format_error', activeFormatErrorFilter);
            if (questionReportFilterActive) params.append('reported_error', 'open');
            if (issueReportFilterActive) params.append('issue_report', 'open');
            params.append('page', String(requestedPage));
            params.append('page_size', String(PAGE_LIMIT));
            params.append('sort', sortOrder === 'asc' ? 'asc' : 'desc');
            
            const qListContainer = document.getElementById('questionsList');
            if (!qListContainer) return;
            qListContainer.setAttribute('aria-busy', 'true');
            const fetchOptions = requestController ? { signal: requestController.signal } : undefined;
            
            fetch(`/api/questions?${params.toString()}`, fetchOptions)
                .then(r => {
                    if (!r.ok) {
                        throw new Error(`HTTP 状态码异常: ${r.status}`);
                    }
                    return r.json();
                })
                .then(payload => {
                    if (loadSequence !== bankQuestionsLoadSequence) return;
                    if (!payload || !Array.isArray(payload.items)) {
                        throw new Error('题库分页响应格式无效');
                    }

                    const questions = payload.items;
                    const parsedTotal = Number(payload.total);
                    const totalItems = Number.isFinite(parsedTotal) && parsedTotal >= 0 ? parsedTotal : 0;
                    const parsedTotalPages = Number(payload.total_pages);
                    const totalPages = Number.isFinite(parsedTotalPages) && parsedTotalPages > 0
                        ? parsedTotalPages
                        : Math.max(1, Math.ceil(totalItems / PAGE_LIMIT));
                    const parsedResponsePage = Number(payload.page);
                    const responsePage = Number.isFinite(parsedResponsePage) && parsedResponsePage > 0
                        ? parsedResponsePage
                        : requestedPage;

                    currentBankPage = Math.min(responsePage, totalPages);
                    updateFormatErrorFilterButton(activeFormatErrorFilter ? totalItems : null);
                    updateQuestionReportFilterButton(questionReportFilterActive ? totalItems : null);
                    updateIssueReportFilterButton(issueReportFilterActive ? totalItems : null);
                    qListContainer.innerHTML = '';
                    
                    if (totalItems === 0) {
                        qListContainer.innerHTML = `
                            <div class="p-6 text-center text-slate-400 text-xs">
                                <i class="fa-solid fa-box-open text-2xl mb-1 text-slate-400"></i>
                                <p>未找到匹配题目</p>
                            </div>`;
                        renderSidebarPagination(0, 1, 'bank');
                        return;
                    }
                    
                    questions.forEach(item => {
                        // Create card element
                        const difficultyBadge = getDifficultyBadge(item.difficulty);
                        const typeText = getTypeText(item.question_type);
                        const formatErrorBadges = (Array.isArray(item.format_errors) ? item.format_errors : [])
                            .map(code => {
                                const label = FORMAT_ERROR_LABELS[code] || '格式错误';
                                const evidence = Array.isArray(item.format_error_details)
                                    ? item.format_error_details.join('；')
                                    : label;
                                if (code === 'formula') {
                                    return `<button type="button" onclick="event.stopPropagation(); openFormulaRepair(${Number(item.id)})" class="text-[9px] font-bold text-red-700 bg-red-50 border border-red-200 px-1.5 py-0.5 rounded-full hover:bg-red-100 transition-colors" title="${window.MathBankSafe.escapeAttribute(evidence)}"><i class="fa-solid fa-wand-magic-sparkles mr-0.5"></i>${window.MathBankSafe.escapeText(label)}</button>`;
                                }
                                return `<span class="text-[9px] font-bold text-red-600 bg-red-50 border border-red-200 px-1.5 py-0.5 rounded-full" title="${window.MathBankSafe.escapeAttribute(evidence)}">${window.MathBankSafe.escapeText(label)}</span>`;
                            }).join('');
                        const questionReports = Array.isArray(item.question_reports) ? item.question_reports : [];
                        const questionReportBadges = questionReports.length
                            ? `<span class="text-[9px] font-bold text-rose-700 bg-rose-50 border border-rose-200 px-1.5 py-0.5 rounded-full" title="${window.MathBankSafe.escapeAttribute(`${questionReports.length} 条副本报错记录`)}"><i class="fa-solid fa-flag mr-0.5"></i>${questionReports.length} 条报错</span>`
                            : '';
                        const questionReportDetails = questionReports.length
                            ? `<div class="rounded-lg border border-rose-200/80 bg-rose-50/70 px-2.5 py-2 text-[10px] text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-200">
                                <div class="mb-1 flex items-center gap-1.5 font-bold"><i class="fa-solid fa-flag"></i><span>副本报错记录</span><span class="font-normal text-rose-500">（${questionReports.length} 条）</span></div>
                                <div class="space-y-1">${questionReports.slice(0, 3).map(report => {
                                    const type = QUESTION_REPORT_TYPE_LABELS[report && report.type] || '其他问题';
                                    const status = QUESTION_REPORT_STATUS_LABELS[report && report.status] || '待处理';
                                    const description = String(report && report.description || '').trim();
                                    const dismissButton = ['open', 'reviewing'].includes(String(report && report.status || ''))
                                        ? `<button type="button" data-dismiss-game-report="${window.MathBankSafe.escapeAttribute(report.reportId || '')}" data-report-revision="${Number(report.revision) || 0}" class="ml-2 text-[9px] font-semibold text-rose-700 underline underline-offset-2 hover:text-rose-900" title="设为已忽略并从待处理筛选中移除">移除标记</button>`
                                        : '';
                                    const resolveButton = ['open', 'reviewing'].includes(String(report && report.status || ''))
                                        ? `<button type="button" data-resolve-game-report="${window.MathBankSafe.escapeAttribute(report.reportId || '')}" data-report-revision="${Number(report.revision) || 0}" class="ml-2 text-[9px] font-semibold text-emerald-700 underline underline-offset-2 hover:text-emerald-900" title="确认报错属实并奖励学生">确认属实并奖励</button>`
                                        : '';
                                    return `<p class="flex flex-wrap items-center leading-4"><span class="font-semibold">${window.MathBankSafe.escapeText(type)}</span><span class="mx-1 text-rose-300">·</span><span>${window.MathBankSafe.escapeText(status)}</span>${description ? `<span class="mx-1 text-rose-300">：</span>${window.MathBankSafe.escapeText(description)}` : ''}${resolveButton}${dismissButton}</p>`;
                                }).join('')}</div>
                                ${questionReports.length > 3 ? `<p class="mt-1 text-rose-500">还有 ${questionReports.length - 3} 条报错记录</p>` : ''}
                            </div>`
                            : '';
                        const issueReports = Array.isArray(item.issue_reports) ? item.issue_reports : [];
                        const issueReportBadges = issueReports.length
                            ? `<span class="text-[9px] font-bold text-rose-700 bg-rose-50 border border-rose-200 px-1.5 py-0.5 rounded-full" title="${window.MathBankSafe.escapeAttribute(`${issueReports.length} 条打印报错记录`)}"><i class="fa-solid fa-print mr-0.5"></i>${issueReports.length} 条打印报错</span>`
                            : '';
                        const issueReportDetails = issueReports.length
                            ? `<div class="rounded-lg border border-rose-200/80 bg-rose-50/70 px-2.5 py-2 text-[10px] text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-200">
                                <div class="mb-1 flex items-center gap-1.5 font-bold"><i class="fa-solid fa-print"></i><span>打印报错记录</span><span class="font-normal text-rose-500">（${issueReports.length} 条）</span></div>
                                <div class="space-y-1">${issueReports.slice(0, 3).map(report => {
                                    const type = QUESTION_ISSUE_TYPE_LABELS[report && report.report_type] || '其他问题';
                                    const moduleLabel = QUESTION_ISSUE_MODULE_LABELS[report && report.module] || '其他模块';
                                    const status = QUESTION_ISSUE_STATUS_LABELS[report && report.status] || '待处理';
                                    const description = String(report && report.description || '').trim();
                                    const contextLabel = String(report && report.context_label || '').trim();
                                    const isOpen = String(report && report.status || '') === 'open';
                                    const fixButton = isOpen
                                        ? `<button type="button" data-resolve-issue-report="${window.MathBankSafe.escapeAttribute(report.report_id || '')}" data-issue-revision="${Number(report.revision) || 0}" class="ml-2 text-[9px] font-semibold text-emerald-700 underline underline-offset-2 hover:text-emerald-900" title="标记为已修复并从待处理筛选中移除">标记已修复</button>`
                                        : '';
                                    const dismissButton = isOpen
                                        ? `<button type="button" data-dismiss-issue-report="${window.MathBankSafe.escapeAttribute(report.report_id || '')}" data-issue-revision="${Number(report.revision) || 0}" class="ml-2 text-[9px] font-semibold text-rose-700 underline underline-offset-2 hover:text-rose-900" title="忽略该报错并从待处理筛选中移除">忽略</button>`
                                        : '';
                                    return `<p class="flex flex-wrap items-center leading-4"><span class="font-semibold">${window.MathBankSafe.escapeText(type)}</span><span class="mx-1 text-rose-300">·</span><span>${window.MathBankSafe.escapeText(moduleLabel)}</span>${contextLabel ? `<span class="mx-1 text-rose-300">·</span><span>${window.MathBankSafe.escapeText(contextLabel)}</span>` : ''}<span class="mx-1 text-rose-300">·</span><span>${window.MathBankSafe.escapeText(status)}</span>${description ? `<span class="mx-1 text-rose-300">：</span>${window.MathBankSafe.escapeText(description)}` : ''}${fixButton}${dismissButton}</p>`;
                                }).join('')}</div>
                                ${issueReports.length > 3 ? `<p class="mt-1 text-rose-500">还有 ${issueReports.length - 3} 条打印报错记录</p>` : ''}
                            </div>`
                            : '';
                        
                        const itemCard = document.createElement('div');
                        itemCard.className = `question-card p-3.5 mx-1.5 flex flex-col space-y-2 select-none group relative ${EditorState.questionId === item.id ? 'active' : ''}`;
                        itemCard.dataset.id = item.id;
                        
                        const cleanContent = parseMarkdownWithMath(item.content || '');
                        
                        let tagsHtml = '';
                        if (item.tags) {
                            const tagList = item.tags.split(/[,，]+/).map(t => t.trim()).filter(t => t.length > 0);
                            if (tagList.length > 0) {
                                const displayTags = tagList.slice(0, 2);
                                const hiddenCount = tagList.length - 2;
                                
                                displayTags.forEach(tag => {
                                    tagsHtml += `<span class="text-[9px] font-bold text-amber-600 bg-amber-50 border border-amber-300/60 px-1.5 py-0.5 rounded-full flex items-center space-x-0.5"><i class="fa-solid fa-tag text-[7px] text-amber-500 mr-0.5"></i><span class="max-w-[80px] truncate">${window.MathBankSafe.escapeText(tag)}</span></span>`;
                                });
                                
                                if (hiddenCount > 0) {
                                    const fullTagsHtml = tagList.map(tag => `<span class="inline-flex items-center whitespace-nowrap"><i class="fa-solid fa-tag text-[7px] text-amber-500/80 mr-1"></i>${window.MathBankSafe.escapeText(tag)}</span>`).join('<span class="mx-1.5 text-amber-300/50">|</span>');
                                    tagsHtml += `
                                    <div class="relative flex items-center" onclick="event.stopPropagation()">
                                        <span class="peer text-[9px] font-bold text-amber-600 bg-amber-100 border border-amber-300/60 px-1.5 py-0.5 rounded-full cursor-default flex items-center shadow-sm hover:bg-amber-200 transition-colors">+${hiddenCount}</span>
                                        <div class="absolute top-full right-0 mt-1.5 w-max max-w-[220px] bg-amber-50 border border-amber-200/80 text-amber-800 text-[10px] px-2.5 py-1.5 rounded-lg shadow-md opacity-0 pointer-events-none peer-hover:opacity-100 transition-opacity duration-150 z-50 font-medium invisible peer-hover:visible">
                                            <div class="flex flex-wrap items-center leading-relaxed">
                                                ${fullTagsHtml}
                                            </div>
                                        </div>
                                    </div>`;
                                }
                            }
                        }

                        const unreferencedImages = Array.isArray(item.unreferenced_images)
                            ? item.unreferenced_images
                            : [];
                        const unreferencedImageUrls = unreferencedImages
                            .map(path => window.MathBankSafe.safeImageUrl(path))
                            .filter(Boolean);
                        const unreferencedImagesHtml = unreferencedImageUrls.length
                            ? `<div class="flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-200/70 bg-amber-50/60 p-1.5" title="这些图片未在题干或解析中被引用；可能只是漏写“如图”或未内嵌，也可能是录题残留">
                                <span class="text-[9px] font-bold text-amber-700 shrink-0"><i class="fa-solid fa-image mr-0.5"></i>未引用 ${unreferencedImageUrls.length} 张</span>
                                ${unreferencedImageUrls.slice(0, 6).map(url => `<a href="${window.MathBankSafe.escapeAttribute(url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()" class="shrink-0"><img src="${window.MathBankSafe.escapeAttribute(url)}" alt="未引用配图" loading="lazy" class="h-11 w-auto max-w-[84px] object-contain rounded border border-amber-200 bg-white"></a>`).join('')}
                                ${unreferencedImageUrls.length > 6 ? `<span class="text-[9px] font-bold text-amber-600">+${unreferencedImageUrls.length - 6}</span>` : ''}
                            </div>`
                            : '';

                        itemCard.innerHTML = `
                            <div class="flex items-start justify-between">
                                <span class="text-[10px] font-bold px-2 py-0.5 rounded bg-slate-100 text-slate-500 shrink-0 mt-0.5">${window.MathBankSafe.escapeText(typeText)}</span>
                                <div class="flex items-center gap-1.5 justify-end flex-wrap flex-1 ml-2">
                                    ${formatErrorBadges}
                                    ${questionReportBadges}
                                    ${issueReportBadges}
                                    ${tagsHtml}
                                    ${difficultyBadge}
                                    <span class="text-[10px] font-extrabold px-1.5 py-0.5 rounded bg-brand-50 text-brand-600 shadow-sm">#${window.MathBankSafe.escapeText(item.seq_num)}</span>
                                    <!-- Delete Button -->
                                    <button type="button" aria-label="删除题目" onclick="event.stopPropagation(); deleteQuestion(${item.id})" class="text-slate-400 hover:text-red-500 p-0.5 rounded hover:bg-slate-100 transition-all opacity-0 group-hover:opacity-100" title="删除">
                                        <i class="fa-solid fa-trash-can text-[10px]"></i>
                                    </button>
                                </div>
                            </div>
                            <div class="text-xs text-slate-700 leading-relaxed font-medium line-clamp-2 card-formula-render">${cleanContent || '[空白题干]'}</div>
                            ${unreferencedImagesHtml}
                            ${questionReportDetails}
                            ${issueReportDetails}
                            <!-- Time Badge -->
                            <div class="text-[8px] text-slate-400/80 flex items-center space-x-1 py-0.5">
                                <i class="fa-regular fa-clock text-[8px]"></i>
                                <span>录入：${window.MathBankSafe.escapeText(formatChineseDate(item.created_at))}</span>
                            </div>
                            <div class="flex justify-between items-center text-[9px] text-slate-400 border-t pt-1.5">
                                <span class="truncate max-w-[120px] font-semibold"><i class="fa-solid fa-folder-open mr-0.5"></i>${window.MathBankSafe.escapeText(item.category_knowledge || item.category_chapter || '未分类')}</span>
                                <span class="font-mono text-slate-400">${window.MathBankSafe.escapeText(item.source ? item.source.substring(0, 12) : '本地录入')}</span>
                            </div>
                        `;

                        itemCard.querySelectorAll('[data-dismiss-game-report]').forEach(button => {
                            button.addEventListener('click', event => {
                                event.stopPropagation();
                                dismissQuestionGameReport(
                                    item.id,
                                    button.dataset.dismissGameReport,
                                    button.dataset.reportRevision,
                                    button
                                );
                            });
                        });
                        itemCard.querySelectorAll('[data-resolve-game-report]').forEach(button => {
                            button.addEventListener('click', event => {
                                event.stopPropagation();
                                resolveQuestionGameReport(
                                    button.dataset.resolveGameReport,
                                    button.dataset.reportRevision,
                                    button
                                );
                            });
                        });
                        itemCard.querySelectorAll('[data-resolve-issue-report]').forEach(button => {
                            button.addEventListener('click', event => {
                                event.stopPropagation();
                                updateQuestionIssueReport(
                                    button.dataset.resolveIssueReport,
                                    'fixed',
                                    button.dataset.issueRevision,
                                    button
                                );
                            });
                        });
                        itemCard.querySelectorAll('[data-dismiss-issue-report]').forEach(button => {
                            button.addEventListener('click', event => {
                                event.stopPropagation();
                                updateQuestionIssueReport(
                                    button.dataset.dismissIssueReport,
                                    'dismissed',
                                    button.dataset.issueRevision,
                                    button
                                );
                            });
                        });
                        
                        // Render KaTeX inline for this card
                        try {
                            renderWorkbenchMath(itemCard.querySelector('.card-formula-render'), {
                                delimiters: [
                                    {left: '$$', right: '$$', display: false},
                                    {left: '$', right: '$', display: false},
                                    {left: '\\(', right: '\\)', display: false},
                                    {left: '\\[', right: '\\]', display: false}
                                ],
                                throwOnError: false
                            });
                        } catch(e) {
                            console.error('KaTeX sidebar rendering error: ', e);
                        }
                        
                        itemCard.onclick = () => {
                            checkAndSwitch(() => selectQuestion(item));
                        };
                        
                        qListContainer.appendChild(itemCard);
                    });
                    
                    renderSidebarPagination(totalItems, currentBankPage, 'bank');
                })
                .catch(err => {
                    if ((err && err.name === 'AbortError') || loadSequence !== bankQuestionsLoadSequence) {
                        return;
                    }
                    console.error('加载题库列表发生异常:', err);
                    if (retryCount < 3) {
                        console.warn(`[Auto-Retry] 正在尝试第 ${retryCount + 1} 次自适应重新加载题库数据...`);
                        bankQuestionsRetryTimer = setTimeout(() => {
                            if (loadSequence === bankQuestionsLoadSequence) {
                                loadQuestions(retryCount + 1);
                            }
                        }, 1500);
                    } else {
                        qListContainer.innerHTML = `
                            <div class="p-6 text-center text-red-500 text-xs">
                                <i class="fa-solid fa-triangle-exclamation text-2xl mb-1 text-red-400"></i>
                                <p class="font-semibold">获取题库列表失败</p>
                                <p class="text-[10px] text-slate-500 mt-0.5 mb-2.5">后台服务正在启动或连接超时</p>
                                <button onclick="loadQuestions()" class="px-3.5 py-1.5 bg-red-50 hover:bg-red-100 text-red-600 font-bold rounded-xl transition-all border border-red-200 hover:scale-95 text-[10px] inline-flex items-center space-x-1 cursor-pointer">
                                    <i class="fa-solid fa-arrows-rotate"></i><span>重新加载</span>
                                </button>
                            </div>`;
                        renderSidebarPagination(0, 1, 'bank');
                        showToast('系统正在连接或初始化后台，加载题库失败，请稍后刷新重试', 'error');
                    }
                })
                .finally(() => {
                    if (loadSequence !== bankQuestionsLoadSequence) return;
                    qListContainer.removeAttribute('aria-busy');
                    if (bankQuestionsLoadController === requestController) {
                        bankQuestionsLoadController = null;
                    }
                });
        }

        // ==========================================
        //       SIDEBAR PAGINATION SYSTEM HELPERS
        // ==========================================
        function renderSidebarPagination(totalItems, currentPage, tabType) {
            const container = document.getElementById('sidebarPagination');
            if (!container) return;
            
            if (totalItems === 0) {
                container.innerHTML = '';
                container.style.display = 'none';
                return;
            }
            container.style.display = 'flex';
            
            const totalPages = Math.ceil(totalItems / PAGE_LIMIT) || 1;
            
            // Build pages array with sliding window folding
            let pages = [];
            if (totalPages <= 5) {
                for (let i = 1; i <= totalPages; i++) {
                    pages.push(i);
                }
            } else {
                pages.push(1);
                
                let start = Math.max(2, currentPage - 1);
                let end = Math.min(totalPages - 1, currentPage + 1);
                
                if (currentPage <= 3) {
                    end = 4;
                }
                if (currentPage >= totalPages - 2) {
                    start = totalPages - 3;
                }
                
                if (start > 2) {
                    pages.push('...');
                }
                
                for (let i = start; i <= end; i++) {
                    pages.push(i);
                }
                
                if (end < totalPages - 1) {
                    pages.push('...');
                }
                
                pages.push(totalPages);
            }
            
            let pagesHtml = '';
            pages.forEach(p => {
                if (p === '...') {
                    pagesHtml += `<span class="pagination-ellipsis">...</span>`;
                } else {
                    pagesHtml += `<button class="pagination-btn ${p === currentPage ? 'active' : ''}" onclick="goToSidebarPage(${p}, '${tabType}')">${p}</button>`;
                }
            });
            
            container.innerHTML = `
                <div class="flex items-center justify-between text-[10px] text-slate-400 font-semibold px-0.5">
                    <span>共 ${totalItems} 题 / ${totalPages} 页</span>
                    <div class="flex items-center space-x-1">
                        <span>跳转至</span>
                        <input type="number" min="1" max="${totalPages}" value="${currentPage}" class="pagination-jump-input" onkeydown="if(event.key==='Enter') jumpToSidebarPage(this.value, ${totalPages}, '${tabType}')">
                        <span>页</span>
                    </div>
                </div>
                <div class="sidebar-pagination-controls flex items-center justify-center space-x-1">
                    <button class="pagination-btn pagination-btn-nav" ${currentPage === 1 ? 'disabled' : ''} onclick="goToSidebarPage(${currentPage - 1}, '${tabType}')">
                        <i class="fa-solid fa-chevron-left text-[9px] mr-0.5"></i>上一页
                    </button>
                    ${pagesHtml}
                    <button class="pagination-btn pagination-btn-nav" ${currentPage === totalPages ? 'disabled' : ''} onclick="goToSidebarPage(${currentPage + 1}, '${tabType}')">
                        下一页<i class="fa-solid fa-chevron-right text-[9px] ml-0.5"></i>
                    </button>
                </div>
            `;
        }
        
        function goToSidebarPage(page, tabType) {
            if (tabType === 'bank') {
                currentBankPage = page;
                loadQuestions();
            } else {
                currentDraftPage = page;
                loadDrafts();
            }
            // Scroll questionsList back to top gently
            const qListContainer = document.getElementById('questionsList');
            if (qListContainer) {
                qListContainer.scrollTo({ top: 0, behavior: 'smooth' });
                // Desktop rails scroll with the document now; after a page jump
                // bring the refreshed first card back into view instead of
                // leaving the page parked at the bottom pagination bar.
                if (window.innerWidth > 768) {
                    const scroller = document.scrollingElement || document.documentElement;
                    const listTop = qListContainer.getBoundingClientRect().top + (scroller ? scroller.scrollTop : 0);
                    if (scroller && scroller.scrollTop > listTop + 8) {
                        window.scrollTo({ top: Math.max(0, listTop - 64), behavior: 'smooth' });
                    }
                }
            }
        }
        
        function jumpToSidebarPage(value, maxPage, tabType) {
            let page = parseInt(value, 10);
            if (isNaN(page)) return;
            if (page < 1) page = 1;
            if (page > maxPage) page = maxPage;
            goToSidebarPage(page, tabType);
        }

        // Expose to global scope for inline onclick handlers
        window.renderSidebarPagination = renderSidebarPagination;
        window.goToSidebarPage = goToSidebarPage;
        window.jumpToSidebarPage = jumpToSidebarPage;

        // Format ISO Date string to Chinese local datetime: xxxx年xx月xx日xx时xx分
        function escapeEditorMetaText(value) {
            return window.MathBankSafe.escapeText(value);
        }

        function renderEditorPaperMeta() {
            const badges = document.getElementById('paperBadges');
            const sourceEl = document.getElementById('paperFooterSource');
            const editQType = document.getElementById('editQType');
            const editDifficulty = document.getElementById('editDifficulty');
            const editSource = document.getElementById('editSource');
            const editTags = document.getElementById('editTags');

            if (!badges || !sourceEl || !editQType || !editDifficulty || !editSource) {
                return;
            }

            const seqBadge = EditorState.seqNum != null
                ? `<span class="text-[10px] font-bold px-2 py-0.5 rounded-md bg-slate-100 text-slate-700">编号：#${escapeEditorMetaText(EditorState.seqNum)}</span>`
                : '<span class="text-[10px] font-bold px-2 py-0.5 rounded-md bg-slate-200 text-slate-500">编号：新题目</span>';

            const createdAtBadge = EditorState.createdAt
                ? `<span class="text-[10px] font-bold px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 inline-flex items-center"><i class="fa-regular fa-clock mr-1"></i>录入于：${escapeEditorMetaText(formatChineseDate(EditorState.createdAt))}</span>`
                : '';

            let paperTagsHtml = '';
            const tagsVal = editTags ? editTags.value.trim() : '';
            if (tagsVal) {
                const tagList = tagsVal.split(/[,，]+/).map(tag => tag.trim()).filter(tag => tag.length > 0);
                tagList.forEach(tag => {
                    paperTagsHtml += `<span class="text-[10px] font-bold px-2 py-0.5 rounded-md bg-amber-50 text-amber-600 border border-amber-300/60 flex items-center space-x-0.5"><i class="fa-solid fa-tag text-[8px] text-amber-500 mr-1"></i>${escapeEditorMetaText(tag)}</span>`;
                });
            }

            const diffColor = (typeof getDifficultyColor === 'function')
                ? getDifficultyColor(editDifficulty.value)
                : 'bg-indigo-50 text-indigo-700';

            badges.innerHTML = `
                ${seqBadge}
                <span class="text-[10px] font-bold px-2 py-0.5 rounded-md bg-brand-50 text-brand-700">题型：${escapeEditorMetaText(getTypeText(editQType.value))}</span>
                <span class="text-[10px] font-bold px-2 py-0.5 rounded-md ${diffColor}">难度：${escapeEditorMetaText(getDifficultyText(editDifficulty.value))}</span>
                ${createdAtBadge}
                ${paperTagsHtml}
            `;
            sourceEl.textContent = `来源: ${editSource.value || '本地教研录入'}`;
        }
        window.renderEditorPaperMeta = renderEditorPaperMeta;

        // 选项栅格列数自适应也由 static/js/question-render.js 统一提供
        const adaptChoicesGridLayout = window.QuestionRender.adaptChoicesGridLayout;
        window.adaptChoicesGridLayout = adaptChoicesGridLayout;

        function setupAnswerFindReplace(textarea) {
            const toggleButton = document.getElementById('toggleAnswerFindReplaceBtn');
            const panel = document.getElementById('answerFindReplacePanel');
            const findInput = document.getElementById('answerFindInput');
            const replaceInput = document.getElementById('answerReplaceInput');
            const status = document.getElementById('answerFindReplaceStatus');
            const previousButton = document.getElementById('answerFindPreviousBtn');
            const nextButton = document.getElementById('answerFindNextBtn');
            const replaceButton = document.getElementById('answerReplaceCurrentBtn');
            const replaceAllButton = document.getElementById('answerReplaceAllBtn');
            if (!textarea || !toggleButton || !panel || !findInput || panel.dataset.initialized === 'true') return;
            panel.dataset.initialized = 'true';

            function getMatches(term) {
                const matches = [];
                if (!term) return matches;
                const value = textarea.value;
                let fromIndex = 0;
                while (fromIndex <= value.length) {
                    const index = value.indexOf(term, fromIndex);
                    if (index === -1) break;
                    matches.push(index);
                    fromIndex = index + term.length;
                }
                return matches;
            }

            function updateStatus(message) {
                const term = findInput.value;
                const matches = getMatches(term);
                const selectionStart = textarea.selectionStart;
                const currentIndex = matches.indexOf(selectionStart);
                if (message) {
                    status.textContent = message;
                } else if (!term) {
                    status.textContent = '输入查找内容';
                } else if (!matches.length) {
                    status.textContent = '没有找到匹配内容';
                } else if (currentIndex !== -1 && textarea.selectionEnd - selectionStart === term.length) {
                    status.textContent = `第 ${currentIndex + 1} / ${matches.length} 处`;
                } else {
                    status.textContent = `找到 ${matches.length} 处`;
                }
                previousButton.disabled = matches.length === 0;
                nextButton.disabled = matches.length === 0;
                replaceButton.disabled = matches.length === 0;
                replaceAllButton.disabled = matches.length === 0;
            }

            function selectMatch(direction) {
                const term = findInput.value;
                const matches = getMatches(term);
                if (!matches.length) {
                    updateStatus();
                    return;
                }
                let targetIndex;
                if (direction > 0) {
                    const currentStart = textarea.selectionStart;
                    const currentIsMatch = textarea.selectionEnd - currentStart === term.length
                        && textarea.value.slice(currentStart, textarea.selectionEnd) === term;
                    const searchFrom = currentIsMatch ? currentStart + term.length : textarea.selectionEnd;
                    targetIndex = matches.find(index => index >= searchFrom);
                    if (targetIndex === undefined) targetIndex = matches[0];
                } else {
                    const currentStart = textarea.selectionStart;
                    targetIndex = matches.filter(index => index < currentStart).pop();
                    if (targetIndex === undefined) targetIndex = matches[matches.length - 1];
                }
                textarea.focus();
                textarea.setSelectionRange(targetIndex, targetIndex + term.length);
                updateStatus();
            }

            function applyInputChange(message) {
                textarea.dispatchEvent(new Event('input', { bubbles: true }));
                updateStatus(message);
            }

            toggleButton.addEventListener('click', () => {
                const shouldOpen = panel.classList.contains('hidden');
                panel.classList.toggle('hidden', !shouldOpen);
                toggleButton.setAttribute('aria-expanded', shouldOpen ? 'true' : 'false');
                if (shouldOpen) findInput.focus();
            });
            findInput.addEventListener('input', () => updateStatus());
            findInput.addEventListener('keydown', event => {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    selectMatch(event.shiftKey ? -1 : 1);
                } else if (event.key === 'Escape') {
                    panel.classList.add('hidden');
                    toggleButton.setAttribute('aria-expanded', 'false');
                    textarea.focus();
                }
            });
            replaceInput.addEventListener('keydown', event => {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    replaceButton.click();
                }
            });
            previousButton.addEventListener('click', () => selectMatch(-1));
            nextButton.addEventListener('click', () => selectMatch(1));
            replaceButton.addEventListener('click', () => {
                const term = findInput.value;
                if (!term) return;
                const start = textarea.selectionStart;
                const end = textarea.selectionEnd;
                if (end - start !== term.length || textarea.value.slice(start, end) !== term) {
                    selectMatch(1);
                    updateStatus('已定位匹配项，再点“替换”执行替换');
                    return;
                }
                textarea.setRangeText(replaceInput.value, start, end, 'end');
                applyInputChange('已替换 1 处');
            });
            replaceAllButton.addEventListener('click', () => {
                const term = findInput.value;
                if (!term) return;
                const matches = getMatches(term);
                if (!matches.length) {
                    updateStatus();
                    return;
                }
                const updatedValue = textarea.value.split(term).join(replaceInput.value);
                if (updatedValue !== textarea.value) {
                    textarea.value = updatedValue;
                    textarea.setSelectionRange(0, 0);
                    applyInputChange(`已全部替换 ${matches.length} 处`);
                } else {
                    updateStatus(`匹配 ${matches.length} 处，文本未发生变化`);
                }
            });
            textarea.addEventListener('click', () => updateStatus());
            textarea.addEventListener('keyup', () => updateStatus());
            textarea.addEventListener('keydown', event => {
                if (event.key === 'F3') {
                    event.preventDefault();
                    selectMatch(event.shiftKey ? -1 : 1);
                    return;
                }
                if ((event.ctrlKey || event.metaKey) && ['f', 'h'].includes(event.key.toLowerCase())) {
                    event.preventDefault();
                    panel.classList.remove('hidden');
                    toggleButton.setAttribute('aria-expanded', 'true');
                    const targetInput = event.key.toLowerCase() === 'h' ? replaceInput : findInput;
                    targetInput.focus();
                    targetInput.select();
                    updateStatus();
                }
            });
        }

        function setupRealtimePreviews() {
            const editContent = document.getElementById('editContent');
            const editAnswer = document.getElementById('editAnswerMarkdown');
            setupAnswerFindReplace(editAnswer);

            const updateContentPreview = () => {
                const text = editContent.value;
                if (typeof window.updateIllustrationActions === 'function') {
                    window.updateIllustrationActions();
                }
                const previewContainer = document.getElementById('contentPreview');
                const paperContainer = document.getElementById('paperContent');
                
                if (!text.trim() && !uploadedImages.length) {
                    previewContainer.innerHTML = '<p class="text-slate-400 italic">在左侧框中输入，此处将实时展示最终排版效果...</p>';
                    paperContainer.innerHTML = '<p class="text-slate-400 italic text-center py-10">输入题干内容后，此处将展示实时试卷排版效果。</p>';
                    return;
                }
                
                const preparedHtml = renderQuestionPreviewContent(previewContainer, text);
                renderQuestionPreviewContent(paperContainer, text, { preparedHtml: preparedHtml });
                // Some legacy/imported questions keep the image in image_paths
                // without embedding its URL in the Markdown. Preserve those
                // registrations and show them in the editor preview just as the
                // paper module does, without rewriting the authored text.
                const contentImageUrls = new Set();
                for (const match of text.matchAll(/!\[.*?\]\(([^)]+)\)/g)) {
                    const safeUrl = window.MathBankSafe.safeImageUrl(match[1]);
                    if (safeUrl) contentImageUrls.add(safeUrl);
                }
                const supplementalImages = (Array.isArray(uploadedImages) ? uploadedImages : [])
                    .map(path => window.MathBankSafe.safeImageUrl(path))
                    .filter(path => path && !contentImageUrls.has(path));
                let supplementalMarkdown = '';
                if (supplementalImages.length) {
                    supplementalMarkdown = supplementalImages.map(path => `![](${path})`).join('\n');
                    const supplementalHtml = parseMarkdownWithMath(supplementalMarkdown);
                    [previewContainer, paperContainer].forEach(container => {
                        if (container) container.insertAdjacentHTML('beforeend', supplementalHtml);
                    });
                }
                if (typeof window.applyEditorFigureLayoutPreview === 'function') {
                    [previewContainer, paperContainer].forEach(container => {
                        window.applyEditorFigureLayoutPreview(container, text);
                        if (supplementalMarkdown) {
                            window.applyEditorFigureLayoutPreview(container, supplementalMarkdown);
                        }
                    });
                }
            };

            const updateAnswerPreview = () => {
                // Automatically synchronize answer image badges on manual or programmatic text changes
                if (typeof syncAnswerImagesFromMarkdown === 'function') {
                    syncAnswerImagesFromMarkdown();
                }
                const text = editAnswer.value;
                const previewContainer = document.getElementById('answerPreview');
                const paperContainer = document.getElementById('paperAnalysisContent');
                
                if (!text.trim()) {
                    previewContainer.innerHTML = '<p class="text-slate-400 italic">在左侧输入解析内容，此处将实时展示极其精美的 LaTeX 排版...</p>';
                    paperContainer.innerHTML = '<p class="text-slate-400 italic">暂无解析内容。</p>';
                    return;
                }
                
                let html = parseMarkdownWithMath(text);
                previewContainer.innerHTML = html;
                paperContainer.innerHTML = html;
                
                try {
                    renderWorkbenchMath(previewContainer, {
                        delimiters: [
                            {left: '$$', right: '$$', display: true},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: true}
                        ],
                        throwOnError: false
                    });
                    renderWorkbenchMath(paperContainer, {
                        delimiters: [
                            {left: '$$', right: '$$', display: true},
                            {left: '$', right: '$', display: false},
                            {left: '\\(', right: '\\)', display: false},
                            {left: '\\[', right: '\\]', display: true}
                        ],
                        throwOnError: false
                    });
                } catch(e) {
                    console.error(e);
                }
            };
            
            // Attach inputs
            editContent.addEventListener('input', debounce(updateContentPreview, 250));
            editAnswer.addEventListener('input', debounce(updateAnswerPreview, 250));
            
            const editReview = document.getElementById('editReview');
            const updateReviewPreview = () => {
                const text = editReview.value;
                const wrapper = document.getElementById('paperReviewWrapper');
                const content = document.getElementById('paperReviewContent');
                
                if (!text.trim()) {
                    if (wrapper) wrapper.classList.add('hidden');
                    if (content) content.innerHTML = '';
                    return;
                }
                
                if (wrapper) wrapper.classList.remove('hidden');
                let html = parseMarkdownWithMath(text);
                if (content) content.innerHTML = html;
                
                try {
                    if (content) {
                        renderWorkbenchMath(content, {
                            delimiters: [
                                {left: '$$', right: '$$', display: true},
                                {left: '$', right: '$', display: false},
                                {left: '\\(', right: '\\)', display: false},
                                {left: '\\[', right: '\\]', display: true}
                            ],
                            throwOnError: false
                        });
                    }
                } catch(e) {
                    console.error('KaTeX review rendering error: ', e);
                }
            };
            editReview.addEventListener('input', debounce(updateReviewPreview, 250));
            
            // Expose update preview functions to global scope to allow synchronous direct updates when loading questions/drafts
            window.updateContentPreview = updateContentPreview;
            window.updateAnswerPreview = updateAnswerPreview;
            window.updateReviewPreview = updateReviewPreview;
            
            // Keep all editor metadata preview updates on one rendering path.
            const editQType = document.getElementById('editQType');
            const editDifficulty = document.getElementById('editDifficulty');
            const editSource = document.getElementById('editSource');
            const editTags = document.getElementById('editTags');

            editQType.addEventListener('change', () => {
                renderEditorPaperMeta();
                if (typeof window.updateIllustrationActions === 'function') {
                    window.updateIllustrationActions();
                }
            });
            editDifficulty.addEventListener('change', renderEditorPaperMeta);
            editSource.addEventListener('input', renderEditorPaperMeta);
            if (editTags) editTags.addEventListener('input', renderEditorPaperMeta);
            
            // Initial render of meta badges
            renderEditorPaperMeta();
        }

        // 公式/选项/表格预处理已抽到 static/js/question-render.js，模块一与模块二、
        // 讲义页面共用同一份实现（不要再在这里定义第二套）。
        const cleanChoiceStemParentheses = window.QuestionRender.cleanChoiceStemParentheses;
        const preprocessFormulaForKaTeX = window.QuestionRender.preprocessFormulaForKaTeX;
        const parseMarkdownWithMath = window.QuestionRender.parseMarkdownWithMath;
        window.cleanChoiceStemParentheses = cleanChoiceStemParentheses;
        window.preprocessFormulaForKaTeX = preprocessFormulaForKaTeX;
        window.parseMarkdownWithMath = parseMarkdownWithMath;

        function renderQuestionPreviewContent(container, text, options = {}) {
            if (!container) return;
            const settings = options && typeof options === 'object' ? options : {};
            const includeImages = settings.includeImages !== false;
            let sourceText = String(text || '');
            if (includeImages && Array.isArray(settings.imagePaths)) {
                const registeredImageUrls = Array.from(new Set(settings.imagePaths
                    .map(path => window.MathBankSafe.safeImageUrl(path))
                    .filter(Boolean)));
                sourceText = sourceText.replace(/\\includegraphics(?:\[[^\]]*\])?\{([^{}]+)\}/g, (match, rawPath) => {
                    const normalizedPath = String(rawPath || '').trim().replace(/\\/g, '/');
                    const filename = normalizedPath.split('/').pop();
                    const safeUrl = window.MathBankSafe.safeImageUrl(normalizedPath)
                        || registeredImageUrls.find(path => path.split('/').pop().toLowerCase() === filename.toLowerCase());
                    return safeUrl ? `![](${safeUrl})` : match;
                });
                const referencedImageUrls = new Set();
                for (const match of sourceText.matchAll(/!\[[^\]\n]*\]\(([^)]+)\)/g)) {
                    const safeUrl = window.MathBankSafe.safeImageUrl(match[1]);
                    if (safeUrl) referencedImageUrls.add(safeUrl);
                }
                for (const match of sourceText.matchAll(/<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>/gi)) {
                    const safeUrl = window.MathBankSafe.safeImageUrl(match[1]);
                    if (safeUrl) referencedImageUrls.add(safeUrl);
                }
                const supplementalImageUrls = registeredImageUrls.filter((safeUrl) => {
                    return !referencedImageUrls.has(safeUrl);
                });
                if (supplementalImageUrls.length) {
                    const supplementalMarkdown = supplementalImageUrls.map(path => `![](${path})`).join('\n');
                    sourceText = sourceText.trim()
                        ? `${sourceText}\n\n${supplementalMarkdown}`
                        : supplementalMarkdown;
                }
            }
            let preparedHtml;
            if (typeof settings.preparedHtml === 'string') {
                preparedHtml = window.MathBankSafe.sanitizeRichHtml(settings.preparedHtml);
                if (!includeImages) {
                    preparedHtml = preparedHtml.replace(/<img\b[^>]*>/gi, '');
                }
            } else {
                let source = sourceText;
                if (!includeImages) {
                    source = source
                        .replace(/!\[[^\]\n]*\]\(\s*(?:<[^>\n]*>|[^\s)]+)(?:\s+(?:"[^"\n]*"|'[^'\n]*'))?\s*\)/gi, '')
                        .replace(/<img\b[^>]*>/gi, '');
                }
                preparedHtml = parseMarkdownWithMath(source);
            }
            container.innerHTML = preparedHtml;
            try {
                renderWorkbenchMath(container, {
                    delimiters: [
                        {left: '$$', right: '$$', display: true},
                        {left: '$', right: '$', display: false},
                        {left: '\\(', right: '\\)', display: false},
                        {left: '\\[', right: '\\]', display: true}
                    ],
                    throwOnError: false
                });
            } catch (error) {
                console.error('KaTeX question preview rendering error: ', error);
            }
            adaptChoicesGridLayout(container);
            return preparedHtml;
        }
        window.renderQuestionPreviewContent = renderQuestionPreviewContent;

        // Format raw OCR questions by detecting choice options and introducing nice line breaks
        function formatQuestionContent(text) {
            if (!text) return "";
            
            // Strip the LaTeX negative space command "\!" and thin space "\," which are cluttering
            let formatted = text.replace(/\\!/g, '').replace(/\\,/g, '');
            
            // 1. Check if it is actually a choice question with options A, B, C, D
            const hasA = /[\s,，、]*\bA(?:[\.\s、，．]+|\b|\))/i.test(formatted);
            const hasB = /[\s,，、]*\bB(?:[\.\s、，．]+|\b|\))/i.test(formatted);
            const hasC = /[\s,，、]*\bC(?:[\.\s、，．]+|\b|\))/i.test(formatted);
            const hasD = /[\s,，、]*\bD(?:[\.\s、，．]+|\b|\))/i.test(formatted);
            const isChoiceQuestion = hasA && hasB && hasC && hasD;
            
            // Protect math blocks from being replaced, and clean up formula-level exclamation noise
            const parts = formatted.split(/(\$\$[\s\S]*?\$\$|\$[^\$]+?\$)/g);
            for (let i = 0; i < parts.length; i++) {
                // If it is a math block (odd indices in split result)
                if (i % 2 === 1) {
                    // 1. Remove all Chinese full-width exclamation marks "！" inside math
                    parts[i] = parts[i].replace(/！/g, '');
                    // 2. Remove all standalone half-width exclamation marks "!" not preceded by numbers or letters
                    parts[i] = parts[i].replace(/(^|[^0-9a-zA-Z\)\}\]])!/g, '$1');
                    // 3. Remove any remaining negative spacing "\!" just in case
                    parts[i] = parts[i].replace(/\\!/g, '');
                    // 4. Remove all LaTeX thin spaces "\,"
                    parts[i] = parts[i].replace(/\\,/g, '');
                } else {
                    // Only modify non-math blocks (even indices in split result)
                    if (isChoiceQuestion) {
                        // Replace option labels with clean newlines and normalized format
                        parts[i] = parts[i]
                            .replace(/[\s,，、]*\b([A-D])(?:[\.\s、，．]+)(?!\$)/g, '\n\n$1. ')
                            .replace(/[\s,，、]*\(([A-D])\)(?!\$)/g, '\n\n($1) ')
                            .replace(/[\s,，、]*（([A-D])）(?!\$)/g, '\n\n($1) ');
                    }
                }
            }
            formatted = parts.join('');
            
            // Clean up any leading/trailing duplicate newlines
            formatted = formatted.replace(/\n{3,}/g, '\n\n').trim();
            
            return formatted;
        }

        // 🟢 智能心跳循环：每 15 秒向后台发送一次轻量级心跳
        // 只要题库页面（有任意标签页）处于打开状态，后台的 1 小时闲置自杀机制就不会被触发
        setInterval(() => {
            fetch('/api/heartbeat', { method: 'POST' }).catch(() => {});
        }, 15000);
