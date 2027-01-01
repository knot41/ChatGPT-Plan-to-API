const el = id => document.getElementById(id);
const fields = ["startup","hidden","reconnect"];
let dirty=false;
async function refresh(){
  try {
    const res=await fetch("/state");
    const s=await res.json();
    const active=s.phase==="online", paused=s.phase==="paused";
    el("snapshot").hidden=active || !s.summary;
    if (!active && s.summary) {
      const labels={saved:"凭据已保存",signed_out:"已注销",oauth:"需重新授权",limit:"触限",renew:"待续期",ready:"已恢复",verified:"已验证",stale:"待同步",empty:"额度耗尽",sync_error:"同步异常",checking:"验证中"};
      el("summary").replaceChildren("采样于 "+new Date(s.summary.at*1000).toLocaleString(),
        ...s.summary.accounts.map(a=>{
          const p=document.createElement("p");
          p.textContent=[a.name,labels[a.health]||a.health,a.calls+" 次",a.tokens+" Token"].join(" · ");
          return p;
        }));
    }
    el("phase").textContent=({online:"控制台已连接",paused:"连接已暂停",waiting:"等待重新连接",connecting:"正在连接控制台",offline:"控制台未连接"})[s.phase];
    el("hint").textContent=active?"关闭此页面不会中断连接。":paused?"已停止尝试连接。点击恢复后立即重试。":
      s.phase==="waiting"?"连续失败 "+s.attempts+" 次，约 "+Math.max(0,s.due-s.now)+" 秒后重试。网络地址变化时会提前尝试。":
      s.phase==="offline"?"自动重试已关闭，可手动重连。":"正在检查网络和控制台服务…";
    el("last").textContent="最近连接成功　"+(s.last?new Date(s.last*1000).toLocaleString():"本次运行暂无记录");
    el("open").href="http://127.0.0.1:"+s.port+"/";
    el("open").hidden=!active;
    el("retry").hidden=active || s.phase==="connecting";
    el("retry").textContent=paused?"恢复连接":"立即重连";
    el("pause").hidden=paused;
    if(!dirty) for(const k of fields) el(k).checked=s[k];
    el("hidden").disabled=!el("startup").checked;
  } catch {
    el("phase").textContent="本地程序未运行";
    el("hint").textContent="请重新启动 Windows 连接程序，再刷新本页。";
    el("open").hidden=true;
  }
}
for(const k of fields) el(k).onchange=()=>{
  dirty=true;
  el("hidden").disabled=!el("startup").checked;
  el("save").disabled=false;
  el("notice").textContent="尚未保存";
};
async function send(path,data){
  try {
    const r=await fetch("/"+path,{method:"POST",headers:{"X-Plan-Panel":"1","Content-Type":"application/json"},body:JSON.stringify(data)});
    if(!r.ok) throw Error();
    if(path==="settings"){
      dirty=false;el("save").disabled=true;el("notice").textContent="设置已保存";
    }
    await refresh();
  }catch{el("notice").textContent="操作失败，请检查本地程序";}
}
el("save").onclick=()=>send("settings",Object.fromEntries(fields.map(k=>[k,el(k).checked])));
el("pause").onclick=()=>send("pause");
el("retry").onclick=()=>send("retry");
refresh();
setInterval(refresh,2000);
