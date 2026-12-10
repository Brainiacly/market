# /marketmirror/auth.py
"""Database-backed local administrator authentication. Store no plaintext secrets."""
import hashlib
import hmac
import secrets
from datetime import timedelta
from sqlalchemy import select, insert, update, delete
from .repository import now
from .sql.schema import admins, admin_sessions


def password_hash(password):
    salt=secrets.token_hex(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()
    return f'pbkdf2_sha256$600000${salt}${digest}'


def password_matches(password, encoded):
    kind, rounds, salt, digest=encoded.split('$')
    if kind!='pbkdf2_sha256' or rounds!='600000': return False
    actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),int(rounds)).hex()
    return hmac.compare_digest(actual,digest)


def token_hash(token):
    # Domain separation invalidates every password-only session from older builds.
    from .totp import required
    mode='totp' if required() else 'local'
    return hashlib.sha256(('marketmirror:session:v3:'+mode+':'+token).encode()).hexdigest()


def bootstrap(repo,password):
    with repo.engine.begin() as c:
        missing=c.execute(select(admins.c.username).where(admins.c.username=='admin')).first() is None
        if missing and password:
            if len(password)<12 or password.casefold() in ('admin123!','password123!'):
                raise ValueError('Choose a unique administrator password of at least 12 characters in .env')
            c.execute(insert(admins).values(username='admin',password_hash=password_hash(password),failures=0,created_at=now()))
    if missing and not password: raise ValueError('Set MM_ADMIN_PASSWORD for initial administrator setup')


def login(repo,username,password,code=None):
    import os
    from . import totp
    from .sql.schema import automation_settings
    secret=os.getenv("MM_ADMIN_TOTP_SECRET", "")
    token=None
    with repo.engine.begin() as c:
        record=c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().first()
        if record is not None and not (record['locked_until'] and record['locked_until']>now()):
            key='totp:'+username
            prior=c.execute(select(automation_settings.c.payload).where(automation_settings.c.key==key).with_for_update()).scalar_one_or_none()
            password_ok=password_matches(password,record['password_hash'])
            required=totp.required()
            counter=totp.match(secret,code,(prior or {}).get('counter',-1)) if password_ok and required else None
            if not password_ok or (required and counter is None):
                failures=(0 if record['locked_until'] and record['locked_until']<=now() else record['failures'])+1
                c.execute(update(admins).where(admins.c.username==username).values(failures=failures,locked_until=now()+timedelta(minutes=15) if failures>=5 else None))
            else:
                c.execute(update(admins).where(admins.c.username==username).values(failures=0,locked_until=None))
                if required:
                    value={'counter':counter}
                    if prior is None:c.execute(insert(automation_settings).values(key=key,payload=value))
                    else:c.execute(update(automation_settings).where(automation_settings.c.key==key).values(payload=value))
                token=create_session(c,username)
    return token


def session(repo,token):
    if not token: return None
    with repo.engine.connect() as c:
        row=c.execute(select(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token),admin_sessions.c.expires_at>now())).mappings().first()
        return dict(row) if row else None


def logout(repo,token):
    with repo.engine.begin() as c: c.execute(delete(admin_sessions).where(admin_sessions.c.token_hash==token_hash(token)))


def change_password(repo,username,old,new):
    if len(new)<12 or len(new)>256: raise ValueError('New password must contain 12–256 characters')
    with repo.engine.begin() as c:
        row=c.execute(select(admins).where(admins.c.username==username).with_for_update()).mappings().one()
        matches=password_matches(old,row['password_hash'])
        if matches:
            c.execute(update(admins).where(admins.c.username==username).values(password_hash=password_hash(new)))
            c.execute(delete(admin_sessions).where(admin_sessions.c.username==username))
    if not matches: raise ValueError('Incorrect current password')


def create_session(c,username):
    c.execute(delete(admin_sessions).where(admin_sessions.c.expires_at<=now()))
    token=secrets.token_urlsafe(32)
    c.execute(insert(admin_sessions).values(token_hash=token_hash(token),username=username,expires_at=now()+timedelta(hours=8),csrf=secrets.token_hex(32)))
    return token

