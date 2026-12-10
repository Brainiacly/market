# /scripts/import_expenses.py
import argparse
from pathlib import Path
from marketmirror.config import database_url
from marketmirror.repository import Repository
from marketmirror.expenses import import_csv
if __name__=='__main__':
    p=argparse.ArgumentParser(description='Import manually reviewed published aggregate expense data (backup first).');p.add_argument('file',type=Path);a=p.parse_args()
    repo=Repository.connect(database_url())
    try:print('Imported',import_csv(repo,a.file),'published aggregate rows')
    finally:repo.engine.dispose()
