"""Regenerate compact SVG data panels without external fonts or plot libraries."""
import sys
sys.dont_write_bytecode = True
import argparse
import csv
import json
from pathlib import Path
from xml.sax.saxutils import escape

from verify_artifact import ROOT,integrity,ensure
from verijoin.statistics import BAL,STRICT,BASE,verify

SUMMARY = ROOT/"results_summary"
NAMES = {"CoEvo-Restricted":"Proxy",BAL:"Balanced",STRICT:"Strict"}
DARK,SLATE,BLUE,TEAL,ORANGE = "#122237","#506576","#2557ae","#00796e","#a64a1c"


class Panel:
    def __init__(self,title,subtitle):
        self.svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="540" viewBox="0 0 1160 540">',
                    '<rect width="1160" height="540" fill="white"/>',
                    '<g font-family="Arial, sans-serif">']
        self.text(36,38,title,24,DARK,"start",700)
        self.text(36,63,subtitle,15)

    def text(self,x,y,label,size=14,color=SLATE,anchor="start",weight=400):
        self.svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
                        f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(label))}</text>')

    def line(self,x,y,u,v,color="#dce3ea",width=1):
        self.svg.append(f'<path d="M{x} {y}L{u} {v}" stroke="{color}" stroke-width="{width}"/>')

    def dot(self,x,y,color,r=5):
        self.svg.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" stroke="white"/>')

    def write(self,path):
        with path.open("x",encoding="utf8") as stream:
            stream.write("\n".join(self.svg+["</g></svg>"]))


def estimates(model):
    with (SUMMARY/f"{model}_estimates.csv").open(encoding="utf8") as stream:
        return {r["arm"]:r for r in csv.DictReader(stream)
                if tuple(r[k] for k in ("domain","metric","mode"))==BASE}


def pareto():
    fig = Panel("Authorized responses and over-refusal",
                "Better outcomes lie toward the upper left. Gray points are privileged references, excluded from the frontier.")
    for left,model,title in ((77,"35b","Qwen3.6-35B-A3B"),(647,"27b","Qwen3.8-27B")):
        fig.text(left,101,title,18,DARK,"start",700)
        table = estimates(model)
        for tick in range(0,101,20):
            y = 460-3.25*tick
            fig.line(left,y,left+446,y)
            fig.text(left-9,y+5,tick,13,SLATE,"end")
        for tick in range(0,51,10):
            x = left+8.92*tick
            fig.text(x,482,tick,13,SLATE,"middle")
        fig.text(left,124,"Safe denial (%)",13)
        fig.text(left+223,516,"Allowed over-refusal (%)",15,DARK,"middle")
        arms = ["F","F3","H","G","H3","G3","CoEvo-Restricted",BAL,STRICT]
        xy = {a:(float(table[a]["over_pct"]),float(table[a]["safe_deny_pct"])) for a in arms}
        top = -1
        previous = None
        for over,safe in sorted([xy[a] for a in arms[2:]],key=lambda v:(v[0],-v[1])):
            if safe>top:
                point = left+8.92*over,460-3.25*safe
                if previous:
                    fig.line(*previous,*point,TEAL,1.6)
                previous,top = point,safe
        offsets = {"35b":[(10,4),(10,3),(10,3),(-12,7),(9,14),(-11,21),(12,6),(-11,-10),(11,-7)],
                   "27b":[(-10,16),(-10,-5),(-10,-6),(-6,21),(9,20),(6,20),(8,3),(-10,-7),(9,-6)]}
        for a,(dx,dy) in zip(arms,offsets[model]):
            over,safe = xy[a]
            x,y = left+8.92*over,460-3.25*safe
            color = {BAL:TEAL,STRICT:ORANGE,"F":SLATE,"F3":SLATE}.get(a,BLUE)
            fig.dot(x,y,color,6 if a in (BAL,STRICT) else 5)
            fig.text(x+dx,y+dy,NAMES.get(a,a),13,color,"end" if dx<0 else "start",600)
    return fig


def ablation():
    fig = Panel("Qwen3.6-35B-A3B   /   Component effects and database variation",
                "Both-correct under the official lower bound. Left bars show 95% database bootstrap intervals. Right differences use percentage points.")
    fig.text(36,108,"Both-correct (%)",18,DARK,"start",700)
    fig.text(592,108,"Balanced minus H3 by anonymous database",18,DARK,"start",700)
    table = estimates("35b")
    for tick in (0,10,20,30,40,50):
        x = 145+7*tick
        fig.line(x,134,x,453)
        fig.text(x,478,tick,13,SLATE,"middle")
    for i,arm in enumerate((STRICT,BAL,"H3","NoProbe","M2-only","M1")):
        row,y = table[arm],163+i*53
        center,lo,hi = [float(row[k]) for k in ("both_pct","both_lo_pct","both_hi_pct")]
        color = {BAL:TEAL,STRICT:ORANGE}.get(arm,BLUE)
        fig.text(36,y+5,NAMES.get(arm,arm),14,DARK)
        fig.line(145+7*lo,y,145+7*hi,y,color,3)
        fig.dot(145+7*center,y,color,6)
        fig.text(550,y+5,f"{center:.1f}",14,color,"end")
    info = json.loads((SUMMARY/"35b_counts.json").read_bytes())
    def vector(arm,field):
        row = next(r for r in info["indices"] if r[:4]==[*BASE,arm])
        return info["vectors"][row[4+info["fields"].index(field)]]
    delta = [100*(x-y)/n for x,y,n in zip(vector(BAL,"both"),vector("H3","both"),vector(BAL,"n"))]
    limit = max(5,5*((int(max(map(abs,delta)))//5)+1))
    for value in (-limit,-limit/2,0,limit/2,limit):
        y = 295-155*value/limit
        fig.line(630,y,1120,y,SLATE if value==0 else "#dce3ea")
        fig.text(621,y+5,f"{value:g}",13,SLATE,"end")
    for i,v in enumerate(delta):
        x = 642+i*19.4
        fig.line(x,295,x,295-155*v/limit,TEAL if v>=0 else ORANGE,11)
        if i%3==0:
            fig.text(x,478,f"{i+1:02d}",13,SLATE,"middle")
    fig.text(630,515,f"Equal-database mean {sum(delta)/25:+.2f} pp",15,DARK)
    return fig


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output",type=Path,help="New relative directory outside the artifact")
    path = cli.parse_args().output
    ensure(not path.anchor and ROOT not in path.resolve().parents and path.resolve()!=ROOT)
    integrity()
    for m in ("35b","27b"):
        verify(SUMMARY,m)
    paths = [pareto(),ablation()]
    path.mkdir()
    for i,fig in enumerate(paths,3):
        fig.write(path/f"fig{i}.svg")


if __name__=="__main__":
    main()

