"""RI-RECOVERY-006C-A isolated interpreter and Graphify subprocess boundary."""
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import threading
import time

BASE = Path(__file__).resolve().parent
LANE = BASE.parent
ROOT = LANE.parent.parent
PROJECT = BASE
PYTHON = Path(sys.executable)
SITE = (PYTHON.parent.parent / "Lib/site-packages").resolve()
ENGINE = SITE
GIT_CMD = Path(r"C:\Program Files\Git\cmd")
SYSROOT = Path(r"C:\Windows")
LOG = BASE / "commands.jsonl"
ORIGINAL_RUN = subprocess.run
PERMIT = threading.local()
BOOT = [str(PYTHON), "-I", "-S", "-B", str(BASE/"boot.py")]
LOCK = threading.Lock()

def inside(path):
    if isinstance(path,int) or path is None:
        return
    name = os.fsdecode(path)
    if name.startswith("\\\\?\\") and name[4:6].lower()==BASE.drive.lower() and name[6:7]=="\\":
        name = name[4:]
    p = Path(name).absolute()
    resolved = p.resolve()
    if not resolved.is_relative_to(BASE) or not p.is_relative_to(BASE):
        raise PermissionError(f"Write outside verification directory blocked: {p}")
    for part in (p, *p.parents):
        if part == BASE:
            break
        try:
            if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise PermissionError(f"Reparse path blocked: {part}")
        except FileNotFoundError:
            pass

def asyncio_internal_pair():
    frame = sys._getframe(2)
    while frame is not None:
        if (frame.f_code.co_name in {"socketpair", "_fallback_socketpair"}
                and Path(frame.f_code.co_filename).resolve() == Path(sys.base_prefix, "Lib/socket.py").resolve()):
            return True
        frame = frame.f_back
    return False

def audit(event,args):
    if event == "open":
        path, mode, flags = args
        if (isinstance(flags,int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)) \
           or (mode and any(c in mode for c in "wax+")):
            inside(path)
    elif event == "sqlite3.connect" and str(args[0]) != ":memory:":
        if str(args[0]).startswith("file:"):
            raise PermissionError("SQLite URI blocked")
        inside(args[0])
    elif event in {"os.remove","os.rmdir","os.mkdir","os.chmod","os.utime","os.truncate","shutil.rmtree"}:
        inside(args[0])
    elif event == "os.rename":
        inside(args[0])
        inside(args[1])
    elif event == "os.chdir":
        inside(args[0])
    elif event == "socket.getaddrinfo" and args[0] == "127.0.0.1" and args[1] == 56379:
        return
    elif event in {"os.link","os.symlink","os.system","os.startfile","os.exec",
                   "socket.sendto","socket.getaddrinfo","socket.gethostbyname","socket.gethostbyaddr","socket.getnameinfo"}:
        raise PermissionError(f"Action blocked: {event}")
    elif event in {"socket.connect","socket.bind"}:
        address=args[1]
        if not (isinstance(address,tuple) and address[0] in {"127.0.0.1","::1"} and (asyncio_internal_pair() or (address[1] == 56379))):
            raise PermissionError(f"Network transport blocked: {event}")
    elif event == "subprocess.Popen":
        exe,argv,cwd,_=args
        if getattr(PERMIT,"launching_graphify",False):
            if Path(exe).resolve()!=PYTHON.resolve():
                raise PermissionError(f"Unexpected child interpreter {exe}")
        elif not (Path(exe or "git").name.lower() in {"git","git.exe"} and argv in {"git rev-parse HEAD",'"git" rev-parse HEAD'}):
            raise PermissionError(f"Unexpected child process: {exe} {argv}")
        inside(cwd or os.getcwd())

def env_for(name):
    state=BASE/"state"/name
    profile=state/"profile"
    for p in (state/"temp",state/"data",profile/"roaming",profile/"local",profile/"cache",profile/"config",
              state/"import-corpus"):
        p.mkdir(parents=True,exist_ok=True)
    for file in ("sample.py","sample2.py"):
        dst=state/"import-corpus"/file
        if not dst.exists():
            dst.write_bytes((PROJECT/"graphify-runtime-recon/corpus"/file).read_bytes())
    return {
      "SystemRoot":str(SYSROOT),"WINDIR":str(SYSROOT),"COMSPEC":str(SYSROOT/"System32/cmd.exe"),
      "PATH":os.pathsep.join(map(str,(GIT_CMD,SYSROOT/"System32",SYSROOT))),"PATHEXT":".COM;.EXE;.BAT;.CMD",
      "USERPROFILE":str(profile),"APPDATA":str(profile/"roaming"),"LOCALAPPDATA":str(profile/"local"),
      "XDG_CACHE_HOME":str(profile/"cache"),"XDG_CONFIG_HOME":str(profile/"config"),
      "TEMP":str(state/"temp"),"TMP":str(state/"temp"),"PYTHONDONTWRITEBYTECODE":"1",
      "PYTEST_DISABLE_PLUGIN_AUTOLOAD":"1","PYTHONIOENCODING":"utf-8","PYTHONUTF8":"1",
      "GRAPHIFY_OUT":"graphify-out","GRAPHIFY_BACKEND":"none","GRAPHIFY_NO_AUTO_REFRESH":"1","GRAPHIFY_NO_CTA":"1","GRAPHIFY_QUERY_LOG_DISABLE":"1","GRAPHIFY_NO_TIPS":"1",
      "GIT_OPTIONAL_LOCKS":"0","GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"NUL",
      "GIT_CEILING_DIRECTORIES":str(BASE),"GIT_NO_LAZY_FETCH":"1","GIT_TERMINAL_PROMPT":"0",
      "OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1",
      "RI_VERIFICATION_ROOT":str(BASE),
      "RI_DATABASE_PATH":str(state/"data"/"ri_ledger.db"),"RI_DATA_DIR":str(state/"data"),
      "RI_CODEBASE_PATH":str(state/"import-corpus")}

