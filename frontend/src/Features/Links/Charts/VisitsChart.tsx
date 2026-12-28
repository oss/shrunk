import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from '@/Shared/ui/chart';
import { Area, AreaChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import React from 'react';
import dayjs from 'dayjs';
import { CalendarIcon } from 'lucide-react';
import { VisitDatum, VisitDateRange, VisitStats } from '@/Features/Links/Types';
import { Button } from '@/Shared/ui/button';
import { ButtonGroup } from '@/Shared/ui/button-group';
import { Calendar } from '@/Shared/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/Shared/ui/popover';
import { calendarDate, reportingDate, reportingDay } from '@/Shared/Lib/Utils';

type Props = {
  visitStats: VisitStats | null;
  dateRange: VisitDateRange;
  onRangeChange: (range: VisitDateRange) => void;
};

const presets = [
  { label: 'Last week', days: -7 },
  { label: 'Last month', days: -30 },
  { label: 'Last three months', days: -90 },
  { label: 'Last year', days: -365 },
];

const formatVisitDate = (date: number) =>
  new Date(date).toLocaleDateString('en-US', {
    timeZone: 'UTC',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });

const VisitsChart: React.FC<Props> = ({
  visitStats,
  dateRange,
  onRangeChange,
}) => {
  // The range is Eastern days; the calendars show those days whatever the browser's time zone.
  const startDate = calendarDate(dateRange.start);
  const endDate = calendarDate(dateRange.end);
  const today = dayjs(reportingDate()).toDate();

  if (visitStats === null) {
    return <></>;
  }

  const { visits } = visitStats;

  const handlePreset = (days: number) => {
    onRangeChange({
      start: reportingDay(reportingDate(days), 'start'),
      end: reportingDay(reportingDate(), 'end'),
    });
  };

  const handleStartSelect = (date: Date | undefined) => {
    if (!date) return;
    onRangeChange({ ...dateRange, start: reportingDay(date, 'start') });
  };

  const handleEndSelect = (date: Date | undefined) => {
    if (!date) return;
    onRangeChange({ ...dateRange, end: reportingDay(date, 'end') });
  };

  const getMsSinceEpoch = (datum: VisitDatum) =>
    Date.UTC(datum._id.year, datum._id.month - 1, datum._id.day);

  const chartConfig = {
    total: {
      label: 'Total Visits',
      color: '#279AF1',
    },
    unique: {
      label: 'Unique Visits',
      color: '#2b9720',
    },
  } satisfies ChartConfig;

  const chartData = visits.map((el) => ({
    date: getMsSinceEpoch(el),
    total: el.all_visits,
    unique: el.unique_visits,
  }));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-center gap-2">
        <ButtonGroup className="max-w-full flex-wrap">
          {presets.map((p) => (
            <Button
              key={p.label}
              type="button"
              variant="outline"
              aria-label={`Set date range to ${p.label}`}
              className="px-3 py-1 text-sm"
              onClick={() => handlePreset(p.days)}
            >
              {p.label}
            </Button>
          ))}
        </ButtonGroup>
        <div className="h-5 w-px bg-border" />
        <Popover>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="outline"
              className="h-9 min-w-[9.5rem] justify-start px-3 text-left text-sm font-normal"
            >
              <CalendarIcon className="size-4" />
              {dayjs(startDate).format('YYYY-MM-DD')}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            aria-label="Start date calendar"
            align="start"
            className="w-auto p-0"
          >
            <Calendar
              mode="single"
              selected={startDate}
              onSelect={handleStartSelect}
              defaultMonth={startDate}
              disabled={(date: Date) => date > endDate || date > today}
            />
          </PopoverContent>
        </Popover>
        <span className="text-sm text-muted-foreground">to</span>
        <Popover>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="outline"
              className="h-9 min-w-[9.5rem] justify-start px-3 text-left text-sm font-normal"
            >
              <CalendarIcon className="size-4" />
              {dayjs(endDate).format('YYYY-MM-DD')}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            aria-label="End date calendar"
            align="start"
            className="w-auto p-0"
          >
            <Calendar
              mode="single"
              selected={endDate}
              onSelect={handleEndSelect}
              defaultMonth={endDate}
              disabled={(date: Date) => date < startDate || date > today}
            />
          </PopoverContent>
        </Popover>
      </div>
      <p className="sr-only">
        The chart below visualizes total visits and unique visits over the
        selected date range.
      </p>
      <ChartContainer
        config={chartConfig}
        aria-hidden="true"
        className="aspect-auto h-[250px] w-full"
      >
        <AreaChart accessibilityLayer={false} data={chartData}>
          <defs>
            <linearGradient id="fillTotal" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#2563eb" stopOpacity={0.8} />
              <stop offset="95%" stopColor="#2563eb" stopOpacity={0.1} />
            </linearGradient>
            <linearGradient id="fillUnique" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#2B9720" stopOpacity={0.8} />
              <stop offset="95%" stopColor="#2B9720" stopOpacity={0.1} />
            </linearGradient>
          </defs>
          <Area
            dataKey="total"
            type="natural"
            fill="url(#fillTotal)"
            stroke="#2563eb"
          />
          <Area
            dataKey="unique"
            type="natural"
            fill="url(#fillUnique)"
            stroke="#2B9720"
          />
          <CartesianGrid vertical={false} />
          <YAxis tick={false} />
          <XAxis
            dataKey="date"
            tick={false}
            tickLine={false}
            axisLine={false}
            tickMargin={8}
            minTickGap={32}
            tickFormatter={(value) => {
              const date = new Date(value);
              return date.toLocaleDateString('en-US', {
                timeZone: 'UTC',
                month: 'short',
                day: 'numeric',
              });
            }}
          />
          <ChartTooltip
            cursor={false}
            content={
              <ChartTooltipContent
                labelFormatter={(_, payload) =>
                  payload.length ? formatVisitDate(payload[0].payload.date) : ''
                }
                indicator="dot"
              />
            }
          />
        </AreaChart>
      </ChartContainer>
      <div className="sr-only">
        <table>
          <caption>Daily link visits</caption>
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Total visits</th>
              <th scope="col">Unique visits</th>
            </tr>
          </thead>
          <tbody>
            {chartData.length ? (
              chartData.map((datum) => (
                <tr key={datum.date}>
                  <th scope="row">{formatVisitDate(datum.date)}</th>
                  <td>{datum.total}</td>
                  <td>{datum.unique}</td>
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={3}>No visit data in the selected date range.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default VisitsChart;
