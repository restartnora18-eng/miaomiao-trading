(() => {
  const form = document.getElementById("backtest-form");
  const status = document.getElementById("backtest-status");
  const results = document.getElementById("backtest-results");
  const pnl = n => n > 0 ? "bt-positive" : n < 0 ? "bt-negative" : "";
  const num = (n, digits=4) => n == null ? "—" :
    Number(n).toLocaleString("zh-CN", {maximumFractionDigits:digits});
  const time = t => t == null ? "—" : new Date(t*1000).toISOString().slice(0,16).replace("T"," ");
  function node(tag, value, cls){
    const item=document.createElement(tag);
    item.textContent=value ?? "";
    if(cls)item.className=cls;
    return item;
  }
  const observers=[];
  function chart(title, rows, kind, markers=[]) {
    const section=node("div","","bt-chart");
    const canvas=node("canvas");
    canvas.setAttribute("role","img");
    canvas.setAttribute("aria-label",title);
    section.append(node("h3",title),canvas);
    function draw(){
      if(!rows.length)return;
      const {width:w,height:h}=canvas.getBoundingClientRect();
      if(w<150 || h<50)return;
      const dpr=devicePixelRatio||1, right=w-78, bottom=h-25;
      canvas.width=w*dpr;canvas.height=h*dpr;
      const ctx=canvas.getContext("2d");
      ctx.scale(dpr,dpr);
      const candles=kind==="candles";
      const low=Math.min(...rows.map(r=>candles?r.low:r.value),...(kind==="rsi"?[0]:[]));
      const high=Math.max(...rows.map(r=>candles?r.high:r.value),...(kind==="rsi"?[100]:[]));
      const pad=kind==="rsi"?0:((high-low)*.07||.001);
      const y=v=>bottom-(v-low+pad)/(high-low+2*pad)*(bottom-12);
      const first=rows[0].time, last=rows.at(-1).time;
      const x=t=>11+(t-first)/Math.max(last-first,1)*(right-20);
      function line(x1,y1,x2,y2,color){
        ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();
      }
      ctx.font="11px system-ui";ctx.fillStyle="#a9b5c4";
      for(let i=0;i<5;i++){
        const v=low+(high-low)*i/4,py=y(v);
        line(8,py,right,py,"#34404c");ctx.fillText(num(v),right+5,py+4);
      }
      if(kind==="rsi"){
        ctx.setLineDash([4,4]);
        for(const threshold of [30,70])line(8,y(threshold),right,y(threshold),"#a88bc5");
        ctx.setLineDash([]);
      }
      ctx.fillText(time(first).slice(5),8,h-6);
      ctx.textAlign="right";ctx.fillText(time(last).slice(5),right,h-6);ctx.textAlign="left";
      if(candles){
        const body=Math.max(1,Math.min(6,(right-20)/rows.length*.75));
        for(const r of rows){
          const px=x(r.time), color=r.close>=r.open?"#84e7bd":"#ff9a9f";
          line(px,y(r.low),px,y(r.high),color);ctx.fillStyle=color;
          ctx.fillRect(px-body/2,Math.min(y(r.open),y(r.close)),body,Math.max(1,Math.abs(y(r.open)-y(r.close))));
        }
        const byTime=new Map(rows.map(r=>[r.time,r]));
        for(const m of markers){
          const bar=byTime.get(m.time);
          if(!bar)continue;
          const buy=m.position==="belowBar", px=x(m.time), py=y(buy?bar.low:bar.high)+(buy?8:-8);
          ctx.fillStyle=buy?"#f5c768":"#ff9a9f";ctx.beginPath();
          ctx.moveTo(px,py+(buy?-5:5));ctx.lineTo(px-4,py+(buy?3:-3));ctx.lineTo(px+4,py+(buy?3:-3));ctx.fill();
        }
      }else{
        ctx.strokeStyle=kind==="rsi"?"#b6a1ff":"#84e7bd";ctx.lineWidth=1.6;ctx.beginPath();
        rows.forEach((r,i)=>ctx[i?"lineTo":"moveTo"](x(r.time),y(r.value)));ctx.stroke();
      }
    }
    const observer=new ResizeObserver(draw);observer.observe(canvas);observers.push(observer);
    return section;
  }
  function report(r){
    const s=r.stats, section=node("section","","panel"), summary=node("div","","metrics bt-summary");
    section.append(node("h2",r.symbol+" · "+r.venue),
      node("p",time(r.start)+" 至 "+time(Date.parse(r.end_utc)/1000)+" UTC · "+r.bar_count+" 根 5 分钟 K 线"));
    for(const [label,value,css] of [
      ["买入次数",s.entries],["平仓 / 持仓",s.trades+" / "+s.open_count],
      ["累计投入",num(s.invested)+" USDT"],["净盈亏",num(s.total_money)+" USDT",pnl(s.total_money)],
      ["已实现 / 浮动",num(s.realized)+" / "+num(s.unrealized)],
      ["累计投入收益率",s.return_pct==null?"—":num(s.return_pct)+"%",pnl(s.return_pct)],
      ["平仓胜率",s.win_rate==null?"—":num(s.win_rate,2)+"%"],
      ["收盘最大回撤",num(s.max_dd)+" USDT"],["忽略买入条件",s.blocked_signals],["盘中顺序不确定",s.ambiguous_bars]
    ]){
      const card=node("div","","metric");card.append(node("div",label),node("strong",value,css));summary.append(card);
    }
    section.append(summary,chart("K 线与模拟成交 · 黄为买入，红为卖出",r.kline,"candles",r.markers),
      chart("Wilder RSI14 · 30 / 70",r.rsi,"rsi"),chart("累计净盈亏 · USDT",r.equity,"pnl"),
      node("h3","逐笔交易"));
    const table=node("table"), head=table.createTHead().insertRow(), body=table.createTBody();
    for(const label of ["状态","买入（UTC）","买价","数量","持仓峰值","卖出（UTC）","卖价","净盈亏 USDT","顺序不确定"])
      head.append(node("th",label));
    const reasons={trailing_stop:"移动止盈",stop_loss:"止损",rsi_low:"RSI 平仓"};
    const trades=[...r.trades,...r.open_positions].sort((a,b)=>a.id-b.id);
    for(const t of trades){
      const row=body.insertRow();
      for(const value of [reasons[t.reason]||"持仓",time(t.buy_time),num(t.buy_price),num(t.quantity,9),num(t.peak_price),
                           time(t.sell_time),num(t.sell_price),num(t.money,6),t.ambiguous?"是":"—"])
        row.append(node("td",value));
    }
    const scroller=node("div","","scroll");
    scroller.append(trades.length?table:node("p","本区间无模拟交易。"));section.append(scroller);
    const rules=node("details","","bt-rules");
    rules.append(node("summary","模拟口径与限制"));
    const list=node("ul");
    r.limitations.forEach(description=>list.append(node("li",description)));rules.append(list);section.append(rules);
    return section;
  }
  form.addEventListener("submit", async event=>{
    event.preventDefault();
    const button=form.querySelector("button"), raw=new FormData(form);
    const query=new URLSearchParams({symbol:raw.get("symbol"),source:raw.get("source"),
      market:raw.get("market"),fee_rate:Number(raw.get("fee"))/100,slippage:Number(raw.get("slip"))/100});
    if(raw.get("end"))query.set("end",raw.get("end")+"Z");
    button.disabled=true;
    status.classList.remove("error");status.textContent="正在读取 7 天行情并运行模拟…";
    try{
      const response=await fetch("/api/backtest?"+query,{method:"POST"});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||"回测请求失败");
      observers.splice(0).forEach(observer=>observer.disconnect());
      results.replaceChildren(...data.results.map(report));
      status.textContent="回测完成 · "+data.results.map(r=>r.symbol).join("、");
    }catch(error){status.classList.add("error");status.textContent=error.message;}
    finally{button.disabled=false;}
  });
})();
