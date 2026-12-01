/**
 * K12 知识树 · 上海教材目录（只读）
 *
 * 数据来自 GET /api/knowledge-tree/k12：
 *   grades  → 六至九年级 + 五四衔接
 *   chapters→ 33 个上海教材章节（K12 知识点按映射落入）
 *   nodes   → 657 个 Concept / Skill，带题量
 *   edges   → 276 条 prerequisites_for（前置 → 后继）
 *
 * 三级视图：全景（年级）→ 年级（章 + 知识点分布）→ 章（知识点 + 前置连线）。
 * 不引入构建工具，纯原生 DOM + SVG。
 */
(function () {
    'use strict';

    var SVG_NS = 'http://www.w3.org/2000/svg';
    var API_URL = '/api/knowledge-tree/k12';

    var state = {
        data: null,
        nodesById: {},
        chaptersById: {},
        gradesById: {},
        edgesByTarget: {},
        edgesBySource: {},
        chapterExternal: {},
        view: { level: 0, gradeId: null, chapterId: null },
        hovered: null,
        showPrereq: true,
        nodeEls: {},
        flashId: null
    };

    var stage = document.getElementById('kt-stage');
    var svg = document.getElementById('kt-svg');
    var tooltip = document.getElementById('kt-tooltip');
    var loading = document.getElementById('kt-loading');
    var treeEl = document.getElementById('kt-tree');
    var statsEl = document.getElementById('kt-stats');
    var infoEl = document.getElementById('kt-info');
    var depsEl = document.getElementById('kt-deps');
    var crumbsEl = document.getElementById('kt-crumbs');
    var searchEl = document.getElementById('kt-search');
    var searchResultsEl = document.getElementById('kt-search-results');
    var legendEl = document.getElementById('kt-legend');
    var toggleEl = document.getElementById('kt-prereq-toggle');

    /* ------------------------------------------------------------------ */
    /* 工具函数                                                             */
    /* ------------------------------------------------------------------ */

    function svgEl(tag, attrs) {
        var el = document.createElementNS(SVG_NS, tag);
        if (attrs) {
            Object.keys(attrs).forEach(function (key) {
                el.setAttribute(key, attrs[key]);
            });
        }
        return el;
    }

    function clear(el) {
        while (el.firstChild) {
            el.removeChild(el.firstChild);
        }
    }

    function pct(value, total) {
        if (!total) return 0;
        return Math.round((value / total) * 100);
    }

    function chapterShortTitle(title) {
        // “第17章 三角形” → “第17章 三角形”，保留章号便于老师对照教材
        return title;
    }

    function dotRadius(count, maxCount) {
        if (!count) return 2.2;
        var ratio = Math.sqrt(count / Math.max(maxCount, 1));
        return 2.6 + ratio * 4.2;
    }

    function nodeColorClass(node) {
        if (!node.question_count) return 'is-empty';
        if (node.type === 'Skill') return 'is-skill';
        return '';
    }

    function attachmentPoint(angle, radius) {
        return {
            x: Math.cos(angle) * radius,
            y: Math.sin(angle) * radius
        };
    }

    /* ------------------------------------------------------------------ */
    /* 数据装载与索引                                                        */
    /* ------------------------------------------------------------------ */

    function loadData() {
        return fetch(API_URL, { headers: { 'Accept': 'application/json' } }).then(function (response) {
            if (!response.ok) {
                throw new Error('接口返回 ' + response.status);
            }
            return response.json();
        });
    }

    function buildIndex() {
        var data = state.data;
        data.grades.forEach(function (grade) {
            state.gradesById[grade.id] = grade;
        });
        data.chapters.forEach(function (chapter) {
            state.chaptersById[chapter.id] = chapter;
        });
        data.nodes.forEach(function (node) {
            state.nodesById[node.id] = node;
        });
        data.edges.forEach(function (edge) {
            if (!state.edgesByTarget[edge.target]) state.edgesByTarget[edge.target] = [];
            if (!state.edgesBySource[edge.source]) state.edgesBySource[edge.source] = [];
            state.edgesByTarget[edge.target].push(edge);
            state.edgesBySource[edge.source].push(edge);
        });
        data.chapters.forEach(function (chapter) {
            state.chapterExternal[chapter.id] = { in: [], out: [] };
        });
        data.edges.forEach(function (edge) {
            var source = state.nodesById[edge.source];
            var target = state.nodesById[edge.target];
            if (!source || !target) return;
            if (!edge.cross_chapter) return;
            if (state.chapterExternal[target.chapter_id]) {
                state.chapterExternal[target.chapter_id].in.push(edge);
            }
            if (state.chapterExternal[source.chapter_id]) {
                state.chapterExternal[source.chapter_id].out.push(edge);
            }
        });
    }

    function chaptersOfGrade(gradeId) {
        var grade = state.gradesById[gradeId];
        if (!grade) return [];
        return grade.chapter_ids.map(function (id) {
            return state.chaptersById[id];
        }).filter(Boolean);
    }

    function chapterNodes(chapterId) {
        return state.data.nodes.filter(function (node) {
            return node.chapter_id === chapterId;
        });
    }

    /* ------------------------------------------------------------------ */
    /* 顶部统计 / 图例 / 面包屑                                              */
    /* ------------------------------------------------------------------ */

    function renderStats() {
        var meta = state.data.meta;
        var parts = [
            ['章', meta.chapter_count],
            ['知识点', meta.node_count],
            ['题', meta.question_count],
            ['前置', meta.edge_count]
        ];
        var html = parts.map(function (item) {
            return '<span class="kt-chip"><b>' + item[1] + '</b> ' + item[0] + '</span>';
        }).join('');
        html += '<span class="kt-chip is-warn"><b>' + meta.cross_chapter_edge_count + '</b> 条跨章前置</span>';
        html += '<span class="kt-chip is-warn"><b>' + meta.nodes_without_questions + '</b> 个知识点无题</span>';
        statsEl.innerHTML = html;
    }

    function renderLegend() {
        legendEl.innerHTML =
            '<span><i style="background:#7fa6d8"></i>有题知识点</span>' +
            '<span><i style="background:#3d4a63"></i>无题</span>' +
            '<span><i style="background:#e2b34b"></i>解题技能</span>' +
            '<span><i style="background:#4fd1c5"></i>前置连线</span>';
    }

    function renderCrumbs() {
        var html = '';
        if (state.view.level === 0) {
            html = '<span class="kt-crumb-current">全部年级</span>';
        } else {
            html = '<button type="button" data-nav="root">全部年级</button>';
            var grade = state.gradesById[state.view.gradeId];
            if (state.view.level === 1) {
                html += '<span>›</span><span class="kt-crumb-current">' + escapeHtml(grade ? grade.name : '') + '</span>';
            } else {
                var chapter = state.chaptersById[state.view.chapterId];
                html += '<span>›</span><button type="button" data-nav="grade">' + escapeHtml(grade ? grade.name : '') + '</button>';
                html += '<span>›</span><span class="kt-crumb-current">' + escapeHtml(chapter ? chapterShortTitle(chapter.title) : '') + '</span>';
            }
        }
        crumbsEl.innerHTML = html;
        Array.prototype.forEach.call(crumbsEl.querySelectorAll('[data-nav]'), function (btn) {
            btn.addEventListener('click', function () {
                var nav = btn.getAttribute('data-nav');
                if (nav === 'root') {
                    navigate(0, null, null);
                } else if (nav === 'grade') {
                    navigate(1, state.view.gradeId, null);
                }
            });
        });
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    /* ------------------------------------------------------------------ */
    /* 侧栏目录                                                              */
    /* ------------------------------------------------------------------ */

    function renderSidebar(expandedGrades) {
        var html = '';
        state.data.grades.forEach(function (grade) {
            var active = state.view.gradeId === grade.id;
            var expanded = expandedGrades.has(grade.id) || active;
            html += '<button type="button" class="kt-grade-row' + (active ? ' is-active' : '') + '" data-grade="' + grade.id + '">';
            html += '<span class="kt-caret">' + (expanded ? '▾' : '▸') + '</span>';
            html += '<span>' + escapeHtml(grade.name) + '</span>';
            if (grade.is_fallback) html += '<span class="kt-tag">兜底</span>';
            html += '<span class="kt-count">' + grade.chapter_count + ' 章 · ' + grade.node_count + ' 点</span>';
            html += '</button>';
            if (expanded) {
                html += '<div class="kt-chapter-list">';
                chaptersOfGrade(grade.id).forEach(function (chapter) {
                    var chapterActive = state.view.chapterId === chapter.id;
                    html += '<button type="button" class="kt-chapter-row' + (chapterActive ? ' is-active' : '') +
                        (chapter.is_fallback ? ' is-fallback' : '') + '" data-chapter="' + chapter.id + '">';
                    html += '<span>' + escapeHtml(chapterShortTitle(chapter.title)) + '</span>';
                    html += '<span class="kt-count">' + chapter.node_count + ' 点 · ' + chapter.question_count + ' 题</span>';
                    html += '</button>';
                });
                html += '</div>';
            }
        });
        treeEl.innerHTML = html;

        Array.prototype.forEach.call(treeEl.querySelectorAll('[data-grade]'), function (btn) {
            btn.addEventListener('click', function () {
                var gradeId = btn.getAttribute('data-grade');
                if (state.view.gradeId === gradeId && state.view.level === 1) {
                    if (expandedGrades.has(gradeId)) {
                        expandedGrades.delete(gradeId);
                    } else {
                        expandedGrades.add(gradeId);
                    }
                    renderSidebar(expandedGrades);
                    return;
                }
                expandedGrades.add(gradeId);
                navigate(1, gradeId, null);
            });
        });
        Array.prototype.forEach.call(treeEl.querySelectorAll('[data-chapter]'), function (btn) {
            btn.addEventListener('click', function () {
                var chapterId = btn.getAttribute('data-chapter');
                var chapter = state.chaptersById[chapterId];
                if (!chapter) return;
                expandedGrades.add('grade::' + chapter.grade);
                navigate(2, 'grade::' + chapter.grade, chapterId);
            });
        });
    }

    var expandedGradeIds = new Set();

    /* ------------------------------------------------------------------ */
    /* 导航                                                                 */
    /* ------------------------------------------------------------------ */

    function navigate(level, gradeId, chapterId) {
        state.view.level = level;
        state.view.gradeId = gradeId || null;
        state.view.chapterId = chapterId || null;
        if (gradeId) expandedGradeIds.add(gradeId);
        hideTooltip();
        renderSidebar(expandedGradeIds);
        renderCrumbs();
        render();
        updateInfoCard();
        updateDepsPanel();
    }

    /* ------------------------------------------------------------------ */
    /* 画布渲染                                                              */
    /* ------------------------------------------------------------------ */

    function stageSize() {
        var rect = stage.getBoundingClientRect();
        return { width: Math.max(rect.width, 480), height: Math.max(rect.height, 360) };
    }

    function render() {
        hideTooltip();
        var size = stageSize();
        clear(svg);
        svg.setAttribute('viewBox', '0 0 ' + Math.round(size.width) + ' ' + Math.round(size.height));
        svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

        var defs = svgEl('defs');
        [
            ['kt-arrow', 'rgba(79,209,197,0.75)'],
            ['kt-arrow-warn', 'rgba(226,179,75,0.8)']
        ].forEach(function (item) {
            var marker = svgEl('marker', {
                id: item[0],
                viewBox: '0 0 10 10',
                refX: '9',
                refY: '5',
                markerWidth: '6',
                markerHeight: '6',
                orient: 'auto'
            });
            marker.appendChild(svgEl('path', { d: 'M0,0 L10,5 L0,10 z', fill: item[1] }));
            defs.appendChild(marker);
        });
        svg.appendChild(defs);

        var gLinks = svgEl('g', { 'class': 'kt-layer-links' });
        var gNodes = svgEl('g', { 'class': 'kt-layer-nodes' });
        svg.appendChild(gLinks);
        svg.appendChild(gNodes);

        state.nodeEls = {};
        var cx = size.width / 2;
        var cy = size.height / 2;
        var ctx = { cx: cx, cy: cy, width: size.width, height: size.height, links: gLinks, nodes: gNodes };

        if (state.view.level === 0) {
            drawOverview(ctx);
        } else if (state.view.level === 1) {
            drawGradeView(ctx);
        } else {
            drawChapterView(ctx);
        }
    }

    function drawCenter(ctx, title, sub) {
        var g = svgEl('g', {
            'class': 'kt-center-label',
            transform: 'translate(' + ctx.cx + ',' + ctx.cy + ')'
        });
        var t1 = svgEl('text', { y: -6, 'class': 'kt-center-title' });
        t1.textContent = title;
        var t2 = svgEl('text', { y: 14, 'class': 'kt-center-sub' });
        t2.textContent = sub;
        g.appendChild(t1);
        g.appendChild(t2);
        ctx.nodes.appendChild(g);
    }

    /* ---------------- 全景：9 个年级 ---------------- */

    function drawOverview(ctx) {
        var grades = state.data.grades;
        var radius = Math.min(ctx.width, ctx.height) * 0.3;
        var start = -Math.PI / 2;
        var step = (Math.PI * 2) / grades.length;

        drawCenter(ctx, '初中数学 · K12', grades.length + ' 个年级 · ' + state.data.meta.chapter_count + ' 章 · ' + state.data.meta.node_count + ' 个知识点');

        grades.forEach(function (grade, index) {
            var angle = start + step * index;
            var point = attachmentPoint(angle, radius);
            var x = ctx.cx + point.x;
            var y = ctx.cy + point.y;

            var spoke = svgEl('line', {
                'class': 'kt-spoke',
                x1: ctx.cx, y1: ctx.cy, x2: x, y2: y
            });
            ctx.links.appendChild(spoke);

            var g = svgEl('g', {
                'class': 'kt-grade-node',
                transform: 'translate(' + x + ',' + y + ')',
                'data-grade': grade.id
            });
            g.appendChild(svgEl('circle', { r: 46 }));
            var label = svgEl('text', { 'class': 'kt-node-label', y: -4 });
            label.textContent = grade.name;
            var sub = svgEl('text', { 'class': 'kt-node-sub', y: 14 });
            sub.textContent = grade.chapter_count + ' 章 · ' + grade.node_count + ' 点';
            g.appendChild(label);
            g.appendChild(sub);
            ctx.nodes.appendChild(g);

            bindNodeEvents(g, function () {
                navigate(1, grade.id, null);
            }, function () {
                return {
                    title: grade.name,
                    lines: [
                        grade.chapter_count + ' 章 · ' + grade.node_count + ' 个知识点',
                        grade.question_count + ' 道题（去重）',
                        grade.is_fallback ? '兜底章节：原 K12 未映射到上海目录的知识点' : '点击查看章节'
                    ]
                };
            });
        });
    }

    /* ---------------- 年级视图：章 + 知识点分布 ---------------- */

    function drawGradeView(ctx) {
        var grade = state.gradesById[state.view.gradeId];
        if (!grade) {
            drawOverview(ctx);
            return;
        }
        var chapters = chaptersOfGrade(grade.id);
        var total = chapters.reduce(function (sum, chapter) { return sum + chapter.node_count; }, 0) || 1;
        var innerRadius = Math.min(ctx.width, ctx.height) * 0.24;
        var outerRadius = Math.min(ctx.width, ctx.height) * 0.42;
        var maxCount = Math.max.apply(null, chapters.map(function (c) {
            return Math.max.apply(null, chapterNodes(c.id).map(function (n) { return n.question_count; }));
        }).concat([1]));

        drawCenter(ctx, grade.name, chapters.length + ' 章 · ' + grade.node_count + ' 个知识点 · ' + grade.question_count + ' 题');

        var cursor = -Math.PI / 2;
        chapters.forEach(function (chapter) {
            var span = (Math.PI * 2) * (chapter.node_count / total);
            var gap = Math.min(0.05, span * 0.12);
            var startAngle = cursor + gap / 2;
            var endAngle = cursor + span - gap / 2;
            var boundary = cursor;
            cursor += span;
            var mid = (startAngle + endAngle) / 2;

            // 章节分界刻度，避免整圈弧带看起来是一条线
            var tickInner = attachmentPoint(boundary, outerRadius + 6);
            var tickOuter = attachmentPoint(boundary, outerRadius + 30);
            ctx.links.appendChild(svgEl('line', {
                'class': 'kt-tick',
                x1: ctx.cx + tickInner.x, y1: ctx.cy + tickInner.y,
                x2: ctx.cx + tickOuter.x, y2: ctx.cy + tickOuter.y
            }));

            // 知识点小点
            var nodes = chapterNodes(chapter.id);
            nodes.forEach(function (node, index) {
                var ratio = nodes.length <= 1 ? 0.5 : index / (nodes.length - 1);
                var angle = startAngle + (endAngle - startAngle) * ratio;
                var point = attachmentPoint(angle, outerRadius);
                var x = ctx.cx + point.x;
                var y = ctx.cy + point.y;
                var dot = svgEl('g', {
                    'class': 'kt-concept-node ' + nodeColorClass(node),
                    transform: 'translate(' + x + ',' + y + ')',
                    'data-node': node.id
                });
                dot.appendChild(svgEl('circle', {
                    'class': 'kt-dot',
                    r: dotRadius(node.question_count, maxCount)
                }));
                ctx.nodes.appendChild(dot);
                state.nodeEls[node.id] = dot;
                bindConceptEvents(dot, node);
            });

            var point = attachmentPoint(mid, innerRadius);
            var x = ctx.cx + point.x;
            var y = ctx.cy + point.y;
            var line = svgEl('line', {
                'class': 'kt-spoke',
                x1: ctx.cx, y1: ctx.cy, x2: x, y2: y
            });
            ctx.links.appendChild(line);

            // 章的知识点分布弧带：把散点按章节圈成一段
            var bandRadius = outerRadius + 18;
            var bandStart = attachmentPoint(startAngle, bandRadius);
            var bandEnd = attachmentPoint(endAngle, bandRadius);
            var largeArc = (endAngle - startAngle) > Math.PI ? 1 : 0;
            ctx.links.appendChild(svgEl('path', {
                'class': 'kt-band',
                d: 'M' + (ctx.cx + bandStart.x) + ',' + (ctx.cy + bandStart.y) +
                    ' A' + bandRadius + ',' + bandRadius + ' 0 ' + largeArc + ' 1 ' +
                    (ctx.cx + bandEnd.x) + ',' + (ctx.cy + bandEnd.y)
            }));

            var g = svgEl('g', {
                'class': 'kt-chapter-node' + (chapter.is_fallback ? ' is-fallback' : ''),
                transform: 'translate(' + x + ',' + y + ')',
                'data-chapter': chapter.id
            });
            g.appendChild(svgEl('circle', { r: 54 }));
            var label = svgEl('text', { 'class': 'kt-node-label', y: -3, 'text-anchor': 'middle' });
            label.textContent = shortChapter(chapter.title);
            var sub = svgEl('text', { 'class': 'kt-node-sub', y: 13, 'text-anchor': 'middle' });
            sub.textContent = chapter.node_count + ' 点 · ' + chapter.question_count + ' 题';
            g.appendChild(label);
            g.appendChild(sub);
            ctx.nodes.appendChild(g);

            bindNodeEvents(g, function () {
                navigate(2, grade.id, chapter.id);
            }, function () {
                return {
                    title: chapter.title,
                    lines: [
                        chapter.node_count + ' 个知识点 · ' + chapter.question_count + ' 道题',
                        '本章前置关系 ' + intraEdgeCount(chapter.id) + ' 条',
                        chapter.is_fallback ? '兜底章节：未映射到上海目录的知识点集中在此' : '点击查看知识点与前置关系'
                    ]
                };
            });
        });
    }

    function shortChapter(title) {
        // 章名过长时去掉“第N章 ”前缀，保留核心词，避免圆内文字溢出
        return String(title || '').replace(/^第\s*\d+\s*章\s*/, '');
    }

    function intraEdgeCount(chapterId) {
        return state.data.edges.filter(function (edge) {
            if (edge.cross_chapter) return false;
            var node = state.nodesById[edge.source];
            return node && node.chapter_id === chapterId;
        }).length;
    }

    /* ---------------- 章视图：知识点 + 前置连线 ---------------- */

    function drawChapterView(ctx) {
        var chapter = state.chaptersById[state.view.chapterId];
        if (!chapter) {
            drawOverview(ctx);
            return;
        }
        var nodes = chapterNodes(chapter.id);
        var externalTargetIds = {};
        ((state.chapterExternal[chapter.id] || { in: [], out: [] }).in || []).forEach(function (edge) {
            externalTargetIds[edge.target] = true;
        });
        // 标签是径向排的：名字越长，圆环越小，避免文字被画布裁掉
        var longestName = nodes.reduce(function (max, node) {
            return Math.max(max, node.name.length);
        }, 0);
        var labelFont = nodes.length > 30 ? 11 : 11.5;
        var half = Math.min(ctx.width, ctx.height) / 2;
        var radiusLimit = half - 26 - longestName * labelFont * 0.95;
        var radius = Math.max(half * 0.36, Math.min(half * 0.6, radiusLimit));
        var count = nodes.length || 1;
        var maxCount = Math.max.apply(null, nodes.map(function (n) { return n.question_count; }).concat([1]));
        var positions = {};

        nodes.forEach(function (node, index) {
            var angle = -Math.PI / 2 + (Math.PI * 2) * (index / count);
            positions[node.id] = angle;
        });

        drawCenter(
            ctx,
            chapter.title,
            nodes.length + ' 个知识点 · ' + chapter.question_count + ' 题 · ' +
            intraEdgeCount(chapter.id) + ' 条章内前置'
        );

        // 前置连线（先画，压在点下面）
        var intraEdges = state.data.edges.filter(function (edge) {
            if (edge.cross_chapter) return false;
            var source = state.nodesById[edge.source];
            return source && source.chapter_id === chapter.id;
        });

        if (state.showPrereq) {
            intraEdges.forEach(function (edge) {
                var a1 = positions[edge.source];
                var a2 = positions[edge.target];
                if (a1 === undefined || a2 === undefined) return;
                var p1 = attachmentPoint(a1, radius);
                var p2 = attachmentPoint(a2, radius);
                var mid = (a1 + a2) / 2;
                var control = attachmentPoint(mid, radius * 0.42);
                var path = svgEl('path', {
                    'class': 'kt-link' + (edge.backward ? ' is-backward' : ''),
                    d: 'M' + (ctx.cx + p1.x) + ',' + (ctx.cy + p1.y) +
                        ' Q' + (ctx.cx + control.x) + ',' + (ctx.cy + control.y) +
                        ' ' + (ctx.cx + p2.x) + ',' + (ctx.cy + p2.y),
                    'data-edge-source': edge.source,
                    'data-edge-target': edge.target
                });
                ctx.links.appendChild(path);
            });
        }

        nodes.forEach(function (node) {
            var angle = positions[node.id];
            var point = attachmentPoint(angle, radius);
            var x = ctx.cx + point.x;
            var y = ctx.cy + point.y;
            var g = svgEl('g', {
                'class': 'kt-concept-node ' + nodeColorClass(node),
                transform: 'translate(' + x + ',' + y + ')',
                'data-node': node.id
            });
            g.appendChild(svgEl('circle', {
                'class': 'kt-dot',
                r: dotRadius(node.question_count, maxCount) + 1.2
            }));
            if (externalTargetIds[node.id]) {
                g.appendChild(svgEl('circle', {
                    'class': 'kt-external-ring',
                    r: dotRadius(node.question_count, maxCount) + 6
                }));
            }
            ctx.nodes.appendChild(g);
            state.nodeEls[node.id] = g;

            // 径向标签（挂在中心坐标系上，避免叠加节点位移）
            var deg = (angle * 180) / Math.PI;
            var flip = deg > 90 || deg < -90;
            var labelRadius = radius + 14;
            var text = svgEl('text', {
                'class': 'kt-node-label' + (node.question_count ? '' : ' is-empty'),
                transform: 'translate(' + ctx.cx + ',' + ctx.cy + ') rotate(' + deg + ') translate(' + labelRadius + ',0)' +
                    (flip ? ' rotate(180)' : ''),
                'text-anchor': flip ? 'end' : 'start',
                'dominant-baseline': 'middle',
                'data-label-for': node.id
            });
            text.textContent = node.name.length > 14 ? node.name.slice(0, 13) + '…' : node.name;
            var countSpan = svgEl('tspan', { 'class': 'kt-node-count', dx: 6 });
            countSpan.textContent = node.question_count + ' 题';
            text.appendChild(countSpan);
            ctx.nodes.appendChild(text);

            bindConceptEvents(g, node);
        });

        if (state.flashId && state.nodeEls[state.flashId]) {
            var target = state.nodeEls[state.flashId];
            target.classList.add('is-target');
            window.setTimeout(function () {
                target.classList.remove('is-target');
            }, 2400);
            state.flashId = null;
        }
    }

    /* ------------------------------------------------------------------ */
    /* 事件绑定                                                              */
    /* ------------------------------------------------------------------ */

    function bindNodeEvents(el, onClick, tooltipFactory) {
        el.addEventListener('click', function (event) {
            event.stopPropagation();
            onClick();
        });
        el.addEventListener('mouseenter', function (event) {
            var info = tooltipFactory();
            showTooltip(info.title, info.lines, event);
        });
        el.addEventListener('mousemove', function (event) {
            moveTooltip(event);
        });
        el.addEventListener('mouseleave', hideTooltip);
    }

    function bindConceptEvents(el, node) {
        el.addEventListener('click', function (event) {
            event.stopPropagation();
            showNodeInfo(node);
        });
        el.addEventListener('mouseenter', function (event) {
            showTooltip(node.name, nodeTooltipLines(node), event);
            highlightRelations(node.id);
        });
        el.addEventListener('mousemove', moveTooltip);
        el.addEventListener('mouseleave', function () {
            hideTooltip();
            highlightRelations(null);
        });
    }

    function nodeTooltipLines(node) {
        var lines = [];
        lines.push((node.type === 'Skill' ? '解题技能' : '知识概念') + ' · ' + node.question_count + ' 道题');
        if (node.importance) lines.push('重要度：' + node.importance);
        var preds = (state.edgesByTarget[node.id] || []).length;
        var succs = (state.edgesBySource[node.id] || []).length;
        if (preds || succs) {
            lines.push('前置 ' + preds + ' 个 · 后继 ' + succs + ' 个');
        } else {
            lines.push('图谱中没有登记前置关系');
        }
        return lines;
    }

    function highlightRelations(nodeId) {
        var links = svg.querySelectorAll('.kt-link');
        Array.prototype.forEach.call(links, function (link) {
            link.classList.remove('is-hot');
            link.classList.remove('is-dim');
        });
        var nodesEls = svg.querySelectorAll('.kt-concept-node');
        Array.prototype.forEach.call(nodesEls, function (el) {
            el.classList.remove('is-dim');
            el.classList.remove('is-linked');
        });
        var labelEls = svg.querySelectorAll('.kt-node-label[data-label-for]');
        Array.prototype.forEach.call(labelEls, function (el) {
            el.classList.remove('is-dim');
            el.classList.remove('is-linked');
        });
        if (!nodeId) return;
        var related = [nodeId];
        (state.edgesByTarget[nodeId] || []).forEach(function (edge) { related.push(edge.source); });
        (state.edgesBySource[nodeId] || []).forEach(function (edge) { related.push(edge.target); });
        if (related.length <= 1) return;
        Array.prototype.forEach.call(links, function (link) {
            var source = link.getAttribute('data-edge-source');
            var target = link.getAttribute('data-edge-target');
            if (source === nodeId || target === nodeId) {
                link.classList.add('is-hot');
            } else {
                link.classList.add('is-dim');
            }
        });
        Array.prototype.forEach.call(nodesEls, function (el) {
            var id = el.getAttribute('data-node');
            if (id === nodeId) return;
            if (related.indexOf(id) !== -1) {
                el.classList.add('is-linked');
            } else {
                el.classList.add('is-dim');
            }
        });
        Array.prototype.forEach.call(labelEls, function (el) {
            var id = el.getAttribute('data-label-for');
            if (id === nodeId) return;
            if (related.indexOf(id) !== -1) {
                el.classList.add('is-linked');
            } else {
                el.classList.add('is-dim');
            }
        });
    }

    /* ------------------------------------------------------------------ */
    /* 提示框                                                                */
    /* ------------------------------------------------------------------ */

    function showTooltip(title, lines, event) {
        tooltip.innerHTML = '<div><b>' + escapeHtml(title) + '</b></div>' +
            lines.map(function (line) {
                return '<div class="kt-tt-meta">' + escapeHtml(line) + '</div>';
            }).join('');
        tooltip.hidden = false;
        moveTooltip(event);
    }

    function moveTooltip(event) {
        if (tooltip.hidden || !event) return;
        var x = event.clientX + 16;
        var y = event.clientY + 16;
        var rect = tooltip.getBoundingClientRect();
        if (x + rect.width > window.innerWidth - 12) {
            x = event.clientX - rect.width - 16;
        }
        if (y + rect.height > window.innerHeight - 12) {
            y = event.clientY - rect.height - 16;
        }
        tooltip.style.left = Math.max(8, x) + 'px';
        tooltip.style.top = Math.max(8, y) + 'px';
    }

    function hideTooltip() {
        tooltip.hidden = true;
    }

    /* ------------------------------------------------------------------ */
    /* 右侧信息卡 / 左下依赖卡                                                */
    /* ------------------------------------------------------------------ */

    function updateInfoCard() {
        if (state.view.level === 0) {
            var meta = state.data.meta;
            infoEl.innerHTML =
                '<h2>上海教材目录 · K12 知识点</h2>' +
                '<div class="kt-info-sub">北大 K12 图谱映射到上海新教材</div>' +
                '<div class="kt-info-grid">' +
                '<div><b>' + meta.chapter_count + '</b>章</div>' +
                '<div><b>' + meta.node_count + '</b>知识点</div>' +
                '<div><b>' + meta.question_count + '</b>题（去重）</div>' +
                '<div><b>' + meta.edge_count + '</b>条前置</div>' +
                '</div>';
        } else if (state.view.level === 1) {
            var grade = state.gradesById[state.view.gradeId];
            if (!grade) { infoEl.hidden = true; return; }
            infoEl.innerHTML =
                '<h2>' + escapeHtml(grade.name) + '</h2>' +
                '<div class="kt-info-sub">' + grade.chapter_count + ' 章</div>' +
                '<div class="kt-info-grid">' +
                '<div><b>' + grade.node_count + '</b>知识点</div>' +
                '<div><b>' + grade.question_count + '</b>题（去重）</div>' +
                '</div>';
        } else {
            var chapter = state.chaptersById[state.view.chapterId];
            if (!chapter) { infoEl.hidden = true; return; }
            var nodes = chapterNodes(chapter.id);
            var empty = nodes.filter(function (n) { return !n.question_count; }).length;
            infoEl.innerHTML =
                '<h2>' + escapeHtml(chapter.title) + '</h2>' +
                '<div class="kt-info-sub">' + escapeHtml(chapter.grade) + (chapter.is_fallback ? ' · 兜底章节' : '') + '</div>' +
                '<div class="kt-info-grid">' +
                '<div><b>' + chapter.node_count + '</b>知识点</div>' +
                '<div><b>' + chapter.question_count + '</b>题（去重）</div>' +
                '<div><b>' + intraEdgeCount(chapter.id) + '</b>条章内前置</div>' +
                '<div><b>' + empty + '</b>个无题</div>' +
                '</div>';
        }
        infoEl.hidden = false;
    }

    function showNodeInfo(node) {
        var chapter = state.chaptersById[node.chapter_id];
        var preds = state.edgesByTarget[node.id] || [];
        var succs = state.edgesBySource[node.id] || [];
        var lines = [];
        lines.push((node.type === 'Skill' ? '解题技能' : '知识概念') + ' · ' + node.question_count + ' 道题');
        if (node.importance) lines.push('重要度：' + node.importance);
        lines.push('所属：' + (chapter ? chapter.title : ''));
        if (preds.length) {
            lines.push('前置：' + preds.map(function (edge) {
                var source = state.nodesById[edge.source];
                return source ? source.name : '';
            }).filter(Boolean).join('、'));
        }
        infoEl.innerHTML =
            '<h2>' + escapeHtml(node.name) + '</h2>' +
            '<div class="kt-info-sub">' + lines.slice(0, 2).map(escapeHtml).join(' · ') + '</div>' +
            '<div style="font-size:12px;line-height:1.7;color:var(--kt-text-dim)">' +
            lines.slice(2).map(function (line) { return escapeHtml(line); }).join('<br>') +
            '</div>';
        infoEl.hidden = false;
    }

    function updateDepsPanel() {
        if (state.view.level !== 2) {
            depsEl.hidden = true;
            return;
        }
        var chapter = state.chaptersById[state.view.chapterId];
        var external = state.chapterExternal[chapter.id] || { in: [], out: [] };
        var html = '';

        if (external.in.length) {
            html += '<h3>外部前置（前置于本章）</h3>';
            external.in.forEach(function (edge) {
                var source = state.nodesById[edge.source];
                var sourceChapter = source ? state.chaptersById[source.chapter_id] : null;
                html += '<button type="button" class="kt-dep' + (edge.backward ? ' is-backward' : '') + '" data-jump="' + edge.source + '">' +
                    '<span class="kt-dep-arrow">←</span>' + escapeHtml(source ? source.name : '') +
                    '<small>' + escapeHtml(sourceChapter ? sourceChapter.grade + ' · ' + sourceChapter.title : '') + '</small>' +
                    '</button>';
            });
        }
        if (external.out.length) {
            html += '<h3>外部后继（本章知识被用于）</h3>';
            external.out.forEach(function (edge) {
                var target = state.nodesById[edge.target];
                var targetChapter = target ? state.chaptersById[target.chapter_id] : null;
                html += '<button type="button" class="kt-dep' + (edge.backward ? ' is-backward' : '') + '" data-jump="' + edge.target + '">' +
                    '<span class="kt-dep-arrow">→</span>' + escapeHtml(target ? target.name : '') +
                    '<small>' + escapeHtml(targetChapter ? targetChapter.grade + ' · ' + targetChapter.title : '') + '</small>' +
                    '</button>';
            });
        }

        if (!html) {
            depsEl.hidden = true;
            return;
        }
        depsEl.innerHTML = html;
        depsEl.hidden = false;
        Array.prototype.forEach.call(depsEl.querySelectorAll('[data-jump]'), function (btn) {
            btn.addEventListener('click', function () {
                var node = state.nodesById[btn.getAttribute('data-jump')];
                if (!node) return;
                state.flashId = node.id;
                navigate(2, 'grade::' + node.grade, node.chapter_id);
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* 搜索                                                                  */
    /* ------------------------------------------------------------------ */

    function runSearch(query) {
        var text = String(query || '').trim();
        if (!text) {
            searchResultsEl.hidden = true;
            return;
        }
        var matches = state.data.nodes.filter(function (node) {
            return node.name.indexOf(text) !== -1;
        }).slice(0, 30);
        if (!matches.length) {
            searchResultsEl.innerHTML = '<div class="kt-search-empty">没有匹配的知识点</div>';
            searchResultsEl.hidden = false;
            return;
        }
        searchResultsEl.innerHTML = matches.map(function (node) {
            var chapter = state.chaptersById[node.chapter_id];
            return '<button type="button" class="kt-search-item" data-node="' + node.id + '">' +
                escapeHtml(node.name) +
                '<small>' + escapeHtml((chapter ? chapter.grade + ' · ' + chapter.title : '') + ' · ' + node.question_count + ' 题') + '</small>' +
                '</button>';
        }).join('');
        searchResultsEl.hidden = false;

        Array.prototype.forEach.call(searchResultsEl.querySelectorAll('[data-node]'), function (item) {
            item.addEventListener('click', function () {
                var node = state.nodesById[item.getAttribute('data-node')];
                if (!node) return;
                searchResultsEl.hidden = true;
                searchEl.value = '';
                state.flashId = node.id;
                navigate(2, 'grade::' + node.grade, node.chapter_id);
            });
        });
    }

    /* ------------------------------------------------------------------ */
    /* 初始化                                                                */
    /* ------------------------------------------------------------------ */

    function bindGlobal() {
        toggleEl.addEventListener('change', function () {
            state.showPrereq = toggleEl.checked;
            render();
        });
        searchEl.addEventListener('input', function () {
            runSearch(searchEl.value);
        });
        searchEl.addEventListener('focus', function () {
            if (searchEl.value.trim()) runSearch(searchEl.value);
        });
        document.addEventListener('click', function (event) {
            if (!searchResultsEl.contains(event.target) && event.target !== searchEl) {
                searchResultsEl.hidden = true;
            }
        });
        window.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                searchResultsEl.hidden = true;
                if (state.view.level === 2) navigate(1, state.view.gradeId, null);
                else if (state.view.level === 1) navigate(0, null, null);
            }
        });
        var resizeTimer = null;
        window.addEventListener('resize', function () {
            window.clearTimeout(resizeTimer);
            resizeTimer = window.setTimeout(render, 160);
        });
        document.getElementById('kt-sidebar-foot').innerHTML =
            '数据：k12_nodes / k12_edges / question_k12_labels + shanghai_chapter_mapping.json<br>' +
            '前置关系来自北大 K12 图谱 prerequisites_for，仅作教研参考。';
    }

    function start() {
        loadData().then(function (data) {
            state.data = data;
            buildIndex();
            loading.hidden = true;
            renderStats();
            renderLegend();
            renderCrumbs();
            renderSidebar(expandedGradeIds);
            render();
            updateInfoCard();
            updateDepsPanel();
            bindGlobal();
        }).catch(function (error) {
            loading.textContent = '知识点数据加载失败：' + error.message;
        });
    }

    start();
})();
