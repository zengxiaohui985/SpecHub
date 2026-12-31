// Loaded inside the existing console script. Details stay off the board polling path.
const qActions = {revise:"批准修订并复测",fix:"退回整改",manual:"转人工验证",covered:"公共能力已覆盖",valid:"符合业务要求",
  false_positive:"误报",accepted:"接受风险",resolved:"已核实整改",defer:"暂不处理"};
const qRoles = {development:"开发自检","code-review":"代码评审","test-analysis":"测试分析"};
const qKinds = {deviation:"静态偏差",question:"待确认",risk:"风险",suggestion:"建议",unverified:"未验证"};
const qDrafts = new Map();
function qualityBadge(t){
  const q=t.quality;
  if(!q) return "";
  const label = q.gate_id===t.pending_gate?.gate_id ? "质量报告" : "上次质量报告";
  return `<span class="badge ${q.conflicts||q.stale.length?'b-warn':''}">${label} · ${q.pending} 项待跟进${q.conflicts?' · '+q.conflicts+' 项分歧':''}</span>`;
}
function qSource(src){
  const verdict = ({open:"提出意见",risk:"提示风险",MISMATCH:"静态偏差",MATCH:"静态符合",
    NEEDS_CONFIRMATION:"待确认",UNVERIFIED:"未验证",compliant:"自检符合",verified:"明确核验通过",
    not_applicable:"不适用"})[src.verdict] || src.verdict;
  return `<div class="q-source"><b>${esc(qRoles[src.role])} · ${esc(src.id)} · ${esc(verdict)}</b>
    ${src.stale?'（版本待核实）':''} ${esc(src.case_ids.join("、"))}
    ${[["核对结果",src.observed],["影响",src.impact],["建议",src.suggestion],["验收要求",src.acceptance]]
      .filter(([,value])=>value).map(([label,value])=>`<div><span class="q-muted">${label}　</span>${esc(value)}</div>`).join("")}
    ${src.evidence.map(e=>`<div class="mono q-muted">${esc([e.repo,e.file].filter(Boolean).join("/"))} ${esc(e.line)} ${esc(e.symbol)} · ${e.status==="located"?"已定位":e.status==="reported"?"报告引用":"位置待核实"}</div>`).join("")}
    <small class="q-muted">${esc(src.execution_id)}</small></div>`;
}
function qOptions(history,revisions){
  return '<option value="">保持原状</option>'+Object.entries(qActions).filter(([k])=>(!history||k!=="fix")&&(k!=="revise"||(!history&&revisions)))
    .map(([k,v])=>`<option value="${k}">${v}</option>`).join("");
}
function qItem(i,decision,editable,noChange,expanded){
  const previous=decision||i.previous;
  const roles=[...new Set(i.sources.map(s=>qRoles[s.role]))].join(" / ");
  const label=i.historical?"历史记录":i.conflict?"结论分歧":qKinds[i.kind];
  const warning=i.unchanged||noChange||i.rounds>=2;
  return `<article data-qi="${esc(i.id)}">
    <div class="q-line">${editable?'<input type="checkbox" aria-label="选择此项" data-q-pick>':''}
    <details ${expanded?"open":""} style="flex:1;min-width:0"><summary><span class="badge ${i.historical?'':i.conflict||i.priority===0?'b-err':i.priority<=2?'b-warn':'b-pri'}">${esc(label)}</span>
      <b>${esc(i.title)}</b> <span class="q-muted">${esc(roles)}${i.evidence_gap?" · 证据待核实":""}</span></summary>
      ${i.check?`<p>${esc(i.check.repo)} · ${esc(i.check.subject)} · ${esc(i.check.scenario)}</p>`:""}
      ${i.sources.map(qSource).join("")}</details>
      ${editable?`<select data-q-action aria-label="处理方式">${qOptions(i.historical,i.revisions)}</select>`:""}</div>
    ${Object.entries(i.revisions||{}).map(([cid,changes])=>Object.entries(changes).map(([aid,v])=>
      `<p>预期修订 · ${esc(cid)}/${esc(aid)}　${esc(v.before)} → ${esc(v.after)}<br>依据　${esc(v.basis)}${v.former_check_id?`<br>新预期不再作为原验收项 ${esc(v.former_check_id)} 的覆盖依据`:""}</p>`).join("")).join("")}
    ${previous?`<div class="q-muted">${decision?"已记录":"上轮"} · ${esc(qActions[previous.action])} · ${esc(previous.reason)}（${esc(previous.actor)}）</div>`:""}
    ${editable?`<div data-q-extra hidden><input type="text" data-q-reason maxlength="1500" aria-label="本项处理依据" placeholder="填写本项依据，留空沿用统一确认意见">
      ${warning?'<label data-q-repeat hidden><input type="checkbox" data-q-retry> 代码或证据未变，或已两轮整改。我已复核，确认再次派发</label>':""}</div>`:""}
  </article>`;
}
function qRead(box){
  return [...box.querySelectorAll("[data-qi]")].map(row=>({
    id:row.dataset.qi, knowledge:qKnowledgeValue(row), action:row.querySelector("[data-q-action]")?.value,
    reason:row.querySelector("[data-q-reason]")?.value.trim()||"", retry:!!row.querySelector("[data-q-retry]")?.checked
  })).filter(i=>i.action);
}
async function mountQuality(box,t,gid,editable){
  const url="/api/v1/tracks/"+encodeURIComponent(t.track_id)+"/quality/"+encodeURIComponent(gid);
  const req=await api(url);
  if(!box.isConnected) return;
  if(!req.ok){
    box.textContent=(req.message||"报告加载失败")+" ";
    const retry=document.createElement("button");
    retry.className="btn btn-sm"; retry.textContent="重试"; retry.onclick=()=>mountQuality(box,t,gid,editable);
    box.append(retry); return;
  }
  const {snapshot:d,summary:q,history,decisions,scopes=[],capabilities=[]}=req.data;
  const counts=d.totals||{}, total=Object.values(counts).reduce((a,b)=>a+b,0);
  const status=({completed:"静态分析",skipped:"本轮跳过",failed:"分析失败",not_run:"未执行",pending:"待派发",need_human:"待澄清"})[d.test_status]||"待核实";
  const groups=[["待关注",[]],["优化建议",[]],["历史与已处理",[]]];
  for(const i of d.issues){
    groups[i.historical||decisions[i.id]?2:i.kind==="suggestion"&&!i.conflict?1:0][1].push(i);
  }
  box.innerHTML=`<div class="q-line" style="justify-content:space-between"><strong>综合质量报告</strong>
    ${!editable&&history.length>1?`<select aria-label="历史报告" data-q-history>${history.map((item,n)=>`<option value="${esc(item.gate_id)}" ${gid===item.gate_id?'selected':''}>第 ${history.length-n} 轮 · ${item.at?esc(fmtShortTs(item.at)):'待确认'}</option>`).join("")}</select>`:""}
    <span class="q-muted">${d.repos?.length||0} 个工程${d.files?" · "+d.files+" 个文件":""}${editable?"":` · ${q.pending} 项待跟进 · ${q.conflicts} 项分歧`}</span></div>
    <div class="role-grid">
      ${[
        ["development","development","开发自检",d.development.length+" 项记录","编译 · "+(d.compile_status||"未提供结论")],
        ["code-review","findings","代码评审",d.review||"未提供结论",d.review_count+" 条评审意见"],
        ["test-analysis","test","独立测试",status+" · "+d.finding_count+" 项发现",`累计 ${total} 条用例 · 实际运行 0 条`]
      ].map(([key,icon,title,result,info])=>`<button type="button" data-act="detail-tab" data-tab="phase-${key}">
        <span class="role-icon">${detailIcon(icon,19)}</span>
        <span>${title}<b>${esc(result)}</b>${esc(info)}</span>${detailIcon("right")}</button>`).join("")}
    </div>
    ${total?`<div class="q-muted">累计静态结论　符合 ${counts.MATCH||0}　原始偏差 ${counts.MISMATCH||0}　待复测 ${q.retest}　待确认 ${counts.NEEDS_CONFIRMATION||0}　未验证 ${counts.UNVERIFIED||0}　不适用 ${counts.NOT_APPLICABLE||0}</div>`:""}
    ${d.test_followup?.manual_verifications.length||d.test_followup?.premise_reviews.length||Object.keys(d.test_followup?.excluded_checks||{}).length?
      `<details><summary>本轮独立测试 · 待人工核查与排除依据</summary>
      ${d.test_followup.manual_verifications.map(([c,a])=>`<div>${esc(c)} / ${esc(a)}　需确认或运行验证</div>`).join("")}
      ${d.test_followup.premise_reviews.map(([c,a,v])=>`<div>${esc(c)} / ${esc(a)}　前提复核 · ${esc(v)}</div>`).join("")}
      ${Object.entries(d.test_followup.excluded_checks).map(([k,v])=>`<div>${esc(k)}　不适用 · ${esc(v)}</div>`).join("")}</details>`:""}
    ${d.manual_verification?`<details><summary>微调后需人工验证 · ${d.manual_verification.scope==="full"?"完整需求差异":d.manual_verification.files.length+" 个变更文件"}</summary>
      <div class="q-muted">请验证本轮变更和关联流程。历史静态结论仅适用于当时的代码版本。</div>
      ${d.manual_verification.files.map(f=>`<div>${esc(f)}</div>`).join("")}</details>`:""}
    ${d.no_change?'<b style="color:var(--warn)">上轮整改未改变代码，已保留原证据，请核实后决定。</b>':""}
    ${d.stale.length?`<b style="color:var(--warn)">版本不一致或缺少依据，以下结论仅供参考 · ${esc(d.stale.map(k=>qRoles[k]).join("、"))}</b>`:""}
    ${d.rules_status==="unknown"?'<div style="color:var(--warn)">本轮未核验规范版本，需人工核实适用性。</div>':""}
    ${d.test_error?`<div>${esc(d.test_error)}</div>`:""}
    ${d.gaps.length?`<details><summary>缺少专项结论 · ${d.gaps.length} 项</summary>${d.gaps.map(k=>`<div>${esc(k)} · ${esc(d.catalog[k].expected)}</div>`).join("")}</details>`:""}
    ${editable&&q.total?`<div class="q-line" data-q-tools hidden><select data-q-bulk aria-label="批量处理">${qOptions(false)}</select>
        <button type="button" class="btn btn-sm" data-q-apply>应用到勾选项</button></div>`:""}
    ${groups.map(([title,items],n)=>items.length?`<details ${n===0?"open":""}><summary><b>${title} · ${items.length}</b></summary>
        ${items.map((i,j)=>qItem(i,decisions[i.id],editable,d.no_change,n===0&&j===0)).join("")}</details>`:"").join("")}
    ${capabilities.length?`<details><summary>已登记的项目依据 · ${capabilities.length} 条（须核对适用条件）</summary>
      ${capabilities.map(c=>`<div class="q-source"><b>${esc(c.rule_code)} · ${esc(qScopeNames[c.scope])}</b>　${esc(c.condition)}
      <div>${esc(c.basis)} · ${esc(c.repo||"匹配工程")}/${esc(c.file)} ${esc(c.line)}</div>
      ${scopes.includes(c.scope)?`<button class="btn btn-sm" data-q-revoke="${esc(c.id)}">停用</button>`:""}</div>`).join("")}</details>`:""}
    <details><summary>规范自检与核对依据</summary>
      ${d.development.map(c=>`<div class="q-source">${esc(c.rule_code)} · ${esc(c.status)}　${esc(c.reason)}
       ${(Array.isArray(c.evidence)?c.evidence:[]).map(e=>`<div class="mono q-muted">${esc(e.file)} ${esc(e.line)}</div>`).join("")}</div>`).join("")}
      ${Object.entries(d.checks).map(([k,sources])=>`<details><summary>${esc(k)} · ${esc(d.catalog[k].expected)}</summary>${sources.map(qSource).join("")}</details>`).join("")}</details>`;
  for(const btn of box.querySelectorAll("[data-q-revoke]")){
    btn.onclick=async()=>{
      if(!confirm("停用此依据？后续派发将不再引用。"))return;
      const res=await api("/api/v1/quality/capabilities/"+encodeURIComponent(btn.dataset.qRevoke)+"/revoke",{method:"POST"});
      if(res.ok){btn.disabled=true;btn.textContent="已停用";}else toast(res.message,"err");
    };
  }
  if(!editable){
    const select=box.querySelector("[data-q-history]");
    if(select) select.onchange=()=>{
      state.taskReportId=select.value;
      select.disabled=true;
      mountQuality(box,t,select.value,false);
    };
    return;
  }
  box.dataset.sha=q.sha256;
  const rows=[...box.querySelectorAll("[data-qi]")];
  for(const r of rows){
    qKnowledge(r,scopes,d.candidates||[],d.repos||[]);
    const val=qDrafts.get(gid)?.find(x=>x.id===r.dataset.qi);
    if(val){
      r.querySelector("[data-q-action]").value=val.action;
      r.querySelector("[data-q-reason]").value=val.reason;
      if(val.knowledge)for(const input of r.querySelectorAll("[data-k]"))input.value=val.knowledge[input.dataset.k];
    }
  }
  function update(){
    for(const r of rows){
      const a=r.querySelector("[data-q-action]").value;
      r.querySelector("[data-q-extra]").hidden=!a;
      const knowledge=r.querySelector("[data-q-knowledge]");
      if(knowledge)knowledge.hidden=!["covered","valid","false_positive"].includes(a);
      const repeat=r.querySelector("[data-q-repeat]");
      if(repeat) repeat.hidden=a!=="fix";
    }
    const picked=qRead(box); qDrafts.set(gid,picked);
    const shares=picked.filter(row=>row.knowledge).length;
    const tools=box.querySelector("[data-q-tools]");
    if(tools)tools.hidden=!box.querySelector("[data-q-pick]:checked");
    const revisions=picked.filter(i=>i.action==="revise").length;
    const fixes=picked.filter(i=>i.action==="fix").length;
    const form=box.closest(".task-columns")?.querySelector("[data-gate-form]");
    if(!form)return;
    const count=form.querySelector("[data-q-count]");
    count.hidden=!picked.length;
    count.textContent=`已处理 ${picked.length} 项 · 退回整改 ${fixes} 项${shares?" · 将共享 "+shares+" 条依据":""}，随确认提交`;
    if(revisions)count.textContent="仅批准所选预期修订并退回复测，不派发开发。请单独提交。";
    form.dispatchEvent(new CustomEvent("quality-change",{detail:{fixes,revisions}}));
  }
  box.oninput=update;
  const apply=box.querySelector("[data-q-apply]");
  if(apply) apply.onclick=()=>{
    const v=box.querySelector("[data-q-bulk]").value;
    for(const r of rows.filter(x=>x.querySelector("[data-q-pick]").checked)){
      const a=r.querySelector("[data-q-action]");
      if([...a.options].some(o=>o.value===v)) a.value=v;
      r.querySelector("[data-q-pick]").checked=false;
    }
    update();
  };
  update();
}

