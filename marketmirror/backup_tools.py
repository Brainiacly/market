# /marketmirror/backup_tools.py
"""Verified local dump and optional encrypted copy into a configured synced folder."""
import os, shutil, subprocess, hashlib, gzip, warnings
from pathlib import Path
from datetime import datetime,timezone,timedelta
from .config import ROOT

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def backup():
    folder=ROOT/'runtime'/'backups';folder.mkdir(parents=True,exist_ok=True)
    dest=folder/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.sql');tmp=dest.with_suffix('.tmp')
    env=dict(os.environ,MYSQL_PWD=os.environ['MM_DB_PASSWORD'])
    try:
        with tmp.open('wb') as f:
            subprocess.run(['mysqldump','--single-transaction','--no-tablespaces','--set-gtid-purged=OFF','-h',os.getenv('MM_DB_HOST','127.0.0.1'),'-P',os.getenv('MM_DB_PORT','3306'),'-u',os.environ['MM_DB_USER'],os.getenv('MM_DB_NAME','marketmirror')],env=env,stdout=f,check=True)
        if tmp.stat().st_size==0:raise RuntimeError('Empty backup')
        tmp.replace(dest)
    finally:tmp.unlink(missing_ok=True)
    if os.getenv('MM_SECONDARY_BACKUP_ENABLED','false').lower()=='true':
        try:
            from cryptography.fernet import Fernet
            configured=os.environ['MM_BACKUP_DIR'];second=Path(configured).resolve()
            if second.is_relative_to((ROOT/'runtime').resolve()) or not second.is_dir():raise ValueError('Secondary location unavailable or inside runtime')
            if not os.getenv('MM_BACKUP_KEY'):raise ValueError('Missing encryption key')
            data=Fernet(os.environ['MM_BACKUP_KEY'].encode()).encrypt(gzip.compress(dest.read_bytes()))
            target=second/(dest.name+'.gz.fernet');staged=target.with_suffix('.tmp');staged.write_bytes(data);staged.replace(target)
            if hashlib.sha256(data).hexdigest()!=digest(target):raise RuntimeError('Secondary checksum mismatch')
            # Local synced folder verification is not remote Drive verification.
        except Exception as exc:
            warnings.warn('Secondary backup failed: '+type(exc).__name__)
            try:
                from .repository import Repository
                from .config import database_url
                repo=Repository.connect(database_url());repo.event('backup_failed','Secondary backup unavailable; local copy retained');repo.engine.dispose()
            except Exception:pass
    cutoff=(datetime.now(timezone.utc)-timedelta(days=90)).timestamp()
    for old in folder.glob('*.sql'):
        if old!=dest and old.stat().st_mtime<cutoff and not old.name.startswith('rebuild-'):old.unlink()
    return dest
