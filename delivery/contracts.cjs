// Host boundary tests only. No IDE or browser installation is implied.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const id = 'a'.repeat(12);
async function probe(state) {
  const messages = [];
  const guide = {project_id:state==='foreign'?'0'.repeat(12):id,health:'ready',
    freshness:state==='changed'?'changed':'current',snapshot:{snapshot_hash:'b'.repeat(64),snapshot_sequence:3}};
  const fetch = async (url,options) => {
    assert.equal(options.redirect,'error');
    assert.equal(url.replace('http://127.0.0.1:8153',''),'/api/projects/'+id+'/v1/guide');
    return {ok:state!=='offline',json:async()=>guide};
  };
  const origin='http://127.0.0.1:3000';
  const element={};
  const chrome={tabs:{query:async()=>[{url:origin}]},scripting:{executeScript:async ({func})=>[{result:await func()}]}};
  vm.runInNewContext(fs.readFileSync(__dirname+'/browser/popup.js','utf8'), {
    chrome,URL,AbortSignal,fetch,location:{origin},document:{cookie:'ri_project='+id,querySelector:()=>element}
  });
  await new Promise(resolve=>setImmediate(resolve));
  messages.push(element.textContent);
  let command;
  const report=message=>messages.push(message);
  const vscode={commands:{registerCommand:(name,handler)=>{command=handler;}},
    window:{showInputBox:async()=>id, showWarningMessage:report, showErrorMessage:report, showInformationMessage:report}};
  const api={};
  vm.runInNewContext(fs.readFileSync(__dirname+'/vscode/extension.js','utf8'),
    {require:name=>{assert.equal(name,'vscode');return vscode;},exports:api,fetch,AbortSignal});
  api.activate({subscriptions:[]});
  await command();
  assert.equal(messages.length,2);
  for(const message of messages)assert.match(message,state==='current'?/snapshot 3 · b{12}/:state==='offline'?/unavailable/:/Check Changes/);
  console.log(state, 'two adapters PASS');
}
(async()=>{for(const s of ['current','changed','foreign','offline'])await probe(s)})().catch(e=>{console.error(e);process.exitCode=1});
