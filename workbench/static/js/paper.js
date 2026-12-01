/**
 * paper.js - 本地化数学题库组卷系统 (Paper Studio)
 * 纯 Vanilla JS + 渐进式级联架构
 * 严禁使用正则后行断言 (?<!...) 和 (?<=...)
 */

(function () {
    'use strict';

    // 题目渲染（公式/选项栅格/题末配图）统一由 static/js/question-render.js 提供，
    // 与讲义页面（指定题目 / 知识点打磨 / 备课台）共用同一份实现。
    const shouldPreserveInlinePaperImages = window.QuestionRender.shouldPreserveInlinePaperImages;
    const FIGURE_SIZE_VALUES = window.QuestionRender.FIGURE_SIZE_VALUES;
    const FIGURE_SIZE_LABELS = window.QuestionRender.FIGURE_SIZE_LABELS;
    const normalizeFigureSize = window.QuestionRender.normalizeFigureSize;
    const getQuestionFigSize = window.QuestionRender.getQuestionFigSize;
    const getFigureDimensions = window.QuestionRender.getFigureDimensions;
    const getDetachedFigureMetrics = window.QuestionRender.getDetachedFigureMetrics;
    const figureImageStyle = window.QuestionRender.figureImageStyle;
    const applyAutoFigureImageSize = window.QuestionRender.applyAutoFigureImageSize;
    const initializeAutoFigureSizing = window.QuestionRender.initializeAutoFigureSizing;
    const formatQuestionContentHtml = window.QuestionRender.formatQuestionContentHtml;
    const getPaperQuestionCardContent = window.QuestionRender.buildQuestionCardContent;

    // Local Storage Keys
    const STORAGE_KEY_CART = 'mathbank_paper_cart';
    const STORAGE_KEY_META = 'mathbank_paper_meta';
    const STORAGE_KEY_COLLAPSED = 'mathbank_paper_filter_collapsed';
    const PAPER_STREAM_PAGE_SIZE = 15;

    // Global Store State
    window.PaperStore = {
        cart: [], // Array of { id: number, score: number }
        meta: {
            title: '2026年高中数学模拟考试试卷',
            subtitle: '',
            paper_type: 'exam_19',
            section_order: [],
            content_blocks_version: 1,
            content_blocks: [],
            active_module_id: '',
            // 插入指针：{ block_id, position, question_id }。block_id 为空表示文档末尾，
            // question_id 大于 0 表示指针吸附在该题之后（题目组内部的精确插入点）。
            insert_cursor: null,
            solution_space_default: '7.0',
            show_notice: true,
            show_secret: true
        },
        filters: {
            compulsory: '',
            chapter: '',
            knowledge: '',
            knowledgeIds: [],
            knowledgeMatch: 'any',
            k12NodeIds: [],
            question_type: '',
            difficulty: '',
            // 年级上限：'' 表示不限；否则只保留主/辅 K12 概念都不高于该年级的题。
            grade: '',
            // 'exact' 只看所选档位；'below' 看所选档位及更容易的档位（中等 → 中等/较易/容易）
            difficulty_scope: 'exact',
            keyword: '',
            has_image: false,
            // 只看卷内题：题库列表只展示已加入右侧试卷的题目（备课/做笔记用）
            only_cart: false,
            // 录入日期筛选（北京时间自然日）：启用后题卡显示录入时间
            date_filter_enabled: false,
            created_from: '',
            created_to: '',
            tab: 'all' // 'all' or 'selected'
        },
        isFilterCollapsed: false,
        bankQuestions: [], // Current server-paginated question bank page
        streamPagination: {
            all: { page: 1, total: null, totalPages: 1, loading: false, error: '', retryPage: 1 },
            selected: { page: 1 }
        },
        cartQuestionLoad: {
            loading: false,
            error: '',
            missingIds: [],
            confirmedMissingIds: [],
            failedIds: []
        },
        questionsMap: {}, // qid -> Question Object
        answerCache: Object.create(null), // qid -> full answer_markdown, loaded on demand
        expandedAnswerIds: new Set(),
        answerLoadingIds: new Set(),
        answerErrors: Object.create(null),
        activeWorkspace: 'bank'
    };

    // Load State from LocalStorage
    function loadStateFromStorage() {
        try {
            const rawCart = localStorage.getItem(STORAGE_KEY_CART);
            if (rawCart) {
                const parsedCart = JSON.parse(rawCart);
                window.PaperStore.cart = (Array.isArray(parsedCart) ? parsedCart : []).map(item => ({
                    ...item,
                    // Questions added before this setting existed keep showing
                    // their source; only an explicit false hides it.
                    show_source: item.show_source !== false
                }));
            }
        } catch (e) {
            window.PaperStore.cart = [];
        }

        try {
            const rawMeta = localStorage.getItem(STORAGE_KEY_META);
            if (rawMeta) {
                window.PaperStore.meta = Object.assign({}, window.PaperStore.meta, JSON.parse(rawMeta));
            }
        } catch (e) { }
        if (!Array.isArray(window.PaperStore.meta.content_blocks)) window.PaperStore.meta.content_blocks = [];

        try {
            window.PaperStore.isFilterCollapsed = localStorage.getItem(STORAGE_KEY_COLLAPSED) === 'true';
        } catch (e) { }
    }

    function saveCartToStorage() {
        try {
            if (window.PaperStore.cart.length === 0) {
                localStorage.removeItem(STORAGE_KEY_CART);
            } else {
                localStorage.setItem(STORAGE_KEY_CART, JSON.stringify(window.PaperStore.cart));
            }
        } catch (e) { }
        const loadState = window.PaperStore.cartQuestionLoad;
        if (loadState) {
            const cartIds = new Set(window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0));
            const missingIds = getMissingCartQuestionIds();
            loadState.missingIds = missingIds;
            loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            loadState.failedIds = (loadState.failedIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => cartIds.has(qid));
            if (missingIds.length === 0
                    && loadState.confirmedMissingIds.length === 0
                    && loadState.failedIds.length === 0) {
                loadState.error = '';
                if (!cartQuestionsLoadPromise) loadState.loading = false;
            } else if (loadState.confirmedMissingIds.length > 0
                    || loadState.failedIds.length > 0) {
                loadState.error = buildCartQuestionLoadError(
                    loadState.confirmedMissingIds,
                    loadState.failedIds
                );
            }
        }
        updateCartBadges();
    }

    function saveMetaToStorage() {
        try {
            localStorage.setItem(STORAGE_KEY_META, JSON.stringify(window.PaperStore.meta));
        } catch (e) { }
    }

    function getQuestionFigAlign(q) {
        const defaultAlign = (window.PaperStore.meta.paper_type === 'quiz') ? 'bottom_right' : 'right';
        if (!q) return defaultAlign;
        if (q.custom_figure_align) return q.custom_figure_align;
        if (q.figure_align_custom && ['right', 'bottom_left', 'center', 'bottom_right'].includes(q.figure_align)) {
            return q.figure_align;
        }
        if (q.figure_align && q.figure_align !== 'right') return q.figure_align;
        return defaultAlign;
    }

    function hasCachedPaperAnswer(qid) {
        return Object.prototype.hasOwnProperty.call(window.PaperStore.answerCache, qid);
    }

    function seedPaperAnswerCache(q) {
        if (!q || !q.id || typeof q.answer_markdown !== 'string') return;
        window.PaperStore.answerCache[q.id] = q.answer_markdown;
        q.has_answer = Boolean(q.answer_markdown.trim());
    }

    async function loadPaperQuestionAnswer(qid) {
        qid = parseInt(qid, 10);
        if (!qid || window.PaperStore.answerLoadingIds.has(qid)) return;

        const q = window.PaperStore.questionsMap[qid];
        if (q) seedPaperAnswerCache(q);
        if (hasCachedPaperAnswer(qid)) {
            renderPart3QuestionStream();
            return;
        }

        window.PaperStore.answerLoadingIds.add(qid);
        delete window.PaperStore.answerErrors[qid];
        renderPart3QuestionStream();

        try {
            const response = await fetch(`/api/questions/${qid}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const detail = await response.json();
            const answer = typeof detail.answer_markdown === 'string'
                ? detail.answer_markdown
                : '';
            window.PaperStore.answerCache[qid] = answer;
            if (q) {
                q.answer_markdown = answer;
                q.has_answer = Boolean(answer.trim());
            }
        } catch (error) {
            console.error('Load paper question answer error:', error);
            window.PaperStore.answerErrors[qid] = '答案加载失败，请重试。';
        } finally {
            window.PaperStore.answerLoadingIds.delete(qid);
            renderPart3QuestionStream();
        }
    }

    window.togglePaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        if (window.PaperStore.expandedAnswerIds.has(qid)) {
            window.PaperStore.expandedAnswerIds.delete(qid);
            renderPart3QuestionStream();
            return;
        }

        window.PaperStore.expandedAnswerIds.add(qid);
        loadPaperQuestionAnswer(qid);
    };

    window.retryPaperQuestionAnswer = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        delete window.PaperStore.answerErrors[qid];
        delete window.PaperStore.answerCache[qid];
        loadPaperQuestionAnswer(qid);
    };

    window.collapseAllPaperAnswers = function () {
        window.PaperStore.expandedAnswerIds.clear();
        renderPart3QuestionStream();
    };

    // ---- 题下笔记：复用备课台（模块六）的文字 + 手写笔记组件 ----------------
    function getPaperNoteQuestion(qid) {
        const store = window.PaperStore;
        if (store.questionsMap[qid]) return store.questionsMap[qid];
        return (store.bankQuestions || []).find(item => parseInt(item.id, 10) === qid) || null;
    }

    function syncPaperNoteButton(qid, isOpen) {
        const button = document.querySelector(`[data-paper-note="${qid}"]`);
        if (!button) return;
        button.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        const label = button.querySelector('span:not([data-paper-note-dot])');
        if (label) label.textContent = isOpen ? '收起笔记' : '写笔记';
        const dot = button.querySelector('[data-paper-note-dot]');
        if (dot) {
            const hasDraft = Boolean(window.QuestionNote && window.QuestionNote.hasDraft(qid));
            dot.classList.toggle('hidden', !hasDraft);
        }
    }

    window.openPaperQuestionNote = function (qid, options) {
        qid = parseInt(qid, 10);
        if (!qid || !window.QuestionNote) return null;
        const opts = options || {};
        const host = opts.host || document.querySelector(`[data-paper-note-host="${qid}"]`);
        const captureEl = opts.captureEl || document.getElementById(`paper-q-render-${qid}`);
        if (!host || !captureEl) return null;
        const q = getPaperNoteQuestion(qid);
        const seqNum = q && q.seq_num !== undefined ? q.seq_num : qid;
        const state = window.QuestionNote.open({
            questionId: qid,
            label: `#${seqNum}`,
            host: host,
            captureEl: captureEl,
            hostSelector: `[data-paper-note-host="${qid}"]`,
            captureSelector: `#paper-q-render-${qid}`,
            kind: 'prep',
            tabStorageKey: 'paperNoteTab',
            penOnlyStorageKey: 'paperPenOnly',
            defaultTab: 'text',
            exclusive: true,
            restore: opts.restore === true,
            onSaved: function () { syncPaperNoteButton(qid, true); },
            onClosed: function () { syncPaperNoteButton(qid, false); }
        });
        syncPaperNoteButton(qid, Boolean(state));
        return state;
    };

    window.togglePaperQuestionNote = function (qid) {
        qid = parseInt(qid, 10);
        if (!qid || !window.QuestionNote) return;
        if (window.QuestionNote.isOpen(qid)) {
            window.QuestionNote.close(qid);
            syncPaperNoteButton(qid, false);
            return;
        }
        window.openPaperQuestionNote(qid);
    };


    // Public Cart Helper Functions
    window.isInCart = function (qid) {
        qid = parseInt(qid, 10);
        return window.PaperStore.cart.some(item => item.id === qid);
    };

    function isPaperQuestionSourceVisible(item) {
        return !item || item.show_source !== false;
    }

    function getPaperQuestionSourceText(qid) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)];
        return String((q && q.source) || '').trim();
    }

    window.togglePaperQuestionSource = function (qid) {
        qid = parseInt(qid, 10);
        const item = window.PaperStore.cart.find(entry => entry.id === qid);
        if (!item) return;
        const sourceText = getPaperQuestionSourceText(qid);
        if (!sourceText) {
            if (window.showToast) window.showToast('本题未填写来源。', 'info');
            return;
        }
        item.show_source = !isPaperQuestionSourceVisible(item);
        saveCartToStorage();
        if (window.PaperStore.activeWorkspace === 'paper') {
            const stream = document.getElementById('paperQuestionStream');
            const savedStreamScrollTop = stream ? stream.scrollTop : 0;
            renderPart3QuestionStream();
            if (stream) stream.scrollTop = savedStreamScrollTop;
            window.renderPaperCanvas();
        }
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) {
            window.showToast(
                `题目 #${seqNum} 已${item.show_source ? '显示' : '隐藏'}题前来源`,
                'info'
            );
        }
    };

    // 计算题目插入购物车时的下标：指针在题目组上方则插到组首，否则接在组尾。
    function getHandoutCartInsertIndex(parentId, questionId, target) {
        const cart = window.PaperStore.cart;
        if (questionId) {
            const index = cart.findIndex(item => parseInt(item.id, 10) === questionId);
            if (index >= 0) return index + 1;
        }
        const blocks = getHandoutContentBlocks();
        const groupIndexes = [];
        const memberIds = new Set();
        blocks.forEach((block, index) => {
            if (block.type !== 'questions' || (block.parent_id || '') !== (parentId || '')) return;
            groupIndexes.push(index);
            (block.question_ids || []).forEach(id => memberIds.add(parseInt(id, 10)));
        });
        if (!groupIndexes.length) return cart.length;
        cart.forEach(item => {
            if ((item.parent_id || '') === (parentId || '')) memberIds.add(parseInt(item.id, 10));
        });
        const positions = cart
            .map((item, index) => ({ id: parseInt(item.id, 10), index }))
            .filter(entry => memberIds.has(entry.id));
        if (!positions.length) return cart.length;
        if (target.blockIndex <= Math.min(...groupIndexes)) return positions[0].index;
        return positions[positions.length - 1].index + 1;
    }

    // 按插入指针把题目插入购物车，并让指针跟随新题（连续加入保持点击顺序）。
    function insertQuestionIntoCart(qid, score, options = {}) {
        const cart = window.PaperStore.cart;
        const meta = window.PaperStore.meta;
        if (meta.paper_type !== 'handout') {
            cart.push({ id: qid, score, parent_id: '', show_source: true });
            return { parentId: '', index: cart.length - 1 };
        }
        const target = resolveInsertTarget();
        const parentId = target.parentId || '';
        const insertAt = getHandoutCartInsertIndex(parentId, target.questionId || 0, target);
        cart.splice(insertAt, 0, { id: qid, score, parent_id: parentId, show_source: true });
        ensureHandoutQuestionBlock(parentId, target.blockIndex);
        if (options.trackCursor !== false) applyInsertCursorAfterQuestion(qid);
        return { parentId, index: insertAt };
    }

    window.addToCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (!window.isInCart(qid)) {
            const q = window.PaperStore.questionsMap[qid];
            if (!score && q) {
                score = q.question_type === 'detailed_answer' ? 12 : 5;
            } else if (!score) {
                score = 5;
            }
            insertQuestionIntoCart(qid, parseInt(score, 10) || 5);
            if (window.PaperStore.meta.paper_type === 'handout') {
                saveMetaToStorage();
                rerenderHandoutSidebarKeepScroll();
            }
            saveCartToStorage();
            const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
            if (window.showToast) window.showToast(`已将题目 #${seqNum} 加入试卷`, 'success');
            
            if (window.PaperStore.activeWorkspace === 'paper') {
                renderPart3QuestionStream();
                window.renderPaperCanvas();
            }
        }
    };

    window.removeFromCart = function (qid) {
        qid = parseInt(qid, 10);
        window.PaperStore.cart = window.PaperStore.cart.filter(item => item.id !== qid);
        if (window.PaperStore.meta.paper_type === 'handout') refreshInsertCursor();
        saveMetaToStorage();
        saveCartToStorage();
        if (window.PaperStore.activeWorkspace === 'paper') {
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            window.refreshOnlyCartBankStream?.();
        }
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`已将题目 #${seqNum} 移出试卷`, 'info');
    };

    window.toggleCart = function (qid, score = null) {
        qid = parseInt(qid, 10);
        if (window.isInCart(qid)) {
            window.removeFromCart(qid);
        } else {
            window.addToCart(qid, score);
        }
    };

    window.clearCart = function () {
        if (confirm('确定要清空已加入试卷的所有题目吗？')) {
            window.PaperStore.cart = [];
            if (window.PaperStore.meta.paper_type === 'handout') refreshInsertCursor();
            saveMetaToStorage();
            saveCartToStorage();
            if (window.PaperStore.activeWorkspace === 'paper') {
                renderPart3QuestionStream();
                window.renderPaperCanvas();
                window.refreshOnlyCartBankStream?.();
            }
            if (window.showToast) window.showToast('已清空试卷题目', 'info');
        }
    };

    function updateCartBadges() {
        const count = window.PaperStore.cart.length;
        const badges = document.querySelectorAll('.paper-cart-badge');
        badges.forEach(b => {
            b.textContent = count;
            if (count > 0) {
                b.classList.remove('hidden');
            } else {
                b.classList.add('hidden');
            }
        });
    }

    // Workspace View Switcher
    const originalSelectWorkspace = window.selectWorkspace;
    window.selectWorkspace = function (workspaceId, workspaceName) {
        if (typeof originalSelectWorkspace === 'function') {
            originalSelectWorkspace(workspaceId, workspaceName);
        }
        if (typeof window.closeHandoutInsertMenu === 'function') window.closeHandoutInsertMenu();

        window.PaperStore.activeWorkspace = workspaceId;
        try {
            localStorage.setItem('mathbank_active_workspace', workspaceId);
            if (window.__serverInstanceId) {
                localStorage.setItem('mathbank_server_instance_id', window.__serverInstanceId);
            }
        } catch (e) { }

        const bankSec = document.getElementById('bankWorkspaceSection');
        const paperSec = document.getElementById('paperWorkspaceSection');
        const toggleSidebarBtn = document.getElementById('toggleSidebarBtn');

        if (workspaceId === 'paper') {
            if (bankSec) bankSec.classList.add('hidden');
            if (toggleSidebarBtn) toggleSidebarBtn.classList.add('hidden');
            if (paperSec) {
                paperSec.classList.remove('hidden');
                window.renderPaperWorkspace();
            }
        } else {
            if (paperSec) paperSec.classList.add('hidden');
            if (toggleSidebarBtn) toggleSidebarBtn.classList.remove('hidden');
            if (bankSec) bankSec.classList.remove('hidden');
        }
    };

    // The phone viewport height that is actually visible. 100dvh/vh can still
    // describe the large viewport on Android browsers with a bottom toolbar,
    // so prefer the visual viewport when the browser reports one.
    function paperVisibleViewportHeight() {
        const visual = window.visualViewport;
        const innerHeight = window.innerHeight || 640;
        if (!visual || !visual.height) return innerHeight;
        const measured = Math.round(visual.height + (visual.offsetTop || 0));
        return measured > 0 ? Math.min(innerHeight, measured) : innerHeight;
    }

    // Apply the collapsed/expanded geometry for the current viewport. Phones
    // cap the expanded 组卷配置栏 at half of the visible height and scroll it
    // internally; without this the panel grew past the pane, the workspace's
    // overflow:hidden clipped it and every control below 题型/难度 (来源、含图片、
    // 搜索…) could not be reached. This has to run on every render and after a
    // rotation, not only when the toggle button is pressed.
    function applyPaperFilterLayout() {
        const filterBox = document.getElementById('paperFilterSection');
        const toggleIcon = document.getElementById('paperFilterToggleIcon');
        const toggleTxt = document.getElementById('paperFilterToggleTxt');
        if (!filterBox) return;

        const collapsed = !!window.PaperStore.isFilterCollapsed;
        if (toggleIcon) toggleIcon.className = collapsed ? 'fa-solid fa-chevron-down text-xs' : 'fa-solid fa-chevron-up text-xs';
        if (toggleTxt) toggleTxt.textContent = collapsed ? '展开组卷配置栏' : '收起组卷配置栏';

        if (collapsed) {
            filterBox.style.maxHeight = '0px';
            filterBox.style.opacity = '0';
            filterBox.style.overflow = 'hidden';
            filterBox.style.paddingTop = '0px';
            filterBox.style.paddingBottom = '0px';
            filterBox.style.marginTop = '0px';
            filterBox.style.marginBottom = '0px';
            return;
        }

        const isPhone = window.matchMedia('(max-width: 768px)').matches;
        filterBox.style.maxHeight = isPhone
            ? `${Math.max(220, Math.round(paperVisibleViewportHeight() * 0.5))}px`
            : '700px';
        filterBox.style.opacity = '1';
        filterBox.style.overflow = isPhone ? 'auto' : '';
        filterBox.style.overflowY = isPhone ? 'auto' : '';
        filterBox.style.paddingTop = '';
        filterBox.style.paddingBottom = '';
        filterBox.style.marginTop = '';
        filterBox.style.marginBottom = '';
    }
    window.applyPaperFilterLayout = applyPaperFilterLayout;

    window.togglePaperFilterBar = function () {
        window.PaperStore.isFilterCollapsed = !window.PaperStore.isFilterCollapsed;
        try {
            localStorage.setItem(STORAGE_KEY_COLLAPSED, window.PaperStore.isFilterCollapsed ? 'true' : 'false');
        } catch (e) { }
        applyPaperFilterLayout();
    };

    let paperFilterLayoutTimer = 0;
    function schedulePaperFilterLayout() {
        window.clearTimeout(paperFilterLayoutTimer);
        paperFilterLayoutTimer = window.setTimeout(applyPaperFilterLayout, 120);
    }
    window.addEventListener('resize', schedulePaperFilterLayout);
    window.addEventListener('orientationchange', schedulePaperFilterLayout);

    // Move Question Order
    window.movePaperQuestion = function (index, direction) {
        const cart = window.PaperStore.cart;
        let newIndex = index;
        const previousSelectedPage = window.PaperStore.streamPagination.selected.page;
        if (direction === 'up' && index > 0) {
            const temp = cart[index];
            cart[index] = cart[index - 1];
            cart[index - 1] = temp;
            newIndex = index - 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        } else if (direction === 'down' && index < cart.length - 1) {
            const temp = cart[index];
            cart[index] = cart[index + 1];
            cart[index + 1] = temp;
            newIndex = index + 1;
            if (window.PaperStore.filters.tab === 'selected') {
                window.PaperStore.streamPagination.selected.page = Math.floor(newIndex / PAPER_STREAM_PAGE_SIZE) + 1;
            }
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.PaperStore.streamPagination.selected.page !== previousSelectedPage) {
                scrollPaperQuestionStreamToTop();
            }
        }
    };

    // Update Score
    window.updatePaperQuestionScore = function (qid, newScore) {
        qid = parseInt(qid, 10);
        newScore = parseInt(newScore, 10) || 5;
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (item) {
            item.score = newScore;
            saveCartToStorage();
            window.renderPaperCanvas();
        }
    };

    let bankQuestionsAbortController = null;
    let bankQuestionsRequestSeq = 0;
    let cartQuestionsLoadPromise = null;
    const paperActionInFlight = new Set();

    function getPaperCartSignature() {
        return JSON.stringify({
            paper_type: (window.PaperStore.meta || {}).paper_type,
            title: (window.PaperStore.meta || {}).title,
            subtitle: (window.PaperStore.meta || {}).subtitle,
            section_order: normalizeSectionOrder((window.PaperStore.meta || {}).section_order),
            content_blocks: buildHandoutContentBlocks(),
            questions: window.PaperStore.cart.map(item => [
            parseInt(item.id, 10) || 0,
            parseInt(item.score, 10) || 0,
            String(item.parent_id || ''),
            item.solution_space === undefined ? null : String(item.solution_space)
        ])});
    }

    function beginPaperAction(actionKey, actionLabel) {
        if (paperActionInFlight.has(actionKey)) {
            if (window.showToast) window.showToast(`${actionLabel}正在进行，请稍候。`, 'info');
            return false;
        }
        paperActionInFlight.add(actionKey);
        return true;
    }

    function finishPaperAction(actionKey) {
        paperActionInFlight.delete(actionKey);
    }

    function isPaperCartSnapshotCurrent(expectedSignature, actionLabel) {
        if (getPaperCartSignature() === expectedSignature) return true;
        if (window.showToast) {
            window.showToast(`卷面题目已变化，本次${actionLabel}已停止，请重新操作。`, 'warning');
        }
        return false;
    }

    function clampPaperStreamPage(page, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        return Math.max(1, Math.min(parseInt(page, 10) || 1, safeTotalPages));
    }

    function getSelectedPaperTotalPages() {
        return Math.max(1, Math.ceil(window.PaperStore.cart.length / PAPER_STREAM_PAGE_SIZE));
    }

    function clampStoredPaperStreamPages() {
        const pagination = window.PaperStore.streamPagination;
        pagination.all.page = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
        pagination.selected.page = clampPaperStreamPage(
            pagination.selected.page,
            getSelectedPaperTotalPages()
        );
    }

    function cancelBankQuestionsFetch() {
        bankQuestionsRequestSeq += 1;
        if (bankQuestionsAbortController) {
            bankQuestionsAbortController.abort();
            bankQuestionsAbortController = null;
        }
        const pagination = window.PaperStore.streamPagination.all;
        pagination.loading = false;
    }

    function getMissingCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid && !window.PaperStore.questionsMap[qid])
        ));
    }

    function uniquePaperCartQuestionIds() {
        return Array.from(new Set(
            window.PaperStore.cart
                .map(item => parseInt(item.id, 10))
                .filter(qid => qid > 0)
        ));
    }

    function buildCartQuestionLoadError(confirmedMissingIds, failedIds) {
        const messages = [];
        if (confirmedMissingIds.length > 0) {
            messages.push(`有 ${confirmedMissingIds.length} 道已选题目已删除或不存在`);
        }
        if (failedIds.length > 0) {
            messages.push(`有 ${failedIds.length} 道已选题目暂未通过服务端核验`);
        }
        return messages.length > 0 ? `${messages.join('；')}。` : '';
    }

    async function ensureCartQuestionsLoaded(options = {}) {
        const revalidateAll = Boolean(options && options.revalidateAll);
        if (cartQuestionsLoadPromise) await cartQuestionsLoadPromise;

        const loadState = window.PaperStore.cartQuestionLoad;
        const cartIds = uniquePaperCartQuestionIds();
        const cartIdSet = new Set(cartIds);
        const missingIds = getMissingCartQuestionIds();
        const idsToLoad = revalidateAll ? cartIds : missingIds;
        const previousConfirmedMissingIds = (loadState.confirmedMissingIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));
        const previousFailedIds = (loadState.failedIds || [])
            .map(qid => parseInt(qid, 10))
            .filter(qid => cartIdSet.has(qid));

        if (cartIds.length === 0) {
            loadState.loading = false;
            loadState.error = '';
            loadState.missingIds = [];
            loadState.confirmedMissingIds = [];
            loadState.failedIds = [];
            clampStoredPaperStreamPages();
            return true;
        }

        if (idsToLoad.length === 0) {
            loadState.loading = false;
            loadState.missingIds = [];
            loadState.confirmedMissingIds = previousConfirmedMissingIds;
            loadState.failedIds = previousFailedIds;
            loadState.error = buildCartQuestionLoadError(
                previousConfirmedMissingIds,
                previousFailedIds
            );
            clampStoredPaperStreamPages();
            return previousConfirmedMissingIds.length === 0 && previousFailedIds.length === 0;
        }

        loadState.loading = true;
        loadState.error = '';
        loadState.missingIds = missingIds;
        const confirmedMissingIds = new Set(revalidateAll ? [] : previousConfirmedMissingIds);
        const failedIds = new Set(revalidateAll ? [] : previousFailedIds);
        const previouslyConfirmedIds = new Set(previousConfirmedMissingIds);
        idsToLoad.forEach(qid => {
            confirmedMissingIds.delete(qid);
            failedIds.delete(qid);
        });

        const activeLoadPromise = (async () => {
            for (let start = 0; start < idsToLoad.length; start += 50) {
                const batchIds = idsToLoad.slice(start, start + 50);
                const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
                try {
                    const params = new URLSearchParams({ ids: batchIds.join(',') });
                    const response = await fetch(`/api/paper/questions?${params.toString()}`);
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    const payload = await response.json();
                    if (!payload || payload.status !== 'success' || !Array.isArray(payload.data)) {
                        throw new Error('Invalid paper question response');
                    }
                    const returnedIds = new Set();
                    payload.data.forEach(question => {
                        const qid = parseInt(question && question.id, 10);
                        if (!qid || !batchIds.includes(qid)) return;
                        returnedIds.add(qid);
                        preserveNewerFigureLayout(question, protectedFigureLayouts);
                        window.PaperStore.questionsMap[qid] = question;
                        seedPaperAnswerCache(question);
                    });
                    batchIds.forEach(qid => {
                        failedIds.delete(qid);
                        if (returnedIds.has(qid)) {
                            confirmedMissingIds.delete(qid);
                        } else {
                            confirmedMissingIds.add(qid);
                        }
                    });
                } catch (error) {
                    console.error('Load cart question batch error:', error);
                    batchIds.forEach(qid => {
                        if (previouslyConfirmedIds.has(qid)) {
                            confirmedMissingIds.add(qid);
                            failedIds.delete(qid);
                        } else {
                            confirmedMissingIds.delete(qid);
                            failedIds.add(qid);
                        }
                    });
                }
            }
        })();
        cartQuestionsLoadPromise = activeLoadPromise;

        try {
            await activeLoadPromise;
        } finally {
            if (cartQuestionsLoadPromise === activeLoadPromise) {
                cartQuestionsLoadPromise = null;
            }
        }
        const currentCartIds = new Set(uniquePaperCartQuestionIds());
        const confirmedCurrentIds = Array.from(confirmedMissingIds)
            .filter(qid => currentCartIds.has(qid));
        const failedCurrentIds = Array.from(failedIds)
            .filter(qid => currentCartIds.has(qid) && !confirmedMissingIds.has(qid));
        confirmedCurrentIds.forEach(qid => {
            delete window.PaperStore.questionsMap[qid];
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        const unresolvedIds = getMissingCartQuestionIds();
        loadState.loading = false;
        loadState.missingIds = unresolvedIds;
        loadState.confirmedMissingIds = confirmedCurrentIds;
        loadState.failedIds = failedCurrentIds;
        loadState.error = buildCartQuestionLoadError(confirmedCurrentIds, failedCurrentIds);
        clampStoredPaperStreamPages();
        return unresolvedIds.length === 0
            && confirmedCurrentIds.length === 0
            && failedCurrentIds.length === 0;
    }

    async function ensurePaperCartReady(actionLabel, expectedSignature = null) {
        const complete = await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (expectedSignature !== null && !isPaperCartSnapshotCurrent(expectedSignature, actionLabel)) {
            return false;
        }
        if (!complete) {
            const message = window.PaperStore.cartQuestionLoad.error || '已选题目尚未完整加载。';
            if (window.showToast) {
                window.showToast(`${message} 暂不能${actionLabel}。`, 'error');
            }
        }
        return complete;
    }

    // 录入日期筛选使用北京时间（UTC+8）自然日，与后端 created_from / created_to 对齐。
    function paperBeijingToday() {
        return new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(0, 10);
    }

    function paperShiftDate(dateText, days) {
        const base = new Date(`${dateText}T00:00:00Z`);
        if (Number.isNaN(base.getTime())) return dateText;
        base.setUTCDate(base.getUTCDate() + Number(days || 0));
        return base.toISOString().slice(0, 10);
    }

    function formatPaperCreatedAt(value) {
        if (!value) return '录入时间未知';
        const parsed = new Date(value);
        if (Number.isNaN(parsed.getTime())) return '录入时间未知';
        try {
            const parts = new Intl.DateTimeFormat('zh-CN', {
                timeZone: 'Asia/Shanghai',
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
                hour: '2-digit',
                minute: '2-digit',
                hourCycle: 'h23'
            }).formatToParts(parsed);
            const get = (type) => (parts.find(part => part.type === type) || {}).value || '';
            return `${get('year')}-${get('month')}-${get('day')} ${get('hour')}:${get('minute')}`;
        } catch (_) {
            return parsed.toLocaleString('zh-CN', { hour12: false });
        }
    }

    function paperCreatedRangeLabel() {
        const f = window.PaperStore.filters;
        const from = String(f.created_from || '').trim();
        const to = String(f.created_to || '').trim();
        if (from && to && from === to) return `录入日期 ${from}`;
        if (from && to) return `录入日期 ${from} ~ ${to}`;
        if (from) return `录入日期 ${from} 起`;
        if (to) return `录入日期截至 ${to}`;
        return '未设置日期范围';
    }

    function buildPaperQuestionParams(page = 1, pageSize = PAPER_STREAM_PAGE_SIZE) {
        const f = window.PaperStore.filters;
        const params = new URLSearchParams();
        if (f.compulsory) {
            params.append('compulsory', f.compulsory);
            params.append('category_compulsory', f.compulsory);
        }
        if (f.chapter) {
            params.append('chapter', f.chapter);
            params.append('category_chapter', f.chapter);
        }
        if (f.knowledge) {
            params.append('knowledge', f.knowledge);
            params.append('category_knowledge', f.knowledge);
        }
        if (Array.isArray(f.knowledgeIds) && f.knowledgeIds.length) {
            params.append('knowledge_ids', f.knowledgeIds.join(','));
            params.append('knowledge_match', f.knowledgeMatch || 'any');
        }
        if (Array.isArray(f.k12NodeIds) && f.k12NodeIds.length) {
            params.append('k12_node_ids', f.k12NodeIds.join(','));
        }
        if (f.question_type) {
            params.append('qtype', f.question_type);
            params.append('question_type', f.question_type);
        }
        if (f.difficulty) {
            params.append('difficulty', f.difficulty);
            if (f.difficulty_scope === 'below') params.append('difficulty_scope', 'below');
        }
        if (String(f.grade || '').trim()) params.set('grade', String(f.grade).trim());
        const keyword = String(f.keyword || '').trim();
        if (keyword) {
            params.append('q', keyword);
            params.append('search', keyword);
        }
        if (f.has_image) params.set('has_image', 'true');
        if (f.only_cart) {
            // 只看卷内题：ids 按卷面顺序回传，后端按该顺序排序，备课/做笔记时
            // 第 1 题就在最前面。卷面为空时仍带 only_cart，让后端返回空结果而
            // 不是整库。
            const cartIds = uniquePaperCartQuestionIds();
            params.set('only_cart', 'true');
            if (cartIds.length) params.set('ids', cartIds.join(','));
        }
        if (f.date_filter_enabled) {
            const createdFrom = String(f.created_from || '').trim();
            const createdTo = String(f.created_to || '').trim();
            if (createdFrom) params.set('created_from', createdFrom);
            if (createdTo) params.set('created_to', createdTo);
        }
        params.set('page', String(Math.max(1, parseInt(page, 10) || 1)));
        params.set('page_size', String(Math.max(1, Math.min(100, parseInt(pageSize, 10) || PAPER_STREAM_PAGE_SIZE))));
        params.set('sort', 'desc');
        params.set('favorites_first', 'true');
        return params;
    }

    window.togglePaperQuestionFavorite = async function (qid) {
        const question = window.PaperStore.questionsMap[qid]
            || window.PaperStore.bankQuestions.find(item => parseInt(item.id, 10) === parseInt(qid, 10));
        if (!question) return;
        const button = document.querySelector(`[data-paper-favorite="${parseInt(qid, 10)}"]`);
        if (button) button.disabled = true;
        try {
            const response = await fetch(`/api/questions/${parseInt(qid, 10)}/favorite`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ is_favorite: !Boolean(question.is_favorite) })
            });
            const result = await response.json();
            if (!response.ok || result.status !== 'success') throw new Error(result.detail || '收藏状态保存失败');
            question.is_favorite = result.is_favorite;
            if ((window.PaperStore.filters.tab || 'all') === 'all') {
                await fetchBankQuestions(1);
            }
            renderPart3QuestionStream();
        } catch (error) {
            console.error('Toggle question favorite error:', error);
            if (window.showToast) window.showToast(error.message || '收藏状态保存失败', 'error');
        } finally {
            if (button) button.disabled = false;
        }
    };

    // Fetch one server-paginated page for the Question Bank Stream.
    async function fetchBankQuestions(requestedPage = null) {
        const protectedFigureLayouts = snapshotFigureLayoutsForBankFetch();
        const pagination = window.PaperStore.streamPagination.all;
        const targetPage = Math.max(1, parseInt(requestedPage, 10) || pagination.page || 1);
        const params = buildPaperQuestionParams(targetPage, PAPER_STREAM_PAGE_SIZE);

        const requestSeq = ++bankQuestionsRequestSeq;
        if (bankQuestionsAbortController) bankQuestionsAbortController.abort();
        const controller = new AbortController();
        bankQuestionsAbortController = controller;
        pagination.loading = true;
        pagination.error = '';
        pagination.retryPage = targetPage;
        if ((window.PaperStore.filters.tab || 'all') === 'all') {
            renderPart3QuestionStream();
        }

        try {
            const res = await fetch(`/api/questions?${params.toString()}`, {
                signal: controller.signal
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const payload = await res.json();
            if (requestSeq !== bankQuestionsRequestSeq) return false;
            if (payload && Array.isArray(payload.items)) {
                payload.items.forEach(q => preserveNewerFigureLayout(q, protectedFigureLayouts));
                window.PaperStore.bankQuestions = payload.items;
                pagination.total = Math.max(0, parseInt(payload.total, 10) || 0);
                pagination.totalPages = Math.max(1, parseInt(payload.total_pages, 10) || 1);
                pagination.page = clampPaperStreamPage(payload.page, pagination.totalPages);
                pagination.loading = false;
                pagination.error = '';
                payload.items.forEach(q => {
                    window.PaperStore.questionsMap[q.id] = q;
                });
                return true;
            }
            throw new Error('Invalid paginated question response');
        } catch (e) {
            if (e && e.name === 'AbortError') return false;
            console.error('Fetch bank questions error:', e);
            if (requestSeq === bankQuestionsRequestSeq) {
                pagination.loading = false;
                pagination.error = '题库加载失败，请检查服务状态后重试。';
                return true;
            }
        } finally {
            if (requestSeq === bankQuestionsRequestSeq) {
                bankQuestionsAbortController = null;
            }
        }
        return false;
    }

    let addAllPaperQuestionsInFlight = false;
    window.addAllFilteredPaperQuestions = async function () {
        if (addAllPaperQuestionsInFlight) return;
        addAllPaperQuestionsInFlight = true;
        const button = document.querySelector('[data-paper-add-all-filtered]');
        const originalHtml = button?.innerHTML || '';
        try {
            if (button) {
                button.disabled = true;
                button.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i><span>正在加入…</span>';
            }
            const response = await fetch(`/api/paper/question-ids?${buildPaperQuestionParams(1, 100).toString()}`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const payload = await response.json();
            if (!payload || !Array.isArray(payload.ids)) throw new Error('题库筛选结果格式无效');
            const existingIds = new Set(window.PaperStore.cart.map(item => parseInt(item.id, 10)));
            const matchingIds = payload.ids.map(id => parseInt(id, 10)).filter(id => id > 0);
            const newIds = matchingIds.filter(id => !existingIds.has(id));
            if (window.PaperStore.cart.length + newIds.length > 200) {
                throw new Error(`当前筛选命中 ${matchingIds.length} 道题，加入后会超过单份试卷 200 题上限；请缩小筛选范围。`);
            }
            newIds.forEach((qid) => {
                insertQuestionIntoCart(qid, 5);
            });
            if (window.PaperStore.meta.paper_type === 'handout') {
                saveMetaToStorage();
                rerenderHandoutSidebarKeepScroll();
            }
            const addedCount = newIds.length;
            saveCartToStorage();
            window.PaperStore.streamPagination.selected.page = 1;
            renderPart3QuestionStream();
            const cartReady = await ensureCartQuestionsLoaded();
            newIds.forEach((qid) => {
                const question = window.PaperStore.questionsMap[qid];
                const cartItem = window.PaperStore.cart.find(item => parseInt(item.id, 10) === qid);
                if (cartItem && question?.question_type === 'detailed_answer') cartItem.score = 12;
            });
            saveCartToStorage();
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.showToast) {
                window.showToast(
                    cartReady
                        ? `已将当前筛选条件下的 ${addedCount} 道题加入试卷`
                        : `已加入 ${addedCount} 道题，部分题目暂未加载完整，请检查已选题目提示`,
                    cartReady ? 'success' : 'warning'
                );
            }
        } catch (error) {
            if (window.showToast) window.showToast(`加入筛选结果失败：${error.message || '请求异常'}`, 'error');
        } finally {
            addAllPaperQuestionsInFlight = false;
            if (button) {
                button.disabled = false;
                button.innerHTML = originalHtml;
            }
        }
    };

    const HANDOUT_TITLES = ['前课回顾', '错题重现', '真题在线', '变式训练', '课程小结', '课后作业'];
    const HANDOUT_FONTS = [
        ['Microsoft YaHei', '微软雅黑'], ['SimSun', '宋体'], ['KaiTi', '楷体'],
        ['SimHei', '黑体'], ['Times New Roman', 'Times New Roman']
    ];
    function getHandoutBlockSiblings(block, blocks = window.PaperStore.meta.content_blocks || []) {
        return block.type === 'title'
            ? blocks.filter(item => item.type === 'title')
            : blocks.filter(item => item.type !== 'title' && (item.parent_id || '') === (block.parent_id || ''));
    }
    function renderHandoutPreviewOrderControls(block) {
        const blocks = window.PaperStore.meta.content_blocks || [];
        const siblings = getHandoutBlockSiblings(block, blocks);
        const index = siblings.findIndex(item => item.id === block.id);
        if (index < 0) return '';
        const id = escapeHtml(block.id);
        return `<div class="mb-1 flex justify-end gap-1 print:hidden">
            <button type="button" data-handout-pointer-block="${id}" onclick="setInsertCursorAfterBlock('${id}')" class="flex h-11 w-11 items-center justify-center rounded border border-violet-300 bg-white text-violet-600 shadow-sm hover:bg-violet-600 hover:text-white" aria-label="把插入指针移到此模块之后" title="把插入指针移到此模块之后"><i class="fa-solid fa-location-crosshairs" aria-hidden="true"></i></button>
            <button type="button" data-handout-order-block="${id}" onclick="moveHandoutBlock('${id}','up')" ${index === 0 ? 'disabled' : ''} class="flex h-11 w-11 items-center justify-center rounded border border-slate-300 bg-white text-slate-500 shadow-sm hover:text-violet-700 disabled:opacity-30" aria-label="上移模块" title="上移模块"><i class="fa-solid fa-arrow-up" aria-hidden="true"></i></button>
            <button type="button" data-handout-order-block="${id}" onclick="moveHandoutBlock('${id}','down')" ${index === siblings.length - 1 ? 'disabled' : ''} class="flex h-11 w-11 items-center justify-center rounded border border-slate-300 bg-white text-slate-500 shadow-sm hover:text-violet-700 disabled:opacity-30" aria-label="下移模块" title="下移模块"><i class="fa-solid fa-arrow-down" aria-hidden="true"></i></button>
        </div>`;
    }
    function renderHandoutInsertPointerPanel() {
        const cursorLabel = getInsertCursorLabel();
        const cursor = migrateInsertCursor();
        const questionPinned = Boolean(cursor.question_id);
        const buttonClass = 'flex h-6 w-6 items-center justify-center rounded border border-violet-200 bg-white text-[10px] text-violet-600 hover:bg-violet-100 dark:border-violet-700 dark:bg-slate-900 dark:text-violet-200 dark:hover:bg-violet-900/40';
        return `
            <div class="rounded-xl border border-violet-300/80 bg-violet-50/80 p-2 dark:border-violet-700/70 dark:bg-violet-950/30" data-handout-insert-pointer>
                <div class="flex items-center justify-between gap-1.5">
                    <span class="flex items-center gap-1 text-[10px] font-bold text-violet-700 dark:text-violet-200">
                        <i class="fa-solid fa-location-crosshairs" aria-hidden="true"></i>插入指针
                    </span>
                    <div class="flex items-center gap-1">
                        <button type="button" onclick="moveInsertCursorToEdge('start')" class="${buttonClass}" title="指针移到文档最前面" aria-label="指针移到文档最前面"><i class="fa-solid fa-angles-left" aria-hidden="true"></i></button>
                        <button type="button" onclick="moveInsertCursor(-1)" class="${buttonClass}" title="指针上移一格" aria-label="指针上移一格"><i class="fa-solid fa-arrow-up" aria-hidden="true"></i></button>
                        <button type="button" onclick="moveInsertCursor(1)" class="${buttonClass}" title="指针下移一格" aria-label="指针下移一格"><i class="fa-solid fa-arrow-down" aria-hidden="true"></i></button>
                        <button type="button" onclick="moveInsertCursorToEdge('end')" class="${buttonClass}" title="指针移到文档末尾" aria-label="指针移到文档末尾"><i class="fa-solid fa-angles-right" aria-hidden="true"></i></button>
                    </div>
                </div>
                <p class="mt-1 text-[10px] leading-4 text-violet-900 dark:text-violet-100">当前位置：<b>${escapeHtml(cursorLabel)}</b>
                    ${questionPinned ? `<button type="button" onclick="clearInsertCursorQuestion()" class="ml-1 rounded border border-violet-300 px-1 text-[10px] text-violet-700 hover:bg-violet-100 dark:border-violet-700 dark:text-violet-200" title="解除题目级指针，只在模块级别插入">改为模块末尾</button>` : ''}
                </p>
                <p class="text-[10px] leading-4 text-violet-700/90 dark:text-violet-300/80">新增标题、文本栏、表格、分页符，以及在题库点“加入”的题目都会插入到这里。</p>
            </div>`;
    }
    function renderHandoutBlockControls(meta) {
        const blocks = Array.isArray(meta.content_blocks) ? meta.content_blocks : [];
        const titleBlocks = blocks.filter(block => block.type === 'title');
        const target = resolveInsertTarget();
        const activeId = target.parentId || meta.active_module_id || (titleBlocks.length ? titleBlocks[titleBlocks.length - 1].id : '');
        const fontOptions = HANDOUT_FONTS.map(([value, label]) => `<option value="${value}">${label}</option>`).join('');
        const editorCards = blocks.map((block, index) => {
            const active = block.type === 'title' && block.id === activeId;
            const siblings = block.type === 'title' ? titleBlocks : blocks.filter(item => item.type !== 'title' && (item.parent_id || '') === (block.parent_id || ''));
            const siblingIndex = siblings.findIndex(item => item.id === block.id);
            const copyControl = ['title', 'questions'].includes(block.type) ? '' : `<button type="button" onclick="duplicateHandoutBlock('${escapeHtml(block.id)}')" class="rounded px-2 py-1 text-[10px] border">&#22797;&#21046;</button>`; const controls = `<div class="flex gap-1"><button type="button" onclick="setInsertCursorAfterBlock('${escapeHtml(block.id)}')" class="rounded border border-violet-200 px-1.5 py-1 text-[10px] text-violet-600 hover:bg-violet-50 dark:border-violet-700 dark:text-violet-200" title="把插入指针移到此模块之后" aria-label="把插入指针移到此模块之后"><i class="fa-solid fa-location-crosshairs" aria-hidden="true"></i></button>${copyControl}<button type="button" onclick="moveHandoutBlock('${escapeHtml(block.id)}','up')" ${siblingIndex === 0 ? 'disabled' : ''} class="rounded px-2 py-1 text-[10px] border disabled:opacity-30" aria-label="上移内容块">↑</button><button type="button" onclick="moveHandoutBlock('${escapeHtml(block.id)}','down')" ${siblingIndex === siblings.length - 1 ? 'disabled' : ''} class="rounded px-2 py-1 text-[10px] border disabled:opacity-30" aria-label="下移内容块">↓</button><button type="button" onclick="deleteHandoutBlock('${escapeHtml(block.id)}')" class="rounded px-2 py-1 text-[10px] text-rose-600 border border-rose-200">删除</button></div>`;
            if (block.type === 'title') {
                const headingLevel = Math.max(1, Math.min(4, parseInt(block.heading_level, 10) || 1));
                const headingAlign = block.align === 'left' ? 'left' : 'center';
                return `
                    <div draggable="true" ondragstart="onHandoutBlockDragStart(event,'${escapeHtml(block.id)}')" ondragover="event.preventDefault()" ondrop="onHandoutBlockDrop(event,'${escapeHtml(block.id)}')" class="rounded-xl border ${active ? 'border-violet-400 bg-violet-50/70' : 'border-slate-200 bg-white'} p-2">
                        <div class="flex items-center justify-between gap-2">
                            <button type="button" onclick="activateHandoutModule('${escapeHtml(block.id)}')" class="min-w-0 truncate text-left text-xs font-bold">${escapeHtml(block.title)}</button>
                            <div class="flex gap-1">
                                <button type="button" onclick="editHandoutTitle('${escapeHtml(block.id)}')" class="rounded px-2 py-1 text-[10px] border">编辑</button>
                                <button type="button" onclick="duplicateHandoutBlock('${escapeHtml(block.id)}')" class="rounded px-2 py-1 text-[10px] border">复制</button>
                                ${controls}
                            </div>
                        </div>
                        <div class="mt-2 grid grid-cols-2 gap-1.5 text-[10px]">
                            <label class="flex items-center gap-1">级别
                                <select aria-label="标题级别" onchange="updateHandoutBlock('${escapeHtml(block.id)}','heading_level',this.value)" class="glass-select min-w-0 flex-1 rounded px-2 py-1">
                                    <option value="1" ${headingLevel === 1 ? 'selected' : ''}>一级标题</option>
                                    <option value="2" ${headingLevel === 2 ? 'selected' : ''}>二级标题</option>
                                    <option value="3" ${headingLevel === 3 ? 'selected' : ''}>三级标题</option>
                                    <option value="4" ${headingLevel === 4 ? 'selected' : ''}>四级标题</option>
                                </select>
                            </label>
                            <label class="flex items-center gap-1">对齐
                                <select aria-label="标题对齐方式" onchange="updateHandoutBlock('${escapeHtml(block.id)}','align',this.value)" class="glass-select min-w-0 flex-1 rounded px-2 py-1">
                                    <option value="center" ${headingAlign === 'center' ? 'selected' : ''}>居中</option>
                                    <option value="left" ${headingAlign === 'left' ? 'selected' : ''}>左对齐</option>
                                </select>
                            </label>
                        </div>
                        <div class="mt-2 flex flex-wrap items-center gap-2 text-[10px]">
                            <select aria-label="标题装饰样式" onchange="updateHandoutBlock('${escapeHtml(block.id)}','style',this.value)" class="glass-select rounded px-2 py-1">
                                <option value="line" ${block.style === 'line' ? 'selected' : ''}>装饰线</option>
                                <option value="badge" ${block.style === 'badge' ? 'selected' : ''}>色块徽章</option>
                                <option value="banner" ${block.style === 'banner' ? 'selected' : ''}>横幅标题</option>
                            </select>
                            <label class="flex items-center gap-1"><input type="checkbox" ${block.page_break ? 'checked' : ''} onchange="updateHandoutBlock('${escapeHtml(block.id)}','page_break',this.checked)">另起一页</label>
                            <span>${active ? '当前模块' : ''}</span>
                        </div>
                    </div>
                `;
            }
            if (block.type === 'text') return `<div draggable="true" ondragstart="onHandoutBlockDragStart(event,'${escapeHtml(block.id)}')" ondragover="event.preventDefault()" ondrop="onHandoutBlockDrop(event,'${escapeHtml(block.id)}')" class="rounded-xl border border-slate-200 bg-white p-2"><div class="mb-2 flex items-center justify-between text-[10px] font-semibold">文本栏 ${controls}</div><div class="grid grid-cols-2 gap-1.5"><select onchange="updateHandoutBlock('${escapeHtml(block.id)}','font_family',this.value)" class="glass-select rounded px-2 py-1 text-[10px]">${HANDOUT_FONTS.map(([value,label]) => `<option value="${value}" ${block.font_family === value ? 'selected' : ''}>${label}</option>`).join('')}</select><input type="number" min="8" max="48" value="${parseInt(block.font_size,10)||12}" onchange="updateHandoutBlock('${escapeHtml(block.id)}','font_size',this.value)" class="glass-input rounded px-2 py-1 text-[10px]" aria-label="字号"><label class="flex items-center gap-1 text-[10px]"><input type="checkbox" ${block.bold ? 'checked' : ''} onchange="updateHandoutBlock('${escapeHtml(block.id)}','bold',this.checked)">粗体</label><label class="flex items-center gap-1 text-[10px]"><input type="checkbox" ${block.italic ? 'checked' : ''} onchange="updateHandoutBlock('${escapeHtml(block.id)}','italic',this.checked)">斜体</label><input type="color" value="${/^#[0-9a-fA-F]{6}$/.test(block.color||'') ? block.color : '#222222'}" onchange="updateHandoutBlock('${escapeHtml(block.id)}','color',this.value)" aria-label="字体颜色"><select onchange="updateHandoutBlock('${escapeHtml(block.id)}','align',this.value)" class="glass-select rounded px-2 py-1 text-[10px]"><option value="left" ${block.align === 'left' ? 'selected' : ''}>左对齐</option><option value="center" ${block.align === 'center' ? 'selected' : ''}>居中</option><option value="right" ${block.align === 'right' ? 'selected' : ''}>右对齐</option></select></div><textarea data-handout-text-input="${escapeHtml(block.id)}" rows="3" maxlength="20000" oninput="updateHandoutBlock('${escapeHtml(block.id)}','content',this.value)" class="glass-input mt-2 w-full rounded-lg p-2 text-xs" placeholder="输入讲义文字">${escapeHtml(block.content||'')}</textarea></div>`;
            if (block.type === 'table') return `<div draggable="true" ondragstart="onHandoutBlockDragStart(event,'${escapeHtml(block.id)}')" ondragover="event.preventDefault()" ondrop="onHandoutBlockDrop(event,'${escapeHtml(block.id)}')" class="rounded-xl border border-slate-200 bg-white p-2"><div class="mb-2 flex items-center justify-between text-[10px] font-semibold">简单表格 ${controls}</div><div class="flex gap-1"><button type="button" onclick="mutateHandoutTable('${escapeHtml(block.id)}','add-row')" class="rounded border px-2 py-1 text-[10px]">加行</button><button type="button" onclick="mutateHandoutTable('${escapeHtml(block.id)}','remove-row')" class="rounded border px-2 py-1 text-[10px]">删行</button><button type="button" onclick="mutateHandoutTable('${escapeHtml(block.id)}','add-col')" class="rounded border px-2 py-1 text-[10px]">加列</button><button type="button" onclick="mutateHandoutTable('${escapeHtml(block.id)}','remove-col')" class="rounded border px-2 py-1 text-[10px]">删列</button></div><div class="mt-2 overflow-x-auto"><table class="w-full border-collapse">${(block.rows || []).map((row, rowIndex) => `<tr>${row.map((cell, colIndex) => `<td class="border border-slate-300 p-0.5"><input value="${escapeHtml(cell || '')}" oninput="updateHandoutTableCell('${escapeHtml(block.id)}',${rowIndex},${colIndex},this.value)" class="w-full min-w-12 rounded px-1 py-1 text-[10px]" aria-label="表格第${rowIndex+1}行第${colIndex+1}列"></td>`).join('')}</tr>`).join('')}</table></div></div>`;
            if (block.type === 'questions') return `<div draggable="true" ondragstart="onHandoutBlockDragStart(event,'${escapeHtml(block.id)}')" ondragover="event.preventDefault()" ondrop="onHandoutBlockDrop(event,'${escapeHtml(block.id)}')" class="rounded-xl border border-slate-200 bg-slate-50 p-2 text-[10px]">组卷模块 · ${window.PaperStore.cart.filter(item => (item.parent_id || '') === (block.parent_id || '')).length} 道题 ${controls}</div>`;
            if (block.type === 'page_break') return `<div draggable="true" ondragstart="onHandoutBlockDragStart(event,'${escapeHtml(block.id)}')" ondragover="event.preventDefault()" ondrop="onHandoutBlockDrop(event,'${escapeHtml(block.id)}')" class="rounded-xl border border-dashed border-violet-300 bg-violet-50 p-2 text-[10px]">分页符 ${controls}</div>`;
            return '';
        }).join('');
        return `<div class="space-y-2 border-t border-slate-100 pt-2">${renderHandoutInsertPointerPanel()}<div class="flex flex-wrap items-center gap-1.5"><span class="mr-1 text-[10px] font-bold text-slate-500">插入到指针位置</span><select id="handoutTitlePreset" class="glass-select rounded-lg px-2 py-1 text-xs"><option value="">选择标题模块</option>${HANDOUT_TITLES.map(title => `<option value="${title}">${title}</option>`).join('')}<option value="__custom__">自定义标题…</option></select><button type="button" onclick="insertHandoutTitle(document.getElementById('handoutTitlePreset').value === '__custom__' ? '' : document.getElementById('handoutTitlePreset').value)" class="glass-btn rounded-lg px-2 py-1 text-xs">插入标题</button><button type="button" onclick="insertHandoutText()" class="glass-btn rounded-lg px-2 py-1 text-xs">插入文本栏</button><button type="button" onclick="insertHandoutTable()" class="glass-btn rounded-lg px-2 py-1 text-xs">插入表格</button><button type="button" onclick="insertHandoutPageBreak()" class="glass-btn rounded-lg px-2 py-1 text-xs">插入分页符</button></div><div class="space-y-2 max-h-56 overflow-y-auto custom-scrollbar">${editorCards || '<p class="text-[10px] text-slate-400">先插入一个标题模块，再添加文本、表格或题目。</p>'}</div></div>`;
    }
    // 当前插入位置所属的标题模块：以插入指针为准，指针没有归属时回退到旧字段。
    function getActiveHandoutModule() {
        const blocks = getHandoutContentBlocks();
        const target = resolveInsertTarget();
        const section = blocks.find(block => block.id === target.parentId && block.type === 'title');
        if (section) return section;
        const meta = window.PaperStore.meta;
        return blocks.find(block => block.id === meta.active_module_id && block.type === 'title')
            || blocks.filter(block => block.type === 'title').slice(-1)[0]
            || null;
    }
    window.getActiveHandoutModule = getActiveHandoutModule;
    function getHandoutChildInsertIndex(parentId) {
        const blocks = window.PaperStore.meta.content_blocks || [];
        const titleIndex = parentId ? blocks.findIndex(block => block.id === parentId && block.type === 'title') : -1;
        const nextTitleIndex = parentId
            ? blocks.findIndex((block, index) => index > titleIndex && block.type === 'title')
            : -1;
        const sectionStart = titleIndex >= 0 ? titleIndex + 1 : 0;
        const sectionEnd = nextTitleIndex >= 0 ? nextTitleIndex : blocks.length;
        let lastChildIndex = -1;
        for (let index = sectionStart; index < sectionEnd; index++) {
            const block = blocks[index];
            if (block.type !== 'title' && (block.parent_id || '') === (parentId || '')) lastChildIndex = index;
        }
        if (lastChildIndex >= 0) return lastChildIndex + 1;
        return titleIndex >= 0 ? titleIndex + 1 : blocks.length;
    }
    function ensureHandoutQuestionBlock(parentId, preferredIndex = null) {
        const blocks = window.PaperStore.meta.content_blocks || (window.PaperStore.meta.content_blocks = []);
        let group = blocks.find(block => block.type === 'questions' && (block.parent_id || '') === (parentId || ''));
        if (!group) {
            group = { id: `questions-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: 'questions', parent_id: parentId || '', question_ids: [] };
            const fallback = getHandoutChildInsertIndex(parentId);
            const index = Number.isFinite(preferredIndex)
                ? Math.max(0, Math.min(blocks.length, preferredIndex))
                : fallback;
            blocks.splice(index, 0, group);
        }
        return group;
    }

    /* ------------------------------------------------------------------
     * 插入指针（insertion caret）
     * 指针保存为 meta.insert_cursor = { block_id, position, question_id }：
     *   - block_id 非空：指针位于该内容块之前（position='before'）或之后（'after'）；
     *   - block_id 为空：指针位于文档末尾；
     *   - question_id > 0：指针吸附在某道已入卷题目之后，用于题目组内部的精确插入。
     * 新增标题/文本栏/表格/分页符与题目都按指针解析出的位置插入，题目归属
     * 同样由指针向上回溯最近的标题决定，因此不必先“激活模块”再追加。
     * ------------------------------------------------------------------ */
    const HANDOUT_BLOCK_TYPE_LABELS = { title: '标题', text: '文本栏', table: '表格', page_break: '分页符', questions: '题目组' };

    function getHandoutContentBlocks() {
        const meta = window.PaperStore.meta;
        if (!Array.isArray(meta.content_blocks)) meta.content_blocks = [];
        return meta.content_blocks;
    }

    function normalizeInsertCursor(raw) {
        const blocks = getHandoutContentBlocks();
        const cursor = raw && typeof raw === 'object' ? raw : {};
        let questionId = parseInt(cursor.question_id, 10);
        if (!Number.isFinite(questionId) || questionId <= 0) questionId = 0;
        if (questionId && !window.PaperStore.cart.some(item => parseInt(item.id, 10) === questionId)) questionId = 0;
        let blockId = typeof cursor.block_id === 'string' ? cursor.block_id : '';
        if (blockId && !blocks.some(block => block.id === blockId)) blockId = '';
        const position = blockId ? (cursor.position === 'after' ? 'after' : 'before') : 'end';
        return { block_id: blockId, position, question_id: questionId };
    }

    // 旧草稿只保存 active_module_id；升级为指针时把它放到该模块内容末尾。
    function migrateInsertCursor() {
        const meta = window.PaperStore.meta;
        if (meta.insert_cursor && typeof meta.insert_cursor === 'object') {
            return normalizeInsertCursor(meta.insert_cursor);
        }
        if (meta.paper_type !== 'handout') return { block_id: '', position: 'end', question_id: 0 };
        const blocks = getHandoutContentBlocks();
        const activeId = String(meta.active_module_id || '');
        if (activeId) {
            const titleIndex = blocks.findIndex(block => block.id === activeId && block.type === 'title');
            if (titleIndex >= 0) {
                let next = titleIndex + 1;
                while (next < blocks.length && blocks[next].type !== 'title') next += 1;
                return normalizeInsertCursor({ block_id: blocks[next] ? blocks[next].id : '', position: 'before' });
            }
        }
        return { block_id: '', position: 'end', question_id: 0 };
    }

    function findLastHandoutQuestionBlockIndex(parentId) {
        const blocks = getHandoutContentBlocks();
        for (let index = blocks.length - 1; index >= 0; index -= 1) {
            if (blocks[index].type === 'questions' && (blocks[index].parent_id || '') === (parentId || '')) return index;
        }
        return -1;
    }

    /**
     * 把指针解析成具体插入点：
     *   blockIndex —— 内容块数组中的插入下标
     *   parentId   —— 插入内容应归属的标题模块（空字符串表示不属于任何标题）
     *   questionId —— 吸附的题目（0 表示只做块级插入）
     */
    function resolveInsertTarget() {
        const blocks = getHandoutContentBlocks();
        const cursor = migrateInsertCursor();
        const cart = window.PaperStore.cart || [];
        let blockIndex = blocks.length;
        if (cursor.block_id) {
            const index = blocks.findIndex(block => block.id === cursor.block_id);
            if (index >= 0) blockIndex = cursor.position === 'after' ? index + 1 : index;
        }
        let questionId = cursor.question_id || 0;
        let parentId = '';
        let parentResolved = false;
        if (questionId) {
            const cartItem = cart.find(item => parseInt(item.id, 10) === questionId);
            if (cartItem) {
                parentId = cartItem.parent_id || '';
                parentResolved = true;
                const groupIndex = findLastHandoutQuestionBlockIndex(parentId);
                if (groupIndex >= 0) blockIndex = groupIndex + 1;
            } else {
                questionId = 0;
            }
        }
        if (!parentResolved) {
            for (let index = blockIndex - 1; index >= 0; index -= 1) {
                if (blocks[index].type === 'title') {
                    parentId = blocks[index].id;
                    break;
                }
            }
        }
        return { blockIndex, parentId, questionId };
    }

    function getInsertCursorLabel() {
        const blocks = getHandoutContentBlocks();
        const target = resolveInsertTarget();
        const section = blocks.find(block => block.id === target.parentId && block.type === 'title');
        const sectionLabel = section ? `「${String(section.title || '').trim() || '未命名模块'}」` : '';
        if (target.questionId) {
            const cartIndex = window.PaperStore.cart.findIndex(item => parseInt(item.id, 10) === target.questionId);
            const question = window.PaperStore.questionsMap[target.questionId];
            const questionLabel = question && question.seq_num !== undefined ? `题目 #${question.seq_num}` : `第 ${cartIndex + 1} 题`;
            if (cartIndex >= 0) return `${sectionLabel}${questionLabel}之后`;
        }
        const nextBlock = target.blockIndex < blocks.length ? blocks[target.blockIndex] : null;
        if (!nextBlock) return sectionLabel ? `${sectionLabel}末尾` : '文档末尾';
        if (nextBlock.type === 'title') {
            const nextTitle = `标题「${String(nextBlock.title || '').trim()}」`;
            return sectionLabel ? `${sectionLabel}末尾（${nextTitle}之前）` : `${nextTitle}之前`;
        }
        const typeLabel = HANDOUT_BLOCK_TYPE_LABELS[nextBlock.type] || '内容块';
        return sectionLabel ? `${sectionLabel}的${typeLabel}之前` : `最前面（${typeLabel}之前）`;
    }

    function applyInsertCursor(raw) {
        const meta = window.PaperStore.meta;
        meta.insert_cursor = normalizeInsertCursor(raw);
        const target = resolveInsertTarget();
        meta.active_module_id = target.parentId || '';
        saveMetaToStorage();
        return meta.insert_cursor;
    }

    // 内容块/题目发生增删后，把失效的指针收敛回最近的合法位置。
    function refreshInsertCursor() {
        const meta = window.PaperStore.meta;
        if (meta.paper_type !== 'handout') return;
        meta.insert_cursor = normalizeInsertCursor(meta.insert_cursor);
        const target = resolveInsertTarget();
        if (target.parentId) meta.active_module_id = target.parentId;
    }

    function rerenderHandoutSidebarKeepScroll() {
        const previous = document.getElementById('paperFilterSection');
        const previousScrollTop = previous ? previous.scrollTop : 0;
        const previousList = previous ? previous.querySelector('.custom-scrollbar') : null;
        const previousListScroll = previousList ? previousList.scrollTop : 0;
        renderPart2FilterSection();
        const next = document.getElementById('paperFilterSection');
        if (next && previousScrollTop) next.scrollTop = previousScrollTop;
        const nextList = next ? next.querySelector('.custom-scrollbar') : null;
        if (nextList && previousListScroll) nextList.scrollTop = previousListScroll;
    }

    function refreshInsertCursorUi(options = {}) {
        refreshInsertCursor();
        saveMetaToStorage();
        if (window.PaperStore.activeWorkspace !== 'paper') return;
        rerenderHandoutSidebarKeepScroll();
        window.renderPaperCanvas();
        if (options.toast && window.showToast) window.showToast(options.toast, 'info');
    }

    // 把指针移到某个内容块之前/之后：统一改写成“位于下一个内容块之前”的稳定表示。
    function moveInsertCursorToGap(blockIndex, options = {}) {
        const blocks = getHandoutContentBlocks();
        const index = Math.max(0, Math.min(blocks.length, blockIndex));
        const nextBlock = blocks[index];
        applyInsertCursor({ block_id: nextBlock ? nextBlock.id : '', position: 'before' });
        if (options.render !== false) refreshInsertCursorUi(options);
    }

    window.moveInsertCursor = function (delta) {
        const target = resolveInsertTarget();
        moveInsertCursorToGap(target.blockIndex + (Number(delta) || 0));
    };

    window.moveInsertCursorToEdge = function (edge) {
        moveInsertCursorToGap(edge === 'start' ? 0 : getHandoutContentBlocks().length);
    };

    window.setInsertCursorBeforeBlock = function (id) {
        const blocks = getHandoutContentBlocks();
        const index = blocks.findIndex(block => block.id === id);
        if (index < 0) return;
        moveInsertCursorToGap(index, { toast: '插入指针已移动，后续新增内容将插入此处' });
    };

    window.setInsertCursorAfterBlock = function (id) {
        const blocks = getHandoutContentBlocks();
        const index = blocks.findIndex(block => block.id === id);
        if (index < 0) return;
        moveInsertCursorToGap(index + 1, { toast: '插入指针已移动到此模块之后' });
    };

    function applyInsertCursorAfterQuestion(qid) {
        const cartItem = window.PaperStore.cart.find(item => parseInt(item.id, 10) === qid);
        if (!cartItem) return;
        const blocks = getHandoutContentBlocks();
        const parentId = cartItem.parent_id || '';
        // 题目被删除后的回退锚点：该模块内容结束的位置（下一个标题之前）。
        let fallbackId = '';
        if (parentId) {
            const titleIndex = blocks.findIndex(block => block.id === parentId && block.type === 'title');
            let next = titleIndex >= 0 ? titleIndex + 1 : 0;
            while (next < blocks.length && blocks[next].type !== 'title') next += 1;
            fallbackId = blocks[next] ? blocks[next].id : '';
        }
        applyInsertCursor({ block_id: fallbackId, position: 'before', question_id: qid });
    }

    window.setQuestionInsertCursor = function (qid) {
        qid = parseInt(qid, 10);
        if (!window.PaperStore.cart.some(item => parseInt(item.id, 10) === qid)) return;
        applyInsertCursorAfterQuestion(qid);
        refreshInsertCursorUi({ toast: '插入指针已移到该题之后，继续“加入”会接在它后面' });
    };

    window.clearInsertCursorQuestion = function () {
        const cursor = migrateInsertCursor();
        applyInsertCursor({ block_id: cursor.block_id, position: cursor.position, question_id: 0 });
        refreshInsertCursorUi({ toast: '已解除题目级指针，恢复为模块级插入点' });
    };

    /* ---------- A4 预览内的插入指针标记与“在此插入”入口 ---------- */

    // 零高度包裹层 + 绝对定位：标记与插入入口都不参与网页预览的分页预算。
    function handoutInsertCaretHtml(label, offset = 'above', hint = '') {
        const positionClass = offset === 'below' ? '-top-2' : '-top-3';
        return `<div class="pointer-events-none relative z-20 print:hidden" style="height:0;margin-top:0" data-handout-insert-caret="1">
            <div class="absolute ${positionClass} left-0 right-0 flex items-center gap-2">
                <span class="h-[3px] w-5 shrink-0 rounded-full bg-violet-500"></span>
                <span class="h-[3px] flex-1 rounded-full bg-violet-400/70"></span>
                <span class="shrink-0 rounded-full bg-violet-600 px-2 py-0.5 text-[10px] font-sans font-bold leading-4 text-white shadow-sm"${hint ? ` title="${escapeHtml(hint)}"` : ''}>${escapeHtml(label)}</span>
            </div>
        </div>`;
    }
    function handoutInsertHandleHtml(blockId, targetLabel) {
        return `<div class="relative z-30 print:hidden" style="height:0;margin-top:0" data-handout-insert-handle-wrap="${escapeHtml(blockId)}">
            <button type="button" data-handout-insert-handle="${escapeHtml(blockId)}" onclick="event.stopPropagation(); window.openHandoutInsertMenu('${escapeHtml(blockId)}', this)"
                class="absolute -left-8 -top-1 flex h-6 w-6 items-center justify-center rounded-full border border-violet-300 bg-white text-sm font-bold leading-none text-violet-600 opacity-30 shadow-sm transition hover:opacity-100 hover:bg-violet-600 hover:text-white"
                title="在${escapeHtml(targetLabel)}之前插入标题 / 文本栏 / 表格 / 分页符" aria-label="在${escapeHtml(targetLabel)}之前插入内容">＋</button>
        </div>`;
    }
    function handoutBlockDisplayLabel(block) {
        if (!block) return '内容块';
        if (block.type === 'title') return `标题「${String(block.title || '').trim() || '未命名'}」`;
        return HANDOUT_BLOCK_TYPE_LABELS[block.type] || '内容块';
    }

    /**
     * 给预览块列表补上「每个顶层内容块的悬浮插入入口」与「当前插入指针标记」。
     * 两者都嵌在目标块内部（0 高度、绝对定位），因此不会被分页拆到相邻页。
     */
    function withHandoutInsertAffordances(list) {
        if (!Array.isArray(list) || !list.length) return list;
        const blocks = getHandoutContentBlocks();
        const cursor = migrateInsertCursor();
        const target = resolveInsertTarget();
        blocks.forEach(block => {
            const index = list.findIndex(item => item.sourceBlockId === block.id);
            if (index < 0) return;
            list[index].html = handoutInsertHandleHtml(block.id, handoutBlockDisplayLabel(block)) + list[index].html;
        });
        if (cursor.question_id) {
            const index = list.findIndex(item => item.type === 'question' && parseInt(item.qid, 10) === cursor.question_id);
            if (index >= 0) {
                list[index].html += handoutInsertCaretHtml('插入点', 'below', '后续新增题目会接在这道题之后');
                return list;
            }
        }
        if (target.blockIndex < blocks.length) {
            const blockId = blocks[target.blockIndex].id;
            const index = list.findIndex(item => item.sourceBlockId === blockId);
            if (index >= 0) {
                list[index].html = handoutInsertCaretHtml('插入点', 'above', '新增标题、文本栏或题目会插入到这里') + list[index].html;
                return list;
            }
        }
        let lastIndex = list.length - 1;
        while (lastIndex >= 0 && list[lastIndex].type === 'page_break') lastIndex -= 1;
        if (lastIndex >= 0) list[lastIndex].html += handoutInsertCaretHtml('插入点', 'below', '插入点在文档末尾，新增内容会追加到最后');
        return list;
    }

    let handoutInsertMenuElement = null;
    window.closeHandoutInsertMenu = function () {
        if (!handoutInsertMenuElement) return;
        handoutInsertMenuElement.remove();
        handoutInsertMenuElement = null;
    };
    window.openHandoutInsertMenu = function (blockId, anchor) {
        if (window.PaperStore.meta.paper_type !== 'handout') return;
        const blocks = getHandoutContentBlocks();
        const index = blocks.findIndex(block => block.id === blockId);
        if (index < 0) return;
        applyInsertCursor({ block_id: blockId, position: 'before' });
        window.closeHandoutInsertMenu();
        const anchorRect = anchor && typeof anchor.getBoundingClientRect === 'function'
            ? anchor.getBoundingClientRect()
            : null;
        const menu = document.createElement('div');
        menu.id = 'handoutInsertMenu';
        menu.setAttribute('role', 'dialog');
        menu.setAttribute('aria-label', '在此处插入内容');
        menu.className = 'fixed z-[90] w-60 rounded-2xl border border-violet-200 bg-white p-2 font-sans shadow-2xl dark:border-violet-800 dark:bg-slate-900';
        menu.innerHTML = `
            <div class="mb-1 px-1 text-[10px] font-bold text-violet-700 dark:text-violet-200">插入到指针位置：${escapeHtml(handoutBlockDisplayLabel(blocks[index]))}之前</div>
            <select id="handoutInsertMenuPreset" class="glass-select mb-1 w-full rounded-lg px-2 py-1 text-[11px]" aria-label="选择标题预设">
                <option value="">选择预设标题</option>
                ${HANDOUT_TITLES.map(title => `<option value="${escapeHtml(title)}">${escapeHtml(title)}</option>`).join('')}
                <option value="__custom__">自定义标题…</option>
            </select>
            <button type="button" onclick="window.insertHandoutTitleFromMenu()" class="mb-1 w-full rounded-lg bg-violet-600 px-2 py-1.5 text-[11px] font-semibold text-white hover:bg-violet-700">插入标题</button>
            <div class="grid grid-cols-2 gap-1">
                <button type="button" onclick="window.closeHandoutInsertMenu(); insertHandoutText()" class="rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-700 hover:border-violet-300 hover:text-violet-700 dark:border-slate-700 dark:text-slate-200">文本栏</button>
                <button type="button" onclick="window.closeHandoutInsertMenu(); insertHandoutTable()" class="rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-700 hover:border-violet-300 hover:text-violet-700 dark:border-slate-700 dark:text-slate-200">表格</button>
                <button type="button" onclick="window.closeHandoutInsertMenu(); insertHandoutPageBreak()" class="col-span-2 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-700 hover:border-violet-300 hover:text-violet-700 dark:border-slate-700 dark:text-slate-200">分页符</button>
            </div>
            <p class="mt-1 px-1 text-[10px] leading-4 text-slate-500 dark:text-slate-400">接着在左侧题库点“加入”，题目也会插入同一位置。</p>`;
        document.body.appendChild(menu);
        const menuRect = menu.getBoundingClientRect();
        let left = anchorRect ? anchorRect.right + 10 : 48;
        let top = anchorRect ? anchorRect.top : 96;
        left = Math.max(8, Math.min(Math.max(8, window.innerWidth - menuRect.width - 8), left));
        top = Math.max(8, Math.min(Math.max(8, window.innerHeight - menuRect.height - 8), top));
        menu.style.left = `${Math.round(left)}px`;
        menu.style.top = `${Math.round(top)}px`;
        handoutInsertMenuElement = menu;
        rerenderHandoutSidebarKeepScroll();
        window.renderPaperCanvas();
    };
    window.insertHandoutTitleFromMenu = function () {
        const select = document.getElementById('handoutInsertMenuPreset');
        const value = select ? select.value : '';
        window.closeHandoutInsertMenu();
        window.insertHandoutTitle(value === '__custom__' ? '' : value);
    };
    document.addEventListener('mousedown', event => {
        if (!handoutInsertMenuElement) return;
        const target = event.target;
        if (target && target.closest && (target.closest('#handoutInsertMenu') || target.closest('[data-handout-insert-handle]'))) return;
        window.closeHandoutInsertMenu();
    }, true);
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape') return;
        window.closeHandoutInsertMenu();
    });

    function persistHandoutBlocks() {
        window.PaperStore.meta.content_blocks_version = 1;
        refreshInsertCursor();
        saveMetaToStorage();
        if (window.PaperStore.activeWorkspace === 'paper') window.renderPaperCanvas();
    }
    let handoutPreviewRenderTimer = 0;
    function readHandoutPreviewText(element) {
        const readNode = node => {
            if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
            if (node.nodeType !== Node.ELEMENT_NODE) return '';
            if (node.classList.contains('katex')) {
                const annotation = node.querySelector('annotation[encoding="application/x-tex"]');
                if (!annotation) return node.textContent || '';
                const display = Boolean(node.parentElement && node.parentElement.classList.contains('katex-display'));
                const delimiter = display ? '$$' : '$';
                return `${delimiter}${annotation.textContent || ''}${delimiter}`;
            }
            if (node.tagName === 'BR') return '\n';
            const text = Array.from(node.childNodes).map(readNode).join('');
            return ['DIV', 'P'].includes(node.tagName) ? `${text}\n` : text;
        };
        return Array.from(element.childNodes).map(readNode).join('')
            .replace(/\r/g, '')
            .replace(/\n$/, '')
            .slice(0, 20000);
    }
    window.updateHandoutPreviewText = function (element) {
        if (!element || window.PaperStore.meta.paper_type !== 'handout') return false;
        const id = element.dataset.handoutTextEdit;
        const block = (window.PaperStore.meta.content_blocks || []).find(item => item.id === id && item.type === 'text');
        if (!block) return false;
        const content = readHandoutPreviewText(element);
        if (block.content === content) return false;
        block.content = content;
        const sideEditor = Array.from(document.querySelectorAll('[data-handout-text-input]'))
            .find(input => input.dataset.handoutTextInput === id);
        if (sideEditor) sideEditor.value = content;
        saveMetaToStorage();
        return true;
    };
    window.cancelHandoutPreviewRender = function () {
        if (handoutPreviewRenderTimer) window.clearTimeout(handoutPreviewRenderTimer);
        handoutPreviewRenderTimer = 0;
    };
    window.finishHandoutPreviewText = function (element) {
        const changed = window.updateHandoutPreviewText(element);
        window.cancelHandoutPreviewRender();
        if (!changed) return;
        handoutPreviewRenderTimer = window.setTimeout(() => {
            handoutPreviewRenderTimer = 0;
            if (window.PaperStore.meta.paper_type !== 'handout') return;
            renderPart2FilterSection();
            window.renderPaperCanvas();
        }, 120);
    };
    window.setPaperType = function (value) {
        window.updatePaperMeta('paper_type', value);
        if (value === 'handout') {
            const meta = window.PaperStore.meta;
            const hasRootQuestionBlock = (meta.content_blocks || []).some(block => block.type === 'questions' && !block.parent_id);
            const hasRootQuestions = window.PaperStore.cart.some(item => !(item.parent_id || ''));
            // 只有从试卷模式带过来的题目才需要根级题目组；空讲义不再预置空的“题目模块”。
            if (!hasRootQuestionBlock && hasRootQuestions) {
                meta.content_blocks.unshift({ id: `questions-${Date.now()}`, type: 'questions', parent_id: '' });
            }
            meta.insert_cursor = migrateInsertCursor();
            refreshInsertCursor();
            persistHandoutBlocks();
        }
        renderPart2FilterSection();
    };

    // 在指针位置插入一个内容块，插入后指针停在新块之后（连续插入保持顺序）。
    function insertHandoutBlockAtCursor(block) {
        const blocks = getHandoutContentBlocks();
        const target = resolveInsertTarget();
        const index = Math.max(0, Math.min(blocks.length, target.blockIndex));
        if (block.type !== 'title') block.parent_id = target.parentId || '';
        blocks.splice(index, 0, block);
        const nextBlock = blocks[index + 1];
        applyInsertCursor({ block_id: nextBlock ? nextBlock.id : '', position: 'before' });
        persistHandoutBlocks();
        renderPart2FilterSection();
        return { index, parentId: target.parentId || '' };
    }

    // 新标题接管其后的同级内容块，保证外显顺序与数据归属（parent_id）一致。
    function adoptHandoutFollowingBlocks(newTitleId, fromIndex) {
        const blocks = getHandoutContentBlocks();
        const cart = window.PaperStore.cart || [];
        let sectionId = '';
        for (let index = fromIndex - 1; index >= 0; index -= 1) {
            if (blocks[index].type === 'title') { sectionId = blocks[index].id; break; }
        }
        let sectionQuestionsIndex = -1;
        for (let index = blocks.length - 1; index >= 0; index -= 1) {
            const block = blocks[index];
            if (block.type === 'questions' && block.id !== newTitleId && (block.parent_id || '') === (sectionId || '')) {
                sectionQuestionsIndex = index;
                break;
            }
        }
        const adopted = [];
        for (let index = fromIndex; index < blocks.length; index += 1) {
            const block = blocks[index];
            if (block.type === 'title') break;
            if ((block.parent_id || '') !== (sectionId || '')) break;
            block.parent_id = newTitleId;
            adopted.push(block);
        }
        if (!adopted.length) return 0;
        if (sectionQuestionsIndex >= fromIndex) {
            let moved = 0;
            cart.forEach(item => {
                if ((item.parent_id || '') === (sectionId || '')) {
                    item.parent_id = newTitleId;
                    moved += 1;
                }
            });
            if (moved) saveCartToStorage();
        }
        return adopted.length;
    }

    window.insertHandoutTitle = function (title) {
        const meta = window.PaperStore.meta;
        if (meta.paper_type !== 'handout') window.updatePaperMeta('paper_type', 'handout');
        const cleanTitle = String(title || '').trim() || prompt('输入板块标题', '新板块');
        if (!cleanTitle) return;
        const blocks = getHandoutContentBlocks();
        const cart = window.PaperStore.cart;
        const target = resolveInsertTarget();
        const insertIndex = Math.max(0, Math.min(blocks.length, target.blockIndex));
        // 指针吸附在某一题之后时，把该题之后、同模块的题目拆到新标题下，
        // 使“在第 N 题后插入标题”真正把模块一分为二，而不是排到整组题目之后。
        let splitQuestionIds = [];
        if (target.questionId) {
            const cartIndex = cart.findIndex(item => parseInt(item.id, 10) === target.questionId);
            if (cartIndex >= 0) {
                const splitParentId = cart[cartIndex].parent_id || '';
                splitQuestionIds = cart.slice(cartIndex + 1)
                    .filter(item => (item.parent_id || '') === splitParentId)
                    .map(item => parseInt(item.id, 10));
            }
        }
        const titleCount = blocks.filter(block => block.type === 'title').length;
        const block = {
            id: `title-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            type: 'title',
            title: cleanTitle.slice(0, 80),
            style: ['line', 'badge', 'banner'][titleCount % 3],
            heading_level: 1,
            align: 'center',
            page_break: false
        };
        blocks.splice(insertIndex, 0, block);
        const adoptedCount = adoptHandoutFollowingBlocks(block.id, insertIndex + 1);
        if (splitQuestionIds.length) {
            const splitIds = new Set(splitQuestionIds);
            cart.forEach(item => {
                if (splitIds.has(parseInt(item.id, 10))) item.parent_id = block.id;
            });
            saveCartToStorage();
            ensureHandoutQuestionBlock(block.id, insertIndex + 1);
        }
        const nextBlock = blocks[insertIndex + 1];
        applyInsertCursor({ block_id: nextBlock ? nextBlock.id : '', position: 'before' });
        persistHandoutBlocks();
        renderPart2FilterSection();
        if (window.showToast) {
            const movedParts = [];
            if (splitQuestionIds.length) movedParts.push(`${splitQuestionIds.length} 道题`);
            if (adoptedCount > 0) movedParts.push(`${adoptedCount} 个内容块`);
            window.showToast(
                movedParts.length
                    ? `已插入标题「${cleanTitle}」，并把其下 ${movedParts.join('、')}归入该标题`
                    : `已插入标题「${cleanTitle}」，后续题目与文本会接在它下面`,
                'success'
            );
        }
    };
    window.insertHandoutText = function () {
        const blocks = getHandoutContentBlocks();
        if (!blocks.some(block => block.type === 'title')) {
            if (window.showToast) window.showToast('请先插入一个标题模块', 'warning');
            return;
        }
        insertHandoutBlockAtCursor({ id: `text-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: 'text', parent_id: '', content: '', font_family: 'SimSun', font_size: 12, bold: false, italic: false, color: '#222222', align: 'left' });
    };
    window.activateHandoutModule = function (id) {
        const blocks = getHandoutContentBlocks();
        const titleIndex = blocks.findIndex(block => block.id === id && block.type === 'title');
        if (titleIndex < 0) return;
        let next = titleIndex + 1;
        while (next < blocks.length && blocks[next].type !== 'title') next += 1;
        moveInsertCursorToGap(next, { toast: `插入指针已移到「${blocks[titleIndex].title || '未命名模块'}」末尾` });
    };
    window.editHandoutTitle = function (id) {
        const block = (window.PaperStore.meta.content_blocks || []).find(item => item.id === id && item.type === 'title');
        if (!block) return;
        const title = prompt('编辑板块标题', block.title || '');
        if (title && title.trim()) window.updateHandoutBlock(id, 'title', title.trim().slice(0, 80));
        renderPart2FilterSection();
    };
    window.duplicateHandoutBlock = function (id) {
        const blocks = window.PaperStore.meta.content_blocks || [];
        const index = blocks.findIndex(item => item.id === id);
        if (index < 0) return;
        const source = blocks[index];
        const makeCopy = (block, parentId = block.parent_id || '') => {
            const copy = JSON.parse(JSON.stringify(block));
            copy.id = `${copy.type}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
            if (copy.type === 'questions') copy.question_ids = [];
            if (copy.type !== 'title') copy.parent_id = parentId;
            return copy;
        };
        let copies;
        let insertAt = index + 1;
        if (source.type === 'title') {
            const children = blocks.filter(block => block.parent_id === source.id);
            const copiedTitle = makeCopy(source);
            copies = [copiedTitle, ...children.map(block => makeCopy(block, copiedTitle.id))];
            const lastChildIndex = Math.max(index, ...children.map(block => blocks.findIndex(item => item.id === block.id)));
            insertAt = lastChildIndex + 1;
            window.PaperStore.meta.active_module_id = copiedTitle.id;
        } else {
            copies = [makeCopy(source)];
        }
        blocks.splice(insertAt, 0, ...copies);
        const nextBlock = blocks[insertAt + copies.length];
        applyInsertCursor({ block_id: nextBlock ? nextBlock.id : '', position: 'before' });
        persistHandoutBlocks(); renderPart2FilterSection();
    };
    let draggedHandoutBlockId = '';
    window.onHandoutBlockDragStart = function (event, id) {
        draggedHandoutBlockId = id;
        event.dataTransfer?.setData('text/plain', id);
        if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
    };
    window.onHandoutBlockDrop = function (event, targetId) {
        event.preventDefault();
        const sourceId = event.dataTransfer?.getData('text/plain') || draggedHandoutBlockId;
        const blocks = window.PaperStore.meta.content_blocks || [];
        const sourceIndex = blocks.findIndex(item => item.id === sourceId);
        const targetIndex = blocks.findIndex(item => item.id === targetId);
        if (sourceIndex < 0 || targetIndex < 0 || sourceIndex === targetIndex) return;
        const source = blocks[sourceIndex];
        const target = blocks[targetIndex];
        if (source.type === 'title' || target.type === 'title') {
            if (source.type !== 'title' || target.type !== 'title') return;
            const section = blocks.filter(block => block.id === sourceId || block.parent_id === sourceId);
            const remaining = blocks.filter(block => block.id !== sourceId && block.parent_id !== sourceId);
            const insertAt = remaining.findIndex(block => block.id === targetId);
            if (insertAt < 0) return;
            remaining.splice(insertAt, 0, ...section);
            window.PaperStore.meta.content_blocks = remaining;
        } else {
            if ((source.parent_id || '') !== (target.parent_id || '')) return;
            const [moved] = blocks.splice(sourceIndex, 1);
            const insertAt = blocks.findIndex(item => item.id === targetId);
            if (insertAt < 0) return;
            blocks.splice(insertAt, 0, moved);
        }
        draggedHandoutBlockId = '';
        persistHandoutBlocks(); renderPart2FilterSection();
    };
    window.insertHandoutTable = function () {
        const blocks = getHandoutContentBlocks();
        if (!blocks.some(block => block.type === 'title')) {
            if (window.showToast) window.showToast('请先插入一个标题模块', 'warning');
            return;
        }
        const rows = Math.max(1, Math.min(20, parseInt(prompt('表格行数', '3'), 10) || 3));
        const cols = Math.max(1, Math.min(10, parseInt(prompt('表格列数', '2'), 10) || 2));
        insertHandoutBlockAtCursor({ id: `table-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: 'table', parent_id: '', rows: Array.from({ length: rows }, () => Array(cols).fill('')) });
    };
    window.insertHandoutPageBreak = function () {
        const blocks = getHandoutContentBlocks();
        if (!blocks.some(block => block.type === 'title')) {
            if (window.showToast) window.showToast('请先插入一个标题模块', 'warning');
            return;
        }
        insertHandoutBlockAtCursor({ id: `page-break-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, type: 'page_break', parent_id: '' });
    };
    window.updateHandoutBlock = function (id, key, value) {
        const block = (window.PaperStore.meta.content_blocks || []).find(item => item.id === id);
        if (!block) return;
        if (key === 'font_size') value = Math.max(8, Math.min(48, parseInt(value, 10) || 12));
        if (key === 'color' && !/^#[0-9a-fA-F]{6}$/.test(value)) return;
        block[key] = value;
        persistHandoutBlocks();
    };
    window.updateHandoutTableCell = function (id, row, col, value) {
        const block = (window.PaperStore.meta.content_blocks || []).find(item => item.id === id && item.type === 'table');
        if (!block || !block.rows[row]) return;
        block.rows[row][col] = value.slice(0, 1000);
        persistHandoutBlocks();
    };
    window.mutateHandoutTable = function (id, action) {
        const block = (window.PaperStore.meta.content_blocks || []).find(item => item.id === id && item.type === 'table');
        if (!block) return;
        if (action === 'add-row' && block.rows.length < 20) block.rows.push(Array(block.rows[0].length).fill(''));
        if (action === 'remove-row' && block.rows.length > 1) block.rows.pop();
        if (action === 'add-col' && block.rows[0].length < 10) block.rows.forEach(row => row.push(''));
        if (action === 'remove-col' && block.rows[0].length > 1) block.rows.forEach(row => row.pop());
        persistHandoutBlocks(); renderPart2FilterSection();
    };
    window.moveHandoutBlock = function (id, direction) {
        const blocks = window.PaperStore.meta.content_blocks || [];
        const source = blocks.find(item => item.id === id);
        if (!source) return;
        const siblings = source.type === 'title'
            ? blocks.filter(item => item.type === 'title')
            : blocks.filter(item => item.type !== 'title' && (item.parent_id || '') === (source.parent_id || ''));
        const index = siblings.findIndex(item => item.id === id);
        const target = siblings[index + (direction === 'up' ? -1 : 1)];
        if (!target) return;
        const sourceId = direction === 'up' ? id : target.id;
        const targetId = direction === 'up' ? target.id : id;
        window.onHandoutBlockDrop({ preventDefault() {}, dataTransfer: { getData: () => sourceId } }, targetId);
    };
    window.deleteHandoutBlock = function (id) {
        if (!confirm('删除这个内容块？')) return;
        const meta = window.PaperStore.meta;
        const blocksBefore = meta.content_blocks || [];
        const removedIndex = blocksBefore.findIndex(block => block.id === id);
        const cursorBefore = migrateInsertCursor();
        const childIds = blocksBefore.filter(block => block.parent_id === id).map(block => block.id);
        const removedIds = new Set([id, ...childIds]);
        const removedQuestionIds = new Set(blocksBefore.filter(block => removedIds.has(block.id) && block.type === 'questions').flatMap(block => block.question_ids || []));
        const removedParents = new Set(blocksBefore.filter(block => removedIds.has(block.id) && block.type === 'title').map(block => block.id));
        const removedQuestionGroups = blocksBefore.filter(block => removedIds.has(block.id) && block.type === 'questions');
        removedQuestionGroups.forEach(block => removedParents.add(block.parent_id || ''));
        meta.content_blocks = blocksBefore.filter(block => !removedIds.has(block.id));
        window.PaperStore.cart = window.PaperStore.cart.filter(item => !removedQuestionIds.has(parseInt(item.id, 10)) && !removedParents.has(item.parent_id || ''));
        saveCartToStorage();
        if (meta.active_module_id === id) meta.active_module_id = '';
        // 指针锚点被删掉时，收敛到被删内容原来的位置，而不是直接跳到文档末尾。
        const anchorMissing = Boolean(cursorBefore.block_id && removedIds.has(cursorBefore.block_id));
        const questionMissing = Boolean(cursorBefore.question_id
            && !window.PaperStore.cart.some(item => parseInt(item.id, 10) === cursorBefore.question_id));
        if (removedIndex >= 0 && (anchorMissing || questionMissing)) {
            const nextBlock = meta.content_blocks[Math.min(removedIndex, Math.max(0, meta.content_blocks.length - 1))];
            meta.insert_cursor = normalizeInsertCursor({ block_id: nextBlock ? nextBlock.id : '', position: 'before' });
        }
        persistHandoutBlocks(); renderPart2FilterSection();
    };

    // Render Full Paper Workspace (Part 2, Part 3, Part 4)
    window.renderPaperWorkspace = async function () {
        await fetchBankQuestions();
        await ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart2FilterSection();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };

    let paperOutlineMindmapInstance = null;
    let paperOutlineMindmapRequestSeq = 0;
    // 大纲题量统计按「年级上限」分别缓存：同一棵树在 不限 / 六年级上册 …
    // 下显示的是不同题数，不能再用一份全局统计覆盖。
    const paperOutlineStatsCache = new Map();
    const paperOutlineStatsRequests = new Map();

    function paperOutlineGrade() {
        return String(window.PaperStore?.filters?.grade || '').trim();
    }

    function paperOutlineCountLabel(item) {
        if (item?.question_count === undefined) return '统计中…';
        const counts = item?.difficulty_counts || {};
        const total = Number(item?.question_count) || 0;
        return `${total}题 · 容易${Number(counts.level_1) || 0} 较易${Number(counts.level_2) || 0} 中等${Number(counts.level_3) || 0} 较难${Number(counts.level_4) || 0} 困难${Number(counts.level_5) || 0} · 待重评${Number(item?.unregraded_count) || 0} · 单选${Number(item?.single_choice_count) || 0}`;
    }

    function paperOutlineOptionLabel(item) {
        return item?.question_count === undefined
            ? item.title
            : `${item.title}（${paperOutlineCountLabel(item)}）`;
    }

    function applyPaperOutlineStats(outline, data, gradeKey) {
        // 请求可能比用户切年级慢：只把结果套到仍然匹配的那一档上。
        if (paperOutlineGrade() !== gradeKey) return;
        const statsById = new Map((data?.nodes || []).map(node => [String(node.id), node]));
        outline.nodes.forEach(node => {
            const stats = statsById.get(String(node.id));
            if (stats) {
                node.question_count = stats.question_count;
                node.difficulty_counts = stats.difficulty_counts;
                node.unregraded_count = stats.unregraded_count;
                node.single_choice_count = stats.single_choice_count;
            }
        });
    }

    function ensurePaperOutlineStatsLoaded(outline) {
        if (!Array.isArray(outline?.nodes) || !outline.nodes.length) return;
        const gradeKey = paperOutlineGrade();
        const cached = paperOutlineStatsCache.get(gradeKey);
        if (cached) {
            applyPaperOutlineStats(outline, cached, gradeKey);
            return;
        }
        if (paperOutlineStatsRequests.has(gradeKey)) return;
        const url = gradeKey
            ? `/api/knowledge-outline/stats?grade=${encodeURIComponent(gradeKey)}`
            : '/api/knowledge-outline/stats';
        const request = fetch(url)
            .then(response => {
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                return response.json();
            })
            .then(data => {
                paperOutlineStatsCache.set(gradeKey, data);
                applyPaperOutlineStats(outline, data, gradeKey);
                if (paperOutlineGrade() === gradeKey) renderPart2FilterSection();
            })
            .catch(error => {
                console.warn('Load paper outline statistics error:', error);
            })
            .finally(() => {
                paperOutlineStatsRequests.delete(gradeKey);
            });
        paperOutlineStatsRequests.set(gradeKey, request);
    }

    function paperOutlineMindmapNode(item, depth) {
        const children = Array.isArray(item.children)
            ? item.children.map(child => paperOutlineMindmapNode(child, depth + 1))
            : [];
        const node = {
            id: item.id,
            name: `${item.title || '未命名节点'}（${paperOutlineCountLabel(item)}）`
        };
        if (children.length) {
            // Keep the first two outline levels visible and let Markmap's
            // native click handler reveal deeper branches on demand.
            if (depth >= 2) node._children = children;
            else node.children = children;
        }
        return node;
    }

    function paperOutlineMindmapSetStatus(message, isError) {
        const status = document.getElementById('paperOutlineMindmapStatus');
        if (!status) return;
        status.textContent = message;
        status.classList.toggle('text-rose-600', Boolean(isError));
        status.classList.toggle('dark:text-rose-300', Boolean(isError));
    }

    function paperOutlineMindmapRender(data) {
        const svg = document.getElementById('paperOutlineMindmapSvg');
        if (!svg || !window.markmap || !window.d3) {
            throw new Error('思维导图渲染组件未加载');
        }
        window.d3.select(svg).selectAll('*').remove();
        const systems = Array.isArray(data.systems) ? data.systems : [];
        const total = Number.isFinite(Number(data.total_question_count))
            ? Number(data.total_question_count)
            : 0;
        const totalDifficultyCounts = data.total_difficulty_counts || {};
        const root = {
            id: 'paper-outline-root',
            name: `完整大纲树（${paperOutlineCountLabel({ question_count: total, difficulty_counts: totalDifficultyCounts, unregraded_count: data.total_unregraded_count, single_choice_count: data.total_single_choice_count })}）`,
            children: systems.map(system => paperOutlineMindmapNode({
                id: system.id,
                title: system.title,
                question_count: system.question_count,
                difficulty_counts: system.difficulty_counts,
                single_choice_count: system.single_choice_count,
                children: system.children
            }, 1))
        };
        paperOutlineMindmapInstance = new window.markmap(svg, root, {
            preset: 'colorful',
            renderer: 'boxed',
            duration: 250,
            nodeHeight: 24,
            nodePadding: 10,
            spacingVertical: 7,
            spacingHorizontal: 70,
            autoFit: true
        });
        return { total, totalDifficultyCounts, nodeCount: systems.length };
    }

    window.closePaperOutlineMindmap = function () {
        const modal = document.getElementById('paperOutlineMindmapModal');
        if (!modal) return;
        paperOutlineMindmapRequestSeq += 1;
        window.MathBankModal?.close(modal);
        modal.classList.add('hidden');
        modal.classList.remove('flex', 'opacity-100');
        const surface = modal.querySelector('[data-modal-surface]');
        surface?.classList.remove('scale-100');
        surface?.classList.add('scale-95');
        const svg = document.getElementById('paperOutlineMindmapSvg');
        if (svg && window.d3) window.d3.select(svg).selectAll('*').remove();
        paperOutlineMindmapInstance = null;
    };

    window.openPaperOutlineMindmap = async function () {
        const modal = document.getElementById('paperOutlineMindmapModal');
        if (!modal) return;
        const meta = document.getElementById('paperOutlineMindmapMeta');
        const seq = ++paperOutlineMindmapRequestSeq;
        modal.classList.remove('hidden');
        modal.classList.add('flex', 'opacity-100');
        const surface = modal.querySelector('[data-modal-surface]');
        surface?.classList.remove('scale-95');
        surface?.classList.add('scale-100');
        if (meta) meta.textContent = '正在加载大纲数据...';
        paperOutlineMindmapSetStatus('正在加载大纲数据...');
        window.MathBankModal?.open(modal, { onEscape: window.closePaperOutlineMindmap });
        requestAnimationFrame(() => {
            const title = document.getElementById('paperOutlineMindmapTitle');
            if (title && modal.getAttribute('aria-hidden') === 'false') {
                title.focus({ preventScroll: true });
            }
        });
        const grade = paperOutlineGrade();
        try {
            const statsUrl = grade
                ? `/api/knowledge-outline/stats?grade=${encodeURIComponent(grade)}`
                : '/api/knowledge-outline/stats';
            const response = await fetch(statsUrl);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const data = await response.json();
            if (seq !== paperOutlineMindmapRequestSeq) return;
            const rendered = paperOutlineMindmapRender(data);
            const focusTitleAfterRender = () => {
                const title = document.getElementById('paperOutlineMindmapTitle');
                if (title && modal.getAttribute('aria-hidden') === 'false') {
                    title.focus({ preventScroll: true });
                }
            };
            focusTitleAfterRender();
            const source = data.markdown_path || data.source_name || 'knowledge_outline.md';
            const totalCounts = rendered.totalDifficultyCounts || {};
            const totalLabel = paperOutlineCountLabel({ question_count: rendered.total, difficulty_counts: totalCounts, unregraded_count: data.total_unregraded_count, single_choice_count: data.total_single_choice_count });
            if (meta) meta.textContent = `来源：${source} · 共 ${totalLabel}${grade ? ` · 年级上限 ${grade}` : ''} · 点击节点展开或收起下级分支`;
            paperOutlineMindmapSetStatus(`已加载 ${rendered.nodeCount} 个大纲体系；节点括号内依次为总题数、容易、较易、中等、较难、困难、待重评和单选题`);
        } catch (error) {
            if (seq !== paperOutlineMindmapRequestSeq) return;
            console.error('Load outline mind map error:', error);
            paperOutlineMindmapSetStatus('大纲树加载失败，请稍后重试。', true);
            if (meta) meta.textContent = '无法加载大纲数据';
        }
    };

    // Render Part 2: Config & 3-Level Cascade Filter Section
    function renderPart2FilterSection() {
        const meta = window.PaperStore.meta;
        const f = window.PaperStore.filters;
        const container = document.getElementById('paperFilterSection');
        if (!container) return;

        const tree = window.categoryTree || {};
        const metadata = window.systemMetadata || {};
        const outline = window.knowledgeOutline || {};
        const nodes = Array.isArray(outline.nodes) ? outline.nodes : [];
        ensurePaperOutlineStatsLoaded(outline);
        const nodeMap = new Map(nodes.map(node => [node.id, node]));
        const roots = (outline.systems || []).map(system => nodeMap.get(system.id) || system);

        // 1. Build Compulsory Book options
        let bookOptions = `<option value="">-- 选择大纲体系 --</option>`;
        roots.forEach(root => {
            bookOptions += `<option value="${escapeHtml(root.id)}" ${f.compulsory === root.title ? 'selected' : ''}>${escapeHtml(paperOutlineOptionLabel(root))}</option>`;
        });

        // 2. Build Chapter options (Level 2)
        // 4. Build Question Type options
        let qTypeOptions = `<option value="">全部题型</option>`;
        const qTypes = metadata.question_types || [
            { value: 'single_choice', label: '单选题' },
            { value: 'multi_choice', label: '多选题' },
            { value: 'fill_in_blank', label: '填空题' },
            { value: 'detailed_answer', label: '解答题' }
        ];
        qTypes.forEach(t => {
            qTypeOptions += `<option value="${escapeHtml(t.value)}" ${f.question_type === t.value ? 'selected' : ''}>${escapeHtml(t.label)}</option>`;
        });

        // 5. Build Difficulty options. Module two only offers the five-level scale;
        // legacy basic/medium/advanced questions are re-graded instead of filtered here.
        const difficulties = [
            { value: 'level_1', label: '容易' },
            { value: 'level_2', label: '较易' },
            { value: 'level_3', label: '中等' },
            { value: 'level_4', label: '较难' },
            { value: 'level_5', label: '困难' }
        ];
        const difficultySelectable = difficulties.some(d => d.value === f.difficulty);
        if (!difficultySelectable) {
            f.difficulty = '';
            f.difficulty_scope = 'exact';
        }
        const difficultyScopeOn = Boolean(f.difficulty) && f.difficulty_scope === 'below';
        let diffOptions = `<option value="">全部难度</option>`;
        difficulties.forEach(d => {
            diffOptions += `<option value="${escapeHtml(d.value)}" ${f.difficulty === d.value ? 'selected' : ''}>${escapeHtml(d.label)}${difficultyScopeOn && f.difficulty === d.value ? '（及以下）' : ''}</option>`;
        });

        // 年级上限：按题目已确认的 K12 主/辅概念与来源卷名判断，供「给低年级
        // 学生找题」时把高年级题整批挡掉。空串 = 不限，保持原行为。
        const gradeValues = ['六年级上册', '六年级下册', '七年级上册', '七年级下册', '八年级上册', '八年级下册', '九年级上册', '九年级下册'];
        let gradeOptions = `<option value="">不限年级</option>`;
        gradeValues.forEach(value => {
            gradeOptions += `<option value="${escapeHtml(value)}" ${f.grade === value ? 'selected' : ''}>${escapeHtml(value)}</option>`;
        });

        container.innerHTML = `
            <div class="space-y-2 bg-white dark:bg-slate-900 border border-slate-200/80 dark:border-slate-800 p-3 rounded-2xl shadow-sm">
                <!-- Top Row: Paper Metadata -->
                <div class="grid grid-cols-1 md:grid-cols-3 gap-2">
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5">主标题</label>
                        <input type="text" id="paperMetaTitle" value="${escapeHtml(meta.title)}" 
                            oninput="updatePaperMeta('title', this.value)" onchange="updatePaperMeta('title', this.value)"
                            class="glass-input w-full px-2 py-1 text-xs rounded-lg" placeholder="如：2026年高中数学期末考试">
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5">副标题 / 备注</label>
                        <input type="text" id="paperMetaSubtitle" value="${escapeHtml(meta.subtitle)}" 
                            oninput="updatePaperMeta('subtitle', this.value)" onchange="updatePaperMeta('subtitle', this.value)"
                            class="glass-input w-full px-2 py-1 text-xs rounded-lg" placeholder="可选副标题/说明...">
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5">文档模式</label>
                        <select id="paperMetaType" onchange="setPaperType(this.value)"
                            class="glass-select w-full px-2 py-1 text-xs rounded-lg">
                            <option value="exam_19" ${meta.paper_type === 'exam_19' ? 'selected' : ''}>19题高考卷 (含答题卡)</option>
                            <option value="exam" ${meta.paper_type === 'exam' ? 'selected' : ''}>常规试卷</option>
                            <option value="quiz" ${meta.paper_type === 'quiz' ? 'selected' : ''}>日常小练</option>
                            <option value="handout" ${meta.paper_type === 'handout' ? 'selected' : ''}>讲义模块</option>
                        </select>
                    </div>
                </div>

                ${meta.paper_type === 'handout' ? renderHandoutBlockControls(meta) : ''}

                <!-- Dynamic knowledge-point cascade -->
                <div class="pt-1.5 border-t border-slate-100 dark:border-slate-800/60 space-y-1">
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5">按大纲路径筛选</label>
                        <select id="paperFilterCompulsory" onchange="onPaperFilterChange('knowledgeNode', this.value)"
                            class="glass-select w-full px-2 py-1 text-xs rounded-lg">
                            ${bookOptions}
                        </select>
                    </div>
                    <div id="paperKnowledgeCascade" class="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-6 gap-2"></div>
                    <div id="paperKnowledgePath" class="text-[10px] text-slate-500 min-h-[16px]"></div>
                    <select id="paperFilterKnowledgeMatch" onchange="onPaperFilterChange('knowledgeMatch', this.value)" class="glass-select w-full px-2 py-1 text-xs rounded-lg mt-1">
                        <option value="any" ${f.knowledgeMatch !== 'all' ? 'selected' : ''}>匹配任意知识点</option>
                        <option value="all" ${f.knowledgeMatch === 'all' ? 'selected' : ''}>必须包含全部知识点</option>
                    </select>
                </div>

                <div class="pt-1.5 border-t border-slate-100 dark:border-slate-800/60 space-y-1">
                    <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400" for="paperK12Search">按 K12 Concept / Skill 标签筛选</label>
                    <div class="flex gap-2">
                        <input id="paperK12Search" class="glass-input min-w-0 flex-1 px-2 py-1 text-xs rounded-lg" placeholder="搜索 K12 标签">
                        <button type="button" id="paperK12SearchButton" class="glass-btn shrink-0 px-2 py-1 text-xs rounded-lg" title="搜索 K12 标签" aria-label="搜索 K12 标签"><i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i></button>
                    </div>
                    <select id="paperK12NodeSelect" multiple size="4" class="glass-select w-full px-2 py-1 text-xs rounded-lg" aria-label="K12 标签筛选"><option value="">先搜索 K12 标签</option></select>
                    <div class="flex items-center justify-between gap-2"><p id="paperK12Selection" class="text-[10px] text-slate-400"></p><button type="button" id="paperK12Clear" class="rounded px-2 py-1 text-[10px] text-rose-600">清除</button></div>
                </div>

                <!-- Middle Row 2: Question Type, Grade Ceiling, Difficulty & Search Input -->
                <div class="grid grid-cols-2 sm:grid-cols-5 gap-2">
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5">题型</label>
                        <select id="paperFilterType" onchange="onPaperFilterChange('question_type', this.value)"
                            class="glass-select w-full px-2 py-1 text-xs rounded-lg">
                            ${qTypeOptions}
                        </select>
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-0.5" for="paperFilterGrade">年级上限</label>
                        <select id="paperFilterGrade" onchange="onPaperFilterChange('grade', this.value)"
                            title="只保留主/辅 K12 概念都不高于所选年级的题目；来源卷名写明更高年级的题也会剔除。没有 K12 标签的题无法判断年级，仍会显示。"
                            class="glass-select w-full px-2 py-1 text-xs rounded-lg">
                            ${gradeOptions}
                        </select>
                        <p class="mt-0.5 text-[9px] leading-3 text-slate-400">${f.grade ? `≤ ${escapeHtml(f.grade)}` : '不限：可能含高年级题'}</p>
                    </div>
                    <div>
                        <div class="mb-0.5 flex items-center justify-between gap-1">
                            <label class="block text-xs font-semibold text-slate-500 dark:text-slate-400" for="paperFilterDifficulty">难度</label>
                            <label for="paperFilterDifficultyScope"
                                class="inline-flex items-center gap-1 text-[10px] font-semibold ${f.difficulty ? 'cursor-pointer text-violet-600 dark:text-violet-300' : 'cursor-not-allowed text-slate-300 dark:text-slate-600'}"
                                title="勾选后展示该难度及更容易的题目：选「中等」会同时显示较易、容易">
                                <input id="paperFilterDifficultyScope" type="checkbox" ${difficultyScopeOn ? 'checked' : ''} ${f.difficulty ? '' : 'disabled'}
                                    onchange="onPaperFilterChange('difficulty_scope', this.checked)"
                                    class="h-3.5 w-3.5 rounded border-slate-300 accent-violet-600 dark:border-slate-600">
                                <span>含更易</span>
                            </label>
                        </div>
                        <select id="paperFilterDifficulty" onchange="onPaperFilterChange('difficulty', this.value)"
                            class="glass-select w-full px-2 py-1 text-xs rounded-lg">
                            ${diffOptions}
                        </select>
                    </div>
                    <div class="col-span-2">
                        <div class="mb-0.5 flex flex-wrap items-center justify-between gap-2">
                            <label for="paperFilterKeyword" class="text-xs font-semibold text-slate-500 dark:text-slate-400">来源 / 自定义标签 / 关键词</label>
                            <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                                <label for="paperFilterHasImage" class="inline-flex min-h-8 cursor-pointer items-center gap-1.5 text-xs font-semibold text-slate-600 dark:text-slate-300">
                                    <input id="paperFilterHasImage" type="checkbox" ${f.has_image ? 'checked' : ''}
                                        onchange="onPaperFilterChange('has_image', this.checked)"
                                        class="h-4 w-4 rounded border-slate-300 accent-violet-600 dark:border-slate-600">
                                    <i class="fa-regular fa-image text-violet-500" aria-hidden="true"></i>
                                    <span>含图片</span>
                                </label>
                                <label for="paperFilterOnlyCart" id="paperFilterOnlyCartLabel"
                                    class="inline-flex min-h-8 cursor-pointer items-center gap-1.5 text-xs font-semibold ${f.only_cart ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-600 dark:text-slate-300'}"
                                    title="只显示已加入右侧试卷的题目；开启后仍可叠加难度、知识点、关键词等筛选，方便把试卷载入后逐题做笔记备课">
                                    <input id="paperFilterOnlyCart" type="checkbox" ${f.only_cart ? 'checked' : ''}
                                        onchange="onPaperFilterChange('only_cart', this.checked)"
                                        class="h-4 w-4 rounded border-slate-300 accent-emerald-600 dark:border-slate-600">
                                    <i class="fa-solid fa-file-circle-check text-emerald-500" aria-hidden="true"></i>
                                    <span>只看卷内题${window.PaperStore.cart.length ? `（${window.PaperStore.cart.length}）` : ''}</span>
                                </label>
                            </div>
                        </div>
                        <div class="relative">
                            <i class="fa-solid fa-magnifying-glass text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 text-xs"></i>
                            <input type="text" id="paperFilterKeyword" value="${escapeHtml(f.keyword)}"
                                oninput="onPaperFilterChange('keyword', this.value)"
                                class="glass-input w-full pl-7 pr-2.5 py-1 text-xs rounded-lg" placeholder="搜索题干 / 来源 / 标签；多词空格分开（如：26 一模）">
                        </div>
                    </div>
                </div>

                <!-- Date Row: filter by entry date (Beijing calendar day); cards show entry time when on -->
                <div class="pt-1.5 border-t border-slate-100 dark:border-slate-800/60 space-y-1">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                        <label for="paperFilterDateEnabled" class="inline-flex min-h-8 cursor-pointer items-center gap-1.5 text-xs font-semibold text-slate-600 dark:text-slate-300">
                            <input id="paperFilterDateEnabled" type="checkbox" ${f.date_filter_enabled ? 'checked' : ''}
                                onchange="onPaperFilterChange('date_filter_enabled', this.checked)"
                                class="h-4 w-4 rounded border-slate-300 accent-violet-600 dark:border-slate-600">
                            <i class="fa-regular fa-calendar-days text-violet-500" aria-hidden="true"></i>
                            <span>按录入日期筛选</span>
                        </label>
                        <span class="text-[10px] text-slate-400">${f.date_filter_enabled ? '题卡显示录入时间（北京时间）' : '开启后按录入日期筛选，并显示每题录入时间'}</span>
                    </div>
                    ${f.date_filter_enabled ? `
                    <div class="grid grid-cols-2 gap-2">
                        <div>
                            <label for="paperFilterDateFrom" class="mb-0.5 block text-[10px] font-semibold text-slate-400">起始日期</label>
                            <input id="paperFilterDateFrom" type="date" value="${escapeHtml(f.created_from || '')}"
                                onchange="onPaperFilterChange('created_from', this.value)"
                                class="glass-input w-full px-2 py-1 text-xs rounded-lg">
                        </div>
                        <div>
                            <label for="paperFilterDateTo" class="mb-0.5 block text-[10px] font-semibold text-slate-400">结束日期</label>
                            <input id="paperFilterDateTo" type="date" value="${escapeHtml(f.created_to || '')}"
                                onchange="onPaperFilterChange('created_to', this.value)"
                                class="glass-input w-full px-2 py-1 text-xs rounded-lg">
                        </div>
                    </div>
                    <div class="flex flex-wrap items-center gap-1.5">
                        <button type="button" onclick="applyPaperCreatedDatePreset('today')"
                            class="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[10px] font-semibold text-slate-600 transition-colors hover:border-violet-200 hover:text-violet-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300">今天</button>
                        <button type="button" onclick="applyPaperCreatedDatePreset('last7')"
                            class="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[10px] font-semibold text-slate-600 transition-colors hover:border-violet-200 hover:text-violet-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300">近 7 天</button>
                        <button type="button" onclick="applyPaperCreatedDatePreset('month')"
                            class="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[10px] font-semibold text-slate-600 transition-colors hover:border-violet-200 hover:text-violet-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300">本月</button>
                        <button type="button" onclick="applyPaperCreatedDatePreset('clear')"
                            class="rounded-lg border border-rose-200 bg-white px-2 py-1 text-[10px] font-semibold text-rose-600 transition-colors hover:bg-rose-50 dark:border-rose-900/60 dark:bg-slate-800 dark:text-rose-300 dark:hover:bg-slate-700">清除日期</button>
                    </div>
                    ` : ''}
                </div>

                <!-- Bottom Row: AI Prompt Selection Bar -->
                <div class="pt-1.5 border-t border-slate-100 dark:border-slate-800/60 flex items-center space-x-2">
                    <div class="relative flex-1">
                        <i class="fa-solid fa-wand-magic-sparkles text-brand-500 absolute left-2.5 top-1/2 -translate-y-1/2 text-[10px]"></i>
                        <input type="text" id="paperAiPromptInput" 
                            class="glass-input w-full pl-7 pr-2.5 py-1 text-[10px] rounded-lg border-brand-200/80"
                            placeholder="智能一键抽卷：例如“帮我抽 5 道难度中等的函数选择题”"
                            onkeypress="if(event.key==='Enter') triggerAiPaperSelect()">
                    </div>
                    <button onclick="triggerAiPaperSelect()" class="glass-btn-primary h-[28px] px-3 rounded-lg text-[10px] font-semibold flex items-center space-x-1 shrink-0">
                        <span>智能抽取</span>
                    </button>
                </div>
            </div>
        `;
        const k12Select = document.getElementById('paperK12NodeSelect');
        const k12Search = document.getElementById('paperK12Search');
        const k12Selection = document.getElementById('paperK12Selection');
        const renderK12Selection = () => {
            if (k12Selection) k12Selection.textContent = f.k12NodeIds?.length ? `已选 ${f.k12NodeIds.length} 个 K12 标签` : '未选择 K12 标签';
        };
        const loadK12Nodes = async () => {
            if (!k12Select) return;
            try {
                const query = new URLSearchParams({ q: String(k12Search?.value || '').trim(), limit: '100' });
                const response = await fetch(`/api/labeling/k12-nodes?${query}`);
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const data = await response.json();
                const selected = new Set(f.k12NodeIds || []);
                k12Select.innerHTML = (data.items || []).map((item) => `<option value="${escapeHtml(item.id)}" ${selected.has(String(item.id)) ? 'selected' : ''}>${escapeHtml(item.node_type)} · ${escapeHtml(item.name)}${item.grade ? ` · ${escapeHtml(item.grade)}` : ''}</option>`).join('') || '<option value="">没有匹配的 K12 标签</option>';
            } catch (_) {
                k12Select.innerHTML = '<option value="">K12 标签加载失败</option>';
            }
        };
        k12Select?.addEventListener('change', () => {
            f.k12NodeIds = Array.from(k12Select.selectedOptions || []).map((option) => option.value).filter(Boolean);
            renderK12Selection();
            window.onPaperFilterChange('k12NodeIds', f.k12NodeIds);
        });
        document.getElementById('paperK12SearchButton')?.addEventListener('click', loadK12Nodes);
        k12Search?.addEventListener('keydown', (event) => { if (event.key === 'Enter') loadK12Nodes(); });
        document.getElementById('paperK12Clear')?.addEventListener('click', () => {
            f.k12NodeIds = [];
            if (k12Select) Array.from(k12Select.options).forEach((option) => { option.selected = false; });
            renderK12Selection();
            window.onPaperFilterChange('k12NodeIds', f.k12NodeIds);
        });
        renderK12Selection();
        const cascadeHost = document.getElementById('paperKnowledgeCascade');
        const rootSelect = document.getElementById('paperFilterCompulsory');
        if (rootSelect && rootSelect.parentElement) {
            const rootLabel = rootSelect.parentElement.querySelector('label');
            if (rootLabel && !rootLabel.querySelector('[data-paper-outline-mindmap-button]')) {
                rootLabel.classList.add('flex', 'items-center', 'justify-between', 'gap-2');
                const mindmapButton = document.createElement('button');
                mindmapButton.type = 'button';
                mindmapButton.setAttribute('data-paper-outline-mindmap-button', 'true');
                mindmapButton.className = 'glass-btn inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[10px] font-semibold text-brand-700 transition-colors hover:bg-brand-50 dark:text-brand-200 dark:hover:bg-brand-500/10';
                mindmapButton.setAttribute('aria-label', '点击查看完整大纲树');
                mindmapButton.innerHTML = '<i class="fa-solid fa-diagram-project" aria-hidden="true"></i><span>点击查看完整大纲树</span>';
                mindmapButton.addEventListener('click', window.openPaperOutlineMindmap);
                rootLabel.appendChild(mindmapButton);
            }
        }
        const selectedNode = nodeMap.get((f.knowledgeIds || [])[0]);
        const selectedPath = selectedNode ? selectedNode.path.slice(1) : [];
        const childOptions = (items, label) => `<option value="">${label}</option>` + items.map(item => `<option value="${escapeHtml(item.id)}">${escapeHtml(paperOutlineOptionLabel(item))}</option>`).join('');
        if (rootSelect && cascadeHost) {
            const renderCascade = () => {
                cascadeHost.innerHTML = '';
                let parentId = rootSelect.value;
                let level = 1;
                while (parentId) {
                    const children = nodes.filter(node => node.parent_id === parentId);
                    if (!children.length) break;
                    const select = document.createElement('select');
                    select.className = 'paper-knowledge-cascade glass-select w-full px-2 py-1 rounded-lg text-[10px]';
                    select.innerHTML = childOptions(children, `-- 第 ${level + 1} 级 --`);
                    const wantedPath = selectedPath[level - 1];
                    const wanted = wantedPath ? nodes.find(node => node.path_text === [selectedNode?.path?.[0], ...selectedPath.slice(0, level)].join(' / ')) : null;
                    if (wanted && children.some(item => item.id === wanted.id)) select.value = wanted.id;
                    const wrap = document.createElement('div');
                    const labelRow = document.createElement('div');
                    labelRow.className = 'mb-0.5 flex items-center justify-between gap-1 text-[9px] text-slate-400';
                    const label = document.createElement('span');
                    label.textContent = `第 ${level + 1} 级`;
                    const count = document.createElement('span');
                    count.className = 'font-semibold text-slate-400 dark:text-slate-500';
                    count.title = '该大纲节点及全部下级的总题数、各难度题数和单选题数';
                    labelRow.append(label, count);
                    wrap.append(labelRow, select); cascadeHost.appendChild(wrap);
                    if (select.value) count.textContent = paperOutlineCountLabel(nodeMap.get(select.value));
                    parentId = select.value;
                    level += 1;
                    if (!parentId) break;
                }
                const node = nodeMap.get(Array.from(cascadeHost.querySelectorAll('select')).map(select => select.value).filter(Boolean).pop() || rootSelect.value);
                const path = document.getElementById('paperKnowledgePath');
                if (path) {
                    path.innerHTML = '';
                    const pathText = document.createElement('span');
                    pathText.textContent = node
                        ? `${node.path_text} · ${paperOutlineCountLabel(node)}`
                        : (rootSelect.value ? nodeMap.get(rootSelect.value)?.path_text : '请选择路径');
                    path.appendChild(pathText);
                }
            };
            rootSelect.onchange = () => { window.onPaperFilterChange('knowledgeNode', rootSelect.value); };
            cascadeHost.onchange = event => {
                const selects = Array.from(cascadeHost.querySelectorAll('select'));
                const index = selects.indexOf(event.target);
                const value = event.target.value;
                const node = nodeMap.get(value);
                window.PaperStore.filters.knowledgeIds = value ? [value] : (rootSelect.value ? [rootSelect.value] : []);
                window.PaperStore.filters.compulsory = node?.system || nodeMap.get(rootSelect.value)?.title || '';
                window.PaperStore.filters.chapter = node?.path?.[1] || '';
                renderPart2FilterSection();
                fetchBankQuestions(1).then(shouldRender => { if (shouldRender) renderPart3QuestionStream(); });
            };
            renderCascade();
        }
        applyPaperFilterLayout();
    }

    let filterDebounceTimer = null;
     window.onPaperFilterChange = function (key, value) {
         if (key === 'knowledgeNode') {
             const node = (window.knowledgeOutline?.nodes || []).find(item => item.id === value);
             window.PaperStore.filters.knowledgeIds = value ? [value] : [];
             window.PaperStore.filters.compulsory = node?.system || '';
             window.PaperStore.filters.chapter = node?.path?.[1] || '';
                window.PaperStore.filters.knowledge = '';
             renderPart2FilterSection();
         } else if (key === 'knowledge' && value && value.options) {
             const selectedValues = Array.from(value.selectedOptions || []).map(option => option.value);
             window.PaperStore.filters.knowledge = '';
             window.PaperStore.filters.knowledgeIds = selectedValues.map(path => {
                 const point = (window.knowledgeOutline?.nodes || []).find(item => item.path_text === path);
                 return point && point.id;
             }).filter(Boolean);
         } else if (key === 'date_filter_enabled') {
             const filtersState = window.PaperStore.filters;
             filtersState.date_filter_enabled = Boolean(value);
             // 开启时若尚无日期范围，默认筛选今天，避免“已开启但没有任何限制”的困惑。
             if (filtersState.date_filter_enabled && !filtersState.created_from && !filtersState.created_to) {
                 const today = paperBeijingToday();
                 filtersState.created_from = today;
                 filtersState.created_to = today;
             }
             renderPart2FilterSection();
         } else if (key === 'created_from' || key === 'created_to') {
             const filtersState = window.PaperStore.filters;
             filtersState[key] = String(value || '').trim();
             // 起止日期互相收敛，避免把“起始晚于结束”的空结果当成筛选错误。
             let corrected = false;
             if (filtersState.created_from && filtersState.created_to && filtersState.created_from > filtersState.created_to) {
                 if (key === 'created_from') filtersState.created_to = filtersState.created_from;
                 else filtersState.created_from = filtersState.created_to;
                 corrected = true;
             }
             if (corrected) renderPart2FilterSection();
         } else if (key === 'only_cart') {
            const filtersState = window.PaperStore.filters;
            filtersState.only_cart = Boolean(value);
            // 该筛选只作用于「全库试题」列表：从「已选试题」切回全库才看得到结果。
            if (filtersState.only_cart) filtersState.tab = 'all';
            renderPart2FilterSection();
        } else if (key === 'difficulty') {
             const filtersState = window.PaperStore.filters;
             filtersState.difficulty = String(value || '');
             // 难度清空后「含更易」失去意义，自动收起，避免出现无法解释的筛选状态。
             if (!filtersState.difficulty) filtersState.difficulty_scope = 'exact';
             renderPart2FilterSection();
         } else if (key === 'difficulty_scope') {
             const filtersState = window.PaperStore.filters;
             filtersState.difficulty_scope = Boolean(value) && filtersState.difficulty ? 'below' : 'exact';
             renderPart2FilterSection();
         } else if (key === 'grade') {
             const filtersState = window.PaperStore.filters;
             filtersState.grade = String(value || '').trim();
             // 大纲树的题量也要换成「该年级上限下」的统计；统计到货后
             // ensurePaperOutlineStatsLoaded 会自己重画筛选栏。
             renderPart2FilterSection();
         } else {
             window.PaperStore.filters[key] = value;
         }
        const allPagination = window.PaperStore.streamPagination.all;
        allPagination.page = 1;
        allPagination.total = null;
        allPagination.totalPages = 1;
        allPagination.error = '';
        allPagination.retryPage = 1;
        window.PaperStore.bankQuestions = [];
        cancelBankQuestionsFetch();
        clearTimeout(filterDebounceTimer);
        
        // Handle cascade resets
        if (key === 'compulsory') {
            window.PaperStore.filters.chapter = '';
            window.PaperStore.filters.knowledge = '';
            window.PaperStore.filters.knowledgeIds = [];
            renderPart2FilterSection();
        } else if (key === 'chapter') {
            window.PaperStore.filters.knowledge = '';
            window.PaperStore.filters.knowledgeIds = [];
            renderPart2FilterSection();
        }

        if (key === 'keyword') {
            allPagination.loading = true;
            renderPart3QuestionStream();
            filterDebounceTimer = setTimeout(async () => {
                const shouldRender = await fetchBankQuestions(1);
                if (shouldRender) renderPart3QuestionStream();
            }, 300);
        } else {
            fetchBankQuestions(1).then((shouldRender) => {
                if (shouldRender) renderPart3QuestionStream();
            });
        }
    };

    // 日期快捷范围：今天 / 近 7 天 / 本月 / 清除日期。
    window.applyPaperCreatedDatePreset = function (preset) {
        const f = window.PaperStore.filters;
        const today = paperBeijingToday();
        if (preset === 'clear') {
            f.date_filter_enabled = false;
            f.created_from = '';
            f.created_to = '';
        } else {
            f.date_filter_enabled = true;
            if (preset === 'last7') {
                f.created_from = paperShiftDate(today, -6);
                f.created_to = today;
            } else if (preset === 'month') {
                f.created_from = `${today.slice(0, 7)}-01`;
                f.created_to = today;
            } else {
                f.created_from = today;
                f.created_to = today;
            }
        }
        renderPart2FilterSection();
        window.onPaperFilterChange('created_from', f.created_from);
    };

    function syncCanvasHeaderMeta(key, value) {
        const cleanVal = (value || '').trim();
        if (key === 'title') {
            const nodes = document.querySelectorAll('.canvas-meta-title');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaTitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        } else if (key === 'subtitle') {
            const nodes = document.querySelectorAll('.canvas-meta-subtitle');
            nodes.forEach(node => {
                if (node !== document.activeElement) {
                    if (!cleanVal) {
                        node.innerHTML = '';
                    } else if (node.innerText !== value) {
                        node.innerText = value;
                    }
                } else if (!cleanVal && node.innerHTML !== '') {
                    if (node.innerText.trim() === '') node.innerHTML = '';
                }
            });
            const leftInput = document.getElementById('paperMetaSubtitle');
            if (leftInput && leftInput !== document.activeElement && leftInput.value !== value) {
                leftInput.value = value;
            }
        }
    }

    window.updatePaperMeta = function (key, value) {
        window.PaperStore.meta[key] = value;
        if (key === 'paper_type') {
            const newDefault = value === 'exam_19' ? '0.0' : '7.0';
            window.PaperStore.meta.solution_space_default = newDefault;
            window.PaperStore.cart.forEach(item => {
                item.solution_space = newDefault;
            });
            saveCartToStorage();
            renderPart2FilterSection();
        }
        saveMetaToStorage();

        if (key === 'title' || key === 'subtitle') {
            syncCanvasHeaderMeta(key, value);
        } else {
            window.renderPaperCanvas();
        }
    };

    window.triggerAiPaperSelect = async function () {
        const input = document.getElementById('paperAiPromptInput');
        const btn = document.querySelector('button[onclick="triggerAiPaperSelect()"]');
        if (!input || !input.value.trim()) {
            if (window.showToast) window.showToast('请先输入智能抽卷要求', 'warning');
            return;
        }
        const promptText = input.value.trim();
        const origBtnHtml = btn ? btn.innerHTML : '';

        try {
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = `<i class="fa-solid fa-brain fa-spin text-xs"></i><span>AI 思考组卷中...</span>`;
            }
            if (window.showToast) window.showToast('正在调用 AI 大模型分析需求并遴选最佳题目...', 'info');
            const f = window.PaperStore.filters;
            const res = await fetch('/api/paper/ai-select', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    prompt: promptText,
                    limit: 5,
                    compulsory: f.compulsory,
                    chapter: f.chapter,
                    knowledge: f.knowledge,
                    knowledge_ids: f.knowledgeIds || [],
                    knowledge_match: f.knowledgeMatch || 'any',
                    question_type: f.question_type,
                    difficulty: f.difficulty,
                    difficulty_scope: f.difficulty_scope === 'below' ? 'below' : 'exact'
                })
            });
            const data = await res.json();
            if (data.status === 'success' && Array.isArray(data.data)) {
                let addedCount = 0;
                data.data.forEach(q => {
                    if (!window.isInCart(q.id)) {
                        window.PaperStore.questionsMap[q.id] = q;
                        insertQuestionIntoCart(q.id, q.question_type === 'detailed_answer' ? 12 : 5);
                        addedCount++;
                    }
                });
                if (window.PaperStore.meta.paper_type === 'handout') {
                    saveMetaToStorage();
                    rerenderHandoutSidebarKeepScroll();
                }
                if (data.ai_analysis) {
                    window.PaperStore.meta.ai_analysis = data.ai_analysis;
                    window.PaperStore.meta.ai_model_used = data.model_used || '大模型';
                    saveMetaToStorage();
                }
                saveCartToStorage();
                renderPart3QuestionStream();
                window.renderPaperCanvas();
                window.refreshOnlyCartBankStream?.();
                if (window.showToast) {
                    const engineLabel = data.fallback ? '算法' : (data.model_used || 'AI 大模型');
                    window.showToast(`AI (${engineLabel}) 成功挑选并加入了 ${addedCount} 道试题`, 'success');
                }
            } else {
                if (window.showToast) window.showToast(data.message || '抽选试题无结果', 'warning');
            }
        } catch (e) {
            if (window.showToast) window.showToast('AI 抽题请求异常', 'error');
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.innerHTML = origBtnHtml;
            }
        }
    };

    window.clearAiAnalysis = function () {
        delete window.PaperStore.meta.ai_analysis;
        delete window.PaperStore.meta.ai_model_used;
        saveMetaToStorage();
        window.renderPaperCanvas();
    };

    function getPaperStreamPageNumbers(currentPage, totalPages) {
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        if (safeTotalPages <= 7) {
            return Array.from({ length: safeTotalPages }, (_, index) => index + 1);
        }

        const pages = [1];
        const windowStart = Math.max(2, safeCurrentPage - 1);
        const windowEnd = Math.min(safeTotalPages - 1, safeCurrentPage + 1);
        if (windowStart > 2) pages.push(null);
        for (let page = windowStart; page <= windowEnd; page += 1) pages.push(page);
        if (windowEnd < safeTotalPages - 1) pages.push(null);
        pages.push(safeTotalPages);
        return pages;
    }

    function renderPaperStreamPagination(tabName, currentPage, total, totalPages) {
        const safeTotal = Math.max(0, parseInt(total, 10) || 0);
        const safeTotalPages = Math.max(1, parseInt(totalPages, 10) || 1);
        const safeCurrentPage = clampPaperStreamPage(currentPage, safeTotalPages);
        const pageNumbers = getPaperStreamPageNumbers(safeCurrentPage, safeTotalPages);
        const baseButtonClass = 'min-w-[32px] h-8 px-2 rounded-lg border text-xs font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-35';

        return `
            <nav class="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200/70 pt-4 dark:border-slate-700/70"
                aria-label="${tabName === 'selected' ? '已选试题' : '全库试题'}分页">
                <span class="text-xs text-slate-500 dark:text-slate-400">共 ${safeTotal} 题 / ${safeTotalPages} 页</span>
                <div class="flex flex-wrap items-center justify-end gap-1.5">
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage - 1})"
                        ${safeCurrentPage <= 1 ? 'disabled' : ''}
                        class="${baseButtonClass} border-slate-200 bg-white text-slate-600 hover:border-brand-200 hover:text-brand-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        上一页
                    </button>
                    ${pageNumbers.map(page => page === null
                        ? '<span class="min-w-[24px] text-center text-xs text-slate-400" aria-hidden="true">…</span>'
                        : `<button type="button" onclick="window.changePaperStreamPage('${tabName}', ${page})"
                            ${page === safeCurrentPage ? 'aria-current="page"' : ''}
                            class="${baseButtonClass} ${page === safeCurrentPage
                                ? 'border-brand-500 bg-brand-600 text-white shadow-sm'
                                : 'border-slate-200 bg-white text-slate-600 hover:border-brand-200 hover:text-brand-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300'}">
                            ${page}
                        </button>`).join('')}
                    <button type="button" onclick="window.changePaperStreamPage('${tabName}', ${safeCurrentPage + 1})"
                        ${safeCurrentPage >= safeTotalPages ? 'disabled' : ''}
                        class="${baseButtonClass} border-slate-200 bg-white text-slate-600 hover:border-brand-200 hover:text-brand-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        下一页
                    </button>
                </div>
            </nav>
        `;
    }

    function scrollPaperQuestionStreamToTop() {
        const stream = document.getElementById('paperQuestionStream');
        if (!stream) return;

        // Keep pagination scrolling inside the question stream. Calling
        // scrollIntoView here can scroll the document root as well, which
        // moves the fixed-height workspace out of view and exposes the body
        // background below it.
        stream.scrollTop = 0;
    }

    window.retryPaperBankQuestions = async function () {
        const pagination = window.PaperStore.streamPagination.all;
        const shouldRender = await fetchBankQuestions(pagination.retryPage || pagination.page || 1);
        if (shouldRender) renderPart3QuestionStream();
    };

    window.retryPaperCartQuestions = async function () {
        const loadingPromise = ensureCartQuestionsLoaded({ revalidateAll: true });
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        await loadingPromise;
        renderPart3QuestionStream();
        window.renderPaperCanvas();
    };

    window.removeMissingPaperCartQuestions = function () {
        const loadState = window.PaperStore.cartQuestionLoad;
        const removableIds = new Set(
            (loadState.confirmedMissingIds || [])
                .map(qid => parseInt(qid, 10))
                .filter(qid => qid && window.PaperStore.cart.some(
                    item => parseInt(item.id, 10) === qid
                ))
        );
        if (removableIds.size === 0) {
            renderPart3QuestionStream();
            window.renderPaperCanvas();
            return;
        }
        if (!confirm(`确定从卷面移除这 ${removableIds.size} 道已失效题目吗？其他已选题目会保留。`)) return;

        const previousLength = window.PaperStore.cart.length;
        window.PaperStore.cart = window.PaperStore.cart.filter(item => {
            return !removableIds.has(parseInt(item.id, 10));
        });
        const removedCount = previousLength - window.PaperStore.cart.length;
        removableIds.forEach(qid => {
            window.PaperStore.expandedAnswerIds.delete(qid);
            delete window.PaperStore.answerErrors[qid];
            delete window.PaperStore.answerCache[qid];
        });
        loadState.loading = false;
        loadState.confirmedMissingIds = (loadState.confirmedMissingIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.failedIds = (loadState.failedIds || [])
            .filter(qid => !removableIds.has(parseInt(qid, 10)));
        loadState.missingIds = getMissingCartQuestionIds();
        loadState.error = buildCartQuestionLoadError(
            loadState.confirmedMissingIds,
            loadState.failedIds
        );
        saveCartToStorage();
        clampStoredPaperStreamPages();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        window.refreshOnlyCartBankStream?.();
        if (removedCount > 0 && window.showToast) {
            window.showToast(`已移除 ${removedCount} 道失效题目，其他已选题目已保留。`, 'success');
        }
    };

    window.changePaperStreamPage = async function (tabName, requestedPage) {
        if (!['all', 'selected'].includes(tabName)) return;

        if (tabName === 'selected') {
            window.PaperStore.streamPagination.selected.page = clampPaperStreamPage(
                requestedPage,
                getSelectedPaperTotalPages()
            );
            await ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
            return;
        }

        const allPagination = window.PaperStore.streamPagination.all;
        const targetPage = clampPaperStreamPage(requestedPage, allPagination.totalPages);
        if (targetPage === allPagination.page) return;
        const shouldRender = await fetchBankQuestions(targetPage);
        if (shouldRender) {
            renderPart3QuestionStream();
            scrollPaperQuestionStreamToTop();
        }
    };

    // Switch Part 3 Tab ('all' or 'selected') while preserving each tab's page.
    window.switchPaperStreamTab = async function (tabName) {
        if (!['all', 'selected'].includes(tabName)) return;
        window.PaperStore.filters.tab = tabName;
        clampStoredPaperStreamPages();
        if (tabName === 'selected') {
            const loadingPromise = ensureCartQuestionsLoaded();
            renderPart3QuestionStream();
            await loadingPromise;
        } else if (window.PaperStore.filters.only_cart) {
            // 卷内题筛选下，卷面可能刚在「已选试题」里改过，回到全库时重新取一次。
            const shouldRender = await fetchBankQuestions(
                window.PaperStore.streamPagination.all.page || 1
            );
            if (shouldRender) renderPart3QuestionStream();
        }
        renderPart3QuestionStream();
        scrollPaperQuestionStreamToTop();
    };

    // 「只看卷内题」开启时，卷面增删题目后题库列表必须跟着变，否则会留下已移出
    // 试卷的题或漏掉刚加入的题。挂在 window 上，便于其它入口用可选调用触发。
    window.refreshOnlyCartBankStream = function () {
        if (!window.PaperStore.filters.only_cart) return;
        if (window.PaperStore.activeWorkspace !== 'paper') return;
        cancelBankQuestionsFetch();
        fetchBankQuestions(1).then(shouldRender => {
            if (shouldRender) renderPart3QuestionStream();
        });
    };

    window.clearPaperOnlyCartFilter = function () {
        window.PaperStore.filters.only_cart = false;
        renderPart2FilterSection();
        window.onPaperFilterChange('only_cart', false);
    };

    const deletingPaperBankQuestionIds = new Set();
    window.deletePaperBankQuestion = async function (questionId) {
        const id = parseInt(questionId, 10);
        if (!Number.isInteger(id) || id <= 0 || deletingPaperBankQuestionIds.has(id)) return;
        const question = window.PaperStore.questionsMap[id]
            || window.PaperStore.bankQuestions.find(item => parseInt(item.id, 10) === id);
        const displayId = question?.seq_num || id;
        if (!window.confirm(`确定从题库永久删除第 ${displayId} 题吗？该题也会从已保存试卷中移除，此操作无法撤销。`)) return;

        deletingPaperBankQuestionIds.add(id);
        renderPart3QuestionStream();
        try {
            const response = await fetch(`/api/questions/${id}`, { method: 'DELETE' });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok || payload.status === 'error') {
                throw new Error(payload.detail || payload.message || `HTTP ${response.status}`);
            }

            const store = window.PaperStore;
            store.cart = store.cart.filter(item => parseInt(item.id, 10) !== id);
            store.bankQuestions = store.bankQuestions.filter(item => parseInt(item.id, 10) !== id);
            delete store.questionsMap[id];
            delete store.answerCache[id];
            delete store.answerErrors[id];
            store.expandedAnswerIds.delete(id);
            store.answerLoadingIds.delete(id);
            saveCartToStorage();
            store.streamPagination.selected.page = clampPaperStreamPage(
                store.streamPagination.selected.page,
                getSelectedPaperTotalPages()
            );

            const shouldRender = await fetchBankQuestions(store.streamPagination.all.page);
            if (shouldRender) renderPart3QuestionStream();
            window.renderPaperCanvas();
            if (window.showToast) window.showToast('题目已从题库和已保存试卷中删除', 'success');
        } catch (error) {
            if (window.showToast) window.showToast(`删除题目失败：${error.message || '请求异常'}`, 'error');
        } finally {
            deletingPaperBankQuestionIds.delete(id);
            renderPart3QuestionStream();
        }
    };

    // 题卡 DOM 会被整体重绘：先记下展开的笔记面板，重绘后按题目 ID 恢复
    let pendingPaperNoteRestore = [];

    function renderPaperNoteButton(q) {
        const isOpen = Boolean(window.QuestionNote && window.QuestionNote.isOpen(q.id));
        const hasDraft = Boolean(window.QuestionNote && window.QuestionNote.hasDraft(q.id));
        const label = isOpen ? '收起笔记' : '写笔记';
        return `
            <button type="button"
                data-paper-note="${q.id}"
                onclick="window.togglePaperQuestionNote(${q.id})"
                aria-expanded="${isOpen ? 'true' : 'false'}"
                aria-controls="paper-q-note-${q.id}"
                title="${isOpen ? '收起本题笔记' : '为本题写文字 / 手写笔记'}"
                class="min-h-[44px] sm:min-h-[32px] px-3 py-1.5 rounded-xl text-xs font-semibold border transition-all flex items-center justify-center space-x-1.5
                    ${isOpen
                        ? 'border-brand-200 bg-brand-50 text-brand-700 hover:bg-brand-100 dark:border-brand-700 dark:bg-brand-900/40 dark:text-brand-200'
                        : 'border-slate-200 bg-white/80 text-slate-600 hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:border-brand-700'}">
                <i class="fa-solid fa-pen-to-square text-[11px]"></i>
                <span>${label}</span>
                <span data-paper-note-dot class="h-1.5 w-1.5 rounded-full bg-brand-500 ${hasDraft ? '' : 'hidden'}" title="有未保存的笔记内容"></span>
            </button>
        `;
    }

    function renderPaperNoteHost(q) {
        return `<div id="paper-q-note-${q.id}" data-paper-note-host="${q.id}" class="paper-note-host"></div>`;
    }

    // 题目信息：复用模块六备课台同一个入口（/?question=<id>），在新标签页用模块一
    // 打开这道题，直接改主/辅知识点（大纲）、难度档位、来源，省得回模块一手动搜题。
    function renderPaperQuestionInfoLink(q) {
        // 教师会话没有模块一编辑权限（首页被强制收敛到组卷），给出入口只会打开空页面
        if (window.__teacherMode) return '';
        const questionId = parseInt(q.id, 10);
        if (!Number.isInteger(questionId) || questionId <= 0) return '';
        return `
            <a href="/?question=${encodeURIComponent(questionId)}"
                target="_blank" rel="noopener"
                title="在新标签页用模块一打开这道题：改主/辅知识点（大纲）、难度档位、来源等"
                class="min-h-[44px] sm:min-h-[32px] px-3 py-1.5 rounded-xl text-xs font-semibold border border-slate-200 bg-white/80 text-slate-600 transition-all flex items-center justify-center space-x-1.5 hover:border-violet-300 hover:bg-violet-50 hover:text-violet-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:border-violet-700 dark:hover:bg-slate-700">
                <i class="fa-solid fa-up-right-from-square text-[11px]"></i>
                <span>题目信息</span>
            </a>
        `;
    }

    // Render Part 3: Full-Width Question Stream
    // 模块二只提供五档难度（旧三档标签只保留在题卡徽标里；这里的筛选不猜旧值）。
    const PAPER_DIFFICULTY_LEVELS = [
        { value: 'level_1', label: '容易' },
        { value: 'level_2', label: '较易' },
        { value: 'level_3', label: '中等' },
        { value: 'level_4', label: '较难' },
        { value: 'level_5', label: '困难' }
    ];

    function paperDifficultyBelowLabel() {
        const f = window.PaperStore.filters;
        if (!f.difficulty || f.difficulty_scope !== 'below') return '';
        const index = PAPER_DIFFICULTY_LEVELS.findIndex(item => item.value === f.difficulty);
        if (index < 0) return '';
        const selected = PAPER_DIFFICULTY_LEVELS[index].label;
        const easier = PAPER_DIFFICULTY_LEVELS.slice(0, index).map(item => item.label);
        return easier.length
            ? `难度不高于${selected}（含${easier.join('、')}）`
            : `难度：${selected}（已是最容易档）`;
    }

    function renderPart3QuestionStream() {
        const container = document.getElementById('paperQuestionStream');
        if (!container) return;

        // 本函数会重建整段 HTML：先取当前展开的笔记面板，再在重绘后用草稿恢复
        const openNoteIds = window.QuestionNote ? window.QuestionNote.snapshotOpen() : [];
        if (openNoteIds.length) {
            const merged = new Set(pendingPaperNoteRestore.concat(openNoteIds.map(id => parseInt(id, 10))));
            pendingPaperNoteRestore = Array.from(merged);
        }
        const commitStreamHtml = (markup) => {
            if (window.QuestionNote) window.QuestionNote.closeAll();
            container.innerHTML = markup;
        };

        const cart = window.PaperStore.cart;
        const bankQuestions = window.PaperStore.bankQuestions;
        const currentTab = window.PaperStore.filters.tab || 'all';
        const pagination = window.PaperStore.streamPagination;
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        clampStoredPaperStreamPages();
        container.setAttribute(
            'aria-busy',
            (currentTab === 'all' ? pagination.all.loading : cartLoadState.loading) ? 'true' : 'false'
        );

        // Prepare one page while retaining the full-cart index for reorder actions.
        let displayEntries = [];
        let currentPage = pagination.all.page;
        let total = pagination.all.total;
        let totalPages = pagination.all.totalPages;
        if (currentTab === 'selected') {
            total = cart.length;
            totalPages = getSelectedPaperTotalPages();
            currentPage = clampPaperStreamPage(pagination.selected.page, totalPages);
            pagination.selected.page = currentPage;
            const startIndex = (currentPage - 1) * PAPER_STREAM_PAGE_SIZE;
            displayEntries = cart
                .slice(startIndex, startIndex + PAPER_STREAM_PAGE_SIZE)
                .map((item, pageIndex) => ({
                    question: window.PaperStore.questionsMap[item.id],
                    cartIndex: startIndex + pageIndex
                }))
                .filter(entry => Boolean(entry.question));
        } else {
            currentPage = clampPaperStreamPage(pagination.all.page, pagination.all.totalPages);
            pagination.all.page = currentPage;
            displayEntries = bankQuestions.map(question => ({ question, cartIndex: -1 }));
        }
        const displayList = displayEntries.map(entry => entry.question);
        const hasVisibleExpandedAnswers = displayList.some(
            q => q && window.PaperStore.expandedAnswerIds.has(q.id)
        );

        let html = `
            <!-- Part 3 Stream Header Bar -->
            <div id="paperQuestionStreamTop" class="flex flex-wrap items-center justify-between gap-2 pb-3 mb-4 border-b border-slate-200/60 dark:border-slate-700/60">
                <div class="flex items-center space-x-1.5 bg-slate-200/60 p-1 rounded-xl dark:bg-slate-800">
                    <button onclick="switchPaperStreamTab('all')" 
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'all' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        全库试题 (${Number.isInteger(pagination.all.total) ? pagination.all.total : '—'})
                    </button>
                    <button onclick="switchPaperStreamTab('selected')" 
                        class="px-3 py-1 rounded-lg text-xs font-bold transition-all ${currentTab === 'selected' ? 'bg-white text-brand-600 shadow-sm dark:bg-slate-700 dark:text-brand-200' : 'text-slate-500 hover:text-slate-800 dark:text-slate-400'}">
                        已选试题 (${cart.length})
                    </button>
                </div>

                <div class="flex flex-wrap items-center justify-end gap-3">
                    ${window.PaperStore.filters.only_cart ? `
                        <span class="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-900/40 dark:text-emerald-200" title="当前只展示已加入右侧试卷的题目（按卷面顺序），可继续叠加难度、知识点、关键词筛选">
                            <i class="fa-solid fa-file-circle-check" aria-hidden="true"></i>
                            <span>只看卷内题 · 卷面 ${cart.length} 道</span>
                            <button type="button" onclick="window.clearPaperOnlyCartFilter()"
                                class="ml-0.5 inline-flex h-5 w-5 items-center justify-center rounded border border-emerald-300/80 bg-white/80 text-emerald-700 transition-colors hover:bg-emerald-100 dark:border-emerald-700 dark:bg-slate-800 dark:text-emerald-200"
                                title="取消「只看卷内题」，回到全库试题" aria-label="取消只看卷内题">
                                <i class="fa-solid fa-xmark text-[10px]" aria-hidden="true"></i>
                            </button>
                        </span>
                    ` : ''}
                    ${window.PaperStore.filters.grade ? `
                        <span class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-2 py-1 text-[11px] font-semibold text-sky-700 dark:border-sky-500/30 dark:bg-sky-900/40 dark:text-sky-200" title="只显示主/辅 K12 概念不高于该年级的题；无 K12 标签的题无法判断年级，仍会显示">
                            <i class="fa-solid fa-graduation-cap" aria-hidden="true"></i>
                            <span>年级上限 ${escapeHtml(window.PaperStore.filters.grade)}</span>
                        </span>
                    ` : ''}
                    ${window.PaperStore.filters.date_filter_enabled ? `
                        <span class="inline-flex items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2 py-1 text-[11px] font-semibold text-violet-700 dark:border-violet-500/30 dark:bg-violet-900/40 dark:text-violet-200" title="当前按录入日期（北京时间）筛选，题卡显示录入时间">
                            <i class="fa-regular fa-calendar-days" aria-hidden="true"></i>
                            <span>${escapeHtml(paperCreatedRangeLabel())}</span>
                        </span>
                    ` : ''}
                    ${paperDifficultyBelowLabel() ? `
                        <span class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-2 py-1 text-[11px] font-semibold text-sky-700 dark:border-sky-500/30 dark:bg-sky-900/40 dark:text-sky-200" title="当前展示所选难度及更容易的题目；取消「含更易」可只看所选档位">
                            <i class="fa-solid fa-layer-group" aria-hidden="true"></i>
                            <span>${escapeHtml(paperDifficultyBelowLabel())}</span>
                        </span>
                    ` : ''}
                    ${hasVisibleExpandedAnswers ? `
                        <button type="button" onclick="window.collapseAllPaperAnswers()"
                            class="text-xs font-medium text-slate-500 hover:text-brand-600 transition-colors flex items-center space-x-1">
                            <i class="fa-solid fa-eye-slash text-[10px]"></i>
                            <span>收起全部答案</span>
                        </button>
                    ` : ''}
                    ${cart.length > 0 ? `
                        <button type="button" onclick="window.clearCart()" class="text-xs font-medium text-slate-400 hover:text-rose-500 transition-colors flex items-center space-x-1">
                            <i class="fa-solid fa-trash-can text-[10px]"></i>
                            <span>清空卷面 (${cart.length})</span>
                        </button>
                    ` : ''}
                    ${currentTab === 'all' && !window.PaperStore.filters.only_cart && Number(pagination.all.total) > 0 ? `
                        <button type="button" data-paper-add-all-filtered onclick="window.addAllFilteredPaperQuestions()"
                            class="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-700 transition-colors hover:bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300 dark:hover:bg-emerald-900/60"
                            title="将当前筛选条件下所有题目加入${window.PaperStore.meta.paper_type === 'handout' ? '插入指针位置' : '试卷'}">
                            <i class="fa-solid fa-list-check" aria-hidden="true"></i><span>全部加入筛选结果（${pagination.all.total}）</span>
                        </button>
                    ` : ''}
                </div>
            </div>
        `;

        if (currentTab === 'all' && pagination.all.loading) {
            html += `
                <div class="flex min-h-[220px] flex-col items-center justify-center rounded-2xl border border-slate-200/80 bg-white/60 text-slate-500 dark:border-slate-700 dark:bg-slate-800/50 dark:text-slate-300" role="status" aria-live="polite">
                    <i class="fa-solid fa-spinner fa-spin mb-3 text-xl text-brand-500"></i>
                    <p class="text-sm font-semibold">正在加载题库第 ${pagination.all.retryPage || 1} 页...</p>
                </div>
            `;
            commitStreamHtml(html);
            return;
        }

        if (currentTab === 'all' && pagination.all.error) {
            html += `
                <div class="flex min-h-[220px] flex-col items-center justify-center rounded-2xl border border-rose-200 bg-rose-50/60 px-5 text-center dark:border-rose-900/60 dark:bg-rose-950/30" role="alert">
                    <i class="fa-solid fa-circle-exclamation mb-3 text-xl text-rose-500"></i>
                    <p class="text-sm font-semibold text-rose-700 dark:text-rose-300">${escapeHtml(pagination.all.error)}</p>
                    <p class="mt-1 text-xs text-slate-500 dark:text-slate-400">${Number.isInteger(pagination.all.total)
                        ? `上次成功加载时共 ${pagination.all.total} 题，本次请求尚未完成。`
                        : '当前筛选结果总数尚未确认。'}</p>
                    <button type="button" onclick="window.retryPaperBankQuestions()" class="mt-4 rounded-lg border border-rose-200 bg-white px-4 py-2 text-xs font-semibold text-rose-600 hover:bg-rose-100 dark:border-rose-800 dark:bg-slate-800 dark:text-rose-300 dark:hover:bg-slate-700">重新加载</button>
                </div>
            `;
            commitStreamHtml(html);
            return;
        }

        if (currentTab === 'selected' && cartLoadState.error) {
            html += `
                <div class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                    <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${escapeHtml(cartLoadState.error)}</span>
                    <span class="flex flex-wrap items-center gap-2">
                        <button type="button" onclick="window.retryPaperCartQuestions()" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
                        ${(cartLoadState.confirmedMissingIds || []).length > 0 ? `
                            <button type="button" onclick="window.removeMissingPaperCartQuestions()" class="rounded-lg border border-rose-300 bg-white px-3 py-1.5 font-semibold text-rose-600 hover:bg-rose-50 dark:border-rose-800 dark:bg-slate-800 dark:text-rose-300 dark:hover:bg-slate-700">只移除确认失效题</button>
                        ` : ''}
                    </span>
                </div>
            `;
        } else if (currentTab === 'selected' && cartLoadState.loading) {
            html += `
                <div class="mb-4 flex items-center gap-2 rounded-xl border border-brand-200 bg-brand-50/60 px-4 py-3 text-xs text-brand-700 dark:border-brand-900/60 dark:bg-brand-900/30 dark:text-brand-200" role="status" aria-live="polite">
                    <i class="fa-solid fa-spinner fa-spin"></i><span>正在加载已选题目...</span>
                </div>
            `;
        }

        if (displayList.length === 0) {
            let emptyTitle = currentTab === 'selected'
                ? (cart.length > 0 ? '已选题目暂未载入' : '尚未选择试题')
                : '未找到符合条件的题目';
            let emptyDescription = currentTab === 'selected'
                ? (cart.length > 0 ? '请重新加载已选题目后再预览或导出试卷。' : '从“全库试题”中加入题目后，会在这里按卷面顺序显示。')
                : '请在上方调节学段、章节、题型、难度或搜索条件。';
            if (currentTab === 'all' && window.PaperStore.filters.only_cart) {
                emptyTitle = cart.length > 0 ? '卷内题目都不符合当前筛选' : '卷面还没有题目';
                emptyDescription = cart.length > 0
                    ? `卷面共 ${cart.length} 道题，当前筛选条件把它们都排除了。清除学段/章节/难度/关键词筛选，或取消「只看卷内题」即可看到全部卷内题。`
                    : '用「载入试卷」载入一份历史试卷（或在右侧加入题目）后，再开启「只看卷内题」，这里会按卷面顺序列出全部卷内题，方便逐题查看答案、写笔记备课。';
            }
            html += `
                <div class="flex flex-col items-center justify-center py-20 bg-white/50 backdrop-blur-md rounded-2xl border border-dashed border-slate-300 dark:bg-slate-800/40 dark:border-slate-700">
                    <div class="w-12 h-12 rounded-2xl bg-brand-50 text-brand-500 flex items-center justify-center text-xl mb-3 dark:bg-slate-800">
                        <i class="fa-solid fa-folder-open"></i>
                    </div>
                    <h4 class="font-semibold text-slate-700 dark:text-slate-200 mb-1">${emptyTitle}</h4>
                    <p class="text-xs text-slate-500 max-w-xs text-center">${emptyDescription}</p>
                </div>
            `;
            html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
            commitStreamHtml(html);
            return;
        }

        html += `<div class="space-y-4">`;

        displayEntries.forEach((entry) => {
            const q = entry.question;
            const cartIndex = entry.cartIndex;
            const deletePending = deletingPaperBankQuestionIds.has(parseInt(q.id, 10));
            const inCart = window.isInCart(q.id);
            const cartItem = cart.find(it => it.id === q.id);
            const currentScore = cartItem ? cartItem.score : (q.question_type === 'detailed_answer' ? 12 : 5);
            const qTypeLabel = getQuestionTypeCn(q.question_type);
            const diffTag = getDifficultyBadge(q.difficulty);
            const sourceLabel = String(q.source || '').trim();
            const sourceVisible = isPaperQuestionSourceVisible(cartItem);
            const usageCount = q.usage_count || 0;
            seedPaperAnswerCache(q);
            const answerExpanded = window.PaperStore.expandedAnswerIds.has(q.id);
            const answerLoading = window.PaperStore.answerLoadingIds.has(q.id);
            const answerError = window.PaperStore.answerErrors[q.id] || '';
            const answerCached = hasCachedPaperAnswer(q.id);
            const answerText = answerCached ? window.PaperStore.answerCache[q.id] : '';
            const answerAvailabilityKnown = typeof q.has_answer === 'boolean' || answerCached;
            const hasAnswer = Boolean((answerText || '').trim()) || q.has_answer === true || !answerAvailabilityKnown;

            let answerBodyHtml = '';
            if (answerExpanded) {
                if (answerLoading) {
                    answerBodyHtml = `
                        <div class="flex items-center justify-center gap-2 py-5 text-xs text-slate-500 dark:text-slate-400" aria-live="polite">
                            <i class="fa-solid fa-spinner fa-spin text-brand-500"></i>
                            <span>正在加载答案与解析...</span>
                        </div>
                    `;
                } else if (answerError) {
                    answerBodyHtml = `
                        <div class="flex flex-wrap items-center justify-between gap-2 py-3 text-xs text-rose-600 dark:text-rose-300" role="alert">
                            <span><i class="fa-solid fa-circle-exclamation mr-1"></i>${escapeHtml(answerError)}</span>
                            <button type="button" onclick="window.retryPaperQuestionAnswer(${q.id})"
                                class="px-3 py-1.5 rounded-lg border border-rose-200 bg-white hover:bg-rose-50 font-semibold transition-colors dark:bg-slate-800 dark:border-rose-900/60 dark:hover:bg-slate-700">
                                重试
                            </button>
                        </div>
                    `;
                } else if ((answerText || '').trim()) {
                    answerBodyHtml = typeof window.parseMarkdownWithMath === 'function'
                        ? window.parseMarkdownWithMath(answerText)
                        : window.MathBankSafe.sanitizeRichHtml(answerText);
                } else {
                    answerBodyHtml = '<p class="py-3 text-xs text-slate-400 italic">本题暂无答案与解析。</p>';
                }
            }

            const cardBorderClass = inCart 
                ? 'border-brand-500 ring-2 ring-brand-500/20 bg-brand-50/10 dark:border-brand-500/60 dark:bg-brand-900/20'
                : 'border-slate-200/80 hover:border-brand-200/80 bg-white/80 dark:bg-slate-800/80 dark:border-slate-700/70';

            html += `
                <div class="p-5 rounded-2xl border ${cardBorderClass} shadow-sm hover:shadow-md transition-all">
                    <!-- Card Top Controls Bar -->
                    <div class="flex flex-col gap-3 pb-3 mb-3 border-b border-slate-100 sm:flex-row sm:items-center sm:justify-between dark:border-slate-700/60">
                        <div class="flex w-full items-center space-x-2 flex-wrap gap-y-1 sm:w-auto">
                            <button type="button" data-paper-favorite="${q.id}" onclick="window.togglePaperQuestionFavorite(${q.id})"
                                aria-label="${q.is_favorite ? '取消收藏' : '收藏题目'}" aria-pressed="${q.is_favorite ? 'true' : 'false'}"
                                title="${q.is_favorite ? '取消收藏' : '收藏题目'}"
                                class="inline-flex h-8 w-8 items-center justify-center rounded-md border ${q.is_favorite ? 'border-amber-300 bg-amber-50 text-amber-500 hover:bg-amber-100' : 'border-slate-200 bg-white text-slate-400 hover:border-amber-300 hover:text-amber-500'} disabled:cursor-wait disabled:opacity-50">
                                <i class="fa-${q.is_favorite ? 'solid' : 'regular'} fa-star" aria-hidden="true"></i>
                            </button>
                            <span class="font-bold text-slate-800 dark:text-slate-100 text-sm">#${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)}</span>
                            ${window.PaperStore.filters.date_filter_enabled ? `<span class="inline-flex items-center gap-1 rounded-lg border border-amber-200/80 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-700 dark:border-amber-500/30 dark:bg-amber-900/30 dark:text-amber-200" title="录入时间（北京时间）"><i class="fa-regular fa-calendar-check" aria-hidden="true"></i>录入 ${escapeHtml(formatPaperCreatedAt(q.created_at))}</span>` : ''}
                            ${sourceLabel ? `<span class="max-w-full break-words rounded-lg border border-sky-200/80 bg-sky-50 px-2 py-0.5 text-xs font-semibold text-sky-700 dark:border-sky-500/30 dark:bg-sky-900/40 dark:text-sky-200" title="来源：${escapeHtml(sourceLabel)}">${escapeHtml(sourceLabel)}</span>` : ''}
                            <span class="px-2 py-0.5 rounded-lg text-xs font-semibold bg-violet-100 text-violet-700 border border-violet-200/80 dark:bg-violet-900/70 dark:text-violet-200 dark:border-violet-500/30">${escapeHtml(qTypeLabel)}</span>
                            ${diffTag}
                            ${q.category_compulsory ? `<span class="px-2 py-0.5 rounded-lg text-xs font-medium bg-slate-100 text-slate-600 border border-slate-200/80 dark:bg-slate-700/70 dark:text-slate-300 dark:border-slate-600/60">${escapeHtml(q.category_compulsory)}</span>` : ''}
                            ${q.category_chapter ? `<span class="px-2 py-0.5 rounded-lg text-xs font-medium bg-slate-100 text-slate-600 border border-slate-200/80 dark:bg-slate-700/70 dark:text-slate-300 dark:border-slate-600/60">${escapeHtml(q.category_chapter)}</span>` : ''}
                            <span class="px-2 py-0.5 rounded-lg text-xs font-medium bg-slate-100 text-slate-600 border border-slate-200/80 dark:bg-slate-700/70 dark:text-slate-300 dark:border-slate-600/60" title="引用次数">引用 ${escapeHtml(usageCount)} 次</span>
                        </div>

                        <div class="flex w-full flex-wrap items-center justify-end gap-2 sm:w-auto">
                            <button type="button"
                                onclick="window.togglePaperQuestionAnswer(${q.id})"
                                aria-expanded="${answerExpanded ? 'true' : 'false'}"
                                ${answerExpanded ? `aria-controls="paper-q-answer-${q.id}"` : ''}
                                ${(!hasAnswer && !answerExpanded) || answerLoading ? 'disabled' : ''}
                                title="${hasAnswer || answerExpanded ? (answerExpanded ? '收起本题答案与解析' : '查看本题答案与解析') : '本题暂无答案'}"
                                class="min-h-[44px] sm:min-h-[32px] px-3 py-1.5 rounded-xl text-xs font-semibold border transition-all flex items-center justify-center space-x-1.5
                                    ${answerExpanded
                                        ? 'border-brand-200 bg-brand-50 text-brand-700 hover:bg-brand-100 dark:border-brand-700 dark:bg-brand-900/40 dark:text-brand-200'
                                        : 'border-slate-200 bg-white/80 text-slate-600 hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300 dark:hover:border-brand-700'}
                                    disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:border-slate-200 disabled:hover:bg-white/80 disabled:hover:text-slate-600">
                                <i class="fa-solid ${answerLoading ? 'fa-spinner fa-spin' : (answerExpanded ? 'fa-eye-slash' : 'fa-eye')} text-[11px]"></i>
                                <span>${answerLoading ? '加载中' : (answerExpanded ? '收起答案' : (hasAnswer ? '查看答案' : '暂无答案'))}</span>
                            </button>

                            ${renderPaperNoteButton(q)}

                            ${renderPaperQuestionInfoLink(q)}

                            ${inCart ? `
                                <!-- Question Source Toggle -->
                                ${sourceLabel ? `
                                    <button type="button"
                                        onclick="window.togglePaperQuestionSource(${q.id})"
                                        aria-pressed="${sourceVisible ? 'true' : 'false'}"
                                        title="${sourceVisible ? '题前显示来源，点击隐藏' : '题前隐藏来源，点击显示'}"
                                        class="min-h-[44px] sm:min-h-[32px] px-2.5 py-1.5 rounded-xl text-xs font-semibold border transition-all flex items-center space-x-1.5
                                            ${sourceVisible
                                                ? 'border-sky-300 bg-sky-50 text-sky-700 hover:bg-sky-100 dark:border-sky-700 dark:bg-sky-900/40 dark:text-sky-200'
                                                : 'border-slate-200 bg-white/80 text-slate-400 hover:border-sky-200 hover:text-sky-600 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-400'}">
                                        <i class="fa-solid fa-tag text-[10px]"></i>
                                        <span>题前来源${sourceVisible ? '' : '（隐藏）'}</span>
                                    </button>
                                ` : ''}

                                <!-- Score Selector -->
                                <div class="paper-score-pill flex items-center space-x-1 px-2.5 py-1 rounded-xl">
                                    <span class="text-xs font-medium">分值:</span>
                                    <input type="number" min="1" max="100" value="${currentScore}" 
                                        onchange="window.updatePaperQuestionScore(${q.id}, this.value)"
                                        class="w-12 text-center text-xs font-bold rounded-lg focus:outline-none">
                                    <span class="text-xs font-medium">分</span>
                                </div>

                                <!-- Move Up / Move Down -->
                                ${currentTab === 'selected' ? `
                                    <button onclick="window.movePaperQuestion(${cartIndex}, 'up')" ${cartIndex === 0 ? 'disabled' : ''}
                                        class="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800 disabled:opacity-30 dark:hover:bg-slate-700" title="上移">
                                        <i class="fa-solid fa-arrow-up text-xs"></i>
                                    </button>
                                    <button onclick="window.movePaperQuestion(${cartIndex}, 'down')" ${cartIndex === cart.length - 1 ? 'disabled' : ''}
                                        class="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800 disabled:opacity-30 dark:hover:bg-slate-700" title="下移">
                                        <i class="fa-solid fa-arrow-down text-xs"></i>
                                    </button>
                                ` : ''}

                                <!-- Remove Button -->
                                <button onclick="window.removeFromCart(${q.id})" 
                                    class="px-3 py-1.5 rounded-xl text-xs font-semibold bg-emerald-500 text-white shadow-sm hover:bg-rose-600 active:scale-95 transition-all flex items-center space-x-1" title="点击移出试卷">
                                    <i class="fa-solid fa-check text-xs"></i>
                                    <span>已入卷</span>
                                </button>
                            ` : `
                                <!-- Add Button -->
                                <button onclick="window.addToCart(${q.id})" 
                                    class="px-3 py-1.5 rounded-xl text-xs font-semibold bg-brand-600 text-white shadow-sm hover:bg-brand-700 active:scale-95 transition-all flex items-center space-x-1">
                                    <i class="fa-solid fa-plus text-xs"></i>
                                    <span>${window.PaperStore.meta.paper_type === 'handout' ? '加入指针位置' : '加入试卷'}</span>
                                </button>
                            `}
                            <button type="button" onclick="window.deletePaperBankQuestion(${q.id})"
                                ${deletePending ? 'disabled aria-busy="true"' : ''}
                                aria-label="从题库永久删除此题"
                                title="从题库删除（同时从已保存试卷移除）"
                                class="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg border border-rose-200 text-rose-600 transition-colors hover:bg-rose-50 disabled:cursor-wait disabled:opacity-60 dark:border-rose-900/60 dark:text-rose-300 dark:hover:bg-rose-950/40">
                                <i class="fa-solid ${deletePending ? 'fa-spinner fa-spin' : 'fa-trash-can'}" aria-hidden="true"></i>
                            </button>
                        </div>
                    </div>

                    <!-- Full Question Render Content -->
                    <div class="question-full-render-box text-sm leading-relaxed text-slate-800 dark:text-slate-100 overflow-x-auto select-text" id="paper-q-render-${q.id}">
                        ${formatQuestionContentHtml(getPaperQuestionCardContent(q), q.id, getQuestionFigAlign(q), false, false, getQuestionFigSize(q))}
                    </div>

                    ${answerExpanded ? `
                        <section id="paper-q-answer-${q.id}"
                            role="region"
                            aria-label="题目 #${escapeHtml(q.seq_num !== undefined ? q.seq_num : q.id)} 的参考答案与解析"
                            class="mt-4 pt-4 border-t border-dashed border-brand-200/80 dark:border-brand-900/70">
                            <div class="mb-2 flex items-center gap-2 text-xs font-bold text-brand-700 dark:text-brand-200">
                                <i class="fa-solid fa-signature"></i>
                                <span>参考答案与解析</span>
                            </div>
                            <div class="paper-answer-render-box rounded-xl border border-brand-100 bg-brand-50/40 px-4 py-3 text-sm leading-relaxed text-slate-800 overflow-x-auto select-text dark:border-brand-900/60 dark:bg-brand-900/20 dark:text-slate-100">
                                <div id="paper-q-answer-content-${q.id}">${answerBodyHtml}</div>
                            </div>
                        </section>
                    ` : ''}

                    ${renderPaperNoteHost(q)}
                </div>
            `;
        });

        html += `</div>`;
        html += renderPaperStreamPagination(currentTab, currentPage, total, totalPages);
        commitStreamHtml(html);

        // Render math formulas for Part 3 question cards
        displayList.forEach(q => {
            const el = document.getElementById(`paper-q-render-${q.id}`);
            if (el && typeof renderWorkbenchMath === 'function') {
                try {
                    renderWorkbenchMath(el, {
                        delimiters: [
                            { left: '$$', right: '$$', display: true },
                            { left: '$', right: '$', display: false },
                            { left: '\\(', right: '\\)', display: false },
                            { left: '\\[', right: '\\]', display: true }
                        ],
                        throwOnError: false
                    });
                    if (typeof window.adaptChoicesGridLayout === 'function') {
                        window.adaptChoicesGridLayout(el);
                    }
                } catch (e) { }
            }

            const answerEl = document.getElementById(`paper-q-answer-content-${q.id}`);
            if (answerEl && !window.PaperStore.answerLoadingIds.has(q.id) && !window.PaperStore.answerErrors[q.id] && typeof renderWorkbenchMath === 'function') {
                try {
                    renderWorkbenchMath(answerEl, {
                        delimiters: [
                            { left: '$$', right: '$$', display: true },
                            { left: '$', right: '$', display: false },
                            { left: '\\(', right: '\\)', display: false },
                            { left: '\\[', right: '\\]', display: true }
                        ],
                        throwOnError: false
                    });
                } catch (e) { }
            }
        });

        // 恢复仍然展开的题下笔记：未保存内容由组件草稿缓存，重绘后按新 DOM 重新挂载
        if (pendingPaperNoteRestore.length) {
            const visibleNoteIds = pendingPaperNoteRestore.filter(
                id => displayList.some(q => parseInt(q.id, 10) === parseInt(id, 10))
            );
            pendingPaperNoteRestore = [];
            visibleNoteIds.forEach(id => {
                if (!window.QuestionNote) return;
                const host = document.querySelector(`[data-paper-note-host="${id}"]`);
                if (!host) return;
                window.QuestionNote.restore(id, { host });
                syncPaperNoteButton(id, true);
            });
        }

        initializeAutoFigureSizing(container);
    }

    function ensureGameDungeonExportButton() {
        const bundleButtons = document.querySelectorAll('button[onclick="exportPaperBundle()"]');
        bundleButtons.forEach((bundleButton) => {
            const actionRow = bundleButton.parentElement;
            if (!actionRow || actionRow.querySelector('[data-game-dungeon-export]')) return;
            const button = document.createElement('button');
            button.type = 'button';
            button.dataset.gameDungeonExport = 'true';
            button.className = bundleButton.className;
            button.classList.remove('bg-slate-100', 'text-slate-700', 'border-slate-200');
            button.classList.add('bg-indigo-50', 'text-indigo-700', 'border-indigo-200');
            button.title = 'Export a JSON question bank for the game dungeon';
            button.innerHTML = '<i class="fa-solid fa-gamepad"></i><span>游戏副本 JSON</span>';
            button.addEventListener('click', () => window.exportPaperGameDungeon());
            actionRow.appendChild(button);
        });
    }

    // Render Part 4: Right A4 Canvas & Action Bar
    window.renderPaperCanvas = function () {
        const container = document.getElementById('paperCanvasSection');
        if (!container) return;

        // 保存更新前的 A4 画布与外层 Section 滚动位置，解决重绘导致的视口跳回第一页问题
        const oldSheet = document.getElementById('a4PaperPreviewSheet');
        const savedSheetScrollTop = oldSheet ? oldSheet.scrollTop : 0;
        const savedContainerScrollTop = container ? container.scrollTop : 0;

        const cart = window.PaperStore.cart;
        const meta = window.PaperStore.meta;
        const missingCartQuestionIds = getMissingCartQuestionIds();
        const cartLoadState = window.PaperStore.cartQuestionLoad;
        const unavailableCartQuestionIds = Array.from(new Set([
            ...missingCartQuestionIds,
            ...(cartLoadState.confirmedMissingIds || []),
            ...(cartLoadState.failedIds || [])
        ].map(qid => parseInt(qid, 10)).filter(qid => qid > 0)));
        const cartIncomplete = Boolean(cartLoadState.loading)
            || unavailableCartQuestionIds.length > 0;

        const validCartStats = cart.filter(item => {
            const q = window.PaperStore.questionsMap[item.id];
            return q && q.content && q.content.trim().length > 0;
        });

        const totalScore = validCartStats.reduce((sum, item) => sum + (parseInt(item.score, 10) || 5), 0);
        const totalCount = validCartStats.length;

        const paperDifficultyLevels = [
            { value: 'level_1', label: '容易', color: 'bg-emerald-500' },
            { value: 'level_2', label: '较易', color: 'bg-teal-500' },
            { value: 'level_3', label: '中等', color: 'bg-sky-500' },
            { value: 'level_4', label: '较难', color: 'bg-amber-500' },
            { value: 'level_5', label: '困难', color: 'bg-rose-500' }
        ];
        const paperDifficultyCounts = Object.fromEntries(
            paperDifficultyLevels.map(level => [level.value, 0])
        );
        let unregradedCount = 0;
        validCartStats.forEach(item => {
            const question = window.PaperStore.questionsMap[item.id];
            if (question && Object.prototype.hasOwnProperty.call(paperDifficultyCounts, question.difficulty)) {
                paperDifficultyCounts[question.difficulty] += 1;
            } else {
                unregradedCount += 1;
            }
        });
        const difficultyDistributionItems = [
            ...paperDifficultyLevels.map(level => ({
                ...level,
                count: paperDifficultyCounts[level.value]
            })),
            {
                label: '待重评',
                color: 'bg-slate-400',
                count: unregradedCount
            }
        ];
        let accumulatedCount = 0;
        let accumulatedPercent = 0;
        const difficultyDistribution = difficultyDistributionItems.map(item => {
            accumulatedCount += item.count;
            const boundary = totalCount > 0 ? Math.round((accumulatedCount / totalCount) * 100) : 0;
            const percent = boundary - accumulatedPercent;
            accumulatedPercent = boundary;
            return { ...item, percent };
        });
        const difficultyDistributionTitle = difficultyDistribution
            .map(item => `${item.label}: ${item.percent}%`)
            .join(' | ');

        let aiAnalysisBanner = '';
        if (meta.ai_analysis) {
            aiAnalysisBanner = `
                <div class="mb-4 p-3.5 rounded-2xl border border-brand-200/80 bg-brand-50/50 backdrop-blur-md shadow-sm dark:bg-brand-900/40 dark:border-brand-900 transition-all">
                    <div class="flex items-center justify-between mb-1.5 pb-1 border-b border-brand-200/50 dark:border-brand-900/60">
                        <div class="flex items-center space-x-1.5 text-xs font-bold text-brand-700 dark:text-brand-200">
                            <i class="fa-solid fa-brain text-brand-500"></i>
                            <span>双向细目表与考点覆盖分析 (${escapeHtml(meta.ai_model_used || '大模型')})</span>
                        </div>
                        <button onclick="window.clearAiAnalysis()" class="text-[10px] text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 px-1.5 py-0.5 rounded-md hover:bg-slate-200/60 font-medium transition-all" title="关闭分析框">
                            <i class="fa-solid fa-xmark mr-1"></i>关闭分析
                        </button>
                    </div>
                    <div class="text-xs text-slate-700 dark:text-slate-300 whitespace-pre-wrap leading-relaxed">
                        ${escapeHtml(meta.ai_analysis)}
                    </div>
                </div>
            `;
        }

        const cartLoadBanner = cartIncomplete ? `
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" role="alert">
                <span><i class="fa-solid fa-triangle-exclamation mr-1.5"></i>${cartLoadState.loading
                    ? '正在向服务端核验完整卷面，预览、保存与导出已暂停。'
                    : `${escapeHtml(cartLoadState.error || `有 ${unavailableCartQuestionIds.length} 道已选题目尚未完成核验。`)} 卷面预览、保存与导出已暂停。`}</span>
                <span class="flex flex-wrap items-center gap-2">
                    <button type="button" onclick="window.retryPaperCartQuestions()" class="rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-semibold hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-800 dark:hover:bg-slate-700">重新加载</button>
                    ${(cartLoadState.confirmedMissingIds || []).length > 0 ? `
                        <button type="button" onclick="window.removeMissingPaperCartQuestions()" class="rounded-lg border border-rose-300 bg-white px-3 py-1.5 font-semibold text-rose-600 hover:bg-rose-50 dark:border-rose-800 dark:bg-slate-800 dark:text-rose-300">只移除确认失效题</button>
                    ` : ''}
                </span>
            </div>
        ` : '';

        container.innerHTML = `
            ${aiAnalysisBanner}
            ${cartLoadBanner}
            <!-- Part 1: Top Control Section (sticky while A4 pages scroll) -->
            <div class="shrink-0 mb-3 paper-canvas-toolbar">
                <div class="bg-white dark:bg-slate-900 border border-slate-200/80 dark:border-slate-800 p-3 rounded-2xl flex flex-col space-y-2.5 shadow-sm">
                    <!-- Row 1: Header Stats & Solution Space Config -->
                    <div class="flex items-center justify-between flex-wrap gap-2 pb-2 border-b border-slate-100 dark:border-slate-800/60">
                        <div class="flex items-center space-x-3">
                            <div class="flex items-center space-x-1.5 px-3 py-1 rounded-xl bg-brand-50 text-brand-700 font-bold text-xs border border-brand-200/60 dark:bg-brand-900/40 dark:text-brand-200 dark:border-brand-900">
                                <span>${cartIncomplete ? '已加载总分' : '总分'}: ${totalScore} 分</span>
                                <span class="text-slate-400 font-normal">|</span>
                                <span>${cartIncomplete ? `已加载 ${totalCount} / 已选 ${cart.length} 题` : `${totalCount} 题`}</span>
                            </div>
                            <!-- Difficulty ratio bar -->
                            <div class="hidden xl:flex items-center space-x-1.5 text-xs">
                                <span class="text-slate-400 font-medium">难度分布:</span>
                                <div class="w-20 h-2 rounded-full bg-slate-200 overflow-hidden flex dark:bg-slate-700" title="${difficultyDistributionTitle}">
                                    ${difficultyDistribution.map(item => `<div class="${item.color} h-full" style="width: ${item.percent}%"></div>`).join('')}
                                </div>
                            </div>
                            <!-- Solution Space Selector -->
                            <div class="flex items-center space-x-1 text-xs">
                                <span class="text-slate-500 font-semibold dark:text-slate-300 flex items-center space-x-1">
                                    <i class="fa-solid fa-arrows-up-down text-brand-500"></i>
                                    <span>留白:</span>
                                </span>
                                <select onchange="window.updateGlobalSolutionSpace(this.value)"
                                    class="px-2 py-1 text-xs rounded-xl border border-brand-200/80 bg-brand-50/60 text-brand-900 font-bold focus:ring-2 focus:ring-brand-500 focus:outline-none dark:bg-brand-900/50 dark:border-brand-900 dark:text-brand-200">
                                    ${meta.paper_type === 'exam_19' ? `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="3.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '0.0') === 3.0) ? 'selected' : ''}>3 cm (紧凑留白)</option>
                                    ` : `
                                        <option value="0.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 0.0) ? 'selected' : ''}>0 cm (不留白)</option>
                                        <option value="7.0" ${(parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : '7.0') === 7.0) ? 'selected' : ''}>7 cm (标准留白)</option>
                                    `}
                                </select>
                            </div>
                        </div>
                    </div>

                    <!-- Row 2: Paper Management Actions (Clear, Save, History) -->
                    <div class="flex items-center justify-between gap-2.5 pb-2 border-b border-slate-100 dark:border-slate-800/60">
                        ${totalCount > 0 ? `
                            <button onclick="clearCart()" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-rose-50/80 text-rose-600 border border-rose-200/70 hover:bg-rose-100/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-rose-950/40 dark:border-rose-800/60 dark:text-rose-300" title="清空当前试卷已选题目">
                                <i class="fa-solid fa-trash-can"></i>
                                <span>清空卷面</span>
                            </button>
                        ` : ''}
                        <button onclick="savePaperToDb()" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-emerald-600 text-white shadow-sm hover:bg-emerald-700 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap" title="保存当前试卷至本地数据库">
                            <i class="fa-solid fa-floppy-disk"></i>
                            <span>保存试卷</span>
                        </button>
                        <button onclick="openSavedPapersModal()" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-amber-500 text-white shadow-sm hover:bg-amber-600 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap" title="查阅与管理历史归档试卷">
                            <i class="fa-solid fa-folder-open"></i>
                            <span>历史试卷库</span>
                        </button>
                    </div>

                    ${meta.paper_type !== 'handout' ? `
                    <!-- Row 2.5: 把当前卷面交给学生（模块二 → 作业与批改 / 模块五每日题包） -->
                    <div class="pb-2 border-b border-slate-100 dark:border-slate-800/60 grid grid-cols-1 sm:grid-cols-2 gap-2">
                        <button type="button" onclick="openHomeworkExportModal()"
                            ${(cartIncomplete || totalCount === 0) ? 'disabled aria-disabled="true"' : ''}
                            class="w-full justify-center rounded-xl py-2 text-xs font-bold bg-violet-600 text-white shadow-sm transition-all flex items-center gap-2 ${(cartIncomplete || totalCount === 0)
                                ? 'cursor-not-allowed opacity-50'
                                : 'hover:bg-violet-700 active:scale-95'}"
                            title="${(cartIncomplete || totalCount === 0)
                                ? '卷面为空或题目尚未完整加载，暂不能生成学生作业'
                                : '按当前卷面的题目顺序生成这名学生的作业答题卡（带答题区 PDF），生成后到「作业与批改」等学生拍照上传'}">
                            <i class="fa-solid fa-user-graduate" aria-hidden="true"></i>
                            <span>导出为学生今日作业</span>
                            <span class="hidden sm:inline text-[10px] font-normal opacity-80">按卷面顺序 · 生成学生答题卡</span>
                        </button>
                        <button type="button" onclick="openGamePackageExportModal()"
                            ${(cartIncomplete || totalCount === 0) ? 'disabled aria-disabled="true"' : ''}
                            class="w-full justify-center rounded-xl py-2 text-xs font-bold bg-emerald-600 text-white shadow-sm transition-all flex items-center gap-2 ${(cartIncomplete || totalCount === 0)
                                ? 'cursor-not-allowed opacity-50'
                                : 'hover:bg-emerald-700 active:scale-95'}"
                            title="${(cartIncomplete || totalCount === 0)
                                ? '卷面为空或题目尚未完整加载，暂不能发布闯关题包'
                                : '按当前卷面的题目顺序替换这名学生今天凌晨自动发布的模块五闯关题包（只改这一名学生）'}">
                            <i class="fa-solid fa-gamepad" aria-hidden="true"></i>
                            <span>发布为今日闯关题包</span>
                            <span class="hidden sm:inline text-[10px] font-normal opacity-80">顶掉该生凌晨题包 · 只改这一人</span>
                        </button>
                    </div>
                    ` : ''}

                    <!-- Row 3: Preview & Export Options -->
                    <div class="paper-export-actions flex flex-wrap items-center justify-between gap-2 sm:gap-2.5">
                        ${meta.paper_type === 'exam_19' ? `
                            <button onclick="exportPaperPdf('paper')" class="flex-1 px-2.5 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="编译并打开试卷 PDF 预览">
                                <i class="fa-solid fa-file-pdf"></i>
                                <span>试卷 PDF 预览</span>
                            </button>
                            <button onclick="exportPaperPdf('sheet')" class="flex-1 px-2.5 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="编译并打开 A3 双面答题卡 PDF 预览">
                                <i class="fa-solid fa-file-lines"></i>
                                <span>答题卡 PDF 预览</span>
                            </button>
                            <button onclick="exportPaperWord()" class="flex-1 px-2.5 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="导出学生版与教师版两个 Word 文件（教师版含答案解析，不含答题卡）">
                                <i class="fa-solid fa-file-word"></i>
                                <span>Word 导出</span>
                            </button>
                            <button onclick="exportPaperBundle()" class="flex-1 px-2.5 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="打包导出 LaTeX 源码、插图及编译好的 PDF 全套文件">
                                <i class="fa-solid fa-box-archive"></i>
                                <span>LaTeX 打包</span>
                            </button>
                        ` : `
                            <button onclick="exportPaperPdf('paper')" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="编译并打开试卷 PDF 预览">
                                <i class="fa-solid fa-file-pdf"></i>
                                <span>PDF 预览</span>
                            </button>
                            <button onclick="exportPaperWord()" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="导出学生版与教师版两个 Word 文件（保留原生公式，教师版含答案解析）">
                                <i class="fa-solid fa-file-word"></i>
                                <span>Word 导出</span>
                            </button>
                            <button onclick="exportPaperBundle()" class="flex-1 py-1.5 justify-center rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200 hover:bg-slate-200/80 active:scale-95 transition-all flex items-center space-x-1.5 whitespace-nowrap dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700 dark:hover:bg-slate-700" title="打包导出 LaTeX 源码、插图及编译好的 PDF 全套文件">
                                <i class="fa-solid fa-box-archive"></i>
                                <span>LaTeX 打包</span>
                            </button>
                        `}
                    </div>
                </div>
            </div>

            <!-- Part 2: Independent Scrollable A4 Desk Canvas Paper Container -->
            <div class="flex-1 overflow-y-auto custom-scrollbar pt-1 pb-10 flex flex-col items-center" id="a4PaperPreviewSheet">
                ${cartIncomplete ? `
                    <div class="m-auto max-w-sm rounded-2xl border border-dashed border-amber-300 bg-white/80 px-6 py-8 text-center text-amber-800 shadow-sm dark:border-amber-800 dark:bg-slate-900/70 dark:text-amber-200">
                        <i class="fa-solid fa-file-circle-exclamation mb-3 text-2xl"></i>
                        <p class="text-sm font-semibold">卷面题目尚未完整加载</p>
                        <p class="mt-1 text-xs opacity-80">重新加载成功后才会显示完整 A4 预览。</p>
                    </div>
                ` : generateA4PaperPagesHtml(cart, meta, totalCount, totalScore)}
            </div>
        `;

        // Render math in A4 sheet
        const sheet = document.getElementById('a4PaperPreviewSheet');
        if (sheet && typeof renderWorkbenchMath === 'function') {
            try {
                renderWorkbenchMath(sheet, {
                    delimiters: [
                        { left: '$$', right: '$$', display: true },
                        { left: '$', right: '$', display: false },
                        { left: '\\(', right: '\\)', display: false },
                        { left: '\\[', right: '\\]', display: true }
                    ],
                    throwOnError: false
                });
                if (typeof window.adaptChoicesGridLayout === 'function') {
                    window.adaptChoicesGridLayout(sheet);
                }
                if (meta.paper_type === 'handout') {
                    sheet.querySelectorAll('.handout-inline-editor .katex').forEach(math => {
                        math.setAttribute('contenteditable', 'false');
                    });
                }
            } catch (e) { }
        }
        initializeAutoFigureSizing(sheet);

        // 恢复更新前的滚动位置，保证调排版/留白/格式时在原视口位置零跳跃渲染
        const restoreScroll = () => {
            ensureGameDungeonExportButton();
            const newSheet = document.getElementById('a4PaperPreviewSheet');
            if (newSheet && savedSheetScrollTop > 0) {
                newSheet.scrollTop = savedSheetScrollTop;
            }
            const curContainer = document.getElementById('paperCanvasSection');
            if (curContainer && savedContainerScrollTop > 0) {
                curContainer.scrollTop = savedContainerScrollTop;
            }
        };

        restoreScroll();
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(restoreScroll);
        }
    };

    function renderA4Header(meta, totalCount, totalScore, totalPages) {
        const isExamType = (meta.paper_type === 'exam' || meta.paper_type === 'exam_19');
        return `
            <!-- Top Secret Mark Bar -->
            ${isExamType ? `
                ${meta.show_secret !== false ? `
                    <div class="group relative flex justify-between items-center mb-3 text-xs font-serif font-bold text-slate-800 pb-1 border border-transparent hover:border-amber-300 hover:bg-amber-50/40 px-2 py-0.5 rounded-lg transition-all duration-200 cursor-default">
                        <span>绝密★启用前</span>
                        <button type="button" onclick="updatePaperMeta('show_secret', false)" 
                                title="点击移除绝密标记"
                                class="opacity-0 group-hover:opacity-100 absolute top-0.5 right-1 bg-amber-500 hover:bg-amber-600 text-white text-[10px] font-sans px-2 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除标记</span>
                        </button>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_secret', true)" 
                         title="点击恢复绝密标记"
                         class="mb-3 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-lg py-0.5 px-2 text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center space-x-1.5 w-fit">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-xs group-hover:scale-110 transition-transform"></i>
                        <span class="font-sans font-medium text-[10px]">已移除绝密标记 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}

            <!-- Exam Header Title & Subject -->
            <div class="title-header-group text-center mb-3">
                <h1 contenteditable="true"
                    oninput="updatePaperMeta('title', this.innerText)"
                    onblur="saveMetaToStorage()"
                    title="点击直接在试卷上修改主标题"
                    placeholder="+ 点击在此直接添加主标题"
                    class="canvas-meta-title text-2xl font-bold tracking-normal text-slate-900 font-serif mb-1.5 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 py-0.5 transition-all cursor-text inline-block min-w-[200px]"
                    spellcheck="false">${(meta.title && meta.title.trim()) ? escapeHtml(meta.title) : ''}</h1>
                ${meta.paper_type === 'handout' ? '' : '<div class="text-xl font-bold text-slate-900 font-serif my-2 select-none">数 学</div>'}
                <div contenteditable="true"
                     oninput="updatePaperMeta('subtitle', this.innerText)"
                     onblur="saveMetaToStorage()"
                     title="点击直接在试卷上修改副标题/备注"
                     placeholder="+ 点击在此直接添加副标题 / 备注"
                     class="canvas-meta-subtitle text-sm font-bold font-serif text-slate-900 my-1.5 outline-none hover:bg-amber-50/60 focus:bg-white focus:ring-2 focus:ring-brand-200/80 rounded-lg px-3 py-0.5 transition-all cursor-text min-w-[140px] inline-block"
                     spellcheck="false">${(meta.subtitle && meta.subtitle.trim()) ? escapeHtml(meta.subtitle) : ''}</div>
            </div>

            ${isExamType ? `
                <div class="text-[12px] text-center font-serif text-slate-800 mb-4">
                    本试卷共 ${totalPages} 页，${totalCount} 题。全卷满分 ${totalScore} 分。考试用时 120 分钟。
                </div>

                <!-- Standard LaTeX Notice Block with Interactive Toggle -->
                ${meta.show_notice !== false ? `
                    <div class="group relative mb-5 text-[11.5px] leading-relaxed font-serif text-slate-800 border border-transparent hover:border-amber-300 hover:bg-amber-50/40 p-2.5 rounded-xl transition-all duration-200 cursor-default">
                        <button type="button" onclick="updatePaperMeta('show_notice', false)" 
                                title="点击移除注意事项"
                                class="opacity-0 group-hover:opacity-100 absolute -top-2.5 right-2 bg-amber-500 hover:bg-amber-600 text-white text-[10px] font-sans px-2.5 py-0.5 rounded-full shadow-md transition-all duration-200 flex items-center space-x-1 cursor-pointer z-20">
                            <i class="fa-solid fa-eye-slash text-[9px]"></i>
                            <span>移除注意事项</span>
                        </button>
                        <div class="font-bold mb-1 text-slate-900 text-[12px]">注意事项：</div>
                        <ol class="list-decimal list-inside space-y-0.5 text-slate-800 pl-4">
                            <li>答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。</li>
                            <li>回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。</li>
                            <li>考试结束后，将本试卷和答题卡一并交回。</li>
                        </ol>
                    </div>
                ` : `
                    <div onclick="updatePaperMeta('show_notice', true)" 
                         title="点击恢复注意事项"
                         class="mb-4 my-2 border border-dashed border-slate-300 hover:border-brand-500 bg-slate-50/50 hover:bg-brand-50/50 rounded-xl p-2 text-center text-xs text-slate-400 hover:text-brand-600 cursor-pointer transition-all duration-200 group select-none flex items-center justify-center space-x-1.5">
                        <i class="fa-solid fa-circle-plus text-slate-400 group-hover:text-brand-500 text-sm group-hover:scale-110 transition-transform"></i>
                        <span class="font-sans font-medium text-[10px]">已移除注意事项 (点击在此恢复)</span>
                    </div>
                `}
            ` : ''}
        `;
    }

    function generateA4PaperPagesHtml(cart, meta, totalCount, totalScore) {
        const handoutBlocks = meta.paper_type === 'handout' ? buildHandoutContentBlocks() : [];
        const hasHandoutContent = handoutBlocks.some(block =>
            block.type !== 'questions' || (Array.isArray(block.question_ids) && block.question_ids.length > 0)
        );
        if (cart.length === 0 && !hasHandoutContent) {
            return `
                <div class="a4-paper-sheet w-full max-w-[794px] min-h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none">
                    ${renderA4Header(meta, totalCount, totalScore, 1)}
                    <div class="text-center py-24 text-slate-400 font-sans text-xs">暂无试题数据，请在左侧点击“加入试卷”添加题目</div>
                    <div class="absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">数学 &nbsp; 第 1 页 (共 1 页)</div>
                </div>
            `;
        }

        const validCart = cart.filter(item => {
            const q = window.PaperStore.questionsMap[item.id];
            return q && q.content && q.content.trim().length > 0;
        });

        const cartItemsWithIndex = validCart.map((item, idx) => ({ ...item, cartIndex: idx }));

        const grouped = Object.create(null);

        cartItemsWithIndex.forEach(item => {
            const q = window.PaperStore.questionsMap[item.id];
            if (!q) return;
            const qType = q.question_type || 'single_choice';
            if (!grouped[qType]) grouped[qType] = [];
            grouped[qType].push(item);
        });

        const presentTypes = cartItemsWithIndex.map(item => window.PaperStore.questionsMap[item.id].question_type || 'single_choice');
        const typeOrder = getPaperTypeOrder(presentTypes, meta.paper_type, meta.section_order).filter(type => grouped[type] && grouped[type].length);
        const blocks = [];
        const secNums = ['一', '二', '三', '四', '五'];
        let secIdx = 0;
        const isExam19 = (meta.paper_type === 'exam_19');
        let globalQIndex = 1;

        typeOrder.forEach((qType, sectionIndex) => {
            const items = grouped[qType];
            if (!items || items.length === 0) return;

            // For exam_19: set fixed starting question number according to Gaokao rules
            if (isExam19) {
                if (qType === 'single_choice') globalQIndex = 1;
                else if (qType === 'multi_choice') globalQIndex = 9;
                else if (qType === 'fill_in_blank') globalQIndex = 12;
                else if (qType === 'detailed_answer') globalQIndex = 15;
            }

            const secNum = secNums[secIdx] || (secIdx + 1);
            secIdx++;

            const writtenType = isWrittenQuestionType(qType);
            const typeLabel = escapeHtml(getQuestionTypeCn(qType));
            const safeType = escapeHtml(qType);
            const count = items.length;
            const secScore = items.reduce((s, it) => s + (parseInt(it.score, 10) || 5), 0);
            const unitScore = items[0] ? (parseInt(items[0].score, 10) || 5) : 5;

            let secHeaderText = '';
            if (meta.paper_type === 'quiz') {
                if (qType === 'single_choice') {
                    secHeaderText = `${secNum}、单选题`;
                } else if (qType === 'multi_choice') {
                    secHeaderText = `${secNum}、多选题`;
                } else if (qType === 'fill_in_blank') {
                    secHeaderText = `${secNum}、填空题`;
                } else {
                    secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}`;
                }
            } else {
                if (qType === 'single_choice') {
                    secHeaderText = `${secNum}、选择题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，只有一项是符合题目要求的。`;
                } else if (qType === 'multi_choice') {
                    secHeaderText = `${secNum}、多选题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。在每小题给出的四个选项中，有多项符合题目要求。全部选对的得 ${unitScore} 分，部分选对的得部分分，有选错的得 0 分。`;
                } else if (qType === 'fill_in_blank') {
                    secHeaderText = `${secNum}、填空题：本题共 ${count} 小题，每小题 ${unitScore} 分，共 ${secScore} 分。`;
                } else {
                    secHeaderText = `${secNum}、${qType === 'detailed_answer' ? '解答题' : typeLabel}：本题共 ${count} 小题，共 ${secScore} 分。解答应写出文字说明、证明过程或演算步骤。`;
                }
            }

            blocks.push({
                type: 'section_title',
                qType: qType,
                html: `
                    <div class="paper-sec-block mb-3 flex items-start gap-3" data-qtype="${safeType}">
                        <h3 class="flex-1 min-w-0 font-bold text-[13.5px] font-serif mt-2 mb-2 text-slate-900 leading-snug">${secHeaderText}</h3>
                        ${isExam19 ? '' : `
                        <div class="paper-section-controls flex shrink-0 gap-1 print:hidden" aria-label="${typeLabel}大题排序">
                            <button type="button" data-section-move="up" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'up')" ${sectionIndex === 0 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="上移${typeLabel}大题" title="上移整个大题">↑ 上移</button>
                            <button type="button" data-section-move="down" onclick="window.movePaperSection(this.closest('[data-qtype]').dataset.qtype, 'down')" ${sectionIndex === typeOrder.length - 1 ? 'disabled' : ''}
                                class="min-h-[44px] min-w-[44px] px-2 rounded-lg text-xs font-sans text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-default" aria-label="下移${typeLabel}大题" title="下移整个大题">↓ 下移</button>
                        </div>`}
                    </div>
                `,
                estHeight: isExam19 ? 40 : Math.max(56, Math.ceil(secHeaderText.length / 38) * 20 + 16)
            });

            items.forEach((item, subIdx) => {
                const q = window.PaperStore.questionsMap[item.id];
                let rawContent = q ? getPaperQuestionCardContent(q) : '';
                const figAlign = getQuestionFigAlign(q);
                const figSize = getQuestionFigSize(q);
                const figureMetrics = getDetachedFigureMetrics(rawContent, figAlign, figSize);
                const renderedFigAlign = figureMetrics.effectiveAlign;

                let solSpaceCm = 0;
                let isSolSpaceEmbedded = false;

                if (writtenType) {
                    const defaultFallback = meta.paper_type === 'exam_19' ? '0.0' : '7.0';
                    const defaultSpace = parseFloat(meta.solution_space_default !== undefined ? meta.solution_space_default : defaultFallback);
                    solSpaceCm = parseFloat(item.solution_space !== undefined ? item.solution_space : defaultSpace);
                    if (isNaN(solSpaceCm)) solSpaceCm = 0.0;

                    if (solSpaceCm > 0 && ['bottom_left', 'center', 'bottom_right'].includes(renderedFigAlign)) {
                        isSolSpaceEmbedded = true;
                    }
                }

                const isChoiceQuestion = qType === 'single_choice' || qType === 'multi_choice';
                const choiceContentParts = isChoiceQuestion
                    ? splitChoiceContentForPaperPreview(rawContent)
                    : { stemRaw: rawContent, choicesRaw: '' };
                let contentRes = q ? formatQuestionContentHtml(choiceContentParts.stemRaw, q.id, figAlign, isSolSpaceEmbedded, true, figSize) : '';
                const separatedChoicesHtml = q && choiceContentParts.choicesRaw
                    ? formatQuestionContentHtml(choiceContentParts.choicesRaw, q.id, figAlign, false, false, figSize)
                    : '';
                let contentHtml = '';
                let embeddedImgHtml = '';

                if (isSolSpaceEmbedded && typeof contentRes === 'object') {
                    contentHtml = contentRes.stemHtml;
                    embeddedImgHtml = contentRes.imgHtml || '';
                } else {
                    contentHtml = typeof contentRes === 'string' ? contentRes : (contentRes.stemHtml || '');
                }

                const sourceText = String((q && q.source) || '').trim();
                const sourceVisible = isPaperQuestionSourceVisible(item);
                const sourceHtml = (sourceVisible && sourceText)
                    ? `<span class="paper-question-source mr-1 font-sans text-[11px] font-normal tracking-wide text-slate-500" title="来源：${escapeHtml(sourceText)}">【${escapeHtml(sourceText)}】</span>`
                    : '';

                let stemLine = '';
                if (isChoiceQuestion) {
                    let stemContent = contentHtml;
                    let choicesGrid = separatedChoicesHtml;
                    if (!choicesGrid && (contentHtml.includes('choices-grid') || contentHtml.includes('katex-choices-grid') || contentHtml.includes('grid-cols-'))) {
                        const match = contentHtml.match(/([\s\S]*?)(<(?:div|p)[^>]*class="[^"]*(?:choices-grid|katex-choices-grid|grid-cols-[124])"[\s\S]*)/i);
                        if (match) {
                            stemContent = match[1];
                            choicesGrid = match[2];
                        }
                    }
                    if (typeof window.cleanChoiceStemParentheses === 'function') {
                        stemContent = window.cleanChoiceStemParentheses(stemContent);
                    } else {
                        stemContent = stemContent.replace(/(?:[\s\xa0\u3000]*[\(（]\s*\$?\s*(?:\\quad|\\qquad|\\hspace\{.*?\}|[\s\xa0\u3000_])*?\s*\$?\s*[\)）]\s*)+$/, '').replace(/\\paren\b/g, '').trim();
                    }
                    stemContent = sourceHtml + stemContent;

                    stemLine = `
                        <div class="paper-choice-stem-row flex justify-between items-baseline mb-1">
                            <div class="flex-1">${stemContent}</div>
                            <div class="shrink-0 ml-4 font-serif text-slate-900 font-normal select-none">（ &nbsp; ）</div>
                        </div>
                        <div class="paper-choice-options-row">${choicesGrid}</div>
                    `;
                } else {
                    stemLine = sourceHtml + contentHtml;
                }

                let solutionBlankHtml = '';
                if (writtenType) {
                    const spacePx = Math.round(solSpaceCm * 35);
                    const isZero = solSpaceCm <= 0;

                    let embeddedImgContainer = '';
                    if (isSolSpaceEmbedded && embeddedImgHtml) {
                        const posClass = renderedFigAlign === 'center'
                            ? 'left-1/2 -translate-x-1/2'
                            : (renderedFigAlign === 'bottom_left' ? 'left-3' : 'right-3');
                        embeddedImgContainer = `
                            <div class="absolute ${posClass} top-2 z-10">
                                ${embeddedImgHtml}
                            </div>
                        `;
                    }

                    const embeddedFigureHeight = figureMetrics.count > 0
                        ? Math.max(180, figureMetrics.blockHeight)
                        : 180;
                    const minHeightStyle = (isSolSpaceEmbedded && embeddedImgHtml)
                        ? `min-height: ${Math.max(spacePx, embeddedFigureHeight)}px; height: ${Math.max(spacePx, embeddedFigureHeight)}px;`
                        : (isZero ? 'min-height: 20px;' : `height: ${spacePx}px;`);

                    solutionBlankHtml = `
                        <div class="solution-space-zone group/blank relative mt-2 mb-1 ${isZero ? 'py-1 border-b border-dashed border-slate-200 hover:border-sky-300' : 'rounded-lg border border-dashed border-sky-300/80 bg-sky-50/20'} transition-all" data-solution-space-zone-qid="${q ? q.id : 0}" style="${minHeightStyle}">
                            ${embeddedImgContainer}
                            <!-- Anchor controls to the zone's top edge. They stay out
                                 of document flow, so preview pagination remains stable. -->
                            <div class="solution-space-controls absolute right-2 top-2 opacity-0 group-hover/blank:opacity-100 focus-within:opacity-100 transition-opacity flex items-center space-x-1 whitespace-nowrap bg-white/95 backdrop-blur-sm px-2 py-0.5 rounded-lg border border-slate-200 shadow-sm text-[10px] font-sans select-none z-20" data-solution-space-controls-qid="${q ? q.id : 0}">
                                <span class="text-slate-400 mr-1 font-medium">留白微调:</span>
                                <button type="button" data-solution-space-delta="-1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 1cm 留白">
                                    - 1cm
                                </button>
                                <button type="button" data-solution-space-delta="-0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, -0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="减少 0.5cm 留白">
                                    - 0.5
                                </button>
                                <span class="inline-flex w-14 justify-center px-1 font-bold text-brand-600" data-solution-space-value="${q ? q.id : 0}">${solSpaceCm.toFixed(1)} cm</span>
                                <button type="button" data-solution-space-delta="0.5" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 0.5)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 0.5cm 留白">
                                    + 0.5
                                </button>
                                <button type="button" data-solution-space-delta="1" onclick="event.stopPropagation(); window.updateQuestionSolutionSpace(${q ? q.id : 0}, 1.0)" class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 hover:bg-brand-100 hover:text-brand-700 font-bold transition-all" title="增加 1cm 留白">
                                    + 1cm
                                </button>
                            </div>
                            <div class="absolute inset-0 flex items-center justify-center pointer-events-none ${isZero ? 'opacity-0 group-hover/blank:opacity-70' : 'opacity-40 group-hover/blank:opacity-80'} transition-opacity">
                                <span class="text-[10px] font-sans text-sky-700 font-medium tracking-wider select-none">
                                    <i class="fa-solid fa-pen-ruler mr-1"></i> ${typeLabel}留白区域 (${solSpaceCm.toFixed(1)} cm)
                                </span>
                            </div>
                        </div>
                    `;
                }

                const itemHtml = `
                    <div class="paper-q-item group relative text-[13px] leading-normal font-serif p-2 rounded-xl border border-transparent hover:border-brand-200 hover:bg-brand-50/30 transition-all duration-200 cursor-grab active:cursor-grabbing mb-2"
                        draggable="true"
                        data-qid="${q ? q.id : ''}"
                        data-qtype="${safeType}"
                        data-sub-index="${subIdx}"
                        ondragstart="onPaperCanvasDragStart(event, ${q ? q.id : 0}, ${subIdx}, this.dataset.qtype)"
                        ondragover="onPaperCanvasDragOver(event)"
                        ondragenter="onPaperCanvasDragEnter(event)"
                        ondragleave="onPaperCanvasDragLeave(event)"
                        ondragend="onPaperCanvasDragEnd(event)"
                        ondrop="onPaperCanvasDrop(event)">

                        <!-- Hover Action Bar: Drag Handle & Quick Move/Remove Buttons -->
                        <div class="paper-canvas-toolbar absolute right-2 top-2 opacity-0 group-hover:opacity-100 transition-opacity flex items-center space-x-1.5 px-2.5 py-1 rounded-lg text-[10px] font-sans select-none z-10">
                            <span class="toolbar-label font-medium mr-0.5"><i class="fa-solid fa-grip-vertical"></i> 按住拖拽排序</span>
                            <button onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'up')" ${subIdx === 0 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" title="上移">
                                <i class="fa-solid fa-chevron-up"></i>
                            </button>
                            <button onclick="event.stopPropagation(); window.movePaperQuestionWithinType(this.closest('[data-qtype]').dataset.qtype, ${subIdx}, 'down')" ${subIdx === items.length - 1 ? 'disabled' : ''} class="toolbar-btn p-0.5 disabled:opacity-30" title="下移">
                                <i class="fa-solid fa-chevron-down"></i>
                            </button>
                            ${sourceText ? `
                                <button onclick="event.stopPropagation(); window.togglePaperQuestionSource(${q ? q.id : 0})" class="toolbar-btn p-0.5 ${sourceVisible ? 'text-sky-600' : 'text-slate-400'}" title="${sourceVisible ? '隐藏题前来源' : '显示题前来源'}" aria-pressed="${sourceVisible ? 'true' : 'false'}">
                                    <i class="fa-solid fa-tag"></i>
                                </button>
                            ` : ''}
                            ${meta.paper_type === 'handout' ? `
                                <button onclick="event.stopPropagation(); window.setQuestionInsertCursor(${q ? q.id : 0})" class="toolbar-btn p-0.5 text-violet-500" title="把插入指针移到本题之后（继续加入的题目会接在这里）" aria-label="把插入指针移到本题之后">
                                    <i class="fa-solid fa-location-crosshairs"></i>
                                </button>
                            ` : ''}
                            ${q && q.id && !window.__teacherMode ? `
                                <a href="/?question=${encodeURIComponent(parseInt(q.id, 10))}" target="_blank" rel="noopener" draggable="false" onclick="event.stopPropagation()" class="toolbar-btn p-0.5 hover:text-violet-600" title="题目信息：在新标签页用模块一打开这道题，改大纲/知识点、难度、来源" aria-label="题目信息">
                                    <i class="fa-solid fa-pen-to-square"></i>
                                </a>
                            ` : ''}
                            <button onclick="event.stopPropagation(); window.removeFromCart(${q ? q.id : 0})" class="toolbar-btn p-0.5 hover:text-rose-500" title="移出试卷">
                                <i class="fa-solid fa-xmark"></i>
                            </button>
                        </div>

                        <div class="flex items-baseline">
                            <span class="font-bold mr-1 text-slate-900 shrink-0">${globalQIndex}.</span>
                            <div class="inline flex-1">
                                ${stemLine}
                                ${solutionBlankHtml}
                            </div>
                        </div>
                    </div>
                `;

                let estH = 75;
                if (writtenType) {
                    const solutionHeight = isSolSpaceEmbedded
                        ? Math.max(Math.round(solSpaceCm * 35), figureMetrics.blockHeight, 180)
                        : Math.round(solSpaceCm * 35);
                    estH = 120 + solutionHeight;
                    if (figureMetrics.count > 0 && !isSolSpaceEmbedded) {
                        estH += figureMetrics.blockHeight;
                    }
                } else if (figureMetrics.count > 0) {
                    estH += figureMetrics.blockHeight;
                }
                if (rawContent.length > 200) estH += 60;

                blocks.push({
                    type: 'question',
                    qid: q ? q.id : 0,
                    qType: qType,
                    html: itemHtml,
                    estHeight: estH
                });

                globalQIndex++;
            });
        });

        if (meta.paper_type === 'handout') {
            const questionRenderMap = new Map(blocks.filter(block => block.type === 'question').map(block => [parseInt(block.qid, 10), block]));
            let handoutQuestionNumber = 1;
            const handoutPreviewBlocks = handoutBlocks.map(block => {
                if (block.type === 'questions') {
                    const items = (block.question_ids || []).map(qid => questionRenderMap.get(parseInt(qid, 10))).filter(Boolean);
                    if (items.length === 0) {
                        return [{
                            type: 'handout-questions-empty',
                            sourceBlockId: block.id,
                            html: `<div class="my-3 rounded-lg border border-dashed border-slate-300 bg-slate-50/70 p-3 text-xs text-slate-500">${renderHandoutPreviewOrderControls(block)}<div class="py-2 text-center">题目模块 · 当前没有题目</div></div>`,
                            estHeight: 100
                        }];
                    }
                    const groupedItems = new Map();
                    items.forEach(item => {
                        if (!groupedItems.has(item.qType)) groupedItems.set(item.qType, []);
                        groupedItems.get(item.qType).push(item);
                    });
                    const typeOrder = getPaperTypeOrder([...groupedItems.keys()], 'quiz', meta.section_order)
                        .filter(qType => groupedItems.has(qType));
                    return typeOrder.flatMap((qType, qTypeIndex) => {
                        const label = escapeHtml(getQuestionTypeCn(qType));
                        const sectionControls = qTypeIndex === 0 ? renderHandoutPreviewOrderControls(block) : '';
                        const section = { type: 'section_title', sourceBlockId: block.id, html: `<div>${sectionControls}<div class="mb-2 mt-4 border-b border-slate-200 pb-1 font-bold text-[13px] text-slate-800">${label}</div></div>`, estHeight: 34 + (qTypeIndex === 0 ? 44 : 0) };
                        const numberedItems = groupedItems.get(qType).map(item => ({
                            ...item,
                            sourceBlockId: block.id,
                            html: item.html.replace(/(<span class="font-bold mr-1 text-slate-900 shrink-0">)\d+(\.<\/span>)/, (match, prefix, suffix) => `${prefix}${handoutQuestionNumber++}${suffix}`)
                        }));
                        return [section, ...numberedItems];
                    });
                }
                if (block.type === 'title') {
                    const headingLevel = Math.max(1, Math.min(4, parseInt(block.heading_level, 10) || 1));
                    const headingAlign = block.align === 'left' ? 'left' : 'center';
                    const headingSize = { 1: 24, 2: 20, 3: 17, 4: 14 }[headingLevel];
                    const headingTag = `h${headingLevel}`;
                    const styleClass = block.style === 'badge'
                        ? 'inline-block rounded-full bg-violet-100 px-6 py-2 text-violet-800 shadow-sm'
                        : block.style === 'banner'
                            ? 'block border-y-2 border-violet-300 bg-violet-50 px-5 py-2 text-violet-900'
                            : 'inline-block border-b-2 border-violet-300 px-8 pb-2 text-slate-800';
                    return { type: 'handout-title', sourceBlockId: block.id, html: `<div class="py-3 text-${headingAlign} ${block.page_break ? 'paper-force-page-break' : ''}" style="margin-top:1rem;margin-bottom:1rem">${renderHandoutPreviewOrderControls(block)}<${headingTag} class="${styleClass} m-0 font-bold" style="font-size:${headingSize}px;line-height:1.35">${escapeHtml(block.title || '')}</${headingTag}></div>`, estHeight: 126, forcePageBreak: Boolean(block.page_break) };
                }
                if (block.type === 'text') {
                    const font = HANDOUT_FONTS.some(([value]) => value === block.font_family) ? block.font_family : 'SimSun';
                    const size = Math.max(8, Math.min(48, parseInt(block.font_size, 10) || 12));
                    const align = ['left', 'center', 'right'].includes(block.align) ? block.align : 'left';
                    const html = escapeHtml(block.content || '').replace(/\r?\n/g, '<br>');
                    return { type: 'handout-text', sourceBlockId: block.id, html: `<div class="my-3">${renderHandoutPreviewOrderControls(block)}<div contenteditable="true" role="textbox" aria-multiline="true" aria-label="讲义文本框" data-placeholder="在此输入讲义文字" data-handout-text-edit="${escapeHtml(block.id)}" onfocus="cancelHandoutPreviewRender()" oninput="updateHandoutPreviewText(this)" onblur="finishHandoutPreviewText(this)" class="handout-inline-editor min-h-[1.5em] whitespace-pre-wrap break-words rounded-sm outline-none focus:ring-2 focus:ring-violet-200/70 hover:bg-violet-50/30 select-text" style="font-family:'${font}',serif;font-size:${size}pt;font-weight:${block.bold ? '700' : '400'};font-style:${block.italic ? 'italic' : 'normal'};color:${/^#[0-9a-fA-F]{6}$/.test(block.color || '') ? block.color : '#222222'};text-align:${align};user-select:text;-webkit-user-select:text;cursor:text">${html}</div></div>`, estHeight: 44 + Math.max(36, (block.content || '').split('\n').length * size * 1.8) };
                }
                if (block.type === 'table') {
                    const rows = Array.isArray(block.rows) ? block.rows : [];
                    const html = `<div class="my-3 overflow-x-auto"><table class="w-full border-collapse text-xs">${rows.map(row => `<tr>${row.map(cell => `<td class="border border-slate-500 px-2 py-1">${escapeHtml(cell || '') || '&nbsp;'}</td>`).join('')}</tr>`).join('')}</table></div>`;
                    return { type: 'handout-table', sourceBlockId: block.id, html: `${renderHandoutPreviewOrderControls(block)}${html}`, estHeight: 44 + Math.max(44, rows.length * 34) };
                }
                if (block.type === 'page_break') return { type: 'page_break', sourceBlockId: block.id, html: `${renderHandoutPreviewOrderControls(block)}<div class="paper-page-break-label print:hidden my-3 border-t border-dashed border-violet-300 pt-1 text-center text-[10px] text-violet-500">分页符</div>`, estHeight: 44, forcePageBreak: true };
                return null;
            }).flat().filter(Boolean);
            blocks.length = 0;
            blocks.push(...withHandoutInsertAffordances(handoutPreviewBlocks));
        }

        // Group blocks into A4 Page cards
        const pages = [];
        let currentPage = [];
        let currentH = 0;
        const PAGE_1_MAX = 620; // Height budget for Page 1
        const PAGE_N_MAX = 920; // Height budget for Page 2+

        blocks.forEach(blk => {
            const maxH = (pages.length === 0) ? PAGE_1_MAX : PAGE_N_MAX;
            if ((blk.forcePageBreak || currentH + blk.estHeight > maxH) && currentPage.length > 0) {
                pages.push(currentPage);
                currentPage = blk.forcePageBreak && blk.type === 'page_break' ? [] : [blk];
                currentH = blk.forcePageBreak && blk.type === 'page_break' ? 0 : blk.estHeight;
            } else {
                currentPage.push(blk);
                currentH += blk.estHeight;
            }
        });
        if (currentPage.length > 0) {
            pages.push(currentPage);
        }

        const totalPages = pages.length;

        // Generate A4 Page Sheet DOM Cards
        let pagesHtml = '';
        pages.forEach((pgBlocks, pgIdx) => {
            const isFirstPage = (pgIdx === 0);
            let pgContent = pgBlocks.map(b => b.html).join('');

            pagesHtml += `
                <div class="a4-paper-sheet w-full max-w-[794px] min-h-[1123px] bg-white text-slate-900 px-10 py-12 shadow-2xl rounded-sm border border-slate-300 font-serif leading-relaxed relative overflow-hidden select-none mb-8">
                    ${isFirstPage ? renderA4Header(meta, totalCount, totalScore, totalPages) : ''}
                    
                    <div class="space-y-1.5 text-[13px]">
                        ${pgContent}
                    </div>

                    <!-- Page Footer -->
                    <div class="absolute bottom-5 left-0 right-0 text-center text-xs font-serif text-slate-700 tracking-wider">
                        数学 &nbsp; 第 ${pgIdx + 1} 页 (共 ${totalPages} 页)
                    </div>
                </div>
            `;
        });

        return pagesHtml;
    }

    window.movePaperSection = function (qType, direction) {
        const store = window.PaperStore;
        if (store.meta.paper_type === 'exam_19' || !['up', 'down'].includes(direction)) return;
        const present = store.cart.map(item => store.questionsMap[item.id])
            .filter(q => q && q.content && q.content.trim())
            .map(q => q.question_type || 'single_choice');
        const order = getPaperTypeOrder(present, store.meta.paper_type, store.meta.section_order);
        const visible = order.filter(type => present.includes(type));
        const index = visible.indexOf(qType);
        const targetIndex = index + (direction === 'up' ? -1 : 1);
        if (index < 0 || targetIndex < 0 || targetIndex >= visible.length) return;
        const from = order.indexOf(qType);
        order.splice(from, 1);
        const to = order.indexOf(visible[targetIndex]);
        order.splice(direction === 'up' ? to : to + 1, 0, qType);
        store.meta.section_order = order;
        saveMetaToStorage();
        window.renderPaperCanvas();
        const focusSection = () => {
            const section = Array.from(document.querySelectorAll('.paper-sec-block'))
                .find(element => element.dataset.qtype === qType);
            if (!section) return;
            section.scrollIntoView({ block: 'nearest' });
            const buttons = Array.from(section.querySelectorAll('[data-section-move]'));
            const button = buttons.find(item => item.dataset.sectionMove === direction && !item.disabled)
                || buttons.find(item => !item.disabled);
            if (button) button.focus({ preventScroll: true });
        };
        // Follow the moved heading after the canvas has restored its scroll position.
        if (typeof requestAnimationFrame === 'function') requestAnimationFrame(focusSection);
        else focusSection();
    };

    // Reorder Items strictly within the same Question Type section
    function reorderItemsWithinType(cart, qType, fromSubIdx, toSubIdx) {
        const itemsOfType = [];
        cart.forEach((item) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                itemsOfType.push(item);
            }
        });

        if (fromSubIdx < 0 || fromSubIdx >= itemsOfType.length || toSubIdx < 0 || toSubIdx >= itemsOfType.length) {
            return cart;
        }

        const moved = itemsOfType.splice(fromSubIdx, 1)[0];
        itemsOfType.splice(toSubIdx, 0, moved);

        const newCart = [...cart];
        let subIdx = 0;
        cart.forEach((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            const t = q ? q.question_type : 'single_choice';
            if (t === qType) {
                newCart[idx] = itemsOfType[subIdx];
                subIdx++;
            }
        });

        return newCart;
    }

    // 拖动排序 / 上下移动之后把刚移动的题目带回可见区。
    // 拖到窗口边缘会触发浏览器自动滚动，松手后视口常常停在 A4 页尾的空白处，
    // 看上去像「下面一片白」；另外吸顶的顶栏和组卷操作栏会盖住卷面上沿，
    // 所以要按实际滚动容器 + 吸顶遮挡高度来定位，而不是简单 scrollIntoView。
    function paperCanvasOverlayTop() {
        let top = 0;
        ['.app-header', '#paperCanvasSection > .paper-canvas-toolbar'].forEach(selector => {
            const node = document.querySelector(selector);
            if (!node) return;
            const style = window.getComputedStyle(node);
            if (style.position !== 'sticky' && style.position !== 'fixed') return;
            top = Math.max(top, node.getBoundingClientRect().bottom);
        });
        return top;
    }

    function paperCanvasScrollContainer(node) {
        let parent = node ? node.parentElement : null;
        while (parent && parent !== document.documentElement && parent !== document.body) {
            const style = window.getComputedStyle(parent);
            if (/(auto|scroll)/.test(style.overflowY) && parent.scrollHeight > parent.clientHeight + 1) {
                return parent;
            }
            parent = parent.parentElement;
        }
        return null;
    }

    window.revealPaperCanvasQuestion = function (qid) {
        const id = parseInt(qid, 10);
        if (!id) return false;
        const card = document.querySelector(`#a4PaperPreviewSheet .paper-q-item[data-qid="${id}"]`);
        if (!card) return false;
        const rect = card.getBoundingClientRect();
        const scroller = paperCanvasScrollContainer(card);
        const scrollerRect = scroller
            ? scroller.getBoundingClientRect()
            : { top: 0, bottom: window.innerHeight };
        const visibleTop = Math.max(scrollerRect.top, paperCanvasOverlayTop());
        const visibleBottom = Math.min(scrollerRect.bottom, window.innerHeight);
        const gap = 12;
        if (visibleTop >= visibleBottom) return false;
        if (rect.top >= visibleTop + gap && rect.bottom <= visibleBottom - gap) return true;
        const delta = rect.top - visibleTop - gap;
        if (scroller) {
            scroller.scrollTop += delta;
        } else {
            window.scrollBy(0, delta);
        }
        return true;
    };

    // Move Question Order within same question type
    window.movePaperQuestionWithinType = function (qType, subIndex, direction) {
        const cart = window.PaperStore.cart;
        const itemsOfType = cart.filter(item => {
            const question = window.PaperStore.questionsMap[item.id];
            return (question ? question.question_type : 'single_choice') === qType;
        });
        const moving = itemsOfType[subIndex];
        const targetSubIdx = direction === 'up' ? subIndex - 1 : subIndex + 1;
        window.PaperStore.cart = reorderItemsWithinType(cart, qType, subIndex, targetSubIdx);
        saveCartToStorage();
        renderPart3QuestionStream();
        window.renderPaperCanvas();
        if (moving) window.revealPaperCanvasQuestion(moving.id);
    };

    // Real-Time Dynamic Drag and Drop for A4 Paper Canvas Items (Restricted to same question type)
    let draggedItemData = null;
    let dragPlaceholder = null;

    window.onPaperCanvasDragStart = function (e, qid, subIndex, qType) {
        const card = e.currentTarget.closest('.paper-q-item');
        if (!card) return;

        draggedItemData = { 
            qid: parseInt(qid, 10), 
            fromSubIndex: parseInt(subIndex, 10),
            qType: qType,
            element: card
        };

        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(qid));

        // Create or reuse dynamic drop placeholder
        if (!dragPlaceholder) {
            dragPlaceholder = document.createElement('div');
            dragPlaceholder.className = 'paper-drag-placeholder border-2 border-dashed border-brand-500 bg-brand-50/70 rounded-xl my-2 flex items-center justify-center text-xs font-semibold text-brand-600 shadow-inner transition-all duration-200 select-none';
            dragPlaceholder.style.height = `${Math.max(48, card.offsetHeight - 8)}px`;
            dragPlaceholder.innerHTML = '<span class="flex items-center space-x-1.5"><i class="fa-solid fa-arrow-down-long text-brand-500 animate-bounce"></i> <span>释放在同题型内插入试题</span></span>';
        }

        // Apply drag style to current card after browser creates drag ghost image
        // 极快的拖拽（dragstart 与 drop 落在同一帧）会让这个延时回调在
        // onPaperCanvasDragEnd 已经把 dragPlaceholder 置空之后才执行；此时
        // insertBefore(null) 会抛 TypeError。先确认拖拽仍在进行再插入。
        setTimeout(() => {
            if (!dragPlaceholder || !draggedItemData || !card || !card.parentNode) return;
            card.classList.add('opacity-30', 'scale-[0.98]', 'bg-slate-100');
            card.parentNode.insertBefore(dragPlaceholder, card);
        }, 0);
    };

    window.onPaperCanvasDragOver = function (e) {
        e.preventDefault();
        if (!draggedItemData || !dragPlaceholder) return;

        const targetCard = e.target.closest('.paper-q-item');
        if (!targetCard || targetCard === draggedItemData.element) return;

        // Strict boundary: check if targetCard belongs to the SAME question type section!
        const targetQType = targetCard.dataset.qtype;
        if (targetQType !== draggedItemData.qType) {
            // Different question type section! Disallow drag placeholder insertion
            e.dataTransfer.dropEffect = 'none';
            return;
        }

        e.dataTransfer.dropEffect = 'move';
        const rect = targetCard.getBoundingClientRect();
        const midY = rect.top + rect.height / 2;

        if (e.clientY < midY) {
            if (targetCard.previousElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard);
            }
        } else {
            if (targetCard.nextElementSibling !== dragPlaceholder) {
                targetCard.parentNode.insertBefore(dragPlaceholder, targetCard.nextElementSibling);
            }
        }
    };

    window.onPaperCanvasDragEnter = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragLeave = function (e) {
        e.preventDefault();
    };

    window.onPaperCanvasDragEnd = function (e) {
        const card = e.currentTarget.closest('.paper-q-item');
        if (card) {
            card.classList.remove('opacity-30', 'scale-[0.98]', 'bg-slate-100');
        }
        const movedQid = draggedItemData ? parseInt(draggedItemData.qid, 10) : 0;

        // Find new index within the SAME question type section
        if (dragPlaceholder && dragPlaceholder.parentNode && draggedItemData) {
            const container = dragPlaceholder.parentNode;
            const allItems = Array.from(container.children);
            
            let newSubIndex = 0;
            for (let i = 0; i < allItems.length; i++) {
                const child = allItems[i];
                if (child === dragPlaceholder) {
                    break;
                }
                if (child.classList && child.classList.contains('paper-q-item') && child !== draggedItemData.element) {
                    newSubIndex++;
                }
            }

            const fromSubIndex = draggedItemData.fromSubIndex;
            const qType = draggedItemData.qType;
            
            if (dragPlaceholder.parentNode) {
                dragPlaceholder.parentNode.removeChild(dragPlaceholder);
            }

            if (fromSubIndex !== newSubIndex && fromSubIndex >= 0 && newSubIndex >= 0) {
                window.PaperStore.cart = reorderItemsWithinType(window.PaperStore.cart, qType, fromSubIndex, newSubIndex);

                saveCartToStorage();
                renderPart3QuestionStream();
                window.renderPaperCanvas();
                if (window.showToast) window.showToast(`试题顺序已更新`, 'info');
            } else {
                renderPart3QuestionStream();
                window.renderPaperCanvas();
            }
        } else if (dragPlaceholder && dragPlaceholder.parentNode) {
            dragPlaceholder.parentNode.removeChild(dragPlaceholder);
        }

        // 不论这次拖拽有没有插入占位条、有没有真的换位，都要把这道题带回可见区。
        // 浏览器对文档的拖拽自动滚屏会把视口一路送到最后一页页尾；只有一道题
        // （或把题拖回原位、拖到题外松手）时占位条根本插不进去，走不到上面
        // 两个分支，旧实现就完全不会回滚——老师看到的就是「下面一片白」。
        if (movedQid) window.revealPaperCanvasQuestion(movedQid);

        draggedItemData = null;
        dragPlaceholder = null;
    };

    window.onPaperCanvasDrop = function (e) {
        e.preventDefault();
        window.onPaperCanvasDragEnd(e);
    };

    // Solution Space Handlers
    function restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta) {
        if (!Number.isFinite(anchorTop)) return;

        const restoreAnchor = () => {
            const nextControl = document.querySelector(`[data-solution-space-controls-qid="${qid}"]`);
            if (!nextControl) return;
            const shift = nextControl.getBoundingClientRect().top - anchorTop;
            if (Math.abs(shift) > 0.5) {
                let scrollParent = nextControl.parentElement;
                while (scrollParent) {
                    const style = window.getComputedStyle(scrollParent);
                    const canScroll = /(auto|scroll)/.test(style.overflowY || '') &&
                        scrollParent.scrollHeight > scrollParent.clientHeight + 1;
                    if (canScroll) {
                        scrollParent.scrollTop += shift;
                        break;
                    }
                    scrollParent = scrollParent.parentElement;
                }
            }
            if (activeDelta !== null && activeDelta !== undefined) {
                const nextButton = Array.from(
                    nextControl.querySelectorAll('[data-solution-space-delta]')
                ).find(button => button.getAttribute('data-solution-space-delta') === String(activeDelta));
                if (nextButton) nextButton.focus({ preventScroll: true });
            }
        };

        // renderPaperCanvas schedules its own scroll restoration. Queue this
        // anchor correction afterwards, then repeat once for late layout.
        if (typeof requestAnimationFrame === 'function') {
            requestAnimationFrame(() => {
                restoreAnchor();
                requestAnimationFrame(restoreAnchor);
            });
        } else {
            restoreAnchor();
        }
    }

    window.updateQuestionSolutionSpace = function (qid, delta) {
        qid = parseInt(qid, 10);
        const item = window.PaperStore.cart.find(it => it.id === qid);
        if (!item) return;
        const currentControl = document.querySelector(
            `[data-solution-space-controls-qid="${qid}"]`
        );
        const anchorTop = currentControl
            ? currentControl.getBoundingClientRect().top
            : Number.NaN;
        const activeDelta = currentControl && currentControl.contains(document.activeElement)
            ? document.activeElement.getAttribute('data-solution-space-delta')
            : null;
        const defaultSpace = parseFloat(window.PaperStore.meta.solution_space_default || '7.0');
        let currentSpace = parseFloat(item.solution_space !== undefined ? item.solution_space : defaultSpace);
        if (isNaN(currentSpace)) currentSpace = 7.0;
        
        let newSpace = Math.max(0.0, Math.min(15.0, Math.round((currentSpace + delta) * 10) / 10));
        item.solution_space = newSpace.toFixed(1);
        saveCartToStorage();
        window.renderPaperCanvas();
        restoreSolutionSpaceControlViewport(qid, anchorTop, activeDelta);
        const q = window.PaperStore.questionsMap[qid];
        const seqNum = (q && q.seq_num !== undefined) ? q.seq_num : qid;
        if (window.showToast) window.showToast(`题目 #${seqNum} 留白高度设为 ${newSpace.toFixed(1)} cm`, 'info');
    };

    window.updateGlobalSolutionSpace = function (val) {
        const spaceVal = parseFloat(val).toFixed(1);
        window.PaperStore.meta.solution_space_default = spaceVal;
        window.PaperStore.cart.forEach(item => {
            item.solution_space = spaceVal;
        });
        saveMetaToStorage();
        saveCartToStorage();
        window.renderPaperCanvas();
        if (window.showToast) {
            window.showToast(`解答题全局留白设为 ${spaceVal} cm（点击 PDF 预览可即时生效）`, 'success');
        }
    };

    // Helper: build cart questions payload with solution_space
    function buildCartQuestionsPayload() {
        const cart = window.PaperStore.cart;
        const missingIds = getMissingCartQuestionIds();
        if (missingIds.length > 0) {
            throw new Error(`Cannot build paper payload with ${missingIds.length} unloaded question(s)`);
        }
        const defaultSpace = (window.PaperStore.meta.solution_space_default || '7.0').toString();
        return cart.map((item, idx) => {
            const q = window.PaperStore.questionsMap[item.id];
            return {
                id: item.id,
                score: item.score,
                parent_id: item.parent_id || '',
                order: idx + 1,
                figure_align: getQuestionFigAlign(q),
                figure_align_custom: Boolean(q.figure_align_custom || q.custom_figure_align),
                figure_size: getQuestionFigSize(q),
                show_source: isPaperQuestionSourceVisible(item),
                solution_space: item.solution_space !== undefined ? item.solution_space.toString() : defaultSpace
            };
        });
    }

    // ------------------------------------------------------------------
    // 模块二 → 作业与批改：把当前卷面交给某名学生（生成带答题区的作业 PDF）
    // 复用既有的 /api/written/homeworks（question_ids 直出），不新造出题逻辑。
    // ------------------------------------------------------------------
    const homeworkExportState = {
        ids: [],
        signature: '',
        submitting: false,
        created: null,
        lastForm: null
    };

    function paperLocalToken() {
        let token = window.__localToken || '';
        if (!token) {
            try { token = localStorage.getItem('local_token') || ''; } catch (e) { token = ''; }
        }
        return token;
    }

    function paperAuthHeaders(extra) {
        const headers = Object.assign({}, extra || {});
        const token = paperLocalToken();
        if (token && !headers['X-Local-Token']) headers['X-Local-Token'] = token;
        return headers;
    }

    function homeworkExportTypeLabel(type) {
        return getQuestionTypeCn(type) || type || '题目';
    }

    function closeHomeworkExportModal() {
        const modal = document.getElementById('homeworkExportModal');
        if (!modal) return;
        // PDF 排版编译要 5–30 秒：中途关窗会让老师看不到结果，作业却已经建好。
        if (homeworkExportState.submitting) {
            if (window.showToast) window.showToast('正在生成学生作业，请稍候…', 'info');
            return;
        }
        window.MathBankModal.close(modal);
        modal.remove();
    }
    // 弹窗按钮用内联 onclick 调用，必须挂到 window 上（IIFE 内的函数不是全局的）。
    window.closeHomeworkExportModal = closeHomeworkExportModal;

    function setHomeworkExportStatus(message, tone) {
        const element = document.getElementById('hwExportStatus');
        if (!element) return;
        element.textContent = message || '';
        const toneClass = tone === 'error'
            ? 'text-rose-600'
            : (tone === 'success' ? 'text-emerald-600' : 'text-slate-500');
        element.className = 'min-w-0 text-xs ' + toneClass;
    }

    function homeworkExportCartSummary(ids) {
        const counts = new Map();
        let noAnswer = 0;
        ids.forEach((qid) => {
            const question = window.PaperStore.questionsMap[qid];
            if (!question) return;
            const type = String(question.question_type || question.type || '');
            counts.set(type, (counts.get(type) || 0) + 1);
            if (question.has_answer === false) noAnswer += 1;
        });
        return {
            total: ids.length,
            noAnswer,
            typeText: Array.from(counts.entries())
                .map(([type, count]) => `${homeworkExportTypeLabel(type)} ${count}`)
                .join(' / ')
        };
    }

    async function loadHomeworkExportStudents() {
        const select = document.getElementById('hwStudentSelect');
        if (!select) return;
        try {
            const response = await fetch('/api/written/students', { headers: paperAuthHeaders() });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(typeof payload.detail === 'string' ? payload.detail : `HTTP ${response.status}`);
            }
            const items = Array.isArray(payload.items) ? payload.items : [];
            if (!items.length) {
                select.innerHTML = '<option value="">还没有学生档案</option>';
                setHomeworkExportStatus('还没有学生档案：请先在模块三新建学生，再回到这里生成作业。', 'error');
                return;
            }
            select.innerHTML = items.map((item) => {
                const name = escapeHtml(item.name || '');
                const grade = escapeHtml(item.grade || '');
                return `<option value="${parseInt(item.id, 10) || 0}" data-name="${name}" data-grade="${grade}">${name}${grade ? '（' + grade + '）' : ''}</option>`;
            }).join('');
        } catch (error) {
            select.innerHTML = '<option value="">学生列表加载失败</option>';
            setHomeworkExportStatus(`学生列表加载失败：${error.message || '请求异常'}`, 'error');
        }
    }

    window.openHomeworkExportModal = function () {
        if (window.PaperStore.meta.paper_type === 'handout') {
            if (window.showToast) window.showToast('讲义模块不支持导出学生作业，请切换到试卷模式。', 'warning');
            return;
        }
        const cart = window.PaperStore.cart;
        if (!cart.length) {
            if (window.showToast) window.showToast('卷面为空：先把题目加入试卷，再导出学生作业。', 'warning');
            return;
        }
        const ids = cart.map((item) => parseInt(item.id, 10)).filter((qid) => qid > 0);
        if (!ids.length) {
            if (window.showToast) window.showToast('卷面里没有可用的题目。', 'warning');
            return;
        }
        homeworkExportState.ids = ids;
        homeworkExportState.signature = getPaperCartSignature();
        homeworkExportState.created = null;
        homeworkExportState.lastForm = null;
        const summary = homeworkExportCartSummary(ids);

        const existing = document.getElementById('homeworkExportModal');
        if (existing) {
            window.MathBankModal.close(existing);
            existing.remove();
        }

        const modal = document.createElement('div');
        modal.id = 'homeworkExportModal';
        modal.className = 'fixed inset-0 z-[95] bg-slate-900/60 backdrop-blur-md flex items-center justify-center p-4 animate-in fade-in duration-200';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'homeworkExportTitle');
        modal.innerHTML = `
            <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-3xl shadow-2xl w-full max-w-2xl max-h-[88vh] flex flex-col overflow-hidden font-sans">
                <div class="px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex items-start justify-between gap-3 bg-slate-50/50 dark:bg-slate-800/50">
                    <div class="flex items-start gap-3">
                        <div class="w-10 h-10 rounded-2xl bg-violet-500/10 text-violet-600 dark:text-violet-300 flex items-center justify-center text-lg shrink-0">
                            <i class="fa-solid fa-user-graduate" aria-hidden="true"></i>
                        </div>
                        <div>
                            <h3 id="homeworkExportTitle" class="font-bold text-slate-800 dark:text-slate-100 text-base">导出为学生今日作业</h3>
                            <p class="mt-0.5 text-xs text-slate-400 leading-relaxed">把当前卷面的题按顺序生成这名学生的答题卡（带答题区 PDF）；生成后会出现在「作业与批改」里，等学生拍照上传。</p>
                        </div>
                    </div>
                    <button type="button" data-modal-close onclick="closeHomeworkExportModal()" aria-label="关闭导出学生作业" class="w-8 h-8 rounded-full hover:bg-slate-200/60 dark:hover:bg-slate-700 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center justify-center transition-colors shrink-0">
                        <i class="fa-solid fa-xmark text-sm"></i>
                    </button>
                </div>
                <div class="p-6 overflow-y-auto flex-1" id="homeworkExportBody">
                    <div class="rounded-2xl border border-violet-200 bg-violet-50/60 px-4 py-3 text-xs text-violet-800 dark:border-violet-900/60 dark:bg-violet-950/30 dark:text-violet-200">
                        <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                            <span class="font-bold">本次卷面 ${summary.total} 题</span>
                            <span class="text-violet-400">·</span>
                            <span>${escapeHtml(summary.typeText || '题目')}</span>
                        </div>
                        <p class="mt-1 text-[11px] opacity-80">按当前已选顺序出题，不会按知识点重新抽题；生成后仍可在「作业与批改」里换题 / 删题。</p>
                    </div>
                    ${summary.noAnswer > 0 ? `
                        <div class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                            <i class="fa-solid fa-triangle-exclamation mr-1.5" aria-hidden="true"></i>有 <b>${summary.noAnswer}</b> 道题没有答案，生成时会被跳过。要保留它们，请先回题库补答案或换一道题。
                        </div>
                    ` : ''}
                    <div class="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">学生姓名</span>
                            <select id="hwStudentSelect" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-violet-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                                <option value="">正在加载学生…</option>
                            </select>
                        </label>
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">作业日期</span>
                            <input type="date" id="hwAssignDate" value="${paperBeijingToday()}" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-violet-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        </label>
                        <label class="block sm:col-span-2">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">作业标题（留空自动生成）</span>
                            <input type="text" id="hwTitleInput" maxlength="120" placeholder="留空自动生成，例如：学生甲 · 11月16日数学作业" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-violet-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        </label>
                        <label class="block sm:col-span-2">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">预估完成时间（分钟，可选）</span>
                            <input type="number" id="hwMinutesInput" min="1" max="600" step="5" placeholder="例如 30；留空则不显示" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-violet-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        </label>
                    </div>
                    <div class="mt-4 rounded-2xl border border-slate-200 p-3 dark:border-slate-700">
                        <label class="flex cursor-pointer items-start gap-2.5">
                            <input type="checkbox" id="hwSplitToggle" class="mt-0.5 h-4 w-4 flex-none accent-violet-600">
                            <span class="min-w-0">
                                <b class="block text-sm font-semibold text-slate-700 dark:text-slate-200">分天完成（学生分几次上传）</b>
                                <span class="mt-0.5 block text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">题多的时候用：比如 51 道题分 5 天，卷子上会按天画分割线；学生每天写完先拍当天那几张照片上传，老师还是在同一个「作业与批改」入口看全部题目。</span>
                            </span>
                        </label>
                        <div id="hwSplitPanel" class="mt-3 hidden rounded-xl border border-violet-200 bg-violet-50/60 p-3 dark:border-violet-900/60 dark:bg-violet-950/30">
                            <div class="flex items-center gap-2">
                                <span class="text-xs font-semibold text-slate-600 dark:text-slate-300">分成几天</span>
                                <input type="number" id="hwSplitDays" min="2" max="30" step="1" value="5" class="w-20 rounded-lg border border-violet-200 bg-white px-2 py-1.5 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-violet-400 dark:border-violet-800 dark:bg-slate-800 dark:text-slate-100">
                                <span class="text-xs text-slate-500 dark:text-slate-400">天</span>
                            </div>
                            <div id="hwSplitPreview" class="mt-2 space-y-1 text-[11px] leading-relaxed text-slate-600 dark:text-slate-300"></div>
                            <p id="hwSplitHint" class="mt-1.5 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400"></p>
                        </div>
                    </div>
                </div>
                <div class="px-6 py-3.5 border-t border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/50 flex items-center justify-between gap-3">
                    <div id="hwExportStatus" class="min-w-0 text-xs text-slate-500" role="status" aria-live="polite"></div>
                    <div class="flex items-center gap-2 shrink-0" id="homeworkExportFooter">
                        <button type="button" onclick="closeHomeworkExportModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">取消</button>
                        <button type="button" id="hwExportSubmitBtn" onclick="submitHomeworkExport()" class="px-4 py-1.5 rounded-xl bg-violet-600 text-white hover:bg-violet-700 font-semibold shadow-sm transition-colors flex items-center gap-1.5">
                            <i class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i><span>生成学生答题卡</span>
                        </button>
                    </div>
                </div>
            </div>
        `;
        document.body.appendChild(modal);
        window.MathBankModal.open(modal, { onEscape: closeHomeworkExportModal, initialFocus: '#hwStudentSelect' });
        const splitToggle = document.getElementById('hwSplitToggle');
        if (splitToggle) {
            splitToggle.addEventListener('change', updateHomeworkSplitPanel);
            const splitInput = document.getElementById('hwSplitDays');
            if (splitInput) splitInput.addEventListener('input', updateHomeworkSplitPanel);
            updateHomeworkSplitPanel();
        }
        loadHomeworkExportStudents();
    };

    // 分天：前端只做预览与校验，真正的切分在 mathbank.written_homework.split_day_plan（同一口径：
    // 前几天平均分、余数全给最后一天，所以 51 题分 5 天 = 10/10/10/10/11）。
    function paperSplitDayPlan(total, days) {
        const plan = [];
        if (total < 2 || days < 2) return plan;
        const size = Math.floor(total / days);
        let start = 1;
        for (let day = 1; day <= days; day += 1) {
            const count = day === days ? total - (start - 1) : size;
            plan.push({ day, from: start, to: start + count - 1, count });
            start += count;
        }
        return plan;
    }

    function updateHomeworkSplitPanel() {
        const toggle = document.getElementById('hwSplitToggle');
        const panel = document.getElementById('hwSplitPanel');
        const input = document.getElementById('hwSplitDays');
        const preview = document.getElementById('hwSplitPreview');
        const hint = document.getElementById('hwSplitHint');
        if (!toggle || !panel || !input) return;
        const total = homeworkExportState.ids.length;
        const cap = Math.max(2, Math.min(total, 30));
        toggle.disabled = total < 2;
        if (total < 2) toggle.checked = false;
        input.max = String(cap);
        let days = Math.max(2, Math.min(parseInt(input.value, 10) || 2, cap));
        if (String(days) !== input.value) input.value = String(days);
        panel.classList.toggle('hidden', !toggle.checked);
        if (!preview) return;
        if (!toggle.checked) {
            preview.innerHTML = '';
            if (hint) hint.textContent = '';
            return;
        }
        const plan = paperSplitDayPlan(total, days);
        preview.innerHTML = plan.map((row) => `
            <div class="flex items-center justify-between gap-2 rounded-lg bg-white/70 px-2 py-1 dark:bg-slate-900/40">
                <span class="font-semibold text-violet-700 dark:text-violet-300">第 ${row.day} 天</span>
                <span>第 ${row.from}${row.to > row.from ? '–' + row.to : ''} 题 · ${row.count} 题</span>
            </div>`).join('');
        if (hint) {
            hint.textContent = `卷子上每天开头会有一条分割线写明「第 N 天」，第 2 天起另起一页；学生每天写完拍当天那几张上传。`;
        }
    }

    window.submitHomeworkExport = async function () {
        if (homeworkExportState.submitting) return;
        const select = document.getElementById('hwStudentSelect');
        const dateInput = document.getElementById('hwAssignDate');
        const titleInput = document.getElementById('hwTitleInput');
        const minutesInput = document.getElementById('hwMinutesInput');
        const submitButton = document.getElementById('hwExportSubmitBtn');
        const option = select && select.selectedOptions ? select.selectedOptions[0] : null;
        const studentId = parseInt(select && select.value, 10) || 0;
        const studentName = option ? String(option.dataset.name || option.textContent || '').trim() : '';
        if (!studentId || !studentName) {
            setHomeworkExportStatus('请先选择学生。', 'error');
            if (select) select.focus();
            return;
        }
        const assignDate = String(dateInput && dateInput.value || '').trim() || paperBeijingToday();
        if (!/^\d{4}-\d{2}-\d{2}$/.test(assignDate)) {
            setHomeworkExportStatus('作业日期格式不对，请重新选择。', 'error');
            return;
        }
        if (!homeworkExportState.ids.length) {
            setHomeworkExportStatus('卷面为空，无法生成作业。', 'error');
            return;
        }
        if (getPaperCartSignature() !== homeworkExportState.signature) {
            setHomeworkExportStatus('卷面题目发生了变化，请关闭窗口后重新点击「导出为学生今日作业」。', 'error');
            return;
        }
        const minutes = Math.max(0, Math.min(600, parseInt(minutesInput && minutesInput.value, 10) || 0));
        const title = String(titleInput && titleInput.value || '').trim();
        const splitToggle = document.getElementById('hwSplitToggle');
        const splitInput = document.getElementById('hwSplitDays');
        let splitDays = 0;
        if (splitToggle && splitToggle.checked) {
            const cap = Math.max(2, Math.min(homeworkExportState.ids.length, 30));
            splitDays = parseInt(splitInput && splitInput.value, 10) || 0;
            if (!(splitDays >= 2 && splitDays <= cap)) {
                setHomeworkExportStatus(`分几天要填 2 到 ${cap} 之间的整数。`, 'error');
                if (splitInput) splitInput.focus();
                return;
            }
        }

        homeworkExportState.submitting = true;
        homeworkExportState.lastForm = { studentId, studentName, assignDate, title, minutes, splitDays };
        setHomeworkExportStatus('正在排版并编译答题卡 PDF，通常需要 5–30 秒…', 'info');
        if (submitButton) {
            submitButton.disabled = true;
            submitButton.classList.add('opacity-60', 'cursor-wait');
            submitButton.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i><span>正在生成…</span>';
        }
        try {
            const response = await fetch('/api/written/homeworks', {
                method: 'POST',
                headers: paperAuthHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({
                    student_id: studentId,
                    student_name: studentName,
                    assign_date: assignDate,
                    title: title,
                    origin: 'paper',
                    question_ids: homeworkExportState.ids,
                    estimated_minutes: minutes,
                    split_days: splitDays
                })
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                const detail = payload && payload.detail;
                throw new Error(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${response.status}`);
            }
            homeworkExportState.created = payload;
            renderHomeworkExportSuccess(payload);
            setHomeworkExportStatus('', 'success');
            if (window.showToast) window.showToast('已生成学生作业，可在「作业与批改」中查看', 'success');
        } catch (error) {
            setHomeworkExportStatus(String(error.message || error || '生成失败'), 'error');
            if (submitButton) {
                submitButton.disabled = false;
                submitButton.classList.remove('opacity-60', 'cursor-wait');
                submitButton.innerHTML = '<i class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i><span>生成学生答题卡</span>';
            }
        } finally {
            homeworkExportState.submitting = false;
        }
    };

    function renderHomeworkExportSuccess(data) {
        const body = document.getElementById('homeworkExportBody');
        const footer = document.getElementById('homeworkExportFooter');
        if (!body || !footer) return;
        const form = homeworkExportState.lastForm || {};
        const count = parseInt(data.question_count, 10) || homeworkExportState.ids.length;
        const layout = Array.isArray(data.layout) ? data.layout : [];
        const pages = layout.length ? (parseInt(layout[0].page_count, 10) || 0) : 0;
        const splitDays = parseInt(data.split_days, 10) || parseInt(form.splitDays, 10) || 0;
        const dayPlan = Array.isArray(data.days) ? data.days : [];
        const warnings = Array.isArray(data.warnings) && data.warnings.length
            ? `<div class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">${data.warnings.map((item) => `<p>${escapeHtml(item)}</p>`).join('')}</div>`
            : '';
        const splitCard = splitDays > 1 && dayPlan.length ? `
            <div class="mt-3 rounded-2xl border border-violet-200 bg-violet-50/60 p-3 dark:border-violet-900/60 dark:bg-violet-950/30">
                <p class="text-xs font-bold text-violet-900 dark:text-violet-100">分 ${splitDays} 天完成</p>
                <div class="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                    ${dayPlan.map((row) => `<div class="rounded-lg bg-white/80 px-2.5 py-1.5 text-[11px] text-slate-600 dark:bg-slate-900/40 dark:text-slate-300"><b class="text-violet-700 dark:text-violet-300">第 ${parseInt(row.day, 10) || ''} 天</b> · 第 ${parseInt(row.from, 10) || ''}${Number(row.to) > Number(row.from) ? '–' + (parseInt(row.to, 10) || '') : ''} 题（${parseInt(row.count, 10) || 0} 题）</div>`).join('')}
                </div>
                <p class="mt-2 text-[11px] leading-relaxed text-violet-800 dark:text-violet-200">打印这一份卷子（每天开头有分割线）。学生第 1 天写完先传第 1 天的照片，第 2 天再传第 2 天；照片可以分几次传，批改时还是在同一个入口看全部题目。</p>
            </div>` : '';
        body.innerHTML = `
            <div class="flex items-start gap-3 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 dark:border-emerald-900/60 dark:bg-emerald-950/30">
                <i class="fa-solid fa-circle-check text-2xl text-emerald-600 dark:text-emerald-300 mt-0.5" aria-hidden="true"></i>
                <div class="min-w-0">
                    <p class="text-sm font-bold text-emerald-900 dark:text-emerald-100">已生成学生作业</p>
                    <p class="mt-1 text-xs text-emerald-800 dark:text-emerald-200">${escapeHtml(form.studentName || '')} · ${count} 题${splitDays > 1 ? ' · 分 ' + splitDays + ' 天' : ''}${pages ? ' · ' + pages + ' 页' : ''} · ${escapeHtml(form.assignDate || '')}</p>
                    <p class="mt-1 text-[11px] text-emerald-700 dark:text-emerald-300 leading-relaxed">已出现在「模块七：作业批改 · 出题与批改」的作业列表里；学生从自己的入口拍照上传后，你就能在那里批改。</p>
                </div>
            </div>
            ${warnings}
            ${splitCard}
            <div class="mt-4 rounded-2xl border border-violet-200 dark:border-violet-900/60 p-3">
                <div class="flex items-center justify-between gap-2">
                    <p class="text-xs font-bold text-slate-700 dark:text-slate-200">学生入口二维码（全班共用）</p>
                    <span class="text-[11px] text-slate-400">扫码 → 填名字</span>
                </div>
                <div class="mt-2 flex flex-col items-center gap-3 sm:flex-row sm:items-start">
                    <span>未配置公共学生入口二维码</span>
                    <div class="min-w-0 flex-1">
                        <p class="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">学生扫码后填自己的名字，首页就是<b class="text-slate-700 dark:text-slate-200">上传作业</b>，顶部还能切到<b class="text-slate-700 dark:text-slate-200">圣谱召唤师</b>和<b class="text-slate-700 dark:text-slate-200">每日闯关</b>。所有学生共用这一张码。</p>
                        <div class="mt-1.5 flex gap-2">
                            <input id="hwEntryUrlInput" readonly class="flex-1 min-w-0 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300" value="">
                            <button type="button" onclick="copyStudentEntryUrl()" class="px-3 py-1.5 rounded-xl bg-slate-100 text-slate-700 hover:bg-slate-200 text-xs font-semibold transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">复制</button>
                        </div>
                        <div class="mt-1.5">
                            
                        </div>
                    </div>
                </div>
            </div>
            <div class="mt-4 rounded-2xl border border-slate-200 dark:border-slate-700 p-3">
                <div class="flex items-center justify-between gap-2">
                    <p class="text-xs font-bold text-slate-700 dark:text-slate-200">这份作业的专属上传链接</p>
                    <span id="hwStudentUrlState" class="text-[11px] text-slate-400">正在获取…</span>
                </div>
                <p class="mt-1 text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">一般用上面那张共用二维码就够了；想让学生直接打开这一份作业的上传页（不用先选作业类型）时，发这条链接。</p>
                <div class="mt-1.5 flex gap-2">
                    <input id="hwStudentUrlInput" readonly class="flex-1 min-w-0 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300" value="">
                    <button type="button" onclick="copyHomeworkStudentUrl()" class="px-3 py-1.5 rounded-xl bg-slate-100 text-slate-700 hover:bg-slate-200 text-xs font-semibold transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">复制</button>
                </div>
            </div>
            <div class="mt-4 flex flex-wrap gap-2">
                <button type="button" onclick="openWrittenHomeworkPdf(${parseInt(data.id, 10) || 0})" class="px-3 py-1.5 rounded-xl bg-emerald-600 text-white hover:bg-emerald-700 text-xs font-semibold transition-colors flex items-center gap-1.5">
                    <i class="fa-solid fa-file-pdf" aria-hidden="true"></i><span>打开答题卡 PDF（可打印）</span>
                </button>
                <button type="button" data-hw-pdf-id="${parseInt(data.id, 10) || 0}" data-hw-pdf-name="${window.MathBankSafe.escapeAttribute(homeworkPdfFilename(form.studentName, form.assignDate))}" onclick="downloadWrittenHomeworkPdf(this)" class="px-3 py-1.5 rounded-xl bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 text-xs font-semibold transition-colors flex items-center gap-1.5 dark:bg-emerald-950/40 dark:text-emerald-200 dark:border-emerald-900/60 dark:hover:bg-emerald-900/40">
                    <i class="fa-solid fa-download" aria-hidden="true"></i><span>直接下载 PDF</span>
                </button>
                <button type="button" onclick="window.open('/written-homework','_blank','noopener')" class="px-3 py-1.5 rounded-xl bg-violet-600 text-white hover:bg-violet-700 text-xs font-semibold transition-colors flex items-center gap-1.5">
                    <i class="fa-solid fa-pen-ruler" aria-hidden="true"></i><span>打开「作业与批改」</span>
                </button>
            </div>
        `;
        footer.innerHTML = `
            <button type="button" onclick="resetHomeworkExportModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">给另一位学生也生成</button>
            <button type="button" onclick="closeHomeworkExportModal()" class="px-4 py-1.5 rounded-xl bg-violet-600 text-white hover:bg-violet-700 font-semibold shadow-sm transition-colors">完成</button>
        `;
        loadHomeworkStudentUrl(parseInt(data.id, 10) || 0);
    }

    async function loadHomeworkStudentUrl(homeworkId) {
        const input = document.getElementById('hwStudentUrlInput');
        const stateLabel = document.getElementById('hwStudentUrlState');
        if (!homeworkId) {
            if (stateLabel) stateLabel.textContent = '未取到作业编号';
            return;
        }
        try {
            const response = await fetch(`/api/written/homeworks/${homeworkId}`, { headers: paperAuthHeaders() });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(typeof payload.detail === 'string' ? payload.detail : `HTTP ${response.status}`);
            }
            const url = String(payload.student_url || '');
            if (input) input.value = url;
            if (stateLabel) stateLabel.textContent = url ? '发给学生即可' : '未取到链接';
        } catch (error) {
            if (stateLabel) stateLabel.textContent = '链接获取失败，可在「作业与批改」里复制';
        }
    }

    window.copyStudentEntryUrl = function () {
        const input = document.getElementById('hwEntryUrlInput');
        const url = input ? input.value : '';
        const done = () => { if (window.showToast) window.showToast('学生入口链接已复制', 'success'); };
        const fallback = () => {
            try {
                input.removeAttribute('readonly');
                input.select();
                document.execCommand('copy');
                input.setAttribute('readonly', 'readonly');
                done();
            } catch (error) {
                if (window.showToast) window.showToast('复制失败，请手动选中复制。', 'error');
            }
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(url).then(done).catch(fallback);
        } else {
            fallback();
        }
    };

    window.copyHomeworkStudentUrl = function () {
        const input = document.getElementById('hwStudentUrlInput');
        if (!input || !input.value) return;
        const text = input.value;
        const done = () => {
            if (window.showToast) window.showToast('学生上传链接已复制', 'success');
        };
        const fallback = () => {
            try {
                input.removeAttribute('readonly');
                input.select();
                document.execCommand('copy');
                input.setAttribute('readonly', 'readonly');
                done();
            } catch (error) {
                if (window.showToast) window.showToast('复制失败，请手动选中链接复制。', 'error');
            }
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done).catch(fallback);
        } else {
            fallback();
        }
    };

    // 下载文件名与服务端生成的作业标题保持一致（「学生名 · 11月29日数学作业」），
    // 只是把文件名里不允许的字符换成下划线。
    function homeworkPdfFilename(studentName, assignDate) {
        const name = String(studentName || '学生').trim() || '学生';
        const raw = String(assignDate || '').trim();
        let monthDay = '';
        if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
            const month = parseInt(raw.slice(5, 7), 10);
            const day = parseInt(raw.slice(8, 10), 10);
            if (month && day) monthDay = `${month}月${day}日`;
        }
        const base = monthDay ? `${name} · ${monthDay}数学作业` : `${name} · 数学作业`;
        return `${base.replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')}.pdf`;
    }

    window.downloadWrittenHomeworkPdf = async function (button) {
        const el = button && button.dataset ? button : null;
        const id = parseInt(el ? el.dataset.hwPdfId : 0, 10) || 0;
        if (!id) return;
        const filename = (el && el.dataset.hwPdfName) || `学生作业_${id}.pdf`;
        if (el) {
            el.disabled = true;
            el.classList.add('opacity-60', 'cursor-wait');
        }
        try {
            const response = await fetch(`/api/written/homeworks/${id}/paper.pdf`, { headers: paperAuthHeaders() });
            if (!response.ok) {
                throw new Error(`答题卡 PDF 下载失败（HTTP ${response.status}）`);
            }
            const blob = await response.blob();
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement('a');
            anchor.href = url;
            anchor.download = filename;
            anchor.rel = 'noopener';
            document.body.appendChild(anchor);
            anchor.click();
            anchor.remove();
            // 立即 revoke 会让部分浏览器把保存打断，留足时间再回收。
            window.setTimeout(() => URL.revokeObjectURL(url), 60000);
            if (window.showToast) window.showToast('答题卡 PDF 已开始下载', 'success');
        } catch (error) {
            if (window.showToast) window.showToast(String(error.message || error || '答题卡 PDF 下载失败'), 'error');
        } finally {
            if (el) {
                el.disabled = false;
                el.classList.remove('opacity-60', 'cursor-wait');
            }
        }
    };

    window.openWrittenHomeworkPdf = async function (homeworkId) {
        const id = parseInt(homeworkId, 10) || 0;
        if (!id) return;
        const tab = window.open('', '_blank');
        try {
            const response = await fetch(`/api/written/homeworks/${id}/paper.pdf`, { headers: paperAuthHeaders() });
            if (!response.ok) {
                throw new Error(`答题卡 PDF 打开失败（HTTP ${response.status}）`);
            }
            const blob = await response.blob();
            const url = URL.createObjectURL(blob);
            if (tab && !tab.closed) {
                tab.location.href = url;
            } else {
                window.open(url, '_blank', 'noopener');
            }
        } catch (error) {
            if (tab && !tab.closed) tab.close();
            if (window.showToast) window.showToast(String(error.message || error || '答题卡 PDF 打开失败'), 'error');
        }
    };

    window.resetHomeworkExportModal = function () {
        closeHomeworkExportModal();
        window.setTimeout(() => window.openHomeworkExportModal(), 80);
    };

    // ------------------------------------------------------------------
    // 模块二 → 模块五：把当前卷面发布成某名学生当天的闯关题包
    // 后端复用单学生合并（/api/students/{id}/publish-paper-package），
    // 只替换这一名学生的题目，其他学生的当日题包与历史作答都不动。
    // ------------------------------------------------------------------
    const gamePackageExportState = {
        ids: [],
        signature: '',
        submitting: false,
        students: [],
        lastForm: null,
        created: null
    };

    function closeGamePackageExportModal() {
        const modal = document.getElementById('gamePackageExportModal');
        if (!modal) return;
        if (gamePackageExportState.submitting) {
            if (window.showToast) window.showToast('正在发布学生题包，请稍候…', 'info');
            return;
        }
        window.MathBankModal.close(modal);
        modal.remove();
    }
    window.closeGamePackageExportModal = closeGamePackageExportModal;

    function setGamePackageExportStatus(message, tone) {
        const element = document.getElementById('gpExportStatus');
        if (!element) return;
        element.textContent = message || '';
        const toneClass = tone === 'error'
            ? 'text-rose-600'
            : (tone === 'success' ? 'text-emerald-600' : 'text-slate-500');
        element.className = 'min-w-0 text-xs ' + toneClass;
    }

    function gamePackageStudentStatusHint() {
        const select = document.getElementById('gpStudentSelect');
        const hint = document.getElementById('gpStudentHint');
        if (!select || !hint) return;
        const option = select.selectedOptions ? select.selectedOptions[0] : null;
        const status = option ? String(option.dataset.status || '') : '';
        if (status === 'in_progress') {
            hint.className = 'mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200';
            hint.innerHTML = '<i class="fa-solid fa-triangle-exclamation mr-1.5" aria-hidden="true"></i>这名学生今天的挑战已经在进行中：发布新题包会让这次作答因换包终止，学生需要重新登录领取新题包。';
            hint.classList.remove('hidden');
        } else if (status === 'completed') {
            hint.className = 'mt-3 rounded-xl border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:border-sky-900/60 dark:bg-sky-950/30 dark:text-sky-200';
            hint.innerHTML = '<i class="fa-solid fa-circle-info mr-1.5" aria-hidden="true"></i>这名学生今天的挑战已经完成；今天凌晨的题包记录保留，新题包只影响之后的领取。';
            hint.classList.remove('hidden');
        } else {
            hint.textContent = '';
            hint.className = 'hidden';
        }
    }

    function applyGamePackageStudentDefaults() {
        const select = document.getElementById('gpStudentSelect');
        const minutesInput = document.getElementById('gpMinutesInput');
        if (!select || !minutesInput) return;
        const option = select.selectedOptions ? select.selectedOptions[0] : null;
        const configured = option ? parseInt(option.dataset.minutes, 10) : 0;
        minutesInput.value = configured > 0 ? String(configured) : '25';
        gamePackageStudentStatusHint();
    }

    async function loadGamePackageStudents() {
        const select = document.getElementById('gpStudentSelect');
        if (!select) return;
        try {
            const response = await fetch('/api/students', { headers: paperAuthHeaders() });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(typeof payload.detail === 'string' ? payload.detail : `HTTP ${response.status}`);
            }
            const items = Array.isArray(payload.items) ? payload.items : [];
            gamePackageExportState.students = items;
            if (!items.length) {
                select.innerHTML = '<option value="">还没有学生档案</option>';
                setGamePackageExportStatus('还没有学生档案：请先在「给学生出题」新建学生，再回来发布题包。', 'error');
                return;
            }
            select.innerHTML = items.map((item) => {
                const name = escapeHtml(item.name || '');
                const grade = escapeHtml(item.grade || '');
                const status = String(item.today_practice_status || 'not_started');
                const minutes = parseInt((item.practice_config && item.practice_config.config && item.practice_config.config.time_limit_minutes) || 0, 10) || 0;
                return `<option value="${parseInt(item.id, 10) || 0}" data-name="${name}" data-status="${status}" data-minutes="${minutes}">${name}${grade ? '（' + grade + '）' : ''}</option>`;
            }).join('');
            applyGamePackageStudentDefaults();
        } catch (error) {
            select.innerHTML = '<option value="">学生列表加载失败</option>';
            setGamePackageExportStatus(`学生列表加载失败：${error.message || '请求异常'}`, 'error');
        }
    }

    window.openGamePackageExportModal = function () {
        if (window.PaperStore.meta.paper_type === 'handout') {
            if (window.showToast) window.showToast('讲义模块不支持发布闯关题包，请切换到试卷模式。', 'warning');
            return;
        }
        const cart = window.PaperStore.cart;
        if (!cart.length) {
            if (window.showToast) window.showToast('卷面为空：先把题目加入试卷，再发布闯关题包。', 'warning');
            return;
        }
        const ids = cart.map((item) => parseInt(item.id, 10)).filter((qid) => qid > 0);
        if (!ids.length) {
            if (window.showToast) window.showToast('卷面里没有可用的题目。', 'warning');
            return;
        }
        gamePackageExportState.ids = ids;
        gamePackageExportState.signature = getPaperCartSignature();
        gamePackageExportState.lastForm = null;
        gamePackageExportState.created = null;

        const summary = homeworkExportCartSummary(ids);
        const nonChoice = ids.filter((qid) => {
            const question = window.PaperStore.questionsMap[qid] || {};
            const type = String(question.question_type || question.type || 'single_choice');
            return !['single_choice', 'choice'].includes(type);
        });
        const noAnswer = ids.filter((qid) => {
            const question = window.PaperStore.questionsMap[qid] || {};
            return question.has_answer === false;
        });
        const today = paperBeijingToday();
        const maxDate = paperShiftDate(today, 5);

        const existing = document.getElementById('gamePackageExportModal');
        if (existing) {
            window.MathBankModal.close(existing);
            existing.remove();
        }

        const modal = document.createElement('div');
        modal.id = 'gamePackageExportModal';
        modal.className = 'fixed inset-0 z-[95] bg-slate-900/60 backdrop-blur-md flex items-center justify-center p-4 animate-in fade-in duration-200';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'gamePackageExportTitle');
        modal.innerHTML = `
            <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-3xl shadow-2xl w-full max-w-2xl max-h-[88vh] flex flex-col overflow-hidden font-sans">
                <div class="px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex items-start justify-between gap-3 bg-slate-50/50 dark:bg-slate-800/50">
                    <div class="flex items-start gap-3">
                        <div class="w-10 h-10 rounded-2xl bg-emerald-500/10 text-emerald-600 dark:text-emerald-300 flex items-center justify-center text-lg shrink-0">
                            <i class="fa-solid fa-gamepad" aria-hidden="true"></i>
                        </div>
                        <div>
                            <h3 id="gamePackageExportTitle" class="font-bold text-slate-800 dark:text-slate-100 text-base">发布为今日闯关题包</h3>
                            <p class="mt-0.5 text-xs text-slate-400 leading-relaxed">把当前卷面的题按顺序替换成这名学生当天的模块五题包；只改这一名学生，其他学生当天题包不动。</p>
                        </div>
                    </div>
                    <button type="button" data-modal-close onclick="closeGamePackageExportModal()" aria-label="关闭发布闯关题包" class="w-8 h-8 rounded-full hover:bg-slate-200/60 dark:hover:bg-slate-700 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center justify-center transition-colors shrink-0">
                        <i class="fa-solid fa-xmark text-sm"></i>
                    </button>
                </div>
                <div class="p-6 overflow-y-auto flex-1" id="gamePackageExportBody">
                    <div class="rounded-2xl border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-xs text-emerald-800 dark:border-emerald-900/60 dark:bg-emerald-950/30 dark:text-emerald-200">
                        <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                            <span class="font-bold">本次卷面 ${summary.total} 题</span>
                            <span class="text-emerald-400">·</span>
                            <span>${escapeHtml(summary.typeText || '题目')}</span>
                        </div>
                        <p class="mt-1 text-[11px] opacity-80">选「今天」会顶掉这名学生今天凌晨 01:30 自动发布的题包；选未来日期会给那天预出题包。闯关只收四选一单选题，其他题会在发布时跳过并列出原因。</p>
                    </div>
                    ${nonChoice.length > 0 ? `
                        <div class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                            <i class="fa-solid fa-triangle-exclamation mr-1.5" aria-hidden="true"></i>卷面里有 <b>${nonChoice.length}</b> 道不是单选题，发布时会被跳过（${nonChoice.slice(0, 5).map((qid) => '#' + qid).join('、')}${nonChoice.length > 5 ? ' 等' : ''}）。
                        </div>
                    ` : ''}
                    ${noAnswer.length > 0 ? `
                        <div class="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-200">
                            <i class="fa-solid fa-circle-exclamation mr-1.5" aria-hidden="true"></i>有 <b>${noAnswer.length}</b> 道题没有答案，不能作为闯关题，发布时会被跳过。
                        </div>
                    ` : ''}
                    <div class="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">学生</span>
                            <select id="gpStudentSelect" onchange="applyGamePackageStudentDefaults()" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-emerald-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                                <option value="">正在加载学生…</option>
                            </select>
                        </label>
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">题包日期</span>
                            <input type="date" id="gpDateInput" value="${today}" min="${today}" max="${maxDate}" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-emerald-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        </label>
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">限时（分钟）</span>
                            <input type="number" id="gpMinutesInput" min="0" max="600" step="5" value="25" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-emerald-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                            <span class="mt-1 block text-[10px] text-slate-400">默认沿用这名学生现在的限时；填 0 表示不限时。</span>
                        </label>
                        <label class="block sm:col-span-1">
                            <span class="block text-xs font-semibold text-slate-500 dark:text-slate-400 mb-1">题包标题（留空自动生成）</span>
                            <input type="text" id="gpTitleInput" maxlength="120" placeholder="例如：11月18日 · 一次函数专项" class="w-full min-h-[40px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 focus:ring-2 focus:ring-emerald-400 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
                        </label>
                    </div>
                    <div id="gpStudentHint" class="hidden"></div>
                </div>
                <div class="px-6 py-3.5 border-t border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/50 flex items-center justify-between gap-3">
                    <div id="gpExportStatus" class="min-w-0 text-xs text-slate-500" role="status" aria-live="polite"></div>
                    <div class="flex items-center gap-2 shrink-0" id="gamePackageExportFooter">
                        <button type="button" onclick="closeGamePackageExportModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">取消</button>
                        <button type="button" id="gpExportSubmitBtn" onclick="submitGamePackageExport()" class="px-4 py-1.5 rounded-xl bg-emerald-600 text-white hover:bg-emerald-700 font-semibold shadow-sm transition-colors flex items-center gap-1.5">
                            <i class="fa-solid fa-bolt" aria-hidden="true"></i><span>发布今日题包</span>
                        </button>
                    </div>
                </div>
            </div>
        `;
        document.body.appendChild(modal);
        window.MathBankModal.open(modal, { onEscape: closeGamePackageExportModal, initialFocus: '#gpStudentSelect' });
        loadGamePackageStudents();
    };

    window.applyGamePackageStudentDefaults = applyGamePackageStudentDefaults;

    window.submitGamePackageExport = async function () {
        if (gamePackageExportState.submitting) return;
        const select = document.getElementById('gpStudentSelect');
        const dateInput = document.getElementById('gpDateInput');
        const minutesInput = document.getElementById('gpMinutesInput');
        const titleInput = document.getElementById('gpTitleInput');
        const submitButton = document.getElementById('gpExportSubmitBtn');
        const option = select && select.selectedOptions ? select.selectedOptions[0] : null;
        const studentId = parseInt(select && select.value, 10) || 0;
        const studentName = option ? String(option.dataset.name || option.textContent || '').trim() : '';
        if (!studentId || !studentName) {
            setGamePackageExportStatus('请先选择学生。', 'error');
            if (select) select.focus();
            return;
        }
        const practiceDate = String(dateInput && dateInput.value || '').trim() || paperBeijingToday();
        if (!/^\d{4}-\d{2}-\d{2}$/.test(practiceDate)) {
            setGamePackageExportStatus('题包日期格式不对，请重新选择。', 'error');
            return;
        }
        if (!gamePackageExportState.ids.length) {
            setGamePackageExportStatus('卷面为空，无法发布题包。', 'error');
            return;
        }
        if (getPaperCartSignature() !== gamePackageExportState.signature) {
            setGamePackageExportStatus('卷面题目发生了变化，请关闭窗口后重新点击「发布为今日闯关题包」。', 'error');
            return;
        }
        const rawMinutes = String(minutesInput && minutesInput.value || '').trim();
        const minutes = rawMinutes === '' ? null : parseInt(rawMinutes, 10);
        if (minutes !== null && (!Number.isFinite(minutes) || minutes < 0 || minutes > 600)) {
            setGamePackageExportStatus('限时必须是 0 到 600 分钟。', 'error');
            return;
        }
        const title = String(titleInput && titleInput.value || '').trim();

        gamePackageExportState.submitting = true;
        gamePackageExportState.lastForm = { studentId, studentName, practiceDate };
        setGamePackageExportStatus('正在合并题包并同步学生端，通常需要几秒钟…', 'info');
        if (submitButton) {
            submitButton.disabled = true;
            submitButton.classList.add('opacity-60', 'cursor-wait');
            submitButton.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i><span>正在发布…</span>';
        }
        try {
            const response = await fetch(`/api/students/${studentId}/publish-paper-package`, {
                method: 'POST',
                headers: paperAuthHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({
                    question_ids: gamePackageExportState.ids,
                    practice_date: practiceDate,
                    time_limit_minutes: minutes,
                    title: title
                })
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                const detail = payload && payload.detail;
                throw new Error(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${response.status}`);
            }
            gamePackageExportState.created = payload;
            renderGamePackageExportSuccess(payload);
            setGamePackageExportStatus('', 'success');
            if (window.showToast) window.showToast('已发布为学生今日闯关题包', 'success');
        } catch (error) {
            setGamePackageExportStatus(String(error.message || error || '发布失败'), 'error');
            if (submitButton) {
                submitButton.disabled = false;
                submitButton.classList.remove('opacity-60', 'cursor-wait');
                submitButton.innerHTML = '<i class="fa-solid fa-bolt" aria-hidden="true"></i><span>发布今日题包</span>';
            }
        } finally {
            gamePackageExportState.submitting = false;
        }
    };

    function renderGamePackageExportSuccess(data) {
        const body = document.getElementById('gamePackageExportBody');
        const footer = document.getElementById('gamePackageExportFooter');
        if (!body || !footer) return;
        const form = gamePackageExportState.lastForm || {};
        const count = parseInt(data.question_count, 10) || 0;
        const skipped = Array.isArray(data.skipped) ? data.skipped : [];
        const version = data.package_version ? ' · 题包 v' + data.package_version : '';
        const syncLabel = data.cloud_sync_status === 'published' ? '已同步学生端' : '已保存，同步待核验';
        const skippedHtml = skipped.length
            ? `<div class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                    <p class="font-semibold">${skipped.length} 道题没有进入题包：</p>
                    <ul class="mt-1 list-disc pl-4 space-y-0.5">${skipped.slice(0, 10).map((item) => `<li>#${escapeHtml(String(item.question_id || ''))} ${escapeHtml(item.reason || '')}</li>`).join('')}</ul>
                </div>`
            : '';
        body.innerHTML = `
            <div class="flex items-start gap-3 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4 dark:border-emerald-900/60 dark:bg-emerald-950/30">
                <i class="fa-solid fa-circle-check text-2xl text-emerald-600 dark:text-emerald-300 mt-0.5" aria-hidden="true"></i>
                <div class="min-w-0">
                    <p class="text-sm font-bold text-emerald-900 dark:text-emerald-100">已发布学生闯关题包</p>
                    <p class="mt-1 text-xs text-emerald-800 dark:text-emerald-200">${escapeHtml(data.student_name || form.studentName || '')} · ${count} 题 · ${escapeHtml(data.practice_date || form.practiceDate || '')}${escapeHtml(version)} · ${escapeHtml(syncLabel)}</p>
                    <p class="mt-1 text-[11px] text-emerald-700 dark:text-emerald-300 leading-relaxed">其他学生的当天题包没有改动；学生从自己的入口登录后领取的就是这份题包。</p>
                </div>
            </div>
            ${skippedHtml}
            <div class="mt-4 flex flex-wrap gap-2">
                <button type="button" onclick="window.open('/game-admin','_blank','noopener')" class="px-3 py-1.5 rounded-xl bg-emerald-600 text-white hover:bg-emerald-700 text-xs font-semibold transition-colors flex items-center gap-1.5">
                    <i class="fa-solid fa-chart-simple" aria-hidden="true"></i><span>打开模块五题包管理</span>
                </button>
            </div>
        `;
        footer.innerHTML = `
            <button type="button" onclick="resetGamePackageExportModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">给另一位学生也发布</button>
            <button type="button" onclick="closeGamePackageExportModal()" class="px-4 py-1.5 rounded-xl bg-emerald-600 text-white hover:bg-emerald-700 font-semibold shadow-sm transition-colors">完成</button>
        `;
    }

    window.resetGamePackageExportModal = function () {
        closeGamePackageExportModal();
        window.setTimeout(() => window.openGamePackageExportModal(), 80);
    };

    // Export PDF, Word, TeX, and Save Handlers
    window.exportPaperPdf = async function (target = 'paper') {
        const cart = window.PaperStore.cart;
        if (cart.length === 0 && window.PaperStore.meta.paper_type !== 'handout') {
            if (window.showToast) window.showToast('卷面为空，无法导出 PDF', 'warning');
            return;
        }

        const targetName = (target === 'sheet') ? '答题卡' : '试卷';
        const iconEmoji = (target === 'sheet') ? '📝' : '📄';
        const actionKey = `pdf:${target}`;
        if (!beginPaperAction(actionKey, `导出${targetName} PDF`)) return;
        const expectedCartSignature = getPaperCartSignature();

        // Pre-open single tab synchronously during click event -> 100% bypasses popup blockers!
        const tab = window.open('', '_blank');
        setPdfTabLoadingState(tab, `${iconEmoji} ${targetName} PDF 编译中`, iconEmoji, `正在为您在线静默编译 ${targetName} 高清 PDF...`);

        try {
            if (!await ensurePaperCartReady(`导出${targetName} PDF`, expectedCartSignature)) {
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 暂不可导出`, null, '已选题目尚未完整加载，请返回工作台重新加载。');
                }
                return;
            }
            if (window.showToast) {
                window.showToast(`正在静默编译 ${targetName} PDF...`, 'info');
            }

            const cartQuestions = buildCartQuestionsPayload();

            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                content_blocks: buildHandoutContentBlocks(),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                target: target,
                questions: cartQuestions
            };

            const res = await fetch('/api/paper/export/pdf', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (res.ok && res.headers.get('content-type')?.includes('application/pdf')) {
                const blob = await res.blob();
                const url = URL.createObjectURL(blob);
                if (tab && !tab.closed) {
                    tab.location.href = url;
                }
                if (window.showToast) window.showToast(`${targetName} PDF 编译成功！已在新窗口打开`, 'success');
            } else {
                let errLog = `${targetName} PDF 编译失败`;
                let errData = {};
                try {
                    errData = await res.json();
                    if (errData.message) errLog = errData.message;
                } catch (e) {}
                if (tab && !tab.closed) {
                    setPdfTabErrorState(tab, `${targetName} PDF 编译失败`, errData.diagnostic, errLog);
                }
                if (window.showToast) window.showToast(errLog, 'error');
            }
        } catch (e) {
            if (tab && !tab.closed) tab.close();
            if (window.showToast) window.showToast('PDF 请求编译异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    function setPdfTabLoadingState(tab, title, iconEmoji, text) {
        if (!tab) return;
        try {
            const safeTitle = escapeHtml(title);
            const safeIcon = escapeHtml(iconEmoji);
            const safeText = escapeHtml(text);
            tab.document.write(`
                <!DOCTYPE html>
                <html>
                <head>
                    <meta charset="utf-8">
                    <title>${safeTitle}</title>
                    <style>
                        body {
                            margin: 0;
                            padding: 0;
                            background-color: #0f172a;
                            color: #f8fafc;
                            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
                            display: flex;
                            min-height: 100vh;
                            align-items: center;
                            justify-content: center;
                        }
                        .card {
                            background: #1e293b;
                            border: 1px solid #334155;
                            border-radius: 16px;
                            padding: 32px 40px;
                            text-align: center;
                            box-shadow: 0 20px 25px -5px rgba(0,0,0,0.5);
                            max-width: 360px;
                        }
                        .icon-box {
                            width: 56px;
                            height: 56px;
                            border-radius: 14px;
                            background: rgba(99, 102, 241, 0.15);
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            font-size: 28px;
                            margin: 0 auto 16px auto;
                        }
                        h2 { margin: 0 0 8px 0; font-size: 18px; font-weight: 700; color: #ffffff; }
                        p { margin: 0 0 20px 0; font-size: 13px; color: #94a3b8; line-height: 1.5; }
                        .status {
                            display: inline-flex;
                            align-items: center;
                            justify-content: center;
                            gap: 8px;
                            color: #818cf8;
                            font-size: 13px;
                            font-weight: 600;
                        }
                        @keyframes spin { 100% { transform: rotate(360deg); } }
                        .spinner {
                            width: 14px;
                            height: 14px;
                            border: 2px solid rgba(99, 102, 241, 0.3);
                            border-top-color: #818cf8;
                            border-radius: 50%;
                            animation: spin 0.8s linear infinite;
                        }
                    </style>
                </head>
                <body>
                    <div class="card">
                        <div class="icon-box">${safeIcon}</div>
                        <h2>${safeTitle}</h2>
                        <p>${safeText}</p>
                        <div class="status">
                            <div class="spinner"></div>
                            <span>LaTeX 引擎静默编译中...</span>
                        </div>
                    </div>
                </body>
                </html>
            `);
            tab.document.close();
        } catch(e) {}
    }

    function setPdfTabErrorState(tab, title, diagnostic, fallbackMessage) {
        if (!tab) return;
        const report = diagnostic || {};
        const fixes = Array.isArray(report.fixes) && report.fixes.length
            ? report.fixes
            : ['返回题目编辑页，核对报错位置附近的公式或排版命令。'];
        const fixesHtml = fixes.map(item => `<li>${escapeHtml(item)}</li>`).join('');
        const sourceHtml = report.source_context
            ? `<details><summary>查看出错位置附近的 LaTeX 源码</summary><pre>${escapeHtml(report.source_context)}</pre></details>`
            : '';
        const technicalHtml = report.technical_error
            ? `<details><summary>查看编译器技术信息</summary><pre>${escapeHtml(report.technical_error)}</pre></details>`
            : '';
        try {
            tab.document.open();
            tab.document.write(`
                <!DOCTYPE html>
                <html lang="zh-CN">
                <head>
                    <meta charset="utf-8">
                    <title>${escapeHtml(title)}</title>
                    <style>
                        * { box-sizing: border-box; }
                        body { margin: 0; padding: 36px 20px; background: #f8fafc; color: #1e293b; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; }
                        .card { max-width: 760px; margin: 0 auto; background: white; border: 1px solid #e2e8f0; border-radius: 18px; padding: 28px; box-shadow: 0 18px 45px rgba(15,23,42,.08); }
                        .head { display: flex; gap: 14px; align-items: flex-start; }
                        .icon { width: 46px; height: 46px; flex: 0 0 46px; border-radius: 13px; background: #fff1f2; color: #e11d48; display: grid; place-items: center; font-size: 23px; }
                        h1 { margin: 0 0 6px; font-size: 20px; }
                        .badge { display: inline-block; margin-top: 4px; padding: 3px 8px; border-radius: 999px; background: ${report.ai_used ? '#eef2ff' : '#f1f5f9'}; color: ${report.ai_used ? '#4f46e5' : '#64748b'}; font-size: 12px; }
                        .section { margin-top: 22px; padding-top: 18px; border-top: 1px solid #e2e8f0; }
                        h2 { margin: 0 0 8px; font-size: 14px; color: #475569; }
                        p, li { font-size: 14px; line-height: 1.75; }
                        p { margin: 0; }
                        ol { margin: 6px 0 0; padding-left: 22px; }
                        code { background: #f1f5f9; border-radius: 5px; padding: 2px 5px; }
                        details { margin-top: 14px; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 12px; }
                        summary { cursor: pointer; color: #475569; font-size: 13px; font-weight: 600; }
                        pre { margin: 10px 0 0; padding: 12px; border-radius: 8px; overflow: auto; background: #0f172a; color: #e2e8f0; font-size: 12px; line-height: 1.55; white-space: pre-wrap; }
                        button { margin-top: 22px; border: 0; border-radius: 9px; padding: 10px 16px; background: #334155; color: white; cursor: pointer; }
                    </style>
                </head>
                <body>
                    <main class="card">
                        <div class="head">
                            <div class="icon">!</div>
                            <div>
                                <h1>${escapeHtml(report.summary || fallbackMessage || title)}</h1>
                                <p>${escapeHtml(report.location || '试卷公式或模板附近')}</p>
                                <span class="badge">${report.ai_used ? 'AI 已结合编译日志解释' : '本地诊断结果'}</span>
                            </div>
                        </div>
                        <section class="section"><h2>为什么会这样</h2><p>${escapeHtml(report.cause || fallbackMessage || 'LaTeX 编译没有完成。')}</p></section>
                        <section class="section"><h2>建议如何修复</h2><ol>${fixesHtml}</ol></section>
                        ${sourceHtml}
                        ${technicalHtml}
                        <button onclick="window.close()">关闭此页并返回修改</button>
                    </main>
                </body>
                </html>
            `);
            tab.document.close();
        } catch (e) {}
    }

    function setPandocModalVisible(visible) {
        const modal = document.getElementById('pandocInstallModal');
        if (!modal) return;
        const surface = modal.querySelector('[data-modal-surface]');
        if (visible) {
            modal.classList.remove('hidden');
            modal.classList.add('flex');
            requestAnimationFrame(() => {
                modal.classList.remove('opacity-0');
                if (surface) surface.classList.remove('scale-95');
            });
            modal.setAttribute('aria-hidden', 'false');
        } else {
            modal.classList.add('opacity-0');
            if (surface) surface.classList.add('scale-95');
            modal.setAttribute('aria-hidden', 'true');
            setTimeout(() => {
                modal.classList.add('hidden');
                modal.classList.remove('flex');
            }, 200);
        }
    }

    function resetPandocInstallModal() {
        const progress = document.getElementById('pandocInstallProgress');
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        if (progress) progress.classList.add('hidden');
        if (error) {
            error.classList.add('hidden');
            error.textContent = '';
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-download mr-1.5" aria-hidden="true"></i>安装并继续导出';
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) cancel.disabled = false;
    }

    function updatePandocInstallProgress(state) {
        const progress = document.getElementById('pandocInstallProgress');
        const text = document.getElementById('pandocInstallProgressText');
        const value = document.getElementById('pandocInstallProgressValue');
        const bar = document.getElementById('pandocInstallProgressBar');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        const percent = Math.max(0, Math.min(100, parseInt(state.progress || '0', 10)));
        if (progress) progress.classList.remove('hidden');
        if (text) text.textContent = state.message || '正在准备 Word 可编辑公式组件…';
        if (value) value.textContent = `${percent}%`;
        if (bar) bar.style.width = `${percent}%`;
        if (install) {
            install.disabled = true;
            install.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1.5" aria-hidden="true"></i>正在安装…';
        }
        if (compatibility) compatibility.disabled = true;
        if (cancel) cancel.disabled = true;
    }

    function showPandocInstallError(message) {
        const error = document.getElementById('pandocInstallError');
        const install = document.getElementById('pandocInstallBtn');
        const compatibility = document.getElementById('pandocCompatibilityBtn');
        const cancel = document.getElementById('pandocCancelBtn');
        if (error) {
            error.textContent = message || 'Word 可编辑公式组件安装失败，可重试或选择本次兼容导出。';
            error.classList.remove('hidden');
        }
        if (install) {
            install.disabled = false;
            install.innerHTML = '<i class="fa-solid fa-rotate-right mr-1.5" aria-hidden="true"></i>重新安装';
        }
        if (compatibility) compatibility.disabled = false;
        if (cancel) cancel.disabled = false;
    }

    function waitForPandocDecision() {
        resetPandocInstallModal();
        setPandocModalVisible(true);
        return new Promise(resolve => {
            const install = document.getElementById('pandocInstallBtn');
            const compatibility = document.getElementById('pandocCompatibilityBtn');
            const cancel = document.getElementById('pandocCancelBtn');
            const finish = decision => {
                if (install) install.onclick = null;
                if (compatibility) compatibility.onclick = null;
                if (cancel) cancel.onclick = null;
                if (decision !== 'install') setPandocModalVisible(false);
                resolve(decision);
            };
            if (install) install.onclick = () => finish('install');
            if (compatibility) compatibility.onclick = () => finish('compatibility');
            if (cancel) cancel.onclick = () => finish('cancel');
        });
    }

    async function pollPandocInstall(taskId) {
        const deadline = Date.now() + 15 * 60 * 1000;
        while (Date.now() < deadline) {
            const response = await fetch(`/api/runtime/pandoc/install/${encodeURIComponent(taskId)}`);
            if (!response.ok) throw new Error('Pandoc 安装任务已失效。');
            const data = await response.json();
            const state = data.pandoc || {};
            updatePandocInstallProgress(state);
            if (state.status === 'completed' || state.status === 'ready') return true;
            if (state.status === 'error') throw new Error(state.error || state.message || 'Pandoc 安装失败。');
            await new Promise(resolve => setTimeout(resolve, 750));
        }
        throw new Error('Pandoc 安装等待超时，请重试。');
    }

    async function installPandocAndContinue(existingTaskId = null) {
        while (true) {
            try {
                let state;
                if (existingTaskId) {
                    state = { task_id: existingTaskId };
                    existingTaskId = null;
                } else {
                    updatePandocInstallProgress({ progress: 0, message: '正在准备安装…' });
                    const response = await fetch('/api/runtime/pandoc/install', { method: 'POST' });
                    const data = await response.json();
                    if (!response.ok || data.status !== 'success') {
                        throw new Error(data.message || 'Pandoc 安装任务创建失败。');
                    }
                    state = data.pandoc || {};
                }
                if (state.status !== 'ready') {
                    if (!state.task_id) throw new Error('Pandoc 安装任务缺少标识。');
                    await pollPandocInstall(state.task_id);
                }
                setPandocModalVisible(false);
                if (window.showToast) window.showToast('Word 可编辑公式组件已安装，正在继续导出…', 'success');
                return true;
            } catch (error) {
                showPandocInstallError(error && error.message ? error.message : 'Pandoc 安装失败。');
                const decision = await new Promise(resolve => {
                    const install = document.getElementById('pandocInstallBtn');
                    const compatibility = document.getElementById('pandocCompatibilityBtn');
                    const cancel = document.getElementById('pandocCancelBtn');
                    if (install) install.onclick = () => resolve('retry');
                    if (compatibility) compatibility.onclick = () => resolve('compatibility');
                    if (cancel) cancel.onclick = () => resolve('cancel');
                });
                if (decision === 'retry') continue;
                setPandocModalVisible(false);
                return decision === 'compatibility';
            }
        }
    }

    async function ensurePandocForWordExport() {
        let response;
        try {
            response = await fetch('/api/runtime/pandoc/status');
            if (!response.ok) throw new Error('无法检查 Pandoc 状态。');
            const data = await response.json();
            const state = data.pandoc || {};
            if (state.available || state.status === 'ready') return true;
            if (['queued', 'downloading', 'verifying'].includes(state.status) && state.task_id) {
                resetPandocInstallModal();
                setPandocModalVisible(true);
                updatePandocInstallProgress(state);
                return await installPandocAndContinue(state.task_id);
            }
            if (state.status === 'unsupported') {
                if (window.showToast) window.showToast('当前系统暂不支持自动安装 Pandoc，可使用兼容模式导出', 'warning');
            }
        } catch (error) {
            if (window.showToast) window.showToast(error.message || '无法检查 Word 公式组件', 'error');
            return false;
        }

        const decision = await waitForPandocDecision();
        if (decision === 'cancel') return false;
        if (decision === 'compatibility') return true;
        return installPandocAndContinue();
    }

    function downloadWordBlob(blob, filename) {
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = filename;
        anchor.rel = 'noopener';
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        // 立即 revoke 会让部分浏览器（Safari / Firefox）把保存打断，留足时间再回收。
        window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    }

    // 模块二的 Word 导出只取「一个版本、一个文件」：学生版与教师版各自独立请求，
    // 后端不再打成一个 ZIP 让老师先解压。两次请求顺序发出，总耗时与原来一次生成
    // 两份文档相当，但拿到的就是两个可以直接打开的 .docx。
    async function requestWordDocument(payload, includeAnswers) {
        const res = await fetch('/api/paper/export/word', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(Object.assign({}, payload, {
                as_single_docx: true,
                include_answers: !!includeAnswers
            }))
        });
        if (!res.ok) {
            let message = includeAnswers ? '教师版 Word 生成失败' : '学生版 Word 生成失败';
            try {
                const data = await res.json();
                message = data.message || message;
            } catch (e) {}
            throw new Error(message);
        }
        return {
            blob: await res.blob(),
            nativeCount: parseInt(res.headers.get('X-Word-Native-Formulas') || '0', 10),
            fallbackCount: parseInt(res.headers.get('X-Word-Fallback-Formulas') || '0', 10),
            failedCount: parseInt(res.headers.get('X-Word-Failed-Formulas') || '0', 10)
        };
    }

    async function generateAndDownloadWord(payload) {
        const rawTitle = (payload.title || '试卷').trim();
        const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
        const studentFilename = `${safeTitle}_学生版.docx`;
        const teacherFilename = `${safeTitle}_教师版（含答案解析）.docx`;
        const isExam19 = payload.paper_type === 'exam_19';
        try {
            if (window.showToast) {
                window.showToast(
                    isExam19
                        ? '正在生成学生版与教师版两个 Word 文件（正文+解析，不含答题卡）...'
                        : '正在生成学生版与教师版两个 Word 文件...',
                    'info'
                );
            }

            let studentDoc;
            try {
                studentDoc = await requestWordDocument(payload, false);
            } catch (error) {
                if (window.showToast) window.showToast(error.message || 'Word 导出失败', 'error');
                return;
            }
            downloadWordBlob(studentDoc.blob, studentFilename);

            let teacherDoc;
            try {
                teacherDoc = await requestWordDocument(payload, true);
            } catch (error) {
                if (window.showToast) {
                    window.showToast(`学生版《${studentFilename}》已下载，教师版生成失败：${error.message || '未知错误'}`, 'error');
                }
                return;
            }
            // 两次下载之间留一点间隔，避免浏览器把第二次下载当成重复请求丢弃。
            window.setTimeout(() => downloadWordBlob(teacherDoc.blob, teacherFilename), 900);

            if (window.showToast) {
                const nativeCount = studentDoc.nativeCount + teacherDoc.nativeCount;
                const fallbackCount = studentDoc.fallbackCount + teacherDoc.fallbackCount;
                const failedCount = studentDoc.failedCount + teacherDoc.failedCount;
                const baseTip = `已导出两个 Word 文件：${studentFilename}、${teacherFilename}（浏览器若询问是否允许下载多个文件，请选择允许）`;
                if (failedCount > 0) {
                    window.showToast(`${baseTip}。有 ${failedCount} 处公式已用红字标出`, 'warning');
                } else if (fallbackCount > 0) {
                    window.showToast(`${baseTip}。${nativeCount} 处原生公式，${fallbackCount} 处图片保真公式`, 'warning');
                } else {
                    window.showToast(`${baseTip}。${nativeCount} 处公式均可直接编辑`, 'success');
                }
            }
        } catch (e) {
            if (window.showToast) window.showToast('Word 生成请求异常', 'error');
        }
    }

    window.exportPaperWord = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0 && window.PaperStore.meta.paper_type !== 'handout') {
            if (window.showToast) window.showToast('卷面为空，无法导出 Word 试卷', 'warning');
            return;
        }
        const actionKey = 'word';
        if (!beginPaperAction(actionKey, '导出 Word 试卷')) return;
        const expectedCartSignature = getPaperCartSignature();
        try {
            if (!await ensurePaperCartReady('导出 Word 试卷', expectedCartSignature)) return;
            if (window.PaperStore.meta.paper_type !== 'handout' && !await ensurePandocForWordExport()) return;
            if (!isPaperCartSnapshotCurrent(expectedCartSignature, '导出 Word 试卷')) return;
            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                content_blocks: buildHandoutContentBlocks(),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                questions: buildCartQuestionsPayload()
            };
            await generateAndDownloadWord(payload);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.exportPaperBundle = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0 && window.PaperStore.meta.paper_type !== 'handout') {
            if (window.showToast) window.showToast('卷面为空，无法打包导出 LaTeX 资源包', 'warning');
            return;
        }
        const actionKey = 'bundle';
        if (!beginPaperAction(actionKey, '打包导出 LaTeX 资源')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('打包导出 LaTeX 资源', expectedCartSignature)) return;
            if (window.showToast) window.showToast('正在打包 LaTeX 源码并编译全套 PDF 归档...', 'info');

            const cartQuestions = buildCartQuestionsPayload();

            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                content_blocks: buildHandoutContentBlocks(),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                questions: cartQuestions
            };

            const res = await fetch('/api/paper/export/bundle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (res.ok) {
                const blob = await res.blob();
                const rawTitle = (window.PaperStore.meta.title || '试卷').trim();
                const safeTitle = rawTitle.replace(/[/\\?%*:|"<>]/g, '_') || '试卷';
                const filename = `${safeTitle}_LaTeX打包.zip`;

                if (typeof window.showSaveFilePicker === 'function') {
                    try {
                        const handle = await window.showSaveFilePicker({
                            suggestedName: filename,
                            types: [{
                                description: 'Zip Archive',
                                accept: { 'application/zip': ['.zip'] }
                            }]
                        });
                        const writable = await handle.createWritable();
                        await writable.write(blob);
                        await writable.close();
                        if (window.showToast) window.showToast(`LaTeX 打包归档已保存至指定目录`, 'success');
                        return;
                    } catch (err) {
                        if (err && err.name === 'AbortError') return;
                    }
                }

                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = filename;
                a.click();
                URL.revokeObjectURL(url);
                if (window.showToast) window.showToast(`LaTeX 打包《${filename}》导出成功！`, 'success');
            } else {
                const errData = await res.json();
                if (window.showToast) window.showToast(errData.message || '导出失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('LaTeX 打包请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    function shouldWarnGameDungeonQuestionCount(questionCount) {
        const count = Number(questionCount) || 0;
        return count !== 50;
    }

    const GAME_DUNGEON_LABEL_ALIASES = Object.freeze({
        major: {
            '无理数与实数': 'real-numbers',
            '实数与无理数': 'real-numbers',
            '实数': 'real-numbers',
            '有理数': 'rational-numbers'
        },
        stage: {
            '无理数一': 'irrational-one',
            '无理数第一关': 'irrational-one',
            '无理数1': 'irrational-one',
            '无理数二': 'irrational-two',
            '无理数第二关': 'irrational-two',
            '无理数2': 'irrational-two',
            '无理数三': 'irrational-three',
            '无理数第三关': 'irrational-three',
            '无理数3': 'irrational-three',
            '有理数的加减': 'youlishujiajian',
            '有理数的乘除': 'youlishuchengchu',
            '有理数的乘方': 'youlishuchengfang',
            '有理数的混合运算': 'youlishuhunhe'
        },
        difficulty: {
            '初阶': 'basic', '基础': 'basic', '基础题': 'basic', 'basic': 'basic',
            '中阶': 'medium', '中等': 'medium', '中等题': 'medium', 'medium': 'medium',
            '高阶': 'advanced', '压轴': 'advanced', '压轴题': 'advanced', 'advanced': 'advanced'
        }
    });

    const GAME_DUNGEON_PINYIN = Object.freeze({
        无: 'wu', 理: 'li', 数: 'shu', 与: 'yu', 实: 'shi', 有: 'you', 的: 'de',
        加: 'jia', 减: 'jian', 乘: 'cheng', 除: 'chu', 方: 'fang', 混: 'hun', 合: 'he',
        运: 'yun', 算: 'suan', 第: 'di', 一: 'one', 二: 'two', 三: 'three', 关: 'guan',
        卡: 'ka', 初: 'chu', 中: 'zhong', 高: 'gao', 阶: 'jie', 基: 'ji', 础: 'chu',
        难: 'nan', 度: 'du', 章: 'zhang', 节: 'jie', 题: 'ti', 包: 'bao',
        年: 'nian', 模: 'mo', 拟: 'ni', 选: 'xuan', 择: 'ze'
    });

    function lookupGameDungeonAlias(map, value) {
        return Object.prototype.hasOwnProperty.call(map, value) ? map[value] : '';
    }

    function gameDungeonSlug(value, kind) {
        const raw = String(value || '').trim();
        const aliases = GAME_DUNGEON_LABEL_ALIASES[kind] || {};
        const knownId = lookupGameDungeonAlias(aliases, raw);
        if (knownId) return knownId;
        const pieces = [];
        let asciiPart = '';
        const flushAsciiPart = () => {
            if (asciiPart) pieces.push(asciiPart);
            asciiPart = '';
        };
        Array.from(raw.normalize('NFKC').toLowerCase()).forEach((character) => {
            if (/^[a-z0-9]$/.test(character)) {
                asciiPart += character;
                return;
            }
            flushAsciiPart();
            if (GAME_DUNGEON_PINYIN[character]) {
                pieces.push(GAME_DUNGEON_PINYIN[character]);
                return;
            }
            const codePoint = character.codePointAt(0);
            // Keep unlisted CJK characters deterministic and API-safe; common
            // Chinese title characters above use readable pinyin tokens.
            if (codePoint >= 0x3400 && codePoint <= 0x9fff) {
                pieces.push(`u${codePoint.toString(16)}`);
            }
        });
        flushAsciiPart();
        let slug = pieces.join('-').replace(/-+/g, '-').replace(/^-+|-+$/g, '');
        if (!slug) slug = kind === 'major' ? 'major-stage' : 'stage';
        if (!/^[a-z]/.test(slug)) slug = `${kind === 'major' ? 'major' : 'stage'}-${slug}`;
        if (kind === 'major' && slug.length < 2) slug = `major-${slug}`;
        return slug.slice(0, 80).replace(/-+$/g, '') || (kind === 'major' ? 'major-stage' : 'stage');
    }

    function openGameDungeonExportSettings() {
        return new Promise((resolve) => {
            const modal = document.createElement('div');
            modal.id = 'gameDungeonExportSettingsModal';
            modal.className = 'fixed inset-0 z-[95] flex items-center justify-center bg-slate-950/55 p-4 backdrop-blur-sm';
            modal.setAttribute('role', 'dialog');
            modal.setAttribute('aria-modal', 'true');
            modal.setAttribute('aria-labelledby', 'gameDungeonExportSettingsTitle');
            modal.innerHTML = `
                <form data-modal-surface class="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-5 shadow-2xl dark:border-slate-700 dark:bg-slate-900">
                    <div class="mb-5 flex items-start justify-between gap-3">
                        <div>
                            <h2 id="gameDungeonExportSettingsTitle" class="text-base font-bold text-slate-900 dark:text-white">导出游戏副本题包</h2>
                            <p class="mt-1 text-xs text-slate-500 dark:text-slate-400">支持中文名称；游戏标识会自动转成英文，题包名保留小关卡名称</p>
                        </div>
                        <button type="button" data-game-dungeon-cancel aria-label="取消" class="flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
                    </div>
                    <div class="space-y-3">
                        <label class="block text-sm font-medium text-slate-700 dark:text-slate-200">大关卡
                            <input name="majorTitle" required value="无理数与实数" placeholder="例如：无理数与实数" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800 dark:text-white" />
                        </label>
                        <label class="block text-sm font-medium text-slate-700 dark:text-slate-200">小关卡
                            <input name="stageTitle" required value="无理数一" placeholder="例如：无理数一" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-800 dark:text-white" />
                        </label>
                        <p data-game-dungeon-id-preview class="rounded-lg bg-indigo-50 px-3 py-2 text-xs text-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-200"></p>
                    </div>
                    <div class="mt-6 flex justify-end gap-2">
                        <button type="button" data-game-dungeon-cancel class="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800">取消</button>
                        <button type="submit" class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700">继续导出</button>
                    </div>
                </form>`;
            document.body.appendChild(modal);
            const finish = (value) => {
                if (window.MathBankModal && typeof window.MathBankModal.close === 'function') {
                    window.MathBankModal.close(modal);
                }
                modal.remove();
                resolve(value);
            };
            modal.querySelectorAll('[data-game-dungeon-cancel]').forEach((button) => {
                button.addEventListener('click', () => finish(null));
            });
            const majorInput = modal.querySelector('input[name="majorTitle"]');
            const stageInput = modal.querySelector('input[name="stageTitle"]');
            const idPreview = modal.querySelector('[data-game-dungeon-id-preview]');
            const updateIdPreview = () => {
                const majorId = gameDungeonSlug(majorInput.value, 'major');
                const stageId = gameDungeonSlug(stageInput.value, 'stage');
                idPreview.textContent = `游戏关卡标识：${majorId} / ${stageId}；题包名：${stageInput.value.trim() || '小关卡名称'}`;
            };
            [majorInput, stageInput].forEach((field) => {
                field.addEventListener('input', updateIdPreview);
                field.addEventListener('change', updateIdPreview);
            });
            updateIdPreview();
            modal.querySelector('form').addEventListener('submit', (event) => {
                event.preventDefault();
                const form = new FormData(event.currentTarget);
                const majorTitle = String(form.get('majorTitle') || '').trim();
                const stageTitle = String(form.get('stageTitle') || '').trim();
                if (!majorTitle || !stageTitle) {
                    if (window.showToast) window.showToast('大关卡和小关卡名称都不能为空', 'warning');
                    return;
                }
                finish({
                    packageName: stageTitle,
                    majorTitle,
                    stageTitle,
                    chapterId: gameDungeonSlug(majorTitle, 'major'),
                    dungeonId: gameDungeonSlug(stageTitle, 'stage')
                });
            });
            const firstInput = modal.querySelector('input[name="majorTitle"]');
            if (window.MathBankModal && typeof window.MathBankModal.open === 'function') {
                window.MathBankModal.open(modal, {
                    onEscape: () => finish(null),
                    initialFocus: 'input[name="majorTitle"]'
                });
            } else if (firstInput) {
                firstInput.focus();
            }
        });
    }

    function buildHandoutContentBlocks() {
        const meta = window.PaperStore.meta || {};
        if (meta.paper_type !== 'handout') return [];
        const blocks = JSON.parse(JSON.stringify(Array.isArray(meta.content_blocks) ? meta.content_blocks : []));
        const groups = new Map();
        blocks.forEach(block => {
            if (block.type === 'questions') {
                block.question_ids = [];
                groups.set(block.parent_id || '', block);
            }
        });
        window.PaperStore.cart.forEach(item => {
            const parentId = item.parent_id || '';
            let group = groups.get(parentId);
            if (!group) {
                group = { id: `questions-${parentId || 'root'}`, type: 'questions', parent_id: parentId, question_ids: [] };
                const parentIndex = parentId ? blocks.findIndex(block => block.id === parentId) : -1;
                blocks.splice(parentIndex >= 0 ? parentIndex + 1 : 0, 0, group);
                groups.set(parentId, group);
            }
            group.question_ids.push(parseInt(item.id, 10));
        });
        return blocks;
    }

    function parseLessonAdviceSections(advice) {
        const titles = ['本节课的学习目标', '本节课的重点与难点', 'AI建议的上课流程'];
        const sections = titles.map(title => ({ title, lines: [] }));
        let activeIndex = -1;
        String(advice || '').split(/\r?\n/).forEach(line => {
            const heading = line.trim().replace(/^\d+[.、]\s*/, '');
            const index = titles.indexOf(heading);
            if (index >= 0) {
                activeIndex = index;
            } else if (activeIndex >= 0) {
                sections[activeIndex].lines.push(line);
            }
        });
        const populated = sections
            .map(section => ({ title: section.title, content: section.lines.join('\n').trim() }))
            .filter(section => section.content);
        return populated.length === titles.length
            ? populated
            : [{ title: 'AI备课建议', content: String(advice || '').trim() }];
    }

    // 模块七左栏「组卷导出」按钮 → 模块二：按作业原顺序把这批题载入组卷工作台，
    // 老师可以拖动重新排序、换题，再重新导出成新的作业/试卷。
    // 交接走 sessionStorage（跨页一次有效），不在 URL 里带题号，刷新页面不会二次覆盖卷面。
    window.openHomeworkInPaper = function (payload) {
        const data = payload && typeof payload === 'object' ? payload : {};
        const rawItems = Array.isArray(data.items) ? data.items : [];
        const items = rawItems.map(item => {
            const source = item && typeof item === 'object' ? item : { id: item };
            return {
                id: parseInt(source.id, 10) || 0,
                score: parseInt(source.score, 10) || 5
            };
        }).filter(item => item.id > 0);
        if (!items.length) {
            if (window.showToast) window.showToast('这份作业的题目都不可用了，无法载入模块二。', 'error');
            return false;
        }

        window.PaperStore.cart = items.map(item => ({
            id: item.id,
            score: item.score,
            parent_id: '',
            show_source: true
        }));
        window.PaperStore.questionsMap = {};
        window.PaperStore.answerCache = Object.create(null);
        window.PaperStore.expandedAnswerIds.clear();
        window.PaperStore.answerLoadingIds.clear();
        window.PaperStore.answerErrors = Object.create(null);
        // 只留这批题：清掉上次的关键词/知识点/难度筛选，默认停在「已选试题」，
        // 免得老师进了模块二却看不到刚从作业里带进来的题。
        Object.assign(window.PaperStore.filters, {
            compulsory: '', chapter: '', knowledge: '', knowledgeIds: [], knowledgeMatch: 'any',
            k12NodeIds: [], question_type: '', difficulty: '', difficulty_scope: 'exact', keyword: '',
            has_image: false, only_cart: false, tab: 'selected'
        });
        window.PaperStore.streamPagination.all.page = 1;
        window.PaperStore.streamPagination.selected.page = 1;
        const title = String(data.title || '').trim() || '重新编辑的作业';
        window.PaperStore.meta = Object.assign({}, window.PaperStore.meta, {
            title,
            subtitle: String(data.subtitle || '').trim(),
            // 作业是从「组卷」导出的，回到同一套试卷版式；讲义分组/内容块不带过来。
            paper_type: 'exam_19',
            section_order: [],
            content_blocks_version: 1,
            content_blocks: [],
            active_module_id: '',
            insert_cursor: null,
            show_notice: true,
            show_secret: true
        });
        saveCartToStorage();
        saveMetaToStorage();
        updateCartBadges();

        if (typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('paper', '模块二：组卷排版工作台');
        }
        if (window.showToast) {
            window.showToast(`已把「${title}」的 ${items.length} 道题载入模块二，可拖动排序或换题后重新导出。`, 'success');
        }
        return true;
    };

    window.openLessonPlanningBrief = function (payload) {
        const input = payload && typeof payload === 'object' ? payload : {};
        const studentName = String(input.studentName || '').trim();
        const lessonContent = String(input.lessonContent || '').trim();
        const advice = String(input.advice || '').trim();
        if (!advice) {
            if (window.showToast) window.showToast('请先填写或生成备课建议', 'warning');
            return;
        }

        const now = Date.now();
        const sections = parseLessonAdviceSections(advice);
        const contentBlocks = [];
        sections.forEach((section, index) => {
            const titleId = `lesson-plan-title-${now}-${index}`;
            contentBlocks.push({
                id: titleId,
                type: 'title',
                title: section.title,
                style: 'line',
                page_break: false
            });
            contentBlocks.push({
                id: `lesson-plan-text-${now}-${index}`,
                type: 'text',
                parent_id: titleId,
                content: section.content,
                font_family: 'Microsoft YaHei',
                font_size: 12,
                bold: false,
                italic: false,
                color: '#222222',
                align: 'left'
            });
        });

        window.PaperStore.cart = [];
        window.PaperStore.questionsMap = {};
        window.PaperStore.answerCache = Object.create(null);
        window.PaperStore.expandedAnswerIds.clear();
        window.PaperStore.answerLoadingIds.clear();
        window.PaperStore.answerErrors = Object.create(null);
        Object.assign(window.PaperStore.filters, {
            compulsory: '', chapter: '', knowledge: '', knowledgeIds: [], knowledgeMatch: 'any',
            k12NodeIds: [], question_type: '', difficulty: '', difficulty_scope: 'exact', keyword: '', has_image: false, only_cart: false, tab: 'all'
        });
        window.PaperStore.streamPagination.all.page = 1;
        window.PaperStore.streamPagination.selected.page = 1;
        window.PaperStore.meta = {
            title: studentName ? `${studentName} 下节课备课` : '下节课备课',
            subtitle: lessonContent,
            paper_type: 'handout',
            section_order: [],
            content_blocks_version: 1,
            content_blocks: contentBlocks,
            active_module_id: contentBlocks[0]?.id || '',
            insert_cursor: { block_id: '', position: 'end', question_id: 0 },
            solution_space_default: '7.0',
            show_notice: false,
            show_secret: false
        };
        saveCartToStorage();
        saveMetaToStorage();
        updateCartBadges();

        if (typeof window.selectWorkspace === 'function') {
            window.selectWorkspace('paper', '模块二：组卷排版工作台');
        }
        renderPart2FilterSection();
        window.renderPaperCanvas();
        if (window.showToast) window.showToast('已清空组卷内容并载入备课建议', 'success');
    };

    function readGameDungeonExportReport(response, requestedCount) {
        const rejectedHeader = String(
            response.headers.get('X-MathBank-Game-Export-Rejected') || ''
        ).trim();
        const rejected = rejectedHeader ? rejectedHeader.split(',').map((entry) => {
            const [rawPosition, rawSequence, rawQuestionId] = entry.split(':');
            return {
                position: Number(rawPosition) || null,
                seqNum: Number(rawSequence) || null,
                questionId: Number(rawQuestionId) || null
            };
        }).filter((item) => item.questionId) : [];
        const requested = Number(response.headers.get(
            'X-MathBank-Game-Export-Requested-Count'
        )) || Number(requestedCount) || 0;
        const included = Number(response.headers.get(
            'X-MathBank-Game-Export-Included-Count'
        )) || Math.max(0, requested - rejected.length);
        return { requested, included, rejected };
    }

    function notifyGameDungeonExport(filename, report) {
        const summary = `游戏副本题库《${filename}》导出成功：包含 ${report.included} 道题`;
        if (!report.rejected.length) {
            if (window.showToast) window.showToast(summary, 'success');
            return;
        }

        const skipped = report.rejected.map((item) => (
            `${item.position ? `本次第 ${item.position} 题，` : ''}`
            + (item.seqNum ? `题库编号 #${item.seqNum}，` : '')
            + `原题 ID ${item.questionId}`
        ));
        if (window.showToast) {
            window.showToast(`${summary}，另跳过 ${skipped.length} 道不合格题。`, 'success');
        }
        if (typeof window.alert === 'function') {
            window.alert(
                `${summary}。以下题目未写入 JSON：\n\n${skipped.join('\n')}`
            );
        }
    }

    window.exportPaperGameDungeon = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0) {
            if (window.showToast) window.showToast('卷面为空，无法导出游戏副本题库', 'warning');
            return;
        }
        const actionKey = 'game-dungeon';
        if (!beginPaperAction(actionKey, '导出游戏副本题库')) return;
        const expectedCartSignature = getPaperCartSignature();
        try {
            const settings = await openGameDungeonExportSettings();
            if (!settings) return;
            if (!await ensurePaperCartReady('导出游戏副本题库', expectedCartSignature)) return;
            if (!isPaperCartSnapshotCurrent(expectedCartSignature, '导出游戏副本题库')) return;
            const exportQuestions = buildCartQuestionsPayload();
            if (shouldWarnGameDungeonQuestionCount(exportQuestions.length)
                    && !window.confirm(`当前题包有 ${exportQuestions.length} 道题，标准题量为 50 道。仍要继续导出吗？`)) {
                return;
            }
            const payload = {
                dungeon_id: settings.dungeonId,
                chapter_id: settings.chapterId,
                chapter_title: settings.majorTitle,
                major_dungeon_title: settings.majorTitle,
                major_dungeon_id: settings.chapterId,
                stage_title: settings.stageTitle,
                title: settings.stageTitle,
                subtitle: settings.majorTitle,
                node_id: `${settings.chapterId}-${settings.dungeonId}`,
                node_title: settings.stageTitle,
                paper_type: window.PaperStore.meta.paper_type,
                questions: exportQuestions
            };
            const res = await fetch('/api/paper/export/game-dungeon', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            if (!res.ok) {
                let message = '游戏副本题库导出失败';
                try {
                    const errorData = await res.json();
                    message = errorData.message || message;
                } catch (error) { }
                if (window.showToast) window.showToast(message, 'error');
                return;
            }

            const exportReport = readGameDungeonExportReport(res, exportQuestions.length);
            const blob = await res.blob();
            const safeName = settings.packageName.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').replace(/[ .]+$/g, '') || 'mathbank-game-dungeon';
            const filename = `${safeName}.json`;
            if (typeof window.showSaveFilePicker === 'function') {
                try {
                    const handle = await window.showSaveFilePicker({
                        suggestedName: filename,
                        types: [{ description: 'JSON question bank', accept: { 'application/json': ['.json'] } }]
                    });
                    const writable = await handle.createWritable();
                    await writable.write(blob);
                    await writable.close();
                    notifyGameDungeonExport(filename, exportReport);
                    return;
                } catch (error) {
                    if (error && error.name === 'AbortError') return;
                }
            }
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = filename;
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 0);
            notifyGameDungeonExport(filename, exportReport);
        } catch (error) {
            if (window.showToast) window.showToast(`游戏副本题库导出失败：${error.message || '请求异常'}`, 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    window.savePaperToDb = async function () {
        const cart = window.PaperStore.cart;
        if (cart.length === 0 && window.PaperStore.meta.paper_type !== 'handout') {
            if (window.showToast) window.showToast('卷面为空，无法保存试卷', 'warning');
            return;
        }
        const actionKey = 'save';
        if (!beginPaperAction(actionKey, '保存试卷')) return;
        const expectedCartSignature = getPaperCartSignature();

        try {
            if (!await ensurePaperCartReady('保存试卷', expectedCartSignature)) return;
            const payload = {
                title: window.PaperStore.meta.title,
                subtitle: window.PaperStore.meta.subtitle,
                paper_type: window.PaperStore.meta.paper_type,
                section_order: normalizeSectionOrder(window.PaperStore.meta.section_order),
                content_blocks: buildHandoutContentBlocks(),
                show_notice: window.PaperStore.meta.show_notice !== false,
                show_secret: window.PaperStore.meta.show_secret !== false,
                questions: cart.map(item => ({
                    ...item,
                    show_source: isPaperQuestionSourceVisible(item)
                }))
            };

            const res = await fetch('/api/paper/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('试卷已保存到数据库，题目引用次数已自动更新！', 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '保存失败', 'error');
            }
        } catch (e) {
            if (window.showToast) window.showToast('保存试卷请求异常', 'error');
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // ----------------- Saved Papers Archive Library Modal -----------------
    window.closeSavedPapersModal = function () {
        const modal = document.getElementById('savedPapersModal');
        if (!modal) return;
        window.MathBankModal.close(modal);
        modal.remove();
    };

    window.openSavedPapersModal = async function () {
        let modal = document.getElementById('savedPapersModal');
        if (modal) {
            window.MathBankModal.close(modal);
            modal.remove();
        }

        modal = document.createElement('div');
        modal.id = 'savedPapersModal';
        modal.className = 'fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-md flex items-center justify-center p-4 animate-in fade-in duration-200';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'savedPapersModalTitle');
        modal.innerHTML = `
            <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-3xl shadow-2xl w-full max-w-3xl max-h-[85vh] flex flex-col overflow-hidden font-sans">
                <!-- Header -->
                <div class="px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between bg-slate-50/50 dark:bg-slate-800/50">
                    <div class="flex items-center space-x-2.5">
                        <div class="w-9 h-9 rounded-2xl bg-amber-500/10 text-amber-600 dark:text-amber-400 flex items-center justify-center font-bold text-lg">
                            <i class="fa-solid fa-folder-open"></i>
                        </div>
                        <div>
                            <h3 id="savedPapersModalTitle" class="font-bold text-slate-800 dark:text-slate-100 text-base">历史试卷归档库</h3>
                            <p class="text-xs text-slate-400">查看、一键载入还原或删除已保存的历史试卷记录</p>
                        </div>
                    </div>
                    <button type="button" data-modal-close onclick="closeSavedPapersModal()" aria-label="关闭历史试卷归档库" class="w-8 h-8 rounded-full hover:bg-slate-200/60 dark:hover:bg-slate-700 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center justify-center transition-colors">
                        <i class="fa-solid fa-xmark text-sm"></i>
                    </button>
                </div>

                <!-- Body (Scrollable List) -->
                <div class="p-6 overflow-y-auto flex-1 space-y-3" id="savedPapersListContainer">
                    <div class="text-center py-12 text-slate-400 font-sans text-xs">
                        <i class="fa-solid fa-spinner fa-spin text-xl text-brand-500 mb-2 block"></i>
                        正在获取历史试卷列表...
                    </div>
                </div>

                <!-- Footer -->
                <div class="px-6 py-3.5 border-t border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/50 flex items-center justify-between text-xs text-slate-400">
                    <span>共保存 <strong id="savedPaperTotalCount" class="text-slate-700 dark:text-slate-200">0</strong> 份历史试卷</span>
                    <button type="button" onclick="closeSavedPapersModal()" class="px-4 py-1.5 rounded-xl bg-slate-200 text-slate-700 hover:bg-slate-300 font-medium transition-colors dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700">
                        关闭窗口
                    </button>
                </div>
            </div>
        `;
        document.body.appendChild(modal);
        window.MathBankModal.open(modal, { onEscape: window.closeSavedPapersModal });

        try {
            const res = await fetch('/api/papers');
            const data = await res.json();
            const container = document.getElementById('savedPapersListContainer');
            const countEl = document.getElementById('savedPaperTotalCount');

            if (data.status === 'success' && data.data) {
                const papers = data.data;
                if (countEl) countEl.textContent = papers.length;

                if (papers.length === 0) {
                    container.innerHTML = `
                        <div class="text-center py-16">
                            <div class="w-14 h-14 mx-auto rounded-3xl bg-slate-100 dark:bg-slate-800 text-slate-300 dark:text-slate-600 flex items-center justify-center text-2xl mb-3">
                                <i class="fa-solid fa-box-open"></i>
                            </div>
                            <p class="text-sm font-semibold text-slate-500 dark:text-slate-400">暂无保存的历史试卷</p>
                            <p class="text-xs text-slate-400 mt-1">在组卷工作台中挑选题目后点击“保存试卷”即可归档在此处</p>
                        </div>
                    `;
                    return;
                }

                const paperTypeMap = {
                    'exam_19': { label: '19题高考卷', color: 'bg-indigo-50 text-indigo-600 border-indigo-200 dark:bg-indigo-950/40 dark:border-indigo-800 dark:text-indigo-300' },
                    'exam': { label: '常规试卷', color: 'bg-emerald-50 text-emerald-600 border-emerald-200 dark:bg-emerald-950/40 dark:border-emerald-800 dark:text-emerald-300' },
                    'quiz': { label: '日常小练', color: 'bg-amber-50 text-amber-600 border-amber-200 dark:bg-amber-950/40 dark:border-amber-800 dark:text-amber-300' },
                    'handout': { label: '讲义/教案', color: 'bg-rose-50 text-rose-600 border-rose-200 dark:bg-rose-950/40 dark:border-rose-800 dark:text-rose-300' }
                };

                container.innerHTML = papers.map(p => {
                    const typeInfo = paperTypeMap[p.paper_type] || { label: '试卷', color: 'bg-slate-100 text-slate-600' };
                    const dateStr = p.created_at ? new Date(p.created_at).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '未知时间';

                    return `
                        <div class="bg-slate-50/70 dark:bg-slate-800/40 border border-slate-200/80 dark:border-slate-700/60 rounded-2xl p-4 flex items-center justify-between hover:border-brand-200 dark:hover:border-brand-600 hover:shadow-md transition-all group">
                            <div class="flex-1 min-w-0 pr-4">
                                <div class="flex items-center space-x-2 mb-1">
                                    <span class="inline-flex items-center text-[10px] font-semibold px-2 py-0.5 rounded-full border ${typeInfo.color}">
                                        ${typeInfo.label}
                                    </span>
                                    <h4 class="font-bold text-slate-800 dark:text-slate-100 text-sm truncate group-hover:text-brand-600 transition-colors">${escapeHtml(p.title)}</h4>
                                </div>
                                <div class="flex items-center space-x-4 text-xs text-slate-400">
                                    <span><i class="fa-solid fa-calculator text-[10px] mr-1 text-slate-400"></i>总分: <strong class="text-slate-600 dark:text-slate-300">${p.total_score}分</strong></span>
                                    <span><i class="fa-solid fa-list-check text-[10px] mr-1 text-slate-400"></i>题目数: <strong class="text-slate-600 dark:text-slate-300">${p.question_count}题</strong></span>
                                    <span><i class="fa-regular fa-clock text-[10px] mr-1 text-slate-400"></i>${dateStr}</span>
                                </div>
                                ${p.subtitle ? `<p class="text-xs text-slate-400 mt-1 truncate italic">备注: ${escapeHtml(p.subtitle)}</p>` : ''}
                            </div>
                            <div class="flex items-center space-x-2 shrink-0">
                                <button onclick="loadSavedPaper(${p.id})" class="px-3 py-1.5 rounded-xl bg-brand-500 hover:bg-brand-600 active:scale-95 text-white text-xs font-semibold shadow-sm transition-all flex items-center space-x-1" title="载入试卷至工作台">
                                    <i class="fa-solid fa-arrow-right-to-bracket text-[11px]"></i>
                                    <span>载入试卷</span>
                                </button>
                                <button onclick="quickExportPaperPdf(${p.id})" class="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 active:scale-95 text-white text-xs font-semibold shadow-sm transition-all flex items-center space-x-1" title="快速编译 PDF">
                                    <i class="fa-solid fa-file-pdf text-[11px]"></i>
                                    <span>PDF</span>
                                </button>
                                <button onclick="deleteSavedPaper(${p.id})" class="p-1.5 rounded-xl text-slate-400 hover:text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition-colors" title="删除此保存试卷">
                                    <i class="fa-solid fa-trash-can text-xs"></i>
                                </button>
                            </div>
                        </div>
                    `;
                }).join('');
            }
        } catch (e) {
            console.error(e);
            const container = document.getElementById('savedPapersListContainer');
            if (container) {
                container.innerHTML = `<div class="text-center py-12 text-rose-500 text-xs">加载历史试卷失败: ${escapeHtml(e.message)}</div>`;
            }
        }
    };

    window.loadSavedPaper = async function (paperId) {
        try {
            if (window.showToast) window.showToast('正在载入试卷数据...', 'info');

            const res = await fetch(`/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;

                // Update metadata
                window.PaperStore.meta.title = paper.title || '未命名试卷';
                window.PaperStore.meta.subtitle = paper.subtitle || '';
                window.PaperStore.meta.paper_type = paper.paper_type || 'exam';
                window.PaperStore.meta.section_order = normalizeSectionOrder(paper.section_order);
                window.PaperStore.meta.show_notice = paper.show_notice !== false;
                window.PaperStore.meta.show_secret = paper.show_secret !== false;
                window.PaperStore.meta.content_blocks_version = paper.content_blocks_version || 1;
                window.PaperStore.meta.content_blocks = Array.isArray(paper.content_blocks) ? paper.content_blocks : [];
                // 插入指针不是卷面内容：载入历史试卷后回到文档末尾。
                window.PaperStore.meta.insert_cursor = null;

                // Rebuild cart & questionsMap
                window.PaperStore.cart = [];
                const sourceVisibility = paper.question_source_visibility && typeof paper.question_source_visibility === 'object'
                    ? paper.question_source_visibility
                    : {};
                if (paper.questions && paper.questions.length > 0) {
                    paper.questions.forEach(item => {
                        const qObj = item.question;
                        window.PaperStore.questionsMap[qObj.id] = qObj;
                        const parent = (window.PaperStore.meta.content_blocks || []).find(block => block.type === 'questions' && (block.question_ids || []).includes(qObj.id));
                        const savedVisibility = Object.prototype.hasOwnProperty.call(sourceVisibility, String(qObj.id))
                            ? sourceVisibility[String(qObj.id)]
                            : undefined;
                        window.PaperStore.cart.push({
                            id: qObj.id,
                            score: item.score || 5,
                            parent_id: parent ? (parent.parent_id || '') : '',
                            show_source: typeof item.show_source === 'boolean'
                                ? item.show_source
                                : (savedVisibility !== false)
                        });
                    });
                }
                window.PaperStore.streamPagination.selected.page = 1;
                window.PaperStore.cartQuestionLoad = {
                    loading: false,
                    error: '',
                    missingIds: [],
                    confirmedMissingIds: [],
                    failedIds: []
                };
                saveCartToStorage();
                saveMetaToStorage();

                // Close through the shared manager so background inert/aria state is restored.
                window.closeSavedPapersModal();

                // Re-render UI
                if (typeof window.renderPaperWorkspace === 'function') {
                    await window.renderPaperWorkspace();
                }
                if (window.showToast) window.showToast(`已成功载入试卷: 《${paper.title}》`, 'success');
            } else {
                if (window.showToast) window.showToast(data.message || '载入试卷失败', 'error');
            }
        } catch (e) {
            console.error('Load paper failed:', e);
            if (window.showToast) window.showToast('载入试卷请求失败', 'error');
        }
    };

    window.deleteSavedPaper = async function (paperId) {
        if (!confirm('确定要删除这份历史试卷记录吗？（不会影响题库中的题目数据）')) return;

        try {
            const res = await fetch(`/api/papers/${paperId}`, { method: 'DELETE' });
            const data = await res.json();
            if (data.status === 'success') {
                if (window.showToast) window.showToast('历史试卷已删除', 'success');
                window.openSavedPapersModal();
            } else {
                if (window.showToast) window.showToast(data.message || '删除失败', 'error');
            }
        } catch (e) {
            console.error('Delete paper failed:', e);
            if (window.showToast) window.showToast('删除试卷请求失败', 'error');
        }
    };

    window.quickExportPaperPdf = async function (paperId) {
        const actionKey = `saved-pdf:${paperId}`;
        if (!beginPaperAction(actionKey, '导出历史试卷 PDF')) return;
        try {
            const res = await fetch(`/api/papers/${paperId}`);
            const data = await res.json();
            if (data.status === 'success' && data.data) {
                const paper = data.data;
                const cartQuestions = (paper.questions || []).map(item => ({
                    id: item.id,
                    score: item.score,
                    figure_align: getQuestionFigAlign(item.question),
                    figure_align_custom: Boolean(item.question.figure_align_custom || item.question.custom_figure_align),
                    figure_size: getQuestionFigSize(item.question),
                    show_source: item.show_source !== false
                }));

                const tab = window.open('', '_blank');
                setPdfTabLoadingState(tab, '📄 试卷 PDF 编译中', '📄', `正在在线静默编译《${paper.title}》高清 PDF...`);

                const pdfRes = await fetch('/api/paper/export/pdf', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        title: paper.title,
                        subtitle: paper.subtitle,
                        paper_type: paper.paper_type,
                        section_order: normalizeSectionOrder(paper.section_order),
                        content_blocks: Array.isArray(paper.content_blocks) ? paper.content_blocks : [],
                        target: 'paper',
                        questions: cartQuestions
                    })
                });

                if (pdfRes.ok && pdfRes.headers.get('content-type')?.includes('application/pdf')) {
                    const blob = await pdfRes.blob();
                    const url = URL.createObjectURL(blob);
                    if (tab && !tab.closed) {
                        tab.location.href = url;
                    }
                } else {
                    let errorData = {};
                    try { errorData = await pdfRes.json(); } catch (e) {}
                    if (tab && !tab.closed) {
                        setPdfTabErrorState(tab, '试卷 PDF 编译失败', errorData.diagnostic, errorData.message || '编译 PDF 失败');
                    }
                    if (window.showToast) window.showToast(errorData.message || '编译 PDF 失败', 'error');
                }
            }
        } catch (e) {
            console.error('Quick export PDF failed:', e);
        } finally {
            finishPaperAction(actionKey);
        }
    };

    // Dynamic Helper utilities
    function escapeHtml(str) {
        return window.MathBankSafe.escapeText(str);
    }

    function isWrittenQuestionType(type) {
        return !['single_choice', 'multi_choice', 'fill_in_blank'].includes(type || 'single_choice');
    }

    function normalizeSectionOrder(value) {
        return Array.isArray(value) ? [...new Set(value.filter(type => typeof type === 'string' && type.length > 0))] : [];
    }

    function getPaperTypeOrder(presentTypes, paperType, sectionOrder = []) {
        const order = ['single_choice', 'multi_choice', 'fill_in_blank', 'detailed_answer'];
        if (paperType === 'exam_19') return order;
        const configured = window.systemMetadata && Array.isArray(window.systemMetadata.question_types)
            ? window.systemMetadata.question_types : [];
        configured.forEach(item => {
            if (item && typeof item.value === 'string' && presentTypes.includes(item.value) && !order.includes(item.value)) {
                order.push(item.value);
            }
        });
        presentTypes.forEach(type => {
            if (!order.includes(type)) order.push(type);
        });
        const preferred = normalizeSectionOrder(sectionOrder);
        return preferred.concat(order.filter(type => !preferred.includes(type)));
    }

    function getQuestionTypeCn(type) {
        if (!type) return '题目';
        if (window.systemMetadata && Array.isArray(window.systemMetadata.question_types)) {
            const found = window.systemMetadata.question_types.find(t => t && t.value === type && typeof t.label === 'string' && t.label.trim());
            if (found) return found.label;
        }
        const map = {
            single_choice: '单选题',
            multi_choice: '多选题',
            fill_in_blank: '填空题',
            detailed_answer: '解答题'
        };
        return Object.prototype.hasOwnProperty.call(map, type) ? map[type] : type;
    }

    function getDifficultyBadge(diff) {
        if (!diff) return '';
        let label = diff;
        let colorClass = '';
        const legacyLabels = {
            basic: '旧标签：基础（待重评）',
            medium: '旧标签：中等（待重评）',
            advanced: '旧标签：压轴（待重评）'
        };
        if (legacyLabels[diff]) {
            label = legacyLabels[diff];
        } else if (window.systemMetadata && Array.isArray(window.systemMetadata.difficulties)) {
            const found = window.systemMetadata.difficulties.find(d => d.value === diff);
            if (found) {
                label = found.label;
            }
        } else {
            const fallbackMap = {
                level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难'
            };
            label = fallbackMap[diff] || diff;
        }

        // Module 3 uses the compact badge palette from the paper question cards.
        // Keep this local so the editor/sidebar difficulty colors remain unchanged.
        const part3DifficultyColors = {
            level_1: 'bg-emerald-100 text-emerald-700 border border-emerald-200/80 dark:bg-emerald-900/70 dark:text-emerald-200 dark:border-emerald-500/30',
            level_2: 'bg-teal-100 text-teal-700 border border-teal-200/80 dark:bg-teal-900/70 dark:text-teal-200 dark:border-teal-500/30',
            level_3: 'bg-sky-100 text-sky-700 border border-sky-200/80 dark:bg-sky-900/70 dark:text-sky-200 dark:border-sky-500/30',
            level_4: 'bg-amber-100 text-amber-700 border border-amber-200/80 dark:bg-amber-900/70 dark:text-amber-200 dark:border-amber-500/30',
            level_5: 'bg-rose-100 text-rose-700 border border-rose-200/80 dark:bg-rose-900/70 dark:text-rose-200 dark:border-rose-500/30',
            basic: 'bg-amber-100 text-amber-700 border border-amber-200/80 dark:bg-amber-900/70 dark:text-amber-200 dark:border-amber-500/30',
            medium: 'bg-amber-100 text-amber-700 border border-amber-200/80 dark:bg-amber-900/70 dark:text-amber-200 dark:border-amber-500/30',
            advanced: 'bg-amber-100 text-amber-700 border border-amber-200/80 dark:bg-amber-900/70 dark:text-amber-200 dark:border-amber-500/30'
        };
        colorClass = part3DifficultyColors[diff] || 'bg-slate-100 text-slate-600 border border-slate-200/80 dark:bg-slate-700/70 dark:text-slate-300 dark:border-slate-600/60';

        const cleanLabel = String(label || '').replace(/[\u2700-\u27BF]|[\uE000-\uF8FF]|\uD83C[\uDC00-\uDFFF]|\uD83D[\uDC00-\uDFFF]|[\u2011-\u26FF]|\uD83E[\uDD00-\uDFFF]/g, '').trim();
        colorClass = window.MathBankSafe.safeClassList(colorClass, 'text-slate-600 bg-slate-100 border border-slate-200/60');
        return `<span class="px-2 py-0.5 rounded-lg text-xs font-semibold ${colorClass}">${escapeHtml(cleanLabel)}</span>`;
    }

    const figureLayoutWrites = Object.create(null);
    const figureLayoutMutationRevision = Object.create(null);
    const FIGURE_LAYOUT_TIMEOUT_MS = 10000;

    function persistedFigureAlign(q) {
        const value = String(q && q.figure_align || 'right');
        return ['right', 'bottom_left', 'center', 'bottom_right'].includes(value) ? value : 'right';
    }

    function snapshotFigureLayoutsForBankFetch() {
        const revisions = { ...figureLayoutMutationRevision };
        const pending = Object.create(null);
        Object.keys(figureLayoutWrites).forEach(key => {
            const state = figureLayoutWrites[key];
            const q = window.PaperStore.questionsMap[key];
            if (!state || state.pending <= 0 || !q) return;
            pending[key] = {
                figure_align: persistedFigureAlign(q),
                custom_figure_align: q.custom_figure_align,
                figure_align_custom: Boolean(q.figure_align_custom),
                figure_size: getQuestionFigSize(q)
            };
        });
        return { revisions, pending };
    }

    function preserveNewerFigureLayout(question, snapshot) {
        const qid = parseInt(question && question.id, 10);
        if (!qid || !snapshot) return;
        const revisionChanged = (figureLayoutMutationRevision[qid] || 0)
            !== (snapshot.revisions[qid] || 0);
        const pendingLayout = snapshot.pending[qid];
        if (!revisionChanged && !pendingLayout) return;
        const current = window.PaperStore.questionsMap[qid];
        const source = current || pendingLayout;
        if (!source) return;
        question.figure_align = persistedFigureAlign(source);
        question.custom_figure_align = source.custom_figure_align;
        question.figure_align_custom = Boolean(source.figure_align_custom || source.custom_figure_align);
        question.figure_size = getQuestionFigSize(source);
    }

    function getFigureLayoutWriteState(qid, q) {
        if (!figureLayoutWrites[qid]) {
            figureLayoutWrites[qid] = {
                revision: 0,
                pending: 0,
                tail: Promise.resolve(),
                settled: Promise.resolve(),
                confirmed: {
                    figure_align: persistedFigureAlign(q),
                    custom_figure_align: q.custom_figure_align,
                    figure_align_custom: Boolean(q.figure_align_custom),
                    figure_size: getQuestionFigSize(q)
                }
            };
        }
        return figureLayoutWrites[qid];
    }

    window.waitForFigureLayoutWrite = async function(qid) {
        const normalizedId = parseInt(qid, 10);
        if (!normalizedId) return;
        const deadline = Date.now() + FIGURE_LAYOUT_TIMEOUT_MS + 1000;
        while (true) {
            const state = figureLayoutWrites[normalizedId];
            if (!state || state.pending <= 0) return;
            const observed = state.settled;
            const remaining = Math.max(0, deadline - Date.now());
            if (!remaining) return;
            await Promise.race([
                observed.catch(() => undefined),
                new Promise(resolve => setTimeout(resolve, remaining))
            ]);
            const latest = figureLayoutWrites[normalizedId];
            if (!latest || latest.pending <= 0) return;
            if (Date.now() >= deadline) return;
        }
    };

    window.hasPendingFigureLayoutWrite = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const state = normalizedId ? figureLayoutWrites[normalizedId] : null;
        return Boolean(state && state.pending > 0);
    };

    window.getFigureLayoutMutationRevision = function(qid) {
        const normalizedId = parseInt(qid, 10);
        return normalizedId ? (figureLayoutMutationRevision[normalizedId] || 0) : 0;
    };

    window.getCurrentQuestionFigureLayout = function(qid) {
        const normalizedId = parseInt(qid, 10);
        const question = normalizedId ? window.PaperStore.questionsMap[normalizedId] : null;
        return question ? {
            figure_align: persistedFigureAlign(question),
            figure_align_custom: Boolean(question.figure_align_custom || question.custom_figure_align),
            figure_size: getQuestionFigSize(question)
        } : null;
    };

    function applyQuestionFigureLayout(question, layout) {
        if (!question || !layout) return;
        question.figure_align = persistedFigureAlign(layout);
        question.custom_figure_align = layout.custom_figure_align;
        question.figure_align_custom = Boolean(layout.figure_align_custom || layout.custom_figure_align);
        question.figure_size = normalizeFigureSize(layout.figure_size);
    }

    function rerenderFigureLayoutPreviews() {
        if (typeof window.renderPart3QuestionStream === 'function') {
            window.renderPart3QuestionStream();
        }
        if (typeof window.renderPaperCanvas === 'function') {
            window.renderPaperCanvas();
        }
    }

    function refreshCurrentEditorFigureLayout(qid) {
        if (!window.EditorState || window.EditorState.questionId !== qid) return;
        if (typeof window.renderIllustrationBadges === 'function') {
            window.renderIllustrationBadges();
        }
        const textarea = document.getElementById('editContent');
        if (textarea) textarea.dispatchEvent(new Event('input'));
        if (typeof window.applyEditorFigureLayoutPreview === 'function') {
            window.applyEditorFigureLayoutPreview();
        }
    }

    function syncCurrentEditorFigureLayout(qid, layout, commitBaseline = false, expectedCurrent = null) {
        if (!window.EditorState || window.EditorState.questionId !== qid || !window.FigureLayoutState) {
            return;
        }
        const align = persistedFigureAlign(layout);
        const size = normalizeFigureSize(layout && layout.figure_size);
        const customAlign = Boolean(
            layout && (layout.figure_align_custom || layout.custom_figure_align)
        );
        if (commitBaseline && typeof window.commitEditorFigureLayoutBaseline === 'function') {
            window.commitEditorFigureLayoutBaseline(qid, align, size, customAlign);
        }
        if (expectedCurrent && typeof window.FigureLayoutState.snapshot === 'function') {
            const editorLayout = window.FigureLayoutState.snapshot();
            if (editorLayout.figure_align !== persistedFigureAlign(expectedCurrent)
                    || editorLayout.figure_size !== normalizeFigureSize(expectedCurrent.figure_size)
                    || Boolean(editorLayout.figure_align_custom) !== Boolean(
                        expectedCurrent.figure_align_custom || expectedCurrent.custom_figure_align
                    )) {
                return;
            }
        }
        window.FigureLayoutState.setAlign(align);
        window.FigureLayoutState.setSize(size);
        window.FigureLayoutState.setCustomAlign(customAlign);
        refreshCurrentEditorFigureLayout(qid);
    }

    window.setFigureLayout = function (qid, alignVal, sizeVal) {
        qid = parseInt(qid, 10);
        if (!qid) return;
        const q = window.PaperStore.questionsMap[qid];
        if (!q) return;
        if (typeof window.isQuestionSaveInFlight === 'function' && window.isQuestionSaveInFlight()) {
            if (window.showToast) window.showToast('题目正在保存，请稍候再调整插图排版。', 'info');
            return;
        }

        const allowedAlignments = ['right', 'bottom_left', 'center', 'bottom_right'];
        const nextAlign = allowedAlignments.includes(alignVal) ? alignVal : getQuestionFigAlign(q);
        const nextSize = normalizeFigureSize(sizeVal);
        const writeState = getFigureLayoutWriteState(qid, q);
        const requestSequence = writeState.revision + 1;
        writeState.revision = requestSequence;
        writeState.pending += 1;
        figureLayoutMutationRevision[qid] = (figureLayoutMutationRevision[qid] || 0) + 1;
        const requestedLayout = {
            figure_align: nextAlign,
            custom_figure_align: nextAlign,
            figure_align_custom: true,
            figure_size: nextSize
        };

        // Optimistically update both layout dimensions so position and size never
        // drift apart between the bank card and the A4 canvas.
        applyQuestionFigureLayout(q, requestedLayout);
        syncCurrentEditorFigureLayout(qid, requestedLayout);

        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();
        rerenderFigureLayoutPreviews();

        const formData = new FormData();
        formData.append('figure_align', nextAlign);
        formData.append('figure_size', nextSize);

        const requestPromise = writeState.tail.catch(() => undefined).then(() => {
            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), FIGURE_LAYOUT_TIMEOUT_MS);
            return fetch(
                `/api/questions/${qid}/figure_layout`,
                { method: 'POST', body: formData, signal: controller.signal }
            ).finally(() => clearTimeout(timeoutId));
        }).then(async res => {
            const data = await res.json().catch(() => ({}));
            if (!res.ok || data.status !== 'success') {
                throw new Error(data.detail || data.message || `HTTP ${res.status}`);
            }
            return data;
        });
        writeState.tail = requestPromise;

        writeState.settled = requestPromise.then(data => {
            writeState.confirmed = {
                figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                custom_figure_align: allowedAlignments.includes(data.figure_align) ? data.figure_align : nextAlign,
                figure_align_custom: data.figure_align_custom !== false,
                figure_size: normalizeFigureSize(data.figure_size || nextSize)
            };
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    true
                );
            if (!editorReconciled && typeof window.commitEditorFigureLayoutBaseline === 'function'
                    && window.EditorState && window.EditorState.questionId === qid) {
                window.commitEditorFigureLayoutBaseline(
                    qid,
                    writeState.confirmed.figure_align,
                    writeState.confirmed.figure_size,
                    writeState.confirmed.figure_align_custom
                );
            }
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, true, requestedLayout);
            rerenderFigureLayoutPreviews();
            const alignLabels = {
                'right': '题干右侧',
                'bottom_left': '下方居左',
                'center': '下方居中',
                'bottom_right': '下方居右'
            };
            const seqNum = currentQuestion && currentQuestion.seq_num !== undefined
                ? currentQuestion.seq_num
                : qid;
            if (window.showToast) {
                window.showToast(`已调整题目 #${seqNum} 插图：${alignLabels[writeState.confirmed.figure_align]} · ${FIGURE_SIZE_LABELS[writeState.confirmed.figure_size]}`, 'success');
            }
        })
        .catch(err => {
            if (writeState.revision !== requestSequence) return;
            const currentQuestion = window.PaperStore.questionsMap[qid];
            applyQuestionFigureLayout(currentQuestion, writeState.confirmed);
            const editorReconciled = typeof window.reconcileEditorFigureLayout === 'function'
                && window.reconcileEditorFigureLayout(
                    qid,
                    writeState.confirmed,
                    requestedLayout,
                    false
                );
            if (editorReconciled) refreshCurrentEditorFigureLayout(qid);
            else syncCurrentEditorFigureLayout(qid, writeState.confirmed, false, requestedLayout);
            rerenderFigureLayoutPreviews();
            console.error('Update figure layout failed:', err);
            if (window.showToast) window.showToast(`插图排版保存失败：${err.message}`, 'error');
        })
        .finally(() => {
            writeState.pending = Math.max(0, writeState.pending - 1);
            if (writeState.pending === 0 && writeState.revision === requestSequence) {
                delete figureLayoutWrites[qid];
            }
        });
    };

    window.setFigureAlign = function (qid, alignVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentSize = getQuestionFigSize(q);
        const nextSize = alignVal === 'right' && ['medium', 'large'].includes(currentSize)
            ? 'small'
            : currentSize;
        window.setFigureLayout(qid, alignVal, nextSize);
    };

    window.setFigureSize = function (qid, sizeVal) {
        const q = window.PaperStore.questionsMap[parseInt(qid, 10)] || {};
        const currentAlign = getQuestionFigAlign(q);
        const nextAlign = currentAlign === 'right' && ['medium', 'large'].includes(sizeVal)
            ? 'bottom_right'
            : currentAlign;
        window.setFigureLayout(qid, nextAlign, sizeVal);
    };

    window.showFigureAlignPopover = function (event, qid) {
        event.preventDefault();
        event.stopPropagation();

        qid = parseInt(qid, 10);
        const q = window.PaperStore.questionsMap[qid] || {};
        const currentAlign = getQuestionFigAlign(q);
        const currentSize = getQuestionFigSize(q);

        // Remove existing popover
        const existingPopover = document.getElementById('figureAlignPopoverMenu');
        if (existingPopover) existingPopover.remove();

        const popover = document.createElement('div');
        popover.id = 'figureAlignPopoverMenu';
        popover.setAttribute('role', 'dialog');
        popover.setAttribute('aria-label', '调整插图排版');
        popover.className = 'fixed z-50 w-56 bg-white/95 backdrop-blur-md rounded-2xl border border-slate-200 shadow-xl p-2 font-sans text-xs flex flex-col space-y-1 animate-in fade-in zoom-in-95 duration-150 dark:bg-slate-800 dark:border-slate-700 text-slate-800 dark:text-slate-100';

        // Position popover near mouse cursor
        let left = event.clientX + 5;
        let top = event.clientY + 5;

        // Keep inside viewport bounds
        if (left + 220 > window.innerWidth) left = window.innerWidth - 230;
        if (top + 265 > window.innerHeight) top = window.innerHeight - 275;

        popover.style.left = `${left}px`;
        popover.style.top = `${top}px`;

        popover.innerHTML = `
            <div class="px-2 py-1 text-[11px] font-bold text-slate-400 border-b border-slate-100 dark:border-slate-700 flex items-center justify-between">
                <span><i class="fa-solid fa-sliders text-brand-500 mr-1"></i> 调整插图排版</span>
                <button onclick="document.getElementById('figureAlignPopoverMenu').remove()" aria-label="关闭插图排版" class="text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <button onclick="window.setFigureAlign(${qid}, 'right')" aria-label="插图位置：题干右侧" aria-pressed="${currentAlign === 'right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干右侧 (默认)</span>
                ${currentAlign === 'right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_left')" aria-label="插图位置：题干下方居左" aria-pressed="${currentAlign === 'bottom_left' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_left' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-left text-xs mr-2 text-brand-500"></i> 题干下方居左</span>
                ${currentAlign === 'bottom_left' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'center')" aria-label="插图位置：题干下方居中" aria-pressed="${currentAlign === 'center' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'center' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-center text-xs mr-2 text-brand-500"></i> 题干下方居中</span>
                ${currentAlign === 'center' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <button onclick="window.setFigureAlign(${qid}, 'bottom_right')" aria-label="插图位置：题干下方居右" aria-pressed="${currentAlign === 'bottom_right' ? 'true' : 'false'}" class="w-full text-left px-3 py-1.5 rounded-xl hover:bg-brand-50 hover:text-brand-600 transition-colors flex items-center justify-between ${currentAlign === 'bottom_right' ? 'bg-brand-50 font-bold text-brand-600' : ''}">
                <span><i class="fa-solid fa-align-right text-xs mr-2 text-brand-500"></i> 题干下方居右</span>
                ${currentAlign === 'bottom_right' ? '<i class="fa-solid fa-check text-xs"></i>' : ''}
            </button>
            <div class="mt-1 border-t border-slate-100 px-1 pt-2 dark:border-slate-700">
                <div class="mb-1 flex items-center justify-between px-1 text-[10px] text-slate-400">
                    <span>尺寸</span>
                    <span>${currentAlign === 'right' ? '中/大图自动改为下方居右' : '下方布局生效'}</span>
                </div>
                <div class="flex items-center gap-1">
                    ${FIGURE_SIZE_VALUES.map(size => `
                        <button type="button" onclick="window.setFigureSize(${qid}, '${size}')"
                            class="min-w-0 flex-1 rounded-md border px-1.5 py-1 text-center text-[10px] transition-colors ${currentSize === size ? 'border-brand-200 bg-brand-50 font-bold text-brand-700' : 'border-slate-200 bg-white text-slate-500 hover:border-brand-200 hover:text-brand-600 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300'}"
                            title="${currentAlign === 'right' && ['medium', 'large'].includes(size) ? '为避免挤压题干，将自动改为下方居右' : `插图尺寸：${FIGURE_SIZE_LABELS[size]}`}"
                            aria-label="插图尺寸：${FIGURE_SIZE_LABELS[size]}" aria-pressed="${currentSize === size ? 'true' : 'false'}">${FIGURE_SIZE_LABELS[size]}</button>
                    `).join('')}
                </div>
            </div>
        `;

        document.body.appendChild(popover);

        // Click outside listener
        const closeHandler = function (e) {
            if (!popover.contains(e.target)) {
                popover.remove();
                document.removeEventListener('click', closeHandler);
            }
        };
        setTimeout(() => {
            document.addEventListener('click', closeHandler);
        }, 50);
    };

    function handleFigureAlignImageEvent(event) {
        const image = event.target && event.target.closest
            ? event.target.closest('img[data-figure-align-qid]')
            : null;
        if (!image) return;
        const qid = parseInt(image.dataset.figureAlignQid, 10);
        if (!qid) return;
        event.preventDefault();
        event.stopPropagation();
        window.showFigureAlignPopover(event, qid);
    }

    document.addEventListener('click', handleFigureAlignImageEvent);
    document.addEventListener('contextmenu', handleFigureAlignImageEvent);

    function splitChoiceContentForPaperPreview(raw) {
        const source = String(raw || '');
        const beginMarker = '\\begin{choices}';
        const endMarker = '\\end{choices}';
        const beginIndex = source.indexOf(beginMarker);
        if (beginIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const endIndex = source.indexOf(endMarker, beginIndex + beginMarker.length);
        if (endIndex < 0) {
            return { stemRaw: source, choicesRaw: '' };
        }

        const choicesEnd = endIndex + endMarker.length;
        return {
            stemRaw: `${source.slice(0, beginIndex)}\n${source.slice(choicesEnd)}`.trim(),
            choicesRaw: source.slice(beginIndex, choicesEnd).trim()
        };
    }

    // Init on DOMContentLoaded
    document.addEventListener('DOMContentLoaded', function () {
        loadStateFromStorage();
        updateCartBadges();

        // 模块七「组卷导出」按钮的一次性交接：先载入这份作业的题，
        // 再强制切到组卷工作台；有交接时不再按上次的工作区恢复。
        let openedFromHomework = false;
        try {
            const rawHomeworkHandoff = sessionStorage.getItem('mathbank_paper_from_homework');
            if (rawHomeworkHandoff) {
                sessionStorage.removeItem('mathbank_paper_from_homework');
                const homeworkHandoff = JSON.parse(rawHomeworkHandoff);
                if (typeof window.openHomeworkInPaper === 'function') {
                    openedFromHomework = window.openHomeworkInPaper(homeworkHandoff) === true;
                }
            }
        } catch (error) {
            try {
                sessionStorage.removeItem('mathbank_paper_from_homework');
            } catch (ignored) { }
        }

        // Restore active workspace if same server instance run (page refresh / tab re-open)
        const currentServerId = window.__serverInstanceId || '';
        let savedServerId = '';
        let savedWorkspace = 'bank';
        try {
            savedServerId = localStorage.getItem('mathbank_server_instance_id') || '';
            savedWorkspace = localStorage.getItem('mathbank_active_workspace') || 'bank';
        } catch (e) { }

        if (!openedFromHomework) {
            if (currentServerId && savedServerId === currentServerId) {
                if (savedWorkspace === 'paper') {
                    if (typeof window.selectWorkspace === 'function') {
                        window.selectWorkspace('paper', '模块二：组卷排版工作台');
                    }
                }
            } else {
                // Fresh server startup (.command / .bat re-launch) -> reset to bank studio default
                try {
                    localStorage.setItem('mathbank_active_workspace', 'bank');
                    if (currentServerId) {
                        localStorage.setItem('mathbank_server_instance_id', currentServerId);
                    }
                } catch (e) { }
            }
        }
        document.documentElement.classList.remove('init-ws-paper');

        let lessonPlanHandoff = null;
        try {
            const rawHandoff = sessionStorage.getItem('mathbank_lesson_planning_handoff');
            if (rawHandoff) {
                sessionStorage.removeItem('mathbank_lesson_planning_handoff');
                lessonPlanHandoff = JSON.parse(rawHandoff);
            }
        } catch (e) {
            sessionStorage.removeItem('mathbank_lesson_planning_handoff');
        }
        if (lessonPlanHandoff && typeof window.openLessonPlanningBrief === 'function') {
            window.openLessonPlanningBrief(lessonPlanHandoff);
        }
    });

})();
