/* YB Scribe 登录态同步扩展（MV3）
 * 只读取当前 profile 的 youtube.com / google.com Cookie，
 * 经配对码校验后推送到本机 127.0.0.1 的 YB Scribe 服务。
 * 不上传外网、不读其它站点、不碰浏览器加密层。
 */
const PORTS = [38491, 38492, 38493, 38494, 38495, 38496, 38497, 38498, 38499];
const ALLOW = ['youtube.com', 'google.com', 'youtube-nocookie.com'];
const LOGIN_KEYS = ['SAPISID', 'HSID', 'SSID', 'LOGIN_INFO',
  '__Secure-3PAPISID', '__Secure-3PSID', '__Secure-1PAPISID',
  '__Secure-1PSID', '__Secure-3PSIDTS', '__Secure-1PSIDTS',
  '__Secure-3PSIDCC', '__Secure-1PSIDCC', '__Secure-BUCKET'];

let portCache = null;
let syncing = false;

function clean(s) {
  return String(s == null ? '' : s).replace(/[\t\r\n]/g, ' ');
}

function browserName() {
  const ua = navigator.userAgent;
  if (ua.includes('Edg/')) return 'Edge';
  if (ua.includes('QQBrowser')) return 'QQ浏览器';
  if (ua.includes('360SE') || ua.includes('QIHU 360')) return '360浏览器';
  if (ua.includes('OPR/')) return 'Opera';
  if (ua.includes('Vivaldi')) return 'Vivaldi';
  if (ua.includes('Brave')) return 'Brave';
  if (ua.includes('Firefox/')) return 'Firefox';
  return 'Chrome';
}

function toNetscape(cookies) {
  const lines = [
    '# Netscape HTTP Cookie File',
    '# 由 YB Scribe 浏览器扩展从当前已登录浏览器自动同步',
    ''
  ];
  let loggedIn = false;
  for (const c of cookies) {
    const d = String(c.domain || '').toLowerCase();
    if (!ALLOW.some(suf => d === suf || d.endsWith('.' + suf))) continue;
    if (LOGIN_KEYS.includes(c.name)) loggedIn = true;
    const hostOnly = d.startsWith('.') ? 'FALSE' : 'TRUE';
    const secure = c.secure ? 'TRUE' : 'FALSE';
    const expiry = c.expirationDate ? Math.floor(c.expirationDate) : 0;
    lines.push([d, hostOnly, clean(c.path || '/'), secure, String(expiry),
      clean(c.name), clean(c.value)].join('\t'));
  }
  return { text: lines.join('\n') + '\n', loggedIn, count: lines.length - 3 };
}

async function findBridge() {
  for (const p of (portCache ? [portCache, ...PORTS] : PORTS)) {
    try {
      const r = await fetch('http://127.0.0.1:' + p + '/ping', {
        method: 'GET', cache: 'no-store'
      });
      if (!r.ok) continue;
      const j = await r.json();
      if (j && j.ok && j.code) {
        portCache = p;
        return { port: p, code: j.code };
      }
    } catch (e) { /* 软件没开或端口不是这个，继续下一个 */ }
  }
  portCache = null;
  return null;
}

async function sync(manual) {
  if (syncing) return { ok: false, error: '同步进行中' };
  syncing = true;
  try {
    const bridge = await findBridge();
    if (!bridge) {
      await saveState({ ok: false, error: '没找到正在运行的 YB Scribe 软件', at: Date.now() });
      chrome.action.setBadgeText({ text: '×' });
      return { ok: false, error: '没找到正在运行的 YB Scribe 软件' };
    }
    const cookies = await chrome.cookies.getAll({});
    const made = toNetscape(cookies);
    if (!made.loggedIn) {
      await saveState({ ok: false, error: '当前浏览器还没登录 YouTube，请先在地址栏登录一次', at: Date.now() });
      chrome.action.setBadgeText({ text: '!' });
      return { ok: false, error: '当前浏览器还没登录 YouTube' };
    }
    const r = await fetch('http://127.0.0.1:' + bridge.port + '/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain;charset=utf-8' },
      body: JSON.stringify({ code: bridge.code, text: made.text, browser: browserName() })
    });
    const j = await r.json().catch(() => ({}));
    const ok = r.ok && j.ok;
    const msg = ok ? ('已同步 ' + made.count + ' 条登录态') : (j.error || '同步失败');
    await saveState({ ok, error: ok ? '' : msg, count: made.count, port: bridge.port, at: Date.now() });
    chrome.action.setBadgeBackgroundColor({ color: ok ? '#16A34A' : '#DC2626' });
    chrome.action.setBadgeText({ text: ok ? '✓' : '!' });
    return { ok, error: msg };
  } catch (e) {
    const msg = String(e && e.message || e).slice(0, 120);
    await saveState({ ok: false, error: msg, at: Date.now() });
    chrome.action.setBadgeText({ text: '!' });
    return { ok: false, error: msg };
  } finally {
    syncing = false;
  }
}

function saveState(obj) {
  return new Promise(resolve => chrome.storage.local.set({ state: obj }, resolve));
}

function readState() {
  return new Promise(resolve => chrome.storage.local.get('state', d => resolve(d.state || {})));
}

function schedule() {
  chrome.alarms.create('yb-sync', { periodInMinutes: 3 });
  chrome.alarms.create('yb-boot', { when: Date.now() + 4000 });
}

chrome.runtime.onInstalled.addListener(() => { schedule(); sync(false); });
chrome.runtime.onStartup.addListener(() => { schedule(); sync(false); });
chrome.alarms.onAlarm.addListener(() => sync(false));
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.type === 'yb-sync-now') {
    sync(true).then(reply);
    return true;
  }
  if (msg && msg.type === 'yb-state') {
    readState().then(reply);
    return true;
  }
});
schedule();
