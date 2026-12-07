import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import LinkSecurity from '@/Features/Admin/LinkSecurity';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  ['netid', 'DEV_USER', 'Owner NetID', 'Approve', 'promote'],
  ['org', 'organization-id', 'Owner organization', 'Deny', 'reject'],
])(
  'displays a %s owner and completes review',
  async (type, id, label, action, endpoint) => {
    let reviewed = false;
    const fetch = vi.fn(
      async (input: RequestInfo | URL, options?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/security/status')) return new Response('ON');
        if (url.endsWith(`/security/${endpoint}/665200000000000000000004`)) {
          expect(options?.method).toBe('PATCH');
          reviewed = true;
          return Response.json({});
        }
        if (url.endsWith('/security/pending_links')) {
          return Response.json({
            pendingLinks: reviewed
              ? []
              : [
                  {
                    _id: '665200000000000000000004',
                    title: 'Review this link',
                    long_url: 'https://unsafe.example.test',
                    owner: { _id: id, type },
                  },
                ],
          });
        }
        throw new Error(`Unexpected request: ${url}`);
      },
    );
    vi.stubGlobal('fetch', fetch);
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={queryClient}>
        <LinkSecurity />
      </QueryClientProvider>,
    );
    expect(await screen.findByText(`${label}: ${id}`)).toBeVisible();
    expect(
      screen.queryByText('Unable to load pending links.'),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: action }));
    await user.click(screen.getByRole('button', { name: action }));
    await waitFor(() =>
      expect(screen.queryByText('Review this link')).not.toBeInTheDocument(),
    );
    expect(fetch).toHaveBeenCalledWith(
      `/api/core/security/${endpoint}/665200000000000000000004`,
      expect.objectContaining({ method: 'PATCH' }),
    );
    queryClient.clear();
    vi.unstubAllGlobals();
  },
);

it.each([
  [{ netid: 'DEV_LEGACY_USER' }, 'NetID of owner: DEV_LEGACY_USER'],
  [
    {
      _id: '665200000000000000000004',
      owner: { _id: 'ORG_OWNER', type: 'org' },
      netid: 'STALE_USER',
    },
    'Owner organization: ORG_OWNER',
  ],
])('renders the compatible owner field from %o', async (link, ownerLabel) => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/security/status')) return new Response('ON');
      if (url.endsWith('/security/pending_links')) {
        return Response.json({
          pendingLinks: [
            {
              _id: '665200000000000000000004',
              title: 'Review this link',
              long_url: 'https://unsafe.example.test',
              ...link,
            },
          ],
        });
      }
      throw new Error(`Unexpected request: ${url}`);
    }),
  );
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <LinkSecurity />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(ownerLabel)).toBeVisible();
  queryClient.clear();
});
