# /scripts/setup_authenticator.py
"""Run locally with the server stopped. Generates an authenticator setup key; never logs it."""
import base64, getpass, os, secrets, re
from pathlib import Path
from sqlalchemy import delete
from marketmirror.config import ROOT, database_url
from marketmirror.repository import Repository
from marketmirror.sql.schema import admin_sessions, automation_settings
from marketmirror.totp import code_at, counter_now, match

def main():
    path=ROOT/'.env'
    if not path.is_file():raise SystemExit('Create the local .env first.')
    if input('Server stopped? Type SETUP to create/replace the administrator authenticator: ')!='SETUP':return
    secret=base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')
    print('In your authenticator app add a time-based account named Market Mirror:admin. Enter this key manually: '+secret)
    if match(secret,getpass.getpass('Enter the current six-digit authenticator code: ')) is None:raise SystemExit('Code not verified; no changes made.')
    repo=Repository.connect(database_url());repo.initialize()
    try:
        with repo.engine.begin() as c:
            c.execute(delete(admin_sessions));c.execute(delete(automation_settings).where(automation_settings.c.key=='totp:admin'))
        before=path.read_text(encoding='utf-8-sig');after=re.sub(r'^\s*MM_ADMIN_TOTP_(?:SECRET|ENABLED)=.*$', '',before,flags=re.M).rstrip()+'\nMM_ADMIN_TOTP_SECRET='+secret+'\nMM_ADMIN_TOTP_ENABLED=true\n'
        temp=path.with_name('.env.totp.tmp');temp.write_text(after,encoding='utf-8');os.chmod(temp,0o600);temp.replace(path)
    finally:repo.engine.dispose()
    print('Authenticator configured. Restart the server. Previous sessions revoked.')
if __name__=='__main__':main()
