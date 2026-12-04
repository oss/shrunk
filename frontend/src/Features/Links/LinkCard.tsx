import dayjs from 'dayjs';
import { CopyIcon, EditIcon, EyeIcon } from 'lucide-react';
import { Link as RouterLink } from 'react-router';

import { Link } from '@/Features/Links/Types';
import { getRedirectFromAlias } from '@/Shared/Lib/Utils';
import { Button } from '@/Shared/ui/button';
import { Checkbox } from '@/Shared/ui/checkbox';
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/Shared/ui/card';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/Shared/ui/tooltip';
import { Separator } from '@/Shared/ui/separator';
import { toast } from 'sonner';

interface LinkCardProps {
  linkInfo: Link;
  checked?: boolean;
  onCheckedChange?: (link: Link, checked: boolean) => void;
}

export default function LinkCard({
  linkInfo,
  checked = false,
  onCheckedChange,
}: LinkCardProps) {
  const onCopyOriginalLink = () => {
    navigator.clipboard.writeText(linkInfo.long_url);
    toast('Copied to clipboard!');
  };

  const onCopyAlias = () => {
    navigator.clipboard.writeText(
      getRedirectFromAlias(linkInfo.alias, linkInfo.is_tracking_pixel_link),
    );
    toast('Copied to clipboard!');
  };

  const ownerLabel =
    linkInfo.owner.type === 'netid' ? (
      linkInfo.owner._id
    ) : (
      <RouterLink to={`/app/orgs/${linkInfo.owner._id}`}>
        {linkInfo.owner.org_name}
      </RouterLink>
    );

  const descriptionRows = [
    { label: 'Owner', value: ownerLabel },
    { label: 'Unique Visits', value: linkInfo.unique_visits },
    { label: 'Total Visits', value: linkInfo.visits },
    {
      label: 'Date Created',
      value: dayjs(linkInfo.created_time).format('MMM D, YYYY - h:mm A'),
    },
    {
      label: 'Date Expires',
      value:
        linkInfo.expiration_time === null
          ? 'N/A'
          : dayjs(linkInfo.expiration_time).format('MMM D, YYYY - h:mm A'),
    },
  ];

  return (
    <Card className="shrink-0 overflow-hidden rounded-md border-border bg-card shadow-none">
      <CardHeader className="flex-row items-center justify-between gap-2 space-y-0 px-4 py-3 sm:px-5">
        <div className="flex min-w-0 items-center gap-3">
          {onCheckedChange ? (
            <Checkbox
              aria-label={`Select ${linkInfo.title}`}
              checked={checked}
              onCheckedChange={(value) => {
                onCheckedChange(linkInfo, value === true);
              }}
              className="shrink-0 cursor-pointer"
            />
          ) : null}
          <CardTitle
            title={linkInfo.title}
            className="line-clamp-2 leading-snug wrap-anywhere text-foreground"
          >
            {linkInfo.title}
          </CardTitle>
        </div>
        <TooltipProvider>
          <div className="flex shrink-0 gap-1">
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="text-muted-foreground hover:text-foreground"
                  asChild
                >
                  <a
                    aria-label={`Edit ${linkInfo.title}`}
                    href={`/app/links/${linkInfo._id}?mode=edit`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <EditIcon />
                  </a>
                </Button>
              </TooltipTrigger>
              <TooltipContent className="bg-black text-white dark:bg-white dark:text-black">
                Edit link
              </TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="text-muted-foreground hover:text-foreground"
                  asChild
                >
                  <a
                    aria-label={`View ${linkInfo.title}`}
                    href={`/app/links/${linkInfo._id}`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <EyeIcon />
                  </a>
                </Button>
              </TooltipTrigger>
              <TooltipContent className="bg-black text-white dark:bg-white dark:text-black">
                View link
              </TooltipContent>
            </Tooltip>
          </div>
        </TooltipProvider>
      </CardHeader>
      <Separator />
      <CardContent className="px-4 py-4 sm:px-7 sm:py-6">
        <dl className="grid gap-2 sm:grid-cols-2 sm:gap-4 xl:grid-cols-3 xl:gap-x-8">
          {descriptionRows.map((row) => (
            <div key={row.label} className="flex min-w-0 gap-3">
              <dt className="min-w-0 text-base font-semibold text-muted-foreground xl:text-sm">
                {row.label}
              </dt>
              <dd className="min-w-0 flex-1 bg-card text-base wrap-anywhere text-card-foreground xl:text-sm">
                {row.value}
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
      <Separator />
      <CardFooter className="flex flex-col items-stretch gap-2 px-4 py-4 sm:px-7 sm:py-5 lg:flex-row lg:items-center lg:justify-between">
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="outline"
                className="max-w-full min-w-0 shrink cursor-pointer justify-start border-dashed border-border bg-transparent px-4 text-sm shadow-none hover:border-primary hover:bg-accent active:border-primary active:bg-transparent active:text-primary dark:bg-accent"
                onClick={onCopyAlias}
              >
                <CopyIcon data-icon="inline-start" />
                <span className="truncate">
                  {getRedirectFromAlias(
                    linkInfo.alias,
                    linkInfo.is_tracking_pixel_link,
                  )}
                </span>
              </Button>
            </TooltipTrigger>
            <TooltipContent className="bg-black text-white dark:bg-white dark:text-black">
              Copy short URL
            </TooltipContent>
          </Tooltip>
          {!linkInfo.is_tracking_pixel_link && (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="outline"
                  className="max-w-full min-w-0 shrink cursor-pointer justify-start border-dashed border-border bg-transparent px-4 text-sm shadow-none hover:border-primary hover:bg-accent active:border-primary active:bg-transparent active:text-primary dark:bg-accent"
                  onClick={onCopyOriginalLink}
                >
                  <CopyIcon />
                  <span className="truncate">{linkInfo.long_url}</span>
                </Button>
              </TooltipTrigger>
              <TooltipContent className="bg-black text-white dark:bg-white dark:text-black">
                Copy destination URL
              </TooltipContent>
            </Tooltip>
          )}
        </TooltipProvider>
      </CardFooter>
    </Card>
  );
}
