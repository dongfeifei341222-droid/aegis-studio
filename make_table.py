from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from pathlib import Path

out = Path(r'C:\Users\win\Documents\ChatGPT\工业设计软件\调查问卷结果表格.docx')
data = [
(1,'你了解国谊赛吗？',['非常了解\n28%','了解\n20%','基本了解\n21%','不了解\n14%','完全没听过\n16%']),
(2,'您觉得国谊赛的品牌形象怎么样？',['印象深刻\n6%','符合赛事\n12%','印象模糊\n23%','不记得\n29%','非常混乱\n30%']),
(3,'国谊赛社交、公益属性是否突出，您觉得？',['非常突出\n7%','突出\n18%','一般\n20%','不突出\n20%','非常不突出\n36%']),
(4,'国谊赛赛事竞争性如何？',['非常强\n21%','强\n17%','一般\n20%','弱\n21%','非常弱\n21%']),
(5,'您觉得企业代表群体参加国谊赛合理吗？',['非常合理\n66%','合理\n21%','一般\n12%','不合理\n2%','非常不合理\n0%']),
(6,'您觉得亲友团参加国谊赛合理吗？',['非常合理\n52%','合理\n20%','一般\n20%','不合理\n7%','非常不合理\n1%']),
(7,'对于“国谊赛”性价比，您觉得？',['非常高\n15%','比较高\n23%','一般\n21%','不高\n20%','很低\n22%']),
(8,'您觉得“国谊赛”的赛事设计合理吗？',['非常合理\n21%','合理\n25%','一般\n35%','不合理\n7%','非常不合理\n12%']),
(9,'您对“国谊赛”的赛事服务满意吗？',['非常满意\n36%','满意\n33%','一般\n23%','不满意\n4%','非常不满意\n4%']),
(10,'您觉得“国谊赛”的宣传策略怎么样？',['非常好\n0%','比较好\n6%','一般\n25%','差\n21%','非常差\n48%']),
(11,'您觉得“国谊赛”的定价设计合理吗？',['非常合理\n21%','合理\n18%','一般\n35%','不合理\n25%','非常不合理\n1%']),
(12,'您觉得“国谊赛”的价格组成合理吗？',['非常合理\n16%','合理\n17%','一般\n31%','不合理\n20%','非常不合理\n17%']),
(13,'您觉得“国谊赛”在价格促销方面怎么样？',['活动多力度大\n9%','活动多力度小\n7%','总体一般\n21%','活动少力度大\n33%','活动小力度小\n30%']),
]
def sh(cell, fill):
    tcPr=cell._tc.get_or_add_tcPr(); e=tcPr.find(qn('w:shd'))
    if e is None: e=OxmlElement('w:shd'); tcPr.append(e)
    e.set(qn('w:fill'),fill)
def margins(cell, top=90, start=100, bottom=90, end=100):
    tcPr=cell._tc.get_or_add_tcPr(); m=tcPr.first_child_found_in('w:tcMar')
    if m is None: m=OxmlElement('w:tcMar'); tcPr.append(m)
    for n,v in [('top',top),('start',start),('bottom',bottom),('end',end)]:
        e=m.find(qn('w:'+n))
        if e is None: e=OxmlElement('w:'+n); m.append(e)
        e.set(qn('w:w'),str(v)); e.set(qn('w:type'),'dxa')
def borders(cell,color='D9D9D9',size='6'):
    tcPr=cell._tc.get_or_add_tcPr(); b=tcPr.first_child_found_in('w:tcBorders')
    if b is None: b=OxmlElement('w:tcBorders'); tcPr.append(b)
    for n in ('top','left','bottom','right','insideH','insideV'):
        e=b.find(qn('w:'+n))
        if e is None: e=OxmlElement('w:'+n); b.append(e)
        e.set(qn('w:val'),'single'); e.set(qn('w:sz'),size); e.set(qn('w:space'),'0'); e.set(qn('w:color'),color)
def repeat_header(row):
    trPr=row._tr.get_or_add_trPr(); e=OxmlElement('w:tblHeader'); e.set(qn('w:val'),'true'); trPr.append(e)
def cant_split(row):
    trPr=row._tr.get_or_add_trPr(); trPr.append(OxmlElement('w:cantSplit'))

doc=Document(); sec=doc.sections[0]; sec.orientation=WD_ORIENT.LANDSCAPE; sec.page_width,sec.page_height=sec.page_height,sec.page_width; sec.top_margin=Inches(.45); sec.bottom_margin=Inches(.45); sec.left_margin=Inches(.45); sec.right_margin=Inches(.45)
normal=doc.styles['Normal']; normal.font.name='SimSun'; normal._element.rPr.rFonts.set(qn('w:eastAsia'),'宋体'); normal.font.size=Pt(9)
p=doc.add_paragraph(); p.alignment=WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_after=Pt(1); r=p.add_run('4.1 调查问卷结果'); r.font.name='SimHei'; r._element.rPr.rFonts.set(qn('w:eastAsia'),'黑体'); r.font.size=Pt(18); r.font.bold=True; r.font.color.rgb=RGBColor(0,0,0)
p=doc.add_paragraph(); p.alignment=WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_after=Pt(7); r=p.add_run('Table 4.1 Questionnaire results'); r.font.name='Times New Roman'; r.font.size=Pt(11); r.font.color.rgb=RGBColor(80,80,80)
t=doc.add_table(rows=1, cols=7); t.alignment=WD_TABLE_ALIGNMENT.CENTER; t.autofit=False
widths=[.42,2.95,1.25,1.25,1.25,1.25,1.35]; headers=['序号','名称','非常了解','了解','基本了解','不了解','完全没听过']
for c,txt,w in zip(t.rows[0].cells,headers,widths):
    c.width=Inches(w); c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER; sh(c,'EAF2F8'); margins(c); borders(c); p=c.paragraphs[0]; p.alignment=WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_after=Pt(0); p.paragraph_format.line_spacing=1; r=p.add_run(txt); r.font.name='SimHei'; r._element.rPr.rFonts.set(qn('w:eastAsia'),'黑体'); r.font.size=Pt(9); r.font.bold=True
repeat_header(t.rows[0]); cant_split(t.rows[0])
for idx,q,opts in data:
    row=t.add_row(); cant_split(row)
    for j,(c,txt,w) in enumerate(zip(row.cells,[str(idx),q]+opts,widths)):
        c.width=Inches(w); c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER; margins(c); borders(c)
        if idx%2==0: sh(c,'F7F9FB')
        p=c.paragraphs[0]; p.alignment=WD_ALIGN_PARAGRAPH.LEFT if j==1 else WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_after=Pt(0); p.paragraph_format.line_spacing=1
        for k,line in enumerate(txt.split('\n')):
            r=p.add_run(line); r.font.name='SimSun'; r._element.rPr.rFonts.set(qn('w:eastAsia'),'宋体'); r.font.size=Pt(8.5 if j!=1 else 9)
            if k < len(txt.split('\n'))-1: r.add_break()
doc.save(out); print(out)
