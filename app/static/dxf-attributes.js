// ATTRIB records immediately follow their INSERT. Their coordinates are already
// in the owner's space, while constant ATTDEF values remain in the block.
const components=new Map([
  [10,['startPoint','x']], [20,['startPoint','y']], [30,['startPoint','z']],
  [11,['endPoint','x']], [21,['endPoint','y']], [31,['endPoint','z']],
  [210,['extrusionDirection','x']], [220,['extrusionDirection','y']], [230,['extrusionDirection','z']],
]);

function readAttribute(scanner, first, header) {
  const attribute = {type:first.value};
  let embedded=null, subclass='', extraFields=false;
  for (let group=scanner.next(); !scanner.isEOF() && group.code!==0; group=scanner.next()) {
    const {code,value}=group;
    if (code===101 && value==='Embedded Object') {
      embedded={type:'MTEXT',text:''};
      attribute.mtext=embedded;
      continue;
    }
    if (code===100) {subclass=value;continue;}
    // R2018 appends attribute type, reserved alignment and a duplicate point.
    // Those codes also occur in AcDbText for mirrored, fitted and centered text.
    if (!embedded && code===71 && (subclass==='AcDbAttribute' || subclass==='AcDbAttributeDefinition')
        && header?.$ACADVER>='AC1032' && scanner.peek().code===72 && scanner.peek().value===0) extraFields=true;
    if (!embedded && (subclass==='AcDbXrecord' || extraFields)) continue;
    const part=embedded||attribute;
    const component=components.get(code);
    if (component) {
      let [field,axis]=component;
      if (embedded && field==='startPoint') field='position';
      if (embedded && field==='endPoint') field='directionVector';
      (part[field]||={})[axis]=value;
      continue;
    }
    switch (code) {
      case 1: if (embedded) embedded.text+=value; else attribute.text=value; break;
      case 2: if (!embedded) attribute.tag=value; break;
      case 3: if (embedded) embedded.text+=value; break; // ATTDEF prompt is not display text.
      case 7: part.styleName=value; break;
      case 38: if (!embedded) attribute.elevation=value; break;
      case 40: part.height=value; break;
      case 41: if (embedded) embedded.width=value; else attribute.xScale=value; break;
      case 50: part.rotation=value; break;
      case 51: if (!embedded) attribute.oblique=value; break;
      case 70: if (!embedded) {attribute.invisible=!!(value&1);attribute.constant=!!(value&2);} break;
      case 71: if (embedded) embedded.attachmentPoint=value; else attribute.generationFlags=value; break;
      case 72: if (!embedded) attribute.halign=value; break;
      case 74: if (!embedded) attribute.valign=value; break;
      default: if (!embedded) DxfParser.checkCommonEntityProperties(attribute,group,scanner);
    }
  }
  if (attribute.elevation) {
    for (const point of [attribute.startPoint,attribute.endPoint]) if(point && point.z===undefined) point.z=attribute.elevation;
  }
  const displayed=embedded||attribute;
  const points=[displayed.startPoint,displayed.endPoint,displayed.position,displayed.directionVector,displayed.extrusionDirection];
  if (points.some(p=>p && (!Number.isFinite(p.x) || !Number.isFinite(p.y) || !Number.isFinite(p.z??0)))) {
    attribute.attributeWarning='图签文字坐标不完整';
  }
  return attribute;
}

class AttributeDefinition {
  constructor() {this.ForEntityName='ATTDEF';}
  parseEntity(scanner,first,header) {return readAttribute(scanner,first,header);}
}

export function registerBlockAttributes(parser) {
  parser.registerEntityHandler(AttributeDefinition);
  parser.onInsertParsed=(insert,scanner,header)=>{
    const attributes=[];
    let group=scanner.lastReadGroup;
    while (group.code===0 && group.value==='ATTRIB') {
      attributes.push(readAttribute(scanner,group,header));
      group=scanner.lastReadGroup;
    }
    if (attributes.length) insert.attributes=attributes;
  };
}