def record(item):
    with LOCK, LOG.open("a",encoding="utf-8") as f:
        f.write(json.dumps(item,default=str)+"\n")

def output(data, file):
    if data is None:
        return
    if isinstance(data,str):
        file.write_text(data,encoding="utf-8")
    else:
        file.write_bytes(data)

def transport(argv,*args,**kwargs):
    if not isinstance(argv, (tuple,list)):
        return ORIGINAL_RUN(argv,*args,**kwargs)
    if len(argv)>=6 and list(argv[1:5])==["-P","-B","-m","graphify"]:
        mode,target,*options=argv[5:]
        if mode not in {"extract","update","cluster-only"}:
            raise PermissionError(f"Unexpected Graphify command {mode}")
        inside(target)
        if "--out" in options:
            inside(options[options.index("--out")+1])
        effective=BOOT+["graph",*argv[5:]]
    elif list(argv[1:])==["-P","-B","-c","from ri.app import create_app; assert callable(create_app)"]:
        mode,target="import-check",str(BASE)
        effective=BOOT+["import-check"]
    else:
        return ORIGINAL_RUN(argv,*args,**kwargs)
    cwd=kwargs.get("cwd",Path.cwd())
    inside(cwd)
    start=time.perf_counter()
    PERMIT.launching_graphify=True
    event={"kind":"isolated_child","requested_argv":list(argv),"argv":effective,
           "cwd":str(cwd),"case":CASE,"target":str(target),"mode":mode}
    try:
        child=ORIGINAL_RUN(effective,*args,executable=str(PYTHON),**kwargs)
        event["returncode"]=child.returncode
        ident=f"{CASE}-{mode}-{time.time_ns()}"
        out=BASE/"logs"/(ident+".stdout.txt")
        err=BASE/"logs"/(ident+".stderr.txt")
        output(child.stdout,out)
        output(child.stderr,err)
        event.update(stdout=str(out.relative_to(BASE)),stderr=str(err.relative_to(BASE)))
        return child
    except subprocess.CalledProcessError as exc:
        event["returncode"]=exc.returncode
        event["stderr"]=exc.stderr
        raise
    except Exception as exc:
        event["harness_error"]=repr(exc)
        raise
    finally:
        PERMIT.launching_graphify=False
        event["seconds"]=round(time.perf_counter()-start,6)
        record(event)

def is_local_import(name,expected):
    obj=importlib.util.find_spec(name)
    actual=Path(obj.origin).resolve()
    if not actual.is_relative_to(expected):
        raise RuntimeError(f"Unexpected {name} import {actual}")
    return str(actual)

def check_config():
    from ri import config
    paths={"RI_DATABASE_PATH":Path(os.environ["RI_DATABASE_PATH"]).resolve(),
           "RI_DATA_DIR":Path(os.environ["RI_DATA_DIR"]).resolve(),
           "RI_CODEBASE_PATH":Path(os.environ["RI_CODEBASE_PATH"]).resolve()}
    for p in paths.values():
        inside(p)
    if config.WORKSPACE_ROOT!=PROJECT or config.get_db_path()!=paths["RI_DATABASE_PATH"] or \
       config.get_default_codebase_dir()!=paths["RI_CODEBASE_PATH"] or config.get_data_dir()!=paths["RI_DATA_DIR"]:
        raise RuntimeError("RI path guard disagrees with copied config resolution")
    if not (paths["RI_CODEBASE_PATH"]/"sample.py").is_file():
        raise RuntimeError("Default corpus already provisioned guard failed")
    if "ri.app" in sys.modules:
        raise RuntimeError("RI app imported before path validation")
    return {name:str(path) for name,path in paths.items()}

