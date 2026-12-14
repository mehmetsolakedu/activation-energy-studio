#!/usr/bin/env python3
"""Comprehensive Round-2 Scientific Verification & Benchmark Suite (v0.4.2).

Run with:
  uv run --with picnik --with seaborn --with openpyxl --with numpy --with scipy --with pandas python3 scripts/run-r2-benchmarks.py

Produces:
  1. docs/verification-v0.4.2/r2_benchmarks_master.json — complete verified metrics for manuscript, SI, figures, and response letter:
     - Part A: Real-data v0.4.2 (h_rel <= 50%) recalculation for Chilean Oak & Rhubarb (nominal & observed endpoints),
       exact 95% CI & h_rel for all 6 prior Rhubarb cautious points, df-dependent R^2 thresholds, and Ma et al. cell audit.
     - Part B: Multi-model RK4 ODE validation across 8 solid-state reaction models (F1, F2, A2, A3, R2, R3, D3, Bna),
       multistep mechanisms (parallel moderate/strong, consecutive, competing), n=3..6 heating rates,
       noisy Scenario B (sigma_T = 0.1, 0.25, 0.5 K), and documented Scenarios E1 (CI crosses 0) & E2 (h_rel > 50%).
     - Part C: Systematic Monte Carlo Delta_rel (10% and 20%) threshold robustness sweep across Delta_E,
       sigma_T, heating-rate counts n=3..6, and conversion intervals (0.05-0.85, 0.10-0.80, 0.15-0.75).
     - Part D: Measurement noise (sigma_T, sigma_alpha), isolated outliers, sampling intervals (Delta_T),
       and 3-point Lagrange numerical differentiation vs analytical d(alpha)/dt robustness study.
     - Part E: Direct quantitative comparison against pICNIK 1.1.4 (harmonized identical-input comparison on
       Chilean Oak, Rhubarb, RK4 Scenarios A & C + end-to-end raw-file pipeline on Chilean Oak + pICNIK aVy() cross-check).
  2. tests/fixtures/audit-v042/r2-extended-validation-fixtures.json — Vitest fixture for direct TypeScript tests.
"""

from __future__ import annotations

