"""X-ASR fp32 和 int8 成对比较：同一批合成语音（30 句 × 4 种声音）、四种距离和噪声，看字错率的差和 95% 区间。
用法和 asr_eval.py 一样（要放在同一个目录），约 1 分半钟；音频只在内存里。"""
import asyncio,sys,time,subprocess,importlib.util,os,random,tempfile
sys.path.insert(0,'.'); sys.dont_write_bytecode=True
import numpy as np, edge_tts
sp=importlib.util.spec_from_file_location('e',os.path.join(os.path.dirname(os.path.abspath(__file__)),'asr_eval.py')); E=importlib.util.module_from_spec(sp); sp.loader.exec_module(E)
R=16000
async def one(sem,t,v):
    async with sem:
        for k in range(3):
            try:
                b=b''.join([c['data'] async for c in edge_tts.Communicate(t,v).stream() if c['type']=='audio']); break
            except Exception:
                if k==2: raise
                await asyncio.sleep(1)
    p=await asyncio.create_subprocess_exec('ffmpeg','-loglevel','error','-i','-','-ac','1','-ar','16000','-f','f32le','-',stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    return t,np.frombuffer((await p.communicate(b))[0],np.float32)
async def syn():
    sem=asyncio.Semaphore(6); return await asyncio.gather(*[one(sem,t,v) for t in E.SENTENCES for v in E.VOICES])
rng=np.random.default_rng(7)
def lvl(x,db):
    f=x[:len(x)//400*400].reshape(-1,400); e=(f**2).mean(1); return x*10**(db/20)/np.sqrt(e[e>e.max()*.01].mean())
def rev(x,rt,drr):
    n=int(rt*R); t=np.arange(n)/R; h=rng.normal(size=n)*np.exp(-6.9*t/rt); h[:64]=0; h*=np.sqrt(10**(-drr/10)/(h**2).sum()); h[0]=1
    m=len(x)+n; return np.fft.irfft(np.fft.rfft(x,m)*np.fft.rfft(h,m),m)[:len(x)+R//4]
def pink(n):
    f=np.fft.rfft(rng.normal(size=n)); f/=np.maximum(np.sqrt(np.arange(len(f))),1); y=np.fft.irfft(f,n); return y/np.sqrt((y**2).mean())
C={'近处干净':(None,0,40),'3米 混响0.5s 信噪15':(.5,-3,15),'3米 混响0.5s 信噪8':(.5,-3,8),'大房间 0.8s 信噪8':(.8,-6,8)}
clips=asyncio.run(syn()); sets={}
for n,(rt,drr,snr) in C.items():
    L=[]
    for t,x in clips:
        y=lvl(rev(x,rt,drr) if rt else x,-42 if rt else -28); y=np.concatenate([np.zeros(R//5),y,np.zeros(R//5)]); y=y+pink(len(y))*10**(((-42 if rt else -28)-snr)/20)
        L.append((t,(np.clip(y,-1,1)*32767).astype('<i2').tobytes()))
    sets[n]=L
from core.providers.asr.sherpa_onnx_local import ASRProvider
res={}
for m in ('fp32','int8'):
    d='models/sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-'+('int8-' if m=='int8' else '')+'2026-06-03'
    a=ASRProvider({'type':'sherpa_onnx_local','output_dir':tempfile.gettempdir(),'num_threads':4,'model_dir':d,'model_type':'transducer'},True)
    for n,L in sets.items():
        o=[]; t0=time.time()
        for t,p in L: h=a.recognize_pcm(p); o.append((*E.cer(t,h),h))
        res[m,n]=(o,(time.time()-t0)/len(L)*1000)
    del a
print('每种条件',len(clips),'句')
for n in C:
    f,i=res['fp32',n],res['int8',n]; N=sum(x[1] for x in f[0]); ef=np.array([x[0] for x in f[0]]); ei=np.array([x[0] for x in i[0]]); d=ei-ef
    bs=[d[rng.integers(0,len(d),len(d))].sum()/N*100 for _ in range(4000)]
    print(f"{n}: 字错率 fp32 {ef.sum()/N*100:.2f}% int8 {ei.sum()/N*100:.2f}%  差 {d.sum()/N*100:+.2f} 点（95% 区间 {np.percentile(bs,2.5):+.2f}~{np.percentile(bs,97.5):+.2f}） 整句全对 {int((ef==0).sum())}/{int((ei==0).sum())}  int8更差 {int((d>0).sum())} 句 更好 {int((d<0).sum())} 句  每句 {f[1]:.0f}/{i[1]:.0f} ms")
