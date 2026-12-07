import { afterEach, expect, it, vi } from 'vitest';
import { downloadVisits } from './Csv';
import { downloadBlob } from './Utils';

vi.mock('./Utils', () => ({ downloadBlob: vi.fn() }));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it('downloads the visits CSV as a blob with a link-specific filename', async () => {
  const contents = 'alias,visits\nexample,3\n';
  const fetchMock = vi.fn(
    async () =>
      new Response(contents, { headers: { 'Content-Type': 'text/csv' } }),
  );
  vi.stubGlobal('fetch', fetchMock);
  await downloadVisits('665200000000000000000001');
  expect(fetchMock).toHaveBeenCalledWith(
    '/api/core/link/665200000000000000000001/visits',
    expect.any(Object),
  );
  expect(downloadBlob).toHaveBeenCalledWith(
    '665200000000000000000001.csv',
    expect.any(Blob),
  );
  const blob = vi.mocked(downloadBlob).mock.calls[0][1];
  expect(await blob.text()).toBe(contents);
});
