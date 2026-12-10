# /marketmirror/config.py
"""Validated environment configuration; no embedded credentials."""
import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[1]
# Preserve literal passwords, including dollar signs and braces.
load_dotenv(ROOT / '.env', interpolate=False)


def database_url(test=False):
    prefix = 'MM_TEST_DB_' if test else 'MM_DB_'
    name = os.getenv(prefix+'NAME', 'marketmirror_test' if test else 'marketmirror')
    user = os.getenv(prefix+'USER', '')
    password = os.getenv(prefix+'PASSWORD', '')
    if not user or not password or user.casefold() == 'root':
        raise ValueError(f'{prefix}USER and {prefix}PASSWORD must identify a dedicated non-root MySQL account')
    if test and (not name.endswith('_test') or name.casefold() == os.getenv('MM_DB_NAME','marketmirror').casefold() or user.casefold() == os.getenv('MM_DB_USER','').casefold()):
        raise ValueError('Test database must be separate, end with _test, and use different credentials')
    port = int(os.getenv(prefix+'PORT','3306'))
    if not 1 <= port <= 65535:
        raise ValueError(f'{prefix}PORT must be between 1 and 65535')
    return URL.create('mysql+pymysql', username=user, password=password,
                      host=os.getenv(prefix+'HOST','127.0.0.1'), port=port,
                      database=name, query={'charset':'utf8mb4'})
