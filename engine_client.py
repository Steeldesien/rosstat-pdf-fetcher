"""Load a private calculation module only for an uncached release analysis."""
import contextlib,importlib.util,io,json,os,re,subprocess,sys,tempfile,threading
from pathlib import Path
import requests
from report_email import send_report
from report_build import build_verified_reports,report_quality
_loaded=None

def load_engine():
    global _loaded
    if _loaded:return _loaded
    explicit=os.environ.get('INFLATION_ENGINE_ROOT')
    if explicit:
        root=Path(explicit).resolve();git_env=None
    else:
        repo=os.environ.get('INFLATION_ENGINE_REPOSITORY','')
        key=os.environ.get('INFLATION_ENGINE_DEPLOY_KEY','')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo) or not key:raise RuntimeError('Private calculation module is not configured')
        folder=Path(tempfile.mkdtemp(prefix='rosstat-engine-'));root=folder/'engine'
        private=folder/'key';private.write_text(key,encoding='utf-8');private.chmod(0o600)
        pins=(Path(__file__).parent/'github_known_hosts').read_text(encoding='utf-8')
        if not pins.strip() or any(not re.fullmatch(r'github\.com (ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+',line) for line in pins.splitlines()):raise RuntimeError('GitHub SSH host key pin is invalid')
        hosts=folder/'known_hosts';hosts.write_text(pins,encoding='utf-8')
        git_env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GIT_SSH_COMMAND':f'ssh -i "{private}" -o IdentitiesOnly=yes -o UserKnownHostsFile="{hosts}" -o StrictHostKeyChecking=yes'}
        for attempt in (1,2):
            root=folder/f'engine-{attempt}'
            try:
                run=subprocess.run(['git','clone','--depth=1','git@github.com:'+repo+'.git',str(root)],env=git_env,capture_output=True,timeout=90)
                if run.returncode==0:break
                if not re.search(rb'timed out|connection (?:reset|closed|refused)|could not resolve|early eof|remote end hung up',run.stderr,re.I):
                    raise RuntimeError('Private calculation module checkout failed')
            except subprocess.TimeoutExpired:
                if attempt==2:raise
            if attempt==2:raise RuntimeError('Private calculation module checkout failed after reconnecting')
            print('Private calculation checkout interrupted; reconnecting once',flush=True)
        install=subprocess.run([sys.executable,'-m','pip','install','-q','-r',str(root/'requirements.txt')],capture_output=True,timeout=300)
        if install.returncode:raise RuntimeError('Calculation dependencies could not be installed')
    spec=importlib.util.spec_from_file_location('rosstat_private_engine',root/'bot_bridge.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    _loaded=(module,root,git_env)
    return _loaded

def _persist(root,env):
    if env is None:return True
    args=['git','-C',str(root)]
    subprocess.run(args+['config','user.name','rosstat-engine'],capture_output=True,check=True)
    subprocess.run(args+['config','user.email','rosstat-engine@users.noreply.github.com'],capture_output=True,check=True)
    subprocess.run(args+['add','--','data','report/out'],capture_output=True,check=True)
    diff=subprocess.run(args+['diff','--cached','--quiet'],capture_output=True)
    if diff.returncode==0:return True
    subprocess.run(args+['commit','-m','Persist release calculations and reports'],capture_output=True,check=True)
    # A concurrent run must never overwrite another run's committed history.
    push=subprocess.run(args+['push','origin','HEAD:main'],env=env,capture_output=True,timeout=180)
    if push.returncode:print('Could not push private history',flush=True)
    return push.returncode==0

def analyze(broker,job,plan,known=None):
    identity={'job_id':job['id'],'run_id':broker.run_id}
    state=broker.call('engine-status',json={**identity,'plan':plan})
    if not state.get('enabled'):return None
    files=None;loaded=None;report=None;file_error=None
    if state.get('status')!='ready':
        stopped=threading.Event()
        def keep_lease():
            while not stopped.wait(45):
                try:broker.call('engine-status',json={**identity,'plan':plan})
                except Exception:pass
        keeper=threading.Thread(target=keep_lease,daemon=True);keeper.start()
        try:
            loaded=load_engine();module,root,_=loaded
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                report,bundle=module.prepare(plan,known or {})
            if not _persist(loaded[1],loaded[2]):
                raise RuntimeError('Forecast assessment could not be saved to private history')
        finally:stopped.set();keeper.join(timeout=1)
        plan={**plan,'engine':bundle}
    result=broker.call('analyze',json={**identity,'plan':plan})
    card=result.get('card')
    if not card:return result
    broker.reports_expected=True
    def ensure_files():
        nonlocal files,loaded,report,file_error
        if files is not None:return files
        if file_error is not None:raise file_error
        if not loaded:
            loaded=load_engine()
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                report,_=loaded[0].prepare(plan,known or {})
            if not _persist(loaded[1],loaded[2]):
                raise RuntimeError('Forecast assessment could not be saved to private history')
        def render():
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                return loaded[0].render_artifacts(plan,report,card['text'])
        try:
            files=build_verified_reports(render,plan['start'],plan['end'])
            report_quality(broker,{**identity,'key':card['key']},'actual',plan['end'],files,
                           eligible=job.get('mode')=='scheduled' and not job.get('resume_source'))
        except Exception as error:
            file_error=error
            raise
        return files

    # A newly calculated release must have a valid complete set before any delivery call.
    if loaded is not None:ensure_files()
    send_report(broker,{**identity,'key':card['key']},'actual',plan,ensure_files,
                eligible=job.get('mode')=='scheduled' and not job.get('resume_source'))
    if file_error is not None:raise file_error
    unconfirmed=False
    for kind,mime in [('short','text/html'),('full','text/html'),('png','image/png')]:
        ticket={**identity,'key':card['key'],'kind':kind}
        status=broker.call('report',json=ticket)
        if status.get('status')=='needs_file':
            path=ensure_files().get(kind)
            if path is None:
                continue
            status=broker.call('report-upload',data=ticket,files={'document':(path.name,path.read_bytes(),mime)})
        if status.get('status') not in ('completed','skipped'):
            unconfirmed=True
    if loaded:
        try:_persist(loaded[1],loaded[2])
        except Exception:print('Private history persistence deferred; report delivery retained',flush=True)
    if unconfirmed:raise RuntimeError('Report delivery was not confirmed')
    broker.reports_expected=False
    return result