const qScopeNames={repo:"当前工程",project:"同项目匹配工程",company:"全公司匹配工程"};
function qKnowledge(row,specs,candidates,repos){
  if(!specs.length) return;
  const box=document.createElement("details");
  box.dataset.qKnowledge="1";
  box.innerHTML=`<summary>登记公共能力或项目规则（默认仅本需求）</summary>
    <div class="q-muted">共享范围内仅复用文件指纹一致的依据。环境和调用路径仍需核实。共享说明请勿填写密钥或业务数据。</div>
    <div class="q-line"><select data-k="scope" aria-label="生效范围"><option value="">仅本需求</option>
      ${specs.map(k=>`<option value="${k}">${qScopeNames[k]}</option>`).join("")}</select>
      <select data-k="repo" aria-label="证据工程">${repos.map(repo=>`<option>${esc(repo)}</option>`).join("")}</select>
      <select aria-label="引用已核对的配置" data-candidate style="max-width:100%"><option value="">从本轮证据选择，或手动填写</option>
        ${candidates.map((c,n)=>`<option value="${n}">${esc(c.repo+"/"+c.path+" · "+c.line)}</option>`).join("")}</select></div>
    ${Object.entries({rule_code:"规范编号或项目规则标识",condition:"适用环境、场景及限制",basis:"共享处理依据",file:"仓库内相对路径",line:"行号",sha256:"文件 SHA256"}).map(([k,label])=>
      `<input data-k="${k}" aria-label="${label}" type="text" maxlength="400" placeholder="${label}">`).join("")}`;
  box.querySelector("[data-candidate]").onchange=e=>{
    const c=candidates[e.target.value];
    if(!c)return;
    for(const [k,v] of Object.entries({repo:c.repo,file:c.path,line:c.line,sha256:c.sha256})){
      box.querySelector(`[data-k="${k}"]`).value=v;
    }
    box.dispatchEvent(new Event("input",{bubbles:true}));
  };
  row.querySelector("[data-q-extra]").append(box);
}
function qKnowledgeValue(row){
  const box=row.querySelector("[data-q-knowledge]");
  if(!box||box.hidden||!box.querySelector('[data-k="scope"]').value)return undefined;
  const value=Object.fromEntries([...box.querySelectorAll("[data-k]")].map(x=>[x.dataset.k,x.value]));
  return {...value,line:Number(value.line)};
}
