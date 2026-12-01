"""Subset of the handout CLI: explicit local exports; never queries a lesson database."""
import argparse
from datetime import date
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile

from . import export


def pdf(folder, kind):
    """Print only text extracted from our own basic Word export; no Office renderer."""
    docx = folder / (kind + '.docx'); dest = folder / (kind + '.pdf')
    if docx.is_symlink() or not docx.is_file() or docx.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('expected locally generated basic DOCX')
    if dest.exists() or dest.is_symlink(): raise ValueError('PDF already exists; choose a fresh directory')
    with ZipFile(docx) as z:
        if sorted(z.namelist()) != ['[Content_Types].xml','_rels/.rels','word/document.xml'] or sum(i.file_size for i in z.infolist()) > 8*1024*1024:
            raise ValueError('only the basic CLI DOCX in this output directory is supported')
        # Rebuild from paragraph text only, never hand a supplied package or a
        # relationship to the converter. Keep heading/blank-line roles from our CLI.
        from xml.etree import ElementTree as ET
        from build import wt, write_html, text
        root = ET.fromstring(z.read('word/document.xml')); blocks = []
        for para in root.findall('./' + wt('body') + '/' + wt('p')):
            val = ''.join((n.text or '') if n.tag == wt('t') else '\n' for n in para.iter() if n.tag in (wt('t'), wt('br')))
            size = para.find('./' + '/'.join(map(wt, ('r','rPr','sz')))); sz = None if size is None else size.get(wt('val'))
            if len(blocks) > 1500: raise ValueError('too many paragraphs')
            blocks.append(('h1' if sz == '36' else 'h2' if sz == '28' else 'p', text(val, 'paragraph', limit=16384, optional=True)))
        if not blocks: raise ValueError('no text paragraphs')
    try:
        from playwright.sync_api import sync_playwright, Error as BrowserError
    except ImportError:
        raise ValueError('install Playwright + Chromium yourself, or print the HTML manually') from None
    with tempfile.TemporaryDirectory() as tmp:
        safe = Path(tmp)/'lesson.html'; write_html(safe, blocks)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(); ctx = browser.new_context(offline=True,java_script_enabled=False, service_workers='block')
                ctx.route('**/*', lambda r: r.abort()); page = ctx.new_page(); page.set_content(safe.read_text(encoding='utf-8'))
                result = page.pdf(format='A4', prefer_css_page_size=True); browser.close()
        except BrowserError:
            raise ValueError('local Chromium failed; install the matching browser or print the HTML manually') from None
        if not result.startswith(b'%PDF-'): raise ValueError('PDF conversion failed')
        with dest.open('xb') as file: file.write(result)
    print('pdf='+str(dest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pdf'); p.add_argument('--dir',required=True,type=Path); p.add_argument('--kind', choices=tuple(export.KIND_LABELS), default='student')
    p = sub.add_parser('export'); p.add_argument('--dir',required=True,type=Path)
    p.add_argument('--kind', choices=tuple(export.KIND_LABELS)); p.add_argument('--format',choices=tuple(export.FORMAT_LABELS),default='pdf')
    for field in ('student','grade','title','date'): p.add_argument('--'+field, default='')
    p.add_argument('--out', type=Path)
    a=parser.parse_args()
    try:
        if a.cmd=='pdf': return pdf(a.dir, a.kind)
        if not a.dir.is_dir(): raise ValueError('output directory not found')
        who, day = a.student or '学生', a.date or date.today().isoformat()
        if a.kind:
            meta=export.describe(a.dir,who,a.grade,a.title,day); src=meta['files'][a.kind].get(a.format)
            if not src: raise ValueError('format not present; export does not generate new formats')
            target = a.out or a.dir / (meta['stem']+'（'+export.KIND_LABELS[a.kind]+'）.'+a.format)
            if target.is_dir(): target=target/Path(src).name
            with open(src,'rb') as inp, target.open('xb') as out: shutil.copyfileobj(inp,out)
            print(target)
        else:
            path, _ = export.write_package(a.dir, a.out or a.dir, who, a.grade, a.title, day); print(path)
    except (ValueError,OSError,BadZipFile,subprocess.SubprocessError) as e: parser.exit(2, f'handout: {e}\n')


if __name__=='__main__': main()
