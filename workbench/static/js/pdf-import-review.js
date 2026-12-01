/**
 * PDF 识别审核页（只读）。
 *
 * 数据来自 `GET /api/pdf-import-review/reviews` 与 `GET /api/pdf-import-review/{task_id}`，
 * 全部是拆题任务完成时归档到 data_backup/pdf_reviews/ 的快照。本页不发任何写请求：
 * 标注只存在浏览器 localStorage，由老师手动导出 JSON。
 */
(function () {
  'use strict';

  const state = {
    reviews: [],
    payload: null,
    taskId: null,
    annotations: {},
    activePage: null,
  };

  const DIFFICULTY_LABELS = {
    level_1: '容易', level_2: '较易', level_3: '中等', level_4: '较难', level_5: '困难',
  };
  const TYPE_LABELS = {
    single_choice: '单选题', multi_choice: '多选题', fill_in_blank: '填空题',
    detailed_answer: '解答题', unknown: '题型待核',
  };

  function token() {
    return window.__localToken || '';
  }

  function apiFetch(url) {
    return fetch(url, { headers: { 'X-Local-Token': token() } }).then((response) => {
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    });
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key === 'html') node.innerHTML = value;
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
      else if (value !== null && value !== undefined) node.setAttribute(key, value);
    });
    (children || []).forEach((child) => {
      if (child) node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
  }

  function chip(text, tone) {
    return el('span', { class: `rv-chip${tone ? ' ' + tone : ''}`, text });
  }

  function renderMarkdown(text) {
    if (!text) return '';
    if (window.QuestionRender && typeof window.QuestionRender.parseMarkdownWithMath === 'function') {
      try {
        return window.QuestionRender.parseMarkdownWithMath(text);
      } catch (error) {
        console.warn('[PDF review] 渲染失败，退回纯文本', error);
      }
    }
    return String(text);
  }

  function renderMathIn(container) {
    if (!container || typeof window.renderWorkbenchMath !== 'function') return;
    try {
      window.renderWorkbenchMath(container, {
        delimiters: [
          { left: '$$', right: '$$', display: true },
          { left: '$', right: '$', display: false },
          { left: '\\(', right: '\\)', display: false },
          { left: '\\[', right: '\\]', display: true },
        ],
        throwOnError: false,
      });
    } catch (error) {
      console.warn('[PDF review] 公式渲染失败', error);
    }
  }

  function annotationKey(taskId, index) {
    return `${taskId}#${index}`;
  }

  function loadAnnotations(taskId) {
    try {
      const raw = localStorage.getItem(`pdf-review-annotations:${taskId}`);
      return raw ? JSON.parse(raw) : {};
    } catch (error) {
      return {};
    }
  }

  function saveAnnotation() {
    if (!state.taskId) return;
    try {
      localStorage.setItem(
        `pdf-review-annotations:${state.taskId}`,
        JSON.stringify(state.annotations[state.taskId] || {}),
      );
    } catch (error) {
      console.warn('[PDF review] 标注保存失败', error);
    }
  }

  function setFlag(index, flag) {
    const bucket = state.annotations[state.taskId] || (state.annotations[state.taskId] = {});
    const entry = bucket[index] || (bucket[index] = {});
    entry.flagged = flag;
    saveAnnotation();
    renderSummary();
  }

  function setNote(index, note) {
    const bucket = state.annotations[state.taskId] || (state.annotations[state.taskId] = {});
    const entry = bucket[index] || (bucket[index] = {});
    entry.note = note;
    saveAnnotation();
  }

  function scrollToPage(pageNumber) {
    const target = document.querySelector(`[data-page="${pageNumber}"]`);
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    document.querySelectorAll('.rv-page-img').forEach((img) => { img.style.outline = ''; });
    target.style.outline = '3px solid #6366f1';
  }

  function renderSummary() {
    const payload = state.payload;
    const summary = document.getElementById('rvSummary');
    const warnings = document.getElementById('rvWarnings');
    summary.innerHTML = '';
    warnings.innerHTML = '';
    if (!payload) return;

    const diagnostics = payload.diagnostics || {};
    const handout = diagnostics.handout || {};
    const check = handout.question_count_check || {};
    const annotations = (state.annotations[state.taskId] || {});
    const flagged = Object.values(annotations).filter((entry) => entry && entry.flagged).length;

    summary.appendChild(chip(`原始文件：${payload.source_filename || '—'}`));
    summary.appendChild(chip(`页数：${payload.page_count || 0}`));
    summary.appendChild(chip(`拆出题目：${(payload.questions || []).length}`));
    if (diagnostics.handout_profile) {
      summary.appendChild(chip('已识别为昂立讲义版式', 'ok'));
      if (check.basis === 'difficulty_markers') {
        const tone = check.difference === 0 ? 'ok' : 'bad';
        summary.appendChild(chip(`原文【难度】${check.difficulty_markers} / 拆出 ${check.parsed_questions}`, tone));
      } else if (check.basis === 'question_headings') {
        const tone = check.difference === 0 ? 'ok' : 'bad';
        summary.appendChild(chip(`题号标题 ${check.expected_questions} / 拆出 ${check.parsed_questions}`, tone));
      } else {
        summary.appendChild(chip(`拆出 ${check.parsed_questions} 题（此题源无统一题号，未做数量比对）`));
      }
      if (check.missing_serials && check.missing_serials.length) {
        summary.appendChild(chip(`题号缺号：${check.missing_serials.join('、')}`, 'bad'));
      }
      summary.appendChild(chip(`星级定难度：${handout.stars_applied || 0} 道`));
      if (handout.stars_missing) summary.appendChild(chip(`缺星级：${handout.stars_missing} 道`, 'warn'));
      if (handout.stars_over_limit) summary.appendChild(chip(`星级超三档：${handout.stars_over_limit} 道`, 'bad'));
    }
    summary.appendChild(chip(`公式锁 建 ${diagnostics.math_locks_created || 0}`));
    if (diagnostics.math_locks_restored) {
      summary.appendChild(chip(`公式锁 恢复 ${diagnostics.math_locks_restored}`, 'ok'));
    }
    if (diagnostics.math_locks_missing) {
      summary.appendChild(chip(`公式锁 未恢复 ${diagnostics.math_locks_missing}`, 'bad'));
    }
    if (diagnostics.math_locks_duplicated) {
      summary.appendChild(chip(`公式锁 重复 ${diagnostics.math_locks_duplicated}`, 'warn'));
    }
    if (diagnostics.parse_chunks) summary.appendChild(chip(`分段解析：${diagnostics.parse_chunks} 段`));
    const repair = diagnostics.import_repair || {};
    if (repair.counts && Object.values(repair.counts).some((value) => value)) {
      summary.appendChild(chip(`配图修复：${JSON.stringify(repair.counts)}`, 'warn'));
    }
    if (diagnostics.unassigned) summary.appendChild(chip(`未归属图片：${diagnostics.unassigned}`, 'warn'));
    if (diagnostics.dropped_image_only_choice_count) {
      summary.appendChild(chip(`舍弃图片选项题：${diagnostics.dropped_image_only_choice_count}`, 'warn'));
    }
    summary.appendChild(chip(`已标注有问题：${flagged} 道`, flagged ? 'bad' : ''));

    (diagnostics.warnings || []).forEach((message) => {
      warnings.appendChild(el('div', { text: `⚠ ${message}` }));
    });
  }

  function renderDropped() {
    const payload = state.payload;
    const section = document.getElementById('rvDropped');
    const list = document.getElementById('rvDroppedList');
    list.innerHTML = '';
    const dropped = (payload && payload.dropped_questions) || [];
    if (!dropped.length) {
      section.classList.add('hidden');
      return;
    }
    section.classList.remove('hidden');
    dropped.forEach((question, index) => {
      const card = el('div', { class: 'rv-card p-3' });
      card.appendChild(el('div', { class: 'text-sm font-semibold text-slate-700 mb-1', text: `#${index + 1}` }));
      const droppedContent = el('div', { class: 'rv-content text-sm text-slate-700', html: renderMarkdown(question.content || '') });
      card.appendChild(droppedContent);
      renderMathIn(droppedContent);
      const thumbs = el('div', { class: 'rv-thumbs mt-2' });
      (question.image_paths || []).forEach((url) => {
        thumbs.appendChild(el('img', { src: url, alt: '配图', onclick: () => window.open(url, '_blank') }));
      });
      if (thumbs.childNodes.length) card.appendChild(thumbs);
      list.appendChild(card);
    });
  }

  function renderQuestions() {
    const container = document.getElementById('rvQuestions');
    container.innerHTML = '';
    const questions = (state.payload && state.payload.questions) || [];
    const annotations = (state.annotations[state.taskId] || (state.annotations[state.taskId] = {}));

    questions.forEach((question, index) => {
      const annotation = annotations[index] || {};
      const card = el('article', {
        class: `rv-card rv-q p-4 space-y-2${annotation.flagged ? ' is-flag' : ''}`,
        'data-index': index,
      });

      const head = el('div', { class: 'rv-q-head' });
      head.appendChild(el('span', { class: 'rv-serial', text: question.handout_serial || `#${index + 1}` }));
      if (question.handout_stars) {
        head.appendChild(el('span', { class: 'text-amber-500', text: '★'.repeat(question.handout_stars) }));
      }
      if (question.difficulty) {
        head.appendChild(chip(`难度：${DIFFICULTY_LABELS[question.difficulty] || question.difficulty}`));
      }
      head.appendChild(chip(`题型：${TYPE_LABELS[question.question_type] || question.question_type || '未判定'}`));
      if (question.category_chapter) {
        head.appendChild(chip(`${question.category_compulsory || ''} · ${question.category_chapter}`.trim()));
      }
      if (question.source) head.appendChild(chip(`来源：${question.source}`));
      const mentionsFigure = /如图|图中|见图|上图|下图|所示的图/.test(String(question.content || ''));
      if (mentionsFigure && !(question.image_paths || []).length && !(question.image_review_assets || []).length) {
        head.appendChild(chip('题干提到图，但没有配图', 'bad'));
      }
      const span = question._pdf_page_span;
      if (Array.isArray(span) && span.length === 2) {
        const pages = span[0] === span[1] ? `第 ${span[0]} 页` : `第 ${span[0]}–${span[1]} 页`;
        head.appendChild(el('button', {
          class: 'text-xs px-2 py-1 rounded border border-indigo-200 text-indigo-700 bg-indigo-50',
          text: `看原页（${pages}）`,
          onclick: () => scrollToPage(span[0]),
        }));
      }
      head.appendChild(el('label', {
        class: 'ml-auto text-xs flex items-center gap-1 text-slate-600',
      }, [
        el('input', {
          type: 'checkbox',
          checked: annotation.flagged ? 'checked' : null,
          onchange: (event) => {
            card.classList.toggle('is-flag', event.target.checked);
            setFlag(index, event.target.checked);
          },
        }),
        '这道题有问题',
      ]));
      card.appendChild(head);

      const content = el('div', { class: 'rv-content text-[15px] leading-relaxed text-slate-800' });
      content.innerHTML = renderMarkdown(question.content || '');
      card.appendChild(content);
      renderMathIn(content);

      if (question.answer_markdown) {
        const answer = el('div', { class: 'rv-answer rv-content text-sm text-slate-700' });
        answer.innerHTML = renderMarkdown(question.answer_markdown);
        card.appendChild(answer);
        renderMathIn(answer);
      } else {
        card.appendChild(el('div', { class: 'text-xs text-slate-400', text: '（本题没有提取到答案/解析）' }));
      }

      const imagePaths = question.image_paths || [];
      if (imagePaths.length) {
        const thumbs = el('div', { class: 'rv-thumbs' });
        imagePaths.forEach((url) => {
          thumbs.appendChild(el('img', { src: url, alt: '配图', onclick: () => window.open(url, '_blank') }));
        });
        card.appendChild(el('div', { class: 'text-xs text-slate-500', text: `配图 ${imagePaths.length} 张` }));
        card.appendChild(thumbs);
      }
      const reviewAssets = question.image_review_assets || [];
      if (reviewAssets.length) {
        card.appendChild(el('div', { class: 'text-xs text-amber-700', text: `待人工确认的候选配图 ${reviewAssets.length} 张（未自动归属）` }));
        const thumbs = el('div', { class: 'rv-thumbs' });
        reviewAssets.forEach((url) => {
          thumbs.appendChild(el('img', { src: url, alt: '候选配图', style: 'opacity:.7', onclick: () => window.open(url, '_blank') }));
        });
        card.appendChild(thumbs);
      }
      if (question.import_repair_notes && question.import_repair_notes.length) {
        card.appendChild(el('div', {
          class: 'text-xs text-amber-700',
          text: `配图修复：${question.import_repair_notes.join('；')}`,
        }));
      }

      card.appendChild(el('textarea', {
        class: 'rv-note',
        rows: '2',
        placeholder: '这道题哪里不对？（不会写库，只存在本机）',
        oninput: (event) => setNote(index, event.target.value),
      })).value = annotation.note || '';

      container.appendChild(card);
    });

    if (!questions.length) {
      container.appendChild(el('div', { class: 'rv-card p-6 text-center text-slate-500', text: '这次识别没有拆出题目。' }));
    }
  }

  function renderUnassignedFigures() {
    const section = document.getElementById('rvFiguresSection');
    const list = document.getElementById('rvFiguresList');
    if (!section || !list) return;
    const figures = (state.payload && state.payload.diagnostics && state.payload.diagnostics.unassigned_figures) || [];
    list.innerHTML = '';
    if (!figures.length) {
      section.classList.add('hidden');
      return;
    }
    section.classList.remove('hidden');
    const byPage = {};
    figures.forEach((item) => {
      const page = item.page || 0;
      (byPage[page] || (byPage[page] = [])).push(item);
    });
    Object.keys(byPage).sort((a, b) => a - b).forEach((page) => {
      const row = el('div', { class: 'mb-3' });
      row.appendChild(el('div', { class: 'text-xs text-slate-500 mb-1', text: `第 ${page} 页（这一页有多道题，图未自动归属）` }));
      const thumbs = el('div', { class: 'rv-thumbs' });
      byPage[page].forEach((item) => {
        const figure = el('figure', { class: 'text-center' });
        figure.appendChild(el('img', { src: item.url, alt: item.label || '图形', onclick: () => window.open(item.url, '_blank') }));
        figure.appendChild(el('figcaption', { class: 'text-[11px] text-slate-400 max-w-[180px] truncate', text: item.label || '未命名图形' }));
        thumbs.appendChild(figure);
      });
      row.appendChild(thumbs);
      list.appendChild(row);
    });
  }

  function renderOcrText() {
    const section = document.getElementById('rvOcrSection');
    const pre = document.getElementById('rvOcrText');
    if (!section || !pre) return;
    const text = (state.payload && state.payload.ocr_text) || '';
    if (!text) {
      section.classList.add('hidden');
      return;
    }
    section.classList.remove('hidden');
    pre.textContent = text;
  }

  function renderPages() {
    const container = document.getElementById('rvPages');
    container.innerHTML = '';
    const payload = state.payload;
    if (!payload) return;
    (payload.pages || []).forEach((relative, index) => {
      const pageNumber = index + 1;
      const url = `/api/pdf-import-review/${encodeURIComponent(payload.task_id)}/pages/${relative.split('/').pop()}`;
      const figure = el('figure', { 'data-page': pageNumber });
      figure.appendChild(el('figcaption', { class: 'text-xs text-slate-400 mb-1', text: `第 ${pageNumber} 页` }));
      const img = el('img', {
        class: 'rv-page-img',
        src: url,
        alt: `第 ${pageNumber} 页`,
        loading: 'lazy',
        onclick: () => window.open(url, '_blank'),
      });
      figure.appendChild(img);
      container.appendChild(figure);
    });
  }

  function renderDocOptions() {
    const select = document.getElementById('rvDocSelect');
    select.innerHTML = '';
    state.reviews.forEach((item) => {
      const label = `${item.paper_title || item.source_filename || item.task_id} · ${item.question_count} 题`;
      select.appendChild(el('option', { value: item.task_id, text: label }));
    });
    if (state.taskId) select.value = state.taskId;
  }

  function loadTask(taskId) {
    state.taskId = taskId;
    const subtitle = document.getElementById('rvSubtitle');
    subtitle.textContent = '正在加载归档…';
    return apiFetch(`/api/pdf-import-review/${encodeURIComponent(taskId)}`)
      .then((payload) => {
        state.payload = payload;
        state.annotations[taskId] = loadAnnotations(taskId);
        state.activePage = null;
        const created = payload.created_at ? new Date(payload.created_at) : null;
        subtitle.textContent = [
          payload.paper_title || payload.source_filename || '',
          created ? `识别于 ${created.toLocaleString('zh-CN')}` : '',
          '只读快照，未写入题库',
        ].filter(Boolean).join(' · ');
        renderSummary();
        renderDropped();
        renderQuestions();
        renderPages();
        renderUnassignedFigures();
        renderOcrText();
        if (window.history && window.history.replaceState) {
          window.history.replaceState(null, '', `/pdf-import-review?task=${encodeURIComponent(taskId)}`);
        }
      })
      .catch((error) => {
        subtitle.textContent = `加载失败：${error.message}`;
        document.getElementById('rvQuestions').innerHTML = '';
        document.getElementById('rvPages').innerHTML = '';
      });
  }

  function exportAnnotations() {
    if (!state.payload) return;
    const bucket = state.annotations[state.taskId] || {};
    const questions = state.payload.questions || [];
    const rows = Object.entries(bucket)
      .filter(([, entry]) => entry && (entry.flagged || (entry.note || '').trim()))
      .map(([index, entry]) => {
        const question = questions[Number(index)] || {};
        return {
          index: Number(index) + 1,
          serial: question.handout_serial || '',
          stars: question.handout_stars || null,
          flagged: Boolean(entry.flagged),
          note: entry.note || '',
          content_preview: String(question.content || '').slice(0, 60),
        };
      });
    const payload = {
      task_id: state.taskId,
      source_filename: state.payload.source_filename,
      exported_at: new Date().toISOString(),
      annotations: rows,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = el('a', { href: url, download: `pdf-review-annotations-${state.taskId}.json` });
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  function clearAnnotations() {
    if (!state.taskId) return;
    if (!window.confirm('清空本份文档的全部标注（只影响本机浏览器，不影响题库）？')) return;
    state.annotations[state.taskId] = {};
    try {
      localStorage.removeItem(`pdf-review-annotations:${state.taskId}`);
    } catch (error) {
      /* ignore */
    }
    loadTask(state.taskId);
  }

  function boot() {
    document.getElementById('rvExportBtn').addEventListener('click', exportAnnotations);
    document.getElementById('rvClearBtn').addEventListener('click', clearAnnotations);
    document.getElementById('rvDocSelect').addEventListener('change', (event) => loadTask(event.target.value));

    const params = new URLSearchParams(window.location.search);
    const requested = params.get('task');

    apiFetch('/api/pdf-import-review/reviews')
      .then((data) => {
        state.reviews = data.items || [];
        renderDocOptions();
        const select = document.getElementById('rvDocSelect');
        const target = requested && state.reviews.some((item) => item.task_id === requested)
          ? requested
          : (state.reviews[0] && state.reviews[0].task_id);
        if (!target) {
          document.getElementById('rvSubtitle').textContent = '还没有归档的 PDF 识别结果。';
          return;
        }
        select.value = target;
        return loadTask(target);
      })
      .catch((error) => {
        document.getElementById('rvSubtitle').textContent = `加载归档列表失败：${error.message}`;
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();