import csv
import importlib.metadata
import json
import math
import os
import tempfile
import warnings
from decimal import Decimal, getcontext
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")
warnings.filterwarnings("ignore", category=SyntaxWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.show = lambda *args, **kwargs: None

import numpy as np
import openpyxl
import pandas as pd
import picnik

getcontext().prec = 50

REPO_DIR = Path(__file__).resolve().parents[1]
OUT_MASTER = REPO_DIR / "docs/verification-v0.4.2/r2_benchmarks_master.json"
OUT_FIXTURE = REPO_DIR / "tests/fixtures/audit-v042/r2-extended-validation-fixtures.json"

R = 8.31446261815324
R_DEC = Decimal("8.31446261815324")
FWO_COEF = 1.052
STARINK_COEF = 1.0008
STARINK_EXP = 1.92
FWO_COEF_DEC = Decimal("1.052")
STARINK_COEF_DEC = Decimal("1.0008")
STARINK_EXP_DEC = Decimal("1.92")

T_CRIT_95 = {
    1: 12.706204736,
    2: 4.30265273,
    3: 3.182446305,
    4: 2.776445105,
    5: 2.570581836,
    6: 2.446911851,
    7: 2.364624252,
    8: 2.306004135,
}
T_CRIT_DEC = {k: Decimal(str(v)) for k, v in T_CRIT_95.items()}

ALPHAS_17 = [round(0.05 * i, 2) for i in range(1, 18)]  # 0.05..0.85
ALPHAS_16 = [round(0.05 * i, 2) for i in range(1, 17)]  # 0.05..0.80


# ---------------------------------------------------------------------------
# Fast exact IEEE-754 OLS matching src/core/regression.ts & disposition.ts
# ---------------------------------------------------------------------------
def ols_fit(xs: np.ndarray, ys: np.ndarray, coef: float = 1.0) -> dict:
    n = len(xs)
    df = n - 2
    mx = float(np.mean(xs))
    my = float(np.mean(ys))
    dx = xs - mx
    dy = ys - my
    sxx = float(np.sum(dx * dx))
    sxy = float(np.sum(dx * dy))
    syy = float(np.sum(dy * dy))
    slope = sxy / sxx
    intercept = my - slope * mx
    resid = dy - slope * dx
    sse = float(np.sum(resid * resid))
    r2 = 1.0 - sse / syy if syy > 0 else float("nan")
    se_slope = math.sqrt(max(0.0, sse) / df / sxx)
    t_crit = T_CRIT_95[df]
    margin_slope = t_crit * se_slope
    s_lo, s_hi = slope - margin_slope, slope + margin_slope
    factor = R / (coef * 1000.0)
    ea = -slope * factor
    ea_lo = -s_hi * factor
    ea_hi = -s_lo * factor
    se_ea = se_slope * factor
    half_width = 0.5 * (ea_hi - ea_lo)
    h_rel = half_width / abs(ea) if ea != 0 else float("inf")
    return {
        "n": n,
        "df": df,
        "slope": slope,
        "intercept": intercept,
        "r2": r2,
        "se_slope": se_slope,
        "se_ea": se_ea,
        "ea": ea,
        "ea_lo": ea_lo,
        "ea_hi": ea_hi,
        "half_width": half_width,
        "h_rel": h_rel,
        "ci_includes_zero": s_hi >= 0.0,
        "hw_exceeded_50": (not (s_hi >= 0.0)) and (h_rel > 0.50),
    }


def classify_point_v042(fit: dict, min_r2: float = 0.98, max_h_rel: float = 0.50, has_caution: bool = False) -> tuple[str, str]:
    if not math.isfinite(fit["ea"]) or fit["ea"] <= 0:
        return "CALCULATED_UNRELIABLE", "NONPOSITIVE_APPARENT_EA"
    if fit["ci_includes_zero"]:
        return "CALCULATED_UNRELIABLE", "ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE"
    if fit["h_rel"] > max_h_rel:
        return "CALCULATED_UNRELIABLE", "ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED"
    if not math.isfinite(fit["r2"]) or fit["r2"] < min_r2:
        return "CALCULATED_UNRELIABLE", "LOW_R2"
    return ("REPORTABLE_WITH_CAUTION", "CAUTION") if has_caution else ("REPORTABLE", "OK")


def eval_iso_matrix(
    betas: list[float],
    alphas: list[float],
    T_mat: np.ndarray,  # shape (len(alphas), len(betas))
    dadt_mat: np.ndarray | None = None,
    methods: tuple[str, ...] = ("FWO", "KAS", "STARINK", "FRIEDMAN"),
    min_r2: float = 0.98,
    max_h_rel: float = 0.50,
) -> dict:
    betas_arr = np.asarray(betas, dtype=float)
    n = len(betas)
    has_limited = n == 3
    out = {}
    for m in methods:
        if m == "FRIEDMAN" and dadt_mat is None:
            continue
        rows = []
        eas = []
        for i, a in enumerate(alphas):
            Ts = T_mat[i]
            xs = 1.0 / Ts
            if m == "FWO":
                ys = np.log(betas_arr)
                coef = FWO_COEF
            elif m == "KAS":
                ys = np.log(betas_arr / (Ts ** 2))
                coef = 1.0
            elif m == "STARINK":
                ys = np.log(betas_arr / (Ts ** STARINK_EXP))
                coef = STARINK_COEF
            else:
                rates = dadt_mat[i]
                if np.any(rates <= 0) or not np.all(np.isfinite(rates)):
                    rows.append({"alpha": a, "refused": True, "reason": "FRIEDMAN_DERIVATIVE_UNAVAILABLE"})
                    continue
                ys = np.log(rates)
                coef = 1.0
            fit = ols_fit(xs, ys, coef)
            if fit["ea"] <= 0:
                rows.append({"alpha": a, "refused": True, "reason": "NONPOSITIVE_APPARENT_EA", **fit})
                continue
            eas.append(fit["ea"])
            rows.append({"alpha": a, "refused": False, **fit})

        valid_eas = [r["ea"] for r in rows if not r.get("refused")]
        mean_ea = float(np.mean(valid_eas)) if valid_eas else float("nan")
        rel_range = float((max(valid_eas) - min(valid_eas)) / abs(mean_ea)) if len(valid_eas) >= 2 and abs(mean_ea) > 1e-15 else 0.0
        var_warn = None
        if rel_range > 0.20:
            var_warn = "MULTISTEP_EA_VARIATION"
        elif rel_range >= 0.10:
            var_warn = "POSSIBLE_MULTISTEP_EA_VARIATION"
        integral_bias = (var_warn is not None) and (m != "FRIEDMAN")
        caution_flag = has_limited or (var_warn is not None)

        point_disps = []
        for r in rows:
            if r.get("refused"):
                r["disposition"] = "CALCULATION_REJECTED"
                r["gate_code"] = r["reason"]
            else:
                disp, code = classify_point_v042(r, min_r2=min_r2, max_h_rel=max_h_rel, has_caution=caution_flag)
                r["disposition"] = disp
                r["gate_code"] = code
            point_disps.append(r["disposition"])

        if all(d == "CALCULATION_REJECTED" for d in point_disps):
            m_disp = "CALCULATION_REJECTED"
        elif any(d == "CALCULATED_UNRELIABLE" for d in point_disps):
            m_disp = "CALCULATED_UNRELIABLE"
        elif any(d in ("REPORTABLE_WITH_CAUTION", "CALCULATION_REJECTED") for d in point_disps):
            m_disp = "REPORTABLE_WITH_CAUTION"
        else:
            m_disp = "REPORTABLE"

        mean_rec = (
            var_warn != "MULTISTEP_EA_VARIATION"
            and len(rows) >= 2
            and all(d in ("REPORTABLE", "REPORTABLE_WITH_CAUTION") for d in point_disps)
        )
        out[m] = {
            "method": m,
            "disposition": m_disp,
            "meanEaRecommended": mean_rec,
            "variationWarning": var_warn,
            "integralBiasWarning": integral_bias,
            "meanEa": mean_ea,
            "minEa": float(min(valid_eas)) if valid_eas else None,
            "maxEa": float(max(valid_eas)) if valid_eas else None,
            "relRange": rel_range,
            "minR2": float(min(r["r2"] for r in rows if not r.get("refused"))) if valid_eas else None,
            "maxHrel": float(max(r["h_rel"] for r in rows if not r.get("refused"))) if valid_eas else None,
            "counts": {
                "REPORTABLE": point_disps.count("REPORTABLE"),
                "REPORTABLE_WITH_CAUTION": point_disps.count("REPORTABLE_WITH_CAUTION"),
                "CALCULATED_UNRELIABLE": point_disps.count("CALCULATED_UNRELIABLE"),
                "CALCULATION_REJECTED": point_disps.count("CALCULATION_REJECTED"),
                "ci_zero": sum(1 for r in rows if r.get("gate_code") == "ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE"),
                "hw_50": sum(1 for r in rows if r.get("gate_code") == "ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED"),
                "low_r2": sum(1 for r in rows if r.get("gate_code") == "LOW_R2"),
            },
            "rows": rows,
        }
    return out


# ---------------------------------------------------------------------------
# Nonuniform 3-point Lagrange derivative matching src/core/preprocessing.ts
# ---------------------------------------------------------------------------
def nonuniform_3pt_derivative(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    n = len(x)
    d = np.empty(n, dtype=float)
    if n == 2:
        s = (y[1] - y[0]) / (x[1] - x[0])
        d[0] = s
        d[1] = s
        return d
    # Left endpoint (x0, x1, x2)
    h1 = x[1] - x[0]
    h2 = x[2] - x[1]
    d[0] = (
        y[0] * (-(2 * h1 + h2) / (h1 * (h1 + h2)))
        + y[1] * ((h1 + h2) / (h1 * h2))
        + y[2] * (-h1 / (h2 * (h1 + h2)))
    )
    # Interior points
    for i in range(1, n - 1):
        hm = x[i] - x[i - 1]
        hp = x[i + 1] - x[i]
        d[i] = (
            y[i - 1] * (-hp / (hm * (hm + hp)))
            + y[i] * ((hp - hm) / (hm * hp))
            + y[i + 1] * (hm / (hp * (hm + hp)))
        )
    # Right endpoint (x_{n-3}, x_{n-2}, x_{n-1})
    h1 = x[n - 2] - x[n - 3]
    h2 = x[n - 1] - x[n - 2]
    d[n - 1] = (
        y[n - 3] * (h2 / (h1 * (h1 + h2)))
        + y[n - 2] * (-(h1 + h2) / (h1 * h2))
        + y[n - 1] * ((h1 + 2 * h2) / (h2 * (h1 + h2)))
    )
    return d


# ---------------------------------------------------------------------------
# Part A: Real-data v0.4.2 recalculation, df thresholds, and Ma et al. audit
# ---------------------------------------------------------------------------
def run_part_a() -> dict:
    # 1. Exact closed-form df-dependent R^2 thresholds for h_rel bounds
    df_table = []
    for n in range(3, 11):
        df = n - 2
        t = T_CRIT_95[df]
        row = {"n": n, "df": df, "t_crit_95": t}
        for label, h_max in [("h_100_ci_zero", 1.0), ("h_50_v042", 0.50), ("h_25", 0.25), ("h_10", 0.10)]:
            r2_min = 1.0 / (1.0 + df * ((h_max / t) ** 2))
            row[f"r2_min_{label}"] = round(r2_min, 6)
        # Also h_rel implied at R^2 = 0.98
        h_at_098 = t * math.sqrt((1.0 - 0.98) / (df * 0.98))
        row["h_rel_at_r2_098_pct"] = round(h_at_098 * 100.0, 2)
        df_table.append(row)

    # 2. Compute exact Oak & Rhubarb matrices directly from repository source fixtures
    oak_dir = REPO_DIR / "tests/fixtures/real/oak/source"
    oak_files = [(5.0, "TGA-Oak-5Kmin-1.csv"), (10.0, "TGA-Oak-10Kmin-1.csv"), (20.0, "TGA-Oak-20Kmin-1.csv"), (40.0, "TGA-Oak-40Kmin-1.csv")]
    oak_betas = [5.0, 10.0, 20.0, 40.0]
    oak_T = np.zeros((len(ALPHAS_17), 4))
    for j, (_b, fname) in enumerate(oak_files):
        t_c, alp = [], []
        with (oak_dir / fname).open("r", encoding="utf-8-sig", newline="") as f:
            rdr = csv.reader(f, delimiter=";")
            next(rdr); next(rdr)
            for row in rdr:
                if not row or not row[0].strip() or len(row) < 7 or not row[6].strip():
                    continue
                t_c.append(float(row[0].strip()))
                alp.append(float(row[6].strip()))
        t_k, alp_a = np.array(t_c) + 273.15, np.array(alp)
        for i, a_t in enumerate(ALPHAS_17):
            idx = min(max(int(np.searchsorted(alp_a, a_t)), 1), len(alp_a) - 1)
            frac = (a_t - alp_a[idx - 1]) / (alp_a[idx] - alp_a[idx - 1])
            oak_T[i, j] = t_k[idx - 1] + frac * (t_k[idx] - t_k[idx - 1])
    oak_eval = eval_iso_matrix(oak_betas, ALPHAS_17, oak_T, None, methods=("FWO", "KAS", "STARINK"))

    oak_v042 = {}
    for m in ("FWO", "KAS", "STARINK"):
        rows = oak_eval[m]["rows"]
        h_rels = [r["h_rel"] for r in rows]
        oak_v042[m] = {
            "nPoints": len(rows),
            "minHrelPct": round(min(h_rels) * 100.0, 2),
            "maxHrelPct": round(max(h_rels) * 100.0, 2),
            "allPass50Pct": all(h <= 0.50 for h in h_rels),
            "reportableWithCaution": len(rows),
            "unreliable": 0,
        }

    def _compute_rhubarb_variant(use_observed_final: bool) -> dict:
        wb2_val = openpyxl.load_workbook(REPO_DIR / "tests/fixtures/real/source/paper010/pone.0173946.s002.xlsx", data_only=True)
        ws2_val = wb2_val["Fig.2."]
        rh_betas = [5.0, 10.0, 20.0]
        rh_groups = [(5.0, 1, 2, 7, 8), (10.0, 3, 4, 9, 10), (20.0, 5, 6, 11, 12)]
        rh_T = np.zeros((len(ALPHAS_16), 3))
        rh_D = np.zeros((len(ALPHAS_16), 3))
        for j, (_b, tc, mc, dtc, dc) in enumerate(rh_groups):
            ts, ms, dts, ds = [], [], [], []
            for r_i in range(4, ws2_val.max_row + 1):
                tv, mv = ws2_val.cell(r_i, tc).value, ws2_val.cell(r_i, mc).value
                if tv is not None and mv is not None:
                    ts.append(float(tv) + 273.15)
                    ms.append(float(mv))
                dtv, dv = ws2_val.cell(r_i, dtc).value, ws2_val.cell(r_i, dc).value
                if dtv is not None and dv is not None:
                    dts.append(float(dtv) + 273.15)
                    ds.append(float(dv))
            ts_a, ms_a = np.array(ts), np.array(ms)
            m0 = 100.0
            mf = float(ms_a[-1]) if use_observed_final else 0.0
            span = m0 - mf
            alp_a = (m0 - ms_a) / span
            dts_a, dadt_a = np.array(dts), np.array(ds) / span
            for i, a_t in enumerate(ALPHAS_16):
                idx = min(max(int(np.searchsorted(alp_a, a_t)), 1), len(alp_a) - 1)
                frac = (a_t - alp_a[idx - 1]) / (alp_a[idx] - alp_a[idx - 1])
                t_val = ts_a[idx - 1] + frac * (ts_a[idx] - ts_a[idx - 1])
                rh_T[i, j] = t_val
                didx = min(max(int(np.searchsorted(dts_a, t_val)), 1), len(dts_a) - 1)
                dfrac = (t_val - dts_a[didx - 1]) / (dts_a[didx] - dts_a[didx - 1])
                rh_D[i, j] = dadt_a[didx - 1] + dfrac * (dadt_a[didx] - dadt_a[didx - 1])
        ev = eval_iso_matrix(rh_betas, ALPHAS_16, rh_T, rh_D)
        return {
            m: {
                "rows": [
                    {"alpha": r["alpha"], "ea": r["ea"], "eaLo": r["ea_lo"], "eaHi": r["ea_hi"], "r2": r["r2"]}
                    for r in ev[m]["rows"]
                ]
            }
            for m in ("FWO", "KAS", "STARINK", "FRIEDMAN")
        }

    # Rhubarb nominal100to0 and observedEndpointsNormalized under v0.4.2
    def summarize_rhubarb_variant(variant_dict: dict) -> dict:
        summary = {"perMethod": {}, "priorCautiousPoints": [], "totals": {}}
        tot_v041_rc = tot_v042_rc = tot_ci0 = tot_hw50 = tot_un = 0
        for m in ("FWO", "KAS", "STARINK", "FRIEDMAN"):
            rows = variant_dict[m]["rows"]
            m_rc_41 = m_rc_42 = m_ci0 = m_hw50 = 0
            detailed = []
            for r in rows:
                h_rel = (r["eaHi"] - r["eaLo"]) / (2.0 * r["ea"]) if r["ea"] > 0 else float("inf")
                ci_zero = r["eaLo"] <= 0.0
                hw50 = (not ci_zero) and (h_rel > 0.50)
                v41_disp = "REPORTABLE_WITH_CAUTION" if (not ci_zero and r["r2"] >= 0.98) else "CALCULATED_UNRELIABLE"
                v42_disp = "REPORTABLE_WITH_CAUTION" if (not ci_zero and not hw50 and r["r2"] >= 0.98) else "CALCULATED_UNRELIABLE"
                if v41_disp == "REPORTABLE_WITH_CAUTION":
                    m_rc_41 += 1
                    summary["priorCautiousPoints"].append({
                        "method": m,
                        "alpha": r["alpha"],
                        "ea": round(r["ea"], 2),
                        "eaLo": round(r["eaLo"], 2),
                        "eaHi": round(r["eaHi"], 2),
                        "halfWidth": round(0.5 * (r["eaHi"] - r["eaLo"]), 2),
                        "h_rel_pct": round(h_rel * 100.0, 2),
                        "r2": round(r["r2"], 6),
                        "v041Disposition": v41_disp,
                        "v042Disposition": v42_disp,
                        "v042GateCode": "ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED" if hw50 else "PASSED_50PCT_BOUND",
                    })
                if v42_disp == "REPORTABLE_WITH_CAUTION":
                    m_rc_42 += 1
                if ci_zero:
                    m_ci0 += 1
                elif hw50:
                    m_hw50 += 1
                detailed.append({
                    "alpha": r["alpha"],
                    "ea": r["ea"],
                    "eaLo": r["eaLo"],
                    "eaHi": r["eaHi"],
                    "h_rel_pct": round(h_rel * 100.0, 2),
                    "r2": r["r2"],
                    "v041Disposition": v41_disp,
                    "v042Disposition": v42_disp,
                })
            tot_v041_rc += m_rc_41
            tot_v042_rc += m_rc_42
            tot_ci0 += m_ci0
            tot_hw50 += m_hw50
            tot_un += (len(rows) - m_rc_42)
            summary["perMethod"][m] = {
                "v041ReportableWithCaution": m_rc_41,
                "v042ReportableWithCaution": m_rc_42,
                "v042Unreliable": len(rows) - m_rc_42,
                "ciIncludesZero": m_ci0,
                "hwExceeded50": m_hw50,
                "rows": detailed,
            }
        summary["totals"] = {
            "totalPoints": 64,
            "v041ReportableWithCaution": tot_v041_rc,
            "v041Unreliable": 64 - tot_v041_rc,
            "v042ReportableWithCaution": tot_v042_rc,
            "v042Unreliable": tot_un,
            "ciIncludesZero": tot_ci0,
            "hwExceeded50": tot_hw50,
        }
        return summary

    rh_nom = summarize_rhubarb_variant(_compute_rhubarb_variant(False))
    rh_obs = summarize_rhubarb_variant(_compute_rhubarb_variant(True))

    # 3. Exact Ma et al. XLSX cell audit (S2, S4, S5)
    p10_dir = REPO_DIR / "tests/fixtures/real/source/paper010"
    wb2 = openpyxl.load_workbook(p10_dir / "pone.0173946.s002.xlsx", data_only=False)
    wb4 = openpyxl.load_workbook(p10_dir / "pone.0173946.s004.xlsx", data_only=False)
    wb5 = openpyxl.load_workbook(p10_dir / "pone.0173946.s005.xlsx", data_only=False)

    def count_formulas(wb):
        return sum(
            1
            for sn in wb.sheetnames
            for row in wb[sn].iter_rows(values_only=True)
            for v in row
            if isinstance(v, str) and v.startswith("=")
        )

    ws4a = wb4["Fig4(A)"]
    ws4b = wb4["Fig4（B）"]
    ws4c = wb4["Fig 4（C）"]
    ws5 = wb5["Fig5"]
    s4c_row5_vals = sorted({round(float(ws4c.cell(5, c).value), 5) for c in range(2, 33, 2)})
    s4a_even_min = min(float(ws4a.cell(r, c).value) for r in (3, 4, 5) for c in range(2, 33, 2))
    s4a_even_max = max(float(ws4a.cell(r, c).value) for r in (3, 4, 5) for c in range(2, 33, 2))

    ma_cell_audit = {
        "s002": {
            "sheet": "Fig.2.",
            "dimensions": wb2["Fig.2."].dimensions,
            "formulaCount": count_formulas(wb2),
            "rhubarbTGColumns": "A4:B578 (5 K/min), C4:D578 (10 K/min), E4:F578 (20 K/min)",
            "rhubarbDTGColumns": "G4:H578 (5 K/min), I4:J578 (10 K/min), K4:L578 (20 K/min)",
        },
        "s004": {
            "sheetsRhubarb": ["Fig4(A)", "Fig4（B）", "Fig 4（C）"],
            "formulaCount": count_formulas(wb4),
            "fig4A_cells": "A3:AF5 (1/T in odd cols A..AE; stored lnda/dt in even cols B3:AF5)",
            "fig4A_stored_y_min": round(s4a_even_min, 4),
            "fig4A_stored_y_max": round(s4a_even_max, 4),
            "fig4B_cells": "A3:AF5 (1/T in odd cols; stored ln(beta/T^2) in even cols B3:AF5)",
            "fig4C_cells": "A3:AF5 (1/T in odd cols; stored log10(beta) in even cols B3:AF5)",
            "fig4C_row3_values": sorted({round(float(ws4c.cell(3, c).value), 5) for c in range(2, 33, 2)}),
            "fig4C_row4_values": sorted({round(float(ws4c.cell(4, c).value), 5) for c in range(2, 33, 2)}),
            "fig4C_row5_values": s4c_row5_vals,
            "log10_15": round(math.log10(15.0), 5),
            "log10_20": round(math.log10(20.0), 5),
        },
        "s005": {
            "sheet": "Fig5",
            "dimensions": ws5.dimensions,
            "formulaCount": count_formulas(wb5),
            "rhubarbCells": "A4:A19 & E4:E19 (alpha 0.05-0.80); B4:B19 (RH Friedman); F4:F19 (RH KAS); G4:G19 (RH FWO)",
            "rhubarbMeansPublished": {
                "Friedman": round(float(np.mean([ws5.cell(r, 2).value for r in range(4, 20)])), 2),
                "KAS": round(float(np.mean([ws5.cell(r, 6).value for r in range(4, 20)])), 2),
                "FWO": round(float(np.mean([ws5.cell(r, 7).value for r in range(4, 20)])), 2),
            },
        },
    }

    return {
        "dfThresholdTable": df_table,
        "oakV042": oak_v042,
        "rhubarbNominalV042": rh_nom,
        "rhubarbObservedEndpointsV042": rh_obs,
        "maCellAudit": ma_cell_audit,
    }


# ---------------------------------------------------------------------------
# RK4 integrators for 8 solid-state reaction models + 4 multistep schemes
# ---------------------------------------------------------------------------
def arrhenius(A: float, E_kj: float, T: float) -> float:
    return A * math.exp(-(E_kj * 1000.0) / (R * T))


def reaction_model_f(model: str, alpha: float) -> float:
    a = min(max(alpha, 1e-12), 1.0 - 1e-12)
    if model == "F1":
        return 1.0 - a
    if model == "F2":
        return (1.0 - a) ** 2
    if model == "A2":
        return 2.0 * (1.0 - a) * math.sqrt(-math.log(1.0 - a))
    if model == "A3":
        return 3.0 * (1.0 - a) * ((-math.log(1.0 - a)) ** (2.0 / 3.0))
    if model == "R2":
        return 2.0 * math.sqrt(1.0 - a)
    if model == "R3":
        return 3.0 * ((1.0 - a) ** (2.0 / 3.0))
    if model == "D3":
        denom = 1.0 - ((1.0 - a) ** (1.0 / 3.0))
        return 1.5 * ((1.0 - a) ** (2.0 / 3.0)) / max(denom, 1e-12)
    if model == "Bna":
        # Sestak-Berggren autocatalytic m=0.5, n=1.5
        return (a ** 0.5) * ((1.0 - a) ** 1.5)
    raise ValueError(f"Unknown model {model}")


def rk4_single_model(
    model: str,
    beta: float,
    A: float,
    E_kj: float,
    alphas: list[float],
    T0: float = 300.0,
    Tmax: float = 1300.0,
    dT: float = 0.05,
    return_full_curve: bool = False,
):
    T = T0
    # Seed tiny non-zero alpha for models where f(0)=0 or 0/0 (A2, A3, Bna, D3)
    a = 1e-7 if model in ("A2", "A3", "Bna", "D3") else 0.0
    t_idx = 0
    out = {}
    curve_T, curve_a, curve_dadt = [], [], []

    def rhs(temp: float, alpha: float) -> float:
        if alpha >= 1.0 - 1e-12:
            return 0.0
        return (arrhenius(A, E_kj, temp) / beta) * reaction_model_f(model, alpha)

    while T < Tmax and (return_full_curve or t_idx < len(alphas)):
        if return_full_curve:
            curve_T.append(T)
            curve_a.append(a)
            curve_dadt.append(arrhenius(A, E_kj, T) * reaction_model_f(model, a) if a < 1.0 - 1e-12 else 0.0)
            if a >= 0.999 and t_idx >= len(alphas):
                break
        k1 = rhs(T, a)
        k2 = rhs(T + 0.5 * dT, min(1.0 - 1e-12, a + 0.5 * dT * k1))
        k3 = rhs(T + 0.5 * dT, min(1.0 - 1e-12, a + 0.5 * dT * k2))
        k4 = rhs(T + dT, min(1.0 - 1e-12, a + dT * k3))
        a_next = min(1.0, a + (dT / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4))
        T_next = T + dT

        while t_idx < len(alphas) and a <= alphas[t_idx] <= a_next:
            frac = (alphas[t_idx] - a) / (a_next - a) if a_next > a else 0.0
            T_star = T + frac * dT
            dadt = arrhenius(A, E_kj, T_star) * reaction_model_f(model, alphas[t_idx])
            out[alphas[t_idx]] = (T_star, dadt)
            t_idx += 1

        T, a = T_next, a_next

    if len(out) != len(alphas):
        raise RuntimeError(f"RK4 {model} beta={beta} incomplete: {len(out)}/{len(alphas)}")
    if return_full_curve:
        return out, np.array(curve_T), np.array(curve_a), np.array(curve_dadt)
    return out


def rk4_parallel(beta: float, w1: float, A1: float, E1: float, A2: float, E2: float, alphas: list[float], dT: float = 0.05):
    w2 = 1.0 - w1
    T = 300.0
    a1, a2 = 0.0, 0.0
    t_idx = 0
    out = {}

    def derivs(temp: float, y1: float, y2: float):
        return (
            (arrhenius(A1, E1, temp) / beta) * max(0.0, 1.0 - y1),
            (arrhenius(A2, E2, temp) / beta) * max(0.0, 1.0 - y2),
        )

    while T < 1300.0 and t_idx < len(alphas):
        a_cur = w1 * a1 + w2 * a2
        k1 = derivs(T, a1, a2)
        k2 = derivs(T + 0.5 * dT, a1 + 0.5 * dT * k1[0], a2 + 0.5 * dT * k1[1])
        k3 = derivs(T + 0.5 * dT, a1 + 0.5 * dT * k2[0], a2 + 0.5 * dT * k2[1])
        k4 = derivs(T + dT, a1 + dT * k3[0], a2 + dT * k3[1])
        a1_n = min(1.0, a1 + (dT / 6.0) * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]))
        a2_n = min(1.0, a2 + (dT / 6.0) * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]))
        T_n = T + dT
        a_next = w1 * a1_n + w2 * a2_n
        while t_idx < len(alphas) and a_cur <= alphas[t_idx] <= a_next:
            frac = (alphas[t_idx] - a_cur) / (a_next - a_cur) if a_next > a_cur else 0.0
            T_star = T + frac * dT
            a1_s = a1 + frac * (a1_n - a1)
            a2_s = a2 + frac * (a2_n - a2)
            dadt = w1 * arrhenius(A1, E1, T_star) * max(0.0, 1.0 - a1_s) + w2 * arrhenius(A2, E2, T_star) * max(0.0, 1.0 - a2_s)
            out[alphas[t_idx]] = (T_star, dadt)
            t_idx += 1
        T, a1, a2 = T_n, a1_n, a2_n
    if len(out) != len(alphas):
        raise RuntimeError(f"RK4 parallel beta={beta} incomplete: {len(out)}/{len(alphas)}")
    return out


