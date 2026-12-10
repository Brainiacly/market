# /scripts/rebuild_db.py
"""Prepare and verify a replay manifest BEFORE destructive SQL. Run with service stopped."""
import argparse,hashlib,json,os,subprocess,getpass
from pathlib import Path
from datetime import datetime,timezone
from marketmirror.config import ROOT,database_url
from marketmirror.repository import Repository
from marketmirror.providers import adapters,validate
from marketmirror.backup_tools import backup

def prepare(repo):
    sources,_=repo.snapshot(); by_key={a.key:a for a in adapters()}; records=[]
    if not sources:raise RuntimeError('No original source manifest in current DB. Do not destroy existing database.')
    for source in sources:
        key=source['key']; checksum=source['sha256']; path=ROOT/'runtime'/'raw'/(checksum+'.bin')
        if key not in by_key or not path.is_file():raise RuntimeError('Missing original data for '+key)
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=checksum:raise RuntimeError('Raw file checksum mismatch: '+key)
        adapter=by_key[key]; rows=adapter.parse(raw);validate(rows,key,allow_gaps=True)
        records.append({'key':key,'url':source['url'],'sha256':checksum,'retrieved_at':source['retrieved_at'].isoformat(),'rows':len(rows)})
    archive=backup();preserved=archive.with_name('rebuild-'+archive.name);archive.replace(preserved);archive=preserved;stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S'); manifest=ROOT/'runtime'/'backups'/('rebuild-'+stamp+'.json')
    manifest.write_text(json.dumps({'backup':str(archive),'sources':records},indent=2),encoding='utf8')
    return manifest

def replay(repo,manifest):
    by_key={a.key:a for a in adapters()}; data=json.loads(manifest.read_text()); pending=[]
    for item in data['sources']:
        raw=(ROOT/'runtime'/'raw'/(item['sha256']+'.bin')).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=item['sha256']:raise RuntimeError('Raw checksum mismatch')
        a=by_key[item['key']];rows=a.parse(raw);validate(rows,a.key,allow_gaps=True)
        if len(rows)!=item['rows']:raise RuntimeError('Replay row mismatch')
        record={k:v for k,v in item.items() if k!='rows'};record['retrieved_at']=datetime.fromisoformat(record['retrieved_at']);pending.append((record,rows))
    for record,rows in pending:repo.replace(record,rows)
    print('Replay complete:',sum(len(rows) for _,rows in pending),'observations')

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','replay']);p.add_argument('--manifest',type=Path);args=p.parse_args()
    repo=Repository.connect(database_url());repo.initialize()
    try:
        if args.action=='prepare':print(prepare(repo))
        else:
            if not args.manifest:raise SystemExit('--manifest required')
            replay(repo,args.manifest)
    finally:repo.engine.dispose()
if __name__=='__main__':main()
