"""Only explicit loopback high ports; no environment, proxy resolution, DNS or redirects."""
import http.client
import json
import re
from fastapi import HTTPException, Response
from demo_authority import handle

main_port = None
DAILY = r'/api/cloud/game/portal/'
SUMMONER = r'/api/public/summoner/'
ALLOWED = {
    'GET': '(?:'+DAILY+r'(?:current|snapshot/\d+|check-in/\d+)|/api/cloud/game/written/current\?session_id=\d+)',
    'POST': '(?:'+DAILY+r'(?:login|check-in/\d+/(?:start|answer))|'+SUMMONER+r'(?:practice|practice/[A-Za-z0-9_-]{1,120}/(?:answer|next|hint|verify)|question-reports|game-completed))',
}

def configure(port):
    global main_port
    if port is not None and (type(port) is not int or not (49152<=port<=65535)):
        raise ValueError('测试主服务只允许回环动态端口')
    main_port=port

def call_main(path, *, method='GET', payload=None, game_token=None):
    if not re.fullmatch(ALLOWED.get(method, r'(?!)'), path):
        raise HTTPException(503,detail={'message':'未启用此隔离接口'})
    if path==DAILY+'login' and (payload or {}).get('studentName')!='Demo-01':
        raise HTTPException(400,detail={'message':'只接受演示席位 Demo-01'})
    if main_port is None: return handle(path,method,payload,game_token)
    connection=http.client.HTTPConnection('127.0.0.1', main_port,timeout=12)
    headers={'Accept':'application/json'};data=None
    if payload is not None:
        data=json.dumps(payload,ensure_ascii=False).encode();headers['Content-Type']='application/json'
    if game_token: headers['X-MathBank-Game-Token']=game_token
    try:
        connection.request(method,path,data,headers)
        res=connection.getresponse(); blob=res.read(2*1024*1024+1)
        if not (200<=res.status<300):
            status=res.status if 400<=res.status<600 else 502
            raise HTTPException(status,detail={'message':f'隔离主服务返回 HTTP {res.status}'})
        if len(blob)>2*1024*1024: raise ValueError('too large')
        result=json.loads(blob)
        if not isinstance(result,dict): raise ValueError('wrong shape')
        return result
    except (ValueError,OSError,http.client.HTTPException) as exc:
        raise HTTPException(503,detail={'message':'隔离主服务不可用；未使用任何备用地址'}) from exc
    finally: connection.close()

def raw_image(path, **kwargs):
    raise HTTPException(503,detail={'message':'此候选仅启用文本题，未启用题图转发'})