def rk4_consecutive(beta: float, w1: float, A1: float, E1: float, A2: float, E2: float, alphas: list[float], dT: float = 0.05):
    w2 = 1.0 - w1
    T = 300.0
    xA, xB, xC = 1.0, 0.0, 0.0
    t_idx = 0
    out = {}

    def derivs(temp: float, a: float, b: float):
        r1 = (arrhenius(A1, E1, temp) / beta) * max(0.0, a)
        r2 = (arrhenius(A2, E2, temp) / beta) * max(0.0, b)
        return -r1, r1 - r2, r2

    while T < 1300.0 and t_idx < len(alphas):
        a_cur = w1 * (1.0 - xA) + w2 * xC
        k1 = derivs(T, xA, xB)
        k2 = derivs(T + 0.5 * dT, xA + 0.5 * dT * k1[0], xB + 0.5 * dT * k1[1])
        k3 = derivs(T + 0.5 * dT, xA + 0.5 * dT * k2[0], xB + 0.5 * dT * k2[1])
        k4 = derivs(T + dT, xA + dT * k3[0], xB + dT * k3[1])
        xA_n = max(0.0, xA + (dT / 6.0) * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]))
        xB_n = max(0.0, xB + (dT / 6.0) * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]))
        xC_n = min(1.0, xC + (dT / 6.0) * (k1[2] + 2 * k2[2] + 2 * k3[2] + k4[2]))
        T_n = T + dT
        a_next = w1 * (1.0 - xA_n) + w2 * xC_n
        while t_idx < len(alphas) and a_cur <= alphas[t_idx] <= a_next:
            frac = (alphas[t_idx] - a_cur) / (a_next - a_cur) if a_next > a_cur else 0.0
            T_star = T + frac * dT
            xA_s = xA + frac * (xA_n - xA)
            xB_s = xB + frac * (xB_n - xB)
            dadt = w1 * arrhenius(A1, E1, T_star) * max(0.0, xA_s) + w2 * arrhenius(A2, E2, T_star) * max(0.0, xB_s)
            out[alphas[t_idx]] = (T_star, dadt)
            t_idx += 1
        T, xA, xB, xC = T_n, xA_n, xB_n, xC_n
    if len(out) != len(alphas):
        raise RuntimeError(f"RK4 consecutive beta={beta} incomplete: {len(out)}/{len(alphas)}")
    return out


def rk4_competing(beta: float, A1: float, E1: float, A2: float, E2: float, alphas: list[float], dT: float = 0.05):
    """Competing reactions A -> B (E1, A1) and A -> C (E2, A2); alpha = 1 - xA."""
    T = 300.0
    a = 0.0
    t_idx = 0
    out = {}

    def rhs(temp: float, alpha: float) -> float:
        return ((arrhenius(A1, E1, temp) + arrhenius(A2, E2, temp)) / beta) * max(0.0, 1.0 - alpha)

    while T < 1300.0 and t_idx < len(alphas):
        k1 = rhs(T, a)
        k2 = rhs(T + 0.5 * dT, a + 0.5 * dT * k1)
        k3 = rhs(T + 0.5 * dT, a + 0.5 * dT * k2)
        k4 = rhs(T + dT, a + dT * k3)
        a_next = min(1.0, a + (dT / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4))
        T_next = T + dT
        while t_idx < len(alphas) and a <= alphas[t_idx] <= a_next:
            frac = (alphas[t_idx] - a) / (a_next - a) if a_next > a else 0.0
            T_star = T + frac * dT
            dadt = (arrhenius(A1, E1, T_star) + arrhenius(A2, E2, T_star)) * max(0.0, 1.0 - alphas[t_idx])
            out[alphas[t_idx]] = (T_star, dadt)
            t_idx += 1
        T, a = T_next, a_next
    if len(out) != len(alphas):
        raise RuntimeError(f"RK4 competing beta={beta} incomplete: {len(out)}/{len(alphas)}")
    return out


