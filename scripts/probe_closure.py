"""Qualify the closure API, CLI, MCP, Git/watcher and optionally local inference.

Run from the shared app root with the qualified Extended interpreter and free
loopback ports 8153 and 11439. All writable files are in a new local fixture.
"""
import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import time
from zipfile import ZipFile

import httpx
import uvicorn

APP = Path(__file__).resolve().parents[1]
MODEL = "qwen2:1.5b"
ANSWER = "Who calls run_graphify_update?"
UNKNOWN = "Where is ZzMissingXYZ defined?"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check_port(port):
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def signatures(db):
    tables = "assertions beliefs ledger_binding derived_beliefs derived_pending ri_engine_state".split()
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as sql:
        return {t: sha256(json.dumps(sorted(sql.execute(f"SELECT * FROM {t}").fetchall(),
                                           key=repr)).encode()).hexdigest() for t in tables}


def stage_model(run):
    home = run/"ollama"
    private = home/"models"
    original = Path("E:/Ollama/models")
    manifest_rel = Path("manifests/registry.ollama.ai/library/qwen2/1.5b")
    manifest = json.loads((original/manifest_rel).read_bytes())
    (private/manifest_rel).parent.mkdir(parents=True)
    (private/"blobs").mkdir()
    for layer in [*manifest["layers"], manifest["config"]]:
        name = layer["digest"].replace(":","-")
        target = private/"blobs"/name
        shutil.copyfile(original/"blobs"/name, target)
        from hashlib import file_digest
        with target.open("rb") as f:
            assert "sha256:"+file_digest(f,"sha256").hexdigest() == layer["digest"]
    (private/manifest_rel).write_text(json.dumps(manifest), encoding="utf8")
    env = dict(os.environ, OLLAMA_MODELS=str(private), HOME=str(home), USERPROFILE=str(home),
               OLLAMA_NO_CLOUD="1", OLLAMA_HOST="127.0.0.1:11439",
               OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_KEEP_ALIVE="0",
               CUDA_VISIBLE_DEVICES="-1", ROCR_VISIBLE_DEVICES="-1")
    with (home/"serve.log").open("xb") as log:
        proc = subprocess.Popen(["ollama","serve"], cwd=home, env=env, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    return proc, manifest["layers"][0]["digest"]


def stop_model(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=25)
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1",11439)) != 0


async def mcp_read(project, pin, want):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    settings = StdioServerParameters(command=sys.executable, args=["-IB",str(APP/"backend/cli.py"),"mcp",project])
    async with stdio_client(settings) as streams, ClientSession(*streams) as c:
        await c.initialize()
        tools = await c.list_tools()
        assert {tool.name for tool in tools.tools} == {"ri_context", "ri_snapshot"}
        good = await c.call_tool("ri_context", {"operation":"research", **pin})
        bad = await c.call_tool("ri_context", {"operation":"research", **pin,
                                              "snapshot_sequence":pin["snapshot_sequence"]+1})
        assert not good.is_error and bad.is_error
        result = json.loads(good.content[0].text)
        assert result["project_id"] == project and result["data"]["receipt"] == want
        return {"tools":[tool.name for tool in tools.tools],"research":result,"stale_rejected":True}


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--ollama",action="store_true")
    params=args.parse_args()
    check_port(8153)
    if params.ollama:
        check_port(11439)
    tmp=APP/"backend/tmp"
    tmp.mkdir(exist_ok=True)
    run=Path(tempfile.mkdtemp(prefix="cl-",dir=tmp))
    print(run,flush=True)
    origin=run/"sample"
    origin.mkdir()
    with ZipFile(APP/"scripts/review-source.zip") as z:
        spec=json.loads((APP/"scripts/review-source.json").read_bytes())
        assert set(spec["sources"]) == set(z.namelist())
        for name, row in spec["sources"].items():
            out=origin/name
            assert out.resolve().is_relative_to(origin)
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(z.read(name))
            assert digest(out)==row["sha256"]
    hooks=run/"hooks"
    hooks.mkdir()
    git_options=["git","-C",str(origin),"-c","user.name=RI fixture",
                 "-c","user.email=ri.invalid@example.invalid","-c",f"core.hooksPath={hooks}"]

    def git(*cmd):
        return subprocess.check_output([*git_options,*cmd],env=env,text=True,stderr=subprocess.STDOUT).strip()

    env={k:v for k,v in os.environ.items() if not k.startswith(("RI_","GRAPHIFY_","OLLAMA_","GIT_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_ALLOW_PROTOCOL="",
               RI_PROJECTS_DIR=str(run/"projects"),RI_IMPORT_ROOTS=str(origin),
               RI_DATA_DIR=str(run/"data"),RI_DATABASE_PATH=str(run/"data"/"root.db"),
               RI_CODEBASE_PATH=str(run/"empty"),RI_REDIS_ENABLED="0",GRAPHIFY_NO_AUTO_REFRESH="1",
               GRAPHIFY_BACKEND="none",GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0",
               GRAPHIFY_QUERY_LOG_DISABLE="1",GRAPHIFY_OUT="graphify-out",
               MPLCONFIGDIR=str(run/"mpl"),OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
    if params.ollama:
        env.update(RI_OLLAMA_MODEL=MODEL,RI_OLLAMA_PORT="11439")
    (run/"empty").mkdir()
    os.environ.update(env)
    for key in list(os.environ):
        if key.startswith(("RI_","GRAPHIFY_","GIT_","OLLAMA_")) and key not in env:
            del os.environ[key]
    sys.path.insert(0,str(APP/"backend"))
    from ri.product import create_product_app
    cli_path=APP/"backend/cli.py"

    def cli(*cmd, expect=0):
        result=subprocess.run([sys.executable,"-IB",cli_path,*cmd],capture_output=True,text=True,
                              timeout=150,check=False)
        assert result.returncode==expect,(cmd,result.stderr)
        return json.loads(result.stdout if expect==0 else result.stderr)

    git("init","-b","main")
    git("add","ri","tests")
    git("commit","-m","Disposable baseline")
    base_sha=git("rev-parse","HEAD")
    app=create_product_app()
    server=uvicorn.Server(uvicorn.Config(app, host="127.0.0.1",port=8153,log_level="warning",
                                         timeout_graceful_shutdown=20))
    worker=Thread(target=server.run)
    worker.start()
    model=None
    result={"fixture":str(run),"base_commit":base_sha}
    try:
        with httpx.Client(base_url="http://127.0.0.1:8153/api/projects",timeout=120,trust_env=False) as c:
            def get(path):
                return c.get(path).raise_for_status().json()

            def post(path,data=None):
                return c.post(path,json=data or {}).raise_for_status().json()

            for _ in range(150):
                if server.started:
                    break
                if not worker.is_alive():
                    raise RuntimeError("RI exited before becoming ready")
                time.sleep(.1)
            else:
                raise TimeoutError("RI startup")
            project=cli("import",str(origin))["id"]
            prefix="/"+project
            cli("index",project)
            guide=cli("guide",project)
            pin={key:guide["snapshot"][key] for key in ("snapshot_sequence","snapshot_hash")}
            assert guide["freshness"]=="current" and guide["snapshot"]["graphify_version"]=="0.9.133"
            proof=cli("ask",project,ANSWER)
            citation=proof["facts"][0]["citation"]
            assert citation["line"]==293 and citation["path"]=="ri/live_pipeline.py"
            assert citation["sha256"]==digest(origin/citation["path"])
            result["grounding"]=citation
            db=(run/"projects"/project/"ledger.db")
            if params.ollama:
                initial=signatures(db)
                model,model_digest=stage_model(run)
                with httpx.Client(timeout=45,trust_env=False) as local:
                    for _ in range(100):
                        if model.poll() is not None:
                            raise RuntimeError("Owned model server exited")
                        try:
                            tags=local.get("http://127.0.0.1:11439/api/tags").raise_for_status().json()
                            break
                        except httpx.ConnectError:
                            time.sleep(.15)
                    else:
                        raise TimeoutError("Ollama readiness")
                    assert [m["name"] for m in tags["models"]]==[MODEL]
                    version=local.get("http://127.0.0.1:11439/api/version").raise_for_status().json()
                grounded=cli("ask",project,ANSWER,"--ollama")
                refused=cli("ask",project,UNKNOWN,"--ollama")
                assert grounded["outcome"]=="evidence" and grounded["provider"]=="ollama" and grounded["model_used"]==MODEL
                assert grounded["facts"][0]["citation"]==citation
                assert refused["outcome"]=="unknown" and not refused["facts"] and refused["model_used"] is None
                stop_model(model)
                fallback=cli("ask",project,ANSWER,"--ollama")
                assert fallback["outcome"]=="evidence" and fallback["provider"]=="structural"
                assert fallback["model_used"] is None and fallback["fallback_reason"]
                assert fallback["facts"][0]["citation"]==citation
                assert initial==signatures(db)
                result["ollama"]={"version":version,"model_blob":model_digest,"grounded":grounded,
                                  "unknown":refused,"fallback_after_owned_stop":fallback,"ledger_equal":True}
                print("Model grounding, refusal, fallback and six tables verified",flush=True)
            formats=["offline-html","offline-canvas","graphml","obsidian","wiki","tree","callflow-html","cypher","svg"]
            result["exports"]={}
            for kind in formats:
                url=prefix+"/workspace/api/graphify/exports/"+kind
                receipt=post(url)
                data=c.get(url).raise_for_status().content
                assert sha256(data).hexdigest()==receipt["sha256"]
                assert all(receipt["snapshot"][k]==v for k,v in pin.items())
                result["exports"][kind]={"sha256":receipt["sha256"],"bytes":len(data),"snapshot":receipt["snapshot"]}
            hook=hooks/"post-commit"
            hook_out=run/"hook-changes.json"
            hook_command = " ".join(map(shlex.quote, (sys.executable, "-IB", str(cli_path), "changes", project)))
            hook.write_text(f"#!/bin/sh\n{hook_command} > {shlex.quote(str(hook_out))}\n", encoding="utf8", newline="\n")
            edited=origin/"ri/live_demo.py"
            edited.write_bytes(edited.read_bytes()+b"\n\n# Disposable proposal for RI change impact.\n")
            git("add","ri/live_demo.py")
            git("commit","-m","Disposable review change")
            head_sha=git("rev-parse","HEAD")
            assert git("diff","--name-only",base_sha,head_sha)=="ri/live_demo.py"
            assert json.loads(hook_out.read_bytes())["modified"]==["ri/live_demo.py"]
            pr=cli("review",project,head_sha)
            assert [file["path"] for file in pr["impact"]["files"]] == ["ri/live_demo.py"]
            cli("review",project,base_sha,expect=1)
            result["review"]={"base_commit":base_sha,"head_commit":head_sha,"impact":pr,"explicit_git_hook":True}
            post(prefix+"/watch/start",{"auto_reconcile":True,"debounce_seconds":2})
            end=time.monotonic()+100
            while time.monotonic()<end:
                state=get(prefix+"/watch")
                guide=get(prefix+"/v1/guide")
                if guide["health"]=="ready" and guide["freshness"]=="current" and \
                        guide["snapshot"]["snapshot_sequence"]>pin["snapshot_sequence"]:
                    break
                if state["last_error"]:
                    raise RuntimeError(state["last_error"])
                time.sleep(.5)
            else:
                raise TimeoutError("Watcher did not commit refreshed snapshot")
            post(prefix+"/watch/stop")
            research=cli("research",project)
            assert research["data"]["receipt_status"]=="current"
            recorded=research["data"]["receipt"]
            actual={k:research["snapshot"][k] for k in pin}
            result["mcp"]=asyncio.run(mcp_read(project,actual,recorded))
            skill_root=run/"agent-host/.agents/skills/ri-context"
            skill_root.mkdir(parents=True)
            skill=APP/"skills/ri-context/SKILL.md"
            installed=skill_root/skill.name
            shutil.copyfile(skill,installed)
            assert digest(installed)==digest(skill)
            assert cli("research",project)["data"]["receipt"]==recorded
            archived=run/"disabled-ri-context-SKILL.md"
            installed.rename(archived)
            assert not installed.exists() and digest(archived)==digest(skill)
            result["skill"]={"project_local_install_and_removal":True,"manual_invocation":True,
                             "automatic_host_activation":"unverified","sha256": digest(archived)}
            result["watcher"]=state
    finally:
        if model is not None:
            stop_model(model)
        server.should_exit=True
        worker.join(timeout=40)
        result["server_stopped"]=not worker.is_alive()
        with (run/"result.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2)
        assert result["server_stopped"]
        with socket.socket() as probe:
            assert probe.connect_ex(("127.0.0.1",8153))!=0
    print("Closure integration verified",flush=True)


if __name__ == "__main__":
    main()

