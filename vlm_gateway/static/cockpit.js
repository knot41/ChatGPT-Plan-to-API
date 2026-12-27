function syncButtons(u) {
  if (u.manualOnly) return btn("quota", u.name, "记录额度");
  if (u.cockpit) return btn("cockpit-refresh", u.name, "立即同步") +
    btn("cockpit-off", u.name, "关闭同步", "link");
  return (u.signed ? btn("cockpit-on", u.name, "开启 Cockpit 同步") : "") +
    btn("quota", u.name, "记录额度");
}

async function syncAction(type, name) {
  try {
    await api(type, {name});
    await refresh();
    notice(type === "cockpit-off" ? "已关闭同步，恢复手动记录" : "已请求同步，请保持同步程序运行");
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
    ? "等待 Cockpit 同步程序连接"
    : !c.next ? "等待刷新" : messages[c.error] || (c.auto ? "" : "自动同步已暂停");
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
  const pending = state.accounts.some(u => u.cockpit && !u.cockpit.next);
  if ((pending && !$("home").hidden) || (!$("users").hidden && state.accounts.some(u => u.cockpit))) refresh();
}, 10000);
let prefsReady = false, edited = false, prefSeq = 0;
const prefDate = t => t ? new Date(t * 1000).toLocaleString() : "—";
function controls() {
  const manual = $("source").value === "manual";
  $("auto").disabled = manual;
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
    $("lastSample").textContent = prefDate(s.last);
    $("dueAt").textContent = !active ? "手动记录" : !s.count ? "—" : !s.online ? "等待连接" :
      !s.prefs.auto && s.due ? "已暂停" : s.due <= Date.now()/1000 ? "等待刷新" : prefDate(s.due);
    $("syncNow").disabled = !active || !s.online || !s.count;
    if (reset || !edited) {
      $("source").value = s.prefs.source;
      $("auto").checked = s.prefs.auto;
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
  const p = {source:$("source").value, auto:$("auto").checked, minutes:Number($("minutes").value)};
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
setInterval(() => {if (!$("settings").hidden && !document.hidden) loadPrefs();},5000);


});
