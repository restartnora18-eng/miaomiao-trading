(() => {
  const module = document.getElementById("strategy-manager");
  const form = document.getElementById("strategy-form");
  const status = document.getElementById("strategy-status");
  const results = document.getElementById("strategy-results");
  const log = document.getElementById("strategy-log");
  const button = form.querySelector("button[type=submit]");
  let timer, shown;
  const cell = (tag, text) => { const x = document.createElement(tag); x.textContent = text ?? "—"; return x; };
  function section(label, data, ft) {
    const wrap = document.createElement("section"); wrap.className = "panel";
    wrap.append(cell("h3", label));
    const stats = data.stats || {};
    const items = ft ? [
      ["收益率 %",stats.profit_total_pct],["最大回撤 %",stats.max_drawdown_account == null ? null : (stats.max_drawdown_account*100).toFixed(2)],
      ["夏普率",stats.sharpe],["胜率 %",stats.winrate == null ? null : (stats.winrate*100).toFixed(2)],["交易次数",stats.total_trades ?? stats.trades?.length]
    ] : [["收益率 %",stats.return_pct],["最大回撤 %",stats.drawdown_pct],["夏普率",stats.sharpe],["胜率 %",stats.win_rate],["交易次数",stats.trades]];
    const summary = document.createElement("div"); summary.className = "metrics";
    for (const [key,value] of items) {const box = document.createElement("div");box.className="metric";box.append(cell("div",key),cell("strong",value));summary.append(box);}
    wrap.append(summary);
    const curve = ft ? data.equity : data.equity?.map(x => x.value);
    if (Array.isArray(curve) && curve.length) {
      const canvas = document.createElement("canvas");canvas.width=800;canvas.height=180;canvas.setAttribute("aria-label",label+"资金曲线");wrap.append(canvas);
      const ctx=canvas.getContext("2d"), values=curve.map(x=>Number(x?.value ?? x)).filter(Number.isFinite);
      if (values.length > 1) {const lo=Math.min(...values),hi=Math.max(...values);ctx.strokeStyle="#84e7bd";ctx.beginPath();values.forEach((v,i)=>{const x=i*799/(values.length-1),y=170-(v-lo)*160/Math.max(hi-lo,1);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();}
    } else wrap.append(cell("p","此引擎未提供可绘制的资金曲线。"));
    const table=document.createElement("table"),head=document.createElement("tr");
    for (const title of ["入场 UTC","出场 UTC","盈亏"] ) head.append(cell("th",title));table.append(head);
    for (const trade of (data.trades || []).slice(0,100)) {const row=document.createElement("tr");for(const v of [ft?trade.open_date:trade.entry_time,ft?trade.close_date:trade.exit_time,ft?trade.profit_abs:trade.pnl])row.append(cell("td",v));table.append(row);}
    wrap.append(table);return wrap;
  }
  async function refresh() {
    if (!module.open) return;
    try {
      const response=await fetch("/api/strategies",{cache:"no-store"});const body=await response.json(),job=body.job;
      document.getElementById("strategy-list").textContent=Object.entries(body.strategies).map(([n,v])=>`${n}：${v.freqtrade?"双引擎":"自研引擎"}；${v.limits}`).join("  ");
      button.disabled=job && ["pending","running"].includes(job.state);
      status.textContent=job?`任务 ${job.state} · 进度 ${Math.round(job.progress*100)}%${job.error?" · "+job.error:""}`:"尚无回测任务";
      log.textContent=job?.logs?.join("\n") || "";
      if(job?.state==="completed" && shown!==job.id){shown=job.id;const parts=[];if(job.result.self)parts.push(section("自研引擎",job.result.self,false));if(job.result.freqtrade)parts.push(section("Freqtrade 引擎",job.result.freqtrade,true));if(job.result.comparison)parts.push(cell("p",job.result.comparison.shared+" "+job.result.comparison.differences));results.replaceChildren(...parts);}
    } catch(e){status.textContent="读取回测状态失败："+e.message;}
  }
  form.addEventListener("submit",async event=>{event.preventDefault();button.disabled=true;try{const response=await fetch("/api/strategies/backtest",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(new FormData(form)))});const data=await response.json();if(!response.ok)throw new Error(data.error || "提交失败");await refresh();}catch(e){status.textContent=e.message;}finally{await refresh();}});
  module.addEventListener("toggle",()=>{if(timer)clearInterval(timer);if(module.open){refresh();timer=setInterval(refresh,2000);}});
})();
