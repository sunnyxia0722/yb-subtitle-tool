/* YB Scribe 登录态同步扩展（MV3，v1.2.0）
 * 只读取当前 profile 的 youtube.com / google.com / bilibili.com Cookie，
 * 经配对码校验后按平台分开推送到本机 127.0.0.1 的 YB Scribe 服务。
 * 不上传外网、不读其它站点、不碰浏览器加密层。
 *
 * v1.2.0 新增：同步 B站登录态（SESSDATA 等），让 B站与 YouTube 统一走「有 Cookie 优先」。
 * v1.1.1 修复：Netscape 第 2 列 domain_specified 与域名前导点写反，
 * 导致 http.cookiejar / yt-dlp 报「invalid Netscape format cookies file」。
 *
 * 同步触发（v1.1.0）：
 *   1) 安装 / 浏览器启动后立即同步一次；
 *   2) YouTube / Google 登录 Cookie 发生变化后约 1 秒即时同步（无需 tabs 权限）；
 *   3) 每 30 秒定时同步一次内容校验（内容无变化不重写文件）。
 * 所有网络请求均带超时，绝不出现「同步中…」永久卡住。
 */
const VERSION = '1.2.0';
const PORTS = [38491, 38492, 38493, 38494, 38495, 38496, 38497, 38498, 38499];
const YT_ALLOW = ['youtube.com', 'google.com', 'youtube-nocookie.com'];
const BILI_ALLOW = ['bilibili.com'];
const ALLOW = YT_ALLOW.concat(BILI_ALLOW);
const YT_KEYS = ['SAPISID', 'HSID', 'SSID', 'LOGIN_INFO',
  '__Secure-3PAPISID', '__Secure-3PSID', '__Secure-1PAPISID',
  '__Secure-1PSID', '__Secure-3PSIDTS', '__Secure-1PSIDTS',
  '__Secure-3PSIDCC', '__Secure-1PSIDCC', '__Secure-BUCKET'];
const BILI_KEYS = ['SESSDATA', 'bili_jct', 'DedeUserID', 'DedeUserID__ckMd5', 'sid'];

let portCache = null;
let syncing = false;
let lastCookieSig = '';
let lastPushCode = '';
let lastPushAt = 0;
let changeTimer = null;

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

function toNetscape(cookies, allow, loginKeys) {
  const lines = [
    '# Netscape HTTP Cookie File',
    '# 由 YB Scribe 浏览器扩展从当前已登录浏览器自动同步',
    ''
  ];
  let loggedIn = false;
  for (const c of cookies) {
    const raw = String(c.domain || '').toLowerCase();
    const d = raw.replace(/^\.+/, '');
    if (!allow.some(suf => d === suf || d.endsWith('.' + suf))) continue;
    if (loginKeys.includes(c.name)) loggedIn = true;
    // Netscape 第 2 列 domain_specified（包含子域）必须为 TRUE 当且仅当第 1 列域名以 '.' 开头。
    // Chrome 的 hostOnly=true 表示仅限该主机 -> FALSE；域 Cookie -> TRUE 且加前导点。
    const hostOnly = c.hostOnly === true || (c.hostOnly === undefined && !raw.startsWith('.'));
    const domainSpecified = hostOnly ? 'FALSE' : 'TRUE';
    const dom = hostOnly ? d : ('.' + d);
    const secure = c.secure ? 'TRUE' : 'FALSE';
    const expiry = c.expirationDate ? Math.floor(c.expirationDate) : 0;
    lines.push([dom, domainSpecified, clean(c.path || '/'), secure, String(expiry),
      clean(c.name), clean(c.value)].join('\t'));
  }
  return { text: lines.join('\n') + '\n', loggedIn, count: lines.length - 3 };
}

/* 带硬超时的 fetch：任何本机端口异常都不会让扩展卡在「同步中…」 */
async function fetchJson(url, opts, timeoutMs) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(url, Object.assign({ cache: 'no-store', signal: ctrl.signal }, opts || {}));
    return { status: r.status, ok: r.ok, data: await r.json().catch(() => ({})) };
  } finally {
    clearTimeout(timer);
  }
}

function getCookies() {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('读取浏览器登录态超时')), 3000);
    try {
      chrome.cookies.getAll({}, list => {
        clearTimeout(timer);
        if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
        else resolve(list || []);
      });
    } catch (e) {
      clearTimeout(timer);
      reject(e);
    }
  });
}

/* 并行探测 9 个本机端口，优先使用上次成功的端口，最慢 600ms 出结果 */
async function findBridge() {
  const list = portCache ? [portCache].concat(PORTS.filter(p => p !== portCache)) : PORTS;
  const hits = await Promise.all(list.map(async p => {
    try {
      const r = await fetchJson('http://127.0.0.1:' + p + '/ping', { method: 'GET' }, 600);
      if (r.ok && r.data && r.data.ok && r.data.code) return { port: p, code: r.data.code };
    } catch (e) { /* 软件没开或端口不是这个，继续 */ }
    return null;
  }));
  const hit = hits.find(Boolean) || null;
  portCache = hit ? hit.port : null;
  return hit;
}

