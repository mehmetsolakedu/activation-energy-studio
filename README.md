# Activation Energy Studio

Activation Energy Studio is a self-contained, offline browser application for transparent apparent activation-energy analysis of multi-heating-rate thermoanalytical data.

Version `0.4.2` distributes a single-file offline HTML application (`release/v0.4.2/Activation-Energy-Studio-v0.4.2.html`, `2,565,720` bytes, SHA-256 `788fedd516d0d351dea5a99008bd8e571e88eeeedea43cc67260707f17c3be1f`) that runs locally in a desktop browser without installation or external network calls:

1. Import `.csv`, `.tsv`, `.txt`, or `.xlsx` multi-rate thermal-analysis files locally (`papaparse` `5.5.4`, `read-excel-file` `9.3.10`, and `fflate` `0.8.3`).
2. Inspect and confirm worksheet selection, header row, table layout (long table or side-by-side wide series), column roles, physical units, heating rates, stage anchors (`m0`, `mf`), experimental context, and excluded columns.
3. Evaluate four conversion-resolved isoconversional methods—Flynn–Wall–Ozawa (`FWO`), Kissinger–Akahira–Sunose (`KAS`), `Starink`, and `Friedman`—alongside a separate `Kissinger` peak-temperature (`beta`–`Tp`) pathway.
4. Qualify each conversion point, method, and overall analysis with one of four machine-coded scientific dispositions:
   - `REPORTABLE`
   - `REPORTABLE_WITH_CAUTION`
   - `CALCULATED_UNRELIABLE`
   - `CALCULATION_REJECTED`
5. Export coordinated `PDF`, `CSV`, and `JSON` reports conforming to schema `activation-energy-studio/project-report/v7` (`activation-energy-core/v3`, `activation-energy-formulas/v1`) with SHA-256 input hashes, transformed regression coordinates, exact Student-`t` 95% confidence limits, active diagnostic warnings, and source-row traceability.

## Highlights in v0.4.2

- **Relative 95% CI half-width precision gate (`ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED`):** Adds a configurable precision bound (`maximumRelativeHalfWidth`, default `0.50`, i.e., `h_rel <= 50%` of apparent `Ea`) above `ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE`. At `n = 3` (`df = 1`), `h_rel <= 50%` requires `R^2 >= 0.998454` (tightening the `R^2 > 0.99384` zero-exclusion floor).
- **ICTAC-aligned cumulative integral bias warning (`INTEGRAL_METHOD_VARIABLE_EA_BIAS`):** Whenever relative variation across conversion reaches 10% or more (`POSSIBLE_MULTISTEP_EA_VARIATION` or `MULTISTEP_EA_VARIATION`), cumulative integral methods (`FWO`, `KAS`, and `Starink`) attach `INTEGRAL_METHOD_VARIABLE_EA_BIAS` recommending comparison against differential `Friedman` or small-interval incremental integration.
- **Expanded verification suite:** Validated across 465 automated tests (`npm test`), independent 50-digit Python `Decimal` benchmarks (including five-rate Kissinger `df = 3`), eight solid-state kinetic models (`F1`, `F2`, `A2`, `A3`, `R2`, `R3`, `D3`, `Bna`), four multistep ODE schemes, noisy Scenario B (`0.1–0.5 K`), Monte Carlo `Delta_rel` threshold robustness, noise/outlier/sampling/differentiation benchmarks, direct quantitative comparison against `pICNIK 1.1.4`, and cross-OS offline browser runs on both macOS and Windows.

## Distribution and historical archives

- **Source repository:** <https://github.com/mehmetsolakedu/activation-energy-studio>
- **Web application:** <https://mehmetsolak.cc/activation-energy-studio/>
- **Scientific specification:** [`docs/SCIENTIFIC_SPECIFICATION.md`](docs/SCIENTIFIC_SPECIFICATION.md)
- **Current release package (`v0.4.2`):** [`release/v0.4.2/`](release/v0.4.2/) (`Activation-Energy-Studio-v0.4.2.html`, [`MANIFEST.v0.4.2.json`](release/v0.4.2/MANIFEST.v0.4.2.json), [`SHA256SUMS.v0.4.2.txt`](release/v0.4.2/SHA256SUMS.v0.4.2.txt), [`SBOM.production.cdx.json`](release/v0.4.2/SBOM.production.cdx.json), [`QUICK_START.md`](release/v0.4.2/QUICK_START.md), and [`RELEASE_NOTES_v0.4.2.md`](release/v0.4.2/RELEASE_NOTES_v0.4.2.md))
- **Immutable historical packages:** Versioned packages in [`release/v0.4.1/`](release/v0.4.1/), [`release/v0.4.0/`](release/v0.4.0/), [`release/v0.3.2/`](release/v0.3.2/) (archived on Zenodo at <https://doi.org/10.5281/zenodo.21921403>, Concept DOI <https://doi.org/10.5281/zenodo.21921402>), and [`release/v0.3.1/`](release/v0.3.1/) remain hash-locked for historical reproducibility.

## Local development and verification

Requires Node.js `22.x` and `npm` `10.x`:

```bash
npm ci
npm run check
```

Individual commands:

- `npm run dev` — start the local Vite development server.
- `npm test` — execute the Vitest unit and integration test suite.
- `npm run typecheck` — run TypeScript static type checking.
- `npm run build` — compile TypeScript and bundle the single-file offline HTML application into `dist/index.html`.
- `npm run verify:offline` — verify that the compiled HTML contains inline code and styles with zero external network references.
- `npm run verify:release-manifest:v0.4.2` — verify the SHA-256 manifest and checksums of the `v0.4.2` release package.

## Licensing and third-party data

Activation Energy Studio source code and documentation are distributed under the [MIT License](LICENSE). Reported quantities are apparent activation energies defined within the documented sample, atmosphere, reaction stage, conversion domain, heating-rate design, and preprocessing settings.

Third-party public thermoanalytical datasets included in bundled examples, test benchmarks, and verification tables retain their original `CC BY 4.0` licenses and attributions as documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`docs/verification-v0.4.1/source_data_identities_and_rights.csv`](docs/verification-v0.4.1/source_data_identities_and_rights.csv). The MIT software license does not relicense third-party experimental data.
