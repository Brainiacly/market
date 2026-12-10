# /PrepareMarketData.py
"""Standalone administrative preparation; never deploys a predictive candidate."""
import argparse
from filelock import FileLock
from marketmirror.config import ROOT,database_url
from marketmirror.repository import Repository
from marketmirror.prepared_market import prepare

def main():
    p=argparse.ArgumentParser();p.add_argument('--train-gaps',action='store_true');p.add_argument('--approve-passing-gaps',action='store_true',help='Explicitly authorize only gap models passing validation and independent tests');p.add_argument('--epochs',type=int,default=1000,help='Total target epochs, including completed checkpoint epochs');p.add_argument('--reset-gaps',action='store_true',help='Start fresh gap candidates without deleting approved models');a=p.parse_args()
    if not 1<=a.epochs<=20000:p.error('Gap experiments require 1–20000 epochs')
    if (a.approve_passing_gaps or a.reset_gaps) and not a.train_gaps:p.error('Use --train-gaps with --approve-passing-gaps or --reset-gaps')
    folder=ROOT/'runtime';folder.mkdir(exist_ok=True);repo=Repository.connect(database_url())
    try:
        repo.initialize()
        with FileLock(str(folder/'model-pipeline.lock'),timeout=0):prepare(repo,a.train_gaps,a.approve_passing_gaps,a.epochs,lambda s:print(s,flush=True),reset_gaps=a.reset_gaps)
    finally:repo.engine.dispose()
if __name__=='__main__':main()
