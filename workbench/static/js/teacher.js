/* 教师测试版一期：教师模式前端适配。
 * 由后端在教师会话的页面 <head> 注入 window.__teacherMode 后加载本脚本。
 * 真正的权限边界在后端路由白名单；这里只做界面收敛：
 *   - 隐藏管理入口（录题编辑、学生、游戏、系统设置、关机等）
 *   - 首页强制进入「找题 · 组卷」工作台
 *   - 悬浮身份条 + 「我的 AI 设置」弹窗（老师自填 DeepSeek key）
 * 规则：不用正则后行断言；不引入构建工具；CSS 属性选择器覆盖动态渲染的按钮。
 */
(function () {
    'use strict';
    if (!window.__teacherMode) { return; }
    var TEACHER = window.__teacherMode;
    var PATH = window.location.pathname;

    /* ---------- 1. 按页面隐藏管理元素 ---------- */
    var css = '';
    if (PATH === '/' || PATH === '/index.html') {
        css += [
            '#bankWorkspaceSection{display:none !important}',
            '#workspaceDropdownArrow{display:none !important}',
            '#workspaceDropdownBtn{cursor:default !important}',
            'button[onclick="openSettingsModal()"]{display:none !important}',
            'button[onclick="confirmShutdown()"]{display:none !important}',
            '#statsOpenBtn{display:none !important}',
            '[data-paper-favorite]{display:none !important}',
            '[title="从题库删除（同时从已保存试卷移除）"]{display:none !important}',
            'button[onclick="openHomeworkExportModal()"]{display:none !important}',
            'button[onclick="openGamePackageExportModal()"]{display:none !important}',
            '#ws-btn-bank,#ws-btn-module5,#ws-btn-written-homework,#ws-btn-finished-handouts,#ws-btn-lesson-plan,#ws-btn-growth-timeline,#ws-btn-wrong-book,#ws-btn-monitor{display:none !important}'
        ].join('\n');
    }
    if (PATH.indexOf('/handout') === 0) {
        css += [
            '#wrongReviewToggle,#wrongReviewBody,#wrongReviewOpen,#wrongReviewHint,#wrongReviewStudent{display:none !important}',
            '#manageCustomOutlineTop{display:none !important}',
            'a[href^="/?question="]{display:none !important}',
            'a[href="/homework-wrong-book"],a[href="/written-homework"],a[href="/finished-handouts"],a[href="/image-review"]{display:none !important}'
        ].join('\n');
    }
    if (PATH === '/game-admin') {
        // 教师只用「今日闯关 + 二维码」；BKT 自动题包、云同步、历史包、批改设置是管理员功能。
        css += [
            '#dailyBktAutomationTitle,#dailyBktAutomationMeta,#dailyBktAutomationStatus,',
            '#dailyBktAutomationSummary,#dailyBktAutomationPending,',
            '#retryDailyBktAutomation,#refreshDailyBktAutomation{display:none !important}',
            '#packageHistory,#importBtn{display:none !important}',
            '#saveCloudConfig,#publishCloud,#pullCloudYesterday,#pullCloudToday{display:none !important}',
            '#cloudUrl,#cloudSyncKey,#cloudSyncState,#cloudSyncHint{display:none !important}'
        ].join('\n');
    }
    if (PATH === '/knowledge-map') {
        css += '.km-btn[data-action="add"],.km-btn[data-action="delete"]{display:none !important}';
    }
    if (css) {
        var style = document.createElement('style');
        style.setAttribute('data-teacher-mode', '1');
        style.textContent = css;
        document.head.appendChild(style);
    }

    /* ---------- 2. 右上角账户菜单（姓名 / 账号 / AI 设置 / 退出） ---------- */
    function buildAccountMenu() {
        if (document.getElementById('teacherAccountMenu')) { return; }
        var header = document.querySelector('header');
        if (!header) { return; }
        var wrap = document.createElement('div');
        wrap.id = 'teacherAccountMenu';
        wrap.style.cssText = 'position:relative;display:flex;align-items:center;margin-left:8px;';
        wrap.innerHTML = ''
            + '<button type="button" id="teacherAccountBtn" style="display:flex;align-items:center;gap:6px;'
            + 'border:1px solid rgba(148,163,184,.35);background:rgba(255,255,255,.65);border-radius:999px;'
            + 'padding:6px 12px;font-size:12px;font-weight:600;color:#334155;cursor:pointer;white-space:nowrap;">'
            + '<span style="display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;'
            + 'border-radius:999px;background:#7c3aed;color:#fff;font-size:11px;">师</span>'
            + '<span id="teacherAccountName">' + escapeHtml(TEACHER.name) + '</span>'
            + '<span style="color:#94a3b8;font-size:10px;">▾</span>'
            + '</button>'
            + '<div id="teacherAccountPanel" style="display:none;position:absolute;right:0;top:calc(100% + 8px);'
            + 'width:250px;background:#fff;border:1px solid #e2e8f0;border-radius:14px;'
            + 'box-shadow:0 16px 40px rgba(15,23,42,.18);padding:12px;z-index:99999;">'
            + '<div style="font-size:13px;font-weight:700;color:#1e293b;" id="teacherPanelName">' + escapeHtml(TEACHER.name) + '</div>'
            + '<div style="font-size:11px;color:#64748b;margin-top:2px;">账号：' + escapeHtml(TEACHER.id) + ' · 教师</div>'
            + '<div id="teacherAiState" style="font-size:11px;margin-top:6px;color:#b45309;"></div>'
            + '<div style="height:1px;background:#eef2f7;margin:10px 0;"></div>'
            + '<button type="button" id="teacherMenuAi" style="width:100%;text-align:left;border:0;background:transparent;'
            + 'padding:7px 6px;border-radius:8px;font-size:12px;color:#334155;cursor:pointer;">我的 AI 设置（API Key）</button>'
            + '<a href="/teacher" style="display:block;padding:7px 6px;border-radius:8px;font-size:12px;color:#334155;text-decoration:none;">功能入口首页</a>'
            + '<a href="/manual" style="display:block;padding:7px 6px;border-radius:8px;font-size:12px;color:#334155;text-decoration:none;">使用手册</a>'
            + '<a href="/guide" style="display:block;padding:7px 6px;border-radius:8px;font-size:12px;color:#334155;text-decoration:none;">快速上手</a>'
            + '<div style="height:1px;background:#eef2f7;margin:8px 0;"></div>'
            + '<a href="/logout" style="display:block;padding:7px 6px;border-radius:8px;font-size:12px;color:#b91c1c;text-decoration:none;">退出登录</a>'
            + '</div>';
        // 插在页头最右侧
        header.appendChild(wrap);

        var btn = document.getElementById('teacherAccountBtn');
        var panel = document.getElementById('teacherAccountPanel');
        btn.addEventListener('click', function (event) {
            event.stopPropagation();
            panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
        });
        document.addEventListener('click', function (event) {
            if (!wrap.contains(event.target)) { panel.style.display = 'none'; }
        });
        document.getElementById('teacherMenuAi').addEventListener('click', function () {
            panel.style.display = 'none';
            openAiSettings();
        });
        refreshMe();
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function refreshMe() {
        fetch('/api/teacher/me', { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                var state = document.getElementById('teacherAiState');
                if (state) {
                    state.textContent = data.deepseek_ready
                        ? ('AI 已就绪' + (data.siliconflow_ready ? '（含语音）' : ''))
                        : 'AI 未配置：点「我的 AI 设置」填 DeepSeek Key';
                    state.style.color = data.deepseek_ready ? '#047857' : '#b45309';
                }
                window.__teacherAiReady = !!data.deepseek_ready;
            })
            .catch(function () { /* 账户菜单失败不阻塞页面 */ });
    }

    /* ---------- 3. 「我的 AI 设置」弹窗 ---------- */
    function openAiSettings() {
        var old = document.getElementById('teacherAiModal');
        if (old) { old.remove(); }
        var overlay = document.createElement('div');
        overlay.id = 'teacherAiModal';
        overlay.style.cssText = 'position:fixed;inset:0;z-index:99991;background:rgba(15,23,42,.55);display:flex;align-items:center;justify-content:center;padding:16px;';
        overlay.innerHTML =
            '<div style="background:#fff;border-radius:16px;max-width:460px;width:100%;padding:22px;box-shadow:0 24px 60px rgba(15,23,42,.4);max-height:90vh;overflow:auto">'
            + '<h3 style="margin:0 0 6px;font-size:16px;color:#1e293b">我的 AI 设置</h3>'
            + '<p style="margin:0 0 14px;font-size:12px;color:#64748b;line-height:1.7">AI 功能（智能抽取、讲义口述解析）使用<b>你自己的</b> API Key，费用走你自己的账户。DeepSeek Key 必填；语音输入才需要 SiliconFlow Key（可选）。Key 只保存在本服务器，不会展示给别人。</p>'
            + '<label style="display:block;font-size:12px;font-weight:600;color:#334155;margin-bottom:4px">DeepSeek API Key（必填）</label>'
            + '<input id="teacherDsKey" type="password" autocomplete="off" placeholder="sk-..." style="width:100%;box-sizing:border-box;border:1px solid #e2e8f0;border-radius:10px;padding:9px 12px;font-size:13px;margin-bottom:10px">'
            + '<label style="display:block;font-size:12px;font-weight:600;color:#334155;margin-bottom:4px">SiliconFlow API Key（可选，语音输入用）</label>'
            + '<input id="teacherSfKey" type="password" autocomplete="off" placeholder="sk-..." style="width:100%;box-sizing:border-box;border:1px solid #e2e8f0;border-radius:10px;padding:9px 12px;font-size:13px;margin-bottom:10px">'
            + '<label style="display:block;font-size:12px;font-weight:600;color:#334155;margin-bottom:4px">文本模型</label>'
            + '<input id="teacherModel" type="text" autocomplete="off" placeholder="deepseek-chat" style="width:100%;box-sizing:border-box;border:1px solid #e2e8f0;border-radius:10px;padding:9px 12px;font-size:13px;margin-bottom:14px">'
            + '<div id="teacherAiMsg" style="font-size:12px;margin-bottom:10px"></div>'
            + '<div style="display:flex;gap:8px;justify-content:flex-end">'
            + '<button id="teacherAiCancel" style="border:1px solid #e2e8f0;background:#fff;border-radius:10px;padding:8px 16px;font-size:13px;cursor:pointer">取消</button>'
            + '<button id="teacherAiSave" style="border:0;background:#7c3aed;color:#fff;border-radius:10px;padding:8px 16px;font-size:13px;font-weight:600;cursor:pointer">保存</button>'
            + '</div></div>';
        document.body.appendChild(overlay);
        overlay.addEventListener('click', function (ev) { if (ev.target === overlay) { overlay.remove(); } });
        document.getElementById('teacherAiCancel').addEventListener('click', function () { overlay.remove(); });
        document.getElementById('teacherAiSave').addEventListener('click', saveAiSettings);
        fetch('/api/teacher/ai-settings', { credentials: 'same-origin' })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                document.getElementById('teacherDsKey').value = data.deepseek_key || '';
                document.getElementById('teacherSfKey').value = data.siliconflow_key || '';
                document.getElementById('teacherModel').value = data.text_model || 'deepseek-chat';
            })
            .catch(function () { /* 表单留空也可填写 */ });
    }

    function saveAiSettings() {
        var msg = document.getElementById('teacherAiMsg');
        var payload = {
            deepseek_key: document.getElementById('teacherDsKey').value.trim(),
            siliconflow_key: document.getElementById('teacherSfKey').value.trim(),
            text_model: document.getElementById('teacherModel').value.trim() || 'deepseek-chat'
        };
        msg.style.color = '#64748b';
        msg.textContent = '保存中…';
        fetch('/api/teacher/ai-settings', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        })
            .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
            .then(function (res) {
                if (!res.ok) {
                    msg.style.color = '#b91c1c';
                    msg.textContent = res.data.detail || res.data.message || '保存失败';
                    return;
                }
                msg.style.color = '#15803d';
                msg.textContent = '已保存。';
                refreshMe();
                setTimeout(function () {
                    var modal = document.getElementById('teacherAiModal');
                    if (modal) { modal.remove(); }
                }, 700);
            })
            .catch(function () {
                msg.style.color = '#b91c1c';
                msg.textContent = '网络错误，请重试。';
            });
    }

    window.openTeacherAiSettings = openAiSettings;

    /* ---------- 4. 首页工作台收敛 ---------- */
    function adaptIndex() {
        if (PATH !== '/' && PATH !== '/index.html') { return; }
        try {
            window.toggleWorkspaceDropdown = function () { };
            if (typeof window.selectWorkspace === 'function') {
                var params = new URLSearchParams(window.location.search);
                var wanted = params.get('ws');
                if (wanted === 'students') {
                    window.selectWorkspace('students', '我的学生');
                } else if (wanted === 'game') {
                    window.selectWorkspace('game', '学情档案管理');
                } else {
                    window.selectWorkspace('paper', '找题 · 组卷');
                }
            }
            var paperBtn = document.getElementById('ws-btn-paper');
            if (paperBtn) {
                var span = paperBtn.querySelector('span');
                if (span) { span.innerHTML = '<i class="fa-solid fa-file-lines fa-fw mr-1 text-brand-600" aria-hidden="true"></i>找题 · 组卷'; }
            }
            var studentsBtn = document.getElementById('ws-btn-students');
            if (studentsBtn) {
                var sspan = studentsBtn.querySelector('span');
                if (sspan) { sspan.innerHTML = '<i class="fa-solid fa-users fa-fw mr-1 text-brand-600" aria-hidden="true"></i>我的学生'; }
            }
            var gameBtn = document.getElementById('ws-btn-game');
            if (gameBtn) {
                var gspan = gameBtn.querySelector('span');
                if (gspan) { gspan.innerHTML = '<i class="fa-solid fa-gamepad fa-fw mr-1 text-brand-600" aria-hidden="true"></i>学情档案管理'; }
            }
            var handoutBtn = document.getElementById('ws-btn-handout');
            if (handoutBtn) {
                var hspan = handoutBtn.querySelector('span');
                if (hspan) { hspan.innerHTML = '<i class="fa-solid fa-chalkboard-user fa-fw mr-1 text-brand-600" aria-hidden="true"></i>新建讲义'; }
            }
        } catch (e) { /* 界面收敛失败不阻塞使用 */ }
    }

    document.addEventListener('DOMContentLoaded', function () {
        buildAccountMenu();
        // api.js 的初始化先于本回调注册；这里再强制一次组卷工作台，确保默认视图正确。
        adaptIndex();
        setTimeout(adaptIndex, 300);
    });
})();