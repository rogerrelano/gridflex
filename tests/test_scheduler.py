import numpy as np, pandas as pd, pytest
from gridstress import scheduler


def _hourly(days=14, seed=0):
    idx = pd.date_range("2026-03-02", periods=24 * days, freq="h", tz="Europe/Madrid")
    r = np.random.default_rng(seed)
    h = idx.hour.values
    solar = np.clip(np.sin((h - 6) / 12 * np.pi), 0, None)
    return pd.DataFrame({"score": 30 + 40 * solar + r.normal(0, 5, len(idx)),
                         "surplus_score": 30 + 50 * solar, "shortage_score": 60 - 50 * solar + r.normal(0, 5, len(idx)),
                         "price": 80 - 70 * solar + r.normal(0, 5, len(idx)), "renew_share": 0.5, "co2_g_kwh": 150.0,
                         "export_gw": 0.0, "solar_gw": 10 * solar}, index=idx)


@pytest.mark.parametrize("ppa", [0.0, 0.7])
def test_energy_conserved(ppa):
    """Smart plan must deliver exactly the baseline energy (a past bug dropped 5.5%)."""
    dc = scheduler.DataCenter(ppa_share=ppa)
    p = scheduler.plan(_hourly(), dc)
    assert p["smart_mw"].sum() == pytest.approx(p["base_mw"].sum(), rel=1e-6)


def test_capacity_guard_and_bounds():
    dc = scheduler.DataCenter(contracted_mw=420.0)
    p = scheduler.plan(_hourly(), dc)
    assert p["smart_mw"].max() <= 420.0 + 1e-6
    assert p["smart_flex_mw"].min() >= 0


def test_ramp_limit_respected_before_rescale():
    dc = scheduler.DataCenter(max_ramp_mw_per_h=60.0)
    s = pd.Series([0, 250, 0, 250.0] * 6, index=_hourly(1).index)
    out = scheduler._apply_physics_and_ramp(s, dc)
    assert out.diff().abs().max() <= 60.0 + 1e-9


def test_tariff_periods_consistent():
    idx = pd.DatetimeIndex(pd.to_datetime(["2026-01-14 19:00", "2026-07-15 12:00", "2026-04-15 12:00", "2026-01-17 12:00"]).tz_localize("Europe/Madrid"))
    assert [round(scheduler.tariff_at(t)[0], 1) for t in idx] == [41.0, 38.5, 17.0, 6.9]
    assert [scheduler.tariff_at(t)[1] for t in idx] == ["P1", "P1", "P3", "P6"]


def test_nomination_nets_to_zero_per_day():
    p = scheduler.plan(_hourly(3), scheduler.DataCenter())
    rows = scheduler.nomination_deltas(p)
    assert abs(sum(r["delta_mwh"] for r in rows)) < 1.0
