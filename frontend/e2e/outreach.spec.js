import { test, expect } from "./helpers/test.js";
import { recordedDecision, decisionResponse } from "./fixtures/decisionHistory.js";

/** @param {import('@playwright/test').Page} page @param {{self?:boolean,role?:string,blocked?:boolean,stale?:boolean,expired?:boolean,unknown?:boolean,unavailable?:boolean}} [options] */
async function workspace(page,options={}) {
  const decision=recordedDecision(1);
  await page.addInitScript(()=>localStorage.setItem("leadforge-workspace-1","1"));
  const lead={id:1,company:"Synthetic Outreach Lead",email:"recipient@example.invalid",source:"fixture",status:"New"};
  /** @type {import('../src/services/outreachService').Detail|null} */
  let value=null;let calls=0;let preparedCount=0;
  await page.context().addCookies([{name:"leadforge_csrf",value:"synthetic-outreach",domain:"127.0.0.1",path:"/"}]);
  await page.route("**/api/**",async route=>{
    const req=route.request();const path=new URL(req.url()).pathname;
    const simple={"/api/auth/me":{id:1,email:"synthetic@example.invalid",is_active:true},"/api/organizations":[{id:1,name:"Synthetic",slug:"synthetic",role:options.role||"owner"}],"/api/leads/":{items:[lead],total:1,page:1,page_size:20,pages:1},"/api/leads/1":lead};
    const fixed=Object.entries(simple).find(([key])=>key===path)?.[1];
    if(fixed)return route.fulfill({json:fixed});
    expect(req.headers()["x-organization-id"]).toBe("1");
    if(path.endsWith('/opportunity-decision/change'))return route.fulfill({json:decisionResponse([decision])});
    if(path==='/api/outreach/sender-identities')return route.fulfill({json:[{id:'00000000-0000-4000-8000-000000000099',address:'sender@example.invalid',version:1,ready:true,synthetic:true}]});
    if(path.includes('/outreach-controls'))return route.fulfill({json:{mode:'SANDBOX_ONLY',disabled:true}});
    if(path.includes('/outreach-messages')) {
      if(req.method()==='GET'&&options.unavailable)return route.fulfill({status:503,json:{error:{message:'Synthetic sandbox unavailable',code:'UNAVAILABLE'}}});
      if(req.method()==='GET')return route.fulfill({json:path.endsWith('/outreach-messages')?(value?[value.message]:[]):value});
      expect(req.headers()['x-csrf-token']).toBe('synthetic-outreach');calls++;
      if(path.endsWith('/outreach-messages')) {
        const p=req.postDataJSON();if(value&&['REJECTED','CANCELLED'].includes(value.message.status))expect(p.replaces_message_id).toBe(value.message.id);
        value={message:{id:`00000000-0000-4000-8000-${String(10+preparedCount++).padStart(12,'0')}`,decision_id:decision.id,status:'DRAFT',version:1,snapshot_sha256:'a'.repeat(64),prepared_by:options.self?1:2,approved_at:null,snapshot:{subject:p.subject,body:p.plain_text_body,sender:'sender@example.invalid',recipient:lead.email}},attempt:null,history:[],events:[],eligibility:{result:options.blocked?'BLOCKED':'ALLOW_SANDBOX',reasons:options.blocked?['SUPPRESSED']:[],organization_remaining:20,sender_remaining:20,disabled:false}};
      } else if(value) {
        if(options.stale)return route.fulfill({status:409,json:{error:{message:'Stale revision',code:'OUTREACH_CONFLICT'}}});
        expect(req.postDataJSON().expected_version).toBe(value.message.version);value.message.version++;
        value.message.status=path.endsWith('/submit-review')?'READY_FOR_REVIEW':path.endsWith('/approve')?'APPROVED':path.endsWith('/reject')?'REJECTED':path.endsWith('/cancel')?'CANCELLED':'SUBMITTED';
        if(path.endsWith('/approve')) {value.message.approved_at=options.expired?'2020-01-01T00:00:00Z':new Date().toISOString();if(options.expired){value.eligibility.result='BLOCKED';value.eligibility.reasons=['APPROVAL_EXPIRED'];}}
        if(path.endsWith('/authorize-send')) {if(options.unknown)value.message.status='SUBMISSION_UNKNOWN';value.attempt={id:'synthetic-attempt',result:options.unknown?'SUBMISSION_UNKNOWN':'SUBMITTED'};value.eligibility.organization_remaining=19;value.eligibility.sender_remaining=19;}
      }
      if(value)value.history.push({event_id:`fixture-${calls}`,actor_id:'1',details:{transition:value.message.status},occurred_at:'2026-12-02T00:00:00Z'});
      return route.fulfill({json:value});
    }
    throw new Error(`Unexpected synthetic request ${path}`);
  });
  await page.goto('/leads');await page.getByRole('button',{name:'Open Synthetic Outreach Lead details',exact:true}).filter({visible:true}).click();
  await page.getByText('Inspect recorded decision',{exact:true}).click();await page.getByText('Outreach sandbox',{exact:true}).click();
  const panel=page.getByRole('region',{name:'Outreach sandbox',exact:true});
  if(options.unavailable)return {panel,calls:()=>calls};
  await expect(panel.getByRole('button',{name:'Prepare sandbox draft'})).toBeDisabled();
  await panel.getByLabel('Sandbox subject',{exact:true}).fill('Synthetic preview');await panel.getByLabel('Sandbox plain-text body').fill('No actual email is sent.');
  await panel.getByRole('button',{name:'Prepare sandbox draft'}).click();await panel.getByRole('button',{name:'Submit sandbox for review'}).click();
  return {panel,calls:()=>calls};
}

