// Pre-R11 DWG can store "*D" on several BLOCK entities, while the block table
// has the distinct names actually referenced by dimensions. LibreDWG writes
// DXF blocks by iterating that table in object order, skipping Model Space.
// Only restore names when the complete emitted sequence agrees with the table.
export function restoreDimensionBlocks(dxf, blocks, names) {
  if (blocks.length!==names.length || new Set(names.map(n=>n.toUpperCase())).size!==names.length) return false;
  for (let i=0; i<names.length; i++) {
    const emitted=blocks[i].name?.toUpperCase(), actual=names[i].toUpperCase();
    if (emitted!==actual && !(emitted==='*D' && /^\*D\d+$/.test(actual))) return false;
  }
  const restored=Object.create(null);
  for (let i=0; i<names.length; i++) {
    blocks[i].name=names[i];
    restored[names[i]]=blocks[i];
  }
  dxf.blocks=restored;
  return true;
}

export function readLegacyBlockTable(module) {
  const {data,error}=module.dwg_read_file('source.dwg');
  if (!data) return null;
  if (error>=128) {module.dwg_abandon(data);return null;}
  try {
    const count=module.dwg_get_num_objects(data);
    if (count>100000) return null;
    const model=module.dwg_model_space_object(data), names=[], txtStyles=[];
    for (let i=0; i<count; i++) {
      const obj=module.dwg_get_object(data,i);
      if (!obj || obj===model) continue;
      const type=module.dwg_object_get_dxfname(obj);
      if (type==='BLOCK_HEADER') {
        if (!module.get_first_owned_block(obj)) return null;
        const name=module.dwg_obj_table_get_name(obj);
        if (typeof name!=='string' || !name) return null;
        names.push(name);
      } else if (type==='STYLE') {
        const entry=module.dwg_object_to_object_tio(obj);
        const font=module.dwg_dynapi_entity_value(entry,'font_file');
        if (font.success && /^txt(?:\.shx)?$/i.test(font.data)) txtStyles.push(module.dwg_obj_table_get_name(obj).toUpperCase());
      }
    }
    return {names,txtStyles};
  } finally {module.dwg_free(data);}
}
