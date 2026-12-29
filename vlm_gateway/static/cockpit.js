function syncButtons(u) {
  if (u.manualOnly) return btn("quota", u.name, "记录额度");
  if (u.cockpit) return (!u.cockpit.next ? '<button disabled>同步中…</button>' : btn("cockpit-refresh", u.name, "立即同步")) +
    btn("cockpit-off", u.name, "关闭同步", "link");
  return (u.signed ? btn("cockpit-on", u.name, "开启 Cockpit 同步") : "") +
    btn("quota", u.name, "记录额度");
}

async function syncAction(type, name) {
  try {
    await api(type, {name});
    await refresh();
    notice(type === "cockpit-off" ? "已关闭同步，恢复手动记录" : "刷新已排队，完成后自动更新");
  } catch (e) { notice(e.message); }
}

function syncQuota(u) {
  const c = u.cockpit;
  if (!c) return manualQuota(u);
  const q = c.sample, now = Date.now() / 1000;
  const date = t => new Date(t * 1000).toLocaleString();
  const messages = {
    match: "未找到唯一匹配的 Cockpit 账号",
    cli: "Cockpit 读取失败，请检查 Windows 客户端",
    window: "额度窗口与 5 小时或每周周期不匹配"
  };
  const status = !c.seen || now - c.seen > 100
    ? "等待 同步程序连接"
    : c.started ? (now-c.started >= 95 ? "上次查询超时，等待重试" : "正在查询 Cockpit · 已用 " + Math.max(0,Math.floor(now-c.started)) + " 秒")
    : !c.next || (c.auto && c.next<=now) ? "已排队，等待同步端领取" : messages[c.error] || (c.auto ? "下次查询 " + date(c.next) : "自动同步已暂停");
  const bars = [["short", "5 小时"], ["week", "每周"]].map(([k, label]) => {
    const w = q?.[k], expired = w?.reset && w.reset <= now;
    const v = expired ? null : w?.value;
    return '<div class="q"><div class="bar">' + label + '剩余<strong>' +
      (expired ? "已到重置时间，待更新" : v == null ? "暂无数据" : v + "%") +
      '</strong></div><div class="track"><div style="width:' + (v ?? 0) +
      '%"></div></div>' + (w?.reset && !expired ? '<small>重置于 ' + date(w.reset) + '</small>' : '') + '</div>';
  }).join("");
  return bars + "<p>Cockpit Tools" + (q ? " · " + date(q.at) : "") +
    (q && (now - q.at > c.ttl || c.error || now - c.seen > 100) ? " · 历史快照" : "") +
    (status ? "<br>" + status : "") + "</p>";
}

setInterval(() => {
  if (document.hidden || $("modal").open) return;
  const pending = state.accounts.some(({cockpit:c}) => c && (!c.next || (c.auto && c.next <= Date.now()/1000)));
  if ((pending && (!$("home").hidden || !$("users").hidden)) ||
      (!$("users").hidden && Date.now() - lastUsersPoll >= 10000)) {
    lastUsersPoll = Date.now();
    refresh();
  }
}, 2000);
let lastUsersPoll = 0;

let prefsReady = false, edited = false, prefSeq = 0;
const prefDate = t => t ? new Date(t * 1000).toLocaleString() : "—";
function controls() {
  const manual = $("source").value === "manual";
  $("auto").disabled = manual;
  if ($("autoSwitch")) $("autoSwitch").disabled = manual;
  $("minutes").disabled = manual || !$("auto").checked;
  $("savePrefs").disabled = !prefsReady || !edited;
}
async function loadPrefs(reset=false) {
  const seq = ++prefSeq;
  try {
    const s = await api("cockpit-settings");
    if (seq !== prefSeq) return;
    const active = s.prefs.source === "cockpit";
    $("bridge").textContent = s.online ? "在线" : "未连接";
    $("enrolled").textContent = s.count+" 个账号"+(s.errors ? " · "+s.errors+" 个异常" : "");
    if ($("autoSwitchState") && s.auto_switch) {
      const st = s.auto_switch;
      $("autoSwitchState").textContent = !st.enabled ? "已关闭" : st.state === "reauthorize" ? "需重新授权" : st.state === "waiting_recovery" ? "暂无可用候选" : "已开启";
      $("bestCandidate").textContent = st.best_candidate
        ? `${st.best_candidate.name}（周 ${st.best_candidate.week}% / 5h ${st.best_candidate.short}%）`
        : "暂无可用账号";
    }
    $("lastSample").textContent = prefDate(s.last);
    $("dueAt").textContent = !active ? "手动记录" : !s.count ? "—" : !s.online ? "等待连接" :
      s.started ? "正在查询 · "+Math.max(0,Math.floor(Date.now()/1000-s.started))+" 秒" : !s.prefs.auto && s.due ? "已暂停" : s.due <= Date.now()/1000 ? "等待刷新" : prefDate(s.due);
    $("syncNow").disabled = !active || !s.online || !s.count || (s.count===1 && !s.due);
    if (reset || !edited) {
      $("source").value = s.prefs.source;
      $("auto").checked = s.prefs.auto;
      if ($("autoSwitch")) $("autoSwitch").checked = !!s.prefs.auto_switch;
      $("minutes").value = s.prefs.minutes;
      edited = false;
    }
    prefsReady = true;
    controls();
  } catch {
    $("bridge").textContent = "连接中断";
    $("syncNow").disabled = true;
    prefsReady = false;
    controls();
  }
}
document.addEventListener("DOMContentLoaded", () => {
if (!$("settings")) return;
$("settings").onchange = () => { edited = true; $("saveNote").textContent = "尚未保存"; controls(); };
$("reloadPrefs").onclick = () => { $("saveNote").textContent = ""; loadPrefs(true); };
$("savePrefs").onclick = async () => {
  const p = {source:$("source").value, auto:$("auto").checked, auto_switch:$("autoSwitch") ? $("autoSwitch").checked : false, minutes:Number($("minutes").value)};
  try {
    $("savePrefs").disabled = true;
    await api("cockpit-save",p);
    $("saveNote").textContent = "同步设置已保存";
    await loadPrefs(true);
    await refresh();
  } catch(e) { notice(e.message); controls(); }
};
$("syncNow").onclick = async () => {
  try { await api("cockpit-now"); notice("已请求刷新所有已开启同步的账号"); await loadPrefs(); }
  catch(e) { notice(e.message); }
};
setInterval(() => {if (!$("settings").hidden && !document.hidden) loadPrefs();},2000);


});
