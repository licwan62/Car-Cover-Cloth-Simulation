/* Illustrator ExtendScript. All internal coordinates are real cm in the 1:10 drawing.
   Each profile below is [finished,cut], rows = x,y,inX,inY,outX,outY.
   Fixed curves measured on S2/S3/S5/Y2. No external assets or UI selection required. */
(function (interactive) {
function generate(doc) {
var U=72/25.4,layer=null,notes=[];
for(var li=0;li<doc.layers.length;li++)if(doc.layers[li].name=="Panels"){
    requireOK(!layer,"Panels 图层重名");layer=doc.layers[li];
}
requireOK(layer && !layer.layers.length,"需要一个没有子图层的 Panels 图层");
function requireOK(ok,text){if(!ok)throw Error(text);}
function near(a,b){return Math.abs(a-b)<0.04;}
function fmt(x){return String(Math.round(x*100)/100);}
function mapPoints(p,fn){
    var a=[];
    for(var i=0;i<p.length;i++){
        var r=[];
        for(var j=0;j<6;j+=2){
            var v=fn(p[i][j],p[i][j+1],i,j);
            r.push(v[0],v[1]);
        }
        a.push(r);
    }
    return a;
}
function flip(p,w,h){return mapPoints(p,function(x,y){return [w?w-x:x,h?h-y:y];});}
function diff(a,b){
    if(a.length!=b.length)return 1e6;
    var d=0;
    for(var i=0;i<a.length;i++)for(var j=0;j<6;j++)d=Math.max(d,Math.abs(a[i][j]-b[i][j]));
    return d;
}

function board(name){
    var a=null;
    for(var i=0;i<doc.artboards.length;i++)if(doc.artboards[i].name==name){
        requireOK(!a,"画板重名 "+name);a=doc.artboards[i].artboardRect;
    }
    return a;
}
var src=board("成品"),dst=board("裁剪"),newBoard=!dst;
requireOK(src && layer.visible && !layer.locked,"需要成品画板和可编辑的 Panels 图层");
if(!dst)dst=[src[2]+10*U,src[1],2*src[2]-src[0]+10*U,src[3]];
var W=(dst[2]-dst[0])/U,H=(dst[1]-dst[3])/U;
function overlap(a,b){return Math.min(a[2],b[2])-Math.max(a[0],b[0])>.1 &&
    Math.min(a[1],b[1])-Math.max(a[3],b[3])>.1;}
for(var ai=0;ai<doc.artboards.length;ai++){
    var ab=doc.artboards[ai];
    if(ab.name!="裁剪")requireOK(!overlap(dst,ab.artboardRect),"裁剪位置与其他画板重叠，请先安排空白裁剪画板");
}
function read(p,r){
    var b=p.geometricBounds,a=[];
    function pt(q){return [(q[0]-b[0])/U,(b[1]-q[1])/U];}
    for(var k=0;k<p.pathPoints.length;k++){
        var q=p.pathPoints[k];a.push(pt(q.anchor).concat(pt(q.leftDirection),pt(q.rightDirection)));
    }
    return {item:p,x:(b[0]-r[0])/U,y:(r[1]-b[1])/U,w:(b[2]-b[0])/U,h:(b[1]-b[3])/U,p:a};
}
function collect(r,writing){
    var a=[];
    function visit(parent){
        for(var j=0;j<parent.pageItems.length;j++){
            var p=parent.pageItems[j],b=p.geometricBounds;
            if(!overlap(b,r))continue;
            if(writing && (b[0]<r[0]-.1||b[2]>r[2]+.1||b[1]>r[1]+.1||b[3]<r[3]-.1))throw Error("目标画板有跨界对象");
            if(p.typename=="GroupItem" && !p.clipped){visit(p);continue;}
            if(p.typename=="TextFrame")continue;
            requireOK(p.typename=="PathItem","发现未支持的复合路径或剪切组，请先检查 Panels");
            if(p.guides || p.pathPoints.length<2)continue;
            requireOK(p.closed && !p.hidden && !p.clipping && (!writing || p.editable),"存在开放、隐藏或锁定轮廓");
            requireOK(b[0]>=r[0]-.1 && b[2]<=r[2]+.1 && b[1]<=r[1]+.1 && b[3]>=r[3]-.1,"裁片跨越画板边界");
            a.push(read(p,r));
        }
    }
    visit(layer);return a;
}
var ids=["bodyT","bodyB","moonT","moonB","stripT","stripB","center","L1","L2","R1","R2"];
function classify(items,old){
    var z={},pairs={body:[],moon:[],strip:[]},ends=[],i,o;
    for(i=0;i<items.length;i++){
        o=items[i];
        if(o.w>330 && o.h>115 && o.p.length==4){requireOK(!z.center,"中心片重复");z.center=o;}
        else if(o.w>330 && o.h>58 && o.h<115)pairs.body.push(o);
        else if(o.w>210 && o.h>=30 && o.h<=58)pairs.moon.push(o);
        else if(o.w>110 && o.w<260 && o.h<30)pairs.strip.push(o);
        else if(o.w<110 && o.h>110)ends.push(o);
        else throw Error("无法识别轮廓 "+fmt(o.w)+" × "+fmt(o.h));
    }
    for(var key in pairs){
        var v=pairs[key];
        if(old && !v.length)continue;
        requireOK(v.length==2,"需两片上下配对的 "+key);
        v.sort(function(a,b){return a.y-b.y;});
        z[key+"T"]=v[0];z[key+"B"]=v[1];
    }
    ends.sort(function(a,b){return a.x-b.x;});
    requireOK(ends.length==4 || (old&&!ends.length),"左右端片应各有两片");
    for(i=0;i<ends.length;i++)z[ids[7+i]]=ends[i];
    return z;
}
var source=collect(src,false), prior=collect(dst,true);
requireOK(source.length==11,"成品应为 11 个闭合裁片，识别到 "+source.length+" 片");
requireOK(!newBoard||prior.length==0,"拟新增画板位置已有图形");
requireOK(prior.length===0||prior.length==7||prior.length==11,"裁剪画板存在未识别内容，未改动");
var f=classify(source,false),old=classify(prior,true),out={};
requireOK(f.center && (prior.length!=7 || (old.center && old.stripT && old.R2)),"模板结构不匹配");
var isY=f.L1.w<50 && f.L2.w>40 && f.R1.w>25;
requireOK(isY || (f.L1.w>50 && f.L2.w<25 && f.R1.w<25),"未识别的端片结构");
function put(id,p,w,h){
    out[id]={p:p,w:w,h:h};
}
function rect(id,dw,dh){
    var t=f[id],w=t.w+dw,h=t.h+dh;
    requireOK(t.p.length==4,"矩形片节点异常 "+id);
    for(var i=0;i<4;i++){
        var r=t.p[i];
        for(var j=0;j<6;j++)requireOK(near(r[j],r[j%2]) && (near(r[j],0)||near(r[j],j%2?t.h:t.w)),"非矩形 "+id);
    }
    put(id,mapPoints(t.p,function(x,y){return [x*w/t.w,y*h/t.h];}),w,h);
}
var rules = {
    slim: [[[68.0,155.0024,68.0,155.0024,59.3371,154.0749],[19.0714,157.3096,38.1427,154.0072,0.0,160.612],[0.0,160.0,1.9362,159.907,0.0,160.0],[0.0002,0.0,0.0002,0.0,1.9438,0.0921],[19.0649,2.686,0.0163,-0.0507,38.1136,5.4227],[68.0,5.0024,59.3254,5.9584,68.0,5.0024]],[[0.0001,163.15,0.0001,163.15,0.0001,163.15],[5.2242,163.0682,5.2242,163.0682,6.2608,163.0199],[9.5047,162.5359,6.3217,163.0108,11.8579,162.1847],[24.2782,160.376,16.238,161.5311,36.2187,158.6604],[62.2419,157.6362,50.4108,157.6362,66.6231,157.6362],[72.8356,158.0658,70.2862,157.7847,72.8356,158.0658],[74.4999,158.2491,74.4999,158.2491,74.4999,158.2491],[74.5,4.9022,74.5,4.9022,74.5,4.9022],[72.8403,5.0798,72.8403,5.0798,69.5764,5.4293],[59.6819,5.6218,64.9033,5.6219,52.5938,5.6218],[24.3273,2.7863,38.5754,5.2534,9.8472,0.2787],[6.1467,0.0689,7.406,0.0689,5.9841,0.0689],[5.7083,0.0768,5.8451,0.0729,5.6032,0.0799],[5.3826,0.0832,5.4999,0.0832,5.2911,0.0832],[5.072,0.0755,5.1905,0.0811,5.072,0.0755],[0.0,0.0,0.0,0.0,0.0,0.0]]],
    thin: [[[0.0,16.0,0.0,16.0,13.5071,13.5665],[100.0,0.0,81.417,0.0,100.0,0.0],[200.0,0.0,200.0,0.0,200.0,0.0],[200.0,16.0,200.0,16.0,200.0,16.0]],[[100.1772,0.0,100.1772,0.0,84.4946,0.0],[10.3243,14.0772,34.3989,9.508,5.7695,14.9418],[0.0,16.016,2.172,15.6246,0.0,16.016],[0.1773,18.0,0.1773,18.0,0.1773,18.0],[201.177,18.0,201.177,18.0,201.177,18.0],[201.177,0.0,201.177,0.0,201.177,0.0]]],
    side: [[[0.0,0.0,0.0,0.0,-0.0,22.5893],[13.5335,68.0,7.4457,57.2861,13.5335,68.0],[380.5954,68.0,380.5954,68.0,409.9867,62.3739],[468.7769,61.5676,454.0241,64.279,483.5298,58.8562],[495.0,35.0,491.8996,43.8023,497.9365,26.6632],[500.0,0.0,500.0,13.5624,500.0,0.0]],[[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,5.0,0.0,5.0,0.0,28.5896],[13.7292,73.741,7.6774,63.0903,13.7292,73.741],[14.1605,74.5,14.1605,74.5,14.1605,74.5],[382.2377,74.5,382.2377,74.5,382.2377,74.5],[382.3775,74.4733,382.3775,74.4733,399.6371,71.1694],[440.5514,69.9075,422.3231,70.4697,453.3513,69.5127],[470.5479,68.043,464.4056,69.1718,484.4736,65.4835],[497.915,40.4983,493.8157,52.1361,501.0514,31.5927],[503.0,5.0,503.0,17.9904,503.0,5.0],[503.0,0.0,503.0,0.0,503.0,0.0]]],
    front: [[[68.0,10.0,68.0,10.0,35.1347,10.0002],[5.8551,0.8313,16.1016,5.0456,4.5026,0.275],[1.5884,0.0,3.0509,0.0,1.5884,0.0],[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,170.0,0.0,170.0,0.0,170.0],[1.5884,170.0,1.5884,170.0,3.0508,170.0],[5.855,169.1687,4.5025,169.725,16.1015,164.9544],[68.0,160.0,35.1346,159.9998,68.0,160.0]],[[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,173.9999,0.0,173.9999,0.0,173.9999],[5.0884,173.9999,5.0884,173.9999,6.7754,173.9999],[11.4256,173.0557,9.9029,173.6822,21.4705,168.9245],[72.9999,163.4999,40.3072,163.4998,72.9999,163.4999],[74.4999,163.4999,74.4999,163.4999,74.4999,163.4999],[74.4999,10.5001,74.4999,10.5001,74.4999,10.5001],[72.9984,10.5001,72.9984,10.5001,40.3069,10.5001],[11.4254,0.9441,21.4705,5.0753,9.9022,0.3176],[5.0884,0.0,6.7747,-0.0,5.0884,0.0]]],
    tab: [[[0.0,0.0,0.0,0.0,0.0,0.0],[15.0,72.5,15.0,17.6127,15.0,127.3873],[0.0,145.0,0.0,145.0,0.0,145.0]],[[1.4997,149.0,1.3262,149.0,1.931,149.0],[2.6421,148.469,2.3513,148.8125,3.2691,147.7276],[18.0,74.5,18.0,129.6796,18.0,19.3204],[2.6421,0.531,3.2691,1.2724,2.3513,0.1875],[1.4997,0.0,1.9308,-0.0,1.3262,0.0],[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,149.0,0.0,149.0,0.0,149.0]]],
    strip: [[[0.0,18.5,0.0,18.5,13.5071,15.6863],[100.0,0.0,81.417,0.0,100.0,0.0],[200.0,0.0,200.0,0.0,200.0,0.0],[200.0,18.5,200.0,18.5,200.0,18.5]],[[100.204,0.0,100.204,0.0,84.5065,0.0],[10.3203,16.2803,34.4001,10.9959,5.7673,17.2796],[0.0,18.521,2.1709,18.0687,0.0,18.521],[0.2039,20.4999,0.2039,20.4999,0.2039,20.4999],[201.2039,20.4999,201.2039,20.4999,201.2039,20.4999],[201.2039,0.0,201.2039,0.0,201.2039,0.0]]],
    wide: [[[0.0,0.0,0.0,0.0,-0.0,22.5893],[3.0115,41.2767,0.8611,32.4957,5.1619,50.0577],[29.5335,68.0,22.3716,64.5872,29.5335,68.0],[430.5954,68.0,430.5954,68.0,446.4442,66.2422],[503.7769,68.0,476.9003,68.0,530.6536,68.0],[550.0,29.781,550.0,45.1742,550.0,14.3879],[550.0,0.0,550.0,13.5624,550.0,0.0]],[[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,5.0,0.0,5.0,0.0,26.8023],[3.0546,46.6333,0.7708,37.3079,5.4083,56.2448],[30.3882,74.3541,23.4506,71.0482,30.3882,74.3541],[30.6943,74.5,30.6943,74.5,30.6943,74.5],[432.1783,74.5,432.1783,74.5,432.1783,74.5],[432.2608,74.4908,432.2608,74.4908,437.0102,73.9641],[452.1397,73.7188,443.3268,73.7188,459.7209,73.7188],[476.9542,74.0898,468.0918,73.899,486.3212,74.2914],[505.2768,74.5,496.0073,74.5,517.8225,74.5],[539.4892,60.7608,529.9728,69.6207,547.8231,53.0022],[553.0,34.781,553.0,43.0473,553.0,34.781],[553.0,0.0,553.0,0.0,553.0,0.0]]],
    special: [[[0.0,21.0,0.0,21.0,18.6848,11.9157],[100.0,0.0,87.0643,0.0,100.0,0.0],[200.0,0.0,200.0,0.0,200.0,0.0],[200.0,21.0,200.0,21.0,200.0,21.0]],[[106.4594,0.0,106.4594,0.0,93.0957,0.0],[5.7544,21.1554,24.786,11.7477,5.7544,21.1554],[0.0,24.0,0.0,24.0,0.0,24.0],[208.0,24.0,208.0,24.0,208.0,24.0],[208.0,0.0,208.0,0.0,208.0,0.0]]],
    ys: [[[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,60.8934,0.0,60.8934,0.0,81.694],[4.5865,97.0,0.8932,88.4751,4.5865,97.0],[300.7523,97.0,300.7523,97.0,321.2833,83.5436],[409.823,82.7898,387.168,85.895,432.4777,80.3744],[445.4384,69.1829,438.5758,75.1059,449.1355,65.9919],[455.0,50.0247,455.0,56.7636,455.0,50.0247],[455.0,0.0,455.0,0.0,455.0,0.0]],[[0.0,0.0,0.0,0.0,0.0,0.0],[0.0,65.8934,0.0,65.8934,0.0,86.8959],[4.7101,102.5963,0.8804,93.7562,4.7101,102.5963],[5.1015,103.4999,5.1015,103.4999,5.1015,103.4999],[302.7,103.4999,302.7,103.4999,302.7,103.4999],[303.0745,103.2545,303.0745,103.2545,317.2712,93.9498],[382.7246,91.1408,355.1018,92.3263,394.5823,90.6318],[411.5032,89.2791,404.8249,90.1922,434.5998,86.8136],[447.912,75.324,441.0659,81.2326,452.0293,71.7706],[458.0,55.0247,458.0,62.1011,458.0,55.0247],[458.0,0.0,458.0,0.0,458.0,0.0]]],
    nose: [[[0.0,0.0,0.0,0.0,0.0,0.0],[17.8681,1.0625,13.7209,0.119,24.89,2.6602],[43.694,14.2574,35.6816,10.0041,48.2721,16.6876],[55.0,17.5,55.0,17.5,55.0,17.5],[55.0,162.5,55.0,162.5,55.0,162.5],[43.6941,165.7426,48.2721,163.3124,35.6816,169.9959],[17.8681,178.9375,24.89,177.3398,13.7209,179.881],[0.0,180.0,0.0,180.0,0.0,180.0]],[[0.0,0.0,0.0,0.0,0.0,0.0],[1.5129,0.0131,1.5129,0.0131,2.0798,0.0181],[19.701,1.1131,15.4449,0.1447,24.8924,2.2941],[38.3649,10.1677,31.7416,6.2968,41.0464,11.7347],[45.8975,14.4456,43.5793,13.2149,50.1683,16.7127],[56.6804,17.524,56.6158,17.5161,56.6804,17.524],[57.9996,17.6842,57.9996,17.6842,57.9996,17.6842],[58.0001,165.3418,58.0001,165.3418,58.0001,165.3418],[56.6805,165.5022,56.6805,165.5022,56.6159,165.5101],[45.8975,168.5806,50.1684,166.3135,43.5793,169.8113],[38.365,172.8585,41.0465,171.2915,31.7416,176.7294],[19.701,181.9131,24.8924,180.7321,15.4449,182.8815],[1.513,183.0131,2.0799,183.0081,1.513,183.0131],[0.0001,183.0262,0.0001,183.0262,0.0001,183.0262]]],
    ysStrip: [[[0.0,18.5,0.0,18.5,18.6848,10.36],[100.0,0.0,87.0643,0.0,100.0,0.0],[200.0,0.0,200.0,0.0,200.0,0.0],[200.0,18.5,200.0,18.5,200.0,18.5]],[[100.204,0.0,100.204,0.0,84.5065,0.0],[10.3203,16.2803,34.4001,10.9959,5.7673,17.2796],[0.0,18.521,2.1709,18.0687,0.0,18.521],[0.2039,20.4999,0.2039,20.4999,0.2039,20.4999],[201.2039,20.4999,201.2039,20.4999,201.2039,20.4999],[201.2039,0.0,201.2039,0.0,201.2039,0.0]]]
};
// A side has one straight hem. Walk the other edges in document order,
// offset the seam by its normal and extend both ends to the 5 cm fold.
function parallel(p,w,h,cap) {
    var fold=cap?1.5:5;
    var start=-1,n=p.length;
    for(var i=0;i<n;i++){
        var a=p[i],b=p[(i+1)%n];
        if(near(a[1],0)&&near(b[1],0)&&near(Math.abs(a[0]-b[0]),w))start=i;
    }
    requireOK(start>=0,"未找到贯穿侧片的直下摆");
    var seq=[],dir=p[start][0]>w/2?1:-1;
    for(i=0;i<n;i++)seq.push(p[(start+(dir>0?1+i:n-i))%n]);
    var result=[];
    function line(x,y){result.push([x,y,x,y,x,y]);}
    function dist(a,b){var x=a[0]-b[0],y=a[1]-b[1];return Math.sqrt(x*x+y*y);}
    function bez(a,b,c,d,t){
        var u=1-t;
        return [u*u*u*a[0]+3*u*u*t*b[0]+3*u*t*t*c[0]+t*t*t*d[0],
                u*u*u*a[1]+3*u*u*t*b[1]+3*u*t*t*c[1]+t*t*t*d[1]];
    }
    function segment(A,B) {
        var a=A.slice(0,2),b=dir>0?A.slice(4):A.slice(2,4);
        var c=dir>0?B.slice(2,4):B.slice(4),d=B.slice(0,2);
        function at(t){
            var v=bez(a,b,c,d,t),l=bez(a,b,c,d,Math.max(0,t-.00001)),r=bez(a,b,c,d,Math.min(1,t+.00001));
            var len=dist(l,r);requireOK(len>1e-12,"侧片有退化曲线");
            return [v[0]+1.5-1.5*(r[1]-l[1])/len,v[1]+fold+1.5*(r[0]-l[0])/len];
        }
        function fit(lo,hi,depth){
            var dt=hi-lo,x=at(lo),y=at(hi),s=at(lo+dt/3),t=at(lo+dt*2/3),u=[],v=[];
            for(var j=0;j<2;j++){
                u[j]=3*s[j]-1.5*t[j]-5*x[j]/6+y[j]/3;
                v[j]=3*t[j]-1.5*s[j]-5*y[j]/6+x[j]/3;
            }
            for(j=1;j<8;j++){
                if(dist(bez(x,u,v,y,j/8),at(lo+dt*j/8))>.015){
                    requireOK(depth<8,"侧片弧线过急，请检查节点");
                    fit(lo,lo+dt/2,depth+1);fit(lo+dt/2,hi,depth+1);return;
                }
            }
            var end=result[result.length-1],gap=dist(end,x);
            // Merge tiny tangent discontinuities; beveling an inward turn
            // would leave a small loop. Keep the flat seam at its miter.
            if(gap>.001 && gap<.10){
                end[0]=(end[0]+x[0])/2;end[1]=(end[1]+x[1])/2;
            }else if(gap>=.10){
                if(!cap && near(x[1],h+6.5) && near(y[1],x[1]) && end[1]<x[1]){
                    x[0]-=1.5*gap/Math.sqrt(9-gap*gap);
                    u[0]=x[0];u[1]=x[1];
                }else if(!cap && near(end[1],h+6.5) && x[1]<end[1]){
                    end[0]+=1.5*gap/Math.sqrt(9-gap*gap);end[2]=end[0];
                }
                line(x[0],x[1]);
            }
            var last=result[result.length-1];last[4]=u[0];last[5]=u[1];
            result.push([y[0],y[1],v[0],v[1],y[0],y[1]]);
        }
        fit(0,1,0);
    }
    line(0,0);
    for(i=0;i<n-1;i++)segment(seq[i],seq[i+1]);
    line(w+3,0);return result;
}
function side(t,bottom) {
    var p=bottom?flip(t.p,0,t.h):t.p;
    var rule=isY?rules.ys:(p.length==7?rules.wide:rules.side);
    var dw=t.w-rule[0][rule[0].length-1][0];
    function move(x,y){return [x+(x>150?dw:0),y];}
    var result;
    if(diff(p,mapPoints(rule[0],move))<.015)result=mapPoints(rule[1],move);
    else {
        result=parallel(p,t.w,t.h);
        if(!bottom)notes.push("侧片按实际曲线偏移，请核对弧线");
    }
    put(bottom?"bodyB":"bodyT",bottom?flip(result,0,t.h+6.5):result,t.w+3,t.h+6.5);
}
function profile(id,key,w,h,mx,my){
    var t=f[id],rule=rules[key],input=flip(t.p,mx?t.w:0,my?t.h:0);
    requireOK(diff(input,rule[0])<.04,"未收录的端片或窄条轮廓 "+id+" ("+fmt(t.w)+" × "+fmt(t.h)+")，未套用旧曲线");
    put(id,flip(rule[1],mx?w:0,my?h:0),w,h);
}
// Rotate the Y end piece so its long straight edge takes the place of
// the side hem. Both straight ends receive seam allowance, no 5 cm fold.
function yEnd(){
    var t=f.L2;
    if(diff(t.p,rules.nose[0])<.04){
        profile("L2","nose",58,183.026,false,false);return;
    }
    function swap(x,y){return [y,x];}
    var p=mapPoints(t.p,swap),n=p.length;
    requireOK(n>=4 && near(p[0][0],0) && near(p[0][1],0) &&
        near(p[n-1][0],t.h) && near(p[n-1][1],0),"请核对 Y 系左端弧片的直边和节点顺序");
    var curve=parallel(p,t.h,t.w,true);
    // Extend the offset endpoint along its tangent to the outer straight edge.
    function extend(q,i,x){
        var dx=q[i]-q[0],dy=q[i+1]-q[1];
        requireOK(Math.abs(dy)>1e-6,"左端片端点切线异常");
        return q[0]+(x-q[1])*dx/dy;
    }
    var top=extend(curve[1],4,0),bottom=extend(curve[curve.length-2],2,0);
    curve[0]=[top,0,top,0,top,0];
    curve[curve.length-1]=[bottom,0,bottom,0,bottom,0];
    requireOK(Math.abs(top)<.5 && Math.abs(bottom-t.h-3)<.5,"左端片缝份超出范围");
    put("L2",mapPoints(curve,function(x,y){return [y,x-top];}),t.w+3,bottom-top);
    notes.push("左端曲片沿实际轮廓外扩 1.5 cm");
}
rect("center",0,0);
for(var j=0;j<2;j++){
    var suffix=j?"B":"T",m=f["moon"+suffix],s=f["strip"+suffix];
    side(f["body"+suffix],j);
    put("moon"+suffix,m.p,m.w,m.h);
    var sk=isY?"ysStrip":"strip"; if(near(s.h,21))sk="special"; if(near(s.h,16))sk="thin";
    profile("strip"+suffix,sk,sk=="special"?208:(sk=="thin"?201.177:201.204),sk=="special"?24:s.h+2,false,j);
}
if(isY){
    rect("L1",6.5,3);yEnd();
    rect("R1",3,3);rect("R2",6.5,3);
}else{
    var slim=near(f.L1.h,160);
    profile("L1",slim?"slim":"front",74.5,slim?163.15:174,false,false);
    profile("L2","tab",18,149,true,false);profile("R1","tab",18,149,false,false);
    if(near(f.R2.w,41)&&near(f.R2.h,182)){
        rect("R2",.5,-3);notes.push("保留右端片 41.5 × 179");
    }else rect("R2",6.5,3);
    if(sk=="special")notes.push("保留窄条 208 × 24");
}
if(!isY && near(f.bodyT.w,520))notes.push("S4 侧片按已确认的 +3 cm 生成");

// Preserve the existing layout where possible. A blank board gets three
// columns, with a separate row for every horizontal panel.
function flatten(o) {
    var pts=[];
    for(var i=0;i<o.p.length;i++){
        var a=o.p[i],b=o.p[(i+1)%o.p.length];
        for(var j=0;j<32;j++){
            var t=j/32,u=1-t;
            pts.push([o.x+u*u*u*a[0]+3*u*u*t*a[4]+3*u*t*t*b[2]+t*t*t*b[0],
                      o.y+u*u*u*a[1]+3*u*u*t*a[5]+3*u*t*t*b[3]+t*t*t*b[1]]);
        }
    }
    return pts;
}
function checkSide(o){
    var pts=flatten({x:0,y:0,p:o.p});
    function orient(a,b,c){return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);}
    for(var i=0;i<pts.length;i++){
        var a=pts[i],b=pts[(i+1)%pts.length];
        requireOK(isFinite(a[0])&&isFinite(a[1]),"侧片接点异常");
        for(var j=i+2;j<pts.length;j++){
            var c=pts[j],d=pts[(j+1)%pts.length];
            if(Math.max(a[0],b[0])<Math.min(c[0],d[0])||Math.min(a[0],b[0])>Math.max(c[0],d[0]))continue;
            if(orient(a,b,c)*orient(a,b,d)<0 && orient(c,d,a)*orient(c,d,b)<0)throw Error("裁片外扩发生自交，请检查弧线");
        }
    }
}
checkSide(out.bodyT);checkSide(out.bodyB);
if(isY)checkSide(out.L2);
function crosses(o,p) {
    var a=flatten(o),b=flatten(p);
    function sideOf(x,y,z){return (y[0]-x[0])*(z[1]-x[1])-(y[1]-x[1])*(z[0]-x[0]);}
    function inside(x,poly){
        var hit=false;
        for(var i=0;i<poly.length;i++){
            var u=poly[i],v=poly[(i+1)%poly.length];
            if((u[1]>x[1])!=(v[1]>x[1]) && x[0]<u[0]+(v[0]-u[0])*(x[1]-u[1])/(v[1]-u[1]))hit=!hit;
        }
        return hit;
    }
    if(inside(a[0],b)||inside(b[0],a))return true;
    for(var i=0;i<a.length;i++){
        var x=a[i],y=a[(i+1)%a.length];
        if(Math.max(x[0],y[0])<p.x || Math.min(x[0],y[0])>p.x+p.w)continue;
        for(var j=0;j<b.length;j++){
            var u=b[j],v=b[(j+1)%b.length];
            if(sideOf(x,y,u)*sideOf(x,y,v)<0 && sideOf(u,v,x)*sideOf(u,v,y)<0)return true;
        }
    }
    return false;
}
function layout(fresh){
    var cx=W/2,cy=H/2;
    if(old.center && !fresh){cx=old.center.x+old.center.w/2;cy=old.center.y+old.center.h/2;}
    var c=out.center,wide=Math.max(c.w,out.bodyT.w,out.bodyB.w);
    function pos(id,x,y){
        var o=out[id],prev=old[id];o.x=x;o.y=y;
        if(prev && !fresh){o.x=prev.x;o.y=prev.y;}
    }
    pos("center",cx-c.w/2,cy-c.h/2);
    for(var j=0;j<2;j++){
        var k=j?"B":"T",sgn=j?1:-1;
        var s=out["strip"+k],m=out["moon"+k],b=out["body"+k];
        var ex=cx+(j?1:-1)*(wide/2+12);
        var inner=j?"R1":"L2",outer=j?"R2":"L1";
        pos(inner,ex-(j?0:out[inner].w),cy-out[inner].h/2);
        pos(outer,ex+sgn*(out[inner].w+8)-(j?0:out[outer].w),cy-out[outer].h/2);
        var y=cy+sgn*(c.h/2+6);
        pos("strip"+k,cx+c.w/2-s.w,y-(j?0:s.h));
        y+=sgn*(s.h+4);
        var join=0;
        for(var i=0;i<b.p.length;i++)if(Math.abs(b.p[i][1]-(j?0:b.h))<.04){join=b.p[i][0];break;}
        pos("moon"+k,cx-b.w/2+join,y-(j?0:m.h));
        y+=sgn*(m.h+4);
        pos("body"+k,cx-b.w/2,y-(j?0:b.h));
    }
    for(var k=0;k<ids.length;k++){
        var v=out[ids[k]];
        if(v.x<0||v.y<0||v.x+v.w>W||v.y+v.h>H)return false;
        for(var l=0;l<k;l++){
            var u=out[ids[l]];
            if(Math.min(u.x+u.w,v.x+v.w)-Math.max(u.x,v.x)>.03 &&
               Math.min(u.y+u.h,v.y+v.h)-Math.max(u.y,v.y)>.03 && crosses(u,v))return false;
        }
    }
    return true;
}
if(!layout(false)){
    requireOK(layout(true),"裁剪画板空间不足，请放大后再运行");
    notes.push("原布局空间不足，已重新排版，请检查标注位置");
}
var edits=[];
for(var i=0;i<ids.length;i++){
    var id=ids[i],v=out[id],priorItem=old[id];
    // Keep the existing start node and winding of already matching rectangles.
    if(priorItem && priorItem.p.length==4 && v.p.length==4 && id.indexOf("strip")!=0){
        var rectOK=true;
        for(var ri=0;ri<4;ri++){
            var rr=priorItem.p[ri];
            for(var rj=0;rj<6;rj++)if(!near(rr[rj],rr[rj%2]) || !(near(rr[rj],0)||near(rr[rj],rj%2?priorItem.h:priorItem.w)))rectOK=false;
        }
        if(rectOK)v.p=mapPoints(priorItem.p,function(x,y){return [x*v.w/priorItem.w,y*v.h/priorItem.h];});
    }
    if(!priorItem||diff(priorItem.p,v.p)>.003||!near(priorItem.x,v.x)||!near(priorItem.y,v.y))edits.push(id);
}
function write(p,t){
    var abs=mapPoints(t.p,function(x,y){return [dst[0]+(t.x+x)*U,dst[1]-(t.y+y)*U];});
    var pts=[],i;
    for(i=0;i<abs.length;i++)pts.push(abs[i].slice(0,2));
    if(p.pathPoints.length!=pts.length)p.setEntirePath(pts);
    p.closed=true;
    for(i=0;i<pts.length;i++){
        var q=p.pathPoints[i];
        q.anchor=pts[i];q.leftDirection=abs[i].slice(2,4);q.rightDirection=abs[i].slice(4,6);
    }
}
var created=[],changed=[],added=null;
try{
    if(newBoard){added=doc.artboards.add(dst);added.name="裁剪";}
    for(i=0;i<edits.length;i++){
        id=edits[i];v=out[id];
        var path;
        if(old[id]){path=old[id].item;changed.push(old[id]);}
        else{
            path=layer.pathItems.add();created.push(path);
            path.name="CUT_"+id;path.filled=false;path.stroked=true;
            path.strokeWidth=f[id].item.strokeWidth||.25;path.strokeColor=f.center.item.strokeColor;
        }
        write(path,v);
        var check=read(path,dst);
        requireOK(near(check.w,v.w)&&near(check.h,v.h)&&diff(check.p,v.p)<.03,"路径回读异常 "+id+" "+fmt(check.w)+" × "+fmt(check.h));
    }
    requireOK(collect(dst,true).length==11,"未得到 11 片");
}catch(e){
    for(i=changed.length-1;i>=0;i--)write(changed[i].item,changed[i]);
    for(i=created.length-1;i>=0;i--)created[i].remove();
    if(added)added.remove();
    throw e;
}
return doc.name+" · 裁剪 Panels · 11 片\n"+(edits.length?"更新 "+changed.length+"，新增 "+created.length:"已一致，无需修改")+
    "\n侧片 "+fmt(out.bodyT.w)+" × "+fmt(out.bodyT.h)+" cm"+(notes.length?"\n"+notes.join("\n"):"");
}
if(!interactive)return generate;
try{
    if(!app.documents.length)throw Error("请先打开成品文件");
    var msg=generate(app.activeDocument);app.redraw();alert(msg+"\n未保存，请复核尺寸和标注。");
}catch(e){alert("生成裁剪画板失败\n"+e.message+" (行 "+e.line+")");}
})(true);

