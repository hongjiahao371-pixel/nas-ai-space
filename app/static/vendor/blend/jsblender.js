// src/blocks.ts
var decodeCode = (buf, offset) => {
  let end = 4;
  for (let i = 0; i < 4; i++) {
    if (buf[offset + i] === 0) {
      end = i;
      break;
    }
  }
  let s = "";
  for (let i = 0; i < end; i++) s += String.fromCharCode(buf[offset + i] ?? 0);
  return s;
};
var readBlocks = (buf, header) => {
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  const little = header.endianness === "little";
  const blocks = [];
  let pos = header.size;
  while (pos < buf.length) {
 if(blocks.length>1000000)throw new Error("Too many Blender blocks");
    if (header.largeFormat) {
      if (pos + 32 > buf.length) break;
      const code2 = decodeCode(buf, pos);
      const sdnaIndex2 = view.getUint32(pos + 4, little);
      const oldPtr2 = view.getBigUint64(pos + 8, little);
      const size2 = Number(view.getBigUint64(pos + 16, little));
      const count2 = Number(view.getBigUint64(pos + 24, little));
      if (!Number.isSafeInteger(size2) || !Number.isSafeInteger(count2) || pos+32+size2>buf.length) throw new Error("Invalid Blender block size");
      blocks.push({ code: code2, sdnaIndex: sdnaIndex2, oldPtr: oldPtr2, size: size2, count: count2, dataOffset: pos + 32 });
      if (code2 === "ENDB") break;
      pos += 32 + size2;
      continue;
    }
    const headerSize = 16 + header.pointerSize;
    if (pos + headerSize > buf.length) break;
    const code = decodeCode(buf, pos);
    const size = view.getUint32(pos + 4, little);
    const oldPtr = header.pointerSize === 8 ? view.getBigUint64(pos + 8, little) : BigInt(view.getUint32(pos + 8, little));
    const sdnaIndex = view.getUint32(pos + 8 + header.pointerSize, little);
    const count = view.getUint32(pos + 12 + header.pointerSize, little);
    if(pos+headerSize+size>buf.length)throw new Error("Invalid Blender block size"); blocks.push({ code, sdnaIndex, oldPtr, size, count, dataOffset: pos + headerSize });
    if (code === "ENDB") break;
    pos += headerSize + size;
  }
  return blocks;
};

// src/decompress.ts
import { decompress as zstdDecompress } from "./fzstd.js";
var ZSTD_MAGIC = [40, 181, 47, 253];
var GZIP_MAGIC = [31, 139];
var BLENDER_MAGIC_FIRST = 66;
var hasMagic = (buf, magic) => {
  if (buf.length < magic.length) return false;
  for (let i = 0; i < magic.length; i++) {
    if (buf[i] !== magic[i]) return false;
  }
  return true;
};
var decompressBlend = (buf) => {
  if (hasMagic(buf, ZSTD_MAGIC)) return zstdDecompress(buf);
  if (hasMagic(buf, GZIP_MAGIC)) {
    const g = globalThis;
    if (g.Bun?.gunzipSync) return g.Bun.gunzipSync(buf);
    throw new Error(
      "gzip-compressed .blend files are not supported in this runtime; re-save the file with Blender 3+ (zstd) or decompress it first"
    );
  }
  if (buf[0] === BLENDER_MAGIC_FIRST) return buf;
  throw new Error("Not a .blend file: unrecognised magic bytes");
};

// src/header.ts
var MAGIC = "BLENDER";
var decodeAscii = (buf, offset, length) => {
  let s = "";
  for (let i = 0; i < length; i++) s += String.fromCharCode(buf[offset + i] ?? 0);
  return s;
};
var parseHeader = (buf) => {
  if (buf.length < 12) throw new Error("File too small to be a .blend");
  if (decodeAscii(buf, 0, 7) !== MAGIC) throw new Error("Not a .blend file: missing BLENDER magic");
  const c7 = String.fromCharCode(buf[7] ?? 0);
  const isLegacy = c7 === "_" || c7 === "-";
  if (isLegacy) {
    const pointerSize2 = c7 === "-" ? 8 : 4;
    const endianness2 = String.fromCharCode(buf[8] ?? 0) === "v" ? "little" : "big";
    const versionString2 = decodeAscii(buf, 9, 3);
    const version2 = Number(versionString2[0]) + Number(versionString2.slice(1)) / 100;
    return { versionString: versionString2, version: version2, pointerSize: pointerSize2, endianness: endianness2, largeFormat: false, size: 12 };
  }
  if (buf.length < 17) throw new Error("File too small for modern .blend header");
  const pointerSize = String.fromCharCode(buf[9] ?? 0) === "-" ? 8 : 4;
  const endianness = String.fromCharCode(buf[12] ?? 0) === "v" ? "little" : "big";
  const versionString = decodeAscii(buf, 13, 4);
  const version = Number(versionString.slice(0, 1)) + Number(versionString.slice(1)) / 100;
  return { versionString, version, pointerSize, endianness, largeFormat: true, size: 17 };
};

// src/reader.ts
var StructReader = class {
  buf;
  view;
  header;
  sdna;
  little;
  textDecoder;
  /** First (or only) block for a given oldPtr. */
  blockByPtr;
  /** Extra blocks when an oldPtr is reused across multiple writes (Blender 5+
   *  reuses temporary writer buffers, producing duplicates that share an oldPtr).
   *  Sorted by dataOffset. */
  duplicatesByPtr;
  constructor(buf, header, sdna, blocks) {
    this.buf = buf;
    this.view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    this.header = header;
    this.sdna = sdna;
    this.little = header.endianness === "little";
    this.textDecoder = new TextDecoder("utf-8", { fatal: false });
    this.blockByPtr = /* @__PURE__ */ new Map();
    this.duplicatesByPtr = /* @__PURE__ */ new Map();
    const groups = /* @__PURE__ */ new Map();
    for (const b of blocks) {
      if (b.oldPtr === 0n) continue;
      const existing = groups.get(b.oldPtr);
      if (existing) existing.push(b);
      else groups.set(b.oldPtr, [b]);
    }
    for (const [ptr, list] of groups) {
      list.sort((a, b) => a.dataOffset - b.dataOffset);
      this.blockByPtr.set(ptr, list[0]);
      if (list.length > 1) this.duplicatesByPtr.set(ptr, list);
    }
  }
  layoutOf(typeName) {
    const idx = this.sdna.structIndexByType.get(typeName);
    if (idx === void 0) throw new Error(`SDNA has no struct named "${typeName}"`);
    return this.sdna.layouts[idx];
  }
  fieldOf(layout, name) {
    const f = layout.fieldByName.get(name);
    if (!f) throw new Error(`Struct ${layout.typeName} has no field "${name}"`);
    return f;
  }
  readPointer(offset) {
    return this.header.pointerSize === 8 ? this.view.getBigUint64(offset, this.little) : BigInt(this.view.getUint32(offset, this.little));
  }
  /**
   * Resolves a pointer to a block. When several blocks were written with the
   * same `oldPtr` (Blender's writer reuses temporary buffer addresses across
   * ID datablocks), pass `anchor` — the dataOffset of the block doing the
   * dereference — and the resolver returns the matching block whose payload
   * is nearest to (and at or after) the anchor in file order.
   */
  blockAt(ptr, anchor) {
    if (ptr === 0n) return void 0;
    const dup = this.duplicatesByPtr.get(ptr);
    if (!dup) return this.blockByPtr.get(ptr);
    if (anchor === void 0) return dup[0];
    let lo = 0;
    let hi = dup.length;
    while (lo < hi) {
      const mid = lo + hi >> 1;
      if (dup[mid].dataOffset < anchor) lo = mid + 1;
      else hi = mid;
    }
    return dup[lo] ?? dup[dup.length - 1];
  }
  readInt8(offset) {
    return this.view.getInt8(offset);
  }
  readUint8(offset) {
    return this.view.getUint8(offset);
  }
  readInt16(offset) {
    return this.view.getInt16(offset, this.little);
  }
  readUint16(offset) {
    return this.view.getUint16(offset, this.little);
  }
  readInt32(offset) {
    return this.view.getInt32(offset, this.little);
  }
  readUint32(offset) {
    return this.view.getUint32(offset, this.little);
  }
  readFloat32(offset) {
    return this.view.getFloat32(offset, this.little);
  }
  readFloat64(offset) {
    return this.view.getFloat64(offset, this.little);
  }
  readInt64(offset) {
    return this.view.getBigInt64(offset, this.little);
  }
  readUint64(offset) {
    return this.view.getBigUint64(offset, this.little);
  }
  /** Reads a null-terminated ASCII string out of a fixed-size char array. */
  readCString(offset, maxLen) {
    let end = offset;
    const stop = offset + maxLen;
    while (end < stop && this.buf[end] !== 0) end++;
    return this.textDecoder.decode(this.buf.subarray(offset, end));
  }
  /** Reads an arbitrary scalar primitive by its SDNA type name. Returns 0 for unknown types. */
  readPrimitive(typeName, offset) {
    switch (typeName) {
      case "char":
      case "int8_t":
        return this.readInt8(offset);
      case "uchar":
      case "uint8_t":
        return this.readUint8(offset);
      case "short":
        return this.readInt16(offset);
      case "ushort":
      case "uint16_t":
        return this.readUint16(offset);
      case "int":
      case "int32_t":
        return this.readInt32(offset);
      case "uint":
      case "uint32_t":
      case "long":
      case "ulong":
        return this.readUint32(offset);
      case "float":
        return this.readFloat32(offset);
      case "double":
        return this.readFloat64(offset);
      case "int64_t":
        return this.readInt64(offset);
      case "uint64_t":
        return this.readUint64(offset);
      default:
        return 0;
    }
  }
  /**
   * Reads a field that holds a pointer, returning the destination block (if any).
   * The `anchor` is used as a tie-breaker when several blocks share an oldPtr.
   */
  followPointer(offset, anchor) {
    return this.blockAt(this.readPointer(offset), anchor);
  }
  /**
   * Reads an N-element float array starting at `offset` into a fresh Float32Array.
   */
  readFloatArray(offset, count) {
    const out = new Float32Array(count);
    for (let i = 0; i < count; i++) out[i] = this.readFloat32(offset + i * 4);
    return out;
  }
  /**
   * Reads an N-element int32 array starting at `offset` into a fresh Int32Array.
   */
  readInt32Array(offset, count) {
    const out = new Int32Array(count);
    for (let i = 0; i < count; i++) out[i] = this.readInt32(offset + i * 4);
    return out;
  }
};

// src/field.ts
var parseFieldName = (raw) => {
  let cursor = 0;
  let pointerDepth = 0;
  while (raw[cursor] === "*") {
    pointerDepth++;
    cursor++;
  }
  let isFunctionPointer = false;
  if (raw[cursor] === "(") {
    isFunctionPointer = true;
    cursor++;
    while (raw[cursor] === "*") {
      pointerDepth++;
      cursor++;
    }
  }
  let nameStart = cursor;
  let nameEnd = cursor;
  while (nameEnd < raw.length) {
    const ch = raw[nameEnd];
    if (ch === "[" || ch === ")" || ch === "(") break;
    nameEnd++;
  }
  const baseName = raw.slice(nameStart, nameEnd);
  const arrayDims = [];
  let i = nameEnd;
  while (i < raw.length) {
    if (raw[i] === "[") {
      const close = raw.indexOf("]", i);
      if (close < 0) break;
      arrayDims.push(Number(raw.slice(i + 1, close)));
      i = close + 1;
    } else {
      i++;
    }
  }
  return { baseName, rawName: raw, pointerDepth: isFunctionPointer ? 1 : pointerDepth, isFunctionPointer, arrayDims };
};
var fieldSize = (parsed, typeSize, pointerSize) => {
  const elementSize = parsed.pointerDepth > 0 ? pointerSize : typeSize;
  let total = elementSize;
  for (const d of parsed.arrayDims) total *= d;
  return total;
};

