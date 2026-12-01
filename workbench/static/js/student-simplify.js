/* 模块三「学生工作台」精简层（2026-11-19）
 *
 * 老师只需要两件事：
 *   1) 左边新建学生 + 维护（隐藏 / 是否参与 BKT / BKT 出题等级 / BKT 出题上限章节）
 *   2) 右键手动标记薄弱知识点
 * 其余（个人出题、作业题包、导出 Word/PDF、导出游戏题包、单独上云、总览台、
 * 导入 JSON、自然语言出题、候选题、草稿…）默认折叠进「更多工具」，管理员可展开。
 *
 * 只做界面收敛，不删任何功能与接口；关掉 `window.__studentSimplify` 即恢复原样。
 */
(function () {
    'use strict';
    if (window.__studentSimplify === false) { return; }

    var MORE_OPEN = false;

    /* ---------- 1. 需要收起的控件（按 onclick 精确匹配） ---------- */
    var HIDDEN_ACTIONS = [
        'generateStudentDraft()',
        'createHomeworkPack()',
        'exportHomeworkPackWord()',
        'exportHomeworkPackPdf()',
        'downloadHomeworkAnswerSheet()',
        'downloadGamePackage()',
        'exportStudentGamePackage()',
        'parseStudentPracticeIntent()',
        'openStudentImport()',
        'toggleStudentOverview(true)'
    ];

    /* ---------- 2. 需要收起的卡片（按标题文字匹配） ---------- */
    var HIDDEN_CARDS = [
        '自然语言出题要求',
        '个人出题配置',
        '题包复刻结果'
    ];

    /* ---------- 3. 需要收起的容器（按 id） ---------- */
    var HIDDEN_CONTAINERS = [
        'studentCandidates',
        'studentDrafts',
        'studentDraftEditor',
        'studentReplicateResult'
    ];

    var ownedNodes = [];   // 我们隐藏过的节点，用来还原
    var originalDisplay = new WeakMap();   // 节点第一次被隐藏前的 display
    var moreCard = null;
    var settingsCard = null;

    function hide(node) {
        if (!node || node.dataset.simplifyHidden === '1') { return; }
        // 兜底：永远不要藏掉工作台本身或包含学生名单的容器（曾经因为某个
        // 筛选控件的外层就是这个 section，导致整页空白）。
        var section = document.getElementById('studentWorkspaceSection');
        var list = document.getElementById('studentList');
        if (node === section || (list && node.contains(list))) { return; }
        node.dataset.simplifyHidden = '1';
        // 只在第一次隐藏时记住原始 display；反复收起/展开不能把 'none' 记成原始值
        if (!originalDisplay.has(node)) {
            originalDisplay.set(node, node.style.display || '');
        }
        node.style.display = 'none';
        ownedNodes.push(node);
    }

    function showAll() {
        ownedNodes.forEach(function (node) {
            node.style.display = node.dataset.simplifyDisplay || '';
            node.dataset.simplifyHidden = '0';
        });
        ownedNodes = [];
    }

    function byOnclick(action) {
        return document.querySelector('button[onclick="' + action + '"]');
    }

    function cardByHeading(text) {
        var panels = document.querySelectorAll('#studentWorkspaceSection .glass-panel, #studentWorkspaceSection [class*="rounded-2xl"]');
        for (var i = 0; i < panels.length; i += 1) {
            var heading = panels[i].querySelector('h2, h3');
            if (heading && heading.textContent.indexOf(text) >= 0) { return panels[i]; }
        }
        return null;
    }

    function cardOf(node) {
        if (!node) { return null; }
        return node.closest('.glass-panel') || node.parentElement;
    }

    /* ---------- 4. 「档案设置」卡片：隐藏 / BKT 参与 / 出题等级 ---------- */
    function tokenHeaders() {
        var token = window.__localToken || '';
        if (!token) {
            var match = document.cookie.match(/(?:^|;\s*)local_token=([^;]+)/);
            if (match) { token = decodeURIComponent(match[1]); }
        }
        return token ? { 'X-Local-Token': token } : {};
    }

    function currentStudent() {
        return window.__selectedStudent || null;
    }

    /* BKT 出题上限章节：选项从 /api/bkt/chapter-options 拉一次（按册次分组）。
     * 老师选的是「最多出到哪一章」，可以高于档案年级（好学校的学生档案写八年
     * 级上册、实际已经在学八年级下册）。 */
    var chapterOptions = null;
    var chapterOptionsPromise = null;
    var quickDirty = false;
    var quickDirtyStudentId = null;

    function ceilingValue(ceiling) {
        if (!ceiling || !ceiling.grade || !ceiling.chapter_no) { return ''; }
        return ceiling.grade + ':' + (ceiling.semester === '下' ? '下' : '上') + ':' + ceiling.chapter_no;
    }

    function loadChapterOptions() {
        if (chapterOptionsPromise) { return chapterOptionsPromise; }
        chapterOptionsPromise = fetch('/api/bkt/chapter-options', {
            headers: tokenHeaders(), cache: 'no-store'
        }).then(function (response) {
            if (!response.ok) { throw new Error('chapter-options ' + response.status); }
            return response.json();
        }).then(function (data) {
            chapterOptions = data && Array.isArray(data.items) ? data : { items: [], books: [] };
            renderChapterOptions();
            return chapterOptions;
        }).catch(function () {
            chapterOptions = { items: [], books: [] };
            chapterOptionsPromise = null;
            return chapterOptions;
        });
        return chapterOptionsPromise;
    }

    function renderChapterOptions() {
        var select = document.getElementById('studentQuickCeiling');
        if (!select || !chapterOptions) { return; }
        var previous = select.value;
        var groups = {};
        var order = [];
        chapterOptions.items.forEach(function (item) {
            if (!groups[item.book]) { groups[item.book] = []; order.push(item.book); }
            groups[item.book].push(item);
        });
        select.innerHTML = '<option value="">未设置（按档案年级上限）</option>';
        order.forEach(function (book) {
            var group = document.createElement('optgroup');
            group.label = book;
            groups[book].forEach(function (item) {
                var option = document.createElement('option');
                option.value = ceilingValue(item);
                option.textContent = item.chapter + (item.question_count ? '（' + item.question_count + ' 题）' : '');
                group.appendChild(option);
            });
            select.appendChild(group);
        });
        var student = currentStudent();
        if (quickDirty) { select.value = previous; }
        else if (student && student.id) { select.value = ceilingValue(student.bkt_chapter_ceiling); }
        else if (previous) { select.value = previous; }
    }

    function markQuickDirty() {
        var student = currentStudent();
        quickDirty = true;
        quickDirtyStudentId = student && student.id ? String(student.id) : null;
    }

    function buildSettingsCard() {
        var detail = document.getElementById('studentDetail');
        if (!detail || document.getElementById('studentQuickSettings')) { return; }
        var card = document.createElement('div');
        card.id = 'studentQuickSettings';
        card.className = 'glass-panel rounded-2xl p-4';
        card.innerHTML = ''
            + '<div class="mb-3 flex items-center justify-between">'
            + '  <h3 class="text-xs font-bold text-slate-700 dark:text-slate-200">档案设置</h3>'
            + '  <span id="studentQuickStatus" class="text-[10px] text-slate-400"></span>'
            + '</div>'
            + '<div class="grid gap-2 sm:grid-cols-3">'
            + '  <label class="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">'
            + '    <input id="studentQuickHidden" type="checkbox" class="accent-amber-500"><span>隐藏该学生<br><span class="text-[9px] text-slate-400">名单里不显示，数据保留</span></span></label>'
            + '  <label class="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">'
            + '    <input id="studentQuickBktOff" type="checkbox" class="accent-rose-500"><span>不参与 BKT 答题<br><span class="text-[9px] text-slate-400">不再自动生成每日题包</span></span></label>'
            + '  <label class="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">'
            + '    BKT 等级'
            + '    <select id="studentQuickLevel" class="glass-select min-w-0 flex-1 rounded-lg px-2 py-1 text-[11px]">'
            + '      <option value="">未设置</option>'
            + '      <option value="1">1 档 · 全部难度</option>'
            + '      <option value="2">2 档 · 最多较难</option>'
            + '      <option value="3">3 档 · 最多中等</option>'
            + '      <option value="4">4 档 · 最多较易</option>'
            + '      <option value="5">5 档 · 仅容易</option>'
            + '    </select></label>'
            + '</div>'
            + '<div class="mt-2 flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">'
            + '  <span class="font-semibold">BKT 出题上限</span>'
            + '  <select id="studentQuickCeiling" class="glass-select min-w-0 flex-1 rounded-lg px-2 py-1 text-[11px]">'
            + '    <option value="">未设置（按档案年级上限）</option>'
            + '  </select>'
            + '</div>'
            + '<p class="mt-1 text-[10px] text-slate-400">BKT 只出这一章及以前的题目；可以选比档案年级更高的册次（进度超前的学生），不选则按档案年级 + 当前册次。</p>'
            + '<div class="mt-2 flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">'
            + '  <span class="font-semibold">BKT 出题范围</span>'
            + '  <button type="button" id="studentQuickScope" class="glass-btn rounded-lg px-3 py-1 text-[11px]">选择章节 / 知识点</button>'
            + '  <span id="studentQuickScopeLabel" class="min-w-0 flex-1 truncate text-[10px] text-slate-400">未限制（按上限出题）</span>'
            + '</div>'
            + '<p class="mt-1 text-[10px] text-slate-400">指定范围后，BKT 只出这些章节 / 知识点的题（范围优先于上面的上限）；每日闯关与圣谱召唤师的实时出题精确到知识点，夜间题包按所选章节出题。</p>'
            + '<div class="mt-3 flex items-center justify-between gap-2">'
            + '  <p class="text-[10px] text-slate-400">等级越低题越难；这里是自动出题用的上限。</p>'
            + '  <button type="button" id="studentQuickSave" class="glass-btn-primary rounded-xl px-4 py-2 text-xs font-semibold">保存档案设置</button>'
            + '</div>';
        var header = detail.firstElementChild;
        if (header) { detail.insertBefore(card, header.nextSibling); }
        else { detail.appendChild(card); }
        document.getElementById('studentQuickSave').addEventListener('click', saveQuickSettings);
        var scopeButton = document.getElementById('studentQuickScope');
        if (scopeButton) { scopeButton.addEventListener('click', openScopePicker); }
        ['studentQuickHidden', 'studentQuickBktOff', 'studentQuickLevel', 'studentQuickCeiling'].forEach(function (id) {
            var control = document.getElementById(id);
            if (control) {
                control.addEventListener('change', markQuickDirty);
                control.addEventListener('input', markQuickDirty);
            }
        });
        // 卡片是新建的（详情区重绘过），旧 DOM 上的未保存改动已经丢失：
        // 清掉 dirty，让下面的 1.5 秒轮询按档案重新回填，而不是留一张空卡。
        quickDirty = false;
        loadChapterOptions();
        return card;
    }

    function fillQuickSettings() {
        var student = currentStudent();
        var hint = document.getElementById('studentQuickStatus');
        var hidden = document.getElementById('studentQuickHidden');
        var bkt = document.getElementById('studentQuickBktOff');
        var level = document.getElementById('studentQuickLevel');
        var ceiling = document.getElementById('studentQuickCeiling');
        if (!hidden || !bkt || !level) { return; }
        if (!student || !student.id) {
            if (hint) { hint.textContent = '先在左侧选择学生'; }
            return;
        }
        var studentKey = String(student.id);
        if (quickDirtyStudentId !== studentKey) {
            // 换了学生：上一次没保存的改动作废，重新按档案回填。
            quickDirty = false;
            quickDirtyStudentId = studentKey;
        }
        if (hint) {
            var label = student.name || '';
            if (student.bkt_chapter_ceiling) {
                label += ' · BKT 上限：' + (student.bkt_chapter_ceiling.book || '') + ' · '
                    + (student.bkt_chapter_ceiling.chapter || '');
            }
            hint.textContent = label;
        }
        if (quickDirty) { return; }
        hidden.checked = Boolean(student.hidden);
        bkt.checked = Boolean(student.bkt_excluded);
        level.value = student.practice_level ? String(student.practice_level) : '';
        fillScopeLabel(student);
        if (ceiling) {
            if (!chapterOptions) { loadChapterOptions(); }
            ceiling.value = ceilingValue(student.bkt_chapter_ceiling);
        }
    }

    function saveQuickSettings() {
        var student = currentStudent();
        var hint = document.getElementById('studentQuickStatus');
        if (!student || !student.id) {
            if (hint) { hint.textContent = '请先在左侧选择学生'; }
            return;
        }
        var ceilingSelect = document.getElementById('studentQuickCeiling');
        var ceilingPayload = null;
        if (ceilingSelect && ceilingSelect.value) {
            var parts = ceilingSelect.value.split(':');
            if (parts.length === 3) {
                ceilingPayload = {
                    grade: Number(parts[0]),
                    semester: parts[1],
                    chapter_no: Number(parts[2])
                };
            }
        }
        var payload = {
            hidden: document.getElementById('studentQuickHidden').checked,
            bkt_excluded: document.getElementById('studentQuickBktOff').checked ? 1 : 0,
            practice_level: document.getElementById('studentQuickLevel').value || '',
            bkt_chapter_ceiling: ceilingPayload
        };
        if (hint) { hint.textContent = '保存中…'; }
        fetch('/api/students/' + encodeURIComponent(student.id), {
            method: 'PUT',
            headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
            body: JSON.stringify(payload)
        }).then(function (response) {
            return response.json().then(function (data) { return { ok: response.ok, data: data }; });
        }).then(function (result) {
            if (!result.ok) {
                if (hint) { hint.textContent = result.data.detail || '保存失败'; }
                return;
            }
            window.__selectedStudent = Object.assign({}, student, result.data);
            quickDirty = false;
            quickDirtyStudentId = String(student.id);
            fillQuickSettings();
            if (hint) { hint.textContent = '已保存'; }
            if (typeof window.refreshStudentList === 'function') { window.refreshStudentList(); }
            else if (typeof window.loadStudents === 'function') { window.loadStudents(); }
        }).catch(function () {
            if (hint) { hint.textContent = '网络错误，请重试'; }
        });
    }

    /* ---------- 4.1 「BKT 出题范围」选择器：章节 / 知识点白名单 ---------- */
    var scopeOptions = null;
    var scopeOptionsPromise = null;
    var scopeTreeModel = null;
    var scopeChapterIndex = {};
    var scopeNodeIndex = {};
    var scopePickState = { chapters: {}, nodes: {} };
    var scopeSearchTerm = '';

    function escHtml(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function chapterKeyOf(item) {
        if (!item || !item.grade || !item.chapter_no) { return ''; }
        return item.grade + ':' + (item.semester === '下' ? '下' : '上') + ':' + item.chapter_no;
    }

    function scopeStateFromStudent(student) {
        var scope = student && student.bkt_scope ? student.bkt_scope : null;
        var state = { chapters: {}, nodes: {} };
        if (!scope) { return state; }
        (scope.chapters || []).forEach(function (item) {
            var key = chapterKeyOf(item);
            if (key) { state.chapters[key] = true; }
        });
        (scope.nodes || []).forEach(function (item) {
            if (item && item.id) { state.nodes[String(item.id)] = true; }
        });
        return state;
    }

    // 卡片上直接写出限定了哪几章 / 哪几个知识点，不要只显示个数
    function scopeNamesText(scope) {
        var chapters = (scope && scope.chapters) || [];
        var nodes = (scope && scope.nodes) || [];
        var parts = [];
        if (chapters.length) {
            var chapterNames = chapters.slice(0, 2).map(function (item) {
                return String(item.book || '') + '·' + String(item.chapter || '');
            });
            parts.push(chapterNames.join('、') + (chapters.length > 2 ? ' 等 ' + chapters.length + ' 个章节' : ''));
        }
        if (nodes.length) {
            var nodeNames = nodes.slice(0, 3).map(function (item) { return String(item.title || item.id || ''); });
            parts.push(nodeNames.join('、') + (nodes.length > 3 ? ' 等 ' + nodes.length + ' 个知识点' : ''));
        }
        return parts.join('；');
    }

    function fillScopeLabel(student) {
        var label = document.getElementById('studentQuickScopeLabel');
        if (!label) { return; }
        var scope = student && student.bkt_scope ? student.bkt_scope : null;
        var chapters = (scope && scope.chapters) || [];
        var nodes = (scope && scope.nodes) || [];
        if (!chapters.length && !nodes.length) {
            label.textContent = '未限制（按上限出题）';
            label.title = '';
            label.className = 'min-w-0 flex-1 truncate text-[10px] text-slate-400';
            return;
        }
        var names = String((student && student.bkt_scope_label) || '').trim() || scopeNamesText(scope);
        var counts = [];
        if (chapters.length) { counts.push(chapters.length + ' 个章节'); }
        if (nodes.length) { counts.push(nodes.length + ' 个知识点'); }
        label.textContent = '已限定：' + names + (counts.length > 1 ? '（' + counts.join(' · ') + '）' : '');
        label.title = counts.join(' · ') + '：' + (student.bkt_scope_label || scopeNamesText(scope))
            + '（每日闯关 / 圣谱召唤师实时出题精确生效）';
        label.className = 'min-w-0 flex-1 whitespace-normal break-words text-[10px] font-semibold leading-relaxed text-emerald-600';
    }

    function loadScopeOptions() {
        if (scopeOptions) { return Promise.resolve(scopeOptions); }
        if (scopeOptionsPromise) { return scopeOptionsPromise; }
        scopeOptionsPromise = fetch('/api/bkt/scope-options', {
            headers: tokenHeaders(), cache: 'no-store'
        }).then(function (response) {
            if (!response.ok) { throw new Error('scope-options ' + response.status); }
            return response.json();
        }).then(function (data) {
            scopeOptions = {
                chapters: (data && data.chapters) || [],
                nodes: (data && data.nodes) || []
            };
            scopeTreeModel = null;
            return scopeOptions;
        }).catch(function () {
            scopeOptions = null;
            scopeOptionsPromise = null;
            return null;
        });
        return scopeOptionsPromise;
    }

    function buildScopeModel(options) {
        var books = {};
        var order = [];
        scopeChapterIndex = {};
        scopeNodeIndex = {};
        (options.chapters || []).forEach(function (item) {
            if (!books[item.book]) {
                books[item.book] = { book: item.book, chapters: [] };
                order.push(item.book);
            }
            var entry = { chapter: item, nodes: [] };
            books[item.book].chapters.push(entry);
            scopeChapterIndex[item.key] = item;
        });
        order.forEach(function (book) {
            books[book].chapters.forEach(function (entry) {
                entry.nodes = [];
            });
        });
        var byKey = {};
        order.forEach(function (book) {
            books[book].chapters.forEach(function (entry) {
                byKey[entry.chapter.key] = entry;
            });
        });
        (options.nodes || []).forEach(function (node) {
            var entry = byKey[node.chapter_key];
            if (entry) { entry.nodes.push(node); }
            scopeNodeIndex[node.id] = node;
        });
        return { order: order, books: books };
    }

    function ensureScopeTree() {
        if (!scopeOptions) { return false; }
        if (!scopeTreeModel) { scopeTreeModel = buildScopeModel(scopeOptions); }
        return true;
    }

    function scopeCaretToggle(tree, key) {
        var container = tree.querySelector('[data-nodes="' + key + '"]');
        var caret = tree.querySelector('[data-caret="' + key + '"]');
        if (container && caret) {
            var open = !container.classList.contains('hidden');
            container.classList.toggle('hidden', open);
            caret.textContent = open ? '▸' : '▾';
        }
    }

    function renderScopeChips() {
        var container = document.getElementById('bktScopeChips');
        var count = document.getElementById('bktScopeCount');
        if (!container) { return; }
        var chips = [];
        Object.keys(scopePickState.chapters).forEach(function (key) {
            var chapter = scopeChapterIndex[key];
            var title = chapter ? chapter.chapter : key;
            chips.push('<span class="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700 ring-1 ring-emerald-200">整章 · '
                + escHtml(title)
                + ' <button type="button" class="text-emerald-500 hover:text-emerald-700" data-remove-chapter="' + escHtml(key) + '" aria-label="移除">✕</button></span>');
        });
        Object.keys(scopePickState.nodes).forEach(function (id) {
            var node = scopeNodeIndex[id];
            var title = node ? node.title : id;
            chips.push('<span class="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[10px] text-sky-700 ring-1 ring-sky-200">'
                + escHtml(title)
                + ' <button type="button" class="text-sky-500 hover:text-sky-700" data-remove-node="' + escHtml(id) + '" aria-label="移除">✕</button></span>');
        });
        container.innerHTML = chips.length
            ? chips.join('')
            : '<span class="text-[10px] text-slate-400">还没选：不勾选就是按上限出题（不限范围）。</span>';
        if (count) {
            var selectedChapters = Object.keys(scopePickState.chapters).length;
            var selectedNodes = Object.keys(scopePickState.nodes).length;
            count.textContent = selectedChapters || selectedNodes
                ? '已选 ' + selectedChapters + ' 章 · ' + selectedNodes + ' 个知识点'
                : '未选';
        }
        var status = document.getElementById('bktScopeStatus');
        if (status && !status.dataset.saving) {
            status.textContent = '保存后下一轮闯关 / 下一次召唤师练习生效';
        }
    }

    function applyScopeSearch() {
        var tree = document.getElementById('bktScopeTree');
        if (!tree) { return; }
        var term = scopeSearchTerm;
        var rows = tree.querySelectorAll('[data-chapter-row]');
        var visibleCount = 0;
        Array.prototype.forEach.call(rows, function (row) {
            var key = row.getAttribute('data-chapter-row');
            var chapterMatch = !term || row.getAttribute('data-search').indexOf(term) >= 0;
            var nodeRows = row.querySelectorAll('[data-node-row]');
            var anyNode = false;
            Array.prototype.forEach.call(nodeRows, function (nodeRow) {
                var match = !term || nodeRow.getAttribute('data-search').indexOf(term) >= 0;
                nodeRow.classList.toggle('hidden', Boolean(term) && !match);
                if (match) { anyNode = true; }
            });
            var visible = !term || chapterMatch || anyNode;
            row.classList.toggle('hidden', !visible);
            if (visible) { visibleCount += 1; }
            var container = row.querySelector('[data-nodes]');
            var caret = row.querySelector('[data-caret="' + key + '"]');
            if (term && anyNode && !chapterMatch && container && caret) {
                container.classList.remove('hidden');
                caret.textContent = '▾';
            }
        });
        Array.prototype.forEach.call(tree.querySelectorAll('[data-book-row]'), function (bookRow) {
            var hasVisible = Boolean(bookRow.querySelector('[data-chapter-row]:not(.hidden)'));
            bookRow.classList.toggle('hidden', Boolean(term) && !hasVisible);
        });
        var empty = document.getElementById('bktScopeEmpty');
        if (empty) { empty.classList.toggle('hidden', visibleCount > 0); }
    }

    function renderScopePicker() {
        var tree = document.getElementById('bktScopeTree');
        if (!tree) { return; }
        if (!ensureScopeTree()) {
            tree.innerHTML = '<p class="p-4 text-center text-[11px] text-rose-500">章节 / 知识点加载失败，请关闭后重试。</p>';
            return;
        }
        var previousScroll = tree.scrollTop;
        var html = [];
        scopeTreeModel.order.forEach(function (book) {
            var group = scopeTreeModel.books[book];
            if (!group.chapters.length) { return; }
            html.push('<div class="mb-1" data-book-row="' + escHtml(book) + '">');
            html.push('<p class="sticky top-0 z-[1] bg-white/90 px-1 py-1 text-[11px] font-bold text-slate-500 dark:bg-slate-900/90 dark:text-slate-400">' + escHtml(book) + '</p>');
            group.chapters.forEach(function (entry) {
                var chapter = entry.chapter;
                var checked = Boolean(scopePickState.chapters[chapter.key]);
                var search = (chapter.chapter + ' ' + chapter.book).toLowerCase();
                html.push('<div class="rounded-lg" data-chapter-row="' + escHtml(chapter.key) + '" data-search="' + escHtml(search) + '">');
                html.push('<div class="flex items-center gap-2 rounded-lg px-1 py-1 hover:bg-slate-100 dark:hover:bg-slate-800">');
                html.push('<button type="button" class="w-5 shrink-0 text-center text-[10px] text-slate-400" data-caret="' + escHtml(chapter.key) + '">▸</button>');
                html.push('<label class="flex min-w-0 flex-1 items-center gap-2">');
                html.push('<input type="checkbox" class="accent-emerald-500" data-chapter="' + escHtml(chapter.key) + '"' + (checked ? ' checked' : '') + '>');
                html.push('<span class="truncate font-semibold text-slate-600 dark:text-slate-300">' + escHtml(chapter.chapter) + '</span>');
                html.push('<span class="shrink-0 text-[10px] text-slate-400">' + chapter.node_count + ' 个知识点 · ' + chapter.question_count + ' 题</span>');
                html.push('</label></div>');
                html.push('<div class="hidden pl-7" data-nodes="' + escHtml(chapter.key) + '">');
                entry.nodes.forEach(function (node) {
                    var nodeChecked = Boolean(scopePickState.nodes[node.id]);
                    var nodeSearch = (node.title + ' ' + node.path).toLowerCase();
                    html.push('<label class="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50 dark:hover:bg-slate-800" data-node-row="' + escHtml(node.id) + '" data-search="' + escHtml(nodeSearch) + '">');
                    html.push('<input type="checkbox" class="accent-sky-500" data-node="' + escHtml(node.id) + '"'
                        + (nodeChecked ? ' checked' : '') + (checked ? ' disabled' : '') + '>');
                    html.push('<span class="min-w-0 flex-1 truncate text-[11px] '
                        + (checked ? 'text-slate-400' : 'text-slate-600 dark:text-slate-300') + '">' + escHtml(node.title) + '</span>');
                    html.push('<span class="shrink-0 text-[10px] text-slate-400">' + node.question_count + ' 题'
                        + (node.is_group ? ' · 含子类' : '') + '</span>');
                    html.push('</label>');
                });
                html.push('</div></div>');
            });
            html.push('</div>');
        });
        html.push('<p id="bktScopeEmpty" class="hidden p-4 text-center text-[11px] text-slate-400">没有匹配的章节或知识点。</p>');
        tree.innerHTML = html.join('');
        tree.scrollTop = previousScroll;
        renderScopeChips();
        applyScopeSearch();
    }

    function bindScopeTreeEvents() {
        var tree = document.getElementById('bktScopeTree');
        if (!tree) { return; }
        tree.addEventListener('click', function (event) {
            var caret = event.target.closest('[data-caret]');
            if (caret) {
                scopeCaretToggle(tree, caret.getAttribute('data-caret'));
                return;
            }
            var chapterBox = event.target.closest('input[data-chapter]');
            if (chapterBox) {
                var key = chapterBox.getAttribute('data-chapter');
                if (chapterBox.checked) { scopePickState.chapters[key] = true; }
                else { delete scopePickState.chapters[key]; }
                renderScopePicker();
                return;
            }
            var nodeBox = event.target.closest('input[data-node]');
            if (nodeBox) {
                var id = nodeBox.getAttribute('data-node');
                if (nodeBox.checked) { scopePickState.nodes[id] = true; }
                else { delete scopePickState.nodes[id]; }
                renderScopePicker();
            }
        });
    }

    function closeScopePicker() {
        var modal = document.getElementById('bktScopeModal');
        if (modal) { modal.remove(); }
        document.removeEventListener('keydown', scopeEscHandler);
    }

    function scopeEscHandler(event) {
        if (event.key === 'Escape') { closeScopePicker(); }
    }

    function openScopePicker() {
        var student = currentStudent();
        if (!student || !student.id) { return; }
        scopePickState = scopeStateFromStudent(student);
        scopeSearchTerm = '';
        closeScopePicker();
        var modal = document.createElement('div');
        modal.id = 'bktScopeModal';
        modal.className = 'fixed inset-0 glass-modal-overlay z-50 flex items-center justify-center p-3';
        modal.innerHTML = ''
            + '<div class="glass-modal flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-3xl border border-white/50 shadow-2xl">'
            + '<div class="flex items-start justify-between gap-3 border-b border-slate-200 px-4 py-3 dark:border-slate-700">'
            + '  <div><h3 class="text-sm font-bold text-slate-700 dark:text-slate-100">BKT 出题范围 · ' + escHtml(student.name || '') + '</h3>'
            + '  <p class="mt-0.5 text-[10px] text-slate-400">勾选的章节 / 知识点 = 以后 BKT 只会出这些题；设了范围后上面的「BKT 出题上限」不再生效。</p></div>'
            + '  <button type="button" id="bktScopeClose" class="rounded-lg px-2 py-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">✕</button>'
            + '</div>'
            + '<div class="flex flex-wrap items-center gap-2 border-b border-slate-100 px-4 py-2 dark:border-slate-800">'
            + '  <input id="bktScopeSearch" type="search" placeholder="搜索章节 / 知识点…" class="glass-input min-w-0 flex-1 rounded-lg px-3 py-1.5 text-xs">'
            + '  <span id="bktScopeCount" class="text-[10px] text-slate-400"></span>'
            + '</div>'
            + '<div id="bktScopeChips" class="flex max-h-24 flex-wrap items-start gap-1 overflow-y-auto border-b border-slate-100 px-4 py-2 dark:border-slate-800"></div>'
            + '<div id="bktScopeTree" class="min-h-[180px] flex-1 overflow-y-auto px-4 py-2 text-xs"></div>'
            + '<div class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-4 py-3 dark:border-slate-700">'
            + '  <button type="button" id="bktScopeClear" class="glass-btn rounded-xl px-3 py-1.5 text-[11px]">清空（不限范围）</button>'
            + '  <div class="flex items-center gap-2">'
            + '    <span id="bktScopeStatus" class="text-[10px] text-slate-400"></span>'
            + '    <button type="button" id="bktScopeCancel" class="glass-btn rounded-xl px-3 py-1.5 text-[11px]">取消</button>'
            + '    <button type="button" id="bktScopeSave" class="glass-btn-primary rounded-xl px-4 py-1.5 text-[11px] font-semibold">保存范围</button>'
            + '  </div>'
            + '</div>'
            + '</div>';
        document.body.appendChild(modal);
        document.getElementById('bktScopeClose').addEventListener('click', closeScopePicker);
        document.getElementById('bktScopeCancel').addEventListener('click', closeScopePicker);
        document.getElementById('bktScopeClear').addEventListener('click', function () {
            scopePickState = { chapters: {}, nodes: {} };
            renderScopePicker();
        });
        document.getElementById('bktScopeSave').addEventListener('click', saveScopePicker);
        document.getElementById('bktScopeSearch').addEventListener('input', function () {
            scopeSearchTerm = String(this.value || '').trim().toLowerCase();
            applyScopeSearch();
        });
        document.getElementById('bktScopeChips').addEventListener('click', function (event) {
            var chapterBtn = event.target.closest('[data-remove-chapter]');
            if (chapterBtn) {
                delete scopePickState.chapters[chapterBtn.getAttribute('data-remove-chapter')];
                renderScopePicker();
                return;
            }
            var nodeBtn = event.target.closest('[data-remove-node]');
            if (nodeBtn) {
                delete scopePickState.nodes[nodeBtn.getAttribute('data-remove-node')];
                renderScopePicker();
            }
        });
        modal.addEventListener('click', function (event) {
            if (event.target === modal) { closeScopePicker(); }
        });
        document.addEventListener('keydown', scopeEscHandler);
        bindScopeTreeEvents();
        document.getElementById('bktScopeTree').innerHTML = '<p class="p-4 text-center text-[11px] text-slate-400">正在加载章节与知识点…</p>';
        loadScopeOptions().then(function () {
            if (document.getElementById('bktScopeModal')) { renderScopePicker(); }
        });
    }

    function saveScopePicker() {
        var student = currentStudent();
        var status = document.getElementById('bktScopeStatus');
        if (!student || !student.id) { return; }
        var payload = { chapters: [], nodes: [] };
        Object.keys(scopePickState.chapters).forEach(function (key) {
            var chapter = scopeChapterIndex[key];
            if (chapter) {
                payload.chapters.push({
                    grade: chapter.grade,
                    semester: chapter.semester,
                    chapter_no: chapter.chapter_no
                });
            } else {
                var parts = key.split(':');
                payload.chapters.push({ grade: Number(parts[0]), semester: parts[1], chapter_no: Number(parts[2]) });
            }
        });
        Object.keys(scopePickState.nodes).forEach(function (id) { payload.nodes.push(id); });
        if (!payload.chapters.length && !payload.nodes.length) { payload = null; }
        if (status) { status.dataset.saving = '1'; status.textContent = '保存中…'; }
        fetch('/api/students/' + encodeURIComponent(student.id), {
            method: 'PUT',
            headers: Object.assign({ 'Content-Type': 'application/json' }, tokenHeaders()),
            body: JSON.stringify({ bkt_scope: payload })
        }).then(function (response) {
            return response.json().then(function (data) { return { ok: response.ok, data: data }; });
        }).then(function (result) {
            if (status) { delete status.dataset.saving; }
            if (!result.ok) {
                if (status) { status.textContent = result.data.detail || '保存失败'; }
                return;
            }
            window.__selectedStudent = Object.assign({}, student, result.data);
            fillScopeLabel(window.__selectedStudent);
            closeScopePicker();
            if (typeof window.refreshStudentList === 'function') { window.refreshStudentList(); }
            else if (typeof window.loadStudents === 'function') { window.loadStudents(); }
        }).catch(function () {
            if (status) { delete status.dataset.saving; status.textContent = '网络错误，请重试'; }
        });
    }

    /* ---------- 5. 结构化折叠：详情区只留「档案设置」+「薄弱知识点」 ---------- */
    function weakPointCard() {
        var anchor = document.getElementById('studentWeakPoints');
        if (!anchor) { return null; }
        return anchor.closest('.glass-panel') || anchor.closest('[class*="rounded-2xl"]') || anchor.parentElement;
    }

    var KEEP_IDS = ['studentQuickSettings', 'studentMoreToggle', 'studentMobileBackBtn'];

    function ensureWeakCardOutside() {
        // 薄弱知识点卡片现在嵌在「自然语言出题要求」的 <details> 里；
        // 精简模式把它搬出来单独显示，原位置随后被折叠。
        var anchor = document.getElementById('studentWeakPoints');
        if (!anchor) { return null; }
        var card = anchor.closest('.glass-panel') || anchor.parentElement;
        if (!card) { return null; }
        var detail = document.getElementById('studentDetail');
        var bar = document.getElementById('studentMoreToggle');
        if (detail && card.parentElement !== detail) {
            if (bar && bar.parentElement === detail) { detail.insertBefore(card, bar.nextSibling); }
            else { detail.appendChild(card); }
        }
        return card;
    }

    function simplifyDetail() {
        var detail = document.getElementById('studentDetail');
        if (!detail) { return; }
        var weak = ensureWeakCardOutside();
        Array.prototype.forEach.call(detail.children, function (node) {
            if (KEEP_IDS.indexOf(node.id) >= 0) { return; }
            if (weak && node === weak) { return; }
            // 姓名/学情那一行保留，但它右侧的操作按钮行要收起
            if (node.querySelector && node.querySelector('#studentDetailName')) {
                var row = node.querySelector('.flex.flex-wrap.gap-2');
                if (row) { hide(row); }
                return;
            }
            hide(node);
        });
    }

    function restoreDetail() {
        // 无条件清掉所有「精简隐藏」标记：DOM 重绘后节点可能换了实例，
        // 只按旧引用还原会漏掉新节点。
        Array.prototype.forEach.call(
            document.querySelectorAll('[data-simplify-hidden="1"]'),
            function (node) {
                node.style.display = originalDisplay.has(node) ? originalDisplay.get(node) : '';
                delete node.dataset.simplifyHidden;
            }
        );
        ownedNodes = [];
    }

    function controlAction(action) {
        if (action === 'show') { restoreDetail(); MORE_OPEN = true; }
        else { simplifyDetail(); MORE_OPEN = false; }
    }

    function buildMoreToggle() {
        var detail = document.getElementById('studentDetail');
        if (!detail || document.getElementById('studentMoreToggle')) { return; }
        var bar = document.createElement('div');
        bar.id = 'studentMoreToggle';
        bar.className = 'mt-2 flex items-center justify-between rounded-xl border border-dashed border-slate-200 px-3 py-2 text-[11px] text-slate-500 dark:border-slate-700';
        bar.innerHTML = '<span><i class="fa-solid fa-toolbox mr-1" aria-hidden="true"></i>个人练习、题包导出、单向上云等更多工具</span>'
            + '<button type="button" id="studentMoreBtn" class="glass-btn rounded-lg px-3 py-1 text-[11px]">展开</button>';
        var settings = document.getElementById('studentQuickSettings');
        if (settings && settings.parentElement) { settings.parentElement.insertBefore(bar, settings.nextSibling); }
        else { detail.insertBefore(bar, detail.firstChild); }
        document.getElementById('studentMoreBtn').addEventListener('click', function () {
            if (MORE_OPEN) { controlAction('hide'); this.textContent = '展开'; }
            else { controlAction('show'); this.textContent = '收起'; }
        });
    }

    function applySimplified() {
        MORE_OPEN = false;
        restoreDetail();
        // 左侧：导入 JSON、总览台、四个筛选框收起来，只留新建 + 搜索 + 名单
        hide(byOnclick('openStudentImport()'));
        hide(byOnclick('toggleStudentOverview(true)'));
        ['studentGradeFilter', 'studentClassFilter', 'studentStatusFilter', 'studentSort'].forEach(function (id) {
            var el = document.getElementById(id);
            if (el && el.parentElement) { hide(el.parentElement); }
        });
        simplifyDetail();
    }

    /* ---------- 6. 初始化 ---------- */
    var isTeacher = Boolean(window.__teacherMode);

    function initialise() {
        if (!document.getElementById('studentWorkspaceSection')) { return; }
        buildSettingsCard();
        if (!isTeacher) {
            buildMoreToggle();
        }
        applySimplified();
        if (isTeacher) {
            // 老师端彻底不出现「更多工具」入口
            var bar = document.getElementById('studentMoreToggle');
            if (bar) { bar.remove(); }
        }
    }

    document.addEventListener('DOMContentLoaded', initialise);

    // 工作台切换 / 选中学生后重刷一次（幂等）
    document.addEventListener('click', function () {
        setTimeout(function () {
            if (!document.getElementById('studentQuickSettings')) { initialise(); }
            else if (!MORE_OPEN) { fillQuickSettings(); }
        }, 60);
    }, true);

    // 学生详情每次重绘都会重建 DOM，用观察器持续维持精简状态（展开时不干预）
    var pending = null;
    function scheduleSimplified() {
        if (MORE_OPEN) { return; }
        clearTimeout(pending);
        pending = setTimeout(function () {
            var detail = document.getElementById('studentDetail');
            if (!detail) { return; }
            buildSettingsCard();
            if (!isTeacher) { buildMoreToggle(); }
            if (!MORE_OPEN) { simplifyDetail(); fillQuickSettings(); }
        }, 250);
    }

    document.addEventListener('DOMContentLoaded', function () {
        var detail = document.getElementById('studentDetail');
        if (!detail) { return; }
        new MutationObserver(scheduleSimplified).observe(detail, { childList: true, subtree: false });
    });

    setInterval(function () {
        if (document.getElementById('studentQuickSettings') && !MORE_OPEN) { fillQuickSettings(); }
    }, 1500);
})();