for(const width of [1440,390])test(`sandbox explicit authorization and evidence at ${width}px`,async({page},info)=>{
  await page.setViewportSize({width,height:900});const {panel,calls}=await workspace(page);
  await panel.getByRole('button',{name:'Approve sandbox revision'}).click();
  await expect(panel.getByText(/Approval expires/)).toBeVisible();
  await panel.getByRole('button',{name:'Authorize sandbox simulation'}).click();
  await expect(panel.getByRole('group',{name:'Confirm sandbox authorization'})).toBeVisible();
  await panel.getByRole('button',{name:'Confirm simulated dispatch'}).click();
  await expect(panel.getByText(/Simulated attempt synthetic-attempt: SUBMITTED/)).toBeVisible();
  await expect(panel.getByText('Daily remaining: organization 19; sender 19.')).toBeVisible();expect(calls()).toBe(4);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath('sandbox.png'),fullPage:true});
});

test('preparer cannot self-approve and member cannot review',async({page})=>{
 const {panel}=await workspace(page,{self:true});await expect(panel.getByText(/Another active owner\/admin must approve/)).toBeVisible();await expect(panel.getByRole('button',{name:'Approve sandbox revision'})).toHaveCount(0);
});

test('suppressed recipient blocks authorization and emergency disable remains available',async({page})=>{
 const {panel}=await workspace(page,{blocked:true});await panel.getByRole('button',{name:'Approve sandbox revision'}).click();await expect(panel.getByRole('button',{name:'Authorize sandbox simulation'})).toBeDisabled();await expect(panel.getByText(/SUPPRESSED/)).toBeVisible();await panel.getByRole('button',{name:'Disable sandbox dispatch'}).click();await expect(panel.getByRole('alert')).toContainText('dispatch disabled');
});

test('stale revision requires authoritative refresh',async({page},info)=>{
 info.annotations.push({type:'expected-http',description:'409 /api/leads/1/outreach-messages/00000000-0000-4000-8000-000000000010/submit-review'});
 // Preparation succeeds; the subsequent submit-review is deliberately stale.
 await workspace(page,{stale:true});await expect(page.getByRole('region',{name:'Outreach sandbox'}).getByRole('alert')).toContainText('Refresh authoritative state');
});


test('member has no privileged review or disable controls',async({page})=>{
 const {panel}=await workspace(page,{role:'member'});await expect(panel.getByRole('button',{name:'Approve sandbox revision'})).toHaveCount(0);await expect(panel.getByRole('button',{name:'Reject sandbox revision'})).toHaveCount(0);await expect(panel.getByRole('button',{name:'Disable sandbox dispatch'})).toHaveCount(0);
});

test('expired approval is visible and cannot authorize',async({page})=>{
 const {panel}=await workspace(page,{expired:true});await panel.getByRole('button',{name:'Approve sandbox revision'}).click();await expect(panel.getByText(/APPROVAL_EXPIRED/)).toBeVisible();await expect(panel.getByRole('button',{name:'Authorize sandbox simulation'})).toBeDisabled();await expect(panel.getByText(/Approval expires/)).toContainText('2020-01-02');
});

test('unknown outcome offers reconciliation without retry',async({page})=>{
 const {panel}=await workspace(page,{unknown:true});await panel.getByRole('button',{name:'Approve sandbox revision'}).click();await panel.getByRole('button',{name:'Authorize sandbox simulation'}).click();await panel.getByRole('button',{name:'Confirm simulated dispatch'}).click();await expect(panel.getByText(/Outcome uncertain/)).toBeVisible();await expect(panel.getByRole('button',{name:'Reconcile sandbox evidence'})).toBeVisible();await expect(panel.getByRole('button',{name:/retry/i})).toHaveCount(0);
});

test('sandbox loading outage recovers through explicit refresh',async({page},info)=>{
 info.annotations.push({type:'expected-http',description:'503 /api/leads/1/outreach-messages'});info.annotations.push({type:'expected-browser-error',description:'Failed to load resource: the server responded with a status of 503'});
 const gate={unavailable:true};const {panel}=await workspace(page,gate);await expect(panel.getByRole('alert')).toContainText('Refresh authoritative state');gate.unavailable=false;await panel.getByRole('button',{name:'Refresh sandbox'}).click();await panel.getByLabel('Sandbox subject',{exact:true}).fill('Recovered fixture');await panel.getByLabel('Sandbox plain-text body').fill('Synthetic only');await expect(panel.getByRole('button',{name:'Prepare sandbox draft'})).toBeEnabled();
});


test('rejected snapshot requires linked replacement and fresh review',async({page})=>{
 const {panel,calls}=await workspace(page);await panel.getByRole('button',{name:'Reject sandbox revision'}).click();await panel.getByLabel('Sandbox subject',{exact:true}).fill('New material snapshot');await panel.getByRole('button',{name:'Prepare sandbox draft'}).click();await expect(panel.getByRole('button',{name:'Submit sandbox for review'})).toBeVisible();await expect(panel.getByRole('button',{name:'Authorize sandbox simulation'})).toHaveCount(0);expect(calls()).toBe(4);
});
