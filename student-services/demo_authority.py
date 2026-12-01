"""Synthetic, process-local authority. No real identity, storage, files, or outbound transport."""
from copy import deepcopy
from hmac import compare_digest
from secrets import token_hex
from threading import RLock
import time
import re
from fastapi import HTTPException

SEAT = 'Demo-01'
ASSIGNMENT = 'demo-lanterns'
PREFIX = '/api/cloud/game/portal/'
# Original arithmetic scenes. Answer keys stay here, never in the public question object.
QUESTIONS = (
    ('演示灯盘已有 4 点光，再亮起 3 点。现在亮了几点？', ('6','7','8'), 'B'),
    ('一列有 5 格，三列同样长。一共有几格？', ('15','10','8'), 'A'),
)
lock = RLock()
sessions = {}
next_id = 0

def abort(code, message):
    raise HTTPException(code, detail={'message':message})

def snapshot(s):
    return {'contractVersion':2, 'student':{'studentName':SEAT}, 'resources':{'balances':{'coins':s['coins']}}}

def view(s):
    index=s['index']; started=s['started']; done=index==len(QUESTIONS)
    run={'contractVersion':9,'runId':s['rid'],'status':'completed' if done else 'in_progress' if started else 'not_started',
         'outcome':('success' if s['hits']==len(QUESTIONS) else 'failure') if done else None,
         'correctCount':s['hits'],'phase':'finished' if done else 'initial','enemyHp':len(QUESTIONS)-s['hits'],
         'totalQuestions':len(QUESTIONS),'currentQuestion':None}
    if started and not done:
        text,opts,_=QUESTIONS[index]
        run['currentQuestion']={'questionId':f'demo-lamp-{index+1}','stem':text,'options':[{'key':chr(65+i),'text':v} for i,v in enumerate(opts)]}
    return {'contractVersion':9,'checkIn':run,'snapshot':snapshot(s)}

def handle(path,method,payload,game_token):
    global next_id
    body=payload or {}
    with lock:
        if method=='GET' and path==PREFIX+'current':
            return {'available':True,'assignmentId':ASSIGNMENT,'questionCount':len(QUESTIONS)}
        if method=='POST' and path==PREFIX+'login':
            if body.get('studentName')!=SEAT: abort(400,'仅接受合成演示席位')
            now=time.monotonic()
            for sid in list(sessions):
                if sessions[sid]['expiry']<=now: del sessions[sid]
            if len(sessions)>=128: abort(429,'演示席位已满；请重启独立演示进程')
            next_id+=1; key=token_hex(24)
            sessions[next_id]={'key':key,'expiry':now+3600,'coins':0,'rid':'demo-'+token_hex(8),'started':False,'index':0,'hits':0,'seen':{}}
            return {'sessionId':next_id,'gameToken':key,'studentUuid':'demo-seat','studentName':SEAT}
        match=re.fullmatch(re.escape(PREFIX)+r'(snapshot|check-in)/(\d+)(?:/(start|answer))?',path)
        if not match: abort(503,'本地演示未实现此项；未连接外部服务')
        kind,sid,action=match.groups(); s=sessions.get(int(sid))
        if not s or time.monotonic()>=s['expiry'] or not compare_digest(s['key'],game_token or ''): abort(401,'演示会话无效，请重新进入')
        if kind=='snapshot' and method=='GET' and action is None: return snapshot(s)
        if kind!='check-in': abort(404,'无此接口')
        if action is None and method=='GET': return view(s)
        req=body.get('clientRequestId');
        if method!='POST' or not isinstance(req,str) or not (1<=len(req)<=120): abort(422,'缺少有效请求编号')
        if req in s['seen']:
            prev, saved=s['seen'][req]
            if prev!=(path,body): abort(409,'重复请求编号与原请求内容不同')
            return deepcopy(saved)
        if action=='start':
            if body.get('assignmentId')!=ASSIGNMENT: abort(409,'演示批次不匹配')
            if s['started']: abort(409,'当前席位已开局，请查看当前进度')
            s['started']=True; result=view(s)
        elif action=='answer' and s['started']:
            q=view(s)['checkIn']['currentQuestion']
            if not q or q['questionId']!=body.get('questionId'): abort(409,'当前题目已变化')
            if body.get('answer') not in [o['key'] for o in q['options']]: abort(422,'请选择当前题目的选项')
            key=QUESTIONS[s['index']][2]; correct=body['answer']==key
            s['hits']+=int(correct);s['index']+=1
            if s['index']==len(QUESTIONS) and s['hits']==s['index']: s['coins']+=1
            result=view(s);result['answer']={'correct':correct,'questionId':q['questionId'],'correctAnswer':key,'damage':int(correct)}
        else: abort(409,'请先开始演示挑战')
        s['seen'][req]=((path,deepcopy(body)),deepcopy(result));return result
