"""Small generated files for repeatable browser preview acceptance."""
from pathlib import Path
import struct,zipfile,subprocess
from PIL import Image
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection,TTFont

def make_fixtures(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    verts=[(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]
    faces=[(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),(2,3,7),(2,7,6),(0,4,7),(0,7,3),(1,2,6),(1,6,5)]
    header='ply\nformat {fmt} 1.0\nelement vertex 8\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\n{faces}end_header\n'
    for binary in [False,True]:
     for mesh in [False,True]:
      h=header.format(fmt='binary_little_endian' if binary else 'ascii',faces='element face 12\nproperty list uchar int vertex_indices\n' if mesh else '')
      data=h.encode()
      for i,v in enumerate(verts): data+=struct.pack('<fffBBB',*v,255 if i%2 else 50,160,80) if binary else (' '.join(map(str,(*v,255 if i%2 else 50,160,80)))+'\n').encode()
      if mesh:
       for face in faces:data+=struct.pack('<Biii',3,*face) if binary else ('3 '+' '.join(map(str,face))+'\n').encode()
      (root/f"{'binary' if binary else 'ascii'}-{'mesh' if mesh else 'points'}.ply").write_bytes(data)
    (root/'points.xyz').write_text('\n'.join(' '.join(map(str,(*v,255,80,30))) for v in verts))
    pcd='VERSION .7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 8\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS 8\nDATA '
    (root/'ascii.pcd').write_text(pcd+'ascii\n'+'\n'.join(' '.join(map(str,v)) for v in verts))
    (root/'binary.pcd').write_bytes((pcd+'binary\n').encode()+b''.join(struct.pack('<fff',*v) for v in verts))
    raw=b''.join(struct.pack('<f',v[axis]) for axis in range(3) for v in verts)
    compressed=b''.join(bytes([len(raw[i:i+32])-1])+raw[i:i+32] for i in range(0,len(raw),32))
    (root/'compressed.pcd').write_bytes((pcd+'binary_compressed\n').encode()+struct.pack('<II',len(compressed),len(raw))+compressed)
    (root/'cube.vtk').write_text('# vtk DataFile Version 3.0\nQA cube\nASCII\nDATASET POLYDATA\nPOINTS 8 float\n'+'\n'.join(' '.join(map(str,v)) for v in verts)+'\nPOLYGONS 12 48\n'+'\n'.join('3 '+' '.join(map(str,f)) for f in faces))
    (root/'cube.vtp').write_text('<VTKFile type="PolyData" version="0.1" byte_order="LittleEndian"><PolyData><Piece NumberOfPoints="8" NumberOfPolys="12"><Points><DataArray type="Float32" NumberOfComponents="3" format="ascii">'+' '.join(str(x) for v in verts for x in v)+'</DataArray></Points><Polys><DataArray type="Int32" Name="connectivity" format="ascii">'+' '.join(str(x) for v in faces for x in v)+'</DataArray><DataArray type="Int32" Name="offsets" format="ascii">'+' '.join(str(x) for x in range(3,37,3))+'</DataArray></Polys></Piece></PolyData></VTKFile>')
    amf='<amf unit="millimeter"><object id="0"><mesh><vertices>'+''.join('<vertex><coordinates>'+''.join(f'<{k}>{x}</{k}>' for k,x in zip('xyz',v))+'</coordinates></vertex>' for v in verts)+'</vertices><volume>'+''.join('<triangle>'+''.join(f'<v{i+1}>{x}</v{i+1}>' for i,x in enumerate(f))+'</triangle>' for f in faces)+'</volume></mesh></object></amf>'
    (root/'cube.amf').write_text(amf)
    with zipfile.ZipFile(root/'compressed.amf','w',zipfile.ZIP_DEFLATED) as z:z.writestr('cube.amf',amf)
    (root/'materials.mtl').write_text('newmtl Warm\nKd 1 .1 .05\nNs 40\nnewmtl Cool\nKd .05 .3 1\nNs 80\n')
    (root/'cube.dae').write_text('''<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1"><asset><unit meter="1"/><up_axis>Y_UP</up_axis></asset><library_geometries><geometry id="cube"><mesh><source id="positions"><float_array id="positions-array" count="24">'''+ ' '.join(str(x) for v in verts for x in v)+'''</float_array><technique_common><accessor source="#positions-array" count="8" stride="3"><param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source><vertices id="vertices"><input semantic="POSITION" source="#positions"/></vertices><triangles count="12"><input semantic="VERTEX" source="#vertices" offset="0"/><p>'''+ ' '.join(str(x) for v in faces for x in v)+'''</p></triangles></mesh></geometry></library_geometries><library_visual_scenes><visual_scene id="Scene"><node id="Cube"><instance_geometry url="#cube"/></node></visual_scene></library_visual_scenes><scene><instance_visual_scene url="#Scene"/></scene></COLLADA>''')
    usda='#usda 1.0\ndef Xform "Root"\n{\n def Mesh "Cube"\n {\n  int[] faceVertexCounts = ['+', '.join('3' for f in faces)+']\n  int[] faceVertexIndices = ['+', '.join(str(x) for f in faces for x in f)+']\n  point3f[] points = ['+', '.join('('+', '.join(str(x) for x in v)+')' for v in verts)+']\n }\n}\n'
    (root/'cube.usda').write_text(usda);(root/'cube.usd').write_text(usda)
    with zipfile.ZipFile(root/'cube.usdz','w') as z:z.writestr('cube.usda',usda)
    (root/'unsupported.usd').write_bytes(b'PXR-USDC'+bytes(128))
    (root/'invalid.ply').write_text('ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\nnan 0 0\n')
    for fmt,ext in [('TIFF','tif'),('JPEG2000','jp2'),('ICO','ico'),('ICNS','icns'),('PNG','apng'),('JPEG','jpe')]:
     Image.new('RGB',(256,256),'#4499dd').save(root/('image.'+ext),format=fmt)
    for version,color in enumerate(['#4499dd','#dd9944'],1):Image.new('RGB',(320,240),color).save(root/f'image-{version}.png')
    b=FontBuilder(1000,isTTF=True);b.setupGlyphOrder(['.notdef','A']);b.setupCharacterMap({65:'A'});glyphs={}
    for name in ['.notdef','A']:
     pen=TTGlyphPen(None);pen.moveTo((0,0));pen.lineTo((250,700));pen.lineTo((500,0));pen.closePath();glyphs[name]=pen.glyph()
    b.setupGlyf(glyphs);b.setupHorizontalMetrics({g:(600,0) for g in glyphs});b.setupHorizontalHeader(ascent=800,descent=-200);b.setupNameTable({'familyName':'QA Preview','styleName':'Regular','uniqueFontIdentifier':'QAPreview','fullName':'QA Preview','psName':'QA-Preview'});b.setupOS2(sTypoAscender=800,sTypoDescender=-200,usWinAscent=800,usWinDescent=200);b.setupPost();b.save(root/'font.ttf')
    c=TTCollection();c.fonts=[TTFont(root/'font.ttf'),TTFont(root/'font.ttf')];c.save(root/'font.ttc')
    for i,duration in enumerate([5,7,9],1):
     subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'testsrc2=size=320x180:rate={25 if i!=2 else "30000/1001"}','-f','lavfi','-i',f'sine=frequency={300+i*100}:sample_rate=48000','-t',str(duration),'-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(root/f'video-{i}.mp4')],check=True)
    return sorted(root.iterdir())
