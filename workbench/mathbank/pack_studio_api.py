"""Admin-only AI-assisted pack studio. No public game endpoints or student writes."""
from __future__ import annotations
import logging
import secrets
import threading
from datetime import datetime, timezone
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import select
from mathbank import pack_studio as store
from mathbank.database import Question, SessionLocal
from mathbank import teacher_portal

log=logging.getLogger(__name__)
slot=threading.BoundedSemaphore(2)
active=set()
active_lock=threading.Lock()


def _admin(request: Request):
    if teacher_portal.get_current_teacher() is not None or request.headers.get('X-MB-Role','').lower()=='teacher':
        raise HTTPException(403,'目前仅开放题库管理账号')
    token=request.app.state.local_token
    supplied=request.headers.get('X-Local-Token') or request.cookies.get('local_token') or ''
    if not token or not secrets.compare_digest(supplied.encode(),token.encode()):
        raise HTTPException(403,'请先从题库工作台进入出题包')


router=APIRouter(prefix='/api/pack-studio',dependencies=[Depends(_admin)])


def engine():
    from mathbank import pack_studio_search
    return pack_studio_search


@router.get('/nodes')
def list_nodes():
    return {'items':engine().nodes()}


@router.get('/drafts')
def drafts():
    return {'items':store.recent()}


def _load(key):
    try:return store.load(key)
    except KeyError:raise HTTPException(404,'未找到这份草稿')


@router.get('/drafts/{key}')
def detail(key:str):
    doc=_load(key)
    if doc['status']=='searching':
        with active_lock: known=key in active
        if not known and (datetime.now(timezone.utc)-datetime.fromisoformat(doc['updated_at'])).total_seconds()>30:
            # The production service runs one application process. On restart show a retryable failure.
            doc['status']='failed';doc['error']='上次检索因服务重启中断，请按原条件重新检索。'
            try:store.save(doc)
            except store.Conflict:return _load(key)
    return doc


def _work(key):
    try:
        doc=store.load(key)
        with SessionLocal() as db:
            result=engine().search(db,doc['config'])
        store.save(store.populate(doc,result))
    except Exception as exc:
        log.warning('pack studio job %s failed (%s)',key,type(exc).__name__)
        try:
            doc=store.load(key)
            if doc['status']=='searching':
                # No raw provider/DB exceptions on the web (credentials / question payloads).
                doc.update(status='failed', error='检索未完成，未将题目作为已审题采用。请检查题库文本模型配置与网络后重试。');store.save(doc)
        except Exception:log.exception('could not record failed pack search')
    finally:
        with active_lock:active.discard(key)
        slot.release()


@router.post('/drafts', status_code=202)
def create(raw:dict=Body(...)):
    try:conf=store.config(raw,engine().nodes())
    except ValueError as exc:raise HTTPException(422,str(exc))
    if not slot.acquire(blocking=False):raise HTTPException(429,'已有两个检索正在进行，请稍后再试')
    doc=store.new(conf)
    try:
        with active_lock:active.add(doc['id'])
        store.save(doc,first=True)
        threading.Thread(target=_work,args=(doc['id'],),daemon=True,name='pack-studio-search').start()
    except Exception:
        with active_lock:active.discard(doc['id'])
        slot.release();raise
    return doc


