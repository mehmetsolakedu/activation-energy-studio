// @vitest-environment node

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  analyzeActivationEnergy,
  type IsoConversionalMethod,
  type ThermalRun,
} from '../src/core';
import {
  DEFAULT_MAXIMUM_RELATIVE_HALF_WIDTH,
  assessScientificDisposition,
} from '../src/product/disposition';
import {
  ingestThermalFiles,
  type IngestionOptions,
  type WideSeriesDefinition,
} from '../src/io';
import { buildThermalRuns } from '../src/integration';
import { createProjectReport } from '../src/report';
import { hasEnglishDiagnosticCopy, diagnosticMessage } from '../src/diagnostics/en';

function makeThreeRateRunsForR2(r2Target: number): ThermalRun[] {
  // Construct 3 heating rates (5, 10, 20 K/min) at alpha = 0.5 such that FWO
  // (y = ln(beta) vs x = 1/T) achieves the requested R^2 cleanly at df = 1.
  // With x = [x1, x2, x3], exact linearity has x2 = (x1 + x3)/2; shifting x2 by
  // delta produces a deterministic R^2 = 1 / (1 + (2/3) * (delta / halfSpan)^2)
  // wait: let's solve directly via y = [ln 5, ln 10, ln 20] = [a - d, a, a + d],
  // x = [x0 + h, x0 + u, x0 - h]:
  // mx = x0 + u/3, dx = [h - u/3, 2u/3, -h - u/3], dy = [-d, 0, d]
  // sxx = 2h^2 + (2/3)u^2, sxy = -2hd, syy = 2d^2
  // R^2 = sxy^2 / (sxx * syy) = 4 h^2 d^2 / (2 d^2 * (2h^2 + (2/3)u^2)) = 1 / (1 + u^2 / (3 h^2))
  // So u = h * sqrt(3 * (1 - R^2) / R^2)!
  const x0 = 0.00174;
  const h = 0.00006;
  const u = h * Math.sqrt((3 * (1 - r2Target)) / r2Target);
  const t5 = 1 / (x0 + h);
  const t10 = 1 / (x0 + u);
  const t20 = 1 / (x0 - h);
  return [
    {
      id: 'r-5',
      heatingRate: 5,
      heatingRateUnit: 'K/min',
      temperatureUnit: 'K',
      sampleId: 'ci-boundary-check',
      atmosphere: 'N2',
      stage: 'stage-1',
      points: [
        { temperature: t5 - 20, alpha: 0.2 },
        { temperature: t5, alpha: 0.5 },
        { temperature: t5 + 20, alpha: 0.8 },
      ],
    },
    {
      id: 'r-10',
      heatingRate: 10,
      heatingRateUnit: 'K/min',
      temperatureUnit: 'K',
      sampleId: 'ci-boundary-check',
      atmosphere: 'N2',
      stage: 'stage-1',
      points: [
        { temperature: t10 - 20, alpha: 0.2 },
        { temperature: t10, alpha: 0.5 },
        { temperature: t10 + 20, alpha: 0.8 },
      ],
    },
    {
      id: 'r-20',
      heatingRate: 20,
      heatingRateUnit: 'K/min',
      temperatureUnit: 'K',
      sampleId: 'ci-boundary-check',
      atmosphere: 'N2',
      stage: 'stage-1',
      points: [
        { temperature: t20 - 20, alpha: 0.2 },
        { temperature: t20, alpha: 0.5 },
        { temperature: t20 + 20, alpha: 0.8 },
      ],
    },
  ];
}

