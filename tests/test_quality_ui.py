"""Opt-in headless console smoke. Synthetic same-page responses, no live account or task."""
import html
import json
import os
import re
import subprocess
import pytest

from spechub_server.web_ui import _APP_HTML
from spechub_server.services.quality_aggregator import aggregate
from spechub_server.services.quality_issue import overview
from spechub_server.services.gate_choices import gate_choices


@pytest.mark.skipif(not os.environ.get("SPECHUB_TEST_CHROME"), reason="set SPECHUB_TEST_CHROME to Chrome binary")
@pytest.mark.parametrize("width", [1370, 375])
def test_quality_confirmation(tmp_path, width):
    snapshot = aggregate({}, {"open_findings": [{"id": "R", "title": "<img src=x>"}]},
                         {"cases": [dict(id="A", status="MISMATCH")],
                          "findings": [dict(id="F", case_ids=["A"], trigger="重复提交")]}, {})
    snapshot.update(totals=snapshot["counts"], test_status="completed", repos=["a"])
    data = dict(snapshot=snapshot, decisions={}, summary=overview(snapshot, {}), history=[])
    menus = {
        "confirm_code": gate_choices("confirm_code", {"choices": [
            {"decision": "reject", "label": "退回返工修复问题（推荐）", "comment": "请修复超时逻辑"},
            {"decision": "approve", "label": "确认通过，进入交付"},
            {"decision": "defer", "label": "暂不提交"},
        ]}),
        "confirm_design_scope": gate_choices("confirm_design_scope", {}),
        "confirm_design": gate_choices("confirm_design", {"choices": [
            {"decision": "approve", "label": "确认设计"},
            {"decision": "tweak", "label": "微调后继续"},
            {"decision": "reject", "label": "退回重做设计"},
        ]}),
        "git_authorize": gate_choices("git_authorize", {}),
    }
    data["menus"] = menus
    page = re.sub(r'<script src="[^"]+"></script>', "", _APP_HTML).rsplit("\ninitTheme();", 1)[0]
    page += '\nconst sample=' + json.dumps(data, ensure_ascii=True) + ';\n'
    page += r"""
(async()=>{
 try{
   const t={track_id:"a",track_key:"backend",status:"active",current_stage:"CODE_CONFIRMING",can_mutate:true,
     quality:{...sample.summary,gate_id:"g"},workflow:{},pending_gate:{gate_type:"confirm_code",gate_id:"g",choices:sample.menus.confirm_code,payload:{}}};
   Object.assign(state,{stories:[{story_key:"SH-1",title:"测试",tracks:[t]}],view:"detail",selectedTrackId:"a",detailTab:"confirm"});
   let sent;
   api=async(url,opts)=>{if(opts){sent=JSON.parse(opts.body);return {ok:false,message:"模拟提交"}}
     return {ok:true,data:sample};};
   state.traceData={runs:[{role:"development",model_name:"fixture-model",status:"succeeded"},
     {role:"development",model_name:"new",status:"succeeded",result:{summary:"新一轮 <img>",files:["src/a.ts"]}}],
     gates:[{gate_type:"confirm_design",decision:"approve",comment:"复用现有实现"}]};
   switchView("detail",true);
   await new Promise(r=>setTimeout(r,30));
   const box=$("quality-live");
   if(!box.dataset.sha||box.querySelector("img")||box.querySelectorAll("[data-qi]").length!==2) throw Error("render");
   const label=i=>$("cf-choice-"+i).closest("label").querySelector("b").textContent;
   if(label(1)!=="退回返工修复问题（推荐）"||label(2)!=="确认通过，进入交付"||
      !$("cf-choice-3").disabled||document.querySelectorAll(".gate-option").length!==3)throw Error("order");
   $("cf-choice-2").click();
   if($("choice-panel").hidden)throw Error("no confirmation panel");
   $("cf-toggle").click();
   $("cf-choice-2").click();
   if($("choice-panel").hidden)throw Error("reopen selected");
   if(sent||$("cf-submit").disabled)throw Error("selection should not submit");
   box.querySelector("[data-q-pick]").click();
   if(box.querySelector("[data-q-tools]").hidden)throw Error("bulk selection");
   box.querySelector("[data-q-bulk]").value="fix";
   box.querySelector("[data-q-apply]").click();
   if(!$("cf-submit").disabled||!$("cf-choice-2").disabled)throw Error("fix approved");
   $("cf-choice-1").click();
   $("cf-suggest").click();
   if($("cf-notes").value!=="请修复超时逻辑")throw Error("suggestion");
   $("cf-notes").value="回查";
   await $("cf-submit").onclick();
   if(sent.decision!=="reject"||sent.options.choice_index!==1||sent.comment!=="回查"||
      sent.options.quality.length!==1||sent.options.quality[0].action!=="fix") throw Error("submit");
   const expect=(ok,msg)=>{if(!ok)throw Error(msg)};
   const el=selector=>document.querySelector(selector);
   const input=target=>target.dispatchEvent(new Event("input",{bubbles:true}));
   const fit=()=>expect(document.documentElement.scrollWidth<=innerWidth,"horizontal overflow "+state.detailTab);
   expect($("cf-choice-2").disabled,"approve disabled for fixes");
   expect(!el("[data-q-count]").hidden,"decision summary");
   expect(document.querySelectorAll("#task-flow [data-phase]").length===10,"workflow nodes");
   expect(document.querySelectorAll("#view-detail .tab-btn").length===5,"tabs");
   fit();
   input($("cf-notes"));
   if(innerWidth<760)el(".mobile-flow").click();
   expect($("task-flow").offsetHeight>0,"visible navigation");
   el(".role-grid [data-tab=phase-development]").click();
   expect(document.querySelectorAll("#phase-info .round-row").length===2,"all rounds");
   expect(el(".round-row[open]").textContent.includes("新一轮 <img>")&&!el("#phase-info img"),"latest escaped result");
   expect(el(".round-row[open]").textContent.includes("src/a.ts"),"files");
   fit();
   expect($("phase-info").textContent.includes("fixture-model"),"run");
   el(".result-more").open=true;
   el(".round-row:last-child").open=true;
   renderDetailView();
   expect(el(".result-more").open&&el(".round-row:last-child").open,"refresh preserved reading");
   el("[data-phase=confirm_design]").click();
   expect($("phase-info").textContent.includes("复用现有实现"),"gate comment");
   el(".tab-btn[data-tab=history]").click();
   expect(el(".stage-page").textContent.includes("复用现有实现")&&!el("[data-gate-form]"),"history");
   el("[data-phase=confirm_code]").click();
   await new Promise(r=>setTimeout(r,30));
   expect($("cf-notes").value==="回查"&&!$("choice-panel").hidden,"node draft");
   setDetailTab("findings");
   await new Promise(r=>setTimeout(r,30));
   expect(el("#quality-history [data-qi]")&&!el("[data-q-action]"),"history read only");
   fit();
   setDetailTab("confirm");
   await new Promise(r=>setTimeout(r,30));
   expect($("cf-notes").value==="回查"&&$("cf-choice-2").disabled,"restore decision");
   t.current_stage="SCOPE_CONFIRMING";
   t.pending_gate={gate_type:"confirm_design_scope",gate_id:"g2",choices:sample.menus.confirm_design_scope,payload:{}};
   t.pending_gate.payload.requirement_review={goal:"保留补正",rules:2,scenarios:3,preserve:["继续补正"],
     issues:[{kind:"question",question:"结束日包含吗？",impact:"<img src=x>"}]};
   state.stories[0].project_repos=["a","b","project_"+"x".repeat(60)];
   renderDetailView();
   expect(el(".req-review").textContent.includes("结束日包含吗？")&&!el(".req-review img"),"analysis");
   expect(stageDocs("requirement",[{rel_path:"tracks/backend/01-analysis/requirement.html"}]).length===1,"report");
   expect(el(".req-reading button:disabled")&&el(".req-notes").textContent.includes("暂无已提交"),"empty reading");
   state.artifactsData=[
     {artifact_id:"source",rel_path:"01-requirement/req.md",version:1},
     {artifact_id:"wrong",rel_path:"tracks/frontend/01-analysis/requirement.html",version:1},
     {artifact_id:"report",rel_path:"tracks/backend/01-analysis/requirement.html",version:1},
     {artifact_id:"notes",rel_path:"01-requirement/clarifications.md",version:1}];
   state.traceData={runs:[],gates:[{gate_type:"confirm_design_scope",gate_id:"prior",decision:"approve",
     scope_notes:"补正照常 <img>",comment:"补正照常 <img>"}]};
   renderDetailView();
   expect(!$("cf-notes").value,"draft leak");
   expect(!el(".task-danger")&&label(3)==="作废整个需求","cancel duplicated");
   $("cf-choice-1").click();
   $("cf-notes").value="仅做后端";
   input($("cf-notes"));
   el("[data-repo-chk=b]").click();
   el(".req-reading summary").click();
   expect(el(".req-notes").offsetHeight>0&&el(".req-notes [data-aid=notes]"),"clarifications");
   expect(!el(".req-notes img")&&el(".req-notes").textContent.split("补正照常").length===2,"confirmed scope");
   expect(!el(".req-notes").textContent.includes("仅做后端"),"unsubmitted draft shown");
   fit();
   for(const id of ["source","report"]){
     el(".req-reading [data-aid="+id+"]").click();
     expect(state.selectedArtifactId===id&&el(".req-back"),"reader");
     el(".req-back").click();
     expect($("cf-notes").value==="仅做后端","draft after preview");
   }
   state.artifactsData=[];
   fit();
   for(const tab of ["artifacts","metrics","overview","confirm"]){
     setDetailTab(tab);
     fit();
   }
   expect($("cf-notes").value==="仅做后端"&&$("cf-choice-1").checked&&el("[data-repo-chk=b]").checked,"scope draft");
   if(innerWidth<500){
     el(".task-jump").click();
     expect(document.activeElement===el(".task-decision"),"jump to confirmation");
   }
   for(const [stage,gate] of [["DESIGN_CONFIRMING","confirm_design"],["COMMIT_CONFIRMING","git_authorize"]]){
     t.current_stage=stage;
     t.pending_gate={gate_type:gate,gate_id:gate,choices:sample.menus[gate],payload:{}};
     renderDetailView();
     expect($("cf-submit").disabled&&!$("cf-notes").value,"gate "+gate);
     if(gate==="confirm_design"){
       expect($("cf-choice-2").disabled&&label(3)==="退回重做设计","invalid tweak renumbered");
     }else{
       $("cf-choice-2").click();
       await $("cf-submit").onclick();
       expect(sent.decision==="defer"&&sent.options.choice_index===2,"defer");
     }
     fit();
   }
   t.can_mutate=false;
   renderDetailView();
   expect(!el("[data-gate-form]")&&!$("cf-submit"),"permission");
   t.pending_gate=null;
   t.status="blocked";
   t.can_mutate=true;
   renderDetailView();
   expect(document.querySelectorAll("#view-detail .callout").length===1,"duplicate pause");
   t.status="completed";
   setDetailTab("overview");
   expect(!el("#view-detail [aria-current=step]"),"completed active step");
   parent.document.body.innerText="QUALITY_UI_OK";
 }catch(e){parent.document.body.innerText="QUALITY_UI_FAILED "+e.stack}
})();
</script></body></html>"""
    fixture = tmp_path / "index.html"
    # Chrome headless may clamp the outer window width to 500px.
    if width < 500:
        page = f'<body><iframe width="{width}" srcdoc="{html.escape(page, quote=True)}"></iframe></body>'
    fixture.write_text(page)
    proc = subprocess.run([os.environ["SPECHUB_TEST_CHROME"], "--headless", "--no-first-run",
        "--disable-background-networking", "--disable-gpu", "--user-data-dir=" + str(tmp_path / "chrome"),
        f"--window-size={max(width, 500)},920", "--virtual-time-budget=2000", "--dump-dom", fixture.as_uri()], timeout=30, capture_output=True, text=True)
    assert "<body>QUALITY_UI_OK" in proc.stdout, proc.stdout[-600:]