def pytest_run(name):
    import pytest
    statuses={}
    warnings=[]
    class Recorder:
        def pytest_runtest_logreport(self, report):
            statuses.setdefault(report.nodeid,[]).append({"stage":report.when,"outcome":report.outcome,
                                                        "seconds":report.duration})
        def pytest_warning_recorded(self, warning_message, when, nodeid, location):
            warnings.append({"category":warning_message.category.__name__,"message":str(warning_message.message),
                             "when":when,"nodeid":nodeid})
    if name.startswith("independent"):
        temp_root = BASE/"independent/t"
    elif name in {"agy", "p07"}:
        temp_root = BASE/"agy/t"
    else:
        temp_root = BASE/"t"
    temp_root.mkdir(exist_ok=True)
    test_temp=temp_root/str(len(list(temp_root.iterdir())))
    if test_temp.exists():
        raise RuntimeError("Isolated pytest basetemp already exists")
    args=["-q","-ra","--tb=short","-p","no:cacheprovider",
          "--log-file",str(BASE/"state"/name/"pytest.log"),"--basetemp",str(test_temp)]
    if name == "full":
        args.extend((str(PROJECT/"tests"), str(PROJECT/"compat/test_canonical_contract.py")))
    elif name in {"agy", "p07"}:
        sys.path.insert(0, str(BASE/"agy"))
        args.extend(("--candidate-root", str(BASE), "--candidate-label", "RI-009A",
                     str(BASE/"agy/tests/test_v3_source_identity.py")))
        if name == "p07":
            args.extend(("-k", "test_p07"))
    elif name in {"independent", "independent-clarified"}:
        sys.path.insert(0, str(BASE/"independent"))
        tests = BASE/"independent/tests"
        args.extend(("--candidate-root", str(BASE), "--candidate-label", "RI-009A"))
        if name == "independent":
            args.extend(str(tests/file) for file in (
                "test_adversarial_evidence_contract.py", "test_cross_component_persistence.py",
                "test_oracle_conformance.py",
            ))
        else:
            args.extend((str(tests/"clarified"), str(tests/"test_oracle_conformance.py")))
    else:
        args.append(str(PROJECT/"tests"/name))
    start=time.perf_counter()
    result=pytest.main(args,plugins=[Recorder()])
    work={"pytest_args":args,"exit":int(result),"elapsed_seconds":round(time.perf_counter()-start,6),
          "items":statuses,"warnings":warnings}
    (BASE/"reports"/f"{name}.results.json").write_text(json.dumps(work,indent=2),encoding="utf-8")
    return result

def main():
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise RuntimeError("Non-mutating root interpreter isolation not enabled")
    sys.path.insert(0, str(BASE))
    from runtime_identity import qualified_site, verify_graphify
    if qualified_site() != SITE:
        raise RuntimeError("Verification site-packages does not match the selected interpreter")
    sys.addaudithook(audit)
    sys.path.insert(1, str(SITE))
    verify_graphify(SITE)
    if sys.argv[1]=="import-check":
        from ri.app import create_app
        assert callable(create_app)
        return 0
    if sys.argv[1]=="graph":
        is_local_import("graphify",ENGINE)
        import graphify
        sys.argv=["graphify",*sys.argv[2:]]
        runpy.run_module("graphify",run_name="__main__")
        return 0
    global CASE
    CASE=sys.argv[1]
    if not CASE or any(x in CASE for x in ("/","\\",":","..")):
        raise ValueError("Unsafe case label")
    overrides=env_for(CASE)
    for key in ("RI_TEST_POSTGRES_URL", "RI_TEST_REDIS_URL"):
        if key in os.environ:
            overrides[key] = os.environ[key]
    os.environ.clear()
    os.environ.update(overrides)
    subprocess.run=transport
    locations={name:is_local_import(name,folder) for name,folder in
               (("ri",PROJECT),("graphify",ENGINE),("fastapi",SITE),("pytest",SITE),("httpx",SITE))}
    paths=check_config()
    identity={"interpreter":sys.executable,"python":sys.version,"imports":locations,"paths_before_app_import":paths,
       "graphify_version":importlib.metadata.version("graphifyy"),"fastapi_version":importlib.metadata.version("fastapi"),
       "pytest_version":importlib.metadata.version("pytest"),"environment":{key:value for key,value in overrides.items() if not key.endswith("_URL")}}
    (BASE/"state"/CASE/"environment.json").write_text(json.dumps(identity,indent=2),encoding="utf-8")
    if CASE=="preflight":
        print(json.dumps(identity,indent=2))
        return 0
    if CASE == "product-evidence":
        runpy.run_path(str(BASE/"product_evidence.py"),run_name="__main__")
        return 0
    if CASE in {"full", "independent", "independent-clarified", "agy", "p07"} or CASE.startswith("test_"):
        return pytest_run(CASE)
    raise ValueError(f"Unknown test run {CASE}")

if __name__=="__main__":
    raise SystemExit(main())
