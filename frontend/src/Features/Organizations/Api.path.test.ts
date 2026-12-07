import { afterEach, expect, it, vi } from 'vitest';
import {
  addMemberToOrganization,
  getOrganizationLinksPage,
  removeMemberFromOrganization,
  renameOrganization,
} from './Api';

afterEach(() => vi.unstubAllGlobals());

it('encodes user-provided values as individual path segments', async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(
    async () =>
      new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
  );
  vi.stubGlobal('fetch', fetch);
  await renameOrganization(
    '665200000000000000000001',
    'Research & Development',
  );
  await addMemberToOrganization('665200000000000000000001', 'DEV_user1');
  expect(fetch.mock.calls[0][0]).toBe(
    '/api/core/org/665200000000000000000001/rename/Research%20%26%20Development',
  );
  expect(fetch.mock.calls[1][0]).toBe(
    '/api/core/org/665200000000000000000001/member/DEV_user1',
  );
});

it('requests and decodes a bounded organization-link page', async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(
    async () =>
      new Response(
        JSON.stringify({
          count: 12,
          results: [
            {
              _id: '665200000000000000000002',
              timeCreated: '2026-01-01T00:00:00Z',
            },
          ],
        }),
        {
          headers: { 'Content-Type': 'application/json' },
        },
      ),
  );
  vi.stubGlobal('fetch', fetch);
  const query = {
    title: '',
    alias: '',
    owner: '',
    url: '',
    roles: ['owner'] as const,
    show_expired: false,
    show_deleted: false,
    show_type: 'links' as const,
    sort_key: 'created_time' as const,
    sort_order: 'ascending' as const,
    begin_time: null,
    end_time: null,
    skip: 10,
    limit: 10,
  };
  const result = await getOrganizationLinksPage('665200000000000000000001', {
    ...query,
    roles: [...query.roles],
  });
  expect(fetch.mock.calls[0][0]).toBe(
    '/api/core/org/665200000000000000000001/links/search',
  );
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual(query);
  expect(result.count).toBe(12);
  expect(result.results[0].created_time).toEqual(
    new Date('2026-01-01T00:00:00Z'),
  );
});

it('encodes separators and already-encoded separators in names', async () => {
  const fetch = vi.fn<typeof globalThis.fetch>(
    async () =>
      new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
  );
  vi.stubGlobal('fetch', fetch);
  await renameOrganization('665200000000000000000001', 'a/b%2Fc?#');
  expect(fetch.mock.calls[0][0]).toBe(
    '/api/core/org/665200000000000000000001/rename/a%2Fb%252Fc%3F%23',
  );
});

it.each([
  'not-an-id',
  '../members',
  '665200000000000000000001%2Fother',
  '66520000000000000000000g',
])(
  'rejects invalid organization IDs before making a request: %s',
  async (id) => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal('fetch', fetch);
    await expect(renameOrganization(id, 'Research')).rejects.toThrow(
      'Invalid object identifier',
    );
    expect(fetch).not.toHaveBeenCalled();
  },
);

it.each(['.', '..'])(
  'rejects dot path segments before issuing a request: %s',
  async (value) => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal('fetch', fetch);
    await expect(
      removeMemberFromOrganization('665200000000000000000001', value),
    ).rejects.toThrow('Invalid NetID');
    await expect(
      renameOrganization('665200000000000000000001', value),
    ).rejects.toThrow('Invalid path segment');
    expect(fetch).not.toHaveBeenCalled();
  },
);

it.each(['user?name', 'a/b', '..', 'user name', '', '%2F'])(
  'rejects malformed NetID %s before issuing a request',
  async (netid) => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    vi.stubGlobal('fetch', fetch);
    await expect(
      addMemberToOrganization('665200000000000000000001', netid),
    ).rejects.toThrow('Invalid NetID');
    expect(fetch).not.toHaveBeenCalled();
  },
);
