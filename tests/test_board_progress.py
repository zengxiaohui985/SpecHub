"""Run the board's actual inline workflow helpers without a browser or network."""
import shutil
import subprocess

import pytest

from spechub_server.web_ui import _APP_HTML


@pytest.mark.skipif(not shutil.which("node"), reason="board checks require Node.js")
def test_board_workflow():
    def section(start, end):
        return _APP_HTML[_APP_HTML.index(start):_APP_HTML.index(end)]

    script = section("const WORKFLOW =", "const STATUS_LABELS =")
    script += section("const DECISION_LABELS =", "const VIEW_META =")
    script += section("const esc = s =>", "const safeHttpUrl =")
    script += section("function isRunningStage(", "function parseSummaryPoints(")
    script += """
const assert = require('node:assert/strict');
const eventText = (title, detail={}) => formatEventHuman({title, detail});
assert.equal(eventText("track_cancelled").title,"任务已作废");
assert.equal(eventText("story_cancelled").title,"需求已作废");
const approval = eventText("gate_decided", {
  gate_type:"git_authorize", decision:"approve", channel:"web", next_stage:"COMMIT_CONFIRMING"
});
assert.match(approval.desc,/等待提交结果/);
assert.doesNotMatch(approval.title,/你|已交付/);
const track = (current_stage, props={}) => ({status:"active", current_stage, ...props});
const at = (t,key) => workflowSteps(t).find(s=>s.key===key);
assert.deepEqual(AGENT_STEPS.map(s=>s.key), [
  "requirement","design","development","code-review","test-analysis","delivery"
]);
assert.deepEqual(WORKFLOW.map(s=>s.gate||0), [0,1,0,2,0,0,0,3,0,4]);
for(const step of WORKFLOW){
  const t = track(step.stage);
  const active = workflowSteps(t).filter(s=>s.active);
  assert.equal(active.length,1);
  assert.equal(active[0].key,step.key);
  assert.equal(renderMiniProgress(t).match(/class="flow-cell /g).length,6);
  assert.equal(renderJourney(t).match(/class="jstep /g).length,10);
  if(step.gate){
    assert.equal(statusMeta(t).sub,"待发起");
    t.pending_gate={gate_type:step.key};
    assert.equal(statusMeta(t).label,"待"+step.label);
    assert.ok(!renderMiniProgress(t).includes("aria-current"));
  }
}
const review = track("REVIEW_RUNNING");
const waiting = track("REVIEW_RUNNING", {has_active_run:true, active_run_started_at:new Date(Date.now()-720000).toISOString(),
  receipt_status:{state:"pending",since:new Date().toISOString()}});
assert.equal(statusMeta(waiting).sub,"待记账");
assert.ok(!needsAttention(waiting));
waiting.receipt_status.since = new Date(Date.now()-100000).toISOString();
assert.ok(needsAttention(waiting));
waiting.receipt_status = {state:"invalid",code:"RECEIPT_OUTCOME_INVALID"};
assert.equal(statusMeta(waiting).sub,"回执异常");
assert.match(activeReceipt(waiting).desc,/outcome/);
assert.equal(receiptAlerts({receipt_alerts:[waiting]}).length,1);
assert.ok(needsAttention(waiting));
assert.ok(!longRunning(waiting));
waiting.receipt_status = {state:"record_failed"};
assert.equal(statusMeta(waiting).sub,"补记失败");
assert.equal(activeReceipt({...waiting,has_active_run:false}),null);
assert.equal(at(review,"test-analysis").sub,"未开始");
assert.equal(at(track("TWEAK_RUNNING"),"development").compact,"代码微调");
const test = track("TEST_ANALYSIS_RUNNING",{workflow:{test_mode:"retest"}});
assert.equal(statusMeta(test).sub,"待接手");
test.workflow.test="need_human";
assert.equal(statusMeta(test).sub,"待澄清");
assert.ok(needsAttention(test));
test.workflow.test="failed";
assert.equal(statusMeta(test).sub,"执行失败");
test.workflow.test="in_flight";
test.has_active_run=true;
assert.equal(statusMeta(test).sub,"复测中");
test.active_run_started_at=new Date(Date.now()-601000).toISOString();
assert.equal(statusMeta(test).sub,"待核实");
assert.ok(needsAttention(test));
const confirm = workflow => track("CODE_CONFIRMING",{workflow});
const result = workflow => at(confirm(workflow),"test-analysis");
assert.equal(result({test:"skipped"}).sub,"已跳过");
assert.equal(result({test:"no_retest"}).sub,"无需复测");
for(const test of ["skipped","no_retest"]){
  const idle = confirm({test});
  assert.ok(needsAttention(idle));
  assert.equal(statusMeta(idle).label, "待终端发起代码确认");
  assert.ok(!waitingForCodeRequest({...idle,has_active_run:true}));
  assert.ok(!waitingForCodeRequest({...idle,auto_wake:{wake_status:"delivering"}}));
  assert.ok(!waitingForCodeRequest({...idle,pending_gate:{gate_type:"code"}}));
  assert.ok(!waitingForCodeRequest({...idle,status:"cancelled"}));
}
const progress={counts:{MATCH:38,NEEDS_CONFIRMATION:1,UNVERIFIED:1},total:40,current_count:1,historical_match:37};
assert.equal(testProgressText(progress,true),"本轮 1/1 符合，累计 38/40 符合，2 条需人工核实");
assert.equal(testProgressText(progress,false),"本轮未复核，累计 38/40 符合，2 条需人工核实");
assert.equal(result({test:"completed",test_conclusion:"MATCH",test_progress:progress}).tone,"warn");
assert.equal(result({test:"completed",test_conclusion:"MISMATCH",test_progress:progress}).tone,"err");
assert.equal(result({}).sub,"无记录");
assert.equal(result({test:"completed",test_conclusion:"MISMATCH"}).tone,"err");
assert.equal(result({test:"completed",test_conclusion:"MATCH"}).sub,"静态符合");
assert.equal(at(confirm({review_reused:true}),"code-review").sub,"沿用上轮");
assert.equal(statusMeta(track("COMMIT_CONFIRMING",{last_deferred_gate:{}})).sub,"暂缓提交");
assert.equal(statusMeta(track("COMMIT_CONFIRMING",{workflow:{commit_authorized:true}})).sub,"待提交");
assert.ok(!workflowSteps({...test,status:"cancelled"}).some(s=>s.active));
assert.ok(!workflowSteps(track("COMPLETED",{status:"completed"})).some(s=>s.active));
"""
    subprocess.run(["node", "-"], input=script, text=True, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="board checks require Node.js")
