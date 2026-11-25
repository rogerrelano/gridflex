import os, glob
import pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_history_has_no_duplicates_or_big_gaps():
    files = sorted(glob.glob(os.path.join(ROOT, "data", "history", "*.csv")))
    assert files
    idx = pd.to_datetime(pd.concat([pd.read_csv(f, index_col=0) for f in files]).index, utc=True)
    assert not idx.duplicated().any()
    assert idx.to_series().sort_values().diff().dropna().max() <= pd.Timedelta(hours=3)


def test_forecast_features_do_not_leak():
    """Lagged score for target hour t at lead k must come from t-k days or earlier."""
    from gridstress import forecast
    idx = pd.date_range("2026-01-01", periods=24 * 20, freq="h", tz="Europe/Madrid")
    hist = pd.DataFrame({"surplus_score": range(len(idx)), "shortage_score": range(len(idx))}, index=idx, dtype=float)
    tgt = idx[24 * 10: 24 * 11]
    f = forecast._history_feats(hist, tgt, lead=3)
    assert (f["surplus_score_yday"].values == (tgt - pd.Timedelta(days=3)).map(lambda t: hist.loc[t, "surplus_score"]).values).all()
    assert (f["surplus_score_7d_mean"].values <= hist["surplus_score"].reindex(tgt - pd.Timedelta(days=3)).values).all()
