import json, os, shutil, subprocess
import numpy as np
import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_site_shape_maps_are_monotone_and_normalised():
    ref = json.load(open(os.path.join(ROOT, "data", "reference", "site_shape.json")))
    for kind in ("solar", "wind"):
        m = ref["maps"][kind]
        assert len(m["x"]) == len(m["y"]) > 10
        assert all(b >= a for a, b in zip(m["x"], m["x"][1:]))
        assert all(b >= a - 1e-9 for a, b in zip(m["y"], m["y"][1:])), "isotonic map must not decrease"
        assert 0 <= min(m["y"]) and max(m["y"]) < 6
    # calibration quality is reported, not assumed
    assert ref["validation"]["solar_d1"]["corr"] > 0.9 and ref["validation"]["wind_d1"]["corr"] > 0.7


def test_site_view_file_is_well_formed():
    p = os.path.join(ROOT, "public", "data", "site_view.json")
    d = json.load(open(p))
    assert len(d["forecast"]) == 168
    assert all(0 <= r["s"] < 6 and 0 <= r["w"] < 6 for r in d["forecast"])
    assert len(d["actual"]) > 24 * 20
    assert d["means"]["solar_gw_actual"] > 0


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_compliance_js_conserves_energy_and_matches_python_numbers():
    js = """
const C=require('./public/js/compliance.js');const prof=require('./public/data/profile_2024_hourly.json');
const ctx=C.prep(prof);const p={siteMW:500,cover:1,solarShare:0.7,storageMWh:0,storageMW:0,flexShare:0.25,util:0.6};
const r=C.run(ctx,p);
const times=Array.from({length:72},(_,i)=>new Date(Date.UTC(2026,0,1,i)).toISOString());
const w=C.runWindow(times,times.map((_,i)=>Math.max(0,Math.sin(i/24*Math.PI*2))),times.map(()=>0.5),p);
const sum=a=>a.reduce((x,y)=>x+y,0);
console.log(JSON.stringify({pen:r.flat.penaltyEurM,flat:r.flat.annual,sched:r.sched.annual,eFlat:sum(w.flat),ePlan:sum(w.planned),maxPlan:Math.max(...w.planned)}));
"""
    out = subprocess.run(["node", "-e", js], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert 0.60 < r["flat"] < 0.68 and r["sched"] > r["flat"] + 0.02   # 70/30 mix: ~64% flat, ~68% with 25% flexible
    assert 40 < r["pen"] < 47                                         # BOE art. 9.3: 11 EUR/MWh on ~3.95 TWh at 70/30 flat
    assert abs(r["eFlat"] - r["ePlan"]) / r["eFlat"] < 1e-6            # flexible plan keeps total energy
    assert r["maxPlan"] <= 500.0 + 1e-6                                 # never above the site size
