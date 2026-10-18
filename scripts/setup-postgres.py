#!/usr/bin/env python3
"""Initialize/start a loopback-only PostgreSQL cluster for the local guide database."""
import argparse,json,os,secrets,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from genshin_assistant.ai.rag.postgres import default_settings_path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir',type=Path,default=Path('/opt/homebrew/opt/postgresql@17/bin'))
    parser.add_argument('--data-root',type=Path,default=ROOT/'.postgres')
    parser.add_argument('--settings',type=Path,default=default_settings_path())
    parser.add_argument('--port',type=int,default=55432)
    args=parser.parse_args()
    if not 1024<=args.port<=65535:parser.error('Invalid local port')
    binary=lambda name:str(args.bin_dir/(name+('.exe' if os.name=='nt' else '')))
    base=args.data_root.resolve();base.mkdir(mode=0o700,parents=True,exist_ok=True)
    socket=base/'socket';socket.mkdir(mode=0o700,exist_ok=True)
    cluster=base/'cluster'
    if not (cluster/'PG_VERSION').exists():
        subprocess.run([binary('initdb'),'-D',str(cluster),'--encoding=UTF8','--locale=C','--auth-local=trust','--auth-host=scram-sha-256'],check=True,stdout=subprocess.DEVNULL)
        with (cluster/'postgresql.conf').open('a') as handle:
            handle.write(f"\nlisten_addresses = '127.0.0.1'\nport = {args.port}\nunix_socket_directories = '{str(socket).replace(chr(39),chr(39)*2)}'\nunix_socket_permissions = 0700\n")
    status=subprocess.run([binary('pg_ctl'),'-D',str(cluster),'status'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if status.returncode:
        subprocess.run([binary('pg_ctl'),'-D',str(cluster),'-l',str(base/'postgres.log'),'-w','start'],check=True,stdout=subprocess.DEVNULL)
    import psycopg
    from psycopg import sql
    with psycopg.connect(host=str(socket),port=args.port,dbname='postgres',autocommit=True) as admin:
        exists=admin.execute("SELECT 1 FROM pg_roles WHERE rolname='genshin_rag'").fetchone()
        if not exists:
            password=secrets.token_urlsafe(32)
            admin.execute(sql.SQL('CREATE ROLE genshin_rag LOGIN PASSWORD {}').format(sql.Literal(password)))
        elif args.settings.is_file():password=json.loads(args.settings.read_text())['password']
        else:raise SystemExit('Role already exists without a settings file; supply existing connection settings rather than resetting credentials.')
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname='genshin_rag'").fetchone():admin.execute('CREATE DATABASE genshin_rag OWNER genshin_rag')
    with psycopg.connect(host=str(socket),port=args.port,dbname='genshin_rag',autocommit=True) as admin:
        admin.execute('CREATE EXTENSION IF NOT EXISTS vector')
    settings={'host':'127.0.0.1','port':args.port,'dbname':'genshin_rag','user':'genshin_rag','password':password}
    # Test credentials before saving; do not emit DSNs or passwords.
    with psycopg.connect(**settings,connect_timeout=5) as connection:
        version=connection.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
    args.settings.parent.mkdir(parents=True,exist_ok=True)
    descriptor=os.open(args.settings,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(descriptor,'w') as handle:json.dump(settings,handle)
    args.settings.chmod(0o600)
    print(f'PostgreSQL ready at 127.0.0.1:{args.port}; pgvector {version}; settings: {args.settings}')
    print('After reboot, run this command again to start the existing cluster.')

if __name__=='__main__':main()