def test_board_late_responses_and_offline_refresh():
    def section(start, end):
        return _APP_HTML[_APP_HTML.index(start):_APP_HTML.index(end, _APP_HTML.index(start))]

    script = section("async function api(path", "async function doLogout")
    script += section("function findTrack(", "function isRunningStage(")
    script += section("let detailRequest =", "async function ensureArtifactBody")
    script += section("let metricsRequest =", "function renderEffTrendSvg")
    script += section("function showRefreshWarning(", "setInterval(() =>")
    script += """
const assert = require('node:assert/strict');
const state = {view:'detail',stories:['A','B'].map(track_id=>({story_id:track_id,tracks:[{track_id}]}))};
const banner = {classList:{toggle(){}}};
const $ = () => banner;
const toast = (msg,kind) => assert.notEqual(kind,'ok');
const noop = () => {};
const renderDetailView=noop, updateNavBadges=noop, loadOrgsPage=noop, loadSettings=noop,
      loadMembers=noop, loadRolesPage=noop, renderMyView=noop, renderMonitor=noop;
const artVerCacheKey = (story,tid,path)=>[story,tid,path].join('/');
const metricsQS = () => state.query;
const pending = [];
let fetch = path=>new Promise(resolve=>pending.push(data=>resolve({ok:true,json:async()=>({ok:true,data})})));
(async()=>{
  resetDetail('A');
  const a = reloadDetail();
  resetDetail('B');
  const b = reloadDetail();
  pending[2]({track_id:'B'});
  pending[3]([{artifact_id:'B'}]);
  await b;
  pending[0]({track_id:'A'});
  pending[1]([{artifact_id:'A'}]);
  await a;
  assert.equal(state.traceData.track_id,'B');
  assert.equal(state.artifactsData[0].artifact_id,'B');
  state.view='monitor';
  state.query='?since_hours=24';
  const first=loadMetricsOnly();
  state.query='?since_hours=1';
  const last=loadMetricsOnly();
  pending[5]({total_tracks:1});
  await last;
  pending[4]({total_tracks:24});
  await first;
  assert.equal(state.metrics.total_tracks,1);
  state.view='my';
  fetch=async()=>{throw Error('offline')};
  await refreshAll(true);
  assert.match(banner.textContent,/未更新/);
  assert.equal(state.stories.length,2);
  assert.equal(state.metrics.total_tracks,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-"], input=script, text=True, check=True)
