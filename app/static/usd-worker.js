import {USDAParser} from './vendor/usd/USDAParser.js';
import {USDCParser} from './vendor/usd/USDCParser.js';
import {unzipSync} from './vendor/three/fflate.module.js';

// Decode only data here: no scripts, remote layers or textures are evaluated.
self.onmessage = ({data:buffer}) => {
  try {
    const bytes = new Uint8Array(buffer), decoder = new TextDecoder();
    const parse = bytes => decoder.decode(bytes.subarray(0,8)) === 'PXR-USDC'
      ? new USDCParser().parseData(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset+bytes.byteLength))
      : new USDAParser().parseData(decoder.decode(bytes));
    let root, assets={}, basePath='';
    if (bytes[0]===80 && bytes[1]===75) {
      let declared=0, entries=0;
      const zip=unzipSync(bytes,{filter:file=>{
        declared+=file.originalSize;
        if(++entries>10000||declared>160*1024*1024)throw new Error('USDZ 解压内容超过预览限制');
        return true;
      }}), names=Object.keys(zip);let total=0;
      for (const name of names) {
        total+=zip[name].byteLength;
        if(total>160*1024*1024)throw new Error('USDZ 解压内容超过 160 MB');
        if(/\.(usd|usda|usdc)$/i.test(name))assets[name]=parse(zip[name]);
        else if(/\.(png|jpg|jpeg|avif)$/i.test(name))assets[name]=zip[name];
      }
      root=assets[names[0]];
      basePath=names[0]?.includes('/')?names[0].slice(0,names[0].lastIndexOf('/')):'';
    } else root=parse(bytes);
    if(!root?.specsByPath)throw new Error('USD 文件缺少有效的场景根层');
    let specs=0,points=0;
    for(const layer of new Set([root,...Object.values(assets)])) {
      for(const [path,spec] of Object.entries(layer.specsByPath||{})) {
        if(++specs>100000)throw new Error('USD 场景内容过多，请先简化');
        const value=spec.fields?.default;
        if(path.endsWith('.points')&&value?.length)points+=value.length;
      }
    }
    if(points>6000000)throw new Error('USD 网格超过预览限制，请先简化');
    self.postMessage({root,assets,basePath});
  } catch(error) {self.postMessage({error:error?.message||String(error)});}
};
