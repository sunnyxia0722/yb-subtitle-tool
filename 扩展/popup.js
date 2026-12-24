const el = document.getElementById('state');
const btn = document.getElementById('sync');

function render(st) {
  if (st.ok) {
    const t = st.at ? new Date(st.at).toLocaleTimeString('zh-CN') : '';
    el.className = 'state ok';
    el.textContent = '✓ ' + (st.error || '已同步 ' + (st.count || 0) + ' 条登录态') + '（' + t + '）';
  } else {
    el.className = 'state bad';
    el.textContent = '! ' + (st.error || '尚未同步');
  }
}

function refresh() {
  chrome.runtime.sendMessage({ type: 'yb-state' }, render);
}

btn.addEventListener('click', () => {
  btn.disabled = true;
  btn.textContent = '同步中…';
  chrome.runtime.sendMessage({ type: 'yb-sync-now' }, st => {
    render(st);
    btn.disabled = false;
    btn.textContent = '立即同步一次';
  });
});

refresh();
