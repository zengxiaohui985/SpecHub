// The left rail and dashboard use the same stage definitions and state.
const detailDrafts = new Map();
const detailIcons={
  logo:"M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5",
  overview:"M3 12h4l3-8 4 16 3-8h4",
  confirm:"M9 4H5v17h14V4h-4 M9 2h6v5H9z M8 14l3 3 5-6",
  artifacts:"M3 5h7l2 3h9v12H3z M3 10h18",
  findings:"M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M8 12l3 3 5-6",
  metrics:"M4 3v17h17 M9 15v-5 M14 15V5 M19 15v-3",
  owner:"M8 8a4 4 0 1 0 8 0 4 4 0 1 0-8 0 M4 21a8 7 0 0 1 16 0",
  repo:"M5 20V6a3 3 0 0 1 3-3h11v18H7a2 2 0 0 1 0-4h12 M9 7h6",
  clock:"M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0 M12 7v5l3 2",
  down:"M6 9l6 6 6-6",close:"M6 6l12 12M18 6L6 18",right:"M9 5l7 7-7 7",
  development:"M8 6l-6 6 6 6 M16 6l6 6-6 6M14 3l-4 18",
  test:"M9 3h6m-5 0v7l-6 9q0 2 2 2h12q2 0 2-2l-6-9V3 M7 14h10",
  doc:"M6 3h9l4 4v14H6z M14 3v6h5 M10 13h5m-5 4h3",
  note:"M21 14a4 4 0 0 1-4 4H9l-6 4V7q0-4 4-4h10q4 0 4 4z M8 9h8m-8 4h5"
};
function detailIcon(name,size=16){
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${detailIcons[name]}"/></svg>`;
}
function taskHeading(s,t,sm){
  const queue=getMyActionableList(), at=queue.findIndex(x=>x.t.track_id===t.track_id);
  const jump=(item,label)=>item?`<button class="btn" data-act="open-detail" data-tid="${esc(item.t.track_id)}" data-tab="confirm">${label}</button>`:"";
  const siblings=(s.tracks||[]).filter(row=>row.track_id!==t.track_id);
  return `<div class="task-heading">
    <div class="task-line"><h2>${esc(s.title)}</h2><span class="badge b-pri">${esc(sideLabel(t))}</span>
      ${state.detailTab==="confirm"&&t.pending_gate?"":`<span class="badge ${sm.cls}">${esc(sm.label)}</span>`}
      ${t.rework_count?`<span class="badge">返工 ${Number(t.rework_count)} 次</span>`:""}
      <div class="task-queue">
        ${queue.length>1&&at>=0?`我的待办 ${at+1} / ${queue.length} ${jump(queue[at-1],"上一项")}${jump(queue[at+1],"下一项")}`:at<0&&queue.length?jump(queue[0],"查看我的待办"):""}
        <button class="btn" data-act="detail-tab" data-tab="artifacts">${detailIcon("doc")}需求资料</button>
      </div>
    </div>
    <div class="task-meta">
      <span>${detailIcon("owner")}${esc(t.owner_display_name||t.owner_username||"未分配")}</span>
      <span>${esc(srcText(s))}</span>
      <button type="button" class="task-link" data-disclose="task-repos" aria-controls="task-repos" aria-expanded="false">${detailIcon("repo")}${t.change_repos?.length?t.change_repos.length+" 个工程":"工程信息"}${detailIcon("down")}</button>
      <span>${detailIcon("clock")}更新于 ${esc(fmtShortTs(t.updated_at||s.updated_at))}</span>
      ${siblings.map(row=>`<button class="task-link" data-act="open-detail" data-tid="${esc(row.track_id)}" data-tab="${row.pending_gate?"confirm":"overview"}">切换到${esc(sideLabel(row))}</button>`).join("")}
    </div>
    <div class="task-repos" id="task-repos" hidden>
      ${[["技术栈",t.stack_profile],["目标分支",t.target_branch],["变更工程",t.change_repos?.join("、")||"待确认"],["参考工程",t.reference_repos?.join("、")]]
        .filter(([,v])=>v).map(([label,value])=>`<span>${label}</span><code>${esc(value)}</code>`).join("")}
      ${t.mr_links?.length?`<span>代码合并</span><div>${t.mr_links.map(mr=>renderMrLink(mr,"btn btn-sm")).join("")}</div>`:""}
    </div></div>`;
}
const detailPages={overview:"进展总览",confirm:"确认记录",findings:"质量与规范",artifacts:"文档与产物",metrics:"耗时与用量"};
function flowRail(t,tr,focus,docs){
  const active=workflowSteps(t).findIndex(st=>st.active);
  const progress=active<0?statusMeta(t).label:`第 ${active+1} / ${WORKFLOW.length} 步`;
  const pages=detailPages;
  const history=t.pending_gate||t.status==="blocked"||state.detailTab==="history";
  const selected=WORKFLOW.find(st=>st.key===focus)?.label||pages[state.detailTab]||"确认记录";
  return `<div class="flow-rail">
    <button type="button" class="mobile-flow" aria-controls="task-flow" aria-expanded="false">${detailIcon("overview")}交付流程 · ${esc(selected)}${detailIcon("down")}</button>
    <div id="task-flow"><div class="flow-caption"><b>交付流程</b><span>${esc(progress)}</span></div>
    <ol class="journey" aria-label="交付阶段与人工确认">${renderJourney(t,focus,tr)}</ol>
    <div class="flow-links" role="navigation" aria-label="需求详情">
    ${Object.entries(pages).map(([key,label])=>`<button class="tab-btn" data-act="detail-tab" data-tab="${key==="confirm"&&history?"history":key}" ${!focus&&(state.detailTab===key||key==="confirm"&&state.detailTab==="history")?'aria-current="page"':""}>
      ${detailIcon(key,17)}${label}${key==="artifacts"&&docs?`<small>${docs}</small>`:""}</button>`).join("")}
    </div></div></div>`;
}
function gateHistory(tr){
  const groups=WORKFLOW.filter(st=>st.gate).map(st=>stageHistory(st,tr,null,true)).join("");
  return `<section class="stage-page"><h2>确认记录</h2>
    ${groups||`<div class="empty">${tr?"暂无确认记录":"正在加载确认记录…"}</div>`}</section>`;
}
function requirementReading(t,tr,docs){
  const original=docs.find(d=>d.rel_path==="01-requirement/req.md"&&!d.track_id);
  const report=docs.find(d=>d.rel_path==="tracks/"+t.track_key+"/01-analysis/requirement.html");
  const expected=t.pending_gate?.payload?.requirement_review?.source_sha;
  const stale=expected&&original?.sha256&&original.sha256!==expected;
  const notes=docs.filter(d=>d.rel_path==="tracks/"+t.track_key+"/01-scope-decisions.md"||
    d.rel_path==="01-requirement/clarifications.md");
  const scope=WORKFLOW.find(step=>step.key==="confirm_design_scope");
  const history=stageHistory(scope,tr,t.pending_gate?.gate_id,true);
  const link=(doc,title,missing)=>doc?.artifact_id
    ? `<button type="button" class="btn btn-sm" data-act="pick-art-open" data-aid="${esc(doc.artifact_id)}">${title} ${detailIcon("right",14)}</button>`
    : `<button type="button" class="btn btn-sm" disabled>${title} · ${missing}</button>`;
  return `<section class="req-reading" aria-label="需求资料">
    ${link(original,"原始需求","未同步")}
    ${link(stale?null:report,"需求分析报告",stale?"已过期":"暂无")}
    <details data-round="req-notes-${esc(t.pending_gate?.gate_id||t.track_id)}">
      <summary class="btn btn-sm">补充与确认记录</summary>
      <div class="req-notes">
        ${notes.map(d=>link(d,d.rel_path.endsWith("clarifications.md")?"需求补充澄清":"本端范围补充")).join("")}
        ${history||(!notes.length?`<p class="task-muted">${tr?"暂无已提交的补充或确认记录":"正在读取确认记录…"}</p>`:"")}
      </div>
    </details>
    ${stale?'<p class="task-muted">原文已更新，请退回重提并核对新报告。</p>':""}
  </section>`;
}
function requirementSummary(review){
  const names={question:"业务待定",conflict:"材料冲突",missing:"材料缺失",investigate:"设计核实"};
  const issues=Array.isArray(review.issues)?review.issues:[];
  const preserve=Array.isArray(review.preserve)?review.preserve:[];
  return `<section class="req-review">
    <h3>需求分析</h3><p>${esc(review.goal)}</p>
    <div class="req-count">${Number(review.rules)} 条规则 · ${Number(review.scenarios)} 个验收场景 · ${issues.length} 项待核实</div>
    ${preserve.length?`<h4>必须保留</h4><ul>${preserve.map(text=>`<li>${esc(text)}</li>`).join("")}</ul>`:""}
    ${issues.length?`<h4>待核实事项</h4>${issues.map(q=>`<div class="req-issue"><strong>${esc(names[q.kind]||"待核实")}</strong><div>${esc(q.question)}<small>${esc(q.impact)}</small></div></div>`).join("")}
    <div class="req-count">可以在确认时补充业务口径。确认原文不会自动采纳推导或建议。</div>`:""}
  </section>`;
}
function stageDocs(key,docs){
  return docs.filter(a=>{
    const p=String(a.rel_path||"").toLowerCase();
    const scope=p.endsWith("01-scope-decisions.md");
    if(key==="requirement")return p.includes("01-requirement/")||p.includes("/01-analysis/");
    if(key==="confirm_design_scope")return scope||p.includes("01-requirement/")||p.includes("/01-analysis/");
    if(key==="design"||key==="confirm_design")return p.includes("02-design/")||scope;
    if(key==="development")return p.includes("03-development/")||p.includes("self-check")||/\.(diff|patch)$/.test(p);
    if(key==="code-review")return p.includes("03-review/");
    if(key==="test-analysis")return p.includes("03-test/");
    if(key==="confirm_code")return p.includes("03-review/")||p.includes("03-test/")||p.includes("03-development/");
    return p.includes("04-delivery/");
  }).sort((a,b)=>String(b.created_at||"").localeCompare(String(a.created_at||"")));
}
function docList(docs,s){
  return docs.length?`<div class="stage-docs">${docs.map(a=>`<button data-act="pick-art-open" data-aid="${esc(a.artifact_id)}" title="${esc(a.rel_path)}">
    ${detailIcon("doc",18)}<span>${esc(artifactMeta(a,s).name)}</span><small>v${Number(a.version||1)} · ${esc(fmtShortTs(a.created_at))}</small>${detailIcon("right",15)}</button>`).join("")}</div>`:"";
}
function stageOutputs(result){
  const r=result||{};
  const checks=r.checks||[], files=r.files||[], findings=r.findings||[];
  const status={compliant:"符合",not_applicable:"不适用",verified:"已核验",non_compliant:"不符合"};
  const counts=r.counts||{};
  const details=(title,items,count=items.length)=>items.length?`<details class="result-more"><summary>${title} · ${count} 项</summary>
    ${items.map(item=>`<div>${item}</div>`).join("")}${items.length<count?`<p>仅展示前 ${items.length} 项</p>`:""}</details>`:"";
  return `${r.summary?`<p class="run-summary">${esc(r.summary)}</p>`:""}
    ${r.conclusion?`<b>${esc(({MATCH:"静态符合",MISMATCH:"存在静态偏差",NEEDS_CONFIRMATION:"需确认",UNVERIFIED:"未验证"})[r.conclusion]||r.conclusion)}</b>`:""}
    ${Object.keys(counts).length?`<p>本轮静态分析　符合 ${counts.MATCH||0} · 偏差 ${counts.MISMATCH||0} · 待确认 ${counts.NEEDS_CONFIRMATION||0} · 未验证 ${counts.UNVERIFIED||0} · 不适用 ${counts.NOT_APPLICABLE||0}</p>`:""}
    ${details("规范自检",checks.map(c=>`<b>${esc(c.rule)} · ${esc(status[c.status]||c.status)}</b> ${esc(c.note)}`),r.check_count)}
    ${details("变更文件",files.map(f=>`<code>${esc(f)}</code>`),r.file_count)}
    ${details("评审意见",findings.map(item=>`<b>${esc(item.id)} ${esc(item.severity)}</b> ${esc(item.title)}
      ${item.location?`<div class="mono">${esc(item.location)}</div>`:""}
      ${item.suggestion?`<div>建议　${esc(item.suggestion)}</div>`:""}
      ${item.acceptance?`<div>验收　${esc(item.acceptance)}</div>`:""}`),r.finding_count)}`;
}
function stageHistory(st,tr,omitGate,grouped=false){
  const rows=(st.gate?tr?.gates:tr?.runs)||[];
  const list=rows.filter(r=>st.gate?r.gate_type===st.key&&(!omitGate||r.gate_id!==omitGate):r.role===st.key).reverse();
  if(!list.length)return "";
  return `<section class="stage-history"><h3>${st.gate?st.label+"记录":"执行记录"} · ${list.length}</h3>
    ${list.map((r,i)=>{
      const decision=DECISION_LABELS[r.decision]||({pending:"待确认",expired:"已失效",deferred:"暂缓提交"})[r.status]||r.status;
      const active=!st.gate&&r.status==="in_flight";
      const unconfirmed=active&&r.engine==="opencode1"&&!r.engine_session_id&&r.spec_acknowledged===false;
      const badge=st.gate?`<span class="badge ${r.decision==="approve"?"b-ok":r.decision==="reject"?"b-err":"b-warn"}">${esc(decision)}</span>`:unconfirmed?'<span class="badge b-warn">已派发 · 待核实接手</span>':runStatusBadge(r.status);
      const scopeNote=st.key==="confirm_design_scope"&&r.decision==="approve"?r.scope_notes:"";
      const time=fmtShortTs(r.decided_at||r.created_at||r.started_at);
      const meta=st.gate?[({web:"网页端",terminal:"终端"})[r.channel],r.wait_ms?"等待 "+fmtDur(r.wait_ms):null]:
        active?[r.spec_acknowledged?"已签收规范":"", "等待执行回执"]:[r.model_name,fmtDur(r.duration_ms),fmtTok(r.total_tokens||0)+" tok"];
      return `<details class="round-row" data-round="${esc(r.gate_id||r.run_id||r.execution_id||st.key+(list.length-i))}" ${i===0||st.gate&&!grouped?"open":""}>
        <summary><b>第 ${list.length-i} 轮</b> ${badge} <span>${esc(time)}　${esc(meta.filter(Boolean).join(" · "))}</span></summary>
        <div class="round-body">${st.gate?`${scopeNote?`<div class="gate-comment">范围补充　${esc(scopeNote)}</div>`:""}${r.comment&&r.comment!==scopeNote?`<div class="gate-comment">处理意见　${esc(r.comment)}</div>`:""}<p>${esc(r.summary||"未提供摘要")}</p>`:stageOutputs(r.result)||""}
        ${!st.gate&&r.execution_id?`<small class="mono">${esc(r.execution_id)}</small>`:""}</div></details>`;
    }).join("")}</section>`;
}
function stagePage(st,s,t,tr,docs){
  const scopePage=st.key==="confirm_design_scope"||st.key==="requirement";
  const materials=stageDocs(st.key,docs).filter(a=>!scopePage||![
    "01-requirement/req.md","01-requirement/clarifications.md",
    "tracks/"+t.track_key+"/01-analysis/requirement.html","tracks/"+t.track_key+"/01-scope-decisions.md"
  ].includes(a.rel_path));
  const history=stageHistory(st,tr);
  const paired={requirement:"confirm_design_scope",design:"confirm_design",development:"confirm_code",delivery:"git_authorize"}[st.key];
  const related=paired&&WORKFLOW.find(row=>row.key===paired);
  const quality=["development","code-review","test-analysis","confirm_code"].includes(st.key);
  return `<section id="phase-info" class="stage-page">
    <div class="task-line"><h2>${st.label}</h2><span class="badge">${esc(st.sub)}</span>
      ${quality?'<button class="task-link" data-act="detail-tab" data-tab="findings">质量与规范 →</button>':""}
      <button type="button" class="task-link phase-close" data-act="detail-tab" data-tab="overview">进展总览 ${detailIcon("right")}</button>
    </div>
    ${st.key==="test-analysis"&&t.workflow?.test_progress?`<p>静态分析 · ${testProgressText(t.workflow.test_progress,t.workflow.test==="completed")}</p>`:""}
    ${scopePage?requirementReading(t,tr,docs):""}
    ${st.key==="confirm_design_scope"?"":history}
    ${materials.length?`<h3>相关文档 · ${materials.length}</h3>${docList(materials,s)}`:""}
    ${!scopePage&&!history&&!materials.length?`<div class="empty">${!tr?"正在读取记录…":st.active?"等待本轮执行结果":"此节点暂无记录"}</div>`:""}
    ${related&&!scopePage?stageHistory(related,tr):""}
  </section>`;
}
function summaryCards(t,tr){
  const roles=["development","code-review","test-analysis"];
  const latest=roles.map(key=>(tr?.runs||[]).filter(r=>r.role===key).at(-1));
  if(!latest.some(Boolean))return "";
  const counts=t.workflow?.test_progress?.counts||latest[2]?.result?.counts;
  const total=Object.values(counts||{}).reduce((n,v)=>n+Number(v||0),0);
  const dev=latest[0]?.result, rev=latest[1]?.result;
  const lines=[dev?.check_count?dev.check_count+" 项自检":"未提供自检",rev?.conclusion||"未提供结论",
    total?`${counts.MATCH||0} / ${total} 条符合`:"无用例统计"];
  const testInfo=counts?`偏差 ${Number(counts.MISMATCH||0)} · 待确认 ${Number(counts.NEEDS_CONFIRMATION||0)} · 未验证 ${Number(counts.UNVERIFIED||0)}`:"";
  const info=[dev?.file_count?dev.file_count+" 个变更文件":"",rev?.finding_count?rev.finding_count+" 条意见":"",testInfo];
  return `<div class="role-grid">${roles.map((key,i)=>{
    const run=latest[i];
    const label=!run?"暂无记录":run.status!=="succeeded"?runStatusBadge(run.status):run.result?.outcome==="need_human"?"待澄清":esc(lines[i]);
    return `<button type="button" data-act="detail-tab" data-tab="phase-${key}">
      <span class="role-icon">${detailIcon(["development","findings","test"][i],19)}</span>
      <span>${["开发自检","代码评审","测试分析 · 静态"][i]}<b>${label}</b>${esc(info[i])}</span>${detailIcon("right")}</button>`;
  }).join("")}</div>`;
}
function returnDock(t){
  const active=workflowSteps(t).find(x=>x.active);
  if(!active||state.detailTab==="confirm"||state.detailTab==="overview"&&t.pending_gate)return "";
  const needsAction=t.pending_gate||t.status==="blocked"||active.key==="test-analysis";
  const tab=needsAction?"confirm":isDeferredCommit(t)?"overview":"phase-"+active.key;
  if(state.detailTab===tab)return "";
  return `<div class="return-dock"><span>${detailIcon("overview")} 当前进度　<b>${esc(statusMeta(t).label)}</b></span>
    <button class="btn ${needsAction?"btn-pri":""}" data-act="detail-tab" data-tab="${tab}">${needsAction?"查看当前处理项":tab==="overview"?"返回总览":"查看"+active.label} ${detailIcon("right")}</button></div>`;
}
// A trace refresh may insert newer runs. Restore readers by record ID, not row position.
function rememberDetailReading(root,t){
  const key=t.track_id+"/"+state.detailTab;
  const same=root.dataset.reading===key;
  const offset=root.querySelector(".flow-rail")?.scrollTop||0;
  const openById=new Map();
  if(same)for(const row of root.querySelectorAll("[data-round]")){
    openById.set(row.dataset.round,[row.open,...Array.from(row.querySelectorAll("details"),el=>el.open)]);
  }
  return ()=>{
    root.dataset.reading=key;
    const rail=root.querySelector(".flow-rail");
    if(rail.querySelector(".mobile-flow").offsetHeight===0)rail.scrollTop=offset;
    for(const row of root.querySelectorAll("[data-round]")){
      const states=openById.get(row.dataset.round);
      if(states)[row,...row.querySelectorAll("details")].forEach((el,i)=>el.open=!!states[i]);
    }
  };
}
function bindTaskDetail(root,t){
  const rail=root.querySelector(".flow-rail"), toggle=rail.querySelector(".mobile-flow");
  toggle.onclick=()=>toggle.setAttribute("aria-expanded",String(rail.classList.toggle("expanded")));
  const repos=root.querySelector("#task-repos"), trigger=root.querySelector("[data-disclose=task-repos]");
  const showRepos=open=>{
    state.taskReposOpen=open;
    repos.hidden=!open;
    trigger.setAttribute("aria-expanded",String(open));
  };
  showRepos(!!state.taskReposOpen);
  trigger.onclick=()=>showRepos(repos.hidden);
  const form=root.querySelector("[data-gate-form]");
  if(!form)return;
  root.querySelector(".task-jump").onclick=()=>form.querySelector(".task-decision").focus();
  const key=form.dataset.gateForm;
  const container=form.closest(".task-columns");
  const fields=[...container.querySelectorAll("#cf-notes,#cf-repos,#cf-unlock-req,[data-repo-chk],#cf-choices input")];
  const id=el=>el.id||"repo:"+el.dataset.repoChk;
  const prop=el=>["radio","checkbox"].includes(el.type)?"checked":"value";
  const draft=detailDrafts.get(key);
  if(draft)for(const el of fields)if(draft.has(id(el)))el[prop(el)]=draft.get(id(el));
  for(const el of fields)el.addEventListener("input",()=>{
    detailDrafts.set(key,new Map(fields.map(el=>[id(el),el[prop(el)]])));
  });
  bindGateMenu(form,t.pending_gate);
}

