"""Live forecast scorecard: compare every issued forecast with what actually happened.

    python scripts/track_forecast.py             # archive current forecast.json + rebuild scorecard
    python scripts/track_forecast.py --bootstrap-git   # one-off: seed the archive from git history
Archive:  data/forecast_archive.csv  (one row per issued forecast x target hour; grows over time)
Output:   public/data/forecast_track.json (metrics by lead time, last 14 days of D+1/D+3 vs actual,
          stress events and whether the forecast flagged them, plus the backtest reference)
Runs every hour in GitHub Actions; no network calls.
"""
import argparse
import json
import os
import subprocess
from datetime import datetime

import numpy as np
import pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "..")
ARCHIVE = os.path.join(ROOT, "data", "forecast_archive.csv")
TZ = "Europe/Madrid"
STRESSED = 70
FLAG_P = 0.5  # forecast "flags" an hour when score >= 70 or stress probability >= 50%
COLS = ["issued_at", "t", "lead", "score", "surplus", "shortage", "p_stressed", "kind", "model"]


def rows_from(fc):
    return [{"issued_at": fc["issued_at"], "model": fc.get("model_trained_until"), **{k: h.get(k) for k in COLS[1:-1]}} for h in fc["hourly"]]


def archive(rows):
    new = pd.DataFrame(rows, columns=COLS)
    if os.path.exists(ARCHIVE):
        old = pd.read_csv(ARCHIVE)
        if "model" not in old:
            old["model"] = None
        new = pd.concat([old, new])
    new = new.drop_duplicates(["issued_at", "t"], keep="last").sort_values(["issued_at", "t"])
    os.makedirs(os.path.dirname(ARCHIVE), exist_ok=True)
    new.to_csv(ARCHIVE, index=False)
    return new


def bootstrap_git():
    out = subprocess.run(["git", "log", "--format=%H", "--", "public/data/forecast.json"],
                         cwd=ROOT, capture_output=True, text=True).stdout.split()
    rows = []
    for sha in out:
        txt = subprocess.run(["git", "show", f"{sha}:public/data/forecast.json"], cwd=ROOT,
                             capture_output=True, text=True).stdout
        if txt:
            rows += rows_from(json.loads(txt))
    return rows


def actual_hourly():
    hist = os.path.join(ROOT, "data", "history")
    parts = [pd.read_csv(os.path.join(hist, f), index_col=0) for f in sorted(os.listdir(hist)) if f.endswith(".csv")]
    a = pd.concat(parts)
    a.index = pd.to_datetime(a.index, utc=True)
    a = a[~a.index.duplicated(keep="last")].sort_index()
    h = a[["score", "surplus_score", "shortage_score"]].astype(float).resample("h").mean()
    h["kind"] = a["kind"].resample("h").agg(lambda s: s.mode().iloc[0] if len(s) else None)
    # only hours with (almost) complete 15-min data
    h = h[a["score"].resample("h").count() >= 3]
    return h.dropna(subset=["score"])


def rank_within_day(g):
    vals = []
    for _, d in g.groupby(g["t"].dt.tz_convert(TZ).dt.date):
        if len(d) >= 12 and d["score"].nunique() > 1 and d["act"].nunique() > 1:
            vals.append(d[["score", "act"]].corr(method="spearman").iloc[0, 1])
    return (round(float(np.mean(vals)), 3) if vals else None), len(vals)


