/**
 * Implements the [[Admin]] component
 * @packageDocumentation
 */

import { Badge } from '@/Shared/ui/badge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/Shared/ui/tabs';
import {
  ChartLineIcon,
  LockKeyholeIcon,
  ShieldIcon,
  UserIcon,
  Key,
} from 'lucide-react';
import React, { useEffect } from 'react';
import { useSearchParams } from 'react-router';
import { getPendingLinksCount } from '@/Features/Admin/Api';
import { useQuery } from '@tanstack/react-query';
import AdminStats from '@/Features/Admin/AdminStats';
import BlockedLinks from '@/Features/Admin/BlockedLinks';
import Security from '@/Features/Admin/Security';
import SuperTokens from '@/Features/Admin/SuperTokens';

import UserLookup from '@/Features/Admin/UserLookup';
import UsersProvider from '@/Features/Admin/UsersContext';

const VALID_TABS = [
  'analytics',
  'user-lookup',
  'links',
  'security',
  'super-tokens',
];
const DEFAULT_TAB = 'analytics';

export default function Admin(): React.ReactElement {
  const pendingCountQuery = useQuery({
    queryKey: ['admin', 'security', 'pending-count'],
    queryFn: getPendingLinksCount,
  });
  const linksToBeVerified = pendingCountQuery.data ?? 0;
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get('tab');
  const activeTab = VALID_TABS.includes(tabParam ?? '')
    ? (tabParam as string)
    : DEFAULT_TAB;

  useEffect(() => {
    if (VALID_TABS.includes(tabParam ?? '')) {
      return;
    }

    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set('tab', DEFAULT_TAB);
        return next;
      },
      { replace: true },
    );
  }, [setSearchParams, tabParam]);

  const handleTabChange = (key: string) => {
    if (VALID_TABS.includes(key)) {
      setSearchParams((current) => {
        const next = new URLSearchParams(current);
        next.set('tab', key);
        return next;
      });
    }
  };

  return (
    <div className="-mx-6 min-h-[calc(100dvh-var(--app-header-height,0px))] bg-background px-6 pb-8 text-foreground">
      <div className="mx-auto max-w-[82rem]">
        <h1 className="app-page-heading">Administrator Controls</h1>
        <Tabs
          value={activeTab}
          onValueChange={handleTabChange}
          className="mt-4 sm:mt-8"
        >
          <TabsList className="h-auto max-w-full flex-wrap justify-start">
            <TabsTrigger value="analytics">
              <span className="inline-flex items-center gap-2.5">
                <ChartLineIcon className="h-4 w-4 shrink-0" />
                <span>Analytics</span>
              </span>
            </TabsTrigger>
            <TabsTrigger value="user-lookup">
              <span className="inline-flex items-center gap-2.5">
                <UserIcon className="h-4 w-4 shrink-0" />
                <span>User Search</span>
              </span>
            </TabsTrigger>
            <TabsTrigger value="links">
              <span className="inline-flex items-center gap-2.5">
                <ShieldIcon className="h-4 w-4 shrink-0" />
                <span>Link Control</span>
                {linksToBeVerified > 0 && (
                  <Badge className="ml-1 border-0 bg-primary px-1.5 py-0 text-[0.7rem] text-primary-foreground hover:bg-primary">
                    {linksToBeVerified}
                  </Badge>
                )}
              </span>
            </TabsTrigger>
            <TabsTrigger value="security">
              <span className="inline-flex items-center gap-2.5">
                <LockKeyholeIcon className="h-4 w-4 shrink-0" />
                <span>Security</span>
              </span>
            </TabsTrigger>
            <TabsTrigger value="super-tokens">
              <span className="inline-flex items-center gap-2.5">
                <Key className="h-4 w-4 shrink-0" />
                <span>Super Tokens</span>
              </span>
            </TabsTrigger>
          </TabsList>
          <TabsContent value="analytics" className="mt-4 focus-visible:ring-0">
            <AdminStats />
          </TabsContent>
          <TabsContent
            value="user-lookup"
            className="mt-4 focus-visible:ring-0"
          >
            <UsersProvider>
              <UserLookup />
            </UsersProvider>
          </TabsContent>
          <TabsContent value="links" className="mt-4 focus-visible:ring-0">
            <UsersProvider>
              <BlockedLinks />
            </UsersProvider>
          </TabsContent>
          <TabsContent value="security" className="mt-4 focus-visible:ring-0">
            <Security />
          </TabsContent>
          <TabsContent
            value="super-tokens"
            className="mt-4 focus-visible:ring-0"
          >
            <SuperTokens />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
