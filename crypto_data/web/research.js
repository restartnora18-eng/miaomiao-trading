(() => {
  const get = id => document.getElementById(id);
  const numbers = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 7});
  const labels = {available:"可用",empty:"无可用样本",failed:"请求失败",pending:"待采集",reserved:"接口预留"};
  const fields = {
    buy:"主动买入",sell:"主动卖出",net:"净额",anchor:"CVD 基准 UTC",shares:"交易所占比",
    amount:"金额",long_usd:"多头强平 USD",short_usd:"空头强平 USD",price:"价格",
    volume_24h:"24 小时成交量",change_pct:"24 小时涨跌幅 %",scope:"适用范围",
    quantity:"数量",side:"主动方向",notional:"成交金额",bid:"最优买价",ask:"最优卖价",
    spread_bps:"价差 bps",instruments:"期权数量",mark:"标记价",index:"现货指数",
    classification:"情绪级别",method:"计算口径",rate_1h_pct:"每小时费率 %",rate_8h_pct:"8 小时费率 %",
    long:"多头比例",short:"空头比例",interval_hours:"费率周期（小时）"
  };
  let asset = "BTC", category="行情", selected="ticker", entries=[], points=[], revision=0, refreshing=false;
  function text(tag, value, className) {
    const node=document.createElement(tag);
    node.textContent=value;
    if(className) node.className=className;
    return node;
  }
  function display(v) {
    if(typeof v==="number") return numbers.format(v);
    if(Array.isArray(v)) return v.join("、");
    if(v && typeof v==="object") return Object.entries(v).map(([k,n])=>k+" "+display(n)).join(" · ");
    return v ?? "—";
  }
  const utc = t => t ? t.slice(0,19).replace("T"," ")+" UTC" : "—";
  async function api(path, params, method="GET"){
    const response=await fetch(path+"?"+new URLSearchParams(params),{method});
    const result=await response.json();
    if(!response.ok) throw new Error(result.error || "请求失败");
    return result;
  }

  function draw() {
    const canvas=get("series-chart");
    const samples=points.filter(row=>Number.isFinite(row.value));
    canvas.hidden=!samples.length;
    if(!samples.length) return;
    const {width:w,height:h}=canvas.getBoundingClientRect();
    if(w<100 || h<50) return;
    const dpr=devicePixelRatio||1;
    canvas.width=w*dpr;canvas.height=h*dpr;
    const ctx=canvas.getContext("2d");ctx.scale(dpr,dpr);
    const values=samples.map(row=>row.value), bottom=h-29,right=w-100;
    const lo=Math.min(...values),hi=Math.max(...values),pad=(hi-lo)*.08 || Math.max(Math.abs(hi)*.015,.000001);
    const y=v=>bottom-(v-lo+pad)/(hi-lo+2*pad)*(bottom-17);
    const start=Date.parse(samples[0].time),end=Date.parse(samples.at(-1).time);
    const x=r=>10+(Date.parse(r.time)-start)/Math.max(end-start,1)*(right-10);
    ctx.font="12px system-ui";ctx.fillStyle="#a9b5c4";
    for(let i=0;i<5;i++){
      const v=lo-pad+(hi-lo+2*pad)*i/4, py=y(v);
      ctx.strokeStyle="#2c3541";ctx.beginPath();ctx.moveTo(10,py);ctx.lineTo(right,py);ctx.stroke();
      ctx.fillText(display(v),right+8,py+4);
    }
    ctx.fillText(samples[0].time.slice(0,10),10,h-7);
    if(w>330 && end>start){ctx.textAlign="right";ctx.fillText(samples.at(-1).time.slice(0,10),right,h-7);}
    ctx.strokeStyle="#84e7bd";ctx.lineWidth=2;ctx.beginPath();
    samples.forEach((r,i)=>{const method=i && r.anchor===samples[i-1].anchor?"lineTo":"moveTo";ctx[method](x(r),y(r.value));});
    ctx.stroke();
    ctx.fillStyle="#84e7bd";ctx.beginPath();ctx.arc(x(samples.at(-1)),y(samples.at(-1).value),3,0,2*Math.PI);ctx.fill();
  }

  function table(headers, rows) {
    const table=document.createElement("table"), head=document.createElement("thead"), body=document.createElement("tbody");
    const tr=document.createElement("tr");headers.forEach(v=>tr.append(text("th",v)));head.append(tr);
    for(const row of rows){
      const tr=document.createElement("tr");row.forEach(v=>tr.append(text("td",display(v))));body.append(tr);
    }
    table.append(head,body);return table;
  }

  async function series() {
    const rev=++revision;
    const item=entries.find(e=>e.feed===selected);
    points=[];draw();get("series-detail").replaceChildren();get("series-empty").textContent="";
    if(!item)return;
    get("series-title").textContent=item.label;
    get("series-meta").textContent=item.source+" · "+item.unit+" · "+item.frequency+" · "+item.history;
    try{
      const days=get("series-range").value;
      const query={asset,feed:selected,limit:days==="all"?10000:2000};
      if(days!=="all")query.start=new Date(Date.now()-Number(days)*86400000).toISOString();
      let rows=await api("/api/series",query);
      if(rev!==revision)return;
      if(selected==="cvd" && rows.length){
        const anchor=rows.at(-1).anchor;
        rows=rows.filter(row=>row.anchor===anchor);
      }
      points=rows;draw();
      if(!rows.length){get("series-empty").textContent=item.detail;return;}
      const last=rows.at(-1);
      if(selected==="depth"){
        const orderbook=document.createElement("div");orderbook.className="book";
        orderbook.append(table(["买价","买量"],last.bids.slice(0,12)),table(["卖价","卖量"],last.asks.slice(0,12)));
        get("series-detail").append(orderbook);
      }
      if(selected==="liquidations"){
        const sum=key=>rows.reduce((total,r)=>total+r[key],0);
        get("series-detail").append(text("p","当前可见样本合计 · 多头 "+display(sum("long_usd"))+" USD · 空头 "+display(sum("short_usd"))+" USD"));
      }
      const keys=Object.keys(last).filter(k=>Object.hasOwn(fields,k));
      get("series-detail").append(table(["时间 UTC","数值 "+item.unit,...keys.map(k=>fields[k])],
        rows.slice(-8).reverse().map(r=>[utc(r.time),r.value,...keys.map(k=>r[k])])));
    } catch(err){if(rev===revision)get("series-empty").textContent=err.message;}
  }

  function cards(){
    const groups=[...new Set(entries.map(e=>e.category))];
    get("category-tabs").replaceChildren(...groups.map(group=>{
      const button=text("button",group);
      button.setAttribute("aria-pressed",group===category);
      button.onclick=()=>{
        category=group;selected=entries.find(e=>e.category===group).feed;
        cards();series();
      };
      return button;
    }));
    get("research-cards").replaceChildren(...entries.filter(e=>e.category===category).map(item=>{
      const node=text("button","","research-card");
      node.setAttribute("aria-pressed",item.feed===selected);
      node.append(text("strong",item.label),text("small",(labels[item.status]||item.status)+" · "+item.source,item.status),
        text("span",item.count?item.count.toLocaleString("zh-CN")+" 条":"—","value"),
        text("small","最新数据 "+utc(item.last)),text("small","最近检查 "+utc(item.checked_at)),
        text("small",item.frequency),text("small",item.detail));
      node.onclick=()=>{selected=item.feed;cards();series();};
      return node;
    }));
  }

  async function catalog(refresh=false){
    const key=asset;
    const status=get("research-status");
    try{
      if(refresh){
        if(refreshing)return;
        refreshing=true;get("research-refresh").disabled=true;
        status.textContent="正在更新 "+key+"，各来源独立采集…";
      }
      const result=await api(refresh?"/api/research-refresh":"/api/catalog",{asset:key},refresh?"POST":"GET");
      if(key!==asset)return;
      entries=result;cards();await series();
      if(key===asset)status.textContent=key+" · "+entries.filter(e=>e.status==="available").length+
        " 项可用 · "+entries.filter(e=>e.status==="failed").length+" 项请求失败";
    }catch(err){if(key===asset)status.textContent=err.message;}
    finally{if(refresh){refreshing=false;get("research-refresh").disabled=false;}}
  }

  get("research-assets").onclick=e=>{
    if(!e.target.dataset.asset)return;
    asset=e.target.dataset.asset;
    for(const b of get("research-assets").querySelectorAll("button"))b.setAttribute("aria-pressed",b.dataset.asset===asset);
    revision++;catalog();
  };
  get("show-market").onclick=()=>view("market");
  get("show-research").onclick=()=>view("research");
  get("show-backtest").onclick=()=>view("backtest");
  function view(active){
    for(const name of ["research","market","backtest"]){
      get(name+"-view").hidden=name!==active;
      get("show-"+name).setAttribute("aria-pressed",name===active);
    }
  }
  get("research-refresh").onclick=()=>catalog(true);
  get("series-range").onchange=series;
  setInterval(()=>{if(get("research-auto").checked && !get("research-view").hidden)catalog(true);},60000);
  new ResizeObserver(draw).observe(get("series-chart"));
  catalog();
})();
