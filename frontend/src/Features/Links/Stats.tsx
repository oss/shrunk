import dayjs from 'dayjs';
import { QRCodeCanvas } from 'qrcode.react';
import {
  ChevronDownIcon,
  CloudDownloadIcon,
  CopyIcon,
  Download,
  PencilIcon,
  UsersIcon,
  Loader2Icon,
} from 'lucide-react';
import React, { useMemo, useState } from 'react';

import {
  Link as RouterLink,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router';
import {
  keepPreviousData,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { downloadVisits } from '@/Shared/Lib/Csv';
import {
  downloadCsv,
  downloadUrl,
  exportFilename,
  reportingDate,
  reportingDay,
} from '@/Shared/Lib/Utils';
import { allStatsCsv, chartCsv } from '@/Features/Links/StatsExport';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/Shared/ui/dropdown-menu';
import {
  EditLinkValues,
  Link,
  VisitDateRange,
  LinkSharedWith,
  StatChart,
  PieDatum,
} from '@/Features/Links/Types';

import {
  addCollaborator,
  editLink,
  getLink,
  getLinkBrowserStats,
  getLinkGeoIpStats,
  getLinkStats,
  getLinkVisitsStats,
  removeCollaborator,
  transferLink,
} from '@/Features/Links/Api';
import { EditLinkDrawer } from '@/Features/Links/EditLinkDrawer';
import {
  daysBetween,
  getLinkFromAlias,
  getRedirectFromAlias,
} from '@/Shared/Lib/Utils';
import CollaboratorModal, { Collaborator } from '@/Shared/CollaboratorModal';
import ErrorPage from '@/Shared/ui/error-page';
import { RouteFallback } from '@/Shared/ui/route-fallback';
import VisitsChart from '@/Features/Links/Charts/VisitsChart';
import GeoipChart from '@/Features/Links/Charts/WorldChart';
import ShrunkPieChart from '@/Features/Links/Charts/PieChart';
import { Button } from '@/Shared/ui/button';
import { Textarea } from '@/Shared/ui/textarea';
import { Field, FieldLabel } from '@/Shared/ui/field';
import { Badge } from '@/Shared/ui/badge';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/Shared/ui/select';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/Shared/ui/tooltip';
import { toast } from 'sonner';
import { ButtonGroup } from '@/Shared/ui/button-group';
import { type ChartConfig } from '@/Shared/ui/chart';
import { useSession } from '@/App/useSession';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/Shared/ui/alert-dialog';

const browserChartConfig = {
  firefox: {
    label: 'Firefox',
    theme: { light: '#e8893a', dark: '#fb923c' },
  },
  chrome: {
    label: 'Chrome',
    theme: { light: '#65a30d', dark: '#a3e635' },
  },
  ie: {
    label: 'Internet Explorer',
    theme: { light: '#0284c7', dark: '#38bdf8' },
  },
  safari: {
    label: 'Safari',
    theme: { light: '#4f6fd8', dark: '#93c5fd' },
  },
  opera: {
    label: 'Opera',
    theme: { light: '#c026d3', dark: '#e879f9' },
  },
  edge: {
    label: 'Microsoft Edge',
    theme: { light: '#dc2626', dark: '#fb7185' },
  },
  other: {
    label: 'Other',
    theme: { light: '#64748b', dark: '#cbd5e1' },
  },
} satisfies ChartConfig;

const platformChartConfig = {
  linux: {
    label: 'Linux',
    theme: { light: '#b7791f', dark: '#fbbf24' },
  },
  windows: {
    label: 'Windows',
    theme: { light: '#0f9f8c', dark: '#5eead4' },
  },
  mac: {
    label: 'Mac',
    theme: { light: '#64748b', dark: '#cbd5e1' },
  },
  android: {
    label: 'Android',
    theme: { light: '#4d7c0f', dark: '#bef264' },
  },
  unknown: {
    label: 'Unknown',
    theme: { light: '#94a3b8', dark: '#e2e8f0' },
  },
} satisfies ChartConfig;

const referralChartConfig = {
  facebook: {
    label: 'Facebook',
    theme: { light: '#1877f2', dark: '#60a5fa' },
  },
  twitter: {
    label: 'Twitter/X',
    theme: { light: '#2563eb', dark: '#93c5fd' },
  },
  instagram: {
    label: 'Instagram',
    theme: { light: '#c13584', dark: '#f0abfc' },
  },
  reddit: {
    label: 'Reddit',
    theme: { light: '#d9480f', dark: '#fb923c' },
  },
  unknown: {
    label: 'Unknown',
    theme: { light: '#64748b', dark: '#cbd5e1' },
  },
} satisfies ChartConfig;

const browserConfigKeys: Record<string, keyof typeof browserChartConfig> = {
  Firefox: 'firefox',
  Chrome: 'chrome',
  'Microsoft Internet Explorer': 'ie',
  Safari: 'safari',
  Opera: 'opera',
  'Microsoft Edge': 'edge',
  Unknown: 'other',
};

const platformConfigKeys: Record<string, keyof typeof platformChartConfig> = {
  Linux: 'linux',
  Windows: 'windows',
  Mac: 'mac',
  Android: 'android',
  Unknown: 'unknown',
};

const referralConfigKeys: Record<string, keyof typeof referralChartConfig> = {
  Facebook: 'facebook',
  Twitter: 'twitter',
  Instagram: 'instagram',
  Reddit: 'reddit',
  Unknown: 'unknown',
};

function preparePieData<K extends string>(
  data: PieDatum[],
  configKeys: Record<string, K>,
  fallbackKey: K,
) {
  return data.map((datum) => {
    const configKey = configKeys[datum.name] ?? fallbackKey;
    return {
      ...datum,
      configKey,
      fill: `var(--color-${configKey})`,
    };
  });
}

export function Stats(): React.ReactElement {
  const { netid, privileges: userPrivileges } = useSession();
  const { id = '' } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const mode = searchParams.get('mode');
  const size = 250;

  const [statsKey, setStatsKey] = useState<StatChart>(StatChart.Visits);
  const [qrcodeErrorLevel, setQrcodeErrorLevel] = useState<
    'L' | 'M' | 'Q' | 'H'
  >('H');

  const [editModalVisible, setEditModalVisible] = useState<boolean>(
    mode === 'edit',
  );
  const [collabModalVisible, setCollabModalVisible] = useState<boolean>(
    mode === 'collaborate',
  );
  const [pendingOwner, setPendingOwner] = useState<LinkSharedWith | null>(null);
  const [requestOwnership, setRequestOwnership] = useState<boolean>(false);
  const [transferLoading, setTransferLoading] = useState<boolean>(false);
  const [requestLoading, setRequestLoading] = useState<boolean>(false);
  const [requestReason, setRequestReason] = useState<string>('');

  const [currentSource, setCurrentSource] = useState<string | undefined>(
    undefined,
  );
  const [visitDateRange, setVisitDateRange] = useState<VisitDateRange>(() => ({
    start: reportingDay(reportingDate(-30), 'start'),
    end: reportingDay(reportingDate(), 'end'),
  }));
  const [isExporting, setIsExporting] = useState(false);

  const linkQuery = useQuery({
    queryKey: ['link', id],
    queryFn: () => getLink(id),
  });
  const linkInfo = linkQuery.data ?? null;

  const statsQuery = useQuery({
    queryKey: ['link-stats', id, currentSource],
    queryFn: () => getLinkStats(id, currentSource),
    enabled: linkQuery.isSuccess,
    placeholderData: keepPreviousData,
  });
  const overallStats = statsQuery.data ?? null;

  const visitsQuery = useQuery({
    queryKey: [
      'link-visits',
      id,
      currentSource,
      visitDateRange.start.toISOString(),
      visitDateRange.end.toISOString(),
    ],
    queryFn: () =>
      getLinkVisitsStats(
        id,
        currentSource,
        visitDateRange.start,
        visitDateRange.end,
      ),
    enabled: linkQuery.isSuccess,
    placeholderData: keepPreviousData,
  });
  const visitStats = visitsQuery.data ?? null;

  const geoipQuery = useQuery({
    queryKey: ['link-geoip', id, currentSource],
    queryFn: () => getLinkGeoIpStats(id, currentSource),
    enabled: linkQuery.isSuccess,
    placeholderData: keepPreviousData,
  });
  const geoipStats = geoipQuery.data;

  const browserQuery = useQuery({
    queryKey: ['link-browser', id, currentSource],
    queryFn: () => getLinkBrowserStats(id, currentSource),
    enabled: linkQuery.isSuccess,
    placeholderData: keepPreviousData,
  });
  const browserStats = browserQuery.data ?? null;

  const mayEdit = linkInfo?.may_edit ?? null;

  const entities = useMemo<Collaborator[]>(() => {
    if (!linkInfo) return [];

    const result: Collaborator[] = [];
    const mentionedIds = new Set<string>();

    result.push({
      _id: linkInfo.owner._id,
      type: linkInfo.owner.type,
      role: 'owner',
    });

    linkInfo.editors.forEach((editor) => {
      result.push({
        _id: editor._id,
        type: editor.type,
        role: 'editor',
        org_name: editor.org_name,
      });
      mentionedIds.add(editor._id);
    });
    linkInfo.viewers.forEach((viewer) => {
      if (mentionedIds.has(viewer._id)) {
        return;
      }

      result.push({
        _id: viewer._id,
        type: viewer.type,
        role: 'viewer',
        org_name: viewer.org_name,
      });
    });

    return result;
  }, [linkInfo]);

  const topReferrer =
    browserStats !== null && browserStats.referers.length > 0
      ? browserStats.referers[0].name
      : null;

  const invalidateLink = () =>
    queryClient.invalidateQueries({ queryKey: ['link', id] });
  const invalidateStats = () => {
    queryClient.invalidateQueries({ queryKey: ['link-stats', id] });
    queryClient.invalidateQueries({ queryKey: ['link-visits', id] });
    queryClient.invalidateQueries({ queryKey: ['link-geoip', id] });
    queryClient.invalidateQueries({ queryKey: ['link-browser', id] });
  };

  if (linkQuery.isError) {
    const status = (linkQuery.error as { response?: { status?: number } })
      .response?.status;
    return (
      <ErrorPage
        title={status === 404 ? 'Link not found.' : 'Unable to load link.'}
        description={
          status === 404
            ? "This link is either deleted or doesn't exist"
            : 'Please try again later.'
        }
        onRetry={status === 404 ? undefined : () => void linkQuery.refetch()}
      />
    );
  }

  if (linkQuery.isPending) {
    return <RouteFallback />;
  }

  const analyticsError =
    statsQuery.isError ||
    visitsQuery.isError ||
    geoipQuery.isError ||
    browserQuery.isError;

  async function doEditLink(values: EditLinkValues): Promise<void> {
    if (linkInfo === null) {
      throw new Error('linkInfo should not be null');
    }

    const patchReq: Partial<EditLinkValues> = {};
    if (values.title !== linkInfo.title) {
      patchReq.title = values.title;
    }
    if (values.long_url !== linkInfo.long_url) {
      patchReq.long_url = values.long_url;
    }
    if (values.owner && values.owner._id !== linkInfo.owner._id) {
      patchReq.owner = {
        _id: values.owner._id,
        type: 'netid',
      };
    }
    if (values.alias !== linkInfo.alias) {
      patchReq.alias = values.alias;
    }
    if (
      typeof values.expiration_time !== 'undefined' &&
      values.expiration_time !== linkInfo.expiration_time
    ) {
      patchReq.expiration_time = values.expiration_time;
    }

    try {
      await editLink(id, patchReq);
      await invalidateLink();
      toast.success('Link edited successfully');
      invalidateStats();
    } catch {
      toast.error('There was an error editing the link.');
      throw new Error('Unable to edit link');
    }
  }

  const exportStats = async (): Promise<void> => {
    if (linkInfo === null) {
      return;
    }
    // Export what the selected tab shows; Visits exports every raw visit.
    if (statsKey !== StatChart.Visits) {
      const { kind, csv } = chartCsv(statsKey, browserStats, geoipStats);
      downloadCsv(exportFilename(linkInfo.alias, kind, 'csv', id), csv);
      return;
    }

    setIsExporting(true);
    try {
      await downloadVisits(id, linkInfo.alias);
    } catch {
      toast.error('Unable to download visits.');
    } finally {
      setIsExporting(false);
    }
  };

  const exportAllStats = (): void => {
    if (linkInfo === null) {
      return;
    }
    downloadCsv(
      exportFilename(linkInfo.alias, 'statistics', 'csv', id),
      allStatsCsv(visitStats, browserStats, geoipStats),
    );
  };

  const downloadCanvasQRCode = () => {
    const canvas = document
      .getElementById('qrcode')
      ?.querySelector<HTMLCanvasElement>('canvas');
    if (canvas) {
      const url = canvas.toDataURL();
      downloadUrl(
        exportFilename(linkInfo?.alias ?? '', 'qrcode', 'png', id),
        url,
      );
    }
  };

  const averageClicks = (): number => {
    if (overallStats === null || linkInfo === null) {
      return 0;
    }

    return (
      overallStats.total_visits /
      (daysBetween(new Date(linkInfo.created_time)) + 1)
    );
  };

  async function onAddCollaborator(
    collaborator: LinkSharedWith,
    role: 'viewer' | 'editor',
  ) {
    await addCollaborator(id, collaborator, role);
    await invalidateLink();
  }

  async function onRemoveCollaborator(
    entity: LinkSharedWith,
    role?: 'viewer' | 'editor',
  ) {
    await removeCollaborator(id, entity, role);
    await invalidateLink();
  }

  const stageOwnershipChange = (
    activeTab: 'netid' | 'org',
    entity: Collaborator,
  ) => {
    setRequestOwnership(linkInfo?.may_transfer !== true);
    setPendingOwner({
      _id: entity._id,
      type: activeTab,
      org_name: entity.org_name,
    });
  };

  const onAddEntity = async (
    activeTab: 'netid' | 'org',
    entity: Collaborator,
  ): Promise<void> => {
    if (entity.role === 'owner') {
      stageOwnershipChange(activeTab, entity);
      return;
    }

    await onAddCollaborator(
      {
        _id: entity._id,
        type: activeTab,
      },
      entity.role as 'viewer' | 'editor',
    );
  };

  const onRemoveEntity = async (
    _activeTab: 'netid' | 'org',
    entity: Collaborator,
  ): Promise<void> => {
    await onRemoveCollaborator(entity);
  };

  const confirmOwnershipRequest = async () => {
    if (!pendingOwner) {
      return;
    }

    const subject = encodeURIComponent(
      `Ownership Request for go.rutgers.edu/${linkInfo?.alias}`,
    );
    const body = encodeURIComponent(
      `Hello OSS, \n\nI am requesting ownership of the following Go Link: \n\nTitle ${linkInfo?.title} \nUrl: https://go.rutgers.edu/${linkInfo?.alias} \nCurrent Owner: ${linkInfo?.owner._id} \nRequested Owner: ${pendingOwner.type === 'netid' ? pendingOwner._id : (pendingOwner.org_name ?? pendingOwner._id)} \n\nReason for request: ${requestReason} \n\nThank you.`,
    );

    setRequestLoading(true);
    try {
      window.open(
        `mailto:oss@oit.rutgers.edu?subject=${subject}&body=${body}`,
        '_blank',
      );
      toast.success('Email client opened!');
      setPendingOwner(null);
      setRequestOwnership(false);
      setRequestReason('');
      setCollabModalVisible(false);
    } catch {
      toast.error('Something went wrong!');
    } finally {
      setRequestLoading(false);
    }
  };

  const confirmOwnershipTransfer = async () => {
    if (!pendingOwner) {
      return;
    }

    const owner = pendingOwner;
    setTransferLoading(true);

    try {
      await transferLink(id, owner);
      toast.success('Ownership transferred successfully');
      setPendingOwner(null);
      setCollabModalVisible(false);

      if (owner.type === 'netid' && !userPrivileges.has('admin')) {
        navigate('/app/dash');
        return;
      }

      try {
        await linkQuery.refetch({ throwOnError: true });
      } catch {
        navigate('/app/dash');
      }
    } catch {
      toast.error('Failed to transfer ownership');
      setPendingOwner(null);
    } finally {
      setTransferLoading(false);
    }
  };

  const onChangeEntity = async (
    activeTab: 'netid' | 'org',
    entity: Collaborator,
    value: string,
  ): Promise<void> => {
    if (value === 'owner') {
      stageOwnershipChange(activeTab, entity);
      return;
    }

    if (value === 'viewer' && entity.role === 'editor') {
      await onRemoveCollaborator(entity, 'editor');
      return;
    }

    await onAddCollaborator(
      {
        _id: entity._id,
        type: activeTab,
      },
      value as 'viewer' | 'editor',
    );
  };

  const statTabs: Record<StatChart, React.ReactNode> = {
    Visits: (
      <VisitsChart
        visitStats={visitStats}
        dateRange={visitDateRange}
        onRangeChange={setVisitDateRange}
      />
    ),
    GeoIP: <GeoipChart data={geoipStats} />,
    Browser: (
      <ShrunkPieChart
        data={preparePieData(
          browserStats?.browsers ?? [],
          browserConfigKeys,
          'other',
        )}
        chartConfig={browserChartConfig}
      />
    ),
    Platform: (
      <ShrunkPieChart
        data={preparePieData(
          browserStats?.platforms ?? [],
          platformConfigKeys,
          'unknown',
        )}
        chartConfig={platformChartConfig}
      />
    ),
    Referral: (
      <ShrunkPieChart
        data={preparePieData(
          browserStats?.referers ?? [],
          referralConfigKeys,
          'unknown',
        )}
        chartConfig={referralChartConfig}
      />
    ),
  };

  const dateCreatedText = dayjs(linkInfo?.created_time).format('MMMM D, YYYY');
  const dateExpiresText = linkInfo?.expiration_time
    ? dayjs(linkInfo?.expiration_time).format('MMMM D, YYYY')
    : 'Never';

  const isTrackingPixel = linkInfo?.is_tracking_pixel_link;

  return (
    <TooltipProvider>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="mt-[19px] mb-[19px] flex items-center gap-2">
            <h1 className="m-0 truncate text-2xl font-bold">
              {!linkInfo?.is_tracking_pixel_link
                ? getLinkFromAlias(linkInfo?.alias || '', false)
                : linkInfo?.alias}
            </h1>
            <Badge variant="destructive">
              {linkInfo?.is_tracking_pixel_link ? 'Tracking Pixel' : 'Link'}
            </Badge>
          </div>
        </div>

        <div className="flex max-w-full gap-2 overflow-x-auto">
          <ButtonGroup className="shrink-0">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  onClick={() => {
                    navigator.clipboard.writeText(
                      linkInfo
                        ? getRedirectFromAlias(
                            linkInfo.alias,
                            linkInfo.is_tracking_pixel_link,
                          )
                        : '',
                    );
                    toast.success('Link copied to clipboard');
                  }}
                >
                  <CopyIcon />
                  Copy
                </Button>
              </TooltipTrigger>
              <TooltipContent>Copy link to clipboard</TooltipContent>
            </Tooltip>
            {mayEdit && (
              <>
                <Button
                  variant="outline"
                  aria-label="Edit link"
                  onClick={() => {
                    setEditModalVisible(true);
                  }}
                >
                  <PencilIcon />
                  Edit
                </Button>
                <Button
                  variant="outline"
                  aria-label="Collaborate on link"
                  onClick={() => {
                    setCollabModalVisible(true);
                  }}
                >
                  <UsersIcon />
                  Collaborate
                </Button>
              </>
            )}
          </ButtonGroup>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap gap-4">
        <div className="w-full">
          <div className="rounded-lg border border-border p-6">
            <div className="flex flex-col gap-4 lg:flex-row">
              {!linkInfo?.is_tracking_pixel_link && (
                <div className="flex shrink-0 flex-col items-center gap-4">
                  <div
                    id="qrcode"
                    className="rounded-md border border-border bg-background p-3"
                  >
                    <QRCodeCanvas
                      title={`QR code for ${linkInfo?.alias ?? 'link'}`}
                      value={
                        linkInfo
                          ? getRedirectFromAlias(
                              `${linkInfo.alias}?source=qr`,
                              false,
                            )
                          : ''
                      }
                      size={size}
                      level={qrcodeErrorLevel}
                    />
                  </div>

                  <div className="flex w-full gap-2">
                    <ButtonGroup className="w-full">
                      <Select
                        value={qrcodeErrorLevel}
                        onValueChange={(value: 'L' | 'M' | 'Q' | 'H') => {
                          setQrcodeErrorLevel(value);
                        }}
                      >
                        <SelectTrigger
                          aria-label="QR code error correction level"
                          className="h-8 min-w-24 flex-1 bg-background"
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem id="stats-qr-low" value="L">
                            Low
                          </SelectItem>
                          <SelectItem id="stats-qr-medium" value="M">
                            Medium
                          </SelectItem>
                          <SelectItem id="stats-qr-quartile" value="Q">
                            Quartile
                          </SelectItem>
                          <SelectItem id="stats-qr-high" value="H">
                            High
                          </SelectItem>
                        </SelectContent>
                      </Select>

                      <Button
                        variant="outline"
                        size="sm"
                        className="h-8 flex-1"
                        onClick={downloadCanvasQRCode}
                      >
                        <Download className="mr-2 h-4 w-4" />
                        Download
                      </Button>
                    </ButtonGroup>
                  </div>
                  <p className="max-w-64 text-sm text-muted-foreground">
                    For print, consider a higher error correction level.
                  </p>
                </div>
              )}

              <div className="min-w-0 flex-1 self-start overflow-hidden rounded-md border border-border">
                {!isTrackingPixel && (
                  <div className="grid grid-cols-1 border-b border-border sm:grid-cols-[180px_minmax(0,1fr)]">
                    <div className="border-b border-border bg-muted/50 px-4 py-3 text-sm font-medium text-muted-foreground sm:border-r sm:border-b-0 sm:px-6 sm:py-4">
                      Original URL
                    </div>
                    <div className="px-4 py-3 text-sm break-all sm:px-6 sm:py-4">
                      {linkInfo?.long_url}
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 border-b border-border sm:grid-cols-[180px_minmax(0,1fr)]">
                  <div className="border-b border-border bg-muted/50 px-4 py-3 text-sm font-medium text-muted-foreground sm:border-r sm:border-b-0 sm:px-6 sm:py-4">
                    Owner
                  </div>

                  <div className="px-4 py-3 text-sm break-words sm:px-6 sm:py-4">
                    {linkInfo?.owner.type === 'org' ? (
                      <RouterLink
                        to={`/app/orgs/${linkInfo.owner._id}`}
                        className="underline underline-offset-4"
                      >
                        {linkInfo.owner.org_name}
                      </RouterLink>
                    ) : (
                      linkInfo?.owner._id
                    )}
                  </div>
                </div>

                <div
                  className={
                    isTrackingPixel
                      ? 'grid grid-cols-1 border-b border-border sm:grid-cols-[180px_minmax(0,1fr)]'
                      : 'grid grid-cols-1 border-b border-border sm:grid-cols-[180px_minmax(0,1fr)] lg:grid-cols-[180px_minmax(0,1fr)_180px_minmax(0,1fr)]'
                  }
                >
                  <div className="border-b border-border bg-muted/50 px-4 py-3 text-sm font-medium text-muted-foreground sm:border-r sm:border-b-0 sm:px-6 sm:py-4">
                    Date Created
                  </div>
                  <div className="border-b border-border px-4 py-3 text-sm sm:border-b-0 sm:px-6 sm:py-4 lg:border-r">
                    {dateCreatedText}
                  </div>

                  {!isTrackingPixel && (
                    <>
                      <div className="border-b border-border bg-muted/50 px-4 py-3 text-sm font-medium text-muted-foreground sm:border-r sm:border-b-0 sm:px-6 sm:py-4">
                        Date Expires
                      </div>
                      <div className="px-4 py-3 text-sm sm:px-6 sm:py-4">
                        {dateExpiresText}
                      </div>
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="w-full">
          <div className="flex justify-start">
            <Select
              value={currentSource ?? 'All'}
              onValueChange={(value) =>
                setCurrentSource(value === 'All' ? undefined : value)
              }
            >
              <SelectTrigger
                aria-label="Filter statistics by source"
                className="w-40 bg-background"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="All">All sources</SelectItem>
                <SelectItem id="stats-source-qr" value="qr">
                  QR code
                </SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        {analyticsError ? (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-destructive" role="alert">
              Unable to load link analytics.
            </p>
            <Button
              variant="outline"
              onClick={() => {
                void Promise.all([
                  statsQuery.refetch(),
                  visitsQuery.refetch(),
                  geoipQuery.refetch(),
                  browserQuery.refetch(),
                ]);
              }}
            >
              Try again
            </Button>
          </div>
        ) : overallStats === null || linkInfo === null ? null : (
          <div className="grid w-full grid-cols-2 gap-4 md:grid-cols-4">
            <div className="rounded-lg border border-border p-4">
              <div className="text-sm text-muted-foreground">Total Clicks</div>
              <div className="mt-1 text-2xl font-bold">
                {overallStats.total_visits}
              </div>
            </div>
            <div className="rounded-lg border border-border p-4">
              <div className="text-sm text-muted-foreground">Unique Clicks</div>
              <div className="mt-1 text-2xl font-bold">
                {overallStats.unique_visits}
              </div>
            </div>
            <div className="rounded-lg border border-border p-4">
              <div className="text-sm text-muted-foreground">
                Avg. Clicks/Day
              </div>
              <div className="mt-1 text-2xl font-bold">
                {averageClicks().toFixed(2)}
              </div>
            </div>
            <div className="rounded-lg border border-border p-4">
              <div className="text-sm text-muted-foreground">
                Most Popular Referrer
              </div>
              <div className="mt-1 text-2xl font-bold">
                {topReferrer !== null ? topReferrer : 'None'}
              </div>
            </div>
          </div>
        )}

        <div className="w-full">
          <div className="rounded-lg border border-border">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3">
              <h3 className="m-0 text-base font-semibold">Statistics</h3>
              <div className="flex max-w-full items-center gap-2 overflow-x-auto">
                <ButtonGroup className="shrink-0">
                  <Select
                    value={statsKey}
                    onValueChange={(value: StatChart) => {
                      setStatsKey(value);
                    }}
                  >
                    <SelectTrigger
                      aria-label="Statistic to chart"
                      className="w-28 bg-background"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem
                        id="stats-chart-visits"
                        value={StatChart.Visits}
                      >
                        Visits
                      </SelectItem>
                      <SelectItem
                        id="stats-chart-location"
                        value={StatChart.GeoIP}
                      >
                        Location
                      </SelectItem>
                      <SelectItem
                        id="stats-chart-browser"
                        value={StatChart.Browser}
                      >
                        Browser
                      </SelectItem>
                      <SelectItem
                        id="stats-chart-platform"
                        value={StatChart.Platform}
                      >
                        Platform
                      </SelectItem>
                      <SelectItem
                        id="stats-chart-referral"
                        value={StatChart.Referral}
                      >
                        Referral
                      </SelectItem>
                    </SelectContent>
                  </Select>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="outline"
                        disabled={isExporting}
                        onClick={exportStats}
                      >
                        {isExporting ? (
                          <Loader2Icon className="animate-spin" />
                        ) : (
                          <CloudDownloadIcon />
                        )}
                        Export
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent>Export this tab as a CSV</TooltipContent>
                  </Tooltip>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button
                        variant="outline"
                        size="icon"
                        aria-label="More export options"
                      >
                        <ChevronDownIcon />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onClick={exportAllStats}>
                        <CloudDownloadIcon className="mr-2 h-4 w-4" />
                        All statistics
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </ButtonGroup>
              </div>
            </div>
            <div className="p-4">{statTabs[statsKey]}</div>
          </div>
        </div>
      </div>

      {linkInfo && (
        <>
          <EditLinkDrawer
            key={id}
            visible={editModalVisible}
            userPrivileges={userPrivileges}
            netid={netid}
            linkInfo={linkInfo}
            onRestored={() => {
              queryClient.setQueryData<Link>(['link', id], (link) =>
                link
                  ? { ...link, expiration_time: null, is_expired: false }
                  : link,
              );
              void invalidateLink();
              void queryClient.invalidateQueries({ queryKey: ['links'] });
              void queryClient.invalidateQueries({
                queryKey: ['organization-links'],
              });
            }}
            onOk={async (values) => {
              await doEditLink(values);
              setEditModalVisible(false);
            }}
            onCancel={() => {
              setEditModalVisible(false);
            }}
          />

          <CollaboratorModal
            visible={collabModalVisible}
            canCreate={
              userPrivileges.has('admin') || userPrivileges.has('facstaff')
            }
            multipleMasters
            _id={netid}
            canAssignMasterRole={linkInfo.may_transfer === true}
            roles={[
              { label: 'Owner', value: 'owner' },
              { label: 'Editor', value: 'editor' },
              { label: 'Viewer', value: 'viewer' },
            ]}
            people={entities}
            onAddEntity={onAddEntity}
            onChangeEntity={onChangeEntity}
            onRemoveEntity={onRemoveEntity}
            onOk={() => {
              setCollabModalVisible(false);
            }}
            onCancel={() => {
              setCollabModalVisible(false);
            }}
          />

          <AlertDialog
            open={pendingOwner !== null && requestOwnership == false}
            onOpenChange={(open) => {
              if (!open && !transferLoading) {
                setPendingOwner(null);
              }
            }}
          >
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Transfer ownership?</AlertDialogTitle>
                <AlertDialogDescription>
                  This will transfer ownership of the link to{' '}
                  {pendingOwner?._id}. You may lose access to this link.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={transferLoading}>
                  Cancel
                </AlertDialogCancel>
                <AlertDialogAction
                  className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                  disabled={transferLoading}
                  onClick={confirmOwnershipTransfer}
                >
                  {transferLoading ? 'Transferring...' : 'Yes, transfer'}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>

          <AlertDialog
            open={pendingOwner !== null && requestOwnership == true}
            onOpenChange={(open) => {
              if (!open && !transferLoading) {
                setPendingOwner(null);
              }
            }}
          >
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Request ownership?</AlertDialogTitle>
                <AlertDialogDescription>
                  This will request for you to be added as an owner of the link.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogDescription>
                <Field>
                  <FieldLabel htmlFor="explain">
                    Please explain why you need to be added as an owner to this
                    link
                  </FieldLabel>
                  <Textarea
                    id="explain"
                    placeholder="Enter your message here"
                    onChange={(e) => setRequestReason(e.target.value)}
                    value={requestReason}
                  />
                </Field>
              </AlertDialogDescription>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={requestLoading}>
                  Cancel
                </AlertDialogCancel>
                <AlertDialogAction
                  className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                  disabled={requestLoading}
                  onClick={confirmOwnershipRequest}
                >
                  {requestLoading ? 'Requesting...' : 'Yes, request ownership'}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </>
      )}
    </TooltipProvider>
  );
}
