"use strict";
const $=id=>document.getElementById(id);
let auth="", ownerVerified=false, ownerEpoch=0, config=null, refreshId=0, historyId=0, mutation=false, lastItems=[];
const create=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const stamp=value=>value?new Date(value).toLocaleString():"—";
async function api(path,options={}){
  const response=await fetch(path,{cache:"no-store",...options,headers:{...(auth?{Authorization:"Bearer "+auth}:{}),...options.headers}});
  if(!response.ok){const data=await response.json().catch(()=>({}));const message=typeof data.detail==="string"?data.detail:"Request failed ("+response.status+")";const error=new Error(message);error.code=response.status;throw error}
  return response.status===204?null:response.json()
}
function state(t){return t.up===null?"Pending":t.stale?"Stale":t.up?"Up":"Down"}
function clearHistory(){historyId++;$("history-title").textContent="Check history";$("history-note").textContent="";$("history-rows").replaceChildren();if($("history").open)$("history").close()}
function invalidateOwner(){ownerEpoch++;ownerVerified=false;auth="";$("token").value="";refreshId++;clearHistory();clearData();$("add-form").reset();$("error").textContent="";$("notice").textContent="Owner session cleared.";controls();$("refresh").disabled=false}
function ownerDenial(error){return error.code===401||error.code===503}
function clearData(){lastItems=[];$("rows").replaceChildren(create("p","No verified data in this session.","muted"));for(const id of ["total","up","down","unknown"])$(id).textContent="—";$("synced").textContent=""}
function render(items){
  lastItems=items;const counts={Up:0,Down:0,Pending:0,Stale:0};
  const cards=items.map(t=>{
    const status=state(t);counts[status]++;const card=create("article",undefined,"target-card"),head=create("div",undefined,"section-title"),left=create("div");
    left.append(create("h3",t.name),create("p",t.url,"url"));head.append(left,create("span",status,"pill "+status.toLowerCase()));card.append(head);
    const grid=create("div",undefined,"details");for(const [label,value] of [["Last latency",t.latency_ms===null?"—":Math.round(t.latency_ms)+" ms"],["Observed uptime",t.uptime_percent===null?"—":t.uptime_percent.toFixed(1)+"%"],["Sample",t.sample_count+"/100"],["Interval",t.interval_seconds+"s"]]){const cell=create("div");cell.append(create("small",label),create("strong",value));grid.append(cell)}card.append(grid,create("p","Last check: "+stamp(t.last_checked_at),"muted"));if(t.error)card.append(create("p","Last error: "+t.error,"error"));
    const actions=create("div",undefined,"actions"),history=create("button","Check history","secondary");history.onclick=()=>showHistory(t);actions.append(history);
    if(config?.management_enabled&&ownerVerified){const del=create("button","Delete","danger");del.onclick=()=>removeTarget(t);actions.append(del)}
    card.append(actions);return card;
  });
  $("rows").replaceChildren(...(cards.length?cards:[create("p","No targets yet. Connect as owner to add one.","muted")]));
  $("total").textContent=items.length;$("up").textContent=counts.Up;$("down").textContent=counts.Down;$("unknown").textContent=counts.Pending+counts.Stale;
}
function controls(){const enabled=!!(config?.management_enabled&&ownerVerified&&!mutation);for(const e of $("add-form").elements)e.disabled=!enabled;}
async function refresh(){
  const request=++refreshId;$("refresh").disabled=true;
  try {
    const c=await api("/api/config");if(request!==refreshId)return;config=c;
    if(auth){try{const access=await api("/api/access");if(request!==refreshId)return;ownerVerified=access.can_manage===true}catch(error){if(request!==refreshId)return;ownerVerified=false;if(ownerDenial(error)){invalidateOwner();$("error").textContent=error.message;return}throw error}}else ownerVerified=false;
    controls();
    $("notice").textContent=(c.poller_enabled?"Polling enabled (wake every "+c.poll_seconds+"s).":"Polling disabled.")+" "+(c.public_read?"Public read view.":"Owner-only target view.")+(c.management_enabled?"":" Management not configured.");
    const items=await api("/api/summary");if(request!==refreshId)return;render(items);$("synced").textContent="Refreshed "+stamp(Date.now());$("error").textContent="";
  } catch(error){if(request!==refreshId)return;if(ownerDenial(error)){invalidateOwner();$("error").textContent=error.message}else{controls();$("error").textContent="Refresh failed: "+error.message+" — previous readings are not current.";if(lastItems.length)render(lastItems.map(t=>({...t,stale:true})));}}
  finally{if(request===refreshId)$("refresh").disabled=false}
}
$("auth-form").onsubmit=e=>{e.preventDefault();const token=$("token").value;invalidateOwner();auth=token;refresh()};
$("disconnect").onclick=()=>{invalidateOwner();refresh()};
$("refresh").onclick=refresh;
$("add-form").onsubmit=async e=>{e.preventDefault();if(mutation||!ownerVerified)return;mutation=true;controls();const owner=ownerEpoch;try{await api("/api/targets",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:$("name").value.trim(),url:$("url").value.trim(),interval_seconds:Number($("interval").value)})});if(owner!==ownerEpoch)return;$("add-form").reset();await refresh()}catch(error){if(owner===ownerEpoch){if(ownerDenial(error))invalidateOwner();$("error").textContent=error.message}}finally{mutation=false;controls()}};
async function removeTarget(t){if(mutation||!ownerVerified||!confirm("Delete "+t.name+" and its recorded checks?"))return;mutation=true;controls();const owner=ownerEpoch;try{await api("/api/targets/"+t.id,{method:"DELETE"});if(ownerEpoch===owner)await refresh()}catch(error){if(ownerEpoch===owner){if(ownerDenial(error))invalidateOwner();$("error").textContent=error.message}}finally{mutation=false;controls()}}
async function showHistory(t){const id=++historyId;$("history-title").textContent=t.name+" · checks";$("history-note").textContent="Loading recorded checks…";$("history-rows").replaceChildren();if(!$("history").open)$("history").showModal();try{const checks=await api("/api/targets/"+t.id+"/checks?limit=50");if(id!==historyId)return;$("history-note").textContent=checks.length?checks.length+" recent checks, newest first.":"No recorded checks yet.";$("history-rows").replaceChildren(...checks.map(c=>{const row=create("div",undefined,"history-row");row.append(create("span",c.up?"Up":"Down","pill "+(c.up?"up":"down")),create("span",stamp(c.checked_at)),create("span",c.status_code===null?c.error||"Error":"HTTP "+c.status_code),create("span",Math.round(c.latency_ms)+" ms"));return row}))}catch(error){if(id===historyId){if(ownerDenial(error)){invalidateOwner();$("error").textContent=error.message}else $("history-note").textContent=error.message}}}
$("history-close").onclick=clearHistory;$("history").addEventListener("close",()=>{if(!$("history").open)clearHistory()});
document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh()});
window.addEventListener("pagehide",()=>{invalidateOwner()});
controls();refresh();setInterval(()=>{if(!document.hidden&&!mutation)refresh()},15000);
