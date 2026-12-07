import { useEffect, useState } from 'react';
import { useLinkSelection } from '@/Features/Links/useLinkSelection';
import { useOrganizationLinks } from '@/Features/Organizations/useOrganizationLinks';
import { DEFAULT_ORGANIZATION_LINK_QUERY } from '@/Features/Organizations/OrganizationSearch';

export function useOrganizationLinksTable(orgId: string, isAdmin?: boolean) {
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [query, setQuery] = useState(DEFAULT_ORGANIZATION_LINK_QUERY);
  const organizationLinks = useOrganizationLinks(orgId, {
    title: query.title,
    alias: query.alias,
    owner: query.owner,
    url: query.url,
    roles: query.roles,
    show_expired: query.showExpiredLinks,
    show_deleted: isAdmin === true && query.showDeletedLinks,
    show_type: query.showType,
    sort_key: query.sort.key,
    sort_order: query.sort.order,
    begin_time: query.beginTime?.toISOString() ?? null,
    end_time: query.endTime?.toISOString() ?? null,
    skip: (currentPage - 1) * pageSize,
    limit: pageSize,
  });
  const paginatedLinks = organizationLinks.links;
  const totalPages = Math.ceil(organizationLinks.count / pageSize);
  const selection = useLinkSelection(paginatedLinks);

  useEffect(() => setCurrentPage(1), [pageSize, query]);
  useEffect(() => {
    if (
      !organizationLinks.loading &&
      totalPages > 0 &&
      currentPage > totalPages
    ) {
      setCurrentPage(totalPages);
    }
  }, [currentPage, organizationLinks.loading, totalPages]);

  return {
    ...organizationLinks,
    ...selection,
    query,
    setQuery,
    currentPage,
    setCurrentPage,
    pageSize,
    setPageSize,
    paginatedLinks,
    totalPages,
  };
}
