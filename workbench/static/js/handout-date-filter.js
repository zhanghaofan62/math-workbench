/**
 * handout-date-filter.js - 讲义「按录入日期筛选」共用组件
 *
 * 新建讲义的「指定题目」与「知识点打磨」共用同一套交互：
 * 开关 + 起止日期 + 今天 / 近 7 天 / 本月 / 清除日期。
 * 日期按北京时间自然日；开启后：
 *   - 指定题目：搜题请求带 created_from / created_to，题卡显示录入时间；
 *   - 知识点打磨：生成时把日期范围随 card 提交，只从该范围内录入的题中选材。
 * 不持久化状态：刷新页面即关闭，避免老师上次的日期范围悄悄限制今天搜题。
 */
(function () {
  'use strict';

  var state = { enabled: false, from: '', to: '' };
  var host = null;
  var onChange = null;

  function toText(value) {
    return value == null ? '' : String(value);
  }

  function escapeHtml(value) {
    return toText(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function beijingToday() {
    return new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(0, 10);
  }

  function shiftDate(dateText, days) {
    var base = new Date(dateText + 'T00:00:00Z');
    if (isNaN(base.getTime())) return dateText;
    base.setUTCDate(base.getUTCDate() + Number(days || 0));
    return base.toISOString().slice(0, 10);
  }

  function formatCreatedAt(value) {
    if (!value) return '录入时间未知';
    var parsed = new Date(value);
    if (isNaN(parsed.getTime())) return '录入时间未知';
    try {
      var parts = new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23'
      }).formatToParts(parsed);
      var get = function (type) {
        for (var index = 0; index < parts.length; index += 1) {
          if (parts[index].type === type) return parts[index].value;
        }
        return '';
      };
      return get('year') + '-' + get('month') + '-' + get('day')
        + ' ' + get('hour') + ':' + get('minute');
    } catch (error) {
      return parsed.toLocaleString('zh-CN', { hour12: false });
    }
  }

  function rangeLabel() {
    if (!state.enabled) return '';
    if (state.from && state.to && state.from === state.to) return '录入日期 ' + state.from;
    if (state.from && state.to) return '录入日期 ' + state.from + ' ~ ' + state.to;
    if (state.from) return '录入日期 ' + state.from + ' 起';
    if (state.to) return '录入日期截至 ' + state.to;
    return '未设置日期范围';
  }

  function params() {
    if (!state.enabled) return {};
    var result = {};
    if (state.from) result.created_from = state.from;
    if (state.to) result.created_to = state.to;
    return result;
  }

  function badge(createdAt) {
    if (!state.enabled) return '';
    return '<span class="inline-flex items-center gap-1 rounded bg-amber-50 px-1.5 text-[10px] font-medium text-amber-700"' +
      ' title="录入时间（北京时间）"><i class="fa-regular fa-calendar-check" aria-hidden="true"></i>' +
      '录入 ' + escapeHtml(formatCreatedAt(createdAt)) + '</span>';
  }

  function syncFields() {
    if (!host) return;
    var enabled = host.querySelector('[data-hdf-enabled]');
    var fields = host.querySelector('[data-hdf-fields]');
    var hint = host.querySelector('[data-hdf-hint]');
    var from = host.querySelector('[data-hdf-from]');
    var to = host.querySelector('[data-hdf-to]');
    if (enabled) enabled.checked = state.enabled;
    if (fields) fields.classList.toggle('hidden', !state.enabled);
    if (hint) {
      hint.textContent = state.enabled
        ? '只保留该日期范围内录入的题'
        : '开启后可按录入日期筛选题目';
    }
    if (from) from.value = state.from;
    if (to) to.value = state.to;
  }

  function notify() {
    if (typeof onChange === 'function') onChange();
  }

  function applyRange(from, to) {
    state.enabled = true;
    state.from = from || '';
    state.to = to || '';
    syncFields();
    notify();
  }

  function clearRange() {
    state.enabled = false;
    state.from = '';
    state.to = '';
    syncFields();
    notify();
  }

  function render() {
    if (!host) return;
    host.innerHTML =
      '<div class="rounded-lg border border-slate-200 bg-white p-2">' +
        '<div class="flex flex-wrap items-center justify-between gap-1">' +
          '<label class="flex items-center gap-1.5 text-xs font-medium text-slate-600">' +
            '<input type="checkbox" data-hdf-enabled class="accent-purple-600">' +
            '<i class="fas fa-calendar-days text-violet-500" aria-hidden="true"></i>' +
            '<span>按录入日期筛选</span>' +
          '</label>' +
          '<span data-hdf-hint class="text-[10px] text-slate-400">开启后可按录入日期筛选题目</span>' +
        '</div>' +
        '<div data-hdf-fields class="mt-1.5 hidden space-y-1">' +
          '<div class="grid grid-cols-2 gap-1.5">' +
            '<label class="block text-[10px] text-slate-500">起始日期' +
              '<input type="date" data-hdf-from class="field mt-0.5" style="font-size:.78rem;padding:.28rem .4rem">' +
            '</label>' +
            '<label class="block text-[10px] text-slate-500">结束日期' +
              '<input type="date" data-hdf-to class="field mt-0.5" style="font-size:.78rem;padding:.28rem .4rem">' +
            '</label>' +
          '</div>' +
          '<div class="flex flex-wrap items-center gap-1">' +
            '<button type="button" data-hdf-preset="today" class="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-slate-600 hover:border-violet-300 hover:text-violet-700">今天</button>' +
            '<button type="button" data-hdf-preset="last7" class="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-slate-600 hover:border-violet-300 hover:text-violet-700">近 7 天</button>' +
            '<button type="button" data-hdf-preset="month" class="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-slate-600 hover:border-violet-300 hover:text-violet-700">本月</button>' +
            '<button type="button" data-hdf-preset="clear" class="rounded border border-rose-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-rose-600 hover:bg-rose-50">清除日期</button>' +
          '</div>' +
        '</div>' +
      '</div>';

    var enabled = host.querySelector('[data-hdf-enabled]');
    var fromInput = host.querySelector('[data-hdf-from]');
    var toInput = host.querySelector('[data-hdf-to]');
    if (enabled) {
      enabled.addEventListener('change', function () {
        state.enabled = enabled.checked;
        if (state.enabled && !state.from && !state.to) {
          var today = beijingToday();
          state.from = today;
          state.to = today;
        }
        syncFields();
        notify();
      });
    }
    function onDateChange(changed) {
      return function () {
        if (changed === 'from') state.from = toText(fromInput.value).trim();
        else state.to = toText(toInput.value).trim();
        // 起止互相收敛，避免“起始晚于结束”的空结果被当成筛选故障。
        if (state.from && state.to && state.from > state.to) {
          if (changed === 'from') state.to = state.from;
          else state.from = state.to;
        }
        syncFields();
        notify();
      };
    }
    if (fromInput) fromInput.addEventListener('change', onDateChange('from'));
    if (toInput) toInput.addEventListener('change', onDateChange('to'));
    host.querySelectorAll('[data-hdf-preset]').forEach(function (button) {
      button.addEventListener('click', function () {
        var preset = button.getAttribute('data-hdf-preset');
        var today = beijingToday();
        if (preset === 'clear') {
          clearRange();
        } else if (preset === 'last7') {
          applyRange(shiftDate(today, -6), today);
        } else if (preset === 'month') {
          applyRange(today.slice(0, 7) + '-01', today);
        } else {
          applyRange(today, today);
        }
      });
    });
    syncFields();
  }

  window.HandoutDateFilter = {
    mount: function (element, options) {
      host = element || null;
      onChange = (options && typeof options.onChange === 'function') ? options.onChange : null;
      render();
    },
    enabled: function () { return state.enabled; },
    params: params,
    badge: badge,
    rangeLabel: rangeLabel,
    reset: function (options) {
      state.enabled = false;
      state.from = '';
      state.to = '';
      syncFields();
      if (!(options && options.silent)) notify();
    }
  };
})();
