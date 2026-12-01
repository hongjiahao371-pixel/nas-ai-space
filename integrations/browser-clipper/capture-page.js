globalThis.NASCapture = (() => {
// The injected function keeps restoration state in the extension's isolated world.
async function pageCaptureStep(action, expectedUrl, position = 0) {
  if (location.href !== expectedUrl && action!=='restore') throw new Error('网页已切换，已停止截图');
  const key = '__nasFullPageCapture';
  let state = globalThis[key];
  const metrics = () => ({x:scrollX,y:scrollY,width:document.documentElement.clientWidth,
    height:Math.max(document.documentElement.scrollHeight,document.body?.scrollHeight || 0),
    viewportWidth:innerWidth,viewportHeight:innerHeight,cancelled:Boolean(state?.cancelled)});
  if (action === 'begin') {
    if (state) throw new Error('当前网页已有截图任务');
    state = {x:scrollX,y:scrollY,styles:[],controller:new AbortController(),cancelled:false,hidden:false};
    globalThis[key] = state;
    document.addEventListener('keydown',event => { if (event.key === 'Escape') state.cancelled=true; },
      {capture:true,signal:state.controller.signal});
    for (const element of [document.documentElement,document.body].filter(Boolean)) {
      for (const [property,value] of [['scroll-behavior','auto'],['scroll-snap-type','none']]) {
        state.styles.push([element,property,element.style.getPropertyValue(property),element.style.getPropertyPriority(property)]);
        element.style.setProperty(property,value,'important');
      }
    }
    await Promise.race([
      new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))),
      new Promise(resolve=>setTimeout(resolve,500)),
    ]);
  }
  if (action === 'restore') {
    if(!state)return {restored:false};
    for (const [element,property,value,priority] of state.styles.reverse()) {
      if (value) element.style.setProperty(property,value,priority); else element.style.removeProperty(property);
    }
    state.controller.abort();
    if(location.href===expectedUrl)window.scrollTo({left:state.x,top:state.y,behavior:'instant'});
    delete globalThis[key];
    return {restored:true};
  }
  if (!state) throw new Error('截图任务已失效');
  if (action === 'scroll') {
    if (position > 0 && !state.hidden) {
      const elements = document.querySelectorAll('body *');
      if (elements.length > 30000) throw new Error('页面元素过多，请改用区域截图');
      for (const element of elements) {
        if (['fixed','sticky'].includes(getComputedStyle(element).position)) {
          state.styles.push([element,'visibility',element.style.getPropertyValue('visibility'),element.style.getPropertyPriority('visibility')]);
          element.style.setProperty('visibility','hidden','important');
        }
      }
      state.hidden=true;
    }
    window.scrollTo({left:0,top:position,behavior:'instant'});
  }
  return metrics();
}

async function captureFullPage(tab, progress, cancelled) {
  const {extension} = NASClipper;
  const execute = async (action,position=0) => {
    const [{result}] = await extension.scripting.executeScript({target:{tabId:tab.id},func:pageCaptureStep,args:[action,tab.url,position]});
    if (!result) throw new Error('网页已切换或无法访问，请重新打开采集工具');
    return result;
  };
  let begun=false;
  const active = async () => {
    const [current] = await extension.tabs.query({active:true,windowId:tab.windowId});
    if (current?.id !== tab.id || current.url !== tab.url) throw new Error('当前网页已切换，截图已取消');
  };
  try {
    await extension.tabs.update(tab.id,{active:true});
    const initial=await execute('begin');begun=true;
    if (initial.height > 30000 || initial.height / initial.viewportHeight > 60) throw new Error('页面太长，请使用区域截图；整页最多 30,000 像素或 60 屏');
    const canvas=document.createElement('canvas');
    let context,scaleX,scaleY,totalHeight=initial.height;
    const started=Date.now();
    for (let target=0;target<totalHeight;) {
      if (cancelled() || Date.now()-started>120000) throw new Error('截图已取消或超时');
      await active();
      await execute('scroll',target);
      await new Promise(resolve=>setTimeout(resolve,650));
      const info=await execute('metrics');
      if (info.cancelled) throw new Error('已取消整页截图');
      if (info.height!==totalHeight || info.width!==initial.width || info.viewportHeight!==initial.viewportHeight || info.viewportWidth!==initial.viewportWidth)
        throw new Error('页面尺寸发生变化，请等加载完成后重新截图');
      await active();
      const data=await extension.tabs.captureVisibleTab(tab.windowId,{format:'png'});
      await active();
      const after=await execute('metrics');
      if (after.cancelled || Math.abs(after.y-info.y)>1 || after.x!==info.x) throw new Error('页面滚动发生变化，截图已取消');
      const bitmap=await createImageBitmap(await (await fetch(data)).blob());
      try {
        if (!context) {
          scaleX=bitmap.width/info.viewportWidth;scaleY=bitmap.height/info.viewportHeight;
          const width=Math.round(info.width*scaleX),height=Math.round(totalHeight*scaleY);
          if (width*height>40000000 || height>32767) throw new Error('整页超过 4000 万像素，请使用区域截图');
          canvas.width=width;canvas.height=height;
          context=canvas.getContext('2d');
          if (!context) throw new Error('浏览器无法创建整页截图');
        }
        const offset=target-info.y;
        const height=Math.min(info.viewportHeight-offset,totalHeight-target);
        if (offset < -1 || height<=0) throw new Error('网页不支持整页滚动，请改用区域截图');
        const destination=Math.round(target*scaleY),bottom=Math.round((target+height)*scaleY);
        context.drawImage(bitmap,0,Math.round(offset*scaleY),canvas.width,bottom-destination,
          0,destination,canvas.width,bottom-destination);
        target+=height;
        progress(`整页截图 ${Math.min(100,Math.round(target/totalHeight*100))}% · 按 Esc 取消`);
      } finally {bitmap.close();}
    }
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if (!blob || blob.size>20*1024*1024) throw new Error('截图超过 20 MB，请缩小范围');
    return blob;
  } finally {
    if (begun) await execute('restore').catch(()=>{});
  }
}
return {captureFullPage};
})();
