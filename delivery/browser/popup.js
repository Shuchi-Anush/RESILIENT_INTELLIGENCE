// Explicit user action grants access to the current tab only.
async function selectedSnapshot() {
  if (location.origin !== 'http://127.0.0.1:3000') throw Error();
  const project = document.cookie.match(/(?:^|; *)ri_project=([a-f0-9]{12})(?:;|$)/)?.[1];
  if (!project) return 'Select an indexed project in RI.';
  const response = await fetch('/api/projects/' + project + '/v1/guide', {
    cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(5000)
  });
  if (!response.ok) throw Error();
  const guide = await response.json();
  if (guide.project_id !== project || guide.health !== 'ready' || guide.freshness !== 'current')
    return 'Check Changes in RI. No current snapshot confirmed.';
  const pin = guide.snapshot;
  if (!Number.isInteger(pin.snapshot_sequence) || !/^[a-f0-9]{64}$/.test(pin.snapshot_hash)) throw Error();
  return 'Project ' + project + ' · snapshot ' + pin.snapshot_sequence + ' · ' + pin.snapshot_hash.slice(0, 12);
}

async function show() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (new URL(tab.url).origin !== 'http://127.0.0.1:3000') return 'Open the local RI tab first.';
  const [reply] = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: selectedSnapshot});
  if (!reply.result) throw Error();
  return reply.result;
}

show().catch(() => 'RI snapshot unavailable. Check the launcher.').then(message => {
  document.querySelector('#result').textContent = message;
});
