"""Process-shared, priority ordered inference leases; no external action retries.

The GPU belongs to the active inference turn, not permanently to a task/model.
Owned F5/Whisper CUDA turns share admission; other applications remain external.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import math
import re
from urllib.parse import urlsplit
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
# 'question' is the live conversation: the user is waiting on it, so it goes before background task planning and
# execution (was 80, below them, so a running task made every reply wait; 2026-11-24). Never preempts a running lease.
PRIORITIES = {'speech':120, 'recognition':110, 'question':105, 'planner':100, 'execution':90, 'coding':90,
              'cleanup':60, 'context':40, 'research':30, 'background':10}
HELPERS = {'cleanup', 'context', 'background'}
DEFAULTS = {'enabled':False, 'helper_gpu':False, 'primary_layers':12, 'codex_layers':9,
            'speech_reserve_mb':1024, 'reserve_mb':512, 'wait_seconds':120, 'warm_seconds':30,
            'cpu_threads':0, 'context_limit':4096, 'helper_context_limit':1024,
            'vram_ceiling_mb':3850}
# Models split across GPU and CPU; their CPU layers use the configured thread count.
PRIMARY = {'qwen3.5:9b','jarvis-codex-qwen3.5:9b','jarvis-claude-qwen3.5:9b'}
SMALL_MODELS = {'qwen3.5:2b','qwen3.5:4b'}
_threads = threading.RLock()


def runtime_environment(environment=None):
    """Apply only to a newly owned server/child; never restart a shared Ollama."""
    return {**(os.environ if environment is None else environment),
            'OLLAMA_FLASH_ATTENTION':'1', 'OLLAMA_KV_CACHE_TYPE':'q8_0',
            'OLLAMA_MAX_LOADED_MODELS':'2', 'OLLAMA_NUM_PARALLEL':'1',
            'OLLAMA_CONTEXT_LENGTH':'4096'}


def request_context(model, options, policy):
    if not isinstance(options,dict):
        raise ValueError('Inference options must be an object.')
    limit = policy['helper_context_limit'] if model in {'qwen2.5:0.5b','qwen3.5:0.8b'} else policy['context_limit']
    context = options.get('num_ctx', limit)
    if type(context) is not int or not 1 <= context <= 262144:
        raise ValueError('Invalid inference context; no GPU slot or request issued.')
    return min(context, limit)


def model_label(value):
    from .cloud_policy import SECRET, PRIVATE
    return (isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,149}',value)
            and not SECRET.search(value) and not PRIVATE.search(value))


def validate_state(value):
    """Bound persisted input before owner inspection; corrupt state never grants admission."""
    if not isinstance(value,dict) or not isinstance(value.get('pending'),list) or len(value['pending'])>128:
        raise ValueError('Invalid GPU lease state; no inference issued.')
    pending=[(value,0)];nodes=0
    while pending:
        item,depth=pending.pop();nodes+=1
        if depth>12 or nodes>4096 or type(item) is float and not math.isfinite(item):
            raise ValueError('GPU lease state exceeds structural limits.')
        if isinstance(item,dict):pending.extend((v,depth+1) for v in item.values())
        elif isinstance(item,list):pending.extend((v,depth+1) for v in item)
    rows=value['pending']+([value['active']] if value.get('active') is not None else [])
    seen=set()
    for row in rows:
        if (not isinstance(row,dict) or row.get('role') not in PRIORITIES
                or row.get('priority')!=PRIORITIES[row['role']]
                or not isinstance(row.get('token'),str) or not re.fullmatch('[a-f0-9]{32}',row['token'])
                or row['token'] in seen or type(row.get('pid')) is not int or row['pid']<=0
                or not model_label(row.get('model'))
                or any(type(row.get(k)) not in (int,float) or not math.isfinite(row[k]) or row[k]<0 for k in ('birth','queued_at'))):
            raise ValueError('Invalid GPU owner record; no inference issued.')
        seen.add(row['token'])
    resident=value.get('resident')
    if resident is not None:
        if (not isinstance(resident,dict) or not model_label(resident.get('model'))
                or not isinstance(resident.get('digest'),str) or not 1<=len(resident['digest'])<=150
                or type(resident.get('size_vram')) is not int or resident['size_vram']<0
                or type(resident.get('context')) is not int or not 1<=resident['context']<=262144
                or type(resident.get('num_gpu')) is not int or not -1<=resident['num_gpu']<=33
                or type(resident.get('expires_at')) not in (int,float) or not math.isfinite(resident['expires_at'])):
            raise ValueError('Invalid GPU cache record; no inference issued.')


def replace_state(temporary,path):
    # Windows observers/antivirus can briefly hold a read handle without delete
    # sharing. Retry only this atomic local promotion, never inference/actions.
    deadline=time.monotonic()+.5
    while True:
        try:
            os.replace(temporary,path);return
        except PermissionError:
            if os.name!='nt' or time.monotonic()>=deadline:raise
            time.sleep(.01)


def settings(options=None):
    if options is not None and not isinstance(options,dict):
        raise ValueError('gpu_scheduler must be an object.')
    if options is not None and set(options)-set(DEFAULTS):raise ValueError('Unknown GPU setting.')
    value={**DEFAULTS, **(options or {})}
    for name in ('enabled','helper_gpu'):
        if type(value[name]) is not bool:raise ValueError('GPU '+name+' must be boolean.')
    for name,low,high in [('primary_layers',0,33),('codex_layers',0,33),
                          ('speech_reserve_mb',0,8192),('reserve_mb',128,8192),('wait_seconds',1,300),('warm_seconds',0,3600),
                          ('cpu_threads',0,64), ('context_limit',512,32768),
                          ('helper_context_limit',256,4096), ('vram_ceiling_mb',1024,8192)]:
        if type(value[name]) is not int or not low<=value[name]<=high:
            raise ValueError('Invalid GPU setting: '+name)
    return value


def configured():
    data=json.loads((BASE/'config/config.json').read_text(encoding='utf-8'))
    policy = settings(data.get('gpu_scheduler'))
    speech = data.get('speech', {})
    if speech.get('enabled', True) and speech.get('engine') == 'f5' and speech.get('f5', {}).get('device') == 'cuda':
        policy['speech_reserve_mb'] = max(policy['speech_reserve_mb'], 2048)
    return policy


_NVML = {}


def _nvml_memory():
    """The same numbers nvidia-smi reports, read in-process from the driver's NVML library (microseconds instead
    of a ~90 ms subprocess per inference request; ~1.5 s when the laptop GPU was idle). None = use nvidia-smi."""
    import ctypes
    try:
        if 'device' not in _NVML:
            _NVML['device'] = None
            library = ctypes.WinDLL('nvml.dll') if os.name == 'nt' else ctypes.CDLL('libnvidia-ml.so.1')
            if library.nvmlInit_v2() != 0:
                return None
            count = ctypes.c_uint()
            if library.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0 or count.value != 1:
                return None  # Same rule as below: never guess multi-GPU placement.
            handle = ctypes.c_void_p()
            if library.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)) != 0:
                return None
            _NVML.update(library=library, device=handle)
        if _NVML['device'] is None:
            return None

        class Info(ctypes.Structure):  # nvmlMemory_v2_t: "used" excludes driver-reserved memory, as nvidia-smi shows
            _fields_ = [('version', ctypes.c_uint), ('total', ctypes.c_ulonglong), ('reserved', ctypes.c_ulonglong),
                        ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]
        info = Info(version=ctypes.sizeof(Info) | (2 << 24))
        if _NVML['library'].nvmlDeviceGetMemoryInfo_v2(_NVML['device'], ctypes.byref(info)) != 0:
            return None
        return {'total_mb': int(info.total // 1048576), 'used_mb': int(-(-info.used // 1048576))}  # rounded up, as nvidia-smi
    except (OSError, AttributeError):
        return None


def memory():
    """Read available physical VRAM only; unknown hardware means CPU admission."""
    fast = _nvml_memory()
    if fast is not None:
        return fast
    try:
        result=subprocess.run(['nvidia-smi','--query-gpu=memory.total,memory.used',
            '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=True)
        # This policy targets the measured single GPU. Never guess multi-GPU placement.
        rows=result.stdout.strip().splitlines()
        if len(rows)!=1:return None
        total,used=(int(x.strip()) for x in rows[0].split(','))
        return {'total_mb':total,'used_mb':used}
    except (OSError,ValueError,subprocess.SubprocessError):return None


def allocation(model,context,policy,hardware):
    if not hardware or type(context) is not int or context<1:return 0
    available=min(hardware['total_mb'],policy['vram_ceiling_mb'])-max(hardware['used_mb'],policy['speech_reserve_mb'])
    # Leave at least one sixth of available memory: a 20% envelope overrun
    # then fits (estimate <= available/1.2), even with a smaller configured reserve.
    budget=available-max(policy['reserve_mb'],available/6)
    if model in {'qwen3.5:0.8b','qwen2.5:0.5b'}:
        return -1 if policy['helper_gpu'] and budget>=1024 else 0
    if model in SMALL_MODELS:
        # Conservative partial offload, with the same speech reserve and safety
        # margin. This is an admission envelope, not measured full residency.
        per_layer = 100 if model == 'qwen3.5:2b' else 145
        return next((n for n in range(policy['primary_layers'],0,-1)
                     if 600+per_layer*n+.016*context<=budget),0)
    if model not in PRIMARY:
        return 0  # Unknown model footprint cannot be guessed.
    # Conservative envelope above measured Q4_K_M residency on this 4 GB machine.
    ceiling=policy['codex_layers'] if model.startswith('jarvis-') else policy['primary_layers']
    return next((n for n in range(ceiling,0,-1)
                 if 600+145*n+.016*context<=budget),0)


def alive(row):
    import psutil
    try:
        p=psutil.Process(row['pid'])
        return p.is_running() and abs(p.create_time()-row['birth'])<.01
    except psutil.AccessDenied:return True  # Unknown owner liveness cannot grant another slot.
    except (psutil.Error,KeyError,TypeError):return False


def status(root=None):
    """Nonblocking read for the operational heartbeat, never prompt/task content."""
    path=Path(root or BASE/'.jarvis-runtime/gpu')/'state.json'
    try:
        if not path.exists():return {'status':'idle','pending':0}
        if path.stat().st_size>200000:return {'status':'unavailable'}
        value=json.loads(path.read_text())
        validate_state(value)
        active=value.get('active');active=active if active and alive(active) else None
        return {'status':'busy' if active else 'idle',
            'active_role':active.get('role') if active else None,
            'active_model':active.get('model') if active else None,
            'pending':len(value.get('pending',[])),
            'warm_model':value.get('resident',{}).get('model') if value.get('resident',{} ) and value['resident'].get('expires_at',0)>time.time() else None}
    except (OSError,ValueError,TypeError,AttributeError):return {'status':'unavailable'}


class Registry:
    def __init__(self,root=None,live=alive):
        self.root=Path(root or BASE/'.jarvis-runtime/gpu');self.live=live
        self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'state.json'

    @contextmanager
    def state(self):
        # Short OS lock protects cross-process admission. Never hold it during inference.
        with _threads, (self.root/'state.lock').open('a+b') as lock:
            lock.seek(0,2)
            if not lock.tell():lock.write(b'0');lock.flush()
            deadline=time.monotonic()+2
            while True:
                try:
                    lock.seek(0)
                    if os.name=='nt':
                        import msvcrt
                        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic()>=deadline:raise ValueError('GPU admission lock unavailable; no inference issued.')
                    time.sleep(.01)
            try:
                before=None
                if self.path.exists():
                    with self.path.open(encoding='utf-8') as source:
                        pieces=[];size=0
                        while size<=200000:
                            piece=source.read(min(4096,200001-size))
                            if not piece:break
                            pieces.append(piece);size+=len(piece)
                        before=''.join(pieces)
                    if len(before)>200000:raise ValueError('GPU lease state exceeds size limit.')
                try:value=json.loads(before) if before is not None else {'active':None,'pending':[]}
                except RecursionError:raise ValueError('GPU lease state exceeds depth limit.') from None
                validate_state(value)
                if value.get('active') and not self.live(value['active']):value['active']=None
                value['pending']=[r for r in value['pending'] if self.live(r)]
                if value.get('resident') and value['resident'].get('expires_at',0)<=time.time():value['resident']=None
                yield value
                validate_state(value)
                serialized=json.dumps(value,allow_nan=False)+'\n'
                if len(serialized)>200000:raise ValueError('GPU lease state exceeds size limit.')
                if serialized!=before:
                    temp=self.path.with_suffix('.tmp')
                    temp.write_text(serialized,encoding='utf-8');replace_state(temp,self.path)
            finally:
                lock.seek(0)
                if os.name=='nt':msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
                else:fcntl.flock(lock,fcntl.LOCK_UN)

    def event(self,**value):
        # Metadata only, never input/output, screenshots, URLs or tool arguments.
        allowed={'stage','role','model','previous_model','wait_seconds','num_gpu','context_tokens','gpu_slot','trace_id','error_type'}
        value={key:item for key,item in value.items() if key in allowed and type(item) in (str,int,float,bool)}
        stages={'admitted','dispatch','released','handoff','failed','cache_identity_unconfirmed','cache_duration_unconfirmed'}
        if value.get('stage') not in stages:return
        if value.get('role') not in PRIORITIES:value.pop('role',None)
        for key in ('wait_seconds','num_gpu','context_tokens'):
            if key in value and (type(value[key]) not in (int,float) or not math.isfinite(value[key])):value.pop(key)
        if 'gpu_slot' in value and type(value['gpu_slot']) is not bool:value.pop('gpu_slot')
        for key in ('model','previous_model'):
            if key in value and not model_label(value[key]):value[key]='redacted_model'
        if 'error_type' in value and not model_label(value['error_type']):value['error_type']='InferenceError'
        if 'trace_id' in value and not re.fullmatch('[a-f0-9]{32}',str(value['trace_id'])):value.pop('trace_id')
        try:
            with (self.root/'events.jsonl').open('a') as out:
                out.write(json.dumps({'at':time.time(),**value})+'\n')
        except OSError:pass


class Lease:
    def __init__(self,role,model,policy,registry=None,cancelled=lambda:False):
        import psutil
        if role not in PRIORITIES:raise ValueError('Unknown inference role.')
        if not model_label(model):raise ValueError('Invalid inference model label; no admission issued.')
        self.role,self.model,self.policy=role,model,policy
        self.registry=registry or Registry();self.cancelled=cancelled;self.admitted=False
        self.row={'token':uuid4().hex,'pid':os.getpid(),'birth':psutil.Process().create_time(),
                  'role':role,'model':model,'priority':PRIORITIES[role],'queued_at':time.time()}

    def event(self,**value):
        self.registry.event(trace_id=self.row['token'],**value)

    def acquire(self):
        if self.admitted:raise ValueError('GPU lease is already admitted; duplicate acquisition refused.')
        if self.role in HELPERS and not self.policy['helper_gpu']:return False
        started=time.monotonic()
        try:
            with self.registry.state() as state:
                # Tiny helper work can remain on CPU while foreground GPU work is queued.
                if self.role in HELPERS and (state['active'] or state['pending'] or state.get('resident')):return False
                state['pending'].append(self.row)
            while True:
                if self.cancelled():raise ValueError('GPU inference cancelled before dispatch.')
                with self.registry.state() as state:
                    if self.role in HELPERS and (state['active'] or any(r['priority']>self.row['priority'] for r in state['pending'])):
                        state['pending']=[r for r in state['pending'] if r['token']!=self.row['token']]
                        return False
                    winner=min(state['pending'],key=lambda r:(-r['priority'],r['queued_at'],r['token']),default=None)
                    if not state['active'] and winner and winner['token']==self.row['token']:
                        state['active']=self.row
                        state['pending']=[r for r in state['pending'] if r['token']!=self.row['token']]
                        self.admitted=True
                if self.admitted:
                    self.event(stage='admitted',role=self.role,model=self.model,
                        wait_seconds=round(time.monotonic()-started,3));return True
                if time.monotonic()-started>=self.policy['wait_seconds']:
                    raise ValueError('GPU inference queue deadline reached; no request issued.')
                time.sleep(.05)
        except BaseException:
            self.close();raise

    def close(self):
        try:
            with self.registry.state() as state:
                state['pending']=[r for r in state['pending'] if r['token']!=self.row['token']]
                if state.get('active',{} ) and state['active']['token']==self.row['token']:state['active']=None
        finally:self.admitted=False


def install(client,role='question'):
    """Install once on a real requests session; caller-controlled phases are per client.

    Custom test transports remain unchanged. Production loopback requests use the
    same public HTTP API, with one admission and no automatic inference retry.
    """
    import requests
    if not isinstance(client,requests.sessions.Session) or getattr(client,'_jarvis_gpu_installed',False):return client
    original=client.post
    client.gpu_role=role;client._jarvis_gpu_installed=True
    def post(url,**kwargs):
        target=urlsplit(url);payload=kwargs.get('json')
        if (target.hostname not in {'127.0.0.1','localhost','::1'} or target.port!=11434
                or target.path not in {'/api/chat','/api/generate','/v1/responses','/v1/messages'}
                or not isinstance(payload,dict) or not payload.get('model')
                or payload.get('keep_alive')==0 and not any(payload.get(k) for k in ('messages','prompt','input'))):
            return original(url,**kwargs)
        policy=configured()
        if not policy['enabled']:return original(url,**kwargs)
        role=getattr(client,'gpu_role','question');model=payload['model']
        context=payload.get('options',{}).get('num_ctx',32768 if target.path.startswith('/v1/') else 4096)
        if type(context) is not int or not 1<=context<=262144:
            raise ValueError('Invalid inference context; no GPU slot or request issued.')
        if not target.path.startswith('/v1/'):
            context=request_context(model,payload.get('options',{}),policy)
        wait=getattr(client,'gpu_wait_seconds',None)
        if wait is not None:
            if type(wait) not in (int,float) or not 1<=wait<=3600:raise ValueError('Invalid task GPU wait bound.')
            policy={**policy,'wait_seconds':wait}
        lease=Lease(role,model,policy,cancelled=getattr(client,'gpu_cancelled',lambda:False))
        admitted=lease.acquire()
        def loaded():
            observation=client.get('http://127.0.0.1:11434/api/ps',timeout=(2,3))
            try:
                observation.raise_for_status();return observation.json().get('models',[])
            finally:observation.close()
        hardware=None
        layers=0
        cached=None
        try:
            hardware=memory() if admitted else None
            if admitted:
                with lease.registry.state() as state:previous=state.get('resident')
                if previous:
                    rows=loaded()
                    current=next((r for r in rows if r.get('name')==previous['model'] and
                        r.get('digest')==previous['digest'] and r.get('size_vram')==previous['size_vram']
                        and r.get('context_length')==previous['context']),None)
                    if current and model==previous['model'] and context==previous['context']:
                        if hardware:hardware={**hardware,'used_mb':max(0,hardware['used_mb']-int(current['size_vram']/1048576))}
                        cached=previous
                    elif current:
                        # One normal unload of the last identified Jarvis cache; no kill/replay.
                        unload=original('http://127.0.0.1:11434/api/generate',json={'model':previous['model'],'keep_alive':0},timeout=(2,3))
                        unload.raise_for_status();unload.close()
                        lease.event(stage='handoff',role=role,model=model,previous_model=previous['model'])
                        hardware=memory()
                    with lease.registry.state() as state:state['resident']=None
                layers=allocation(model,context,policy,hardware)
                if cached:layers=min(layers,cached['num_gpu'])  # Never reload a healthy cache just to increase layers.
            if target.path.startswith('/v1/'):
                if model not in {'jarvis-codex-qwen3.5:9b','jarvis-claude-qwen3.5:9b'}:
                    raise ValueError('Priority-managed coding requires the owned Jarvis model alias; the shared base model was not changed.')
                # OpenAI-compatible routes use Modelfile parameters, not options.num_gpu.
                if admitted and layers<policy['codex_layers']:
                    raise ValueError('Insufficient reserved VRAM for local Codex; inference was not issued. Free GPU memory or configure CPU coding.')
            else:
                keep=policy['warm_seconds'] if admitted and layers>0 and model in SMALL_MODELS | {'qwen3.5:9b'} else 0
                options={**payload.get('options',{}),'num_ctx':context,'num_gpu':layers}
                if policy['cpu_threads'] and model in PRIMARY | SMALL_MODELS:options['num_thread']=policy['cpu_threads']
                kwargs['json']={**payload,'keep_alive':keep,'options':options}
            lease.event(stage='dispatch',role=role,model=model,num_gpu=layers,
                context_tokens=context,gpu_slot=admitted)
            response=original(url,**kwargs)
            response.jarvis_gpu={'role':role,'num_gpu':policy['codex_layers'] if target.path.startswith('/v1/') else layers,
                                 'context_tokens':context,'gpu_slot':admitted}
        except BaseException as error:
            if admitted:
                lease.event(stage='failed',role=role,model=model,error_type=type(error).__name__)
                lease.close()
            raise
        if not admitted:return response
        closed=False
        release_lock=threading.Lock()
        def release():
            nonlocal closed
            with release_lock:
                if closed:return
                closed=True
            try:
                row=None
                if response.ok and model in PRIMARY | SMALL_MODELS:
                    try:
                        row=next((r for r in loaded() if r.get('name')==model and r.get('context_length')==context and r.get('digest') and isinstance(r.get('size_vram'),int)),None)
                    except (requests.RequestException,KeyError,ValueError):
                        lease.event(stage='cache_identity_unconfirmed',role=role,model=model)
                if target.path.startswith('/v1/') and row:
                    try:
                        timer=original('http://127.0.0.1:11434/api/generate',
                            json={'model':model,'keep_alive':policy['warm_seconds'] if policy['codex_layers']>0 else 0},timeout=(2,3))
                        try:timer.raise_for_status()
                        finally:timer.close()
                    except requests.RequestException:
                        lease.event(stage='cache_duration_unconfirmed',role=role,model=model)
                if row and layers>0 and policy['warm_seconds']:
                    try:
                        with lease.registry.state() as state:
                            state['resident']={'model':model,'digest':row['digest'],'context':context,
                                'size_vram':row['size_vram'],'num_gpu':policy['codex_layers'] if target.path.startswith('/v1/') else layers,
                                'expires_at':time.time()+policy['warm_seconds']}
                    except (requests.RequestException,KeyError,ValueError):
                        lease.event(stage='cache_identity_unconfirmed',role=role,model=model)
            finally:
                lease.event(stage='released',role=role,model=model)
                lease.close()
        if not kwargs.get('stream'):
            release();return response
        close=response.close
        def close_and_release():
            try:close()
            finally:release()
        response.close=close_and_release
        return response
    client.post=post
    return client


@contextmanager
def native_turn(role, model, cancelled=lambda: False, load_mb=0):
    """Serialize native CUDA work with Ollama; weights remain owned by their runtime.

    Admission cannot preempt a running CUDA kernel. A load estimate is a refusal
    boundary, not a guarantee about an external allocator's peak workspace.
    """
    policy = configured()
    if not policy['enabled']:
        yield
        return
    lease = Lease(role, model, policy, cancelled=cancelled)
    try:
        lease.acquire()
        if cancelled():
            raise ValueError('Native inference cancelled before dispatch.')
        if load_mb:
            hardware = memory()
            if hardware is None:
                raise MemoryError('Native CUDA load deferred: GPU memory unavailable.')
            if hardware['used_mb'] + load_mb > min(hardware['total_mb'], policy['vram_ceiling_mb']):
                # Evict only a digest/context/VRAM-bound cache recorded by Jarvis.
                # An unconfirmed or shared model is never unloaded for this test.
                import requests
                with lease.registry.state() as state:resident=state.get('resident')
                if resident:
                    with requests.Session() as client:
                        client.trust_env=False
                        with client.get('http://127.0.0.1:11434/api/ps',timeout=(2,3)) as response:
                            response.raise_for_status()
                            rows=response.json().get('models',[])
                        matched=any(row.get('name')==resident['model'] and row.get('digest')==resident['digest']
                            and row.get('size_vram')==resident['size_vram'] and row.get('context_length')==resident['context'] for row in rows)
                        if matched:
                            with client.post('http://127.0.0.1:11434/api/generate',json={'model':resident['model'],'keep_alive':0},timeout=(2,3)) as response:
                                response.raise_for_status()
                            lease.event(stage='handoff',role=role,model=model,previous_model=resident['model'])
                            with lease.registry.state() as state:state['resident']=None
                            deadline=time.monotonic()+3
                            while time.monotonic()<deadline and not cancelled():
                                hardware=memory()
                                if hardware and hardware['used_mb']+load_mb<=min(hardware['total_mb'],policy['vram_ceiling_mb']):break
                                time.sleep(.05)
                if hardware is None:
                    raise MemoryError('Native CUDA load deferred: GPU memory unavailable after handoff.')
            if hardware['used_mb'] + load_mb > min(hardware['total_mb'], policy['vram_ceiling_mb']):
                raise MemoryError('Native CUDA load deferred: reserved GPU budget unavailable.')
        lease.event(stage='dispatch',role=role,model=model,gpu_slot=True)
        yield
    finally:
        lease.close()
