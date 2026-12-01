"""出题包草稿及编辑逻辑。独立私有草稿库；不改 Question/学生/游戏。"""
from __future__ import annotations
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from mathbank.paths import SYSTEM_GENERATED_DIR

STORE = SYSTEM_GENERATED_DIR / 'pack_studio' / 'drafts.sqlite3'
LEVELS = {'any', *(f'level_{i}' for i in range(1, 6))}


class Conflict(ValueError):
    pass


def text(v, n):
    if not isinstance(v, str) or len(v.strip()) > n:
        raise ValueError(f'文本无效或超过 {n} 字')
    return v.strip()


def config(raw, catalog):
    title = text(raw.get('title', ''), 100)
    node = text(raw.get('node_id', ''), 100)
    req = text(raw.get('requirement', ''), 1000)
    path = next((row['path'] for row in catalog if row['id'] == node), '') if node else ''
    if node and not path:
        raise ValueError('学科网节点无效或不在可用大纲中')
    if not (node or req):
        raise ValueError('请至少选择一个学科网节点，或填写你的出题要求')
    versions = raw.get('versions')
    if not isinstance(versions, list) or not 1 <= len(versions) <= 4:
        raise ValueError('每次可出 1–4 个版本')
    plan = []
    for i, v in enumerate(versions, 1):
        if not isinstance(v, dict):
            raise ValueError('版本配置格式不正确')
        name, count, diff = text(v.get('name',''), 32), v.get('count'), v.get('difficulty','any')
        if type(count) is not int or not 1 <= count <= 60 or diff not in tuple(LEVELS):
            raise ValueError('每版请选 1–60 题和有效的难度')
        plan.append({'name':name or f'版本 {i}', 'count':count, 'difficulty':diff})
    if sum(v['count'] for v in plan) > 100:
        raise ValueError('各版本合计最多请求 100 题')
    game = raw.get('game_only', True)
    if not isinstance(game,bool):
        raise ValueError('请选择有效的题型范围')
    return {'title':title or (path.split(' / ')[-1] if path else req[:35]), 'node_id':node,
            'node_path':path, 'requirement':req,'game_only':game,'versions':plan}


def new(conf):
    return {'id':uuid.uuid4().hex,'title':conf['title'],'revision':1,'created_at':stamp(),
            'updated_at':stamp(),'status':'searching','error':'','config':conf,'items':[],
            'versions':[dict(v,ids=[]) for v in conf['versions']],'stats':{}}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@contextmanager
def connection():
    STORE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db=sqlite3.connect(str(STORE), timeout=8)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY,title TEXT NOT NULL,status TEXT NOT NULL,updated TEXT NOT NULL,rev INTEGER NOT NULL,doc TEXT NOT NULL)')
        with db:
            yield db
    finally:
        db.close()


def save(doc, *, first=False):
    with connection() as c:
        prev=doc['revision']; doc['revision']=prev if first else prev+1; doc['updated_at']=stamp()
        fields=(doc['title'],doc['status'],doc['updated_at'],doc['revision'],json.dumps(doc,ensure_ascii=False,separators=(',',':')),doc['id'])
        if first:
            c.execute('INSERT INTO drafts(title,status,updated,rev,doc,id) VALUES(?,?,?,?,?,?)',fields)
        elif c.execute('UPDATE drafts SET title=?,status=?,updated=?,rev=?,doc=? WHERE id=? AND rev=?',(*fields,prev)).rowcount!=1:
            raise Conflict('草稿已在另一窗口更新，请刷新后再操作。')
    return doc


def load(key):
    with connection() as c:
        row=c.execute('SELECT doc FROM drafts WHERE id=?',(key,)).fetchone()
    if not row: raise KeyError(key)
    return json.loads(row[0])


def recent():
    with connection() as c:
        rows=c.execute('SELECT id,title,status,updated FROM drafts ORDER BY updated DESC,rowid DESC LIMIT 80').fetchall()
    return [dict(zip(('id','title','status','updated_at'),r)) for r in rows]


def fingerprint(q):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC',q['content'])).casefold()


def eligible(v,q,game_only):
    return (v['difficulty']=='any' or v['difficulty']==q['difficulty']) and (not game_only or q['question_type'] in ('single_choice','choice'))


def populate(doc,result):
    items=result['items']; options={};
    for q in items:
        if type(q.get('id')) is not int or q['id'] in options or q.get('verdict') not in ('match','review','reject') or not isinstance(q.get('content'),str):
            raise ValueError('AI 返回的候选记录不完整，未组包')
        options[q['id']]=q
    doc.update(items=items,stats=result.get('stats',{}),status='ready'); used=set()
    # First satisfy constrained versions, interleaving parallel papers of the same difficulty.
    for broad in (False,True):
        vs=[v for v in doc['versions'] if (v['difficulty']=='any')==broad]
        for _ in range(max((v['count'] for v in vs),default=0)):
            for v in vs:
                if len(v['ids'])>=v['count']: continue
                for q in items:
                    if q['verdict']!='match' or not eligible(v,q,doc['config']['game_only']): continue
                    fp=fingerprint(q)
                    if fp and fp not in used:
                        v['ids'].append(q['id']);used.add(fp);break
    return doc


def edit(doc, raw):
    if type(raw.get('revision')) is not int or raw['revision']!=doc['revision'] or doc['status']!='ready':
        raise Conflict('草稿版本或状态已改变，请刷新后再操作。')
    versions, act = doc['versions'],raw.get('action')
    if act=='finalize':
        if not any(v['ids'] for v in versions):raise ValueError('没有入选题目，不能定稿')
        doc['status']='final'; return doc
    ix=raw.get('version');
    if type(ix) is not int or not 0<=ix<len(versions):raise ValueError('无效的版本')
    v=versions[ix]; ids=v['ids']; old=raw.get('question_id'); target=raw.get('target_id'); qs={q['id']:q for q in doc['items']}
    if act not in ('remove','replace','add'):raise ValueError('无效的审核操作')
    if act in ('remove','replace') and (type(old) is not int or old not in ids):raise ValueError('原题不在当前版本')
    if act=='remove':ids.remove(old);return doc
    q=qs.get(target) if type(target) is int else None
    if q is None or q['verdict']=='reject' or not eligible(v,q,doc['config']['game_only']):raise ValueError('备选题不符合本版的范围、难度或审核要求')
    if act=='add' and len(ids)>=v['count']:raise ValueError('本版已满，请使用换题')
    if any(fingerprint(qs[i])==fingerprint(q) for item in versions for i in item['ids']):raise ValueError('这道题或相同题面已在某个版本中')
    if act=='replace': ids[ids.index(old)]=target
    else: ids.append(target)
    return doc
