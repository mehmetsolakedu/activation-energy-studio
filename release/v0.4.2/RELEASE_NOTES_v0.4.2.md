# Activation Energy Studio v0.4.2 — Release Notes

Release date: **2026-12-14** · Author: **Mehmet Solak**  
Repository: <https://github.com/mehmetsolakedu/activation-energy-studio>  
Web application: <https://mehmetsolak.cc/activation-energy-studio/>  

The compiled single-file offline application `Activation-Energy-Studio-v0.4.2.html` (2,565,720 bytes) has SHA-256 `788fedd516d0d351dea5a99008bd8e571e88eeeedea43cc67260707f17c3be1f`. Historical `v0.4.1`, `v0.4.0`, and `v0.3.2` (Zenodo DOI `10.5281/zenodo.21921403`, Concept DOI `10.5281/zenodo.21921402`) packages remain preserved as immutable archives.

## Key additions in v0.4.2

- **Relative 95% confidence-interval half-width precision gate (`ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED`):**
  Adds a configurable precision gate (`maximumRelativeHalfWidth`, default `0.50`, i.e., `h_rel <= 50%` of apparent `Ea`) above `ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE`. At `n = 3` (`df = 1`), satisfying `h_rel <= 50%` requires `R^2 >= 0.998454` (tightening the `v0.4.1` `R^2 > 0.99384` zero-exclusion floor). Under this gate, all 51/51 Chilean Oak estimates (`df = 2`, `h_rel = 3.64%–10.41%`) remain `REPORTABLE_WITH_CAUTION`, whereas on three-rate rhubarb combustion (`df = 1`), 4 of the 6 previously cautious estimates are demoted to `CALCULATED_UNRELIABLE` (`2/64` retained, `62/64` unreliable).
- **Expanded multi-model ODE, threshold, noise, and external-tool benchmarks:**
  Validates the disposition layer across eight solid-state kinetic models (`F1`, `F2`, `A2`, `A3`, `R2`, `R3`, `D3`, `Bna`), four multistep schemes (parallel moderate/strong, consecutive, competing) across `n = 3–6` heating rates, noisy Scenario B (`sigma_T = 0.1–0.5 K`), Monte Carlo `10%`/`20%` `Delta_rel` threshold robustness, measurement-noise/outlier/sampling-interval/numerical-differentiation benchmarks, and direct quantitative benchmarking against `pICNIK 1.1.4`.
- **Cross-OS verification (macOS + Windows CI):**
  Adds `windows-latest` alongside `ubuntu-latest` in GitHub Actions CI, including headless Windows browser verification of `Activation-Energy-Studio-v0.4.2.html` paired with three-engine macOS verification.

## Core foundations

- Centered, scale-conditioned ordinary least squares with exact Student-t confidence limits, nonuniform three-point Lagrange derivatives, monotone temperature and time validation, bounded OOXML (`read-excel-file` 9.3.10 + `fflate` 0.8.3) and delimited-text (`papaparse` 5.5.4) ingestion, `activation-energy-core/v3`, and `activation-energy-studio/project-report/v7`.
- Locked production dependency tree (33 production packages, zero `npm audit --omit=dev` advisories).
