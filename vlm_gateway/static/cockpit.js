const probeLabels = {
  running: "验证中", ok: "调用成功", plan_limit: "已达套餐限额", temporary: "暂时无法验证",
  rate_limit: "请求受限", permission: "无模型权限", authentication: "需重新授权",
  skip: "当前无需验证或尚在冷却", superseded: "账号状态已变化，结果已忽略", busy: "已有验证在进行"
};
function syncButtons(u) {
  if (u.manualOnly) return btn("quota", u.name, "记录额度");
  if (u.cockpit) return (!u.cockpit.next ? '<button disabled>同步中…</button>' : btn("cockpit-refresh", u.name, "立即同步")) +
    (u.canProbe ? btn("cockpit-probe", u.name, "验证 API") : "") +
    btn("cockpit-off", u.name, "关闭同步", "link");
  return (u.signed ? btn("cockpit-on", u.name, "开启 Cockpit 同步") : "") +
    btn("quota", u.name, "记录额度");
}

async function syncAction(type, name) {
  try {
    if (type === "cockpit-probe") {
      if (!confirm("将使用备用账号 " + name + " 发送一次真实模型请求，消耗该账号的套餐额度。继续吗？")) return;
      notice("正在验证 " + name);
      const result = await api(type, {name});
      notice(probeLabels[result.status] || "验证结束");
      await refresh();
      return;
    }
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
  const f = u.forecast, p = u.probe;
  const sources = {week:"每周窗口", week_sample:"周额度采样", sample:"额度采样", cockpit:"同步端",
    verified:"上次验证", limit:"上次触限", switch:"切换时间", recheck:"延迟复查"};
  const forecast = f ? "<small>" + (f.source === "recheck" ? "预计复查" : "预计重置") +
    " · " + date(f.at) + "（" + sources[f.source] + "）" + (f.at <= now ? " · 已到期，待确认" : "") + "</small>" : "";
  const probe = p ? "<small>最近验证 · " + esc(p.model) + " · " + date(p.at) + " · " +
    (probeLabels[p.status] || "未知") + (p.tokens == null ? "" : " · " + fmt(p.tokens) + " Token") + "</small>" : "";
  return bars + forecast + probe + "<p>Cockpit Tools" + (q ? " · " + date(q.at) : "") +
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
  $("autoProbe").disabled = $("probeModel").disabled = manual;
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
      const candidate = st.best_candidate;
      $("bestCandidate").textContent = candidate
        ? candidate.verified_at ? candidate.name + " · 接口已验证" :
          candidate.name + "（周 " + candidate.week + "% / 5h " + candidate.short + "%）"
        : st.pending ? st.pending.name + " · 预计 " + prefDate(st.pending.at) : "暂无可用账号";
    }
    $("lastSample").textContent = prefDate(s.last);
    $("dueAt").textContent = !active ? "手动记录" : !s.count ? "—" : !s.online ? "等待连接" :
      s.started ? "正在查询 · "+Math.max(0,Math.floor(Date.now()/1000-s.started))+" 秒" : !s.prefs.auto && s.due ? "已暂停" : s.due <= Date.now()/1000 ? "等待刷新" : prefDate(s.due);
    $("syncNow").disabled = !active || !s.online || !s.count || (s.count===1 && !s.due);
    if (reset || !edited) {
      $("source").value = s.prefs.source;
      $("auto").checked = s.prefs.auto;
      if ($("autoSwitch")) $("autoSwitch").checked = !!s.prefs.auto_switch;
      $("autoProbe").checked = s.prefs.auto_probe;
      $("probeModel").value = s.prefs.probe_model;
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
$("probeModel").oninput = $("settings").onchange = () => { edited = true; $("saveNote").textContent = "尚未保存"; controls(); };
$("reloadPrefs").onclick = () => { $("saveNote").textContent = ""; loadPrefs(true); };
$("savePrefs").onclick = async () => {
  const model = $("probeModel").value.trim();
  if ($("autoProbe").checked && !model) return notice("请先填写验证模型标识");
  const p = {auto_probe:$("autoProbe").checked, probe_model:model, source:$("source").value, auto:$("auto").checked, auto_switch:$("autoSwitch") ? $("autoSwitch").checked : false, minutes:Number($("minutes").value)};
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
