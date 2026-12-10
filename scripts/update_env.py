# /scripts/update_env.py
"""Append missing configuration only, never print existing values."""
from pathlib import Path
import re
ROOT=Path(__file__).resolve().parents[1]
def merge(root=ROOT):
    env=root/'.env'
    if not env.exists():raise RuntimeError('Copy .env.example to .env and fill MySQL credentials first')
    before=env.read_text(encoding='utf-8-sig')
    keys=set(re.findall(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=',before,re.M))
    new=[]
    for line in (root/'.env.update.example').read_text().splitlines():
        if re.match(r'^[A-Z_]+=',line) and line.split('=',1)[0] not in keys:new.append(line)
    if new:
        with env.open('a',encoding='utf-8') as f:f.write('\n# Prototype update defaults\n'+'\n'.join(new)+'\n')
    print(f'Configuration checked; {len(new)} missing settings added. Existing credentials preserved.')
if __name__=='__main__':merge()
