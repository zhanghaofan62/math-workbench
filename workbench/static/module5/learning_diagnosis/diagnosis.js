(function () {
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const state = { studentId: Number(params.get('studentId') || 0), studentName: params.get('studentName') || '学生', report: null, audience: 'parent', requestId: 0 };
  const SHARE_TOKEN = String(window.__diagnosisShareToken || '').trim();
  const READ_ONLY = Boolean(SHARE_TOKEN);
  const DIAGNOSIS_ID_PARAM = Number(params.get('diagnosisId') || 0);
  const OPEN_HISTORY = params.get('history') === '1';
  let historyOpened = false;
  if(READ_ONLY) document.documentElement.classList.add('diagnosis-share');
  const headers = () => ({ 'X-Local-Token': decodeURIComponent(document.cookie.match(/(?:^|;\s*)local_token=([^;]+)/)?.[1] || '') || localStorage.getItem('local_token') || '' });
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pct = v => v == null ? '—' : `${Number(v).toFixed(1).replace(/\.0$/, '')}%`;
  const leaf = v => String(v || '').split(/\s*(?:>|→|\/|／|｜)\s*/).filter(Boolean).at(-1) || '';
  async function api(url, options) { const r = await fetch(url, {cache:'no-store', ...(options || {}), headers:{...headers(), ...((options || {}).headers || {})}}); const d = (r.headers.get('content-type') || '').includes('json') ? await r.json() : null; if (!r.ok) throw new Error(d?.detail || '请求失败'); return d; }
  function status(text, error) { $('diagnosisStatus').textContent = text || ''; $('diagnosisStatus').className = `diagnosis-status ${error ? 'error' : ''}`; }
  function lineChart(items) {
    const values = (items || []).filter(x => x && Number.isFinite(Number(x.rate)));
    if (values.length < 2) return '<p class="diagnosis-muted">首答趋势会随每次闯关持续记录。</p>';
    const w=900,h=250,l=72,r=24,t=24,b=194, plotH=b-t, plotW=w-l-r;
    const pts=values.map((x,i)=>({x:l+plotW*i/(values.length-1),y:b-plotH*Math.max(0,Math.min(100,Number(x.rate)))/100,rate:Number(x.rate),date:String(x.date||'')}));
    return `<svg class="diagnosis-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="首次作答正确率变化折线图">${[0,50,100].map(v=>{const y=b-plotH*v/100;return `<line x1="${l}" y1="${y}" x2="${w-r}" y2="${y}" stroke="#ece6f3"/><text x="${l-12}" y="${y+4}" text-anchor="end">${v}%</text>`}).join('')}<polyline points="${pts.map(p=>`${p.x},${p.y}`).join(' ')}" fill="none" stroke="#7350a8" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>${pts.map(p=>`<circle cx="${p.x}" cy="${p.y}" r="5" fill="#7350a8"><title>${esc(p.date)} ${p.rate}%</title></circle><text x="${p.x}" y="${Math.max(t+14,p.y-11)}" text-anchor="middle" class="diagnosis-chart-value">${p.rate.toFixed(1).replace(/\.0$/,'')}%</text>`).join('')}<text x="${l}" y="${h-14}">${esc(pts[0].date)}</text><text x="${w-r}" y="${h-14}" text-anchor="end">${esc(pts.at(-1).date)}</text></svg>`;
  }
  function radar(items) {
    const axes=(items||[]).slice(0,6);
    if (!axes.length) return '<p class="diagnosis-muted">能力画像会随作答和课程记录逐步形成。</p>';
    const n=axes.length,cx=150,cy=140,R=92, angle=i=>-Math.PI/2+2*Math.PI*i/n;
    const level=x=>x.level==='优势'?0.9:x.level==='需关注'?0.42:0.64;
    const polygon=(scale)=>axes.map((_,i)=>`${cx+Math.cos(angle(i))*R*scale},${cy+Math.sin(angle(i))*R*scale}`).join(' ');
    const data=axes.map((x,i)=>x.level==='样本不足'?null:[cx+Math.cos(angle(i))*R*level(x),cy+Math.sin(angle(i))*R*level(x)]);
    const segments=data.map((point,i)=>point&&data[(i+1)%n]?`<line x1="${point[0]}" y1="${point[1]}" x2="${data[(i+1)%n][0]}" y2="${data[(i+1)%n][1]}" stroke="#7350a8" stroke-width="2"/>`:'').join('');
    return `<svg class="diagnosis-radar" viewBox="0 0 300 280" role="img" aria-label="六项学习能力雷达图">${[.33,.66,1].map(s=>`<polygon points="${polygon(s)}" fill="none" stroke="#e7deef"/>`).join('')}${axes.map((x,i)=>`<line x1="${cx}" y1="${cy}" x2="${cx+Math.cos(angle(i))*R}" y2="${cy+Math.sin(angle(i))*R}" stroke="#e7deef"/><text x="${cx+Math.cos(angle(i))*(R+24)}" y="${cy+Math.sin(angle(i))*(R+24)+4}" text-anchor="middle" class="${x.level==='样本不足'?'diagnosis-radar-muted':''}">${esc(x.label)}</text>`).join('')}${segments}${data.filter(Boolean).map(point=>`<circle cx="${point[0]}" cy="${point[1]}" r="3" fill="#7350a8"/>`).join('')}</svg>`;
  }
  function items(list, empty='暂无记录') { return list?.length ? list.map(x=>`<li>${esc(leaf(typeof x==='string'?x:x.name))}</li>`).join('') : `<li class="diagnosis-muted">${empty}</li>`; }
  function gameReview(o) {
    const badges=o.rewards == null ? '<span class="diagnosis-muted">重新生成报告后可更新奖励收集记录。</span>' : o.rewards.length ? o.rewards.map(x=>`<span class="diagnosis-badge">🏅 ${esc(String(x).split('·').at(-1).trim())}</span>`).join('') : '<span class="diagnosis-muted">奖励正在收集中，下一次闯关就可能解锁新徽章。</span>';
    return `<div class="diagnosis-game-grid"><div><b>${o.completed_runs == null ? '—' : Number(o.completed_runs)}</b><span>次闯关</span></div><div><b>${o.failed_runs == null ? '—' : Number(o.failed_runs)}</b><span>次死亡重来</span></div><div><b>${Number(o.mastered_wrong_question_count||0)}</b><span>道错题已攻克</span></div></div><p class="diagnosis-cheer">${o.failed_runs>0?'挑战中会遇到失败，每次重来都在积累经验，你已经一次次重新出发。 ':''}${o.best_performance ? `你的最佳表现：${esc(o.best_performance)}。` : '每一次认真作答都在积累经验。'}继续向前，新的奖励就在下一关等你！</p><div class="diagnosis-badges">${badges}</div>`;
  }
  function pointRows(points, max=5) { return points.slice(0,max).map(p=>`<div class="diagnosis-point"><strong>${esc(leaf(p.name))}</strong><span>${(p.error_dates||[]).map(x=>`${esc(x.date)} 错 ${Number(x.count)} 次`).join(' · ') || (p.date_count_text ? esc(p.date_count_text) : `累计错 ${Number(p.historical_error_count||0)} 次`)}</span></div>`).join('') || '<p class="diagnosis-muted">当前记录中暂无需要优先加强的知识点。</p>'; }
  function masteredTable(rows) {
    if (!rows?.length) return '<p class="diagnosis-muted">新的掌握点会在后续复测中持续加入。</p>';
    return `<div class="diagnosis-table-wrap"><table class="diagnosis-table"><thead><tr><th>知识点</th><th>首次错题</th><th>掌握日期</th><th>错过次数</th></tr></thead><tbody>${rows.map(x=>`<tr><td>${esc(leaf(x.name))}</td><td>${esc(x.first_wrong_date||'—')}</td><td>${esc(x.mastered_at||'—')}</td><td>${x.wrong_count==null?'—':`${Number(x.wrong_count)} 次`}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function render() {
     const r=state.report;if(!r)return; const o=r.overview||{},weak=r.priority_weak_points||((r.knowledge_points||[]).filter(x=>['当前薄弱','历史薄弱（待复测）','正在掌握'].includes(x.status)).slice(0,5).map(point=>{const dates={};(r.evidence_cases||[]).forEach(item=>{if((item.knowledge_points||[]).some(name=>leaf(name)===leaf(point.name))&&item.last_wrong_date)dates[item.last_wrong_date]=(dates[item.last_wrong_date]||0)+1;});return {...point,error_dates:Object.entries(dates).map(([date,count])=>({date,count}))};})), evidence=r.ability_evidence_rows||[], supported=new Set(evidence.map(x=>x.key)), low=(r.display_abilities||r.abilities||[]).filter(x=>x.level==='需关注'&&supported.has(x.key));
    const parentText=r.parent_message_display||r.parent_message||'';
    const message=state.audience==='parent'?parentText:(r.student_message||'');
    const pointMethods=new Map((r.point_advice||[]).map(x=>[String(x.name||''),String(x.method||'')]));
    const abilityMethods=new Map((r.ability_advice||[]).map(x=>[String(x.key||''),String(x.method||'')]));
    const adviceMap={'概念理解':'学完概念后用自己的话复述定义，并举一个符合条件的例子。','审题转译':'圈出题目中的已知条件和所求目标，再把文字关系整理成式子或图形。','运算执行':'把每一步写清楚，重点检查符号、括号和移项。','方法选择':'先判断对应知识点，再说明为什么选择这个解法。','逻辑表达':'按条件、依据、结论的顺序写出关键推理。','检查纠错':'完成后代回条件或用逆运算检查关键步骤。'};
    const fallbackMethods=['先画出题意中的关键关系，再写出对应式子，完成一道同类基础题。','对照条件选择表达式形式，列出待定系数方程并验算所得结果。','在图中标明已知长度与所求面积，分割图形后列式求解。','把题目条件整理成表格或图示，先完成设元与列式两步。','从错过的题目中挑一道独立重做，并用另一道题确认方法会用。'];
    const pointAdvice=weak.map((x,i)=>[leaf(x.name),pointMethods.get(String(x.name||''))||fallbackMethods[i%fallbackMethods.length]]);
    const abilityAdvice=low.map(x=>[x.label,abilityMethods.get(String(x.key||''))||x.improvement_method||adviceMap[x.label]||'结合例题练习并复述关键步骤。']);
    const advice=(pointAdvice.length||abilityAdvice.length)?`<div class="diagnosis-table-wrap"><table class="diagnosis-table"><thead><tr><th>关注点</th><th>具体做法</th></tr></thead><tbody>${pointAdvice.map(([name,method])=>`<tr><td>${esc(name)}</td><td>${esc(method)}</td></tr>`).join('')}${abilityAdvice.length?`<tr class="diagnosis-table-section"><td colspan="2">以下是学习能力的建议</td></tr>`:''}${abilityAdvice.map(([name,method])=>`<tr><td>${esc(name)}</td><td>${esc(method)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="diagnosis-muted">目前各项表现稳定，继续保持日常练习节奏。</p>';
     const lessons=(r.lesson_plan||[]).map(x=>{const points=(x.knowledge_points||[]).map(leaf).filter(Boolean);let topic=String(x.topic||'').replace(/^第?[一二三四五六七八九十0-9]+节[：:、\s]*/, '');if(/复盘|复测|巩固|变式|训练|阶段诊断|方法选择|表达|检查|跨知识点|综合应用|迁移|下一阶段目标|模块$/.test(topic)&&points.length)topic=points[0];return {...x,topic:topic||points[0]||'重点知识点',knowledge_points:points};});
    const paper=r.paper_diagnosis;
    const isHomeworkPaper=Boolean(paper&&paper.mode==='homework');
    const paperModeLabel=isHomeworkPaper?'本次作业批改':'本次线下诊断卷';
    const paperPointRows=(paper&&paper.knowledge_points||[]).slice(0,8).map(x=>`<tr><td>${esc(leaf(x.name))}</td><td>${Number(x.total||0)}</td><td>${Number(x.correct||0)}</td><td>${Number(x.wrong||0)+Number(x.half||0)}</td></tr>`).join('');
    const paperMastered=(paper&&paper.mastered_points||[]).map(x=>leaf(x&&x.name)).filter(Boolean);
    const paperErrorRows=(paper&&paper.error_items||[]).slice(0,10).map(x=>{
      const points=(x.knowledge_points||[]).map(leaf).filter(Boolean).join('、')||'—';
      const choice=x.student_choice?`${esc(x.student_choice)}${x.correct_choice&&x.correct_choice!==x.student_choice?`（正确 ${esc(x.correct_choice)}）`:''}`:'—';
      const note=String(x.note||'').trim();
      return `<tr><td>${Number(x.number||0)}</td><td>${esc(points)}</td><td>${esc(x.verdict_label||x.verdict||'')}</td><td>${choice}</td><td>${note?esc(note.slice(0,80)):'<span class="diagnosis-muted">未写备注</span>'}</td></tr>`;
    }).join('');
    const paperCauseText=(paper&&paper.error_causes||[]).map(x=>{
      const nums=(x.numbers||[]).slice(0,10).map(Number).join('、');
      return `${esc(x.label||'')} ${Number(x.count||0)} 题${nums?`（第 ${nums} 题）`:''}`;
    }).join('；');
    // 线下诊断卷：保持原来的诊断卡片不变（老师 2026-11-22 明确只改普通作业）。
    const offlinePaperCard=paper&&!isHomeworkPaper?`<section class="diagnosis-card diagnosis-paper-card"><h3>${paperModeLabel}</h3><p class="diagnosis-eyebrow">${esc(paper.title||paperModeLabel)}</p><div class="diagnosis-stat-grid"><div><b>${pct(paper.accuracy)}</b><span>答对率</span></div><div><b>${Number(paper.correct||0)}</b><span>答对</span></div><div><b>${Number(paper.half||0)}</b><span>半对</span></div><div><b>${Number(paper.wrong||0)}</b><span>需要订正</span></div></div><p class="diagnosis-muted">已批改 ${Number(paper.graded||0)}/${Number(paper.total||0)} 题${Number(paper.ungraded||0)?`，还有 ${Number(paper.ungraded)} 题未批改`:''}${Number(paper.calc_half||0)+Number(paper.calc_wrong||0)?`，其中计算错误 ${Number(paper.calc_half||0)+Number(paper.calc_wrong||0)} 题`:''}${Number(paper.wrong||0)+Number(paper.half||0)?'；半对 / 错 / 不会的题已进入作业错题本':''}。</p>${paperPointRows?`<div class="diagnosis-table-wrap"><table class="diagnosis-table"><thead><tr><th>知识点</th><th>题数</th><th>答对</th><th>需订正</th></tr></thead><tbody>${paperPointRows}</tbody></table></div>`:''}${paperMastered.length?`<p class="diagnosis-muted">本次全对、可以视为已经掌握：${paperMastered.map(name=>esc(name)).join('、')}</p>`:''}${paperErrorRows?`<div class="diagnosis-table-wrap"><table class="diagnosis-table"><thead><tr><th>题号</th><th>知识点</th><th>判定</th><th>学生选答</th><th>老师备注</th></tr></thead><tbody>${paperErrorRows}</tbody></table></div>`:''}${paperCauseText?`<p class="diagnosis-muted">老师备注反映的错因：${paperCauseText}</p>`:(paperErrorRows?'<p class="diagnosis-muted">老师还没有写错因备注；批改时补一句（例如「符号看错」「只写到第二步」），报告会自动归类。</p>':'')}${(paper.chapters||[]).length?`<p class="diagnosis-muted">章节覆盖：${paper.chapters.map(x=>`${esc(leaf(x.name))} ${Number(x.correct||0)}/${Number(x.total||0)}`).join(' · ')}</p>`:''}${!(paper.question_rows&&paper.question_rows.length)?'<p class="diagnosis-muted">这份报告生成于格式升级前；重新点「生成学情诊断报告」后，末尾会显示原题 / 学生照片 / 批改明细。</p>':''}</section>`:'';

    // 普通作业：顶部只放结论（正确率 / 丢分点 / 计算 / 不会 / 薄弱 / 已掌握），
    // 逐题明细（原题 + 学生照片 + 判定）放到报告最后。
    // 兼容本次格式升级前生成的老快照：没有 main_loss_points / question_rows 时用知识点表现算
    const homeworkScored=Number(paper&&paper.scored||0);
    const fallbackPoints=(paper&&paper.knowledge_points||[]).map(x=>({...x,lost:Number(x.half||0)+Number(x.wrong||0)})).filter(x=>x.lost>0).sort((a,b)=>b.lost-a.lost||Number(b.total||0)-Number(a.total||0));
    const homeworkLoss=((paper&&paper.main_loss_points&&paper.main_loss_points.length?paper.main_loss_points:fallbackPoints)||[]).slice(0,3).filter(x=>x&&x.name);
    const homeworkWeak=((paper&&paper.weak_points&&paper.weak_points.length?paper.weak_points:fallbackPoints.filter(x=>Number(x.wrong||0)>0))||[]).filter(x=>x&&x.name);
    const homeworkCalc=paper&&paper.calc_problem||{};
    const homeworkStuck=paper&&paper.stuck_problem||{};
    const calcCount=Number(homeworkCalc.count!=null?homeworkCalc.count:((paper&&paper.calc_half||0)+(paper&&paper.calc_wrong||0)));
    const calcPercent=homeworkCalc.percent!=null?homeworkCalc.percent:(homeworkScored?Math.round(calcCount/homeworkScored*1000)/10:0);
    const stuckCount=Number(homeworkStuck.count!=null?homeworkStuck.count:(paper&&paper.stuck||0));
    const stuckPercent=homeworkStuck.percent!=null?homeworkStuck.percent:(homeworkScored?Math.round(stuckCount/homeworkScored*1000)/10:0);
    const lostCount=Number(paper&&paper.lost_problem&&paper.lost_problem.count!=null?paper.lost_problem.count:((paper&&paper.half||0)+(paper&&paper.wrong||0)));
    const homeworkAnalysis=String(paper&&paper.teacher_analysis||'').trim();
    const homeworkCard=isHomeworkPaper?`<section class="diagnosis-card diagnosis-paper-card diagnosis-homework-card"><h3>本次作业批改</h3><p class="diagnosis-eyebrow">${esc(paper.title||'本次作业')}</p><div class="diagnosis-stat-grid"><div><b>${pct(paper.accuracy)}</b><span>本次正确率</span></div><div><b>${lostCount}</b><span>主要丢分题</span></div><div><b>${calcCount}<small>（${pct(calcPercent)}）</small></b><span>计算问题</span></div><div><b>${stuckCount}<small>（${pct(stuckPercent)}）</small></b><span>不会</span></div></div>${homeworkAnalysis?`<div class="diagnosis-homework-analysis"><div class="diagnosis-homework-analysis-label">我的分析</div><p>${esc(homeworkAnalysis)}</p></div>`:''}<div class="diagnosis-homework-grid"><div><h4>主要丢分点</h4>${homeworkLoss.length?`<ul class="diagnosis-list">${homeworkLoss.map(x=>`<li><strong>${esc(leaf(x.name))}</strong><span>需订正 ${Number(x.lost||0)} 题 / 共 ${Number(x.total||0)} 题</span></li>`).join('')}</ul>`:'<p class="diagnosis-muted">本次没有明显丢分点。</p>'}</div><div><h4>当前薄弱点</h4>${homeworkWeak.length?`<ul class="diagnosis-list">${homeworkWeak.map(x=>`<li><strong>${esc(leaf(x.name))}</strong><span>错 ${Number(x.wrong||0)} 题 · 半对 ${Number(x.half||0)} 题</span></li>`).join('')}</ul>`:'<p class="diagnosis-muted">本次没有需要订正的知识点。</p>'}</div></div><h4>当前已掌握</h4>${paperMastered.length?`<p class="diagnosis-muted">${paperMastered.map(name=>esc(name)).join('、')}</p>`:'<p class="diagnosis-muted">本次还没有全对的知识点。</p>'}<p class="diagnosis-muted">已批改 ${Number(paper.graded||0)}/${Number(paper.total||0)} 题${Number(paper.ungraded||0)?`，还有 ${Number(paper.ungraded)} 题未批改`:''}${Number(paper.half||0)+Number(paper.wrong||0)?'；半对 / 错 / 不会的题已进入作业错题本':''}。</p>${(paper.chapters||[]).length?`<p class="diagnosis-muted">章节覆盖：${paper.chapters.map(x=>`${esc(leaf(x.name))} ${Number(x.correct||0)}/${Number(x.total||0)}`).join(' · ')}</p>`:''}</section>`:'';

    // 逐题明细：一张照片可能覆盖 2–3 道题，用 rowspan 合并作答照片列。
    const answerRows=(paper&&paper.question_rows||[]).filter(x=>x&&Number(x.number));
    const verdictTone=(v)=>['half','calc_half'].includes(v)?'half':(['wrong','calc_wrong'].includes(v)?'wrong':(v==='stuck'?'stuck':(v==='correct'?'correct':'pending')));
    const answerGradeHtml=(row)=>{
      const parts=[`<div class="answer-verdict ${verdictTone(row.verdict)}">${esc(row.verdict_label||'未批改')}</div>`];
      if(row.student_choice) parts.push(`<div class="diagnosis-muted">学生选答：${esc(row.student_choice)}${row.correct_choice&&row.correct_choice!==row.student_choice?`（正确 ${esc(row.correct_choice)}）`:''}</div>`);
      if(row.note) parts.push(`<div class="diagnosis-muted">备注：${esc(String(row.note).slice(0,120))}</div>`);
      const points=(row.knowledge_points||[]).map(leaf).filter(Boolean).join('、');
      if(points) parts.push(`<div class="diagnosis-muted">知识点：${esc(points)}</div>`);
      return parts.join('');
    };
    let answerRowsHtml='';
    for(let i=0;i<answerRows.length;){
      const group=String(answerRows[i].image_group||'');
      let span=1;
      if(group){ while(i+span<answerRows.length&&String(answerRows[i+span].image_group||'')===group) span++; }
      for(let k=0;k<span;k++){
        const row=answerRows[i+k];
        const stemCell=`<td class="answer-stem-cell"><div class="answer-stem" data-answer-number="${Number(row.number)}"></div></td>`;
        let imageCell='';
        if(k===0){
          const image=row.image_url?`<a href="${esc(row.image_url)}" target="_blank" rel="noopener"><img class="answer-img" src="${esc(row.image_url)}" alt="第 ${Number(row.number)} 题作答照片" loading="lazy"></a>`:'<span class="diagnosis-muted">未匹配到作答照片</span>';
          imageCell=`<td class="answer-img-cell"${span>1?` rowspan="${span}"`:''}>${image}</td>`;
        }
        answerRowsHtml+=`<tr>${stemCell}${imageCell}<td class="answer-grade-cell">${answerGradeHtml(row)}</td></tr>`;
      }
      i+=span;
    }
    const answerReviewCard=isHomeworkPaper&&answerRows.length?`<section class="diagnosis-card diagnosis-answer-review"><h3>学生试卷与批改明细</h3><p class="diagnosis-muted">按题号排列：左边是原题，中间是学生作答照片（同一张照片覆盖多道题时合并显示），右边是本次批改。</p><div class="answer-review-wrap"><table class="diagnosis-table answer-review"><colgroup><col style="width:42%"><col style="width:24%"><col style="width:34%"></colgroup><thead><tr><th>原题</th><th>学生作答</th><th>批改情况</th></tr></thead><tbody>${answerRowsHtml}</tbody></table></div></section>`:'';
    // 报告末尾：老师备注（语音输入法直接说，文字自动保存进快照）
    const noteText=String((paper&&paper.teacher_note)||r.teacher_note||'');
    const noteUpdated=String((paper&&paper.teacher_note_updated_at)||r.teacher_note_updated_at||'');
    const noteCard=isHomeworkPaper?(READ_ONLY?(noteText?`<section class="diagnosis-card diagnosis-note-card diagnosis-note-readonly"><div class="diagnosis-note-head"><span class="diagnosis-note-icon" aria-hidden="true">✎</span><div><h3>老师备注</h3><p class="diagnosis-muted">老师给本次作业的补充说明。</p></div></div><p class="diagnosis-note-text">${esc(noteText)}</p></section>`:''):`<section class="diagnosis-card diagnosis-note-card" id="diagnosisNoteCard"><div class="diagnosis-note-head"><span class="diagnosis-note-icon" aria-hidden="true">✎</span><div><h3>老师备注</h3><p class="diagnosis-muted">把手机语音输入法打开直接说即可；停手约 1 秒自动保存，也可以点「保存备注」。</p></div></div><textarea id="diagnosisNoteInput" class="diagnosis-note-input" rows="5" maxlength="5000" placeholder="例如：本次主要问题是去括号时符号容易漏，建议每天做 3 道去括号小题；下次先复测分式加减。">${esc(noteText)}</textarea><div class="diagnosis-note-actions"><span id="diagnosisNoteStatus" class="diagnosis-muted">${noteText?(noteUpdated?`已保存 · ${esc(noteUpdated.slice(11,16))}`:'已填写'):'尚未填写备注'}</span><button id="diagnosisNoteSave" class="diagnosis-button primary" type="button">保存备注</button></div></section>`):'';
    const paperCard=offlinePaperCard;
    const showStage=!paper||Number(o.question_count||0)>0;
    const genericSections=isHomeworkPaper?'':`
${showStage?`<section class="diagnosis-card diagnosis-stage-card"><h3>阶段闯关情况</h3>${gameReview(o)}<div class="diagnosis-stat-grid"><div><b>${pct(o.first_attempt_rate)}</b><span>阶段首答正确率</span></div><div><b>${pct(o.latest_first_attempt_rate)}</b><span>最近一次首答</span></div><div><b>${Number(o.active_wrong_question_count||0)}</b><span>正在练习的错题</span></div><div><b>${Number(o.mastered_wrong_question_count||0)}</b><span>已经掌握的错题</span></div></div><h4>首答正确率变化</h4>${lineChart(r.first_attempt_trend||[])}</section>`:''}
      <section class="diagnosis-card"><h3>已经掌握的知识点</h3>${masteredTable(r.mastered_point_rows||[])}</section>
      <section class="diagnosis-card"><h3>建议优先巩固</h3>${pointRows(weak)}</section>
       <section class="diagnosis-card"><h3>六项学习能力</h3><div class="diagnosis-ability-layout">${radar(r.display_abilities||r.abilities||[])}${evidence.length?`<div><div class="diagnosis-evidence-title">需关注能力的记录依据</div><div class="diagnosis-evidence-list">${evidence.map(x=>`<div><strong>${esc(x.label)}</strong><span>${esc(x.text)}</span></div>`).join('')}</div></div>`:''}</div></section>
       <section class="diagnosis-card"><h3>针对性建议</h3>${advice}</section>
       <section class="diagnosis-card"><h3>${state.audience==='parent'?'家长寄语':'给学生的话'}</h3><p class="diagnosis-message">${esc(message)}</p></section>
      <section class="diagnosis-card"><h3>接下来十节课的知识点规划</h3><div class="diagnosis-lessons">${lessons.map(x=>`<article><span>第 ${Number(x.lesson)} 节</span><strong>${esc(x.topic)}</strong><p>${esc((x.knowledge_points||[]).join('、'))}</p></article>`).join('')||'<p class="diagnosis-muted">完成诊断后生成课程规划。</p>'}</div><p class="diagnosis-muted">课间会安排错题回看、同类练习和阶段复测，并根据完成情况调整后续进度。</p></section>
      `;
    $('diagnosisReport').innerHTML=`<div class="diagnosis-report-head"><div><h2>${esc(r.student?.name||state.studentName)} · ${isHomeworkPaper?'作业批改报告':'学情诊断报告'}</h2><p class="diagnosis-eyebrow">${esc(r.student?.grade||'')} | 诊断日期：${esc((r.generated_at||'').slice(0,10))}</p></div>${isHomeworkPaper?'':`<div class="diagnosis-switch"><button data-audience="parent" class="${state.audience==='parent'?'active':''}">家长视角</button><button data-audience="student" class="${state.audience==='student'?'active':''}">学生视角</button></div>`}</div>
       ${homeworkCard}
       ${paperCard}
       ${genericSections}
       ${answerReviewCard}
       ${noteCard}</div>`;
    $('diagnosisReport').classList.remove('hidden'); $('exportDiagnosisDocx').disabled=false; $('exportDiagnosisPdf').disabled=false;
    const actions=document.querySelector('.diagnosis-actions'); if(actions) actions.style.display=READ_ONLY?'none':'';
    const shareBtn=$('shareDiagnosis'); if(shareBtn) shareBtn.style.display=(!READ_ONLY && isHomeworkPaper && Number(state.report&&state.report.diagnosis_id||0))?'':'none';
    const heading=$('studentHeading'); if(heading&&r.student&&r.student.name) heading.textContent=`${r.student.name} · 学习记录`;
    const audienceSelect=$('diagnosisAudience'); if(audienceSelect) audienceSelect.style.display=isHomeworkPaper?'none':'';

    // 备注：输入即自动保存（语音输入法就是把文字打进 textarea），失焦/按钮也保存
    const noteInput=$('diagnosisNoteInput');
    if(noteInput){
      const noteStatus=$('diagnosisNoteStatus');
      const noteSave=$('diagnosisNoteSave');
      const diagnosisId=Number((state.report&&state.report.diagnosis_id)||0);
      let noteTimer=null;
      let noteSaving=false;
      const saveNote=async()=>{
        if(!diagnosisId){ if(noteStatus) noteStatus.textContent='这份报告没有快照编号，无法保存'; return; }
        if(noteSaving) return;
        noteSaving=true;
        if(noteStatus) noteStatus.textContent='保存中…';
        try{
          const data=await api(`/api/students/${state.studentId}/diagnosis/${diagnosisId}/note`,{
            method:'PATCH',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({text:noteInput.value})
          });
          state.report.teacher_note=data.teacher_note||'';
          state.report.teacher_note_updated_at=data.updated_at||'';
          if(noteStatus) noteStatus.textContent=data.teacher_note?('已保存 · '+String(data.updated_at||'').slice(11,16)):'备注已清空';
        }catch(error){
          if(noteStatus) noteStatus.textContent='保存失败：'+error.message;
        }finally{
          noteSaving=false;
        }
      };
      noteInput.addEventListener('input',()=>{
        if(noteStatus) noteStatus.textContent='正在输入…';
        window.clearTimeout(noteTimer);
        noteTimer=window.setTimeout(saveNote,1200);
      });
      noteInput.addEventListener('blur',()=>{window.clearTimeout(noteTimer);saveNote();});
      if(noteSave) noteSave.addEventListener('click',()=>{window.clearTimeout(noteTimer);saveNote();});
      if(!diagnosisId){noteInput.disabled=true;if(noteSave) noteSave.disabled=true;}
    }

    // 原题用题库同一套渲染管线（choices / 表格 / 公式），逐题填入左侧单元格
    $('diagnosisReport').querySelectorAll('.answer-stem[data-answer-number]').forEach((node)=>{
      const number=Number(node.dataset.answerNumber);
      const row=answerRows.find((item)=>Number(item.number)===number);
      if(!row) return;
      if(window.QuestionRender&&window.QuestionRender.parseMarkdownWithMath){
        node.innerHTML=window.QuestionRender.parseMarkdownWithMath(row.stem||'');
      }else{
        node.textContent=row.stem||'';
      }
      if(window.renderWorkbenchMath){
        try{ window.renderWorkbenchMath(node,{delimiters:[{left:'$$',right:'$$',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false},{left:'\\[',right:'\\]',display:true}],throwOnError:false}); }catch(error){}
      }
    });
    $('diagnosisReport').querySelectorAll('[data-audience]').forEach(b=>b.onclick=()=>{state.audience=b.dataset.audience;render();});
    $('diagnosisReport').querySelectorAll('li,.diagnosis-math').forEach(el=>window.renderWorkbenchMath?.(el,{delimiters:[{left:'$$',right:'$$',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false},{left:'\\[',right:'\\]',display:true}],throwOnError:false}));
  }
  async function loadLatest() {
    if(READ_ONLY){ const id=++state.requestId; try{ state.report=await api(`/api/public/diagnosis-share/${encodeURIComponent(SHARE_TOKEN)}`); if(id!==state.requestId)return; render(); status(''); }catch(e){ status(e.message,true); } return; }
    if(!state.studentId){status('未收到学生编号，请返回模块五重新打开。',true);return;} const id=++state.requestId; try{state.report=await api(DIAGNOSIS_ID_PARAM?`/api/students/${state.studentId}/diagnosis/history/${DIAGNOSIS_ID_PARAM}`:`/api/students/${state.studentId}/diagnosis/latest`);if(id!==state.requestId)return;render();status(DIAGNOSIS_ID_PARAM?'已打开指定报告':`最近报告：${(state.report.snapshot_created_at||state.report.generated_at||'').slice(0,10)}`);if(OPEN_HISTORY&&!historyOpened){historyOpened=true;const historyButton=$('toggleDiagnosisHistory');if(historyButton)historyButton.click();}}catch(e){status(e.message.includes('还没有')?'该学生还没有诊断报告，点击“生成学情诊断”开始。':e.message,!e.message.includes('还没有'));}
  }
  $('generateDiagnosis').onclick=async()=>{const b=$('generateDiagnosis');b.disabled=true;b.textContent='正在整理学习档案…';status('正在汇总作答变化、错题掌握和课堂观察。');try{state.report=await api(`/api/students/${state.studentId}/diagnosis`,{method:'POST'});state.audience='parent';render();status('报告已生成并保存。');}catch(e){status(e.message,true);}finally{b.disabled=false;b.textContent='重新生成诊断';}};
  $('toggleDiagnosisHistory').onclick=async()=>{const host=$('diagnosisHistory');host.classList.remove('hidden');try{const data=await api(`/api/students/${state.studentId}/diagnosis/history`);host.innerHTML=(data.items||[]).map(x=>`<button class="learning-diagnosis-history-row" data-id="${Number(x.diagnosis_id)}"><span>${esc((x.generated_at||'').slice(0,10))} · 首答 ${pct(x.first_attempt_rate)} · ${esc((x.current_weak_points||[]).slice(0,2).join('、'))}</span><b>查看</b></button>`).join('')||'<p class="diagnosis-muted">还没有历史诊断报告。</p>';host.querySelectorAll('[data-id]').forEach(b=>b.onclick=async()=>{state.report=await api(`/api/students/${state.studentId}/diagnosis/history/${b.dataset.id}`);state.audience='parent';render();});}catch(e){host.textContent=e.message;}};
  async function exportReport(format){if(!state.report)return;const audience=$('diagnosisAudience').value;const q=new URLSearchParams({format,audience,diagnosis_id:state.report.diagnosis_id||''});const b=$(`exportDiagnosis${format==='docx'?'Docx':'Pdf'}`);b.disabled=true;try{const res=await fetch(`/api/students/${state.studentId}/diagnosis/export?${q}`,{cache:'no-store',headers:headers()});if(!res.ok){const d=await res.json().catch(()=>({}));throw new Error(d.detail||'导出失败');}const blob=await res.blob(), url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${state.studentName}_学情诊断.${format}`;a.click();URL.revokeObjectURL(url);status(`${audience==='parent'?'家长版':'学生版'} ${format.toUpperCase()} 已导出。`);}catch(e){status(e.message,true);}finally{b.disabled=false;}}
  $('exportDiagnosisDocx').onclick=()=>exportReport('docx'); $('exportDiagnosisPdf').onclick=()=>exportReport('pdf');
  async function copyToClipboard(text){
    try{
      if(navigator.clipboard && window.isSecureContext){ await navigator.clipboard.writeText(text); return true; }
    }catch(error){}
    try{
      const helper=document.createElement('textarea');
      helper.value=text;
      helper.setAttribute('readonly','');
      helper.style.position='fixed';
      helper.style.opacity='0';
      document.body.appendChild(helper);
      helper.focus();
      helper.select();
      const ok=document.execCommand('copy');
      helper.remove();
      return ok;
    }catch(error){ return false; }
  }

  const shareButton=$('shareDiagnosis');
  if(shareButton){
    shareButton.addEventListener('click',async()=>{
      const report=state.report||{};
      const diagnosisId=Number(report.diagnosis_id||0);
      if(!diagnosisId){ status('这份报告还没有快照编号，不能生成家长链接',true); return; }
      const original=shareButton.textContent;
      shareButton.disabled=true;
      shareButton.textContent='正在生成…';
      try{
        const data=await api(`/api/students/${state.studentId}/diagnosis/${diagnosisId}/share`);
        const url=String(data&&data.url||'');
        if(!url) throw new Error('没有拿到家长链接');
        const copied=await copyToClipboard(url);
        if(copied){ status('家长只读链接已复制：'+url); }
        else{ window.prompt('复制下面的家长链接：',url); status('已生成家长只读链接'); }
        shareButton.textContent=copied?'已复制':'已生成';
      }catch(error){
        status(error.message||'生成家长链接失败',true);
        shareButton.textContent=original;
      }finally{
        window.setTimeout(()=>{shareButton.disabled=false;shareButton.textContent=original;},1800);
      }
    });
  }

  $('studentHeading').textContent=state.studentId?`${state.studentName} · 学习成长记录`:'请从模块五选择一位学生';
  $('backToModule5').href='/game-admin';
  loadLatest();
})();
