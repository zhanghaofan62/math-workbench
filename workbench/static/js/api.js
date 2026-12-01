        // Shared frontend trust boundary. 实现在 static/js/question-render.js，
        // 与模块二题卡渲染共用同一份（不要在 api.js 再定义一遍）。
        const MathBankSafe = window.QuestionRender.MathBankSafe;
        window.MathBankSafe = MathBankSafe;

        // Normalize FastAPI/Pydantic validation payloads before they reach a
        // toast or Error constructor. Passing an object directly to String()
        // produces the unhelpful "[object Object]" shown by the save flow.
        function formatApiError(value, fallback = '未知错误') {
            if (value instanceof Error) {
                return formatApiError(value.message, fallback);
            }
            if (value === null || value === undefined || value === '') {
                return fallback;
            }
            if (typeof value === 'string') {
                return value;
            }
            if (Array.isArray(value)) {
                const parts = value
                    .map(item => formatApiError(item, ''))
                    .filter(Boolean);
                return parts.length > 0 ? parts.join('；') : fallback;
            }
            if (typeof value === 'object') {
                const location = Array.isArray(value.loc)
                    ? value.loc.filter(Boolean).join(' › ')
                    : '';
                const message = value.msg || value.message || value.detail;
                const normalizedMessage = message && message !== value
                    ? formatApiError(message, '')
                    : '';
                if (location && normalizedMessage) {
                    return `${location}：${normalizedMessage}`;
                }
                if (normalizedMessage) return normalizedMessage;
                try {
                    return JSON.stringify(value);
                } catch (_) {
                    return fallback;
                }
            }
            return String(value);
        }
        window.formatApiError = formatApiError;

        // Safe image previews use one delegated listener rather than interpolated
        // inline handlers containing untrusted URLs.
        document.addEventListener('click', (event) => {
            const image = event.target && event.target.closest
                ? event.target.closest('img[data-safe-image-open]')
                : null;
            if (!image) return;
            const safeUrl = MathBankSafe.safeImageUrl(image.getAttribute('src'));
            if (!safeUrl) return;
            const opened = window.open(safeUrl, '_blank', 'noopener,noreferrer');
            if (opened) opened.opener = null;
        });

        // Shared, build-free dialog accessibility manager. Feature modules keep
        // their visual transitions while this layer owns focus trapping, Escape
        // handling, background isolation and focus restoration.
        const MathBankModal = (() => {
            const dialogStack = [];
            const focusableSelector = [
                'a[href]:not([tabindex="-1"])',
                'button:not([disabled]):not([tabindex="-1"])',
                'input:not([disabled]):not([type="hidden"]):not([tabindex="-1"])',
                'select:not([disabled]):not([tabindex="-1"])',
                'textarea:not([disabled]):not([tabindex="-1"])',
                '[tabindex]:not([tabindex="-1"])',
                '[contenteditable="true"]'
            ].join(',');

            function getFocusable(dialog) {
                return Array.from(dialog.querySelectorAll(focusableSelector)).filter((element) => {
                    return !element.hidden && element.getAttribute('aria-hidden') !== 'true'
                        && element.getClientRects().length > 0;
                });
            }

            function isolateBackground(isIsolated) {
                // The workbench uses document-level scrolling on desktop, so a
                // modal must lock the root scroller as well as inert the page.
                document.documentElement.classList.toggle('modal-scroll-lock', isIsolated);
                ['header', 'main'].forEach((selector) => {
                    const element = document.querySelector(selector);
                    if (!element) return;
                    element.inert = isIsolated;
                    if (isIsolated) {
                        element.setAttribute('aria-hidden', 'true');
                    } else {
                        element.removeAttribute('aria-hidden');
                    }
                });
            }

            function resolveInitialFocusTarget(dialog, options = {}) {
                const requested = options.initialFocus;
                if (requested instanceof Element && dialog.contains(requested)) {
                    return requested;
                }
                if (typeof requested === 'string') {
                    const matched = dialog.querySelector(requested);
                    if (matched) return matched;
                }

                const explicitAutofocus = dialog.querySelector('[autofocus]');
                if (explicitAutofocus) return explicitAutofocus;

                const labelledBy = dialog.getAttribute('aria-labelledby');
                if (labelledBy) {
                    const title = document.getElementById(labelledBy);
                    if (title && dialog.contains(title)) return title;
                }

                return dialog.querySelector('[data-modal-surface], .glass-modal') || dialog;
            }

            function focusDialogContext(dialog, options = {}) {
                dialog.querySelectorAll('[data-modal-initial-focus="true"]').forEach((element) => {
                    element.removeAttribute('data-modal-initial-focus');
                });
                const target = resolveInitialFocusTarget(dialog, options);
                const isInteractiveTarget = target.matches(focusableSelector);
                if (!target.hasAttribute('tabindex') && !isInteractiveTarget) {
                    target.setAttribute('tabindex', '-1');
                }
                if (!isInteractiveTarget) {
                    target.setAttribute('data-modal-initial-focus', 'true');
                }
                target.focus({ preventScroll: true });
            }

            function open(dialog, options = {}) {
                if (!dialog) return;
                const existingIndex = dialogStack.findIndex((entry) => entry.dialog === dialog);
                if (existingIndex !== -1) dialogStack.splice(existingIndex, 1);

                const previousDialog = dialogStack.length > 0 ? dialogStack[dialogStack.length - 1].dialog : null;
                if (previousDialog) previousDialog.setAttribute('aria-hidden', 'true');

                dialog.setAttribute('role', dialog.getAttribute('role') || 'dialog');
                dialog.setAttribute('aria-modal', 'true');
                dialog.setAttribute('aria-hidden', 'false');
                dialogStack.push({
                    dialog,
                    previousFocus: document.activeElement,
                    onEscape: typeof options.onEscape === 'function' ? options.onEscape : null
                });
                isolateBackground(true);

                requestAnimationFrame(() => {
                    focusDialogContext(dialog, options);
                });
            }

            function close(dialog) {
                if (!dialog) return;
                const index = dialogStack.findIndex((entry) => entry.dialog === dialog);
                if (index === -1) {
                    dialog.setAttribute('aria-hidden', 'true');
                    return;
                }

                const [entry] = dialogStack.splice(index, 1);
                dialog.setAttribute('aria-hidden', 'true');
                const currentEntry = dialogStack.length > 0 ? dialogStack[dialogStack.length - 1] : null;
                if (currentEntry) {
                    currentEntry.dialog.setAttribute('aria-hidden', 'false');
                } else {
                    isolateBackground(false);
                }

                requestAnimationFrame(() => {
                    const restoreTarget = entry.previousFocus;
                    if (restoreTarget && restoreTarget.isConnected && typeof restoreTarget.focus === 'function') {
                        restoreTarget.focus({ preventScroll: true });
                    } else if (currentEntry) {
                        focusDialogContext(currentEntry.dialog);
                    }
                });
            }

            document.addEventListener('keydown', (event) => {
                const entry = dialogStack.length > 0 ? dialogStack[dialogStack.length - 1] : null;
                if (!entry) return;

                if (event.key === 'Escape' || event.key === 'Esc') {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                    if (entry.onEscape) {
                        entry.onEscape();
                    } else {
                        const closeButton = entry.dialog.querySelector('[data-modal-close]');
                        if (closeButton) closeButton.click();
                    }
                    return;
                }

                if (event.key !== 'Tab') return;
                const focusable = getFocusable(entry.dialog);
                if (focusable.length === 0) {
                    event.preventDefault();
                    entry.dialog.focus({ preventScroll: true });
                    return;
                }
                const first = focusable[0];
                const last = focusable[focusable.length - 1];
                if (!entry.dialog.contains(document.activeElement)) {
                    event.preventDefault();
                    (event.shiftKey ? last : first).focus();
                } else if (!focusable.includes(document.activeElement)) {
                    event.preventDefault();
                    (event.shiftKey ? last : first).focus();
                } else if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first.focus();
                }
            }, true);

            return Object.freeze({ open, close });
        })();
        window.MathBankModal = MathBankModal;

        // Mirror native disabled/loading state to assistive technology. This also
        // covers dynamically rendered import and paper buttons without requiring
        // each feature module to duplicate ARIA bookkeeping.
        function syncButtonAccessibility(button) {
            if (!(button instanceof HTMLButtonElement)) return;
            if (button.disabled) {
                button.setAttribute('aria-disabled', 'true');
            } else {
                button.removeAttribute('aria-disabled');
            }
            const hasSpinner = Boolean(button.querySelector('.animate-spin, .fa-spin, .apple-spinner'));
            if (button.disabled && hasSpinner) {
                button.setAttribute('aria-busy', 'true');
            } else if (button.id !== 'saveQuestionBtn') {
                button.removeAttribute('aria-busy');
            }
        }

        const buttonStateObserver = new MutationObserver((mutations) => {
            mutations.forEach((mutation) => {
                const target = mutation.target instanceof HTMLButtonElement
                    ? mutation.target
                    : mutation.target.closest && mutation.target.closest('button');
                if (target) syncButtonAccessibility(target);
                mutation.addedNodes.forEach((node) => {
                    if (!(node instanceof Element)) return;
                    if (node.matches('button')) syncButtonAccessibility(node);
                    node.querySelectorAll('button').forEach(syncButtonAccessibility);
                });
            });
        });
        buttonStateObserver.observe(document.documentElement, {
            subtree: true,
            childList: true,
            attributes: true,
            attributeFilter: ['disabled']
        });
        document.querySelectorAll('button').forEach(syncButtonAccessibility);

        // CSRF Token protection & window.fetch Monkey Patch
        (() => {
            const originalFetch = window.fetch;
            window.fetch = async function (input, init) {
                const requestInit = init || {};
                const isRequest = typeof Request !== 'undefined' && input instanceof Request;
                const requestMethod = String(requestInit.method || (isRequest ? input.method : 'GET')).toUpperCase();
                const requestUrlValue = isRequest ? input.url : input;
                let requestUrl = null;
                try {
                    requestUrl = new URL(String(requestUrlValue), window.location.href);
                } catch (error) {
                    // Preserve native fetch error behaviour for malformed inputs.
                }
                
                // 1. Try to read local token from window global variable (injected directly into HTML)
                let localToken = window.__localToken || '';
                
                // 2. Try to read local_token from cookie as fallback
                if (!localToken) {
                    const cookies = document.cookie.split(';');
                    for (let cookie of cookies) {
                        const trimmed = cookie.trim();
                        if (!trimmed) continue;
                        const eqIndex = trimmed.indexOf('=');
                        if (eqIndex === -1) continue;
                        const name = trimmed.substring(0, eqIndex);
                        const value = trimmed.substring(eqIndex + 1);
                        if (name === 'local_token') {
                            localToken = value;
                            break;
                        }
                    }
                }
                
                // 3. Fallback to/from localStorage to prevent losing token on cookie clearing/block
                if (!localToken) {
                    try {
                        localToken = localStorage.getItem('local_token') || '';
                    } catch (e) {
                        console.error('Failed to read localToken from localStorage:', e);
                    }
                } else {
                    try {
                        localStorage.setItem('local_token', localToken);
                    } catch (e) {
                        console.error('Failed to save localToken to localStorage:', e);
                    }
                }
                
                const isSameOriginApi = requestUrl
                    && requestUrl.origin === window.location.origin
                    && requestUrl.pathname.startsWith('/api/');
                const isWriteRequest = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(requestMethod);

                if (localToken && isSameOriginApi && isWriteRequest) {
                    const headers = new Headers(isRequest ? input.headers : undefined);
                    new Headers(requestInit.headers || undefined).forEach((value, name) => {
                        headers.set(name, value);
                    });
                    if (!headers.has('X-Local-Token')) {
                        headers.set('X-Local-Token', localToken);
                    }
                    return originalFetch.call(this, input, { ...requestInit, headers });
                }
                
                return originalFetch.call(this, input, init);
            };
        })();

        // Single source of truth for the current editor session identity.
        // Editable form values continue to live in the DOM during this low-risk phase.
        const EditorState = (() => {
            const state = {
                questionId: null,
                seqNum: null,
                createdAt: null,
                draftId: null,
                mode: 'new',
                generation: 0
            };

            const invalidateAsyncWork = () => {
                state.generation += 1;
                if (typeof window.invalidateEditorSessionAsyncWork === 'function') {
                    window.invalidateEditorSessionAsyncWork();
                }
            };

            const reset = () => {
                invalidateAsyncWork();
                state.questionId = null;
                state.seqNum = null;
                state.createdAt = null;
                state.draftId = null;
                state.mode = 'new';
            };

            const useQuestion = (question) => {
                invalidateAsyncWork();
                state.questionId = question && question.id != null ? question.id : null;
                state.seqNum = question && question.seq_num != null ? question.seq_num : null;
                state.createdAt = question && question.created_at ? question.created_at : null;
                state.draftId = null;
                state.mode = state.questionId == null ? 'new' : 'question';
            };

            const useDraft = (draft) => {
                invalidateAsyncWork();
                state.questionId = null;
                state.seqNum = null;
                state.createdAt = null;
                state.draftId = draft && draft.id != null ? draft.id : null;
                state.mode = state.draftId == null ? 'new' : 'draft';
            };

            const beginTransition = () => {
                invalidateAsyncWork();
            };

            const setDraftId = (draftId) => {
                state.draftId = draftId == null ? null : draftId;
                if (state.questionId == null) {
                    state.mode = state.draftId == null ? 'new' : 'draft';
                }
            };

            const clearDraft = () => {
                state.draftId = null;
                state.mode = state.questionId == null ? 'new' : 'question';
            };

            const snapshot = () => ({ ...state });
            const isCurrent = (candidate) => Boolean(candidate) &&
                state.generation === candidate.generation &&
                state.questionId === candidate.questionId &&
                state.draftId === candidate.draftId &&
                state.mode === candidate.mode;

            return Object.freeze({
                get questionId() { return state.questionId; },
                get seqNum() { return state.seqNum; },
                get createdAt() { return state.createdAt; },
                get draftId() { return state.draftId; },
                get mode() { return state.mode; },
                get generation() { return state.generation; },
                reset,
                useQuestion,
                useDraft,
                beginTransition,
                setDraftId,
                clearDraft,
                snapshot,
                isCurrent
            });
        })();
        window.EditorState = EditorState;

        // Global variables
        let activeSidebarTab = 'bank'; // 'bank' or 'drafts'
        let categoryTree = {};
        let knowledgeOutline = { systems: [], leaf_points: [] };
        const canonicalDifficultyOptions = [
            { value: 'level_1', label: '容易' },
            { value: 'level_2', label: '较易' },
            { value: 'level_3', label: '中等' },
            { value: 'level_4', label: '较难' },
            { value: 'level_5', label: '困难' }
        ];
        const legacyDifficultyOptions = [
            { value: 'basic', label: '旧标签：基础（待重评）' },
            { value: 'medium', label: '旧标签：中等（待重评）' },
            { value: 'advanced', label: '旧标签：压轴（待重评）' }
        ];
        let systemMetadata = { question_types: [], difficulties: [], curriculum: {} };

        // Shared display helpers used by the editor, import and sidebar modules.
        // Keep these independent from the removed external update UI so that
        // loading the question list does not depend on unrelated settings code.
        function formatChineseDate(isoStr) {
            if (!isoStr) return '未知时间';
            try {
                const date = new Date(isoStr);
                if (Number.isNaN(date.getTime())) return '未知时间';
                const y = date.getFullYear();
                const m = String(date.getMonth() + 1).padStart(2, '0');
                const d = String(date.getDate()).padStart(2, '0');
                const h = String(date.getHours()).padStart(2, '0');
                const min = String(date.getMinutes()).padStart(2, '0');
                return `${y}年${m}月${d}日 ${h}时${min}分`;
            } catch (_) {
                return '未知时间';
            }
        }

        function getDifficultyColor(value) {
            if (!value) return 'text-slate-600 bg-slate-100 border border-slate-200/60';
            const configured = systemMetadata && Array.isArray(systemMetadata.difficulties)
                ? systemMetadata.difficulties.find(item => item && item.value === value)
                : null;
            if (configured && configured.color) {
                return MathBankSafe.safeClassList(
                    configured.color,
                    'text-slate-600 bg-slate-100 border border-slate-200/60'
                );
            }
            const colors = {
                level_1: 'text-green-700 bg-green-50 border border-green-200/60',
                level_2: 'text-teal-700 bg-teal-50 border border-teal-200/60',
                level_3: 'text-blue-700 bg-blue-50 border border-blue-200/60',
                level_4: 'text-amber-700 bg-amber-50 border border-amber-200/60',
                level_5: 'text-red-700 bg-red-50 border border-red-200/60',
                basic: 'text-amber-700 bg-amber-50 border border-amber-200/60',
                medium: 'text-amber-700 bg-amber-50 border border-amber-200/60',
                advanced: 'text-amber-700 bg-amber-50 border border-amber-200/60'
            };
            if (colors[value]) return colors[value];
            return 'text-slate-600 bg-slate-100 border border-slate-200/60';
        }

        function getDifficultyBadge(value) {
            const fallback = {
                level_1: ['容易', 'text-green-700 bg-green-50'],
                level_2: ['较易', 'text-teal-700 bg-teal-50'],
                level_3: ['中等', 'text-blue-700 bg-blue-50'],
                level_4: ['较难', 'text-amber-700 bg-amber-50'],
                level_5: ['困难', 'text-red-700 bg-red-50'],
                basic: ['旧标签：基础（待重评）', 'text-amber-700 bg-amber-50'],
                medium: ['旧标签：中等（待重评）', 'text-amber-700 bg-amber-50'],
                advanced: ['旧标签：压轴（待重评）', 'text-amber-700 bg-amber-50']
            };
            if (['basic', 'medium', 'advanced'].includes(value)) {
                const [label, color] = fallback[value];
                return `<span class="text-[9px] font-bold ${color} px-1.5 py-0.5 rounded">${MathBankSafe.escapeText(label)}</span>`;
            }
            const configured = systemMetadata && Array.isArray(systemMetadata.difficulties)
                ? systemMetadata.difficulties.find(item => item && item.value === value)
                : null;
            if (!configured) {
                const [label, color] = fallback[value] || ['未定', 'text-slate-600 bg-slate-100'];
                return `<span class="text-[9px] font-bold ${color} px-1.5 py-0.5 rounded">${MathBankSafe.escapeText(label)}</span>`;
            }
            const label = String(configured.label || value || '未定')
                .replace(/[\u2700-\u27BF]|[\uE000-\uF8FF]|\uD83C[\uDC00-\uDFFF]|\uD83D[\uDC00-\uDFFF]|[\u2011-\u26FF]|\uD83E[\uDD00-\uDFFF]/g, '')
                .trim();
            const color = MathBankSafe.safeClassList(
                configured.color,
                'text-slate-600 bg-slate-100 border border-slate-200/60'
            );
            return `<span class="text-[9px] font-bold ${color} px-1.5 py-0.5 rounded">${MathBankSafe.escapeText(label)}</span>`;
        }

        function getTypeText(value) {
            const configured = systemMetadata && Array.isArray(systemMetadata.question_types)
                ? systemMetadata.question_types.find(item => item && item.value === value)
                : null;
            if (configured && configured.label) return configured.label;
            const fallback = {
                single_choice: '单选题',
                multi_choice: '多选题',
                fill_in_blank: '填空题',
                detailed_answer: '解答题'
            };
            return fallback[value] || '数学题';
        }

        function getDifficultyText(value) {
            const legacyLabels = {
                basic: '旧标签：基础（待重评）',
                medium: '旧标签：中等（待重评）',
                advanced: '旧标签：压轴（待重评）'
            };
            if (legacyLabels[value]) return legacyLabels[value];
            const configured = systemMetadata && Array.isArray(systemMetadata.difficulties)
                ? systemMetadata.difficulties.find(item => item && item.value === value)
                : null;
            if (configured && configured.label) return configured.label;
            const fallback = {
                level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难',
                basic: '旧标签：基础（待重评）', medium: '旧标签：中等（待重评）', advanced: '旧标签：压轴（待重评）'
            };
            return fallback[value] || '未定';
        }

        function difficultyFromSolveRate(value) {
            if (value === null || value === undefined || String(value).trim() === '') return '';
            const rate = Number(value);
            if (!Number.isFinite(rate) || rate < 0 || rate > 1) return '';
            if (rate >= 0.8) return 'level_1';
            if (rate >= 0.6) return 'level_2';
            if (rate >= 0.4) return 'level_3';
            if (rate >= 0.2) return 'level_4';
            return 'level_5';
        }

        function escapeRegExp(value) {
            return String(value || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        }

        window.getDifficultyColor = getDifficultyColor;
        window.getDifficultyBadge = getDifficultyBadge;
        window.getTypeText = getTypeText;
        window.getDifficultyText = getDifficultyText;
        window.difficultyFromSolveRate = difficultyFromSolveRate;
        window.formatChineseDate = formatChineseDate;
        window.escapeRegExp = escapeRegExp;
        let uploadedImages = [];
        let uploadedAnswerImages = [];
        const TikzState = {
            contentAssets: [],
            answerAssets: [],
            reset() {
                this.contentAssets = [];
                this.answerAssets = [];
            },
            referencePaths() {
                return [
                    ...this.contentAssets.map(asset => asset && asset.reference_image_path),
                    ...this.answerAssets.map(asset => asset && asset.reference_image_path)
                ].map(path => window.MathBankSafe.safeImageUrl(path)).filter(Boolean);
            }
        };
        window.TikzState = TikzState;
        window.knowledgeOutline = knowledgeOutline;
        window.getSelectedKnowledgePointIds = function () {
            const selection = window.knowledgeSelection || { primaryId: '', secondaryIds: [] };
            return Array.from(new Set([selection.primaryId, ...(selection.secondaryIds || [])]))
                .filter(Boolean).slice(0, 4);
        };
        const FigureLayoutState = {
            align: 'right',
            size: 'auto',
            customAlign: false,
            reset() {
                this.align = 'right';
                this.size = 'auto';
                this.customAlign = false;
            },
            hydrate(record) {
                const align = String(record && record.figure_align || 'right');
                const size = String(record && record.figure_size || 'auto');
                this.align = ['right', 'bottom_left', 'center', 'bottom_right'].includes(align)
                    ? align
                    : 'right';
                this.size = ['auto', 'small', 'medium', 'large'].includes(size)
                    ? size
                    : 'auto';
                this.customAlign = Boolean(record && record.figure_align_custom);
            },
            setAlign(value) {
                if (['right', 'bottom_left', 'center', 'bottom_right'].includes(value)) {
                    this.align = value;
                }
            },
            setSize(value) {
                if (['auto', 'small', 'medium', 'large'].includes(value)) {
                    this.size = value;
                }
            },
            setCustomAlign(value) {
                this.customAlign = Boolean(value);
            },
            snapshot() {
                return {
                    figure_align: this.align,
                    figure_size: this.size,
                    figure_align_custom: this.customAlign
                };
            }
        };
        window.FigureLayoutState = FigureLayoutState;
        let originalQuestionState = null;
        let contentOcrAbortController = null;
        let answerOcrAbortController = null;
        let aiSolveAbortController = null;

        // Global debounce utility
        const debounce = (func, delay) => {
            let timer;
            return (...args) => {
                clearTimeout(timer);
                timer = setTimeout(() => func.apply(this, args), delay);
            };
        };

        // Initialize Split Screen Resizers
        function showToast(message, type = 'success') {
            const toast = document.getElementById('toast');
            const msgEl = document.getElementById('toastMessage');
            const iconContainer = document.getElementById('toastIconContainer');
            
            msgEl.textContent = message;
            
            if (type === 'success') {
                iconContainer.className = "h-6 w-6 rounded-full flex items-center justify-center text-xs bg-green-500/20 text-green-400";
                iconContainer.innerHTML = '<i class="fa-solid fa-circle-check"></i>';
            } else if (type === 'error') {
                iconContainer.className = "h-6 w-6 rounded-full flex items-center justify-center text-xs bg-red-500/20 text-red-400";
                iconContainer.innerHTML = '<i class="fa-solid fa-triangle-exclamation"></i>';
            } else {
                iconContainer.className = "h-6 w-6 rounded-full flex items-center justify-center text-xs bg-brand-500/20 text-brand-500";
                iconContainer.innerHTML = '<i class="fa-solid fa-circle-info"></i>';
            }
            
            // Show toast
            toast.classList.remove('translate-y-12', 'opacity-0');
            toast.classList.add('translate-y-0', 'opacity-100');
            
            // Hide after 3.5 seconds
            setTimeout(() => {
                toast.classList.add('translate-y-12', 'opacity-0');
                toast.classList.remove('translate-y-0', 'opacity-100');
            }, 3500);
        }

        let systemPreferEngine = 'siliconflow';
        let systemPreferSolveModel = 'deepseek-v4-pro';
        let systemPreferParseModel = 'deepseek-v4-flash';

        // Fetch Environment Config Settings Status
        function fetchConfigStatus() {
            // Fetch preferred engine configuration from backend to resolve defaults
            fetch('/api/settings')
                .then(r => r.json())
                .then(settings => {
                    systemPreferEngine = settings.prefer_engine || 'siliconflow';
                    systemPreferSolveModel = settings.prefer_solve_model || 'deepseek-v4-pro';
                    systemPreferParseModel = settings.prefer_parse_model || 'deepseek-v4-flash';
                    
                    // Update main page model selector to match preference
                    const mainModelSelect = document.getElementById('aiModelSelect');
                    if (mainModelSelect) {
                        mainModelSelect.value = systemPreferSolveModel;
                    }
                    
                    // Update dropdown descriptions to reflect current default engine
                    updateOcrPlaceholder('content');
                    updateOcrPlaceholder('answer');

                    // Populate settings modal selectors on start as well
                    const solveCfg = parseModelConfig(settings.prefer_solve_model, 'deepseek', 'deepseek-v4-flash');
                    const solveProv = document.getElementById('solveModelProvider');
                    if (solveProv) {
                        solveProv.value = solveCfg.provider;
                        renderModelSelector('solve', solveCfg.provider, solveCfg.model);
                    }
                    
                    const parseCfg = parseModelConfig(settings.prefer_parse_model, 'deepseek', 'deepseek-v4-flash');
                    const parseProv = document.getElementById('parseModelProvider');
                    if (parseProv) {
                        parseProv.value = parseCfg.provider;
                        renderModelSelector('parse', parseCfg.provider, parseCfg.model);
                    }
                    
                    const classifyCfg = parseModelConfig(settings.prefer_classify_model, 'deepseek', 'deepseek-v4-flash');
                    const classifyProv = document.getElementById('classifyModelProvider');
                    if (classifyProv) {
                        classifyProv.value = classifyCfg.provider;
                        renderModelSelector('classify', classifyCfg.provider, classifyCfg.model);
                    }
                    
                    let ocrProvider = settings.prefer_engine || 'siliconflow';
                    if (ocrProvider === 'ali_bailian') ocrProvider = 'bailian';
                    if (ocrProvider === 'zhongzhan') ocrProvider = 'zhongzhan_gpt';
                    const ocrProv = document.getElementById('ocrModelProvider');
                    if (ocrProv) {
                        ocrProv.value = ocrProvider;
                        let ocrModel = "";
                        if (ocrProvider === 'siliconflow') ocrModel = settings.siliconflow_model || 'Qwen/Qwen3-VL-8B-Instruct';
                        else if (ocrProvider === 'bailian') ocrModel = settings.ali_bailian_model || 'qwen3.7-flash';
                        else if (ocrProvider === 'zhongzhan_gpt') ocrModel = settings.zhongzhan_gpt_ocr_model || 'gpt-4o';
                        else if (ocrProvider === 'zhongzhan_claude') ocrModel = settings.zhongzhan_claude_ocr_model || 'claude-3-5-sonnet';
                        renderModelSelector('ocr', ocrProvider, ocrModel);
                    }
                    
                    const drawCfg = parseModelConfig(settings.prefer_draw_model, 'siliconflow', 'Qwen/Qwen3-VL-32B-Instruct');
                    const drawProv = document.getElementById('drawModelProvider');
                    if (drawProv) {
                        drawProv.value = drawCfg.provider;
                        renderModelSelector('draw', drawCfg.provider, drawCfg.model);
                    }
                })
                .catch(err => {
                    console.error('获取偏好识图引擎设置失败:', err);
                });

            // Use the lightweight readiness endpoint for the connectivity
            // indicator. Loading the full question array here needlessly
            // serializes every question during application startup.
            const indicator = document.getElementById('apiStatusIndicator');
            
            // Simple check by hitting backend
            fetch('/healthz')
                .then(r => r.json())
                .then(() => {
                    // Config status check done. We can't query secret directly so we inspect indicator.
                    indicator.className = "flex items-center space-x-1.5 px-3 py-1.5 rounded-full text-xs font-medium bg-green-50 text-green-700 border border-green-200";
                    indicator.innerHTML = '<span class="h-1.5 w-1.5 rounded-full bg-green-500 animate-pulse"></span><span>题库就绪</span>';
                })
                .catch(() => {
                    indicator.className = "flex items-center space-x-1.5 px-3 py-1.5 rounded-full text-xs font-medium bg-red-50 text-red-700 border border-red-200";
                    indicator.innerHTML = '<span class="h-1.5 w-1.5 rounded-full bg-red-500"></span><span>后台连接中断</span>';
                });
        }

        // 百炼模型按任务隔离，避免分类/OCR 等轻量任务误选高价旗舰模型。
        const BAILIAN_MODEL_PRESETS_BY_TASK = {
            solve: [
                "qwen3.7-plus",
                "qwen3.8-max",
                "qwen3.7-flash"
            ],
            parse: [
                "qwen3.7-flash",
                "qwen3.7-plus",
                "qwen3.8-max"
            ],
            classify: [
                "qwen3.7-flash",
                "qwen3.7-plus"
            ],
            ocr: [
                "qwen3.7-flash",
                "qwen3.7-plus"
            ],
            draw: [
                "qwen3.7-plus",
                "qwen3.8-max",
                "qwen3.7-flash"
            ]
        };

        const BAILIAN_MODEL_DEFAULTS_BY_TASK = {
            solve: "qwen3.7-plus",
            parse: "qwen3.7-flash",
            classify: "qwen3.7-flash",
            ocr: "qwen3.7-flash",
            draw: "qwen3.7-plus"
        };

        // 默认预设模型列表
        const MODEL_PRESETS = {
            deepseek: [
                "deepseek-v4-flash",
                "deepseek-v4-pro"
            ],
            siliconflow: [
                "Qwen/Qwen3-VL-32B-Instruct",
                "Qwen/Qwen3-VL-8B-Instruct",
                "deepseek-ai/DeepSeek-V4-Pro",
                "deepseek-ai/DeepSeek-V4-Flash"
            ],
            bailian: BAILIAN_MODEL_PRESETS_BY_TASK,
            zhongzhan_gpt: [],
            zhongzhan_claude: []
        };

        function getPresetModels(provider, typeKey = "") {
            const configured = MODEL_PRESETS[provider];
            if (Array.isArray(configured)) return configured;
            if (configured && typeof configured === 'object') {
                return configured[typeKey] || [];
            }
            return [];
        }

        function isPresetModel(provider, typeKey, modelValue) {
            return getPresetModels(provider, typeKey).includes(modelValue);
        }

        // 从 localStorage 恢复自定义模型，或者初始化
        function getModelListForProvider(provider, typeKey = "") {
            const presets = getPresetModels(provider, typeKey);
            let customs = [];
            try {
                const customStr = localStorage.getItem(`custom_models_${provider}`);
                if (customStr) {
                    const parsed = JSON.parse(customStr);
                    if (Array.isArray(parsed)) {
                        customs = parsed;
                    }
                }
            } catch (e) {
                console.error(`解析自定义模型列表失败 for ${provider}:`, e);
            }
            let list = Array.from(new Set([...presets, ...customs]));
            if (provider === 'siliconflow' && typeKey === 'ocr') {
                list = list.filter(m => !m.toLowerCase().includes('deepseek'));
            }
            return list;
        }

        function addCustomModelName(provider, typeKey) {
            const newName = prompt(`请输入要为 [${provider}] 新增的模型名称 (如 qwen3.7-flash):`);
            if (!newName || !newName.trim()) return;
            
            const trimmed = newName.trim();
            const customStr = localStorage.getItem(`custom_models_${provider}`);
            const customs = customStr ? JSON.parse(customStr) : [];
            
            if (isPresetModel(provider, typeKey, trimmed)) {
                alert("该预设模型已存在于列表中！");
                return;
            }
            if (customs.includes(trimmed)) {
                alert("该自定义模型已存在于列表中！");
                return;
            }
            
            customs.push(trimmed);
            localStorage.setItem(`custom_models_${provider}`, JSON.stringify(customs));
            
            // 重新渲染选择器并选中新值
            renderModelSelector(typeKey, provider, trimmed);
        }

        function removeCustomModelName(provider, typeKey, modelValue) {
            if (isPresetModel(provider, typeKey, modelValue)) {
                alert("预设的核心模型不支持删除，只能删除自定义追加的模型。");
                return;
            }
            if (!confirm(`确认要从列表中删除自定义模型 "${modelValue}" 吗？`)) return;
            
            const customStr = localStorage.getItem(`custom_models_${provider}`);
            if (!customStr) return;
            
            let customs = JSON.parse(customStr);
            customs = customs.filter(m => m !== modelValue);
            localStorage.setItem(`custom_models_${provider}`, JSON.stringify(customs));
            
            // 重新渲染选择器，默认选中第一个
            renderModelSelector(typeKey, provider);
        }

        // 中转站独享：记忆保存当前输入的模型
        function saveCustomZhongzhanModel(provider, typeKey) {
            const inputEl = document.getElementById(`settings_${typeKey}_model_input`);
            if (!inputEl) return;
            const newName = inputEl.value.trim();
            if (!newName) {
                alert("请先在输入框中填写您想记录的中转站模型名称！");
                return;
            }
            
            const customStr = localStorage.getItem(`custom_models_${provider}`);
            const customs = customStr ? JSON.parse(customStr) : [];
            
            if (!customs.includes(newName)) {
                customs.push(newName);
                localStorage.setItem(`custom_models_${provider}`, JSON.stringify(customs));
                showToast(`已将模型 "${newName}" 记录至下拉历史列表`, "success");
            } else {
                showToast("该模型已存在于下拉历史中", "info");
            }
            
            // 刷新渲染
            renderModelSelector(typeKey, provider, newName);
        }

        // 中转站独享：从 localStorage 中删除该选项
        function deleteCustomZhongzhanModel(provider, typeKey) {
            const inputEl = document.getElementById(`settings_${typeKey}_model_input`);
            if (!inputEl) return;
            const newName = inputEl.value.trim();
            if (!newName) return;
            
            const customStr = localStorage.getItem(`custom_models_${provider}`);
            if (!customStr) return;
            
            let customs = JSON.parse(customStr);
            if (!customs.includes(newName)) {
                alert(`未在下拉历史中找到模型 "${newName}"`);
                return;
            }
            
            if (!confirm(`确认要将模型 "${newName}" 从下拉历史列表中移除吗？`)) return;
            
            customs = customs.filter(m => m !== newName);
            localStorage.setItem(`custom_models_${provider}`, JSON.stringify(customs));
            showToast(`已从下拉历史中移除模型 "${newName}"`, "success");
            
            // 刷新并清空
            renderModelSelector(typeKey, provider, "");
        }

        // 辅助解析解析 "PROVIDER/model" 前缀
        function parseModelConfig(val, defaultProvider, defaultModel) {
            if (val && val.includes("/")) {
                const idx = val.indexOf("/");
                const prov = val.substring(0, idx).toLowerCase();
                const name = val.substring(idx + 1);
                // 校验前缀合理性
                if (['deepseek', 'siliconflow', 'bailian', 'zhongzhan', 'zhongzhan_gpt', 'zhongzhan_claude'].includes(prov)) {
                    let targetProv = prov;
                    if (targetProv === 'zhongzhan') targetProv = 'zhongzhan_gpt'; // 兼容老数据
                    return { provider: targetProv, model: name };
                }
            }
            return { provider: defaultProvider, model: val || defaultModel };
        }

        // 动态装载模型选择/手写输入区域
        function renderModelSelector(typeKey, provider, selectedValue = "") {
            const container = document.getElementById(`${typeKey}ModelValueContainer`);
            if (!container) return;
            
            const isZhongzhan = provider === 'zhongzhan' || provider === 'zhongzhan_gpt' || provider === 'zhongzhan_claude';
            
            if (isZhongzhan) {
                // 中转站模式：将模型名称输入框与推理强度下拉框按照 7:3 比例弹性排列
                let rawModel = selectedValue || "";
                let reasoningEffort = "default";
                
                if (rawModel.includes(":")) {
                    const parts = rawModel.rsplit ? rawModel.rsplit(":", 1) : rawModel.split(":");
                    const lastPart = parts[parts.length - 1].toLowerCase();
                    if (['default', 'low', 'medium', 'high', 'xhigh', 'max'].includes(lastPart)) {
                        reasoningEffort = lastPart;
                        rawModel = parts.slice(0, parts.length - 1).join(":");
                    }
                } else if (rawModel.endsWith(")") && rawModel.includes("(")) {
                    const match = rawModel.match(/^(.*?)\((default|low|medium|high|xhigh|max)\)$/i);
                    if (match) {
                        rawModel = match[1].trim();
                        reasoningEffort = match[2].toLowerCase();
                    }
                }

                const datalistId = `datalist_${typeKey}_${provider}`;
                const models = getModelListForProvider(provider, typeKey);
                const safeDatalistId = MathBankSafe.escapeAttribute(datalistId);
                const safeRawModel = MathBankSafe.escapeAttribute(rawModel);
                let optionsHtml = models.map(m => `<option value="${MathBankSafe.escapeAttribute(m)}">`).join('');
                
                container.innerHTML = `
                    <div class="flex items-center space-x-1.5 flex-1 min-w-0">
                        <!-- 70% 宽度：模型名称输入框 -->
                        <div class="w-[68%] min-w-0">
                            <input type="text" id="settings_${typeKey}_model_input" list="${safeDatalistId}"
                                   placeholder="输入模型名称 (如 gpt-5.6-sol)"
                                   value="${safeRawModel}" class="glass-input w-full px-2.5 py-1.5 rounded-lg text-xs font-mono">
                        </div>
                        <!-- 30% 宽度：推理强度选择框 -->
                        <div class="w-[32%] shrink-0">
                            <select id="settings_${typeKey}_reasoning_select" class="glass-select w-full px-1.5 py-1.5 rounded-lg text-xs font-mono text-slate-700 dark:text-slate-200" title="选择中转站模型的推理强度 (Reasoning Effort)">
                                <option value="default" ${reasoningEffort === 'default' ? 'selected' : ''}></option>
                                <option value="low" ${reasoningEffort === 'low' ? 'selected' : ''}>low</option>
                                <option value="medium" ${reasoningEffort === 'medium' ? 'selected' : ''}>medium</option>
                                <option value="high" ${reasoningEffort === 'high' ? 'selected' : ''}>high</option>
                                <option value="xhigh" ${reasoningEffort === 'xhigh' ? 'selected' : ''}>xhigh</option>
                                <option value="max" ${reasoningEffort === 'max' ? 'selected' : ''}>max</option>
                            </select>
                        </div>
                    </div>
                    <datalist id="${safeDatalistId}">
                        ${optionsHtml}
                    </datalist>
                    <button type="button" onclick="saveCustomZhongzhanModel('${provider}', '${typeKey}')" 
                            class="h-7 w-7 rounded-lg border border-slate-200 hover:border-brand-500 hover:text-brand-600 flex items-center justify-center text-xs transition-colors shrink-0 bg-white" title="记录当前输入的模型名称">
                        <i class="fa-solid fa-plus"></i>
                    </button>
                    <button type="button" onclick="deleteCustomZhongzhanModel('${provider}', '${typeKey}')" 
                            class="h-7 w-7 rounded-lg border border-slate-200 hover:border-red-500 hover:text-red-600 flex items-center justify-center text-xs transition-colors shrink-0 bg-white" title="清除历史记录的模型">
                        <i class="fa-solid fa-trash-can"></i>
                    </button>
                `;
            } else {
                // 下拉菜单列表模式
                let models = getModelListForProvider(provider, typeKey);
                // 旧版预设或手工写入的当前配置必须继续可见，避免打开设置即被首项覆盖。
                if (selectedValue && !models.includes(selectedValue)) {
                    models = [selectedValue, ...models];
                }
                const selectId = `settings_${typeKey}_model_select`;
                
                let optionsHtml = models.map(m => {
                    const isSel = m === selectedValue ? 'selected' : '';
                    return `<option value="${MathBankSafe.escapeAttribute(m)}" ${isSel}>${MathBankSafe.escapeText(m)}</option>`;
                }).join('');
                
                container.innerHTML = `
                    <select id="${selectId}" class="glass-select flex-1 px-2.5 py-1.5 rounded-lg text-xs min-w-0">
                        ${optionsHtml}
                    </select>
                    <button type="button" onclick="addCustomModelName('${provider}', '${typeKey}')" 
                            class="h-7 w-7 rounded-lg border border-slate-200 hover:border-brand-500 hover:text-brand-600 flex items-center justify-center text-xs transition-colors shrink-0 bg-white" title="新增自定义模型">
                        <i class="fa-solid fa-plus"></i>
                    </button>
                    <button type="button" onclick="const val = document.getElementById('${selectId}').value; removeCustomModelName('${provider}', '${typeKey}', val)" 
                            class="h-7 w-7 rounded-lg border border-slate-200 hover:border-red-500 hover:text-red-600 flex items-center justify-center text-xs transition-colors shrink-0 bg-white" title="删除当前选中的自定义模型">
                        <i class="fa-solid fa-trash-can"></i>
                    </button>
                `;
            }
        }

        // 全局挂载联动 onchange
        window.onModelProviderChange = function(typeKey) {
            const providerSelect = document.getElementById(`${typeKey}ModelProvider`);
            if (!providerSelect) return;
            const provider = providerSelect.value;
            
            // 默认取个常用模型初始化
            let defVal = "";
            if (provider === 'deepseek') defVal = "deepseek-v4-flash";
            else if (provider === 'siliconflow') {
                defVal = typeKey === 'ocr' ? "Qwen/Qwen3-VL-8B-Instruct" : "deepseek-ai/DeepSeek-V4-Flash";
            } else if (provider === 'bailian') {
                defVal = BAILIAN_MODEL_DEFAULTS_BY_TASK[typeKey] || "qwen3.7-flash";
            } else if (provider === 'zhongzhan_gpt') {
                defVal = ""; // 默认空白，供用户填写
            } else if (provider === 'zhongzhan_claude') {
                defVal = ""; // 默认空白，供用户填写
            }
            
            renderModelSelector(typeKey, provider, defVal);
        };
        
        // 挂载辅助方法到全局
        window.addCustomModelName = addCustomModelName;
        window.removeCustomModelName = removeCustomModelName;
        window.saveCustomZhongzhanModel = saveCustomZhongzhanModel;
        window.deleteCustomZhongzhanModel = deleteCustomZhongzhanModel;

        // Settings Modal Controls
        function openSettingsModal() {
            if (window.switchSettingsTab) {
                window.switchSettingsTab('api');
            }
            const modal = document.getElementById('settingsModal');
            document.body.classList.add('modal-active');
            
            // 暂时移除状态灯的呼吸闪烁，防止在半透明模糊遮罩后面晃眼闪烁
            const indicatorDot = document.querySelector('#apiStatusIndicator span');
            if (indicatorDot) {
                indicatorDot.classList.remove('animate-pulse');
            }
            
            // Prefill inputs with current active settings from backend
            fetch('/api/settings')
                .then(r => r.json())
                .then(settings => {
                    document.getElementById('settingsDeepseekKey').value = settings.deepseek_key || '';
                    document.getElementById('settingsSiliconflowKey').value = settings.siliconflow_key || '';
                    document.getElementById('settingsAliBailianKey').value = settings.ali_bailian_key || '';
                    
                    document.getElementById('settingsZhongzhanGptKey').value = settings.zhongzhan_gpt_key || '';
                    document.getElementById('settingsZhongzhanGptBaseUrl').value = settings.zhongzhan_gpt_base_url || '';
                    document.getElementById('settingsZhongzhanClaudeKey').value = settings.zhongzhan_claude_key || '';
                    document.getElementById('settingsZhongzhanClaudeBaseUrl').value = settings.zhongzhan_claude_base_url || '';
                    
                    // 1. AI 智能解题模型
                    const solveCfg = parseModelConfig(settings.prefer_solve_model, 'deepseek', 'deepseek-v4-flash');
                    document.getElementById('solveModelProvider').value = solveCfg.provider;
                    renderModelSelector('solve', solveCfg.provider, solveCfg.model);
                    
                    // 2. 试卷智能拆解模型
                    const parseCfg = parseModelConfig(settings.prefer_parse_model, 'deepseek', 'deepseek-v4-flash');
                    document.getElementById('parseModelProvider').value = parseCfg.provider;
                    renderModelSelector('parse', parseCfg.provider, parseCfg.model);
                    
                    // 3. 题目智能分类模型
                    const classifyCfg = parseModelConfig(settings.prefer_classify_model, 'deepseek', 'deepseek-v4-flash');
                    document.getElementById('classifyModelProvider').value = classifyCfg.provider;
                    renderModelSelector('classify', classifyCfg.provider, classifyCfg.model);
                    
                    // 4. 默认公式识图模型
                    let ocrProvider = settings.prefer_engine || 'siliconflow';
                    if (ocrProvider === 'ali_bailian') ocrProvider = 'bailian'; // 前后端对齐
                    if (ocrProvider === 'zhongzhan') ocrProvider = 'zhongzhan_gpt'; // 兼容老数据
                    
                    let ocrModel = "";
                    if (ocrProvider === 'siliconflow') ocrModel = settings.siliconflow_model || 'Qwen/Qwen3-VL-8B-Instruct';
                    else if (ocrProvider === 'bailian') ocrModel = settings.ali_bailian_model || 'qwen3.7-flash';
                    else if (ocrProvider === 'zhongzhan_gpt') ocrModel = settings.zhongzhan_gpt_ocr_model || 'gpt-4o';
                    else if (ocrProvider === 'zhongzhan_claude') ocrModel = settings.zhongzhan_claude_ocr_model || 'claude-3-5-sonnet';
                    
                    document.getElementById('ocrModelProvider').value = ocrProvider;
                    renderModelSelector('ocr', ocrProvider, ocrModel);
                    
                    // 4. 高级 TikZ 绘图模型
                    const drawCfg = parseModelConfig(settings.prefer_draw_model, 'siliconflow', 'Qwen/Qwen3-VL-32B-Instruct');
                    document.getElementById('drawModelProvider').value = drawCfg.provider;
                    renderModelSelector('draw', drawCfg.provider, drawCfg.model);
                })
                .catch(err => {
                    console.error('获取系统配置失败:', err);
                });

            // 同时拉取最新的自定义维度配置 JSON 并填入，防止直接保存时由于未切换 Tab 导致值为空引发校验错误
            fetch('/api/config/metadata')
                .then(r => r.json())
                .then(data => {
                    document.getElementById('settingsMetadataJson').value = JSON.stringify(data, null, 2);
                })
                .catch(err => {
                    console.error('获取元数据配置失败:', err);
                });
                
            modal.classList.remove('hidden');
            window.MathBankModal.open(modal, { onEscape: closeSettingsModal });
            setTimeout(() => {
                modal.classList.remove('opacity-0');
                modal.querySelector('div').classList.remove('scale-95');
                modal.querySelector('div').classList.add('scale-100');
            }, 50);
        }

        function closeSettingsModal() {
            const modal = document.getElementById('settingsModal');
            window.MathBankModal.close(modal);
            document.body.classList.remove('modal-active');
            
            modal.classList.add('opacity-0');
            modal.querySelector('div').classList.remove('scale-100');
            modal.querySelector('div').classList.add('scale-95');
            setTimeout(() => {
                modal.classList.add('hidden');
                // 弹窗关闭后，如果状态灯是绿色的，恢复呼吸闪烁
                const indicatorDot = document.querySelector('#apiStatusIndicator span.bg-green-500');
                if (indicatorDot) {
                    indicatorDot.classList.add('animate-pulse');
                }
            }, 300);
        }

        // Graceful server shutdown trigger
        function confirmShutdown() {
            if (confirm("确定要关闭本地题库系统吗？关闭后网页端服务将停止运行，您需要重新双击运行桌面的启动脚本才能再次使用。")) {
                showToast("正在关闭后端服务，请稍候...", "info");
                
                // Show a beautiful premium full-screen overlay to block user interactions cleanly
                const overlay = document.createElement('div');
                overlay.className = "fixed inset-0 bg-slate-900/95 backdrop-blur-md flex flex-col items-center justify-center text-white z-[9999] transition-all duration-500 opacity-0";
                overlay.setAttribute('role', 'alertdialog');
                overlay.setAttribute('aria-modal', 'true');
                overlay.setAttribute('aria-live', 'assertive');
                overlay.setAttribute('aria-label', '题库系统正在关闭');
                overlay.innerHTML = `
                    <div class="p-8 max-w-md text-center space-y-5">
                        <div class="h-16 w-16 rounded-2xl bg-red-500/10 border border-red-500/20 flex items-center justify-center text-red-400 mx-auto text-3xl shadow-lg">
                            <i class="fa-solid fa-power-off"></i>
                        </div>
                        <div class="space-y-2">
                            <h2 class="text-xl font-bold tracking-wide font-['Outfit']">本地题库系统已关闭</h2>
                            <p class="text-xs text-slate-400 leading-relaxed">
                                后端服务进程已成功终止退出。现在您可以安全地关闭此浏览器标签页。
                            </p>
                        </div>
                        <div class="border-t border-slate-800 pt-4 text-left">
                            <p class="text-[11px] text-slate-500 mb-2 font-semibold">🔄 如何重新启动系统？</p>
                            <p class="text-[10px] text-slate-400 leading-normal">
                                如果需要重新开始研讨与录题，请再次双击执行工作空间下的 <code class="bg-slate-900 px-1.5 py-0.5 rounded text-red-300 font-mono text-[9px]">启动题库系统.command</code> 脚本即可。
                            </p>
                        </div>
                    </div>
                `;
                document.body.appendChild(overlay);
                setTimeout(() => {
                    overlay.classList.remove('opacity-0');
                }, 50);

                // Send shutdown request to backend
                fetch('/api/shutdown', {
                    method: 'POST',
                    headers: {
                        'X-MathBank-Launch-ID': window.__serverInstanceId || ''
                    }
                })
                    .then(async response => {
                        const data = await response.json();
                        if (!response.ok) {
                            overlay.remove();
                            showToast("当前页面属于已重启前的旧实例，请刷新页面后再关闭。", "error");
                            const error = new Error(data.detail || data.message || 'Shutdown rejected');
                            error.shutdownRejected = true;
                            throw error;
                        }
                        return data;
                    })
                    .then(data => {
                        console.log("Server shutdown command sent:", data);
                    })
                    .catch(err => {
                        if (err && err.shutdownRejected) {
                            console.warn("Server shutdown rejected:", err);
                        } else {
                            console.log("Server socket closed as expected during exit:", err);
                        }
                    });
            }
        }

        // --- TIKU DATABASE STATISTICS PANEL CONTROLLERS ---
        let globalStatsData = null;

        function saveSettings(e) {
            e.preventDefault();
            const key = document.getElementById('settingsDeepseekKey').value;
            const siliconflowKey = document.getElementById('settingsSiliconflowKey').value;
            const aliBailianKey = document.getElementById('settingsAliBailianKey').value;
            
            const zhongzhanGptKey = document.getElementById('settingsZhongzhanGptKey').value;
            const zhongzhanGptBaseUrl = document.getElementById('settingsZhongzhanGptBaseUrl').value;
            const zhongzhanClaudeKey = document.getElementById('settingsZhongzhanClaudeKey').value;
            const zhongzhanClaudeBaseUrl = document.getElementById('settingsZhongzhanClaudeBaseUrl').value;
            
            // 辅助获取二级选择结果
            function getSelectedModelValue(typeKey, provider) {
                if (provider === 'zhongzhan' || provider === 'zhongzhan_gpt' || provider === 'zhongzhan_claude') {
                    const input = document.getElementById(`settings_${typeKey}_model_input`);
                    const reasoningSelect = document.getElementById(`settings_${typeKey}_reasoning_select`);
                    let mVal = input ? input.value.trim() : '';
                    if (mVal && reasoningSelect) {
                        const effort = reasoningSelect.value;
                        if (effort && effort !== 'default') {
                            mVal = `${mVal}:${effort}`;
                        }
                    }
                    return mVal;
                } else {
                    const select = document.getElementById(`settings_${typeKey}_model_select`);
                    return select ? select.value : '';
                }
            }
            
            // 1. AI 智能解题模型
            const solveProvider = document.getElementById('solveModelProvider').value;
            const solveModel = getSelectedModelValue('solve', solveProvider);
            const preferSolveModel = `${solveProvider.toUpperCase()}/${solveModel}`;
            
            // 2. 试卷智能拆解模型
            const parseProvider = document.getElementById('parseModelProvider').value;
            const parseModel = getSelectedModelValue('parse', parseProvider);
            const preferParseModel = `${parseProvider.toUpperCase()}/${parseModel}`;
            
            // 3. 题目智能分类模型
            const classifyProvider = document.getElementById('classifyModelProvider').value;
            const classifyModel = getSelectedModelValue('classify', classifyProvider);
            const preferClassifyModel = `${classifyProvider.toUpperCase()}/${classifyModel}`;
            
            // 4. 默认公式识图模型 (后端以 prefer_engine + siliconflow_model/ali_bailian_model/zhongzhan_gpt_ocr_model/zhongzhan_claude_ocr_model 区分)
            const ocrProvider = document.getElementById('ocrModelProvider').value;
            const ocrModel = getSelectedModelValue('ocr', ocrProvider);
            let preferEngine = ocrProvider;
            if (preferEngine === 'bailian') preferEngine = 'ali_bailian'; // 与后端对齐
            
            let siliconflowModel = "";
            let aliBailianModel = "";
            let zhongzhanGptOcrModel = "";
            let zhongzhanClaudeOcrModel = "";
            
            if (ocrProvider === 'siliconflow') siliconflowModel = ocrModel;
            else if (ocrProvider === 'bailian') aliBailianModel = ocrModel;
            else if (ocrProvider === 'zhongzhan_gpt') zhongzhanGptOcrModel = ocrModel;
            else if (ocrProvider === 'zhongzhan_claude') zhongzhanClaudeOcrModel = ocrModel;
            
            // 5. 高级 TikZ 绘图模型
            const drawProvider = document.getElementById('drawModelProvider').value;
            const drawModel = getSelectedModelValue('draw', drawProvider);
            const preferDrawModel = `${drawProvider.toUpperCase()}/${drawModel}`;
            
            const formData = new FormData();
            formData.append('deepseek_key', key);
            formData.append('siliconflow_key', siliconflowKey);
            formData.append('ali_bailian_key', aliBailianKey);
            
            formData.append('zhongzhan_gpt_key', zhongzhanGptKey);
            formData.append('zhongzhan_gpt_base_url', zhongzhanGptBaseUrl);
            formData.append('zhongzhan_gpt_ocr_model', zhongzhanGptOcrModel);
            formData.append('zhongzhan_claude_key', zhongzhanClaudeKey);
            formData.append('zhongzhan_claude_base_url', zhongzhanClaudeBaseUrl);
            formData.append('zhongzhan_claude_ocr_model', zhongzhanClaudeOcrModel);
            
            formData.append('prefer_engine', preferEngine);
            formData.append('siliconflow_model', siliconflowModel);
            formData.append('ali_bailian_model', aliBailianModel);
            formData.append('prefer_solve_model', preferSolveModel);
            formData.append('prefer_parse_model', preferParseModel);
            formData.append('prefer_classify_model', preferClassifyModel);
            formData.append('prefer_draw_model', preferDrawModel);
            
            // Chain both saves: metadata JSON and ENV settings parameters
            let metaPayload = null;
            const metadataStr = document.getElementById('settingsMetadataJson').value.trim();
            try {
                metaPayload = JSON.parse(metadataStr);
            } catch (err) {
                showToast('元数据配置 JSON 格式错误，请检查括号与逗号！', 'error');
                return;
            }

            fetch('/api/config/metadata', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify(metaPayload)
            })
            .then(r => {
                if (!r.ok) {
                    return r.json().then(d => { throw new Error(d.detail || '保存元数据配置失败') });
                }
                return r.json();
            })
            .then(() => {
                return fetch('/api/settings/save', {
                    method: 'POST',
                    body: formData
                });
            })
            .then(r => r.json())
            .then(data => {
                if (data.status === 'success') {
                    showToast('所有配置（含自定义维度）保存成功！');
                    closeSettingsModal();
                    fetchConfigStatus();
                    loadCategories({ reloadCurrentQuestion: true });
                } else {
                    showToast(data.message, 'error');
                }
            })
            .catch(err => {
                showToast('保存接口设置出错: ' + (err.message || err), 'error');
            });
        }

        // Load Categories from Database to Autocomplete Selects
        function loadCategories(options = {}) {
            const reloadCurrentQuestion = options.reloadCurrentQuestion === true;
            const retryCount = Number.isInteger(options.retryCount) ? options.retryCount : 0;
            return fetch('/api/config/metadata')
                .then(r => {
                    if (!r.ok) {
                        throw new Error(`获取元数据状态异常: ${r.status}`);
                    }
                    return r.json();
                })
                .then(meta => {
                    systemMetadata = meta;
                    window.systemMetadata = meta; // Global export
                    populateMetadataDropdowns();
                    
                    return Promise.all([
                        fetch('/api/categories'),
                        fetch('/api/knowledge-outline')
                    ]);
                })
                .then(async responses => {
                    responses.forEach(r => {
                        if (!r.ok) throw new Error(`HTTP 状态码异常: ${r.status}`);
                    });
                    return {
                        categories: await responses[0].json(),
                        outline: await responses[1].json()
                    };
                })
                .then(data => {
                    categoryTree = data.categories;
                    knowledgeOutline = data.outline || { systems: [], leaf_points: [] };
                    window.categoryTree = data.categories;
                    window.knowledgeOutline = knowledgeOutline;
                    window.systemMetadata = systemMetadata;
                    populateCategoryDropdowns();
                    populateFilterDropdowns();
                    
                    // Most callers only need fresh dropdown data. Reloading the
                    // editor is an explicit settings/curriculum operation because
                    // it can replace text typed after a save or batch import.
                    if (reloadCurrentQuestion && typeof window.reloadCurrentQuestionSilently === 'function') {
                        window.reloadCurrentQuestionSilently();
                    }
                })
                .catch(err => {
                    console.error('加载分类目录树或元数据配置发生异常:', err);
                    if (retryCount < 3) {
                        console.warn(`[Auto-Retry] 正在尝试第 ${retryCount + 1} 次自适应重新加载数据...`);
                        setTimeout(() => loadCategories({ ...options, retryCount: retryCount + 1 }), 1500);
                    } else {
                        showToast('系统正在连接或初始化后台，加载分类及大纲数据失败，请刷新重试', 'error');
                    }
                });
        }

        // Populate Metadata Select Option Lists Dynamically
        function populateMetadataDropdowns() {
            if (!systemMetadata || !systemMetadata.question_types || !systemMetadata.difficulties) return;

            // 1. Edit Question Type select
            const editQType = document.getElementById('editQType');
            if (editQType) {
                const currentVal = editQType.value || 'single_choice';
                editQType.innerHTML = '';
                systemMetadata.question_types.forEach(item => {
                    const opt = document.createElement('option');
                    opt.value = item.value;
                    opt.textContent = item.label;
                    editQType.appendChild(opt);
                });
                // Restore selected value if matches
                if (systemMetadata.question_types.some(t => t.value === currentVal)) {
                    editQType.value = currentVal;
                } else if (systemMetadata.question_types.length > 0) {
                    editQType.value = systemMetadata.question_types[0].value;
                }
            }

            // 2. Edit Difficulty select
            const editDiff = document.getElementById('editDifficulty');
            if (editDiff) {
                const currentVal = editDiff.value || 'level_3';
                editDiff.innerHTML = '';
                const difficultyItems = canonicalDifficultyOptions.slice();
                // A custom metadata file may accidentally omit a legacy
                // difficulty that existing questions still use. Keep the
                // current value selectable so saving an unrelated edit cannot
                // send an empty required `difficulty` field to FastAPI.
                if (currentVal && !difficultyItems.some(item => item.value === currentVal)) {
                    const fallbackLabels = {
                        basic: '旧标签：基础（待重评）',
                        medium: '旧标签：中等（待重评）',
                        advanced: '旧标签：压轴（待重评）'
                    };
                    difficultyItems.unshift({
                        value: currentVal,
                        label: fallbackLabels[currentVal] || currentVal
                    });
                }
                difficultyItems.forEach(item => {
                    const opt = document.createElement('option');
                    opt.value = item.value;
                    opt.textContent = item.label;
                    editDiff.appendChild(opt);
                });
                if (difficultyItems.some(d => d.value === currentVal)) {
                    editDiff.value = currentVal;
                } else if (difficultyItems.length > 0) {
                    editDiff.value = difficultyItems[0].value;
                }
            }

            // 3. Sidebar Filter Question Type select
            const filterQType = document.getElementById('filterQType');
            if (filterQType) {
                const currentVal = filterQType.value || '';
                filterQType.innerHTML = '<option value="">全部题型</option>';
                systemMetadata.question_types.forEach(item => {
                    const opt = document.createElement('option');
                    opt.value = item.value;
                    opt.textContent = item.label;
                    filterQType.appendChild(opt);
                });
                filterQType.value = currentVal;
            }

            // 4. Sidebar Filter Difficulty select
            const filterDiff = document.getElementById('filterDifficulty');
            if (filterDiff) {
                const currentVal = filterDiff.value || '';
                filterDiff.innerHTML = '<option value="">全部难度</option>';
                [...canonicalDifficultyOptions, ...legacyDifficultyOptions].forEach(item => {
                    const opt = document.createElement('option');
                    opt.value = item.value;
                    opt.textContent = item.label;
                    filterDiff.appendChild(opt);
                });
                filterDiff.value = currentVal;
            }
        }

        // Settings tab switcher
        let activeSettingsTab = 'api';
        window.switchSettingsTab = function(tabName) {
            activeSettingsTab = tabName;
            const btnApi = document.getElementById('btn-settings-api');
            const btnMeta = document.getElementById('btn-settings-metadata');
            const btnAbout = document.getElementById('btn-settings-about');
            const tabApi = document.getElementById('settings-tab-api');
            const tabMeta = document.getElementById('settings-tab-metadata');
            const tabAbout = document.getElementById('settings-tab-about');
            const btnSave = document.getElementById('btnSettingsSave');
            
            // Reset all buttons
            [btnApi, btnMeta, btnAbout].forEach(b => {
                if (b) {
                    b.classList.remove('border-brand-500', 'text-brand-600');
                    b.classList.add('border-transparent', 'text-slate-500');
                }
            });
            // Hide all tabs
            [tabApi, tabMeta, tabAbout].forEach(t => {
                if (t) t.classList.add('hidden');
            });
            
            if (tabName === 'api') {
                if (btnApi) {
                    btnApi.classList.add('border-brand-500', 'text-brand-600');
                    btnApi.classList.remove('border-transparent', 'text-slate-500');
                }
                if (tabApi) tabApi.classList.remove('hidden');
                if (btnSave) btnSave.classList.remove('hidden');
            } else if (tabName === 'metadata') {
                if (btnMeta) {
                    btnMeta.classList.add('border-brand-500', 'text-brand-600');
                    btnMeta.classList.remove('border-transparent', 'text-slate-500');
                }
                if (tabMeta) tabMeta.classList.remove('hidden');
                if (btnSave) btnSave.classList.remove('hidden');
                
                // Load latest JSON from API
                fetch('/api/config/metadata')
                    .then(r => r.json())
                    .then(data => {
                        const el = document.getElementById('settingsMetadataJson');
                        if (el) el.value = JSON.stringify(data, null, 2);
                    })
                    .catch(err => {
                        showToast('加载元数据配置失败: ' + err, 'error');
                    });
            } else if (tabName === 'about') {
                if (btnAbout) {
                    btnAbout.classList.add('border-brand-500', 'text-brand-600');
                    btnAbout.classList.remove('border-transparent', 'text-slate-500');
                }
                if (tabAbout) tabAbout.classList.remove('hidden');
                if (btnSave) btnSave.classList.add('hidden');
                
                // Refresh update status in About tab
            }
        };

        // Reset Metadata to High school math template
        window.resetMetadataToDefault = function(version = 'A') {
            const versionName = version === 'B' ? '人教B版' : (version === 'S' ? '苏教版' : (version === 'H' ? '沪教版' : '人教A版'));
            if (!confirm(`确认要将所有题型、难度和学段重置为默认的【${versionName}】配置模板吗？这不会修改您的数据库题目，但会替换下方编辑框的内容（需点击保存后生效）。`)) {
                return;
            }

            fetch('/api/config/curriculum-presets/' + encodeURIComponent(version))
                .then(response => {
                    if (!response.ok) {
                        throw new Error('HTTP ' + response.status);
                    }
                    return response.json();
                })
                .then(data => {
                    if (!data || !data.metadata || !data.metadata.curriculum) {
                        throw new Error('教材大纲预设响应格式错误');
                    }
                    document.getElementById('settingsMetadataJson').value = JSON.stringify(data.metadata, null, 2);
                    showToast(`已加载默认【${data.name || versionName}】配置模板，请点击最下方的 [保存配置] 按钮进行保存并应用。`);
                })
                .catch(error => {
                    showToast('加载教材大纲预设失败: ' + error.message, 'error');
                });
        };

        window.changeTheme = function(themeName, save = true) {
            const themes = ['theme-obsidian', 'theme-violet', 'theme-emerald', 'theme-ocean', 'theme-amber', 'theme-crimson'];
            
            // Remove all themes from document root and body
            themes.forEach(t => {
                document.documentElement.classList.remove(t);
                document.body.classList.remove(t);
            });
            
            // Apply selected theme
            const newThemeClass = `theme-${themeName}`;
            document.documentElement.classList.add(newThemeClass);
            document.body.classList.add(newThemeClass);

            // Update dropdown UI (Dot, Text, Checkmarks)
            const dot = document.getElementById('currentThemeDot');
            const nameSpan = document.getElementById('currentThemeName');
            if (dot && nameSpan) {
                const colorMap = {
                    'obsidian': '#0f172a',
                    'violet': '#8b5cf6',
                    'ocean': '#0ea5e9',
                    'emerald': '#10b981',
                    'amber': '#f59e0b',
                    'crimson': '#f43f5e'
                };
                dot.style.backgroundColor = colorMap[themeName] || '#0f172a';
                nameSpan.textContent = getThemeChineseName(themeName);
            }
            
            // Update check marks
            const themesOnly = ['obsidian', 'violet', 'ocean', 'emerald', 'amber', 'crimson'];
            themesOnly.forEach(t => {
                const check = document.getElementById(`check-${t}`);
                if (check) {
                    if (t === themeName) {
                        check.classList.remove('hidden');
                    } else {
                        check.classList.add('hidden');
                    }
                }
            });
            
            if (save) {
                localStorage.setItem('theme-color', themeName);
                if (typeof showToast === 'function') {
                    showToast(`已切换至 ${getThemeChineseName(themeName)} 配色`);
                }
            }
        };

        // Dropdown toggle logic
        window.toggleThemeDropdown = function(event) {
            event.stopPropagation();
            const menu = document.getElementById('themeDropdownMenu');
            const arrow = document.getElementById('themeDropdownArrow');
            if (!menu) return;
            
            const isOpen = !menu.classList.contains('pointer-events-none');
            if (isOpen) {
                closeThemeDropdown();
            } else {
                menu.classList.remove('scale-90', 'opacity-0', 'pointer-events-none');
                menu.classList.add('scale-100', 'opacity-100');
                const themeDropdownButton = document.getElementById('themeDropdownBtn');
                if (themeDropdownButton) themeDropdownButton.setAttribute('aria-expanded', 'true');
                if (arrow) arrow.classList.add('rotate-180');
                
                // Add click listener to close when clicking outside
                document.addEventListener('click', closeThemeDropdownOnce);
            }
        };
        
        function closeThemeDropdown() {
            const menu = document.getElementById('themeDropdownMenu');
            const arrow = document.getElementById('themeDropdownArrow');
            if (!menu) return;
            menu.classList.add('scale-90', 'opacity-0', 'pointer-events-none');
            menu.classList.remove('scale-100', 'opacity-100');
            const themeDropdownButton = document.getElementById('themeDropdownBtn');
            if (themeDropdownButton) themeDropdownButton.setAttribute('aria-expanded', 'false');
            if (arrow) arrow.classList.remove('rotate-180');
            document.removeEventListener('click', closeThemeDropdownOnce);
        }
        
        function closeThemeDropdownOnce() {
            closeThemeDropdown();
        }

        window.selectTheme = function(themeName) {
            window.changeTheme(themeName);
            closeThemeDropdown();
        };

        // Workspace Dropdown toggle logic
        window.toggleWorkspaceDropdown = function(event) {
            event.stopPropagation();
            const menu = document.getElementById('workspaceDropdownMenu');
            const arrow = document.getElementById('workspaceDropdownArrow');
            if (!menu) return;
            
            const isOpen = !menu.classList.contains('pointer-events-none');
            if (isOpen) {
                closeWorkspaceDropdown();
            } else {
                if (typeof closeThemeDropdown === 'function') closeThemeDropdown();
                menu.classList.remove('scale-90', 'opacity-0', 'pointer-events-none');
                menu.classList.add('scale-100', 'opacity-100');
                const workspaceDropdownButton = document.getElementById('workspaceDropdownBtn');
                if (workspaceDropdownButton) workspaceDropdownButton.setAttribute('aria-expanded', 'true');
                if (arrow) arrow.classList.add('rotate-180');
                document.addEventListener('click', closeWorkspaceDropdownOnce);
            }
        };

        function closeWorkspaceDropdown() {
            const menu = document.getElementById('workspaceDropdownMenu');
            const arrow = document.getElementById('workspaceDropdownArrow');
            if (!menu) return;
            menu.classList.add('scale-90', 'opacity-0', 'pointer-events-none');
            menu.classList.remove('scale-100', 'opacity-100');
            const workspaceDropdownButton = document.getElementById('workspaceDropdownBtn');
            if (workspaceDropdownButton) workspaceDropdownButton.setAttribute('aria-expanded', 'false');
            if (arrow) arrow.classList.remove('rotate-180');
            document.removeEventListener('click', closeWorkspaceDropdownOnce);
        }

        function closeWorkspaceDropdownOnce() {
            closeWorkspaceDropdown();
        }

        window.selectWorkspace = function(workspaceId, workspaceName) {
            const currentWorkspaceName = document.getElementById('currentWorkspaceName');
            if (currentWorkspaceName) {
                currentWorkspaceName.textContent = workspaceName;
            }

            const toggleSidebarBtn = document.getElementById('toggleSidebarBtn');
            if (toggleSidebarBtn) {
                if (workspaceId === 'paper') {
                    toggleSidebarBtn.classList.add('hidden');
                } else {
                    toggleSidebarBtn.classList.remove('hidden');
                }
            }

            // Keep exactly one workspace marked as active. The old code only
            // knew about bank/paper, so every other workspace (students, AI,
            // game) showed both bank and paper as checked.
            const workspaceMenuState = {
                bank: 'ws-btn-bank',
                paper: 'ws-btn-paper',
                students: 'ws-btn-students',
                module5: 'ws-btn-module5',
                game: 'ws-btn-game'
            };
            Object.entries(workspaceMenuState).forEach(([id, buttonId]) => {
                const active = id === workspaceId;
                const check = document.getElementById(`ws-check-${id}`);
                if (check) check.classList.toggle('hidden', !active);
                const button = document.getElementById(buttonId);
                if (button) button.classList.toggle('font-medium', active);
            });

            closeWorkspaceDropdown();

            // Desktop workspaces share one document scroller; a new workspace
            // should always start at its top instead of inheriting the previous
            // pane's scroll offset.
            try {
                const root = document.documentElement;
                const previousBehavior = root.style.scrollBehavior;
                root.style.scrollBehavior = 'auto';
                window.scrollTo(0, 0);
                root.style.scrollBehavior = previousBehavior;
            } catch (e) {
                window.scrollTo(0, 0);
            }
        };

        // Editor panes no longer own a scrollbar on desktop. Keep the historical
        // "jump back to the editor title" behaviour by resetting both the editor
        // element (mobile split-pane layout) and the document scroller.
        window.scrollEditorToTop = function() {
            const editor = document.getElementById('editorSection');
            if (editor) editor.scrollTop = 0;
            const scroller = document.scrollingElement || document.documentElement;
            if (!scroller || scroller.scrollTop <= 0) return;
            const root = document.documentElement;
            const previousBehavior = root.style.scrollBehavior;
            root.style.scrollBehavior = 'auto';
            scroller.scrollTop = 0;
            root.style.scrollBehavior = previousBehavior;
        };

        let isSidebarCollapsed = false;
        let lastSidebarWidth = 320;
        let lastPreviewWidth = 450;

        window.toggleSidebarCollapse = function() {
            const sidebar = document.getElementById('sidebarSection');
            const preview = document.getElementById('previewSection');
            const resizer = document.getElementById('resizer-1');
            const toggleBtn = document.getElementById('toggleSidebarBtn');
            if (!sidebar) return;
            
            if (!isSidebarCollapsed) {
                // Collapse
                const currentSidebarWidth = parseFloat(getComputedStyle(sidebar).width) || 320;
                if (currentSidebarWidth > 50) lastSidebarWidth = currentSidebarWidth;
                
                if (preview) {
                    const currentPreviewWidth = parseFloat(getComputedStyle(preview).width) || 450;
                    if (currentPreviewWidth > 100) lastPreviewWidth = currentPreviewWidth;
                }

                sidebar.style.transition = 'width 0.25s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.2s ease';
                sidebar.style.width = '0px';
                sidebar.style.minWidth = '0px';
                sidebar.style.opacity = '0';
                sidebar.style.pointerEvents = 'none';
                if (resizer) resizer.style.display = 'none';
                if (toggleBtn) {
                    toggleBtn.classList.add('text-brand-600', 'bg-slate-100/80');
                    toggleBtn.setAttribute('title', '展开左侧题库栏');
                }
                const toggleIcon = document.getElementById('toggleSidebarIcon');
                if (toggleIcon) {
                    toggleIcon.classList.remove('fa-angles-left');
                    toggleIcon.classList.add('fa-angles-right');
                }

                // Expand preview panel proportionally to 40% window width (60:40 ratio with editor)
                if (preview) {
                    const windowWidth = window.innerWidth || document.documentElement.clientWidth || 1400;
                    const targetPreviewWidth = Math.min(Math.max(Math.round(windowWidth * 0.40), 480), 750);
                    preview.style.transition = 'width 0.25s cubic-bezier(0.4, 0, 0.2, 1)';
                    preview.style.width = targetPreviewWidth + 'px';
                }

                isSidebarCollapsed = true;
                setTimeout(() => {
                    if (preview && isSidebarCollapsed) preview.style.transition = '';
                }, 260);
            } else {
                // Expand
                sidebar.style.transition = 'width 0.25s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.2s ease';
                sidebar.style.width = `${lastSidebarWidth}px`;
                sidebar.style.minWidth = '';
                sidebar.style.opacity = '1';
                sidebar.style.pointerEvents = 'auto';
                if (resizer) resizer.style.display = 'block';
                if (toggleBtn) {
                    toggleBtn.classList.remove('text-brand-600', 'bg-slate-100/80');
                    toggleBtn.setAttribute('title', '收起左侧题库栏');
                }
                const toggleIcon = document.getElementById('toggleSidebarIcon');
                if (toggleIcon) {
                    toggleIcon.classList.remove('fa-angles-right');
                    toggleIcon.classList.add('fa-angles-left');
                }

                // Restore preview panel to previous width
                if (preview) {
                    preview.style.transition = 'width 0.25s cubic-bezier(0.4, 0, 0.2, 1)';
                    preview.style.width = `${lastPreviewWidth}px`;
                }

                isSidebarCollapsed = false;
                setTimeout(() => {
                    if (!isSidebarCollapsed) {
                        sidebar.style.transition = '';
                        if (preview) preview.style.transition = '';
                    }
                }, 260);
            }
        };

        window.toggleDarkMode = function() {
            const isDark = document.documentElement.classList.toggle('dark');
            document.body.classList.toggle('dark', isDark);
            
            localStorage.setItem('dark-mode', isDark);
            updateDarkModeIcon(isDark);
            
            if (typeof showToast === 'function') {
                showToast(isDark ? '已开启优雅夜间模式 🌙' : '已返回亮色模式 ☀️');
            }
        };

        function getThemeChineseName(themeName) {
            const names = {
                'obsidian': '曜石黑',
                'violet': '罗兰紫',
                'emerald': '翡翠绿',
                'ocean': '深海蓝',
                'amber': '琥珀橙',
                'crimson': '玫瑰红'
            };
            return names[themeName] || themeName;
        }

        function updateDarkModeIcon(isDark) {
            const btn = document.getElementById('darkModeBtn');
            if (btn) {
                btn.innerHTML = isDark 
                    ? '<i class="fa-solid fa-sun text-xs text-amber-500"></i>' 
                    : '<i class="fa-solid fa-moon text-xs"></i>';
                btn.title = isDark ? '切换亮色模式' : '切换夜间模式';
            }
        }

        function initTheme() {
            const savedTheme = localStorage.getItem('theme-color') || 'violet';
            const savedDarkMode = localStorage.getItem('dark-mode') === 'true';
            
            // Apply saved theme color without triggering toast
            window.changeTheme(savedTheme, false);
            
            // Apply saved dark mode status
            if (savedDarkMode) {
                document.documentElement.classList.add('dark');
                document.body.classList.add('dark');
                updateDarkModeIcon(true);
            } else {
                document.documentElement.classList.remove('dark');
                document.body.classList.remove('dark');
                updateDarkModeIcon(false);
            }
        }

        // Initialize theme and check update on DOMContentLoaded
        document.addEventListener('DOMContentLoaded', () => {
            initTheme();
        });

        /**
         * =========================================================================
         * 全局极速自定义 Tooltip 悬浮提示系统 (Global Fast Tooltip System)
         * =========================================================================
         * 自动接管全局所有带有 title 与 data-tooltip 属性的按钮与元素：
         * 1. 移入按钮稳定停顿 0.5 秒 (500ms) 后平滑浮现提示文字。
         * 2. 移出按钮瞬间 0ms 立即消失隐藏，杜绝旧按钮文字滞留与残影。
         * 3. 滑入新按钮重新独立计时 0.5 秒，鼠标快速扫过不闪烁。
         * 4. 自动移除原生 title 属性暂存至 dataset.tooltip，防止 2 秒后原生浏览器气泡重叠打架。
         * 5. 智能自适应视口边缘碰撞与上下翻转，点击、滚动与按键时即刻淡出隐藏。
         */
        (function initGlobalFastTooltip() {
            let tooltipEl = null;
            let showTimer = null;
            let activeTarget = null;
            const SHOW_DELAY = 500; // 首次悬停停顿 0.5 秒 (500ms) 后显示
            const OFFSET_Y = 6;     // 与目标元素的垂直微间距

            function ensureTooltipElement() {
                if (!tooltipEl) {
                    tooltipEl = document.createElement('div');
                    tooltipEl.className = 'global-tooltip';
                    tooltipEl.setAttribute('role', 'tooltip');
                    tooltipEl.setAttribute('aria-hidden', 'true');
                    document.body.appendChild(tooltipEl);
                }
                return tooltipEl;
            }

            function getTooltipText(element) {
                if (!element || element.nodeType !== 1) return '';
                // 1. 优先读取已缓存或声明的 data-tooltip
                if (element.dataset && element.dataset.tooltip) {
                    return element.dataset.tooltip.trim();
                }
                // 2. 自动捕获原生 title 并抹除原生属性以防原生 2s 延迟黑框弹出
                if (element.hasAttribute('title')) {
                    const rawTitle = element.getAttribute('title') || '';
                    if (rawTitle.trim()) {
                        element.dataset.tooltip = rawTitle.trim();
                        element.removeAttribute('title');
                        return rawTitle.trim();
                    }
                }
                return '';
            }

            function positionTooltip(target, el) {
                const rect = target.getBoundingClientRect();
                if (rect.width === 0 && rect.height === 0) return;

                // 强制测量当前 tooltip 尺寸
                el.style.left = '0px';
                el.style.top = '0px';
                const tipWidth = el.offsetWidth || 100;
                const tipHeight = el.offsetHeight || 28;
                const viewportWidth = window.innerWidth;
                const viewportHeight = window.innerHeight;

                // 水平居中计算并进行安全边缘 Clamp (左右保留 8px 安全边距)
                let left = rect.left + (rect.width - tipWidth) / 2;
                left = Math.max(8, Math.min(left, viewportWidth - tipWidth - 8));

                // 垂直定位计算：优先放置在下方，若下方空间不足则放置在上方
                let top = rect.bottom + OFFSET_Y;
                if (top + tipHeight > viewportHeight - 8) {
                    top = rect.top - tipHeight - OFFSET_Y;
                }
                if (top < 8) {
                    top = 8;
                }

                el.style.left = Math.round(left) + 'px';
                el.style.top = Math.round(top) + 'px';
            }

            function hideImmediately() {
                if (showTimer) {
                    clearTimeout(showTimer);
                    showTimer = null;
                }
                if (tooltipEl) {
                    tooltipEl.classList.remove('is-visible');
                    tooltipEl.setAttribute('aria-hidden', 'true');
                }
                activeTarget = null;
            }

            function scheduleShow(target, text) {
                hideImmediately();
                activeTarget = target;
                showTimer = setTimeout(() => {
                    if (!target || !target.isConnected || activeTarget !== target) return;
                    const el = ensureTooltipElement();
                    el.textContent = text;
                    positionTooltip(target, el);
                    el.classList.add('is-visible');
                    el.setAttribute('aria-hidden', 'false');
                }, SHOW_DELAY);
            }

            // 全局捕获 mouseover 事件代理
            document.addEventListener('mouseover', (e) => {
                const target = e.target && e.target.closest ? e.target.closest('[title], [data-tooltip]') : null;
                if (!target) {
                    if (activeTarget && !e.target.closest('.global-tooltip')) {
                        hideImmediately();
                    }
                    return;
                }

                const text = getTooltipText(target);
                if (!text) {
                    hideImmediately();
                    return;
                }

                if (activeTarget === target) {
                    return;
                }

                scheduleShow(target, text);
            }, true);

            // 鼠标移出目标：立即瞬间隐藏，绝不滞留
            document.addEventListener('mouseout', (e) => {
                const target = e.target && e.target.closest ? e.target.closest('[title], [data-tooltip]') : null;
                if (target && target === activeTarget) {
                    if (!e.relatedTarget || !target.contains(e.relatedTarget)) {
                        hideImmediately();
                    }
                }
            }, true);

            // 点击、触控、滚动或按键时瞬间隐藏，绝不遮挡操作
            ['mousedown', 'pointerdown', 'touchstart', 'wheel', 'scroll'].forEach((evtName) => {
                window.addEventListener(evtName, hideImmediately, { passive: true, capture: true });
            });

            document.addEventListener('keydown', (e) => {
                if (e.key === 'Escape') hideImmediately();
            });

            window.addEventListener('blur', hideImmediately);
        })();
