"""One raster layout shared by browser preview and TSPL output."""
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
import math
import textwrap
import reportlab
from PIL import Image, ImageDraw, ImageFont

@dataclass(frozen=True)
class Profile:
    width_mm: float = 37
    length_mm: float = 30
    dpi: int = 203
    speed: float = 2
    density: int = 8
    cutter: bool = False

    def __post_init__(self):
        for value in (self.width_mm,self.length_mm,self.speed,self.density,self.dpi):
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
                raise ValueError('Printer dimensions/settings must be finite numbers')
        if not 30 <= self.width_mm <= 100 or not 30 <= self.length_mm <= 150:
            raise ValueError('Supported label area: width 30-100 mm, length 30-150 mm')
        if self.dpi not in (203,300) or not 1 <= self.speed <= 6 or not 0 <= self.density <= 15 or int(self.density)!=self.density:
            raise ValueError('Use 203/300 dpi, speed 1-6 ips, density integer 0-15')
        if not isinstance(self.cutter,bool):
            raise ValueError('cutter must be a boolean')

    def dict(self):
        return asdict(self)


def render(label, profile):
    px=lambda mm: round(mm*profile.dpi/25.4)
    width,height=px(profile.width_mm),px(profile.length_mm)
    image=Image.new('1',(width,height),1)
    draw=ImageDraw.Draw(image)
    fontfile=Path(reportlab.__file__).parent/'fonts'/'Vera.ttf'
    def text(value,y,size):
        font=ImageFont.truetype(str(fontfile),px(size))
        while draw.textbbox((0,0),value,font=font)[2] > width-px(4) and font.size>8:
            font=ImageFont.truetype(str(fontfile),font.size-1)
        draw.text((px(2),px(y)),value,font=font,fill=0)
    text('Fresh Threads',2,3.2)
    text(f"Invoice {label['bill_id']}",7,2.8)
    text(f"Bill {label['sequence']:02d}/{label['total']:02d}",11,3)
    text(f"Item {label['item_sequence']:02d}/{label['item_total']:02d}",15,2.8)
    # The current catalog combines garment and operation in service_name; retain it verbatim.
    words=' '.join(label['service'].split())
    rows=textwrap.wrap(words,width=max(18,int((profile.width_mm-4)/1.3))) or ['Garment']
    if len(rows)>3:
        rows=rows[:3]; rows[-1]=rows[-1][:-3]+'...'
    for index,row in enumerate(rows):
        text(row,20+index*2.4,2.1)
    return image


def png(label,profile):
    stream=BytesIO(); render(label,profile).save(stream,format='PNG'); return stream.getvalue()


def tspl(labels,profile):
    header=(f'SIZE {profile.width_mm:g} mm,{profile.length_mm:g} mm\r\n'
            f'GAP 0 mm,0 mm\r\nSPEED {profile.speed:g}\r\nDENSITY {profile.density:g}\r\n'
            'DIRECTION 1\r\nREFERENCE 0,0\r\nSET RIBBON ON\r\nSET PEEL OFF\r\nSET TEAR OFF\r\n'
            f'SET CUTTER {"1" if profile.cutter else "OFF"}\r\n').encode('ascii')
    chunks=[header]
    for label in labels:
        image=render(label,profile)
        # TSPL 0=white, 1=black. Pillow mode 1 uses the opposite polarity.
        width_bytes=(image.width+7)//8
        padded=Image.new('1',(width_bytes*8,image.height),1); padded.paste(image,(0,0))
        bitmap=bytes(byte^255 for byte in padded.tobytes())
        chunks.extend([f'CLS\r\nBITMAP 0,0,{width_bytes},{image.height},0,'.encode('ascii'),bitmap,b'\r\nPRINT 1,1\r\n'])
    return b''.join(chunks)


def a4_pdf(labels,profile):
    """Actual-size paper proof; never submits or acknowledges a fabric job."""
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    output=BytesIO()
    pdf=Canvas(output,pagesize=A4)
    pdf.setTitle('Fresh Threads - A4 tag test')
    page_w,page_h=A4
    w,h=profile.width_mm*mm,profile.length_mm*mm
    gap=3*mm; margin=12*mm; top=22*mm; bottom=10*mm
    columns=int((page_w-2*margin+gap)//(w+gap))
    rows=int((page_h-top-bottom+gap)//(h+gap))
    if not columns or not rows:
        raise ValueError('Tag profile does not fit on A4')
    capacity=columns*rows
    count=len(labels)
    for start in range(0,count,capacity):
        pdf.setFont('Helvetica-Bold',12)
        pdf.drawString(margin,page_h-12*mm,'Fresh Threads - paper tag test')
        pdf.setFont('Helvetica',8)
        pdf.drawString(margin,page_h-18*mm,f'{profile.width_mm:g} x {profile.length_mm:g} mm tags | Print A4 at 100% / Actual size. Disable Fit to page.')
        for index,label in enumerate(labels[start:start+capacity]):
            col,row=index%columns,index//columns
            x=(page_w-(columns*w+(columns-1)*gap))/2+col*(w+gap); y=page_h-top-row*(h+gap)-h
            pdf.drawImage(ImageReader(render(label,profile)),x,y,width=w,height=h)
            pdf.setStrokeColorRGB(.65,.65,.65);pdf.setLineWidth(.25)
            pdf.rect(x,y,w,h)
        pdf.setFont('Helvetica',8)
        pdf.setFillColorRGB(0,0,0)
        pdf.drawString(margin,8*mm,f'Tags {start+1}-{min(start+capacity,count)} of {count} | Paper proof only; no fabric print status changed.')
        pdf.showPage()
    pdf.save()
    return output.getvalue()
