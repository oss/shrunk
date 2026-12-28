import {
  BrowserStats,
  GeoipStats,
  PieDatum,
  StatChart,
  VisitDatum,
  VisitStats,
} from '@/Features/Links/Types';
import { toCsv } from '@/Shared/Lib/Utils';

/** A Statistics tab whose chart data is exported as-is (Visits exports raw visits instead). */
export type ChartExport = Exclude<StatChart, StatChart.Visits>;

function pieCsv(column: string, data: PieDatum[] | undefined): string {
  return toCsv([[column, 'clicks'], ...(data ?? []).map((d) => [d.name, d.y])]);
}

/** The selected chart's data as CSV, and the `kind` that names its file (`go-<alias>-<kind>.csv`). */
export function chartCsv(
  chart: ChartExport,
  browserStats: BrowserStats | null,
  geoipStats: GeoipStats | undefined,
): { kind: string; csv: string } {
  switch (chart) {
    case StatChart.GeoIP:
      return {
        kind: 'locations',
        csv: toCsv([
          ['region', 'code', 'clicks'],
          ...(geoipStats?.world ?? []).map((d) => ['country', d.code, d.value]),
          ...(geoipStats?.us ?? []).map((d) => ['us-state', d.code, d.value]),
        ]),
      };
    case StatChart.Browser:
      return {
        kind: 'browsers',
        csv: pieCsv('browser', browserStats?.browsers),
      };
    case StatChart.Platform:
      return {
        kind: 'platforms',
        csv: pieCsv('platform', browserStats?.platforms),
      };
    case StatChart.Referral:
      return {
        kind: 'referrers',
        csv: pieCsv('referrer', browserStats?.referers),
      };
  }
}

/**
 * Every tab in one CSV (`go-<alias>-statistics.csv`) as `section, name, clicks`, one block per tab.
 * Visits, unique visitors and first-time visitors are the daily (Eastern-day) counts over the Visits chart's
 * selected range, not raw visits.
 */
export function allStatsCsv(
  visitStats: VisitStats | null,
  browserStats: BrowserStats | null,
  geoipStats: GeoipStats | undefined,
): string {
  const days = visitStats?.visits ?? [];
  const date = ({ _id: { year, month, day } }: VisitDatum) =>
    `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
  const pie = (section: string, data: PieDatum[] | undefined) =>
    (data ?? []).map((d) => [section, d.name, d.y]);
  return toCsv([
    ['section', 'name', 'clicks'],
    ...days.map((d) => ['visits', date(d), d.all_visits]),
    ...days.map((d) => ['unique-visitors', date(d), d.unique_visits]),
    ...days.map((d) => ['first-time-visits', date(d), d.first_time_visits]),
    ...(geoipStats?.world ?? []).map((d) => ['country', d.code, d.value]),
    ...(geoipStats?.us ?? []).map((d) => ['us-state', d.code, d.value]),
    ...pie('browser', browserStats?.browsers),
    ...pie('platform', browserStats?.platforms),
    ...pie('referrer', browserStats?.referers),
  ]);
}
