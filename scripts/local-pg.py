"""Exercise the product tests only on a newly initialized private PostgreSQL 19 instance."""
from pathlib import Path
import os, secrets, socket, subprocess, sys, tempfile

root=Path(__file__).resolve().parents[1]
tools=Path('D:/PostgreSQL19/postgresql-19.0-4-x64/bin')
port=55471
with socket.socket() as check:
    check.bind(('127.0.0.1',port))
run=Path(tempfile.mkdtemp(dir=root/'backend/tmp',prefix='pg-'))
print(run,flush=True)
db=run/'data'
env={k:v for k,v in os.environ.items() if not k.startswith(('PG','RI_'))}
env.update(PGUSER='ri_test',PGHOST='127.0.0.1',PGPORT=str(port),PGPASSWORD=secrets.token_hex(24))
def cmd(name,*args,**opts):
    return subprocess.run([tools/(name+'.exe'),*args],env=env,cwd=run,check=True,**opts)
cmd('postgres','--version')
with tempfile.NamedTemporaryFile(dir=run,delete_on_close=False) as password:
    password.write(env['PGPASSWORD'].encode()+bytes([10]))
    password.close()
    cmd('initdb','-D',db,'-U','ri_test','--auth=scram-sha-256','--locale=C','-E','UTF8','--pwfile='+password.name)
cmd('pg_ctl','-D',db,'-l',run/'pg.log','-o',f'-h 127.0.0.1 -p {port} -c shared_buffers=32MB -c max_connections=24','-w','start')
try:
    cmd('createdb','ri_product_parity')
    env.update(RI_TEST_POSTGRES_URL='postgresql://ri_test@127.0.0.1:55471/ri_product_parity',
               RI_TEST_PYTHON=sys.executable)
    subprocess.run(['pwsh','-NoProfile','-File','scripts/verify.ps1',run.name+'-tests','tests/test_persistence_parity.py'],
                   env=env,cwd=root,check=True)
finally:
    cmd('pg_ctl','-D',db,'-m','fast','-w','stop')
with socket.socket() as check:
    assert check.connect_ex(('127.0.0.1',port))!=0
print('Closed private fixture')
