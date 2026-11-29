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
  function chart(title, rows, kind, markers=[], averages=[], channels=[]) {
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
      let low=Infinity, high=-Infinity;
      for(const row of rows){
        low=Math.min(low,candles?row.low:row.value);
        high=Math.max(high,candles?row.high:row.value);
      }
      for(const row of averages){
        for(const value of [row.fast,row.slow]){
          if(Number.isFinite(value)){low=Math.min(low,value);high=Math.max(high,value);}
        }
      }
      for(const row of channels){
        for(const value of [row.entry_upper,row.entry_lower,row.exit_upper,row.exit_lower]){
          if(Number.isFinite(value)){low=Math.min(low,value);high=Math.max(high,value);}
        }
      }
      const pad=(high-low)*.07||.001;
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
      ctx.fillText(time(first).slice(5),8,h-6);
      ctx.textAlign="right";ctx.fillText(time(last).slice(5),right,h-6);ctx.textAlign="left";
      if(candles){
        const body=Math.max(1,Math.min(6,(right-20)/rows.length*.75));
        for(const r of rows){
          const px=x(r.time), color=r.close>=r.open?"#84e7bd":"#ff9a9f";
          line(px,y(r.low),px,y(r.high),color);ctx.fillStyle=color;
          ctx.fillRect(px-body/2,Math.min(y(r.open),y(r.close)),body,Math.max(1,Math.abs(y(r.open)-y(r.close))));
        }
        for(const [key,color] of [["fast","#f5c768"],["slow","#b6a1ff"]]){
          ctx.strokeStyle=color;ctx.lineWidth=1.25;ctx.beginPath();
          let connected=false;
          for(const point of averages){
            if(!Number.isFinite(point[key])){connected=false;continue;}
            ctx[connected?"lineTo":"moveTo"](x(point.time),y(point[key]));
            connected=true;
          }
          ctx.stroke();ctx.lineWidth=1;
        }
        for(const [key,color] of [["entry_upper","#b6a1ff"],["entry_lower",channels.some(p=>Number.isFinite(p.exit_lower))?"#b6a1ff":"#f5c768"],["exit_upper","#f5c768"],["exit_lower","#f5c768"]]){
          ctx.strokeStyle=color;ctx.lineWidth=1;ctx.setLineDash([4,3]);ctx.beginPath();let connected=false;
          for(const point of channels){if(!Number.isFinite(point[key])){connected=false;continue;}
            ctx[connected?"lineTo":"moveTo"](x(point.time),y(point[key]));connected=true;}
          ctx.stroke();ctx.setLineDash([]);
        }
        averages.forEach((point,i)=>{
          if(!i || !Number.isFinite(point.fast) || !Number.isFinite(point.slow) ||
              !Number.isFinite(averages[i-1].fast) || !Number.isFinite(averages[i-1].slow))return;
          const before=averages[i-1].fast-averages[i-1].slow;
          const after=point.fast-point.slow;
          if((before<=0 && after>0)||(before>=0 && after<0)){
            ctx.fillStyle="#f2f5fa";ctx.beginPath();ctx.arc(x(point.time),y(point.fast),2,0,2*Math.PI);ctx.fill();
          }
        });
        const byTime=new Map(rows.map(r=>[r.time,r]));
        for(const m of markers){
          const bar=byTime.get(m.time);
          if(!bar)continue;
          const buy=m.position==="belowBar", px=x(m.time), py=y(buy?bar.low:bar.high)+(buy?8:-8);
          ctx.fillStyle=m.action==="exit"?"#ff9a9f":"#84e7bd";ctx.beginPath();
          ctx.moveTo(px,py+(buy?-5:5));ctx.lineTo(px-4,py+(buy?3:-3));ctx.lineTo(px+4,py+(buy?3:-3));ctx.fill();
        }
      }else{
        ctx.strokeStyle="#84e7bd";ctx.lineWidth=1.6;ctx.beginPath();
        rows.forEach((r,i)=>ctx[i?"lineTo":"moveTo"](x(r.time),y(r.value)));ctx.stroke();
      }
    }
    const observer=new ResizeObserver(draw);observer.observe(canvas);observers.push(observer);
    return section;
  }
  function report(result, parameters, market, strategy, srParameters){
    const section=node("section","","panel");
    section.append(node("h2",strategy+" · "+result.symbol+" · "+(market==="spot"?"Binance 现货":"Binance USDT 永续")));
    for(const segment of result.segments){
      const s=segment.stats, summary=node("div","","metrics bt-summary");
      const percent=n=>n==null?"—":num(n,3)+"%";
      const labels=[
        ["累计收益率",percent(s.return_pct),pnl(s.return_pct)],
        ["年化收益率",percent(s.annual_pct),pnl(s.annual_pct)],
        ["日频年化夏普",num(s.sharpe)],["最大回撤",percent(s.drawdown_pct)],
        ["平仓胜率",percent(s.win_rate)],["平均盈利 / 平均亏损",num(s.payoff)],
        ["已平仓交易",s.trades],["期末资金",num(s.final_equity)+" USDT"],
        ["净资金费（收付）",num(segment.funding_paid_net)+" USDT"]
      ];
      if(strategy==="CB001") labels.splice(0,2,
        ["毛收益率",percent(s.gross_return_pct),pnl(s.gross_return_pct)],
        ["净收益率",percent(s.net_return_pct),pnl(s.net_return_pct)]);
      if(strategy!=="SMA001") labels.push(["平均持仓时间",s.average_holding_minutes==null?"—":num(s.average_holding_minutes,1)+" 分"],
        ["手续费总额",num(s.total_fees,6)+" USDT"],["滑点成本",num(s.slippage_cost,6)+" USDT"]);
      for(const [label,value,css] of labels){
        const card=node("div","","metric");card.append(node("div",label),node("strong",value,css));summary.append(card);
      }
      section.append(node("h3",segment.label),node("p",segment.start.slice(0,10)+" 至 "+segment.end.slice(0,10)+" UTC"),summary);
      section.append(chart(strategy==="SR001"?srParameters.interval+" K 线 · 紫色阻力 · 金色支撑 · 绿开红平":strategy==="CB001"?"5 分钟 K 线 · 紫色入场通道 · 金色退出通道 · 绿开红平":
        "1 分钟 K 线 · 金色 SMA"+parameters.fast+" · 紫色 SMA"+parameters.slow+" · 白点交叉 · 绿开红平",
        segment.kline,"candles",segment.markers,segment.averages||[],segment.channels||[]),
        chart("资金曲线 · USDT",segment.equity,"pnl"),node("h4","交易明细"));
      const table=node("table"), head=table.createTHead().insertRow(), body=table.createTBody();
      for(const label of ["方向","入场（UTC）","入场价","数量","出场（UTC）","出场价","持仓分钟","手续费","滑点成本","净资金费","毛盈亏 USDT","净盈亏 USDT"])
        head.append(node("th",label));
      const trades=[...segment.trades];
      if(segment.open_position) trades.push(segment.open_position);
      for(const t of trades){
        const row=body.insertRow();
        for(const value of [t.side>0?"多":"空",time(t.entry_time),num(t.entry_price,7),num(t.quantity,8),
          t.exit_time==null?"期末持仓":time(t.exit_time),num(t.exit_price,7),
          t.holding_minutes==null?"—":num(t.holding_minutes,1),num(t.entry_fee+(t.exit_fee||0),6),
          num(t.entry_slippage==null?null:t.entry_slippage+(t.exit_slippage||0),6),num(t.funding),num(t.gross_pnl,6),num(t.pnl,6)])row.append(node("td",value));
      }
      const scroller=node("div","","scroll");
      scroller.append(trades.length?table:node("p","本区间无模拟交易。"));section.append(scroller);
    }
    return section;
  }

  const midnight=new Date();midnight.setUTCHours(0,0,0,0);
  for(const [field,days] of [["end",0],["split",2],["start",5]]){
    form.elements[field].value=new Date(+midnight-days*86400000).toISOString().slice(0,10);
  }

  form.addEventListener("submit", async event=>{
    event.preventDefault();
    const button=form.querySelector("button"), raw=new FormData(form);
    for(const key of ["threshold","allocation","fee_rate","slippage","sr_buffer"])raw.set(key,Number(raw.get(key))/100);
    const query=new URLSearchParams(raw);
    query.set("include_sr","1");
    button.disabled=true;
    status.classList.remove("error");status.textContent="正在读取四币种行情并回测三条策略…";
    try{
      const response=await fetch("/api/cb001?"+query,{method:"POST"});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||"回测请求失败");
      observers.splice(0).forEach(observer=>observer.disconnect());
      const smaBySymbol=new Map(data.comparison.results.map(r=>[r.symbol,r]));
      const srBySymbol=new Map(data.sr001.results.map(r=>[r.symbol,r]));
      const cards=[];
      for(const cbResult of data.results){
        cards.push(report(smaBySymbol.get(cbResult.symbol),data.parameters,data.market,"SMA001"));
        cards.push(report(cbResult,data.parameters,data.market,"CB001"));
        cards.push(report(srBySymbol.get(cbResult.symbol),data.parameters,data.market,"SR001",data.sr001.parameters));
      }
      results.replaceChildren(...cards);
      status.textContent="对照回测完成 · "+data.results.map(r=>r.symbol).join("、");
    }catch(error){status.classList.add("error");status.textContent=error.message;}
    finally{button.disabled=false;}
  });
})();
