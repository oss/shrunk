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
import { Calendar } from '@/Shared/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/Shared/ui/popover';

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
  const startDate = dateRange.start.toDate();
  const endDate = dateRange.end.toDate();

  if (visitStats === null) {
    return <></>;
  }

  const { visits } = visitStats;

  const handlePreset = (days: number) => {
    onRangeChange({
      start: dayjs().add(days, 'd').startOf('day'),
      end: dayjs().endOf('day'),
    });
  };

  const handleStartSelect = (date: Date | undefined) => {
    if (!date) return;
    onRangeChange({ ...dateRange, start: dayjs(date).startOf('day') });
  };

  const handleEndSelect = (date: Date | undefined) => {
    if (!date) return;
    onRangeChange({ ...dateRange, end: dayjs(date).endOf('day') });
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
    unique: el.first_time_visits,
  }));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div
          role="group"
          aria-label="Preset date ranges"
          className="grid w-full grid-cols-2 gap-1 sm:flex sm:w-auto sm:flex-wrap"
        >
          {presets.map((p) => (
            <Button
              key={p.label}
              type="button"
              variant="outline"
              aria-label={`Set date range to ${p.label}`}
              className="h-auto min-h-9 px-2 py-1 text-sm leading-tight whitespace-normal sm:px-3"
              onClick={() => handlePreset(p.days)}
            >
              {p.label}
            </Button>
          ))}
        </div>
        <div
          aria-hidden="true"
          className="hidden h-5 w-px bg-border sm:block"
        />
        <Popover>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="outline"
              aria-description="Start date"
              className="h-9 min-w-0 justify-start px-2 text-left text-sm font-normal sm:min-w-[9.5rem] sm:px-3"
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
              disabled={(date: Date) => date > endDate || date > new Date()}
            />
          </PopoverContent>
        </Popover>
        <span className="text-sm text-muted-foreground">to</span>
        <Popover>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="outline"
              aria-description="End date"
              className="h-9 min-w-0 justify-start px-2 text-left text-sm font-normal sm:min-w-[9.5rem] sm:px-3"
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
              disabled={(date: Date) => date < startDate || date > new Date()}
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
