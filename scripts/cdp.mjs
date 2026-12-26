// Reuse AGY's sealed CDP helpers. Only read bundled axe and write to a fresh evidence directory.
import fs from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import net from 'node:net';
const EXTENDED_PY=path.resolve('backend/.venv/Scripts/python.exe');
const SHOTS_DIR=process.env.RI_PROBE_OUT;
const AXE_JS=path.resolve('frontend/node_modules/axe-core/axe.min.js');
const sha256 = (b) => createHash('sha256').update(b).digest('hex');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const axeSource = fs.readFileSync(AXE_JS, 'utf8');

function getFreePort() {
  return new Promise((res, rej) => {
    const s = net.createServer();
    s.unref();
    s.on('error', rej);
    s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => res(port)); });
  });
}

async function waitForHttp(url, proc, label, timeoutMs = 45000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (proc.exitCode !== null) throw new Error(`${label} exited early with code ${proc.exitCode}`);
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(2500) });
      if (r.status < 500) return r;
    } catch {}
    await sleep(250);
  }
  throw new Error(`${label} timed out waiting for ${url}`);
}

function sqliteSig(dbPath) {
  const script = `
import hashlib, json, sqlite3
from contextlib import closing
from pathlib import Path
db = Path(${JSON.stringify(dbPath)})
tables = ("assertions", "beliefs", "ledger_binding", "derived_beliefs", "derived_pending", "ri_engine_state")
out = {}
with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
    conn.row_factory = sqlite3.Row
    for t in tables:
        rows = sorted([dict(r) for r in conn.execute(f"SELECT * FROM {t}")], key=lambda r: json.dumps(r, sort_keys=True))
        out[t] = {"count": len(rows), "sha256": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()}
print(json.dumps(out))`;
  return JSON.parse(execFileSync(EXTENDED_PY, ['-B', '-c', script], { encoding: 'utf8' }).trim());
}

function isAllowedUrl(url, feOrigin) {
  try {
    const u = new URL(url);
    return u.origin === feOrigin || ['about:', 'data:', 'blob:', 'file:'].includes(u.protocol);
  } catch { return false; }
}

class Cdp {
  constructor(wsUrl, feOrigin) {
    this.ws = new WebSocket(wsUrl);
    this.feOrigin = feOrigin;
    this.id = 0;
    this.pending = new Map();
    this.blocked = [];
    this.httpErrs = [];
    this.exceptions = [];
    this.csp = [];
    this.iframeSessions = [];
  }
  resetLogs() { this.blocked = []; this.httpErrs = []; this.exceptions = []; this.csp = []; }
  async configure(sid) {
    await this.send('Network.enable', {}, sid);
    await this.send('Runtime.enable', {}, sid);
    await this.send('Log.enable', {}, sid);
    await this.send('Fetch.enable', { patterns: [{ urlPattern: '*' }] }, sid);
  }
  async connect() {
    await new Promise((ok, fail) => {
      this.ws.addEventListener('open', ok, { once: true });
      this.ws.addEventListener('error', fail, { once: true });
    });
    this.ws.addEventListener('message', (ev) => {
      const m = JSON.parse(String(ev.data));
      if (m.id !== undefined) {
        const p = this.pending.get(m.id);
        if (p) { this.pending.delete(m.id); clearTimeout(p.t); m.error ? p.fail(new Error(m.error.message || JSON.stringify(m.error))) : p.ok(m.result); }
        return;
      }
      if (m.method === 'Target.attachedToTarget' && m.params?.sessionId) {
        this.iframeSessions.push({ sessionId: m.params.sessionId, url: m.params?.targetInfo?.url || '' });
        this.configure(m.params.sessionId).catch(() => {});
      } else if (m.method === 'Fetch.requestPaused') {
        const u = m.params?.request?.url || '';
        const rid = m.params?.requestId;
        if (!isAllowedUrl(u, this.feOrigin)) {
          this.blocked.push(u);
          this.send('Fetch.failRequest', { requestId: rid, errorReason: 'BlockedByClient' }, m.sessionId).catch(() => {});
        } else {
          this.send('Fetch.continueRequest', { requestId: rid }, m.sessionId).catch(() => {});
        }
      } else if (m.method === 'Network.responseReceived') {
        const st = m.params?.response?.status ?? 0;
        if (st >= 400) this.httpErrs.push({ status: st, url: m.params?.response?.url ?? '' });
      } else if (m.method === 'Runtime.exceptionThrown') {
        this.exceptions.push(String(m.params?.exceptionDetails?.text || 'exc').slice(0, 240));
      } else if (m.method === 'Runtime.consoleAPICalled' && m.params?.type === 'error') {
        const t = (m.params?.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
        if (/content security policy|refused to/i.test(t)) this.csp.push(t.slice(0, 240));
      } else if (m.method === 'Log.entryAdded' && m.params?.entry?.level === 'error') {
        const t = `${m.params.entry.source}: ${m.params.entry.text}`;
        if (/content security policy|refused to/i.test(t)) this.csp.push(t.slice(0, 240));
      }
    });
    await this.send('Page.enable');
    await this.configure(undefined);
    await this.send('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
    await this.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 920, deviceScaleFactor: 1, mobile: false });
  }
  send(method, params = {}, sessionId = undefined) {
    const id = ++this.id;
    return new Promise((ok, fail) => {
      const t = setTimeout(() => { this.pending.delete(id); fail(new Error(`CDP timeout: ${method}`)); }, 30000);
      this.pending.set(id, { ok, fail, t });
      this.ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    });
  }
  async eval(expr, sessionId = undefined) {
    const r = await this.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, sessionId);
    if (r.exceptionDetails) throw new Error(`Eval error: ${JSON.stringify(r.exceptionDetails.text || r.exceptionDetails)}`);
    return r.result?.value;
  }
  async waitFor(expr, label, timeoutMs = 25000, sessionId = undefined) {
    const end = Date.now() + timeoutMs;
    while (Date.now() < end) {
      try { if (await this.eval(expr, sessionId)) return true; } catch {}
      await sleep(200);
    }
    throw new Error(`Timeout waiting for ${label}`);
  }
  async runAxe(sessionId = undefined) {
    await this.eval(axeSource + '; window.__axeLoaded = true;', sessionId);
    return this.eval(`axe.run(document, { resultTypes: ['violations'] }).then(r => r.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help })))`, sessionId);
  }
  async setTheme(dark) {
    await this.eval(`(() => {
      document.documentElement.classList.toggle('dark', ${dark ? 'true' : 'false'});
      try { localStorage.setItem('ri-theme', ${dark ? "'dark'" : "'light'"}); } catch {}
      window.dispatchEvent(new Event('ri-theme-change'));
    })()`);
    await sleep(200);
  }
  async shot(name) {
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    const buf = Buffer.from(data, 'base64');
    fs.writeFileSync(path.join(SHOTS_DIR, name), buf);
    return { file: name, bytes: buf.length, sha256: sha256(buf) };
  }
  close() { try { this.ws.close(); } catch {} }
}

export {Cdp,sqliteSig,waitForHttp,getFreePort,sleep};