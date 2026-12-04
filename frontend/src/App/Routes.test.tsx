import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { Shell } from '@/App/Shell';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';
import { useSession } from '@/App/useSession';
import { Routes } from '@/App/Routes';

vi.mock('@/App/useSession', () => ({ useSession: vi.fn() }));
vi.mock('@/Features/Links/Dashboard', () => ({
  default: () => <div>dashboard</div>,
}));
vi.mock('@/App/Pages/LoginPage', () => ({
  default: () => <div>login</div>,
}));

it('waits for the session before rendering a route', () => {
  vi.mocked(useSession).mockReturnValue({
    netid: '',
    privileges: new Set(),
    isLoading: true,
    motd: '',
    refreshSession: vi.fn(),
    logout: vi.fn(),
  });

  const { container } = render(
    <MemoryRouter initialEntries={['/app/dash']}>
      <Routes />
    </MemoryRouter>,
  );

  expect(screen.queryByText('dashboard')).not.toBeInTheDocument();
  expect(container.querySelector('.animate-spin')).toBeInTheDocument();
});

it('redirects before mounting a protected route', async () => {
  vi.mocked(useSession).mockReturnValue({
    netid: '',
    privileges: new Set(),
    isLoading: false,
    motd: '',
    refreshSession: vi.fn(),
    logout: vi.fn(),
  });

  render(
    <MemoryRouter initialEntries={['/app/dash']}>
      <Routes />
    </MemoryRouter>,
  );

  expect(await screen.findByText('login')).toBeInTheDocument();
  expect(screen.queryByText('dashboard')).not.toBeInTheDocument();
});

it.each(['', 'admin'])(
  'offers the FAQ for a retired ticket bookmark as %j',
  async (netid) => {
    vi.mocked(useSession).mockReturnValue({
      netid,
      privileges: netid ? new Set(['admin']) : new Set(),
      isLoading: false,
      motd: '',
      refreshSession: vi.fn(),
      logout: vi.fn(),
    });

    render(
      <MemoryRouter initialEntries={['/app/tickets/123']}>
        <Routes />
      </MemoryRouter>,
    );

    expect(
      await screen.findByText('The Help Desk has retired'),
    ).toBeInTheDocument();
    const faqLink = screen.getByRole('link', { name: 'Visit FAQ' });
    expect(faqLink).toHaveAttribute('href', '/app/faq');
    await userEvent.click(faqLink);
    expect(
      await screen.findByRole('heading', {
        name: 'Frequently Asked Questions',
      }),
    ).toBeVisible();
  },
);

it('offers dashboard recovery for a missing alias in the shell’s main landmark', async () => {
  vi.mocked(useSession).mockReturnValue({
    netid: '',
    privileges: new Set(),
    isLoading: false,
    motd: '',
    refreshSession: vi.fn(),
    logout: vi.fn(),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/missing-alias']}>
        <Shell>
          <Routes />
        </Shell>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const heading = await screen.findByRole('heading', {
    name: 'Short link not found',
  });
  const main = screen.getByRole('main');
  expect(main).toContainElement(heading);
  expect(main.id).toBe('main-content');
  expect(screen.getByRole('link', { name: 'Go to dashboard' })).toHaveAttribute(
    'href',
    '/app/dash',
  );
});
