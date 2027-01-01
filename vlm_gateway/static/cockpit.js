const probeLabels = {
  pending:"等待执行", interrupted:"已中断", expired:"已过期", authorization:"授权已变化", cancelled:"已取消", other:"未完成", rejected:"需重新授权", refresh_400:"等待复查",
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
    if (type === "cockpit-session") {
      const r = await api(type, {name});
      notice(r.status === "ok" ? "授权有效" : probeLabels[r.status] || "检查结束");
      return refresh();
    }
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
  const sources = {api:"接口提示", first:"首次成功调用",week:"每周窗口", week_sample:"周额度采样", sample:"额度采样", cockpit:"同步端",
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
  $("windowProbe").disabled = manual || !$("autoProbe").checked;
  $("earlyReset").disabled = manual || !$("autoSwitch").checked;
  $("oauthMinutes").disabled = !$("oauthWatch").checked;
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
      $("earlyReset").checked = s.prefs.early_reset;
      $("oauthWatch").checked = s.prefs.oauth_watch;
      $("oauthMinutes").value = s.prefs.oauth_minutes;
      $("windowProbe").checked = s.prefs.window_probe;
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
  const p = {early_reset:$("earlyReset").checked, window_probe:$("windowProbe").checked, oauth_watch:$("oauthWatch").checked, oauth_minutes:Number($("oauthMinutes").value), auto_probe:$("autoProbe").checked, probe_model:model, source:$("source").value, auto:$("auto").checked, auto_switch:$("autoSwitch") ? $("autoSwitch").checked : false, minutes:Number($("minutes").value)};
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

function checkDetails(u) {
  if (!u.signed || !u.auth) return "";
  const auth = u.auth;
  const limit = u.limit;
  const events = [...auth.history.map(e => ({...e, model:"OAuth"})), ...u.history]
    .sort((a,b) => b.at-a.at).map(e => "<p>" + esc(prefDate(e.at)) + " · " + esc(e.model) +
      " · " + esc(probeLabels[e.status] || e.status) + (e.renewed ? " · 已续期" : "") +
      (e.tokens == null ? "" : " · " + fmt(e.tokens) + " Token") + "</p>").join("");
  const hint = limit ? "<p>触限 · " + esc(limit.model) + " · " + esc(prefDate(limit.at)) +
    " · " + esc(limit.code) + ((limit.reset_at || limit.retry_at) ?
    " · 接口提示 " + esc(prefDate(limit.reset_at || limit.retry_at)) : "") + "</p>" : "";
  return hint + "<details><summary>授权与验证记录</summary><p>访问令牌到期 " + prefDate(auth.expires) +
    " · 下次检查 " + prefDate(auth.next) + "</p>" +
    (u.health === "oauth" ? "" : btn("cockpit-session",u.name,"检查授权")) +
    (events || "<p>暂无检查记录</p>") + "</details>";
}

let jobSeq = 0;
async function scheduled(payload = {}) {
  const seq = ++jobSeq;
  try {
    const result = await api("cockpit-scheduled",payload);
    if (result.problem) return notice(result.problem);
    if (seq !== jobSeq) return;
    $("jobList").replaceChildren(...result.jobs.map(job => {
      const line = document.createElement("p");
      line.textContent = [prefDate(job.at), job.name, job.model, probeLabels[job.status] || job.status,
        job.tokens == null ? "" : fmt(job.tokens) + " Token"].filter(Boolean).join(" · ");
      if (job.status === "pending") {
        const cancel = document.createElement("button");
        cancel.textContent = "取消预约";
        cancel.onclick = () => scheduled({action:"cancel", id:job.id});
        line.append(" ",cancel);
      }
      return line;
    }));
    if (!result.jobs.length) $("jobList").textContent = "暂无预约";
  } catch(e) { notice(e.message); }
}
document.addEventListener("DOMContentLoaded", () => {
  if (!$("settings")) return;
  $("test").insertAdjacentHTML("beforeend", `<article style="margin-top:16px">
    <h3>预约一次模型测试</h3><p>使用上方账号和模型发送固定的简短文本请求，计入套餐用量。不会发送上方提示词或图片。请保持管理服务运行。</p>
    <div class="row"><input type="datetime-local" aria-label="本地执行时间" id="jobAt"><button id="book">添加预约</button></div>
    <div id="jobList"></div></article>`);
  $("book").onclick = () => {
    const name=$("who").value, model=$("model").value, at=Date.parse($("jobAt").value)/1000;
    if (!name || !model || !(at>Date.now()/1000)) return notice("请选择账号、模型和未来的执行时间");
    if (confirm("确认使用 " + name + " 在 " + prefDate(at) + " 调用 " + model + " 一次？将消耗套餐额度。"))
      scheduled({action:"add",name,model,at});
  };
  setInterval(() => { if (!document.hidden && !$("test").hidden) scheduled(); },5000);
});
