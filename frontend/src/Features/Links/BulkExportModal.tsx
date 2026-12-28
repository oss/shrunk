import { useRef, useState } from 'react';
import { FetchError } from 'ofetch';
import { Loader2Icon } from 'lucide-react';
import { Button } from '@/Shared/ui/button';
import { Checkbox } from '@/Shared/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/Shared/ui/dialog';
import { Input } from '@/Shared/ui/input';
import { Label } from '@/Shared/ui/label';
import { DatePicker } from '@/Shared/LinkFilterControls';
import {
  bulkStatsFilename,
  downloadBlob,
  reportingDay,
} from '@/Shared/Lib/Utils';
import { getLinksStatsBulk } from '@/Features/Links/Api';

interface Props {
  visible: boolean;
  linkIds: string[];
  onClose: () => void;
  onRefresh: () => Promise<void>;
}

// Values match BULK_STATS_SECTIONS in backend/shrunk/models/link.py.
const BULK_STATS_SECTIONS = [
  { value: 'summary', label: 'Link details' },
  { value: 'visits', label: 'Daily visits' },
  { value: 'unique-visitors', label: 'Daily unique visitors' },
  { value: 'first-time-visits', label: 'Daily first-time visitors' },
  { value: 'locations', label: 'Locations' },
  { value: 'browsers', label: 'Browsers' },
  { value: 'platforms', label: 'Platforms' },
  { value: 'referrers', label: 'Referrers' },
] as const;

type BulkStatsSection = (typeof BULK_STATS_SECTIONS)[number]['value'];

const ALL_SECTIONS = BULK_STATS_SECTIONS.map(({ value }) => value);

export default function BulkExportModal({
  visible,
  linkIds,
  onClose,
  onRefresh,
}: Props) {
  const [sections, setSections] = useState<BulkStatsSection[]>(ALL_SECTIONS);
  const [start, setStart] = useState<Date>();
  const [end, setEnd] = useState<Date>();
  const [filename, setFilename] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  // The export in flight, so closing the dialog can cancel it before it downloads.
  const pending = useRef<AbortController | null>(null);

  const badRange = start !== undefined && end !== undefined && start > end;

  const toggle = (section: BulkStatsSection, checked: boolean) =>
    setSections((current) =>
      checked
        ? ALL_SECTIONS.filter((s) => s === section || current.includes(s))
        : current.filter((s) => s !== section),
    );

  const close = () => {
    pending.current?.abort();
    pending.current = null;
    setError(null);
    setStale(false);
    onClose();
  };

  // Reload the dashboard; the selection then drops links that are gone. Section, date and name choices stay.
  const refresh = async () => {
    setRefreshing(true);
    try {
      await onRefresh();
      setError(null);
      setStale(false);
    } catch {
      // Keep the message; the user can try again or cancel.
    } finally {
      setRefreshing(false);
    }
  };

  const submit = async () => {
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError(null);
    try {
      const csv = await getLinksStatsBulk(
        {
          link_ids: linkIds,
          sections,
          // Picked days are Eastern days, like every daily statistic.
          ...(start && { start_date: reportingDay(start, 'start').format() }),
          ...(end && { end_date: reportingDay(end, 'end').format() }),
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      downloadBlob(bulkStatsFilename(filename), csv);
      close();
    } catch (failure) {
      if (controller.signal.aborted) return;
      // 403 lists links that were deleted or unshared since they were selected.
      const gone = failure instanceof FetchError && failure.status === 403;
      setStale(gone);
      setError(
        gone
          ? 'Some selected links are no longer available. Refresh your links and try again.'
          : 'Unable to export the selected links.',
      );
    } finally {
      if (pending.current === controller) pending.current = null;
      setLoading(false);
    }
  };

  return (
    <Dialog open={visible} onOpenChange={(open) => !open && close()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Export Statistics</DialogTitle>
          <DialogDescription className="text-foreground/80">
            Download statistics for {linkIds.length}{' '}
            {linkIds.length === 1 ? 'link' : 'links'} as one CSV.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-5">
          <fieldset className="space-y-2">
            <legend className="mb-2 text-sm font-semibold">Include</legend>
            <div className="grid grid-cols-2 gap-2">
              {BULK_STATS_SECTIONS.map(({ value, label }) => (
                <Label
                  key={value}
                  className="flex cursor-pointer items-center gap-2 font-normal"
                >
                  <Checkbox
                    checked={sections.includes(value)}
                    onCheckedChange={(checked) =>
                      toggle(value, checked === true)
                    }
                  />
                  {label}
                </Label>
              ))}
            </div>
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="mb-2 text-sm font-semibold">Date range</legend>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant={start || end ? 'outline' : 'default'}
                aria-pressed={!start && !end}
                onClick={() => {
                  setStart(undefined);
                  setEnd(undefined);
                }}
              >
                All time
              </Button>
              <DatePicker label="From" value={start} onChange={setStart} />
              <DatePicker label="To" value={end} onChange={setEnd} />
            </div>
            {badRange && (
              <p className="text-sm text-destructive">
                The start date must be before the end date.
              </p>
            )}
          </fieldset>
          <div className="space-y-2">
            <Label htmlFor="bulk-export-filename" className="font-semibold">
              File name
            </Label>
            <Input
              id="bulk-export-filename"
              placeholder={bulkStatsFilename()}
              value={filename}
              maxLength={200}
              onChange={(event) => setFilename(event.target.value)}
            />
          </div>
          {error && (
            <div role="alert" className="space-y-2">
              <p className="text-sm text-destructive">{error}</p>
              {stale && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={refreshing}
                  onClick={() => void refresh()}
                >
                  {refreshing && <Loader2Icon className="animate-spin" />}
                  Refresh
                </Button>
              )}
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={close}>
            Cancel
          </Button>
          <Button
            disabled={
              loading ||
              linkIds.length === 0 ||
              sections.length === 0 ||
              badRange
            }
            onClick={() => void submit()}
          >
            {loading && <Loader2Icon className="animate-spin" />}
            Export
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
