import { afterEach, expect, it, vi } from 'vitest';
import { deleteToken, getAccessTokens } from './Api';

afterEach(() => vi.unstubAllGlobals());

it.each(['../super_token', '665200000000000000000001%2Fother', ''])(
  'rejects invalid IDs before looking up or deleting tokens: %s',
  async (id) => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal('fetch', fetch);
    await expect(getAccessTokens(id)).rejects.toThrow(
      'Invalid object identifier',
    );
    await expect(deleteToken(id)).rejects.toThrow('Invalid object identifier');
    expect(fetch).not.toHaveBeenCalled();
  },
);
