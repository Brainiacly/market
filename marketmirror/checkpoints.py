# /marketmirror/checkpoints.py
"""Local, atomic, bounded epoch checkpoint storage. Only trusted local files are loaded."""
import json
import os
import re
import math
import logging
import tempfile
import time
from pathlib import Path
import torch


# Windows readers and security scanners may briefly deny replacement of an open file.
_LOG = logging.getLogger(__name__)
_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4) + (0.5,) * 12


def _retry_access(operation):
    for delay in (*_RETRY_DELAYS, None):
        try:
            return operation()
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def atomic_write(path, write):
    """Publish a fully written file atomically; keep the prior version on failure."""
    path = Path(path)
    # A unique name also avoids collisions with stale temporary files from older runs.
    fd, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        write(temp)
        _retry_access(lambda: os.replace(temp, path))
    finally:
        try:
            _retry_access(lambda: temp.unlink(missing_ok=True))
        except OSError as exc:
            # Cleanup must never hide the original failure or invalidate a successful save.
            _LOG.warning('Could not remove temporary checkpoint file %s: %s', temp, exc)


class CheckpointStore:
    def __init__(self, root, run, recent=5, best=5):
        if not re.fullmatch(r'[0-9a-f]{32}',run):
            raise ValueError('Invalid checkpoint run ID')
        self.root=Path(root)/'runtime'/'checkpoints'
        self.folder=self.root/run
        self.folder.mkdir(parents=True,exist_ok=True)
        self.recent=max(5,recent);self.best=max(5,best)
        self.index=self.folder/'index.json'

    def entries(self):
        return json.loads(self.index.read_text(encoding='utf-8')) if self.index.exists() else []

    def save(self, state):
        epoch=state['epoch'];name=f'epoch-{epoch:06d}.pt';path=self.folder/name
        atomic_write(path,lambda p:torch.save(state,p))
        rows=[r for r in self.entries() if r['epoch']!=epoch]
        rows.append(dict(epoch=epoch,file=name,score=state['score'],loss=state['loss'],alpha=state['optimizer']['param_groups'][0]['lr'],settings=state['settings']))
        latest=sorted(rows,key=lambda r:r['epoch'],reverse=True)[:self.recent]
        best=sorted(rows,key=lambda r:(r['score'],r['epoch']))[:self.best]
        keep={r['epoch'] for r in latest+best}
        retained=[dict(r,recent=r in latest,best=r in best) for r in rows if r['epoch'] in keep]
        atomic_write(self.index,lambda p:p.write_text(json.dumps(retained,indent=2,allow_nan=False),encoding='utf-8'))
        for r in rows:
            if r['epoch'] not in keep:
                obsolete=self.folder/r['file']
                try:
                    _retry_access(lambda: obsolete.unlink(missing_ok=True))
                except OSError as exc:
                    # The new index is already committed. Leave a locked obsolete file
                    # for later cleanup rather than aborting an otherwise successful epoch.
                    _LOG.warning('Could not prune obsolete checkpoint %s: %s', obsolete, exc)

    @classmethod
    def inventory(cls,root):
        folder=Path(root)/'runtime'/'checkpoints'
        result=[]
        for index in sorted(folder.glob('*/index.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            if re.fullmatch(r'[0-9a-f]{32}',index.parent.name):
                try:
                    rows=json.loads(index.read_text(encoding='utf-8'))
                    valid=[r for r in rows if type(r.get('epoch')) is int and r['epoch']>0 and r.get('file')==f'epoch-{r["epoch"]:06d}.pt' and (index.parent/r['file']).is_file() and math.isfinite(r['score']) and math.isfinite(r['alpha']) and isinstance(r['settings'],dict) and 'best' in r and 'recent' in r]
                    result.extend(dict(r,run=index.parent.name) for r in valid)
                except (OSError,ValueError,KeyError,TypeError,AttributeError):
                    # Keep corrupted folders visible as interrupted attempts, without breaking the admin page.
                    continue
        return result

    @classmethod
    def load(cls,root,run,epoch):
        if not re.fullmatch(r'[0-9a-f]{32}',run) or type(epoch) is not int or epoch<1:
            raise ValueError('Invalid checkpoint ID')
        folder=Path(root)/'runtime'/'checkpoints'/run
        index=folder/'index.json';path=folder/f'epoch-{epoch:06d}.pt'
        if not index.is_file() or not path.is_file() or epoch not in {r['epoch'] for r in json.loads(index.read_text(encoding='utf-8'))}:
            raise ValueError('Checkpoint is not retained')
        return torch.load(path,map_location='cpu',weights_only=True)
