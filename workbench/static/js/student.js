/* Module 3: student-specific practice planning and review workbench. */
(function () {
    'use strict';
    let students = [];
    let selectedStudent = window.__selectedStudent = null;
    let outline = null;
    let candidatePage = 1;
    let candidatePages = 1;
    let candidateCache = [];
    let replacementPickerIndex = null;
    let activeDraft = null;
    let selectedDraftIds = new Set();
    let studentSelectionRequest = 0;
    let weakPointEditId = null;
    let activeWrongAnalytics = null;
    let wrongBookRequest = 0;
    let studentK12SearchRequest = 0;
    let studentK12SearchTimer = null;
    let studentCustomFlat = [];
    let studentCustomIds = new Set();
    let studentCustomLoaded = false;
    let studentCustomSearch = '';

    const $ = (id) => document.getElementById(id);
    const tokenHeaders = () => ({ 'X-Local-Token': localStorage.getItem('local_token') || '' });
    const esc = (value) => window.MathBankSafe ? MathBankSafe.escapeText(value) : String(value || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[c]));
    const notify = (message, type) => { if (typeof showToast === 'function') showToast(message, type); };

    const studentQuestionTypeLabels = {
        single_choice: '单选题',
        multi_choice: '多选题',
        fill_in_blank: '填空题',
        detailed_answer: '解答题'
    };
    const studentDifficultyLabels = {
        level_1: '容易',
        level_2: '较易',
        level_3: '中等',
        level_4: '较难',
        level_5: '困难',
        basic: '旧标签：基础（待重评）',
        medium: '旧标签：中等（待重评）',
        advanced: '旧标签：压轴（待重评）'
    };
    const studentDifficultyTones = {
        level_1: 'emerald', level_2: 'teal', level_3: 'sky', level_4: 'amber', level_5: 'rose',
        basic: 'amber', medium: 'amber', advanced: 'amber'
    };
    const studentDifficultyLevels = [
        ['level_1', 'studentDifficultyLevel1'],
        ['level_2', 'studentDifficultyLevel2'],
        ['level_3', 'studentDifficultyLevel3'],
        ['level_4', 'studentDifficultyLevel4'],
        ['level_5', 'studentDifficultyLevel5']
    ];
    const studentBadgeClasses = {
        violet: 'bg-violet-100 text-violet-700 border border-violet-200/80 dark:bg-violet-900/70 dark:text-violet-200 dark:border-violet-500/30',
        emerald: 'bg-emerald-100 text-emerald-700 border border-emerald-200/80 dark:bg-emerald-900/70 dark:text-emerald-200 dark:border-emerald-500/30',
        teal: 'bg-teal-100 text-teal-700 border border-teal-200/80 dark:bg-teal-900/70 dark:text-teal-200 dark:border-teal-500/30',
        sky: 'bg-sky-100 text-sky-700 border border-sky-200/80 dark:bg-sky-900/70 dark:text-sky-200 dark:border-sky-500/30',
        rose: 'bg-rose-100 text-rose-700 border border-rose-200/80 dark:bg-rose-900/70 dark:text-rose-200 dark:border-rose-500/30',
        slate: 'bg-slate-100 text-slate-600 border border-slate-200/80 dark:bg-slate-700/70 dark:text-slate-300 dark:border-slate-600/60',
        amber: 'bg-amber-100 text-amber-700 border border-amber-200/80 dark:bg-amber-900/70 dark:text-amber-200 dark:border-amber-500/30'
    };

    function studentBadge(text, tone = 'slate') {
        return `<span class="inline-flex items-center rounded-lg px-2 py-0.5 text-[10px] font-semibold ${studentBadgeClasses[tone] || studentBadgeClasses.slate}">${esc(text)}</span>`;
    }

    function studentQuestionBadges(question, questionId = '') {
        if (!question) return '';
        const type = studentQuestionTypeLabels[question.question_type] || question.question_type;
        const difficulty = studentDifficultyLabels[question.difficulty] || question.difficulty;
        const parts = [];
        if (type) parts.push(studentBadge(type, 'violet'));
        if (difficulty) parts.push(studentBadge(difficulty, studentDifficultyTones[question.difficulty] || 'slate'));
        if (question.category_compulsory) parts.push(studentBadge(question.category_compulsory));
        if (question.category_chapter) parts.push(studentBadge(question.category_chapter));
        if (question.usage_count !== undefined) parts.push(studentBadge(`引用 ${Number(question.usage_count) || 0} 次`));
        if (questionId) parts.unshift(`<span class="text-xs font-bold text-slate-700 dark:text-slate-100">#${esc(questionId)}</span>`);
        return parts.join('');
    }

    function hasFormatIssueTag(question) {
        return Boolean(question?.format_issue_marked)
            || String(question?.tags || '').split(/[,，]+/).some((tag) => tag.trim() === '格式有问题');
    }

    // Module 3 uses summary payloads, which never contain the full answer. The
    // answer is fetched on demand from the question detail endpoint (same
    // pattern as the module 2 question bank) so large draft/candidate lists stay
    // small and every reveal renders through the shared Markdown + KaTeX
    // pipeline instead of showing raw formula source.
    const studentAnswerCache = new Map();
    const studentAnswerExpanded = new Set();
    const studentAnswerLoading = new Set();
    const studentAnswerErrors = new Map();
    // Wrong-question records keep a frozen answer/explanation snapshot from the
    // published package. It is only used when the source question can no longer
    // be loaded (deleted or unavailable), so the shared preview keeps showing
    // the current bank answer whenever the question still exists.
    const studentAnswerFallbacks = new Map();

    function studentAnswerHasAnswer(question) {
        if (!question || typeof question !== 'object') return true;
        if (Object.prototype.hasOwnProperty.call(question, 'has_answer')) return Boolean(question.has_answer);
        return true;
    }

    function studentAnswerToggleMarkup(questionId, question) {
        const id = Number(questionId);
        if (!id) return '';
        const hasAnswer = studentAnswerHasAnswer(question);
        return `<button type="button" data-student-answer-toggle="${id}" data-has-answer="${hasAnswer ? '1' : '0'}" aria-expanded="false" class="glass-btn rounded-lg px-2 py-1 text-[10px]"></button>`;
    }

    function studentAnswerPanelMarkup(questionId) {
        const id = Number(questionId);
        if (!id) return '';
        return `<div data-student-answer-panel="${id}" class="mt-2 hidden rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-700 dark:bg-slate-800"></div>`;
    }

    function applyStudentAnswerButtonState(button, questionId) {
        if (!button) return;
        const id = Number(questionId);
        const loading = studentAnswerLoading.has(id);
        const expanded = studentAnswerExpanded.has(id);
        const hasAnswer = button.dataset.hasAnswer !== '0';
        const label = loading ? '加载中' : (expanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'));
        const icon = loading ? 'fa-spinner fa-spin' : (expanded ? 'fa-eye-slash' : 'fa-eye');
        button.disabled = loading || (!hasAnswer && !expanded);
        button.setAttribute('aria-expanded', expanded ? 'true' : 'false');
        button.title = loading ? '正在读取答案与解析' : (expanded ? '收起答案与解析' : (hasAnswer ? '查看本题答案与解析' : '本题暂无答案'));
        button.innerHTML = `<i class="fa-solid ${icon} mr-1" aria-hidden="true"></i><span>${label}</span>`;
    }

    function syncStudentAnswerButtons(questionId) {
        const id = Number(questionId);
        if (!id) return;
        document.querySelectorAll(`[data-student-answer-toggle="${id}"]`).forEach((button) => {
            applyStudentAnswerButtonState(button, id);
        });
    }

    function paintStudentAnswerPanels(questionId) {
        const id = Number(questionId);
        if (!id) return;
        const expanded = studentAnswerExpanded.has(id);
        document.querySelectorAll(`[data-student-answer-panel="${id}"]`).forEach((panel) => {
            panel.classList.toggle('hidden', !expanded);
            if (!expanded) return;
            const entry = studentAnswerCache.get(id);
            const error = studentAnswerErrors.get(id);
            if (studentAnswerLoading.has(id) && !entry) {
                panel.innerHTML = '<p class="text-[11px] text-slate-500 dark:text-slate-400"><i class="fa-solid fa-spinner fa-spin mr-1" aria-hidden="true"></i>正在加载答案与解析…</p>';
                return;
            }
            if (error) {
                panel.innerHTML = `<p class="text-[11px] text-rose-600 dark:text-rose-300">${esc(error)}<button type="button" data-student-answer-retry="${id}" class="ml-2 underline">重试</button></p>`;
                return;
            }
            if (!entry) return;
            panel.innerHTML = `<div class="mb-2 flex items-center gap-1.5 text-[10px] font-bold text-brand-700 dark:text-brand-200"><i class="fa-solid fa-signature" aria-hidden="true"></i><span>参考答案与解析</span></div><div data-student-answer-content="${id}" class="student-question-preview min-w-0 overflow-x-auto text-sm leading-7 text-slate-800 dark:text-slate-100"></div>`;
            const content = panel.querySelector(`[data-student-answer-content="${id}"]`);
            if (!content) return;
            if (entry.answer) {
                if (typeof renderQuestionPreviewContent === 'function') {
                    renderQuestionPreviewContent(content, entry.answer, { includeImages: true, imagePaths: [] });
                } else {
                    content.textContent = entry.answer;
                }
            } else {
                content.innerHTML = '<p class="text-[11px] italic text-slate-400">本题暂无答案与解析。</p>';
            }
        });
    }

    function syncStudentAnswers() {
        document.querySelectorAll('[data-student-answer-toggle]').forEach((button) => {
            applyStudentAnswerButtonState(button, button.dataset.studentAnswerToggle);
        });
        const panelIds = new Set();
        document.querySelectorAll('[data-student-answer-panel]').forEach((panel) => {
            panelIds.add(Number(panel.dataset.studentAnswerPanel));
        });
        panelIds.forEach((id) => paintStudentAnswerPanels(id));
    }

    async function loadStudentAnswer(questionId) {
        const id = Number(questionId);
        if (!id || studentAnswerLoading.has(id)) return;
        studentAnswerLoading.add(id);
        studentAnswerErrors.delete(id);
        syncStudentAnswerButtons(id);
        paintStudentAnswerPanels(id);
        try {
            const detail = await api(`/api/questions/${id}`);
            let answer = String(detail?.answer_markdown || '');
            if (!answer.trim()) {
                const fallback = studentAnswerFallbacks.get(id);
                if (fallback) answer = String(fallback.answer || '');
            }
            studentAnswerCache.set(id, { answer });
            const hasAnswer = Boolean(answer.trim());
            document.querySelectorAll(`[data-student-answer-toggle="${id}"]`).forEach((button) => {
                button.dataset.hasAnswer = hasAnswer ? '1' : '0';
            });
        } catch (error) {
            const fallback = studentAnswerFallbacks.get(id);
            if (fallback && String(fallback.answer || '').trim()) {
                studentAnswerCache.set(id, { answer: String(fallback.answer) });
                studentAnswerErrors.delete(id);
            } else {
                studentAnswerErrors.set(id, error?.message || '答案加载失败，请重试。');
            }
        } finally {
            studentAnswerLoading.delete(id);
            syncStudentAnswerButtons(id);
            paintStudentAnswerPanels(id);
        }
    }

    function toggleStudentAnswer(questionId) {
        const id = Number(questionId);
        if (!id) return;
        if (studentAnswerExpanded.has(id)) {
            studentAnswerExpanded.delete(id);
            syncStudentAnswerButtons(id);
            paintStudentAnswerPanels(id);
            return;
        }
        studentAnswerExpanded.add(id);
        if (!studentAnswerCache.has(id) && !studentAnswerLoading.has(id)) loadStudentAnswer(id);
        syncStudentAnswerButtons(id);
        paintStudentAnswerPanels(id);
    }

    function retryStudentAnswer(questionId) {
        const id = Number(questionId);
        if (!id) return;
        studentAnswerCache.delete(id);
        studentAnswerErrors.delete(id);
        studentAnswerExpanded.add(id);
        loadStudentAnswer(id);
    }

    // Event delegation keeps the on-demand answer toggles working across every
    // re-render of the draft editor, candidate pool, and replacement picker.
    document.addEventListener('click', (event) => {
        const target = event.target;
        if (!target || typeof target.closest !== 'function') return;
        const toggle = target.closest('[data-student-answer-toggle]');
        if (toggle) {
            event.preventDefault();
            toggleStudentAnswer(toggle.dataset.studentAnswerToggle);
            return;
        }
        const retry = target.closest('[data-student-answer-retry]');
        if (retry) {
            event.preventDefault();
            retryStudentAnswer(retry.dataset.studentAnswerRetry);
        }
    });

    function studentDraftStatusBadge(status) {
        const labels = {
            draft: '待审核',
            reviewed: '已审核，待发布练习',
            published: '已发布练习，待同步题包',
            superseded: '旧版不可发布',
        };
        const tones = { draft: 'slate', reviewed: 'violet', published: 'emerald', superseded: 'rose' };
        return studentBadge(labels[status] || status || 'unknown', tones[status] || 'slate');
    }

    function studentDraftTimeLimitLabel(config) {
        const minutes = Number(config?.time_limit_minutes ?? 25) || 0;
        return minutes > 0 ? `${minutes} 分钟` : '不限时';
    }

    function studentOutlineCountLabel(node) {
        if (node?.question_count === undefined) return '题量未知';
        const counts = node?.difficulty_counts || {};
        return `${Number(node?.question_count) || 0}题 · 容易${Number(counts.level_1) || 0} 较易${Number(counts.level_2) || 0} 中等${Number(counts.level_3) || 0} 较难${Number(counts.level_4) || 0} 困难${Number(counts.level_5) || 0} · 待重评${Number(node?.unregraded_count) || 0} · 单选${Number(node?.single_choice_count) || 0}`;
    }

    function loadStudentOutlineCount(nodeId, target) {
        if (!target || !nodeId) return;
        const node = outlineNodeMaps().nodeMap.get(String(nodeId));
        target.textContent = node ? studentOutlineCountLabel(node) : '题量未知';
    }

    async function api(url, options) {
        const response = await fetch(url, Object.assign({ headers: tokenHeaders() }, options || {}));
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || data.message || `请求失败 (${response.status})`);
        return data;
    }

    function preserveStudentListStatus(student) {
        const listed = students.find((item) => Number(item.id) === Number(student?.id));
        const yesterdayStatus = listed?.yesterday_practice_status
            || (Number(selectedStudent?.id) === Number(student?.id) ? selectedStudent?.yesterday_practice_status : '')
            || 'not_assigned';
        const todayPackageReviewPublished = listed?.today_package_review_published
            ?? (Number(selectedStudent?.id) === Number(student?.id) ? selectedStudent?.today_package_review_published : undefined)
            ?? student?.today_package_review_published
            ?? false;
        return { ...student, yesterday_practice_status: yesterdayStatus, today_package_review_published: todayPackageReviewPublished };
    }

    function renderList() {
        const filter = String($('studentListFilter')?.value || '').trim().toLowerCase();
        const grade = String($('studentGradeFilter')?.value || '');
        const className = String($('studentClassFilter')?.value || '');
        const status = String($('studentStatusFilter')?.value || '');
        const sort = String($('studentSort')?.value || 'name');
        const visible = students.filter((student) => (!filter || String(student.name || '').toLowerCase().includes(filter))
            && (!grade || String(student.grade || '') === grade)
            && (!className || String(student.class_name || '') === className)
            && (!status || String(student.today_practice_status || 'not_started') === status));
        visible.sort((left, right) => {
            if (sort === 'first_correct_rate' || sort === 'wrong_count') return Number(right[sort === 'wrong_count' ? 'game_wrong_count' : sort] || 0) - Number(left[sort === 'wrong_count' ? 'game_wrong_count' : sort] || 0);
            if (sort === 'recent_practice_date') return String(right.recent_practice_date || '').localeCompare(String(left.recent_practice_date || ''));
            return String(left.name || '').localeCompare(String(right.name || ''), 'zh-CN');
        });
        const hiddenCount = students.filter((student) => student.hidden).length;
        $('studentCountHint').textContent = `${visible.length} / ${students.length} 名学生${hiddenCount ? ` · 已隐藏 ${hiddenCount}` : ''}`;
        $('studentList').innerHTML = visible.length ? visible.map((student) => {
            const yesterdayBadge = student.yesterday_practice_status === 'completed'
                ? '<span class="shrink-0 rounded-lg border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-700">昨日已完成</span>'
                : student.yesterday_practice_status === 'not_completed'
                    ? '<span class="shrink-0 rounded-lg border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[9px] font-semibold text-amber-700">昨日未完成</span>'
                    : '';
            const todayPackageBadge = student.today_package_review_published
                ? '<span class="shrink-0 rounded-lg border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-700">今日题包已审核发布</span>'
                : '<span class="shrink-0 rounded-lg border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[9px] font-semibold text-amber-700">今日题包未审核发布</span>';
            const hiddenBadge = student.hidden
                ? '<span class="shrink-0 rounded-lg border border-slate-300 bg-slate-100 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300"><i class="fa-solid fa-eye-slash mr-1" aria-hidden="true"></i>已隐藏</span>'
                : '';
            const bktExcludedBadge = student.bkt_excluded
                ? '<span class="shrink-0 rounded-lg border border-slate-200 bg-slate-100 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">不参与 BKT</span>'
                : '';
            return `<article class="student-list-item rounded-xl border px-3 py-2.5 transition-colors ${selectedStudent && selectedStudent.id === student.id ? 'border-brand-400 bg-brand-50' : student.hidden ? 'border-dashed border-slate-300 bg-slate-50/80 hover:border-slate-400 dark:border-slate-600 dark:bg-slate-800/40' : 'border-slate-200 bg-white hover:border-brand-200'}"><button type="button" data-student-id="${student.id}" class="w-full text-left"><span class="flex flex-wrap items-center justify-between gap-1.5"><span class="flex min-w-0 flex-wrap items-center gap-1.5"><span class="truncate text-xs font-bold text-slate-700">${esc(student.name)}</span>${hiddenBadge}${bktExcludedBadge}${todayPackageBadge}${yesterdayBadge}</span><span class="shrink-0 text-[10px] font-semibold text-brand-600">${Number(student.first_correct_rate || 0).toFixed(1)}%</span></span><span class="mt-1 block truncate text-[10px] text-slate-400">${esc(student.grade || '年级未填')} · ${esc(student.class_name || '班级未填')}</span><span class="mt-1 flex justify-between gap-2 text-[10px] text-slate-400"><span>错题 ${student.game_wrong_count || student.wrong_entry_count || 0} · ${student.today_practice_status === 'completed' ? '今日已完成' : student.today_practice_status === 'in_progress' ? '进行中' : '未开始'}</span><span>${esc(student.recent_practice_date || '暂无日期')}</span></span></button><span class="mt-2 flex flex-wrap gap-2"><button type="button" data-edit-student-profile="${student.id}" class="glass-btn rounded-lg px-2.5 py-1.5 text-[10px] font-semibold text-slate-600"><i class="fa-solid fa-pen-to-square mr-1" aria-hidden="true"></i>编辑档案</button><button type="button" data-toggle-student-hidden="${student.id}" class="glass-btn rounded-lg px-2.5 py-1.5 text-[10px] font-semibold ${student.hidden ? 'text-amber-700' : 'text-slate-500'}" title="${student.hidden ? '取消隐藏后，该生会重新出现在模块五、出卷等学生名单里' : '隐藏后，模块五、出卷、作业批改等学生名单里都看不到他的名字；档案与数据保留'}"><i class="fa-solid ${student.hidden ? 'fa-eye' : 'fa-eye-slash'} mr-1" aria-hidden="true"></i>${student.hidden ? '取消隐藏' : '隐藏'}</button></span></article>`;
        }).join('') : '<p class="rounded-xl border border-dashed border-slate-200 p-5 text-center text-xs text-slate-400">没有匹配的学生</p>';
        $('studentList').querySelectorAll('[data-student-id]').forEach((button) => button.onclick = () => selectStudent(Number(button.dataset.studentId)));
        $('studentList').querySelectorAll('[data-edit-student-profile]').forEach((button) => button.onclick = (event) => { event.stopPropagation(); window.openStudentProfileEditor(Number(button.dataset.editStudentProfile)); });
        $('studentList').querySelectorAll('[data-toggle-student-hidden]').forEach((button) => button.onclick = (event) => { event.stopPropagation(); window.toggleStudentHidden(Number(button.dataset.toggleStudentHidden)); });
    }

    async function loadStudents() {
        try {
            students = (await api('/api/students?include_hidden=1')).items || [];
            [['studentGradeFilter', 'grade', '全部年级'], ['studentClassFilter', 'class_name', '全部班级']].forEach(([id, field, empty]) => { const select = $(id); if (!select) return; const current = select.value; const values = Array.from(new Set(students.map((item) => String(item[field] || '').trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b, 'zh-CN')); select.innerHTML = `<option value="">${empty}</option>${values.map((value) => `<option value="${esc(value)}">${esc(value)}</option>`).join('')}`; if (values.includes(current)) select.value = current; });
            if (selectedStudent) selectedStudent = window.__selectedStudent = preserveStudentListStatus(selectedStudent);
            renderList();
            if ($('studentOverview') && !$('studentOverview').classList.contains('hidden')) renderStudentOverview();
            return true;
        } catch (error) { notify(error.message, 'error'); return false; }
    }

    // 模块五（闯关管理）以 iframe 常驻，页面只在首次打开时读取学生档案。
    // 在模块三新建/修改/删除学生后，切回模块五必须先让 iframe 重新读取名单，
    // 否则新学生不会出现，也就无法选中他上传近期试卷。
    let pendingGameStudentFocus = null;
    function gameAdminFrame() {
        return $('gameAdminFrame') || document.querySelector('#gameWorkspaceSection iframe');
    }
    function markGameWorkspaceStudent(student) {
        pendingGameStudentFocus = student && (student.id || student.name)
            ? { id: Number(student.id) || 0, name: String(student.name || '') }
            : null;
    }
    function refreshGameWorkspace() {
        const frame = gameAdminFrame();
        if (!frame) return;
        const focus = pendingGameStudentFocus;
        const payload = {
            type: 'mathbank:refresh-game-admin',
            studentId: focus ? focus.id : 0,
            studentName: focus ? focus.name : '',
            focus: Boolean(focus)
        };
        const target = frame.contentWindow;
        if (!target) return;
        try {
            if (typeof target.refreshGameAdminStudents === 'function') {
                pendingGameStudentFocus = null;
                target.refreshGameAdminStudents(payload);
                return;
            }
            target.postMessage(payload, window.location.origin);
        } catch (_) {
            try { target.postMessage(payload, window.location.origin); } catch (__) { /* iframe not ready */ }
        }
    }

    window.openStudentProfileEditor = function (studentId) {
        const id = Number(studentId);
        const student = students.find((item) => Number(item.id) === id) || selectedStudent;
        const modal = $('studentProfileModal');
        const form = $('studentProfileForm');
        if (!student || !modal || !form) return;
        ['name', 'grade', 'class_name', 'practice_level', 'contact', 'notes'].forEach((field) => {
            if (form.elements[field]) form.elements[field].value = student[field] == null ? '' : String(student[field]);
        });
        if (form.elements.bkt_excluded) form.elements.bkt_excluded.checked = Boolean(student.bkt_excluded);
        if (form.elements.hidden) form.elements.hidden.checked = Boolean(student.hidden);
        $('studentProfileStatus').textContent = '';
        modal.dataset.studentId = String(id);
        modal.classList.remove('hidden');
        modal.classList.add('flex');
        modal.setAttribute('aria-hidden', 'false');
        form.elements.name?.focus();
    };

    window.closeStudentProfileEditor = function () {
        const modal = $('studentProfileModal');
        if (!modal) return;
        modal.classList.add('hidden');
        modal.classList.remove('flex');
        modal.setAttribute('aria-hidden', 'true');
    };

    window.saveStudentProfile = async function (event) {
        event?.preventDefault();
        const modal = $('studentProfileModal');
        const form = $('studentProfileForm');
        const id = Number(modal?.dataset.studentId);
        if (!id || !form) return false;
        const body = Object.fromEntries(['name', 'grade', 'class_name', 'practice_level', 'contact', 'notes'].map((field) => [field, form.elements[field]?.value || '']));
        body.bkt_excluded = form.elements.bkt_excluded?.checked ? 1 : 0;
        body.hidden = form.elements.hidden?.checked ? 1 : 0;
        $('studentProfileStatus').textContent = '正在保存…';
        try {
            const updated = await api(`/api/students/${id}`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(body) });
            students = students.map((item) => Number(item.id) === id ? preserveStudentListStatus(updated) : item);
            if (Number(selectedStudent?.id) === id) {
                selectedStudent = window.__selectedStudent = preserveStudentListStatus(updated);
                renderDetail();
            }
            renderList();
            closeStudentProfileEditor();
            notify('学生档案已保存');
        } catch (error) {
            $('studentProfileStatus').textContent = error.message;
            notify(error.message, 'error');
        }
        return false;
    };

    window.toggleStudentHidden = async function (studentId) {
        const id = Number(studentId);
        const student = students.find((item) => Number(item.id) === id);
        if (!student) return;
        const nextHidden = !student.hidden;
        if (nextHidden && !window.confirm(`隐藏“${student.name}”后，模块五、出卷、作业批改、错题本等所有需要选择学生的地方都不会再出现他的名字；档案与历史数据都保留，只有模块三能看到。确定隐藏吗？`)) return;
        try {
            const updated = await api(`/api/students/${id}`, {
                method: 'PUT',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({ hidden: nextHidden ? 1 : 0 })
            });
            students = students.map((item) => Number(item.id) === id ? preserveStudentListStatus(updated) : item);
            if (Number(selectedStudent?.id) === id) {
                selectedStudent = window.__selectedStudent = preserveStudentListStatus(updated);
                renderDetail();
            }
            renderList();
            if ($('studentOverview') && !$('studentOverview').classList.contains('hidden')) renderStudentOverview();
            refreshGameWorkspace();
            notify(nextHidden ? `已隐藏学生：${student.name}` : `已取消隐藏：${student.name}`);
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    function setStudentCreateModal(open) {
        const modal = $('studentCreateModal');
        if (!modal) return;
        modal.classList.toggle('hidden', !open);
        modal.classList.toggle('flex', open);
        modal.setAttribute('aria-hidden', open ? 'false' : 'true');
        if (open) window.setTimeout(() => $('studentCreateName')?.focus(), 0);
    }

    window.openStudentCreateModal = function () {
        $('studentCreateForm')?.reset();
        setStudentCreateModal(true);
    };

    window.closeStudentCreateModal = function () {
        setStudentCreateModal(false);
    };

    window.createStudentProfile = async function (event) {
        event?.preventDefault();
        const name = String($('studentCreateName')?.value || '').trim();
        if (!name) {
            notify('请输入学生姓名', 'error');
            $('studentCreateName')?.focus();
            return false;
        }
        try {
            const student = await api('/api/students', {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({
                    name,
                    grade: String($('studentCreateGrade')?.value || '').trim(),
                    class_name: String($('studentCreateClass')?.value || '').trim(),
                    contact: String($('studentCreateContact')?.value || '').trim(),
                    notes: String($('studentCreateNotes')?.value || '').trim()
                })
            });
            students = [...students, student].sort((left, right) => String(left.name || '').localeCompare(String(right.name || ''), 'zh-CN'));
            setStudentCreateModal(false);
            renderList();
            await selectStudent(Number(student.id));
            // 切到模块五时定位到刚建好的学生，教师可以立刻上传他的近期试卷。
            markGameWorkspaceStudent(student);
            notify(`已创建学生档案：${student.name}`);
        } catch (error) {
            notify(error.message, 'error');
        }
        return false;
    };

    window.deleteStudentProfile = async function () {
        if (!selectedStudent) return;
        const studentId = Number(selectedStudent.id);
        const studentName = selectedStudent.name || '该学生';
        if (!window.confirm(`确定永久删除“${studentName}”的学生档案吗？该学生的提交记录、薄弱知识点和练习草稿也会一并删除。`)) return;
        try {
            await api(`/api/students/${studentId}`, { method: 'DELETE', headers: tokenHeaders() });
            students = students.filter((student) => Number(student.id) !== studentId);
            selectedStudent = window.__selectedStudent = null;
            activeDraft = null;
            selectedDraftIds.clear();
            candidateCache = [];
            $('studentDetail')?.classList.add('hidden');
            $('studentEmptyState')?.classList.remove('hidden');
            $('studentDraftEditor')?.classList.add('hidden');
            window.closeStudentMobileDetail();
            renderList();
            notify(`已删除学生档案：${studentName}`);
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    function outlineNodeMaps() {
        const nodes = outline?.nodes || [];
        const nodeMap = new Map(nodes.map((node) => [String(node.id), node]));
        const pathMap = new Map(nodes.map((node) => [String(node.path_text), node]));
        const systems = (outline?.systems || []).map((system) => nodeMap.get(String(system.id)) || system);
        const childrenOf = (parentId) => parentId
            ? nodes.filter((node) => String(node.parent_id || '') === String(parentId))
            : systems;
        return { nodes, nodeMap, pathMap, systems, childrenOf };
    }

    function cascadeTargetPath(targetId, maps) {
        const target = maps.nodeMap.get(String(targetId || ''));
        if (!target) return [];
        return target.path || [];
    }

    function renderStudentCascade(container, selectedId, onChange, options = {}) {
        if (!container || !outline) return;
        const maps = outlineNodeMaps();
        const targetPath = cascadeTargetPath(selectedId, maps);
        container.innerHTML = '';
        container.dataset.selectedId = selectedId || '';
        let parentId = '';
        let level = 0;
        while (true) {
            const children = maps.childrenOf(parentId);
            if (!children.length) break;
            const wrap = document.createElement('label');
            wrap.className = 'min-w-0 text-[10px] text-slate-500';
            const captionRow = document.createElement('span');
            captionRow.className = 'mb-1 flex items-center justify-between gap-2';
            const caption = document.createElement('span');
            caption.className = 'block text-[9px] text-slate-400';
            caption.textContent = `第 ${level + 1} 级`;
            captionRow.appendChild(caption);
            const count = document.createElement('span');
            count.className = 'font-semibold text-[9px] text-slate-400 dark:text-slate-500';
            count.title = '该大纲节点及全部下级的总题数、各难度题数和单选题数';
            captionRow.appendChild(count);
            const select = document.createElement('select');
            select.className = 'student-outline-cascade glass-select w-full rounded-xl px-2.5 py-2 text-xs';
            select.dataset.cascadeLevel = String(level);
            select.innerHTML = `<option value="">-- 选择第 ${level + 1} 级 --</option>` + children.map((node) => `<option value="${esc(node.id)}">${esc(node.title)}（${esc(studentOutlineCountLabel(node))}）</option>`).join('');
            if (targetPath[level]) {
                const wanted = maps.pathMap.get(targetPath.slice(0, level + 1).join(' / '));
                if (wanted && children.some((node) => String(node.id) === String(wanted.id))) select.value = wanted.id;
            }
            if (select.value && targetPath.length > level + 1 && maps.childrenOf(select.value).length) {
                const stopHere = document.createElement('button');
                stopHere.type = 'button';
                stopHere.className = 'text-[9px] font-semibold text-brand-600 hover:text-brand-700';
                stopHere.textContent = '仅选本级';
                stopHere.title = '清除更下级已选范围';
                stopHere.onclick = (event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    onChange(select.value);
                };
                captionRow.appendChild(stopHere);
            }
            select.onchange = () => {
                const selects = Array.from(container.querySelectorAll('select'));
                const index = selects.indexOf(select);
                const value = select.value || selects.slice(0, index).map((item) => item.value).filter(Boolean).pop() || '';
                container.dataset.selectedId = value;
                onChange(value);
            };
            wrap.append(captionRow, select);
            container.appendChild(wrap);
            if (select.value) loadStudentOutlineCount(select.value, count);
            if (!select.value) break;
            parentId = select.value;
            level += 1;
        }
        const current = maps.nodeMap.get(String(selectedId || ''));
        const summary = document.createElement('p');
        summary.className = 'mt-1 text-[10px] leading-4 text-slate-400';
        summary.appendChild(document.createTextNode(current
            ? `当前范围：${current.path_text}（包含全部下级）`
            : (options.emptyText || '未选择范围')));
        if (current) {
            const currentCount = document.createElement('span');
            currentCount.className = 'ml-1 font-semibold text-brand-600 dark:text-brand-200';
            currentCount.setAttribute('aria-live', 'polite');
            summary.appendChild(currentCount);
            loadStudentOutlineCount(current.id, currentCount);
        }
        container.appendChild(summary);
    }

    function ensureStudentCascadeHosts() {
        const legacyWeakSelect = $('studentWeakPointSelect');
        let weakHost = $('studentWeakPointCascade');
        if (!weakHost && legacyWeakSelect) {
            weakHost = document.createElement('div');
            weakHost.id = 'studentWeakPointCascade';
            legacyWeakSelect.replaceWith(weakHost);
        }
        const knowledgeHost = $('studentPracticeKnowledgeIds');
        // Remove the retired manual scope picker if an older cached page still
        // contains it.  Confirmed weak points are the only automatic scope.
        knowledgeHost?.parentElement?.remove();
        const configPanel = $('studentPracticeCount')?.closest('.glass-panel');
        const configHelp = configPanel?.querySelector('p');
        if (configHelp) configHelp.textContent = '题目数和题型只控制练习组成，题目范围始终来自已确认的薄弱知识点。';
        const details = $('studentCandidates')?.closest('details');
        if (details && !details.querySelector('[data-student-candidate-help]')) {
            const summary = details.querySelector('summary');
            if (summary?.firstChild) summary.firstChild.textContent = '替换题候选 ';
            const help = document.createElement('p');
            help.dataset.studentCandidateHelp = '1';
            help.className = 'mt-2 text-[10px] leading-4 text-slate-400';
            help.textContent = '这里只提供生成后的替换候选题，首次生成不会读取手动选择。';
            details.querySelector('summary')?.after(help);
        }
        return { weakHost, knowledgeHost };
    }

    function renderWeakPointCascade(selectedId = '') {
        const { weakHost } = ensureStudentCascadeHosts();
        if (!weakHost) return;
        renderStudentCascade(weakHost, selectedId, (value) => {
            renderWeakPointCascade(value);
        }, { emptyText: '请选择薄弱知识点范围' });
    }

    function knowledgeFilterValues() {
        const host = $('studentPracticeKnowledgeIds');
        try {
            const values = JSON.parse(host?.dataset.selectedIds || '[]');
            return Array.isArray(values) ? values.filter(Boolean) : [];
        } catch (error) {
            return [];
        }
    }

    function renderPracticeKnowledgeFilters(selectedIds = []) {
        const { knowledgeHost } = ensureStudentCascadeHosts();
        if (!knowledgeHost) return;
        const values = Array.from(new Set(selectedIds.filter((id) => outlineNodeMaps().nodeMap.has(String(id)))));
        if (!values.length) values.push('');
        knowledgeHost.dataset.selectedIds = JSON.stringify(values.filter(Boolean));
        knowledgeHost.innerHTML = '';
        values.forEach((selectedId, index) => {
            const row = document.createElement('div');
            row.className = 'mb-2 rounded-xl border border-slate-200 bg-white p-2';
            const header = document.createElement('div');
            header.className = 'mb-1 flex items-center justify-between';
            const label = document.createElement('span');
            label.className = 'text-[10px] font-semibold text-slate-500';
            label.textContent = `范围 ${index + 1}`;
            header.appendChild(label);
            if (values.length > 1) {
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'text-[10px] text-rose-500';
                remove.textContent = '移除';
                remove.onclick = () => renderPracticeKnowledgeFilters(values.filter((_, itemIndex) => itemIndex !== index));
                header.appendChild(remove);
            }
            const cascade = document.createElement('div');
            renderStudentCascade(cascade, selectedId, (value) => {
                const next = values.slice();
                if (value) next[index] = value;
                else next.splice(index, 1);
                renderPracticeKnowledgeFilters(next);
            }, { emptyText: '请选择自动筛题范围' });
            row.append(header, cascade);
            knowledgeHost.appendChild(row);
        });
        const add = document.createElement('button');
        add.type = 'button';
        add.className = 'glass-btn rounded-lg px-2 py-1 text-[10px]';
        add.textContent = '+ 添加一个范围';
        add.onclick = () => renderPracticeKnowledgeFilters([...values.filter(Boolean), '']);
        knowledgeHost.appendChild(add);
        knowledgeHost.dataset.selectedIds = JSON.stringify(values.filter(Boolean));
    }

    async function loadOutline() {
        if (!outline) outline = await api('/api/knowledge-outline/stats');
        ensureStudentCascadeHosts();
        renderWeakPointCascade();
        return outline;
    }

    function resetStudentPracticeView() {
        selectedStudent = window.__selectedStudent = null;
        activeDraft = null;
        selectedDraftIds.clear();
        activeWrongAnalytics = null;
        candidateCache = [];
        $('studentDraftEditor')?.classList.add('hidden');
        if ($('studentDraftEditor')) $('studentDraftEditor').innerHTML = '';
        if ($('studentDrafts')) $('studentDrafts').innerHTML = '<p class="text-xs text-slate-400">正在读取该学生的练习草稿…</p>';
        if ($('studentDraftHint')) $('studentDraftHint').textContent = '';
        if ($('studentCandidates')) $('studentCandidates').innerHTML = '<p class="text-xs text-slate-400">正在读取候选题…</p>';
        $('studentDetail')?.classList.add('hidden');
        $('studentWrongBookPanel')?.classList.add('hidden');
        $('studentEmptyState')?.classList.remove('hidden');
        if ($('studentEmptyState')) $('studentEmptyState').querySelector('p')?.replaceChildren(document.createTextNode('正在读取学生数据…'));
        renderList();
    }

    function ensureStudentK12Card() {
        let panel = $('studentK12PracticePanel');
        if (!panel) {
            panel = document.createElement('section');
            panel.id = 'studentK12PracticePanel';
            panel.className = 'glass-panel rounded-2xl p-4';
            panel.innerHTML = '<div class="flex flex-wrap items-start justify-between gap-3"><div><h3 class="text-sm font-bold text-slate-700 dark:text-slate-100">K12 知识点练习</h3><p class="mt-1 text-[10px] text-slate-400">手动标记会作为 BKT 出题目标；生成时沿用 BKT 的年级/册次上限、薄弱优先和上海真题优先规则。</p></div><div class="flex gap-2"><button type="button" id="studentK12Save" class="glass-btn rounded-lg px-3 py-2 text-xs">保存配置</button><button type="button" id="studentK12Generate" class="glass-btn-primary rounded-lg px-3 py-2 text-xs font-semibold"><i class="fa-solid fa-wand-magic-sparkles mr-1" aria-hidden="true"></i>生成 K12 练习</button></div></div><div class="mt-3 grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]"><section><div class="mb-2 flex items-center justify-between gap-2"><h4 class="text-xs font-semibold text-slate-600 dark:text-slate-300">K12 薄弱知识点</h4><span id="studentK12WeakCount" class="text-[10px] text-slate-400"></span></div><div id="studentK12WeakPoints" class="max-h-44 space-y-2 overflow-y-auto"></div><div class="mt-3 rounded-xl border border-amber-100 bg-amber-50/50 p-2"><div class="flex items-center justify-between gap-2"><h4 class="text-[10px] font-semibold text-amber-800">错题分析建议（待确认）</h4><span id="studentK12PendingWeakCount" class="text-[10px] text-amber-700"></span></div><div id="studentK12PendingWeakPoints" class="mt-2 space-y-2"></div></div><div class="mt-3 flex flex-wrap gap-2"><input id="studentK12NodeSearch" autocomplete="off" class="glass-input min-w-0 flex-1 rounded-lg px-3 py-2 text-xs" placeholder="输入概念或技能中的任意字词，例如“有理”"><select id="studentK12NodeType" class="glass-select rounded-lg px-2 py-2 text-xs"><option value="">全部类型</option><option value="Concept">Concept</option><option value="Skill">Skill</option></select><button type="button" id="studentK12NodeSearchButton" class="glass-btn rounded-lg px-3 py-2 text-xs" title="搜索 K12 知识点" aria-label="搜索 K12 知识点"><i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i></button></div><select id="studentK12NodeResults" class="glass-select mt-2 w-full rounded-lg px-3 py-2 text-xs" aria-label="K12 知识点搜索结果"><option value="">输入关键词后下拉选择匹配的 Concept 或 Skill</option></select><p id="studentK12SearchHint" class="mt-1 text-[10px] text-slate-400" aria-live="polite">输入任意字词，会查找名称中包含这些字的概念或技能。</p><button type="button" id="studentK12AddWeakPoint" class="glass-btn mt-2 rounded-lg px-3 py-2 text-xs">标记为薄弱点</button></section><section><div class="grid grid-cols-2 gap-2 sm:grid-cols-3"><label class="text-[10px] text-slate-500">题目数<input id="studentK12Count" type="number" min="1" max="100" value="15" class="glass-input mt-1 w-full rounded-lg px-2 py-2 text-xs"></label><label class="text-[10px] text-slate-500">题型<select id="studentK12Type" class="glass-select mt-1 w-full rounded-lg px-2 py-2 text-xs"><option value="single_choice">单选题</option><option value="multi_choice">多选题</option><option value="fill_in_blank">填空题</option><option value="detailed_answer">解答题</option></select></label><label class="text-[10px] text-slate-500">限时（分钟，默认 25；0 不限时）<input id="studentK12TimeLimit" type="number" min="0" max="1440" value="25" class="glass-input mt-1 w-full rounded-lg px-2 py-2 text-xs"></label><label class="text-[10px] text-slate-500">排除最近天数<input id="studentK12RecentDays" type="number" min="0" max="3650" value="0" class="glass-input mt-1 w-full rounded-lg px-2 py-2 text-xs"></label><label class="text-[10px] text-slate-500">题目不足<select id="studentK12Shortage" class="glass-select mt-1 w-full rounded-lg px-2 py-2 text-xs"><option value="allow_shortage">允许少于目标数量</option><option value="fail">不足时阻止生成</option></select></label></div><div id="studentK12DifficultyInputs" class="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5"></div><label class="mt-3 flex items-center gap-2 text-xs text-slate-600"><input id="studentK12Repeat" type="checkbox">允许重复已练题</label></section></div><p id="studentK12Status" class="mt-2 text-[10px] text-slate-400" role="status"></p>';
            const difficultyHost = panel.querySelector('#studentK12DifficultyInputs');
            studentK12DifficultyLevels.forEach(([key, id]) => {
                const label = document.createElement('label');
                label.className = 'text-[10px] text-slate-500';
                label.textContent = studentDifficultyLabels[key];
                const input = document.createElement('input');
                input.id = id;
                input.type = 'number';
                input.min = '0';
                input.max = '100';
                input.placeholder = '数量';
                input.className = 'glass-input mt-1 w-full rounded-lg px-2 py-2 text-xs';
                label.appendChild(input);
                difficultyHost.appendChild(label);
            });
            panel.querySelector('#studentK12Count')?.closest('section')?.classList.add('hidden');
            const detail = $('studentDetail');
            const oldIntent = $('studentPracticeIntent')?.closest('.glass-panel');
            detail?.insertBefore(panel, oldIntent || detail.children[1] || null);
        }
        if (!panel.dataset.bound) {
            $('studentK12Save')?.addEventListener('click', () => window.saveStudentK12PracticeConfig());
            $('studentK12Generate')?.addEventListener('click', () => window.generateStudentK12Draft());
            $('studentK12NodeSearchButton')?.addEventListener('click', () => searchStudentK12Nodes());
            $('studentK12NodeSearch')?.addEventListener('keydown', (event) => {
                if (event.key === 'Enter') searchStudentK12Nodes();
            });
            $('studentK12NodeSearch')?.addEventListener('input', () => {
                window.clearTimeout(studentK12SearchTimer);
                const value = String($('studentK12NodeSearch')?.value || '').trim();
                if (!value) {
                    studentK12SearchRequest += 1;
                    const host = $('studentK12NodeResults');
                    if (host) { host.disabled = false; host.replaceChildren(new Option('输入关键词后下拉选择匹配的 Concept 或 Skill', '')); }
                    const hint = $('studentK12SearchHint');
                    if (hint) hint.textContent = '输入任意字词，会查找名称中包含这些字的概念或技能。';
                    return;
                }
                studentK12SearchTimer = window.setTimeout(() => searchStudentK12Nodes(), 300);
            });
            $('studentK12NodeType')?.addEventListener('change', () => {
                if (String($('studentK12NodeSearch')?.value || '').trim()) searchStudentK12Nodes();
            });
            $('studentK12AddWeakPoint')?.addEventListener('click', () => addStudentK12WeakPoint());
            panel.dataset.bound = '1';
        }
        if (!$('studentLegacyPractice')) {
            const detail = $('studentDetail');
            const sharedConfig = $('studentPracticeCount')?.closest('.glass-panel');
            const nodes = [
                $('studentPracticeIntent')?.closest('.glass-panel'),
                $('studentWeakPoints')?.closest('.glass-panel')
            ].filter(Boolean);
            if (detail && nodes.length) {
                const wrapper = document.createElement('details');
                wrapper.id = 'studentLegacyPractice';
                wrapper.className = 'glass-panel rounded-xl p-3';
                wrapper.innerHTML = '<summary class="cursor-pointer list-none text-xs font-semibold text-slate-600 dark:text-slate-300">学科网大纲知识点选择</summary><div id="studentLegacyPracticeContent" class="mt-3 space-y-3"></div>';
                const review = $('studentDrafts')?.closest('details');
                detail.insertBefore(wrapper, review || null);
                const content = $('studentLegacyPracticeContent');
                nodes.forEach((node) => content.appendChild(node));
                if (sharedConfig) detail.insertBefore(sharedConfig, wrapper);
                const oldGenerate = document.createElement('button');
                oldGenerate.type = 'button';
                oldGenerate.className = 'glass-btn rounded-lg px-3 py-2 text-xs';
                oldGenerate.textContent = '按旧大纲生成练习';
                oldGenerate.onclick = () => window.generateStudentDraft();
                content.prepend(oldGenerate);
            }
        }
        let switcher = $('studentPracticeScopeSwitcher');
        if (!switcher) {
            switcher = document.createElement('section');
            switcher.id = 'studentPracticeScopeSwitcher';
            switcher.className = 'glass-panel rounded-xl p-3';
            switcher.innerHTML = '<div class="flex flex-wrap items-center justify-between gap-3"><div><h3 class="text-xs font-bold text-slate-700 dark:text-slate-200">出题范围</h3><p class="mt-1 text-[10px] text-slate-400">请选择一种知识体系，下面的配置和生成按钮会随选择生效。</p></div><div class="flex flex-wrap items-center gap-3 text-xs"><label class="flex items-center gap-1.5"><input type="radio" name="studentPracticeScope" value="outline" checked>学科网大纲</label><label class="hidden items-center gap-1.5"><input type="radio" name="studentPracticeScope" value="k12">K12 标签</label><label class="flex items-center gap-1.5"><input type="radio" name="studentPracticeScope" value="custom">自定义大纲</label><button type="button" id="studentUnifiedSave" class="glass-btn rounded-lg px-3 py-2 text-xs">保存配置</button><button type="button" id="studentUnifiedGenerate" class="glass-btn-primary rounded-lg px-3 py-2 text-xs font-semibold"><i class="fa-solid fa-wand-magic-sparkles mr-1" aria-hidden="true"></i>统一生成练习</button></div></div><p id="studentUnifiedStatus" class="mt-2 text-[10px] text-slate-400" role="status"></p>';
            const detail = $('studentDetail');
            detail?.insertBefore(switcher, panel);
            switcher.querySelectorAll('input[name="studentPracticeScope"]').forEach((input) => input.addEventListener('change', () => updateStudentPracticeScope(input.value)));
            $('studentUnifiedSave').onclick = () => window.saveStudentPracticeUnified();
            $('studentUnifiedGenerate').onclick = () => window.generateStudentPracticeUnified();
        }
        if (!$('studentCustomPractice')) {
            const customPanel = document.createElement('section');
            customPanel.id = 'studentCustomPractice';
            customPanel.className = 'glass-panel rounded-2xl p-4 hidden';
            customPanel.innerHTML = '<div class="flex flex-wrap items-start justify-between gap-3"><div><h3 class="text-sm font-bold text-slate-700 dark:text-slate-100">自定义大纲练习</h3><p class="mt-1 text-[10px] text-slate-400">选 1～3 个自定义节点，按节点关联的 K12 / 学科网知识点取题；不关联子节点的父节点会包含全部下级。</p></div><button type="button" id="studentCustomManage" class="glass-btn rounded-lg px-3 py-2 text-xs">管理自定义大纲</button></div><div class="mt-3 flex flex-wrap gap-2"><input id="studentCustomSearch" class="glass-input min-w-0 flex-1 rounded-lg px-3 py-2 text-xs" placeholder="搜索自定义节点"><button type="button" id="studentCustomClear" class="glass-btn rounded-lg px-3 py-2 text-xs">清空</button></div><div id="studentCustomList" class="mt-2 max-h-52 space-y-1 overflow-y-auto rounded-xl border border-slate-200 p-2 text-xs dark:border-slate-700">正在读取自定义大纲…</div><p id="studentCustomStatus" class="mt-2 text-[10px] text-slate-400" role="status">最多选择 3 个节点</p>';
            const detail = $('studentDetail');
            detail?.insertBefore(customPanel, panel);
            $('studentCustomManage').addEventListener('click', () => {
                if (!window.CustomOutline) { notify('自定义大纲组件未加载', 'error'); return; }
                window.CustomOutline.open({
                    onChange: async (data) => {
                        studentCustomFlat = (data && data.flat) || studentCustomFlat;
                        const valid = new Set(studentCustomFlat.map((node) => String(node.id)));
                        studentCustomIds = new Set(Array.from(studentCustomIds).filter((id) => valid.has(String(id))));
                        renderStudentCustomList();
                    },
                });
            });
            $('studentCustomSearch').addEventListener('input', (event) => {
                studentCustomSearch = String(event.target.value || '').trim();
                renderStudentCustomList();
            });
            $('studentCustomClear').addEventListener('click', () => {
                studentCustomIds.clear();
                renderStudentCustomList();
            });
            $('studentCustomList').addEventListener('change', (event) => {
                const box = event.target.closest ? event.target.closest('input[data-student-custom-id]') : null;
                if (!box) return;
                const id = box.getAttribute('data-student-custom-id');
                if (box.checked) {
                    if (studentCustomIds.size >= 3) {
                        box.checked = false;
                        notify('每名学生最多选择 3 个自定义节点', 'error');
                        return;
                    }
                    studentCustomIds.add(id);
                } else {
                    studentCustomIds.delete(id);
                }
                renderStudentCustomList();
            });
        }
        const primaryGenerate = document.querySelector('#studentDetail button[onclick="generateStudentDraft()"]');
        if (primaryGenerate) {
            primaryGenerate.classList.add('hidden');
        }
        $('studentK12Save')?.classList.add('hidden');
        $('studentK12Generate')?.classList.add('hidden');
        $('studentPracticeCount')?.closest('.glass-panel')?.querySelector('button[onclick="saveStudentPracticeConfig()"]')?.classList.add('hidden');
        const oldGenerate = $('studentLegacyPractice')?.querySelector('button');
        oldGenerate?.classList.add('hidden');
        const legacyPanel = $('studentLegacyPractice');
        const detail = $('studentDetail');
        if (legacyPanel && detail && panel.parentElement === detail) detail.insertBefore(legacyPanel, panel);
        const savedScope = selectedStudent?.practice_config?.config?.scope_system;
        const preferred = savedScope === 'custom' ? 'custom' : 'outline';
        const checked = switcher.querySelector(`input[value="${preferred}"]`);
        if (checked) checked.checked = true;
        updateStudentPracticeScope(preferred);
        return panel;
    }

    function renderStudentCustomList() {
        const host = $('studentCustomList');
        if (!host) return;
        const term = String(studentCustomSearch || '').trim();
        const items = (studentCustomFlat || []).filter((node) =>
            !term || String(node.title || '').includes(term) || String(node.path_text || '').includes(term));
        if (!items.length) {
            host.innerHTML = '<p class="p-2 text-[11px] text-slate-400">还没有自定义节点；点右上角「管理自定义大纲」新增节点并关联知识点。</p>';
            return;
        }
        host.innerHTML = items.map((node) => {
            const id = String(node.id);
            const depth = Number(node.depth) || 0;
            const checked = studentCustomIds.has(id);
            return '<label class="flex cursor-pointer items-start gap-2 rounded-lg px-2 py-1.5 hover:bg-violet-50" style="padding-left:' + (8 + depth * 14) + 'px">' +
                '<input type="checkbox" data-student-custom-id="' + esc(id) + '" class="mt-0.5 accent-violet-600"' + (checked ? ' checked' : '') + '>' +
                '<span class="min-w-0 leading-snug"><span class="text-slate-700 dark:text-slate-200">' + esc(node.title || id) + '</span>' +
                '<span class="ml-1 text-[10px] text-slate-400">· ' + ((node.links || []).length ? '关联 ' + (node.links || []).length : '分组') + '</span></span>' +
                '</label>';
        }).join('');
        const status = $('studentCustomStatus');
        if (status) {
            const names = Array.from(studentCustomIds).map((id) => {
                const node = studentCustomFlat.find((item) => String(item.id) === String(id));
                return node ? node.title : id;
            });
            status.textContent = names.length ? '已选 ' + names.length + ' 个：' + names.join('、') : '最多选择 3 个节点';
        }
    }

    async function loadStudentCustomOutline(force) {
        if (studentCustomLoaded && !force) return;
        const host = $('studentCustomList');
        if (host) host.textContent = '正在读取自定义大纲…';
        try {
            const data = await api('/api/handout/custom-outline');
            studentCustomFlat = data.flat || [];
            studentCustomLoaded = true;
        } catch (error) {
            if (host) host.innerHTML = '<p class="p-2 text-[11px] text-rose-500">自定义大纲加载失败：' + esc(error.message) + '</p>';
            return;
        }
        renderStudentCustomList();
    }

    function updateStudentPracticeScope(scope) {
        const panel = $('studentK12PracticePanel');
        const legacy = $('studentLegacyPractice');
        const custom = $('studentCustomPractice');
        const sharedConfig = $('studentPracticeCount')?.closest('.glass-panel');
        if (panel) panel.classList.toggle('hidden', scope !== 'k12');
        if (legacy) legacy.classList.toggle('hidden', scope !== 'outline');
        if (legacy) legacy.open = scope === 'outline';
        if (custom) custom.classList.toggle('hidden', scope !== 'custom');
        if (sharedConfig) sharedConfig.classList.remove('hidden');
        if (scope === 'k12') renderStudentK12Practice(true);
        else if (scope === 'custom') {
            const saved = selectedStudent?.practice_config?.config || {};
            if (saved.scope_system === 'custom' && Array.isArray(saved.custom_node_ids)) {
                studentCustomIds = new Set(saved.custom_node_ids.map(String));
            }
            void loadStudentCustomOutline(false);
        } else if (selectedStudent) renderPracticeConfig();
        const status = $('studentUnifiedStatus');
        if (status) {
            const k12Count = (selectedStudent?.k12_weak_point_records || [])
                .filter((item) => item.status === 'confirmed' && item.k12_node_id).length;
            status.textContent = scope === 'k12'
                ? '当前使用已确认的 K12 Concept / Skill 标签，并按 BKT 规则出题。'
                : scope === 'custom'
                    ? '当前使用自定义大纲：按节点关联的 K12 / 学科网知识点取题，最多选 3 个节点。'
                    : k12Count
                        ? `当前使用学科网大纲，${k12Count} 个 K12 薄弱点不参与本次出题。`
                        : '当前使用学科网大纲，可逐层选择 1～3 个知识点。';
        }
    }

    function selectedStudentPracticeScope() {
        return document.querySelector('input[name="studentPracticeScope"]:checked')?.value || 'outline';
    }

    function studentCustomPracticePayload() {
        const saved = selectedStudent?.practice_config?.config || {};
        const counts = {};
        studentDifficultyLevels.forEach(([key, id]) => {
            const value = Number($(id)?.value || 0);
            if (value > 0) counts[key] = value;
        });
        return {
            scope_system: 'custom',
            count: Math.max(1, Math.min(100, Number($('studentPracticeCount')?.value || 15))),
            time_limit_minutes: Math.max(0, Math.min(1440, Math.floor(Number($('studentPracticeTimeLimit')?.value ?? 25)))),
            difficulties: studentDifficultyLevels.map(([key]) => key),
            difficulty_counts: counts,
            difficulty_template_id: saved.difficulty_template_id || '',
            knowledge_scope_override: true,
            question_types: [$('studentPracticeType')?.value || 'single_choice'],
            allow_repeat: Boolean($('studentPracticeRepeat')?.checked),
            exclude_recent_days: Math.max(0, Number($('studentPracticeRecentDays')?.value || 0)),
            shortage_policy: $('studentPracticeShortage')?.value || 'allow_shortage',
            custom_node_ids: Array.from(studentCustomIds),
        };
    }

    window.saveStudentCustomPracticeConfig = async function () {
        if (!selectedStudent) return null;
        if (!studentCustomIds.size) throw new Error('请至少选择一个自定义大纲节点');
        const data = await api(`/api/students/${selectedStudent.id}/practice-config`, {
            method: 'PUT',
            headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
            body: JSON.stringify({ config: studentCustomPracticePayload() }),
        });
        selectedStudent.practice_config = data;
        notify('自定义大纲练习配置已保存');
        return data;
    };

    window.generateStudentCustomDraft = async function () {
        if (!selectedStudent) return;
        const payload = studentCustomPracticePayload();
        if (!payload.custom_node_ids.length) {
            notify('请至少选择一个自定义大纲节点', 'error');
            return;
        }
        await window.saveStudentCustomPracticeConfig();
        const draft = await api(`/api/students/${selectedStudent.id}/practice-drafts`, {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
            body: JSON.stringify(Object.assign(payload, { replace_current: true })),
        });
        await renderDrafts();
        await openDraft(draft.id);
        $('studentDraftEditor')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        notify(`已按自定义大纲生成 ${(draft.question_ids || []).length} 题`);
    };

    window.saveStudentPracticeUnified = async function () {
        const scope = selectedStudentPracticeScope();
        if (scope === 'k12') return window.saveStudentK12PracticeConfig();
        if (scope === 'custom') return window.saveStudentCustomPracticeConfig();
        return window.saveStudentPracticeConfig();
    };

    window.generateStudentPracticeUnified = async function () {
        const scope = selectedStudentPracticeScope();
        if (scope === 'k12') return window.generateStudentK12Draft();
        if (scope === 'custom') return window.generateStudentCustomDraft();
        return window.generateStudentDraft();
    };

    function isStudentPhoneLayout() {
        return typeof window.matchMedia === 'function'
            && window.matchMedia('(max-width: 768px)').matches;
    }

    function scrollStudentWorkspaceToTop() {
        // Phones scroll the module-three workspace itself (desktop keeps using
        // the document/main scroller), so reset every possible container.
        const section = document.getElementById('studentWorkspaceSection');
        if (section) section.scrollTop = 0;
        const main = document.querySelector('main');
        if (main) main.scrollTop = 0;
        window.scrollTo(0, 0);
    }

    window.openStudentMobileDetail = function () {
        const section = document.getElementById('studentWorkspaceSection');
        if (!section || !isStudentPhoneLayout()) return;
        section.classList.add('student-mobile-detail');
        scrollStudentWorkspaceToTop();
    };

    window.closeStudentMobileDetail = function () {
        const section = document.getElementById('studentWorkspaceSection');
        if (!section) return;
        section.classList.remove('student-mobile-detail');
        scrollStudentWorkspaceToTop();
    };

    // Phone-only shortcut: jump straight from the student header to that
    // student's 错题 panel instead of asking the teacher to scroll past the
    // practice configuration cards.
    window.scrollToStudentWrongBook = function () {
        const panel = document.getElementById('studentWrongBookPanel');
        if (!panel) return;
        panel.classList.remove('hidden');
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    async function selectStudent(id) {
        const requestId = ++studentSelectionRequest;
        ensureStudentK12Card();
        resetStudentPracticeView();
        weakPointEditId = null;
        studentK12SearchRequest += 1;
        const k12Results = $('studentK12NodeResults');
        if (k12Results) k12Results.replaceChildren(new Option('输入关键词后下拉选择匹配的 Concept 或 Skill', ''));
        try {
            await loadOutline();
            const student = await api(`/api/students/${id}`);
            if (requestId !== studentSelectionRequest) return;
            const listStudent = students.find((item) => Number(item.id) === Number(id));
            selectedStudent = window.__selectedStudent = preserveStudentListStatus({ ...student, yesterday_practice_status: listStudent?.yesterday_practice_status || 'not_assigned' });
            ensureStudentK12Card();
            setCandidateGrade(selectedStudent.grade || '');
            candidatePage = 1;
            renderList(); renderDetail(); renderWeakPoints(); renderPracticeConfig(); renderStudentK12Practice(selectedStudentPracticeScope() === 'k12');
            ensureWrongQuestionsPanel();
            $('studentWrongBookPanel')?.classList.remove('hidden');
            await Promise.all([renderDrafts(requestId, Number(id)), loadStudentCandidates(requestId, Number(id)), loadStudentWrongBook(requestId, Number(id))]);
            if (requestId !== studentSelectionRequest) return;
            window.openStudentMobileDetail();
        } catch (error) { if (requestId === studentSelectionRequest) notify(error.message, 'error'); }
    }

    async function resourceApi(url, options) {
        const response = await fetch(url, Object.assign({ headers: tokenHeaders(), cache: 'no-store' }, options || {}));
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const detail = data.detail && typeof data.detail === 'object' ? data.detail : data;
            const error = new Error(detail.message || data.message || data.detail || `璇锋眰澶辫触 (${response.status})`);
            error.data = detail;
            error.status = response.status;
            throw error;
        }
        return data;
    }

    function resourceRequestId() {
        if (window.crypto?.randomUUID) return window.crypto.randomUUID();
        return `teacher-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }

    function renderStudentResources(snapshot) {
        const panel = $('studentResourcePanel');
        const itemsHost = $('studentResourceItems');
        const select = $('studentResourceTarget');
        if (!panel || !itemsHost || !select) return;
        let assetsHost = $('studentOwnedAssets');
        if (!assetsHost) {
            assetsHost = document.createElement('section');
            assetsHost.id = 'studentOwnedAssets';
            assetsHost.className = 'mt-4 border-t border-amber-200/70 pt-3 dark:border-amber-800/60';
            itemsHost.after(assetsHost);
        }
        const valueLabel = $('studentResourceValue')?.closest('label');
        if (valueLabel && !$('studentResourceOperation')) {
            const operationLabel = document.createElement('label');
            operationLabel.className = valueLabel.className;
            operationLabel.innerHTML = `操作<select id="studentResourceOperation" class="glass-select mt-1 w-full rounded-lg px-2 py-2 text-xs"><option value="delta">增量调整</option><option value="set">直接设为</option></select>`;
            valueLabel.before(operationLabel);
            $('studentResourceOperation').addEventListener('change', () => {
                $('studentResourceValue').placeholder = $('studentResourceOperation').value === 'set' ? '目标数量（非负整数）' : '增量可填正数或负数';
            });
        }
        studentResources = snapshot;
        const items = Array.isArray(snapshot?.editableItems) ? snapshot.editableItems
            : (Array.isArray(snapshot?.items) ? snapshot.items.filter((item) => item.editable !== false) : []);
        const catalog = Array.isArray(snapshot?.catalog) ? snapshot.catalog : items;
        panel.classList.remove('hidden');
        $('studentResourceRevision').textContent = snapshot?.revision ? `版本 ${snapshot.revision}` : '';
        $('studentResourcePanelTitle').textContent = '游戏资源总表';
        const description = panel.querySelector('p');
        if (description) description.textContent = '资源数量来自云端；装备、宠物和宝箱资产仅展示不可修改。';
        itemsHost.innerHTML = catalog.length ? catalog.map((item) => `<div class="flex items-center justify-between rounded-lg border border-amber-200/70 bg-white/70 px-2.5 py-2 dark:border-amber-900/50 dark:bg-slate-900/30"><span class="text-[10px] text-amber-900/80 dark:text-amber-100/80">${esc(item.label || item.target)}</span><strong class="text-xs text-amber-950 dark:text-amber-50">${Number(item.value || 0).toLocaleString('zh-CN')} ${esc(item.unit || '')}</strong></div>`).join('') : '<p class="text-[10px] text-amber-800/70">暂无资源记录</p>';
        const assets = snapshot?.assets || {};
        const equipment = Array.isArray(assets.equipment) ? assets.equipment : [];
        const pets = Array.isArray(assets.pets) ? assets.pets : [];
        const inventory = Array.isArray(assets.items) ? assets.items : [];
        const chests = Array.isArray(assets.chests) ? assets.chests : [];
        const assetRows = (entries, formatter, nameKey) => entries.length
            ? entries.map((entry) => `<li class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-amber-100 py-1.5 last:border-0 dark:border-amber-900/40"><span class="min-w-0 text-[11px] text-slate-700 dark:text-slate-200">${esc(entry.name || entry[nameKey] || '未命名')}</span><span class="shrink-0 text-[10px] text-slate-500 dark:text-slate-400">${esc(formatter(entry))}</span></li>`).join('')
            : '<li class="py-1 text-[10px] text-slate-400">暂无</li>';
        const equipmentLabel = (item) => {
            const state = item.equipped ? '已装备' : '持有';
            if (item.durability !== undefined && item.durability !== null
                    && item.maxDurability !== undefined && item.maxDurability !== null) {
                return `${state} · 耐久 ${item.durability}/${item.maxDurability}`;
            }
            return Number(item.level) > 0 ? `${state} · ${Number(item.level)}级` : state;
        };
        const petLabel = (pet) => `${Number(pet.level) || 0}级 · 饱食度 ${pet.hunger === null || pet.hunger === undefined ? '--' : Number(pet.hunger)}/100${pet.equipped ? ' · 出战' : ''}`;
        const chestStatus = { locked: '待开启', warning: '等待再次尝试', opened: '已开启', destroyed: '已损坏' };
        const difficultyLabel = { basic: '初阶', medium: '中阶', advanced: '高阶' };
        const chestLabel = (chest) => `${chest.dungeonName || chest.dungeonId || ''}${chest.difficulty ? ` · ${difficultyLabel[chest.difficulty] || chest.difficulty}` : ''} · ${chestStatus[chest.status] || chest.status || '状态未知'}`;
        const assetGroup = (title, entries, formatter, nameKey) => `<div><h4 class="text-[10px] font-bold text-amber-900 dark:text-amber-100">${title}</h4><ul class="mt-1">${assetRows(entries, formatter, nameKey)}</ul></div>`;
        assetsHost.innerHTML = `<div class="flex flex-wrap items-baseline justify-between gap-2"><h3 class="text-xs font-bold text-amber-900 dark:text-amber-100">学生持有资产</h3><span class="text-[10px] text-amber-700/70 dark:text-amber-200/70">只读</span></div><div class="mt-2 grid grid-cols-1 gap-x-5 gap-y-3 sm:grid-cols-2">${assetGroup('装备', equipment, equipmentLabel, 'assetId')}${assetGroup('宠物', pets, petLabel, 'assetId')}${assetGroup('其他道具', inventory, (item) => item.equipped ? '已装备' : '持有', 'assetId')}${assetGroup('宝箱', chests, chestLabel, 'chestId')}</div>`;
        const previous = select.value;
        select.innerHTML = `<option value="">请选择资源</option>${items.map((item) => `<option value="${esc(item.target)}">${esc(item.label || item.target)}</option>`).join('')}`;
        if (items.some((item) => item.target === previous)) select.value = previous;
        const diamonds = catalog.find((item) => item.target === 'diamonds');
        if (diamonds) $('studentDiamondBalance').textContent = `钻石余额  ◆ ${Number(diamonds.value || 0).toLocaleString('zh-CN')}`;
    }

    async function loadStudentResources(requestId = studentSelectionRequest, studentId = selectedStudent?.id) {
        if (!studentId) return;
        const currentRequest = ++studentResourceRequest;
        try {
            const snapshot = await resourceApi(`/api/students/${studentId}/game-resources`);
            if (currentRequest !== studentResourceRequest || requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== Number(studentId)) return;
            renderStudentResources(snapshot);
            $('studentResourceStatus').textContent = '已读取云端账户';
        } catch (error) {
            if (currentRequest !== studentResourceRequest || requestId !== studentSelectionRequest) return;
            $('studentResourcePanel')?.classList.remove('hidden');
            $('studentResourceItems').innerHTML = `<p class="text-[10px] text-rose-600">${esc(error.message)}</p>`;
            $('studentResourceStatus').textContent = '云端资源未读取，当前不能提交调整';
        }
    }

    window.submitStudentResourceCorrection = async function () {
        if (!selectedStudent || !studentResources) return;
        const target = String($('studentResourceTarget')?.value || '').trim();
        const value = Number($('studentResourceValue')?.value);
        const operation = String($('studentResourceOperation')?.value || 'delta');
        const reason = String($('studentResourceReason')?.value || '').trim();
        if (!target || !Number.isInteger(value) || (operation === 'delta' && value === 0)
                || (operation === 'set' && value < 0) || !reason) {
            notify('请选择资源，并填写有效数量和调整原因', 'error');
            return;
        }
        const requestBody = {
            target,
            operation,
            value,
            reason,
            expectedRevision: Number(studentResources.revision),
        };
        if (pendingResourceCorrection && pendingResourceCorrection.studentId !== Number(selectedStudent.id)) {
            notify('请先重新确认上一名学生的资源调整', 'error');
            return;
        }
        const pending = pendingResourceCorrection || {
            studentId: Number(selectedStudent.id),
            body: { ...requestBody, clientRequestId: resourceRequestId() },
        };
        pendingResourceCorrection = pending;
        try { sessionStorage.setItem('studentResourceCorrectionPending', JSON.stringify(pending)); } catch (_) {}
        $('studentResourceTarget').value = pending.body.target;
        if ($('studentResourceOperation')) $('studentResourceOperation').value = pending.body.operation || 'delta';
        $('studentResourceValue').value = pending.body.value;
        $('studentResourceReason').value = pending.body.reason;
        if (Object.keys(requestBody).some((key) => requestBody[key] !== pending.body[key])) {
            $('studentResourceStatus').textContent = '正在重试上一次未确认的请求，内容保持原样';
        }
        const button = $('studentResourceSubmit');
        if (button) button.disabled = true;
        try {
            const result = await resourceApi(`/api/students/${selectedStudent.id}/game-resources/manual-corrections`, {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify(pending.body),
            });
            pendingResourceCorrection = null;
            try { sessionStorage.removeItem('studentResourceCorrectionPending'); } catch (_) {}
            renderStudentResources(result.snapshot);
            $('studentResourceValue').value = '';
            $('studentResourceReason').value = '';
            $('studentResourceStatus').textContent = result.idempotent ? '已确认原有调整' : '云端已确认，资源流水已记录';
            notify('资源调整已确认', 'success');
            await loadStudents();
        } catch (error) {
            if (error.data?.snapshot) renderStudentResources(error.data.snapshot);
            if (error.status === 409 && error.data?.code === 'STALE_REVISION') {
                pendingResourceCorrection = null;
                try { sessionStorage.removeItem('studentResourceCorrectionPending'); } catch (_) {}
            } else if (error.status >= 400 && error.status < 500) {
                pendingResourceCorrection = null;
                try { sessionStorage.removeItem('studentResourceCorrectionPending'); } catch (_) {}
            }
            $('studentResourceStatus').textContent = `${error.message}${pendingResourceCorrection ? '；重试将使用同一请求编号' : ''}`;
            notify(error.message, 'error');
        } finally {
            if (button) button.disabled = false;
        }
    };

    function renderDetail() {
        if (!selectedStudent) return;
        $('studentEmptyState').classList.add('hidden'); $('studentDetail').classList.remove('hidden');
        $('studentDetailName').textContent = selectedStudent.name;
        $('studentDetailMeta').textContent = [selectedStudent.grade, selectedStudent.class_name, selectedStudent.contact, selectedStudent.hidden ? '已隐藏（仅模块三可见）' : '', selectedStudent.bkt_excluded ? '不参与 BKT 每日出题' : ''].filter(Boolean).join(' · ') || '待补充档案信息';
    }

    async function deleteWeakPoint(id) { if (!window.confirm('确定永久删除这条薄弱知识点吗？删除后它不再参与出题。')) return; try { await api(`/api/students/${selectedStudent.id}/weak-points/${id}`, { method: 'DELETE', headers: tokenHeaders() }); selectedStudent = window.__selectedStudent = preserveStudentListStatus(await api(`/api/students/${selectedStudent.id}`)); renderWeakPoints(); renderPracticeConfig(); notify('薄弱知识点已删除'); } catch (error) { notify(error.message, 'error'); } }
    // Confirmed points are edited in place (the editor re-confirms on save).
    // Cancelling a point now deletes the record outright instead of parking it
    // in the white "已取消 / 恢复修改" row.
    function refreshSelectedStudentAfterWeakPointChange() {
        return api(`/api/students/${selectedStudent.id}`).then((student) => {
            selectedStudent = window.__selectedStudent = preserveStudentListStatus(student);
            renderWeakPoints();
            renderPracticeConfig();
            return loadStudentCandidates(studentSelectionRequest, Number(selectedStudent.id));
        });
    }

    async function setWeakPointStatus(id, status) {
        await api(`/api/students/${selectedStudent.id}/weak-points/${id}`, {
            method: 'PUT',
            headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
            body: JSON.stringify({ status })
        });
        await refreshSelectedStudentAfterWeakPointChange();
    }

    async function saveWeakPointEdit(id) {
        const editor = document.querySelector(`[data-weak-editor="${id}"]`);
        const pointId = String(editor?.dataset.selectedId || '');
        const point = outlineNodeMaps().nodeMap.get(pointId);
        if (!point) {
            notify('请先选择要修改到的大纲知识点', 'error');
            return;
        }
        try {
            await api(`/api/students/${selectedStudent.id}/weak-points/${id}`, {
                method: 'PUT',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({
                    point_id: pointId,
                    point_path: point.path_text,
                    original_tag: point.title,
                    status: 'confirmed'
                })
            });
            weakPointEditId = null;
            await refreshSelectedStudentAfterWeakPointChange();
            notify('薄弱知识点已修改并重新确认');
        } catch (error) {
            notify(error.message, 'error');
        }
    }

    // This declaration intentionally comes after the legacy renderer above;
    // it is the active renderer used by all current event handlers.
    function renderWeakPoints() {
        // 已取消的薄弱点不再留在列表里：取消一个点就是直接删除它，不再保留
        // 「已取消 / 恢复修改」的灰色占位行。
        const records = (selectedStudent?.weak_point_records || []).filter((item) => item.status !== 'cancelled');
        const host = $('studentWeakPoints');
        if (!host) return;
        host.innerHTML = records.length ? records.map((item) => {
            const label = item.point_path || item.original_tag || '待映射标签';
            const statusLabel = { pending: '待确认', confirmed: '已确认' }[item.status] || item.status;
            const statusTone = item.status === 'confirmed' ? 'emerald' : 'amber';
            const editing = weakPointEditId === Number(item.id);
            const canConfirm = item.point_id && item.status === 'pending';
            const editor = editing ? `<div data-weak-editor="${item.id}" class="mt-2 space-y-2"></div><div class="flex flex-wrap gap-2"><button type="button" data-save-weak="${item.id}" class="glass-btn-primary rounded-lg px-2 py-1 text-[10px]">保存并确认</button><button type="button" data-cancel-edit-weak="${item.id}" class="rounded-lg px-2 py-1 text-[10px] text-slate-400">取消修改</button></div>` : '';
            const actions = editing ? '' : `${canConfirm ? `<button type="button" data-confirm-weak="${item.id}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">确认</button>` : ''}<button type="button" data-edit-weak="${item.id}" class="rounded-lg px-2 py-1 text-[10px] text-brand-600">修改</button>`;
            return `<div class="rounded-xl border ${item.status === 'confirmed' ? 'border-emerald-100 bg-emerald-50/50' : 'border-slate-200 bg-slate-50'} px-3 py-2"><div class="flex items-start gap-2"><div class="min-w-0 flex-1"><p class="truncate text-xs text-slate-700">${esc(label)}</p><p class="mt-1 truncate text-[10px] text-slate-400">原始标签：${esc(item.original_tag || '无')}</p></div>${studentBadge(statusLabel, statusTone)}${actions}<button type="button" data-delete-weak="${item.id}" class="rounded-lg px-2 py-1 text-[10px] text-rose-500" title="永久删除这条记录">删除</button></div>${editor}</div>`;
        }).join('') : '<p class="text-xs text-slate-400">暂无薄弱知识点</p>';

        records.filter((item) => weakPointEditId === Number(item.id)).forEach((item) => {
            const editor = host.querySelector(`[data-weak-editor="${item.id}"]`);
            if (editor) renderStudentCascade(editor, item.point_id, (value) => { editor.dataset.selectedId = value; }, { emptyText: '请选择修改后的知识点' });
        });
        host.querySelectorAll('[data-confirm-weak]').forEach((button) => button.onclick = async () => {
            try { await setWeakPointStatus(Number(button.dataset.confirmWeak), 'confirmed'); notify('知识点已确认'); } catch (error) { notify(error.message, 'error'); }
        });
        host.querySelectorAll('[data-edit-weak]').forEach((button) => button.onclick = () => { weakPointEditId = Number(button.dataset.editWeak); renderWeakPoints(); });
        host.querySelectorAll('[data-cancel-edit-weak]').forEach((button) => button.onclick = () => { weakPointEditId = null; renderWeakPoints(); });
        host.querySelectorAll('[data-save-weak]').forEach((button) => button.onclick = () => saveWeakPointEdit(Number(button.dataset.saveWeak)));
        host.querySelectorAll('[data-delete-weak]').forEach((button) => button.onclick = () => deleteWeakPoint(Number(button.dataset.deleteWeak)));
    }

    // 错题本的列表、导出、删除与「选入今日练习」已统一迁到「作业错题本」页面
    // （/homework-wrong-book）：闯关游戏错题与作业批改错题在那里分开展示，
    // 并支持导出学生版 / 教师版 Word。模块三只保留入口卡与计数。
    function ensureWrongQuestionsPanel() {
        if ($('studentWrongBookPanel')) return $('studentWrongBookPanel');
        const countInput = $('studentPracticeCount');
        const configPanel = countInput?.closest('.glass-panel');
        if (!configPanel?.parentElement) return null;
        const panel = document.createElement('section');
        panel.id = 'studentWrongBookPanel';
        panel.className = 'glass-panel hidden rounded-2xl p-4';
        panel.innerHTML = `<div class="flex flex-wrap items-start justify-between gap-3"><div class="min-w-0"><h3 class="text-sm font-bold text-slate-700 dark:text-slate-100">错题</h3><p id="studentWrongBookCount" class="mt-1 text-[10px] text-slate-400">正在读取错题…</p><p class="mt-1 text-[10px] text-slate-400">闯关游戏错题与作业批改错题已在「作业错题本」分开展示，可导出学生版 / 教师版 Word。</p></div><a id="studentWrongBookLink" href="/homework-wrong-book" target="_blank" rel="noopener" class="glass-btn-primary rounded-lg px-3 py-2 text-xs font-bold"><i class="fa-solid fa-book-open mr-1" aria-hidden="true"></i>打开作业错题本</a></div>`;
        configPanel.parentElement.insertBefore(panel, configPanel);
        return panel;
    }

    async function loadStudentWrongBook(requestId = studentSelectionRequest, studentId = selectedStudent?.id) {
        if (!studentId) return;
        const currentRequest = ++wrongBookRequest;
        try {
            const data = await api(`/api/students/${studentId}/analytics`);
            if (currentRequest !== wrongBookRequest || requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== Number(studentId)) return;
            activeWrongAnalytics = data;
            const mastered = (data.wrong_question_groups || {}).mastered || data.mastered_questions || [];
            const count = $('studentWrongBookCount');
            if (count) count.textContent = `${data.wrong_question_count || 0} 道待处理 · ${mastered.length} 道已掌握`;
            const quickCount = $('studentWrongQuickCount');
            if (quickCount) quickCount.textContent = data.wrong_question_count ? ` (${data.wrong_question_count})` : '';
            const link = $('studentWrongBookLink');
            if (link) link.href = `/homework-wrong-book?student_id=${selectedStudent.id}`;
        } catch (error) {
            if (requestId === studentSelectionRequest) notify(error.message, 'error');
        }
    }

    function selectedKnowledgeIds() {
        return (selectedStudent?.weak_point_records || [])
            .filter((item) => item.status === 'confirmed' && item.point_id)
            .map((item) => String(item.point_id));
    }

    function renderPracticeConfig() {
        const config = selectedStudent?.practice_config?.config || {};
        let templateLabel = $('studentPracticeTemplateLabel');
        if (!templateLabel) {
            templateLabel = document.createElement('p');
            templateLabel.id = 'studentPracticeTemplateLabel';
            templateLabel.className = 'mt-2 text-[10px] font-semibold text-brand-600';
            $('studentPracticeCount')?.closest('.glass-panel')?.querySelector('h3')?.parentElement?.after(templateLabel);
        }
        const template = (typeof overviewTemplates !== 'undefined' ? overviewTemplates : []).find((item) => item.id === config.difficulty_template_id);
        templateLabel.textContent = template ? `总览台难度模板：${template.name}` : (config.difficulty_template_id ? '总览台难度模板已自定义' : '难度模板：未选择');
        $('studentPracticeCount').value = config.count || 15; $('studentPracticeType').value = (config.question_types || ['single_choice'])[0] || 'single_choice'; $('studentPracticeTimeLimit').value = config.time_limit_minutes ?? 25; $('studentPracticeRepeat').checked = Boolean(config.allow_repeat); $('studentPracticeRecentDays').value = config.exclude_recent_days || 0; $('studentPracticeShortage').value = config.shortage_policy || 'allow_shortage';
        const counts = config.difficulty_counts || {};
        studentDifficultyLevels.forEach(([key, id]) => { $(id).value = counts[key] || ''; });
        const legacyNotice = $('studentDifficultyLegacyNotice');
        if (legacyNotice) {
            const legacyKeys = ['basic', 'medium', 'advanced'];
            const ratios = config.difficulty_ratios || {};
            const hasLegacyConfig = legacyKeys.some((key) => Number(counts[key]) > 0 || Number(ratios[key]) > 0)
                || (Array.isArray(config.difficulties) && config.difficulties.some((key) => ['basic', 'medium', 'advanced'].includes(key)));
            legacyNotice.classList.toggle('hidden', !hasLegacyConfig);
        }
        // Knowledge scope is taken from confirmed weak-point records only.
        // The old per-config scope control is intentionally no longer rendered.
    }

    const studentK12DifficultyLevels = [
        ['level_1', 'studentK12DifficultyLevel1'],
        ['level_2', 'studentK12DifficultyLevel2'],
        ['level_3', 'studentK12DifficultyLevel3'],
        ['level_4', 'studentK12DifficultyLevel4'],
        ['level_5', 'studentK12DifficultyLevel5']
    ];

    function k12WeakPointRecords() {
        return (selectedStudent?.k12_weak_point_records || []).filter((item) => item.status === 'confirmed' && item.k12_node_id);
    }

    function k12PendingWeakPointRecords() {
        return (selectedStudent?.k12_weak_point_records || []).filter((item) => item.source === 'imported' && item.status === 'pending' && item.k12_node_id);
    }

    function k12PracticePayload() {
        const counts = {};
        studentDifficultyLevels.forEach(([key, id]) => {
            const value = Number($(id)?.value || 0);
            if (value > 0) counts[key] = value;
        });
        return {
            scope_system: 'k12',
            count: Math.max(1, Math.min(100, Number($('studentPracticeCount')?.value || 15))),
            time_limit_minutes: Math.max(0, Math.min(1440, Math.floor(Number($('studentPracticeTimeLimit')?.value ?? 25)))),
            difficulties: studentDifficultyLevels.map(([key]) => key),
            difficulty_counts: counts,
            question_types: [$('studentPracticeType')?.value || 'single_choice'],
            allow_repeat: Boolean($('studentPracticeRepeat')?.checked),
            exclude_recent_days: Math.max(0, Number($('studentPracticeRecentDays')?.value || 0)),
            shortage_policy: $('studentPracticeShortage')?.value || 'allow_shortage',
            k12_node_ids: k12WeakPointRecords().map((item) => String(item.k12_node_id)),
        };
    }

    function renderStudentK12Practice(syncInputs = true) {
        const panel = $('studentK12PracticePanel') || ensureStudentK12Card();
        if (!panel || !selectedStudent) return;
        const config = selectedStudent.k12_practice_config?.config || {};
        if (syncInputs) {
            $('studentPracticeCount').value = config.count || 15;
            $('studentPracticeType').value = (config.question_types || ['single_choice'])[0] || 'single_choice';
            $('studentPracticeTimeLimit').value = config.time_limit_minutes ?? 25;
            $('studentPracticeRecentDays').value = config.exclude_recent_days || 0;
            $('studentPracticeShortage').value = config.shortage_policy || 'allow_shortage';
            $('studentPracticeRepeat').checked = Boolean(config.allow_repeat);
            studentDifficultyLevels.forEach(([key, id]) => { $(id).value = config.difficulty_counts?.[key] || ''; });
        }
        const records = k12WeakPointRecords();
        const pendingRecords = k12PendingWeakPointRecords();
        const host = $('studentK12WeakPoints');
        if (host) {
            host.innerHTML = records.length ? records.map((item) => `<div class="flex items-start justify-between gap-2 rounded-xl border border-emerald-100 bg-emerald-50/50 px-3 py-2"><div class="min-w-0"><p class="truncate text-xs text-slate-700">${esc(item.point_path || item.original_tag || item.k12_node_id)}</p><p class="mt-1 text-[10px] text-slate-400">${esc(item.original_tag || item.k12_node_id)}</p></div><button type="button" data-delete-k12-weak="${Number(item.id)}" class="shrink-0 rounded-lg px-2 py-1 text-[10px] text-rose-500">删除</button></div>`).join('') : '<p class="text-xs text-slate-400">暂无 K12 薄弱点，请先搜索并标记。</p>';
            host.querySelectorAll('[data-delete-k12-weak]').forEach((button) => {
                button.onclick = () => deleteStudentK12WeakPoint(Number(button.dataset.deleteK12Weak));
            });
        }
        const count = $('studentK12WeakCount');
        if (count) count.textContent = `${records.length} 个已确认薄弱点`;
        const pendingHost = $('studentK12PendingWeakPoints');
        if (pendingHost) {
            pendingHost.innerHTML = pendingRecords.length ? pendingRecords.map((item) => `<div class="flex items-start justify-between gap-2 rounded-lg border border-amber-100 bg-white px-2.5 py-2"><div class="min-w-0"><p class="truncate text-xs text-slate-700">${esc(item.point_path || item.original_tag || item.k12_node_id)}</p><p class="mt-1 text-[10px] text-slate-400">错题分析生成，确认后用于出题</p></div><div class="flex shrink-0 gap-1"><button type="button" data-confirm-k12-weak="${Number(item.id)}" class="glass-btn rounded-md px-2 py-1 text-[10px]">确认</button><button type="button" data-dismiss-k12-weak="${Number(item.id)}" class="rounded-md px-2 py-1 text-[10px] text-slate-500">忽略</button></div></div>`).join('') : '<p class="text-[10px] text-slate-400">暂无待确认建议</p>';
            pendingHost.querySelectorAll('[data-confirm-k12-weak]').forEach((button) => {
                button.onclick = () => reviewStudentK12WeakPoint(Number(button.dataset.confirmK12Weak), 'confirmed');
            });
            pendingHost.querySelectorAll('[data-dismiss-k12-weak]').forEach((button) => {
                button.onclick = () => reviewStudentK12WeakPoint(Number(button.dataset.dismissK12Weak), 'dismissed');
            });
        }
        const pendingCount = $('studentK12PendingWeakCount');
        if (pendingCount) pendingCount.textContent = `${pendingRecords.length} 条`;
        const status = $('studentK12Status');
        if (status) status.textContent = records.length ? `将按 ${records.length} 个 K12 薄弱点，用 BKT 规则筛选已确认标签题目（自动执行年级/册次上限）。` : '请先标记至少一个 K12 薄弱点。';
    }

    async function searchStudentK12Nodes() {
        if (!selectedStudent) return;
        const studentId = Number(selectedStudent.id);
        const host = $('studentK12NodeResults');
        if (!host) return;
        const term = String($('studentK12NodeSearch')?.value || '').trim();
        if (!term) {
            host.disabled = false;
            host.replaceChildren(new Option('输入关键词后下拉选择匹配的 Concept 或 Skill', ''));
            return;
        }
        const requestId = ++studentK12SearchRequest;
        const params = new URLSearchParams({ q: term, limit: '100' });
        const nodeType = String($('studentK12NodeType')?.value || '');
        if (nodeType) params.set('node_type', nodeType);
        host.disabled = true;
        host.replaceChildren(new Option(`正在查找包含“${term}”的概念或技能…`, ''));
        const hint = $('studentK12SearchHint');
        if (hint) hint.textContent = `正在查找名称中包含“${term}”的项目…`;
        try {
            const result = await api(`/api/students/${studentId}/k12-nodes?${params}`);
            if (requestId !== studentK12SearchRequest || Number(selectedStudent?.id) !== studentId) return;
            const items = (result.items || []).filter((item) => String(item.name || '').toLocaleLowerCase().includes(term.toLocaleLowerCase()));
            const options = items.map((item) => new Option(`${item.node_type} · ${item.name}${item.grade ? `（${item.grade}）` : ''}`, item.id));
            host.replaceChildren(...(options.length
                ? [new Option(`找到 ${items.length} 个匹配项，点此下拉选择`, ''), ...options]
                : [new Option(`没有找到包含“${term}”的 Concept 或 Skill`, '')]));
            host.disabled = !options.length;
            if (hint) hint.textContent = options.length ? `已列出 ${items.length} 个名称包含“${term}”的结果；点击下拉框选择后，再点“标记为薄弱点”。` : `没有找到名称包含“${term}”的项目，可以换两个字再试。`;
        } catch (error) {
            if (requestId === studentK12SearchRequest) {
                host.replaceChildren(new Option('搜索失败，请修改关键词后重试', ''));
                host.disabled = false;
                if (hint) hint.textContent = error.message;
                notify(error.message, 'error');
            }
        }
    }

    async function addStudentK12WeakPoint() {
        if (!selectedStudent) return;
        const nodeId = String($('studentK12NodeResults')?.value || '').trim();
        if (!nodeId) { notify('请先搜索并选择一个 K12 知识点', 'error'); return; }
        if (k12WeakPointRecords().some((item) => item.k12_node_id === nodeId)) { notify('这个知识点已经在薄弱点列表中'); return; }
        try {
            const item = await api(`/api/students/${selectedStudent.id}/k12-weak-points`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ k12_node_id: nodeId, status: 'confirmed', source: 'manual' }) });
            selectedStudent.k12_weak_point_records = [...(selectedStudent.k12_weak_point_records || []).filter((row) => row.id !== item.id), item];
            renderStudentK12Practice(false);
            notify('K12 薄弱知识点已添加');
        } catch (error) { notify(error.message, 'error'); }
    }

    async function deleteStudentK12WeakPoint(id) {
        if (!selectedStudent || !window.confirm('确定删除这条 K12 薄弱知识点吗？')) return;
        try {
            await api(`/api/students/${selectedStudent.id}/k12-weak-points/${id}`, { method: 'DELETE', headers: tokenHeaders() });
            selectedStudent.k12_weak_point_records = (selectedStudent.k12_weak_point_records || []).filter((item) => Number(item.id) !== Number(id));
            renderStudentK12Practice(false);
            notify('K12 薄弱知识点已删除');
        } catch (error) { notify(error.message, 'error'); }
    }

    async function reviewStudentK12WeakPoint(id, status) {
        if (!selectedStudent || !['confirmed', 'dismissed'].includes(status)) return;
        try {
            const item = await api(`/api/students/${selectedStudent.id}/k12-weak-points/${id}`, {
                method: 'PATCH',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({ status }),
            });
            selectedStudent.k12_weak_point_records = (selectedStudent.k12_weak_point_records || []).map((row) => Number(row.id) === Number(item.id) ? item : row);
            renderStudentK12Practice(false);
            notify(status === 'confirmed' ? 'K12 薄弱点已确认并用于出题' : '已忽略这条错题分析建议');
        } catch (error) { notify(error.message, 'error'); }
    }

    window.saveStudentK12PracticeConfig = async function () {
        if (!selectedStudent) return null;
        try {
            const payload = k12PracticePayload();
            const total = Object.values(payload.difficulty_counts).reduce((sum, value) => sum + Number(value || 0), 0);
            if (total && total !== payload.count) throw new Error(`题目数为 ${payload.count}，但五档难度数量合计为 ${total}，请先调整一致`);
            if (!payload.k12_node_ids.length) throw new Error('请先标记至少一个 K12 薄弱知识点');
            const data = await api(`/api/students/${selectedStudent.id}/k12-practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config: payload }) });
            selectedStudent.k12_practice_config = data;
            const markerConfig = { ...(selectedStudent.practice_config?.config || {}), scope_system: 'k12' };
            const profileConfig = await api(`/api/students/${selectedStudent.id}/practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config: markerConfig }) });
            selectedStudent.practice_config = profileConfig;
            $('studentK12Status').textContent = 'K12 练习配置已保存。';
            notify('K12 练习配置已保存');
            return data;
        } catch (error) { notify(error.message, 'error'); throw error; }
    };

    window.generateStudentK12Draft = async function () {
        if (!selectedStudent) return;
        try {
            const saved = await window.saveStudentK12PracticeConfig();
            const requestConfig = saved?.config || k12PracticePayload();
            const draft = await api(`/api/students/${selectedStudent.id}/k12-practice-drafts`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(Object.assign(requestConfig, { replace_current: true })) });
            await renderDrafts();
            await openDraft(draft.id);
            $('studentDraftEditor')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
            const actual = draft.selection_summary?.difficulty || {};
            const requested = draft.selection_summary?.requested_difficulty || {};
            const summary = Object.keys(requested).map((key) => `${studentDifficultyLabels[key] || key}${actual[key] || 0}/${requested[key]}`).join('，');
            notify(`已按 BKT 规则生成 K12 练习 ${draft.question_ids.length}/${requestConfig.count} 题${summary ? `：${summary}` : ''}`);
        } catch (error) { notify(error.message, 'error'); }
    };

    function practicePayload() { const counts = {}; studentDifficultyLevels.forEach(([key, id]) => { const value = Number($(id)?.value || 0); if (value > 0) counts[key] = value; }); const saved = selectedStudent?.practice_config?.config || {}; return { scope_system: 'outline', count: Math.max(1, Math.min(100, Number($('studentPracticeCount')?.value || 15))), time_limit_minutes: Math.max(0, Math.min(1440, Math.floor(Number($('studentPracticeTimeLimit')?.value ?? 25)))), difficulties: studentDifficultyLevels.map(([key]) => key), difficulty_counts: counts, difficulty_template_id: saved.difficulty_template_id || '', knowledge_scope_override: Boolean(saved.knowledge_scope_override), question_types: [$('studentPracticeType')?.value || 'single_choice'], allow_repeat: Boolean($('studentPracticeRepeat')?.checked), exclude_recent_days: Math.max(0, Number($('studentPracticeRecentDays')?.value || 0)), shortage_policy: $('studentPracticeShortage')?.value || 'allow_shortage', knowledge_point_ids: selectedKnowledgeIds() }; }
    function validatePracticePayload(payload) { const counts = payload.difficulty_counts || {}; const total = Object.values(counts).reduce((sum, value) => sum + Number(value || 0), 0); if (total && total !== Number(payload.count)) throw new Error(`题目数为 ${payload.count}，但五档难度数量合计为 ${total}，请先调整一致`); }

    window.saveStudentPracticeConfig = async function () { if (!selectedStudent) return null; try { const payload = practicePayload(); validatePracticePayload(payload); const data = await api(`/api/students/${selectedStudent.id}/practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config: payload }) }); selectedStudent.practice_config = data; notify('个人出题配置已保存'); return data; } catch (error) { notify(error.message, 'error'); throw error; } };
    window.addStudentWeakPoint = async function () { const pointId = String($('studentWeakPointCascade')?.dataset.selectedId || ''); const original = String($('studentWeakPointInput').value || '').trim(); if (!selectedStudent || !pointId) { notify('请先选择一个大纲范围', 'error'); return; } const point = outlineNodeMaps().nodeMap.get(pointId); try { await api(`/api/students/${selectedStudent.id}/weak-points`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ original_tag: original || point.title, point_id: pointId, source: 'manual', status: 'confirmed' }) }); $('studentWeakPointInput').value = ''; renderWeakPointCascade(); selectedStudent = window.__selectedStudent = preserveStudentListStatus(await api(`/api/students/${selectedStudent.id}`)); renderWeakPoints(); renderPracticeConfig(); notify('薄弱知识点已添加'); } catch (error) { notify(error.message, 'error'); } };

    window.parseStudentPracticeIntent = async function () { if (!selectedStudent) return; const text = String($('studentPracticeIntent').value || '').trim(); if (!text) { notify('请输入自然语言出题要求', 'error'); return; } $('studentPracticeIntentStatus').textContent = '正在解析…'; try { const result = await api(`/api/students/${selectedStudent.id}/practice-intent`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ text, current_config: practicePayload() }) }); if (result.conflicts?.length && !window.confirm(`自然语言配置与当前手动配置有 ${result.conflicts.length} 处不同，是否采用自然语言配置？`)) { $('studentPracticeIntentStatus').textContent = '已保留手动配置'; return; } const intent = result.intent || {}; if (intent.count) $('studentPracticeCount').value = intent.count; if (intent.question_types?.[0]) $('studentPracticeType').value = intent.question_types[0]; $('studentPracticeRecentDays').value = intent.exclude_recent_days || 0; $('studentPracticeRepeat').checked = Boolean(intent.allow_repeat); $('studentPracticeShortage').value = intent.shortage_policy || 'allow_shortage'; studentDifficultyLevels.forEach(([key, id]) => { $(id).value = intent.difficulty_counts?.[key] || ''; }); renderPracticeKnowledgeFilters(intent.knowledge_point_ids || []); $('studentPracticeIntentStatus').textContent = '解析完成，请确认后保存配置'; } catch (error) { $('studentPracticeIntentStatus').textContent = error.message; } };

    // 候选题的年级上限：默认取学生档案年级，老师可在候选面板临时调成「不限」
    // 或别的年级。没有这个开关时，六年级学生的学科网大纲候选题会混进八/九年级
    // 的根号题（2026-11-20 老师反馈）。
    const candidateGradeValues = [
        '六年级上册', '六年级下册', '七年级上册', '七年级下册',
        '八年级上册', '八年级下册', '九年级上册', '九年级下册'
    ];

    function ensureCandidateGradeControl() {
        const details = $('studentCandidates')?.closest('details');
        if (!details) return null;
        let select = details.querySelector('#studentCandidateGrade');
        if (select) return select;
        const host = document.createElement('div');
        host.className = 'mt-2 flex flex-wrap items-center gap-2';
        host.dataset.candidateGrade = '1';
        const label = document.createElement('label');
        label.className = 'inline-flex items-center gap-1 text-[10px] text-slate-500';
        label.append(document.createTextNode('年级上限'));
        select = document.createElement('select');
        select.id = 'studentCandidateGrade';
        select.className = 'glass-select rounded-lg px-2 py-1 text-[10px]';
        select.setAttribute('aria-label', '候选题年级上限');
        select.innerHTML = '<option value="">不限年级</option>'
            + candidateGradeValues.map(value => `<option value="${value}">${value}</option>`).join('');
        select.addEventListener('change', () => {
            candidatePage = 1;
            loadStudentCandidates();
        });
        label.appendChild(select);
        const hint = document.createElement('span');
        hint.id = 'studentCandidateGradeHint';
        hint.className = 'text-[10px] text-slate-400';
        host.append(label, hint);
        const candidatesBox = $('studentCandidates');
        if (candidatesBox) candidatesBox.before(host);
        else details.appendChild(host);
        return select;
    }

    function setCandidateGrade(value) {
        const select = ensureCandidateGradeControl();
        if (!select) return;
        const raw = String(value || '').trim();
        // 换学生时清掉上一位学生留下的简写选项，避免下拉越积越多。
        Array.from(select.options).forEach(option => {
            if (option.value && !candidateGradeValues.includes(option.value)) option.remove();
        });
        if (raw && !Array.from(select.options).some(option => option.value === raw)) {
            // 学生档案可能写「六上」这类简写：保留原值，交给后端 normalize。
            select.add(new Option(raw, raw));
        }
        select.value = raw;
    }

    function candidateGradeValue() {
        const select = ensureCandidateGradeControl();
        return select ? String(select.value || '') : String(selectedStudent?.grade || '');
    }

    // The frozen BKT draft config stores every expanded scope node (student 18's
    // daily draft carries 333 ids / ~10KB).  Echoing that list back in a GET
    // query string overflows the reverse proxy request line, and nginx answers
    // HTTP 414, so the candidate pool is requested with a JSON body instead.
    // The scope itself stays as before: draft scope first, confirmed weak points
    // as the fallback when the draft has no frozen scope.
    function k12CandidateNodeIds() {
        const draftScope = (Array.isArray(activeDraft?.config?.k12_node_ids) ? activeDraft.config.k12_node_ids : [])
            .map((value) => String(value || '').trim()).filter(Boolean);
        if (draftScope.length) return draftScope;
        return k12WeakPointRecords().map((item) => String(item.k12_node_id || '').trim()).filter(Boolean);
    }

    async function loadStudentCandidates(requestId = studentSelectionRequest, studentId = selectedStudent?.id) {
        if (!studentId) return;
        try {
            const excludedIds = Number(activeDraft?.student_id) === Number(studentId)
                ? Array.from(new Set((activeDraft.items || []).map((item) => Number(item.question_id)).filter((id) => id > 0)))
                : [];
            const activeScope = activeDraft ? (activeDraft.config?.scope_system || 'outline') : selectedStudentPracticeScope();
            const isK12 = activeScope === 'k12';
            const isCustom = activeScope === 'custom';
            const configuredTypes = Array.isArray(activeDraft?.config?.question_types) ? activeDraft.config.question_types : [];
            const questionType = configuredTypes[0] || (isK12 ? ($('studentK12Type')?.value || 'single_choice') : ($('studentPracticeType')?.value || 'single_choice'));
            const payload = { page: candidatePage, limit: 8, q: String($('studentCandidateSearch')?.value || ''), question_type: questionType };
            if (isK12) {
                payload.node_ids = k12CandidateNodeIds();
                if (activeDraft.config.k12_graph_version) payload.graph_version = activeDraft.config.k12_graph_version;
                payload.difficulties = (activeDraft.config.difficulties || studentK12DifficultyLevels.map(([key]) => key)).slice();
            } else if (isCustom) {
                payload.custom_node_ids = (Array.isArray(activeDraft?.config?.custom_node_ids)
                    ? activeDraft.config.custom_node_ids
                    : Array.from(studentCustomIds)).map(String);
            } else payload.knowledge_ids = (Array.isArray(activeDraft?.config?.knowledge_point_ids) ? activeDraft.config.knowledge_point_ids : selectedKnowledgeIds()).slice();
            if (!isK12) payload.grade = candidateGradeValue();
            if (excludedIds.length) payload.exclude_ids = excludedIds;
            const endpoint = isK12 ? 'k12-practice-candidates' : 'practice-candidates';
            const result = await api(`/api/students/${studentId}/${endpoint}`, {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify(payload),
            });
            if (requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== Number(studentId)) return;
            candidatePage = Number(result.page) || 1;
            candidateCache = result.items || [];
            candidatePages = result.total_pages || 1;
            renderCandidates(result);
        } catch (error) { if (requestId === studentSelectionRequest) notify(error.message, 'error'); }
    }

    const overviewConfigs = new Map();
    const overviewDrafts = new Map();
    const overviewSelectedStudentIds = new Set();
    const overviewPaths = new Map();
    const overviewDirtyStudents = new Set();
    const overviewDifficultyLabels = ['容易', '较易', '中等', '较难', '困难'];
    const overviewTemplateStorageKey = 'mathbank_student_difficulty_templates';
    const overviewDefaultTemplates = [
        { id: 'excellent', name: '程度优', counts: { level_3: 15 } },
        { id: 'average', name: '程度中', counts: { level_2: 10, level_3: 5 } },
        { id: 'weak', name: '程度差', counts: { level_2: 15 } },
        { id: 'very_weak', name: '程度极差', counts: { level_1: 15 } }
    ];
    function normalizeOverviewDifficultyCounts(counts) {
        const normalized = {};
        Object.entries(counts && typeof counts === 'object' ? counts : {}).forEach(([key, value]) => {
            const level = key === 'basic' ? 'level_2' : key;
            if (!studentDifficultyLevels.some(([allowed]) => allowed === level)) return;
            normalized[level] = (Number(normalized[level]) || 0) + (Number(value) || 0);
        });
        return normalized;
    }
    let overviewTemplates = (() => {
        try {
            const saved = JSON.parse(localStorage.getItem(overviewTemplateStorageKey) || 'null');
            if (Array.isArray(saved) && saved.length === overviewDefaultTemplates.length) {
                return saved.map((template) => ({ ...template, counts: normalizeOverviewDifficultyCounts(template.counts) }));
            }
        } catch (_) {}
        return overviewDefaultTemplates.map((item) => ({ ...item, counts: { ...item.counts } }));
    })();
    function overviewConfig(student) {
        if (!overviewConfigs.has(Number(student.id))) {
            const saved = student.practice_config?.config || student.practice_config || {};
            const confirmed = (student.weak_point_records || []).filter((item) => item.status === 'confirmed' && item.point_id).map((item) => String(item.point_id));
            const k12Saved = student.k12_practice_config?.config || {};
            const k12Ids = (k12Saved.k12_node_ids || (student.k12_weak_point_records || []).filter((item) => item.status === 'confirmed' && item.k12_node_id).map((item) => String(item.k12_node_id))).slice(0, 3);
            const source = saved.scope_system === 'custom' ? 'custom'
                : saved.scope_system === 'k12' ? 'k12'
                    : saved.scope_system === 'outline' ? 'outline'
                        : (k12Saved.scope_system === 'k12' && !saved.knowledge_point_ids?.length ? 'k12' : 'outline');
            const customIds = Array.isArray(saved.custom_node_ids) ? saved.custom_node_ids.map(String).slice(0, 3) : [];
            overviewConfigs.set(Number(student.id), {
                source,
                ids: (saved.knowledge_point_ids || confirmed).slice(0, 3),
                k12Ids,
                customIds,
                count: Number((source === 'k12' ? k12Saved.count : saved.count)) || 15,
                time: 25,
                counts: normalizeOverviewDifficultyCounts((saved.scope_system === 'k12' ? k12Saved : saved).difficulty_counts),
                templateId: (saved.scope_system === 'k12' ? k12Saved : saved).difficulty_template_id || '',
            });
        }
        return overviewConfigs.get(Number(student.id));
    }
    function renderStudentOverview() {
        const body = $('studentOverviewRows');
        if (!body) return;
        const keys = studentDifficultyLevels.map(([key]) => key);
        body.innerHTML = students.map((student) => {
            const config = overviewConfig(student);
            const k12Records = (student.k12_weak_point_records || []).filter((item) => item.status === 'confirmed' && item.k12_node_id);
            return `<tr class="border-t border-slate-100 align-top dark:border-slate-800"><td class="p-3"><input type="checkbox" data-overview-select="${student.id}" ${overviewSelectedStudentIds.has(Number(student.id)) ? 'checked' : ''} aria-label="选择${esc(student.name)}" class="h-4 w-4 rounded border-slate-300"></td><td class="p-3"><button type="button" class="font-semibold text-brand-700 hover:underline" data-overview-student="${student.id}">${esc(student.name)}</button>${student.hidden ? '<span class="ml-1 rounded-md border border-slate-300 bg-slate-100 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500">已隐藏</span>' : ''}<div class="mt-1 text-[10px] text-slate-400">${esc(student.grade || '')} ${esc(student.class_name || '')}</div></td><td class="w-[38%] p-3"><div class="mb-2 flex flex-wrap gap-3 text-[10px]"><label class="flex items-center gap-1"><input type="radio" name="overview-source-${student.id}" value="outline" data-overview-source="${student.id}" ${config.source === 'outline' ? 'checked' : ''}>学科网大纲</label><label class="hidden items-center gap-1"><input type="radio" name="overview-source-${student.id}" value="k12" data-overview-source="${student.id}" ${config.source === 'k12' ? 'checked' : ''}>K12 标签</label><label class="flex items-center gap-1"><input type="radio" name="overview-source-${student.id}" value="custom" data-overview-source="${student.id}" ${config.source === 'custom' ? 'checked' : ''}>自定义大纲</label></div><div class="${config.source === 'outline' ? '' : 'hidden'} space-y-2" data-overview-cascades="${student.id}"></div><div class="${config.source === 'k12' ? '' : 'hidden'} space-y-1" data-overview-k12="${student.id}">${k12Records.length ? k12Records.map((item) => `<label class="flex items-center gap-2 rounded-md border border-slate-200 px-2 py-1 text-[10px]"><input type="checkbox" data-overview-k12-id="${student.id}" value="${esc(item.k12_node_id)}" ${config.k12Ids.includes(String(item.k12_node_id)) ? 'checked' : ''}>${esc(item.point_path || item.original_tag || item.k12_node_id)}</label>`).join('') : '<span class="text-[10px] text-slate-400">暂无已确认 K12 标签</span>'}</div><div class="${config.source === 'custom' ? '' : 'hidden'} max-h-40 space-y-1 overflow-y-auto rounded-md border border-slate-200 p-1" data-overview-custom="${student.id}">${studentCustomFlat.length ? studentCustomFlat.map((node) => `<label class="flex items-center gap-2 rounded-md px-2 py-1 text-[10px] hover:bg-violet-50"><input type="checkbox" data-overview-custom-id="${student.id}" value="${esc(node.id)}" ${config.customIds.includes(String(node.id)) ? 'checked' : ''}>${esc(node.title || node.id)}</label>`).join('') : '<span class="text-[10px] text-slate-400">还没有自定义节点，请先到「自定义大纲」里新增</span>'}</div><div class="mt-2 flex flex-wrap gap-1">${config.source === 'k12' ? config.k12Ids.map((id) => `<span class="rounded-md bg-violet-50 px-2 py-1 text-[10px] text-violet-800">${esc(k12Records.find((item) => String(item.k12_node_id) === String(id))?.point_path || id)}</span>`).join('') : config.source === 'custom' ? config.customIds.map((id) => { const node = studentCustomFlat.find((item) => String(item.id) === String(id)); return `<span class="rounded-md bg-violet-50 px-2 py-1 text-[10px] text-violet-800">${esc(node?.title || id)}</span>`; }).join('') : config.ids.map((id) => { const node = outlineNodeMaps().nodeMap.get(String(id)); return node ? `<button type="button" data-overview-remove="${student.id}" data-point="${esc(id)}" class="rounded-md bg-sky-50 px-2 py-1 text-[10px] text-sky-800">${esc(node.title)} <span aria-hidden="true">×</span></button>` : ''; }).join('')}</div></td><td class="w-24 p-3"><input data-overview-count="${student.id}" type="number" min="1" max="100" value="${config.count}" class="glass-input w-20 rounded-md px-2 py-2 text-xs"></td><td class="min-w-[300px] p-3"><select data-overview-template="${student.id}" class="glass-select mb-2 w-full rounded-md px-2 py-1.5 text-[10px]"><option value="">套用难度模板…</option>${overviewTemplates.map((template) => `<option value="${esc(template.id)}">${esc(template.name)}</option>`).join('')}</select><div class="grid grid-cols-5 gap-1">${keys.map((key, index) => `<label class="text-[9px] text-slate-500">${overviewDifficultyLabels[index]}<input data-overview-difficulty="${student.id}" data-level="${key}" type="number" min="0" max="100" value="${Number(config.counts[key]) || ''}" class="glass-input mt-1 w-14 rounded-md px-1.5 py-2 text-xs" aria-label="${overviewDifficultyLabels[index]}题数"></label>`).join('')}</div></td><td class="w-28 p-3"><span class="inline-flex rounded-md bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-200">25 分钟</span></td></tr>`;
        }).join('');
        students.forEach((student) => {
            const nameButton = body.querySelector(`[data-overview-student="${student.id}"]`);
            const meta = nameButton?.nextElementSibling;
            if (!meta) return;
            const badge = document.createElement('span');
            badge.className = `mt-1 inline-flex rounded-lg border px-1.5 py-0.5 text-[9px] font-semibold ${student.today_package_review_published ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-amber-200 bg-amber-50 text-amber-700'}`;
            badge.textContent = student.today_package_review_published ? '今日题包已审核发布' : '今日题包未审核发布';
            meta.after(badge);
        });
        students.forEach((student) => {
            const config = overviewConfig(student);
            const host = body.querySelector(`[data-overview-cascades="${student.id}"]`);
            renderOverviewKnowledgeCascade(host, student, config);
        });
        body.querySelectorAll('[data-overview-template]').forEach((select) => { select.value = overviewConfig(students.find((item) => Number(item.id) === Number(select.dataset.overviewTemplate))).templateId || ''; });
        body.querySelectorAll('[data-overview-select]').forEach((input) => input.onchange = () => {
            const studentId = Number(input.dataset.overviewSelect);
            if (input.checked) overviewSelectedStudentIds.add(studentId);
            else overviewSelectedStudentIds.delete(studentId);
            updateOverviewSelectionControls();
        });
        const selectAll = $('studentOverviewSelectAll');
        if (selectAll) selectAll.onchange = () => {
            students.forEach((student) => selectAll.checked ? overviewSelectedStudentIds.add(Number(student.id)) : overviewSelectedStudentIds.delete(Number(student.id)));
            renderStudentOverview();
        };
        updateOverviewSelectionControls();
        body.querySelectorAll('[data-overview-count]').forEach((input) => input.onchange = () => { const c = overviewConfig(students.find((s) => Number(s.id) === Number(input.dataset.overviewCount))); c.count = Math.max(1, Math.min(100, Number(input.value) || 1)); overviewDirtyStudents.add(Number(input.dataset.overviewCount)); });
        body.querySelectorAll('[data-overview-source]').forEach((input) => input.onchange = () => { const c = overviewConfig(students.find((s) => Number(s.id) === Number(input.dataset.overviewSource))); c.source = input.value; overviewDirtyStudents.add(Number(input.dataset.overviewSource)); if (input.value === 'custom' && !studentCustomLoaded) void loadStudentCustomOutline(true).then(() => renderStudentOverview()); else renderStudentOverview(); });
        body.querySelectorAll('[data-overview-k12-id]').forEach((input) => input.onchange = () => { const c = overviewConfig(students.find((s) => Number(s.id) === Number(input.dataset.overviewK12Id))); const id = String(input.value); if (input.checked) { if (c.k12Ids.length >= 3) { input.checked = false; notify('每名学生最多选择 3 个 K12 标签', 'error'); return; } c.k12Ids.push(id); } else c.k12Ids = c.k12Ids.filter((value) => value !== id); overviewDirtyStudents.add(Number(input.dataset.overviewK12Id)); });
        body.querySelectorAll('[data-overview-custom-id]').forEach((input) => input.onchange = () => { const c = overviewConfig(students.find((s) => Number(s.id) === Number(input.dataset.overviewCustomId))); const id = String(input.value); if (input.checked) { if (c.customIds.length >= 3) { input.checked = false; notify('每名学生最多选择 3 个自定义大纲节点', 'error'); return; } c.customIds.push(id); } else c.customIds = c.customIds.filter((value) => value !== id); overviewDirtyStudents.add(Number(input.dataset.overviewCustomId)); });
        body.querySelectorAll('[data-overview-difficulty]').forEach((input) => input.onchange = () => { const s = students.find((x) => Number(x.id) === Number(input.dataset.overviewDifficulty)); overviewConfig(s).counts[input.dataset.level] = Math.max(0, Number(input.value) || 0); overviewDirtyStudents.add(Number(input.dataset.overviewDifficulty)); });
        body.querySelectorAll('[data-overview-template]').forEach((select) => select.onchange = () => {
            const student = students.find((item) => Number(item.id) === Number(select.dataset.overviewTemplate));
            const config = overviewConfig(student);
            const template = overviewTemplates.find((item) => item.id === select.value);
            if (!template) return;
            config.templateId = template.id;
            config.counts = Object.fromEntries(studentDifficultyLevels.map(([key]) => [key, Number(template.counts?.[key]) || 0]));
            config.count = Object.values(config.counts).reduce((sum, value) => sum + value, 0) || 15;
            overviewDirtyStudents.add(Number(student.id));
            const row = select.closest('tr');
            const countInput = row.querySelector('[data-overview-count]');
            if (countInput) countInput.value = String(config.count);
            row.querySelectorAll('[data-overview-difficulty]').forEach((input) => { input.value = config.counts[input.dataset.level] || ''; });
        });
        body.querySelectorAll('[data-overview-remove]').forEach((button) => button.onclick = () => { const s = students.find((x) => Number(x.id) === Number(button.dataset.overviewRemove)); const c = overviewConfig(s); c.ids = c.ids.filter((id) => id !== button.dataset.point); overviewDirtyStudents.add(Number(s.id)); renderStudentOverview(); });
        body.querySelectorAll('[data-overview-student]').forEach((button) => button.onclick = () => openStudentOverviewDraft(Number(button.dataset.overviewStudent)));
    }
    function updateOverviewSelectionControls() {
        const selectedCount = students.filter((student) => overviewSelectedStudentIds.has(Number(student.id))).length;
        const hint = $('studentOverviewSelectionHint');
        if (hint) hint.textContent = `已选 ${selectedCount} 人`;
        const selectAll = $('studentOverviewSelectAll');
        if (selectAll) {
            selectAll.checked = students.length > 0 && selectedCount === students.length;
            selectAll.indeterminate = selectedCount > 0 && selectedCount < students.length;
        }
    }
    window.openStudentDifficultyTemplateEditor = function () {
        const modal = $('studentDifficultyTemplateModal');
        const host = $('studentDifficultyTemplateRows');
        host.innerHTML = `<div class="grid grid-cols-[minmax(130px,1fr)_repeat(5,minmax(54px,72px))] gap-2 px-1 text-[9px] text-slate-500"><span>模板名称</span>${overviewDifficultyLabels.map((label) => `<span>${label}</span>`).join('')}</div>${overviewTemplates.map((template) => `<div class="grid grid-cols-[minmax(130px,1fr)_repeat(5,minmax(54px,72px))] items-center gap-2 rounded-xl border border-slate-200 p-2 dark:border-slate-700"><input data-template-name="${esc(template.id)}" maxlength="30" value="${esc(template.name)}" class="glass-input min-w-0 rounded-lg px-2 py-2 text-xs" aria-label="模板名称">${studentDifficultyLevels.map(([key]) => `<input data-template-count="${esc(template.id)}" data-level="${key}" type="number" min="0" max="100" value="${Number(template.counts?.[key]) || ''}" class="glass-input w-full rounded-lg px-2 py-2 text-xs" aria-label="${esc(template.name)}${studentDifficultyLabels[key] || key}">`).join('')}</div>`).join('')}`;
        modal.classList.remove('hidden'); modal.classList.add('flex');
    };
    window.closeStudentDifficultyTemplateEditor = function () { const modal = $('studentDifficultyTemplateModal'); modal.classList.add('hidden'); modal.classList.remove('flex'); };
    window.saveStudentDifficultyTemplates = function () {
        const host = $('studentDifficultyTemplateRows');
        const nextTemplates = [];
        for (const template of overviewTemplates) {
            const name = host.querySelector(`[data-template-name="${template.id}"]`)?.value.trim() || template.name;
            const counts = {};
            host.querySelectorAll(`[data-template-count="${template.id}"]`).forEach((input) => { const count = Math.max(0, Math.min(100, Number(input.value) || 0)); if (count) counts[input.dataset.level] = count; });
            const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
            if (total < 1 || total > 100) { notify(`模板“${name}”的题数合计需为 1 到 100 道`, 'error'); return; }
            nextTemplates.push({ ...template, name, counts });
        }
        overviewTemplates = nextTemplates;
        try { localStorage.setItem(overviewTemplateStorageKey, JSON.stringify(overviewTemplates)); }
        catch (_) { notify('无法保存模板，请检查浏览器本地存储空间', 'error'); return; }
        closeStudentDifficultyTemplateEditor(); renderStudentOverview(); notify('难度模板已保存');
    };
    function renderOverviewKnowledgeCascade(host, student, config) {
        if (!host || !outline) return;
        const studentId = Number(student.id);
        const maps = outlineNodeMaps();
        const path = overviewPaths.get(studentId) || [];
        host.replaceChildren();
        let parentId = '';
        for (let level = 0; ; level += 1) {
            const options = maps.childrenOf(parentId);
            if (!options.length) break;
            const label = document.createElement('label');
            label.className = 'block text-[10px] text-slate-500';
            const title = document.createElement('span');
            title.className = 'mb-1 block text-[9px] text-slate-400';
            title.textContent = `第 ${level + 1} 级`;
            const select = document.createElement('select');
            select.className = 'glass-select w-full rounded-lg px-2 py-2 text-xs';
            select.innerHTML = `<option value="">-- 选择第 ${level + 1} 级 --</option>${options.map((node) => `<option value="${esc(node.id)}">${esc(node.title)}（${esc(studentOutlineCountLabel(node))}）</option>`).join('')}`;
            if (path[level] && options.some((node) => String(node.id) === String(path[level]))) select.value = String(path[level]);
            select.onchange = () => {
                const nextPath = path.slice(0, level);
                if (select.value) nextPath[level] = select.value;
                overviewPaths.set(studentId, nextPath);
                renderStudentOverview();
            };
            label.append(title, select);
            host.appendChild(label);
            if (!select.value) break;
            parentId = select.value;
        }
        const selectedId = path[path.length - 1];
        if (selectedId) {
            const node = maps.nodeMap.get(String(selectedId));
            const actions = document.createElement('div');
            actions.className = 'flex items-center gap-2 pt-1';
            const selectedName = document.createElement('span');
            selectedName.className = 'min-w-0 flex-1 truncate text-[10px] text-slate-500';
            selectedName.textContent = node?.path_text || node?.title || '';
            const confirm = document.createElement('button');
            confirm.type = 'button';
            confirm.className = 'glass-btn-primary shrink-0 rounded-lg px-3 py-1.5 text-[10px] font-semibold';
            confirm.textContent = '确定';
            confirm.disabled = config.ids.includes(String(selectedId)) || config.ids.length >= 3;
            confirm.title = confirm.disabled ? (config.ids.length >= 3 ? '每名学生最多添加 3 个知识点' : '该知识点已添加') : '添加所选知识点';
            confirm.onclick = () => {
                if (confirm.disabled) return;
                config.ids.push(String(selectedId));
                overviewDirtyStudents.add(studentId);
                overviewPaths.delete(studentId);
                renderStudentOverview();
            };
            actions.append(selectedName, confirm);
            host.appendChild(actions);
        }
    }
    window.toggleStudentOverview = function (open) {
        const section = $('studentWorkspaceSection');
        // On phones the workspace itself is the scroll container; the overview
        // is an absolute overlay, so it must be shown from the top of the
        // scrolled area instead of inheriting a deep list offset.
        if (open && section) section.scrollTop = 0;
        $('studentOverview')?.classList.toggle('hidden', !open);
        if (open) {
            $('studentOverviewStatus').textContent = '正在加载学生档案…';
            (async () => {
                await loadOutline();
                await loadStudentCustomOutline(true);
                await refreshStudentOverviewFromProfiles();
            })();
        }
    };
    function buildStudentOverviewPracticeConfig(student) {
        const config = overviewConfig(student);
        const count = Math.max(1, Math.min(100, Number(config.count) || 15));
        const difficultyCounts = Object.fromEntries(Object.entries(normalizeOverviewDifficultyCounts(config.counts)).filter(([, value]) => Number(value) > 0));
        const total = Object.values(difficultyCounts).reduce((sum, value) => sum + value, 0);
        if (config.source === 'k12') {
            if (!config.k12Ids.length || config.k12Ids.length > 3) throw new Error('请选择 1 到 3 个 K12 标签');
            return { scope_system: 'k12', count, time_limit_minutes: 25, difficulties: studentDifficultyLevels.map(([key]) => key), difficulty_counts: difficultyCounts, difficulty_template_id: config.templateId || '', question_types: ['single_choice'], allow_repeat: true, exclude_recent_days: 0, shortage_policy: 'allow_shortage', k12_node_ids: config.k12Ids.slice() };
        }
        if (config.source === 'custom') {
            if (!config.customIds.length || config.customIds.length > 3) throw new Error('请选择 1 到 3 个自定义大纲节点');
            if (total && total !== count) throw new Error(`五档题数合计 ${total}，应与题量 ${count} 一致`);
            return { scope_system: 'custom', count, time_limit_minutes: 25, difficulties: studentDifficultyLevels.map(([key]) => key),
                difficulty_counts: difficultyCounts, difficulty_template_id: config.templateId || '', question_types: ['single_choice'],
                allow_repeat: true, exclude_recent_days: 0, shortage_policy: 'allow_shortage', custom_node_ids: config.customIds.slice(), knowledge_scope_override: true };
        }
        if (!config.ids.length || config.ids.length > 3) throw new Error('请选择 1 到 3 个学科网大纲知识点');
        if (total && total !== count) throw new Error(`五档题数合计 ${total}，应与题量 ${count} 一致`);
        return { scope_system: 'outline', count, time_limit_minutes: 25, difficulties: studentDifficultyLevels.map(([key]) => key),
            difficulty_counts: difficultyCounts, difficulty_template_id: config.templateId || '', question_types: ['single_choice'],
            allow_repeat: true, exclude_recent_days: 0, shortage_policy: 'allow_shortage', knowledge_point_ids: config.ids.slice(), knowledge_scope_override: true };
    }
    async function persistStudentOverviewConfig(student) {
        const config = buildStudentOverviewPracticeConfig(student);
        if (config.scope_system === 'k12') {
            const result = await api(`/api/students/${student.id}/k12-practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config }) });
            const profile = await api(`/api/students/${student.id}`);
            student.k12_practice_config = profile.k12_practice_config || result;
            const markerConfig = { ...(profile.practice_config?.config || {}), scope_system: 'k12' };
            const profileConfig = await api(`/api/students/${student.id}/practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config: markerConfig }) });
            student.practice_config = profileConfig;
            overviewConfigs.set(Number(student.id), { ...overviewConfig(student), source: 'k12', k12Ids: config.k12_node_ids.slice(), counts: { ...config.difficulty_counts }, count: config.count, time: 25, templateId: config.difficulty_template_id });
            overviewDirtyStudents.delete(Number(student.id));
            return result;
        }
        if (config.scope_system === 'custom') {
            const result = await api(`/api/students/${student.id}/practice-config`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config }) });
            const profile = await api(`/api/students/${student.id}`);
            student.practice_config = profile.practice_config || result;
            overviewConfigs.set(Number(student.id), { ...overviewConfig(student), source: 'custom', customIds: config.custom_node_ids.slice(), counts: { ...config.difficulty_counts }, count: config.count, time: 25, templateId: config.difficulty_template_id });
            overviewDirtyStudents.delete(Number(student.id));
            return result;
        }
        const weakPointResult = await api(`/api/students/${student.id}/weak-points`);
        const weakPoints = (weakPointResult.items || []).filter((item) => item.source_system === 'outline');
        const selected = new Set(config.knowledge_point_ids);
        const kept = new Set();
        for (const item of weakPoints) {
            const pointId = String(item.point_id || '');
            if (selected.has(pointId) && item.status !== 'dismissed' && !kept.has(pointId)) {
                if (item.status !== 'confirmed') await api(`/api/students/${student.id}/weak-points/${item.id}`, {
                    method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                    body: JSON.stringify({ status: 'confirmed' })
                });
                kept.add(pointId);
            } else if ((item.status === 'confirmed' && !selected.has(pointId)) || (selected.has(pointId) && item.status === 'confirmed')) {
                await api(`/api/students/${student.id}/weak-points/${item.id}`, {
                    method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                    body: JSON.stringify({ status: 'cancelled' })
                });
            }
        }
        for (const pointId of config.knowledge_point_ids) {
            if (kept.has(pointId)) continue;
            const point = outlineNodeMaps().nodeMap.get(String(pointId));
            if (!point) throw new Error(`知识点已从学科网大纲移除：${pointId}`);
            await api(`/api/students/${student.id}/weak-points`, {
                method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({ original_tag: point.title, point_id: pointId, source: 'manual', status: 'confirmed' })
            });
        }
        const result = await api(`/api/students/${student.id}/practice-config`, {
            method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ config })
        });
        const profile = await api(`/api/students/${student.id}`);
        student.practice_config = profile.practice_config || result;
        student.weak_point_records = profile.weak_point_records || [];
        overviewConfigs.set(Number(student.id), { ...overviewConfig(student), ids: config.knowledge_point_ids.slice(), counts: { ...config.difficulty_counts }, count: config.count, time: 25, templateId: config.difficulty_template_id });
        overviewDirtyStudents.delete(Number(student.id));
        return result;
    }
    window.saveStudentOverviewConfigs = async function () {
        $('studentOverviewStatus').textContent = `正在保存 ${students.length} 名学生的配置…`;
        const failures = [];
        let savedCount = 0;
        for (const student of students) {
            try { await persistStudentOverviewConfig(student); savedCount += 1; }
            catch (error) { failures.push(`${student.name}：${error.message}`); }
        }
        $('studentOverviewStatus').textContent = failures.length
            ? `已保存 ${savedCount}/${students.length} 名学生；未保存：${failures.join('；')}`
            : `已将 ${savedCount} 名学生的知识点、难度模板、题量和 25 分钟限时保存到学生档案。`;
        if (!failures.length) notify('总览台配置已同步到学生档案');
        renderStudentOverview();
    };
    async function refreshStudentOverviewFromProfiles() {
        if (!$('studentOverview') || $('studentOverview').classList.contains('hidden')) return ['总览台当前未打开'];
        const status = $('studentOverviewStatus');
        status.textContent = '正在从学生档案同步配置和今日练习…';
        if (!await loadStudents()) return ['学生档案读取失败'];
        renderStudentOverview();
        const today = beijingCalendarDate();
        const failures = [];
        await Promise.all(students.map(async (listedStudent) => {
            overviewDrafts.delete(Number(listedStudent.id));
            try {
                const draftList = await api(`/api/students/${listedStudent.id}/practice-drafts`);
                if (!overviewDirtyStudents.has(Number(listedStudent.id))) {
                    const saved = listedStudent.practice_config?.config || {};
                    const confirmedIds = (listedStudent.weak_point_records || []).filter((item) => item.status === 'confirmed' && item.point_id).map((item) => String(item.point_id));
                    const k12Saved = listedStudent.k12_practice_config?.config || {};
                    const savedScope = saved.scope_system;
                    const useCustom = savedScope === 'custom';
                    const useK12 = savedScope === 'k12' || (savedScope !== 'outline' && savedScope !== 'custom' && !saved.knowledge_point_ids?.length && k12Saved.scope_system === 'k12');
                    overviewConfigs.set(Number(listedStudent.id), {
                        source: useCustom ? 'custom' : useK12 ? 'k12' : 'outline',
                        ids: (saved.knowledge_point_ids || confirmedIds).slice(0, 3),
                        k12Ids: (k12Saved.k12_node_ids || []).slice(0, 3),
                        customIds: Array.isArray(saved.custom_node_ids) ? saved.custom_node_ids.map(String).slice(0, 3) : [],
                        count: Number((useK12 ? k12Saved : saved).count) || 15,
                        time: 25,
                        counts: normalizeOverviewDifficultyCounts((useK12 ? k12Saved : saved).difficulty_counts),
                        templateId: (useK12 ? k12Saved : saved).difficulty_template_id || '',
                    });
                }
                const selectedSource = overviewConfig(listedStudent).source;
                const latest = (draftList.items || []).filter((draft) => {
                    const draftScope = draft.config?.scope_system || 'outline';
                    return draft.practice_date === today
                        && draft.status !== 'superseded'
                        && draftScope === selectedSource;
                })
                    .sort((left, right) => Number(right.version || 0) - Number(left.version || 0)
                        || String(right.updated_at || right.created_at || '').localeCompare(String(left.updated_at || left.created_at || '')))[0];
                if (latest?.id) overviewDrafts.set(Number(listedStudent.id), await api(`/api/students/${listedStudent.id}/practice-drafts/${latest.id}`));
                else overviewDrafts.delete(Number(listedStudent.id));
            } catch (error) { failures.push(`${listedStudent.name}：${error.message}`); }
        }));
        renderStudentOverview();
        renderStudentOverviewResults();
        status.textContent = failures.length ? `已同步；${failures.length} 名学生读取失败：${failures.join('；')}` : `已同步 ${students.length} 名学生档案及今日最新练习。`;
        return failures;
    }
    window.generateStudentOverviewDrafts = async function () {
        const status = $('studentOverviewStatus');
        if (!students.length) return;
        const selectedStudents = students.filter((student) => overviewSelectedStudentIds.has(Number(student.id)));
        if (!selectedStudents.length) { notify('请先勾选要生成练习的学生', 'error'); return; }
        selectedStudents.forEach((student) => overviewDrafts.delete(Number(student.id)));
        for (let index = 0; index < selectedStudents.length; index += 1) {
            const student = selectedStudents[index];
            const config = overviewConfig(student);
            try {
                status.textContent = `正在生成 ${index + 1}/${selectedStudents.length}：${student.name}`;
                await persistStudentOverviewConfig(student);
                const savedConfig = buildStudentOverviewPracticeConfig(student);
                const endpoint = savedConfig.scope_system === 'k12' ? 'k12-practice-drafts' : 'practice-drafts';
                const created = await api(`/api/students/${student.id}/${endpoint}`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(Object.assign({ replace_current: true }, savedConfig)) });
                const draft = created.id ? await api(`/api/students/${student.id}/practice-drafts/${created.id}`) : created;
                overviewDrafts.set(Number(student.id), draft);
            } catch (error) { overviewDrafts.set(Number(student.id), { error: error.message }); }
            renderStudentOverviewResults();
        }
        const completed = selectedStudents.filter((student) => !overviewDrafts.get(Number(student.id))?.error).length;
        status.textContent = `生成完成：${completed}/${selectedStudents.length} 名已勾选学生`;
    };
    function renderStudentOverviewResults() {
        const host = $('studentOverviewResults');
        host.innerHTML = Array.from(overviewDrafts.entries()).map(([studentId, draft]) => {
            const student = students.find((item) => Number(item.id) === studentId);
            if (draft.error) return `<div class="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs"><strong>${esc(student?.name || '')}</strong>：${esc(draft.error)}</div>`;
            const questions = draft.questions || [];
            const actualCount = questions.length || (draft.question_ids || []).length;
            const targetCount = Number(draft.config?.count) || actualCount;
            return `<details class="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-700 dark:bg-slate-900"><summary class="cursor-pointer text-sm font-semibold text-brand-700">${esc(student?.name || '')}<span class="ml-2 text-xs font-normal text-slate-500">${actualCount}/${targetCount} 道题 · ${esc(draft.status)}</span></summary><div class="mt-3 space-y-2">${questions.map((q, i) => `<article class="border-t border-slate-100 py-2 dark:border-slate-800"><div class="mb-1 flex items-center justify-between text-[10px] text-slate-400"><span>第 ${i + 1} 题 · ${esc(studentDifficultyLabels[q.difficulty] || q.difficulty || '')}</span></div><div class="text-xs leading-6" data-overview-question="${studentId}-${i}"></div></article>`).join('')}<button type="button" data-overview-open="${studentId}" class="glass-btn mt-2 rounded-lg px-3 py-2 text-xs">打开并手动替换</button></div></details>`;
        }).join('');
        overviewDrafts.forEach((draft, studentId) => (draft.questions || []).forEach((question, index) => { const node = document.querySelector(`[data-overview-question="${studentId}-${index}"]`); if (node && typeof renderQuestionPreviewContent === 'function') renderQuestionPreviewContent(node, question.content, { includeImages: true, imagePaths: question.question_image_paths || question.image_paths }); }));
        host.querySelectorAll('[data-overview-open]').forEach((button) => button.onclick = () => openStudentOverviewDraft(Number(button.dataset.overviewOpen)));
    }
    async function openStudentOverviewDraft(studentId) {
        const student = students.find((item) => Number(item.id) === studentId);
        let draft = overviewDrafts.get(studentId);
        if (!student) return;
        selectedStudent = window.__selectedStudent = preserveStudentListStatus(await api(`/api/students/${studentId}`));
        await selectStudent(studentId);
        if (draft?.id) await openDraft(draft.id);
        toggleStudentOverview(false);
        $('studentDraftEditor')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    window.publishStudentOverviewDrafts = async function () {
        const selectedIds = new Set(students.filter((student) => overviewSelectedStudentIds.has(Number(student.id))).map((student) => Number(student.id)));
        if (!selectedIds.size) { notify('请先勾选要审核发布的学生', 'error'); return; }
        const refreshFailures = await refreshStudentOverviewFromProfiles();
        if (refreshFailures?.length) { notify('学生档案或最新草稿未能全部读取，已暂停批量发布以免使用旧版本', 'error'); return; }
        const entries = Array.from(overviewDrafts.entries()).filter(([studentId, draft]) => selectedIds.has(Number(studentId)) && draft?.id && ['draft', 'reviewed'].includes(draft.status) && (draft.question_ids || []).length);
        const alreadyPublished = Array.from(overviewDrafts.entries()).filter(([studentId, draft]) => selectedIds.has(Number(studentId)) && draft?.status === 'published').length;
        if (!entries.length) { notify(alreadyPublished ? `今日最新练习已有 ${alreadyPublished} 份发布完成，无待发布草稿` : '没有包含题目的待审核草稿', alreadyPublished ? 'info' : 'error'); return; }
        if (!window.confirm(`将审核并发布 ${entries.length} 名已勾选学生的最新待审核练习；已发布的版本会保留并跳过。是否继续？`)) return;
        const failures = [];
        for (const [studentId, original] of entries) {
            try {
                const draft = await api(`/api/students/${studentId}/practice-drafts/${original.id}`);
                if (!['draft', 'reviewed'].includes(draft.status)) { overviewDrafts.set(studentId, draft); continue; }
                if (!(draft.question_ids || []).length) throw new Error('草稿没有题目，已跳过发布');
                const items = (draft.items || []).map((item) => ({ question_id: item.question_id, selection_source: item.selection_source || 'auto', replacement_of_question_id: item.replacement_of_question_id }));
                const reviewed = await api(`/api/students/${studentId}/practice-drafts/${original.id}`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ items, status: 'reviewed' }) });
                await api(`/api/students/${studentId}/practice-drafts/${original.id}/publish`, { method: 'POST', headers: tokenHeaders() });
                overviewDrafts.set(studentId, await api(`/api/students/${studentId}/practice-drafts/${original.id}`));
            } catch (error) { failures.push(`${students.find((item) => Number(item.id) === studentId)?.name || studentId}：${error.message}`); }
        }
        const finalRefreshFailures = await refreshStudentOverviewFromProfiles();
        renderStudentOverviewResults();
        $('studentOverviewStatus').textContent = failures.length || finalRefreshFailures?.length
            ? `发布完成；${failures.length} 名学生未能发布：${failures.join('；')}${finalRefreshFailures?.length ? `；${finalRefreshFailures.length} 名学生刷新失败` : ''}`
            : `已审核并发布 ${entries.length} 名学生的最新练习；已发布版本保持不变。请继续同步模块五题包使其生效。`;
    };
    window.loadStudentCandidates = loadStudentCandidates; window.changeCandidatePage = function (delta) { candidatePage = Math.max(1, Math.min(candidatePages, candidatePage + delta)); loadStudentCandidates(); };
    function renderCandidates(result) {
        const typeValue = activeDraft?.config?.scope_system === 'k12'
            ? ($('studentK12Type')?.value || 'single_choice')
            : ($('studentPracticeType')?.value || 'single_choice');
        const typeLabel = studentQuestionTypeLabels[typeValue] || '当前题型';
        const availableTotal = Number(result.available_total || 0);
        const typeBreakdown = Object.entries(result.available_by_type || {})
            .map(([type, count]) => `${studentQuestionTypeLabels[type] || type} ${Number(count) || 0} 题`)
            .join('，');
        const diagnosis = result.total === 0 && availableTotal > 0
            ? ` · ${typeLabel} 0 题；范围共 ${availableTotal} 题（${typeBreakdown || '题型分布未知'}）`
            : '';
        $('studentCandidatePage').textContent = `${result.page} / ${result.total_pages} · ${typeLabel} ${result.total} 题${diagnosis}`;
        const gradeHint = $('studentCandidateGradeHint');
        if (gradeHint) {
            if (activeDraft?.config?.scope_system === 'k12') {
                gradeHint.textContent = 'K12 候选题沿用 BKT 年级/册次上限';
            } else {
                const ceiling = String(result.grade_ceiling || '');
                const blocked = Number(result.grade_filtered_count || 0);
                gradeHint.textContent = ceiling
                    ? `已按 ${ceiling} 过滤${blocked ? `（跳过 ${blocked} 道高年级题）` : ''}`
                    : '不限年级：可能看到更高年级的题';
            }
        }
        $('studentCandidates').innerHTML = candidateCache.length
            ? candidateCache.map((item) => `<article class="rounded-2xl border border-slate-200/80 bg-white/80 p-3 shadow-sm dark:border-slate-700/70 dark:bg-slate-800/80">
                <div class="flex items-start gap-2">
                    <div class="min-w-0 flex-1">
                        <div class="mb-2 flex flex-wrap items-center gap-1.5">${studentQuestionBadges(item, item.source_question_id)}</div>
                        <div data-candidate-content="${item.source_question_id}" class="student-question-preview text-xs leading-6 text-slate-800 dark:text-slate-100"></div>
                        <div class="mt-2 flex flex-wrap gap-1">${studentAnswerToggleMarkup(item.source_question_id, item)}</div>
                        ${studentAnswerPanelMarkup(item.source_question_id)}
                    </div>
                </div>
            </article>`).join('')
            : '<p class="text-xs text-slate-400">暂无符合条件的题目</p>';
        candidateCache.forEach((item) => {
            const node = document.querySelector(`[data-candidate-content="${item.source_question_id}"]`);
            if (node && typeof renderQuestionPreviewContent === 'function') renderQuestionPreviewContent(node, item.content, { includeImages: true, imagePaths: item.question_image_paths || item.image_paths });
        });
        syncStudentAnswers();
    }

    async function openDraft(id) {
        const requestId = studentSelectionRequest;
        const studentId = Number(selectedStudent?.id);
        try {
            const draft = await api(`/api/students/${studentId}/practice-drafts/${id}`);
            if (requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== studentId) return;
            activeDraft = draft;
            candidatePage = 1;
            replacementPickerIndex = null;
            await loadStudentCandidates(requestId, studentId);
            if (requestId === studentSelectionRequest && Number(selectedStudent?.id) === studentId) renderDraftEditor();
        } catch (error) { if (requestId === studentSelectionRequest) notify(error.message, 'error'); }
    }
    function renderDraftEditor() {
        const editor = $('studentDraftEditor');
        editor.classList.remove('hidden');
        const items = activeDraft.items || [];
        const wrongCount = items.filter((item) => ['wrong_book', 'wrong_book_today'].includes(item.selection_source)).length;
        const sourceLabels = { wrong_book: '错题回炉', wrong_book_today: '昨日错题回炉', bkt_auto: 'BKT 薄弱强化', bkt_teacher_designated: 'BKT 薄弱强化', bkt_probe: 'BKT 探查', bkt_related: '相关知识点拓展', bkt_scope_expand: '练习范围拓展', bkt_recent: '近期题目补足' };
        const editable = ['draft', 'reviewed'].includes(activeDraft.status);
        const wrongPlaceholder = wrongCount ? '' : '<div class="rounded-xl border border-dashed border-amber-200 bg-amber-50/40 p-4 text-center text-xs text-amber-700">错题区暂无导入题目</div><div class="my-3 flex items-center gap-2 text-[10px] font-semibold text-slate-400"><span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span>今日新题<span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span></div>';
        const publishLabel = activeDraft.status === 'published' ? '已发布练习（待同步题包）' : activeDraft.status === 'superseded' ? '旧版不可发布' : '审核并发布练习';
        editor.innerHTML = `<div class="flex items-center justify-between gap-2"><div class="flex flex-wrap items-center gap-2"><p class="text-xs font-bold text-slate-700 dark:text-slate-100">${esc(activeDraft.title)} · ${items.length} 题 · 限时 ${studentDraftTimeLimitLabel(activeDraft.config)}</p>${studentDraftStatusBadge(activeDraft.status)}</div><div class="flex flex-wrap justify-end gap-2"><button type="button" id="studentDraftClear" class="rounded-xl border border-rose-200 px-3 py-2 text-xs text-rose-500" ${editable && items.length ? '' : 'disabled'}>一键清空题目</button><button type="button" id="studentDraftSave" class="glass-btn rounded-xl px-3 py-2 text-xs" ${editable ? '' : 'disabled'}>保存修改</button><button type="button" id="studentDraftPublish" class="glass-btn-primary rounded-xl px-3 py-2 text-xs" ${editable ? '' : 'disabled'}>${publishLabel}</button></div></div><div id="studentDraftItems" class="mt-3 space-y-3"></div>`;
        const list = $('studentDraftItems');
        list.innerHTML = items.length
            ? wrongPlaceholder + items.map((item, index) => {
                const isWrongBookItem = ['wrong_book', 'wrong_book_today'].includes(item.selection_source);
                const previousItem = items[index - 1];
                const showNormalDivider = index > 0 && isWrongBookItem !== ['wrong_book', 'wrong_book_today'].includes(previousItem?.selection_source);
                const question = item.question || item.snapshot || {};
                const quotas = activeDraft.config?.difficulty_counts || {};
                const hasDifficultyQuotas = Object.values(quotas).some((value) => Number(value) > 0);
                const otherDifficultyCounts = {};
                if (hasDifficultyQuotas) {
                    items.forEach((other, otherIndex) => {
                        if (otherIndex === index) return;
                        if (['wrong_book', 'wrong_book_today'].includes(other.selection_source)) return;
                        const question = other.question || other.snapshot || {};
                        if (question.difficulty) otherDifficultyCounts[question.difficulty] = (otherDifficultyCounts[question.difficulty] || 0) + 1;
                    });
                }
                const replaceCandidates = candidateCache.filter((candidate) => Number(candidate.source_question_id) !== Number(item.question_id)
                    && (!hasDifficultyQuotas || (Number(quotas[candidate.difficulty]) > Number(otherDifficultyCounts[candidate.difficulty] || 0))));
                const formatIssueMarked = hasFormatIssueTag(question);
                return `${showNormalDivider ? `<div class="my-3 flex items-center gap-2 text-[10px] font-semibold text-slate-400"><span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span>${isWrongBookItem ? '错题区' : '今日新题'}<span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span></div>` : ''}<article class="rounded-2xl border ${isWrongBookItem ? 'border-amber-200 bg-amber-50/60 dark:border-amber-900/50 dark:bg-amber-950/20' : 'border-slate-200/80 bg-white/80 dark:border-slate-700/70 dark:bg-slate-800/80'} p-3 shadow-sm">
                    <div class="flex items-start gap-2">
                        <div class="min-w-0 flex-1">
                            <div class="mb-2 flex flex-wrap items-center gap-1.5">${studentQuestionBadges(question, item.question_id)}</div>
                            <div data-draft-content="${index}" class="student-question-preview text-sm leading-7 text-slate-800 dark:text-slate-100"></div>
                            <p class="mt-2 text-[10px] ${isWrongBookItem ? 'text-amber-700 dark:text-amber-300' : 'text-slate-400'}">${sourceLabels[item.selection_source] || (isWrongBookItem ? '错题区' : '今日新题')}${item.replacement_of_question_id ? ` · 替换 #${esc(item.replacement_of_question_id)}` : ''}</p>
                            ${editable ? `<div class="mt-2"><button type="button" data-toggle-replace="${index}" aria-expanded="${replacementPickerIndex === index}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">预览候选并替换</button><div data-replace-picker="${index}" class="${replacementPickerIndex === index ? '' : 'hidden'} mt-2 space-y-2 rounded-xl border border-slate-200 p-2 dark:border-slate-700"><p class="text-xs font-semibold text-slate-600 dark:text-slate-300">候选题 · 当前页 ${replaceCandidates.length} 道</p>${replaceCandidates.length ? replaceCandidates.map((candidate) => `<article class="rounded-lg border border-slate-200 bg-white/70 p-2 dark:border-slate-700 dark:bg-slate-800/70"><div class="mb-2 flex flex-wrap items-center gap-1.5">${studentQuestionBadges(candidate, candidate.source_question_id)}</div><div data-replace-preview="${index}" data-candidate-id="${candidate.source_question_id}" class="student-question-preview min-w-0 overflow-x-auto text-xs leading-6 text-slate-800 dark:text-slate-100"></div><div class="mt-2 flex flex-wrap gap-1"><button type="button" data-replace-candidate="${candidate.source_question_id}" data-replace-item="${index}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">替换为此题</button>${studentAnswerToggleMarkup(candidate.source_question_id, candidate)}</div>${studentAnswerPanelMarkup(candidate.source_question_id)}</article>`).join('') : '<p class="rounded-lg border border-dashed border-slate-200 px-3 py-3 text-center text-[10px] text-slate-400">当前页没有符合题型、知识点和难度配额的候选题，可翻页或调整候选题池筛选条件。</p>'}<div class="flex items-center justify-between"><button type="button" data-replace-page="-1" class="glass-btn rounded-lg px-2 py-1 text-[10px]" ${candidatePage <= 1 ? 'disabled' : ''}>上一页</button><span class="text-[10px] text-slate-400">${candidatePage} / ${candidatePages}</span><button type="button" data-replace-page="1" class="glass-btn rounded-lg px-2 py-1 text-[10px]" ${candidatePage >= candidatePages ? 'disabled' : ''}>下一页</button></div></div></div>` : ''}
                            <div class="mt-2 flex flex-wrap gap-1">${studentAnswerToggleMarkup(item.question_id, question)}<button type="button" data-mark-format="${index}" class="${formatIssueMarked ? 'rounded-lg border border-rose-200 bg-rose-50 px-2 py-1 text-[10px] text-rose-700' : 'rounded-lg border border-rose-200 px-2 py-1 text-[10px] text-rose-500 hover:bg-rose-50'}" ${formatIssueMarked || !item.question_id ? 'disabled' : ''}>${formatIssueMarked ? '已标注格式问题' : '标注格式问题'}</button><button type="button" data-move-up="${index}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">上移</button><button type="button" data-move-down="${index}" class="glass-btn rounded-lg px-2 py-1 text-[10px]">下移</button><button type="button" data-remove-item="${index}" class="rounded-lg px-2 py-1 text-[10px] text-rose-500">移除</button></div>
                            ${studentAnswerPanelMarkup(item.question_id)}
                        </div>
                    </div>
                </article>`;
            }).join('')
            : '<div class="rounded-xl border border-dashed border-amber-200 bg-amber-50/40 p-4 text-center text-xs text-amber-700">错题区暂无导入题目</div>';
        items.forEach((item, index) => {
            const node = document.querySelector(`[data-draft-content="${index}"]`);
            const content = item.question?.content || item.snapshot?.content || '';
            const question = item.question || item.snapshot || {};
            if (node && typeof renderQuestionPreviewContent === 'function') renderQuestionPreviewContent(node, content, { includeImages: true, imagePaths: question.question_image_paths || question.image_paths });
        });
        list.querySelectorAll('[data-replace-preview]').forEach((node) => {
            const candidate = candidateCache.find((item) => Number(item.source_question_id) === Number(node.dataset.candidateId));
            if (candidate && typeof renderQuestionPreviewContent === 'function') renderQuestionPreviewContent(node, candidate.content, { includeImages: true, imagePaths: candidate.question_image_paths || candidate.image_paths });
        });
        syncStudentAnswers();
        list.querySelectorAll('[data-move-up]').forEach((button) => button.onclick = () => moveDraftItem(Number(button.dataset.moveUp), -1));
        list.querySelectorAll('[data-move-down]').forEach((button) => button.onclick = () => moveDraftItem(Number(button.dataset.moveDown), 1));
        list.querySelectorAll('[data-remove-item]').forEach((button) => button.onclick = async () => {
            activeDraft.items.splice(Number(button.dataset.removeItem), 1);
            candidatePage = 1;
            await loadStudentCandidates();
            renderDraftEditor();
        });
        list.querySelectorAll('[data-mark-format]').forEach((button) => button.onclick = async () => {
            const item = activeDraft.items[Number(button.dataset.markFormat)];
            const questionId = Number(item?.question_id);
            if (!questionId) return;
            try {
                const result = await api(`/api/questions/${questionId}/format-issue`, { method: 'POST', headers: tokenHeaders() });
                const updateQuestion = (question) => ({ ...(question || {}), tags: result.tags, format_issue_marked: true });
                item.question = updateQuestion(item.question);
                item.snapshot = updateQuestion(item.snapshot);
                renderDraftEditor();
                notify('已标记格式问题，可在模块一的格式错误筛选中找到这道题');
            } catch (error) { notify(error.message, 'error'); }
        });
        list.querySelectorAll('[data-toggle-replace]').forEach((button) => button.onclick = async () => {
            const index = Number(button.dataset.toggleReplace);
            replacementPickerIndex = replacementPickerIndex === index ? null : index;
            if (replacementPickerIndex !== null && !candidateCache.length) await loadStudentCandidates();
            renderDraftEditor();
        });
        list.querySelectorAll('[data-replace-page]').forEach((button) => button.onclick = async () => {
            candidatePage = Math.max(1, Math.min(candidatePages, candidatePage + Number(button.dataset.replacePage || 0)));
            await loadStudentCandidates();
            renderDraftEditor();
        });
        list.querySelectorAll('[data-replace-candidate]').forEach((button) => button.onclick = async () => {
            const index = Number(button.dataset.replaceItem);
            const candidate = candidateCache.find((item) => Number(item.source_question_id) === Number(button.dataset.replaceCandidate));
            if (!candidate || !activeDraft.items[index]) return;
            const oldId = activeDraft.items[index].question_id;
            activeDraft.items[index] = { ...activeDraft.items[index], question_id: candidate.source_question_id, question: candidate, snapshot: candidate, selection_source: 'candidate', replacement_of_question_id: oldId };
            replacementPickerIndex = null;
            candidatePage = 1;
            await loadStudentCandidates();
            renderDraftEditor();
            notify(`已将第 ${index + 1} 题替换为 #${candidate.source_question_id}；替换已暂存在草稿中，请点击顶部“保存修改”或“审核并发布练习”完成确认`);
        });
        $('studentDraftSave').onclick = saveDraft;
        $('studentDraftPublish').onclick = publishDraft;
        $('studentDraftClear').onclick = clearActiveDraftItems;
    }
    function moveDraftItem(index, direction) { const target = index + direction; if (!activeDraft || target < 0 || target >= activeDraft.items.length) return; const item = activeDraft.items.splice(index, 1)[0]; activeDraft.items.splice(target, 0, item); renderDraftEditor(); }
    async function saveDraft() { try { activeDraft = await api(`/api/students/${selectedStudent.id}/practice-drafts/${activeDraft.id}`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ items: activeDraft.items.map((item) => ({ question_id: item.question_id, selection_source: item.selection_source || 'manual', replacement_of_question_id: item.replacement_of_question_id })), status: 'reviewed' }) }); await renderDrafts(); renderDraftEditor(); notify('草稿已保存并标记为已审核，仍需审核发布并同步模块五题包'); } catch (error) { notify(error.message, 'error'); } }
    async function publishDraft() { if (!activeDraft || !['draft', 'reviewed'].includes(activeDraft.status)) return; const isReviewCopy = Boolean(activeDraft.config?.reviewed_from_draft_id); try { activeDraft = await api(`/api/students/${selectedStudent.id}/practice-drafts/${activeDraft.id}`, { method: 'PUT', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify({ items: activeDraft.items.map((item) => ({ question_id: item.question_id, selection_source: item.selection_source || 'manual', replacement_of_question_id: item.replacement_of_question_id })), status: 'reviewed' }) }); activeDraft = await api(`/api/students/${selectedStudent.id}/practice-drafts/${activeDraft.id}/publish`, { method: 'POST', headers: tokenHeaders() }); await loadStudents(); await renderDrafts(); renderDraftEditor(); notify(isReviewCopy ? '复核版已发布练习列表，请导出并同步模块五题包使其生效' : '练习已发布；请继续导出并同步模块五题包'); } catch (error) { notify(error.message, 'error'); } }
    async function clearActiveDraftItems() {
        if (!activeDraft || !['draft', 'reviewed'].includes(activeDraft.status) || !(activeDraft.items || []).length) return;
        if (!window.confirm(`确定清空“${activeDraft.title || '当前草稿'}”中的 ${activeDraft.items.length} 道题吗？草稿版本会保留，但题目不可恢复。`)) return;
        try {
            activeDraft = await api(`/api/students/${selectedStudent.id}/practice-drafts/${activeDraft.id}/clear`, { method: 'POST', headers: tokenHeaders() });
            await renderDrafts();
            candidatePage = 1;
            await loadStudentCandidates();
            renderDraftEditor();
            notify('已一键清空当前草稿题目');
        } catch (error) { notify(error.message, 'error'); }
    }
    function updateDraftDeleteControls() { const button = $('studentDraftDeleteSelected'); const count = selectedDraftIds.size; if (button) { button.disabled = !count; button.textContent = count ? `删除选中版本（${count}）` : '删除选中版本'; } const selectAll = $('studentDraftSelectAll'); const boxes = Array.from(document.querySelectorAll('[data-draft-select]')); if (selectAll) { selectAll.checked = boxes.length > 0 && boxes.every((item) => item.checked); selectAll.indeterminate = boxes.some((item) => item.checked) && !selectAll.checked; } }
    function renderDraftsList(items) {
        const container = $('studentDrafts');
        if (!container) return;
        selectedDraftIds = new Set(Array.from(selectedDraftIds).filter((id) => items.some((item) => Number(item.id) === id)));
        const latestFirst = [...items].sort((left, right) =>
            String(right.created_at || '').localeCompare(String(left.created_at || ''))
            || String(right.practice_date || '').localeCompare(String(left.practice_date || ''))
            || Number(right.version || 0) - Number(left.version || 0)
            || Number(right.id || 0) - Number(left.id || 0));
        const reviewSection = selectedStudent?.yesterday_practice_status === 'not_completed'
            ? `<div class="mt-3 flex flex-wrap items-end gap-2 rounded-xl border border-amber-200 bg-amber-50/70 p-3">${latestFirst.length ? `<label class="min-w-48 flex-1 text-[10px] font-semibold text-amber-800">昨日未完成 · 选择草稿版本<select id="studentRerunDraftSelect" class="glass-select mt-1 w-full rounded-lg px-2 py-2 text-xs">${latestFirst.map((item) => `<option value="${item.id}">${esc(item.practice_date || '日期未知')} · v${item.version} · ${item.question_ids.length} 题 · ${esc(({ draft: '待审核', reviewed: '已审核，待发布练习', published: '已发布练习，待同步题包', superseded: '旧版不可发布' })[item.status] || item.status)}</option>`).join('')}</select></label><button id="studentCreateReviewCopy" type="button" class="glass-btn-primary rounded-lg px-3 py-2 text-xs font-semibold"><i class="fa-solid fa-rotate-right mr-1" aria-hidden="true"></i>建立今日复核版</button>` : '<p class="text-xs text-amber-800">昨日未完成，暂无可复核的练习草稿。</p>'}</div>`
            : '';
        const draftsMarkup = latestFirst.length
            ? `<div class="mb-2 flex items-center justify-between gap-2 rounded-xl bg-slate-50 px-3 py-2"><label class="flex items-center gap-2 text-[10px] text-slate-500"><input id="studentDraftSelectAll" type="checkbox">选择版本</label><button id="studentDraftDeleteSelected" type="button" class="rounded-lg px-2 py-1 text-[10px] text-rose-500" disabled>删除选中版本</button></div>${latestFirst.map((item) => `<div class="flex items-center gap-2 rounded-2xl border border-slate-200/80 bg-white/70 px-3 py-2 dark:border-slate-700/70 dark:bg-slate-800/70"><input type="checkbox" data-draft-select="${item.id}" ${selectedDraftIds.has(Number(item.id)) ? 'checked' : ''} aria-label="选择第 ${item.version} 版练习"><button type="button" data-draft-id="${item.id}" class="min-w-0 flex flex-1 items-center justify-between text-left hover:text-brand-600"><span class="truncate text-xs font-semibold text-slate-600 dark:text-slate-200">${esc(item.title)} · ${esc(item.practice_date || '日期未知')} · v${item.version}</span><span class="ml-2 flex shrink-0 items-center gap-1.5 text-[10px] text-slate-400">${item.question_ids.length} 题 ${studentDraftStatusBadge(item.status)}</span></button></div>`).join('')}`
            : '<p class="text-xs text-slate-400">暂无练习草稿</p>';
        container.innerHTML = `${draftsMarkup}${reviewSection}`;
        container.querySelectorAll('[data-draft-id]').forEach((button) => button.onclick = () => openDraft(Number(button.dataset.draftId)));
        container.querySelectorAll('[data-draft-select]').forEach((input) => input.onchange = () => {
            const id = Number(input.dataset.draftSelect);
            if (input.checked) selectedDraftIds.add(id); else selectedDraftIds.delete(id);
            updateDraftDeleteControls();
        });
        $('studentDraftSelectAll')?.addEventListener('change', (event) => {
            container.querySelectorAll('[data-draft-select]').forEach((input) => {
                input.checked = event.target.checked;
                const id = Number(input.dataset.draftSelect);
                if (event.target.checked) selectedDraftIds.add(id); else selectedDraftIds.delete(id);
            });
            updateDraftDeleteControls();
        });
        $('studentDraftDeleteSelected')?.addEventListener('click', deleteSelectedDrafts);
        $('studentCreateReviewCopy')?.addEventListener('click', async () => {
            const sourceId = Number($('studentRerunDraftSelect')?.value);
            const requestId = studentSelectionRequest;
            const studentId = Number(selectedStudent?.id);
            if (!sourceId || !studentId) return;
            try {
                const draft = await api(`/api/students/${studentId}/practice-drafts/${sourceId}/review-copy`, { method: 'POST', headers: tokenHeaders() });
                if (requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== studentId) return;
                await renderDrafts(requestId, studentId);
                await openDraft(Number(draft.id));
                $('studentDraftEditor')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                notify(`已建立今日复核草稿 v${draft.version}，检查题目后点击“审核并发布”`);
            } catch (error) { notify(error.message, 'error'); }
        });
        updateDraftDeleteControls();
    }
    async function renderDrafts(requestId = studentSelectionRequest, studentId = selectedStudent?.id) { if (!studentId) return; try { const result = await api(`/api/students/${studentId}/practice-drafts`); if (requestId !== studentSelectionRequest || Number(selectedStudent?.id) !== Number(studentId)) return; const items = (result.items || []).filter((item) => !(item.config && item.config.homework_pack)); $('studentDraftHint').textContent = `${items.length} 个版本`; renderDraftsList(items); } catch (error) { if (requestId === studentSelectionRequest) notify(error.message, 'error'); } }
    async function deleteSelectedDrafts() { const ids = Array.from(selectedDraftIds); if (!ids.length || !window.confirm(`确定删除选中的 ${ids.length} 个练习版本吗？删除后不可恢复。`)) return; try { for (const id of ids) await api(`/api/students/${selectedStudent.id}/practice-drafts/${id}`, { method: 'DELETE', headers: tokenHeaders() }); if (activeDraft && ids.includes(Number(activeDraft.id))) { activeDraft = null; $('studentDraftEditor')?.classList.add('hidden'); } selectedDraftIds.clear(); await renderDrafts(); notify(`已删除 ${ids.length} 个练习版本`); } catch (error) { notify(error.message, 'error'); } }

    window.openStudentImport = function () { $('studentImportInput').click(); };
    function beijingCalendarDate(offsetDays = 0) {
        const parts = new Intl.DateTimeFormat('en-CA', {
            timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
        }).formatToParts(new Date());
        const values = Object.fromEntries(parts.filter((item) => item.type !== 'literal').map((item) => [item.type, item.value]));
        const date = new Date(`${values.year}-${values.month}-${values.day}T00:00:00Z`);
        date.setUTCDate(date.getUTCDate() + Number(offsetDays || 0));
        return date.toISOString().slice(0, 10);
    }
    function ensurePreExportDialog() {
        let dialog = $('studentPreExportDialog');
        if (dialog) return dialog;
        dialog = document.createElement('dialog');
        dialog.id = 'studentPreExportDialog';
        dialog.className = 'w-[min(92vw,28rem)] rounded-2xl border border-slate-200 bg-white p-0 text-slate-700 shadow-2xl backdrop:bg-slate-950/40 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100';
        dialog.innerHTML = `<form method="dialog" class="p-5"><div class="flex items-start justify-between gap-3"><div><h3 class="text-sm font-bold">预出题包</h3><p class="mt-1 text-[10px] leading-5 text-slate-400">选择明天至未来 5 天中的一个日期。题包会先保存本地，再上传云端；学生到该日期零点后自动使用。</p></div><button type="button" data-pre-export-cancel class="rounded-lg px-2 py-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800" aria-label="关闭">&times;</button></div><label class="mt-4 block text-xs font-semibold">导出题包日期<input id="studentPreExportDate" type="date" class="glass-input mt-1 w-full rounded-xl px-3 py-2 text-sm" required></label><div class="mt-5 flex justify-end gap-2"><button type="button" data-pre-export-cancel class="glass-btn rounded-xl px-3 py-2 text-xs">取消</button><button type="submit" id="studentPreExportConfirm" class="glass-btn-primary rounded-xl px-3 py-2 text-xs">上传预出题包</button></div></form>`;
        document.body.appendChild(dialog);
        dialog.querySelectorAll('[data-pre-export-cancel]').forEach((button) => button.addEventListener('click', () => dialog.close('cancel')));
        dialog.querySelector('form')?.addEventListener('submit', (event) => {
            event.preventDefault();
            const value = String($('studentPreExportDate')?.value || '').trim();
            dialog.close(value ? 'submit' : 'cancel');
            if (value) window.submitPreExportGamePackage(value);
        });
        return dialog;
    }
    window.preExportGamePackage = function () {
        const dialog = ensurePreExportDialog();
        const input = $('studentPreExportDate');
        const minimum = beijingCalendarDate(1);
        if (input) {
            input.min = minimum;
            input.max = beijingCalendarDate(5);
            input.value = minimum;
        }
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else dialog.classList.remove('hidden');
    };
    window.submitPreExportGamePackage = async function (practiceDate) {
        const button = $('studentPreExport');
        if (button) button.disabled = true;
        try {
            const data = await api(`/api/game/pre-export-package?practice_date=${encodeURIComponent(practiceDate)}`, { method: 'POST', headers: tokenHeaders() });
            const packageData = data.package || {};
            const blob = new Blob([JSON.stringify(packageData, null, 2)], { type: 'application/json;charset=utf-8' });
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = `mathbank-game-package-${practiceDate}.json`;
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 0);
            notify(data.message || `已预出 ${practiceDate} 题包并上传云端`, 'success');
        } catch (error) {
            notify(error.message, 'error');
        } finally {
            if (button) button.disabled = false;
        }
    };
    window.downloadGamePackage = async function () { try { const data = await api('/api/game/export-and-import-package', { method: 'POST' }); const packageData = data.package || {}; const blob = new Blob([JSON.stringify(packageData, null, 2)], { type: 'application/json;charset=utf-8' }); const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'mathbank-game-package.json'; link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 0); await loadStudents(); notify(data.message || '已导出并同步模块五'); } catch (error) { notify(error.message, 'error'); } };
    window.exportStudentGamePackage = async function () {
        const student = selectedStudent;
        if (!student) return;
        const button = $('studentExportGamePackage');
        if (button) button.disabled = true;
        try {
            const openedDraft = activeDraft && Number(activeDraft.student_id) === Number(student.id)
                ? activeDraft
                : null;
            if (openedDraft && !['reviewed', 'published'].includes(openedDraft.status)) {
                notify('当前练习版本尚未审核发布，暂不能导出到云端', 'error');
                return;
            }
            const draftId = openedDraft ? Number(openedDraft.id) : null;
            const query = draftId ? `?draft_id=${encodeURIComponent(draftId)}` : '';
            const data = await api(`/api/students/${student.id}/export-game-package${query}`, { method: 'POST', headers: tokenHeaders() });
            await loadStudents();
            notify(data.message || `${student.name} 的题包已单独同步到云端`, 'success');
        } catch (error) {
            notify(error.message, 'error');
        } finally {
            if (button) button.disabled = false;
        }
    };
    function showReplicateResult(result) {
        const panel = $('studentReplicateResult');
        const summary = $('studentReplicateResultSummary');
        const details = $('studentReplicateResultDetails');
        if (!panel || !summary || !details) return;
        summary.textContent = result.message || `已复刻并发布 ${result.published || 0} 人，跳过 ${result.skipped || 0} 人，失败 ${result.failed || 0} 人`;
        if (result.published) summary.textContent += '；还需点击“导出并同步模块五题包”才会上传并生效';
        details.replaceChildren();
        for (const [status, label] of [['skipped', '跳过'], ['failed', '失败']]) {
            const items = (result.items || []).filter((item) => item.status === status);
            if (!items.length) continue;
            const section = document.createElement('div');
            const heading = document.createElement('p');
            heading.className = 'font-semibold text-slate-800 dark:text-slate-100';
            heading.textContent = `${label} ${items.length} 人`;
            section.appendChild(heading);
            const list = document.createElement('ul');
            list.className = 'list-disc pl-5';
            for (const item of items) {
                const row = document.createElement('li');
                row.textContent = `${item.student_name || `学生 #${item.student_id}`}：${item.reason || '未提供原因'}`;
                list.appendChild(row);
            }
            section.appendChild(list);
            details.appendChild(section);
        }
        panel.classList.remove('hidden');
    }
    window.replicateUnfinishedStudentPackages = async function () {
        const button = $('studentReplicateUnfinished');
        if (!button || button.disabled) return;
        if (!window.confirm('将复刻今天之前尚未完成的题包。同一学生多个历史题包会合并到一份今日练习；今日已有练习版本或题包的学生会跳过。继续吗？')) return;
        button.disabled = true;
        try {
            const result = await api('/api/students/replicate-unfinished-packages', { method: 'POST', headers: tokenHeaders() });
            showReplicateResult(result);
            await loadStudents();
            if (selectedStudent) await renderDrafts(studentSelectionRequest, Number(selectedStudent.id));
        } catch (error) {
            showReplicateResult({ message: `复刻失败：${error.message}`, failed: 0, items: [] });
        } finally {
            button.disabled = false;
        }
    };
    window.generateStudentDraft = async function () { if (!selectedStudent) return; try { const saved = await saveStudentPracticeConfig(); const requestConfig = saved?.config || practicePayload(); validatePracticePayload(requestConfig); const draft = await api(`/api/students/${selectedStudent.id}/practice-drafts`, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()), body: JSON.stringify(Object.assign(requestConfig, { replace_current: true })) }); await renderDrafts(); await openDraft(draft.id); $('studentDraftEditor')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); const actual = draft.selection_summary?.difficulty || {}; const requested = draft.selection_summary?.requested_difficulty || {}; const summary = Object.keys(requested).map((key) => `${studentDifficultyLabels[key] || key}${actual[key] || 0}/${requested[key]}`).join('，'); const shortage = Object.keys(draft.selection_summary?.shortage_by_difficulty || {}).map((key) => `${studentDifficultyLabels[key] || key}缺 ${draft.selection_summary.shortage_by_difficulty[key]} 道`).join('，'); notify(shortage ? `已生成 ${draft.question_ids.length}/${requestConfig.count} 题：${summary}；${shortage}` : `已生成 ${draft.question_ids.length} 题：${summary}`); } catch (error) { notify(error.message, 'error'); } };

    window.createHomeworkPack = async function () {
        if (!selectedStudent) return;
        try {
            notify('正在按今日手动标记的薄弱知识点生成 18 题作业题包…');
            const draft = await api(`/api/students/${selectedStudent.id}/homework-packs`, {
                method: 'POST',
                headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
                body: JSON.stringify({}),
            });
            window.__homeworkPackId = draft.id;
            await renderDrafts();
            notify(`已生成今日作业题包：${draft.question_ids.length} 题（选择+填空，容易/较易）`);
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    window.exportHomeworkPackWord = async function () {
        if (!selectedStudent) return;
        try {
            let packId = window.__homeworkPackId;
            if (!packId) {
                const today = await api(`/api/students/${selectedStudent.id}/homework-packs/today`, { headers: tokenHeaders() });
                packId = today?.id;
            }
            if (!packId) {
                notify('还没有今日作业题包，请先点“生成今日作业题包”', 'error');
                return;
            }
            const response = await fetch(`/api/students/${selectedStudent.id}/homework-packs/${packId}/export.docx`, {
                headers: tokenHeaders(),
            });
            if (!response.ok) {
                let message = `Word 导出失败（HTTP ${response.status}）`;
                try { const data = await response.json(); message = data?.detail || data?.message || message; } catch (error) { /* keep default */ }
                throw new Error(message);
            }
            const blob = await response.blob();
            const filename = `${selectedStudent.name}_每日作业_${new Date().toISOString().slice(0, 10)}.docx`;
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = filename;
            document.body.appendChild(link);
            link.click();
            setTimeout(() => { URL.revokeObjectURL(link.href); link.remove(); }, 0);
            notify('已导出学生版 Word（仅题目，不含答案）');
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    window.exportHomeworkPackPdf = async function () {
        if (!selectedStudent) return;
        try {
            let packId = window.__homeworkPackId;
            if (!packId) {
                const today = await api(`/api/students/${selectedStudent.id}/homework-packs/today`, { headers: tokenHeaders() });
                packId = today?.id;
            }
            if (!packId) {
                notify('还没有今日作业题包，请先点“生成今日作业题包”', 'error');
                return;
            }
            const response = await fetch(`/api/students/${selectedStudent.id}/homework-packs/${packId}/export.pdf`, {
                headers: tokenHeaders(),
            });
            if (!response.ok) {
                let message = `PDF 导出失败（HTTP ${response.status}）`;
                try { const data = await response.json(); message = data?.detail || data?.message || message; } catch (error) { /* keep default */ }
                throw new Error(message);
            }
            const blob = await response.blob();
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = `${selectedStudent.name}_每日作业_${new Date().toISOString().slice(0, 10)}.pdf`;
            document.body.appendChild(link);
            link.click();
            setTimeout(() => { URL.revokeObjectURL(link.href); link.remove(); }, 0);
            notify('已导出学生版 PDF（仅题目）');
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    window.downloadHomeworkAnswerSheet = async function () {
        try {
            const response = await fetch('/api/homework/answer-sheet.docx', { headers: tokenHeaders() });
            if (!response.ok) {
                let message = `答题卡下载失败（HTTP ${response.status}）`;
                try { const data = await response.json(); message = data?.detail || data?.message || message; } catch (error) { /* keep default */ }
                throw new Error(message);
            }
            const blob = await response.blob();
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = '每日作业答题卡_通用版.docx';
            document.body.appendChild(link);
            link.click();
            setTimeout(() => { URL.revokeObjectURL(link.href); link.remove(); }, 0);
            notify('已下载通用答题卡（无日期，可重复使用）');
        } catch (error) {
            notify(error.message, 'error');
        }
    };

    window.selectWorkspace = (function (original) {
        return function (workspaceId, workspaceName) {
            original(workspaceId, workspaceName);
            ['bankWorkspaceSection', 'paperWorkspaceSection', 'studentWorkspaceSection', 'gameWorkspaceSection'].forEach((id) => document.getElementById(id)?.classList.add('hidden'));
            const target = workspaceId === 'students' ? 'studentWorkspaceSection' : workspaceId === 'game' ? 'gameWorkspaceSection' : workspaceId === 'paper' ? 'paperWorkspaceSection' : 'bankWorkspaceSection';
            document.getElementById(target)?.classList.remove('hidden');
            document.getElementById('ws-check-students')?.classList.toggle('hidden', workspaceId !== 'students');
            document.getElementById('ws-check-game')?.classList.toggle('hidden', workspaceId !== 'game');
            if (workspaceId === 'students') { loadOutline().then(loadStudents); }
            // 每次进入模块五都重新读取学生档案，保证模块三刚建的学生立刻可选中。
            if (workspaceId === 'game') { refreshGameWorkspace(); }
        };
    })(window.selectWorkspace);
    document.addEventListener('DOMContentLoaded', () => {
        const frame = gameAdminFrame();
        if (frame) frame.addEventListener('load', () => { if (pendingGameStudentFocus) refreshGameWorkspace(); });
    });
    document.addEventListener('DOMContentLoaded', () => { ['studentListFilter', 'studentGradeFilter', 'studentClassFilter', 'studentStatusFilter', 'studentSort'].forEach((id) => { const eventName = id === 'studentListFilter' ? 'input' : 'change'; $(id)?.addEventListener(eventName, renderList); }); $('studentImportInput')?.addEventListener('change', async (event) => { const file = event.target.files[0]; if (!file) return; try { const raw = await file.text(); let parsed = {}; try { parsed = JSON.parse(raw); } catch (_) {} const gameResult = ['mathbank-game-results', 'mathbank-game-result'].includes(String(parsed.format || '')); const form = new FormData(); form.append('file', new Blob([raw], { type: 'application/json' }), file.name); const result = await api(gameResult ? '/api/students/import-game-results' : '/api/students/import', { method: 'POST', body: form }); await loadStudents(); notify(gameResult ? `已导入 ${result.results || 0} 条模块四结果，涉及 ${result.students || 0} 名学生` : `已导入 ${result.students} 条学生提交`); } catch (error) { notify(error.message, 'error'); } event.target.value = ''; }); });
    document.addEventListener('DOMContentLoaded', () => {
        $('studentReplicateResultClose')?.addEventListener('click', () => $('studentReplicateResult')?.classList.add('hidden'));
        const exportButton = document.querySelector('#studentDetail button[onclick="downloadGamePackage()"]');
        if (!exportButton || $('studentReplicateUnfinished')) return;
        const preExportButton = document.createElement('button');
        preExportButton.type = 'button';
        preExportButton.id = 'studentPreExport';
        preExportButton.className = 'glass-btn rounded-xl px-3 py-2.5 text-xs font-semibold text-sky-700 disabled:cursor-wait disabled:opacity-60 dark:text-sky-300';
        preExportButton.title = '选择明天至未来 5 天的日期，审核后的练习会预先上传云端';
        preExportButton.innerHTML = '<i class="fa-solid fa-calendar-plus mr-1" aria-hidden="true"></i>预出题包';
        preExportButton.addEventListener('click', window.preExportGamePackage);
        exportButton.after(preExportButton);
        const button = document.createElement('button');
        button.type = 'button';
        button.id = 'studentReplicateUnfinished';
        button.className = 'glass-btn rounded-xl px-3 py-2.5 text-xs font-semibold text-amber-700 disabled:cursor-wait disabled:opacity-60 dark:text-amber-300';
        button.title = '复刻今天之前未完成的题目并发布今日练习版本；完成后还需导出并同步模块五题包';
        button.innerHTML = '<i class="fa-solid fa-copy mr-1" aria-hidden="true"></i>一键复刻之前未完成的题包';
        button.addEventListener('click', window.replicateUnfinishedStudentPackages);
        exportButton.after(button);
    });
})();
