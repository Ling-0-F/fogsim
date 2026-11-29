"""Draw search progress and matched wall time using the validated summaries."""
import csv
from bisect import bisect_right
from pathlib import Path
from statistics import median, quantiles
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator, PercentFormatter


def read(folder,name):
    with (folder/name).open() as file: return list(csv.DictReader(file))


def main(folder):
    training=read(folder,"training.csv")
    events=read(folder,"training-curve.csv")
    cases=read(folder,"holdout-summary.csv")
    generations=read(folder,"generation-times.csv")
    fig,((progress,scales),(per_gen,rate))=plt.subplots(2,2,figsize=(11,8.3),
                                                       gridspec_kw={"width_ratios":[1.1,1]})
    colors={"base":"#737b83","opt":"#007e78"}
    names={"base":"Original","opt":"Optimized"}
    for r in training:
        cfg=r["engine"]
        points=[(float(row["wall_s"])/60,float(row["fraction"])*100) for row in events if row["engine"]==cfg]
        x,y=zip(*[(0,0),*points])
        t=float(r["wall_s"])/60
        progress.plot(x,y,color=colors[cfg],lw=2.1,label=f"{names[cfg]}  ·  {t:.2f} min")
        progress.plot([x[-1],t],[100,100],color=colors[cfg],lw=1.4,ls=":")
        progress.scatter(t,100,color=colors[cfg],s=23,zorder=3)
        ids=range(1,52)
        spans=[[float(v["interval_s"]) for v in generations if v["engine"]==cfg and int(v["generation"])==g] for g in ids]
        assert all(len(group)==30 for group in spans)
        quartiles=[quantiles(group,n=4,method="inclusive") for group in spans]
        per_gen.fill_between(ids,[v[0] for v in quartiles],[v[2] for v in quartiles],color=colors[cfg],alpha=.13)
        per_gen.plot(ids,[median(group) for group in spans],color=colors[cfg],lw=1.7,label=names[cfg])
        batches=[row for row in events if row["engine"]==cfg]
        seconds=[0.,*(float(row["wall_s"]) for row in batches)]
        counts=[0,*(int(row["unique"]) for row in batches)]
        ticks=list(range(30,int(float(r["wall_s"]))+1))
        trailing=[(counts[bisect_right(seconds,sec)-1]-counts[bisect_right(seconds,sec-30)-1])/30 for sec in ticks]
        rate.plot([sec/60 for sec in ticks],trailing,color=colors[cfg],lw=1.4,label=names[cfg])
    progress.set(title="30 independent GP searches",xlabel="Elapsed wall time (minutes)",ylabel="Completed training evaluations")
    progress.yaxis.set_major_formatter(PercentFormatter(100))
    progress.set_ylim(0,106)
    progress.set_xlim(left=0)
    progress.legend(frameon=False,loc="lower right",fontsize=9)
    by={(r["scale"],int(r["devices"])):r for r in cases}
    sizes=sorted(by,key=lambda item:(("small","medium","large").index(item[0]),item[1]))
    labels=[f"{size.title()} / {devices:,}" for size,devices in sizes]
    for j,key in enumerate(sizes):
        row=by[key]
        left,right=float(row["opt_wall_s"]),float(row["base_wall_s"])
        scales.plot([left,right],[j,j],color="#bac5c5",lw=3,zorder=1)
        scales.scatter([left,right],[j,j],color=[colors["opt"],colors["base"]],s=40,zorder=2)
        scales.annotate(f'{float(row["wall_speedup"]):.2f}×',(right,j),xytext=(6,0),textcoords="offset points",va="center",fontsize=9)
    scales.set(title="1,000 rule pairs per batch",xlabel="Input generation to scores (seconds)")
    scales.set_yticks(range(len(sizes)),labels)
    scales.invert_yaxis()
    scales.set_xlim(0,max(float(r["base_wall_s"]) for r in cases)*1.22)
    scales.xaxis.set_major_locator(MaxNLocator(nbins=5))
    per_gen.set(title="Generation time across 30 trials",xlabel="Generation",ylabel="Seconds per trial (median and IQR)",xlim=(1,51))
    rate.set(title="Training throughput over time",xlabel="Elapsed wall time (minutes)",ylabel="Unique evaluations / s (trailing 30 s)")
    rate.set_xlim(left=0)
    rate.set_ylim(bottom=0)
    for ax in [progress,scales,per_gen,rate]:
        ax.grid(axis="x",alpha=.2)
        ax.spines[["right","top"]].set_visible(False)
        ax.set_axisbelow(True)
    fig.tight_layout(w_pad=2.2,h_pad=2.0)
    fig.savefig(folder/"timing-curves.png",dpi=180,bbox_inches="tight")
    fig.savefig(folder/"timing-curves.pdf",bbox_inches="tight")
    plt.close(fig)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    main(parser.parse_args().folder)
