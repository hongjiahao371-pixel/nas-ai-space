import {USDComposer} from './vendor/usd/USDComposer.js';

export async function parseUsd(buffer, manager, signal) {
  const data=await new Promise((resolve,reject)=>{
    const worker=new Worker('/assets/usd-worker.js?v=1',{type:'module'});
    let timer;
    const finish=(error,data)=>{clearTimeout(timer);signal?.removeEventListener('abort',abort);worker.terminate();error?reject(error):resolve(data)};
    const abort=()=>finish(new Error('预览已关闭'));
    if(signal?.aborted){abort();return;}
    signal?.addEventListener('abort',abort,{once:true});
    timer=setTimeout(()=>finish(new Error('USD 解析超过 60 秒，请先简化')),60000);
    worker.onerror=()=>finish(new Error('USD 解码器启动失败'));
    worker.onmessage=({data})=>finish(data.error?new Error(data.error):null,data);
    worker.postMessage(buffer,[buffer]);
  });
  const composer=new USDComposer(manager);
  const model=composer.compose(data.root,data.assets,{},data.basePath);
  await Promise.all(composer.texturePromises);
  model.userData.previewWarnings=['USD 静态场景预览；外部引用与外部贴图需要先打包为 USDZ'];
  return model;
}