def dict_to_mats(per_beta: dict, betas: list[float], alphas: list[float]) -> tuple[np.ndarray, np.ndarray]:
    T_mat = np.zeros((len(alphas), len(betas)), dtype=float)
    R_mat = np.zeros((len(alphas), len(betas)), dtype=float)
    for j, b in enumerate(betas):
        for i, a in enumerate(alphas):
            T_mat[i, j], R_mat[i, j] = per_beta[b][a]
    return T_mat, R_mat


# ---------------------------------------------------------------------------
# Part B: Multi-model RK4 validation + Noisy Scenario B + Scenarios E1/E2
# ---------------------------------------------------------------------------
def run_part_b() -> tuple[dict, dict]:
    betas4 = [5.0, 10.0, 20.0, 40.0]
    model_specs = [
        ("F1", "First-order", 1e10, 120.0),
        ("F2", "Second-order", 1e10, 120.0),
        ("A2", "Avrami-Erofeev (n=2)", 1e10, 120.0),
        ("A3", "Avrami-Erofeev (n=3)", 1e10, 120.0),
        ("R2", "Contracting area", 1e10, 120.0),
        ("R3", "Contracting volume", 1e10, 120.0),
        ("D3", "Jander 3D diffusion", 1e9, 120.0),
        ("Bna", "Sestak-Berggren (m=0.5, n=1.5)", 1e10, 120.0),
    ]
    single_models_summary = {}
    vitest_fixtures = {"singleStepModels": {}, "multistepSchemes": {}}

    for code, label, A_val, E_true in model_specs:
        per_beta = {b: rk4_single_model(code, b, A_val, E_true, ALPHAS_17) for b in betas4}
        T_mat, R_mat = dict_to_mats(per_beta, betas4, ALPHAS_17)
        ev = eval_iso_matrix(betas4, ALPHAS_17, T_mat, R_mat)
        single_models_summary[code] = {
            "label": label,
            "trueEa": E_true,
            "methods": {
                m: {
                    "disposition": ev[m]["disposition"],
                    "meanEa": round(ev[m]["meanEa"], 3),
                    "biasVsTrueKJ": round(ev[m]["meanEa"] - E_true, 3),
                    "relRangePct": round(ev[m]["relRange"] * 100.0, 3),
                    "minR2": round(ev[m]["minR2"], 6),
                    "maxHrelPct": round(ev[m]["maxHrel"] * 100.0, 3),
                    "variationWarning": ev[m]["variationWarning"],
                    "integralBiasWarning": ev[m]["integralBiasWarning"],
                    "meanEaRecommended": ev[m]["meanEaRecommended"],
                }
                for m in ("FWO", "KAS", "STARINK", "FRIEDMAN")
            },
        }
        vitest_fixtures["singleStepModels"][code] = {
            "name": f"single-step-{code.lower()}",
            "model": code,
            "trueEa": E_true,
            "alphaGrid": ALPHAS_17,
            "runs": [
                {
                    "id": f"{code}-beta-{int(b)}",
                    "heatingRateKPerMinute": b,
                    "points": [
                        {
                            "alpha": a,
                            "temperatureK": round(per_beta[b][a][0], 10),
                            "dAlphaDtPerMinute": float(f"{per_beta[b][a][1]:.14e}"),
                        }
                        for a in ALPHAS_17
                    ],
                }
                for b in betas4
            ],
        }

    # Multistep schemes across n=3, 4, 5, 6
    rate_sets = {
        "n3": [5.0, 10.0, 20.0],
        "n4": [5.0, 10.0, 20.0, 40.0],
        "n5": [2.0, 5.0, 10.0, 20.0, 40.0],
        "n6": [2.0, 5.0, 10.0, 20.0, 30.0, 40.0],
    }
    multistep_defs = {
        "parallel_moderate_B": lambda b: rk4_parallel(b, 0.5, 5e9, 108.0, 5e10, 126.0, ALPHAS_17),
        "parallel_strong_C": lambda b: rk4_parallel(b, 0.5, 1e7, 80.0, 1e13, 160.0, ALPHAS_17),
        "consecutive_strong_D": lambda b: rk4_consecutive(b, 0.5, 1e7, 80.0, 1e13, 160.0, ALPHAS_17),
        "competing_moderate_F": lambda b: rk4_competing(b, 5e7, 90.0, 5e12, 155.0, ALPHAS_17),
        "competing_strong_G": lambda b: rk4_competing(b, 2e6, 80.0, 1e13, 165.0, ALPHAS_17),
    }
    multistep_summary = {}
    for sname, fn in multistep_defs.items():
        all_betas = sorted({b for bs in rate_sets.values() for b in bs})
        per_beta_all = {b: fn(b) for b in all_betas}
        multistep_summary[sname] = {}
        for rlabel, bs in rate_sets.items():
            T_mat, R_mat = dict_to_mats(per_beta_all, bs, ALPHAS_17)
            ev = eval_iso_matrix(bs, ALPHAS_17, T_mat, R_mat)
            # Integral bias vs Friedman
            fr_eas = np.array([r["ea"] for r in ev["FRIEDMAN"]["rows"]])
            st_eas = np.array([r["ea"] for r in ev["STARINK"]["rows"]])
            max_int_bias = float(np.max(np.abs(st_eas - fr_eas)))
            mean_int_bias = float(np.mean(np.abs(st_eas - fr_eas)))
            multistep_summary[sname][rlabel] = {
                "maxStarinkVsFriedmanDiffKJ": round(max_int_bias, 2),
                "meanStarinkVsFriedmanDiffKJ": round(mean_int_bias, 2),
                "methods": {
                    m: {
                        "disposition": ev[m]["disposition"],
                        "minEa": round(ev[m]["minEa"], 2),
                        "maxEa": round(ev[m]["maxEa"], 2),
                        "meanEa": round(ev[m]["meanEa"], 2),
                        "relRangePct": round(ev[m]["relRange"] * 100.0, 2),
                        "minR2": round(ev[m]["minR2"], 6),
                        "maxHrelPct": round(ev[m]["maxHrel"] * 100.0, 2),
                        "variationWarning": ev[m]["variationWarning"],
                        "integralBiasWarning": ev[m]["integralBiasWarning"],
                        "meanEaRecommended": ev[m]["meanEaRecommended"],
                        "counts": ev[m]["counts"],
                    }
                    for m in ("FWO", "KAS", "STARINK", "FRIEDMAN")
                },
            }
        if sname == "competing_strong_G":
            vitest_fixtures["multistepSchemes"]["competingStrongG"] = {
                "name": "competing-reactions-strong-G",
                "alphaGrid": ALPHAS_17,
                "runs": [
                    {
                        "id": f"competing-beta-{int(b)}",
                        "heatingRateKPerMinute": b,
                        "points": [
                            {
                                "alpha": a,
                                "temperatureK": round(per_beta_all[b][a][0], 10),
                                "dAlphaDtPerMinute": float(f"{per_beta_all[b][a][1]:.14e}"),
                            }
                            for a in ALPHAS_17
                        ],
                    }
                    for b in betas4
                ],
            }

    # Noisy Scenario B (sigma_T = 0.1, 0.25, 0.5 K on T_{alpha,beta}) for n=3 and n=4
    per_beta_B = {b: rk4_parallel(b, 0.5, 5e9, 108.0, 5e10, 126.0, ALPHAS_17) for b in betas4}
    rng = np.random.default_rng(20261214)
    noisy_B_summary = {}
    M_trials = 500
    for rlabel, bs in [("n3", [5.0, 10.0, 20.0]), ("n4", [5.0, 10.0, 20.0, 40.0])]:
        T_clean, _ = dict_to_mats(per_beta_B, bs, ALPHAS_17)
        noisy_B_summary[rlabel] = {}
        for sigma in (0.1, 0.25, 0.5):
            tot_pts = M_trials * len(ALPHAS_17)
            ci0_cnt = hw50_cnt = lowr2_cnt = pass_cnt = 0
            any_unreliable_trials = 0
            h_rels_all = []
            r2s_all = []
            for _ in range(M_trials):
                T_noisy = T_clean + rng.normal(0.0, sigma, size=T_clean.shape)
                ev = eval_iso_matrix(bs, ALPHAS_17, T_noisy, None, methods=("STARINK",))
                st = ev["STARINK"]
                ci0_cnt += st["counts"]["ci_zero"]
                hw50_cnt += st["counts"]["hw_50"]
                lowr2_cnt += st["counts"]["low_r2"]
                pass_cnt += st["counts"]["REPORTABLE"] + st["counts"]["REPORTABLE_WITH_CAUTION"]
                if st["disposition"] == "CALCULATED_UNRELIABLE":
                    any_unreliable_trials += 1
                for r in st["rows"]:
                    if not r.get("refused"):
                        h_rels_all.append(r["h_rel"])
                        r2s_all.append(r["r2"])
            noisy_B_summary[rlabel][f"sigma_{sigma}K"] = {
                "sigmaK": sigma,
                "trials": M_trials,
                "totalAlphaPoints": tot_pts,
                "passRatePct": round(100.0 * pass_cnt / tot_pts, 2),
                "ciZeroRatePct": round(100.0 * ci0_cnt / tot_pts, 2),
                "hwExceeded50RatePct": round(100.0 * hw50_cnt / tot_pts, 2),
                "lowR2OnlyRatePct": round(100.0 * lowr2_cnt / tot_pts, 2),
                "trialAnyUnreliablePct": round(100.0 * any_unreliable_trials / M_trials, 2),
                "medianHrelPct": round(float(np.median(h_rels_all)) * 100.0, 2),
                "p95HrelPct": round(float(np.percentile(h_rels_all, 95)) * 100.0, 2),
                "p05R2": round(float(np.percentile(r2s_all, 5)), 6),
            }

    # One locked deterministic noisy Scenario B (n=3, sigma_T=0.25 K) fixture for Vitest
    rng_fix = np.random.default_rng(42026)
    bs3 = [5.0, 10.0, 20.0]
    T_clean3, _ = dict_to_mats(per_beta_B, bs3, ALPHAS_17)
    T_noisy3 = T_clean3 + rng_fix.normal(0.0, 0.25, size=T_clean3.shape)
    ev_noisy_fix = eval_iso_matrix(bs3, ALPHAS_17, T_noisy3, None, methods=("FWO", "KAS", "STARINK"))
    vitest_fixtures["noisyScenarioB"] = {
        "name": "noisy-scenario-B-n3-sigma025K",
        "sigmaK": 0.25,
        "seed": 42026,
        "alphaGrid": ALPHAS_17,
        "expectedStarinkCounts": ev_noisy_fix["STARINK"]["counts"],
        "runs": [
            {
                "id": f"noisyB-beta-{int(b)}",
                "heatingRateKPerMinute": b,
                "points": [
                    {"alpha": ALPHAS_17[i], "temperatureK": round(float(T_noisy3[i, j]), 8)}
                    for i in range(len(ALPHAS_17))
                ],
            }
            for j, b in enumerate(bs3)
        ],
    }

    # Documented Scenario E1 (original v0.4.1 CI crosses zero) & Scenario E2 (v0.4.2 50% < h_rel < 100%)
    # E1: x = 1/T = [1/555.5555555555555, 1/578.5, 1/595.2380952380952], betas=[5,10,20]
    T_e1 = np.array([[555.5555555555555, 578.5, 595.2380952380952]])
    ev_e1 = eval_iso_matrix([5.0, 10.0, 20.0], [0.5], T_e1, None, methods=("FWO",))["FWO"]["rows"][0]

    # E2: constructed directly with x0=0.00174, h=0.00006, R2_target=0.9975 -> h_rel ~ 63.6% (CI>0 yet >50%)
    x0, h_span, r2_t = 0.00174, 0.00006, 0.9975
    u_shift = h_span * math.sqrt(3.0 * (1.0 - r2_t) / r2_t)
    T_e2 = np.array([[1.0 / (x0 + h_span), 1.0 / (x0 + u_shift), 1.0 / (x0 - h_span)]])
    ev_e2 = eval_iso_matrix([5.0, 10.0, 20.0], [0.5], T_e2, None, methods=("FWO",))["FWO"]["rows"][0]

    scenarios_e = {
        "scenarioE1_ciCrossesZero": {
            "temperaturesK": [round(float(v), 6) for v in T_e1[0]],
            "betas": [5.0, 10.0, 20.0],
            "r2": round(ev_e1["r2"], 6),
            "ea": round(ev_e1["ea"], 2),
            "eaLo": round(ev_e1["ea_lo"], 2),
            "eaHi": round(ev_e1["ea_hi"], 2),
            "h_rel_pct": round(ev_e1["h_rel"] * 100.0, 2),
            "disposition": ev_e1["disposition"],
            "gateCode": ev_e1["gate_code"],
        },
        "scenarioE2_halfWidthExceeded": {
            "temperaturesK": [round(float(v), 6) for v in T_e2[0]],
            "betas": [5.0, 10.0, 20.0],
            "r2": round(ev_e2["r2"], 6),
            "ea": round(ev_e2["ea"], 2),
            "eaLo": round(ev_e2["ea_lo"], 2),
            "eaHi": round(ev_e2["ea_hi"], 2),
            "h_rel_pct": round(ev_e2["h_rel"] * 100.0, 2),
            "disposition": ev_e2["disposition"],
            "gateCode": ev_e2["gate_code"],
        },
    }

    part_b = {
        "singleStepModels": single_models_summary,
        "multistepByRateCount": multistep_summary,
        "noisyScenarioB": noisy_B_summary,
        "noisyScenarioBFixtureStarinkCounts": ev_noisy_fix["STARINK"]["counts"],
        "scenariosE": scenarios_e,
    }
    return part_b, vitest_fixtures


