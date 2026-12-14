import { describe, expect, it } from 'vitest';

import fixture from './fixtures/audit-v042/r2-extended-validation-fixtures.json';
import {
  analyzeActivationEnergy,
  type IsoConversionalMethod,
  type ThermalRun,
} from '../src/core';
import { assessScientificDisposition } from '../src/product/disposition';

const ALL_ISO_METHODS: readonly IsoConversionalMethod[] = [
  'FWO',
  'KAS',
  'STARINK',
  'FRIEDMAN',
];
const INTEGRAL_METHODS: readonly IsoConversionalMethod[] = [
  'FWO',
  'KAS',
  'STARINK',
];

interface OdeFixtureScenario {
  readonly name: string;
  readonly alphaGrid: readonly number[];
  readonly runs: readonly {
    readonly id: string;
    readonly heatingRateKPerMinute: number;
    readonly points: readonly {
      readonly alpha: number;
      readonly temperatureK: number;
      readonly dAlphaDtPerMinute?: number;
    }[];
  }[];
}

function toThermalRuns(scenario: OdeFixtureScenario): ThermalRun[] {
  return scenario.runs.map((run) => ({
    id: run.id,
    heatingRate: run.heatingRateKPerMinute,
    heatingRateUnit: 'K/min',
    temperatureUnit: 'K',
    sampleId: scenario.name,
    atmosphere: 'N2',
    stage: 'simulated-ode-stage',
    points: run.points.map((point) => ({
      temperature: point.temperatureK,
      alpha: point.alpha,
      ...(point.dAlphaDtPerMinute === undefined
        ? {}
        : {
            dAlphaDtPerMinute: point.dAlphaDtPerMinute,
            dAlphaDtSource: 'provided' as const,
          }),
    })),
  }));
}

describe('v0.4.2 extended multi-model RK4 ODE and noisy-data validation', () => {
  const modelEntries = Object.entries(fixture.singleStepModels) as Array<
    [string, OdeFixtureScenario & { readonly model: string; readonly trueEa: number }]
  >;

  it.each(modelEntries)(
    'classifies single-step %s model as REPORTABLE across FWO, KAS, Starink, and Friedman with zero false multistep warnings',
    (_key, scenario) => {
      const analysis = analyzeActivationEnergy(toThermalRuns(scenario), {
        alphaValues: scenario.alphaGrid,
        methods: ALL_ISO_METHODS,
        includeKissinger: false,
        minR2Warning: 0.98,
      });
      const disposition = assessScientificDisposition(analysis, {
        alphaGrid: scenario.alphaGrid,
        minimumReportableR2: 0.98,
      });

      expect(disposition.overallDisposition).toBe('REPORTABLE');
      for (const methodResult of analysis.methods) {
        const warningCodes = methodResult.warnings.map((w) => w.code);
        expect(warningCodes).not.toContain('POSSIBLE_MULTISTEP_EA_VARIATION');
        expect(warningCodes).not.toContain('MULTISTEP_EA_VARIATION');
        expect(warningCodes).not.toContain('INTEGRAL_METHOD_VARIABLE_EA_BIAS');
        if (methodResult.method === 'FRIEDMAN') {
          for (const est of methodResult.estimates) {
            expect(Math.abs(est.activationEnergyKJPerMol - scenario.trueEa)).toBeLessThan(0.05);
          }
        }
        if (methodResult.method === 'STARINK') {
          for (const est of methodResult.estimates) {
            expect(Math.abs(est.activationEnergyKJPerMol - scenario.trueEa)).toBeLessThan(0.2);
          }
        }
      }
      for (const summary of disposition.methods) {
        expect(summary.disposition).toBe('REPORTABLE');
        expect(summary.meanEaRecommended).toBe(true);
        expect(summary.results.every((r) => (r.relativeHalfWidth95 ?? 1) < 0.01)).toBe(true);
      }
    },
  );

  it('detects competing multistep kinetics (Scenario G) and attaches INTEGRAL_METHOD_VARIABLE_EA_BIAS to integral methods only', () => {
    const scenario = fixture.multistepSchemes.competingStrongG;
    const analysis = analyzeActivationEnergy(toThermalRuns(scenario), {
      alphaValues: scenario.alphaGrid,
      methods: ALL_ISO_METHODS,
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const disposition = assessScientificDisposition(analysis, {
      alphaGrid: scenario.alphaGrid,
      minimumReportableR2: 0.98,
    });

    expect(disposition.overallDisposition).toBe('REPORTABLE_WITH_CAUTION');
    for (const methodResult of analysis.methods) {
      const codes = methodResult.warnings.map((w) => w.code);
      if (INTEGRAL_METHODS.includes(methodResult.method)) {
        expect(
          codes.includes('POSSIBLE_MULTISTEP_EA_VARIATION')
          || codes.includes('MULTISTEP_EA_VARIATION'),
        ).toBe(true);
        expect(codes).toContain('INTEGRAL_METHOD_VARIABLE_EA_BIAS');
      } else {
        expect(codes).toContain('MULTISTEP_EA_VARIATION');
        expect(codes).not.toContain('INTEGRAL_METHOD_VARIABLE_EA_BIAS');
      }
    }
    const friedmanSummary = disposition.methods.find((m) => m.method === 'FRIEDMAN')!;
    expect(friedmanSummary.meanEaRecommended).toBe(false);
  });

  it('exercises the v0.4.2 h_rel <= 50% and R^2 gates on noisy Scenario B (n=3, sigma_T=0.25 K)', () => {
    const scenario = fixture.noisyScenarioB;
    const analysis = analyzeActivationEnergy(toThermalRuns(scenario), {
      alphaValues: scenario.alphaGrid,
      methods: INTEGRAL_METHODS,
      includeKissinger: false,
      minR2Warning: 0.98,
    });
    const disposition = assessScientificDisposition(analysis, {
      alphaGrid: scenario.alphaGrid,
      minimumReportableR2: 0.98,
    });

    const starink = disposition.methods.find((m) => m.method === 'STARINK')!;
    const expected = scenario.expectedStarinkCounts;
    const observedCaution = starink.results.filter(
      (r) => r.disposition === 'REPORTABLE_WITH_CAUTION',
    ).length;
    const observedUnreliable = starink.results.filter(
      (r) => r.disposition === 'CALCULATED_UNRELIABLE',
    ).length;
    const observedHw50 = starink.results.filter((r) =>
      r.reasons.some((reason) => reason.code === 'ACTIVATION_ENERGY_CI_HALF_WIDTH_EXCEEDED'),
    ).length;
    const observedCiZero = starink.results.filter((r) =>
      r.reasons.some((reason) => reason.code === 'ACTIVATION_ENERGY_CI_INCLUDES_NONPOSITIVE'),
    ).length;

    expect(observedCaution).toBe(expected.REPORTABLE_WITH_CAUTION);
    expect(observedUnreliable).toBe(expected.CALCULATED_UNRELIABLE);
    expect(observedHw50).toBe(expected.hw_50);
    expect(observedCiZero).toBe(expected.ci_zero);
  });
});
