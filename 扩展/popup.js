const el = document.getElementById('state');
const btn = document.getElementById('sync');

function render(st) {
  if (!st || typeof st !== 'object') {
    el.className = 'state bad';
    el.textContent = '! 扩展后台未响应，请在扩展页点「重新加载」';
    return;
  }
  if (st.ok) {
    const t = st.at ? new Date(st.at).toLocaleTimeString('zh-CN') : '';
    el.className = 'state ok';
    el.textContent = '✓ ' + (st.error || '已同步 ' + (st.count || 0) + ' 条登录态') + (t ? '（' + t + '）' : '');
  } else {
    el.className = 'state bad';
    el.textContent = '! ' + (st.error || '尚未同步');
  }
}

/* 带超时与 lastError 检查：旧版扩展或后台崩溃时不会永远停在「同步中…」 */
function send(msg, timeoutMs) {
  return new Promise(resolve => {
    let done = false;
    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      resolve({ ok: false, error: '扩展后台无响应，请在扩展页点「重新加载」后重试' });
    }, timeoutMs || 7000);
    try {
      chrome.runtime.sendMessage(msg, st => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
        if (err) resolve({ ok: false, error: '扩展后台异常：' + err + '（请点「重新加载」）' });
        else resolve(st);
      });
    } catch (e) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve({ ok: false, error: '扩展后台异常：' + String(e && e.message || e) });
    }
  });
}

function refresh() {
  send({ type: 'yb-state' }, 4000).then(render);
}

btn.addEventListener('click', () => {
  btn.disabled = true;
  btn.textContent = '同步中…';
  send({ type: 'yb-sync-now' }, 8000).then(st => {
    render(st);
    btn.disabled = false;
    btn.textContent = '立即同步一次';
  });
});

refresh();
