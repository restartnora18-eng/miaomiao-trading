(() => {
  const panel=document.getElementById("hyperopt-module"),form=document.getElementById("hyperopt-form");
  const status=document.getElementById("hyperopt-status"),results=document.getElementById("hyperopt-results"),log=document.getElementById("hyperopt-log");
  const start=form.querySelector("button[type=submit]"),cancel=document.getElementById("hyperopt-cancel");
  let timer,rendered;
  const node=(tag,value)=>{const x=document.createElement(tag);x.textContent=value??"—";return x;};
  const table=(headers,rows)=>{const t=document.createElement("table"),h=document.createElement("tr");headers.forEach(v=>h.append(node("th",v)));t.append(h);rows.forEach(values=>{const r=document.createElement("tr");values.forEach(v=>r.append(node("td",v)));t.append(r);});return t;};
  function display(job){
    const parts=[node("h3","样本内参数排名")];
    parts.push(table(["排名","短/长均线","阈值 bps","确认根数","目标损失","收益 %","回撤 %","夏普","交易数"],
      job.ranking.map((r,i)=>[i+1,`${r.params.fast}/${r.params.slow}`,r.params.threshold_bps,r.params.confirmation,r.loss?.toFixed(3),r.return_pct?.toFixed(2),r.max_drawdown_pct?.toFixed(2),r.sharpe?.toFixed(2),r.trades])));
    parts.push(node("h3","参数敏感性（各取值平均收益）"));
    for(const [name,values] of Object.entries(job.sensitivity||{}))parts.push(node("p",`${name}: `+values.map(v=>`${v.value}→${v.mean_return_pct.toFixed(2)}% (${v.epochs}轮)`).join(" · ")));
    if(job.holdout){const h=job.holdout;parts.push(node("h3","独立样本外验证"),node("p",`${h.period.join(" 至 ")} · 参数 ${JSON.stringify(h.parameters)}`));parts.push(table(["引擎","收益 %","最大回撤 %","夏普","交易数"],[["Freqtrade",h.freqtrade.profit_total_pct,h.freqtrade.max_drawdown_account==null?null:(h.freqtrade.max_drawdown_account*100).toFixed(2),h.freqtrade.sharpe,h.freqtrade.total_trades],["自研",h.self.return_pct,h.self.drawdown_pct,h.self.sharpe,h.self.trades]]));}
    results.replaceChildren(...parts);
  }
  async function refresh(){if(!panel.open)return;try{const response=await fetch("/api/hyperopt",{cache:"no-store"}),body=await response.json(),job=body.job;const active=["pending","optimizing","validating","cancelling"].includes(job?.state);start.disabled=active;cancel.disabled=!active;status.textContent=job?`任务 ${job.state} · ${Math.round(job.progress*100)}% · 峰值内存 ${job.peak_rss_mb} MB${job.error?" · "+job.error:""}`:"尚无优化任务";log.textContent=job?.logs?.join("\n")||"";if(job?.state==="completed"&&rendered!==job.id){rendered=job.id;display(job);}}catch(e){status.textContent="读取优化状态失败："+e.message;}}
  form.addEventListener("submit",async e=>{e.preventDefault();const values=Object.fromEntries(new FormData(form));const space={fast:[values.fast_min,values.fast_max],slow:[values.slow_min,values.slow_max],confirmation:[values.confirmation_min,values.confirmation_max],threshold_bps:[values.threshold_min,values.threshold_max]};for(const k of Object.keys(space))space[k]=space[k].map(Number);const request={strategy:values.strategy,pair:values.pair,start:values.start,split:values.split,end:values.end,objective:values.objective,epochs:Number(values.epochs),workers:Number(values.workers),space};try{const r=await fetch("/api/hyperopt",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(request)}),body=await r.json();if(!r.ok)throw new Error(body.error);await refresh();}catch(error){status.textContent=error.message;}});
  cancel.addEventListener("click",async()=>{try{const r=await fetch("/api/hyperopt/cancel",{method:"POST"}),body=await r.json();if(!r.ok)throw new Error(body.error);await refresh();}catch(error){status.textContent=error.message;}});
  panel.addEventListener("toggle",()=>{if(timer)clearInterval(timer);if(panel.open){refresh();timer=setInterval(refresh,2000);}});
})();
