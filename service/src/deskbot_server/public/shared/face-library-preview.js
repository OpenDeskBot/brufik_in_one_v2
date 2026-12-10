/* Render the same normalized RGB565 primitives used by the ROM. */
window.DeskbotFaceLibrary = (() => {
  const layers = ['bg','nose','mouth','eye_l','eye_r','extra'];
  const mix = (a,b,t) => a+(b-a)*t;
  function color(value) {
    return [(value>>11)*255/31, ((value>>5)&63)*255/63, (value&31)*255/31];
  }
  function paint(ctx,p,other,t,opacity) {
    const [layer,shape,c,x,y,w,h,r,x1,y1,x2,y2,size,text]=p;
    const a=color(other[2]), b=color(c);
    const rgb=a.map((v,i)=>Math.round(mix(v,b[i],t)));
    ctx.fillStyle=ctx.strokeStyle='rgb('+rgb.join(',')+')';
    ctx.globalAlpha=opacity;
    ctx.beginPath();
    if(shape==='line'){ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();return;}
    if(shape==='text'){ctx.font=(size*8)+'px monospace';ctx.textBaseline='top';ctx.fillText(text,x,y);return;}
    if(shape.startsWith('circle'))ctx.arc(x,y,Math.max(0,r),0,2*Math.PI);
    else if(shape.startsWith('ellipse'))ctx.ellipse(x,y,Math.max(0,w),Math.max(0,h),0,0,2*Math.PI);
    else if(shape.startsWith('round_rect'))ctx.roundRect(x,y,w,h,Math.max(0,Math.min(r,w/2,h/2)));
    else ctx.rect(x,y,w,h);
    if(shape==='ellipse'||shape.endsWith('_outline'))ctx.stroke();else ctx.fill();
  }
  function pose(lib,scene,i){
    const [start,n]=lib.frames[scene.frame_offset+i];
    return lib.primitives.slice(start,start+n);
  }
  function draw(canvas,lib,scene,index,t,kind){
    const ctx=canvas.getContext('2d');
    ctx.globalAlpha=1;ctx.fillStyle='#000';ctx.fillRect(0,0,284,240);
    const prev=pose(lib,scene,Math.max(0,index-1)),curr=pose(lib,scene,index);
    for(const layer of (kind==='phonemes'?['mouth']:layers)){
      const a=prev.filter(p=>p[0]===layer), b=curr.filter(p=>p[0]===layer);
      for(let j=0;j<Math.max(a.length,b.length);j++){
        const before=a[j],after=b[j];
        if(before && after && before[1]===after[1] && before[12]===after[12] && before[13]===after[13]){
          const p=after.slice();
          for(let k=3;k<=11;k++)p[k]=Math.round(mix(before[k],after[k],t));
          paint(ctx,p,before,t,1);
        }else{
          if(before && t<0.5)paint(ctx,before,before,1,1-2*t);
          if(after && t>=0.5)paint(ctx,after,after,1,2*t-1);
        }
      }
    }
    ctx.globalAlpha=1;
  }
  return {draw};
})();
