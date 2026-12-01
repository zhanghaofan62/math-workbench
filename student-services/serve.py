"""Private RC only. Run in a fresh copy, against synthetic data only."""
import argparse
import re
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool
import transport
from dungeon import app as dungeon, portal_credentials

ROOT=Path(__file__).resolve().parent/'public'
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost'])

@app.middleware('http')
async def private_boundary(request: Request, next_):
    if request.method not in {'GET','HEAD'}:
        origin=request.headers.get('origin'); expected=f'{request.url.scheme}://{request.headers.get("host")}'
        if request.headers.get('sec-fetch-site')=='cross-site' or (origin and origin!=expected): return Response(status_code=403)
        try: size=int(request.headers.get('content-length','0'))
        except ValueError: return Response(status_code=400)
        if size>48*1024 or request.headers.get('transfer-encoding'): return Response(status_code=413)
    res=await next_(request)
    res.headers['Cache-Control']='no-store';res.headers['Referrer-Policy']='no-referrer';res.headers['X-Content-Type-Options']='nosniff'
    res.headers['Content-Security-Policy']="default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'; object-src 'none'"
    return res

@app.get('/')
def home(): return RedirectResponse('/student/')
@app.get('/student/')
def portal(): return FileResponse(ROOT/'student/index.html')
@app.get('/student/entry.js')
def entryjs(): return FileResponse(ROOT/'student/entry.js',media_type='text/javascript')
@app.get('/summoner-game/mode.js')
def mode(): return Response('window.rcMainEnabled = '+('true' if transport.main_port else 'false')+';',media_type='text/javascript')
@app.get('/summoner-game/{file}')
def summoner(file:str):
    files={'app.js':'text/javascript','demo-bank.js':'text/javascript','style.css':'text/css','student.html':'text/html'}
    if file not in files: raise HTTPException(404)
    return FileResponse(ROOT/'summoner'/file,media_type=files[file])
@app.get('/dungeon-game/')
def daily(upload:str=''):
    return FileResponse(ROOT/'daily'/('upload-linked.html' if upload=='1' and transport.main_port else 'upload.html' if upload=='1' else 'index.html'))
@app.get('/dungeon-game/upload.js')
def uploadjs(): return FileResponse(ROOT/'daily/upload.js',media_type='text/javascript')
@app.get('/dungeon-game/api/portal/written/current')
def written_current(request:Request):
    if transport.main_port is None: raise HTTPException(503,'未配置隔离主服务')
    session,token=portal_credentials(request)
    row=transport.call_main(f'/api/cloud/game/written/current?session_id={session}',game_token=token)
    if row.get('available') is not True: return {'available':False}
    share=row.get('token')
    if not isinstance(share,str) or not re.fullmatch(r'[A-Za-z0-9_-]{12,128}',share): raise HTTPException(502,'隔离作业链接无效')
    # Never navigate to any host or URL taken from an upstream response.
    return {'available':True,'title':row.get('title','演示作业'),'uploadUrl':f'http://127.0.0.1:{transport.main_port}/written-upload?t={share}'}
@app.get('/dungeon-game/daily.js')
def dailyjs(): return FileResponse(ROOT/'daily/daily.js',media_type='text/javascript')
@app.post('/api/public/summoner/{path:path}')
async def public_summoner(path:str,request: Request):
    full='/api/public/summoner/'+path
    if not transport.main_port: raise HTTPException(503,'没有配置隔离主服务')
    if not re.fullmatch(transport.ALLOWED['POST'],full): raise HTTPException(404)
    body=await request.json()
    if not isinstance(body,dict): raise HTTPException(400,'需要 JSON 对象')
    if full.endswith('/practice') and not re.fullmatch(r'Demo-0[1-4]',str(body.get('studentName',''))): raise HTTPException(400,'只接受演示席位')
    return await run_in_threadpool(transport.call_main,full,method='POST',payload=body)
app.mount('/dungeon-game',dungeon)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=49170)
    parser.add_argument('--isolated-main-port',type=int,help='Only for a newly created synthetic main service in the same isolated network namespace.')
    args=parser.parse_args()
    if not 49152<=args.port<=65535 or args.port==args.isolated_main_port: parser.error('测试端口须为不重复的 49152–65535')
    transport.configure(args.isolated_main_port)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=args.port,proxy_headers=False,access_log=False,log_config=None)