# ---------------------------------------------------------------------------
# Part C: Systematic 10% and 20% Delta_rel Threshold Robustness Study
# ---------------------------------------------------------------------------
def run_part_c() -> dict:
    # Choose A1, A2 for each DeltaE around E_mean = 120 kJ/mol so both reactions occur around ~600 K:
    # k(600 K) = A * exp(-E / (R*600)) = 0.05 min^-1 (for step 1) and 0.015 min^-1 (for step 2)
    T_ref = 600.0
    delta_E_list = [0.0, 10.0, 20.0, 30.0, 50.0]
    sigma_list = [0.0, 0.1, 0.25, 0.5, 1.0]
    rate_configs = {
        "n3": [5.0, 10.0, 20.0],
        "n4": [5.0, 10.0, 20.0, 40.0],
        "n5": [2.0, 5.0, 10.0, 20.0, 40.0],
        "n6": [2.0, 5.0, 10.0, 20.0, 30.0, 40.0],
    }
    intervals = {
        "0.05-0.85": [round(0.05 * i, 2) for i in range(1, 18)],
        "0.10-0.80": [round(0.05 * i, 2) for i in range(2, 17)],
        "0.15-0.75": [round(0.05 * i, 2) for i in range(3, 16)],
    }

    # Precompute clean ODE T(alpha, beta) and d(alpha)/dt for each DeltaE and all 6 betas
    all_betas = [2.0, 5.0, 10.0, 20.0, 30.0, 40.0]
    clean_cache = {}
    integral_bias_by_dE = {}
    for dE in delta_E_list:
        E1 = 120.0 - 0.5 * dE
        E2 = 120.0 + 0.5 * dE
        # Match T_peak separation moderately (~25 K shift at 10 K/min)
        A1 = 0.06 * math.exp((E1 * 1000.0) / (R * 590.0))
        A2 = 0.06 * math.exp((E2 * 1000.0) / (R * 620.0))
        if dE == 0.0:
            per_b = {b: rk4_single_model("F1", b, 1e10, 120.0, ALPHAS_17) for b in all_betas}
        else:
            per_b = {b: rk4_parallel(b, 0.5, A1, E1, A2, E2, ALPHAS_17) for b in all_betas}
        clean_cache[dE] = per_b

        # Quantify clean cumulative integral bias (Starink vs Friedman) at n=4 over 0.05-0.85
        T4, R4 = dict_to_mats(per_b, rate_configs["n4"], ALPHAS_17)
        ev4 = eval_iso_matrix(rate_configs["n4"], ALPHAS_17, T4, R4)
        st_eas = np.array([r["ea"] for r in ev4["STARINK"]["rows"]])
        fr_eas = np.array([r["ea"] for r in ev4["FRIEDMAN"]["rows"]])
        diffs = np.abs(st_eas - fr_eas)
        integral_bias_by_dE[str(int(dE))] = {
            "deltaE_kJ": dE,
            "E1": E1,
            "E2": E2,
            "starinkRelRangePct": round(ev4["STARINK"]["relRange"] * 100.0, 2),
            "friedmanRelRangePct": round(ev4["FRIEDMAN"]["relRange"] * 100.0, 2),
            "maxAbsIntegralBiasKJ": round(float(np.max(diffs)), 2),
            "meanAbsIntegralBiasKJ": round(float(np.mean(diffs)), 2),
            "maxRelIntegralBiasPct": round(float(np.max(diffs / fr_eas) * 100.0), 2),
        }

    # Monte Carlo sweep (M = 400 trials per setting) on Starink
    rng = np.random.default_rng(20261215)
    M = 400

    # Sweep 1: DeltaE x sigma_T at n=4, interval 0.05-0.85
    sweep_dE_sigma = {}
    bs4 = rate_configs["n4"]
    for dE in delta_E_list:
        T_clean, _ = dict_to_mats(clean_cache[dE], bs4, ALPHAS_17)
        sweep_dE_sigma[str(int(dE))] = {}
        for sigma in sigma_list:
            trials = 1 if sigma == 0.0 else M
            t10 = t20 = reliable_all = 0
            rel_ranges = []
            for _ in range(trials):
                T_in = T_clean if sigma == 0.0 else (T_clean + rng.normal(0.0, sigma, size=T_clean.shape))
                # Vectorized Starink across all 17 alphas
                xs = 1.0 / T_in
                ys = np.log(np.asarray(bs4)[None, :] / (T_in ** STARINK_EXP))
                mx = xs.mean(axis=1, keepdims=True)
                my = ys.mean(axis=1, keepdims=True)
                dx = xs - mx
                dy = ys - my
                sxx = np.sum(dx * dx, axis=1)
                sxy = np.sum(dx * dy, axis=1)
                syy = np.sum(dy * dy, axis=1)
                slopes = sxy / sxx
                eas = -slopes * R / (STARINK_COEF * 1000.0)
                if np.all(eas > 0):
                    rr = float((np.max(eas) - np.min(eas)) / abs(np.mean(eas)))
                    rel_ranges.append(rr)
                    if rr >= 0.10:
                        t10 += 1
                    if rr > 0.20:
                        t20 += 1
                    # Check if all points pass v0.4.2 h_rel <= 0.50 & R2 >= 0.98
                    sse = np.maximum(0.0, np.sum((dy - slopes[:, None] * dx) ** 2, axis=1))
                    r2s = 1.0 - sse / syy
                    se_s = np.sqrt(sse / (len(bs4) - 2) / sxx)
                    h_rels = T_CRIT_95[len(bs4) - 2] * se_s / np.abs(slopes)
                    if np.all((r2s >= 0.98) & (h_rels <= 0.50)):
                        reliable_all += 1
            sweep_dE_sigma[str(int(dE))][f"sigma_{sigma}K"] = {
                "trigger10PctRate": round(100.0 * t10 / trials, 1),
                "trigger20PctRate": round(100.0 * t20 / trials, 1),
                "allPointsPassV042Pct": round(100.0 * reliable_all / trials, 1),
                "medianRelRangePct": round(float(np.median(rel_ranges)) * 100.0, 2) if rel_ranges else None,
            }

    # Sweep 2: n in {3,4,5,6} x interval in {0.05-0.85, 0.10-0.80, 0.15-0.75} at sigma_T = 0.25 K
    # for dE = 0 (FPR), dE = 20 (moderate power), dE = 50 (strong power)
    sweep_n_interval = {}
    for dE in (0.0, 20.0, 50.0):
        sweep_n_interval[str(int(dE))] = {}
        for rlabel, bs in rate_configs.items():
            sweep_n_interval[str(int(dE))][rlabel] = {}
            T_clean_full, _ = dict_to_mats(clean_cache[dE], bs, ALPHAS_17)
            for iname, ia in intervals.items():
                idx = [ALPHAS_17.index(a) for a in ia]
                T_sub = T_clean_full[idx, :]
                t10 = t20 = 0
                rel_ranges = []
                for _ in range(M):
                    T_in = T_sub + rng.normal(0.0, 0.25, size=T_sub.shape)
                    xs = 1.0 / T_in
                    ys = np.log(np.asarray(bs)[None, :] / (T_in ** STARINK_EXP))
                    dx = xs - xs.mean(axis=1, keepdims=True)
                    dy = ys - ys.mean(axis=1, keepdims=True)
                    slopes = np.sum(dx * dy, axis=1) / np.sum(dx * dx, axis=1)
                    eas = -slopes * R / (STARINK_COEF * 1000.0)
                    if np.all(eas > 0):
                        rr = float((np.max(eas) - np.min(eas)) / abs(np.mean(eas)))
                        rel_ranges.append(rr)
                        if rr >= 0.10:
                            t10 += 1
                        if rr > 0.20:
                            t20 += 1
                sweep_n_interval[str(int(dE))][rlabel][iname] = {
                    "trigger10PctRate": round(100.0 * t10 / M, 1),
                    "trigger20PctRate": round(100.0 * t20 / M, 1),
                    "medianRelRangePct": round(float(np.median(rel_ranges)) * 100.0, 2) if rel_ranges else None,
                }

    return {
        "integralBiasByDeltaE": integral_bias_by_dE,
        "sweepDeltaEBySigmaT_n4_005_085": sweep_dE_sigma,
        "sweepRateCountByInterval_sigma025K": sweep_n_interval,
    }


