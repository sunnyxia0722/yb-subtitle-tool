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
      const msg = '没找到正在运行的 YB Scribe 软件';
      await reportState({ ok: false, error: msg, at: Date.now() });
      chrome.action.setBadgeText({ text: '×' });
      return { ok: false, error: msg };
    }
    const cookies = await chrome.cookies.getAll({});
    const made = toNetscape(cookies);
    if (!made.loggedIn) {
      const msg = '当前浏览器还没登录 YouTube，请先在地址栏登录一次';
      await reportState({ ok: false, error: msg, at: Date.now() }, bridge);
      chrome.action.setBadgeText({ text: '!' });
      return { ok: false, error: msg };
    }
    const r = await fetch('http://127.0.0.1:' + bridge.port + '/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain;charset=utf-8' },
      body: JSON.stringify({ code: bridge.code, text: made.text, browser: browserName() })
    });
    const j = await r.json().catch(() => ({}));
    const ok = r.ok && j.ok;
    const msg = ok ? ('已同步 ' + made.count + ' 条登录态') : (j.error || '同步失败');
    await reportState({ ok, error: ok ? '' : msg, count: made.count, port: bridge.port, at: Date.now() }, bridge);
    chrome.action.setBadgeBackgroundColor({ color: ok ? '#16A34A' : '#DC2626' });
    chrome.action.setBadgeText({ text: ok ? '✓' : '!' });
    return { ok, error: msg };
  } catch (e) {
    const msg = String(e && e.message || e).slice(0, 120);
    await reportState({ ok: false, error: msg, at: Date.now() });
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

/* 同步结果同时回报给本机软件，让主界面直接显示「为什么没连上」，
 * 不必让用户点开扩展图标才知道失败原因（比如当前浏览器没登录 YouTube）。 */
async function reportState(obj, bridge) {
  await saveState(obj);
  try {
    const b = bridge || await findBridge();
    if (!b) return;
    await fetch('http://127.0.0.1:' + b.port + '/ext-state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        code: b.code,
        ok: !!obj.ok,
        error: obj.error || '',
        browser: browserName(),
        count: obj.count || 0
      })
    });
  } catch (e) { /* 回报失败不影响扩展本地状态 */ }
}

function schedule() {
  try {
    chrome.alarms.create('yb-sync', { periodInMinutes: 3 });
    chrome.alarms.create('yb-boot', { when: Date.now() + 4000 });
  } catch (e) {
    console.warn('[YB Scribe] 定时同步不可用：', e);
  }
}

chrome.runtime.onInstalled.addListener(() => { sync(false); schedule(); });
chrome.runtime.onStartup.addListener(() => { sync(false); schedule(); });
chrome.alarms.onAlarm.addListener(() => sync(false));
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.type === 'yb-sync-now') {
    sync(true).then(reply, () => reply({ ok: false, error: '同步异常' }));
    return true;
  }
  if (msg && msg.type === 'yb-state') {
    readState().then(reply, () => reply({ ok: false, error: '读取状态失败' }));
    return true;
  }
});
schedule();
