import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { getOrganizationLinksPage } from './Api';
import { useOrganizationLinksTable } from './useOrganizationLinksTable';

vi.mock('./Api', () => ({ getOrganizationLinksPage: vi.fn() }));
vi.mock('@/Features/Links/Api', () => ({
  deleteLink: vi.fn(),
  transferLink: vi.fn(),
}));

it('requests only the selected page and sends applied filters', async () => {
  vi.mocked(getOrganizationLinksPage).mockResolvedValue({
    count: 25,
    results: [],
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => useOrganizationLinksTable('665200000000000000000001'),
    { wrapper },
  );
  await waitFor(() => expect(result.current.totalPages).toBe(3));
  act(() => result.current.setCurrentPage(2));
  await waitFor(() =>
    expect(getOrganizationLinksPage).toHaveBeenLastCalledWith(
      '665200000000000000000001',
      expect.objectContaining({ skip: 10, limit: 10 }),
    ),
  );
  act(() =>
    result.current.setQuery((current) => ({
      ...current,
      title: 'research',
      roles: ['editor'],
    })),
  );
  await waitFor(() =>
    expect(getOrganizationLinksPage).toHaveBeenLastCalledWith(
      '665200000000000000000001',
      expect.objectContaining({
        title: 'research',
        roles: ['editor'],
        skip: 0,
      }),
    ),
  );
});