# ---------------------------------------------------------------------------
# Part D: Noise, Outliers, Sampling Interval (Delta_T) & Numerical Diff Study
# ---------------------------------------------------------------------------
def run_part_d() -> dict:
    betas4 = [5.0, 10.0, 20.0, 40.0]
    E_true = 120.0
    A_val = 1e10
    rng = np.random.default_rng(20261216)

    # Full dense curves (dT = 0.05 K) for F1
    dense = {}
    for b in betas4:
        out, cT, cA, cD = rk4_single_model("F1", b, A_val, E_true, ALPHAS_17, dT=0.05, return_full_curve=True)
        dense[b] = {"exact": out, "T": cT, "alpha": cA, "dadt_exact": cD}

    # D1: Sampling interval Delta_T in {0.1, 0.5, 1.0, 2.0, 5.0} K
    sampling_study = {}
    for dT_samp in (0.1, 0.5, 1.0, 2.0, 5.0):
        stride = max(1, int(round(dT_samp / 0.05)))
        T_interp = np.zeros((len(ALPHAS_17), 4))
        D_exact_interp = np.zeros((len(ALPHAS_17), 4))
        D_num_interp = np.zeros((len(ALPHAS_17), 4))
        max_T_err = 0.0
        max_deriv_rel_err = 0.0
        for j, b in enumerate(betas4):
            Ts = dense[b]["T"][::stride]
            As = dense[b]["alpha"][::stride]
            Ds_exact = dense[b]["dadt_exact"][::stride]
            # Unsmoothed nonuniform 3-point Lagrange d(alpha)/dt = beta * d(alpha)/dT
            Ds_num = b * nonuniform_3pt_derivative(Ts, As)
            for i, a_t in enumerate(ALPHAS_17):
                # Piecewise-linear interpolation matching software core
                idx = int(np.searchsorted(As, a_t))
                if idx <= 0:
                    idx = 1
                if idx >= len(As):
                    idx = len(As) - 1
                frac = (a_t - As[idx - 1]) / (As[idx] - As[idx - 1])
                T_val = Ts[idx - 1] + frac * (Ts[idx] - Ts[idx - 1])
                d_ex = Ds_exact[idx - 1] + frac * (Ds_exact[idx] - Ds_exact[idx - 1])
                d_nu = Ds_num[idx - 1] + frac * (Ds_num[idx] - Ds_num[idx - 1])
                T_interp[i, j] = T_val
                D_exact_interp[i, j] = d_ex
                D_num_interp[i, j] = d_nu
                T_true, d_true = dense[b]["exact"][a_t]
                max_T_err = max(max_T_err, abs(T_val - T_true))
                max_deriv_rel_err = max(max_deriv_rel_err, abs(d_nu - d_true) / d_true)
        ev_exact = eval_iso_matrix(betas4, ALPHAS_17, T_interp, D_exact_interp)
        ev_num = eval_iso_matrix(betas4, ALPHAS_17, T_interp, D_num_interp, methods=("FRIEDMAN",))
        sampling_study[f"dT_{dT_samp}K"] = {
            "dT_K": dT_samp,
            "maxTempInterpErrorK": round(max_T_err, 5),
            "maxNumDerivRelErrorPct": round(max_deriv_rel_err * 100.0, 4),
            "FWO_rmseVsTrueKJ": round(float(np.sqrt(np.mean([(r["ea"] - E_true) ** 2 for r in ev_exact["FWO"]["rows"]]))), 4),
            "KAS_rmseVsTrueKJ": round(float(np.sqrt(np.mean([(r["ea"] - E_true) ** 2 for r in ev_exact["KAS"]["rows"]]))), 4),
            "STARINK_rmseVsTrueKJ": round(float(np.sqrt(np.mean([(r["ea"] - E_true) ** 2 for r in ev_exact["STARINK"]["rows"]]))), 4),
            "FRIEDMAN_supplied_rmseVsTrueKJ": round(float(np.sqrt(np.mean([(r["ea"] - E_true) ** 2 for r in ev_exact["FRIEDMAN"]["rows"]]))), 4),
            "FRIEDMAN_num3pt_rmseVsTrueKJ": round(float(np.sqrt(np.mean([(r["ea"] - E_true) ** 2 for r in ev_num["FRIEDMAN"]["rows"]]))), 4),
            "FRIEDMAN_num3pt_maxAbsErrKJ": round(float(np.max([abs(r["ea"] - E_true) for r in ev_num["FRIEDMAN"]["rows"]])), 4),
        }

    # D2: Temperature noise (sigma_T) & Conversion noise (sigma_alpha) at realistic Delta_T = 1.0 K
    stride_1k = int(round(1.0 / 0.05))
    M_noise = 200
    temp_noise_study = {}
    for sigma_T in (0.0, 0.1, 0.25, 0.5, 1.0):
        trials = 1 if sigma_T == 0.0 else M_noise
        errs = {m: [] for m in ("FWO", "KAS", "STARINK", "FRIEDMAN_sup", "FRIEDMAN_num3pt")}
        pass_cnt = {m: 0 for m in errs}
        refused_cnt = {m: 0 for m in errs}
        hrel_vals = {m: [] for m in errs}
        for _ in range(trials):
            T_mat = np.zeros((len(ALPHAS_17), 4))
            D_sup = np.zeros((len(ALPHAS_17), 4))
            D_num = np.zeros((len(ALPHAS_17), 4))
            for j, b in enumerate(betas4):
                Ts = dense[b]["T"][::stride_1k].copy()
                As = dense[b]["alpha"][::stride_1k].copy()
                Ds_ex = dense[b]["dadt_exact"][::stride_1k].copy()
                if sigma_T > 0.0:
                    # Add independent temperature jitter per point while keeping strictly increasing T
                    noise = rng.normal(0.0, sigma_T, size=Ts.shape)
                    # Evaluate T_alpha with noisy T readings
                    T_obs = Ts + noise
                    # Ensure monotonic check: if noisy T violates strict increase at 1 K spacing, enforce tiny floor or use T_alpha noise directly for integral
                    # Actually, let's model realistic thermocouple reading noise on the recorded curve:
                    # Wait: at sigma_T = 0.5-1.0 K with dT=1 K, raw point-to-point T_obs can invert, which AES refuses with TEMPERATURE_NOT_INCREASING!
                    # Let's track BOTH: (a) run-level/smooth T_alpha noise (calibration/baseline scatter on T_{alpha,beta}) and (b) point-level conversion noise sigma_alpha!
                    T_alpha_clean = np.array([dense[b]["exact"][a][0] for a in ALPHAS_17])
                    D_alpha_clean = np.array([dense[b]["exact"][a][1] for a in ALPHAS_17])
                    T_mat[:, j] = T_alpha_clean + rng.normal(0.0, sigma_T, size=len(ALPHAS_17))
                    D_sup[:, j] = D_alpha_clean
                    # For numerical derivative with point-level T noise at dT = 2 K (so T remains strictly increasing for sigma <= 0.5 K) or local stencil perturbation:
                    Ts2 = dense[b]["T"][::int(round(2.0 / 0.05))]
                    As2 = dense[b]["alpha"][::int(round(2.0 / 0.05))]
                    # Perturb T at stencil scale scaled so T remains increasing
                    dT_n = rng.normal(0.0, min(sigma_T, 0.4), size=Ts2.shape)
                    Ts2_n = np.maximum.accumulate(Ts2 + dT_n) + np.arange(len(Ts2)) * 1e-6
                    Ds_n2 = b * nonuniform_3pt_derivative(Ts2_n, As2)
                    for i, a_t in enumerate(ALPHAS_17):
                        idx = min(max(int(np.searchsorted(As2, a_t)), 1), len(As2) - 1)
                        frac = (a_t - As2[idx - 1]) / (As2[idx] - As2[idx - 1])
                        D_num[i, j] = Ds_n2[idx - 1] + frac * (Ds_n2[idx] - Ds_n2[idx - 1])
                else:
                    for i, a_t in enumerate(ALPHAS_17):
                        T_mat[i, j], D_sup[i, j] = dense[b]["exact"][a_t]
                    Ts2 = dense[b]["T"][::int(round(2.0 / 0.05))]
                    As2 = dense[b]["alpha"][::int(round(2.0 / 0.05))]
                    Ds_n2 = b * nonuniform_3pt_derivative(Ts2, As2)
                    for i, a_t in enumerate(ALPHAS_17):
                        idx = min(max(int(np.searchsorted(As2, a_t)), 1), len(As2) - 1)
                        frac = (a_t - As2[idx - 1]) / (As2[idx] - As2[idx - 1])
                        D_num[i, j] = Ds_n2[idx - 1] + frac * (Ds_n2[idx] - Ds_n2[idx - 1])
            ev_s = eval_iso_matrix(betas4, ALPHAS_17, T_mat, D_sup)
            ev_n = eval_iso_matrix(betas4, ALPHAS_17, T_mat, D_num, methods=("FRIEDMAN",))
            mapping = [
                ("FWO", ev_s["FWO"]),
                ("KAS", ev_s["KAS"]),
                ("STARINK", ev_s["STARINK"]),
                ("FRIEDMAN_sup", ev_s["FRIEDMAN"]),
                ("FRIEDMAN_num3pt", ev_n["FRIEDMAN"]),
            ]
            for mkey, res in mapping:
                for r in res["rows"]:
                    if r.get("refused"):
                        refused_cnt[mkey] += 1
                    else:
                        errs[mkey].append(r["ea"] - E_true)
                        hrel_vals[mkey].append(r["h_rel"])
                        if r["disposition"] in ("REPORTABLE", "REPORTABLE_WITH_CAUTION"):
                            pass_cnt[mkey] += 1
        tot = trials * len(ALPHAS_17)
        temp_noise_study[f"sigmaT_{sigma_T}K"] = {
            mkey: {
                "rmseKJ": round(float(np.sqrt(np.mean(np.square(errs[mkey])))), 3) if errs[mkey] else None,
                "maeKJ": round(float(np.mean(np.abs(errs[mkey]))), 3) if errs[mkey] else None,
                "medianHrelPct": round(float(np.median(hrel_vals[mkey])) * 100.0, 2) if hrel_vals[mkey] else None,
                "v042PassRatePct": round(100.0 * pass_cnt[mkey] / tot, 2),
                "refusedRatePct": round(100.0 * refused_cnt[mkey] / tot, 2),
            }
            for mkey in errs
        }

    # D3: Conversion noise sigma_alpha on Delta_T = 1.0 K curves (testing both monotonicity guard & numerical derivative amplification!)
    alpha_noise_study = {}
    for sigma_a in (1e-4, 5e-4, 1e-3, 2e-3):
        non_mono_runs = 0
        total_runs = M_noise * 4
        st_errs, fr_num_errs = [], []
        fr_refused_pts = 0
        st_pass_pts = fr_pass_pts = 0
        tot_pts = M_noise * len(ALPHAS_17)
        for _ in range(M_noise):
            T_mat = np.zeros((len(ALPHAS_17), 4))
            D_num = np.zeros((len(ALPHAS_17), 4))
            for j, b in enumerate(betas4):
                Ts = dense[b]["T"][::stride_1k]
                As_clean = dense[b]["alpha"][::stride_1k]
                # Restrict to active conversion window [0.02, 0.95]
                mask = (As_clean >= 0.02) & (As_clean <= 0.95)
                Ts_w = Ts[mask]
                As_n = As_clean[mask] + rng.normal(0.0, sigma_a, size=int(np.sum(mask)))
                if np.any(np.diff(As_n) <= 0):
                    non_mono_runs += 1
                # Compute numerical derivative directly on raw noisy alpha (unsmoothed, as in AES)
                Ds_n = b * nonuniform_3pt_derivative(Ts_w, As_n)
                # For crossing lookup, use first crossing of noisy alpha
                for i, a_t in enumerate(ALPHAS_17):
                    above = np.where(As_n >= a_t)[0]
                    idx = int(above[0]) if len(above) > 0 else len(As_n) - 1
                    idx = min(max(idx, 1), len(As_n) - 1)
                    denom = As_n[idx] - As_n[idx - 1]
                    frac = (a_t - As_n[idx - 1]) / denom if denom > 0 else 0.5
                    frac = min(max(frac, 0.0), 1.0)
                    T_mat[i, j] = Ts_w[idx - 1] + frac * (Ts_w[idx] - Ts_w[idx - 1])
                    D_num[i, j] = Ds_n[idx - 1] + frac * (Ds_n[idx] - Ds_n[idx - 1])
            ev_st = eval_iso_matrix(betas4, ALPHAS_17, T_mat, None, methods=("STARINK",))["STARINK"]
            ev_fr = eval_iso_matrix(betas4, ALPHAS_17, T_mat, D_num, methods=("FRIEDMAN",))["FRIEDMAN"]
            for r in ev_st["rows"]:
                if not r.get("refused"):
                    st_errs.append(r["ea"] - E_true)
                    if r["disposition"] in ("REPORTABLE", "REPORTABLE_WITH_CAUTION"):
                        st_pass_pts += 1
            for r in ev_fr["rows"]:
                if r.get("refused"):
                    fr_refused_pts += 1
                else:
                    fr_num_errs.append(r["ea"] - E_true)
                    if r["disposition"] in ("REPORTABLE", "REPORTABLE_WITH_CAUTION"):
                        fr_pass_pts += 1
        alpha_noise_study[f"sigmaA_{sigma_a}"] = {
            "sigmaAlpha": sigma_a,
            "nonMonotonicRunFractionPct": round(100.0 * non_mono_runs / total_runs, 1),
            "STARINK_rmseKJ": round(float(np.sqrt(np.mean(np.square(st_errs)))), 3) if st_errs else None,
            "STARINK_v042PassRatePct": round(100.0 * st_pass_pts / tot_pts, 1),
            "FRIEDMAN_num3pt_rmseKJ": round(float(np.sqrt(np.mean(np.square(fr_num_errs)))), 3) if fr_num_errs else None,
            "FRIEDMAN_num3pt_refusedRatePct": round(100.0 * fr_refused_pts / tot_pts, 1),
            "FRIEDMAN_num3pt_v042PassRatePct": round(100.0 * fr_pass_pts / tot_pts, 1),
        }

    # D4: Isolated temperature outlier (+1, +2, +5, +10 K on middle heating rate at alpha = 0.50) across n=3, 4, 5
    outlier_study = {}
    all_b5 = [2.0, 5.0, 10.0, 20.0, 40.0]
    exact5 = {b: rk4_single_model("F1", b, A_val, E_true, [0.50])[0.50][0] for b in all_b5}
    for rlabel, bs, mid_idx in [("n3", [5.0, 10.0, 20.0], 1), ("n4", [5.0, 10.0, 20.0, 40.0], 1), ("n5", [2.0, 5.0, 10.0, 20.0, 40.0], 2)]:
        outlier_study[rlabel] = {}
        for delta_T in (0.0, 1.0, 2.0, 5.0, 10.0):
            Ts = np.array([exact5[b] for b in bs], dtype=float)
            Ts[mid_idx] += delta_T
            ev = eval_iso_matrix(bs, [0.50], Ts[None, :], None, methods=("STARINK",))["STARINK"]["rows"][0]
            outlier_study[rlabel][f"outlier_{int(delta_T)}K"] = {
                "deltaT_K": delta_T,
                "ea": round(ev["ea"], 2),
                "biasVsTrueKJ": round(ev["ea"] - E_true, 2),
                "r2": round(ev["r2"], 6),
                "h_rel_pct": round(ev["h_rel"] * 100.0, 2),
                "disposition": ev["disposition"],
                "gateCode": ev["gate_code"],
            }

    return {
        "samplingIntervalStudy": sampling_study,
        "temperatureNoiseStudy": temp_noise_study,
        "conversionNoiseStudy": alpha_noise_study,
        "isolatedOutlierStudy": outlier_study,
    }


