// The job applier's extension: the app's hands in your own Chrome.
//
// The app (http://localhost:8000) does all the reading and deciding. Through one WebSocket it sends steps to run
// in a tab ({id, op: "eval", tab, code}) and this worker runs each with chrome.userScripts.execute and answers.
// The box's buttons go the other way. Nothing here acts on a page unless you pressed one of the box's buttons
// (or the toolbar icon, which only shows the box).

const APP = 'http://localhost:8000';
const SOCKET = 'ws://localhost:8000/ext';
const OPEN = /^http:\/\/(localhost|127\.0\.0\.1):8000\/ext\/open\/(\d+)/;
const APP_GONE = 'Start the job applier app, then press Fill again.';

let sock = null;
let backoff = 1000;
let retryTimer = null;

// ---- is "Allow User Scripts" on? ----
function userScriptsOn() {
  try {
    chrome.userScripts.getScripts();
    return true;
  } catch (e) {
    return false;
  }
}

function showSwitchState() {
  const on = userScriptsOn();
  chrome.action.setBadgeText({text: on ? '' : '!'});
  chrome.action.setTitle({title: on ? "Show the job applier's box on this page"
    : 'Turn on "Allow User Scripts" for this extension (click for how)'});
  return on;
}

// ---- running code in a tab ----
async function run(tabId, code) {
  await chrome.userScripts.configureWorld({messaging: true});
  const [r] = await chrome.userScripts.execute({target: {tabId}, js: [{code}], injectImmediately: true});
  if (r && r.error) throw new Error(r.error);
  return r ? r.result : null;
}

function say(tabId, text) {
  return run(tabId, `window.__ajaStatus && window.__ajaStatus(${JSON.stringify(text)})`).catch(() => {});
}

// ---- the connection to the app ----
function connect() {
  if (sock && (sock.readyState === WebSocket.CONNECTING || sock.readyState === WebSocket.OPEN)) return;
  clearTimeout(retryTimer);
  try {
    sock = new WebSocket(SOCKET);
  } catch (e) {
    sock = null;
    return retryLater();
  }
  const s = sock;
  s.onopen = () => { backoff = 1000; };
  s.onclose = () => { if (sock === s) { sock = null; retryLater(); } };
  s.onerror = () => {};
  s.onmessage = (e) => { let m; try { m = JSON.parse(e.data); } catch (_) { return; } onApp(m); };
}

function retryLater(ms) {
  clearTimeout(retryTimer);
  retryTimer = setTimeout(connect, ms || backoff);
  backoff = Math.min(backoff * 2, 30000);
}

function toApp(msg) {
  if (!sock || sock.readyState !== WebSocket.OPEN) return false;
  sock.send(JSON.stringify(msg));
  return true;
}

// As when the app stops (tests use this): close the socket and wait before trying again.
self.dropSocket = () => {
  const s = sock;
  sock = null;
  if (s) { s.onclose = null; s.close(); }
  retryLater(10000);
};

async function onApp(m) {
  if (m.type === 'ping') return;
  if (m.op !== 'eval' || typeof m.id !== 'number') return;
  try {
    toApp({id: m.id, ok: true, result: await run(m.tab, m.code)});
  } catch (e) {
    toApp({id: m.id, ok: false, error: String((e && e.message) || e)});
  }
}

// ---- the box ----
async function showBox(tabId) {
  let script;
  try {
    const r = await fetch(`${APP}/ext/toolbar.js`);
    if (!r.ok) throw new Error(String(r.status));
    script = await r.text();
  } catch (e) {
    script = `(() => { if (document.getElementById('aja-bar')) return; const b = document.createElement('div');
      b.id = 'aja-bar'; b.textContent = ${JSON.stringify("Start the job applier app, then click the extension's icon again.")};
      b.style.cssText = 'position:fixed;right:12px;bottom:12px;z-index:2147483647;background:#fff;border:1px solid #888;' +
        'border-radius:8px;padding:6px 8px;font:13px sans-serif';
      document.body.appendChild(b); setTimeout(() => b.remove(), 6000); })()`;
  }
  await run(tabId, script);
}
self.showBox = showBox;

async function jobTabs() {
  return (await chrome.storage.session.get('jobTabs')).jobTabs || {};
}

async function setJobTab(tabId, job) {
  const t = await jobTabs();
  if (job) t[tabId] = job; else delete t[tabId];
  await chrome.storage.session.set({jobTabs: t});
}

// "Open in my Chrome" goes through the app's /ext/open/<job>: remember which job this tab is for.
chrome.webNavigation.onBeforeNavigate.addListener((d) => {
  const m = d.frameId === 0 && OPEN.exec(d.url);
  if (m) setJobTab(d.tabId, Number(m[2]));
});

chrome.tabs.onUpdated.addListener(async (tabId, info, tab) => {
  if (info.status !== 'complete' || !tab.url || tab.url.startsWith(APP) || !userScriptsOn()) return;
  if ((await jobTabs())[tabId]) showBox(tabId).catch(() => {});
});

chrome.tabs.onRemoved.addListener((tabId) => { setJobTab(tabId, null); });

chrome.action.onClicked.addListener((tab) => {
  if (!showSwitchState()) return chrome.tabs.create({url: chrome.runtime.getURL('help.html')});
  showBox(tab.id).catch(() => {});
});

// The box's buttons (Fill this step, Add this job, Save page) and the answers on Next.
if (chrome.runtime.onUserScriptMessage) {
  chrome.runtime.onUserScriptMessage.addListener((msg, sender) => {
    const tabId = sender.tab && sender.tab.id;
    if (!tabId || !msg || !['fill', 'add', 'save', 'next'].includes(msg.type)) return;
    jobTabs().then((t) => {
      const sent = toApp({type: msg.type, tab: tabId, job: t[tabId] || null, values: msg.values || null});
      if (!sent) {
        say(tabId, msg.type === 'next' ? 'Start the job applier app so it can remember these answers.' : APP_GONE);
        connect();
      }
    });
  });
}

// The worker sleeps when idle; the app's pings keep it awake while connected, and this wakes it to reconnect.
chrome.alarms.create('reconnect', {periodInMinutes: 1});
chrome.alarms.onAlarm.addListener(() => { showSwitchState(); connect(); });
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(showSwitchState);

showSwitchState();
if (userScriptsOn()) chrome.userScripts.configureWorld({messaging: true}).catch(() => {});
connect();