def _verify_selected(doc, *, portable_ids=None, version_ids=None):
    ids = portable_ids if portable_ids is not None else version_ids
    selected=set(ids) if ids is not None else {i for v in doc['versions'] for i in v['ids']}
    payloads={}
    snapshots={q['id']:q for q in doc['items'] if q['id'] in selected}
    index=engine().node_index(); scope=index.get(doc['config']['node_id'])
    with SessionLocal() as db:
        found={q.id:q for q in db.scalars(select(Question).where(Question.id.in_(selected))).all()}
        for i in sorted(selected):
            q=found.get(i);s=snapshots[i]
            if q is None or q.category_compulsory=='竞赛数学' or any((getattr(q,k) or '') != (s.get(k) or '') for k in ('content','answer_markdown','question_type','difficulty')):
                raise store.Conflict(f'原题 ID {i} 已更改或不再可用，请移除或重新检索，不会以旧题定稿。')
            labels={p.point_id for p in q.knowledge_points} | {q.primary_knowledge_point_id}
            paths=[index[j]['path'] for j in labels if j in index]
            if (any('竞赛' in str(value or '') for value in (q.tags,q.category_compulsory,q.category_chapter,q.category_knowledge)) or any('竞赛' in '/'.join(p) for p in paths)
                    or (doc['config']['node_id'] and (not scope or not any(p[:len(scope['path'])]==scope['path'] for p in paths)))
                    or list(q.display_image_paths or [])!=list(s.get('image_paths') or [])):
                raise store.Conflict(f'原题 ID {i} 的范围或配图已改变，请重新检索。')
            if doc['config']['game_only'] or portable_ids is not None:
                from main import _game_question_payload
                game=_game_question_payload(q)
                if not game:raise store.Conflict(f'原题 ID {i} 未通过游戏四选一检查，请移除。')
                if portable_ids is not None:
                    import re
                    if (q.display_image_paths or q.tikz_code or q.content_tikz_assets or q.answer_tikz_assets
                        or re.search(r'!\s*\[|/static/uploads/|<\s*(?:img|svg)\b|\\includegraphics|\\begin\{tikzpicture\}', q.content+'\n'+(q.answer_markdown or ''), re.I)):
                        raise store.Conflict(f'原题 ID {i} 有图片或绘图；便携 JSON 不会丢图导出，请用组卷的完整副本导出。')
                    lvl=game['question_bank_difficulty'];diff=1 if lvl in ('level_1','level_2') else 3 if lvl in ('level_4','level_5') else 2
                    payloads[i]={'id':str(i),'source_question_id':i,'stem':game['content'],'options':game['options'],'answer':game['answer'],
                        'difficulty':diff,'knowledge_points':game['knowledge_points'],'explanation':game['explanation']}
    return payloads


@router.post('/drafts/{key}/edit')
def update(key:str,raw:dict=Body(...)):
    doc=_load(key)
    try:
        store.edit(doc,raw)
        if doc['status']=='final':_verify_selected(doc)
        return store.save(doc)
    except store.Conflict as exc:raise HTTPException(409,str(exc))
    except ValueError as exc:raise HTTPException(422,str(exc))


@router.get('/drafts/{key}/paper/{version}')
def paper_handoff(key:str, version:int):
    doc=_load(key)
    if doc['status']!='final':raise HTTPException(409,'请先审定题包')
    if not 0<=version<len(doc['versions']):raise HTTPException(404,'没有这个题包版本')
    v=doc['versions'][version]
    if not v['ids']:raise HTTPException(422,'此版本为空，不能组卷')
    try:_verify_selected(doc,version_ids=v['ids'])
    except store.Conflict as exc:raise HTTPException(409,str(exc))
    qs={q['id']:q for q in doc['items']}
    return {'items':[{'id':i,'score':12 if qs[i]['question_type']=='detailed_answer' else 5} for i in v['ids']]}


@router.get('/drafts/{key}/summoner/{version}')
def summoner_export(key:str, version:int):
    doc=_load(key)
    if doc['status']!='final': raise HTTPException(409,'请先审定本题包，再导出到召唤师。')
    if version<0 or version>=len(doc['versions']): raise HTTPException(404,'没有这个题包版本')
    v=doc['versions'][version]
    if not v['ids']:raise HTTPException(422,'此版本为空，不能导出。')
    try:payloads=_verify_selected(doc, portable_ids=v['ids'])
    except store.Conflict as exc:raise HTTPException(409,str(exc))
    return {'name':doc['title']+' · '+v['name'],'questions':[payloads[i] for i in v['ids']]}
