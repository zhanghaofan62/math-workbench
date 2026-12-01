/*!
 * question-note.js — 题目笔记共用组件（文字笔记 + 手写笔记 + 历史笔记）
 *
 * 供任意题卡挂载：模块六备课台（题下内嵌面板）、模块二组卷（每道题「写笔记」按钮）
 * 与模块七/错题本卡片。笔记本体仍走既有接口：GET/POST /api/handout/notes、
 * POST /api/handout/notes/{id}/sync。
 *
 * 手写背景是题干的 DOM 副本（1.16.0 起）：不再用 html2canvas 栅格化，所以换设备也不会
 * 出现「截图里字母数字和中文不在同一行」。详见 ensureBackground / buildPaperClone 的注释。
 *
 * 无构建、无第三方依赖；样式由本文件自注入，统一 qn- 前缀，避免与页面样式互相污染。
 */
(function () {
    'use strict';

    if (window.QuestionNote) return;

    var VERSION = '1.16.0';
    var MIN_HEIGHT = 280;
    var MAX_HEIGHT = 2000;
    var DEFAULT_HEIGHT = 620;
    var DEFAULT_COLOR = '#7C3AED';
    // 默认用细笔：老师反馈一上手选中号写字偏粗，细笔更像平时批注
    var DEFAULT_PEN_SIZE = 2.5;
    // 橡皮三档直径（见下方 [data-eraser-size] 按钮）；跨题目、跨刷新记忆，默认取中间档
    var DEFAULT_ERASER_SIZE = 24;
    var ERASER_SIZES = [12, 24, 40];
    var ERASER_STORAGE_KEY = 'questionNoteEraserSize';
    // 橡皮方式：整笔（碰到哪一笔就删掉整笔，Notability 式，默认）或局部（只擦掉碰到的一小块）
    var ERASER_MODE_KEY = 'questionNoteEraserMode';
    var ERASER_HIT_PAD = 1.5;          // 命中判定额外容差（CSS px），避免「差一点碰到」擦不掉
    // 撤销/重做栈上限（一步 = 一次落笔、一次整笔擦除拖拽或一次清空）
    var INK_UNDO_LIMIT = 60;
    // 画完停笔不动多久后把「大致是直线」的一笔吸附成标准直线（Notability 式）
    var HOLD_STRAIGHTEN_MS = 650;
    // 太短的笔画不吸附，避免点一下、划一小道也被拉成直线
    var HOLD_STRAIGHTEN_MIN_LENGTH = 60;
    // 手写时锁定页面缩放（防手掌/手指误碰放大）：默认开启，放开后记住这台设备的选择
    var ZOOM_LOCK_KEY = 'questionNoteZoomLock';
    // 手写区内部的两指缩放：把题目截图和笔迹一起放大，专门对一小块区域写笔记。
    // 这是「主动手势」，和上面的页面缩放锁定互不影响：锁定只挡整页/浏览器缩放。
    var VIEW_MIN_SCALE = 1;
    var VIEW_MAX_SCALE = 3.2;
    // 放大后单指拖动的起手阈值（CSS px）：小于它不移动，避免轻点/手抖就把题目挪走
    var FINGER_PAN_START_PX = 6;
    // 手写背景里的题目配图放大：截图克隆时给图片打上目标宽度，onclone 里照这个宽度重排
    var FIGURE_UPSCALE_ATTR = 'data-qn-figure-width';
    // 放大要有度：单张配图最多占题干宽度 60%、最高 360 CSS px。
    // 再大就会把上方的题干顶出屏幕；需要看清细节时用手写区里的两指捏合放大。
    // 所有题目配图在笔记背景里统一靠左（与题干文字左边对齐），不再跟着题干右侧图栏靠右。
    var FIGURE_MAX_WIDTH_RATIO = 0.6;
    var FIGURE_MAX_HEIGHT = 360;
    var lastEraserSize = readStoredEraserSize();
    var STYLE_ID = 'questionNoteStyles';
    var TOAST_ID = 'questionNoteToast';

    var DRAFTS = new Map();    // qid -> 未保存草稿（文字 / 笔迹 / 高度 / 页签）
    var PANELS = new Map();    // qid -> { state, root }
    var SESSIONS = new Map();  // qid -> 最近一次打开时的上下文，供 DOM 重渲染后恢复
    var TOAST_TIMER = null;

    var STYLES = [
        '.qn-panel{margin-top:.9rem;border:1px solid #DDD6FE;border-radius:.85rem;background:#FCFBFF;overflow:hidden;text-align:left;scroll-margin-top:88px}',
        '.qn-panel *{box-sizing:border-box}',
        '.qn-head{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;padding:.55rem .7rem;background:#F5F3FF;border-bottom:1px solid #EDE9FE}',
        '.qn-title{font-size:.8rem;font-weight:600;color:#6D28D9;overflow-wrap:anywhere}',
        '.qn-tabs{display:flex;margin-left:auto;padding:2px;border-radius:.6rem;background:#EDE9FE}',
        '.qn-tabs button{padding:.38rem .8rem;border:0;border-radius:.5rem;font-size:.78rem;color:#6D28D9;background:transparent;min-height:32px;cursor:pointer}',
        '.qn-tabs button[data-active="1"]{background:#fff;font-weight:600;box-shadow:0 1px 2px rgba(15,23,42,.08)}',
        '.qn-actions{display:flex;align-items:center;gap:.4rem}',
        '.qn-actions button{padding:.42rem .8rem;border:1px solid #E2E8F0;border-radius:.55rem;background:#fff;font-size:.78rem;min-height:36px;color:#334155;cursor:pointer}',
        '.qn-actions button.is-primary{border-color:#8B5CF6;background:#8B5CF6;color:#fff}',
        '.qn-actions button:disabled{opacity:.55;cursor:wait}',
        '.qn-status{font-size:.72rem;color:#94A3B8}',
        '.qn-pane{padding:.7rem}',
        '.qn-pane[hidden]{display:none}',
        '.qn-pane textarea{display:block;width:100%;min-height:190px;padding:.7rem;border:1px solid #E2E8F0;border-radius:.6rem;font-size:.92rem;line-height:1.7;background:#fff;color:#0f172a;resize:vertical}',
        '.qn-pane textarea:focus{outline:none;border-color:#8B5CF6;box-shadow:0 0 0 3px rgba(139,92,246,.12)}',
        '.qn-hint{margin-top:.4rem;font-size:.72rem;color:#94A3B8}',
        '.qn-ink-tools{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem;margin-bottom:.55rem}',
        '.qn-tool{display:inline-flex;align-items:center;justify-content:center;gap:.25rem;padding:.38rem .65rem;border:1px solid #E2E8F0;border-radius:.55rem;background:#fff;font-size:.76rem;color:#475569;min-height:36px;cursor:pointer}',
        '.qn-tool[data-active="1"]{border-color:#8B5CF6;background:#EDE9FE;color:#6D28D9}',
        // 撤销/前进在没有可撤销（可重做）的一步时置灰：看得见但点不动，避免误以为没反应
        '.qn-tool:disabled,.qn-tool[disabled]{opacity:.42;cursor:not-allowed}',
        '.qn-sep{width:1px;height:20px;background:#E2E8F0}',
        '.qn-size-group{display:inline-flex;align-items:center;gap:.35rem}',
        '.qn-size-group[hidden]{display:none}',
        '.qn-size-cap{font-size:.72rem;color:#94A3B8}',
        '.qn-eraser-dot{display:inline-block;border-radius:999px;background:#CBD5E1;vertical-align:middle}',
        '.qn-dot{width:30px;height:30px;border-radius:999px;border:2px solid #fff;box-shadow:0 0 0 1px #E2E8F0;cursor:pointer;padding:0}',
        '.qn-dot[data-active="1"]{box-shadow:0 0 0 2px #8B5CF6}',
        '.qn-bg-toggle{display:inline-flex;align-items:center;gap:.35rem;margin-left:auto;font-size:.76rem;color:#475569;cursor:pointer}',
        '.qn-bg-toggle input{width:18px;height:18px;accent-color:#8B5CF6}',
        // 手写锁定缩放：只关闭双指/双击放大，单指滚动照旧；作用到整页，手落到手写区外也不会放大
        'html.qn-zoom-locked,html.qn-zoom-locked body{touch-action:pan-x pan-y}',
        // 手写区单独成层：笔迹更新只重绘这一块，不会连带整张题目卡/整页重绘（iPad 上差别明显）
        '.qn-stack{position:relative;width:100%;height:620px;border:1px dashed #C4B5FD;border-radius:.6rem;overflow:hidden;background:#fff;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;contain:paint;will-change:transform;transform:translateZ(0)}',
        '.qn-stack canvas{position:absolute;inset:0;display:block;width:100%;height:100%;-webkit-touch-callout:none}',
        // 背景是题干的「活的 DOM 副本」，不是 html2canvas 截图：排版、字体、公式和题卡完全一致，
        // 也不会再出现「字母数字不在同一行」这类截图引擎自己的排版偏差。
        '.qn-paper{position:absolute;inset:0;overflow:hidden;background:#fff;color:#0f172a;pointer-events:none;z-index:0}',
        '.qn-paper[hidden]{display:none}',
        // 副本按题卡原始宽度排版，再整体 scale 到手写区宽度；缩放/平移都由这层 transform 承担
        '.qn-paper-inner{position:absolute;left:0;top:0;transform-origin:0 0;will-change:transform}',
        '.qn-paper-inner *{pointer-events:none}',
        '.qn-report{position:absolute;left:8px;top:8px;right:8px;z-index:1;padding:.5rem .6rem;border-radius:.5rem;background:rgba(255,255,255,.94);border:1px solid #E2E8F0;color:#64748B;font-size:12px;line-height:1.5}',
        '.qn-report[hidden]{display:none}',
        '.qn-stack canvas.qn-ink{z-index:2;touch-action:none;cursor:crosshair}',
        // 橡皮擦：跟着指针显示一个和实际擦除直径一样大的圈（小 12 / 中 24 / 大 40）
        '.qn-stack[data-eraser="1"] canvas.qn-ink{cursor:none}',
        '.qn-eraser-ring{position:absolute;left:0;top:0;z-index:3;display:none;width:24px;height:24px;border:1.5px solid #6D28D9;border-radius:50%;background:rgba(139,92,246,.16);box-shadow:0 0 0 1px rgba(255,255,255,.95),inset 0 0 0 1px rgba(255,255,255,.95);transform:translate(-50%,-50%);pointer-events:none}',
        '.qn-eraser-ring::after{content:"";position:absolute;left:50%;top:50%;width:4px;height:4px;border-radius:50%;background:#6D28D9;transform:translate(-50%,-50%);opacity:.75}',
        // 整笔橡皮用红色圈，和局部橡皮（紫色圈）一眼区分
        '.qn-stack[data-eraser-mode="whole"] .qn-eraser-ring{border-color:#DC2626;background:rgba(220,38,38,.14)}',
        '.qn-stack[data-eraser-mode="whole"] .qn-eraser-ring::after{background:#DC2626}',
        // 两指捏合放大后，右上角浮出缩放倍率；点一下恢复原始大小
        '.qn-zoom-chip{display:none;position:absolute;right:8px;top:8px;z-index:4;align-items:center;gap:.25rem;padding:.22rem .55rem;border:1px solid #C4B5FD;border-radius:999px;background:rgba(255,255,255,.94);color:#6D28D9;font-size:11px;line-height:1.2;cursor:pointer;box-shadow:0 1px 4px rgba(15,23,42,.14);touch-action:manipulation}',
        '.qn-zoom-chip i{font-size:10px}',
        '.qn-eraser-mode{display:inline-flex;align-items:center;gap:.35rem}',
        '.qn-eraser-mode[hidden]{display:none}',
        '.qn-retry{margin-left:.35rem;border:1px solid #C4B5FD;background:#fff;color:#6D28D9;border-radius:.4rem;padding:.1rem .5rem;font-size:11px;cursor:pointer}',
        '.qn-retry[hidden]{display:none}',
        '.qn-resize{height:32px;display:flex;align-items:center;justify-content:center;cursor:ns-resize;touch-action:none;user-select:none;-webkit-user-select:none}',
        '.qn-resize::before{content:"";width:72px;height:5px;border-radius:999px;background:#C4B5FD}',
        '.qn-resize:active::before{background:#8B5CF6}',
        '.qn-meta{display:flex;justify-content:space-between;align-items:center;gap:.5rem;padding:.1rem .1rem 0;font-size:.72rem;color:#94A3B8}',
        '.qn-capturing{font-size:.72rem;color:#8B5CF6}',
        '.qn-history{border-top:1px solid #EDE9FE;padding:.55rem .7rem}',
        '.qn-history summary{font-size:.76rem;color:#64748B;cursor:pointer}',
        '.qn-history-list{max-height:320px;overflow-y:auto;margin-top:.5rem;display:flex;flex-direction:column;gap:.5rem}',
        '.qn-history-item{border:1px solid #F1F5F9;border-radius:.5rem;padding:.5rem}',
        '.qn-history-meta{font-size:11px;color:#94A3B8;margin-bottom:.25rem}',
        '.qn-history-body{color:#334155;white-space:pre-wrap;font-size:.8rem;line-height:1.6;overflow-wrap:anywhere}',
        '.qn-history-ink{font-size:11px;color:#7C3AED;margin-top:.25rem}',
        '.qn-ink-preview{display:block;margin-top:.35rem;max-width:100%;max-height:210px;border:1px solid #EDE9FE;border-radius:.4rem;background:#fff}',
        '.qn-sync{margin-top:.25rem;font-size:11px;color:#6D28D9;background:none;border:0;padding:0;cursor:pointer;text-decoration:underline}',
        '.qn-sync:disabled{opacity:.6;cursor:default}',
        '.qn-sync.is-disabled{opacity:.6;text-decoration:none;cursor:default}',
        '.qn-empty{color:#94A3B8;font-size:.8rem;margin:0}',
        '.qn-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);padding:.6rem 1rem;border-radius:.7rem;background:rgba(30,41,59,.92);color:#fff;font-size:.82rem;z-index:9999;opacity:0;transition:opacity .18s;pointer-events:none}',
        '.qn-toast.is-show{opacity:1}',
        '@media (pointer:coarse){.qn-tool,.qn-actions button{min-height:42px}.qn-tabs button{min-height:38px}}',
        '.dark .qn-panel{border-color:#4C1D95;background:#1e1b2e}',
        '.dark .qn-head{background:#2A2350;border-bottom-color:#4C1D95}',
        '.dark .qn-title{color:#DDD6FE}',
        '.dark .qn-tabs{background:#3B2F6B}',
        '.dark .qn-tabs button{color:#DDD6FE}',
        '.dark .qn-tabs button[data-active="1"]{background:#1e1b2e}',
        '.dark .qn-actions button{background:#1e293b;border-color:#334155;color:#e2e8f0}',
        '.dark .qn-actions button.is-primary{background:#8B5CF6;border-color:#8B5CF6;color:#fff}',
        '.dark .qn-pane textarea{background:#0f172a;border-color:#334155;color:#e2e8f0}',
        '.dark .qn-tool{background:#1e293b;border-color:#334155;color:#cbd5e1}',
        '.dark .qn-tool[data-active="1"]{background:#3B2F6B;border-color:#8B5CF6;color:#DDD6FE}',
        '.dark .qn-bg-toggle{color:#cbd5e1}',
        '.dark .qn-history{border-top-color:#4C1D95}',
        '.dark .qn-history summary{color:#94A3B8}',
        '.dark .qn-history-item{border-color:#334155}',
        '.dark .qn-history-body{color:#e2e8f0}',
        '.dark .qn-sep{background:#334155}'
    ].join('\n');

    function ensureStyles() {
        if (document.getElementById(STYLE_ID)) return;
        var style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = STYLES;
        (document.head || document.documentElement).appendChild(style);
    }

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function clamp(value, low, high) {
        return Math.min(Math.max(value, low), high);
    }

    // 工具按钮的选中态用 data-active 而不是 class：
    // 备课台用的是 Tailwind Play CDN，它监听 class 变化并全量扫描整页 [class]，
    // 每切一次画笔/橡皮都扫一遍会让 iPad 明显发涩；data-* 不在它的监听范围里。
    function setActiveFlag(element, active) {
        if (!element) return;
        var value = active ? '1' : '0';
        if (element.getAttribute('data-active') !== value) element.setAttribute('data-active', value);
    }

    function toQuestionId(value) {
        var id = parseInt(value, 10);
        return isFinite(id) && id > 0 ? id : null;
    }

    function readStorage(key) {
        try {
            return window.localStorage ? window.localStorage.getItem(key) : null;
        } catch (error) {
            return null;
        }
    }

    function writeStorage(key, value) {
        try {
            if (window.localStorage) window.localStorage.setItem(key, value);
        } catch (error) {
            /* 隐私模式下 localStorage 不可写，忽略 */
        }
    }

    function readStoredEraserSize() {
        var stored = Number(readStorage(ERASER_STORAGE_KEY));
        return ERASER_SIZES.indexOf(stored) >= 0 ? stored : DEFAULT_ERASER_SIZE;
    }

    function showToast(text) {
        var el = document.getElementById(TOAST_ID);
        if (!el) {
            el = document.createElement('div');
            el.id = TOAST_ID;
            el.className = 'qn-toast';
            el.setAttribute('role', 'status');
            el.setAttribute('aria-live', 'polite');
            document.body.appendChild(el);
        }
        el.textContent = text;
        el.classList.add('is-show');
        clearTimeout(TOAST_TIMER);
        TOAST_TIMER = setTimeout(function () {
            el.classList.remove('is-show');
        }, 1600);
    }

    function apiRequest(path, options) {
        var opts = Object.assign({ headers: {} }, options || {});
        if (opts.method && opts.method !== 'GET') {
            opts.headers['X-Local-Token'] = window.__localToken || '';
        }
        if (opts.body) opts.headers['Content-Type'] = 'application/json';
        return fetch(path, opts).then(function (response) {
            return response.json().catch(function () {
                return {};
            }).then(function (data) {
                if (!response.ok) {
                    throw new Error(data.detail || ('请求失败 ' + response.status));
                }
                return data;
            });
        });
    }

    function resolveElement(selector, element) {
        if (element && element.isConnected) return element;
        if (selector) {
            try {
                return document.querySelector(selector);
            } catch (error) {
                return null;
            }
        }
        return null;
    }

    // ------------------------------------------------------------------
    // 会话上下文：DOM 被重新渲染后，用同一份上下文恢复题下笔记面板
    // ------------------------------------------------------------------
    function mergeSession(qid, options) {
        options = options || {};
        var previous = SESSIONS.get(qid) || {};
        var session = {
            questionId: qid,
            label: options.label != null ? String(options.label) : (previous.label || ('#' + qid)),
            host: options.host || null,
            hostSelector: options.hostSelector || previous.hostSelector || null,
            captureEl: options.captureEl || null,
            captureSelector: options.captureSelector || previous.captureSelector || null,
            unitId: options.unitId != null ? options.unitId : (previous.unitId != null ? previous.unitId : null),
            lessonId: options.lessonId != null ? options.lessonId : (previous.lessonId != null ? previous.lessonId : null),
            studentId: options.studentId != null ? options.studentId : (previous.studentId != null ? previous.studentId : null),
            kind: options.kind || previous.kind || 'prep',
            tabStorageKey: options.tabStorageKey || previous.tabStorageKey || 'handoutNoteTab',
            penOnlyStorageKey: options.penOnlyStorageKey || previous.penOnlyStorageKey || 'handoutPenOnly',
            defaultTab: options.defaultTab || previous.defaultTab || 'ink',
            exclusive: options.exclusive !== false,
            background: options.background !== false,
            onSaved: options.onSaved || previous.onSaved || null,
            onClosed: options.onClosed || previous.onClosed || null
        };
        SESSIONS.set(qid, session);
        return session;
    }

    function stashDraft(state) {
        if (!state) return null;
        var draft = {
            body: state.textarea.value,
            strokes: state.strokes,
            height: state.height,
            autoHeight: state.autoHeight,
            bgOn: state.bgOn,
            eraserSize: state.eraserSize,
            tab: state.tab,
            w: state.cssW,
            dirty: !!state.dirty
        };
        DRAFTS.set(state.qid, draft);
        return draft;
    }

    // ------------------------------------------------------------------
    // 面板骨架
    // ------------------------------------------------------------------
    function initialTab(draft, session) {
        if (draft.tab === 'text' || draft.tab === 'ink') return draft.tab;
        var strokes = draft.strokes || [];
        if (draft.body && !strokes.length) return 'text';
        var remembered = readStorage(session.tabStorageKey);
        if (remembered === 'text' || remembered === 'ink') return remembered;
        return session.defaultTab === 'ink' ? 'ink' : 'text';
    }

    function buildPanel(session, host, captureEl) {
        var qid = session.questionId;
        var draft = DRAFTS.get(qid) || {};
        var root = document.createElement('section');
        root.className = 'qn-panel';
        root.dataset.qnPanel = String(qid);
        root.setAttribute('aria-label', '题目笔记');
        root.innerHTML =
            '<div class="qn-head">' +
                '<div class="qn-title"><i class="fa-solid fa-pen" aria-hidden="true"></i> 笔记 · ' + esc(session.label) + '</div>' +
                '<div class="qn-tabs" role="tablist">' +
                    '<button type="button" role="tab" data-tab="text">文字笔记</button>' +
                    '<button type="button" role="tab" data-tab="ink">手写笔记</button>' +
                '</div>' +
                '<div class="qn-actions">' +
                    '<span class="qn-status" role="status"></span>' +
                    '<button type="button" data-act="save" class="is-primary">保存</button>' +
                    '<button type="button" data-act="close">收起</button>' +
                '</div>' +
            '</div>' +
            '<div class="qn-pane" data-pane="text">' +
                '<textarea placeholder="思路、易错点、要追问学生的点……"></textarea>' +
                '<div class="qn-hint">文字和手写会作为同一份笔记保存到这道题，可随时在备课台继续编辑。</div>' +
            '</div>' +
            '<div class="qn-pane" data-pane="ink" hidden>' +
                '<div class="qn-ink-tools">' +
                    '<button type="button" class="qn-dot" data-color="#7C3AED" style="background:#7C3AED" title="紫色" aria-label="紫色"></button>' +
                    '<button type="button" class="qn-dot" data-color="#DC2626" style="background:#DC2626" title="红色" aria-label="红色"></button>' +
                    '<button type="button" class="qn-dot" data-color="#2563EB" style="background:#2563EB" title="蓝色" aria-label="蓝色"></button>' +
                    '<button type="button" class="qn-dot" data-color="#111827" style="background:#111827" title="黑色" aria-label="黑色"></button>' +
                    '<span class="qn-sep"></span>' +
                    '<span class="qn-size-group" data-size-group="pen">' +
                        '<button type="button" class="qn-tool" data-size="2.5">细</button>' +
                        '<button type="button" class="qn-tool" data-size="4.5">中</button>' +
                        '<button type="button" class="qn-tool" data-size="7">粗</button>' +
                    '</span>' +
                    '<span class="qn-size-group" data-size-group="eraser" hidden>' +
                        '<span class="qn-eraser-mode" data-eraser-mode-group>' +
                            '<button type="button" class="qn-tool" data-eraser-mode="whole" title="碰到哪一笔就删掉整笔（和 Notability 一样）">整笔</button>' +
                            '<button type="button" class="qn-tool" data-eraser-mode="local" title="只擦掉碰到的一小块，保留笔画其余部分">局部</button>' +
                        '</span>' +
                        '<span class="qn-size-cap">橡皮大小</span>' +
                        '<button type="button" class="qn-tool" data-eraser-size="12" title="小号橡皮"><i class="qn-eraser-dot" style="width:8px;height:8px" aria-hidden="true"></i>小</button>' +
                        '<button type="button" class="qn-tool" data-eraser-size="24" title="中号橡皮"><i class="qn-eraser-dot" style="width:13px;height:13px" aria-hidden="true"></i>中</button>' +
                        '<button type="button" class="qn-tool" data-eraser-size="40" title="大号橡皮"><i class="qn-eraser-dot" style="width:19px;height:19px" aria-hidden="true"></i>大</button>' +
                    '</span>' +
                    '<button type="button" class="qn-tool" data-act="eraser"><i class="fa-solid fa-eraser" aria-hidden="true"></i>橡皮</button>' +
                    '<button type="button" class="qn-tool" data-act="undo" title="撤销上一步操作：写字、擦除都算一步，按实际先后顺序回退"><i class="fa-solid fa-rotate-left" aria-hidden="true"></i>撤销</button>' +
                    '<button type="button" class="qn-tool" data-act="redo" title="重做：把刚才撤销的那一步重新做回来"><i class="fa-solid fa-rotate-right" aria-hidden="true"></i>前进</button>' +
                    '<button type="button" class="qn-tool" data-act="clear">清空</button>' +
                    '<button type="button" class="qn-tool" data-act="grow"><i class="fa-solid fa-up-right-and-down-left-from-center" aria-hidden="true"></i>加高</button>' +
                    '<button type="button" class="qn-tool" data-act="penonly" title="开启后手指不落墨，只认手写笔；单指拖动可移动视图"><i class="fa-solid fa-pen-fancy" aria-hidden="true"></i>仅笔</button>' +
                    '<button type="button" class="qn-tool" data-act="zoomlock" title="默认开启：手写时整页不会被手掌误碰放大；手写区里两指捏合仍可放大题目局部"><i class="fa-solid fa-lock" aria-hidden="true"></i>锁定缩放</button>' +
                    '<label class="qn-bg-toggle"><input type="checkbox" data-bg> 题目截图做背景</label>' +
                '</div>' +
                '<div class="qn-hint">画线时手停住约 0.6 秒，会自动吸附成标准直线；圆圈等其它形状不受影响。两指捏合放大题目，放大后单指拖动可上下左右移动视图（写字请用笔；橡皮模式下单指仍是擦除），点右上角倍率恢复原样。「撤销 / 前进」按操作先后回退：写一笔、擦一次都各算一步。吸附成直线后笔别离开屏幕，继续拖动可以调整这条线的末端点，松手定稿。</div>' +
                '<div class="qn-stack">' +
                    '<div class="qn-paper a4-paper-sheet" aria-hidden="true"><div class="qn-paper-inner"></div></div>' +
                    '<div class="qn-report" hidden></div>' +
                    '<canvas class="qn-ink"></canvas>' +
                    '<div class="qn-eraser-ring" aria-hidden="true"></div>' +
                    '<button type="button" class="qn-zoom-chip" data-act="zoomreset" title="点一下恢复题目原始大小"><i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i><span class="qn-zoom-label"></span></button>' +
                '</div>' +
                '<div class="qn-resize" title="上下拖动，调整手写区高度"></div>' +
                '<div class="qn-meta"><span class="qn-size-label"></span><span class="qn-capturing"></span>' +
                    '<button type="button" class="qn-retry" data-act="recapture" hidden>重新加载题目</button>' +
                '</div>' +
            '</div>' +
            '<details class="qn-history"><summary>这道题的历史笔记</summary><div class="qn-history-list"></div></details>';

        var state = {
            qid: qid,
            session: session,
            label: session.label,
            root: root,
            host: host,
            captureEl: captureEl,
            textarea: root.querySelector('textarea'),
            status: root.querySelector('.qn-status'),
            stack: root.querySelector('.qn-stack'),
            paper: root.querySelector('.qn-paper'),
            paperInner: root.querySelector('.qn-paper-inner'),
            report: root.querySelector('.qn-report'),
            inkCanvas: root.querySelector('canvas.qn-ink'),
            eraserRing: root.querySelector('.qn-eraser-ring'),
            zoomChip: root.querySelector('.qn-zoom-chip'),
            zoomLabel: root.querySelector('.qn-zoom-label'),
            retry: root.querySelector('[data-act="recapture"]'),
            captureHint: root.querySelector('.qn-capturing'),
            sizeLabel: root.querySelector('.qn-size-label'),
            history: root.querySelector('details.qn-history'),
            historyBox: root.querySelector('.qn-history-list'),
            historyLoaded: false,
            // 当前笔记 id：打开时载入最近一条，保存时按 id 更新同一条，不再每次新增
            noteId: null,
            noteLoaded: false,
            tab: initialTab(draft, session),
            strokes: draft.strokes || [],
            draftWidth: draft.w || 0,
            height: draft.height || DEFAULT_HEIGHT,
            autoHeight: draft.autoHeight !== false,
            bgOn: session.background !== false && draft.bgOn !== false,
            // 背景状态：DOM 副本按 bgSrcW 排版，再按 bgScale 缩到手写区宽度；
            // bgH 是缩放后的内容高度，用来撑手写区
            bgSrcW: 0,
            bgScale: 1,
            bgH: 0,
            bgReady: false,
            color: DEFAULT_COLOR,
            size: DEFAULT_PEN_SIZE,
            eraser: false,
            eraserSize: draft.eraserSize || lastEraserSize,
            // 橡皮默认整笔删除；只有用户主动选过「局部」（存 'local'）才保留像素擦除
            eraserWhole: readStorage(ERASER_MODE_KEY) !== 'local',
            erasing: null,          // 正在进行的整笔擦除拖拽 { pointerId, from }
            eraseGroup: null,        // 本次拖拽删掉的笔画 [{ stroke, index }]
            eraseSnapshot: null,     // 本次拖拽开始前的笔迹快照，抬手后作为「一步」进撤销栈
            // 手写撤销/重做：写一笔、整笔擦一次、清空一次各算一步，严格按操作先后回退，
            // 不再像旧实现那样「整笔擦除」独占一个优先恢复的栈。
            undoStack: [],           // 每项 = 某一步操作之前的 state.strokes 快照
            redoStack: [],           // 被撤销掉的步骤（前进时按相反顺序取回）
            currentUndoEntry: null,  // 正在画的这一笔对应的撤销项，触屏误触取消时要撤回
            undoBtn: null,
            redoBtn: null,
            bounds: new WeakMap(),   // stroke -> 包围盒缓存，避免 120Hz 下反复扫全部采样点
            eraseFrame: null,
            holdTimer: null,         // 停笔吸附直线的计时器
            penOnly: readStorage(session.penOnlyStorageKey) === '1',
            // 默认锁定页面缩放；只在「手写笔记」页签里生效，切到文字笔记即放开
            zoomLock: readStorage(ZOOM_LOCK_KEY) !== '0',
            // 手写区内部视图：zoom + pan 把截图与笔迹一起放大/平移（笔迹始终存内容坐标）
            zoom: 1,
            panX: 0,
            panY: 0,
            pinch: null,            // 正在进行的双指捏合 { d0, cx, cy, s0, px0, py0 }
            panGesture: null,       // 正在进行的单指拖动视图 { x, y, panX, panY, active }
            viewFrame: null,
            pendingView: null,
            cssW: 0,
            dpr: 1,
            current: null,
            drawFrame: null,
            drawnIndex: 0,
            dirty: draft.dirty === true
        };
        state.inkCtx = state.inkCanvas.getContext('2d');
        state.textarea.value = draft.body || '';
        root._qnState = state;

        bindPanel(state);
        return root;
    }

    function bindPanel(state) {
        var root = state.root;

        root.querySelectorAll('.qn-tabs button').forEach(function (button) {
            button.addEventListener('click', function () {
                switchTab(state, button.dataset.tab, true);
            });
        });
        root.querySelector('[data-act="close"]').addEventListener('click', function () {
            closePanel(state.qid);
        });
        root.querySelector('[data-act="save"]').addEventListener('click', function () {
            saveNote(state);
        });

        state.textarea.addEventListener('input', function () {
            markDirty(state);
        });

        root.querySelectorAll('[data-color]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.color = button.dataset.color;
                state.eraser = false;
                syncTools(state);
            });
        });
        root.querySelectorAll('[data-size]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.size = Number(button.dataset.size);
                state.eraser = false;
                syncTools(state);
            });
        });
        root.querySelectorAll('[data-eraser-size]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.eraserSize = Number(button.dataset.eraserSize);
                lastEraserSize = state.eraserSize;
                state.eraser = true;
                writeStorage(ERASER_STORAGE_KEY, String(state.eraserSize));
                syncTools(state);
                flashEraserRing(state);
            });
        });
        root.querySelectorAll('button[data-eraser-mode]').forEach(function (button) {
            button.addEventListener('click', function () {
                state.eraserWhole = button.dataset.eraserMode === 'whole';
                writeStorage(ERASER_MODE_KEY, state.eraserWhole ? 'whole' : 'local');
                state.eraser = true;
                syncTools(state);
                flashEraserRing(state);
                showToast(state.eraserWhole
                    ? '整笔橡皮：碰到哪一笔就删掉整笔，可用「撤销」恢复'
                    : '局部橡皮：只擦掉碰到的一小块');
            });
        });
        root.querySelector('[data-act="eraser"]').addEventListener('click', function () {
            state.eraser = !state.eraser;
            syncTools(state);
            if (state.eraser) flashEraserRing(state);
        });
        root.querySelector('[data-act="penonly"]').addEventListener('click', function () {
            state.penOnly = !state.penOnly;
            writeStorage(state.session.penOnlyStorageKey, state.penOnly ? '1' : '0');
            syncTools(state);
            showToast(state.penOnly ? '仅笔模式：手指不会落墨' : '手指也可以写了');
        });
        root.querySelector('[data-act="zoomlock"]').addEventListener('click', function () {
            state.zoomLock = !state.zoomLock;
            writeStorage(ZOOM_LOCK_KEY, state.zoomLock ? '1' : '0');
            syncTools(state);
            syncPageZoomLock();
            updateSizeLabel(state);
            showToast(state.zoomLock
                ? '已锁定页面缩放：手掌碰屏不会再放大整页；手写区里两指捏合仍可放大题目'
                : '已放开页面缩放：双指可以放大整页；手写区里两指捏合放大的是题目局部');
        });
        if (state.zoomChip) {
            state.zoomChip.addEventListener('click', function (event) {
                event.preventDefault();
                event.stopPropagation();
                resetView(state);
                showToast('已恢复题目原始大小');
            });
        }
        state.undoBtn = root.querySelector('[data-act="undo"]');
        state.redoBtn = root.querySelector('[data-act="redo"]');
        state.undoBtn.addEventListener('click', function () {
            stepInkHistory(state, 'undo');
        });
        state.redoBtn.addEventListener('click', function () {
            stepInkHistory(state, 'redo');
        });
        root.querySelector('[data-act="clear"]').addEventListener('click', function () {
            if (!state.strokes.length) return;
            if (!window.confirm('清空这道题的手写？')) return;
            pushInkUndo(state, state.strokes.slice());
            state.strokes = [];
            drawInk(state);
            markDirty(state);
            syncHistoryButtons(state);
        });
        root.querySelector('[data-act="grow"]').addEventListener('click', function () {
            state.autoHeight = false;
            applyCanvasSize(state, state.height + 260);
            markDirty(state);
        });

        var bgToggle = root.querySelector('[data-bg]');
        bgToggle.checked = state.bgOn;
        bgToggle.addEventListener('change', function () {
            state.bgOn = bgToggle.checked;
            if (state.bgOn) {
                ensureBackground(state);
            } else {
                clearPaper(state);
                updatePaperVisibility(state);
            }
            markDirty(state);
        });
        // 背景生成失败（找不到题卡 DOM）时可以原地重试，不用关掉再开背景
        if (state.retry) {
            state.retry.addEventListener('click', function () {
                clearPaper(state);
                state.bgOn = true;
                state.retry.hidden = true;
                bgToggle.checked = true;
                ensureBackground(state);
                markDirty(state);
            });
        }

        bindResize(state);
        bindDrawing(state);
        bindViewGesture(state);

        state.history.addEventListener('toggle', function () {
            if (!state.history.open || state.historyLoaded) return;
            state.historyLoaded = true;
            loadHistory(state.historyBox, state.qid, state.noteId);
        });

        var observer = new ResizeObserver(function () {
            if (!state.root.isConnected || !state.cssW) return;
            var width = state.stack.clientWidth;
            if (width && Math.abs(width - state.cssW) > 2) {
                // 转屏 / 侧栏开合后按宽度等比缩放笔迹，保证还贴在截图原位。
                // 视图缩放回到 1：宽度都变了，原来放大的区域已不再是同一块地方。
                var ratio = width / state.cssW;
                scaleStrokes(state, ratio);
                state.zoom = 1;
                state.panX = 0;
                state.panY = 0;
                var nextHeight = state.autoHeight ? state.height * ratio : state.height;
                applyCanvasSize(state, clamp(nextHeight, MIN_HEIGHT, MAX_HEIGHT));
            }
        });
        observer.observe(state.stack);
        root._qnObserver = observer;

        syncTools(state);
    }

    function bindResize(state) {
        state.root.querySelector('.qn-resize').addEventListener('pointerdown', function (event) {
            event.preventDefault();
            var handle = event.currentTarget;
            handle.setPointerCapture(event.pointerId);
            var startY = event.clientY;
            var startHeight = state.height;
            var frame = null;
            var queued = startHeight;
            var move = function (ev) {
                queued = clamp(startHeight + (ev.clientY - startY), MIN_HEIGHT, MAX_HEIGHT);
                if (frame) return;
                frame = window.requestAnimationFrame(function () {
                    frame = null;
                    applyCanvasSize(state, queued);
                });
            };
            var finish = function () {
                handle.removeEventListener('pointermove', move);
                handle.removeEventListener('pointerup', finish);
                handle.removeEventListener('pointercancel', finish);
                state.autoHeight = false;
                markDirty(state);
            };
            handle.addEventListener('pointermove', move);
            handle.addEventListener('pointerup', finish);
            handle.addEventListener('pointercancel', finish);
        });
    }

    // 手写：pointermove 只把采样点存起来，按帧合并成一条折线再画。
    // 这样 120Hz 的 Apple Pencil 不会一帧画十几条线段；收笔时也不再整块重绘
    // （旧实现每次 pointerup 都 clearRect + 重画全部笔迹，笔迹一多越写越卡）。
    //
    // 橡皮有两种（工具栏里「整笔 / 局部」切换）：
    //   · 整笔（默认，Notability 式）：在数据层做命中判定，碰到哪一笔就把那条笔迹
    //     整个从 state.strokes 里删掉再重绘；不留 destination-out 擦除记录，
    //     一次拖拽能连续擦掉多笔，撤销还能整组恢复。
    //   · 局部：老做法，沿指针把像素抠掉（记成 mode:'erase' 的笔迹）。
    function bindDrawing(state) {
        var canvas = state.inkCanvas;

        canvas.addEventListener('pointerdown', function (event) {
            // 手写笔落下：先结束可能还在收尾的捏合/拖动，笔尖优先
            if (event.pointerType === 'pen') {
                if (state.pinch) endPinch(state);
                if (state.panGesture) endPanGesture(state);
            }
            if (event.pointerType === 'mouse' && event.button !== 0) return;
            // 正在两指缩放：这一下落点属于捏合手势，不能落墨
            if (state.pinch) return;
            // 放大后（或「仅笔」）单指是拖动视图，不落墨
            if (event.pointerType === 'touch' && fingerPanEnabled(state)) return;
            // 手指/手写笔都要拿到指针捕获：即使两根手指里有一根先离开画布，
            // 也能继续收到移动/抬起事件（双指缩放靠触屏事件判定，捕获只是兜底）
            try { canvas.setPointerCapture(event.pointerId); } catch (error) { /* 忽略 */ }
            if (state.penOnly && event.pointerType === 'touch') return;
            if (state.current || state.erasing) return;
            event.preventDefault();
            var point = inkPos(state, event);
            if (state.eraser && state.eraserWhole) {
                state.erasing = { pointerId: event.pointerId, pointerType: event.pointerType, from: point };
                state.eraseGroup = [];
                // 整笔橡皮的一次拖拽 = 一步撤销：先记住擦之前的样子，抬手时若真删到笔画再入栈
                state.eraseSnapshot = state.strokes.slice();
                eraseAlongPath(state, point, point);
                placeEraserRing(state, event);
                return;
            }
            startStroke(state, event, point);
            placeEraserRing(state, event);
        });

        canvas.addEventListener('pointermove', function (event) {
            // 双指缩放/单指拖动期间：不擦、不画，只由 touch 事件更新视图
            if (state.pinch || state.panGesture) return;
            if (state.eraser) placeEraserRing(state, event);
            if (state.erasing) {
                if (state.erasing.pointerId !== event.pointerId) return;
                event.preventDefault();
                var point = inkPos(state, event);
                eraseAlongPath(state, state.erasing.from, point);
                state.erasing.from = point;
                return;
            }
            if (!state.current || state.current.pointerId !== event.pointerId) return;
            event.preventDefault();
            // 已经吸附成直线：这一笔就算定稿了，继续动笔就另起一笔接着画
            if (state.current.straightened) {
                // 已经吸附成直线，但笔还按在屏幕上：继续拖 = 拖动这条线的末端点。
                // 起点留在原来的落笔位置，末端跟到笔尖，画偏了可以按住不放直接修正。
                event.preventDefault();
                dragStraightenedEnd(state, inkPos(state, event));
                return;
            }
            if (appendStrokePoints(state, event)) scheduleHoldCheck(state);
            scheduleStrokeTail(state);
        });

        // 整笔擦除的收笔：把本次拖拽删掉的笔画打包成一步撤销
        var endErase = function (event) {
            if (!state.erasing) return;
            if (event && state.erasing.pointerId !== event.pointerId) return;
            if (state.eraseFrame) {
                window.cancelAnimationFrame(state.eraseFrame);
                state.eraseFrame = null;
                drawInk(state);
            }
            if (state.eraseGroup && state.eraseGroup.length) {
                // 一次拖拽删掉的笔画只算一步；快照是抬手前拍好的，撤销后能整组恢复
                pushInkUndo(state, state.eraseSnapshot || state.strokes.slice());
            }
            state.eraseSnapshot = null;
            state.eraseGroup = null;
            state.erasing = null;
            hideEraserRing(state);
            syncHistoryButtons(state);
        };
        // 双指捏合开始时，若第一根手指已经在擦，先把这一擦收尾（可撤销）
        state.endEraseGesture = function () {
            if (state.erasing) endErase();
        };

        var endStroke = function (event) {
            if (!state.current) return;
            if (event && state.current.pointerId !== event.pointerId) return;
            finishStroke(state);
        };
        var finish = function (event) {
            endErase(event);
            endStroke(event);
        };
        canvas.addEventListener('pointerup', finish);
        canvas.addEventListener('pointercancel', finish);
        canvas.addEventListener('pointerenter', function (event) {
            if (state.eraser && !state.pinch) placeEraserRing(state, event);
        });
        canvas.addEventListener('pointerleave', function (event) {
            hideEraserRing(state);
            if (state.erasing) {
                if (state.erasing.pointerId !== event.pointerId) return;
                if (event.buttons === 0) endErase(event);
                return;
            }
            if (!state.current) return;
            if (state.current.pointerId !== event.pointerId) return;
            if (event.buttons === 0) endStroke(event);
        });
    }

    // ------------------------------------------------------------------
    // 手写区内部的两指缩放 + 单指拖动视图（把题目放大来标注）
    //
    // 用触屏事件判定手势，和指针事件分工：手写笔/鼠标照旧走 pointer 落墨，
    // 双指只改缩放，放大后单指拖动平移视图。
    // 视图 = 内容坐标 × zoom + pan，截图和笔迹共用同一个变换，所以放大后写字仍贴在原处；
    // 保存的笔迹始终是内容坐标，缩放/平移不写进笔记，换设备打开还是原样。
    // ------------------------------------------------------------------
    function stackTouchList(state, touches) {
        var list = [];
        if (!touches) return list;
        for (var index = 0; index < touches.length; index += 1) {
            var touch = touches[index];
            if (!touch || !touch.target || !state.stack.contains(touch.target)) continue;
            // 落在缩放倍率按钮（以及其它按钮/链接）上的手指不参与手势，否则
            // touchstart 的 preventDefault 会把这个按钮的点击吞掉。
            if (touch.target.closest && touch.target.closest('button, a, input, label, summary, select, textarea')) continue;
            list.push(touch);
        }
        return list;
    }

    // 手写笔正在写字/擦除时，手指和手掌不能把手势抢走
    function penActive(state) {
        return Boolean(
            (state.current && state.current.pointerType === 'pen')
            || (state.erasing && state.erasing.pointerType === 'pen')
        );
    }

    // 单指拖动什么时候用来移动视图：
    //   · 「仅笔」开启：手指本来就不落墨，单指拖动自然应该移动题目；
    //   · 已经放大：单指拖动移动视图（写字用笔）；
    //   · 橡皮模式下仍然保留单指擦除，不抢橡皮。
    function fingerPanEnabled(state) {
        if (state.penOnly) return true;
        return state.zoom > 1.001 && !state.eraser;
    }

    function touchLocalPoint(state, touch) {
        var rect = state.stack.getBoundingClientRect();
        return [touch.clientX - rect.left, touch.clientY - rect.top];
    }

    function pinchGeometry(state, touches) {
        var first = touchLocalPoint(state, touches[0]);
        var second = touchLocalPoint(state, touches[1]);
        var dx = second[0] - first[0];
        var dy = second[1] - first[1];
        return {
            distance: Math.max(Math.sqrt(dx * dx + dy * dy), 1),
            x: (first[0] + second[0]) / 2,
            y: (first[1] + second[1]) / 2
        };
    }

    function bindViewGesture(state) {
        var stack = state.stack;

        // Safari 专属手势事件：在手写区里由我们自己缩放，不让浏览器再放一层
        ['gesturestart', 'gesturechange', 'gestureend'].forEach(function (type) {
            stack.addEventListener(type, function (event) {
                event.preventDefault();
            }, { passive: false });
        });

        var startPinch = function (touches) {
            var list = stackTouchList(state, touches);
            if (list.length < 2) return false;
            // 手写笔正在写/正在擦：手掌和另一根手指不能把这一笔抢走
            if (penActive(state)) return false;
            // 第一根手指可能已经落了一笔：捏合手势开始时把它撤掉，别留下一条杂线
            cancelTouchStroke(state);
            endPanGesture(state);
            if (state.endEraseGesture) state.endEraseGesture();
            hideEraserRing(state);
            var geometry = pinchGeometry(state, list);
            state.pinch = {
                d0: geometry.distance,
                cx: geometry.x,
                cy: geometry.y,
                s0: state.zoom,
                px0: state.panX,
                py0: state.panY,
                // 两指要真的动起来（张开/合拢或平移）才生效，避免手掌搭在屏幕上误放大
                active: false
            };
            return true;
        };

        var startPanGesture = function (touches) {
            if (!fingerPanEnabled(state)) return false;
            // 手写笔正在写/正在擦：手掌搭上来不能变成拖动视图
            if (penActive(state)) return false;
            var list = stackTouchList(state, touches);
            if (list.length !== 1) return false;
            var point = touchLocalPoint(state, list[0]);
            state.panGesture = {
                x: point[0],
                y: point[1],
                panX: state.panX,
                panY: state.panY,
                active: false
            };
            // 手指落下的第一笔（极端情况下 pointerdown 抢先落墨）撤掉，拖动视图不留墨点
            cancelTouchStroke(state);
            hideEraserRing(state);
            return true;
        };

        stack.addEventListener('touchstart', function (event) {
            if (startPinch(event.touches)) {
                event.preventDefault();
                return;
            }
            if (startPanGesture(event.touches)) event.preventDefault();
        }, { passive: false });

        stack.addEventListener('touchmove', function (event) {
            var list = stackTouchList(state, event.touches);
            if (list.length >= 2) {
                // 两根手指都落在手写区里：按住中点缩放，同时跟手平移
                event.preventDefault();
                if (!state.pinch) {
                    if (!startPinch(event.touches)) return;
                }
                var geometry = pinchGeometry(state, list);
                var pinch = state.pinch;
                if (!pinch.active) {
                    // 先等一个明确的手势位移，再把当前状态当成新的基准（不会因为阈值突然跳一下）
                    var moved = Math.abs(geometry.distance - pinch.d0) > 8
                        || Math.abs(geometry.x - pinch.cx) > 8
                        || Math.abs(geometry.y - pinch.cy) > 8;
                    if (!moved) return;
                    pinch.active = true;
                    pinch.d0 = geometry.distance;
                    pinch.cx = geometry.x;
                    pinch.cy = geometry.y;
                    pinch.s0 = state.zoom;
                    pinch.px0 = state.panX;
                    pinch.py0 = state.panY;
                    return;
                }
                var scale = clamp(pinch.s0 * (geometry.distance / pinch.d0), VIEW_MIN_SCALE, VIEW_MAX_SCALE);
                // 手势开始时中点下的内容点，缩放后仍停在新的中点下
                var anchorX = (pinch.cx - pinch.px0) / pinch.s0;
                var anchorY = (pinch.cy - pinch.py0) / pinch.s0;
                scheduleView(state, scale, geometry.x - anchorX * scale, geometry.y - anchorY * scale);
                return;
            }
            if (state.pinch) endPinch(state);
            // 单指拖动：放大后（或「仅笔」模式）一根手指就能上下左右移动题目
            if (state.panGesture) {
                if (!list.length) return;
                var point = touchLocalPoint(state, list[0]);
                var dx = point[0] - state.panGesture.x;
                var dy = point[1] - state.panGesture.y;
                if (!state.panGesture.active) {
                    if (Math.abs(dx) < FINGER_PAN_START_PX && Math.abs(dy) < FINGER_PAN_START_PX) return;
                    // 过了起手阈值才真正开始拖动：以当前位置为新起点，避免第一次跳 6px
                    state.panGesture.active = true;
                    state.panGesture.x = point[0];
                    state.panGesture.y = point[1];
                    state.panGesture.panX = state.panX;
                    state.panGesture.panY = state.panY;
                    dx = 0;
                    dy = 0;
                }
                event.preventDefault();
                scheduleView(state, state.zoom, state.panGesture.panX + dx, state.panGesture.panY + dy);
                return;
            }
        }, { passive: false });

        var finishTouch = function (event) {
            var remaining = stackTouchList(state, event.touches);
            if (state.pinch && remaining.length < 2) endPinch(state);
            if (state.panGesture && remaining.length === 0) endPanGesture(state);
        };
        stack.addEventListener('touchend', finishTouch);
        stack.addEventListener('touchcancel', finishTouch);
    }

    function flushPendingView(state) {
        // 最后一帧还没落地的话立即补上，避免松手后画面停在旧比例/旧位置
        if (state.viewFrame) {
            window.cancelAnimationFrame(state.viewFrame);
            state.viewFrame = null;
        }
        if (state.pendingView) {
            var pending = state.pendingView;
            state.pendingView = null;
            applyView(state, pending.scale, pending.px, pending.py);
        }
    }

    function endPinch(state) {
        if (!state.pinch) return;
        state.pinch = null;
        flushPendingView(state);
    }

    function endPanGesture(state) {
        if (!state.panGesture) return;
        state.panGesture = null;
        flushPendingView(state);
    }

    // 第一根手指已经落笔、第二根手指又按下来时，把这一笔撤掉（只在触屏下）
    function cancelTouchStroke(state) {
        var stroke = state.current;
        if (!stroke || stroke.pointerType !== 'touch') return;
        clearHoldTimer(state);
        if (state.drawFrame) {
            window.cancelAnimationFrame(state.drawFrame);
            state.drawFrame = null;
        }
        var index = state.strokes.indexOf(stroke);
        if (index >= 0) state.strokes.splice(index, 1);
        // 这一笔还没落地就被第二根手指打断了：把刚压进去的那一步撤销项一起撤掉，
        // 否则撤销栈里会多出一步「什么都没变」的空操作。
        if (state.currentUndoEntry) {
            if (state.undoStack[state.undoStack.length - 1] === state.currentUndoEntry) state.undoStack.pop();
            state.currentUndoEntry = null;
            syncHistoryButtons(state);
        }
        state.current = null;
        state.drawnIndex = 0;
        drawInk(state);
    }

    function clampView(state, scale, panX, panY) {
        var viewW = state.cssW || 1;
        var viewH = state.height || 1;
        var value = clamp(Number(scale) || 1, VIEW_MIN_SCALE, VIEW_MAX_SCALE);
        return {
            scale: value,
            // scale = 1 时只能停在原位；放大后最多把内容边缘拖到画布边缘
            panX: clamp(Number(panX) || 0, viewW * (1 - value), 0),
            panY: clamp(Number(panY) || 0, viewH * (1 - value), 0)
        };
    }

    function scheduleView(state, scale, panX, panY) {
        state.pendingView = { scale: scale, px: panX, py: panY };
        if (state.viewFrame) return;
        state.viewFrame = window.requestAnimationFrame(function () {
            state.viewFrame = null;
            var pending = state.pendingView;
            state.pendingView = null;
            if (pending && state.root.isConnected) applyView(state, pending.scale, pending.px, pending.py);
        });
    }

    function applyView(state, scale, panX, panY) {
        var view = clampView(state, scale, panX, panY);
        state.zoom = view.scale;
        state.panX = view.panX;
        state.panY = view.panY;
        // 笔迹内容没变，只是视图变了：包围盒缓存按内容算，缩放后要按新容差重算
        state.bounds = new WeakMap();
        applyPaperTransform(state);
        drawInk(state);
        updateZoomChip(state);
    }

    function resetView(state) {
        if (state.zoom === 1 && !state.panX && !state.panY) {
            updateZoomChip(state);
            return;
        }
        if (state.viewFrame) {
            window.cancelAnimationFrame(state.viewFrame);
            state.viewFrame = null;
        }
        state.pendingView = null;
        applyView(state, 1, 0, 0);
    }

    function updateZoomChip(state) {
        var chip = state.zoomChip;
        if (!chip) return;
        var zoomed = state.zoom > 1.001;
        var display = zoomed ? 'inline-flex' : 'none';
        if (chip.style.display !== display) chip.style.display = display;
        if (!zoomed || !state.zoomLabel) return;
        var text = state.zoom.toFixed(1) + '× 复位';
        if (state.zoomLabel.textContent !== text) state.zoomLabel.textContent = text;
    }

    function inkPos(state, event) {
        var rect = state.inkCanvas.getBoundingClientRect();
        // 视图变换的逆变换：屏幕坐标 → 题目内容坐标（笔迹永远存内容坐标）
        return [
            (event.clientX - rect.left - state.panX) / state.zoom,
            (event.clientY - rect.top - state.panY) / state.zoom
        ];
    }

    // 一次 pointermove 可能合并多个笔尖采样点（Apple Pencil 120Hz），全部记录
    function appendStrokePoints(state, event) {
        var stroke = state.current;
        if (!stroke) return 0;
        var added = 0;
        // 手写笔静止时也可能继续吐一样的坐标：丢掉重复点，否则「停笔吸附」永远等不到静止
        var push = function (point) {
            var last = stroke.p[stroke.p.length - 1];
            var dx = point[0] - last[0];
            var dy = point[1] - last[1];
            if (stroke.p.length > 1 && dx * dx + dy * dy < 0.49) return;
            stroke.p.push(point);
            added += 1;
        };
        var coalesced = typeof event.getCoalescedEvents === 'function' ? event.getCoalescedEvents() : null;
        if (coalesced && coalesced.length) {
            coalesced.forEach(function (item) { push(inkPos(state, item)); });
        } else {
            push(inkPos(state, event));
        }
        return added;
    }

    // ---- 起笔 / 收笔 ----
    function startStroke(state, event, point) {
        state.current = {
            c: state.color,
            s: state.eraser ? state.eraserSize : state.size,
            mode: state.eraser ? 'erase' : 'draw',
            pointerId: event.pointerId,
            pointerType: event.pointerType,
            p: [point]
        };
        // 落笔前先记一步：撤销按操作先后回退，不再区分「写的」还是「擦的」
        state.currentUndoEntry = pushInkUndo(state, state.strokes.slice());
        state.strokes.push(state.current);
        state.drawnIndex = 1;
        drawInkDot(state, state.current, point);
        scheduleHoldCheck(state);
    }

    function finishStroke(state) {
        if (!state.current) return;
        clearHoldTimer(state);
        if (state.drawFrame) {
            window.cancelAnimationFrame(state.drawFrame);
            state.drawFrame = null;
        }
        drawStrokeTail(state);   // 把最后一帧还没画完的点补齐
        state.current = null;
        state.currentUndoEntry = null;
        hideEraserRing(state);
        markDirty(state);
    }

    // ------------------------------------------------------------------
    // 停笔吸附直线（Notability 式）
    //
    // 每次有新采样点就重新计时；笔停住 HOLD_STRAIGHTEN_MS 不动后才检查这一笔。
    // 判定「像不像直线」用两条独立证据：
    //   ① 所有点到首尾连线的最大偏离 ≤ max(8, span*6%)，放宽到 26px 封顶；
    //   ② 实际路径长度没有明显绕远（S 形、回勾会被第二条挡掉）。
    // 命中就把采样点换成两个端点再整块重绘一次——端点仍是落笔和抬笔的位置，
    // 所以吸附后的线一定连着你原本想画的地方。
    // ------------------------------------------------------------------
    function clearHoldTimer(state) {
        if (!state.holdTimer) return;
        window.clearTimeout(state.holdTimer);
        state.holdTimer = null;
    }

    function scheduleHoldCheck(state) {
        clearHoldTimer(state);
        state.holdTimer = window.setTimeout(function () {
            state.holdTimer = null;
            maybeStraightenStroke(state);
        }, HOLD_STRAIGHTEN_MS);
    }

    function maybeStraightenStroke(state) {
        var stroke = state.current;
        if (!stroke || stroke.straightened || stroke.mode !== 'draw') return false;
        if (!state.root.isConnected) return false;
        var line = fitStraightLine(stroke.p);
        if (!line) return false;
        stroke.p = [line.from, line.to];
        stroke.straightened = true;
        state.bounds = new WeakMap();   // 采样点全换了，整笔橡皮的包围盒缓存作废
        state.drawnIndex = stroke.p.length;
        drawInk(state);
        markDirty(state);
        return true;
    }

    // 吸附成直线后，笔不用离开屏幕就能继续拖：起点（落笔位置）固定，末端点跟着笔尖走。
    // 老师原话：「末端点画偏了，由于停留了 0.6 秒它还是变成直线了，这个时候我可以在不让笔
    // 移开屏幕的情况下，把那个末端点拖到任意一个位置。」松手即定稿，仍是一条直线（一个 undo 步骤）。
    function dragStraightenedEnd(state, point) {
        var stroke = state.current;
        if (!stroke || !stroke.straightened || !stroke.p || stroke.p.length < 2) return false;
        var start = stroke.p[0];
        var end = stroke.p[stroke.p.length - 1];
        // 末端点跟着笔尖；起点永远不动，所以不会因为拖拽把整条线挪走
        stroke.p = [[start[0], start[1]], [point[0], point[1]]];
        state.drawnIndex = stroke.p.length;
        // 这一笔的几何变了：整笔橡皮的包围盒缓存要作废（只删它自己，别的笔迹缓存继续复用）
        state.bounds.delete(stroke);
        // 每条指针移动都重绘整块画布太贵，按帧合并一次（和整笔橡皮删除同一套节流）
        scheduleInkRedraw(state);
        // 有位移才记「未保存」，避免只是手抖 1px 也写草稿
        if (Math.abs(end[0] - point[0]) > 0.5 || Math.abs(end[1] - point[1]) > 0.5) markDirty(state);
        return true;
    }

    function fitStraightLine(points) {
        if (!points || points.length < 4) return null;
        var first = points[0];
        var last = points[points.length - 1];
        var dx = last[0] - first[0];
        var dy = last[1] - first[1];
        var span = Math.sqrt(dx * dx + dy * dy);
        if (span < HOLD_STRAIGHTEN_MIN_LENGTH) return null;
        var pathLength = 0;
        var maxDeviation = 0;
        for (var index = 1; index < points.length; index += 1) {
            var ax = points[index - 1][0];
            var ay = points[index - 1][1];
            var bx = points[index][0];
            var by = points[index][1];
            pathLength += Math.sqrt((bx - ax) * (bx - ax) + (by - ay) * (by - ay));
            maxDeviation = Math.max(
                maxDeviation,
                pointSegmentDistance(bx, by, first[0], first[1], last[0], last[1])
            );
        }
        var limit = Math.max(8, Math.min(26, span * 0.06));
        if (maxDeviation > limit) return null;
        if (pathLength > span * 1.6 + 12) return null;
        return { from: [first[0], first[1]], to: [last[0], last[1]] };
    }

    function scheduleStrokeTail(state) {
        if (state.drawFrame) return;
        state.drawFrame = window.requestAnimationFrame(function () {
            state.drawFrame = null;
            drawStrokeTail(state);
        });
    }

    function strokeContext(state, stroke) {
        var ctx = state.inkCtx;
        // 每次落笔/补画都重新套上视图变换：画布可能刚被清空或尺寸变化重置过
        var zoom = state.zoom || 1;
        ctx.setTransform(state.dpr * zoom, 0, 0, state.dpr * zoom, state.dpr * (state.panX || 0), state.dpr * (state.panY || 0));
        ctx.globalCompositeOperation = stroke.mode === 'erase' ? 'destination-out' : 'source-over';
        ctx.strokeStyle = stroke.c;
        ctx.fillStyle = stroke.c;
        ctx.lineWidth = stroke.s;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        return ctx;
    }

    function drawStrokeTail(state) {
        var stroke = state.current;
        if (!stroke) return;
        var points = stroke.p;
        var from = Math.max(state.drawnIndex || 1, 1);
        if (points.length <= from) return;
        var ctx = strokeContext(state, stroke);
        ctx.beginPath();
        ctx.moveTo(points[from - 1][0], points[from - 1][1]);
        for (var index = from; index < points.length; index += 1) {
            ctx.lineTo(points[index][0], points[index][1]);
        }
        ctx.stroke();
        ctx.globalCompositeOperation = 'source-over';
        state.drawnIndex = points.length;
    }

    function drawInkDot(state, stroke, point) {
        var ctx = strokeContext(state, stroke);
        ctx.beginPath();
        ctx.arc(point[0], point[1], Math.max(stroke.s / 2, 0.9), 0, Math.PI * 2);
        ctx.fill();
        ctx.globalCompositeOperation = 'source-over';
    }

    // ------------------------------------------------------------------
    // 整笔橡皮：命中判定 + 整条删除
    //
    // 笔迹本来就是矢量对象（state.strokes 里每项是一条折线），所以「整笔删除」不需要
    // 重新识别形状，只要判断橡皮圆有没有碰到这条折线：有就把整个对象从数组里摘掉。
    // 为了 120Hz 下不卡，每条笔迹的包围盒缓存进 state.bounds（WeakMap，随笔画一起回收，
    // 不写进保存的 JSON），先过包围盒再逐段算点到线段距离。
    // ------------------------------------------------------------------
    function strokeBounds(state, stroke) {
        var cached = state.bounds.get(stroke);
        if (cached) return cached;
        var points = stroke.p || [];
        var pad = (stroke.s || DEFAULT_PEN_SIZE) / 2 + ERASER_HIT_PAD / (state.zoom || 1);
        var minX = Infinity;
        var minY = Infinity;
        var maxX = -Infinity;
        var maxY = -Infinity;
        for (var index = 0; index < points.length; index += 1) {
            var x = points[index][0];
            var y = points[index][1];
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (y < minY) minY = y;
            if (y > maxY) maxY = y;
        }
        var box = points.length
            ? { minX: minX - pad, minY: minY - pad, maxX: maxX + pad, maxY: maxY + pad }
            : null;
        state.bounds.set(stroke, box);
        return box;
    }

    function pointSegmentDistance(px, py, ax, ay, bx, by) {
        var dx = bx - ax;
        var dy = by - ay;
        var len2 = dx * dx + dy * dy;
        var t = len2 > 0 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
        t = Math.max(0, Math.min(1, t));
        var cx = ax + t * dx;
        var cy = ay + t * dy;
        return Math.sqrt((px - cx) * (px - cx) + (py - cy) * (py - cy));
    }

    function strokeHit(state, stroke, x, y, radius) {
        var box = strokeBounds(state, stroke);
        if (!box) return false;
        if (x + radius < box.minX || x - radius > box.maxX) return false;
        if (y + radius < box.minY || y - radius > box.maxY) return false;
        var points = stroke.p || [];
        var limit = radius + (stroke.s || DEFAULT_PEN_SIZE) / 2 + ERASER_HIT_PAD / (state.zoom || 1);
        if (points.length === 1) {
            return Math.sqrt((x - points[0][0]) * (x - points[0][0]) + (y - points[0][1]) * (y - points[0][1])) <= limit;
        }
        for (var index = 1; index < points.length; index += 1) {
            if (pointSegmentDistance(
                x, y,
                points[index - 1][0], points[index - 1][1],
                points[index][0], points[index][1]
            ) <= limit) return true;
        }
        return false;
    }

    // 删掉和 (x,y) 橡皮圆相交的整条笔迹；返回删了几条
    function eraseAtPoint(state, x, y, radius) {
        var removed = 0;
        var wasEmpty = !state.eraseGroup || state.eraseGroup.length === 0;
        for (var index = state.strokes.length - 1; index >= 0; index -= 1) {
            var stroke = state.strokes[index];
            // mode:'erase' 是局部橡皮留下的擦除记录，本身不含墨，不该被整笔橡皮「擦」
            if (!stroke || stroke.mode === 'erase' || !stroke.p || !stroke.p.length) continue;
            if (!strokeHit(state, stroke, x, y, radius)) continue;
            state.strokes.splice(index, 1);
            if (state.eraseGroup) state.eraseGroup.push({ stroke: stroke, index: index });
            removed += 1;
        }
        if (removed) {
            scheduleInkRedraw(state);
            // 一次拖拽只在第一次真删到笔画时写「未保存」，避免每帧都 stashDraft
            if (wasEmpty && state.eraseGroup && state.eraseGroup.length) markDirty(state);
        }
        return removed;
    }

    // 橡皮从 from 拖到 to 时，沿途按半个橡皮直径取样，避免快速拖动漏掉中间碰到的笔画。
    // 橡皮圈画在屏幕上、大小固定（小/中/大），所以放大题目后换算到内容坐标时半径要除以 zoom：
    // 屏幕上还是那么大的一圈，放大后正好可以抠更细的局部。
    function eraseAlongPath(state, from, to) {
        var zoom = state.zoom || 1;
        var radius = Math.max((state.eraserSize || DEFAULT_ERASER_SIZE) / 2, 3) / zoom;
        var dx = to[0] - from[0];
        var dy = to[1] - from[1];
        var distance = Math.sqrt(dx * dx + dy * dy);
        var step = Math.max(radius * 0.6, 3);
        var count = Math.max(1, Math.ceil(distance / step));
        for (var index = 0; index <= count; index += 1) {
            var t = count ? index / count : 0;
            eraseAtPoint(state, from[0] + dx * t, from[1] + dy * t, radius);
        }
    }

    // 整笔擦除后整块重绘一次即可（按帧合并，一次拖拽只重绘一帧）
    function scheduleInkRedraw(state) {
        if (state.eraseFrame) return;
        state.eraseFrame = window.requestAnimationFrame(function () {
            state.eraseFrame = null;
            if (state.root.isConnected) drawInk(state);
        });
    }

    // ---- 橡皮擦直径指示圈：跟着指针画一个和实际擦除直径一样大的圈 ----
    function placeEraserRing(state, event) {
        var ring = state.eraserRing;
        if (!ring || !state.eraser) return;
        var rect = state.stack.getBoundingClientRect();
        ring.style.left = (event.clientX - rect.left) + 'px';
        ring.style.top = (event.clientY - rect.top) + 'px';
        ring.style.display = 'block';
    }

    function hideEraserRing(state) {
        if (state.eraserRing) state.eraserRing.style.display = 'none';
    }

    // 触屏没有 hover：刚切到橡皮/换档位时在手写区中央闪一下当前直径，
    // 让人先看清「大」到底多大，再去擦。
    function flashEraserRing(state) {
        var ring = state.eraserRing;
        if (!ring || !state.eraser) return;
        if (ring.style.display === 'block') return;
        var rect = state.stack.getBoundingClientRect();
        ring.style.left = Math.round(rect.width / 2) + 'px';
        ring.style.top = Math.round(rect.height / 2) + 'px';
        ring.style.display = 'block';
        clearTimeout(state.ringTimer);
        state.ringTimer = window.setTimeout(function () {
            if (!state.current) hideEraserRing(state);
        }, 900);
    }

    function syncEraserRing(state) {
        if (!state.eraserRing || !state.stack) return;
        var size = Math.max(Number(state.eraserSize) || DEFAULT_ERASER_SIZE, 6);
        state.eraserRing.style.width = size + 'px';
        state.eraserRing.style.height = size + 'px';
        state.stack.setAttribute('data-eraser', state.eraser ? '1' : '0');
        state.stack.setAttribute('data-eraser-mode', state.eraserWhole ? 'whole' : 'local');
        if (!state.eraser) hideEraserRing(state);
    }

    function scaleStrokes(state, ratio) {
        state.strokes.forEach(function (stroke) {
            stroke.p = (stroke.p || []).map(function (point) {
                return [point[0] * ratio, point[1] * ratio];
            });
        });
        // 点已经变了，整笔橡皮的包围盒缓存必须作废，否则擦不到、或者擦错地方
        state.bounds = new WeakMap();
    }

    // ------------------------------------------------------------------
    // 手写撤销 / 重做
    //
    // 旧实现把「整笔橡皮擦掉的笔画」单独存一个栈，点撤销时**永远先恢复擦除内容**：
    // 老师擦一笔、再写两笔，按撤销恢复的却是早就擦掉的东西，和「撤销上一步」的直觉
    // 相反（2026-11-21 反馈）。现在改成单一历史栈，每个会改动笔迹的操作都先压入一份
    // 操作前的 state.strokes 快照，严格按操作先后回退：
    //   · 落笔（含局部橡皮留下的 mode:'erase' 擦除笔迹）——快照在 push 之前拍；
    //   · 整笔橡皮一次拖拽（可能删掉好几条，但只算一步）；
    //   · 清空。
    // 撤销 = 当前快照进 redo 栈、取回 undo 栈顶；前进相反。快照只复制数组本身，
    // 笔迹对象仍是共享引用（绘制期间不再改动；scaleStrokes 改的就是对象本身，
    // 所以转屏缩放后各快照一起跟着变，恢复出来不会错位）。
    // ------------------------------------------------------------------
    function pushInkUndo(state, snapshot) {
        var entry = snapshot || state.strokes.slice();
        state.undoStack.push(entry);
        while (state.undoStack.length > INK_UNDO_LIMIT) state.undoStack.shift();
        // 新的操作让「前进」失去意义：和系统级撤销一样清掉 redo 分支
        state.redoStack.length = 0;
        syncHistoryButtons(state);
        return entry;
    }

    function stepInkHistory(state, direction) {
        // 正在写的这一笔 / 正在擦的这一下先不让撤，避免撤到一半和进行中的操作打架
        if (state.current || state.erasing) return false;
        var from = direction === 'redo' ? state.redoStack : state.undoStack;
        var to = direction === 'redo' ? state.undoStack : state.redoStack;
        if (!from.length) {
            showToast(direction === 'redo' ? '没有可以前进的步骤了' : '没有可以撤销的步骤了');
            return false;
        }
        var before = state.strokes;
        var beforeCount = before.length;
        to.push(before.slice());
        state.strokes = from.pop();
        state.bounds = new WeakMap();
        drawInk(state);
        markDirty(state);
        syncHistoryButtons(state);
        var afterCount = state.strokes.length;
        var action = direction === 'redo' ? '已前进一步' : '已撤销上一步';
        if (afterCount > beforeCount) {
            showToast(action + '：恢复 ' + (afterCount - beforeCount) + ' 笔');
        } else if (afterCount < beforeCount) {
            showToast(action + '：去掉 ' + (beforeCount - afterCount) + ' 笔');
        } else {
            showToast(action);
        }
        return true;
    }

    function syncHistoryButtons(state) {
        if (!state.undoBtn || !state.redoBtn) return;
        var canUndo = state.undoStack.length > 0;
        var canRedo = state.redoStack.length > 0;
        // 只在真的变化时写 DOM，避免 Tailwind Play CDN 因为属性变更又扫描整页
        if (state.undoBtn.disabled !== !canUndo) state.undoBtn.disabled = !canUndo;
        if (state.redoBtn.disabled !== !canRedo) state.redoBtn.disabled = !canRedo;
    }

    function markDirty(state) {
        state.dirty = true;
        // 只在文字真的变了才写 DOM：Tailwind Play CDN 监听子节点变化后会全量扫描整页，
        // 每收一笔都触发一次，iPad 上写字就会一顿一顿的。
        if (state.status.textContent !== '未保存') state.status.textContent = '未保存';
        stashDraft(state);
    }

    function syncTools(state) {
        var root = state.root;
        root.querySelectorAll('[data-color]').forEach(function (button) {
            setActiveFlag(button, button.dataset.color === state.color && !state.eraser);
        });
        root.querySelectorAll('[data-size]').forEach(function (button) {
            setActiveFlag(button, Number(button.dataset.size) === state.size && !state.eraser);
        });
        // 画笔与橡皮的大小按钮互斥：橡皮激活时把「细中粗」换成橡皮三档直径
        var penGroup = root.querySelector('[data-size-group="pen"]');
        var eraserGroup = root.querySelector('[data-size-group="eraser"]');
        if (penGroup) penGroup.hidden = state.eraser;
        if (eraserGroup) eraserGroup.hidden = !state.eraser;
        root.querySelectorAll('[data-eraser-size]').forEach(function (button) {
            setActiveFlag(button, Number(button.dataset.eraserSize) === state.eraserSize);
        });
        root.querySelectorAll('button[data-eraser-mode]').forEach(function (button) {
            setActiveFlag(button, (button.dataset.eraserMode === 'whole') === state.eraserWhole);
        });
        setActiveFlag(root.querySelector('[data-act="eraser"]'), state.eraser);
        setActiveFlag(root.querySelector('[data-act="penonly"]'), state.penOnly);
        setActiveFlag(root.querySelector('[data-act="zoomlock"]'), state.zoomLock);
        syncEraserRing(state);
        syncHistoryButtons(state);
    }

    // ------------------------------------------------------------------
    // 手写时锁定页面缩放（防手掌/手指误碰放大）
    //
    // 只关掉「双指捏合」和「双击放大」，单指滚动、按钮点击照旧：
    //   - CSS：html.qn-zoom-locked 把所有元素的 touch-action 收窄成 pan-x pan-y；
    //   - JS：Safari 的 gesturestart/gesturechange、双指 touchmove、Ctrl+滚轮兜底。
    // 只在于「手写笔记」页签、且该面板开着「锁定缩放」时生效；切到文字笔记或收起面板即放开。
    // ------------------------------------------------------------------
    function zoomLockedPanels() {
        var locked = false;
        PANELS.forEach(function (entry) {
            var state = entry && entry.state;
            if (!state || !state.root || !state.root.isConnected) return;
            if (state.zoomLock && state.tab === 'ink') locked = true;
        });
        return locked;
    }

    function pageZoomLocked() {
        var html = document.documentElement;
        if (!html || !html.classList.contains('qn-zoom-locked')) return false;
        // 面板被页面重绘移除时自愈，避免页面永远不能缩放
        if (!zoomLockedPanels()) {
            html.classList.remove('qn-zoom-locked');
            return false;
        }
        return true;
    }

    function setPageZoomLock(on) {
        var html = document.documentElement;
        if (!html) return;
        html.classList.toggle('qn-zoom-locked', !!on);
    }

    function syncPageZoomLock() {
        setPageZoomLock(zoomLockedPanels());
    }

    function ensureZoomGuard() {
        if (ensureZoomGuard.installed) return;
        ensureZoomGuard.installed = true;
        var doc = document;
        var blockWhenLocked = function (event) {
            if (pageZoomLocked()) event.preventDefault();
        };
        // Safari 专属的捏合事件
        ['gesturestart', 'gesturechange', 'gestureend'].forEach(function (type) {
            doc.addEventListener(type, blockWhenLocked, { passive: false });
        });
        // 双指触屏：挡掉捏合放大，单指滚动不受影响
        var blockMultiTouch = function (event) {
            if (!pageZoomLocked()) return;
            if (event.touches && event.touches.length > 1) event.preventDefault();
        };
        doc.addEventListener('touchstart', blockMultiTouch, { passive: false });
        doc.addEventListener('touchmove', blockMultiTouch, { passive: false });
        // 触屏设备上的双击放大；桌面鼠标双击选词保持原样
        if ((navigator.maxTouchPoints || 0) > 0) {
            doc.addEventListener('dblclick', blockWhenLocked, { passive: false });
        }
        // 触控板捏合在浏览器里是 Ctrl+滚轮
        doc.addEventListener('wheel', function (event) {
            if (event.ctrlKey && pageZoomLocked()) event.preventDefault();
        }, { passive: false });
    }

    function updateSizeLabel(state) {
        if (!state.sizeLabel) return;
        var prefix = state.zoomLock ? '页面缩放已锁定（手写区两指可放大）　' : '';
        var text = prefix + '手写区 ' + Math.round(state.cssW) + ' × ' + state.height + '　拖动下方横条可加高';
        // 同 markDirty：重复写 textContent 也会让 Tailwind 扫描整页
        if (state.sizeLabel.textContent !== text) state.sizeLabel.textContent = text;
    }

    function switchTab(state, tab, track) {
        state.tab = tab;
        if (track !== false) writeStorage(state.session.tabStorageKey, tab);
        state.root.querySelectorAll('.qn-tabs button').forEach(function (button) {
            var active = button.dataset.tab === tab;
            setActiveFlag(button, active);
            button.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        state.root.querySelectorAll('.qn-pane').forEach(function (pane) {
            pane.hidden = pane.dataset.pane !== tab;
        });
        if (tab === 'ink') {
            // 页签刚显示，同步量宽度；不等 rAF，避免截图先于尺寸计算完成
            applyCanvasSize(state, state.height);
            // 载入旧笔记时可能停在「文字笔记」页签，等到真正显示手写区再按宽度还原笔迹
            if (state.draftWidth && state.cssW && Math.abs(state.draftWidth - state.cssW) > 2) {
                scaleStrokes(state, state.cssW / state.draftWidth);
                state.draftWidth = 0;
                applyCanvasSize(state, state.height);
            }
            ensureBackground(state);
        }
        syncPageZoomLock();
        updateSizeLabel(state);
    }

    function applyCanvasSize(state, height) {
        if (!state.root.isConnected) return;
        var cssW = state.stack.clientWidth;
        if (!cssW) return;
        state.cssW = cssW;
        state.height = clamp(Math.round(height), MIN_HEIGHT, MAX_HEIGHT);
        state.dpr = Math.min(window.devicePixelRatio || 1, 2);
        // 画布尺寸变了：把视图平移夹回可见范围，避免放大状态下一半内容跑到画布外
        var view = clampView(state, state.zoom, state.panX, state.panY);
        state.zoom = view.scale;
        state.panX = view.panX;
        state.panY = view.panY;
        state.stack.style.height = state.height + 'px';
        state.inkCanvas.width = Math.round(cssW * state.dpr);
        state.inkCanvas.height = Math.round(state.height * state.dpr);
        state.inkCtx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
        recomputePaperScale(state);
        applyPaperTransform(state);
        drawInk(state);
        updateZoomChip(state);
        updateSizeLabel(state);
    }

    // 手写区宽度变了：内容坐标（CSS px）不变，只是副本的缩放比跟着变。
    // 自动高度按宽度缩放；手动拖过高度（或旧笔记存了固定高度）时，如果按宽度排不下，
    // 就整体再缩一点让整道题留在框内——和旧的「缩到高度里」行为保持一致，不会裁掉下半题。
    function recomputePaperScale(state) {
        if (!state.cssW || !state.bgSrcW) return;
        var widthScale = state.cssW / state.bgSrcW;
        var scale = widthScale;
        if (!state.autoHeight && state.height && state.bgContentH) {
            scale = Math.min(widthScale, state.height / state.bgContentH);
        }
        state.bgScale = scale;
        state.bgH = Math.round(state.bgContentH * scale);
    }

    // 背景副本和笔迹共用同一套「内容坐标 → 屏幕」变换：screen = pan + zoom * content
    function applyPaperTransform(state) {
        var inner = state.paperInner;
        if (!inner || !state.bgSrcW) return;
        var scale = (state.zoom || 1) * (state.bgScale || 1);
        inner.style.transform = 'translate(' + (state.panX || 0) + 'px,' + (state.panY || 0) + 'px)'
            + ' scale(' + scale + ')';
    }

    function updatePaperVisibility(state) {
        if (!state.paper) return;
        state.paper.hidden = !(state.bgOn && state.bgReady);
    }

    function clearPaper(state) {
        if (state.paperInner) state.paperInner.innerHTML = '';
        state.bgReady = false;
        state.bgH = 0;
        state.bgContentH = 0;
        state.bgSrcW = 0;
        updatePaperVisibility(state);
    }

    function drawInk(state) {
        var ctx = state.inkCtx;
        ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
        ctx.clearRect(0, 0, state.cssW, state.height);
        // 笔迹按内容坐标绘制，再套同一个视图变换：放大题目时笔记跟着放大，位置不跑
        ctx.setTransform(
            state.dpr * state.zoom, 0, 0, state.dpr * state.zoom,
            state.dpr * state.panX, state.dpr * state.panY
        );
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        state.strokes.forEach(function (stroke) {
            var points = stroke.p || [];
            if (!points.length) return;
            ctx.globalCompositeOperation = stroke.mode === 'erase' ? 'destination-out' : 'source-over';
            ctx.strokeStyle = stroke.c || DEFAULT_COLOR;
            ctx.fillStyle = stroke.c || DEFAULT_COLOR;
            ctx.lineWidth = stroke.s || DEFAULT_PEN_SIZE;
            if (points.length === 1) {
                ctx.beginPath();
                ctx.arc(points[0][0], points[0][1], Math.max((stroke.s || DEFAULT_PEN_SIZE) / 2, 0.9), 0, Math.PI * 2);
                ctx.fill();
                return;
            }
            ctx.beginPath();
            ctx.moveTo(points[0][0], points[0][1]);
            for (var index = 1; index < points.length; index += 1) {
                ctx.lineTo(points[index][0], points[index][1]);
            }
            ctx.stroke();
        });
        ctx.globalCompositeOperation = 'source-over';
    }

    // 手写区默认比题目略高一点，底下留出写字的地方（内容高度已是缩放后的 CSS px）
    function fitHeight(state, contentH) {
        return clamp(Math.round(contentH) + 220, 520, 1400);
    }

    // ------------------------------------------------------------------
    // 手写背景里的「题目配图」放大
    // 题卡为了备课看图不占地方，配图被压得很小（题干右侧 155×135、下方 200–420），
    // 截图垫到手下只有一百多像素宽，根本没法在上面标注。截图时只放大配图：
    // 按手写区可用宽度与原始像素取小（不超过原图，不糊、保持原始比例），
    // 题干文字、表格、KaTeX 公式与选择题栅格保持备课台原样。
    // 做法是先按题卡里的真实尺寸算出目标宽度，再给「副本」里的图片重设宽度、解开右侧
    // 160px 图栏与 calc(100% - 170px) 文字栏这些固定窄宽，让配图整块落到题干下方。
    // ------------------------------------------------------------------
    function planFigureUpscale(target) {
        var stemWidth = target.clientWidth || (target.getBoundingClientRect ? target.getBoundingClientRect().width : 0) || 0;
        if (!stemWidth) return [];
        var limit = Math.max(180, Math.round(stemWidth) - 16);
        // 单张配图的「中规中矩」宽度：占题干宽度六成左右，再夹在可用宽度与原图之间
        var singleWidth = Math.round(clamp(stemWidth * FIGURE_MAX_WIDTH_RATIO, 220, limit));
        var multiRow = Math.round(clamp(stemWidth * 0.9, 240, limit));
        var groups = [];
        var byBox = new Map();
        Array.prototype.forEach.call(target.querySelectorAll('img'), function (image) {
            if (!image.naturalWidth || !image.naturalHeight) return;
            // 表格里的图、公式截图、选择题图片选项、截图时本来就要忽略的元素都不动
            if (image.closest('table, svg, .katex, .katex-display, .choices-grid, [data-html2canvas-ignore]')) return;
            var rect = image.getBoundingClientRect();
            if (!rect.width) return;
            var box = figureBoxOf(image);
            // 按「图栏」分组：同一道题的多张配图通常共用一个图栏，宽度要摊开分配
            var groupKey = (box && box.parentElement) || box || image.parentElement;
            var group = byBox.get(groupKey);
            if (!group) {
                group = [];
                byBox.set(groupKey, group);
                groups.push(group);
            }
            group.push({
                image: image,
                width: rect.width,
                natural: image.naturalWidth,
                naturalHeight: image.naturalHeight
            });
        });
        var picked = [];
        groups.forEach(function (group) {
            // 同一块里多张图：每行放两张，单张占的宽度按张数收窄，避免整块被拉成一长条
            var width = group.length > 1 ? Math.floor((multiRow - 8) / 2) : singleWidth;
            group.forEach(function (item) {
                var targetWidth = Math.min(item.natural, width);
                // 竖图再按高度收一道：一张图把上半屏顶掉，就看不到题干在问什么了
                if (item.natural > 0 && item.naturalHeight > 0) {
                    var maxByHeight = Math.round(FIGURE_MAX_HEIGHT * item.natural / item.naturalHeight);
                    if (maxByHeight > 0) targetWidth = Math.min(targetWidth, maxByHeight);
                }
                if (!targetWidth) return;
                // 不再只放大「超过 1.2 倍」的图：所有题目配图都参与重排，
                // 这样每个图都落到题干下方并统一靠左，而不是留在右侧图栏里靠右。
                item.image.setAttribute(FIGURE_UPSCALE_ATTR, String(Math.round(targetWidth)));
                picked.push(item.image);
            });
        });
        return picked;
    }

    // 配图所在的「图包」：question-render 生成的 div.inline-block…group/fig；
    // 正文内联图片没有这层，就用图片的直接父节点分组
    function figureBoxOf(image) {
        var box = null;
        try {
            box = image.closest('[class*="group/fig"]');
        } catch (error) {
            box = null;
        }
        return box || image.parentElement;
    }

    function releaseFigureUpscale(picked) {
        picked.forEach(function (image) {
            image.removeAttribute(FIGURE_UPSCALE_ATTR);
        });
    }

    // 只作用于背景副本：页面本身（题卡）一个像素都不变
    function applyFigureUpscale(clonedTarget) {
        if (!clonedTarget || !clonedTarget.querySelectorAll) return;
        Array.prototype.forEach.call(
            clonedTarget.querySelectorAll('img[' + FIGURE_UPSCALE_ATTR + ']'),
            function (image) {
                var width = parseFloat(image.getAttribute(FIGURE_UPSCALE_ATTR)) || 0;
                image.removeAttribute(FIGURE_UPSCALE_ATTR);
                if (!width) return;
                // 图片本身：按放大后的宽度与原始比例渲染，高度不再设上限
                image.style.width = 'auto';
                image.style.height = 'auto';
                image.style.maxWidth = width + 'px';
                image.style.maxHeight = 'none';
                image.style.marginLeft = '0';
                image.style.marginRight = '0';

                // 图包（.group/fig）撑满，内联块改成块级才能拿到整行宽度
                var box = null;
                try {
                    box = image.closest('[class*="group/fig"]');
                } catch (error) {
                    box = null;
                }
                if (!box) box = image.parentElement;
                if (!box) return;
                box.style.display = 'block';
                box.style.width = '100%';
                box.style.maxWidth = '100%';
                box.style.textAlign = 'left';

                // 图栏：右侧排版时是 width:160px，下方排版时是贴边距的普通块
                var column = box.parentElement;
                if (column && column !== clonedTarget) {
                    column.style.width = '100%';
                    column.style.maxWidth = '100%';
                    column.style.flex = '0 0 100%';
                    column.style.textAlign = 'left';

                    // 右侧排版的外层是「题干文字 + 图栏」的 flex 行：让题干先占满一行，配图另起一行
                    var row = column.parentElement;
                    if (row && row !== clonedTarget && row.children && row.children.length >= 2) {
                        row.style.flexWrap = 'wrap';
                        Array.prototype.forEach.call(row.children, function (sibling) {
                            if (sibling === column || sibling.nodeType !== 1) return;
                            sibling.style.maxWidth = '100%';
                            sibling.style.flex = '1 1 100%';
                        });
                    }
                }

                // 统一靠左：题干右侧图栏是 flex + justify-end（还有 text-right / auto margin），
                // 只把图片自身设宽不够，会把图继续顶在右边。这里把从图片到题干之间的
                // 每一层都改成左对齐，配图就和题干文字左边缘对齐了。
                var node = image.parentElement;
                var guard = 0;
                while (node && node !== clonedTarget && guard < 12) {
                    node.style.textAlign = 'left';
                    node.style.justifyContent = 'flex-start';
                    node.style.marginLeft = '0';
                    node.style.marginRight = '0';
                    node = node.parentElement;
                    guard += 1;
                }
            }
        );
    }

    // ------------------------------------------------------------------
    // 手写背景：题干的「活的 DOM 副本」
    // ------------------------------------------------------------------
    // 背景曾经是 html2canvas 把题卡栅格化后的图片：换一台设备（尤其 iPad 上的 Safari）
    // 截图里的公式/字母就会和中文错开半个行高——老师说的「字母、数字不在同一行」。
    // 那是截图引擎自己按 canvas 字体度量重排文字造成的，跟题目数据和 KaTeX 都无关，
    // 靠调 CSS 治不干净。现在改成把题干节点原样克隆一份、按题卡宽度排好、整体缩放垫在
    // 手写区下面：排版引擎还是同一个，所以背景和题卡永远逐像素一致，放大也不再糊。
    var PAPER_STRIP_SELECTOR = 'script,style,link,iframe,video,audio,object,embed,canvas,'
        + 'form,input,select,textarea,button,[data-html2canvas-ignore]';

    function buildPaperClone(state) {
        var target = state.captureEl;
        if (!target || !target.isConnected) throw new Error('找不到题干内容');
        var srcW = Math.max(1, Math.round(target.clientWidth || 0));
        if (srcW < 2) throw new Error('题干还没有排版（宽度为 0）');
        // 配图放大：先按题目在当前宽度下的真实尺寸算目标宽度，标在活的题卡上，
        // 克隆出来再落到副本里，最后把标记清掉（题卡本身一个像素都不变）
        var upscaled = planFigureUpscale(target);
        var clone;
        try {
            clone = target.cloneNode(true);
            applyFigureUpscale(clone);
        } finally {
            releaseFigureUpscale(upscaled);
        }
        Array.prototype.forEach.call(clone.querySelectorAll(PAPER_STRIP_SELECTOR), function (node) {
            if (node.parentNode) node.parentNode.removeChild(node);
        });
        Array.prototype.forEach.call(clone.querySelectorAll('[id]'), function (node) {
            node.removeAttribute('id');
        });
        // 副本里不能有第二个焦点目标/可点区域
        Array.prototype.forEach.call(clone.querySelectorAll('a[href]'), function (node) {
            node.removeAttribute('href');
            node.removeAttribute('target');
        });
        Array.prototype.forEach.call(clone.querySelectorAll('img'), function (image) {
            image.setAttribute('loading', 'eager');
            image.setAttribute('decoding', 'sync');
        });
        clone.removeAttribute('id');
        clone.setAttribute('aria-hidden', 'true');
        clone.classList.add('qn-paper-content');
        clone.style.width = srcW + 'px';
        clone.style.maxWidth = 'none';
        clone.style.margin = '0';
        // 末尾留一点白，最后一行不要贴着虚线边框
        clone.style.paddingBottom = '16px';
        // 手写区是白的：深色主题下 body 是浅灰字，这里把正文颜色钉回深色墨
        clone.style.color = '#0f172a';
        clone.style.background = 'transparent';
        return { clone: clone, srcW: srcW };
    }

    // 手写区底色永远是白的（老师要在上面写批注）：把副本里的 `dark:` 变体类摘掉，
    // 不管当前是深色还是浅色主题，题目都按浅色主题渲染，不会是白底浅灰字。
    function stripDarkVariants(clone) {
        var nodes = [clone].concat(Array.prototype.slice.call(clone.querySelectorAll('[class*="dark:"]')));
        nodes.forEach(function (node) {
            if (!node.classList || !node.classList.length) return;
            Array.prototype.slice.call(node.classList).forEach(function (name) {
                if (name.indexOf('dark:') === 0) node.classList.remove(name);
            });
        });
    }

    // 克隆里还没加载完的图片：等它们 onload/onerror（同一张图已经缓存过，通常瞬间完成）
    function waitPaperImages(clone) {
        var pending = Array.prototype.slice.call(clone.querySelectorAll('img'))
            .filter(function (image) { return !image.complete; })
            .map(function (image) {
                return new Promise(function (resolve) {
                    image.addEventListener('load', resolve, { once: true });
                    image.addEventListener('error', resolve, { once: true });
                    setTimeout(resolve, 4000);
                });
            });
        return pending.length ? Promise.all(pending) : Promise.resolve();
    }

    function ensureBackground(state) {
        if (!state.session.background) {
            state.bgOn = false;
            updatePaperVisibility(state);
            return Promise.resolve();
        }
        if (!state.bgOn) {
            updatePaperVisibility(state);
            return Promise.resolve();
        }
        if (!state.cssW) applyCanvasSize(state, state.height);
        // 已经渲染过（切页签回来、改高度）就只要重新贴变换，不必重建副本
        if (state.bgReady) {
            applyPaperTransform(state);
            updatePaperVisibility(state);
            return Promise.resolve();
        }
        if (state.bgCapturePromise) return state.bgCapturePromise;
        state.captureHint.textContent = '正在准备题目…';
        state.bgCapturePromise = Promise.resolve().then(function () {
            var built = buildPaperClone(state);
            var clone = built.clone;
            stripDarkVariants(clone);
            var inner = state.paperInner;
            if (!inner) throw new Error('手写区还没准备好');
            // display:none 的子树量不到高度：量的时候先把这一层显出来，
            // 但副本本身先藏住，避免未缩放的一瞬间闪一下
            if (state.paper) state.paper.hidden = false;
            inner.style.visibility = 'hidden';
            inner.innerHTML = '';
            inner.style.width = built.srcW + 'px';
            inner.appendChild(clone);
            // 先按题卡原宽度量一次高度，再整体缩到手写区宽度
            var contentH = clone.offsetHeight || clone.scrollHeight || 0;
            inner.style.visibility = '';
            if (!contentH) throw new Error('题目内容高度为 0');
            state.bgSrcW = built.srcW;
            state.bgContentH = contentH;
            state.bgReady = true;
            recomputePaperScale(state);
            applyPaperTransform(state);
            updatePaperVisibility(state);
            if (state.autoHeight) {
                applyCanvasSize(state, fitHeight(state, state.bgH));
            }
            return waitPaperImages(clone);
        }).then(function () {
            state.captureHint.textContent = '';
            if (state.retry) state.retry.hidden = true;
        }).catch(function (error) {
            clearPaper(state);
            if (state.report) {
                state.report.hidden = false;
                state.report.textContent = '题目背景加载失败：'
                    + (error && error.message ? error.message : error)
                    + '（笔迹仍可正常书写和保存）';
            }
            if (state.retry) state.retry.hidden = false;
            state.captureHint.textContent = '';
        }).then(function () {
            state.bgCapturePromise = null;
        });
        return state.bgCapturePromise;
    }

    // ------------------------------------------------------------------
    // 载入当前笔记：打开题目时把最近一条笔记回填到画布，可直接续写
    // ------------------------------------------------------------------
    function applyLoadedNote(state, note) {
        if (!note) return;
        var ink = note.ink || {};
        state.noteId = note.id;
        state.textarea.value = note.body_md || '';
        state.strokes = Array.isArray(ink.strokes) ? ink.strokes : [];
        state.bounds = new WeakMap();
        // 换了一条笔记：历史清空，不能把上一条笔记的步骤撤到这一条上
        state.undoStack = [];
        state.redoStack = [];
        state.eraseSnapshot = null;
        state.currentUndoEntry = null;
        syncHistoryButtons(state);
        state.draftWidth = Number(ink.w) || 0;
        var height = Number(ink.h);
        if (height) {
            state.height = clamp(Math.round(height), MIN_HEIGHT, MAX_HEIGHT);
            state.autoHeight = false;
        }
        // 停在「文字笔记」页签时量不到手写区宽度，宽度还原交给 switchTab('ink')
        if (state.tab === 'ink' && state.root.isConnected) {
            applyCanvasSize(state, state.height);
            if (state.draftWidth && state.cssW && Math.abs(state.draftWidth - state.cssW) > 2) {
                scaleStrokes(state, state.cssW / state.draftWidth);
                state.draftWidth = 0;
                applyCanvasSize(state, state.height);
            }
        }
        state.dirty = false;
        state.status.textContent = '已载入 '
            + String(note.updated_at || note.created_at || '').slice(0, 16) + ' 的笔记，可直接续写';
    }

    function loadCurrentNote(state) {
        if (!state || !state.root.isConnected || state.noteLoaded) return Promise.resolve(null);
        var draft = DRAFTS.get(state.qid);
        if (draft && draft.dirty) {
            // 页面里还有未保存草稿，草稿优先，不能被服务端旧版本覆盖
            state.noteLoaded = true;
            return Promise.resolve(null);
        }
        state.noteLoaded = true;
        return apiRequest('/api/handout/notes?question_id=' + encodeURIComponent(state.qid))
            .then(function (data) {
                var items = (data && data.items) || [];
                var note = (data && data.current) || items[0] || null;
                if (!note || !state.root.isConnected) return null;
                if (state.dirty || state.strokes.length || state.textarea.value.trim()) {
                    // 打开后用户已经开始写：不覆盖已写内容，也不接管旧笔记，避免丢笔迹
                    return null;
                }
                applyLoadedNote(state, note);
                return note;
            }, function () {
                return null;
            });
    }

    // ------------------------------------------------------------------
    // 历史笔记
    // ------------------------------------------------------------------
    function paintInkPreview(canvas, ink) {
        if (!canvas || !ink) return;
        var width = Number(ink.w) || 340;
        var height = Number(ink.h) || 170;
        var scale = 600 / width;
        canvas.width = 600;
        canvas.height = Math.max(1, Math.round(height * scale));
        var ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.setTransform(scale, 0, 0, scale, 0, 0);
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        (ink.strokes || []).forEach(function (stroke) {
            var points = stroke.p || [];
            if (!points.length) return;
            ctx.strokeStyle = stroke.mode === 'erase' ? '#ffffff' : (stroke.c || DEFAULT_COLOR);
            ctx.fillStyle = ctx.strokeStyle;
            ctx.lineWidth = stroke.s || DEFAULT_PEN_SIZE;
            if (points.length === 1) {
                ctx.beginPath();
                ctx.arc(points[0][0], points[0][1], Math.max((stroke.s || DEFAULT_PEN_SIZE) / 2, 0.9), 0, Math.PI * 2);
                ctx.fill();
                return;
            }
            ctx.beginPath();
            ctx.moveTo(points[0][0], points[0][1]);
            for (var index = 1; index < points.length; index += 1) {
                ctx.lineTo(points[index][0], points[index][1]);
            }
            ctx.stroke();
        });
        ctx.setTransform(1, 0, 0, 1, 0, 0);
    }

    function loadHistory(box, questionId, currentId) {
        if (!box) return Promise.resolve();
        box.textContent = '加载中…';
        return apiRequest('/api/handout/notes?question_id=' + encodeURIComponent(questionId))
            .then(function (data) {
                var items = (data && data.items) || [];
                if (!items.length) {
                    box.innerHTML = '<p class="qn-empty">这道题还没有笔记</p>';
                    return;
                }
                box.innerHTML = items.map(function (note, index) {
                    var meta = [note.lesson_title || '题目笔记', String(note.created_at || '').slice(0, 16)];
                    if (note.synced_at) meta.push('已入库');
                    if (currentId && String(note.id) === String(currentId)) meta.push('当前笔记');
                    var ink = note.ink || null;
                    var hasInk = ink && (ink.strokes || []).length;
                    var hasText = Boolean(String(note.body_md || '').trim());
                    return '<div class="qn-history-item">' +
                        '<div class="qn-history-meta">' + esc(meta.join(' · ')) + '</div>' +
                        (hasText ? '<div class="qn-history-body">' + esc(note.body_md) + '</div>' : '') +
                        (hasInk
                            ? '<div class="qn-history-ink">含手写 ' + ink.strokes.length + ' 笔</div>' +
                              '<canvas class="qn-ink-preview" data-ink="' + index + '"></canvas>'
                            : '') +
                        (hasText
                            ? '<button type="button" class="qn-sync" data-sync="' + esc(note.id) + '">入库到题库</button>'
                            : '<span class="qn-sync is-disabled" title="入库只把文字写进题目点评，只有手写的笔记暂不入库">仅手写，不入库</span>') +
                    '</div>';
                }).join('');
                box.querySelectorAll('canvas[data-ink]').forEach(function (preview) {
                    var note = items[Number(preview.dataset.ink)];
                    paintInkPreview(preview, note && note.ink);
                });
                box.querySelectorAll('[data-sync]').forEach(function (button) {
                    button.addEventListener('click', function () {
                        var previous = button.textContent;
                        button.disabled = true;
                        apiRequest('/api/handout/notes/' + encodeURIComponent(button.dataset.sync) + '/sync', { method: 'POST' })
                            .then(function () {
                                button.textContent = '已入库';
                            }, function (error) {
                                button.disabled = false;
                                button.textContent = previous;
                                showToast('入库失败：' + (error && error.message ? error.message : '未知原因'));
                            });
                    });
                });
            }, function (error) {
                box.textContent = '加载失败：' + error.message;
            });
    }

    // ------------------------------------------------------------------
    // 保存
    // ------------------------------------------------------------------
    function saveNote(state) {
        var body = state.textarea.value.trim();
        if (!body && !state.strokes.length) {
            state.status.textContent = '还没有内容';
            return Promise.resolve(false);
        }
        var button = state.root.querySelector('[data-act="save"]');
        var session = state.session;
        button.disabled = true;
        state.status.textContent = '保存中…';
        return apiRequest('/api/handout/notes', {
            method: 'POST',
            body: JSON.stringify({
                // 带 id 时更新同一份题目笔记；没有 id 才新建
                id: state.noteId || undefined,
                question_id: state.qid,
                unit_id: session.unitId == null ? null : Number(session.unitId),
                lesson_id: session.lessonId == null ? null : Number(session.lessonId),
                student_id: session.studentId == null ? null : Number(session.studentId),
                kind: session.kind || 'prep',
                body_md: body,
                ink: {
                    v: 2,
                    w: Math.round(state.cssW) || 340,
                    h: state.height,
                    bg: state.bgOn ? 'stem' : 'none',
                    strokes: state.strokes
                }
            })
        }).then(function (note) {
            state.dirty = false;
            state.noteLoaded = true;
            if (note && note.id) state.noteId = note.id;
            state.status.textContent = '已保存 ' + new Date().toTimeString().slice(0, 5);
            DRAFTS.set(state.qid, {
                body: body,
                strokes: state.strokes,
                height: state.height,
                autoHeight: state.autoHeight,
                bgOn: state.bgOn,
                eraserSize: state.eraserSize,
                tab: state.tab,
                w: state.cssW,
                dirty: false
            });
            showToast('笔记已保存');
            if (state.history.open) {
                state.historyLoaded = true;
                loadHistory(state.historyBox, state.qid, state.noteId);
            }
            if (typeof session.onSaved === 'function') {
                try { session.onSaved(note, state); } catch (error) { /* 回调异常不影响保存结果 */ }
            }
            return note;
        }, function (error) {
            state.status.textContent = '保存失败';
            showToast('保存失败：' + error.message);
            return null;
        }).then(function (note) {
            button.disabled = false;
            return note;
        });
    }

    // ------------------------------------------------------------------
    // 打开 / 关闭
    // ------------------------------------------------------------------
    function activate(state) {
        // switchTab 已负责量宽、按宽度还原旧笔迹与背景截图
        switchTab(state, state.tab, false);
        if (state.strokes.length || state.textarea.value.trim()) {
            state.status.textContent = '未保存';
        }
    }

    function openPanel(options) {
        options = options || {};
        ensureZoomGuard();
        var qid = toQuestionId(options.questionId);
        if (!qid) return null;
        var existing = PANELS.get(qid);
        if (existing) return existing.state;
        var session = mergeSession(qid, options);
        var host = resolveElement(session.hostSelector, session.host);
        if (!host) return null;
        var captureEl = resolveElement(session.captureSelector, session.captureEl);
        if (session.exclusive) {
            Array.from(PANELS.keys()).forEach(function (otherId) {
                if (otherId !== qid) closePanel(otherId);
            });
        }
        ensureStyles();
        var root = buildPanel(session, host, captureEl);
        host.appendChild(root);
        var entry = { state: root._qnState, root: root };
        PANELS.set(qid, entry);
        activate(entry.state);
        loadCurrentNote(entry.state);
        if (options.restore !== true) {
            try {
                root.scrollIntoView({ behavior: 'smooth', block: 'start' });
            } catch (error) {
                root.scrollIntoView();
            }
        }
        return entry.state;
    }

    function closePanel(qid) {
        var entry = PANELS.get(qid);
        if (!entry) return false;
        var state = entry.state;
        stashDraft(state);
        if (entry.root._qnObserver) {
            try { entry.root._qnObserver.disconnect(); } catch (error) { /* 忽略 */ }
        }
        if (entry.root.parentNode) entry.root.parentNode.removeChild(entry.root);
        PANELS.delete(qid);
        syncPageZoomLock();
        var session = SESSIONS.get(qid);
        if (session && typeof session.onClosed === 'function') {
            try { session.onClosed(qid); } catch (error) { /* 忽略 */ }
        }
        return true;
    }

    function closeAll() {
        Array.from(PANELS.keys()).forEach(function (qid) {
            closePanel(qid);
        });
    }

    function togglePanel(options) {
        options = options || {};
        var qid = toQuestionId(options.questionId);
        if (!qid) return null;
        if (PANELS.has(qid)) {
            closePanel(qid);
            return null;
        }
        return openPanel(options);
    }

    function isOpen(qid) {
        return PANELS.has(toQuestionId(qid));
    }

    function snapshotOpen() {
        return Array.from(PANELS.keys());
    }

    function restore(qid, options) {
        qid = toQuestionId(qid);
        var session = SESSIONS.get(qid);
        if (!session) return null;
        var merged = Object.assign({}, session, { restore: true }, options || {});
        return openPanel(merged);
    }

    function hasDraft(qid) {
        qid = toQuestionId(qid);
        var draft = DRAFTS.get(qid);
        if (!draft || draft.dirty !== true) return false;
        return Boolean((draft.body || '').trim()) || (draft.strokes || []).length > 0;
    }

    window.QuestionNote = {
        version: VERSION,
        open: openPanel,
        toggle: togglePanel,
        close: closePanel,
        closeAll: closeAll,
        isOpen: isOpen,
        snapshotOpen: snapshotOpen,
        restore: restore,
        hasDraft: hasDraft,
        stashAll: function () {
            PANELS.forEach(function (entry) {
                stashDraft(entry.state);
            });
        },
        loadHistory: loadHistory
    };
})();
