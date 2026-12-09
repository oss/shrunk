import { afterEach, expect, it, vi } from 'vitest';
import { downloadVisits } from './Csv';
import { downloadUrl } from './Utils';

vi.mock('./Utils', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./Utils')>()),
  downloadUrl: vi.fn(),
}));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const LINK = '665200000000000000000001';

it('checks access with HEAD, then hands the visits CSV to a native download', async () => {
  const fetchMock = vi.fn(async () => new Response(null, { status: 200 }));
  vi.stubGlobal('fetch', fetchMock);
  await downloadVisits(LINK, 'spring-gala');
  expect(fetchMock).toHaveBeenCalledWith(
    `/api/core/link/${LINK}/visits`,
    expect.objectContaining({ method: 'HEAD' }),
  );
  expect(downloadUrl).toHaveBeenCalledWith(
    'go-spring-gala-visits.csv',
    `/api/core/link/${LINK}/visits`,
  );
});

it('does not start a download when the access check fails', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(null, { status: 403 })),
  );
  await expect(downloadVisits(LINK, 'spring-gala')).rejects.toThrow();
  expect(downloadUrl).not.toHaveBeenCalled();
});
