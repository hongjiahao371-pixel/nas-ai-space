#!/usr/bin/env python3
"""Verify packaged native layout tools using generated two-page IDML data."""
import argparse
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile


def make_idml(path, pages=2):
    ns = 'http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging'
    items = {
        'mimetype': 'application/vnd.adobe.indesign-idml-package',
        'designmap.xml': f'<Document xmlns:idPkg="{ns}" DOMVersion="8.0"><idPkg:Graphic src="Resources/Graphic.xml"/><idPkg:Preferences src="Resources/Preferences.xml"/><idPkg:Styles src="Resources/Styles.xml"/><idPkg:Spread src="Spreads/p1.xml"/><idPkg:Spread src="Spreads/p2.xml"/></Document>',
        'Resources/Preferences.xml': f'<idPkg:Preferences xmlns:idPkg="{ns}"><DocumentPreference PageWidth="600" PageHeight="800" FacingPages="false"/></idPkg:Preferences>',
        'Resources/Graphic.xml': f'<idPkg:Graphic xmlns:idPkg="{ns}"><Color Self="Color/Red" Model="Process" Space="RGB" ColorValue="255 0 0"/><Color Self="Color/Blue" Model="Process" Space="RGB" ColorValue="0 0 255"/><Swatch Self="Swatch/None" Name="$ID/None"/></idPkg:Graphic>',
        'Resources/Styles.xml': f'<idPkg:Styles xmlns:idPkg="{ns}"><RootObjectStyleGroup Self="os"><ObjectStyle Self="ObjectStyle/None" Name="$ID/[None]"/></RootObjectStyleGroup></idPkg:Styles>',
    }
    items['designmap.xml'] = items['designmap.xml'].replace(
        '<idPkg:Spread src="Spreads/p1.xml"/><idPkg:Spread src="Spreads/p2.xml"/>',
        ''.join(f'<idPkg:Spread src="Spreads/p{n}.xml"/>' for n in range(1, pages + 1)))
    for page in range(1, pages + 1):
        color = 'Red' if page % 2 else 'Blue'
        points=''.join(f'<PathPointType Anchor="{x} {y}" LeftDirection="{x} {y}" RightDirection="{x} {y}"/>' for x,y in [(0,0),(0,200),(300,200),(300,0)])
        items[f'Spreads/p{page}.xml']=f'<idPkg:Spread xmlns:idPkg="{ns}"><Spread Self="s{page}" PageCount="1"><Page Self="p{page}" Name="{page}" GeometricBounds="0 0 800 600" ItemTransform="1 0 0 1 0 0"/><Rectangle Self="r{page}" ItemTransform="1 0 0 1 80 100" FillColor="Color/{color}" StrokeColor="Swatch/None" StrokeWeight="0" ContentType="GraphicType"><Properties><PathGeometry><GeometryPathType PathOpen="false"><PathPointArray>{points}</PathPointArray></GeometryPathType></PathGeometry></Properties></Rectangle></Spread></idPkg:Spread>'
    from PIL import Image
    image = io.BytesIO(); Image.new('RGB',(64,64),'#00cc66').save(image,format='PNG')
    corners = ''.join(f'<PathPointType Anchor="{x} {y}" LeftDirection="{x} {y}" RightDirection="{x} {y}"/>' for x,y in [(0,0),(0,64),(64,64),(64,0)])
    embedded = f'<Rectangle Self="embedded" ContentType="GraphicType" ItemTransform="1 0 0 1 450 100" StrokeWeight="0"><Properties><PathGeometry><GeometryPathType PathOpen="false"><PathPointArray>{corners}</PathPointArray></GeometryPathType></PathGeometry></Properties><Image Self="image" ImageTypeName="PNG" ItemTransform="1 0 0 1 0 0"><Properties><Contents>{base64.b64encode(image.getvalue()).decode()}</Contents></Properties></Image></Rectangle>'
    items['Spreads/p1.xml'] = items['Spreads/p1.xml'].replace('</Spread>',embedded+'</Spread>')
    with ZipFile(path,'w') as z:
        for name,value in items.items():z.writestr(name,value)


def main():
    p=argparse.ArgumentParser();p.add_argument('--app-root',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);args=p.parse_args()
    sys.path.insert(0,str(args.app_root))
    from app.services.design_documents import render_design_pdf
    from pypdf import PdfReader
    from PIL import Image
    args.evidence.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='design-runtime-') as directory:
        root=Path(directory);source=root/'pages.idml';make_idml(source);original=source.read_bytes()
        result=render_design_pdf(source,root/'result.pdf');pdf=PdfReader(result)
        assert len(pdf.pages)==2
        assert len(pdf.pages[0].images)>=1, 'Embedded image was lost'
        assert all(tuple(map(round,(page.mediabox.width,page.mediabox.height)))==(600,800) for page in pdf.pages)
        subprocess.run(['pdftoppm','-scale-to','800','-png',str(result),str(root/'page')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=30)
        pixels=[]
        for number,channel in [(1,0),(2,2)]:
            image=Image.open(root/f'page-{number}.png').convert('RGB')
            matched=[(x,y) for y in range(image.height) for x in range(image.width) if image.getpixel((x,y))[channel]>180 and sum(image.getpixel((x,y)))-image.getpixel((x,y))[channel]<100]
            assert len(matched)>40000,(number,len(matched))
            bounds=(min(x for x,y in matched),min(y for x,y in matched),max(x for x,y in matched),max(y for x,y in matched))
            assert all(abs(a-b)<=2 for a,b in zip(bounds,(80,100,379,299))),bounds
            pixels.append({'page':number,'color_pixels':len(matched),'bounds':bounds})
            shutil.copyfile(root/f'page-{number}.png',args.evidence/f'page-{number}.png')
        assert source.read_bytes()==original
        shutil.copyfile(result,args.evidence/'pages.pdf')
        # Native binary must really run on this architecture and reject invalid data.
        invalid=root/'invalid.indd';invalid.write_bytes(b'not an InDesign document')
        decoder=subprocess.run(['nas-ai-indd','convert',str(invalid),str(root/'invalid.idml')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        assert decoder.returncode!=0
        try:
            render_design_pdf(invalid,root/'invalid.pdf')
            raise AssertionError('Invalid INDD was accepted')
        except ValueError:
            assert not (root/'invalid.pdf').exists()
        report={'ok':True,'idml_pages':2,'raster_checks':pixels,'original_unchanged':True,'indd_invalid_rejected':True,'scope':'native generated IDML and converter execution; real INDD/CDR evidence is recorded separately'}
        (args.evidence/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        for path in args.evidence.iterdir():path.chmod(0o644)
        print(json.dumps(report))

if __name__=='__main__':main()
