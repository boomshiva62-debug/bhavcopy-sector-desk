const $lead=s=>document.querySelector(s);
const leadFmt=(v,d=0)=>v==null||!Number.isFinite(Number(v))?"—":Number(v).toFixed(d);
const leadEsc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let leadership=null;
function renderIndustryBoard(){
 if(!leadership)return;
 const q=$lead("#industry-search").value.trim().toLowerCase(),status=$lead("#industry-status").value;
 const rows=(leadership.industries||[]).filter(r=>(!status||r.status===status)&&(!q||(r.industry+" "+(r.leaders||[]).map(s=>s.symbol).join(" ")).toLowerCase().includes(q)));
 const counts=leadership.counts||{};
 $lead("#industry-counts").innerHTML=["Leader","Emerging","Fading","Neutral","Lagging"].map(k=>'<div class="leadership-kpi '+k.toLowerCase()+'"><span>'+k+'</span><b>'+Number(counts[k]||0)+'</b></div>').join("");
 const cols=[["Industry / category",r=>'<span class="industry-name">'+leadEsc(r.industry)+'</span>'],["Status",r=>'<span class="status-pill '+r.status.toLowerCase().replace(/\s/g,"-")+'">'+leadEsc(r.status)+'</span>'],["P (eligible)",r=>leadFmt(r.P)+" ("+leadFmt(r.eligible_counts?.P,0)+")"],["H (eligible)",r=>leadFmt(r.H)+" ("+leadFmt(r.eligible_counts?.H,0)+")"],["T (eligible)",r=>leadFmt(r.T)+" ("+leadFmt(r.eligible_counts?.T,0)+")"],["M (eligible)",r=>leadFmt(r.M)+" ("+leadFmt(r.eligible_counts?.M,0)+")"],["Strength",r=>'<span class="score-cell">'+leadFmt(r.score,1)+'</span>'],["21D Δ",r=>{const v=r.score_change_21d;return v==null?"—":'<span class="'+(v>0?"change-up":v<0?"change-down":"")+'">'+(v>0?"+":"")+leadFmt(v,1)+'</span>'}],["Participation Δ",r=>r.participation_change_21d==null?"—":'<span class="'+(r.participation_change_21d>0?"change-up":r.participation_change_21d<0?"change-down":"")+'">'+(r.participation_change_21d>0?"+":"")+leadFmt(r.participation_change_21d,1)+' pt</span>'],["Sample",r=>leadFmt(r.stocks)+" · "+leadEsc(r.sample_quality||"")],["Source mix",r=>Object.entries(r.classification_sources||{}).map(([k,v])=>leadEsc(k)+": "+leadFmt(v,0)).join(" | ")],["Leading stocks",r=>(r.leaders||[]).map(s=>'<span class="leader-chip" title="Leadership score '+leadFmt(s.score,1)+'">'+leadEsc(s.symbol)+'</span>').join("")||"—"]];
 $lead("#industry-table").innerHTML=rows.length?'<table class="radar-table leadership-table"><thead><tr>'+cols.map(c=>'<th>'+c[0]+'</th>').join("")+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+cols.map(c=>'<td>'+c[1](r)+'</td>').join("")+'</tr>').join("")+'</tbody></table>':'<div class="empty">No industries match this filter.</div>';
}
async function loadIndustryBoard(){
 try{
  const r=await fetch("data/dashboard/industry_leadership.json?v="+Date.now(),{cache:"no-store"});
  if(!r.ok)throw new Error("Industry leadership data is not yet published.");
  leadership=await r.json();
  $lead("#industry-asof").textContent="EOD · "+(leadership.as_of||"—")+" · "+(leadership.industry_count||0)+" industries";
  const note=$lead("#industry-method-note");
  if(note) note.textContent=leadership.classification_note||"Source quality varies by group. Check the source mix and sample size before interpreting this as an official industry classification.";
  renderIndustryBoard();
 }catch(e){$lead("#industry-table").innerHTML='<div class="empty">'+leadEsc(e.message)+' Run the Market Intelligence EOD workflow to generate it.</div>';}
}
$lead("#industry-search").addEventListener("input",renderIndustryBoard);
$lead("#industry-status").addEventListener("change",renderIndustryBoard);
loadIndustryBoard();