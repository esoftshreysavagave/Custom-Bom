(()=>{var se=Object.defineProperty,ne=Object.defineProperties;var pe=Object.getOwnPropertyDescriptors;var M=Object.getOwnPropertySymbols;var re=Object.prototype.hasOwnProperty,ce=Object.prototype.propertyIsEnumerable;var W=(u,s,f)=>s in u?se(u,s,{enumerable:!0,configurable:!0,writable:!0,value:f}):u[s]=f,B=(u,s)=>{for(var f in s||(s={}))re.call(s,f)&&W(u,f,s[f]);if(M)for(var f of M(s))ce.call(s,f)&&W(u,f,s[f]);return u},Q=(u,s)=>ne(u,pe(s));frappe.pages["production-analytics"].on_page_load=function(u){var s=frappe.ui.make_app_page({parent:u,title:__("Production Analytics Dashboard"),single_column:!0});ue();let f=s.add_field({fieldname:"from_date",label:__("From Date"),fieldtype:"Date",change:()=>y()}),z=s.add_field({fieldname:"to_date",label:__("To Date"),fieldtype:"Date",change:()=>y()}),I=s.add_field({fieldname:"warehouse",label:__("Warehouse"),fieldtype:"Link",options:"Warehouse",change:()=>y()}),D=s.add_field({fieldname:"workstation",label:__("Workstation"),fieldtype:"Link",options:"Workstation",change:()=>y()}),j=s.add_field({fieldname:"status",label:__("Plan Status"),fieldtype:"Select",options:`
Draft
Submitted
In Process
Completed
Cancelled
Stopped
Delayed`,change:()=>y()}),N=s.add_field({fieldname:"production_plan",label:__("Production Plan"),fieldtype:"Link",options:"Production Plan",change:()=>y()});s.set_primary_action(__("Refresh Now"),()=>S(),"refresh"),s.set_secondary_action(__("Reset Filters"),()=>H(),"close");var J=$('<div class="prod-dash"></div>').appendTo(s.main);J.html(`
        <div class="prod-last-updated">
            <span>Last updated: <strong id="pd-last-ts">\u2014</strong></span>
            <span id="pd-active-filters" class="pd-active-filter-bar"></span>
        </div>

        <div class="pd-tabs">
            <div class="pd-tab active" id="tab-btn-plan" onclick="pd_switch_tab('plan')">Production Plan Overview</div>
            <div class="pd-tab" id="tab-btn-jc" onclick="pd_switch_tab('jc')">Lifecycle Drill-down</div>
        </div>

        <div id="tab-content-plan" class="pd-tab-pane active">
            <!-- Row 1: Production Plan KPIs -->
            <div class="pd-kpi-row" id="pd-plan-kpis">
            <div class="pd-kpi loading" id="pkpi-active"><div class="pd-kpi-icon">\u{1F3ED}</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Active Plans</div></div>
            <div class="pd-kpi loading" id="pkpi-planned"><div class="pd-kpi-icon">\u{1F4E6}</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Planned Qty</div></div>
            <div class="pd-kpi loading" id="pkpi-produced"><div class="pd-kpi-icon">\u2705</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Produced Qty</div></div>
            <div class="pd-kpi loading" id="pkpi-pct"><div class="pd-kpi-icon">\u{1F4CA}</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Completion %</div></div>
            <div class="pd-kpi loading" id="pkpi-delayed"><div class="pd-kpi-icon">\u26A0\uFE0F</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Delayed Plans</div></div>
            <div class="pd-kpi loading" id="pkpi-mrs"><div class="pd-kpi-icon">\u{1F4DD}</div><div class="pd-kpi-val">\u2014</div><div class="pd-kpi-label">Open MRs</div></div>
        </div>

        <!-- Row 2: Bar + Donut -->
        <div class="pd-row-2col">
            <div class="pd-chart-card">
                <div class="pd-chart-title">Item-wise Planned vs Produced</div>
                <div id="chart-item-bar" class="pd-chart-body"></div>
            </div>
            <div class="pd-chart-card">
                <div class="pd-chart-title">Plan Status Distribution</div>
                <div id="chart-plan-donut" class="pd-chart-body"></div>
            </div>
        </div>

        <!-- Row 3: Line + Gauge -->
        <div class="pd-row-2col">
            <div class="pd-chart-card">
                <div class="pd-chart-title">Production Trend (Monthly)</div>
                <div id="chart-trend-line" class="pd-chart-body"></div>
            </div>
            <div class="pd-chart-card">
                <div class="pd-chart-title">Overall Completion</div>
                <div id="chart-completion-gauge" class="pd-chart-body pd-gauge-wrap"></div>
            </div>
        </div>

        <!-- Row 4: Item-wise table -->
        <div class="pd-chart-card pd-table-card">
            <div class="pd-chart-title">Item-wise Planned vs Produced</div>
            <div class="pd-table-wrap"><table class="pd-table" id="tbl-item-wise">
                <thead><tr><th>Item Code</th><th>Item Name</th><th class="num">Planned Qty</th><th class="num">Produced Qty</th><th class="num">Completion %</th></tr></thead>
                <tbody id="tbl-item-wise-body"><tr><td colspan="5" class="pd-empty">Loading\u2026</td></tr></tbody>
            </table></div>
        </div>

        </div><!-- End Tab Plan -->

        <div id="tab-content-jc" class="pd-tab-pane" style="display:none;">
            <!-- In-Depth Drill-down -->
            <div class="pd-chart-card">
                <div class="pd-chart-title" style="margin-bottom:0;">Production Lifecycle Drill-down</div>
                <div id="drilldown-wrap" class="pd-drilldown"></div>
            </div>
        </div><!-- End Tab JC -->
    `);let b={},E=null,p={},r={},O=null,m="esoft_custom_bom.api.production_analytics.";function L(){return{from_date:f.get_value(),to_date:z.get_value(),warehouse:I.get_value(),workstation:D.get_value(),status:j.get_value(),production_plan:N.get_value()}}function g(e,t=0){return e==null?"\u2014":parseFloat(e).toFixed(t).replace(/\B(?=(\d{3})+(?!\d))/g,",")}function w(e){if(b[e]){try{b[e].destroy()}catch(t){}b[e]=null}}function k(e){$(e).html('<div class="pd-spinner"></div>')}function y(){p=L(),r={},O=null,S(),te(),U()}function H(){f.set_value(""),z.set_value(""),I.set_value(""),D.set_value(""),j.set_value(""),N.set_value(""),r={},O=null,y()}function U(){let e=Object.entries(p).filter(([,t])=>t).map(([t,d])=>`<span class="pd-filter-chip">${t.replace(/_/g," ")}: <strong>${d}</strong></span>`).join("");$("#pd-active-filters").html(e)}function S(){p=L(),K(),V(),Y(),X(),ee(),F(),$("#pd-last-ts").text(frappe.datetime.now_time())}function G(){E&&clearInterval(E),E=setInterval(()=>{if(document.hidden)return;F();let e=frappe.datetime.now_time();$("#pd-last-ts").text(e),frappe.show_alert({message:__(`Drill-down refreshed at ${e}`),indicator:"blue"},3)},5*60*1e3)}function K(){["pkpi-active","pkpi-planned","pkpi-produced","pkpi-pct","pkpi-delayed","pkpi-mrs"].forEach(e=>$("#"+e).addClass("loading")),frappe.call({method:m+"get_production_plan_kpis",args:p,callback:e=>{if(!e.message)return;let t=e.message;_("pkpi-active",t.active_plans,""),_("pkpi-planned",t.planned_qty,"",0),_("pkpi-produced",t.produced_qty,"",0),_("pkpi-pct",t.completion_pct,"%",1),_("pkpi-delayed",t.delayed_plans,"",0,t.delayed_plans>0?"danger":""),_("pkpi-mrs",t.open_mrs,"")}})}function _(e,t,d,a=0,o=""){let i=$("#"+e);i.removeClass("loading danger warning"),o&&i.addClass(o),i.find(".pd-kpi-val").text(g(t,a)+d)}function V(){k("#chart-item-bar"),frappe.call({method:m+"get_item_wise_planned_vs_produced",args:p,callback:e=>{w("item_bar"),$("#chart-item-bar").empty();let t=(e.message||[]).slice(0,15);if(!t.length){$("#chart-item-bar").html('<div class="pd-empty">No data</div>');return}b.item_bar=new frappe.Chart("#chart-item-bar",{data:{labels:t.map(a=>a.item_code),datasets:[{name:"Planned",values:t.map(a=>a.planned_qty)},{name:"Produced",values:t.map(a=>a.produced_qty)}]},type:"bar",height:280,colors:["#4299e1","#48bb78"],barOptions:{spaceRatio:.3}});let d=document.getElementById("chart-item-bar");d&&d.addEventListener("click",()=>{setTimeout(()=>{var o;let a=d.querySelector(".x.axis .tick.highlight text, .dataset-units rect.selected");if(a){let i=a.textContent.trim();O=i,$("#tbl-item-wise-body tr").each(function(){let h=$(this).find("td:first a").text().trim();$(this).toggleClass("pd-row-highlight",h===i)}),(o=$("#tbl-item-wise-body .pd-row-highlight")[0])==null||o.scrollIntoView({behavior:"smooth",block:"nearest"})}},100)})}})}function Y(){k("#chart-plan-donut"),frappe.call({method:m+"get_chart_plan_status_distribution",args:p,callback:e=>{w("plan_donut"),$("#chart-plan-donut").empty();let t=e.message||[];if(!t.length){$("#chart-plan-donut").html('<div class="pd-empty">No data</div>');return}b.plan_donut=new frappe.Chart("#chart-plan-donut",{data:{labels:t.map(a=>a.status),datasets:[{values:t.map(a=>a.count)}]},type:"donut",height:280,colors:["#4299e1","#48bb78","#ed8936","#e53e3e","#a0aec0","#9f7aea"]});let d=document.getElementById("chart-plan-donut");d&&d.addEventListener("click",()=>{setTimeout(()=>{let a=d.querySelector(".legend-dataset-text.highlighted, path.active");if(!a)return;let o=a.textContent.trim(),i=t.find(h=>h.status===o);i&&(j.set_value(i.status),y())},100)})}})}function X(){k("#chart-trend-line"),frappe.call({method:m+"get_chart_production_trend",args:p,callback:e=>{w("trend_line"),$("#chart-trend-line").empty();let t=e.message||[];if(!t.length){$("#chart-trend-line").html('<div class="pd-empty">No data</div>');return}b.trend_line=new frappe.Chart("#chart-trend-line",{data:{labels:t.map(d=>d.month),datasets:[{name:"Planned",values:t.map(d=>d.planned_qty)},{name:"Produced",values:t.map(d=>d.produced_qty)}]},type:"line",height:280,colors:["#4299e1","#48bb78"],lineOptions:{hideDots:0,regionFill:1}})}})}function Z(e){e=Math.min(100,Math.max(0,e||0));let t=e>=80?"#48bb78":e>=50?"#ed8936":"#e53e3e",d=54,a=2*Math.PI*d,o=e/100*a;$("#chart-completion-gauge").html(`
            <div class="pd-gauge">
                <svg width="140" height="140" viewBox="0 0 140 140">
                    <circle cx="70" cy="70" r="${d}" fill="none" stroke="#e2e8f0" stroke-width="12"/>
                    <circle cx="70" cy="70" r="${d}" fill="none" stroke="${t}" stroke-width="12"
                        stroke-dasharray="${o} ${a}" stroke-dashoffset="${a/4}"
                        stroke-linecap="round" style="transition:stroke-dasharray .6s ease"/>
                </svg>
                <div class="pd-gauge-center">
                    <span class="pd-gauge-pct" style="color:${t}">${e.toFixed(1)}%</span>
                    <span class="pd-gauge-sub">Overall</span>
                </div>
            </div>
        `)}function ee(){frappe.call({method:m+"get_item_wise_planned_vs_produced",args:p,callback:e=>{let t=e.message||[],d=t.map(i=>`
                <tr>
                    <td><a onclick="frappe.set_route('List','Item',{item_code:'${i.item_code}'})">${i.item_code}</a></td>
                    <td>${i.item_name||""}</td>
                    <td class="num">${g(i.planned_qty,0)}</td>
                    <td class="num">${g(i.produced_qty,0)}</td>
                    <td class="num">
                        <div class="pd-progress-wrap">
                            <div class="pd-progress-bar" style="width:${Math.min(100,i.completion_pct||0)}%;background:${(i.completion_pct||0)>=80?"#48bb78":(i.completion_pct||0)>=50?"#ed8936":"#e53e3e"}"></div>
                            <span>${g(i.completion_pct,1)}%</span>
                        </div>
                    </td>
                </tr>`).join("")||'<tr><td colspan="5" class="pd-empty">No data</td></tr>';$("#tbl-item-wise-body").html(d);let a=t.reduce((i,h)=>i+parseFloat(h.planned_qty||0),0),o=t.reduce((i,h)=>i+parseFloat(h.produced_qty||0),0);Z(a?o/a*100:0)}})}function ge(){["jkpi-open","jkpi-wip","jkpi-hold","jkpi-week","jkpi-overdue","jkpi-avg"].forEach(e=>$("#"+e).addClass("loading")),frappe.call({method:m+"get_job_card_kpis",args:p,callback:e=>{if(!e.message)return;let t=e.message;_("jkpi-open",t.open,""),_("jkpi-wip",t.work_in_progress,"",0,t.work_in_progress>0?"info":""),_("jkpi-hold",t.on_hold,"",0,t.on_hold>0?"warning":""),_("jkpi-week",t.completed_this_week,"",0,"success"),_("jkpi-overdue",t.overdue,"",0,t.overdue>0?"danger":""),_("jkpi-avg",t.avg_completion_hrs," hrs",1)}})}function fe(){k("#chart-ws-bar"),frappe.call({method:m+"get_chart_workstation_load",args:p,callback:e=>{w("ws_bar"),$("#chart-ws-bar").empty();let t=e.message||[];if(!t.length){$("#chart-ws-bar").html('<div class="pd-empty">No data</div>');return}let d=[...new Set(t.map(n=>n.workstation))],a=[...new Set(t.map(n=>n.status))],o={Open:"#4299e1","Work In Progress":"#48bb78","On Hold":"#ed8936",Completed:"#a0aec0"},i=a.map(n=>({name:n,values:d.map(v=>{let P=t.find(C=>C.workstation===v&&C.status===n);return P?P.jc_count:0})}));b.ws_bar=new frappe.Chart("#chart-ws-bar",{data:{labels:d,datasets:i},type:"bar",height:280,colors:a.map(n=>o[n]||"#9f7aea"),barOptions:{stacked:1,spaceRatio:.3}});let h=document.getElementById("chart-ws-bar");h&&h.addEventListener("click",()=>{setTimeout(()=>{let n=h.querySelector(".x.axis .tick.highlight text");if(!n)return;let v=n.textContent.trim();!d.includes(v)||(r.workstation=r.workstation===v?null:v,T(),frappe.show_alert({message:r.workstation?`Delayed table: ${v}`:"Workstation filter cleared",indicator:"blue"},2))},100)})}})}function he(){k("#chart-jc-donut"),frappe.call({method:m+"get_chart_jobcard_status_distribution",args:p,callback:e=>{w("jc_donut"),$("#chart-jc-donut").empty();let t=e.message||[];if(!t.length){$("#chart-jc-donut").html('<div class="pd-empty">No data</div>');return}b.jc_donut=new frappe.Chart("#chart-jc-donut",{data:{labels:t.map(a=>a.status),datasets:[{values:t.map(a=>a.count)}]},type:"donut",height:280,colors:["#4299e1","#48bb78","#ed8936","#e53e3e","#9f7aea"]});let d=document.getElementById("chart-jc-donut");d&&d.addEventListener("click",()=>{setTimeout(()=>{let a=d.querySelector(".legend-dataset-text.highlighted"),o=a?a.textContent.trim():null;o&&(r.status=r.status===o?null:o,T(),frappe.show_alert({message:r.status?`Delayed table: ${o}`:"Status filter cleared",indicator:"blue"},2))},100)})}})}function T(){$("#tbl-delayed-jc-body tr").each(function(){let d=$(this).find("td");if(!d.length)return;let a=d.eq(5).text().trim(),o=d.eq(3).text().trim(),i=!0;r.status&&a!==r.status&&(i=!1),r.workstation&&o!==r.workstation&&(i=!1),$(this).toggle(i)});let e=$("#tbl-delayed-jc-body tr:visible").length,t=[];r.status&&t.push(r.status),r.workstation&&t.push(r.workstation),$("#delayed-jc-count").text(e+(t.length?` shown (${t.join(", ")})`:" delayed"))}function me(){k("#chart-throughput-line"),frappe.call({method:m+"get_chart_jobcard_throughput",args:Q(B({},p),{granularity:"day"}),callback:e=>{w("throughput"),$("#chart-throughput-line").empty();let t=e.message&&e.message.data||[];if(!t.length){$("#chart-throughput-line").html('<div class="pd-empty">No data</div>');return}b.throughput=new frappe.Chart("#chart-throughput-line",{data:{labels:t.map(d=>d.period),datasets:[{name:"Completed",values:t.map(d=>d.completed_count)}]},type:"line",height:280,colors:["#48bb78"],lineOptions:{hideDots:0,regionFill:1}})}})}function _e(){k("#chart-ws-util"),frappe.call({method:m+"get_workstation_utilization",args:p,callback:e=>{w("ws_util"),$("#chart-ws-util").empty();let t=e.message||[];if(!t.length){$("#chart-ws-util").html('<div class="pd-empty">No time log data</div>');return}b.ws_util=new frappe.Chart("#chart-ws-util",{data:{labels:t.map(d=>d.workstation),datasets:[{name:"Hours",values:t.map(d=>d.total_hours)}]},type:"bar",height:280,colors:["#9f7aea"],barOptions:{spaceRatio:.3}})}})}function q(e){return e==="Completed"?"pd-badge-green":e==="Work In Progress"?"pd-badge-blue":e==="On Hold"?"pd-badge-orange":"pd-badge-gray"}function be(){frappe.call({method:m+"get_delayed_job_cards",args:p,callback:e=>{let t=e.message||[];$("#delayed-jc-count").text(t.length?t.length+" delayed":"");let d=t.map(a=>`
                <tr class="${a.delay_days>7?"pd-row-danger":"pd-row-warning"}">
                    <td><a onclick="frappe.set_route('Form','${a.jc_doctype||"Job Card"}','${a.job_card}')">${a.job_card}</a></td>
                    <td>${a.work_order?`<a onclick="frappe.set_route('Form','Work Order','${a.work_order}')">${a.work_order}</a>`:""}</td>
                    <td>${a.operation||""}</td><td>${a.workstation||""}</td><td>${a.employee||""}</td>
                    <td><span class="pd-status-badge ${q(a.status)}">${a.status}</span></td>
                    <td>${a.planned_end_date||""}</td>
                    <td class="num pd-text-red"><strong>${a.delay_days}</strong></td>
                </tr>`).join("")||'<tr><td colspan="8" class="pd-empty">No delayed job cards \u{1F389}</td></tr>';$("#tbl-delayed-jc-body").html(d)}})}function x(e){(e==null||isNaN(e))&&(e=0),e=Math.min(100,Math.max(0,e));let t=e>=80?"#48bb78":e>=50?"#ed8936":"#e53e3e";return`<div class="pd-stat pd-pct-wrap"><div class="pd-mini-bar"><div style="width:${e}%;background:${t}"></div></div><span>${e.toFixed(1)}%</span></div>`}function F(){$("#drilldown-wrap").html('<div class="pd-spinner"></div>'),frappe.call({method:m+"get_plan_workorder_jobcard_drilldown",args:p,callback:e=>{let t=e.message||[];if(!t.length){$("#drilldown-wrap").html('<div class="pd-empty">No data found</div>');return}let d=t.map(a=>{let o=a.plan.replace(/[^a-z0-9]/gi,"_"),i=a.total_planned_qty?a.total_produced_qty/a.total_planned_qty*100:0,h=(a.items||[]).map(n=>{let v=o+"_"+n.item_code.replace(/[^a-z0-9]/gi,"_"),P=n.planned_qty?n.produced_qty/n.planned_qty*100:0,C=(n.work_orders||[]).map(c=>{let A=c.work_order.replace(/[^a-z0-9]/gi,"_"),de=c.qty?c.produced_qty/c.qty*100:0,ie=(c.job_cards||[]).map(l=>{let R=l.for_quantity?l.total_completed_qty/l.for_quantity*100:0;return`
                                <div class="pd-node pd-node-jc">
                                    <div class="pd-node-header" onclick="frappe.set_route('Form','${l.jc_doctype||"Job Card"}','${l.job_card}')">
                                        <div class="pd-node-title">
                                            <span class="pd-icon">\u21B3</span>
                                            <span class="pd-name">${l.job_card}</span>
                                            <span class="pd-status-badge ${q(l.status)}">${l.status}</span>
                                            <span style="font-size:12px;color:#718096;font-weight:400">${l.operation||""} / ${l.workstation||""}</span>
                                        </div>
                                        <div class="pd-node-stats">
                                            <div class="pd-stat"><label>Dates:</label> <span>${l.actual_start_date?l.actual_start_date.split(" ")[0]:"N/A"} - ${l.actual_end_date?l.actual_end_date.split(" ")[0]:"N/A"}</span></div>
                                            <div class="pd-stat"><label>Target/Done:</label> <span>${g(l.for_quantity,0)} / ${g(l.total_completed_qty,0)}</span></div>
                                            ${x(R)}
                                        </div>
                                    </div>
                                </div>`}).join(""),le=(c.materials||[]).map(l=>{let R=l.required_qty?l.transferred_qty/l.required_qty*100:0,oe=l.transferred_qty+l.actual_qty<l.required_qty;return`
                                <div class="pd-node pd-node-mat">
                                    <div class="pd-node-header" style="cursor:default">
                                        <div class="pd-node-title">
                                            <span class="pd-icon">\u{1F529}</span>
                                            <span class="pd-name">${l.item_code}</span>
                                            <span style="font-size:12px;color:#718096;font-weight:400">${l.item_name||""}</span>
                                        </div>
                                        <div class="pd-node-stats">
                                            <div class="pd-stat"><label>In Stock:</label> <span class="${oe?"pd-text-red":""}">${g(l.actual_qty,0)}</span></div>
                                            <div class="pd-stat"><label>Req/Issued:</label> <span>${g(l.required_qty,0)} / ${g(l.transferred_qty,0)}</span></div>
                                            ${x(R)}
                                        </div>
                                    </div>
                                </div>`}).join("");return`
                            <div class="pd-node pd-node-wo">
                                <div class="pd-node-header" onclick="pd_toggle('jcg-${A}')">
                                    <div class="pd-node-title">
                                        <span class="pd-icon">\u25B6</span>
                                        <span class="pd-name">${c.is_mock?c.work_order:`<a onclick="event.stopPropagation();frappe.set_route('Form','Work Order','${c.work_order}')">${c.work_order}</a>`}</span>
                                        <span class="pd-status-badge ${q(c.status)}">${c.status}</span>
                                    </div>
                                    <div class="pd-node-stats">
                                        <div class="pd-stat"><label>Dates:</label> <span>${c.planned_start_date||"N/A"} - ${c.planned_end_date||"N/A"}</span></div>
                                        <div class="pd-stat"><label>Target/Done:</label> <span>${g(c.qty,0)} / ${g(c.produced_qty,0)}</span></div>
                                        ${x(de)}
                                    </div>
                                </div>
                                <div class="pd-node-children" id="jcg-${A}" style="display:none">
                                    <div style="margin-bottom:10px; font-weight:700; font-size:11px; color:#a0aec0; letter-spacing:0.5px;">MATERIALS REQUIRED</div>
                                    ${le||'<div class="pd-empty" style="padding:10px">No Materials</div>'}
                                    <div style="margin-top:16px; margin-bottom:10px; font-weight:700; font-size:11px; color:#a0aec0; letter-spacing:0.5px;">OPERATIONS</div>
                                    ${ie||'<div class="pd-empty" style="padding:10px">No Job Cards</div>'}
                                </div>
                            </div>`}).join("");return`
                        <div class="pd-node pd-node-item">
                            <div class="pd-node-header" onclick="pd_toggle('wog-${v}')">
                                <div class="pd-node-title">
                                    <span class="pd-icon">\u{1F4E6}</span>
                                    <span class="pd-name">${n.item_code}</span>
                                    <span style="font-size:12px;color:#718096;font-weight:400">${n.item_name||""}</span>
                                </div>
                                <div class="pd-node-stats">
                                    <div class="pd-stat"><label>Target/Done:</label> <span>${g(n.planned_qty,0)} / ${g(n.produced_qty,0)}</span></div>
                                    ${x(P)}
                                </div>
                            </div>
                            <div class="pd-node-children" id="wog-${v}" style="display:none">
                                ${C||'<div class="pd-empty" style="padding:10px">No Work Orders</div>'}
                            </div>
                        </div>`}).join("");return`
                    <div class="pd-node pd-node-plan">
                        <div class="pd-node-header" onclick="pd_toggle('itg-${o}')">
                            <div class="pd-node-title">
                                <span class="pd-icon">\u{1F4CB}</span>
                                <span class="pd-name"><a onclick="event.stopPropagation();frappe.set_route('Form','Production Plan','${a.plan}')">${a.plan}</a></span>
                                <span class="pd-status-badge ${q(a.status)}">${a.status}</span>
                            </div>
                            <div class="pd-node-stats">
                                <div class="pd-stat"><label>Target/Done:</label> <span>${g(a.total_planned_qty,0)} / ${g(a.total_produced_qty,0)}</span></div>
                                ${x(i)}
                            </div>
                        </div>
                        <div class="pd-node-children" id="itg-${o}" style="display:none">
                            ${h||'<div class="pd-empty" style="padding:10px">No Items</div>'}
                        </div>
                    </div>`}).join("");$("#drilldown-wrap").html(`<div class="pd-tree" style="margin-top:16px">${d}</div>`)}})}window.pd_toggle=e=>{$("#"+e).toggle()},window.pd_switch_tab=function(e){$(".pd-tab").removeClass("active"),$("#tab-btn-"+e).addClass("active"),$(".pd-tab-pane").hide(),$("#tab-content-"+e).show()};function te(){let e=new URLSearchParams(window.location.search);Object.entries(p).forEach(([t,d])=>d?e.set(t,d):e.delete(t)),history.replaceState(null,"",window.location.pathname+"?"+e.toString())}function ae(){let e=new URLSearchParams(window.location.search);e.get("from_date")&&f.set_value(e.get("from_date")),e.get("to_date")&&z.set_value(e.get("to_date")),e.get("warehouse")&&I.set_value(e.get("warehouse")),e.get("workstation")&&D.set_value(e.get("workstation")),e.get("status")&&j.set_value(e.get("status")),e.get("production_plan")&&N.set_value(e.get("production_plan"))}ae(),S(),G()};function ue(){if(document.getElementById("prod-dash-styles"))return;let u=document.createElement("style");u.id="prod-dash-styles",u.textContent=`
.prod-dash { padding:20px; font-family:'Inter',sans-serif; background:var(--bg-color,#f7fafc); min-height:100vh; }
.prod-last-updated { text-align:right; font-size:12px; color:#718096; margin-bottom:8px; }
.pd-section-title { font-size:15px; font-weight:700; color:#2d3748; margin:24px 0 12px; padding-left:10px; border-left:4px solid #4299e1; }
.pd-kpi-row { display:grid; grid-template-columns:repeat(auto-fill,minmax(160px,1fr)); gap:14px; margin-bottom:20px; }
.pd-kpi { background:#fff; border-radius:14px; padding:18px 14px; box-shadow:0 2px 8px rgba(0,0,0,.07); text-align:center; transition:transform .2s,box-shadow .2s; border-top:3px solid #4299e1; }
.pd-kpi:hover { transform:translateY(-3px); box-shadow:0 6px 18px rgba(0,0,0,.12); }
.pd-kpi.loading { opacity:.45; }
.pd-kpi.danger  { border-top-color:#e53e3e; } .pd-kpi.danger .pd-kpi-val { color:#e53e3e; }
.pd-kpi.warning { border-top-color:#ed8936; } .pd-kpi.success { border-top-color:#48bb78; } .pd-kpi.info { border-top-color:#9f7aea; }
.pd-kpi-icon { font-size:22px; margin-bottom:6px; } .pd-kpi-val { font-size:28px; font-weight:800; color:#2d3748; } .pd-kpi-label { font-size:10px; color:#718096; margin-top:4px; text-transform:uppercase; letter-spacing:.5px; }
.pd-row-2col { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:16px; }
@media(max-width:900px){ .pd-row-2col { grid-template-columns:1fr; } }
.pd-chart-card { background:#fff; border-radius:14px; padding:18px; box-shadow:0 2px 8px rgba(0,0,0,.07); }
.pd-chart-title { font-weight:700; font-size:11px; color:#4a5568; margin-bottom:12px; text-transform:uppercase; letter-spacing:.5px; }
.pd-chart-body { min-height:240px; }
.pd-gauge-wrap { display:flex; align-items:center; justify-content:center; padding:20px; }
.pd-gauge { position:relative; display:inline-block; }
.pd-gauge-center { position:absolute; top:50%; left:50%; transform:translate(-50%,-50%); text-align:center; pointer-events:none; }
.pd-gauge-pct { display:block; font-size:26px; font-weight:800; }
.pd-gauge-sub  { display:block; font-size:10px; color:#718096; text-transform:uppercase; }
.pd-table-card { margin-bottom:16px; }
.pd-table-wrap { overflow-x:auto; }
.pd-table { width:100%; border-collapse:collapse; font-size:13px; }
.pd-table th { background:#f7fafc; color:#4a5568; font-weight:700; padding:10px 12px; text-align:left; border-bottom:2px solid #e2e8f0; font-size:11px; text-transform:uppercase; }
.pd-table td { padding:9px 12px; border-bottom:1px solid #edf2f7; color:#2d3748; vertical-align:middle; }
.pd-table td.num, .pd-table th.num { text-align:right; }
.pd-table tr:hover td { background:#f0f7ff; }
.pd-row-danger td { background:#fff5f5; } .pd-row-warning td { background:#fffaf0; }
.pd-empty { text-align:center; color:#a0aec0; padding:32px !important; font-size:13px; }
.pd-progress-wrap { display:flex; align-items:center; gap:8px; }
.pd-progress-bar  { height:7px; border-radius:4px; flex-shrink:0; max-width:80px; min-width:2px; }
.pd-status-badge { display:inline-block; padding:2px 8px; border-radius:20px; font-size:11px; font-weight:600; }
.pd-badge-green { background:#c6f6d5; color:#22543d; } .pd-badge-blue { background:#bee3f8; color:#2a4365; }
.pd-badge-orange{ background:#feebc8; color:#7b341e; } .pd-badge-red  { background:#fed7d7; color:#742a2a; }
.pd-badge-gray  { background:#e2e8f0; color:#4a5568; }
.pd-drilldown { overflow-x:auto; }
.pd-dd-plan td { background:#ebf8ff; font-weight:700; border-top:2px solid #bee3f8; }
.pd-dd-wo td   { background:#f0fff4; font-size:12px; }
.pd-dd-jc td   { background:#fafafa; font-size:12px; color:#4a5568; }
.pd-dd-item td { background:#edf2f7; font-size:12.5px; color:#2d3748; border-top:1px solid #e2e8f0; }
.pd-dd-plan:hover td, .pd-dd-item:hover td, .pd-dd-wo:hover td { filter:brightness(.97); }
.pd-spinner { width:36px; height:36px; border:3px solid #e2e8f0; border-top-color:#4299e1; border-radius:50%; animation:pdspin .8s linear infinite; margin:60px auto; }
@keyframes pdspin { to { transform:rotate(360deg); } }
.pd-text-red { color:#e53e3e; } a { cursor:pointer; color:#3182ce; } a:hover { text-decoration:underline; }
.pd-row-highlight td { background:#fef3c7 !important; outline:2px solid #f59e0b; }
.pd-active-filter-bar { display:inline-flex; flex-wrap:wrap; gap:6px; margin-left:12px; vertical-align:middle; }
.pd-filter-chip { background:#ebf8ff; border:1px solid #bee3f8; border-radius:20px; padding:2px 10px; font-size:11px; color:#2b6cb0; }
.pd-tabs { display:flex; gap:8px; border-bottom:1px solid #e2e8f0; margin-top:16px; margin-bottom:20px; }
.pd-tab { padding:10px 20px; cursor:pointer; font-weight:600; font-size:14px; color:#718096; border-bottom:3px solid transparent; transition:all .2s; }
.pd-tab:hover { color:#2b6cb0; background:#ebf8ff; border-radius:6px 6px 0 0; }
.pd-tab.active { color:#2b6cb0; border-bottom-color:#3182ce; }

.pd-tree { padding: 4px 0; }
.pd-node { margin-bottom: 8px; border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.03); }
.pd-node-header { display: flex; justify-content: space-between; align-items: center; padding: 12px 16px; cursor: pointer; transition: background 0.2s; }
.pd-node-header:hover { background: #f8fafc; }
.pd-node-title { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 13.5px; color: #2d3748; }
.pd-node-title .pd-icon { font-size: 14px; opacity: 0.8; }
.pd-node-stats { display: flex; align-items: center; gap: 20px; font-size: 13px; color: #4a5568; }
.pd-stat { display: flex; align-items: center; gap: 6px; }
.pd-stat label { color: #a0aec0; text-transform: uppercase; font-size: 10px; font-weight: 700; margin: 0; letter-spacing: 0.5px; }
.pd-node-children { padding: 10px 10px 10px 28px; background: #f1f5f9; border-top: 1px solid #e2e8f0; }

.pd-node-plan { border-left: 4px solid #4299e1; }
.pd-node-item { border-left: 4px solid #48bb78; }
.pd-node-wo { border-left: 4px solid #ed8936; }
.pd-node-jc { border-left: 4px solid #9f7aea; }
.pd-node-jc .pd-node-header { padding: 8px 16px; }
.pd-node-mat { border-left: 4px solid #a0aec0; background:#f8fafc; margin-bottom: 6px; box-shadow:none; }
.pd-node-mat .pd-node-header { padding: 8px 16px; background: transparent; }
.pd-node-mat .pd-node-header:hover { background: #edf2f7; }

.pd-pct-wrap { width: 130px; display: flex; align-items: center; gap: 10px; font-weight: 700; }
.pd-mini-bar { flex: 1; height: 6px; background: #e2e8f0; border-radius: 4px; overflow: hidden; }
.pd-mini-bar div { height: 100%; border-radius: 4px; transition: width 0.4s ease; }
.pd-pct-wrap span { min-width: 45px; text-align: right; font-size: 11px; }
    `,document.head.appendChild(u)}})();
//# sourceMappingURL=production_analytics.bundle.K7QZP3L2.js.map
