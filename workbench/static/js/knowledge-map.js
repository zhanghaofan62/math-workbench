/**
 * 知识星图（v2）：学科网大纲 / K12 上海教材，同一套星图。
 *
 * 视觉沿用「知识星树」原型：深空底、每颗星按题量取色（红→橙→金→青→白），
 * 带光晕；单击一颗星就以它为圆心钻进去；左侧提供完整目录索引。
 *
 * 数据全部复用既有只读接口：
 *   /api/knowledge-tree/k12         K12 年级 → 章 → 知识点
 *   /api/knowledge-outline/stats    学科网体系 → 章 → 节 → 末级点
 *   /api/handout/custom-outline     老师自建节点（挂在任意节点下）
 *
 * 新增 / 删除自建节点：
 *   POST   /api/handout/custom-outline/nodes
 *   DELETE /api/handout/custom-outline/nodes/{id}
 */
(function () {
    'use strict';

    var SVG_NS = 'http://www.w3.org/2000/svg';
    var MAX_DEPTH = 2;
    var ROOT_NAMES = { k12: 'K12 · 上海教材', outline: '学科网大纲' };

    // 与「知识星树」原型一致的评分色带：冷红 → 橙 → 金 → 青绿 → 亮青。
    var SCORE_STOPS = [
        [0, '#ff3b5c'], [45, '#ff7a59'], [60, '#ffb84d'],
        [75, '#f7e36d'], [85, '#63e6c4'], [95, '#6fd6ff'], [100, '#b9f2ff']
    ];
    var EMPTY_COLOR = '#3f5570';

    var state = {
        scope: 'k12',
        data: null,
        root: null,
        nodeById: {},
        focusId: null,
        expanded: new Set(),
        query: '',
        customPayload: null,
        rawCache: {},
        maxCount: 1,
        view: { k: 1, tx: 0, ty: 0 },
        lastDragAt: 0
    };

    var viewportEl = null;
    var svgPoint = null;

    var stage = document.getElementById('km-stage');
    var svg = document.getElementById('km-svg');
    var tooltip = document.getElementById('km-tooltip');
    var loading = document.getElementById('km-loading');
    var infoEl = document.getElementById('km-info');
    var crumbsEl = document.getElementById('km-crumbs');
    var statsEl = document.getElementById('km-stats');
    var legendEl = document.getElementById('km-legend');
    var dirEl = document.getElementById('km-dir');
    var dirSearchEl = document.getElementById('km-dir-search');
    var modal = document.getElementById('km-modal');
    var modalInput = document.getElementById('km-modal-input');
    var modalSub = document.getElementById('km-modal-sub');
    var modalError = document.getElementById('km-modal-error');

    /* ------------------------------------------------------------------ */
    /* 工具                                                                 */
    /* ------------------------------------------------------------------ */

    function svgEl(tag, attrs) {
        var el = document.createElementNS(SVG_NS, tag);
        if (attrs) {
            Object.keys(attrs).forEach(function (key) { el.setAttribute(key, attrs[key]); });
        }
        return el;
    }

    function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function authHeaders() {
        var token = window.__localToken || '';
        return token ? { 'X-Local-Token': token } : {};
    }

    function getJSON(url) {
        return fetch(url, { headers: Object.assign({ Accept: 'application/json' }, authHeaders()) })
            .then(function (response) {
                if (!response.ok) throw new Error('接口返回 ' + response.status);
                return response.json();
            });
    }

    function sendJSON(method, url, body) {
        return fetch(url, {
            method: method,
            headers: Object.assign({ 'Content-Type': 'application/json', Accept: 'application/json' }, authHeaders()),
            body: body ? JSON.stringify(body) : undefined
        }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) {
                    throw new Error((data && (data.detail || data.message)) || ('接口返回 ' + response.status));
                }
                return data;
            });
        });
    }

    function stageSize() {
        var rect = stage.getBoundingClientRect();
        return { width: Math.max(rect.width, 420), height: Math.max(rect.height, 360) };
    }

    function hexToRgb(hex) {
        var h = String(hex).replace('#', '');
        return [
            parseInt(h.slice(0, 2), 16),
            parseInt(h.slice(2, 4), 16),
            parseInt(h.slice(4, 6), 16)
        ];
    }

    function rgba(hex, alpha) {
        var rgb = hexToRgb(hex);
        return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + alpha + ')';
    }

    function mix(hexA, hexB, t) {
        var a = hexToRgb(hexA);
        var b = hexToRgb(hexB);
        var out = a.map(function (value, index) {
            return Math.round(value + (b[index] - value) * t);
        });
        return '#' + out.map(function (value) { return value.toString(16).padStart(2, '0'); }).join('');
    }

    function scoreColor(score) {
        var value = Math.max(0, Math.min(100, Number(score) || 0));
        for (var i = 0; i < SCORE_STOPS.length - 1; i++) {
            var lo = SCORE_STOPS[i];
            var hi = SCORE_STOPS[i + 1];
            if (value >= lo[0] && value <= hi[0]) {
                var t = (value - lo[0]) / (hi[0] - lo[0] || 1);
                return mix(lo[1], hi[1], t);
            }
        }
        return SCORE_STOPS[SCORE_STOPS.length - 1][1];
    }

    function colorFor(node) {
        if (!node.count) return EMPTY_COLOR;
        var score = 100 * Math.log1p(node.count) / Math.log1p(state.maxCount);
        return scoreColor(score);
    }

    // 固定种子的伪随机，保证同一屏重绘时星空位置不跳。
    function makeRandom(seed) {
        var value = seed >>> 0;
        return function () {
            value = (value * 1664525 + 1013904223) >>> 0;
            return value / 4294967296;
        };
    }

    /* ------------------------------------------------------------------ */
    /* 数据适配                                                              */
    /* ------------------------------------------------------------------ */

    function makeNode(id, name, count, kind) {
        return {
            id: String(id),
            name: String(name || id),
            count: Number(count || 0),
            kind: kind || 'node',
            children: [],
            parent: null,
            custom: false
        };
    }

    function linkParents(node) {
        node.children.forEach(function (child) {
            child.parent = node;
            linkParents(child);
        });
    }

    function buildK12(data) {
        var chapterById = {};
        (data.chapters || []).forEach(function (chapter) { chapterById[chapter.id] = chapter; });
        var nodesByChapter = {};
        (data.nodes || []).forEach(function (node) {
            (nodesByChapter[node.chapter_id] = nodesByChapter[node.chapter_id] || []).push(node);
        });
        var root = makeNode('km-root-k12', ROOT_NAMES.k12, data.meta ? data.meta.question_count : 0, 'root');
        (data.grades || []).forEach(function (grade) {
            var gradeNode = makeNode(grade.id, grade.name, grade.question_count, 'grade');
            (grade.chapter_ids || []).forEach(function (cid) {
                var chapter = chapterById[cid];
                if (!chapter) return;
                var chapterNode = makeNode(chapter.id, chapter.title, chapter.question_count, 'chapter');
                (nodesByChapter[cid] || []).forEach(function (node) {
                    var leaf = makeNode(node.id, node.name, node.question_count, 'concept');
                    leaf.type = node.type;
                    chapterNode.children.push(leaf);
                });
                gradeNode.children.push(chapterNode);
            });
            root.children.push(gradeNode);
        });
        linkParents(root);
        return root;
    }

    function buildOutline(data) {
        var root = makeNode('km-root-outline', ROOT_NAMES.outline, data.total_question_count || 0, 'root');
        function convert(item) {
            var node = makeNode(item.id, item.title, item.question_count, item.is_leaf ? 'leaf' : 'section');
            (item.children || []).forEach(function (child) { node.children.push(convert(child)); });
            return node;
        }
        (data.systems || []).forEach(function (system) { root.children.push(convert(system)); });
        linkParents(root);
        return root;
    }

    function convertCustom(item) {
        var node = makeNode(item.id, item.title || item.name, item.question_count, 'custom');
        node.custom = true;
        (item.children || []).forEach(function (child) { node.children.push(convertCustom(child)); });
        return node;
    }

    function attachCustom(root, payload) {
        var overlays = (payload && payload.overlays) || {};
        var index = {};
        (function walk(node) {
            index[node.id] = node;
            node.children.forEach(walk);
        })(root);
        Object.keys(overlays).forEach(function (baseId) {
            var base = index[baseId];
            if (!base) return;
            (overlays[baseId] || []).forEach(function (item) {
                var customNode = convertCustom(item);
                base.children.push(customNode);
            });
        });
        linkParents(root);
        return root;
    }

    function collectIndex(root) {
        var index = {};
        (function walk(node) {
            index[node.id] = node;
            node.children.forEach(walk);
        })(root);
        return index;
    }

    function pathOf(node) {
        var parts = [];
        var current = node;
        while (current) { parts.unshift(current.name); current = current.parent; }
        return parts.join(' / ');
    }

    function countLeaves(node) {
        if (!node.children.length) return 1;
        return node.children.reduce(function (sum, child) { return sum + countLeaves(child); }, 0);
    }

    function nodeWeight(node) {
        return Math.max(1, countLeaves(node));
    }

    function maxCountOf(root) {
        // 根节点是总量，拿它当分母会让所有星都挤在同一种颜色里，所以取「除根以外」的最大值。
        var max = 1;
        (function walk(node) {
            if (node !== root && node.count > max) max = node.count;
            node.children.forEach(walk);
        })(root);
        return max;
    }

    /* ------------------------------------------------------------------ */
    /* 装载                                                                 */
    /* ------------------------------------------------------------------ */

    var loadGeneration = 0;
    var refreshGeneration = 0;

    function loadCustomPayload(force) {
        if (state.customPayload && !force) return Promise.resolve(state.customPayload);
        return getJSON('/api/handout/custom-outline').then(function (payload) { return payload || {}; });
    }

    function clearView() {
        state.data = null;
        state.root = null;
        state.nodeById = {};
        state.focusId = null;
        state.expanded = new Set();
        state.query = '';
        state.customPayload = null;
        dirSearchEl.value = '';
        [svg, dirEl, statsEl, legendEl, crumbsEl, infoEl].forEach(function (el) { el.innerHTML = ''; });
        infoEl.hidden = true;
        tooltip.hidden = true;
        viewportEl = null;
        closeModal();
        document.getElementById('km-modal-ok').disabled = false;
    }

    function setScopeTabs(scope) {
        document.querySelectorAll('.km-tab').forEach(function (tab) {
            var active = tab.getAttribute('data-scope') === scope;
            tab.classList.toggle('is-active', active);
            tab.setAttribute('aria-selected', active ? 'true' : 'false');
        });
    }

    function rebuildTree(payload) {
        state.root = attachCustom(
            state.scope === 'k12' ? buildK12(state.data) : buildOutline(state.data),
            payload
        );
        state.nodeById = collectIndex(state.root);
        state.maxCount = maxCountOf(state.root);
    }

    function validActiveOutline(data) {
        if (!data || data.scope !== 'active' || !Array.isArray(data.systems) ||
                data.systems.length !== 2 || !Array.isArray(data.nodes)) return false;
        var allowed = ['初中数学', '五四制小学衔接'];
        var indexed = Object.create(null);
        var roots = Object.create(null);
        var seen = Object.create(null);
        for (var i = 0; i < data.nodes.length; i++) {
            var node = data.nodes[i];
            if (!node || typeof node.id !== 'string' || !node.id || indexed[node.id] ||
                    allowed.indexOf(node.system) < 0 || node.title === '竞赛数学' ||
                    !Array.isArray(node.path) || node.path[0] !== node.system) return false;
            indexed[node.id] = node;
        }
        var stack = [];
        for (var j = 0; j < data.systems.length; j++) {
            var root = data.systems[j];
            if (!root || allowed.indexOf(root.title) < 0 || roots[root.title]) return false;
            roots[root.title] = true;
            stack.push({ item: root, system: root.title, parentId: '' });
        }
        while (stack.length) {
            var entry = stack.pop();
            var item = entry.item;
            var match = item && indexed[item.id];
            if (!match || seen[item.id] || match.system !== entry.system ||
                    (match.parent_id || '') !== entry.parentId ||
                    item.title !== match.title || item.title === '竞赛数学' ||
                    (item.system && item.system !== entry.system) ||
                    (item.path != null && (!Array.isArray(item.path) ||
                        JSON.stringify(item.path) !== JSON.stringify(match.path))) ||
                    !Array.isArray(item.children)) return false;
            seen[item.id] = true;
            item.children.forEach(function (child) {
                stack.push({ item: child, system: entry.system, parentId: item.id });
            });
        }
        return Object.keys(seen).length === data.nodes.length;
    }

    function loadScope(scope) {
        var generation = ++loadGeneration;
        ++refreshGeneration;
        state.scope = scope;
        clearView();
        setScopeTabs(scope);
        loading.hidden = false;
        loading.textContent = scope === 'outline'
            ? '正在读取学科网大纲（约 1.7MB）…'
            : '正在读取 K12 知识点…';

        var url = scope === 'k12' ? '/api/knowledge-tree/k12' : '/api/knowledge-outline/stats?scope=active';
        var dataPromise = state.rawCache[scope]
            ? Promise.resolve(state.rawCache[scope])
            : getJSON(url);

        return Promise.all([dataPromise, scope === 'k12' ? loadCustomPayload(true) : Promise.resolve({})]).then(function (results) {
            if (generation !== loadGeneration || scope !== state.scope) return;
            if (scope === 'outline' && !validActiveOutline(results[0])) {
                throw new Error('接口不支持活动大纲，无法安全显示');
            }
            state.data = results[0];
            state.customPayload = results[1];
            rebuildTree(state.customPayload);
            state.focusId = state.root.id;
            state.expanded = new Set([state.root.id]);
            state.query = '';
            dirSearchEl.value = '';
            loading.hidden = true;
            renderStats();
            renderLegend();
            renderDir();
            render();
            renderCrumbs();
            updateInfo();
            state.rawCache[scope] = results[0];
        }).catch(function (error) {
            if (generation !== loadGeneration || scope !== state.scope) return;
            clearView();
            loading.hidden = false;
            loading.textContent = '数据加载失败：' + error.message;
        });
    }

    /* ------------------------------------------------------------------ */
    /* 顶部统计 / 图例 / 面包屑                                              */
    /* ------------------------------------------------------------------ */

    function customCount() {
        return Object.keys(state.nodeById).filter(function (key) {
            return state.nodeById[key].custom;
        }).length;
    }

    function renderStats() {
        var chips = [];
        if (state.scope === 'k12') {
            var meta = state.data.meta || {};
            chips.push(['章', meta.chapter_count || 0]);
            chips.push(['知识点', meta.node_count || 0]);
            chips.push(['题', meta.question_count || 0]);
        } else {
            chips.push(['体系', (state.data.systems || []).length]);
            chips.push(['节点', (state.data.nodes || []).length]);
            chips.push(['题', state.data.total_question_count || 0]);
        }
        var html = chips.map(function (item) {
            return '<span class="km-chip"><b>' + item[1] + '</b> ' + item[0] + '</span>';
        }).join('');
        html += '<span class="km-chip is-custom"><b>' + customCount() + '</b> 个自建节点</span>';
        statsEl.innerHTML = html;
    }

    function renderLegend() {
        legendEl.innerHTML =
            '<span><i style="background:#b9f2ff"></i>题多</span>' +
            '<span><i style="background:#63e6c4"></i>题中</span>' +
            '<span><i style="background:#ff7a59"></i>题少</span>' +
            '<span><i style="background:#3f5570"></i>无题</span>' +
            '<span><i class="ring"></i>自建节点</span>';
    }

    function ancestorsOf(node) {
        var list = [];
        var current = node;
        while (current) { list.unshift(current); current = current.parent; }
        return list;
    }

    function renderCrumbs() {
        var focus = state.nodeById[state.focusId];
        if (!focus) return;
        var chain = ancestorsOf(focus);
        var html = '';
        chain.forEach(function (node, index) {
            if (index === chain.length - 1) {
                html += '<span class="km-crumb-current">' + escapeHtml(node.name) + '</span>';
            } else {
                html += '<button type="button" data-focus="' + escapeHtml(node.id) + '">' +
                    escapeHtml(node.name) + '</button><span>›</span>';
            }
        });
        crumbsEl.innerHTML = html;
        crumbsEl.querySelectorAll('[data-focus]').forEach(function (btn) {
            btn.addEventListener('click', function () { drillTo(btn.getAttribute('data-focus')); });
        });
    }

    /* ------------------------------------------------------------------ */
    /* 左侧目录索引                                                          */
    /* ------------------------------------------------------------------ */

    function expandAncestors(node) {
        var current = node ? node.parent : null;
        while (current) {
            state.expanded.add(current.id);
            current = current.parent;
        }
    }

    function renderDir() {
        if (!state.root) { dirEl.innerHTML = ''; return; }
        var query = String(state.query || '').trim();
        if (query) {
            var matches = [];
            Object.keys(state.nodeById).forEach(function (key) {
                var node = state.nodeById[key];
                if (node.kind === 'root') return;
                if (node.name.indexOf(query) === -1) return;
                matches.push(node);
            });
            matches.sort(function (a, b) { return b.count - a.count; });
            matches = matches.slice(0, 60);
            if (!matches.length) {
                dirEl.innerHTML = '<div class="km-dir-empty">没有匹配的节点</div>';
                return;
            }
            dirEl.innerHTML = matches.map(function (node) {
                return dirRow(node, 0, { hideCaret: true, hint: pathOf(node.parent || node) });
            }).join('');
            bindDirEvents();
            return;
        }

        var html = '';
        (function walk(node) {
            if (node.id !== state.root.id) {
                html += dirRow(node, node.depth || 0, {});
            }
            if (state.expanded.has(node.id)) {
                node.children.forEach(function (child) {
                    child.depth = (node.depth || 0) + (node.id === state.root.id ? 0 : 1);
                    walk(child);
                });
            }
        })(state.root);

        if (!html) html = '<div class="km-dir-empty">这棵大纲还没有节点</div>';
        dirEl.innerHTML = html;
        bindDirEvents();
    }

    function dirRow(node, depth, options) {
        var cls = 'km-dir-row';
        if (node.id === state.focusId) cls += ' is-active';
        if (node.custom) cls += ' is-custom';
        if (!node.count) cls += ' is-empty';
        var caret = '';
        if (!(options && options.hideCaret)) {
            caret = node.children.length
                ? '<span class="km-dir-caret" data-toggle="' + escapeHtml(node.id) + '">' +
                    (state.expanded.has(node.id) ? '▾' : '▸') + '</span>'
                : '<span class="km-dir-caret">·</span>';
        }
        var hint = options && options.hint
            ? '<span class="km-dir-count" title="' + escapeHtml(options.hint) + '">' + node.count + '</span>'
            : '<span class="km-dir-count">' + node.count + '</span>';
        return '<button type="button" class="' + cls + '" data-id="' + escapeHtml(node.id) + '"' +
            ' style="padding-left:' + (8 + depth * 12) + 'px">' +
            caret +
            '<span class="km-dir-name">' + escapeHtml(node.name) + '</span>' +
            hint +
            '</button>';
    }

    function bindDirEvents() {
        dirEl.querySelectorAll('.km-dir-row').forEach(function (row) {
            row.addEventListener('click', function (event) {
                var toggle = event.target.closest ? event.target.closest('[data-toggle]') : null;
                if (toggle) {
                    event.stopPropagation();
                    var toggleId = toggle.getAttribute('data-toggle');
                    if (state.expanded.has(toggleId)) state.expanded.delete(toggleId);
                    else state.expanded.add(toggleId);
                    renderDir();
                    return;
                }
                drillTo(row.getAttribute('data-id'));
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* 星图渲染                                                              */
    /* ------------------------------------------------------------------ */

    function render() {
        hideTooltip();
        var size = stageSize();
        clear(svg);
        svg.setAttribute('viewBox', '0 0 ' + Math.round(size.width) + ' ' + Math.round(size.height));
        svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

        var focus = state.nodeById[state.focusId];
        if (!focus) return;

        var cx = size.width / 2;
        var cy = size.height / 2;
        var half = Math.min(size.width, size.height) / 2;
        var rings = [half * 0.42, half * 0.72];

        var gBack = svgEl('g', { 'class': 'km-back' });
        var gView = svgEl('g', { 'class': 'km-viewport' });
        var gRings = svgEl('g', { 'class': 'km-rings' });
        var gLinks = svgEl('g', { 'class': 'km-links' });
        var gNodes = svgEl('g', { 'class': 'km-nodes' });
        gView.appendChild(gRings);
        gView.appendChild(gLinks);
        gView.appendChild(gNodes);
        svg.appendChild(gBack);
        svg.appendChild(gView);
        viewportEl = gView;

        drawStarfield(gBack, size);
        rings.forEach(function (radius) {
            gRings.appendChild(svgEl('circle', {
                'class': 'km-ring', cx: cx, cy: cy, r: radius
            }));
        });

        drawCenter(focus, cx, cy, gNodes);
        layoutChildren(focus, -Math.PI / 2, Math.PI * 1.5, 1, rings, cx, cy, gLinks, gNodes);
        applyView();
    }

    /* ------------------------------------------------------------------ */
    /* 缩放 / 平移                                                          */
    /* ------------------------------------------------------------------ */

    var MIN_ZOOM = 0.45;
    var MAX_ZOOM = 3.2;

    function applyView() {
        if (!viewportEl) return;
        viewportEl.setAttribute(
            'transform',
            'translate(' + state.view.tx.toFixed(2) + ',' + state.view.ty.toFixed(2) + ') scale(' +
                state.view.k.toFixed(4) + ')'
        );
    }

    function resetView() {
        state.view = { k: 1, tx: 0, ty: 0 };
        applyView();
    }

    function clientToSvg(clientX, clientY) {
        if (!svgPoint) svgPoint = svg.createSVGPoint();
        svgPoint.x = clientX;
        svgPoint.y = clientY;
        var matrix = svg.getScreenCTM();
        if (!matrix) return { x: clientX, y: clientY };
        return svgPoint.matrixTransform(matrix.inverse());
    }

    function userUnitsPerPixel() {
        var matrix = svg.getScreenCTM();
        if (!matrix || !matrix.a) return 1;
        return 1 / matrix.a;
    }

    function clampZoom(value) {
        return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, value));
    }

    // 以某个屏幕点为中心缩放：该点下的内容保持不动
    function zoomAt(clientX, clientY, nextK) {
        var point = clientToSvg(clientX, clientY);
        var k = clampZoom(nextK);
        var ux = (point.x - state.view.tx) / state.view.k;
        var uy = (point.y - state.view.ty) / state.view.k;
        state.view.k = k;
        state.view.tx = point.x - ux * k;
        state.view.ty = point.y - uy * k;
        applyView();
    }

    function zoomBy(factor) {
        var rect = stage.getBoundingClientRect();
        zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, state.view.k * factor);
    }

    function drawStarfield(layer, size) {
        var rand = makeRandom(Math.round(size.width) * 7919 + Math.round(size.height));
        var count = Math.min(220, Math.round((size.width * size.height) / 9000));
        for (var i = 0; i < count; i++) {
            layer.appendChild(svgEl('circle', {
                cx: (rand() * size.width).toFixed(1),
                cy: (rand() * size.height).toFixed(1),
                r: (0.4 + rand() * 1.1).toFixed(2),
                fill: '#cfe3ff',
                opacity: (0.05 + rand() * 0.3).toFixed(2)
            }));
        }
        for (var j = 0; j < 6; j++) {
            layer.appendChild(svgEl('circle', {
                cx: (rand() * size.width).toFixed(1),
                cy: (rand() * size.height).toFixed(1),
                r: (1.6 + rand() * 2.4).toFixed(1),
                fill: '#9fc4ff',
                opacity: '0.10'
            }));
        }
    }

    function drawCenter(focus, cx, cy, layer) {
        var g = svgEl('g', { 'class': 'km-center', transform: 'translate(' + cx + ',' + cy + ')' });
        var title = svgEl('text', { y: -4, 'class': 'km-center-title' });
        title.textContent = focus.name.length > 16 ? focus.name.slice(0, 15) + '…' : focus.name;
        var sub = svgEl('text', { y: 15, 'class': 'km-center-sub' });
        sub.textContent = focus.count + ' 题 · ' + focus.children.length + ' 个下级';
        g.appendChild(title);
        g.appendChild(sub);
        layer.appendChild(g);
    }

    function layoutChildren(parent, startAngle, endAngle, depth, rings, cx, cy, gLinks, gNodes) {
        if (depth > MAX_DEPTH) return;
        var children = parent.children;
        if (!children.length) return;

        var weights = depth === 1
            ? children.map(function () { return 1; })
            : children.map(nodeWeight);
        var total = weights.reduce(function (a, b) { return a + b; }, 0) || 1;
        var cursor = startAngle;
        var radius = rings[Math.min(depth, rings.length) - 1];

        children.forEach(function (child, index) {
            var span = (endAngle - startAngle) * (weights[index] / total);
            var a0 = cursor;
            var a1 = cursor + span;
            cursor = a1;
            var mid = (a0 + a1) / 2;
            var x = cx + Math.cos(mid) * radius;
            var y = cy + Math.sin(mid) * radius;

            var from = depth === 1 ? { x: cx, y: cy } : (parent._pos || { x: cx, y: cy });
            gLinks.appendChild(svgEl('line', {
                'class': 'km-spoke', x1: from.x, y1: from.y, x2: x, y2: y
            }));

            drawNode(child, x, y, mid, gNodes, depth, span, children.length);
            layoutChildren(child, a0, a1, depth + 1, rings, cx, cy, gLinks, gNodes);
        });
    }

    function drawNode(node, x, y, angle, layer, depth, span, siblingCount) {
        node._pos = { x: x, y: y };
        var color = colorFor(node);
        var maxCount = state.maxCount || 1;
        var core = node.custom
            ? 4.6
            : (node.count ? 2.4 + 6.4 * Math.sqrt(node.count / maxCount) : 2.0);

        var g = svgEl('g', {
            'class': 'km-node' + (node.custom ? ' is-custom' : '') + (node.count ? '' : ' is-empty'),
            transform: 'translate(' + x + ',' + y + ')'
        });

        // 光晕：三圈递减透明度，模拟星点发散
        if (node.count) {
            g.appendChild(svgEl('circle', { r: (core * 3.8).toFixed(1), fill: color, opacity: '0.08' }));
            g.appendChild(svgEl('circle', { r: (core * 2.3).toFixed(1), fill: color, opacity: '0.15' }));
            g.appendChild(svgEl('circle', { r: (core * 1.5).toFixed(1), fill: color, opacity: '0.26' }));
        }
        g.appendChild(svgEl('circle', {
            'class': 'km-core',
            r: core,
            fill: color,
            stroke: node.count ? 'rgba(255,255,255,0.28)' : 'rgba(120,150,190,0.28)',
            'stroke-width': '1'
        }));
        if (node.count > maxCount * 0.45) {
            g.appendChild(svgEl('circle', { r: (core * 0.34).toFixed(1), fill: '#ffffff', opacity: '0.85' }));
        }
        if (node.custom) {
            g.appendChild(svgEl('circle', {
                r: core + 5,
                fill: 'none',
                stroke: '#e2b34b',
                'stroke-width': '1.2',
                'stroke-dasharray': '3 3'
            }));
        }
        layer.appendChild(g);
        bindNode(g, node);

        var atRoot = state.focusId === state.root.id;
        var showLabel = depth === 1
            ? siblingCount <= 60
            : (!atRoot && siblingCount <= 12 && span >= 0.12);
        if (window.innerWidth < 560) showLabel = false;
        if (!showLabel) return;

        var deg = angle * 180 / Math.PI;
        var flip = deg > 90 || deg < -90;
        var labelRadius = core + 12;
        var text = svgEl('text', {
            'class': 'km-label',
            transform: 'rotate(' + deg + ') translate(' + labelRadius + ',0)' + (flip ? ' rotate(180)' : ''),
            'text-anchor': flip ? 'end' : 'start',
            'dominant-baseline': 'middle'
        });
        text.textContent = node.name.length > 10 ? node.name.slice(0, 9) + '…' : node.name;
        g.appendChild(text);
    }

    /* ------------------------------------------------------------------ */
    /* 交互                                                                 */
    /* ------------------------------------------------------------------ */

    function bindNode(g, node) {
        g.addEventListener('mouseenter', function (event) { showTooltip(node, event); });
        g.addEventListener('mousemove', moveTooltip);
        g.addEventListener('mouseleave', hideTooltip);
        g.addEventListener('click', function (event) {
            event.stopPropagation();
            if (Date.now() - state.lastDragAt < 250) return;
            drillTo(node.id);
        });
    }

    function drillTo(nodeId) {
        var node = state.nodeById[nodeId];
        if (!node) return;
        state.focusId = node.id;
        expandAncestors(node);
        state.expanded.add(node.id);
        resetView();
        render();
        renderCrumbs();
        updateInfo();
        renderDir();
        var active = dirEl.querySelector('.km-dir-row.is-active');
        if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest' });
    }

    function showTooltip(node, event) {
        var lines = [];
        if (node.custom) lines.push('<div class="km-tt-custom">自建节点 · 继承上级范围</div>');
        lines.push('<div class="km-tt-meta">' + escapeHtml(pathOf(node.parent || node)) + '</div>');
        lines.push('<div class="km-tt-meta">' + node.count + ' 题 · ' + node.children.length + ' 个下级</div>');
        if (node.children.length) lines.push('<div class="km-tt-meta">单击钻进去</div>');
        tooltip.innerHTML = '<div><b>' + escapeHtml(node.name) + '</b></div>' + lines.join('');
        tooltip.hidden = false;
        moveTooltip(event);
    }

    function moveTooltip(event) {
        if (tooltip.hidden || !event) return;
        var x = event.clientX + 16;
        var y = event.clientY + 16;
        var rect = tooltip.getBoundingClientRect();
        if (x + rect.width > window.innerWidth - 12) x = event.clientX - rect.width - 16;
        if (y + rect.height > window.innerHeight - 12) y = event.clientY - rect.height - 16;
        tooltip.style.left = Math.max(8, x) + 'px';
        tooltip.style.top = Math.max(8, y) + 'px';
    }

    function hideTooltip() { tooltip.hidden = true; }

    /* ------------------------------------------------------------------ */
    /* 右侧信息卡                                                            */
    /* ------------------------------------------------------------------ */

    function updateInfo() {
        var node = state.nodeById[state.focusId];
        if (!node) { infoEl.hidden = true; return; }

        var html = '';
        html += '<h2>' + escapeHtml(node.name) +
            (node.custom ? ' <span class="km-chip is-custom" style="padding:1px 6px;font-size:10px">自建</span>' : '') + '</h2>';
        html += '<div class="km-info-sub">' + escapeHtml(pathOf(node.parent || node)) + '</div>';
        html += '<div class="km-stat-row">' +
            '<div><b>' + node.count + '</b>题</div>' +
            '<div><b>' + node.children.length + '</b>直接下级</div>' +
            '<div><b>' + countLeaves(node) + '</b>末级</div>' +
            '</div>';
        html += '<div class="km-actions">';
        if (state.scope === 'outline') {
            html += '<div>活动学科网视图暂不显示或编辑自建节点；原有自建数据保留不变。</div>';
        } else {
            html += '<button type="button" class="km-btn km-btn-primary" data-action="add">＋ 新增子节点</button>';
            if (node.custom) {
                html += '<button type="button" class="km-btn km-btn-danger" data-action="delete">删除这个自建节点</button>';
            }
        }
        html += '</div>';

        var customChildren = node.children.filter(function (child) { return child.custom; });
        if (customChildren.length) {
            html += '<div class="km-custom-list"><h3>此节点下的自建节点</h3>';
            customChildren.forEach(function (child) {
                html += '<div class="km-custom-item" data-custom="' + escapeHtml(child.id) + '">' +
                    escapeHtml(child.name) + '<small>' + child.count + ' 题</small></div>';
            });
            html += '</div>';
        }

        infoEl.innerHTML = html;
        infoEl.hidden = false;
        infoEl.querySelectorAll('[data-action]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var action = btn.getAttribute('data-action');
                if (action === 'add') openAddDialog(node);
                if (action === 'delete') deleteNode(node);
            });
        });
        infoEl.querySelectorAll('[data-custom]').forEach(function (item) {
            item.addEventListener('click', function () {
                drillTo(item.getAttribute('data-custom'));
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* 新增 / 删除自建节点                                                   */
    /* ------------------------------------------------------------------ */

    var pendingParent = null;

    function openAddDialog(parentNode) {
        if (state.scope !== 'k12' || !state.root) return;
        pendingParent = parentNode;
        modalSub.textContent = '挂在「' + parentNode.name + '」下面；新节点会自动沿用这一支的题目范围。';
        modalInput.value = '';
        modalError.hidden = true;
        modal.hidden = false;
        window.setTimeout(function () { modalInput.focus(); }, 30);
    }

    function closeModal() {
        modal.hidden = true;
        pendingParent = null;
        modalInput.value = '';
        modalError.hidden = true;
    }

    function submitAdd() {
        if (state.scope !== 'k12' || !state.root) return;
        var generation = loadGeneration;
        var title = String(modalInput.value || '').trim();
        if (!title) {
            modalError.textContent = '节点名称不能为空';
            modalError.hidden = false;
            return;
        }
        if (!pendingParent) return;
        var parent = pendingParent;
        var okBtn = document.getElementById('km-modal-ok');
        okBtn.disabled = true;
        sendJSON('POST', '/api/handout/custom-outline/nodes', { title: title, parent_id: parent.id })
            .then(function () {
                if (generation !== loadGeneration || state.scope !== 'k12') return;
                closeModal();
                return refreshTree();
            })
            .then(function () {
                if (generation === loadGeneration && state.scope === 'k12' && state.nodeById[parent.id]) drillTo(parent.id);
            })
            .catch(function (error) {
                if (generation !== loadGeneration || state.scope !== 'k12') return;
                modalError.textContent = '新增失败：' + error.message;
                modalError.hidden = false;
            })
            .then(function () { if (generation === loadGeneration) okBtn.disabled = false; });
    }

    function deleteNode(node) {
        if (state.scope !== 'k12' || !state.root || !node.custom) return;
        var generation = loadGeneration;
        if (!window.confirm('删除自建节点「' + node.name + '」？它下面的自建节点会一起删除。')) return;
        var parentId = node.parent ? node.parent.id : state.root.id;
        sendJSON('DELETE', '/api/handout/custom-outline/nodes/' + encodeURIComponent(node.id))
            .then(function () {
                if (generation === loadGeneration && state.scope === 'k12') return refreshTree();
            })
            .then(function () {
                if (generation === loadGeneration && state.scope === 'k12') drillTo(parentId);
            })
            .catch(function (error) {
                if (generation === loadGeneration && state.scope === 'k12') window.alert('删除失败：' + error.message);
            });
    }

    function refreshTree() {
        if (state.scope !== 'k12' || !state.root) return Promise.resolve();
        var scope = state.scope;
        var generation = loadGeneration;
        var refresh = ++refreshGeneration;
        return loadCustomPayload(true).then(function (payload) {
            if (generation !== loadGeneration || scope !== state.scope || refresh !== refreshGeneration || !state.root) return;
            state.customPayload = payload;
            var oldFocus = state.focusId;
            rebuildTree(payload);
            if (!state.nodeById[oldFocus]) state.focusId = state.root.id;
            renderStats();
            renderDir();
            render();
            renderCrumbs();
            updateInfo();
        });
    }

    /* ------------------------------------------------------------------ */
    /* 初始化                                                                */
    /* ------------------------------------------------------------------ */

    function bindViewport() {
        svg.addEventListener('wheel', function (event) {
            event.preventDefault();
            var factor = Math.exp(-event.deltaY * 0.0015);
            zoomAt(event.clientX, event.clientY, state.view.k * factor);
        }, { passive: false });

        var pointers = new Map();
        var drag = null;
        var pinch = null;

        function pinchInfo() {
            var list = Array.from(pointers.values());
            var a = list[0];
            var b = list[1];
            return {
                dist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
                cx: (a.x + b.x) / 2,
                cy: (a.y + b.y) / 2,
                k: state.view.k,
                tx: state.view.tx,
                ty: state.view.ty
            };
        }

        // 注意：不要在 pointerdown 就 setPointerCapture——那会把随后的 click 事件
        // 重定向到 svg，星星就点不动了。只有真正开始拖拽或双指时才捕获指针。
        function capture(event) {
            try { svg.setPointerCapture(event.pointerId); } catch (error) { /* 忽略 */ }
        }

        svg.addEventListener('pointerdown', function (event) {
            if (event.pointerType === 'mouse' && event.button !== 0) return;
            pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
            if (pointers.size === 1) {
                drag = { x: event.clientX, y: event.clientY, tx: state.view.tx, ty: state.view.ty, moved: false };
                pinch = null;
                svg.classList.add('is-grabbing');
            } else if (pointers.size === 2) {
                drag = null;
                pinch = pinchInfo();
                pointers.forEach(function (_value, pointerId) {
                    try { svg.setPointerCapture(pointerId); } catch (error) { /* 忽略 */ }
                });
            }
        });

        svg.addEventListener('pointermove', function (event) {
            if (!pointers.has(event.pointerId)) return;
            pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });

            if (pointers.size >= 2 && pinch) {
                var info = pinchInfo();
                var point = clientToSvg(info.cx, info.cy);
                var ratio = info.dist / pinch.dist;
                var k = clampZoom(pinch.k * ratio);
                var ux = (point.x - pinch.tx) / pinch.k;
                var uy = (point.y - pinch.ty) / pinch.k;
                state.view.k = k;
                state.view.tx = point.x - ux * k;
                state.view.ty = point.y - uy * k;
                applyView();
                return;
            }

            if (!drag) return;
            var dx = event.clientX - drag.x;
            var dy = event.clientY - drag.y;
            if (!drag.moved && Math.abs(dx) + Math.abs(dy) > 5) {
                drag.moved = true;
                capture(event);  // 真正开始拖了才捕获，避免影响普通点击
            }
            if (!drag.moved) return;
            var unit = userUnitsPerPixel();
            state.view.tx = drag.tx + dx * unit;
            state.view.ty = drag.ty + dy * unit;
            applyView();
        });

        function endPointer(event) {
            if (!pointers.has(event.pointerId)) return;
            var wasDrag = !!(drag && drag.moved);
            pointers.delete(event.pointerId);
            if (pointers.size < 2) pinch = null;
            if (pointers.size === 1) {
                var rest = Array.from(pointers.values())[0];
                drag = { x: rest.x, y: rest.y, tx: state.view.tx, ty: state.view.ty, moved: true };
            }
            if (pointers.size === 0) {
                if (wasDrag) state.lastDragAt = Date.now();
                drag = null;
                svg.classList.remove('is-grabbing');
            }
        }

        svg.addEventListener('pointerup', endPointer);
        svg.addEventListener('pointercancel', endPointer);

        document.getElementById('km-zoom').addEventListener('click', function (event) {
            var btn = event.target.closest ? event.target.closest('[data-zoom]') : null;
            if (!btn) return;
            var action = btn.getAttribute('data-zoom');
            if (action === 'in') zoomBy(1.25);
            if (action === 'out') zoomBy(0.8);
            if (action === 'reset') resetView();
        });
    }

    function bindGlobal() {
        document.querySelectorAll('.km-tab').forEach(function (tab) {
            tab.addEventListener('click', function () {
                var scope = tab.getAttribute('data-scope');
                if (scope === state.scope) return;
                loadScope(scope);
            });
        });

        dirSearchEl.addEventListener('input', function () {
            state.query = dirSearchEl.value;
            renderDir();
        });

        document.getElementById('km-dir-collapse').addEventListener('click', function () {
            if (!state.root) return;
            state.expanded = new Set([state.root.id]);
            renderDir();
        });

        document.getElementById('km-modal-cancel').addEventListener('click', closeModal);
        document.getElementById('km-modal-ok').addEventListener('click', submitAdd);
        modal.addEventListener('click', function (event) {
            if (event.target === modal) closeModal();
        });
        modalInput.addEventListener('keydown', function (event) {
            if (event.key === 'Enter') { event.preventDefault(); submitAdd(); }
            if (event.key === 'Escape') closeModal();
        });

        window.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                if (!modal.hidden) { closeModal(); return; }
                var focus = state.nodeById[state.focusId];
                if (focus && focus.parent) drillTo(focus.parent.id);
            }
        });

        var timer = null;
        window.addEventListener('resize', function () {
            window.clearTimeout(timer);
            timer = window.setTimeout(render, 160);
        });

        document.getElementById('km-dir-foot').innerHTML =
            '单击星星钻进去，Esc 返回上一层；滚轮缩放、拖拽平移。<br>K12 可新增自建节点；活动学科网暂不显示或编辑自建节点。';
    }

    bindViewport();
    bindGlobal();
    loadScope('outline');
})();
