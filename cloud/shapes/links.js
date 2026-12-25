/* Read-only companion on the vehicle and size pages. No order or matching rules change. */
(()=>{
 if(!location.pathname.startsWith('/car/')||window.earLedgerMounted)return;
 window.earLedgerMounted=true;
 const base='/fit-cloud/shapes/',norm=v=>String(v||'').toLowerCase().replace(/[^a-z0-9а-я一-龥]/g,'');
 const anchor=(label,href)=>{
  const a=document.createElement('a');a.href=href;a.textContent=label;
  a.style.cssText='display:flex;align-items:center;min-height:44px;padding:8px 12px;border:1px solid var(--ui-line,#dae3ed);border-radius:12px;background:var(--ui-card,#fff);color:var(--ui-accent,#215bd1);text-decoration:none;font:500 14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif;margin:6px 0;box-sizing:border-box';
  return a;
 };
 const esc=v=>String(v??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
 __DIAGRAM__
 const details=new Map();
 function thumbnail(c){
  const a=anchor(c.name,base+'?id='+encodeURIComponent(c.id));
  a.dataset.rootArc=c.slot;
  a.style.cssText+=';display:block;min-width:0;width:100%;max-width:390px;margin:6px auto;padding:6px 8px;white-space:normal;text-align:left;overflow-wrap:anywhere;';
  a.title='打开镜根弧长与去镜圆润度台账';
  a.onclick=e=>e.stopPropagation();
  a.onkeydown=e=>e.stopPropagation();
  a.textContent=c.name+(c.approved?'':' · 候选');
  if(!details.has(c.id))details.set(c.id,fetch(base+'data?id='+encodeURIComponent(c.id)).then(r=>r.json()).then(d=>d.models.find(m=>m.id===c.id)).catch(()=>{details.delete(c.id);return null}));
  details.get(c.id).then(car=>{
   if(!car||!a.isConnected)return;
   a.insertAdjacentHTML('beforeend',diagrams(car));
   const svg=a.querySelector('svg');
   svg.style.marginTop='5px';svg.style.maxHeight='none';
  });
  return a;
 }
 let records;
 function rows(){
  return records??=fetch(base+'data?brief=1').then(r=>{if(!r.ok)throw Error();return r.json()}).then(d=>d.models).catch(()=>{records=null;return []});
 }
 const query=()=>new URLSearchParams(location.search).get('q')||document.querySelector('#q,main input[type=search]')?.value||'';
 const search=q=>base+(q?'?q='+encodeURIComponent(q):'');
 const stage=c=>'/fit-cloud/compare/#'+encodeURIComponent(c.slot)+';3D;overlay;0';
 const badge=(c,compact=false)=>{
  const a=document.createElement('a');
  a.href=stage(c);
  a.dataset.vehicle3d=c.slot;
  const label=(c.approved?'已核':'候选')+' · '+c.name+' · 打开 3D 展示台';
  a.title=label;a.setAttribute('aria-label',label);
  a.style.cssText='display:inline-flex;align-items:center;justify-content:center;flex:none;gap:4px;box-sizing:border-box;position:relative;z-index:1;min-height:44px;padding:0 7px;border-radius:9px;background:var(--ui-light,#ebf3ff);color:var(--ui-accent,#1758be);font:600 13px/1.4 "Segoe UI","Microsoft YaHei",sans-serif;text-decoration:none;white-space:nowrap;cursor:pointer';
  a.innerHTML='<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m12 2 9 5v10l-9 5-9-5V7Zm0 20V12l9-5M3 7l9 5"/></svg>';
  a.append(compact?(c.approved?'3D':'3D⁕'):'3D 展示台 · '+c.slot+(c.approved?'':' · 候选'));
  a.onclick=e=>e.stopPropagation();a.onkeydown=e=>e.stopPropagation();a.onpointerdown=e=>e.stopPropagation();
  return a;
 };
 function byRecord(records,items){
  const ids=new Set();
  for(const r of records){
   if(!r)continue;
   for(const v of [r.values,...(r.sources||[])])if(v?.['DIMENSION-ID'])ids.add(v['DIMENSION-ID']);
  }
  return items.filter(c=>c.slot&&ids.has(c.dimension)).sort((a,b)=>Number(b.approved)-Number(a.approved));
 }
 function attachSize(){
  if(!location.pathname.endsWith('/size-match.html'))return;
  const images=window.VehicleImages,cards=window.VehicleCards;
  if(!images||images.earAttached)return;
  images.earAttached=true;
  const bind=images.bind;
  images.bind=function(results,groups,market,delivery,records){
   const result=bind.apply(this,arguments);
   const targets=[...results.querySelectorAll('[data-vehicle-detail],[data-model-card]')];
   rows().then(items=>{
    for(const target of targets){
     if(!target.isConnected||target.querySelector('[data-vehicle3d]'))continue;
     const group=groups[+target.dataset.modelCard];
     const cars=byRecord(group?.records||[records?.[+target.dataset.vehicleDetail]],items);
     const host=target.querySelector('.model-options,.brand-line')||target.querySelector('td[data-field="MAKE"]');
     if(cars.length&&host){
      const mark=badge(cars[0],true);
      if(group)host.querySelector('.model-more')?.before(mark);
      else host.append(mark);
     }
    }
   });
   return result;
  };
  if(cards?.open){
   const open=cards.open;
   cards.open=function(group){
    const result=open.apply(this,arguments);
    const head=document.querySelector('.model-sheet-head [data-card-summary]');
    rows().then(items=>{
     if(!head?.isConnected)return;
     const box=document.createElement('div');
     for(const c of byRecord(group.records,items))box.append(badge(c));
     if(box.childElementCount){
      head.after(box);
      const caption=head.closest('dialog')?.querySelector('.model-sheet-caption');
      if(caption&&!head.offsetHeight){
       const badgeLink=badge(byRecord(group.records,items)[0],true);
       caption.querySelector('strong')?.after(badgeLink);
       caption.style.minHeight='46px';
      }
     }
    });
    return result;
   };
  }
  const decorate=images.decorateYears;
  images.decorateYears=function(list,group,entries){
   const buttons=[...list.querySelectorAll('[data-year-row],[data-size-row]')];
   const result=decorate.apply(this,arguments);
   rows().then(items=>buttons.forEach((button,i)=>{
    const entry=entries[i];
    if(!entry||!button.isConnected)return;
    const cars=byRecord(entry.members||[entry],items);
    const host=button.closest('.year-entry');
    if(!host||!cars.length)return;
    const box=document.createElement('div');
    box.style.cssText='display:block;width:100%;min-width:0;padding:0 6px;box-sizing:border-box';
    for(const c of cars)box.append(thumbnail(c));
    host.after(box);
   }));
   return result;
  };
  const mount=images.mount;
  images.mount=function(host,record){
   const result=mount.apply(this,arguments);
   rows().then(items=>{
    if(!host.isConnected||host.querySelector('select'))return;
    const cars=byRecord([record],items);
    if(cars.length)show(host,cars[0].dimension,'');
   });
   return result;
  };
 }
 attachSize();
 document.addEventListener('load',attachSize,true);
 document.addEventListener('DOMContentLoaded',attachSize);
 function show(target,id,q){
  const stamp=JSON.stringify([id,q]);
  if(target.dataset.earKey===stamp&&target.nextElementSibling?.dataset.earInfo)return;
  target.dataset.earKey=stamp;
  if(target.nextElementSibling?.dataset.earInfo)target.nextElementSibling.remove();
  const box=document.createElement('div');box.dataset.earInfo='1';target.after(box);
  const fallback=anchor('查车身轮廓与耳位台账 →',search(q||id));box.append(fallback);
  rows().then(items=>{
   if(!box.isConnected)return;
   const exact=id?items.filter(c=>c.dimension===id):[];
   const name=norm(q);
   const matched=id?exact:items.filter(c=>name.length>=5&&(norm(c.name)===name||norm(c.query)===name||norm(c.name).includes(name)));
   if(!matched.length)return;
   box.replaceChildren();
   for(const c of matched.slice(0,3)){
    const s=c.shape,kind=exact.length?(c.approved?'规格已核':'同规格候选'):'车型候选';
    if(c.slot)box.append(badge(c));
    if(c.slot&&exact.length)box.append(thumbnail(c));
    else box.append(anchor(kind+' · '+c.name+(s.arc?' · 镜根弧长 '+s.arc+' mm':' · 镜根待核')+' →',base+'?id='+encodeURIComponent(c.id)));
   }
   if(matched.length>3)box.append(fallback);
  });
 }
 let queued=false;
 function update(){
  queued=false;
  const menu=document.querySelector('#sx dialog[open].sx-panel:not(.sx-modules) .sx-content');
  if(menu&&!menu.querySelector('[data-ear-nav]')){
   const a=anchor('车身轮廓与耳位台账 →',base);a.dataset.earNav='1';menu.prepend(a);
  }
  const select=document.querySelector('[data-vehicle-photos] select');
  if(select){
   const opt=select.selectedOptions[0],id=opt?.title||select.title;
   if(id)show(select.closest('[data-vehicle-photos]'),id,query());
  }
  for(const nav of document.querySelectorAll('dialog[open] .case-links')){
   const href=nav.querySelector('a[href*="size-match"]')?.href;
   const q=href?new URL(href).searchParams.get('q'):'';
   show(nav,'',q||document.querySelector('.case-title')?.textContent||'');
  }
  for(const el of document.querySelectorAll('dialog[open] [data-dimension-id]'))show(el,el.dataset.dimensionId,query());
 }
 function schedule(){if(!queued){queued=true;requestAnimationFrame(update)}}
 new MutationObserver(schedule).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['open','title']});
 document.addEventListener('change',schedule);
 update();
})();
