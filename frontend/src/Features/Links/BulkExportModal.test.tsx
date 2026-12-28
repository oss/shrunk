import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import BulkExportModal from '@/Features/Links/BulkExportModal';
import { getLinksStatsBulk } from '@/Features/Links/Api';
import { downloadBlob } from '@/Shared/Lib/Utils';
import { FetchError } from 'ofetch';

vi.mock('@/Features/Links/Api', () => ({ getLinksStatsBulk: vi.fn() }));
vi.mock('@/Shared/Lib/Utils', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/Shared/Lib/Utils')>()),
  downloadBlob: vi.fn(),
}));

const mockedExport = vi.mocked(getLinksStatsBulk);
const mockedDownload = vi.mocked(downloadBlob);
const CSV = new Blob(['link_id,alias,section,name,value']);

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-09T15:00:00Z'));
  mockedExport.mockResolvedValue(CSV);
});
afterEach(() => vi.useRealTimers());

function renderModal(onClose = vi.fn()) {
  const onRefresh = vi.fn().mockResolvedValue(undefined);
  render(
    <BulkExportModal
      visible
      linkIds={['a', 'b']}
      onClose={onClose}
      onRefresh={onRefresh}
    />,
  );
  return { user: userEvent.setup(), onClose, onRefresh };
}

it('exports every section for all time under the default name', async () => {
  const { user, onClose } = renderModal();
  expect(screen.getByText(/statistics for 2 links/i)).toBeTruthy();
  await user.click(screen.getByRole('button', { name: 'Export' }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(mockedExport).toHaveBeenCalledWith(
    {
      link_ids: ['a', 'b'],
      sections: [
        'summary',
        'visits',
        'unique-visitors',
        'first-time-visits',
        'locations',
        'browsers',
        'platforms',
        'referrers',
      ],
    },
    expect.any(AbortSignal),
  );
  expect(mockedDownload).toHaveBeenCalledWith(
    'go-20261209-bulk-statistics.csv',
    CSV,
  );
});

it('sends only the chosen sections and saves under a typed name', async () => {
  const { user } = renderModal();
  for (const label of [
    'Daily visits',
    'Daily unique visitors',
    'Daily first-time visitors',
    'Locations',
    'Platforms',
  ]) {
    await user.click(screen.getByRole('checkbox', { name: label }));
  }
  await user.type(screen.getByLabelText('File name'), 'fall report');
  await user.click(screen.getByRole('button', { name: 'Export' }));
  await waitFor(() => expect(mockedDownload).toHaveBeenCalled());
  expect(mockedExport).toHaveBeenCalledWith(
    {
      link_ids: ['a', 'b'],
      sections: ['summary', 'browsers', 'referrers'],
    },
    expect.any(AbortSignal),
  );
  expect(mockedDownload).toHaveBeenCalledWith('fall_report.csv', CSV);
  // The date range applies to every statistic, so it's offered whatever is chosen, defaulting to all time.
  expect(
    screen
      .getByRole('button', { name: 'All time' })
      .getAttribute('aria-pressed'),
  ).toBe('true');
});

it('cannot export with no sections', async () => {
  const { user } = renderModal();
  for (const checkbox of screen.getAllByRole('checkbox')) {
    await user.click(checkbox);
  }
  expect(
    (screen.getByRole('button', { name: 'Export' }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

it('keeps the dialog open with an error when the export fails', async () => {
  mockedExport.mockRejectedValue(new Error('403'));
  const { user, onClose } = renderModal();
  await user.click(screen.getByRole('button', { name: 'Export' }));
  expect(
    await screen.findByText('Unable to export the selected links.'),
  ).toBeTruthy();
  expect(onClose).not.toHaveBeenCalled();
  expect(mockedDownload).not.toHaveBeenCalled();
});

it('explains a 403 from links that are gone and offers a refresh, keeping the choices', async () => {
  mockedExport.mockRejectedValue(
    Object.defineProperty(new FetchError('forbidden'), 'status', {
      value: 403,
    }),
  );
  const { user, onClose, onRefresh } = renderModal();
  await user.click(screen.getByRole('checkbox', { name: 'Platforms' }));
  await user.click(screen.getByRole('button', { name: 'Export' }));
  expect(
    await screen.findByText(
      'Some selected links are no longer available. Refresh your links and try again.',
    ),
  ).toBeTruthy();
  expect(screen.queryByText('Unable to export the selected links.')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(onRefresh).toHaveBeenCalled());
  expect(screen.queryByRole('alert')).toBeNull();
  expect(onClose).not.toHaveBeenCalled();
  expect(
    screen
      .getByRole('checkbox', { name: 'Platforms' })
      .getAttribute('aria-checked'),
  ).toBe('false');
});

it('keeps the 403 message and Refresh offer when the refresh fails', async () => {
  mockedExport.mockRejectedValue(
    Object.defineProperty(new FetchError('forbidden'), 'status', {
      value: 403,
    }),
  );
  const { user, onRefresh } = renderModal();
  onRefresh.mockRejectedValue(new Error('offline'));
  await user.click(screen.getByRole('button', { name: 'Export' }));
  await user.click(await screen.findByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(onRefresh).toHaveBeenCalled());
  expect(
    await screen.findByText(
      'Some selected links are no longer available. Refresh your links and try again.',
    ),
  ).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeTruthy();
});

it('cancels a pending export when the dialog is cancelled, without downloading', async () => {
  let finish: (csv: Blob) => void = () => {};
  mockedExport.mockImplementation(
    () => new Promise<Blob>((resolve) => (finish = resolve)),
  );
  const { user, onClose } = renderModal();
  await user.click(screen.getByRole('button', { name: 'Export' }));
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(onClose).toHaveBeenCalled();
  const signal = mockedExport.mock.calls[0][1];
  expect(signal?.aborted).toBe(true);
  // A response that arrives anyway is dropped.
  finish(CSV);
  await Promise.resolve();
  expect(mockedDownload).not.toHaveBeenCalled();
});
