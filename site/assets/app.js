const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const fmt=(v,d=2)=>v==null||!Number.isFinite(Number(v))?"N/A":Number(v).toFixed(d);
const pct=v=>v==null?"N/A":(Number(v)>0?"+":"")+fmt(v)+"%";
const num=v=>v==null?"N/A":Number(v).toLocaleString("en-IN",{maximumFractionDigits:0});
const cls=v=>v>0?"pos":v<0?"neg":"muted";
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const dateLabel=s=>{if(!s)return"Not available";const d=new Date(s.length===10?s+"T00:00:00":s);return Number.isNaN(d.getTime())?"Not available":d.toLocaleDateString("en-IN",{day:"2-digit",month:"short",year:"2-digit"});};
const missing=(v,reason="Insufficient history")=>v==null||!Number.isFinite(Number(v))?`<span class="missing-value" title="${esc(reason)}">${reason}</span>`:null;
let stocks=[],sectors=[],backtest={},meta={},history=[],flow=[],weekly=[],histRange=126,heatRange=126,chartProvider="tv";
async function load(){
 $("#status").textContent="Refreshing NSE data…";
 try{
  const names=["stocks","sectors","backtest","meta","history","flow","weekly"];
  const data=await Promise.all(names.map(n=>fetch("data/dashboard/"+n+".json?ts="+Date.now()).then(r=>{if(!r.ok){if(n==="flow"||n==="weekly")return n==="flow"?[]:[];throw Error(n+" unavailable");}return r.json()})));
  [stocks,sectors,backtest,meta,history,flow,weekly]=data;
  render();
  $("#status").textContent="NSE cash-market data through "+dateLabel(meta.as_of)+" · "+num(meta.symbols)+" symbols in the latest snapshot · "+dateLabel(meta.history_start)+" to "+dateLabel(meta.history_end);
  $("#footer-update").textContent="Last generated "+(meta.last_updated_utc?new Date(meta.last_updated_utc).toLocaleString("en-IN"):"");
 updateMarketStatus();
 }catch(e){$("#status").textContent="Market data could not be loaded. Check that the Daily Bhavcopy Update workflow has completed.";console.error(e);}
}
function table(rows,cols,empty="No data available for this view."){
 if(!rows.length)return '<div class="empty">'+esc(empty)+'</div>';
 return '<table><thead><tr>'+cols.map(c=>'<th class="'+(c.num?"num":"")+'">'+esc(c.label)+'</th>').join("")+'</tr></thead><tbody>'+
 rows.map(r=>'<tr>'+cols.map(c=>'<td class="'+(c.num?"num ":"")+(c.className?c.className(r):"")+'">'+(c.render?c.render(r):esc(r[c.key]))+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
}
const stockCols=[
 {label:"Symbol",render:r=>'<span class="symbol">'+esc(r.symbol)+'</span>'},
 {label:"Company",render:r=>'<span class="company">'+esc(r.COMPANY||"—")+'</span>'},
 {label:"Sector",render:r=>esc(r.SECTOR||"Unclassified")},
 {label:"Close",num:true,render:r=>fmt(r.close)},
 {label:"1D",num:true,render:r=>'<span class="'+cls(r.ret_1d)+'">'+pct(r.ret_1d)+'</span>'},
 {label:"1W",num:true,render:r=>'<span class="'+cls(r.ret_5d)+'">'+pct(r.ret_5d)+'</span>'},
 {label:"1M",num:true,render:r=>'<span class="'+cls(r.ret_20d)+'">'+pct(r.ret_20d)+'</span>'},
 {label:"RS",num:true,render:r=>r.rs_rating==null?"—":'<span class="rs-rating">RS '+num(r.rs_rating)+'</span>'},
 {label:"Rel vol",num:true,render:r=>fmt(r.rel_volume)+'×'},
 {label:"Delivery",num:true,render:r=>pct(r.delivery_pct)},
 {label:"50 DMA",render:r=>r.sma50==null?'<span class="tag">N/A</span>':r.above_sma50?'<span class="pos">Above</span>':'<span class="neg">Below</span>'}
];
function render(){
 const last=history.at(-1)||{},adv=last.advances||0,dec=last.declines||0,above=last.above_50dma_pct;
 $("#strip-symbols").textContent=num(meta.symbols);
 $("#strip-breadth").textContent=num(adv)+" / "+num(dec);
 $("#strip-trend").textContent=above==null?"N/A":fmt(above,1)+"%";
 $("#strip-coverage").textContent=num(meta.sector_classified_latest)+" / "+num(meta.symbols)+" · "+fmt(meta.classification_coverage_pct,1)+"%";
 $("#strip-date").textContent=dateLabel(meta.as_of);
 const read=last.read||"Building",pill=$("#read-pill");
 pill.textContent=read;pill.className="read-pill "+read.toLowerCase();
 const movers=adv+dec,ratio=movers?Math.round(adv/movers*100):0;
 const hi=last.new_high_1m||0,lo=last.new_low_1m||0,topNames=sectors.slice(0,3).map(x=>x.SECTOR);
 $("#read-copy").textContent=(above==null?
  ratio+"% of stocks with a daily price change advanced. The 50-day moving-average breadth is not yet available from the current history.":
  fmt(above,1)+"% of eligible stocks are above their 50-day average.")+" "+num(adv)+" stocks advanced against "+num(dec)+" declines. The latest session recorded "+num(hi)+" fresh one-month highs against "+num(lo)+" lows. "+(topNames.length?"Leading sector groups are "+topNames.join(", ")+". ":"")+"The market read is "+read.toLowerCase()+" ("+(last.read_basis||"breadth") +").";
 const bySeg={"Large cap":"strip-large","Mid cap":"strip-mid","Small cap":"strip-small","Micro cap":"strip-micro"};
 flow.forEach(x=>{const id=bySeg[x.segment];if(id)$("#"+id).textContent=pct(x.avg_1d);});
 renderExecutiveBrief(last);renderHistory();renderHeatmap();renderTopSectors();renderHighLows();renderFlow();renderSectorTable();renderSectorStocks();renderSetups();renderDailyGroups();renderWeekly();renderWeeklyOnly();renderSectorIndex();renderStocks();renderBacktest();renderHoldings();calcPosition();
}
function renderExecutiveBrief(last){
 const top=sectors[0],weak=sectors.length?sectors.at(-1):null,adv=Number(last.advances)||0,dec=Number(last.declines)||0,total=adv+dec,above=last.above_50dma_pct,hi=last.new_high_1m,lo=last.new_low_1m;
 const breadth=total?Math.round(adv/total*100):null,read=last.read||"Building";
 const cards=[
  ["Market condition",read,read==="Strength"?"Broad participation is strong":read==="Healthy"?"Constructive breadth":read==="Mixed"?"Leadership is selective":read==="Soft"?"Participation is weakening":"History is still building"],
  ["Advances vs declines",total?num(adv)+" / "+num(dec):"Not available",total?fmt(breadth,0)+"% of movers advanced":"No eligible daily returns"],
  ["Above 50-day average",above==null?"Not enough data":fmt(above,1)+"%",above==null?"Requires a full 50-session moving average":"Trend participation across eligible stocks"],
  ["Fresh 1-month highs / lows",hi==null||lo==null?"Not enough data":num(hi)+" / "+num(lo),hi==null||lo==null?"Requires full prior 20-session ranges":"Highs versus lows in the latest session"],
  ["Leading sector",top?top.SECTOR:"Not available",top?"1M average "+pct(top.avg_20d)+" · "+num(top.stocks)+" stocks":"Sector classification unavailable"],
  ["Weakest mapped sector",weak?weak.SECTOR:"Not available",weak?"1M average "+pct(weak.avg_20d)+" · "+num(weak.stocks)+" stocks":"Sector classification unavailable"]
 ];
 $("#brief-date").textContent="Session "+dateLabel(last.date||meta.as_of);
 $("#brief-grid").innerHTML=cards.map(([k,v,d])=>'<article class="brief-card"><span>'+esc(k)+'</span><b>'+esc(v)+'</b><p>'+esc(d)+'</p></article>').join("");
 const gaps=[];if(above==null)gaps.push("50-DMA breadth is unavailable until sufficient history exists.");if(hi==null||lo==null)gaps.push("New-high/low counts need a complete lookback window.");if(!flow.length)gaps.push("Market-cap segment membership data is not loaded.");if(!weekly.length)gaps.push("No qualifying weekly setups in this snapshot (or weekly history is still building).");
 const coverage="Sector labels: "+num(meta.sector_classified_latest)+" of "+num(meta.symbols)+" NSE symbols ("+fmt(meta.classification_coverage_pct,1)+"%); detailed industry labels: "+num(meta.industry_classified_latest)+". Unmapped stocks are intentionally kept unclassified rather than guessed.";
 $("#brief-caveat").textContent=coverage+(gaps.length?" Data notes: "+gaps.join(" "):" Breadth and high/low measures use eligible stocks with complete lookback data.");
}
function renderHistory(){
 const rows=history.slice(-histRange),host=$("#history-bars");host.innerHTML="";
 $("#history-note").textContent="Available history: "+num(history.length)+" trading sessions ("+dateLabel(history[0]?.date)+" to "+dateLabel(history.at(-1)?.date)+"). Longer lookbacks will populate as historical Bhavcopy backfill is completed.";
 rows.forEach((r,i)=>{const b=document.createElement("button");b.type="button";b.className=(r.read||"Building").toLowerCase();b.title=dateLabel(r.date)+" · "+(r.read||"Building")+" · Above 50 DMA "+(r.above_50dma_pct==null?"N/A":fmt(r.above_50dma_pct,1)+"%");b.setAttribute("aria-label",b.title);b.addEventListener("click",()=>{$$("#history-bars button").forEach(x=>x.classList.remove("selected"));b.classList.add("selected");$("#history-selected").textContent=dateLabel(r.date)+" · "+r.read+" · "+(r.above_50dma_pct==null?"N/A":fmt(r.above_50dma_pct,1)+"% above 50 DMA")});host.appendChild(b);});
 $("#history-start").textContent=rows.length?dateLabel(rows[0].date):"No history";$("#history-end").textContent=rows.length?dateLabel(rows.at(-1).date):"No history";
 const latest=host.lastElementChild;if(latest){latest.classList.add("selected");const r=rows.at(-1);$("#history-selected").textContent=dateLabel(r.date)+" · "+r.read+" · "+(r.above_50dma_pct==null?"N/A":fmt(r.above_50dma_pct,1)+"% above 50 DMA");}
}
function renderHeatmap(){
 const rows=history.slice(-heatRange),host=$("#heatmap");host.innerHTML="";
 const series=[
  ["Net 1-month highs",r=>r.new_high_1m==null?null:(r.new_high_1m-r.new_low_1m),true],
  ["Net 6-month highs",r=>history.length<120?null:(r.new_high_6m-r.new_low_6m),true],
  ["Above 50-day average",r=>r.above_50dma_pct,false],
  ["Advance participation",r=>r.advance_pct,false]
 ];
 series.forEach(([label,get,centerZero])=>{
  const values=rows.map(get),nums=values.filter(v=>v!=null&&Number.isFinite(Number(v))),max=Math.max(1,...nums.map(v=>Math.abs(centerZero?v:Number(v)-(label==="Above 50-day average"?50:50))));
  const row=document.createElement("div");row.className="heatmap-row";
  const name=document.createElement("span");name.className="heatmap-name";name.textContent=label;row.appendChild(name);
  const cells=document.createElement("div");cells.className="heatmap-cells";cells.style.gridTemplateColumns="repeat("+Math.max(1,values.length)+",minmax(2px,1fr))";
  values.forEach((v,i)=>{
   const cell=document.createElement("i");cell.className="heat-cell";
   const delta=v==null?null:(centerZero?Number(v):Number(v)-50);
   if(delta!=null){const t=Math.max(-1,Math.min(1,delta/max));const base="var(--paper2)";if(Math.abs(t)<.04)cell.style.background=base;else cell.style.background="color-mix(in srgb, "+(t>0?"var(--teal)":"var(--clay)")+" "+Math.round((.2+.8*Math.abs(t))*100)+"%, "+base+")";}
   else cell.classList.add("missing");
   cell.title=dateLabel(rows[i].date)+" · "+label+": "+(v==null?"not available":(label.includes("average")||label.includes("participation")?fmt(v,1)+"%":(v>0?"+":"")+num(v)));
   cells.appendChild(cell);
  });
  row.appendChild(cells);host.appendChild(row);
 });
}
function renderTopSectors(){
 const rows=sectors.slice(0,7),max=Math.max(1,...rows.map(x=>Number(x.strength_score)||0));
 $("#top-sectors").innerHTML=rows.length?rows.map((s,i)=>'<li><span class="rank">'+(i+1)+'</span><div><div class="sector-name">'+esc(s.SECTOR)+'</div><div class="sector-meta"><span><b>'+num(s.stocks)+'</b> stocks</span><span>1D <b class="'+cls(s.avg_1d)+'">'+pct(s.avg_1d)+'</b></span><span>1W <b class="'+cls(s.avg_5d)+'">'+pct(s.avg_5d)+'</b></span><span>1M <b class="'+cls(s.avg_20d)+'">'+pct(s.avg_20d)+'</b></span><span>Above 20 DMA <b>'+pct(s.above_20dma)+'</b></span><span>Above 50 DMA <b>'+(s.above_50dma==null?"N/A":pct(s.above_50dma))+'</b></span></div></div><div><div class="scorebar"><i style="width:'+Math.max(2,Math.min(100,(Number(s.strength_score)||0)/max*100))+'%"></i></div><div class="score-num">'+fmt(s.strength_score)+'</div></div></li>').join(""):'<li class="empty">No sector classifications are available yet.</li>';
}
function renderHighLows(){
 const r=history.at(-1)||{};
 const prev=history.at(-2)||{},defs=[["1 month","1m"],["6 months","6m"],["52 weeks","52w"]];
 $("#high-low-body").innerHTML=defs.map(([label,k])=>{const h=r["new_high_"+k],l=r["new_low_"+k],net=h==null||l==null?null:h-l,yh=prev["new_high_"+k],yl=prev["new_low_"+k],yn=yh==null||yl==null?null:yh-yl,eligible=r["eligible_"+k];const show=v=>v==null?'<span class="missing-value" title="Not enough eligible symbols with a complete lookback">N/A</span>':num(v);return '<tr><td>'+label+' <span class="muted">('+num(eligible)+' eligible)</span></td><td class="num neg">'+show(l)+'</td><td class="num '+cls(net)+'">'+(net==null?show(null):(net>0?"+":"")+num(net))+'</td><td class="num pos">'+show(h)+'</td><td class="num '+cls(yn)+'">'+(yn==null?show(null):(yn>0?"+":"")+num(yn))+'</td></tr>';}).join("");
}
function renderFlow(){
 const rows=flow||[],ordered=["Large cap","Mid cap","Small cap","Micro cap"].map(k=>rows.find(r=>r.segment===k)).filter(Boolean);
 if(!ordered.length){$("#flow-lede").textContent="Segment comparison is not available yet.";$("#flow-table").innerHTML='<div class="empty">NSE constituent membership data is missing. The dashboard will not estimate segment membership.</div>';return;}
 const metrics=["avg_1d","avg_5d","avg_20d","above_20dma_pct","turnover_share_5d_pct","turnover_share_20d_pct","turnover_share_change_pp","stocks"];
 const scores={};ordered.forEach(r=>scores[r.segment]=0);
 metrics.forEach(key=>{const ranked=[...ordered].filter(r=>r[key]!=null&&Number.isFinite(Number(r[key]))).sort((a,b)=>Number(b[key])-Number(a[key]));ranked.forEach((r,i)=>scores[r.segment]+=(ordered.length-i));});
 const lead=[...ordered].sort((a,b)=>scores[b.segment]-scores[a.segment])[0];
 $("#flow-lede").textContent=lead.segment+" leads this snapshot with "+scores[lead.segment]+" relative points. Compare the four baskets below; turnover share describes traded activity, not verified net fund flows.";
 const cell=(r,key)=>{const v=r[key];if(v==null)return '<span class="missing-value" title="Insufficient eligible data">N/A</span>';if(key==="stocks")return num(v);if(key==="turnover_share_change_pp")return '<span class="'+cls(v)+'">'+(v>0?"+":"")+fmt(v)+" pp</span>";return '<span class="'+cls(v)+'">'+(key.includes("share")?fmt(v)+"%":pct(v))+'</span>';};
 const defs=[["Relative score",null],["1D average return","avg_1d"],["1W average return","avg_5d"],["1M average return","avg_20d"],["Above 20-DMA","above_20dma_pct"],["Turnover share · 5D","turnover_share_5d_pct"],["Turnover share · 20D","turnover_share_20d_pct"],["Change in 5D share","turnover_share_change_pp"],["Eligible constituents","stocks"]];
 $("#flow-table").innerHTML='<table class="flow-matrix"><thead><tr><th>Measure</th>'+ordered.map(r=>'<th class="num">'+esc(r.segment)+'<div class="muted">'+esc(r.index_proxy)+'</div></th>').join("")+'</tr></thead><tbody>'+defs.map(([label,key])=>'<tr><td><b>'+label+'</b></td>'+ordered.map(r=>'<td class="num">'+(key?cell(r,key):scores[r.segment]+" pts")+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
}
function chartUrl(symbol){
 const sym=encodeURIComponent(symbol);
 if(chartProvider==="dhan")return "https://charts.dhan.co/?symbol="+encodeURIComponent("NSE:"+symbol);
 if(chartProvider==="kite")return "https://www.tradingview.com/chart/?symbol=NSE%3A"+sym; 
 return "https://www.tradingview.com/chart/?symbol=NSE%3A"+sym;
}
function renderDailyGroups(){
 const rows=stocks.filter(s=>s.breakout_signal).sort((a,b)=>(b.rel_volume||0)-(a.rel_volume||0));
 const groups={};rows.forEach(r=>{const k=r.SECTOR||"Unclassified";(groups[k]||(groups[k]=[])).push(r);});
 const top=sectors.slice(0,7).map(x=>x.SECTOR);
 const names=Object.keys(groups).sort((a,b)=>{const ai=top.indexOf(a),bi=top.indexOf(b);return (ai<0?999:ai)-(bi<0?999:bi)||groups[b].length-groups[a].length;});
 $("#daily-count").textContent=num(rows.length)+" setups";
 $("#daily-groups").innerHTML=names.length?names.map(name=>{
  const list=groups[name],symbols=list.map(x=>x.symbol);
  return '<div class="setup-group"><div class="setup-group-head"><h3>'+esc(name)+' <span class="count">'+list.length+'</span>'+(top.includes(name)?'<span class="tag">Top 7</span>':'')+'</h3><button class="outline copy-symbols" type="button" data-symbols="'+esc(symbols.join(", "))+'">Copy</button></div><ul>'+list.map(r=>'<li><a target="_blank" rel="noopener" href="'+chartUrl(r.symbol)+'"><b>'+esc(r.symbol)+'</b></a><span>'+pct(r.ret_1d)+' · '+pct(r.ret_5d)+' · '+fmt(r.rel_volume)+'× vol</span></li>').join("")+'</ul></div>';
 }).join(""):'<div class="empty">No daily swing setups match the current rules.</div>';
}
function renderWeekly(){
 $("#weekly-count").textContent=num(weekly.length)+" setups";
 $("#weekly-table").innerHTML=table(weekly,[
  {label:"Symbol",render:r=>'<a class="symbol" target="_blank" rel="noopener" href="'+chartUrl(r.symbol)+'">'+esc(r.symbol)+'</a>'},
  {label:"Company",render:r=>esc(r.COMPANY||"—")},
  {label:"Sector",render:r=>esc(r.SECTOR||"Unclassified")},
  {label:"Week ending",render:r=>dateLabel(r.week_date)},
  {label:"Close",num:true,render:r=>fmt(r.close)},
  {label:"1W",num:true,render:r=>'<span class="'+cls(r.ret_1w)+'">'+pct(r.ret_1w)+'</span>'},
  {label:"4W",num:true,render:r=>'<span class="'+cls(r.ret_4w)+'">'+pct(r.ret_4w)+'</span>'},
  {label:"Rel vol",num:true,render:r=>fmt(r.rel_volume_10w)+"×"},
  {label:"From 52W high",num:true,render:r=>pct(r.near_52w_high_pct)},
  {label:"RS",num:true,render:r=>r.rs_rating==null?"Insufficient history":"RS "+num(r.rs_rating)}
 ],"No weekly setups match the current rules.");
}
function renderWeeklyOnly(){
 const dailySectors=new Set(stocks.filter(s=>s.breakout_signal).map(s=>s.SECTOR));
 const grouped={};weekly.filter(r=>!dailySectors.has(r.SECTOR)).forEach(r=>{const k=r.SECTOR||"Unclassified";grouped[k]=(grouped[k]||0)+1;});
 const rows=Object.entries(grouped).map(([SECTOR,stocks])=>({SECTOR,stocks})).sort((a,b)=>b.stocks-a.stocks);
 $("#weekly-only-table").innerHTML=table(rows,[{label:"Sector",key:"SECTOR"},{label:"Weekly setups",key:"stocks",num:true,render:r=>num(r.stocks)}],"Every weekly setup sector also has a daily setup, or no weekly setups are available.");
}
function renderSectorIndex(){
 $("#sector-index-table").innerHTML=table(sectors,[
  {label:"Sector proxy",render:r=>'<b>'+esc(r.SECTOR)+'</b>'},
  {label:"Constituents",num:true,render:r=>num(r.stocks)},
  {label:"1D",num:true,render:r=>'<span class="'+cls(r.avg_1d)+'">'+pct(r.avg_1d)+'</span>'},
  {label:"1W",num:true,render:r=>'<span class="'+cls(r.avg_5d)+'">'+pct(r.avg_5d)+'</span>'},
  {label:"1M",num:true,render:r=>'<span class="'+cls(r.avg_20d)+'">'+pct(r.avg_20d)+'</span>'},
  {label:"Strength score",num:true,render:r=>fmt(r.strength_score)}
 ]);
}
function renderHoldings(){
 const key="sd-holdings-v1";let held=[];try{held=JSON.parse(localStorage.getItem(key)||"[]");}catch(e){}
 held=[...new Set(held.map(x=>String(x).toUpperCase()))].filter(Boolean);
 $("#holding-count").textContent=held.length+" stocks";
 $("#holding-symbols").innerHTML=stocks.map(s=>'<option value="'+esc(s.symbol)+'">'+esc(s.COMPANY||"")+'</option>').join("");
 $("#holding-chips").innerHTML=held.map(s=>'<button class="holding-chip" type="button" data-remove="'+esc(s)+'">'+esc(s)+' ×</button>').join("");
 const rows=held.map(sym=>stocks.find(s=>s.symbol===sym)||{symbol:sym,COMPANY:"Not in latest NSE snapshot",SECTOR:"Not available"});
 $("#holding-table").innerHTML=table(rows,stockCols.filter(c=>["Symbol","Company","Close","1D","1W","1M","Rel vol","50 DMA"].includes(c.label)),"No symbols added yet. Add an NSE symbol above. A holding missing from the latest snapshot is shown as unavailable instead of being silently hidden.");
 try{localStorage.setItem(key,JSON.stringify(held));}catch(e){}
}
function setupHoldings(){
 $("#holding-add").addEventListener("click",()=>{const sym=$("#holding-input").value.trim().toUpperCase();if(!sym)return;let held=[];try{held=JSON.parse(localStorage.getItem("sd-holdings-v1")||"[]");}catch(e){}if(!held.includes(sym))held.push(sym);try{localStorage.setItem("sd-holdings-v1",JSON.stringify(held));}catch(e){}$("#holding-input").value="";renderHoldings();});
 $("#holding-input").addEventListener("keydown",e=>{if(e.key==="Enter")$("#holding-add").click();});
 $("#holding-chips").addEventListener("click",e=>{const b=e.target.closest("[data-remove]");if(!b)return;let held=[];try{held=JSON.parse(localStorage.getItem("sd-holdings-v1")||"[]");}catch(e){}held=held.filter(x=>x!==b.dataset.remove);try{localStorage.setItem("sd-holdings-v1",JSON.stringify(held));}catch(e){}renderHoldings();});
}
function setupSectionControls(){
 const hiddenKey="sd-hidden-sections-v1";let hidden=[];try{hidden=JSON.parse(localStorage.getItem(hiddenKey)||"[]");}catch(e){}
 const sections=[...document.querySelectorAll(".section, .market-strip")];
 sections.forEach(sec=>{const id=sec.id;if(!id)return;const head=sec.querySelector(".section-head");if(head&&!head.querySelector(".hide-section")){const b=document.createElement("button");b.type="button";b.className="outline hide-section";b.textContent="Hide ×";b.dataset.hide=id;head.appendChild(b);}sec.hidden=hidden.includes(id);});
 document.addEventListener("click",e=>{const b=e.target.closest("[data-hide]");if(!b)return;const id=b.dataset.hide;hidden=[...new Set([...hidden,id])];try{localStorage.setItem(hiddenKey,JSON.stringify(hidden));}catch(e){}const el=document.getElementById(id);if(el)el.hidden=true;});
 $("#show-all").addEventListener("click",()=>{hidden=[];try{localStorage.setItem(hiddenKey,"[]");}catch(e){}sections.forEach(x=>x.hidden=false);});
}
function setupChartProviders(){
 ["daily-providers","weekly-providers"].forEach(id=>{$("#"+id).addEventListener("click",e=>{const b=e.target.closest("[data-provider]");if(!b)return;chartProvider=b.dataset.provider;try{localStorage.setItem("sd-chart-provider",chartProvider);}catch(e){}document.querySelectorAll(".chart-providers button").forEach(x=>x.classList.toggle("active",x.dataset.provider===chartProvider));renderDailyGroups();renderWeekly();});});
 try{chartProvider=localStorage.getItem("sd-chart-provider")||"tv";}catch(e){} if(!["tv","dhan"].includes(chartProvider))chartProvider="tv";
 document.querySelectorAll(".chart-providers button").forEach(x=>x.classList.toggle("active",x.dataset.provider===chartProvider));
}
function renderSectorTable(){
 $("#sector-table").innerHTML=table(sectors,[
  {label:"Sector",key:"SECTOR",className:()=>"company"},
  {label:"Stocks",key:"stocks",num:true,render:r=>num(r.stocks)},
  {label:"Score",num:true,render:r=>fmt(r.strength_score)},
  {label:"1D avg",num:true,render:r=>'<span class="'+cls(r.avg_1d)+'">'+pct(r.avg_1d)+'</span>'},
  {label:"1W avg",num:true,render:r=>'<span class="'+cls(r.avg_5d)+'">'+pct(r.avg_5d)+'</span>'},
  {label:"1M avg",num:true,render:r=>'<span class="'+cls(r.avg_20d)+'">'+pct(r.avg_20d)+'</span>'},
  {label:"Above 20 DMA",num:true,render:r=>pct(r.above_20dma)},
  {label:"Above 50 DMA",num:true,render:r=>r.above_50dma==null?"N/A":pct(r.above_50dma)},
  {label:"Advancing",num:true,render:r=>pct(r.advancing)}
 ]);
}
function renderSectorStocks(){
 const top=sectors.slice(0,7).map(s=>s.SECTOR);
 $("#sector-stock-groups").innerHTML=top.map((name,i)=>{
  const rows=stocks.filter(s=>s.SECTOR===name).sort((a,b)=>(b.rs_rating??-999)-(a.rs_rating??-999)).slice(0,5);
  return '<div class="stock-group"><h3><span class="rank">'+(i+1)+'</span> '+esc(name)+'</h3>'+table(rows,[
   {label:"Stock",render:r=>'<span class="symbol">'+esc(r.symbol)+'</span>'},
   {label:"1D",num:true,render:r=>'<span class="'+cls(r.ret_1d)+'">'+pct(r.ret_1d)+'</span>'},
   {label:"1W",num:true,render:r=>'<span class="'+cls(r.ret_5d)+'">'+pct(r.ret_5d)+'</span>'},
   {label:"1M",num:true,render:r=>'<span class="'+cls(r.ret_20d)+'">'+pct(r.ret_20d)+'</span>'},
   {label:"From 52W high",num:true,render:r=>pct(r.near_52w_high_pct)},
   {label:"RS",num:true,render:r=>r.rs_rating==null?"—":"RS "+num(r.rs_rating)},
   {label:"₹ Cr",num:true,render:r=>r.traded_value==null?"N/A":fmt(Number(r.traded_value)/100,1)}
  ],"No current stocks in this sector.")+'</div>';
 }).join("")||'<div class="empty">No sector leaders available.</div>';
}
function renderSetups(){
 const rows=stocks.filter(s=>s.breakout_signal).sort((a,b)=>(b.rel_volume||0)-(a.rel_volume||0));
 $("#setup-count").textContent=num(rows.length)+" setups";
 $("#setup-table").innerHTML=table(rows,stockCols.filter(c=>["Symbol","Company","Sector","Close","1D","1W","1M","Rel vol","Delivery"].includes(c.label)),"No breakout setups match the current rules.");
}
function filteredStocks(){
 const q=$("#search").value.trim().toUpperCase(),sec=$("#sector-filter").value,filter=$("#signal-filter").value;
 return stocks.filter(s=>(!q||String(s.symbol||"").includes(q)||String(s.COMPANY||"").toUpperCase().includes(q))&&(!sec||s.SECTOR===sec)&&(!filter||(filter==="above"?s.above_sma50===true:filter==="breakout"?s.breakout_signal:filter==="high"?s.near_52w_high_pct!=null&&s.near_52w_high_pct>=-5:filter==="volume"?s.rel_volume>=1.5:false)));
}
function renderStocks(){
 const rows=filteredStocks();$("#stock-count").textContent=num(rows.length)+" stocks";
 $("#stock-table").innerHTML=table(rows.slice(0,500),stockCols,"No stocks match these filters.");
 if(rows.length>500)$("#stock-table").insertAdjacentHTML("beforeend",'<p class="fine">Showing first 500 of '+num(rows.length)+' matching stocks. Narrow your search to see more.</p>');
}
function renderBacktest(){
 const st=backtest.stats||{};
 $("#bt-metrics").innerHTML=[["Signals",num(st.signals)],["5D win rate",st.win_rate_5d==null?"N/A":pct(st.win_rate_5d)],["Average 5D",pct(st.avg_return_5d)],["Average 20D",pct(st.avg_return_20d)]].map(([k,v])=>'<div class="stat"><span>'+k+'</span><b>'+v+'</b></div>').join("");
 $("#bt-table").innerHTML=table(backtest.trades||[],[
  {label:"Signal date",key:"date"},{label:"Symbol",render:r=>'<span class="symbol">'+esc(r.symbol)+'</span>'},{label:"Sector",key:"SECTOR"},
  {label:"Entry open",num:true,render:r=>fmt(r.entry_open)},{label:"Rel vol",num:true,render:r=>fmt(r.rel_volume)+"×"},
  {label:"5D return",num:true,render:r=>'<span class="'+cls(r.return_5d_pct)+'">'+pct(r.return_5d_pct)+'</span>'},
  {label:"10D return",num:true,render:r=>'<span class="'+cls(r.return_10d_pct)+'">'+pct(r.return_10d_pct)+'</span>'},
  {label:"20D return",num:true,render:r=>'<span class="'+cls(r.return_20d_pct)+'">'+pct(r.return_20d_pct)+'</span>'}
 ],"No completed breakout signals in the current history.");
}
function calcPosition(){
 const capital=Number($("#capital").value),riskPct=Number($("#risk-pct").value),entry=Number($("#entry").value),stop=Number($("#stop").value),dir=$("#direction").value,mode=$("#sizing-mode").value;
 const amount=Number($("#amount-value").value),amountPct=Number($("#amount-pct").value),maxPct=Number($("#max-position").value);
 const valid=capital>0&&entry>0&&stop>0&&((dir==="long"&&stop<entry)||(dir==="short"&&stop>entry));
 const money=n=>n==null||!Number.isFinite(n)?"—":"₹"+Number(n).toLocaleString("en-IN",{maximumFractionDigits:0});
 if(!valid){$("#quantity").textContent="—";$("#position-value").textContent="—";$("#planned-risk").textContent="—";$("#capital-used").textContent="—";$("#risk-per-share").textContent="—";$("#calc-note").textContent="Enter valid prices. Long trades need a stop below entry; short trades need a stop above entry.";$("#calc-copy").disabled=true;$("#targets-table").innerHTML='<tr><td colspan="4">Enter entry and stop-loss prices.</td></tr>';return;}
 const per=Math.abs(entry-stop),riskBudget=capital*riskPct/100,investBudget=amount>0?amount:capital*amountPct/100;
 let qty=mode==="risk"?Math.floor(riskBudget/per):Math.floor(investBudget/entry),capped=false;
 if(mode==="risk"&&maxPct>0){const maxQty=Math.floor(capital*maxPct/100/entry);if(maxQty<qty){qty=maxQty;capped=true;}}
 const value=qty*entry,risk=qty*per,used=value/capital*100;
 $("#quantity").textContent=num(qty);$("#quantity-unit").textContent=qty===1?"share":"shares";$("#position-value").textContent=money(value);$("#planned-risk").textContent=money(risk);$("#capital-used").textContent=fmt(used,2)+"%";$("#risk-per-share").textContent=money(per);
 $("#calc-note").textContent=qty<1?"Your budget is too small for one share at this stop distance.":(capped?"Position capped at "+fmt(maxPct,1)+"% of capital. Actual risk is below the selected risk budget.":"1R = "+money(per)+" per share · "+(mode==="risk"?"Risk-budget sizing":"Investment-amount sizing")+".");
 $("calc-copy").disabled=qty<1;
 const sign=dir==="long"?1:-1;
 $("#targets-table").innerHTML=[1,2,3,4,5].map(r=>{const price=entry+sign*r*per,profit=qty*r*per;return '<tr><td>'+r+'R</td><td class="num">'+money(price)+'</td><td class="num">'+(sign>0?"+":"−")+fmt(r*per/entry*100,2)+'%</td><td class="num pos">'+money(profit)+'</td></tr>';}).join("");
}
function setupCalculator(){
 const ids=["capital","risk-pct","entry","stop","direction","sizing-mode","amount-value","amount-pct","max-position","calc-symbol"];
 const key="sd-position-v2";
 try{const saved=JSON.parse(localStorage.getItem(key)||"{}");ids.forEach(id=>{if(saved[id]!=null)$("#"+id).value=saved[id];});}catch(e){}
 const save=()=>{const data={};ids.forEach(id=>data[id]=$("#"+id).value);try{localStorage.setItem(key,JSON.stringify(data));}catch(e){}};
 ids.forEach(id=>$("#"+id).addEventListener("input",()=>{save();calcPosition();}));
 $("#calc-clear").addEventListener("click",()=>{$("#calc-symbol").value="";$("#entry").value="";$("#stop").value="";save();calcPosition();});
 $("#calc-copy").addEventListener("click",()=>{const text=$("#calc-symbol").value.trim().toUpperCase()+" "+$("#direction").value.toUpperCase()+" "+$("#quantity").textContent+" shares @ ₹"+$("#entry").value+" · SL ₹"+$("#stop").value+" · Risk "+$("#planned-risk").textContent+" · Position "+$("#position-value").textContent; if(navigator.clipboard?.writeText)navigator.clipboard.writeText(text).then(()=>{$("#calc-copy-status").textContent="Copied";}).catch(()=>{$("#calc-copy-status").textContent="Copy unavailable";});});
}
function updateMarketStatus(){
 const now=new Date(),ist=new Date(now.getTime()+(now.getTimezoneOffset()+330)*60000),wd=ist.getDay(),mins=ist.getHours()*60+ist.getMinutes();
 const open=wd>0&&wd<6&&mins>=555&&mins<930;
 $("#market-status").textContent=(open?"Market open":"Market closed")+" · NSE weekday hours estimate · 09:15–15:30 IST (holidays not applied)";
}
function setupInstall(){
 if("serviceWorker" in navigator)navigator.serviceWorker.register("./sw.js").catch(()=>{});
 const banner=$("#install-banner"),btn=$("#install-app"),help=$("#install-help");let promptEvent=null;
 const standalone=(window.matchMedia&&window.matchMedia("(display-mode: standalone)").matches)||navigator.standalone===true;
 if(standalone){banner.hidden=true;return;}
 window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();promptEvent=e;banner.hidden=false;btn.hidden=false;help.textContent="Install Sector Desk on your device for quick access.";});
 window.addEventListener("appinstalled",()=>{banner.hidden=true;promptEvent=null;});
 const ios=/iPhone|iPad|iPod/i.test(navigator.userAgent);
 if(ios){banner.hidden=false;btn.hidden=true;help.textContent="On iPhone or iPad: open Share, then choose Add to Home Screen.";}
 btn.addEventListener("click",async()=>{if(!promptEvent)return;promptEvent.prompt();try{await promptEvent.userChoice;}catch(e){}promptEvent=null;banner.hidden=true;});
 $("#install-dismiss").addEventListener("click",()=>{banner.hidden=true;try{sessionStorage.setItem("sd-install-dismissed","1");}catch(e){}});
 try{if(sessionStorage.getItem("sd-install-dismissed")==="1")banner.hidden=true;}catch(e){}
}
function setupControls(){
 setupHoldings();setupSectionControls();setupChartProviders();setupInstall();
 $$("[data-range]").forEach(b=>b.addEventListener("click",()=>{histRange=Number(b.dataset.range);$$("[data-range]").forEach(x=>x.classList.toggle("active",x===b));renderHistory();}));
 $$("[data-heat]").forEach(b=>b.addEventListener("click",()=>{heatRange=Number(b.dataset.heat);$$("[data-heat]").forEach(x=>x.classList.toggle("active",x===b));renderHeatmap();}));
 ["search","sector-filter","signal-filter"].forEach(id=>$("#"+id).addEventListener(id==="search"?"input":"change",renderStocks));
 setupCalculator();
 $("#refresh").addEventListener("click",load);
 $("#copy-weekly").addEventListener("click",()=>{const symbols=weekly.map(r=>r.symbol).filter(Boolean).join(", ");if(navigator.clipboard?.writeText)navigator.clipboard.writeText(symbols).then(()=>{$("#weekly-copy-status").textContent="Copied "+weekly.length+" symbols";}).catch(()=>{$("#weekly-copy-status").textContent="Copy unavailable";});});
 $("#theme").addEventListener("click",()=>{const dark=document.documentElement.dataset.theme!=="dark";document.documentElement.dataset.theme=dark?"dark":"light";try{localStorage.setItem("sd-theme",dark?"dark":"light");}catch(e){}$("#theme").textContent=dark?"Light mode":"Dark mode";});
}
try{if(localStorage.getItem("sd-theme")==="dark"){document.documentElement.dataset.theme="dark";$("#theme").textContent="Light mode";}}catch(e){}
setupControls();
document.addEventListener("click",e=>{const b=e.target.closest(".copy-symbols");if(!b)return;const text=b.dataset.symbols||"";if(navigator.clipboard?.writeText)navigator.clipboard.writeText(text).then(()=>{b.textContent="Copied";setTimeout(()=>b.textContent="Copy",1400);}).catch(()=>{});});
load();