def build(arch):
    f = arch.copy()
    f["t"] = pd.to_datetime(f["t"], utc=True)
    f["issued"] = pd.to_datetime(f["issued_at"], utc=True)
    # for each target hour and lead keep the latest forecast issued before that hour
    f = f[f["issued"] < f["t"]].sort_values("issued").drop_duplicates(["t", "lead"], keep="last")
    act = actual_hourly()
    m = f.merge(act[["score", "kind"]].rename(columns={"score": "act", "kind": "act_kind"}),
                left_on="t", right_index=True)
    d1_all = m[m["lead"] == 1]
    by_lead = []
    for lead, g in m.groupby("lead"):
        flag = (g["score"] >= STRESSED) | (g["p_stressed"] >= FLAG_P)
        real = g["act"] >= STRESSED
        rank, days = rank_within_day(g)
        by_lead.append({
            "lead_days": int(lead), "hours": int(len(g)), "days_ranked": days,
            "mae": round(float((g["score"] - g["act"]).abs().mean()), 2),
            "bias": round(float((g["score"] - g["act"]).mean()), 2),
            "within_day_rank": rank,
            "actual_stressed_hours": int(real.sum()),
            "flagged_hours": int(flag.sum()),
            "caught": int((flag & real).sum()),
            "recall": round(float((flag & real).sum() / real.sum()), 3) if real.sum() else None,
            "precision": round(float((flag & real).sum() / flag.sum()), 3) if flag.sum() else None,
        })
    # live comparison by model version (D+1): does a newer model (e.g. with REE net-load inputs) hold up?
    by_model = []
    for mv, g in d1_all.groupby(d1_all["model"].fillna("unknown")):
        rk, nd = rank_within_day(g)
        by_model.append({"trained_until": str(mv), "hours": int(len(g)), "mae": round(float((g["score"] - g["act"]).abs().mean()), 2),
                         "within_day_rank": rk, "days_ranked": nd})
    # naive baseline on the same D+1 hours: same hour yesterday
    d1 = m[m["lead"] == 1]
    yest = act["score"].shift(24, freq="h").rename("yest")
    nb = d1.merge(yest, left_on="t", right_index=True).dropna(subset=["yest"])
    baseline = {"name": "same hour yesterday", "hours": int(len(nb)),
                "mae": round(float((nb["yest"] - nb["act"]).abs().mean()), 2) if len(nb) else None,
                "model_mae_same_hours": round(float((nb["score"] - nb["act"]).abs().mean()), 2) if len(nb) else None}
    # stress events in the actual data (consecutive hours >= 70) and how D+1 saw them
    events = []
    act_recent = act[act.index >= m["t"].min()] if len(m) else act.iloc[0:0]
    stressed = act_recent["score"] >= STRESSED
    grp = (stressed != stressed.shift()).cumsum()
    for _, ev in act_recent[stressed].groupby(grp[stressed]):
        hrs = d1.set_index("t").reindex(ev.index)
        flagged = ((hrs["score"] >= STRESSED) | (hrs["p_stressed"] >= FLAG_P)).fillna(False)
        events.append({"start": ev.index[0].tz_convert(TZ).isoformat(), "hours": int(len(ev)),
                       "kind": str(ev["kind"].mode().iloc[0]), "peak": round(float(ev["score"].max()), 1),
                       "forecast_peak_d1": None if hrs["score"].isna().all() else round(float(hrs["score"].max()), 1),
                       "hours_flagged_d1": int(flagged.sum()), "had_forecast": bool(hrs["score"].notna().any())})
    # chart series: last 14 days of actuals with D+1 and D+3 forecasts
    since = act.index.max() - pd.Timedelta(days=14)
    if len(f):  # start one day before the first scored forecast so the lines are readable early on
        since = max(since, f["t"].min() - pd.Timedelta(days=1))
    s = act[act.index >= since][["score"]].rename(columns={"score": "actual"})
    for lead in (1, 3):
        fl = f[f["lead"] == lead].set_index("t")
        s[f"d{lead}"] = fl["score"].reindex(s.index)
        s[f"p{lead}"] = fl["p_stressed"].reindex(s.index)
    series = [{"t": t.tz_convert(TZ).isoformat(),
               **{k: (None if pd.isna(v) else round(float(v), 1 if k in ("actual", "d1", "d3") else 2)) for k, v in r.items()}}
              for t, r in s.iterrows()]
    ref = None
    ev_path = os.path.join(ROOT, "public", "data", "forecast_eval.json")
    if os.path.exists(ev_path):
        ev = json.load(open(ev_path))
        ref = {"period": f"{ev['test']['start']} to {ev['test']['end']}",
               "by_lead": [{"lead_days": b["lead_days"], "mae": b["model"]["mae"], "within_day_rank": b["model"]["within_day_rank"],
                            "alarm_recall": b["alarm"]["recall"], "alarm_precision": b["alarm"]["precision"],
                            "baseline_mae": b["same_as_today"]["mae"]} for b in ev["by_lead"]]}
    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "live_since": arch["issued_at"].min() if len(arch) else None,
        "forecasts_archived": int(arch["issued_at"].nunique()),
        "scored_until": act.index.max().tz_convert(TZ).isoformat() if len(act) else None,
        "definitions": {"stressed": f"actual score >= {STRESSED}",
                        "flagged": f"forecast score >= {STRESSED} or stress probability >= {int(FLAG_P * 100)}%",
                        "within_day_rank": "Spearman correlation of forecast vs actual across the hours of each day, averaged"},
        "by_lead": by_lead, "by_model": by_model, "baseline": baseline, "events": events, "series": series, "backtest": ref,
    }


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--bootstrap-git", action="store_true")
    args = a.parse_args()
    rows = bootstrap_git() if args.bootstrap_git else []
    fc_path = os.path.join(ROOT, "public", "data", "forecast.json")
    if os.path.exists(fc_path):
        rows += rows_from(json.load(open(fc_path)))
    arch = archive(rows)
    out = build(arch)
    with open(os.path.join(ROOT, "public", "data", "forecast_track.json"), "w") as fh:
        json.dump(out, fh)
    for b in out["by_lead"]:
        print(b)
    print("baseline", out["baseline"])
    for e in out["events"]:
        print("event", e)


if __name__ == "__main__":
    main()