// src/sdna.ts
var align4 = (n) => n + 3 & ~3;
var decodeNullTerminatedList = (buf, start, count) => {
  const items = [];
  let pos = start;
  const decoder = new TextDecoder();
  for (let i = 0; i < count; i++) {
    let end = pos;
    while (end < buf.length && buf[end] !== 0) end++;
    items.push(decoder.decode(buf.subarray(pos, end)));
    pos = end + 1;
  }
  return { items, end: pos };
};
var buildLayout = (index, struct, types, typeSizes, parsedNames, pointerSize) => {
  const fields = [];
  const fieldByName = /* @__PURE__ */ new Map();
  let offset = 0;
  for (const f of struct.fields) {
    const name = parsedNames[f.nameIndex];
    if (!name) throw new Error(`SDNA struct ${types[struct.typeIndex]} references unknown name #${f.nameIndex}`);
    const typeName = types[f.typeIndex] ?? "<unknown>";
    const typeSize = typeSizes[f.typeIndex] ?? 0;
    const size = fieldSize(name, typeSize, pointerSize);
    const layout = { field: f, name, typeName, size, offset };
    fields.push(layout);
    fieldByName.set(name.baseName, layout);
    offset += size;
  }
  return { index, typeName: types[struct.typeIndex] ?? "<unknown>", size: offset, fields, fieldByName };
};
var parseSDNA = (buf, dna1, header) => {
  const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
  const little = header.endianness === "little";
  const base = dna1.dataOffset;
  const readMagic = (offset, expected) => {
    const got = String.fromCharCode(buf[offset] ?? 0, buf[offset + 1] ?? 0, buf[offset + 2] ?? 0, buf[offset + 3] ?? 0);
    if (got !== expected) throw new Error(`SDNA: expected ${expected} at +${offset - base}, got ${got}`);
  };
  readMagic(base, "SDNA");
  readMagic(base + 4, "NAME");
  const nameCount = view.getUint32(base + 8, little); if(nameCount>100000)throw new Error("Too many DNA names");
  const names = decodeNullTerminatedList(buf, base + 12, nameCount);
  let pos = align4(names.end - base) + base;
  readMagic(pos, "TYPE");
  const typeCount = view.getUint32(pos + 4, little); if(typeCount>100000)throw new Error("Too many DNA types");
  const typesList = decodeNullTerminatedList(buf, pos + 8, typeCount);
  pos = align4(typesList.end - base) + base;
  readMagic(pos, "TLEN");
  pos += 4;
  const typeSizes = Array.from({ length: typeCount });
  for (let i = 0; i < typeCount; i++) {
    typeSizes[i] = view.getUint16(pos, little);
    pos += 2;
  }
  pos = align4(pos - base) + base;
  readMagic(pos, "STRC");
  const structCount = view.getUint32(pos + 4, little); if(structCount>100000)throw new Error("Too many DNA structures");
  pos += 8;
  const structs = Array.from({ length: structCount });
  for (let i = 0; i < structCount; i++) {
    const typeIndex = view.getUint16(pos, little);
    const fieldCount = view.getUint16(pos + 2, little);
    pos += 4;
    const fields = Array.from({ length: fieldCount });
    for (let f = 0; f < fieldCount; f++) {
      const ti = view.getUint16(pos, little);
      const ni = view.getUint16(pos + 2, little);
      pos += 4;
      fields[f] = { typeIndex: ti, nameIndex: ni };
    }
    structs[i] = { typeIndex, fields };
  }
  const parsedNames = names.items.map(parseFieldName);
  const layouts = structs.map((s, i) => buildLayout(i, s, typesList.items, typeSizes, parsedNames, header.pointerSize));
  const structIndexByType = /* @__PURE__ */ new Map();
  for (const layout of layouts) structIndexByType.set(layout.typeName, layout.index);
  return {
    names: names.items,
    parsedNames,
    types: typesList.items,
    typeSizes,
    structs,
    layouts,
    structIndexByType
  };
};

// src/parser.ts
var parseBlend = (raw) => {
  const u8 = raw instanceof Uint8Array ? raw : new Uint8Array(raw);
  const buf = decompressBlend(u8);
  const header = parseHeader(buf);
  const blocks = readBlocks(buf, header);
  const dna1 = blocks.find((b) => b.code === "DNA1");
  if (!dna1) throw new Error("No DNA1 block found in .blend file");
  const sdna = parseSDNA(buf, dna1, header);
  const reader = new StructReader(buf, header, sdna, blocks);
  return { header, sdna, blocks, reader };
};

// src/attributes.ts
var ATTR_TYPE = {
  BOOL: 0,
  INT8: 1,
  INT16: 2,
  INT32: 3,
  INT32_2D: 4,
  FLOAT: 5,
  FLOAT2: 6,
  FLOAT3: 7,
  BYTE_COLOR: 8,
  // uchar4
  COLOR: 9,
  // float4
  QUATERNION: 10,
  // float4
  FLOAT4X4: 11,
  STRING: 12
};
var ATTR_DOMAIN = {
  POINT: 0,
  EDGE: 1,
  FACE: 2,
  CORNER: 3,
  CURVE: 4,
  INSTANCE: 5,
  LAYER: 6
};
var ELEMENT_SIZES = {
  [ATTR_TYPE.BOOL]: 1,
  [ATTR_TYPE.INT8]: 1,
  [ATTR_TYPE.INT16]: 2,
  [ATTR_TYPE.INT32]: 4,
  [ATTR_TYPE.INT32_2D]: 8,
  [ATTR_TYPE.FLOAT]: 4,
  [ATTR_TYPE.FLOAT2]: 8,
  [ATTR_TYPE.FLOAT3]: 12,
  [ATTR_TYPE.BYTE_COLOR]: 4,
  [ATTR_TYPE.COLOR]: 16,
  [ATTR_TYPE.QUATERNION]: 16,
  [ATTR_TYPE.FLOAT4X4]: 64
};
var attributeElementSize = (dataType) => ELEMENT_SIZES[dataType] ?? 0;
var readAttribute = (reader, attributeLayout, arrayLayout, singleLayout, attributeOffset, anchor) => {
  const fName = reader.fieldOf(attributeLayout, "name");
  const fDataType = reader.fieldOf(attributeLayout, "data_type");
  const fDomain = reader.fieldOf(attributeLayout, "domain");
  const fStorage = reader.fieldOf(attributeLayout, "storage_type");
  const fData = reader.fieldOf(attributeLayout, "data");
  const namePtr = reader.readPointer(attributeOffset + fName.offset);
  const nameBlock = reader.blockAt(namePtr, anchor);
  const name = nameBlock ? reader.readCString(nameBlock.dataOffset, nameBlock.size) : "";
  const dataType = reader.readInt16(attributeOffset + fDataType.offset);
  const domain = reader.readInt8(attributeOffset + fDomain.offset);
  const storageType = reader.readInt8(attributeOffset + fStorage.offset);
  const dataPtr = reader.readPointer(attributeOffset + fData.offset);
  const dataBlock = reader.blockAt(dataPtr, anchor);
  if (!dataBlock) return void 0;
  const elementSize = attributeElementSize(dataType);
  if (storageType === 0) {
    const fAData = reader.fieldOf(arrayLayout, "data");
    const fASize = reader.fieldOf(arrayLayout, "size");
    const innerPtr2 = reader.readPointer(dataBlock.dataOffset + fAData.offset);
    const innerBlock2 = reader.blockAt(innerPtr2, dataBlock.dataOffset);
    if (!innerBlock2) return void 0;
    const length = Number(reader.readInt64(dataBlock.dataOffset + fASize.offset));
    return { name, dataType, domain, storageType, length, elementSize, dataOffset: innerBlock2.dataOffset };
  }
  const fSData = reader.fieldOf(singleLayout, "data");
  const innerPtr = reader.readPointer(dataBlock.dataOffset + fSData.offset);
  const innerBlock = reader.blockAt(innerPtr, dataBlock.dataOffset);
  if (!innerBlock) return void 0;
  return { name, dataType, domain, storageType, length: 1, elementSize, dataOffset: innerBlock.dataOffset };
};
var readAttributeStorage = (reader, parentOffset, storageField) => {
  const storageLayout = reader.layoutOf("AttributeStorage");
  const attributeLayout = reader.layoutOf("Attribute");
  const arrayLayout = reader.layoutOf("AttributeArray");
  const singleLayout = reader.layoutOf("AttributeSingle");
  const fDnaAttrs = reader.fieldOf(storageLayout, "dna_attributes");
  const fDnaAttrsNum = reader.fieldOf(storageLayout, "dna_attributes_num");
  const storageOffset = parentOffset + storageField.offset;
  const ptr = reader.readPointer(storageOffset + fDnaAttrs.offset);
  const num = reader.readInt32(storageOffset + fDnaAttrsNum.offset);
  if (num <= 0) return [];
  const block = reader.blockAt(ptr, parentOffset);
  if (!block) return [];
  const stride = attributeLayout.size;
  const out = [];
  for (let i = 0; i < num; i++) {
    const offset = block.dataOffset + i * stride;
    const attr = readAttribute(reader, attributeLayout, arrayLayout, singleLayout, offset, block.dataOffset);
    if (attr) out.push(attr);
  }
  return out;
};
var readAttributeAsFloats = (reader, attr) => {
  if (attr.length === 0) return new Float32Array(0);
  if (attr.dataType === ATTR_TYPE.FLOAT) return reader.readFloatArray(attr.dataOffset, attr.length);
  if (attr.dataType === ATTR_TYPE.FLOAT2) return reader.readFloatArray(attr.dataOffset, attr.length * 2);
  if (attr.dataType === ATTR_TYPE.FLOAT3) return reader.readFloatArray(attr.dataOffset, attr.length * 3);
  if (attr.dataType === ATTR_TYPE.COLOR || attr.dataType === ATTR_TYPE.QUATERNION)
    return reader.readFloatArray(attr.dataOffset, attr.length * 4);
  if (attr.dataType === ATTR_TYPE.FLOAT4X4) return reader.readFloatArray(attr.dataOffset, attr.length * 16);
  return void 0;
};
var readAttributeAsInt32 = (reader, attr) => {
  if (attr.dataType === ATTR_TYPE.INT32) return reader.readInt32Array(attr.dataOffset, attr.length);
  if (attr.dataType === ATTR_TYPE.INT32_2D) return reader.readInt32Array(attr.dataOffset, attr.length * 2);
  return void 0;
};
var readAttributeAsUint8 = (reader, attr) => {
  if (attr.dataType === ATTR_TYPE.BYTE_COLOR) {
    return new Uint8Array(reader.buf.buffer, reader.buf.byteOffset + attr.dataOffset, attr.length * 4).slice();
  }
  if (attr.dataType === ATTR_TYPE.BOOL || attr.dataType === ATTR_TYPE.INT8) {
    return new Uint8Array(reader.buf.buffer, reader.buf.byteOffset + attr.dataOffset, attr.length).slice();
  }
  return void 0;
};

// src/idproperty.ts
var IDP_TYPE = {
  STRING: 0,
  INT: 1,
  FLOAT: 2,
  ARRAY: 5,
  GROUP: 6,
  ID: 7,
  DOUBLE: 8,
  IDPARRAY: 9,
  BOOLEAN: 10
};
var TYPE_NAME_BY_VALUE = (() => {
  const out = {};
  for (const [name, value] of Object.entries(IDP_TYPE)) out[value] = name;
  return out;
})();
var decodeArray = (reader, propOffset, anchor) => {
  const layout = reader.layoutOf("IDProperty");
  const fSubtype = reader.fieldOf(layout, "subtype");
  const fLen = reader.fieldOf(layout, "len");
  const fData = reader.fieldOf(layout, "data");
  const dataLayout = reader.layoutOf("IDPropertyData");
  const fPointer = reader.fieldOf(dataLayout, "pointer");
  const subtype = reader.readUint8(propOffset + fSubtype.offset);
  const len = reader.readInt32(propOffset + fLen.offset);
  const dataPtr = reader.readPointer(propOffset + fData.offset + fPointer.offset);
  const block = reader.blockAt(dataPtr, anchor);
  if (!block || len <= 0) return [];
  switch (subtype) {
    case IDP_TYPE.INT: {
      const arr = [];
      for (let i = 0; i < len; i++) arr.push(reader.readInt32(block.dataOffset + i * 4));
      return arr;
    }
    case IDP_TYPE.FLOAT: {
      const arr = [];
      for (let i = 0; i < len; i++) arr.push(reader.readFloat32(block.dataOffset + i * 4));
      return arr;
    }
    case IDP_TYPE.DOUBLE: {
      const arr = [];
      for (let i = 0; i < len; i++) arr.push(reader.readFloat64(block.dataOffset + i * 8));
      return arr;
    }
    case IDP_TYPE.BOOLEAN: {
      const arr = [];
      for (let i = 0; i < len; i++) arr.push(reader.readUint8(block.dataOffset + i) !== 0);
      return arr;
    }
    default:
      return [];
  }
};
var walkGroupChildren = (reader, propOffset, anchor, visit) => {
  const layout = reader.layoutOf("IDProperty");
  const fData = reader.fieldOf(layout, "data");
  const fName = reader.fieldOf(layout, "name");
  const fNext = reader.fieldOf(layout, "next");
  const dataLayout = reader.layoutOf("IDPropertyData");
  const fGroup = reader.fieldOf(dataLayout, "group");
  let cursor = reader.readPointer(propOffset + fData.offset + fGroup.offset);
  let currentAnchor = anchor;
  let safety = 0;
  while (cursor !== 0n) {
    if (++safety > 1e4) throw new Error("Runaway IDProperty group walk");
    const block = reader.blockAt(cursor, currentAnchor);
    if (!block) break;
    const childOffset = Number(cursor - block.oldPtr) + block.dataOffset;
    const name = reader.readCString(childOffset + fName.offset, 64);
    visit(name, childOffset, block.dataOffset);
    cursor = reader.readPointer(childOffset + fNext.offset);
    currentAnchor = block.dataOffset;
  }
};
var decodeGroup = (reader, propOffset, anchor) => {
  const out = {};
  walkGroupChildren(reader, propOffset, anchor, (name, childOffset, childAnchor) => {
    out[name] = decodeIDProperty(reader, childOffset, childAnchor);
  });
  return out;
};
var decodeIDProperty = (reader, propOffset, anchor) => {
  const layout = reader.layoutOf("IDProperty");
  const fType = reader.fieldOf(layout, "type");
  const fData = reader.fieldOf(layout, "data");
  const fLen = reader.fieldOf(layout, "len");
  const dataLayout = reader.layoutOf("IDPropertyData");
  const fVal = reader.fieldOf(dataLayout, "val");
  const fVal2 = reader.fieldOf(dataLayout, "val2");
  const fPointer = reader.fieldOf(dataLayout, "pointer");
  const type = reader.readUint8(propOffset + fType.offset);
  const dataBase = propOffset + fData.offset;
  const valOff = dataBase + fVal.offset;
  switch (type) {
    case IDP_TYPE.INT:
      return reader.readInt32(valOff);
    case IDP_TYPE.FLOAT:
      return reader.readFloat32(valOff);
    case IDP_TYPE.BOOLEAN:
      return reader.readInt32(valOff) !== 0;
    case IDP_TYPE.DOUBLE: {
      const buf = new ArrayBuffer(8);
      const view = new DataView(buf);
      view.setUint32(0, reader.readUint32(valOff), reader.little);
      view.setUint32(4, reader.readUint32(dataBase + fVal2.offset), reader.little);
      return view.getFloat64(0, reader.little);
    }
    case IDP_TYPE.STRING: {
      const ptr = reader.readPointer(dataBase + fPointer.offset);
      const len = reader.readInt32(propOffset + fLen.offset);
      const block = reader.blockAt(ptr, anchor);
      if (!block || len <= 0) return "";
      return reader.readCString(block.dataOffset, len);
    }
    case IDP_TYPE.ARRAY:
      return decodeArray(reader, propOffset, anchor);
    case IDP_TYPE.GROUP:
      return decodeGroup(reader, propOffset, anchor);
    case IDP_TYPE.ID: {
      const ptr = reader.readPointer(dataBase + fPointer.offset);
      const block = reader.blockAt(ptr, anchor);
      if (!block) return { __idRef: null };
      const idName = reader.readCString(block.dataOffset + reader.fieldOf(reader.layoutOf("ID"), "name").offset, 64);
      return { __idRef: idName };
    }
    case IDP_TYPE.IDPARRAY: {
      const ptr = reader.readPointer(dataBase + fPointer.offset);
      const len = reader.readInt32(propOffset + fLen.offset);
      const block = reader.blockAt(ptr, anchor);
      if (!block || len <= 0) return [];
      const stride = layout.size;
      const out = [];
      for (let i = 0; i < len; i++) out.push(decodeIDProperty(reader, block.dataOffset + i * stride, block.dataOffset));
      return out;
    }
    default:
      return { __unknownType: type };
  }
};
var decodeGroupTypes = (reader, propOffset, anchor) => {
  const fType = reader.fieldOf(reader.layoutOf("IDProperty"), "type");
  const out = {};
  walkGroupChildren(reader, propOffset, anchor, (name, childOffset) => {
    const typeName = TYPE_NAME_BY_VALUE[reader.readUint8(childOffset + fType.offset)];
    if (typeName !== void 0) out[name] = typeName;
  });
  return out;
};
var readCustomProperties = (reader, idOffset) => {
  const idLayout = reader.layoutOf("ID");
  const fProps = reader.fieldOf(idLayout, "properties");
  const ptr = reader.readPointer(idOffset + fProps.offset);
  if (ptr === 0n) return {};
  const block = reader.blockAt(ptr, idOffset);
  if (!block) return {};
  return decodeGroup(reader, block.dataOffset, block.dataOffset);
};
var readCustomPropertyTypes = (reader, idOffset) => {
  const idLayout = reader.layoutOf("ID");
  const fProps = reader.fieldOf(idLayout, "properties");
  const ptr = reader.readPointer(idOffset + fProps.offset);
  if (ptr === 0n) return {};
  const block = reader.blockAt(ptr, idOffset);
  if (!block) return {};
  return decodeGroupTypes(reader, block.dataOffset, block.dataOffset);
};
var decodeIDPropertyAt = (reader, offset, anchor) => decodeIDProperty(reader, offset, anchor);

