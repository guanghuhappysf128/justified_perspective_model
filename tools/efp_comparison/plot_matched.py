"""Plot measured wall-time ratios from the three-repeat, same-core timing controls."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from compare import DEFAULT_DATA


def series(data, name):
    directory = "gjp-efp-paired-all-shared" if name=="EFP" else "gjp-deep-paired"
    rows = json.loads((data/directory/"case-medians.json").read_text())
    if isinstance(rows,dict):
        rows=rows.values()
    return [(r["file"].split("/")[0],r.get("mode",r.get("policy")),
             r[name.lower()]["wall"]/r["gjp"]["wall"]) for r in rows]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data",type=Path,default=DEFAULT_DATA)
    args=p.parse_args()
    output=args.data/"planner-comparison"
    output.mkdir(exist_ok=True)
    families=["Assemble","CC","Coin_In_The_Box","CoinBox_Rich"]
    labels=["Assembly Line","Collaboration and\nCommunication","Coin in the Box","Rich Coin"]
    styles={"bfs":("#12627a","o"),"greedy":("#b4511d","^")}
    fig,axes=plt.subplots(1,2,figsize=(10.6,4.15),sharex=True,sharey=True)
    for ax,name in zip(axes,("EFP","Deep")):
        rows=series(args.data,name)
        for i,family in enumerate(families):
            for policy,(color,marker) in styles.items():
                values=sorted(v for f,m,v in rows if (f,m)==(family,policy))
                if not values:
                    continue
                offset=-0.12 if policy=="bfs" else 0.12
                y=[i+offset+0.09*((j%3)-1) if len(values)>4 else i+offset for j in range(len(values))]
                ax.scatter(values,y,s=28,color=color,marker=marker,alpha=0.84,edgecolors="white",linewidths=0.35,zorder=3)
        ax.set_title(name,loc="left",weight="bold",fontsize=13)
        ax.axvline(1,color="#323f45",lw=1.2)
        ax.set_xscale("log")
        ax.set_xlim(0.72,6000)
        ax.set_xticks([1,10,100,1000],["1×","10×","100×","1,000×"])
        ax.set_yticks(range(len(labels)),labels)
        ax.grid(axis="x",which="major",color="#cbd2d4",linewidth=0.65)
        ax.tick_params(axis="both",length=0,pad=6)
        ax.spines[["top","left","right"]].set_visible(False)
        ax.spines["bottom"].set_color("#abb3b5")
    axes[0].set_ylim(3.53,-0.48)
    fig.subplots_adjust(left=0.185,right=0.97,bottom=0.25,top=0.77,wspace=0.09)
    fig.text(0.018,0.94,"Wall time relative to GJP",fontsize=18,weight="bold",ha="left")
    handles=[Line2D([],[],marker=m,color=c,linestyle="",label=k.upper() if k=="bfs" else "Greedy",markersize=6)
             for k,(c,m) in styles.items()]
    fig.legend(handles=handles,loc="upper right",bbox_to_anchor=(0.975,0.991),ncol=2,frameon=False)
    fig.text(0.575,0.096,"Other planner wall time / GJP wall time  (log scale)",ha="center",fontsize=10)
    fig.text(0.018,0.019,"Three runs per file and policy. EFP includes all 44 shared pairs. Deep includes 40 pairs with a primary search of 2 s or less.",ha="left",fontsize=8.6,color="#364348")
    fig.savefig(output/"matched-wall-times.png",dpi=190,facecolor="white")
    plt.close(fig)


if __name__=="__main__":
    main()