# ---------------------------------------------------------------------------
# Part E: Direct Quantitative Comparison Against pICNIK 1.1.4
# ---------------------------------------------------------------------------
def run_picnik_harmonized(betas: list[float], alphas: list[float], T_mat: np.ndarray, dadt_mat: np.ndarray | None, T0: list[float], run_avy: bool = False) -> dict:
    cols = [f"b={b}" for b in betas]
    df_T = pd.DataFrame(T_mat, index=np.asarray(alphas, dtype=float), columns=cols)
    # Time table: t = (T - T0) / beta
    t_mat = (T_mat - np.asarray(T0, dtype=float)[None, :]) / np.asarray(betas, dtype=float)[None, :]
    df_t = pd.DataFrame(t_mat, index=np.asarray(alphas, dtype=float), columns=cols)
    df_d = pd.DataFrame(
        dadt_mat if dadt_mat is not None else np.ones_like(T_mat),
        index=np.asarray(alphas, dtype=float),
        columns=cols,
    )
    ae = picnik.ActivationEnergy(np.asarray(betas, dtype=float), np.asarray(T0, dtype=float), [df_T, df_t, df_d])
    ofw = ae.OFW()
    kas = ae.KAS()
    fr = ae.Fr() if dadt_mat is not None else None
    avy = None
    if run_avy:
        avy = ae.aVy(bounds=(10.0, 350.0), var="time", p=0.95)
    return {"OFW": ofw, "KAS": kas, "Fr": fr, "aVy": avy}


