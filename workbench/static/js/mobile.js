/* Android/phone layout helpers for the question-bank shell. */
(function () {
    'use strict';

    const phoneQuery = window.matchMedia('(max-width: 768px)');
    const bank = document.getElementById('bankWorkspaceSection');
    const shortWorkspaceNames = {
        bank: '题库研讨',
        paper: '组卷排版',
        students: '学生出题',
        module5: 'AI 出题',
        game: '闯关管理'
    };

    function applyWorkspaceLabel(workspaceId, workspaceName) {
        const label = document.getElementById('currentWorkspaceName');
        if (!label) return;
        if (isPhone() && shortWorkspaceNames[workspaceId]) {
            label.textContent = shortWorkspaceNames[workspaceId];
            label.title = workspaceName || '';
        } else if (workspaceName) {
            label.textContent = workspaceName;
            label.removeAttribute('title');
        }
    }

    function isPhone() {
        return phoneQuery.matches;
    }

    window.setBankMobileView = function (view) {
        if (!bank) return;
        bank.classList.toggle('mobile-editor', view === 'editor');
        if (view === 'list') {
            const editor = document.getElementById('editorSection');
            if (editor) editor.scrollTop = 0;
        } else {
            const editor = document.getElementById('editorSection');
            if (editor) editor.scrollTop = 0;
        }
    };

    window.startNewQuestionOnMobile = function () {
        if (!isPhone()) return;
        if (typeof window.clearEditor === 'function') {
            window.clearEditor();
        }
        window.setBankMobileView('editor');
    };

    if (bank) {
        const list = document.getElementById('questionsList');
        if (list) {
            list.addEventListener('click', function (event) {
                if (!isPhone()) return;
                if (event.target.closest('button, a, input, select, textarea, label')) return;
                const card = event.target.closest('[data-id]');
                if (card) window.setBankMobileView('editor');
            }, true);
        }

        const filterToggle = document.getElementById('mobileFilterToggle');
        const filterBody = document.getElementById('mobileFilterBody');
        const filterIcon = document.getElementById('mobileFilterToggleIcon');
        if (filterToggle && filterBody) {
            filterToggle.addEventListener('click', function () {
                const open = filterBody.classList.toggle('mobile-filters-open');
                filterToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
                if (filterIcon) {
                    filterIcon.style.transform = open ? 'rotate(180deg)' : '';
                }
            });
        }
    }

    // Module-two phone tabs: configure the paper or look at the full-height preview.
    window.setPaperMobileView = function (view) {
        const section = document.getElementById('paperWorkspaceSection');
        if (!section) return;
        section.classList.toggle('paper-preview-mode', view === 'preview');
        document.querySelectorAll('#paperMobileTabs [data-paper-view]').forEach(function (button) {
            const active = button.dataset.paperView === view;
            button.classList.toggle('is-active', active);
            button.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        if (view === 'preview' && typeof window.renderPaperCanvas === 'function') {
            window.renderPaperCanvas();
        }
    };

    document.querySelectorAll('#paperMobileTabs [data-paper-view]').forEach(function (button) {
        button.addEventListener('click', function () {
            window.setPaperMobileView(button.dataset.paperView);
        });
    });

    // Keep desktop behaviour untouched when the viewport grows.
    function syncViewport() {
        if (!bank) return;
        if (!isPhone()) {
            bank.classList.remove('mobile-editor');
            const paper = document.getElementById('paperWorkspaceSection');
            if (paper) paper.classList.remove('paper-preview-mode');
            const students = document.getElementById('studentWorkspaceSection');
            if (students) students.classList.remove('student-mobile-detail');
        }
    }

    // The pinned shell height comes from CSS (svh). If the browser still
    // reports a larger visible area than the layout actually shows — Android
    // Edge/Chrome with a bottom toolbar — shrink the shell to the measured
    // visual viewport so the bottom of the workspace (module-5 iframe,
    // 组卷配置栏) stops hiding under the browser chrome. It only ever shrinks
    // relative to the CSS height, and it ignores the on-screen keyboard, which
    // shrinks the visual viewport far more than browser chrome does.
    function syncAppShellHeight() {
        const main = document.getElementById('appMain');
        if (!main) return;
        if (!isPhone()) {
            main.style.height = '';
            return;
        }
        main.style.height = '';
        const cssHeight = parseFloat(window.getComputedStyle(main).height) || 0;
        const visual = window.visualViewport;
        const innerHeight = window.innerHeight || 0;
        const visible = visual && visual.height
            ? Math.min(innerHeight || Infinity, Math.round(visual.height + (visual.offsetTop || 0)))
            : innerHeight;
        if (!visible) return;
        if (innerHeight && visible < Math.round(innerHeight * 0.8)) return;
        const header = document.querySelector('.app-header');
        const headerHeight = header ? Math.round(header.getBoundingClientRect().height) : 56;
        const target = Math.max(320, visible - headerHeight);
        if (cssHeight && target < cssHeight - 1) {
            main.style.height = target + 'px';
        }
    }
    if (phoneQuery.addEventListener) {
        phoneQuery.addEventListener('change', syncViewport);
    } else if (phoneQuery.addListener) {
        phoneQuery.addListener(syncViewport);
    }

    // Reset module-one to its list view whenever the workspace is opened,
    // and keep the module-two configuration bar compact on phones.
    const previousSelectWorkspace = window.selectWorkspace;
    if (typeof previousSelectWorkspace === 'function') {
        window.selectWorkspace = function (workspaceId, workspaceName) {
            previousSelectWorkspace(workspaceId, workspaceName);
            applyWorkspaceLabel(workspaceId, workspaceName);
            if (workspaceId === 'bank') {
                window.setBankMobileView('list');
            }
            if (workspaceId === 'students' && typeof window.closeStudentMobileDetail === 'function') {
                // Re-opening module three always starts from the student list.
                window.closeStudentMobileDetail();
            }
            if (workspaceId === 'paper' && isPhone()) {
                window.setPaperMobileView('config');
                if (window.PaperStore && !window.PaperStore.isFilterCollapsed
                        && typeof window.togglePaperFilterBar === 'function') {
                    window.togglePaperFilterBar();
                }
            }
        };
    }

    let appShellResizeTimer = 0;
    function scheduleAppShellSync() {
        window.clearTimeout(appShellResizeTimer);
        appShellResizeTimer = window.setTimeout(syncAppShellHeight, 120);
    }
    window.addEventListener('resize', scheduleAppShellSync);
    window.addEventListener('orientationchange', scheduleAppShellSync);
    if (window.visualViewport && window.visualViewport.addEventListener) {
        window.visualViewport.addEventListener('resize', scheduleAppShellSync);
    }
    syncAppShellHeight();

    if (isPhone()) {
        window.setBankMobileView('list');
        applyWorkspaceLabel('bank', '模块一：题库研讨工作台');
    }
})();
