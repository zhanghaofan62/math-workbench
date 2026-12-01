/* 家长版只读报告：所有接口文本均作为文本节点处理。 */
(function () {
  'use strict';
  var root = document.getElementById('report'), status = document.getElementById('status');
  function displayText(value) {
    return String(value).replace(/\bAI\b\s*(?:辅助)?(?:识别|批改|评分|判定|分析|生成)/gi, '试卷分析')
      .replace(/人工智能(?:辅助)?(?:识别|批改|评分|判定|分析|生成)?/g, '试卷分析')
      .replace(/模型未返回可解析的\s*JSON/gi, '识别结果未能解析，请核对原卷')
      .replace(/大语言模型|多模态模型/g, '试卷分析')
      .replace(/\bAI\b/gi, '').replace(/智能批改/g, '试卷批改');
  }
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = displayText(text); return n; }
  function add(parent, tag, cls, text) { var n = el(tag, cls, text); parent.appendChild(n); return n; }
  function obj(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
  function arr(v) { return Array.isArray(v) ? v : []; }
  function has(v) { return v !== null && v !== undefined && String(v).trim() !== ''; }
  function num(v) { if (!has(v)) return null; var n = Number(v); return Number.isFinite(n) ? n : null; }
  function field(parent, label, value) { if (has(value)) { var p = add(parent, 'p', 'detail'); add(p, 'strong', '', label + '：'); p.appendChild(document.createTextNode(displayText(value))); } }
  function section(index, kicker, title, desc) { var s = add(root, 'section', 'section'); var head = add(s, 'div', 'section-head'); add(head, 'span', 'section-index', index); var h = add(head, 'div'); add(h, 'span', 'kicker', kicker); add(h, 'h2', '', title); if (desc) add(h, 'p', '', desc); return s; }
  function empty(parent, text) { add(parent, 'p', 'empty', text || '暂无可展示的数据。'); }
  function list(parent, values) { var items = arr(values).filter(has); if (!items.length) return empty(parent); var ul = add(parent, 'ul', 'list'); items.forEach(function (v) { add(ul, 'li', '', v); }); }
  function svg(tag, attrs) { var node = document.createElementNS('http://www.w3.org/2000/svg', tag); Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); }); return node; }
  function radar(parent, items) {
    var valid = items.filter(function (v) { return v.sample && num(v.rate) !== null && num(v.rate) >= 0 && num(v.rate) <= 100; });
    if (valid.length < 4) { empty(parent, '有效样本不足 4 个维度，暂不绘制雷达图。'); return; }
    var chart = svg('svg', {viewBox:'0 0 360 360', role:'img', 'aria-label':'本次试卷有样本的能力维度雷达图，仅供参考'}), count = valid.length;
    function pt(i, r) { var angle = -Math.PI / 2 + 2 * Math.PI * i / count; return [180 + r * Math.cos(angle), 180 + r * Math.sin(angle)]; }
    [0.25, 0.5, 0.75, 1].forEach(function (scale) { chart.appendChild(svg('polygon', {points:valid.map(function (_, i) { return pt(i, 115 * scale).join(','); }).join(' '), fill:'none', stroke:'#e5def4'})); });
    valid.forEach(function (v, i) { var p = pt(i, 115), l = pt(i, 142); chart.appendChild(svg('line', {x1:180,y1:180,x2:p[0],y2:p[1],stroke:'#e5def4'})); var label = svg('text', {x:l[0],y:l[1], 'text-anchor':'middle', 'dominant-baseline':'middle', fill:'#716685', 'font-size':'11'}); label.textContent = displayText(v.label || '未标注'); chart.appendChild(label); });
    chart.appendChild(svg('polygon', {points:valid.map(function (v, i) { return pt(i, 115 * num(v.rate) / 100).join(','); }).join(' '), fill:'rgba(126,87,219,.22)', stroke:'#8259d8', 'stroke-width':2})); parent.appendChild(chart);
  }
  function render(data) {
    var v = obj(data.view), meta = obj(v.meta), score = obj(v.score), summary = obj(v.summary), lim = obj(data.limitations);
    var hero = add(root, 'header', 'hero'), top = add(hero, 'div', 'brandline'); add(top, 'div', 'brand', '✦  试卷学情 · 家长报告'); add(top, 'span', 'meta', meta.generated_at || '');
    add(hero, 'span', 'hero-label', 'EXAM DIAGNOSIS  /  学习观察'); var main = add(hero, 'div', 'hero-main'), identity = add(main, 'div'); add(identity, 'h1', '', (meta.student_name || '学生') + '的试卷学情报告'); add(identity, 'p', 'subline', [meta.grade, meta.subject, meta.title, meta.archive_date].filter(has).join(' · '));
    var sc = add(main, 'div', 'score-box'); add(sc, 'span', 'score-caption', score.source === 'teacher' ? '教师登记分数 · 参考' : '识别评分 · 参考'); var value = num(score.value), max = num(score.max); add(sc, 'strong', '', value !== null && max !== null && max > 0 ? value + ' / ' + max : '暂无'); add(sc, 'small', '', '不作为真实成绩认定');
    if (has(v.headline)) add(hero, 'p', 'hero-summary', v.headline);
    var stats = add(hero, 'div', 'stats'); [['识别记录',summary.question_count],['判定正确',summary.correct_count],['判定失分',summary.wrong_count],['判定部分得分',summary.partial_count]].forEach(function (row) { var c = add(stats, 'div'); add(c, 'span', '', row[0]); add(c, 'strong', '', num(row[1]) === null ? '—' : row[1] + ' 题'); });
    var notice = add(root, 'aside', 'notice'); add(notice, 'strong', '', '重要：批改结果尚需逐题复核，请核对后再分享'); add(notice, 'p', '', '本报告依据上传试卷的识别与批改结果整理，题目、答案和判断可能有误，请结合原卷逐项核对。识别记录可能包含识别失败的条目；系统题号可能与原卷题号不一致。试卷不完整时，折算分数不能视作真实成绩；各项分析也不能代表全面能力。'); if (has(lim.notes)) add(notice, 'p', '', lim.notes); arr(lim.warnings).filter(has).forEach(function (w) { add(notice, 'p', '', w); });
    var s = section('01','LEARNING PROFILE','学习画像','从本次试卷出发，先了解已有证据与观察范围。'); var profile = add(s, 'div', 'profile'); field(profile, '核心关注', v.core_bottleneck); if (has(v.learning_profile)) add(profile, 'p', 'detail', v.learning_profile); if (!has(v.core_bottleneck) && !has(v.learning_profile)) empty(profile);
    s = section('02','ABILITY OVERVIEW','能力维度观察','按试卷题目归类统计，仅反映本次有样本的维度，并非标准化能力测评。'); var grid = add(s, 'div', 'ability-grid'), chart = add(grid, 'div', 'radar'); var abilities = arr(v.abilities).filter(function (x) { return x && typeof x === 'object'; }); radar(chart, abilities); var rows = add(grid, 'div', 'ability-list'); if (!abilities.length) empty(rows, '暂无能力维度数据。'); abilities.forEach(function (item, i) { var r = add(rows, 'div', 'ability-row'), h = add(r, 'div', 'row-head'); add(h, 'span', '', String(i + 1).padStart(2,'0') + '  ' + (item.label || '未标注')); var rate = num(item.rate), valid = item.sample && rate !== null && rate >= 0 && rate <= 100; add(h, 'strong', '', valid ? rate + '%' : '样本不足'); if (valid) { var track = add(r, 'div', 'track'); var bar = add(track, 'i'); bar.style.width = rate + '%'; } });
    s = section('03','KNOWLEDGE & EVIDENCE','知识点与关注方向','结合试卷逐题记录理解，未展示不等于已经掌握。'); grid = add(s, 'div', 'two-cols'); var left = add(grid, 'div', 'panel'); add(left, 'h3', '', '知识点统计'); var knowledge = arr(v.knowledge_points); if (!knowledge.length) empty(left); knowledge.forEach(function (item) { item = obj(item); var c = add(left, 'div', 'knowledge-row'); add(c, 'strong', '', item.name || '未标注'); var bits = []; if (num(item.wrong) !== null && num(item.total) !== null) bits.push('失分 ' + item.wrong + ' / ' + item.total + ' 题'); if (num(item.rate) !== null) bits.push('得分率 ' + item.rate + '%'); if (bits.length) add(c, 'span', '', bits.join(' · ')); if (has(item.comment)) add(c, 'p', '', item.comment); }); var right = add(grid, 'div', 'panel'); add(right, 'h3', '', '优先关注'); var weak = arr(v.weaknesses); if (!weak.length) empty(right, '暂无可展示的薄弱点记录，不代表不存在薄弱点。'); weak.forEach(function (item, i) { item = obj(item); var c = add(right, 'div', 'weak-card'); add(c, 'span', 'number', String(i + 1).padStart(2,'0')); var body = add(c, 'div'); add(body, 'strong', '', item.point || '关注点'); field(body, '证据', item.evidence); field(body, '建议', item.suggestion); });
    s = section('04','FINDINGS','已经具备的优势','这些观察来自本次报告，仍需结合日常学习综合判断。'); var good = add(s, 'div', 'good-panel'); list(good, v.strengths);
    s = section('05','QUESTION REVIEW','典型错题证据','识别内容与答案可能有误，请对照原卷核实。'); var questions = arr(v.typical_questions); if (!questions.length) empty(s, '暂无可展示的典型错题。'); questions.forEach(function (item, i) { item = obj(item); var card = add(s, 'article', 'question'); var h = add(card, 'div', 'card-head'); add(h, 'h3', '', (has(item.question_number) ? '第 ' + item.question_number + ' 题' : '题目 ' + (i + 1)) + (has(item.knowledge_point) ? ' · ' + item.knowledge_point : '')); if (has(item.error_type)) add(h, 'span', 'chip', item.error_type); field(card, '题目', item.question); field(card, '学生答案', item.student_answer); field(card, '标准答案', item.standard_answer); field(card, '解析', item.analysis); field(card, '反馈', item.feedback); });
    s = section('06','NEXT LESSONS','接下来 5 节课规划','以下为报告提供的建议规划，具体安排以老师沟通为准。'); var lessons = arr(v.lesson_plan); if (!lessons.length) empty(s, '暂无课次规划。'); var timeline = add(s, 'div', 'timeline'); lessons.slice(0,5).forEach(function (item, i) { item = obj(item); var row = add(timeline, 'article', 'lesson'); add(row, 'div', 'lesson-index', has(item.lesson) ? String(item.lesson) : String(i + 1)); var card = add(row, 'div', 'lesson-card'); add(card, 'span', 'kicker', 'LESSON ' + (has(item.lesson) ? item.lesson : i + 1)); add(card, 'h3', '', item.topic || '课次主题待补充'); field(card, '知识点', arr(item.knowledge_points).filter(has).join(' / ')); field(card, '课堂目标', item.goal); field(card, '课堂任务', arr(item.class_tasks).filter(has).join('；')); field(card, '课后任务', item.homework); field(card, '验收标准', item.acceptance); });
    s = section('07','HOME & SCHOOL','家校配合','一起关注学习过程，建议以老师的实际指导为准。'); grid = add(s, 'div', 'two-cols'); var a = add(grid, 'div', 'panel'); add(a, 'h3', '', '家庭配合建议'); list(a, v.parent_advice); var b = add(grid, 'div', 'panel'); add(b, 'h3', '', '阶段目标'); list(b, v.stage_goals);
    if (has(v.parent_message) || arr(v.risk_notes).length) { s = section('08','A NOTE FOR YOU','给家长的话',''); if (has(v.parent_message)) add(s, 'blockquote', '', v.parent_message); if (arr(v.risk_notes).length) { add(s, 'h3', 'risk-title', '需要进一步观察'); list(s, v.risk_notes); } }
    var footer = add(root, 'footer', 'footer'); add(footer, 'strong', '', '让每一次观察，成为下一步的起点'); add(footer, 'p', '', '本报告仅供学习交流，请保护链接及个人信息。');
  }
  var match = location.pathname.match(/^\/exam-report\/([^/]+)\/?$/);
  if (!match) { status.textContent = '报告链接无效，请联系老师重新获取。'; return; }
  var token; try { token = decodeURIComponent(match[1]); } catch (_) { status.textContent = '报告链接无效，请联系老师重新获取。'; return; }
  fetch('/api/public/exam-report/' + encodeURIComponent(token), {credentials:'same-origin', cache:'no-store', referrerPolicy:'no-referrer'}).then(function (res) { if (res.status === 404 || res.status === 410) throw new Error('invalid'); if (!res.ok) throw new Error('network'); return res.json(); }).then(function (data) { if (!data || !data.view || typeof data.view !== 'object' || Array.isArray(data.view)) throw new Error('invalid-data'); render(data); status.hidden = true; root.hidden = false; }).catch(function (err) { status.textContent = err.message === 'invalid' ? '报告不存在或链接已失效，请联系老师重新获取。' : '暂时无法加载报告，请稍后重试或联系老师。'; });
}());
