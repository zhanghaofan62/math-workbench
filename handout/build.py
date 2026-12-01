"""Build plain, offline student and teacher handouts from an explicit local lesson."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from layout import estimate_work_lines, expand_choices, plain_name


@dataclass(frozen=True)
class Question:
    question_type: str
    content: str
    answer: str
    explanation: str


def text(value, field, *, limit=4096, optional=False):
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise ValueError(f"invalid text: {field}")
    if any(not (ord(c) in {9, 10, 13} or 32 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF) for c in value):
        raise ValueError(f"invalid character: {field}")
    return value.strip()


def load_lesson(path):
    with path.open('rb') as stream:
        raw = stream.read(512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        raise ValueError('lesson exceeds 512 KiB')
    material = json.loads(raw.decode('utf-8'))
    if not isinstance(material, dict) or set(material) != {'title', 'questions'}:
        raise ValueError('expected title and questions only')
    title = text(material['title'], 'title', limit=100)
    items = material['questions']
    if not isinstance(items, list) or not 1 <= len(items) <= 60:
        raise ValueError('expected 1–60 questions')
    questions = []
    for item in items:
        if not isinstance(item, dict) or not {'kind','prompt','answer'} <= set(item) <= {'kind','prompt','answer','explanation'}:
            raise ValueError('expected kind, prompt, answer and optional explanation')
        kind = item['kind']
        if kind not in ('single_choice','fill_in_blank','detailed_answer'):
            raise ValueError('invalid question kind')
        questions.append(Question(kind, text(item['prompt'],'prompt'), text(item['answer'],'answer'),
                                  text(item.get('explanation', ''),'explanation',optional=True)))
    return title, questions


def paragraphs(title, questions, teacher):
    yield 'h1', plain_name(title) + (' · 教师版' if teacher else ' · 学生版')
    yield 'p', f'共 {len(questions)} 题。'
    for i, q in enumerate(questions, 1):
        yield 'h2', f'第 {i} 题'
        yield 'p', expand_choices(q.content)
        if teacher:
            yield 'p', '答案：' + q.answer
            if q.explanation:
                yield 'p', '解析：' + q.explanation
        else:
            for _ in range(estimate_work_lines(q)):
                yield 'line', ''


def write_html(target, blocks):
    title = html.escape(blocks[0][1]); body = []
    for tag, val in blocks:
        if tag == 'line':
            body.append('<div class="line" aria-hidden="true"></div>')
        else:
            body.append(f'<{tag}>' + html.escape(val) + f'</{tag}>')
    target.write_text('<!doctype html>\n<html lang="zh-CN"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title}</title><style>body{{max-width:48rem;margin:2rem auto;padding:0 1rem;font:1rem/1.65 system-ui,sans-serif;color:#202033}}'
        'p,h1,h2{white-space:pre-wrap;overflow-wrap:anywhere}h2{break-after:avoid;font-size:1.2rem}.line{height:1.5em;border-bottom:1px solid #ccc}'
        '@media print{body{margin:0;max-width:none}}@page{margin:20mm}</style><body><main>'
        + '\n'.join(body) + '</main></body></html>\n', encoding='utf-8')


# Generated from a minimal OOXML paragraph model. No seed document, font, image,
# URL relationship, macro, thumbnail, or author properties are imported.
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
ET.register_namespace('w', W)

def wt(tag):
    return f'{{{W}}}{tag}'


def write_docx(target, blocks):
    doc = ET.Element(wt('document')); body = ET.SubElement(doc, wt('body'))
    for role, value in blocks:
        p = ET.SubElement(body, wt('p')); run = ET.SubElement(p, wt('r'))
        if role in ('h1','h2'):
            props = ET.SubElement(run, wt('rPr')); ET.SubElement(props, wt('b'))
            ET.SubElement(props, wt('sz'), {wt('val'): '36' if role == 'h1' else '28'})
        for i, line in enumerate(re.split(r'\r\n|[\r\n]', value if role != 'line' else '________________________________')):
            if i: ET.SubElement(run, wt('br'))
            ET.SubElement(run, wt('t'), {'{http://www.w3.org/XML/1998/namespace}space':'preserve'}).text = line
    sect = ET.SubElement(body, wt('sectPr'))
    ET.SubElement(sect, wt('pgSz'), {wt('w'):'11906', wt('h'):'16838'})
    ET.SubElement(sect, wt('pgMar'), {wt(i):str(v) for i, v in [('top',1134),('bottom',1134),('left',1134),('right',1134),('header',0),('footer',0),('gutter',0)]})
    with ZipFile(target, 'x', compression=ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml', ET.tostring(doc, encoding='utf-8', xml_declaration=True))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('lesson', type=Path, help='explicit UTF-8 JSON lesson')
    p.add_argument('--out', type=Path, required=True, help='new directory; must not exist')
    p.add_argument('--styled', action='store_true', help='apply the original Word layout engine (requires python-docx)')
    args = p.parse_args()
    try:
        if args.styled:
            from docx import Document
            from src.handout import theme
            style_config = json.loads(Path(__file__).with_name('theme.json').read_text(encoding='utf-8'))
        title, qs = load_lesson(args.lesson)
        args.out.mkdir(mode=0o700, exist_ok=False)
        for name, teacher in (('student',False),('teacher',True)):
            blocks = list(paragraphs(title, qs, teacher))
            write_html(args.out/(name+'.html'), blocks)
            target = args.out/(name+'.docx')
            write_docx(target, blocks)
            if args.styled:
                doc = Document(target)
                # Our basic document has no inherited proprietary template or styles.
                for label in ('Normal','Title','Subtitle','Heading 1','Heading 2','Heading 3'):
                    if label not in doc.styles:
                        style = doc.styles.add_style(label, 1)
                        if label != 'Normal': style.base_style = doc.styles['Normal']
                for para, (role, value) in zip(doc.paragraphs, blocks):
                    if role == 'h1': para.style = 'Title'
                    if role == 'h2': para.style = 'Heading 2'
                theme.build(style_config, str(target), doc=doc)
    except (ValueError, OSError, ImportError, RecursionError) as exc:
        p.exit(2, f'handout: {exc}\n')


if __name__ == '__main__':
    main()
