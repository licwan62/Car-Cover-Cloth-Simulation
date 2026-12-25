function diagrams(c){
 const r=c.shape;

 const cyan='#50ead5',gold='#ffbd65',ice='#f5f9ff',blue='#91bbff';
 const text=(x,y,t,color=ice,a='start',size=18)=>'<text x="'+x+'" y="'+y+'" text-anchor="'+a+'" style="font:600 '+size+'px Arial,Microsoft YaHei,sans-serif;fill:'+color+';paint-order:stroke;stroke:#102337;stroke-width:5;stroke-linejoin:round">'+esc(t)+'</text>';
 const line=(x,y,X,Y,color=blue,dash='',width=1.6)=>'<line x1="'+x+'" y1="'+y+'" x2="'+X+'" y2="'+Y+'" stroke="'+color+'" stroke-width="'+width+'" stroke-dasharray="'+(dash||'none')+'"/>';
 const dot=(x,y,color)=>'<circle cx="'+x+'" cy="'+y+'" r="5" fill="'+color+'" stroke="#102337" stroke-width="1.5"/>';
 const svg=(h,t,b)=>'<svg role="img" aria-label="'+esc(t)+'" style="display:block;width:100%;height:auto;border-radius:13px;background:#102337;margin-top:12px" viewBox="0 0 480 '+h+'">'+b+'</svg>';

 const [l,w]=c.dims;
 if(!r.outline)return svg(56,'待核',text(20,36,'俯视轮廓待核',gold));
 const poly=(points,x,y,color,width=2,fill='none')=>'<polyline points="'+points.map(([a,b])=>x(b)+','+y(a)).join(' ')+'" stroke="'+color+'" stroke-width="'+width+'" stroke-linejoin="round" stroke-linecap="round" fill="'+fill+'"/>';
 const k=424/l,x=z=>28+z*k,y=a=>92+a*k,end=y(w);
 const rated=r.sides&&r.body;
 let b=text(24,29,'镜根弧长 · 双侧均值',gold,'start',18)+text(456,29,'去镜圆润度',cyan,'end',18);
 b+=text(24,64,rated?r.arc+' mm':'待核',gold,'start',30)+text(456,64,rated?r.body_pct+'%':'待核',cyan,'end',30);
 b+=poly(r.body||r.outline,x,y,cyan,3,'#173c50');
 if(rated){
  const mid=y(r.center);
  b+=line(x(0),mid,x(l),mid,blue,'7 6');
  for(const [i,a] of r.sides.entries()){
   b+=poly(a.path,x,y,gold,5)+dot(x(a.front),y(a.root),ice);
   b+=text(x(a.front)+12,y(a.root)+(i?-13:25),'镜根',ice,'start',17);
  }
  b+=dot(x(r.sides[0].path[0][1]),mid,gold)+text(47,mid-10,'车头中点',gold,'start',17);
 }
 return svg(end+21,rated?'镜根弧长 '+r.arc+' mm · 去镜圆润度 '+r.body_pct+'%':'镜根待核',b);
}
