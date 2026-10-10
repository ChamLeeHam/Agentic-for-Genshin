"""Create a temporary software test fixture; never modifies a user's workbook."""
from pathlib import Path
import re
import zipfile
import xml.etree.ElementTree as ET
from genshin_assistant.features.cards.core import WorkbookFile,Q,NS,column_name

def make_uid_fixture(source,destination):
    book=WorkbookFile(source);part=book.sheets['工作表1']
    root=ET.fromstring(book.parts[part]);data=root.find(Q('sheetData'))
    for row in data:
        number=int(row.attrib['r'])
        if number<2:continue
        row.attrib['r']=str(number+1)
        for cell in row:
            if cell.tag!=Q('c'):continue
            cell.attrib['r']=re.sub(r'\d+$',str(number+1),cell.attrib['r'])
            formula=cell.find(Q('f'))
            if formula is not None and formula.text:
                formula.text=re.sub(r'([A-Z]+)2:([A-Z]+)23',r'\g<1>3:\g<2>24',formula.text)
    uidrow=ET.Element(Q('row'),{'r':'2'})
    for address,value in [('A2','UID'),('B2','000111222'),('C2','110298043')]:
        cell=ET.SubElement(uidrow,Q('c'),{'r':address,'t':'inlineStr','s':'8'})
        ET.SubElement(ET.SubElement(cell,Q('is')),Q('t')).text=value
    data.insert(1,uidrow)
    total=next(c for c in root.iter(Q('c')) if c.attrib['r']=='A25')
    total.attrib['t']='inlineStr'
    for child in list(total):total.remove(child)
    ET.SubElement(ET.SubElement(total,Q('is')),Q('t')).text='种类'
    with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as z:
        for info in book.infos:z.writestr(info,ET.tostring(root,encoding='utf-8',xml_declaration=True) if info.filename==part else book.parts[info.filename])
    return Path(destination)
