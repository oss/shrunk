import { expect, it } from 'vitest';
import { ChartExport, allStatsCsv, chartCsv } from './StatsExport';
import { BrowserStats, GeoipStats, StatChart, VisitStats } from './Types';

const browserStats = {
  browsers: [
    { name: 'Chrome', y: 12 },
    { name: 'Firefox', y: 3 },
  ],
  platforms: [{ name: 'Mac', y: 15 }],
  referers: [
    { name: 'Google', y: 9 },
    { name: '=HYPERLINK("http://evil")', y: 1 },
  ],
} as BrowserStats;
const geoipStats: GeoipStats = {
  world: [{ code: 'US', value: 14 }],
  us: [{ code: 'NJ', value: 10 }],
};

it.each<[ChartExport, string, string]>([
  [StatChart.Browser, 'browsers', 'browser,clicks\nChrome,12\nFirefox,3'],
  [StatChart.Platform, 'platforms', 'platform,clicks\nMac,15'],
  [
    StatChart.GeoIP,
    'locations',
    'region,code,clicks\ncountry,US,14\nus-state,NJ,10',
  ],
])('exports the %s tab as its own CSV', (chart, kind, csv) => {
  expect(chartCsv(chart, browserStats, geoipStats)).toEqual({ kind, csv });
});

it('neutralizes formula-like referrer names, which visitors control', () => {
  expect(chartCsv(StatChart.Referral, browserStats, geoipStats)).toEqual({
    kind: 'referrers',
    csv: 'referrer,clicks\nGoogle,9\n"\'=HYPERLINK(""http://evil"")",1',
  });
});

it('exports just the header while the data is still loading', () => {
  expect(chartCsv(StatChart.Browser, null, undefined).csv).toBe(
    'browser,clicks',
  );
  expect(chartCsv(StatChart.GeoIP, null, undefined).csv).toBe(
    'region,code,clicks',
  );
});

it('exports every tab in one section,name,clicks CSV', () => {
  const visitStats: VisitStats = {
    visits: [
      {
        _id: { year: 2026, month: 3, day: 7 },
        all_visits: 5,
        first_time_visits: 2,
        unique_visits: 3,
      },
      {
        _id: { year: 2026, month: 3, day: 8 },
        all_visits: 1,
        first_time_visits: 0,
        unique_visits: 1,
      },
    ],
  };
  expect(allStatsCsv(visitStats, browserStats, geoipStats).split('\n')).toEqual(
    [
      'section,name,clicks',
      'visits,2026-03-07,5',
      'visits,2026-03-08,1',
      'unique-visitors,2026-03-07,3',
      'unique-visitors,2026-03-08,1',
      'first-time-visits,2026-03-07,2',
      'first-time-visits,2026-03-08,0',
      'country,US,14',
      'us-state,NJ,10',
      'browser,Chrome,12',
      'browser,Firefox,3',
      'platform,Mac,15',
      'referrer,Google,9',
      'referrer,"\'=HYPERLINK(""http://evil"")",1',
    ],
  );
  expect(allStatsCsv(null, null, undefined)).toBe('section,name,clicks');
});