// src/mesh.ts
var readListBaseStrings = (data, listHeadOffset, structType, nameMax, anchor) => {
  const { reader } = data;
  const layout = reader.layoutOf(structType);
  const fName = reader.fieldOf(layout, "name");
  const fNext = reader.fieldOf(layout, "next");
  const headPtr = reader.readPointer(listHeadOffset);
  const out = [];
  let block = reader.blockAt(headPtr, anchor);
  let cursorPtr = headPtr;
  while (block) {
    const offset = Number(cursorPtr - block.oldPtr) + block.dataOffset;
    out.push(reader.readCString(offset + fName.offset, nameMax));
    cursorPtr = reader.readPointer(offset + fNext.offset);
    if (cursorPtr === 0n) break;
    block = reader.blockAt(cursorPtr, block.dataOffset);
    if (out.length > 1e5) throw new Error("Runaway ListBase iteration");
  }
  return out;
};
var readDeformVerts = (data, dvertBlock, vertexCount) => {
  const { reader } = data;
  const layout = reader.layoutOf("MDeformVert");
  const weightLayout = reader.layoutOf("MDeformWeight");
  const fDw = reader.fieldOf(layout, "dw");
  const fTot = reader.fieldOf(layout, "totweight");
  const fDefNr = reader.fieldOf(weightLayout, "def_nr");
  const fWeight = reader.fieldOf(weightLayout, "weight");
  const out = Array.from({ length: vertexCount });
  for (let i = 0; i < vertexCount; i++) {
    const base = dvertBlock.dataOffset + i * layout.size;
    const dwPtr = reader.readPointer(base + fDw.offset);
    const totalWeight = reader.readInt32(base + fTot.offset);
    const weights = [];
    const dwBlock = reader.blockAt(dwPtr, dvertBlock.dataOffset);
    if (dwBlock && totalWeight > 0) {
      for (let w = 0; w < totalWeight; w++) {
        const off = dwBlock.dataOffset + w * weightLayout.size;
        weights.push({
          groupIndex: reader.readInt32(off + fDefNr.offset),
          weight: reader.readFloat32(off + fWeight.offset)
        });
      }
    }
    out[i] = { totalWeight, weights };
  }
  return out;
};
var triangulateFaces = (offsets, cornerVerts) => {
  const faceCount = offsets.length - 1;
  let triCount = 0;
  for (let i = 0; i < faceCount; i++) {
    const size = (offsets[i + 1] ?? 0) - (offsets[i] ?? 0);
    if (size >= 3) triCount += size - 2;
  }
  const tris = new Uint32Array(triCount * 3);
  let t = 0;
  for (let i = 0; i < faceCount; i++) {
    const start = offsets[i] ?? 0;
    const size = (offsets[i + 1] ?? 0) - start;
    if (size < 3) continue;
    const v0 = cornerVerts[start] ?? 0;
    for (let c = 1; c < size - 1; c++) {
      tris[t++] = v0;
      tris[t++] = cornerVerts[start + c] ?? 0;
      tris[t++] = cornerVerts[start + c + 1] ?? 0;
    }
  }
  return tris;
};
var computeNormals = (vertices, triangles, offsets, cornerVerts) => {
  const vertexCount = vertices.length / 3;
  const faceCount = offsets.length - 1;
  const faceNormals = new Float32Array(faceCount * 3);
  const vertexNormals = new Float32Array(vertexCount * 3);
  for (let f = 0; f < faceCount; f++) {
    const start = offsets[f] ?? 0;
    const size = (offsets[f + 1] ?? 0) - start;
    if (size < 3) continue;
    let nx = 0, ny = 0, nz = 0;
    for (let k = 0; k < size; k++) {
      const i = (cornerVerts[start + k] ?? 0) * 3;
      const j = (cornerVerts[start + (k + 1) % size] ?? 0) * 3;
      const ix = vertices[i] ?? 0, iy = vertices[i + 1] ?? 0, iz = vertices[i + 2] ?? 0;
      const jx = vertices[j] ?? 0, jy = vertices[j + 1] ?? 0, jz = vertices[j + 2] ?? 0;
      nx += (iy - jy) * (iz + jz);
      ny += (iz - jz) * (ix + jx);
      nz += (ix - jx) * (iy + jy);
    }
    const len = Math.hypot(nx, ny, nz) || 1;
    nx /= len;
    ny /= len;
    nz /= len;
    faceNormals[f * 3] = nx;
    faceNormals[f * 3 + 1] = ny;
    faceNormals[f * 3 + 2] = nz;
    for (let i = 0; i < size; i++) {
      const v = (cornerVerts[start + i] ?? 0) * 3;
      vertexNormals[v] = (vertexNormals[v] ?? 0) + nx;
      vertexNormals[v + 1] = (vertexNormals[v + 1] ?? 0) + ny;
      vertexNormals[v + 2] = (vertexNormals[v + 2] ?? 0) + nz;
    }
  }
  for (let v = 0; v < vertexCount; v++) {
    const nx = vertexNormals[v * 3] ?? 0;
    const ny = vertexNormals[v * 3 + 1] ?? 0;
    const nz = vertexNormals[v * 3 + 2] ?? 0;
    const len = Math.hypot(nx, ny, nz);
    if (len > 0) {
      vertexNormals[v * 3] = nx / len;
      vertexNormals[v * 3 + 1] = ny / len;
      vertexNormals[v * 3 + 2] = nz / len;
    }
  }
  return { faceNormals, vertexNormals };
};
var extractMaterialSlotNames = (data, meshBlock, totcol) => {
  const { reader } = data;
  const layout = reader.layoutOf("Mesh");
  const fMat = reader.fieldOf(layout, "mat");
  const matsPtr = reader.readPointer(meshBlock.dataOffset + fMat.offset);
  const matsBlock = reader.blockAt(matsPtr, meshBlock.dataOffset);
  if (!matsBlock || totcol <= 0) return [];
  const idLayout = reader.layoutOf("ID");
  const fIdName = reader.fieldOf(idLayout, "name");
  const names = [];
  for (let i = 0; i < totcol; i++) {
    const ptr = reader.readPointer(matsBlock.dataOffset + i * reader.header.pointerSize);
    const block = reader.blockAt(ptr);
    if (!block) {
      names.push("");
      continue;
    }
    const raw = reader.readCString(block.dataOffset + fIdName.offset, 64);
    names.push(raw.startsWith("MA") ? raw.slice(2) : raw);
  }
  return names;
};
var extractMeshes = (data) => {
  const { reader, blocks } = data;
  const meshLayout = reader.layoutOf("Mesh");
  const idLayout = reader.layoutOf("ID");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fId = reader.fieldOf(meshLayout, "id");
  const fStorage = reader.fieldOf(meshLayout, "attribute_storage");
  const fTotVert = reader.fieldOf(meshLayout, "totvert");
  const fTotEdge = reader.fieldOf(meshLayout, "totedge");
  const fTotPoly = reader.fieldOf(meshLayout, "totpoly");
  const fTotLoop = reader.fieldOf(meshLayout, "totloop");
  const fTotCol = reader.fieldOf(meshLayout, "totcol");
  const fOffsets = reader.fieldOf(meshLayout, "poly_offset_indices");
  const fDvert = reader.fieldOf(meshLayout, "dvert");
  const fVertexGroupNames = reader.fieldOf(meshLayout, "vertex_group_names");
  const meshes = [];
  for (const block of blocks) {
    if (block.code !== "ME") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("ME") ? rawName.slice(2) : rawName;
    const vertexCount = reader.readInt32(base + fTotVert.offset);
    const edgeCount = reader.readInt32(base + fTotEdge.offset);
    const faceCount = reader.readInt32(base + fTotPoly.offset);
    const cornerCount = reader.readInt32(base + fTotLoop.offset);
    const totcol = reader.readInt16(base + fTotCol.offset);
    const attrsRaw = readAttributeStorage(reader, base, fStorage);
    const attributes = {};
    for (const a of attrsRaw) attributes[a.name] = a;
    const positionAttr = attrsRaw.find((a) => a.name === "position" && a.dataType === ATTR_TYPE.FLOAT3);
    const vertices = positionAttr ? readAttributeAsFloats(reader, positionAttr) ?? new Float32Array(vertexCount * 3) : new Float32Array(vertexCount * 3);
    const cornerVertAttr = attrsRaw.find((a) => a.name === ".corner_vert" && a.dataType === ATTR_TYPE.INT32);
    const cornerVertices = cornerVertAttr ? new Uint32Array((readAttributeAsInt32(reader, cornerVertAttr) ?? new Int32Array(cornerCount)).buffer.slice(0)) : new Uint32Array(cornerCount);
    const cornerEdgeAttr = attrsRaw.find((a) => a.name === ".corner_edge" && a.dataType === ATTR_TYPE.INT32);
    const cornerEdges = cornerEdgeAttr ? new Uint32Array((readAttributeAsInt32(reader, cornerEdgeAttr) ?? new Int32Array(cornerCount)).buffer.slice(0)) : void 0;
    const offsetsPtr = reader.readPointer(base + fOffsets.offset);
    const offsetsBlock = reader.blockAt(offsetsPtr, base);
    const faceOffsets = offsetsBlock ? new Uint32Array(reader.readInt32Array(offsetsBlock.dataOffset, faceCount + 1).buffer.slice(0)) : new Uint32Array(faceCount + 1);
    const matIdxAttr = attrsRaw.find((a) => a.name === "material_index" && a.dataType === ATTR_TYPE.INT32);
    const materialIndices = matIdxAttr ? new Uint32Array((readAttributeAsInt32(reader, matIdxAttr) ?? new Int32Array(faceCount)).buffer.slice(0)) : new Uint32Array(faceCount);
    const uvMaps = {};
    const vertexColors = {};
    const vertexByteColors = {};
    for (const a of attrsRaw) {
      if (a.dataType === ATTR_TYPE.FLOAT2 && a.domain === ATTR_DOMAIN.CORNER) {
        const v = readAttributeAsFloats(reader, a);
        if (v) uvMaps[a.name] = v;
      } else if (a.dataType === ATTR_TYPE.COLOR) {
        const v = readAttributeAsFloats(reader, a);
        if (v) vertexColors[a.name] = v;
      } else if (a.dataType === ATTR_TYPE.BYTE_COLOR) {
        const v = readAttributeAsUint8(reader, a);
        if (v) vertexByteColors[a.name] = v;
      }
    }
    const triangles = triangulateFaces(faceOffsets, cornerVertices);
    const { faceNormals, vertexNormals } = computeNormals(vertices, triangles, faceOffsets, cornerVertices);
    const materialSlotNames = extractMaterialSlotNames(data, block, totcol);
    const dvertPtr = reader.readPointer(base + fDvert.offset);
    const dvertBlock = reader.blockAt(dvertPtr, base);
    const dvert = dvertBlock && vertexCount > 0 ? readDeformVerts(data, dvertBlock, vertexCount) : void 0;
    const vertexGroupNames = readListBaseStrings(data, base + fVertexGroupNames.offset, "bDeformGroup", 64, base);
    meshes.push({
      name,
      vertexCount,
      edgeCount,
      faceCount,
      cornerCount,
      vertices,
      vertexNormals,
      faceNormals,
      faceOffsets,
      cornerVertices,
      cornerEdges,
      materialIndices,
      materialSlotNames,
      uvMaps,
      vertexColors,
      vertexByteColors,
      triangles,
      attributes,
      vertexGroupNames,
      dvert,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return meshes;
};

// src/shader.ts
var SOCK_FLOAT = 0;
var SOCK_VECTOR = 1;
var SOCK_RGBA = 2;
var SOCK_BOOLEAN = 4;
var SOCK_INT = 6;
var SOCK_STRING = 7;
var decodeSocketDefault = (data, socketType, defaultValuePtr, anchor) => {
  if (defaultValuePtr === 0n) return void 0;
  const { reader } = data;
  const block = reader.blockAt(defaultValuePtr, anchor);
  if (!block) return void 0;
  const off = block.dataOffset;
  switch (socketType) {
    case SOCK_FLOAT: {
      const layout = reader.layoutOf("bNodeSocketValueFloat");
      return reader.readFloat32(off + reader.fieldOf(layout, "value").offset);
    }
    case SOCK_INT: {
      const layout = reader.layoutOf("bNodeSocketValueInt");
      return reader.readInt32(off + reader.fieldOf(layout, "value").offset);
    }
    case SOCK_BOOLEAN: {
      const layout = reader.layoutOf("bNodeSocketValueBoolean");
      return reader.readUint8(off + reader.fieldOf(layout, "value").offset) !== 0;
    }
    case SOCK_VECTOR: {
      const layout = reader.layoutOf("bNodeSocketValueVector");
      const f = reader.fieldOf(layout, "value");
      const count = f.size / 4;
      return reader.readFloatArray(off + f.offset, Math.min(count, 4));
    }
    case SOCK_RGBA: {
      const layout = reader.layoutOf("bNodeSocketValueRGBA");
      return Array.from(reader.readFloatArray(off + reader.fieldOf(layout, "value").offset, 4));
    }
    case SOCK_STRING: {
      const layout = reader.layoutOf("bNodeSocketValueString");
      return reader.readCString(off + reader.fieldOf(layout, "value").offset, 1024);
    }
    default:
      return void 0;
  }
};
var readSocketList = (data, listHeadOffset, anchor) => {
  const { reader } = data;
  const layout = reader.layoutOf("bNodeSocket");
  const fNext = reader.fieldOf(layout, "next");
  const fName = reader.fieldOf(layout, "name");
  const fIdent = reader.fieldOf(layout, "identifier");
  const fType = reader.fieldOf(layout, "type");
  const fDefault = reader.fieldOf(layout, "default_value");
  const fLink = reader.fieldOf(layout, "link");
  const out = [];
  let cursor = reader.readPointer(listHeadOffset);
  let walkAnchor = anchor;
  let safety = 0;
  while (cursor !== 0n) {
    if (++safety > 1e4) break;
    const block = reader.blockAt(cursor, walkAnchor);
    if (!block) break;
    const offset = Number(cursor - block.oldPtr) + block.dataOffset;
    const name = reader.readCString(offset + fName.offset, 64);
    const identifier = reader.readCString(offset + fIdent.offset, 64);
    const type = reader.readInt16(offset + fType.offset);
    const defaultValuePtr = reader.readPointer(offset + fDefault.offset);
    const linkPtr = reader.readPointer(offset + fLink.offset);
    const socket = {
      name,
      identifier,
      defaultValue: decodeSocketDefault(data, type, defaultValuePtr, block.dataOffset)
    };
    if (linkPtr !== 0n) {
      const linkBlock = reader.blockAt(linkPtr, block.dataOffset);
      if (linkBlock) {
        const linkLayout = reader.layoutOf("bNodeLink");
        const fFromNode = reader.fieldOf(linkLayout, "fromnode");
        const fFromSock = reader.fieldOf(linkLayout, "fromsock");
        const fromNodePtr = reader.readPointer(linkBlock.dataOffset + fFromNode.offset);
        const fromSockPtr = reader.readPointer(linkBlock.dataOffset + fFromSock.offset);
        const fromNodeBlock = reader.blockAt(fromNodePtr, linkBlock.dataOffset);
        const fromSockBlock = reader.blockAt(fromSockPtr, linkBlock.dataOffset);
        if (fromNodeBlock || fromSockBlock) {
          const nodeName = fromNodeBlock ? reader.readCString(fromNodeBlock.dataOffset + reader.fieldOf(reader.layoutOf("bNode"), "name").offset, 64) : "";
          const sockName = fromSockBlock ? reader.readCString(fromSockBlock.dataOffset + reader.fieldOf(layout, "name").offset, 64) : "";
          socket.linkedFrom = { nodeName, socketName: sockName };
        }
      }
    }
    out.push(socket);
    cursor = reader.readPointer(offset + fNext.offset);
    walkAnchor = block.dataOffset;
  }
  return out;
};
var readNodeTree = (data, nodeTreeBlockPtr, anchor) => {
  const { reader } = data;
  const treeBlock = reader.blockAt(nodeTreeBlockPtr, anchor);
  if (!treeBlock) return [];
  const treeLayout = reader.layoutOf("bNodeTree");
  const fNodes = reader.fieldOf(treeLayout, "nodes");
  const nodeLayout = reader.layoutOf("bNode");
  const fNext = reader.fieldOf(nodeLayout, "next");
  const fName = reader.fieldOf(nodeLayout, "name");
  const fIdname = reader.fieldOf(nodeLayout, "idname");
  const fType = reader.fieldOf(nodeLayout, "type");
  const fInputs = reader.fieldOf(nodeLayout, "inputs");
  const fOutputs = reader.fieldOf(nodeLayout, "outputs");
  const fId = reader.fieldOf(nodeLayout, "id");
  const idLayout = reader.layoutOf("ID");
  const fIdName = reader.fieldOf(idLayout, "name");
  const out = [];
  let cursor = reader.readPointer(treeBlock.dataOffset + fNodes.offset);
  let walkAnchor = treeBlock.dataOffset;
  let safety = 0;
  while (cursor !== 0n) {
    if (++safety > 1e5) break;
    const block = reader.blockAt(cursor, walkAnchor);
    if (!block) break;
    const offset = Number(cursor - block.oldPtr) + block.dataOffset;
    const inputs = readSocketList(data, offset + fInputs.offset, block.dataOffset);
    const outputs = readSocketList(data, offset + fOutputs.offset, block.dataOffset);
    const linkedIdPtr = reader.readPointer(offset + fId.offset);
    const linkedIdBlock = reader.blockAt(linkedIdPtr);
    const linkedDataName = linkedIdBlock ? reader.readCString(linkedIdBlock.dataOffset + fIdName.offset, 64).slice(2) : void 0;
    out.push({
      name: reader.readCString(offset + fName.offset, 64),
      idname: reader.readCString(offset + fIdname.offset, 64),
      type: reader.readInt16(offset + fType.offset),
      inputs,
      outputs,
      linkedDataName
    });
    cursor = reader.readPointer(offset + fNext.offset);
    walkAnchor = block.dataOffset;
  }
  return out;
};
var findInput = (node, name) => node?.inputs.find((s) => s.name === name);
var imageFromLink = (nodes, socket) => {
  if (!socket?.linkedFrom) return void 0;
  const node = nodes.find((n) => n.name === socket.linkedFrom.nodeName);
  if (!node) return void 0;
  if (node.idname === "ShaderNodeTexImage") return node.linkedDataName;
  if (node.idname === "ShaderNodeNormalMap") return imageFromLink(nodes, findInput(node, "Color"));
  return void 0;
};
var findPrincipled = (nodes) => {
  const node = nodes.find((n) => n.idname === "ShaderNodeBsdfPrincipled");
  if (!node) return void 0;
  const colorValue = (s, fallback) => Array.isArray(s?.defaultValue) ? [...s.defaultValue] : fallback;
  const floatValue = (s, fallback) => typeof s?.defaultValue === "number" ? s.defaultValue : fallback;
  const baseColor = findInput(node, "Base Color");
  const metallic = findInput(node, "Metallic");
  const roughness = findInput(node, "Roughness");
  const ior = findInput(node, "IOR");
  const alpha = findInput(node, "Alpha");
  const emissionColor = findInput(node, "Emission Color") ?? findInput(node, "Emission");
  const emissionStrength = findInput(node, "Emission Strength");
  const normal = findInput(node, "Normal");
  return {
    nodeName: node.name,
    baseColor: colorValue(baseColor, [0.8, 0.8, 0.8, 1]),
    metallic: floatValue(metallic, 0),
    roughness: floatValue(roughness, 0.5),
    ior: floatValue(ior, 1.45),
    alpha: floatValue(alpha, 1),
    emissionColor: colorValue(emissionColor, [0, 0, 0, 1]),
    emissionStrength: floatValue(emissionStrength, 0),
    baseColorImage: imageFromLink(nodes, baseColor),
    normalImage: imageFromLink(nodes, normal),
    roughnessImage: imageFromLink(nodes, roughness),
    metallicImage: imageFromLink(nodes, metallic)
  };
};
var readMaterialShaderGraph = (data, materialBlockOffset) => {
  const { reader } = data;
  const matLayout = reader.layoutOf("Material");
  const fNodetree = matLayout.fieldByName.get("nodetree");
  if (!fNodetree) return void 0;
  const ptr = reader.readPointer(materialBlockOffset + fNodetree.offset);
  if (ptr === 0n) return void 0;
  const nodes = readNodeTree(data, ptr, materialBlockOffset);
  if (nodes.length === 0) return void 0;
  return { nodes, principled: findPrincipled(nodes) };
};

// src/material.ts
var extractMaterials = (data) => {
  const { reader, blocks } = data;
  const matLayout = reader.layoutOf("Material");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(matLayout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fR = reader.fieldOf(matLayout, "r");
  const fG = reader.fieldOf(matLayout, "g");
  const fB = reader.fieldOf(matLayout, "b");
  const fA = reader.fieldOf(matLayout, "a");
  const fSR = reader.fieldOf(matLayout, "specr");
  const fSG = reader.fieldOf(matLayout, "specg");
  const fSB = reader.fieldOf(matLayout, "specb");
  const fMetallic = matLayout.fieldByName.get("metallic");
  const fRoughness = matLayout.fieldByName.get("roughness");
  const fNodeTree = matLayout.fieldByName.get("nodetree");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "MA") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("MA") ? rawName.slice(2) : rawName;
    const diffuse = [
      reader.readFloat32(base + fR.offset),
      reader.readFloat32(base + fG.offset),
      reader.readFloat32(base + fB.offset),
      reader.readFloat32(base + fA.offset)
    ];
    const specular = [
      reader.readFloat32(base + fSR.offset),
      reader.readFloat32(base + fSG.offset),
      reader.readFloat32(base + fSB.offset)
    ];
    const metallic = fMetallic ? reader.readFloat32(base + fMetallic.offset) : 0;
    const roughness = fRoughness ? reader.readFloat32(base + fRoughness.offset) : 0;
    const hasNodeTree = fNodeTree ? reader.readPointer(base + fNodeTree.offset) !== 0n : false;
    const shader = hasNodeTree ? readMaterialShaderGraph(data, base) : void 0;
    out.push({
      name,
      diffuse,
      specular,
      metallic,
      roughness,
      hasNodeTree,
      shader,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};

// src/transform.ts
var mat4Identity = () => {
  const m = new Float32Array(16);
  m[0] = 1;
  m[5] = 1;
  m[10] = 1;
  m[15] = 1;
  return m;
};
var mat4Multiply = (a, b) => {
  const out = new Float32Array(16);
  for (let col = 0; col < 4; col++) {
    for (let row = 0; row < 4; row++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += (a[k * 4 + row] ?? 0) * (b[col * 4 + k] ?? 0);
      out[col * 4 + row] = s;
    }
  }
  return out;
};
var mat4TransformPoint = (m, v) => {
  const x = v[0];
  const y = v[1];
  const z = v[2];
  return [
    (m[0] ?? 0) * x + (m[4] ?? 0) * y + (m[8] ?? 0) * z + (m[12] ?? 0),
    (m[1] ?? 0) * x + (m[5] ?? 0) * y + (m[9] ?? 0) * z + (m[13] ?? 0),
    (m[2] ?? 0) * x + (m[6] ?? 0) * y + (m[10] ?? 0) * z + (m[14] ?? 0)
  ];
};
var mat4TransformDirection = (m, v) => {
  const x = v[0];
  const y = v[1];
  const z = v[2];
  return [
    (m[0] ?? 0) * x + (m[4] ?? 0) * y + (m[8] ?? 0) * z,
    (m[1] ?? 0) * x + (m[5] ?? 0) * y + (m[9] ?? 0) * z,
    (m[2] ?? 0) * x + (m[6] ?? 0) * y + (m[10] ?? 0) * z
  ];
};
var mat4Invert = (m) => {
  const a00 = m[0] ?? 0, a01 = m[1] ?? 0, a02 = m[2] ?? 0, a03 = m[3] ?? 0;
  const a10 = m[4] ?? 0, a11 = m[5] ?? 0, a12 = m[6] ?? 0, a13 = m[7] ?? 0;
  const a20 = m[8] ?? 0, a21 = m[9] ?? 0, a22 = m[10] ?? 0, a23 = m[11] ?? 0;
  const a30 = m[12] ?? 0, a31 = m[13] ?? 0, a32 = m[14] ?? 0, a33 = m[15] ?? 0;
  const b00 = a00 * a11 - a01 * a10;
  const b01 = a00 * a12 - a02 * a10;
  const b02 = a00 * a13 - a03 * a10;
  const b03 = a01 * a12 - a02 * a11;
  const b04 = a01 * a13 - a03 * a11;
  const b05 = a02 * a13 - a03 * a12;
  const b06 = a20 * a31 - a21 * a30;
  const b07 = a20 * a32 - a22 * a30;
  const b08 = a20 * a33 - a23 * a30;
  const b09 = a21 * a32 - a22 * a31;
  const b10 = a21 * a33 - a23 * a31;
  const b11 = a22 * a33 - a23 * a32;
  const det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06;
  if (det === 0) return mat4Identity();
  const inv = 1 / det;
  const out = new Float32Array(16);
  out[0] = (a11 * b11 - a12 * b10 + a13 * b09) * inv;
  out[1] = (a02 * b10 - a01 * b11 - a03 * b09) * inv;
  out[2] = (a31 * b05 - a32 * b04 + a33 * b03) * inv;
  out[3] = (a22 * b04 - a21 * b05 - a23 * b03) * inv;
  out[4] = (a12 * b08 - a10 * b11 - a13 * b07) * inv;
  out[5] = (a00 * b11 - a02 * b08 + a03 * b07) * inv;
  out[6] = (a32 * b02 - a30 * b05 - a33 * b01) * inv;
  out[7] = (a20 * b05 - a22 * b02 + a23 * b01) * inv;
  out[8] = (a10 * b10 - a11 * b08 + a13 * b06) * inv;
  out[9] = (a01 * b08 - a00 * b10 - a03 * b06) * inv;
  out[10] = (a30 * b04 - a31 * b02 + a33 * b00) * inv;
  out[11] = (a21 * b02 - a20 * b04 - a23 * b00) * inv;
  out[12] = (a11 * b07 - a10 * b09 - a12 * b06) * inv;
  out[13] = (a00 * b09 - a01 * b07 + a02 * b06) * inv;
  out[14] = (a31 * b01 - a30 * b03 - a32 * b00) * inv;
  out[15] = (a20 * b03 - a21 * b01 + a22 * b00) * inv;
  return out;
};
var quatToMat3 = (q) => {
  const w = q[0];
  const x = q[1];
  const y = q[2];
  const z = q[3];
  const xx = x * x;
  const yy = y * y;
  const zz = z * z;
  const xy = x * y;
  const xz = x * z;
  const yz = y * z;
  const wx = w * x;
  const wy = w * y;
  const wz = w * z;
  return [
    1 - 2 * (yy + zz),
    2 * (xy + wz),
    2 * (xz - wy),
    2 * (xy - wz),
    1 - 2 * (xx + zz),
    2 * (yz + wx),
    2 * (xz + wy),
    2 * (yz - wx),
    1 - 2 * (xx + yy)
  ];
};
var EULER_AXES = {
  1: [0, 1, 2],
  2: [0, 2, 1],
  3: [1, 0, 2],
  4: [1, 2, 0],
  5: [2, 0, 1],
  6: [2, 1, 0]
};
var axisRotation = (axis, angle) => {
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  if (axis === 0) return [1, 0, 0, 0, c, s, 0, -s, c];
  if (axis === 1) return [c, 0, -s, 0, 1, 0, s, 0, c];
  return [c, s, 0, -s, c, 0, 0, 0, 1];
};
var mat3Multiply = (a, b) => {
  const out = Array.from({ length: 9 }, () => 0);
  for (let col = 0; col < 3; col++) {
    for (let row = 0; row < 3; row++) {
      out[col * 3 + row] = (a[row] ?? 0) * (b[col * 3] ?? 0) + (a[3 + row] ?? 0) * (b[col * 3 + 1] ?? 0) + (a[6 + row] ?? 0) * (b[col * 3 + 2] ?? 0);
    }
  }
  return out;
};
var eulerToMat3 = (eul, mode) => {
  const order = EULER_AXES[mode] ?? EULER_AXES[1];
  const r0 = axisRotation(order[0], eul[order[0]] ?? 0);
  const r1 = axisRotation(order[1], eul[order[1]] ?? 0);
  const r2 = axisRotation(order[2], eul[order[2]] ?? 0);
  return mat3Multiply(r2, mat3Multiply(r1, r0));
};
var axisAngleToMat3 = (axis, angle) => {
  const len = Math.hypot(axis[0], axis[1], axis[2]);
  if (len === 0) return [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const x = axis[0] / len;
  const y = axis[1] / len;
  const z = axis[2] / len;
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  const t = 1 - c;
  return [
    c + x * x * t,
    y * x * t + z * s,
    z * x * t - y * s,
    x * y * t - z * s,
    c + y * y * t,
    z * y * t + x * s,
    x * z * t + y * s,
    y * z * t - x * s,
    c + z * z * t
  ];
};
var composeObjectMatrix = (t) => {
  let r;
  if (t.rotmode === 0) r = quatToMat3(t.quat);
  else if (t.rotmode === -1) r = axisAngleToMat3(t.rotAxis, t.rotAngle);
  else r = eulerToMat3(t.rot, t.rotmode > 0 && t.rotmode <= 6 ? t.rotmode : 1);
  const m = new Float32Array(16);
  m[0] = (r[0] ?? 0) * t.size[0];
  m[1] = (r[1] ?? 0) * t.size[0];
  m[2] = (r[2] ?? 0) * t.size[0];
  m[4] = (r[3] ?? 0) * t.size[1];
  m[5] = (r[4] ?? 0) * t.size[1];
  m[6] = (r[5] ?? 0) * t.size[1];
  m[8] = (r[6] ?? 0) * t.size[2];
  m[9] = (r[7] ?? 0) * t.size[2];
  m[10] = (r[8] ?? 0) * t.size[2];
  m[12] = t.loc[0];
  m[13] = t.loc[1];
  m[14] = t.loc[2];
  m[15] = 1;
  return m;
};
var mat4ToMat3 = (m) => [
  m[0] ?? 0,
  m[1] ?? 0,
  m[2] ?? 0,
  m[4] ?? 0,
  m[5] ?? 0,
  m[6] ?? 0,
  m[8] ?? 0,
  m[9] ?? 0,
  m[10] ?? 0
];
var mat3Transpose = (m) => [
  m[0] ?? 0,
  m[3] ?? 0,
  m[6] ?? 0,
  m[1] ?? 0,
  m[4] ?? 0,
  m[7] ?? 0,
  m[2] ?? 0,
  m[5] ?? 0,
  m[8] ?? 0
];
var mat3Invert = (m) => {
  const a = m[0] ?? 0, b = m[1] ?? 0, c = m[2] ?? 0;
  const d = m[3] ?? 0, e = m[4] ?? 0, f = m[5] ?? 0;
  const g = m[6] ?? 0, h = m[7] ?? 0, i = m[8] ?? 0;
  const A = e * i - f * h;
  const B = -(d * i - f * g);
  const C = d * h - e * g;
  const det = a * A + b * B + c * C;
  if (det === 0) return [1, 0, 0, 0, 1, 0, 0, 0, 1];
  const inv = 1 / det;
  return [
    A * inv,
    -(b * i - c * h) * inv,
    (b * f - c * e) * inv,
    B * inv,
    (a * i - c * g) * inv,
    -(a * f - c * d) * inv,
    C * inv,
    -(a * h - b * g) * inv,
    (a * e - b * d) * inv
  ];
};
var mat3TransformDirection = (m, v) => [
  (m[0] ?? 0) * v[0] + (m[3] ?? 0) * v[1] + (m[6] ?? 0) * v[2],
  (m[1] ?? 0) * v[0] + (m[4] ?? 0) * v[1] + (m[7] ?? 0) * v[2],
  (m[2] ?? 0) * v[0] + (m[5] ?? 0) * v[1] + (m[8] ?? 0) * v[2]
];

// src/object.ts
var OB_TYPE = {
  EMPTY: 0,
  MESH: 1,
  CURVE: 2,
  SURF: 3,
  FONT: 4,
  MBALL: 5,
  LAMP: 10,
  CAMERA: 11,
  SPEAKER: 12,
  LIGHTPROBE: 13,
  LATTICE: 22,
  ARMATURE: 25,
  GPENCIL: 26
};
var readVec3 = (data, offset) => {
  const r = data.reader;
  return [r.readFloat32(offset), r.readFloat32(offset + 4), r.readFloat32(offset + 8)];
};
var readVec4 = (data, offset) => {
  const r = data.reader;
  return [r.readFloat32(offset), r.readFloat32(offset + 4), r.readFloat32(offset + 8), r.readFloat32(offset + 12)];
};
var readMat4ColumnMajor = (data, offset) => {
  return data.reader.readFloatArray(offset, 16);
};
var buildWorldMatrices = (data) => {
  const { reader, blocks } = data;
  const obLayout = reader.layoutOf("Object");
  const fParent = reader.fieldOf(obLayout, "parent");
  const fLoc = reader.fieldOf(obLayout, "loc");
  const fRot = reader.fieldOf(obLayout, "rot");
  const fQuat = reader.fieldOf(obLayout, "quat");
  const fSize = obLayout.fieldByName.get("size") ?? obLayout.fieldByName.get("scale");
  const fRotmode = reader.fieldOf(obLayout, "rotmode");
  const fParentinv = reader.fieldOf(obLayout, "parentinv");
  const fRotAxis = obLayout.fieldByName.get("rotAxis");
  const fRotAngle = obLayout.fieldByName.get("rotAngle");
  if (!fSize) throw new Error("Object struct has no size/scale field");
  const localAt = /* @__PURE__ */ new Map();
  const parentBlockAt = /* @__PURE__ */ new Map();
  const parentinvAt = /* @__PURE__ */ new Map();
  for (const block of blocks) {
    if (block.code !== "OB") continue;
    const base = block.dataOffset;
    const transform = {
      loc: readVec3(data, base + fLoc.offset),
      rot: readVec3(data, base + fRot.offset),
      quat: readVec4(data, base + fQuat.offset),
      rotAxis: fRotAxis ? readVec3(data, base + fRotAxis.offset) : [0, 0, 1],
      rotAngle: fRotAngle ? reader.readFloat32(base + fRotAngle.offset) : 0,
      size: readVec3(data, base + fSize.offset),
      rotmode: reader.readInt16(base + fRotmode.offset)
    };
    localAt.set(base, composeObjectMatrix(transform));
    const parentPtr = reader.readPointer(base + fParent.offset);
    parentBlockAt.set(base, reader.blockAt(parentPtr));
    parentinvAt.set(base, readMat4ColumnMajor(data, base + fParentinv.offset));
  }
  const worldAt = /* @__PURE__ */ new Map();
  const inProgress = /* @__PURE__ */ new Set();
  const compute = (base) => {
    const cached = worldAt.get(base);
    if (cached) return cached;
    if (inProgress.has(base)) return mat4Identity();
    inProgress.add(base);
    const local = localAt.get(base) ?? mat4Identity();
    const parent = parentBlockAt.get(base);
    if (!parent) {
      worldAt.set(base, local);
      inProgress.delete(base);
      return local;
    }
    const parentWorld = compute(parent.dataOffset);
    const parentinv = parentinvAt.get(base) ?? mat4Identity();
    const world = mat4Multiply(mat4Multiply(parentWorld, parentinv), local);
    worldAt.set(base, world);
    inProgress.delete(base);
    return world;
  };
  for (const block of blocks) {
    if (block.code !== "OB") continue;
    compute(block.dataOffset);
  }
  return worldAt;
};
var extractObjects = (data) => {
  const { reader, blocks } = data;
  const obLayout = reader.layoutOf("Object");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(obLayout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fType = reader.fieldOf(obLayout, "type");
  const fLoc = reader.fieldOf(obLayout, "loc");
  const fRot = reader.fieldOf(obLayout, "rot");
  const fSize = obLayout.fieldByName.get("size") ?? obLayout.fieldByName.get("scale");
  if (!fSize) throw new Error('Object struct has no "size"/"scale" field');
  const fRotmode = reader.fieldOf(obLayout, "rotmode");
  const fData = reader.fieldOf(obLayout, "data");
  const fParent = reader.fieldOf(obLayout, "parent");
  const worldMatrices = buildWorldMatrices(data);
  const out = [];
  for (const block of blocks) {
    if (block.code !== "OB") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("OB") ? rawName.slice(2) : rawName;
    const type = reader.readInt16(base + fType.offset);
    const location = readVec3(data, base + fLoc.offset);
    const rotation = readVec3(data, base + fRot.offset);
    const scale = readVec3(data, base + fSize.offset);
    const rotationMode = reader.readInt16(base + fRotmode.offset);
    const worldMatrix = worldMatrices.get(base) ?? mat4Identity();
    const dataPtr = reader.readPointer(base + fData.offset);
    const dataBlock = reader.blockAt(dataPtr);
    let dataName;
    if (dataBlock) {
      const raw = reader.readCString(dataBlock.dataOffset + fIdName.offset, 64);
      dataName = raw.length >= 2 ? raw.slice(2) : raw;
    }
    const parentPtr = reader.readPointer(base + fParent.offset);
    const parentBlock = reader.blockAt(parentPtr);
    let parentName;
    if (parentBlock) {
      const raw = reader.readCString(parentBlock.dataOffset + fIdName.offset, 64);
      parentName = raw.length >= 2 ? raw.slice(2) : raw;
    }
    out.push({
      name,
      type,
      location,
      rotation,
      scale,
      rotationMode,
      worldMatrix,
      dataName,
      parentName,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};

// src/armature.ts
var readListBase = (data, listOffset, childStructName, anchor) => {
  const { reader } = data;
  const layout = reader.layoutOf(childStructName);
  const fNext = reader.fieldOf(layout, "next");
  const headPtr = reader.readPointer(listOffset);
  const out = [];
  let cursor = headPtr;
  let currentAnchor = anchor;
  while (cursor !== 0n) {
    const block = reader.blockAt(cursor, currentAnchor);
    if (!block) break;
    const offset = Number(cursor - block.oldPtr) + block.dataOffset;
    out.push({ offset, block });
    cursor = reader.readPointer(offset + fNext.offset);
    currentAnchor = block.dataOffset;
    if (out.length > 1e5) throw new Error("Runaway ListBase walk");
  }
  return out;
};
var readBone = (data, offset, anchor) => {
  const { reader } = data;
  const boneLayout = reader.layoutOf("Bone");
  const fName = reader.fieldOf(boneLayout, "name");
  const fHead = reader.fieldOf(boneLayout, "head");
  const fTail = reader.fieldOf(boneLayout, "tail");
  const fRoll = reader.fieldOf(boneLayout, "roll");
  const fLength = boneLayout.fieldByName.get("length");
  const fArmMat = boneLayout.fieldByName.get("arm_mat");
  const fChildbase = reader.fieldOf(boneLayout, "childbase");
  const name = reader.readCString(offset + fName.offset, 64);
  const head = [
    reader.readFloat32(offset + fHead.offset),
    reader.readFloat32(offset + fHead.offset + 4),
    reader.readFloat32(offset + fHead.offset + 8)
  ];
  const tail = [
    reader.readFloat32(offset + fTail.offset),
    reader.readFloat32(offset + fTail.offset + 4),
    reader.readFloat32(offset + fTail.offset + 8)
  ];
  const roll = reader.readFloat32(offset + fRoll.offset);
  const length = fLength ? reader.readFloat32(offset + fLength.offset) : 0;
  const armatureMatrix = fArmMat ? reader.readFloatArray(offset + fArmMat.offset, 16) : new Float32Array(16);
  const childOffsets = readListBase(data, offset + fChildbase.offset, "Bone", anchor);
  const children = childOffsets.map((c) => readBone(data, c.offset, c.block.dataOffset));
  return { name, head, tail, roll, length, armatureMatrix, children };
};
var extractArmatures = (data) => {
  const { reader, blocks } = data;
  const armLayout = reader.layoutOf("bArmature");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(armLayout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fBonebase = reader.fieldOf(armLayout, "bonebase");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "AR") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("AR") ? rawName.slice(2) : rawName;
    const top = readListBase(data, base + fBonebase.offset, "Bone", base);
    const bones = top.map((b) => readBone(data, b.offset, b.block.dataOffset));
    out.push({
      name,
      bones,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};

// src/light.ts
var LIGHT_TYPE = {
  POINT: 0,
  SUN: 1,
  SPOT: 2,
  AREA: 4
};
var AREA_SHAPE = {
  SQUARE: 0,
  RECTANGLE: 1,
  DISK: 4,
  ELLIPSE: 5
};
var LIGHT_TYPE_NAMES = {
  [LIGHT_TYPE.POINT]: "point",
  [LIGHT_TYPE.SUN]: "sun",
  [LIGHT_TYPE.SPOT]: "spot",
  [LIGHT_TYPE.AREA]: "area"
};
var AREA_SHAPE_NAMES = {
  [AREA_SHAPE.SQUARE]: "square",
  [AREA_SHAPE.RECTANGLE]: "rectangle",
  [AREA_SHAPE.DISK]: "disk",
  [AREA_SHAPE.ELLIPSE]: "ellipse"
};
var extractLights = (data) => {
  const { reader, blocks } = data;
  const layout = reader.layoutOf("Lamp");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(layout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fType = reader.fieldOf(layout, "type");
  const fR = reader.fieldOf(layout, "r");
  const fG = reader.fieldOf(layout, "g");
  const fB = reader.fieldOf(layout, "b");
  const fEnergy = layout.fieldByName.get("energy") ?? reader.fieldOf(layout, "energy_new");
  const fRadius = reader.fieldOf(layout, "radius");
  const fSpotSize = layout.fieldByName.get("spotsize");
  const fSpotBlend = layout.fieldByName.get("spotblend");
  const fSunAngle = layout.fieldByName.get("sun_angle");
  const fAreaShape = layout.fieldByName.get("area_shape");
  const fAreaSize = layout.fieldByName.get("area_size");
  const fAreaSizeY = layout.fieldByName.get("area_sizey");
  const fUseNodes = layout.fieldByName.get("use_nodes");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "LA") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("LA") ? rawName.slice(2) : rawName;
    const typeInt = reader.readInt16(base + fType.offset);
    const type = LIGHT_TYPE_NAMES[typeInt] ?? "unknown";
    const color = [
      reader.readFloat32(base + fR.offset),
      reader.readFloat32(base + fG.offset),
      reader.readFloat32(base + fB.offset)
    ];
    const energy = reader.readFloat32(base + fEnergy.offset);
    const radius = reader.readFloat32(base + fRadius.offset);
    const useNodes = fUseNodes ? reader.readInt16(base + fUseNodes.offset) !== 0 : false;
    const light = {
      name,
      type,
      color,
      energy,
      radius,
      useNodes,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    };
    if (type === "spot") {
      if (fSpotSize) light.spotSize = reader.readFloat32(base + fSpotSize.offset);
      if (fSpotBlend) light.spotBlend = reader.readFloat32(base + fSpotBlend.offset);
    }
    if (type === "sun" && fSunAngle) light.sunAngle = reader.readFloat32(base + fSunAngle.offset);
    if (type === "area") {
      if (fAreaShape) {
        const shapeInt = reader.readInt16(base + fAreaShape.offset);
        light.areaShape = AREA_SHAPE_NAMES[shapeInt] ?? "unknown";
      }
      const sx = fAreaSize ? reader.readFloat32(base + fAreaSize.offset) : 0;
      const sy = fAreaSizeY ? reader.readFloat32(base + fAreaSizeY.offset) : 0;
      light.areaSize = light.areaShape === "rectangle" || light.areaShape === "ellipse" ? [sx, sy] : [sx];
    }
    out.push(light);
  }
  return out;
};

// src/camera.ts
var CAMERA_TYPE = {
  PERSPECTIVE: 0,
  ORTHOGRAPHIC: 1,
  PANORAMIC: 2
};
var SENSOR_FIT = {
  AUTO: 0,
  HORIZONTAL: 1,
  VERTICAL: 2
};
var CAMERA_TYPE_NAMES = {
  [CAMERA_TYPE.PERSPECTIVE]: "perspective",
  [CAMERA_TYPE.ORTHOGRAPHIC]: "orthographic",
  [CAMERA_TYPE.PANORAMIC]: "panoramic"
};
var SENSOR_FIT_NAMES = {
  [SENSOR_FIT.AUTO]: "auto",
  [SENSOR_FIT.HORIZONTAL]: "horizontal",
  [SENSOR_FIT.VERTICAL]: "vertical"
};
var extractCameras = (data) => {
  const { reader, blocks } = data;
  const layout = reader.layoutOf("Camera");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(layout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fType = reader.fieldOf(layout, "type");
  const fLens = reader.fieldOf(layout, "lens");
  const fOrthoScale = reader.fieldOf(layout, "ortho_scale");
  const fSensorX = reader.fieldOf(layout, "sensor_x");
  const fSensorY = reader.fieldOf(layout, "sensor_y");
  const fSensorFit = reader.fieldOf(layout, "sensor_fit");
  const fClipSta = reader.fieldOf(layout, "clipsta");
  const fClipEnd = reader.fieldOf(layout, "clipend");
  const fShiftX = reader.fieldOf(layout, "shiftx");
  const fShiftY = reader.fieldOf(layout, "shifty");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "CA") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("CA") ? rawName.slice(2) : rawName;
    const typeInt = reader.readInt8(base + fType.offset);
    const sensorFitInt = reader.readInt8(base + fSensorFit.offset);
    out.push({
      name,
      type: CAMERA_TYPE_NAMES[typeInt] ?? "unknown",
      lens: reader.readFloat32(base + fLens.offset),
      sensorWidth: reader.readFloat32(base + fSensorX.offset),
      sensorHeight: reader.readFloat32(base + fSensorY.offset),
      sensorFit: SENSOR_FIT_NAMES[sensorFitInt] ?? "unknown",
      orthoScale: reader.readFloat32(base + fOrthoScale.offset),
      clipStart: reader.readFloat32(base + fClipSta.offset),
      clipEnd: reader.readFloat32(base + fClipEnd.offset),
      shiftX: reader.readFloat32(base + fShiftX.offset),
      shiftY: reader.readFloat32(base + fShiftY.offset),
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};

// src/image.ts
var IMAGE_SOURCE = {
  FILE: 0,
  SEQUENCE: 1,
  MOVIE: 2,
  GENERATED: 3,
  VIEWER: 4,
  TILED: 5
};
var IMAGE_SOURCE_NAMES = {
  [IMAGE_SOURCE.FILE]: "file",
  [IMAGE_SOURCE.SEQUENCE]: "sequence",
  [IMAGE_SOURCE.MOVIE]: "movie",
  [IMAGE_SOURCE.GENERATED]: "generated",
  [IMAGE_SOURCE.VIEWER]: "viewer",
  [IMAGE_SOURCE.TILED]: "tiled"
};
var readPackedFile = (data, packedFilePtr, anchor) => {
  if (packedFilePtr === 0n) return void 0;
  const { reader } = data;
  const block = reader.blockAt(packedFilePtr, anchor);
  if (!block) return void 0;
  const layout = reader.layoutOf("PackedFile");
  const fSize = reader.fieldOf(layout, "size");
  const fData = reader.fieldOf(layout, "data");
  const size = reader.readInt32(block.dataOffset + fSize.offset);
  const ptr = reader.readPointer(block.dataOffset + fData.offset);
  const dataBlock = reader.blockAt(ptr, block.dataOffset);
  if (!dataBlock || size <= 0) return void 0;
  return reader.buf.slice(dataBlock.dataOffset, dataBlock.dataOffset + size);
};
var extractImages = (data) => {
  const { reader, blocks } = data;
  const layout = reader.layoutOf("Image");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(layout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fName = reader.fieldOf(layout, "name");
  const fSource = reader.fieldOf(layout, "source");
  const fGenX = reader.fieldOf(layout, "gen_x");
  const fGenY = reader.fieldOf(layout, "gen_y");
  const fPacked = reader.fieldOf(layout, "packedfile");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "IM") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = rawName.startsWith("IM") ? rawName.slice(2) : rawName;
    const filepath = reader.readCString(base + fName.offset, 1024);
    const sourceInt = reader.readInt16(base + fSource.offset);
    const packed = readPackedFile(data, reader.readPointer(base + fPacked.offset), base);
    out.push({
      name,
      filepath,
      source: IMAGE_SOURCE_NAMES[sourceInt] ?? "unknown",
      generatedWidth: reader.readInt32(base + fGenX.offset),
      generatedHeight: reader.readInt32(base + fGenY.offset),
      packed,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};

// src/scene.ts
var idNameWithoutPrefix = (raw) => raw.length >= 2 ? raw.slice(2) : raw;
var readCollectionTree = (data, collectionPtr, anchor, seen) => {
  if (collectionPtr === 0n) return void 0;
  if (seen.has(collectionPtr)) return void 0;
  seen.add(collectionPtr);
  const { reader } = data;
  const block = reader.blockAt(collectionPtr, anchor);
  if (!block) return void 0;
  const layout = reader.layoutOf("Collection");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(layout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fGobject = reader.fieldOf(layout, "gobject");
  const fChildren = reader.fieldOf(layout, "children");
  const base = block.dataOffset;
  const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
  const name = idNameWithoutPrefix(rawName);
  const coLayout = reader.layoutOf("CollectionObject");
  const fCoNext = reader.fieldOf(coLayout, "next");
  const fCoOb = reader.fieldOf(coLayout, "ob");
  const objectNames = [];
  let cursor = reader.readPointer(base + fGobject.offset);
  let walkAnchor = base;
  let safety = 0;
  while (cursor !== 0n) {
    if (++safety > 1e5) break;
    const coBlock = reader.blockAt(cursor, walkAnchor);
    if (!coBlock) break;
    const coOffset = Number(cursor - coBlock.oldPtr) + coBlock.dataOffset;
    const obPtr = reader.readPointer(coOffset + fCoOb.offset);
    const obBlock = reader.blockAt(obPtr);
    if (obBlock) {
      const obName = reader.readCString(obBlock.dataOffset + fIdName.offset, 64);
      objectNames.push(idNameWithoutPrefix(obName));
    }
    cursor = reader.readPointer(coOffset + fCoNext.offset);
    walkAnchor = coBlock.dataOffset;
  }
  const ccLayout = reader.layoutOf("CollectionChild");
  const fCcNext = reader.fieldOf(ccLayout, "next");
  const fCcCollection = reader.fieldOf(ccLayout, "collection");
  const children = [];
  cursor = reader.readPointer(base + fChildren.offset);
  walkAnchor = base;
  safety = 0;
  while (cursor !== 0n) {
    if (++safety > 1e5) break;
    const ccBlock = reader.blockAt(cursor, walkAnchor);
    if (!ccBlock) break;
    const ccOffset = Number(cursor - ccBlock.oldPtr) + ccBlock.dataOffset;
    const childPtr = reader.readPointer(ccOffset + fCcCollection.offset);
    const child = readCollectionTree(data, childPtr, ccBlock.dataOffset, seen);
    if (child) children.push(child);
    cursor = reader.readPointer(ccOffset + fCcNext.offset);
    walkAnchor = ccBlock.dataOffset;
  }
  return {
    name,
    objectNames,
    children,
    customProperties: readCustomProperties(reader, base),
    customPropertyTypes: readCustomPropertyTypes(reader, base)
  };
};
var extractScenes = (data) => {
  const { reader, blocks } = data;
  const layout = reader.layoutOf("Scene");
  const idLayout = reader.layoutOf("ID");
  const fId = reader.fieldOf(layout, "id");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fCamera = reader.fieldOf(layout, "camera");
  const fRoot = reader.fieldOf(layout, "master_collection");
  const fR = reader.fieldOf(layout, "r");
  const renderLayout = reader.layoutOf("RenderData");
  const fCfra = reader.fieldOf(renderLayout, "cfra");
  const fSfra = reader.fieldOf(renderLayout, "sfra");
  const fEfra = reader.fieldOf(renderLayout, "efra");
  const fXsch = reader.fieldOf(renderLayout, "xsch");
  const fYsch = reader.fieldOf(renderLayout, "ysch");
  const fSize = reader.fieldOf(renderLayout, "size");
  const fFrsSec = reader.fieldOf(renderLayout, "frs_sec");
  const fFrsSecBase = reader.fieldOf(renderLayout, "frs_sec_base");
  const out = [];
  for (const block of blocks) {
    if (block.code !== "SC") continue;
    const base = block.dataOffset;
    const rawName = reader.readCString(base + fId.offset + fIdName.offset, 64);
    const name = idNameWithoutPrefix(rawName);
    const renderBase = base + fR.offset;
    const frsSecNum = reader.readInt16(renderBase + fFrsSec.offset);
    const frsSecDen = reader.readFloat32(renderBase + fFrsSecBase.offset);
    const cameraPtr = reader.readPointer(base + fCamera.offset);
    const cameraBlock = reader.blockAt(cameraPtr);
    const cameraObject = cameraBlock ? idNameWithoutPrefix(reader.readCString(cameraBlock.dataOffset + fIdName.offset, 64)) : void 0;
    const rootPtr = reader.readPointer(base + fRoot.offset);
    const rootCollection = readCollectionTree(data, rootPtr, base, /* @__PURE__ */ new Set());
    out.push({
      name,
      cameraObject,
      frameStart: reader.readInt32(renderBase + fSfra.offset),
      frameEnd: reader.readInt32(renderBase + fEfra.offset),
      frameCurrent: reader.readInt32(renderBase + fCfra.offset),
      fps: frsSecDen !== 0 ? frsSecNum / frsSecDen : frsSecNum,
      resolutionX: reader.readInt32(renderBase + fXsch.offset),
      resolutionY: reader.readInt32(renderBase + fYsch.offset),
      resolutionPercentage: reader.readInt16(renderBase + fSize.offset),
      rootCollection,
      customProperties: readCustomProperties(reader, base),
      customPropertyTypes: readCustomPropertyTypes(reader, base)
    });
  }
  return out;
};
var extractCollections = (data) => {
  const { blocks } = data;
  const out = [];
  for (const block of blocks) {
    if (block.code !== "GR") continue;
    const c = readCollectionTree(data, block.oldPtr, block.dataOffset, /* @__PURE__ */ new Set());
    if (c) out.push(c);
  }
  return out;
};

// src/modifier.ts
var MOD_TYPE = {
  SUBSURF: 1,
  LATTICE: 2,
  CURVE: 3,
  BUILD: 4,
  MIRROR: 5,
  DECIMATE: 6,
  WAVE: 7,
  ARMATURE: 8,
  HOOK: 9,
  SOFTBODY: 10,
  BOOLEAN: 11,
  ARRAY: 12
};
var MIRROR_FLAG = {
  CLIPPING: 1 << 0,
  AXIS_X: 1 << 3,
  AXIS_Y: 1 << 4,
  AXIS_Z: 1 << 5,
  NO_MERGE: 1 << 7
};
var ARRAY_FIT = {
  FIXED_COUNT: 0,
  FIT_LENGTH: 1,
  FIT_CURVE: 2
};
var ARRAY_OFFSET = {
  CONSTANT: 1 << 0,
  RELATIVE: 1 << 1,
  OBJECT: 1 << 2
};
var decodeMirror = (data, offset) => {
  const { reader } = data;
  const layout = reader.layoutOf("MirrorModifierData");
  const modLayout = reader.layoutOf("ModifierData");
  const idLayout = reader.layoutOf("ID");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fName = reader.fieldOf(modLayout, "name");
  const fFlag = reader.fieldOf(layout, "flag");
  const fTolerance = reader.fieldOf(layout, "tolerance");
  const fMirrorOb = reader.fieldOf(layout, "mirror_ob");
  const flag = reader.readInt16(offset + fFlag.offset);
  const tolerance = reader.readFloat32(offset + fTolerance.offset);
  const mirrorObPtr = reader.readPointer(offset + fMirrorOb.offset);
  const mirrorObBlock = reader.blockAt(mirrorObPtr);
  const mirrorObjectName = mirrorObBlock ? reader.readCString(mirrorObBlock.dataOffset + fIdName.offset, 64).slice(2) : void 0;
  return {
    type: "mirror",
    name: reader.readCString(offset + fName.offset, 64),
    axisX: (flag & MIRROR_FLAG.AXIS_X) !== 0,
    axisY: (flag & MIRROR_FLAG.AXIS_Y) !== 0,
    axisZ: (flag & MIRROR_FLAG.AXIS_Z) !== 0,
    merge: (flag & MIRROR_FLAG.NO_MERGE) === 0,
    tolerance,
    mirrorObjectName
  };
};
var decodeArray2 = (data, offset) => {
  const { reader } = data;
  const layout = reader.layoutOf("ArrayModifierData");
  const modLayout = reader.layoutOf("ModifierData");
  const idLayout = reader.layoutOf("ID");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fName = reader.fieldOf(modLayout, "name");
  const fFitType = reader.fieldOf(layout, "fit_type");
  const fCount = reader.fieldOf(layout, "count");
  const fLength = reader.fieldOf(layout, "length");
  const fOffsetType = reader.fieldOf(layout, "offset_type");
  const fOffset = reader.fieldOf(layout, "offset");
  const fScale = reader.fieldOf(layout, "scale");
  const fOffsetOb = reader.fieldOf(layout, "offset_ob");
  const fitTypeInt = reader.readInt32(offset + fFitType.offset);
  const offsetType = reader.readInt32(offset + fOffsetType.offset);
  const constantOffset = [
    reader.readFloat32(offset + fOffset.offset),
    reader.readFloat32(offset + fOffset.offset + 4),
    reader.readFloat32(offset + fOffset.offset + 8)
  ];
  const relativeOffset = [
    reader.readFloat32(offset + fScale.offset),
    reader.readFloat32(offset + fScale.offset + 4),
    reader.readFloat32(offset + fScale.offset + 8)
  ];
  const offsetObPtr = reader.readPointer(offset + fOffsetOb.offset);
  const offsetObBlock = reader.blockAt(offsetObPtr);
  const offsetObjectName = offsetObBlock ? reader.readCString(offsetObBlock.dataOffset + fIdName.offset, 64).slice(2) : void 0;
  return {
    type: "array",
    name: reader.readCString(offset + fName.offset, 64),
    fitType: fitTypeInt === ARRAY_FIT.FIXED_COUNT ? "fixed" : fitTypeInt === ARRAY_FIT.FIT_LENGTH ? "length" : "curve",
    count: Math.max(1, reader.readInt32(offset + fCount.offset)),
    fitLength: reader.readFloat32(offset + fLength.offset),
    useConstantOffset: (offsetType & ARRAY_OFFSET.CONSTANT) !== 0,
    useRelativeOffset: (offsetType & ARRAY_OFFSET.RELATIVE) !== 0,
    useObjectOffset: (offsetType & ARRAY_OFFSET.OBJECT) !== 0,
    constantOffset,
    relativeOffset,
    offsetObjectName
  };
};
var extractObjectModifiers = (data) => {
  const { reader, blocks } = data;
  const obLayout = reader.layoutOf("Object");
  const idLayout = reader.layoutOf("ID");
  const modLayout = reader.layoutOf("ModifierData");
  const fIdName = reader.fieldOf(idLayout, "name");
  const fModifiers = reader.fieldOf(obLayout, "modifiers");
  const fNext = reader.fieldOf(modLayout, "next");
  const fType = reader.fieldOf(modLayout, "type");
  const fName = reader.fieldOf(modLayout, "name");
  const out = /* @__PURE__ */ new Map();
  for (const block of blocks) {
    if (block.code !== "OB") continue;
    const objName = reader.readCString(block.dataOffset + fIdName.offset, 64).slice(2);
    const mods = [];
    let cursor = reader.readPointer(block.dataOffset + fModifiers.offset);
    let anchor = block.dataOffset;
    let safety = 0;
    while (cursor !== 0n) {
      if (++safety > 1e3) break;
      const modBlock = reader.blockAt(cursor, anchor);
      if (!modBlock) break;
      const offset = Number(cursor - modBlock.oldPtr) + modBlock.dataOffset;
      const typeCode = reader.readInt32(offset + fType.offset);
      if (typeCode === MOD_TYPE.MIRROR) mods.push(decodeMirror(data, offset));
      else if (typeCode === MOD_TYPE.ARRAY) mods.push(decodeArray2(data, offset));
      else
        mods.push({
          type: "unknown",
          name: reader.readCString(offset + fName.offset, 64),
          typeCode
        });
      cursor = reader.readPointer(offset + fNext.offset);
      anchor = modBlock.dataOffset;
    }
    if (mods.length > 0) out.set(objName, mods);
  }
  return out;
};
var buildCornerEdges = (cornerVertices, faceOffsets) => {
  const out = new Uint32Array(cornerVertices.length);
  const edgeMap = /* @__PURE__ */ new Map();
  let nextEdge = 0;
  const fCount = faceOffsets.length - 1;
  for (let f = 0; f < fCount; f++) {
    const start = faceOffsets[f] ?? 0;
    const end = faceOffsets[f + 1] ?? start;
    const size = end - start;
    for (let k = 0; k < size; k++) {
      const v1 = cornerVertices[start + k] ?? 0;
      const v2 = cornerVertices[start + (k + 1) % size] ?? 0;
      const key = v1 < v2 ? `${v1}|${v2}` : `${v2}|${v1}`;
      let ei = edgeMap.get(key);
      if (ei === void 0) {
        ei = nextEdge++;
        edgeMap.set(key, ei);
      }
      out[start + k] = ei;
    }
  }
  return out;
};
var triangulateFaces2 = (offsets, cornerVerts) => {
  const fCount = offsets.length - 1;
  let triCount = 0;
  for (let i = 0; i < fCount; i++) {
    const size = (offsets[i + 1] ?? 0) - (offsets[i] ?? 0);
    if (size >= 3) triCount += size - 2;
  }
  const tris = new Uint32Array(triCount * 3);
  let t = 0;
  for (let i = 0; i < fCount; i++) {
    const start = offsets[i] ?? 0;
    const size = (offsets[i + 1] ?? 0) - start;
    if (size < 3) continue;
    const v0 = cornerVerts[start] ?? 0;
    for (let c = 1; c < size - 1; c++) {
      tris[t++] = v0;
      tris[t++] = cornerVerts[start + c] ?? 0;
      tris[t++] = cornerVerts[start + c + 1] ?? 0;
    }
  }
  return tris;
};
var computeFaceNormals = (vertices, offsets, cornerVerts) => {
  const fCount = offsets.length - 1;
  const out = new Float32Array(fCount * 3);
  for (let f = 0; f < fCount; f++) {
    const start = offsets[f] ?? 0;
    const size = (offsets[f + 1] ?? 0) - start;
    if (size < 3) continue;
    let nx = 0, ny = 0, nz = 0;
    for (let k = 0; k < size; k++) {
      const i = (cornerVerts[start + k] ?? 0) * 3;
      const j = (cornerVerts[start + (k + 1) % size] ?? 0) * 3;
      const ix = vertices[i] ?? 0, iy = vertices[i + 1] ?? 0, iz = vertices[i + 2] ?? 0;
      const jx = vertices[j] ?? 0, jy = vertices[j + 1] ?? 0, jz = vertices[j + 2] ?? 0;
      nx += (iy - jy) * (iz + jz);
      ny += (iz - jz) * (ix + jx);
      nz += (ix - jx) * (iy + jy);
    }
    const len = Math.hypot(nx, ny, nz) || 1;
    out[f * 3] = nx / len;
    out[f * 3 + 1] = ny / len;
    out[f * 3 + 2] = nz / len;
  }
  return out;
};
var finalize = (base, vertices, faceOffsets, cornerVertices, materialIndices) => {
  const vertexCount = vertices.length / 3;
  const faceCount = faceOffsets.length - 1;
  const cornerCount = cornerVertices.length;
  const faceNormals = computeFaceNormals(vertices, faceOffsets, cornerVertices);
  const cornerEdges = buildCornerEdges(cornerVertices, faceOffsets);
  const vertexNormals = new Float32Array(vertexCount * 3);
  for (let f = 0; f < faceCount; f++) {
    const start = faceOffsets[f] ?? 0;
    const end = faceOffsets[f + 1] ?? start;
    const nx = faceNormals[f * 3] ?? 0;
    const ny = faceNormals[f * 3 + 1] ?? 0;
    const nz = faceNormals[f * 3 + 2] ?? 0;
    for (let k = start; k < end; k++) {
      const v = (cornerVertices[k] ?? 0) * 3;
      vertexNormals[v] = (vertexNormals[v] ?? 0) + nx;
      vertexNormals[v + 1] = (vertexNormals[v + 1] ?? 0) + ny;
      vertexNormals[v + 2] = (vertexNormals[v + 2] ?? 0) + nz;
    }
  }
  for (let v = 0; v < vertexCount; v++) {
    const x = vertexNormals[v * 3] ?? 0;
    const y = vertexNormals[v * 3 + 1] ?? 0;
    const z = vertexNormals[v * 3 + 2] ?? 0;
    const l = Math.hypot(x, y, z);
    if (l > 0) {
      vertexNormals[v * 3] = x / l;
      vertexNormals[v * 3 + 1] = y / l;
      vertexNormals[v * 3 + 2] = z / l;
    }
  }
  let edgeCount = 0;
  for (let i = 0; i < cornerEdges.length; i++)
    if ((cornerEdges[i] ?? 0) >= edgeCount) edgeCount = (cornerEdges[i] ?? 0) + 1;
  return {
    ...base,
    vertexCount,
    edgeCount,
    faceCount,
    cornerCount,
    vertices,
    vertexNormals,
    faceNormals,
    faceOffsets,
    cornerVertices,
    cornerEdges,
    materialIndices,
    triangles: triangulateFaces2(faceOffsets, cornerVertices)
  };
};
var applyMirrorAxis = (mesh, axis, merge, tolerance) => {
  const vCount = mesh.vertexCount;
  const fCount = mesh.faceCount;
  const cCount = mesh.cornerCount;
  const mergeMap = new Int32Array(vCount);
  let newVertexSlot = vCount;
  const cellSize = Math.max(tolerance, 1e-6);
  const tolSq = tolerance * tolerance;
  const cellKey = (x, y, z) => `${Math.round(x / cellSize)},${Math.round(y / cellSize)},${Math.round(z / cellSize)}`;
  const hash = /* @__PURE__ */ new Map();
  if (merge) {
    for (let i = 0; i < vCount; i++) {
      const k = cellKey(mesh.vertices[i * 3] ?? 0, mesh.vertices[i * 3 + 1] ?? 0, mesh.vertices[i * 3 + 2] ?? 0);
      const list = hash.get(k);
      if (list) list.push(i);
      else hash.set(k, [i]);
    }
  }
  const findWeldTarget = (mx, my, mz) => {
    const cx = Math.round(mx / cellSize);
    const cy = Math.round(my / cellSize);
    const cz = Math.round(mz / cellSize);
    for (let ddx = -1; ddx <= 1; ddx++) {
      for (let ddy = -1; ddy <= 1; ddy++) {
        for (let ddz = -1; ddz <= 1; ddz++) {
          const candidates = hash.get(`${cx + ddx},${cy + ddy},${cz + ddz}`);
          if (!candidates) continue;
          for (const ci of candidates) {
            const dx = (mesh.vertices[ci * 3] ?? 0) - mx;
            const dy = (mesh.vertices[ci * 3 + 1] ?? 0) - my;
            const dz = (mesh.vertices[ci * 3 + 2] ?? 0) - mz;
            if (dx * dx + dy * dy + dz * dz <= tolSq) return ci;
          }
        }
      }
    }
    return -1;
  };
  for (let i = 0; i < vCount; i++) {
    const ox = mesh.vertices[i * 3] ?? 0;
    const oy = mesh.vertices[i * 3 + 1] ?? 0;
    const oz = mesh.vertices[i * 3 + 2] ?? 0;
    const mx = axis === 0 ? -ox : ox;
    const my = axis === 1 ? -oy : oy;
    const mz = axis === 2 ? -oz : oz;
    let target = -1;
    if (merge) target = findWeldTarget(mx, my, mz);
    mergeMap[i] = target >= 0 ? target : newVertexSlot++;
  }
  const totalVerts = newVertexSlot;
  const vertices = new Float32Array(totalVerts * 3);
  vertices.set(mesh.vertices);
  for (let i = 0; i < vCount; i++) {
    const target = mergeMap[i] ?? i;
    if (target < vCount) continue;
    const o = i * 3;
    const t = target * 3;
    vertices[t] = (axis === 0 ? -1 : 1) * (mesh.vertices[o] ?? 0);
    vertices[t + 1] = (axis === 1 ? -1 : 1) * (mesh.vertices[o + 1] ?? 0);
    vertices[t + 2] = (axis === 2 ? -1 : 1) * (mesh.vertices[o + 2] ?? 0);
  }
  const existingFaceKeys = /* @__PURE__ */ new Set();
  const keyForFace = (verts) => [...verts].sort((a, b) => a - b).join(",");
  for (let f = 0; f < fCount; f++) {
    const start = mesh.faceOffsets[f] ?? 0;
    const end = mesh.faceOffsets[f + 1] ?? start;
    const verts = [];
    for (let k = start; k < end; k++) verts.push(mesh.cornerVertices[k] ?? 0);
    existingFaceKeys.add(keyForFace(verts));
  }
  const keptMirroredFaces = [];
  let mirroredCornerCount = 0;
  for (let f = 0; f < fCount; f++) {
    const start = mesh.faceOffsets[f] ?? 0;
    const end = mesh.faceOffsets[f + 1] ?? start;
    const size = end - start;
    const mirroredVerts = [];
    for (let k = 0; k < size; k++) {
      const v = mesh.cornerVertices[start + k] ?? 0;
      mirroredVerts.push(mergeMap[v] ?? v);
    }
    if (existingFaceKeys.has(keyForFace(mirroredVerts))) continue;
    keptMirroredFaces.push(f);
    mirroredCornerCount += size;
  }
  const totalFaces = fCount + keptMirroredFaces.length;
  const totalCorners = cCount + mirroredCornerCount;
  const faceOffsets = new Uint32Array(totalFaces + 1);
  faceOffsets.set(mesh.faceOffsets);
  for (let i = 0; i < keptMirroredFaces.length; i++) {
    const f = keptMirroredFaces[i] ?? 0;
    const size = (mesh.faceOffsets[f + 1] ?? 0) - (mesh.faceOffsets[f] ?? 0);
    faceOffsets[fCount + i + 1] = (faceOffsets[fCount + i] ?? 0) + size;
  }
  const cornerVertices = new Uint32Array(totalCorners);
  cornerVertices.set(mesh.cornerVertices);
  for (let i = 0; i < keptMirroredFaces.length; i++) {
    const f = keptMirroredFaces[i] ?? 0;
    const start = mesh.faceOffsets[f] ?? 0;
    const end = mesh.faceOffsets[f + 1] ?? start;
    const size = end - start;
    const dst = faceOffsets[fCount + i] ?? 0;
    for (let k = 0; k < size; k++) {
      const srcVert = mesh.cornerVertices[start + (size - 1 - k)] ?? 0;
      cornerVertices[dst + k] = mergeMap[srcVert] ?? srcVert;
    }
  }
  const materialIndices = new Uint32Array(totalFaces);
  materialIndices.set(mesh.materialIndices);
  for (let i = 0; i < keptMirroredFaces.length; i++) {
    materialIndices[fCount + i] = mesh.materialIndices[keptMirroredFaces[i] ?? 0] ?? 0;
  }
  return finalize(mesh, vertices, faceOffsets, cornerVertices, materialIndices);
};
var applyMirror = (mesh, mod) => {
  let m = mesh;
  if (mod.axisX) m = applyMirrorAxis(m, 0, mod.merge, mod.tolerance);
  if (mod.axisY) m = applyMirrorAxis(m, 1, mod.merge, mod.tolerance);
  if (mod.axisZ) m = applyMirrorAxis(m, 2, mod.merge, mod.tolerance);
  return m;
};
var computeBoundingBox = (mesh) => {
  let minX = Infinity, minY = Infinity, minZ = Infinity;
  let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
  for (let i = 0; i < mesh.vertexCount; i++) {
    const x = mesh.vertices[i * 3] ?? 0;
    const y = mesh.vertices[i * 3 + 1] ?? 0;
    const z = mesh.vertices[i * 3 + 2] ?? 0;
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
    if (z < minZ) minZ = z;
    if (z > maxZ) maxZ = z;
  }
  return { size: [maxX - minX, maxY - minY, maxZ - minZ] };
};
var applyArray = (mesh, mod) => {
  if (mod.fitType !== "fixed") return mesh;
  const count = Math.max(1, mod.count);
  if (count === 1) return mesh;
  const bbox = computeBoundingBox(mesh);
  let dx = 0, dy = 0, dz = 0;
  if (mod.useRelativeOffset) {
    dx += mod.relativeOffset[0] * bbox.size[0];
    dy += mod.relativeOffset[1] * bbox.size[1];
    dz += mod.relativeOffset[2] * bbox.size[2];
  }
  if (mod.useConstantOffset) {
    dx += mod.constantOffset[0];
    dy += mod.constantOffset[1];
    dz += mod.constantOffset[2];
  }
  const vCount = mesh.vertexCount;
  const fCount = mesh.faceCount;
  const cCount = mesh.cornerCount;
  const vertices = new Float32Array(vCount * count * 3);
  for (let c = 0; c < count; c++) {
    const tx = dx * c;
    const ty = dy * c;
    const tz = dz * c;
    const dst = c * vCount * 3;
    for (let i = 0; i < vCount; i++) {
      vertices[dst + i * 3] = (mesh.vertices[i * 3] ?? 0) + tx;
      vertices[dst + i * 3 + 1] = (mesh.vertices[i * 3 + 1] ?? 0) + ty;
      vertices[dst + i * 3 + 2] = (mesh.vertices[i * 3 + 2] ?? 0) + tz;
    }
  }
  const faceOffsets = new Uint32Array(fCount * count + 1);
  for (let c = 0; c < count; c++) {
    for (let f = 0; f < fCount; f++) {
      const size = (mesh.faceOffsets[f + 1] ?? 0) - (mesh.faceOffsets[f] ?? 0);
      faceOffsets[c * fCount + f + 1] = (faceOffsets[c * fCount + f] ?? 0) + size;
    }
  }
  const cornerVertices = new Uint32Array(cCount * count);
  for (let c = 0; c < count; c++) {
    for (let f = 0; f < fCount; f++) {
      const start = mesh.faceOffsets[f] ?? 0;
      const end = mesh.faceOffsets[f + 1] ?? start;
      const size = end - start;
      const dst = faceOffsets[c * fCount + f] ?? 0;
      for (let k = 0; k < size; k++) {
        const srcVert = mesh.cornerVertices[start + k] ?? 0;
        cornerVertices[dst + k] = srcVert + c * vCount;
      }
    }
  }
  const materialIndices = new Uint32Array(fCount * count);
  for (let c = 0; c < count; c++) materialIndices.set(mesh.materialIndices, c * fCount);
  return finalize(mesh, vertices, faceOffsets, cornerVertices, materialIndices);
};
var evaluateMesh = (data, object, baseMeshes) => {
  if (!object.dataName) return void 0;
  const meshes = baseMeshes ?? extractMeshes(data);
  let mesh = meshes.find((m) => m.name === object.dataName);
  if (!mesh) return void 0;
  const allMods = extractObjectModifiers(data);
  const mods = allMods.get(object.name) ?? [];
  for (const mod of mods) {
    if (mod.type === "mirror") mesh = applyMirror(mesh, mod);
    else if (mod.type === "array") mesh = applyArray(mesh, mod);
  }
  return mesh;
};
var evaluateAllMeshes = (data) => {
  const objects = extractObjects(data);
  const meshes = extractMeshes(data);
  const out = /* @__PURE__ */ new Map();
  for (const o of objects) {
    const m = evaluateMesh(data, o, meshes);
    if (m) out.set(o.name, m);
  }
  return out;
};
export {
  AREA_SHAPE,
  ATTR_DOMAIN,
  ATTR_TYPE,
  CAMERA_TYPE,
  IDP_TYPE,
  IMAGE_SOURCE,
  LIGHT_TYPE,
  MOD_TYPE,
  OB_TYPE,
  SENSOR_FIT,
  attributeElementSize,
  composeObjectMatrix,
  decodeIDPropertyAt,
  evaluateAllMeshes,
  evaluateMesh,
  extractArmatures,
  extractCameras,
  extractCollections,
  extractImages,
  extractLights,
  extractMaterials,
  extractMeshes,
  extractObjectModifiers,
  extractObjects,
  extractScenes,
  fieldSize,
  mat3Invert,
  mat3TransformDirection,
  mat3Transpose,
  mat4Identity,
  mat4Invert,
  mat4Multiply,
  mat4ToMat3,
  mat4TransformDirection,
  mat4TransformPoint,
  parseBlend,
  parseFieldName,
  readAttributeAsFloats,
  readAttributeAsInt32,
  readAttributeAsUint8,
  readAttributeStorage,
  readCustomProperties,
  readCustomPropertyTypes,
  readMaterialShaderGraph
};
