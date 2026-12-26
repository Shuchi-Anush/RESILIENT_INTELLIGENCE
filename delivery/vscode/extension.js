const vscode = require('vscode');

exports.activate = context => {
  context.subscriptions.push(vscode.commands.registerCommand('ri.localSnapshot', async () => {
    const id = await vscode.window.showInputBox({prompt: 'Local RI project ID from ri.ps1 projects'});
    if (id === undefined) return;
    if (!/^[a-f0-9]{12}$/.test(id)) return vscode.window.showErrorMessage('Invalid RI project ID.');
    try {
      const response = await fetch('http://127.0.0.1:8153/api/projects/' + id + '/v1/guide', {
        redirect: 'error', signal: AbortSignal.timeout(5000)
      });
      if (!response.ok) throw Error();
      const result = await response.json();
      if (result.project_id !== id || result.health !== 'ready' || result.freshness !== 'current')
        return vscode.window.showWarningMessage('Check Changes in RI. No current snapshot confirmed.');
      const pin = result.snapshot;
      if (!Number.isInteger(pin.snapshot_sequence) || !/^[a-f0-9]{64}$/.test(pin.snapshot_hash)) throw Error();
      return vscode.window.showInformationMessage('RI ' + id + ' · snapshot ' + pin.snapshot_sequence + ' · ' + pin.snapshot_hash.slice(0, 12));
    } catch {
      return vscode.window.showErrorMessage('Local RI unavailable. Check the project and launcher.');
    }
  }));
};
