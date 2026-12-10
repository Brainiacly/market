# /marketmirror/loans.py
from dataclasses import dataclass

@dataclass(frozen=True)
class Loan:
    principal: float
    annual_mi: float
    upfront_fee: float
    minimum_down: float
    duration: int
    def insurance(self,balance,price,month):
        return balance*self.annual_mi/12 if balance>0 and month<=self.duration else 0.0

class Conventional:
    def build(self,price,down,term):
        return Loan(price-down,0.005 if down/price<.2 else 0,0,.03,term*12)
class FHA:
    def build(self,price,down,term):
        ltv=(price-down)/price
        # Illustrative typical conforming-sized case; not a complete HUD schedule.
        fee=(price-down)*.0175
        rate=(.004 if ltv<=.9 else .007) if term==15 else (.005 if ltv<=.95 else .0055)
        return Loan(price-down+fee,rate,fee,.035,132 if ltv<=.9 else term*12)
class VA:
    def build(self,price,down,term):
        fraction=down/price
        rate=.0125 if fraction>=.1 else .015 if fraction>=.05 else .0215
        fee=(price-down)*rate
        return Loan(price-down+fee,0,fee,0,0)

def strategy(name): return {'conventional':Conventional,'fha':FHA,'va':VA}[name]()
def payment(principal,annual_rate,months):
    r=annual_rate/1200
    return principal/months if r==0 else principal*r/(-__import__('math').expm1(-months*__import__('math').log1p(r)))