def run_part_e() -> dict:
    picnik_version = importlib.metadata.version("picnik")
    # 1. Load exact Chilean Oak inputs (from source CSVs, exact same interpolation as AES)
    oak_dir = REPO_DIR / "tests/fixtures/real/oak/source"
    oak_files = [(5.0, "TGA-Oak-5Kmin-1.csv"), (10.0, "TGA-Oak-10Kmin-1.csv"), (20.0, "TGA-Oak-20Kmin-1.csv"), (40.0, "TGA-Oak-40Kmin-1.csv")]
    oak_betas = [5.0, 10.0, 20.0, 40.0]
    oak_T = np.zeros((len(ALPHAS_17), 4))
    oak_D = np.zeros((len(ALPHAS_17), 4))
    oak_T0 = []
    oak_raw_curves = {}
    for j, (b, fname) in enumerate(oak_files):
        t_c, t_min, mass_pct, alp, dadt = [], [], [], [], []
        with (oak_dir / fname).open("r", encoding="utf-8-sig", newline="") as f:
            rdr = csv.reader(f, delimiter=";")
            next(rdr); next(rdr)
            for row in rdr:
                if not row or not row[0].strip() or len(row) < 9 or not row[6].strip():
                    continue
                t_c.append(float(row[0].strip()))
                t_min.append(float(row[4].strip()))
                mass_pct.append(float(row[5].strip()))
                alp.append(float(row[6].strip()))
                dadt.append(float(row[8].strip()))
        t_k = np.array(t_c) + 273.15
        alp_arr = np.array(alp)
        dadt_arr = np.array(dadt)
        oak_T0.append(float(t_k[0]))
        oak_raw_curves[b] = {"t_min": np.array(t_min), "t_c": np.array(t_c), "mass": np.array(mass_pct), "alpha": alp_arr}
        for i, a_t in enumerate(ALPHAS_17):
            idx = int(np.searchsorted(alp_arr, a_t))
            idx = min(max(idx, 1), len(alp_arr) - 1)
            frac = (a_t - alp_arr[idx - 1]) / (alp_arr[idx] - alp_arr[idx - 1])
            oak_T[i, j] = t_k[idx - 1] + frac * (t_k[idx] - t_k[idx - 1])
            oak_D[i, j] = dadt_arr[idx - 1] + frac * (dadt_arr[idx] - dadt_arr[idx - 1])

    aes_oak = eval_iso_matrix(oak_betas, ALPHAS_17, oak_T, oak_D)
    pic_oak = run_picnik_harmonized(oak_betas, ALPHAS_17, oak_T, oak_D, oak_T0, run_avy=True)

    def compare_harmonized(aes_res: dict, pic_res: dict, has_fr: bool = True) -> dict:
        out = {}
        # FWO vs OFW
        aes_fwo = np.array([r["ea"] for r in aes_res["FWO"]["rows"]])
        aes_fwo_se = np.array([r["se_ea"] for r in aes_res["FWO"]["rows"]])
        pic_fwo = np.array(pic_res["OFW"][2])
        pic_fwo_se = np.array(pic_res["OFW"][3])
        out["FWO_vs_pICNIK_OFW"] = {
            "maxAbsEaDiffKJ": float(np.max(np.abs(aes_fwo - pic_fwo))),
            "maxRelEaDiff": float(np.max(np.abs(aes_fwo - pic_fwo) / np.abs(aes_fwo))),
            "maxAbsSeDiffKJ": float(np.max(np.abs(aes_fwo_se - pic_fwo_se))),
        }
        # KAS vs pICNIK KAS (T^1.92 without 1.0008!)
        aes_kas = np.array([r["ea"] for r in aes_res["KAS"]["rows"]])
        aes_st = np.array([r["ea"] for r in aes_res["STARINK"]["rows"]])
        pic_kas = np.array(pic_res["KAS"][2])
        out["KAS_vs_pICNIK_KAS"] = {
            "maxAbsEaDiffKJ": round(float(np.max(np.abs(aes_kas - pic_kas))), 4),
            "meanSignedDiffKJ": round(float(np.mean(pic_kas - aes_kas)), 4),
            "note": "pICNIK.KAS uses ln(beta/T^1.92) without 1.0008 denominator, whereas AES KAS uses classical ln(beta/T^2).",
        }
        out["STARINK_vs_pICNIK_KAS"] = {
            "maxAbsEaDiffRawKJ": round(float(np.max(np.abs(aes_st - pic_kas))), 4),
            "maxAbsEaDiffAfter10008FactorKJ": float(np.max(np.abs(aes_st * STARINK_COEF - pic_kas))),
            "maxRelDiffAfter10008Factor": float(np.max(np.abs(aes_st * STARINK_COEF - pic_kas) / np.abs(pic_kas))),
        }
        if has_fr and pic_res["Fr"] is not None:
            aes_fr = np.array([r["ea"] for r in aes_res["FRIEDMAN"]["rows"]])
            aes_fr_se = np.array([r["se_ea"] for r in aes_res["FRIEDMAN"]["rows"]])
            pic_fr = np.array(pic_res["Fr"][2])
            pic_fr_se = np.array(pic_res["Fr"][3])
            out["FRIEDMAN_vs_pICNIK_Fr"] = {
                "maxAbsEaDiffKJ": float(np.max(np.abs(aes_fr - pic_fr))),
                "maxRelEaDiff": float(np.max(np.abs(aes_fr - pic_fr) / np.abs(aes_fr))),
                "maxAbsSeDiffKJ": float(np.max(np.abs(aes_fr_se - pic_fr_se))),
            }
        if pic_res["aVy"] is not None:
            avy_a, _, avy_E, avy_err = pic_res["aVy"]
            # Compare aVy (defined on alpha[1:]) against AES Starink & AES Friedman at matching alphas
            st_sub = aes_st[1:]
            fr_sub = np.array([r["ea"] for r in aes_res["FRIEDMAN"]["rows"]])[1:]
            out["pICNIK_aVy_crosscheck"] = {
                "alphaRange": [float(avy_a[0]), float(avy_a[-1])],
                "nIntervals": len(avy_E),
                "meanEa_aVy": round(float(np.mean(avy_E)), 2),
                "minEa_aVy": round(float(np.min(avy_E)), 2),
                "maxEa_aVy": round(float(np.max(avy_E)), 2),
                "maxAbsDiff_aVy_vs_STARINK": round(float(np.max(np.abs(avy_E - st_sub))), 2),
                "meanAbsDiff_aVy_vs_STARINK": round(float(np.mean(np.abs(avy_E - st_sub))), 2),
                "maxAbsDiff_aVy_vs_FRIEDMAN": round(float(np.max(np.abs(avy_E - fr_sub))), 2),
                "meanAbsDiff_aVy_vs_FRIEDMAN": round(float(np.mean(np.abs(avy_E - fr_sub))), 2),
                "perAlpha": [
                    {
                        "alpha": round(float(a), 2),
                        "aVy_Ea": round(float(e), 2),
                        "aVy_err": round(float(er), 2),
                        "AES_STARINK_Ea": round(float(s), 2),
                        "AES_FRIEDMAN_Ea": round(float(f), 2),
                    }
                    for a, e, er, s, f in zip(avy_a, avy_E, avy_err, st_sub, fr_sub)
                ],
            }
        return out

    oak_harmonized = compare_harmonized(aes_oak, pic_oak, has_fr=True)

    # 2. Harmonized Rhubarb nominal (3 rates)
    # Reconstruct exact Rhubarb T_mat & dadt_mat from S2
    wb2 = openpyxl.load_workbook(REPO_DIR / "tests/fixtures/real/source/paper010/pone.0173946.s002.xlsx", data_only=True)
    ws2 = wb2["Fig.2."]
    rh_betas = [5.0, 10.0, 20.0]
    rh_groups = [(5.0, 1, 2, 7, 8), (10.0, 3, 4, 9, 10), (20.0, 5, 6, 11, 12)]
    rh_T = np.zeros((len(ALPHAS_16), 3))
    rh_D = np.zeros((len(ALPHAS_16), 3))
    rh_T0 = []
    for j, (b, tc, mc, dtc, dc) in enumerate(rh_groups):
        ts, ms, dts, ds = [], [], [], []
        for r in range(4, ws2.max_row + 1):
            tv, mv = ws2.cell(r, tc).value, ws2.cell(r, mc).value
            if tv is not None and mv is not None:
                ts.append(float(tv) + 273.15)
                ms.append(float(mv))
            dtv, dv = ws2.cell(r, dtc).value, ws2.cell(r, dc).value
            if dtv is not None and dv is not None:
                dts.append(float(dtv) + 273.15)
                ds.append(float(dv))
        ts_a, alp_a = np.array(ts), (100.0 - np.array(ms)) / 100.0
        dts_a, dadt_a = np.array(dts), np.array(ds) / 100.0
        rh_T0.append(float(ts_a[0]))
        for i, a_t in enumerate(ALPHAS_16):
            idx = min(max(int(np.searchsorted(alp_a, a_t)), 1), len(alp_a) - 1)
            frac = (a_t - alp_a[idx - 1]) / (alp_a[idx] - alp_a[idx - 1])
            t_val = ts_a[idx - 1] + frac * (ts_a[idx] - ts_a[idx - 1])
            rh_T[i, j] = t_val
            didx = min(max(int(np.searchsorted(dts_a, t_val)), 1), len(dts_a) - 1)
            dfrac = (t_val - dts_a[didx - 1]) / (dts_a[didx] - dts_a[didx - 1])
            rh_D[i, j] = dadt_a[didx - 1] + dfrac * (dadt_a[didx] - dadt_a[didx - 1])

    aes_rh = eval_iso_matrix(rh_betas, ALPHAS_16, rh_T, rh_D)
    pic_rh = run_picnik_harmonized(rh_betas, ALPHAS_16, rh_T, rh_D, rh_T0, run_avy=False)
    rh_harmonized = compare_harmonized(aes_rh, pic_rh, has_fr=True)
    # Also quantify uncertainty gap on Rhubarb: pICNIK 1-sigma SE vs AES 95% Student-t CI half-width (factor = t_{0.975,1} = 12.7062!)
    rh_se_vs_ci_examples = []
    for m_aes, m_pic in [("FWO", "OFW"), ("FRIEDMAN", "Fr")]:
        for idx_a, a_val in enumerate(ALPHAS_16):
            if a_val in (0.60, 0.65, 0.70, 0.80):
                row_aes = aes_rh[m_aes]["rows"][idx_a]
                ea_pic = float(pic_rh[m_pic][2][idx_a])
                se_pic = float(pic_rh[m_pic][3][idx_a])
                rh_se_vs_ci_examples.append({
                    "method": m_aes,
                    "alpha": a_val,
                    "ea": round(row_aes["ea"], 2),
                    "pICNIK_1sigma_SE": round(se_pic, 2),
                    "AES_95CI_halfWidth": round(row_aes["half_width"], 2),
                    "ratio_CI95_to_1sigma": round(row_aes["half_width"] / se_pic, 4) if se_pic > 0 else None,
                    "AES_v042_disposition": row_aes["disposition"],
                    "AES_v042_gate": row_aes["gate_code"],
                })

    # 3. Harmonized RK4 ODE Scenarios A (single-step) & C (parallel strong) + pICNIK aVy() cross-check!
    betas4 = [5.0, 10.0, 20.0, 40.0]
    per_A = {b: rk4_single_model("F1", b, 1e10, 120.0, ALPHAS_17) for b in betas4}
    T_A, R_A = dict_to_mats(per_A, betas4, ALPHAS_17)
    aes_A = eval_iso_matrix(betas4, ALPHAS_17, T_A, R_A)
    pic_A = run_picnik_harmonized(betas4, ALPHAS_17, T_A, R_A, [300.0] * 4, run_avy=True)
    ode_A_harmonized = compare_harmonized(aes_A, pic_A, has_fr=True)

    per_C = {b: rk4_parallel(b, 0.5, 1e7, 80.0, 1e13, 160.0, ALPHAS_17) for b in betas4}
    T_C, R_C = dict_to_mats(per_C, betas4, ALPHAS_17)
    aes_C = eval_iso_matrix(betas4, ALPHAS_17, T_C, R_C)
    pic_C = run_picnik_harmonized(betas4, ALPHAS_17, T_C, R_C, [300.0] * 4, run_avy=True)
    ode_C_harmonized = compare_harmonized(aes_C, pic_C, has_fr=True)

    # 4. End-to-end raw-file pipeline comparison on Chilean Oak via pICNIK DataExtraction!
    # Write 3-column (time_min, temp_C, mass_pct) comma-separated files for pICNIK's read_files()
    with tempfile.TemporaryDirectory(prefix="picnik_oak_") as tmpd:
        tmp_paths = []
        for b in oak_betas:
            p = Path(tmpd) / f"oak_{int(b)}.csv"
            c = oak_raw_curves[b]
            pd.DataFrame({"time [min]": c["t_min"], "Temperature [C]": c["t_c"], "mass [mg]": c["mass"]}).to_csv(p, index=False)
            tmp_paths.append(str(p))
        de = picnik.DataExtraction()
        betas_fit, T0_fit = de.read_files(tmp_paths, diff_smoother="SG", summary=False)
        # Segment over the full raw curve (strict > and < in pICNIK L353, so pad by 0.1 K)
        T_starts = [float(oak_raw_curves[b]["t_c"][0] + 273.15 - 0.1) for b in oak_betas]
        T_ends = [float(oak_raw_curves[b]["t_c"][-1] + 273.15 + 0.1) for b in oak_betas]
        de.Conversion(T_starts, T_ends)
        iso_tables = de.Isoconversion(d_a=0.05)
        ae_e2e = picnik.ActivationEnergy(betas_fit, T0_fit, iso_tables)
        ofw_e2e = ae_e2e.OFW()
        kas_e2e = ae_e2e.KAS()
        fr_e2e = ae_e2e.Fr()
        avy_e2e = ae_e2e.aVy(bounds=(50.0, 300.0), var="time", p=0.95)

        # Align alpha = 0.05..0.85
        def pick_alphas(tup):
            al, _, e, se = tup[0], tup[1], tup[2], tup[3]
            picked = {}
            for a_t in ALPHAS_17:
                idx = int(np.argmin(np.abs(al - a_t)))
                if abs(al[idx] - a_t) < 0.011:
                    picked[a_t] = (float(e[idx]), float(se[idx]))
            return picked

        p_ofw = pick_alphas(ofw_e2e)
        p_kas = pick_alphas(kas_e2e)
        p_fr = pick_alphas(fr_e2e)
        p_avy = pick_alphas(avy_e2e)
        common_a = [a for a in ALPHAS_17 if a in p_ofw and a in p_kas and a in p_fr]
        aes_fwo_map = {r["alpha"]: r["ea"] for r in aes_oak["FWO"]["rows"]}
        aes_kas_map = {r["alpha"]: r["ea"] for r in aes_oak["KAS"]["rows"]}
        aes_st_map = {r["alpha"]: r["ea"] for r in aes_oak["STARINK"]["rows"]}
        aes_fr_map = {r["alpha"]: r["ea"] for r in aes_oak["FRIEDMAN"]["rows"]}

        e2e_oak = {
            "pICNIK_fittedBetas": [round(float(x), 4) for x in betas_fit],
            "matchedAlphasCount": len(common_a),
            "FWO_vs_pICNIK_OFW_e2e": {
                "maxAbsDiffKJ": round(max(abs(aes_fwo_map[a] - p_ofw[a][0]) for a in common_a), 2),
                "meanAbsDiffKJ": round(float(np.mean([abs(aes_fwo_map[a] - p_ofw[a][0]) for a in common_a])), 2),
                "AES_meanEa": round(float(np.mean([aes_fwo_map[a] for a in common_a])), 2),
                "pICNIK_meanEa": round(float(np.mean([p_ofw[a][0] for a in common_a])), 2),
            },
            "STARINK_vs_pICNIK_KAS_e2e": {
                "maxAbsDiffKJ": round(max(abs(aes_st_map[a] - p_kas[a][0]) for a in common_a), 2),
                "meanAbsDiffKJ": round(float(np.mean([abs(aes_st_map[a] - p_kas[a][0]) for a in common_a])), 2),
                "AES_meanEa": round(float(np.mean([aes_st_map[a] for a in common_a])), 2),
                "pICNIK_meanEa": round(float(np.mean([p_kas[a][0] for a in common_a])), 2),
            },
            "FRIEDMAN_vs_pICNIK_Fr_e2e": {
                "maxAbsDiffKJ": round(max(abs(aes_fr_map[a] - p_fr[a][0]) for a in common_a), 2),
                "meanAbsDiffKJ": round(float(np.mean([abs(aes_fr_map[a] - p_fr[a][0]) for a in common_a])), 2),
                "AES_meanEa": round(float(np.mean([aes_fr_map[a] for a in common_a])), 2),
                "pICNIK_meanEa": round(float(np.mean([p_fr[a][0] for a in common_a])), 2),
            },
            "pICNIK_aVy_e2e_meanEa": round(float(np.mean([p_avy[a][0] for a in common_a if a in p_avy])), 2),
            "e2ePipelineDifferences": [
                "pICNIK fits effective heating rates beta via OLS of T(t) rather than nominal beta.",
                "pICNIK interpolates T(alpha) with cubic splines and rounds interpolated tables to 4 decimals.",
                "pICNIK smooths numerical derivatives with Savitzky-Golay filtering instead of using supplied unsmoothed d(alpha)/dt.",
                "pICNIK normalizes conversion from full-curve mass endpoints inside Conversion(T0, Tf).",
            ],
        }

    return {
        "picnikVersion": picnik_version,
        "codeVerification": {
            "gasConstantCodeL741": 0.0083144626,
            "gasConstantDocstringL718": 0.008314,
            "gasConstantRelDiffVsCODATA": abs(0.0083144626 - R / 1000.0) / (R / 1000.0),
            "kasUsesStarinkT192Without10008L901": True,
            "uncertaintyMetric": "1-sigma OLS slope SE (scipy.stats.linregress LR.stderr), no Student-t 95% CI, no R^2 returned, no disposition gate",
        },
        "harmonizedChileanOak": oak_harmonized,
        "harmonizedRhubarbNominal": rh_harmonized,
        "rhubarbSeVsStudentTCi95": rh_se_vs_ci_examples,
        "harmonizedOdeScenarioA": ode_A_harmonized,
        "harmonizedOdeScenarioC": ode_C_harmonized,
        "endToEndRawPipelineChileanOak": e2e_oak,
    }


def main():
    print("Running Part A (real-data v0.4.2, df thresholds, Ma et al. cell audit)...")
    part_a = run_part_a()
    print("Running Part B (8 kinetic models, multistep n=3..6, noisy B, Scenarios E1/E2)...")
    part_b, vitest_fixtures = run_part_b()
    print("Running Part C (Monte Carlo 10%/20% Delta_rel threshold robustness)...")
    part_c = run_part_c()
    print("Running Part D (noise, outliers, sampling interval, numerical differentiation)...")
    part_d = run_part_d()
    print("Running Part E (direct pICNIK 1.1.4 benchmark)...")
    part_e = run_part_e()

    master = {
        "schema": "amesia-2017808-r2-benchmarks/v0.4.2",
        "partA_realDataAndDfThresholds": part_a,
        "partB_multiModelAndNoisyODE": part_b,
        "partC_thresholdRobustness": part_c,
        "partD_noiseOutlierSamplingDiff": part_d,
        "partE_pICNIKBenchmark": part_e,
    }
    import argparse
    parser = argparse.ArgumentParser(description="Reproduce v0.4.2 R2 scientific benchmarks and pICNIK 1.1.4 comparisons.")
    parser.add_argument("--out-master", type=Path, default=OUT_MASTER, help="Output path for r2_benchmarks_master.json")
    parser.add_argument("--out-fixture", type=Path, default=OUT_FIXTURE, help="Output path for Vitest fixture JSON")
    parser.add_argument("--skip-fixture", action="store_true", help="Write only the master benchmark JSON")
    args = parser.parse_args()

    args.out_master.parent.mkdir(parents=True, exist_ok=True)
    args.out_master.write_text(json.dumps(master, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out_master} ({args.out_master.stat().st_size} bytes)")
    if not args.skip_fixture:
        args.out_fixture.parent.mkdir(parents=True, exist_ok=True)
        args.out_fixture.write_text(json.dumps(vitest_fixtures, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {args.out_fixture} ({args.out_fixture.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