async function doSync(manual, force) {
  const bridge = await findBridge();
  if (!bridge) {
    const msg = '没找到正在运行的 YB Scribe 软件';
    await reportState({ ok: false, error: msg, at: Date.now() });
    chrome.action.setBadgeText({ text: '×' });
    return { ok: false, error: msg, version: VERSION };
  }
  const cookies = await getCookies();
  const yt = toNetscape(cookies, YT_ALLOW, YT_KEYS);
  const bili = toNetscape(cookies, BILI_ALLOW, BILI_KEYS);
  if (!yt.loggedIn && !bili.loggedIn) {
    const msg = '当前浏览器还没登录 YouTube 或 B站，请先在地址栏登录一次';
    await reportState({ ok: false, error: msg, at: Date.now() }, bridge);
    chrome.action.setBadgeText({ text: '!' });
    return { ok: false, error: msg, version: VERSION };
  }
  const sig = yt.text + '\n@@BILI@@\n' + bili.text;
  const count = yt.count + bili.count;
  // 内容完全相同且配对码没变时，不重复写盘（避免和 yt-dlp 读文件抢 IO）
  if (!force && sig === lastCookieSig && bridge.code === lastPushCode
      && Date.now() - lastPushAt < 60000) {
    const msg = '已同步 ' + count + ' 条登录态（无变化）';
    await reportState({ ok: true, error: msg, count: count, at: Date.now() }, bridge);
    chrome.action.setBadgeBackgroundColor({ color: '#16A34A' });
    chrome.action.setBadgeText({ text: '✓' });
    return { ok: true, error: msg, count: count, version: VERSION };
  }
  const r = await fetchJson('http://127.0.0.1:' + bridge.port + '/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'text/plain;charset=utf-8' },
    body: JSON.stringify({
      code: bridge.code, text: yt.text, bili_text: bili.text,
      browser: browserName(), version: VERSION
    })
  }, 3000);
  const ok = r.ok && r.data && r.data.ok;
  const msg = ok ? ('已同步 ' + count + ' 条登录态（YouTube ' + yt.count + ' / B站 ' + bili.count + '）')
                 : ((r.data && r.data.error) || '同步失败');
  if (ok) {
    lastCookieSig = sig;
    lastPushCode = bridge.code;
    lastPushAt = Date.now();
  }
  await reportState({ ok, error: ok ? '' : msg, count: count, port: bridge.port, at: Date.now() }, bridge);
  chrome.action.setBadgeBackgroundColor({ color: ok ? '#16A34A' : '#DC2626' });
  chrome.action.setBadgeText({ text: ok ? '✓' : '!' });
  return { ok, error: msg, count: count, version: VERSION };
}

async function sync(manual, force) {
  if (syncing) return { ok: false, error: '同步进行中，稍后自动重试', version: VERSION };
  syncing = true;
  try {
    return await doSync(!!manual, !!force);
  } catch (e) {
    const msg = String(e && e.message || e).slice(0, 120);
    await reportState({ ok: false, error: msg, at: Date.now() });
    chrome.action.setBadgeText({ text: '!' });
    return { ok: false, error: msg, version: VERSION };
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
  const payload = Object.assign({ version: VERSION }, obj);
  await saveState(payload);
  try {
    const b = bridge || await findBridge();
    if (!b) return;
    await fetchJson('http://127.0.0.1:' + b.port + '/ext-state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        code: b.code,
        ok: !!obj.ok,
        error: obj.error || '',
        browser: browserName(),
        count: obj.count || 0,
        version: VERSION
      })
    }, 1200);
  } catch (e) { /* 回报失败不影响扩展本地状态 */ }
}

function schedule() {
  try {
    chrome.alarms.create('yb-sync', { periodInMinutes: 0.5 });   // 每 30 秒
    chrome.alarms.create('yb-boot', { when: Date.now() + 3000 });
  } catch (e) {
    // 个别老版本浏览器把 alarms 最小周期限制为 1 分钟，降级即可
    try { chrome.alarms.create('yb-sync', { periodInMinutes: 1 }); } catch (e2) {}
  }
}

chrome.runtime.onInstalled.addListener(() => { sync(false, true); schedule(); });
chrome.runtime.onStartup.addListener(() => { sync(false, true); schedule(); });
chrome.alarms.onAlarm.addListener(() => sync(false, false));
chrome.cookies.onChanged.addListener(info => {
  const d = String((info && info.cookie && info.cookie.domain) || '').toLowerCase();
  if (!ALLOW.some(suf => d === suf || d.endsWith('.' + suf))) return;
  if (changeTimer) clearTimeout(changeTimer);
  changeTimer = setTimeout(() => { changeTimer = null; sync(false, true); }, 1200);
});
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.type === 'yb-sync-now') {
    sync(true, true).then(reply, () => reply({ ok: false, error: '同步异常', version: VERSION }));
    return true;
  }
  if (msg && msg.type === 'yb-state') {
    readState().then(reply, () => reply({ ok: false, error: '读取状态失败', version: VERSION }));
    return true;
  }
});
try { schedule(); } catch (e) {}
