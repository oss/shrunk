import { afterEach, expect, it, vi } from 'vitest';
import { deleteLink } from './Api';

afterEach(() => vi.unstubAllGlobals());

it.each([
  'not-an-id',
  '../admin',
  '665200000000000000000001%2Fstats',
  '66520000000000000000000g',
])('rejects invalid link IDs before making a request: %s', async (id) => {
  const fetch = vi.fn<typeof globalThis.fetch>();
  vi.stubGlobal('fetch', fetch);
  await expect(deleteLink(id)).rejects.toThrow('Invalid object identifier');
  expect(fetch).not.toHaveBeenCalled();
});
