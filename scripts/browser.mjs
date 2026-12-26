import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';
const project=process.argv[2];
assert.match(project,/^[0-9a-f]{12}$/);
const out=fs.mkdtempSync(path.resolve('receipts/browser-'));
console.log(out);
process.env.RI_PROBE_OUT=out;
const {Cdp,waitForHttp,getFreePort,sleep,sqliteSig}=await import('./cdp.mjs');
const port=await getFreePort(), origin='http://127.0.0.1:3000';
const api=origin+'/api/projects/'+project;
const db=path.resolve('backend/runtime/recovery133/projects',project,'ledger.db');
const chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--disable-gpu','--no-first-run','--disable-background-networking','--disable-component-update',
  '--disable-sync','--disable-extensions','--no-default-browser-check','--remote-debugging-port='+port,
  '--remote-debugging-address=127.0.0.1','--user-data-dir='+path.resolve('backend/tmp',path.basename(out)),'about:blank'
],{windowsHide:true,stdio:'ignore'});
const result={project,axe:{},routes:{},overflow:[],checks:0};
let c;
try {
 const targets=await (await waitForHttp('http://127.0.0.1:'+port+'/json/list',chrome,'Chrome')).json();
 c=new Cdp(targets.find(t=>t.type==='page').webSocketDebuggerUrl,origin);
 await c.connect();
 async function go(route,expr){
   await c.send('Page.navigate',{url:origin+route});
   await c.waitFor('location.pathname==='+JSON.stringify(route)+' && document.readyState==="complete" && ('+expr+')',route,45000);
   await sleep(450);
   result.routes[route]=await c.eval('document.body.innerText.slice(0,650)');
   console.log(route);
 }
 await go('/',"document.body.innerText.includes('Start here: 5 steps')");
 result.axe.first=await c.runAxe();
 const click=text=>c.eval("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.includes("+JSON.stringify(text)+"))?.click()");
 await click('Skip guide');
 await c.waitFor("document.body.innerText.includes('Getting started guide hidden')",'skip');
 await click('Resume guide');
 await c.waitFor("document.body.innerText.includes('Start here: 5 steps')",'resume');
 await c.send('Network.setCookie',{name:'ri_project',value:project,url:origin});
 await go('/',"document.body.innerText.includes('Repository report') && document.body.innerText.includes('0.9.133')");
 await c.setTheme(true);
 result.axe.dark=await c.runAxe();
 await c.setTheme(false);
 for(const route of ['/','/explore','/ask','/changes','/knowledge','/timeline','/research','/settings','/academy','/wiki','/exports']){
   if(route!=='/')await go(route,route==='/explore'?"document.querySelector('#cg-renderer')?.value==='native-offline' && document.querySelector('iframe')?.getAttribute('sandbox')==='allow-scripts' && !document.body.innerText.includes('Stabilizing interactive offline layout')":'document.body.innerText.length>60');
   if(route==='/ask'){
     const ask=async(q,status)=>{
       await c.eval("(()=>{const i=document.querySelector('#ask-ri-input');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(i,"+JSON.stringify(q)+");i.dispatchEvent(new Event('input',{bubbles:true}));})()");
       await sleep(200);
       await c.eval("document.querySelector('#ask-ri-input').form.requestSubmit()");
       await c.waitFor("document.body.innerText.toLowerCase().includes('outcome: "+status+"')",status);
     };
     await ask('Where is ZzMissingXYZ defined?','unknown');
     assert.equal(await c.eval("!!JSON.parse(localStorage.getItem('ri-academy-v1')||'{}').completed?.['ask-grounded']"),false);
     await ask('Who calls run_graphify_update?','evidence');
     await c.waitFor("document.body.innerText.includes('live_pipeline.py')",'citation');
     result.answer=await c.eval('document.body.innerText.slice(-1750)');
   }
   if(route==='/academy'){
     const before=sqliteSig(db);
     const memory=async()=> (await (await fetch(api+'/work-memory')).json()).records;
     const notes=await memory();
     assert.ok(notes.length);
     result.action=await c.eval("JSON.parse(localStorage.getItem('ri-academy-v1')).completed");
     assert.equal(result.action['ask-grounded'].via,'action');
     await click('Reset tutorial progress');
     await c.waitFor("document.body.innerText.includes('Tutorial progress cleared')",'reset');
     assert.deepEqual(before,sqliteSig(db));assert.deepEqual(notes,await memory());
     result.resetPreserved=before;
   }
   result.axe[route]=await c.runAxe();
   if(['/','/ask','/academy','/explore'].includes(route))await c.shot((route.slice(1)||'report')+'.png');
   if(!['/wiki','/exports'].includes(route)){
     for(const width of [1440,768,390,360]){
       await c.send('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<600});
       await sleep(180);
       const drift=await c.eval('document.documentElement.scrollWidth-document.documentElement.clientWidth');
       if(drift>1)result.overflow.push({route,width,drift});
       result.checks++;
     }
     await c.send('Emulation.setDeviceMetricsOverride',{width:1440,height:920,deviceScaleFactor:1,mobile:false});
   }
 }
 assert.equal(c.blocked.length+c.csp.length+c.exceptions.length,0);
 result.finished=true;
} finally{
 if(c){
  result.isolation={blocked:c.blocked,csp:c.csp,exceptions:c.exceptions,http:c.httpErrs};
  if(!result.finished)result.last=await c.eval('document.body.innerText.slice(0,2000)').catch(()=>null);
  await c.send('Browser.close').catch(()=>{});
  c.close();
 }else if(chrome.pid)chrome.kill();
 fs.writeFileSync(path.join(out,'browser.json'),JSON.stringify(result,null,2));
 console.log(result.finished,result.checks,result.overflow,Object.entries(result.axe).filter(([,v])=>v.length));
}
