/* Illustrator, 1:10 HAIL template. Only four existing cut paths are edited.
   No save, selection change, layer creation or clipboard use. */
(function (doc, batch) {
    var unit = 72/25.4, layer, plans = [], eps = 0.04;
    function check(ok, msg) { if (!ok) throw Error(msg); }
    function near(x,y) { return Math.abs(x-y)<eps; }
    function board(name) {
        var hits=[];
        for(var i=0;i<doc.artboards.length;i++) if(doc.artboards[i].name==name) hits.push(doc.artboards[i].artboardRect);
        check(hits.length==1,"画板不唯一或缺失 "+name);
        return hits[0];
    }
    function paths(r) {
        var a=[];
        for(var i=0;i<layer.pageItems.length;i++){
            var p=layer.pageItems[i], b=p.geometricBounds;
            if(p.typename=="PathItem" && p.closed && !p.guides && !p.clipping &&
                b[0]>=r[0]-.1 && b[2]<=r[2]+.1 && b[1]<=r[1]+.1 && b[3]>=r[3]-.1) a.push(p);
        }
        return a;
    }
    function match(a,n,minW,minH,maxH,count) {
        var out=[];
        for(var i=0;i<a.length;i++){
            var p=a[i],h=p.height/unit;
            if(p.pathPoints.length==n && p.width/unit>minW && h>minH && h<maxH) out.push(p);
        }
        check(out.length==count,"无法唯一匹配 "+n+" 节点轮廓，找到 "+out.length+" 条，预期 "+count);
        out.sort(function(a,b){return b.top-a.top;});
        return out;
    }
    function shape(p,flip,mirror) {
        var b=p.geometricBounds, out=[];
        function local(q){ return [mirror?b[2]-q[0]:q[0]-b[0],flip?q[1]-b[3]:b[1]-q[1]]; }
        for(var i=0;i<p.pathPoints.length;i++){
            var q=p.pathPoints[i];
            out.push([local(q.anchor),local(q.leftDirection),local(q.rightDirection)]);
        }
        return out;
    }
    function same(a,b) {
        for(var i=0;i<a.length;i++) for(var j=0;j<3;j++) for(var k=0;k<2;k++)
            if(Math.abs(a[i][j][k]-b[i][j][k])>.05) return false;
        return true;
    }
    function plan(p,s) {
        check(p.editable && !p.hidden && !p.locked,"裁片已隐藏或锁定");
        var old=shape(p), b=p.geometricBounds;
        if(!same(old,s))plans.push({p:p,x:b[0],y:b[1],old:old,next:s});
    }
    function write(t,s) {
        function abs(q){return [t.x+q[0],t.y-q[1]];}
        for(var i=0;i<s.length;i++){
            var q=t.p.pathPoints[i];
            q.anchor=abs(s[i][0]);q.leftDirection=abs(s[i][1]);q.rightDirection=abs(s[i][2]);
        }
    }
    function run(){
        layer=doc.layers.getByName("Panels");
        var f=paths(board("成品")),c=paths(board("裁剪")),m=paths(board("用料"));
        check(f.length==11 && c.length==11,"仅支持成品和裁剪各 11 片的模板");
        var body=match(f,8,350,70,150,2), moon=match(f,6,220,25,80,2);
        var target=match(c,11,350,70,150,2), small=match(c,6,220,25,80,2);
        var refs=match(m,11,350,70,150,2);
        if(refs[0].left>refs[1].left)refs.reverse();
        var base=refs[0];
        check(same(shape(base),shape(refs[1],false,true)),"用料侧片未水平镜像配对");
        check(same(shape(body[0]),shape(body[1],true)) && same(shape(moon[0]),shape(moon[1],true)),"成品上下轮廓不对称");
        check(near((base.width-body[0].width)/unit,3) && near((base.height-body[0].height)/unit,6.5),"用料侧片与成品不符。请先核对加量，预期宽 +3、高 +6.5 cm");
        check(near((base.pathPoints[4].anchor[0]-base.pathPoints[3].anchor[0]-moon[0].width)/unit,1.43),"月牙拼接段与用料侧片不匹配");
        check(same(shape(target[0]),shape(target[1],true)) && same(shape(small[0]),shape(small[1],true)),"裁剪上下轮廓不对称");
        for(var i=0;i<2;i++){
            check(near(target[i].height/unit,base.height/unit) && near(small[i].height/unit,moon[i].height/unit),"高度变化需先复核排版");
            check(target[i].left+base.width<board("裁剪")[2] && small[i].left+moon[i].width<board("裁剪")[2],"轮廓超出画板");
            plan(target[i],shape(base,i==0)); plan(small[i],shape(moon[i]));
        }
        if(!plans.length)return "四片已同步，无需修改";
        var msg=doc.name+" · 裁剪 / Panels\n侧片 "+(target[0].width/unit).toFixed(1)+" → "+(base.width/unit).toFixed(1)+" cm\n月牙 "+(small[0].width/unit).toFixed(2)+" → "+(moon[0].width/unit).toFixed(2)+" cm";
        if(!batch && !confirm(msg+"\n沿用用料侧片与成品月牙轮廓，保留左上定位，不保存。继续？"))return "取消";
        try {
            for(i=0;i<plans.length;i++)write(plans[i],plans[i].next);
            for(i=0;i<plans.length;i++)check(same(shape(plans[i].p),plans[i].next),"曲线回读不符");
        }catch(e){for(i=0;i<plans.length;i++)write(plans[i],plans[i].old);throw e;}
        return msg+"\n已更新 "+plans.length+" 条路径，请核对标注。";
    }
    try {var result=run();if(!batch && result!="取消")alert(result);return result;}
    catch(e){if(batch)throw e;alert(e.message);}
})(app.activeDocument, false);
