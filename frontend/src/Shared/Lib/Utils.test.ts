import { afterEach, expect, it, vi } from 'vitest';
import {
  bulkStatsFilename,
  calendarDate,
  cn,
  reportingDate,
  reportingDay,
  daysBetween,
  downloadBlob,
  downloadCsv,
  exportDate,
  exportFilename,
  getLinkFromAlias,
  getRedirectFromAlias,
  toCsv,
} from './Utils';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it('escapes CSV delimiters, quotes and line breaks, preserving empty cells', () => {
  expect(
    toCsv([
      [
        'plain',
        'a,b',
        'say "hello"',
        'line\nbreak',
        'return\rbreak',
        null,
        undefined,
        0,
        false,
      ],
      ['next'],
    ]),
  ).toBe(
    'plain,"a,b","say ""hello""","line\nbreak","return\rbreak",,,0,false\nnext',
  );
  expect(toCsv([])).toBe('');
});

it('prefixes formula-like strings so spreadsheets show them as text', () => {
  expect(
    toCsv([['=1+2', '+cmd', '-x', '@SUM(A1)', '  =pad', '\tTab', 'a=b']]),
  ).toBe("'=1+2,'+cmd,'-x,'@SUM(A1),'  =pad,'\tTab,a=b");
  expect(toCsv([[-5, 0, 'Chrome']])).toBe('-5,0,Chrome');
});

it('merges conditional classes and resolves conflicting Tailwind utilities', () => {
  expect(cn('px-2', false, { 'font-bold': true }, ['px-4'])).toBe(
    'font-bold px-4',
  );
});

it.each([
  [0, 0],
  [1, 1],
  [25, 2],
  [-48, 2],
])('calculates days for an offset of %i hours', (hours, expected) => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-01-10T00:00:00Z'));
  expect(daysBetween(new Date(Date.now() + hours * 60 * 60 * 1000))).toBe(
    expected,
  );
});

it('uses the current host for regular and tracking pixel links', () => {
  expect(getLinkFromAlias('example')).toBe(`${document.location.host}/example`);
  expect(getLinkFromAlias('example', true)).toBe(
    `${document.location.host}/api/core/t/example`,
  );
});

it.each([true, false])(
  'builds redirect URLs for dev=%s and both link types',
  (dev) => {
    vi.stubEnv('DEV', dev);
    const protocol = dev ? 'http' : 'https';
    expect(getRedirectFromAlias('example')).toBe(
      `${protocol}://${document.location.host}/example`,
    );
    expect(getRedirectFromAlias('example', true)).toBe(
      `${protocol}://${document.location.host}/api/core/t/example`,
    );
  },
);

it('downloads CSV contents and cleans up the temporary URL and anchor', async () => {
  const createObjectURL = vi.fn((_blob: Blob) => 'blob:test');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal(
    'URL',
    Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }),
  );
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.download).toBe('visits.csv');
      expect(this.href).toBe('blob:test');
      expect(document.body.contains(this)).toBe(true);
    });
  downloadCsv('visits.csv', 'alias,visits');
  expect(click).toHaveBeenCalledOnce();
  const blob = createObjectURL.mock.calls[0][0] as Blob;
  expect(await blob.text()).toBe('alias,visits');
  expect(blob.type).toBe('text/csv;charset=utf-8');
  expect(document.querySelector('a[download="visits.csv"]')).toBeNull();
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:test');
});

it('keeps a downloaded blob URL alive until the next timer tick', () => {
  vi.useFakeTimers();
  const contents = new Blob(['visits']);
  const createObjectURL = vi.fn((_blob: Blob) => 'blob:test');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal(
    'URL',
    Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }),
  );
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.download).toBe('visits.csv');
      expect(this.href).toBe('blob:test');
      expect(document.body.contains(this)).toBe(true);
    });
  downloadBlob('visits.csv', contents);
  expect(click).toHaveBeenCalledOnce();
  expect(document.querySelector('a[download="visits.csv"]')).toBeNull();
  expect(createObjectURL).toHaveBeenCalledWith(contents);
  expect(revokeObjectURL).not.toHaveBeenCalled();
  vi.runAllTimers();
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:test');
});

const LINK = '665200000000000000000001';

it.each([
  ['spring-gala', 'visits', 'csv', 'go-spring-gala-visits.csv'],
  ['spring-gala', 'qrcode', 'png', 'go-spring-gala-qrcode.png'],
  ['Event_2026.v2', 'visits', 'csv', 'go-Event_2026.v2-visits.csv'],
  [
    'legacy "quoted"/path\nnext',
    'visits',
    'csv',
    'go-legacy_quoted_path_next-visits.csv',
  ],
  ['..', 'visits', 'csv', `go-${LINK}-visits.csv`],
  ['', 'qrcode', 'png', `go-${LINK}-qrcode.png`],
])(
  'names the export for %j as go-<name>-<kind>',
  (name, kind, extension, expected) => {
    expect(exportFilename(name, kind, extension, LINK)).toBe(expected);
  },
);

it('names bulk statistics exports by Eastern date unless a name is typed', () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-09T23:30:00-05:00'));
  expect(bulkStatsFilename()).toBe('go-20261209-bulk-statistics.csv');
  expect(bulkStatsFilename('  ../')).toBe('go-20261209-bulk-statistics.csv');
  expect(bulkStatsFilename('Fall report')).toBe('Fall_report.csv');
  expect(bulkStatsFilename('q3.CSV')).toBe('q3.CSV');
  expect(bulkStatsFilename('a/b"c.csv')).toBe('a_b_c.csv');
});

it('reports days in Eastern time, through daylight saving changes', () => {
  // Winter (EST, UTC-5) and summer (EDT, UTC-4) days.
  expect(reportingDay('2026-12-01', 'start').toISOString()).toBe(
    '2026-12-01T05:00:00.000Z',
  );
  expect(reportingDay('2026-12-01', 'end').toISOString()).toBe(
    '2026-12-02T04:59:59.999Z',
  );
  expect(reportingDay('2026-07-04', 'start').toISOString()).toBe(
    '2026-07-04T04:00:00.000Z',
  );
  // 2026-03-08 is 23 hours long; 2026-11-01 is 25.
  expect(reportingDay('2026-03-08', 'end').toISOString()).toBe(
    '2026-03-09T03:59:59.999Z',
  );
  expect(reportingDay('2026-11-01', 'end').toISOString()).toBe(
    '2026-11-02T04:59:59.999Z',
  );
  // A day picked in a calendar is the local date shown, sent with its Eastern offset.
  expect(reportingDay(new Date(2026, 11, 1), 'start').format()).toBe(
    '2026-12-01T00:00:00-05:00',
  );
  expect(calendarDate(reportingDay('2026-12-01', 'end'))).toEqual(
    new Date(2026, 11, 1),
  );
});

it("takes today's date from Eastern time", () => {
  vi.useFakeTimers();
  // 23:30 Eastern on Dec 9 is already Dec 10 in UTC.
  vi.setSystemTime(new Date('2026-12-10T04:30:00Z'));
  expect(reportingDate()).toBe('2026-12-09');
  expect(reportingDate(-30)).toBe('2026-11-09');
  expect(bulkStatsFilename()).toBe('go-20261209-bulk-statistics.csv');
});

it('dates exports that are not about one link in UTC', () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-09T23:30:00-05:00'));
  expect(exportDate()).toBe('2026-12-10');
  expect(exportFilename('blocked-links', exportDate(), 'csv')).toBe(
    'go-blocked-links-2026-12-10.csv',
  );
});
