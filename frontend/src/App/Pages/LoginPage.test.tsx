import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';
import { useFeatureFlags } from '@/App/FeatureFlagsContext';
import Login from '@/App/Pages/LoginPage';

vi.mock('@/App/FeatureFlagsContext', () => ({ useFeatureFlags: vi.fn() }));
vi.mock('@/App/useSession', () => ({ useSession: () => ({}) }));

it.each([false, true])(
  'shows both scanning claims only when googleSafeBrowsing is enabled (%s)',
  (enabled) => {
    vi.mocked(useFeatureFlags).mockReturnValue({
      devLogins: false,
      domains: false,
      trackingPixel: false,
      googleSafeBrowsing: enabled,
    });
    render(
      <MemoryRouter>
        <Login />
      </MemoryRouter>,
    );

    for (const text of [
      'Destination checked by Google Safe Browsing',
      'Checked for phishing',
    ]) {
      expect(screen.queryByText(text) !== null).toBe(enabled);
    }
  },
);
