/* One disposable worker per CAD file. No source data leaves this origin. */
async function readDrawing(text,legacyModule) {
  importScripts('./vendor/cad/dxf-parser/dxf-parser.js?v=6');
  const {default:HatchHandler} = await import('./vendor/cad/dxf-hatch/hatch.js?v=2');
  const {buildHatch} = await import('./dxf-hatches.js?v=3');
  const {registerBlockAttributes} = await import('./dxf-attributes.js?v=1');
  const {registerCadLayouts} = await import('./dxf-layouts.js?v=2');
  const parser = new DxfParser();
  registerCadLayouts(parser);
  registerBlockAttributes(parser);
  parser.registerEntityHandler(HatchHandler);
  const savedBlocks = [];
  if (legacyModule) parser.onBlockParsed = block => savedBlocks.push(block);
  const dxf = parser.parseSync(text);
  if (legacyModule && savedBlocks.some(block => block.name==='*D')) {
    const {readLegacyBlockTable,restoreDimensionBlocks} = await import('./legacy-dwg-blocks.js?v=1');
    const table = readLegacyBlockTable(legacyModule);
    if (table && restoreDimensionBlocks(dxf,savedBlocks,table.names)) dxf.legacyTxtStyles=table.txtStyles;
  }
  const transfer = [];
  let vertexCount = 0;
  for (const section of [dxf, ...Object.values(dxf.blocks || {})]) {
    for (const entity of section.entities || []) {
      if (entity.type !== 'HATCH') continue;
      if (!entity.hatchWarning && entity.visible !== false && dxf.tables?.layer?.layers?.[entity.layer]?.visible !== false) {
        let geometry;
        try { geometry = buildHatch(entity); }
        catch (error) { entity.hatchWarning = error.message; }
        if (geometry) {
          vertexCount += ((geometry.vertices?.length||0)+(geometry.segments?.length||0)+(geometry.dots?.length||0))/2;
          if (vertexCount>2000000) throw new Error('DXF 填充超过 200 万顶点，请先简化');
          entity.hatchGeometry = geometry;
          for (const array of Object.values(geometry)) {
            if (ArrayBuffer.isView(array)) transfer.push(array.buffer);
          }
        }
      }
      delete entity.boundaryLoops;
      delete entity.definitionLines;
      delete entity.seedPoints;
    }
  }
  return {dxf,transfer};
}

self.onmessage = async ({data:{format,buffer}}) => {
  try {
    let result;
    if (['step','stp','iges','igs','brep','brp'].includes(format)) {
      importScripts('./vendor/cad/occt-import-js/occt-import-js.js');
      const occt = await occtimportjs({locateFile:name=>new URL('./vendor/cad/occt-import-js/'+name,self.location.href).href});
      const read = ['step','stp'].includes(format) ? 'ReadStepFile' : ['iges','igs'].includes(format) ? 'ReadIgesFile' : 'ReadBrepFile';
      const parsed = occt[read](new Uint8Array(buffer), {linearUnit:'millimeter',linearDeflectionType:'bounding_box_ratio',linearDeflection:.002,angularDeflection:.35});
      if (!parsed.success) throw new Error('CAD 文件无法解析，请检查文件是否完整');
      let count=0;
      const meshes=parsed.meshes.map(mesh=>{
        count+=mesh.attributes.position.array.length/3;
        if (count>2000000) throw new Error('CAD 网格超过 200 万顶点，请先简化');
        return {name:mesh.name,positions:new Float32Array(mesh.attributes.position.array),
          normals:mesh.attributes.normal ? new Float32Array(mesh.attributes.normal.array) : null,
          indices:new Uint32Array(mesh.index.array),color:mesh.color,faces:mesh.brep_faces};
      });
      result={meshes};
    } else if (format==='ifc') {
      const {IfcAPI}=await import('./vendor/cad/web-ifc/web-ifc-api.js');
      const api=new IfcAPI();api.SetWasmPath(new URL('./vendor/cad/web-ifc/',self.location.href).href,true);await api.Init(undefined,true);
      const id=api.OpenModel(new Uint8Array(buffer),{COORDINATE_TO_ORIGIN:true,CIRCLE_SEGMENTS:24});
      if (id<0) throw new Error('IFC 文件无法打开');
      const meshes=[];let count=0;
      try {
        api.StreamAllMeshes(id, mesh=>{
          for (let i=0;i<mesh.geometries.size();i++) {
            const item=mesh.geometries.get(i),geometry=api.GetGeometry(id,item.geometryExpressID);
            try {
              const raw=api.GetVertexArray(geometry.GetVertexData(),geometry.GetVertexDataSize());
              count+=raw.length/6;if (count>2000000) throw new Error('IFC 网格超过 200 万顶点，请先简化');
              const positions=new Float32Array(raw.length/2),normals=new Float32Array(raw.length/2);
              for (let j=0;j<raw.length/6;j++) {positions.set(raw.subarray(j*6,j*6+3),j*3);normals.set(raw.subarray(j*6+3,j*6+6),j*3);}
              meshes.push({positions,normals,indices:api.GetIndexArray(geometry.GetIndexData(),geometry.GetIndexDataSize()).slice(),
                color:[item.color.x,item.color.y,item.color.z],opacity:item.color.w,matrix:Array.from(item.flatTransformation)});
            } finally {geometry.delete();}
          }
        });
      } finally {api.CloseModel(id);api.Dispose();}
      result={meshes};
    } else if (format==='dwg') {
      const {default:createModule}=await import('./vendor/cad/libredwg/libredwg-web.js');
      const module=await createModule({locateFile:name=>new URL('./vendor/cad/libredwg/'+name,self.location.href).href});
      module.FS.writeFile('source.dwg',new Uint8Array(buffer));
      try {
        const code=module.dwg_write_dxf('source.dwg','preview.dxf');
        if(code!==0)throw new Error('DWG 文件无法转换，请检查文件版本或完整性');
        const size=module.FS.stat('preview.dxf').size;
        if(size>160*1024*1024)throw new Error('DWG 解码内容超过 160 MB，请先简化');
        const signature=new TextDecoder().decode(new Uint8Array(buffer,0,Math.min(6,buffer.byteLength)));
        const preR11=/^AC100[1-6]$/.test(signature);
        result=await readDrawing(module.FS.readFile('preview.dxf',{encoding:'utf8'}),preR11?module:null);
      } finally {
        module.FS.unlink('source.dwg');
        if(module.FS.analyzePath('preview.dxf').exists)module.FS.unlink('preview.dxf');
      }
    } else if (format==='dxf') {
      result=await readDrawing(new TextDecoder().decode(buffer));
    } else throw new Error('未知 CAD 格式');
    const transfer=result.transfer || [];
    delete result.transfer;
    for (const mesh of result.meshes||[]) for (const key of ['positions','normals','indices']) if(mesh[key]) transfer.push(mesh[key].buffer);
    self.postMessage({result},transfer);
  } catch(error) {self.postMessage({error:error?.message||String(error)});}
};
