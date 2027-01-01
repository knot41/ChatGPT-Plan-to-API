"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) =>
  String(s).replace(/[&<>"']/g, (x) => "&#" + x.charCodeAt(0) + ";");
const fmt = (n) => (n == null ? "—" : n.toLocaleString("en-US"));
let state = { accounts: [], rows: [] },
  rows = [],
  pictures = [],
  timer,
  latest = 0,
  modelSeq = 0;
function notice(t) {
  clearTimeout(timer);
  $("toast").textContent = t;
  $("toast").hidden = false;
  timer = setTimeout(() => ($("toast").hidden = true), 4800);
}
async function api(action, data = {}) {
  const r = await fetch("/api/" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-VLM": "1" },
    body: JSON.stringify(data),
  });
  if (!r.headers.get("content-type")?.includes("application/json"))
    throw Error("请求未完成，请检查本地服务或图片大小。");
  const v = await r.json();
  if (!r.ok) throw Error(v.error);
  return v;
}
function terrain() {
  const coords = (i, j) => {
    const x = i * 12 + j * 4,
      y = j * 5.7;
    const bump = (a, b, w, h) =>
      Math.exp(-(((x - a) / w) ** 2 + ((y - b) / h) ** 2));
    return [
      x,
      90 +
        y -
        86 * bump(396, 41, 80, 48) -
        45 * bump(215, 72, 85, 50) -
        51 * bump(555, 85, 85, 60) +
        8 * Math.cos(x / 47 + y / 56),
    ];
  };
  let art = "";
  const line = (pts) =>
    '<polyline fill="none" stroke="#398361" stroke-opacity=".32" stroke-width=".7" points="' +
    pts.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ") +
    '"/>';
  for (let j = 0; j < 30; j++)
    art += line(Array.from({ length: 61 }, (_, k) => coords(k - 10, j)));
  for (let i = -10; i < 51; i++)
    art += line(Array.from({ length: 30 }, (_, k) => coords(i, k)));
  const route = [
    [110, 143],
    [217, 95],
    [304, 127],
    [396, 42],
    [502, 92],
  ];
  art +=
    '<polyline fill="none" stroke="#147157" stroke-width="2" stroke-dasharray="5 4" points="' +
    route.join(" ") +
    '"/>';
  for (const [x, y] of route)
    art +=
      '<circle cx="' +
      x +
      '" cy="' +
      y +
      '" r="10" fill="#148366" opacity=".13"/><circle cx="' +
      x +
      '" cy="' +
      y +
      '" r="5" stroke="#fff" stroke-width="2" fill="#0a6b52"/>';
  $("land").innerHTML = art;
}
function options(id, items, value) {
  $(id).replaceChildren(...items.map(([v, label]) => new Option(label, v)));
  if (items.some(([v]) => v === value)) $(id).value = value;
}
const cardOrder = setupCardOrder();
async function refresh() {
  if (cardOrder.busy()) return;
  const seq = ++latest;
  try {
    const data = await api("status", {
      days: Number($("period").value) || null,
    });
    if (seq !== latest || cardOrder.busy()) return;
    state = data;
    $("online").className = "status";
    $("online").textContent = "本地服务在线";
    const current = data.accounts.find((u) => u.name === data.active);
    $("current").textContent = current?.name || "尚未选择账号";
    $("subtitle").textContent =
      current?.email || "通过官方授权，用 ChatGPT 订阅额度调用 Responses API。";
    $("first").textContent = data.accounts.length ? "切换账号" : "＋ 添加账号";
    const names = data.accounts.map((u) => [u.name, u.name]);
    options("scope", [["", "全部账号"], ...names], $("scope").value);
    const who = $("who").value;
    options(
      "who",
      data.accounts.filter((u) => u.signed).map((u) => [u.name, u.name]),
      who || data.active,
    );
    if (who !== $("who").value && !$("test").hidden) loadModels();
    render();
  } catch (e) {
    $("online").className = "status off";
    $("online").textContent = "连接异常";
    notice(e.message);
  }
}
const sum = (rs, k) => rs.reduce((n, r) => n + (r[k] || 0), 0);
function quotaButtons(u) {
  return $("settings") ? syncButtons(u) : btn("quota", u.name, "记录额度");
}
function quota(u) {
  return $("settings") && u.cockpit ? syncQuota(u) : manualQuota(u);
}
function manualQuota(u) {
  const q = u.quota;
  return (
    [
      ["5 小时剩余", q?.short],
      ["每周剩余", q?.week],
    ]
      .map(
        ([label, v]) =>
          '<div class="q"><div class="bar">' +
          label +
          "<strong>" +
          (v == null ? "未记录" : v + "%") +
          '</strong></div><div class="track"><div style="width:' +
          (v || 0) +
          '%"></div></div></div>',
      )
      .join("") +
    "<p>" +
    (q
      ? "手动记录 · " + new Date(q.at * 1000).toLocaleString()
      : "需在官方页面查看后手动记录。") +
    "</p>"
  );
}
function btn(action, name, label, cls = "") {
  return (
    '<button data-action="' +
    action +
    '" data-name="' +
    esc(name) +
    '" class="' +
    cls +
    '">' +
    label +
    "</button>"
  );
}
const official =
  '<a href="https://chatgpt.com/codex/settings/usage" target="_blank" rel="noopener noreferrer">官方用量 ↗</a>';
function render() {
  const alias = $("scope").value;
  const scoped = state.rows.filter((r) => !alias || alias === r.account);
  const models = [...new Set(scoped.map((r) => r.model))].sort();
  options("modelFilter", [["", "全部模型"], ...models.map((m) => [m, m])], $("modelFilter").value);
  const model = $("modelFilter").value;
  const filter = (r) => (!alias || alias === r.account) && (!model || model === r.model);
  rows = state.rows.filter(filter);
  const stamp = (t) => new Date(t * 1000).toLocaleString();
  const notes = [state.backup ? "今日账本已备份" : "账本备份失败，请检查磁盘与权限"];
  if (state.pricing === "invalid") notes.push("费率配置无效，请检查 prices.json");
  if (state.pricing === "on") {
    const priced = rows.filter((r) => r.estimated_usd != null);
    notes.push("按本地费率估算 " + (priced.length ? "$" + sum(priced, "estimated_usd").toFixed(6) : "—")
      + "（覆盖 " + fmt(sum(priced, "calls")) + " 次调用，仅供参考）");
  }
  $("ledgerInfo").textContent = notes.join(" · ");
  const { recent, change, autoSwitch } = state;
  const activity = [];
  if (recent) activity.push(`最近调用 · ${recent.account} / ${recent.model} · ${recent.ok ? "成功" : "失败"} · ${stamp(recent.at)}`);
  if (change) {
    const kind = { login: "授权", manual: "手动", auto: "自动" }[change.kind];
    activity.push(`最近切换 · ${change.previous} → ${change.current}（${kind}）· ${stamp(change.at)}`);
  }
  if (autoSwitch?.enabled) activity.push("备用账号 · " + (autoSwitch.best_candidate?.name || (autoSwitch.pending ? autoSwitch.pending.name + " · 预计 " + stamp(autoSwitch.pending.at) + " 重置" : "暂无可用候选")));
  $("activity").textContent = activity.join("　｜　");
  const health = { checking: "正在验证接口", verified: "接口已验证 · 余额未知", saved: "凭据已保存", signed_out: "已注销", oauth: "授权异常，请重新授权",
    limit: "上次请求遇到套餐限额", ready: "额度快照已恢复", renew: "下次请求时刷新凭据",
    stale: "额度快照待更新", sync_error: "额度同步失败", empty: "快照显示额度已用尽" };
  const calls = sum(rows, "calls"),
    missing = sum(rows, "unmetered");
  const val = (k) =>
    rows.length && rows.every((r) => r[k] == null) ? "—" : fmt(sum(rows, k));
  $("metrics").innerHTML = [
    ["总 Token", val("total"), "未计量 " + fmt(missing) + " 次"],
    ["输入 Token", val("input"), "其中缓存 " + val("cached")],
    ["输出 Token", val("output"), "其中推理 " + val("reasoning")],
    ["模型调用", fmt(calls), "失败 " + fmt(sum(rows, "failed")) + " 次"],
  ]
    .map(
      ([a, b, c]) =>
        '<article><span class="muted">' +
        a +
        '</span><b class="num">' +
        b +
        "</b><small>" +
        c +
        "</small></article>",
    )
    .join("");
  const u = state.accounts.find((v) => v.name === (alias || state.active));
  $("quota").innerHTML = u
    ? "<strong>" +
      esc(u.name) +
      "</strong>" +
      quota(u) +
      '<div class="bar">' +
      quotaButtons(u) +
      official +
      "</div>"
    : '<div class="blank">选择账号后可记录套餐剩余额度。</div>' + official;
  cardOrder.paint(state.accounts, state.cardOrder, (users) =>
    users
      .map((v) => {
        const active = v.name === state.active;
        const stats = state.rows.filter((r) => r.account === v.name);
        return (
          '<article data-account="' + esc(v.name) + '"><div class="bar"><h3>' +
          (state.accounts.length > 1 ? '<button type="button" class="grip" title="拖动排序或用方向键移动" aria-label="调整 ' +
            esc(v.name) + ' 的显示顺序" aria-describedby="orderHint">⠿</button>' : "") +
          esc(v.name) +
          '</h3><span class="badge">' +
          (active ? "当前默认 · " : "") + health[v.health] +
          "</span></div><p>" +
          esc(v.email) +
          '</p><div class="bar">' +
          esc($("period").selectedOptions[0].text) +
          " · " +
          fmt(sum(stats, "calls")) +
          " 次<strong>" +
          fmt(sum(stats, "total")) +
          " Token</strong></div>" +
          quota(v) +
          ($("settings") ? checkDetails(v) : "") +
          '<div class="row">' +
          (!active && v.signed
            ? btn("switch", v.name, "设为默认", "primary")
            : "") +
          quotaButtons(v) +
          btn("login", v.name, "重新授权") +
          (v.signed ? btn("logout", v.name, "注销", "link") : "") +
          "</div></article>"
        );
      })
      .join("") ||
    '<article class="blank">还没有授权记录。点击「添加账号」开始。</article>');
  const headers = [
    "账号",
    "模型",
    "调用",
    "失败",
    "未计量",
    "输入",
    "缓存",
    "输出",
    "推理",
    "总计",
    "平均 ms",
  ];
  if (state.pricing === "on") headers.push("估算 USD");
  $("table").innerHTML = rows.length
    ? "<table><thead><tr>" +
      headers.map((h) => "<th>" + h + "</th>").join("") +
      "</tr></thead><tbody>" +
      rows
        .map(
          (r) =>
            "<tr>" +
            Object.entries(r)
              .map(([key, v]) => "<td>" + esc(key === "estimated_usd" && v != null ? v.toFixed(6) : fmt(v)) + "</td>")
              .join("") +
            "</tr>",
        )
        .join("") +
      "</tbody></table>"
    : '<div class="blank">所选时段内暂无模型调用</div>';
  const { count: n, end, step, start } = state.window;
  const hourly = step === 3600;
  const points = state.points.filter(filter);
  const data = Array.from({ length: n }, (_, j) => {
    const k = n - j - 1,
      rs = points.filter((p) => p.bucket === k),
      d = new Date((end - k * step) * 1000);
    return [
      hourly ? d.getHours() + ":00" : d.getMonth() + 1 + "/" + d.getDate(),
      sum(rs, "i"),
      sum(rs, "o"),
      stamp(Math.max(start, end - (k + 1) * step)) + " – " + stamp(end - k * step),
      rs,
    ];
  });
  const max = Math.max(1, ...data.map(([, i, o]) => i + o));
  $("chart").previousElementSibling.querySelector("h3").textContent =
    "Token 趋势" + (step > 86400 ? " · 每 " + step / 86400 + " 天" : "");
  $("chart").innerHTML =
    data
      .map(
        ([d, i, o, interval, rs], j) =>
          '<div class="col" title="' +
          esc(interval) +
          " · 输入 " +
          fmt(i) +
          " / 输出 " +
          fmt(o) +
          " · " + fmt(sum(rs, "n")) + " 次" +
          esc(rs.map((r) => "\n" + r.account + " / " + r.model + " · 输入 " + fmt(r.i) + " / 输出 " + fmt(r.o)).join("")) +
          '"><div class="out" style="height:' +
          (100 * o) / max +
          '%"></div><div class="in" style="height:' +
          (100 * i) / max +
          '%"></div><span>' +
          (n === 7 || j % Math.ceil(n / 6) === 0 ? d : "") +
          "</span></div>",
      )
      .join("") +
    (!points.length
      ? '<div class="blank">暂无调用记录，运行一次测试后可查看趋势</div>'
      : "");
  $("download").disabled = !rows.length;
}
function tab(id) {
  if (id === "settings") loadPrefs();
  for (const sec of document.querySelectorAll("main section"))
    sec.hidden = sec.id !== id;
  for (const b of document.querySelectorAll("nav button"))
    b.classList.toggle("active", b.dataset.tab === id);
  if (id === "test") { loadModels(); if ($("settings")) scheduled(); }
}
function modal(title, html) {
  $("title").textContent = title;
  $("fields").innerHTML = html + '<p id="error" role="alert"></p>';
  if (!$("modal").open) $("modal").showModal();
}
let pending = null;
function discard(p) {
  if (!p || pending !== p) return;
  pending = null;
  if (p.job) {
    fetch("/api/cancel", {
      method: "POST", keepalive: true,
      headers: {"Content-Type":"application/json","X-VLM":"1"},
      body: JSON.stringify({job:p.job})
    }).catch(()=>{});
  }
  try { p.popup?.close(); } catch {}
}
window.addEventListener("pagehide", () => discard(pending));
$("modal").addEventListener("close", () => {
  if (!$("modal").open) discard(pending);
});
function login(name = "") {
  if (pending) return;
  modal(name ? "重新授权" : "添加 ChatGPT 账号",
    '<label>账号别名<input id="alias" maxlength="48" placeholder="例如 main" value="'+esc(name)+'" '+(name?'readonly':'')+'></label>'+
    '<p>不同别名可在多个窗口并行授权。使用相同别名重新开始会取消之前未完成的授权。</p>'+
    '<p>凭据将保存在运行控制台的系统账号下。若多人共用此系统账号，请勿授权。</p>'+
    '<button id="start" class="primary">继续使用 ChatGPT ↗</button>');
  $("start").onclick = async () => {
    const alias=$("alias").value.trim();
    if (!/^[a-zA-Z0-9_-]{1,48}$/.test(alias) || (!name && state.accounts.some(v=>v.name===alias))) {
      $("error").textContent="别名无效或已存在。";return;
    }
    const p={popup:window.open("about:blank","_blank")};
    pending=p;
    if(p.popup) p.popup.opener=null;
    $("start").disabled=true;
    try {
      const {job}=await api("login",{name:alias});
      if(pending!==p){await api("cancel",{job});return;}
      p.job=job;
      while(pending===p) {
        const result=await api("poll",{job});
        if(pending!==p)return;
        if(result.state==="done"){
          pending=null;
          $("modal").close();
          await refresh();
          notice(alias+" 授权成功");return;
        }
        if(result.state==="processing"){
          $("fields").textContent="已收到回调，正在验证账号…";
        } else if(result.state==="waiting"){
          if(!p.started){
            p.started=true;
            modal("等待授权 · "+alias,
              '<p>请在 5 分钟内完成授权。关闭此对话框将取消本次请求。</p>'+
              '<a id="again" target="_blank" rel="noopener noreferrer" href="'+esc(result.url)+'">重新打开授权页 ↗</a><br>'+
              '<button class="primary" id="abortLogin">取消授权</button>');
            $("abortLogin").onclick=()=>$("modal").close();
            $("again").onclick=()=>{p.manual=true;};
            if(p.popup&&!p.popup.closed)p.popup.location.replace(result.url);
          }
          if(!p.manual && p.popup?.closed && document.hasFocus()){
            p.closedAt ??= Date.now();
            if(Date.now()-p.closedAt>4000) throw Error("授权窗口已关闭，本次等待已取消。");
          } else p.closedAt=null;
        } else {
          throw Error(({replaced:"同一别名已在其他窗口重新开始，本次链接已失效。",
            cancelled:"本次授权已取消。",expired:"本次授权已过期，请重新开始。",
            denied:"未同意授权，已结束本次等待。"})[result.state] || "授权未完成或账号不匹配，请重试。");
        }
        await new Promise(r=>setTimeout(r,1200));
      }
    }catch(e){
      if(pending!==p)return;
      discard(p);$("modal").close();notice(e.message);
    }
  };
}

async function action(type, name) {
  if ($("settings") && type.startsWith("cockpit-")) return syncAction(type, name);
  if (type === "login") return login(name);
  if (type === "quota") {
    const q = state.accounts.find((v) => v.name === name).quota;
    modal(
      "记录剩余额度 · " + name,
      "<p>请确认官方页面登录的是此账号。仅填写剩余百分比，留空将清除对应记录。</p>" +
        official +
        '<label>5 小时剩余 (%)<input id="short" type="number" min="0" max="100" value="' +
        (q?.short ?? "") +
        '"></label><label>每周剩余 (%)<input id="week" type="number" min="0" max="100" value="' +
        (q?.week ?? "") +
        '"></label><button class="primary" id="save">保存记录</button>',
    );
    $("save").onclick = async () => {
      const read = (id) => ($(id).value === "" ? null : Number($(id).value));
      if (!["short", "week"].every((id) => $(id).reportValidity())) return;
      try {
        await api("quota", { name, short: read("short"), week: read("week") });
        $("modal").close();
        await refresh();
      } catch (e) {
        $("error").textContent = e.message;
      }
    };
    return;
  }
  if (
    type === "logout" &&
    !confirm("注销 " + name + " 的会话并清除本地令牌？将保留统计和注册记录。")
  )
    return;
  try {
    const r = await api(type, { name });
    await refresh();
    notice(
      type === "switch"
        ? "默认账号已切换"
        : r.confirmed
          ? "已注销"
          : "本机已注销，远端撤销未确认。",
    );
  } catch (e) {
    notice(e.message);
  }
}
async function loadModels() {
  const seq = ++modelSeq,
    name = $("who").value;
  options("model", [["", name ? "正在获取模型…" : "请先添加账号"]]);
  if (!name) return;
  try {
    const r = await api("models", { name });
    if (seq !== modelSeq) return;
    options(
      "model",
      r.models.length ? r.models.map((m) => [m, m]) : [["", "无可用模型"]],
    );
  } catch (e) {
    if (seq === modelSeq) {
      options("model", [["", "获取失败"]]);
      notice(e.message);
    }
  }
}
function preview() {
  $("preview").replaceChildren();
  pictures.forEach((f, i) => {
    const b = document.createElement("button"),
      img = new Image();
    img.src = f.src;
    img.alt = f.name;
    b.title = "移除 " + f.name;
    b.append(img, "图 " + (i + 1) + " ×");
    b.onclick = () => {
      pictures.splice(i, 1);
      preview();
    };
    $("preview").append(b);
  });
}
async function add(files) {
  for (const f of files) {
    if (
      !["image/jpeg", "image/png", "image/webp"].includes(f.type) ||
      pictures.length >= 8 ||
      sum(pictures, "size") + f.size > 20971520
    ) {
      notice("仅支持 PNG、JPEG、WebP，最多 8 张，共 20 MB。");
      break;
    }
    const src = await new Promise((ok, fail) => {
      const reader = new FileReader();
      reader.onload = () => ok(reader.result);
      reader.onerror = fail;
      reader.readAsDataURL(f);
    });
    pictures.push({ name: f.name, size: f.size, src });
    preview();
  }
}
$("files").onchange = (e) => {
  add([...e.target.files]);
  e.target.value = "";
};
$("drop").ondragover = (e) => e.preventDefault();
$("drop").ondrop = (e) => {
  e.preventDefault();
  add([...e.dataTransfer.files]);
};
$("run").onclick = async () => {
  const name = $("who").value,
    model = $("model").value,
    prompt = $("prompt").value.trim();
  if (!name || !model || !prompt)
    return notice("请选择账号、模型并填写提示词。");
  $("run").disabled = $("clear").disabled = $("copy").disabled = true;
  $("meta").textContent = name + " · " + model;
  $("answer").textContent = "正在等待模型回复…";
  try {
    const r = await api("ask", {
      name,
      model,
      prompt,
      images: pictures.map((p) => p.src.split(",")[1]),
    });
    $("answer").textContent = r.text || "模型未返回文本";
    $("copy").disabled = false;
    $("meta").textContent +=
      " · " +
      r.seconds +
      " s · 输入 " +
      fmt(r.usage.input_tokens) +
      " / 输出 " +
      fmt(r.usage.output_tokens) +
      " Token";
  } catch (e) {
    $("answer").textContent = e.message;
  } finally {
    $("run").disabled = $("clear").disabled = false;
    refresh();
  }
};
$("clear").onclick = () => {
  pictures = [];
  preview();
  $("prompt").value = "";
  $("meta").textContent = $("answer").textContent = "";
  $("copy").disabled = true;
};
$("copy").onclick = async () => {
  await navigator.clipboard.writeText($("answer").textContent);
  notice("已复制");
};
$("download").onclick = () => {
  const csv = [Object.keys(rows[0]), ...rows.map(Object.values)]
    .map((row) =>
      row
        .map(
          (v) =>
            '"' +
            String(v ?? "")
              .replace(/^[=+@-]/, "'$&")
              .replaceAll('"', '""') +
            '"',
        )
        .join(","),
    )
    .join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv" }));
  a.download = "vlm-usage.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$("who").onchange = $("reload").onclick = loadModels;
$("refresh").onclick = $("period").onchange = refresh;
$("scope").onchange = $("modelFilter").onchange = render;
$("first").onclick = () => (state.accounts.length ? tab("users") : login());
$("add").onclick = () => login();
$("close").onclick = () => $("modal").close();
document.onclick = (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const { tab: t, go, action: a, name } = b.dataset;
  if (t || go) tab(t || go);
  if (a) action(a, name);
};
terrain();
refresh();
setInterval(() => {
  if (!document.hidden && !$("modal").open && !$("home").hidden) refresh();
}, 30000);
