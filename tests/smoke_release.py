"""Offline source smoke check. Standard library only; never opens the app's database."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


class ReleaseSmoke(unittest.TestCase):
    def test_vendored_files_match_manifest(self):
        lock = json.loads((ROOT / 'legal/asset-lock.json').read_text(encoding='utf-8'))
        claimed = set()
        for entry in lock:
            if 'integrity' in entry:
                name, value = entry['integrity'].split('-', 1)
                self.assertEqual(name, 'sha512')
                self.assertEqual(len(base64.b64decode(value, validate=True)), 64)
            for relative, record in entry['files'].items():
                path = (ROOT / relative).resolve()
                self.assertTrue(path.is_relative_to(ROOT))
                data = path.read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'], relative)
                if 'bytes' in record:
                    self.assertEqual(len(data), record['bytes'], relative)
                if relative.startswith('workbench/static/lib/'):
                    claimed.add(path)
        actual = {p.resolve() for p in (ROOT / 'workbench/static/lib').rglob('*') if p.is_file()}
        self.assertEqual(actual, claimed)

    def test_own_handout_keeps_answers_separate(self):
        with TemporaryDirectory(prefix='workbench-handout-test-') as tmp:
            directory = Path(tmp)
            sample = directory / 'sample.json'
            sample.write_text(json.dumps({'title': '原创测试', 'questions': [{'kind': 'fill_in_blank', 'prompt': '三排空杯，每排四个，一共几个？', 'answer': '12', 'explanation': '乘法说明专用于教师版'}]}, ensure_ascii=False), encoding='utf-8')
            output = directory / 'out'
            subprocess.run([sys.executable, '-I', '-B', '-c', 'from pathlib import Path;import runpy,sys;p=Path(sys.argv.pop(1));sys.path.insert(0,str(p.parent));runpy.run_path(str(p),run_name="__main__")', str(ROOT / 'handout/build.py'), str(sample), '--out', str(output)], cwd=directory, check=True, capture_output=True, timeout=25)
            self.assertEqual({p.name for p in output.iterdir()}, {'student.docx', 'teacher.docx', 'student.html', 'teacher.html'})
            for role in ('student', 'teacher'):
                with ZipFile(output / f'{role}.docx') as doc:
                    self.assertIsNone(doc.testzip())
                    xml = doc.read('word/document.xml').decode()
                    self.assertIn('三排空杯', xml)
                    self.assertEqual('乘法说明专用于教师版' in xml, role == 'teacher')
                text = (output / f'{role}.html').read_text(encoding='utf-8')
                self.assertIn('三排空杯', text)
                self.assertEqual('乘法说明专用于教师版' in text, role == 'teacher')

    def test_unconfigured_entry_has_no_qr(self):
        context = ('STUDENT_ENTRY_URL', 'MATHBANK_PUBLIC_BASE_URL')
        with TemporaryDirectory(prefix='workbench-entry-test-') as tmp:
            entry = ROOT / 'workbench/mathbank/student_entry.py'
            code = 'import importlib.util,sys;from pathlib import Path;s=importlib.util.spec_from_file_location("release_entry",sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);p=Path("entry.png");assert m.entry_url_or_default()=="";assert m.qr_for(p)==(None,"");assert not p.exists()'
            subprocess.run([sys.executable, '-I', '-B', '-c', code, str(entry)], cwd=tmp, env={k:v for k,v in os.environ.items() if k not in context}, check=True, capture_output=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
