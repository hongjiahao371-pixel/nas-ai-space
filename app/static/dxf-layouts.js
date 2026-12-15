// Paper-space names and tab order come from LAYOUT objects. The block table
// record handle also identifies the sheet when it is not the saved active tab.
function readLayoutObjects(scanner) {
  const layouts=[];
  let pending=null, inLayout=false;
  for (let group=scanner.next(); !scanner.isEOF(); group=scanner.next()) {
    const {code,value}=group;
    if (code===0) {
      if (pending?.owner && pending.name) layouts.push(pending);
      if (value==='ENDSEC') break;
      pending=value==='LAYOUT'?{}:null;
      inLayout=false;
    } else if (pending) {
      if (code===100) inLayout=value==='AcDbLayout';
      else if (inLayout) {
        if (code===1) pending.name=String(value).replace(/\\U\+([0-9a-f]{4})/gi,(_,hex)=>String.fromCharCode(parseInt(hex,16)));
        if (code===71) pending.tabOrder=value;
        if (code===330) pending.owner=value;
      }
    }
  }
  return layouts;
}

const pointFields=new Map([[10,'center'],[12,'viewCenter'],[16,'direction'],[17,'target']]);

class Viewport {
  constructor() {this.ForEntityName='VIEWPORT';}
  parseEntity(scanner) {
    const viewport={type:'VIEWPORT',frozenLayerHandles:[]};
    for (let group=scanner.next(); !scanner.isEOF() && group.code!==0; group=scanner.next()) {
      const {code,value}=group;
      // Read components separately so a damaged point cannot consume the next record.
      const base=code>=30 && code<40 ? code-20 : code>=20 && code<30 ? code-10 : code;
      const field=pointFields.get(base);
      if(field && code<40){
        (viewport[field]||={})[code===base?'x':code===base+10?'y':'z']=value;
        continue;
      }
      switch (code) {
        case 40: viewport.width=value;break;
        case 41: viewport.height=value;break;
        case 42: viewport.lensLength=value;break;
        case 43: viewport.frontClip=value;break;
        case 44: viewport.backClip=value;break;
        case 45: viewport.viewHeight=value;break;
        case 51: viewport.twist=value;break;
        case 68: viewport.status=value;break;
        case 69: viewport.id=value;break;
        case 90: viewport.flags=value;break;
        case 331: viewport.frozenLayerHandles.push(value);break;
        case 340: viewport.clipBoundary=value;break;
        default: DxfParser.checkCommonEntityProperties(viewport,group,scanner);
      }
    }
    if([...pointFields.values()].some(field=>viewport[field] &&
        ![viewport[field].x,viewport[field].y].every(Number.isFinite))) viewport.warning='图纸视口的坐标不完整';
    return viewport;
  }
}

export function registerCadLayouts(parser) {
  parser.readLayoutObjects=readLayoutObjects;
  parser.registerEntityHandler(Viewport);
}

export function cadLayouts(data) {
  const byOwner=new Map((data.layouts||[]).map(layout=>[layout.owner,layout]));
  const paperBlocks=Object.values(data.blocks||{}).filter(b=>/^[*$]paper_space\d*$/i.test(b.name||''));
  const model={id:'model',name:'模型空间',entities:[]};
  const owners=new Map(), sheets=[];
  for (const block of paperBlocks) {
    const owner=block.ownerHandle && block.ownerHandle!=='0' ? block.ownerHandle : null;
    const meta=byOwner.get(owner);
    const sheet={id:'sheet-'+(owner||block.name),name:meta?.name||'',order:meta?.tabOrder??Infinity,
      block:block.name,entities:[...(block.entities||[])]};
    sheets.push(sheet);
    if(owner) owners.set(owner,sheet);
  }
  let active=sheets.find(s=>/^[*$]paper_space$/i.test(s.block));
  for (const item of data.entities||[]) {
    let sheet=owners.get(item.ownerHandle);
    if(!sheet && item.inPaperSpace){
      // Older DXF files identify paper entities only by group 67.
      if(!active){active={id:'sheet-paper',name:'',order:0,entities:[]};sheets.push(active);}
      sheet=active;
    }
    (sheet||model).entities.push(item);
  }
  const pages=sheets.sort((a,b)=>a.order-b.order);
  pages.forEach((s,i)=>{
    if(!s.name) s.name='布局 '+(i+1);
    const views=s.entities.filter(e=>e.type==='VIEWPORT');
    const overall=views.find(v=>v.id===1)||views.find(v=>v.status===1)
      ||(views[0]?.id===0 && views[0]?.status===0 ? views[0]:null);
    s.mainViewport=overall;
    s.active=s===active;
  });
  return [model,...pages];
}