describe('v0.4.2 relative 95% CI half-width precision gate (h_rel <= 50%)', () => {
  it('exposes default maximumRelativeHalfWidth = 0.50 and English diagnostic copy', () => {
    expect(DEFAULT_MAXIMUM_RELATIVE_HALF_WIDTH).toBe(0.5);
    expect(hasEnglishDiagnosticCopy('ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED')).toBe(true);
    expect(diagnosticMessage('ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED', '')).toContain('50%');
  });

  it('rejects invalid maximumRelativeHalfWidth inputs cleanly', () => {
    const analysis = analyzeActivationEnergy(makeThreeRateRunsForR2(0.9995), {
      alphaValues: [0.5],
      methods: ['FWO'],
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    for (const invalid of [0, -0.25, 1.01, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(() =>
        assessScientificDisposition(analysis, {
          alphaGrid: [0.5],
          minimumReportableR2: 0.98,
          maximumRelativeHalfWidth: invalid,
        }),
      ).toThrow(RangeError);
    }
  });

  it('enforces the exact df=1 boundary R^2 = 0.9984539... for h_rel <= 50%', () => {
    // Just below R^2 = 0.9984539 -> h_rel > 0.50 (but CI still excludes zero since R^2 > 0.99384)
    const belowAnalysis = analyzeActivationEnergy(makeThreeRateRunsForR2(0.9980), {
      alphaValues: [0.5],
      methods: ['FWO'],
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const belowDisp = assessScientificDisposition(belowAnalysis, {
      alphaGrid: [0.5],
      minimumReportableR2: 0.98,
    });
    const belowPt = belowDisp.methods[0]!.results[0]!;
    expect(belowDisp.maximumRelativeHalfWidth).toBe(0.5);
    expect(belowPt.relativeHalfWidth95).toBeGreaterThan(0.5);
    expect(belowPt.relativeHalfWidth95).toBeLessThan(1.0);
    expect(belowPt.disposition).toBe('CALCULATED_UNRELIABLE');
    expect(belowPt.reasons.map((r) => r.code)).toContain('ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED');
    expect(belowPt.reasons.map((r) => r.code)).not.toContain('ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE');

    // Just above R^2 = 0.9984539 -> h_rel < 0.50 -> REPORTABLE_WITH_CAUTION (due to n=3 LIMITED_HEATING_RATES)
    const aboveAnalysis = analyzeActivationEnergy(makeThreeRateRunsForR2(0.9988), {
      alphaValues: [0.5],
      methods: ['FWO'],
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const aboveDisp = assessScientificDisposition(aboveAnalysis, {
      alphaGrid: [0.5],
      minimumReportableR2: 0.98,
    });
    const abovePt = aboveDisp.methods[0]!.results[0]!;
    expect(abovePt.relativeHalfWidth95).toBeLessThan(0.5);
    expect(abovePt.disposition).toBe('REPORTABLE_WITH_CAUTION');
    expect(abovePt.reasons.map((r) => r.code)).not.toContain('ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED');
  });

  it('retains all 51/51 Chilean Oak estimates (max h_rel <= 10.5%) under default v0.4.2 50% bound', async () => {
    const oakDir = resolve(process.cwd(), 'tests/fixtures/real/oak/source');
    const files = [
      { name: 'TGA-Oak-5Kmin-1.csv', beta: 5 },
      { name: 'TGA-Oak-10Kmin-1.csv', beta: 10 },
      { name: 'TGA-Oak-20Kmin-1.csv', beta: 20 },
      { name: 'TGA-Oak-40Kmin-1.csv', beta: 40 },
    ];
    const alphaGrid = Array.from({ length: 17 }, (_, i) => Number((0.05 * (i + 1)).toFixed(2)));
    const inputs = files.map(
      (f) => new File([new Uint8Array(readFileSync(resolve(oakDir, f.name)))], f.name, { type: 'text/csv' }),
    );
    const options: IngestionOptions[] = files.map((f) => ({
      layout: 'wide-series',
      headerRow: 1,
      delimiter: ';',
      decimalSeparator: '.',
      wideAlphaGrid: alphaGrid,
      wideScopeConfirmed: true,
      wideSeries: [
        {
          seriesId: `oak-${f.beta}`,
          runId: `oak-${f.beta}`,
          temperature: { columnIndex: 0, unit: 'C' },
          signal: { kind: 'alpha', columnIndex: 6, unit: 'fraction' },
          derivative: { semantic: 'dAlphaDt', valueColumnIndex: 8, unit: 'min^-1' },
          heatingRate: { value: f.beta, unit: 'K/min' },
          context: {
            sample: 'Chilean Oak (untreated)',
            atmosphere: 'N2',
            stage: 'Pyrolysis conversion branch, alpha = 0.05-0.85',
          },
        } satisfies WideSeriesDefinition,
      ],
    }));
    const batch = await ingestThermalFiles(inputs, options);
    const built = buildThermalRuns(batch);
    const analysis = analyzeActivationEnergy(built.runs, {
      alphaValues: alphaGrid,
      methods: ['FWO', 'KAS', 'STARINK'],
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const disp = assessScientificDisposition(analysis, { alphaGrid, minimumReportableR2: 0.98 });
    expect(disp.overallDisposition).toBe('REPORTABLE_WITH_CAUTION');
    const allPts = disp.methods.flatMap((m) => m.results);
    expect(allPts).toHaveLength(51);
    expect(allPts.every((r) => r.disposition === 'REPORTABLE_WITH_CAUTION')).toBe(true);
    const maxHrel = Math.max(...allPts.map((r) => r.relativeHalfWidth95 ?? 1));
    expect(maxHrel).toBeLessThan(0.11);

    const report = createProjectReport(
      analysis,
      { projectName: 'Oak v0.4.2', sourceFiles: [] },
      { analysisConfiguration: { alphaGrid, methods: ['FWO', 'KAS', 'STARINK'], minR2Warning: 0.98 } },
    );
    expect(report.reproducibility.configuration.maximumRelativeHalfWidth).toBe(0.5);
  });

  it('classifies Rhubarb direct XLSX as 2/64 REPORTABLE_WITH_CAUTION and 62/64 CALCULATED_UNRELIABLE (58 CI<=0 + 4 h_rel>50%) under v0.4.2', async () => {
    const xlsxPath = resolve(
      process.cwd(),
      'tests/fixtures/real/source/paper010/pone.0173946.s002.xlsx',
    );
    const bytes = readFileSync(xlsxPath);
    const alphaGrid = Array.from({ length: 16 }, (_, i) => Number((0.05 * (i + 1)).toFixed(2)));
    const options: IngestionOptions[] = [
      {
        layout: 'wide-series',
        sheet: 'Fig.2.',
        headerRow: 2,
        decimalSeparator: '.',
        wideAlphaGrid: alphaGrid,
        wideScopeConfirmed: true,
        wideSeries: [
          {
            seriesId: 'rh-5',
            runId: 'RH-5',
            temperature: { columnIndex: 0, unit: 'C' },
            signal: { kind: 'massPercent', columnIndex: 1, unit: '%', alphaReference: { initialValue: 100, finalValue: 0 } },
            derivative: { semantic: 'massLossRate', valueColumnIndex: 7, unit: '%/min', temperatureColumn: { columnIndex: 6, unit: 'C' } },
            heatingRate: { value: 5, unit: 'K/min' },
            context: { sample: 'Rhubarb (RH)', atmosphere: 'Simulated air (N2:O2=4:1)', stage: 'RH alpha=0.05-0.80' },
          },
          {
            seriesId: 'rh-10',
            runId: 'RH-10',
            temperature: { columnIndex: 2, unit: 'C' },
            signal: { kind: 'massPercent', columnIndex: 3, unit: '%', alphaReference: { initialValue: 100, finalValue: 0 } },
            derivative: { semantic: 'massLossRate', valueColumnIndex: 9, unit: '%/min', temperatureColumn: { columnIndex: 8, unit: 'C' } },
            heatingRate: { value: 10, unit: 'K/min' },
            context: { sample: 'Rhubarb (RH)', atmosphere: 'Simulated air (N2:O2=4:1)', stage: 'RH alpha=0.05-0.80' },
          },
          {
            seriesId: 'rh-20',
            runId: 'RH-20',
            temperature: { columnIndex: 4, unit: 'C' },
            signal: { kind: 'massPercent', columnIndex: 5, unit: '%', alphaReference: { initialValue: 100, finalValue: 0 } },
            derivative: { semantic: 'massLossRate', valueColumnIndex: 11, unit: '%/min', temperatureColumn: { columnIndex: 10, unit: 'C' } },
            heatingRate: { value: 20, unit: 'K/min' },
            context: { sample: 'Rhubarb (RH)', atmosphere: 'Simulated air (N2:O2=4:1)', stage: 'RH alpha=0.05-0.80' },
          },
        ],
      },
    ];
    const batch = await ingestThermalFiles(
      [new File([new Uint8Array(bytes)], 'pone.0173946.s002.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })],
      options,
    );
    const built = buildThermalRuns(batch);
    const methods: IsoConversionalMethod[] = ['FWO', 'KAS', 'STARINK', 'FRIEDMAN'];
    const analysis = analyzeActivationEnergy(built.runs, {
      alphaValues: alphaGrid,
      methods,
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const disp = assessScientificDisposition(analysis, { alphaGrid, minimumReportableR2: 0.98 });
    const allPts = disp.methods.flatMap((m) => m.results);
    expect(allPts).toHaveLength(64);
    const reportable = allPts.filter((r) => r.disposition === 'REPORTABLE_WITH_CAUTION');
    const ciZero = allPts.filter((r) =>
      r.reasons.some((x) => x.code === 'ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE'),
    );
    const hwExceeded = allPts.filter((r) =>
      r.reasons.some((x) => x.code === 'ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED'),
    );
    expect(reportable.map((r) => `${r.method}@${r.alpha?.toFixed(2)}`)).toEqual([
      'FWO@0.70',
      'FRIEDMAN@0.70',
    ]);
    expect(ciZero).toHaveLength(58);
    expect(hwExceeded).toHaveLength(4);
    expect(hwExceeded.map((r) => `${r.method}@${r.alpha?.toFixed(2)}`)).toEqual([
      'KAS@0.70',
      'STARINK@0.70',
      'FRIEDMAN@0.60',
      'FRIEDMAN@0.65',
    ]);
  });
});
