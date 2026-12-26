"""Record exact top-level invocations of copied RI verification."""
import json
from pathlib import Path
import os
import subprocess
import sys
import time

BASE=Path(__file__).resolve().parent
ROOT=BASE.parent.parent.parent
sys.path.insert(0, str(BASE))
PYTHON=Path(sys.executable)
logs=BASE/"logs"
logs.mkdir(exist_ok=True)
state=BASE/"state"
state.mkdir(exist_ok=True)
env={"SystemRoot":r"C:\Windows","WINDIR":r"C:\Windows","TEMP":str(state),"TMP":str(state),
     "PYTHONDONTWRITEBYTECODE":"1","GIT_OPTIONAL_LOCKS":"0"}
for key in ("RI_TEST_POSTGRES_URL", "RI_TEST_REDIS_URL"):
    if key in os.environ:
        env[key]=os.environ[key]
failed=0
for name in sys.argv[1:]:
    cmd=[str(PYTHON),"-I","-S","-B","-u",str(BASE/"boot.py"),name]
    started=time.perf_counter()
    run=subprocess.run(cmd,cwd=BASE,env=env,capture_output=True,timeout=600)
    elapsed=round(time.perf_counter()-started,6)
    out=logs/(name+".stdout.txt")
    err=logs/(name+".stderr.txt")
    out.write_bytes(run.stdout)
    err.write_bytes(run.stderr)
    with (BASE/"commands.jsonl").open("a",encoding="utf-8") as f:
        f.write(json.dumps({"kind":"top_level","case":name,"argv":cmd,"cwd":str(BASE),"seconds":elapsed,
                            "returncode":run.returncode,"stdout":str(out.relative_to(BASE)),
                            "stderr":str(err.relative_to(BASE))})+"\n")
    print(f"{name} exit={run.returncode} wall={elapsed}s",flush=True)
    if run.returncode:
        failed=run.returncode
        print(run.stdout.decode("utf-8","replace")[-1100:])
        print(run.stderr.decode("utf-8","replace")[-1600:])
        if name=="preflight":
            raise SystemExit(run.returncode)

raise SystemExit(failed)
