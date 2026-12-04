import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import AccessTokenManager from '@/Features/AccessTokens/AccessTokenManager';

vi.mock('@/Features/AccessTokens/Api', () => ({
  getValidAccessTokenPermissions: async () => ['read:links'],
}));

it('keeps errors next to required fields and focuses the first missing value', async () => {
  const user = userEvent.setup();
  const generateToken = vi.fn().mockResolvedValue('fixture');
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AccessTokenManager
        heading="Super Access Tokens"
        headingLevel={2}
        tokenLabel="Super Access Token"
        queryKey={['tokens']}
        loadTokens={async () => []}
        generateToken={generateToken}
      />
    </QueryClientProvider>,
  );

  expect(
    screen.getByRole('heading', { name: 'Super Access Tokens', level: 2 }),
  ).toBeVisible();
  await user.click(
    screen.getByRole('button', { name: 'Generate super access token' }),
  );
  const submit = screen.getByRole('button', { name: 'Generate' });
  const title = screen.getByRole('textbox', { name: 'Title' });
  const description = screen.getByRole('textbox', { name: 'Description' });
  await user.click(submit);
  expect(title).toHaveFocus();
  expect(title).toHaveAccessibleDescription('Enter a title.');
  expect(description).toHaveAccessibleDescription('Enter a description.');
  await user.type(title, 'Reports');
  await user.click(submit);
  expect(description).toHaveFocus();
  expect(title).not.toHaveAttribute('aria-invalid');
  expect(generateToken).not.toHaveBeenCalled();

  await user.type(description, 'Organization reports');
  await user.click(submit);
  expect(
    await screen.findByRole('heading', {
      name: 'Super Access Token Generated',
    }),
  ).toBeVisible();
  expect(generateToken).toHaveBeenCalledWith(
    {
      title: 'Reports',
      description: 'Organization reports',
      permissions: [],
    },
    expect.anything(),
  );
});