// Keep the server's ordering, including unavailable options. Indexes are one-based.
function gateMenu(pg){
  const step=WORKFLOW.find(s=>s.key===pg.gate_type);
  const choices=pg.choices||[];
  return `<div class="gate-actions">
    <div class="gate-title">${detailIcon("confirm",20)}<h3>${esc(step.label)}</h3></div>
    <button class="task-link" id="cf-toggle" aria-controls="choice-panel" type="button">${detailIcon("note")}补充意见</button>
    <fieldset class="gate-menu" id="cf-choices">
      <legend>选择处理方式</legend>
      ${choices.map(c=>`<label class="gate-option" title="${esc(c.disabled_reason||c.effect||c.description)}">
        <input type="radio" name="gate-action" value="${c.index}" id="cf-choice-${c.index}" ${c.disabled_reason?"disabled":""}>
        <span class="gate-number">${c.index}</span>
        <span><b>${esc(c.label)}</b>
          ${c.disabled_reason?`<small>${esc(c.disabled_reason)}</small>`:""}
        </span>
      </label>`).join("")}
      ${choices.some(c=>!c.disabled_reason)?"":'<div class="task-muted">没有可用选项，请在终端重新发起确认。</div>'}
    </fieldset></div>`;
}
function bindGateMenu(form,pg){
  const menu=form.querySelector("#cf-choices"), submit=form.querySelector("#cf-submit");
  const notes=form.querySelector("#cf-notes"), suggest=form.querySelector("#cf-suggest");
  const unlock=form.querySelector("#cf-unlock-label");
  const selected=()=>pg.choices?.find(c=>String(c.index)===menu.querySelector("input:checked:not(:disabled)")?.value);
  const panel=form.querySelector("#choice-panel"), toggle=form.querySelector("#cf-toggle");
  const showPanel=open=>{
    panel.hidden=!open;
    toggle.setAttribute("aria-expanded",String(open));
    toggle.innerHTML=detailIcon("note")+(open?"收起意见":"补充意见");
  };
  showPanel(!!selected()||!!notes.value.trim());
  toggle.onclick=()=>{
    showPanel(panel.hidden);
    if(!panel.hidden)notes.focus();
  };
  const refresh=()=>{
    const choice=selected(), action=choice?.decision;
    const labels={approve:pg.gate_type==="git_authorize"?(choice?.label||"授权提交并推送"):"确认通过",
      reject:"确认退回",tweak:"确认微调",defer:"暂缓提交",cancel:"作废整个需求…"};
    if(form.dataset.revise==="1")labels.reject="批准修订并复测";
    const needsUnlock=!!unlock&&action==="reject"&&!form.querySelector("#cf-unlock-req").checked;
    submit.disabled=!choice||needsUnlock;
    submit.className="btn "+(action==="cancel"?"btn-err-solid":"btn-pri");
    submit.textContent=needsUnlock?"退回前请确认解锁共享原文":choice?`选项 ${choice.index} · ${labels[action]}`:"请先选择处理方式";
    panel.querySelector(".choice-effect").textContent=[...new Set([choice?.effect,choice?.description].filter(Boolean))].join(" · ");
    if(form.dataset.revise==="1"&&action==="reject")
      panel.querySelector(".choice-effect").textContent="仅复测批准修订的用例，原预期和历史结论保留。";
    const comment=choice?.comment;
    suggest.hidden=!["reject","tweak"].includes(action)||!comment||/<[^>]+>|【请|待填写/.test(comment)||!!notes.value.trim();
    if(unlock)unlock.hidden=action!=="reject";
    notes.required=["reject","tweak"].includes(action);
    notes.placeholder=notes.required?"请填写具体修改要求（必填）":"可填写补充说明";
  };
  menu.onclick=event=>{
    if(event.target.matches("input:checked:enabled"))showPanel(true);
  };
  menu.onchange=()=>{showPanel(true);refresh()};
  if(unlock)unlock.onchange=refresh;
  notes.addEventListener("input",refresh);
  suggest.onclick=()=>{
    notes.value=selected().comment;
    notes.dispatchEvent(new Event("input",{bubbles:true}));
    notes.focus();
  };
  submit.onclick=async()=>{
    const choice=selected();
    if(!choice||submit.disabled)return;
    menu.disabled=true;
    try{await submitGateDecision(choice,submit)}
    finally{menu.disabled=false;refresh()}
  };
  form.addEventListener("quality-change",event=>{
    form.dataset.revise=event.detail.revisions?"1":"0";
    for(const c of pg.choices||[]){
      const radio=menu.querySelector("#cf-choice-"+c.index);
      radio.disabled=!!c.disabled_reason||((event.detail.fixes>0||event.detail.revisions>0)&&["approve","tweak"].includes(c.decision));
      if(radio.disabled)radio.checked=false;
    }
    refresh();
  });
  refresh();
}
