import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import CompactLinkTable from '@/Features/Organizations/CompactLinkTable';

vi.mock('@/Features/Organizations/useOrganizationLinks', () => {
  const links = [
    {
      _id: 'link-1',
      title: 'Outreach',
      alias: 'outreach',
      owner: { _id: 'org-1', org_name: 'Science' },
      role: 'owner',
      canDelete: true,
    },
  ];
  return { useOrganizationLinks: () => ({ links }) };
});

it.each([
  ['Actions for Outreach', 'Cancel'],
  ['Delete Outreach', 'Escape'],
])('returns focus to %s after %s', async (opener, dismissal) => {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CompactLinkTable org_id="org-1" userNetid="owner" isAdmin canCreate />
    </QueryClientProvider>,
  );

  const trigger = await screen.findByRole('button', { name: opener });
  await user.click(trigger);
  if (opener === 'Actions for Outreach') {
    await user.click(
      await screen.findByRole('menuitem', { name: 'Delete link' }),
    );
  }

  const dialog = await screen.findByRole('alertdialog', {
    name: 'Delete Outreach?',
  });
  if (dismissal === 'Cancel') {
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  } else {
    await user.keyboard('{Escape}');
  }
  await waitFor(() => expect(trigger).toHaveFocus());
});
