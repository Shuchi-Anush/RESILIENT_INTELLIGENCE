"""One loopback-only model experiment. No downloads or global setting changes."""
import hashlib, json, os, socket, sys, time, pathlib, subprocess, shutil, tempfile
import httpx

pid=sys.argv[1]
assert len(pid)==12 and all(c in "0123456789abcdef" for c in pid)
model="qwen2:1.5b"
store=pathlib.Path("E:/Ollama/models")
manifest=json.loads((store/'manifests/registry.ollama.ai/library/qwen2/1.5b').read_bytes())
for layer in [*manifest['layers'],manifest['config']]:
    assert (store/'blobs'/layer['digest'].replace(':','-')).stat().st_size==layer['size']
print('model',manifest['layers'][0]['digest'],manifest['layers'][0]['size'])
with socket.socket() as s:s.bind(('127.0.0.1',11439))
home=pathlib.Path(tempfile.mkdtemp(dir=pathlib.Path('backend/tmp').resolve(),prefix='model-'))
private=home/'models'
for sub in ['blobs','manifests/registry.ollama.ai/library/qwen2']:(private/sub).mkdir(parents=True)
for layer in [*manifest['layers'],manifest['config']]:
    file=layer['digest'].replace(':','-')
    shutil.copyfile(store/'blobs'/file,private/'blobs'/file)
    with (private/'blobs'/file).open('rb') as handle:
        assert 'sha256:'+hashlib.file_digest(handle,'sha256').hexdigest()==layer['digest']
(private/'manifests/registry.ollama.ai/library/qwen2/1.5b').write_text(json.dumps(manifest))
env=dict(os.environ,OLLAMA_MODELS=str(private),HOME=str(home),USERPROFILE=str(home),OLLAMA_NO_CLOUD="1",
         OLLAMA_HOST="127.0.0.1:11439",OLLAMA_NUM_PARALLEL="1",OLLAMA_MAX_LOADED_MODELS="1",OLLAMA_KEEP_ALIVE="0",
         CUDA_VISIBLE_DEVICES="-1",ROCR_VISIBLE_DEVICES="-1")
proc=subprocess.Popen(['ollama','serve'],env=env,creationflags=subprocess.CREATE_NO_WINDOW,
                      stdout=(home/'serve.log').open('xb'),stderr=subprocess.STDOUT)
try:
    with httpx.Client(trust_env=False,timeout=50.0) as client:
        for _ in range(100):
            if proc.poll() is not None:raise RuntimeError("Model server stopped")
            try:
                tags=client.get("http://127.0.0.1:11439/api/tags").raise_for_status().json()
                break
            except httpx.ConnectError:time.sleep(.15)
        else:raise RuntimeError("Local model never became ready")
        assert [t['name'] for t in tags['models']]==[model],tags.keys()
        print(client.get("http://127.0.0.1:11439/api/version").json(),flush=True)
    def ask(q):
        data=json.loads(subprocess.check_output([sys.executable,'-IB','backend/cli.py','ask',pid,q,'--ollama'],timeout=100))
        print(json.dumps(data),flush=True)
        return data
    yes=ask("Who calls run_graphify_update?")
    no=ask("Where is ZzMissingXYZ defined?")
    assert yes['provider']=='ollama' and yes['model_used']==model and yes['outcome']=='evidence'
    assert yes['facts'][0]['citation']['line']==293 and yes['facts'][0]['citation']['path']=='ri/live_pipeline.py'
    assert not no['facts'] and no['outcome']=='unknown'
finally:
    if proc.poll() is None:proc.terminate()
    proc.wait(timeout=20)
    with socket.socket() as s:assert s.connect_ex(('127.0.0.1',11439))!=0
    print("owned server stopped")
