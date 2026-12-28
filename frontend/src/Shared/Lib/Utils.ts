import { clsx, ClassValue } from 'clsx';
import dayjs, { Dayjs } from 'dayjs';
import timezone from 'dayjs/plugin/timezone';
import utc from 'dayjs/plugin/utc';
import { twMerge } from 'tailwind-merge';

dayjs.extend(utc);
dayjs.extend(timezone);

/** Daily statistics follow Rutgers' calendar: Eastern time, with daylight saving (matches the backend). */
export const REPORTING_TIMEZONE = 'America/New_York';

/** Today's Eastern date, `YYYY-MM-DD`, `days` days from now. */
export function reportingDate(days = 0): string {
  return dayjs().tz(REPORTING_TIMEZONE).add(days, 'day').format('YYYY-MM-DD');
}

/**
 * The start or end of an Eastern calendar day, whatever the browser's time zone. `day` is `YYYY-MM-DD`, or a date
 * picked in a calendar (whose local year, month and day name the day).
 */
export function reportingDay(day: string | Date, edge: 'start' | 'end'): Dayjs {
  const date = typeof day === 'string' ? day : dayjs(day).format('YYYY-MM-DD');
  return dayjs.tz(
    `${date}T${edge === 'start' ? '00:00:00' : '23:59:59.999'}`,
    REPORTING_TIMEZONE,
  );
}

/** The local-midnight `Date` a calendar control shows for an Eastern day from `reportingDay`. */
export function calendarDate(day: Dayjs): Date {
  return dayjs(day.tz(REPORTING_TIMEZONE).format('YYYY-MM-DD')).toDate();
}

/**
 * `go-<name>-<kind>.<extension>`, the name every export downloads as (matches the backend's
 * `export_filename`). Characters unsafe in a filename become `_`; `fallback` covers an empty result.
 */
export function exportFilename(
  name: string,
  kind: string,
  extension: string,
  fallback = '',
): string {
  return `go-${safeFilename(name) || fallback}-${kind}.${extension}`;
}

function safeFilename(name: string): string {
  return name.replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[._]+|[._]+$/g, '');
}

/** Today's UTC date as YYYY-MM-DD, for exports that aren't about one link. */
export function exportDate(): string {
  return new Date().toISOString().slice(0, 10);
}

/** `go-<Eastern YYYYMMDD>-bulk-statistics.csv`, or a typed name made filename-safe with `.csv` added. */
export function bulkStatsFilename(custom = ''): string {
  const safe = safeFilename(custom.trim());
  if (!safe)
    return `go-${reportingDate().replace(/-/g, '')}-bulk-statistics.csv`;
  return /\.csv$/i.test(safe) ? safe : `${safe}.csv`;
}

/**
 * Initiate a download of CSV data
 * @function
 * @param filename The suggested filename
 * @param csvString The contents of the file
 */
export function downloadCsv(filename: string, contents: string): void {
  const dlLink = document.createElement('a');
  dlLink.download = filename;
  const url = URL.createObjectURL(
    new Blob([contents], { type: 'text/csv;charset=utf-8' }),
  );
  dlLink.href = url;
  document.body.appendChild(dlLink);
  dlLink.click();
  dlLink.remove();
  URL.revokeObjectURL(url);
}

export function downloadUrl(filename: string, url: string): void {
  const link = document.createElement('a');
  link.download = filename;
  link.href = url;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export function downloadBlob(filename: string, contents: Blob): void {
  const url = URL.createObjectURL(contents);
  downloadUrl(filename, url);
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function toCsv(rows: ReadonlyArray<ReadonlyArray<unknown>>): string {
  return rows
    .map((row) =>
      row
        .map((value) => {
          let text = value == null ? '' : String(value);
          // Spreadsheets run text starting with = + - @ (or a tab/CR) as a formula; strings may be visitor-supplied.
          if (typeof value === 'string' && /^[\s]*[=+\-@]|^[\t\r]/.test(text)) {
            text = `'${text}`;
          }
          return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
        })
        .join(','),
    )
    .join('\n');
}

export function daysBetween(date: Date): number {
  const today: Date = new Date(); // Get today's date

  // Calculate the difference in time (milliseconds)
  const differenceInTime: number = date.getTime() - today.getTime();

  // Convert time difference from milliseconds to days
  const differenceInDays: number = Math.ceil(
    differenceInTime / (1000 * 60 * 60 * 24),
  );

  return Math.abs(differenceInDays);
}

export function getLinkFromAlias(
  alias: string,
  isTrackingPixel?: boolean,
): string {
  const routePrefix = isTrackingPixel ? 'api/core/t/' : '';
  return `${document.location.host}/${routePrefix}${alias}`;
}

export function getRedirectFromAlias(
  alias: string,
  isTrackingPixel?: boolean,
): string {
  const isDev = import.meta.env.DEV;
  const protocol = isDev ? 'http' : 'https';
  return `${protocol}://${getLinkFromAlias(alias, isTrackingPixel)}`;
}

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
