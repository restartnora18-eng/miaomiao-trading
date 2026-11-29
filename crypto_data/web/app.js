const el = id => document.getElementById(id);
const state = {symbol:"BTCUSDT", market:"spot", interval:"1h"};
const format = value => value == null ? "—" : Number(value).toLocaleString("en-US",{maximumFractionDigits:state.symbol==="XRPUSDT"?6:2});
const utc = value => value ? value.slice(0,16).replace("T"," ") : "—";
let version = 0;
let bars = [];

function draw() {
  const canvas = el("chart");
  canvas.hidden = !bars.length;
  el("empty").hidden = !!bars.length;
  if (!bars.length) return;
  const {width:w,height:h} = canvas.getBoundingClientRect();
  const ratio = devicePixelRatio || 1;
  canvas.width = w * ratio;
  canvas.height = h * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio,ratio);
  const right = w - 79, top = 14, bottom = h - 32;
  const closes = bars.map(bar => bar.close);
  const lo = Math.min(...closes), hi = Math.max(...closes);
  const pad = (hi-lo)*.08 || hi*.005;
  const min = lo-pad, max = hi+pad;
  const first = Date.parse(bars[0].time), last = Date.parse(bars.at(-1).time);
  const x = bar => 10 + (right-10)*(Date.parse(bar.time)-first)/Math.max(last-first,1);
  const y = price => bottom - (bottom-top)*(price-min)/(max-min);
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#a9b5c4";
  for(let i=0;i<5;i++){
    const value = min+(max-min)*i/4, py = y(value);
    ctx.strokeStyle="#2c3541"; ctx.beginPath();ctx.moveTo(10,py);ctx.lineTo(right,py);ctx.stroke();
    ctx.fillText(format(value),right+9,py+4);
  }
  ctx.fillText(utc(bars[0].time).slice(5),10,h-8);
  if (bars.length>1) {
    ctx.textAlign="right";ctx.fillText(utc(bars.at(-1).time).slice(5),right,h-8);
  }
  ctx.strokeStyle="#84e7bd";ctx.lineWidth=2;
  const steps={"1m":60000,"5m":300000,"15m":900000,"1h":3600000,"4h":14400000,"1d":86400000};
  ctx.beginPath();
  bars.forEach((bar,i)=>{
    if (!i || Date.parse(bar.time)-Date.parse(bars[i-1].time)!==steps[state.interval])
      ctx.moveTo(x(bar),y(bar.close));
    else ctx.lineTo(x(bar),y(bar.close));
  });
  ctx.stroke();
  ctx.fillStyle="#84e7bd";ctx.beginPath();ctx.arc(x(bars.at(-1)),y(hi===lo?hi:bars.at(-1).close),3,0,Math.PI*2);ctx.fill();
}

function metric(label,value,caption) {
  const box=document.createElement("div");box.className="metric";
  for(const [tag,text] of [["div",label],["strong",value],["small",caption]]){
    const element=document.createElement(tag);element.textContent=text;box.append(element);
  }
  return box;
}

function render(data) {
  bars=data.bars;
  const last=bars.at(-1), quote=data.quote.at(-1), mark=data.mark?.at(-1), oi=data.open_interest?.at(-1), funding=data.funding?.at(-1);
  const change=last?.bar_return;
  const cards=[
    metric("最新报价",format(quote?.price),quote ? utc(quote.time)+" UTC" : "暂无报价快照"),
    metric("最近收盘价",format(last?.close),last ? utc(last.available_at)+" UTC" : "暂无已收盘 K 线"),
    metric("单根涨跌幅",change == null ? "—" : (change*100).toFixed(2)+"%",state.interval+" K 线"),
    metric("成交量",format(last?.volume),state.symbol.replace("USDT",""))
  ];
  if(state.market==="perp") cards.push(
    metric("标记价",format(mark?.mark_price),"USDT"),
    metric("未平仓量",format(oi?.open_interest),state.symbol.replace("USDT","")),
    metric("最近资金费率",funding ? (funding.funding_rate*100).toFixed(4)+"%" : "—","已结算"));
  el("metrics").replaceChildren(...cards);
  el("chart-title").textContent=state.symbol+" 收盘价走势";
  el("window").textContent=bars.length ? utc(bars[0].time)+" 至 "+utc(last.time)+" UTC · "+bars.length+" 根" : "";
  const rows=bars.slice(-8).reverse().map(bar=>{
    const row=document.createElement("tr");
    for(const value of [utc(bar.time),...[bar.open,bar.high,bar.low,bar.close,bar.volume].map(format)]){
      const cell=document.createElement("td");cell.textContent=value;row.append(cell);
    }
    return row;
  });
  if(!rows.length){
    const row=document.createElement("tr"), cell=document.createElement("td");
    cell.colSpan=6;cell.textContent="暂无数据";row.append(cell);rows.push(row);
  }
  el("rows").replaceChildren(...rows);
  draw();
}

function status(message="",error=false){
  el("status").textContent=message;
  el("status").classList.toggle("error",error);
}

async function request(path,query,method="GET"){
  const response=await fetch(path+"?"+query,{method});
  const body=await response.json();
  if(!response.ok) throw new Error(body.error || "请求失败");
  return body;
}

async function load(refresh=false){
  const current=++version;
  const query=new URLSearchParams(state);
  document.querySelectorAll("[data-value]").forEach(button=>{
    button.setAttribute("aria-pressed", [state.symbol,state.market].includes(button.dataset.value));
  });
  if(!refresh) render({bars:[],quote:[]});
  status(refresh?"正在从 Binance 更新…":"正在读取本地数据…");
  let error, report;
  if(refresh){
    el("refresh").disabled=true;
    try{ report=await request("/api/refresh",query,"POST"); }
    catch(e){ error=e; }
    finally{ el("refresh").disabled=false; }
  }
  if(current!==version)return;
  try{
    const data=await request("/api/market",query);
    if(current!==version)return;
    render(data);
    if(error)status(error.message,true);
    else if(report)status(`新增 ${report.inserted} 根 · 缺失 ${report.missing} · 重复 ${report.duplicates} · 异常 ${report.invalid} · 冲突 ${report.conflicts}`);
    else status(data.bars.length?"正在显示本地缓存，可手动更新。":"此组合暂无本地数据。");
  }catch(e){if(current===version)status("读取失败："+e.message,true);}
}

el("symbols").addEventListener("click",event=>{const v=event.target.dataset.value;if(v){state.symbol=v;load();}});
el("markets").addEventListener("click",event=>{const v=event.target.dataset.value;if(v){state.market=v;load();}});
el("interval").addEventListener("change",event=>{state.interval=event.target.value;load();});
el("refresh").addEventListener("click",()=>load(true));
new ResizeObserver(draw).observe(el("chart"));
load();
