import { useRef } from 'react';
import {
  Copy,
  EditIcon,
  EyeIcon,
  EllipsisIcon,
  type LucideIcon,
  QrCodeIcon,
  Trash2Icon,
  UserPlusIcon,
  UsersIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { OrganizationLink } from '@/Features/Organizations/Types';
import { getLinkFromAlias } from '@/Shared/Lib/Utils';
import { Button } from '@/Shared/ui/button';
import { Checkbox } from '@/Shared/ui/checkbox';
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
} from '@/Shared/ui/dropdown-menu';
import { TableCell, TableRow } from '@/Shared/ui/table';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/Shared/ui/tooltip';

interface Props {
  link: OrganizationLink;
  orgId: string;
  isAdmin?: boolean;
  selected: boolean;
  onSelect: (selected: boolean) => void;
  onTransfer: () => void;
  onDelete: (trigger: HTMLButtonElement) => void;
}

type RowAction = {
  label: string;
  description: string;
  icon: LucideIcon;
  disabled?: boolean;
} & ({ href: string } | { run: (trigger: HTMLButtonElement) => void });

export default function OrganizationLinkRow({
  link,
  orgId,
  isAdmin,
  selected,
  onSelect,
  onTransfer,
  onDelete,
}: Props) {
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const detailsUrl = `/app/links/${link._id}`;
  const actions: RowAction[] = [
    {
      label: `View ${link.title}`,
      description: 'View link details',
      href: detailsUrl,
      icon: EyeIcon,
    },
  ];
  if (!link.deleted) {
    actions.push(
      {
        label: `Copy ${link.title}`,
        description: 'Copy link',
        icon: Copy,
        run: async () => {
          try {
            await navigator.clipboard.writeText(
              getLinkFromAlias(link.alias, link.is_tracking_pixel_link),
            );
            toast.success('Link copied to clipboard');
          } catch {
            toast.error('Could not copy link');
          }
        },
      },
      {
        label: `Open QR code for ${link.title}`,
        description: 'Access QR code',
        href: `${detailsUrl}?mode=qrcode`,
        icon: QrCodeIcon,
      },
    );
  }
  if (link.canEdit) {
    actions.push(
      {
        label: `Edit ${link.title}`,
        description: 'Edit link',
        href: `${detailsUrl}?mode=edit`,
        icon: EditIcon,
      },
      {
        label: `Share ${link.title}`,
        description: 'Share link permissions',
        href: `${detailsUrl}?mode=collaborate`,
        icon: UsersIcon,
      },
    );
  }
  const ownsLink = link.owner._id === orgId;
  if (isAdmin && ownsLink && !link.deleted) {
    actions.push({
      label: `Transfer ${link.title}`,
      description: 'Transfer ownership',
      icon: UserPlusIcon,
      run: onTransfer,
    });
  }
  if (isAdmin) {
    actions.push({
      label: `Delete ${link.title}`,
      description: link.deleted
        ? 'Link is deleted'
        : !ownsLink
          ? 'Only the owning organization can delete this link'
          : 'Delete link',
      icon: Trash2Icon,
      run: onDelete,
      disabled: !ownsLink || link.deleted,
    });
  }
  return (
    <TableRow>
      <TableCell>
        <Checkbox
          aria-label={`Select ${link.title}`}
          checked={selected}
          onCheckedChange={(value) => onSelect(value === true)}
        />
      </TableCell>
      <TableCell className="max-w-64 font-semibold wrap-anywhere">
        {link.title}
      </TableCell>
      <TableCell>{link.alias}</TableCell>
      <TableCell>{link.owner.org_name}</TableCell>
      <TableCell className="capitalize">{link.role}</TableCell>
      <TableCell>{link.deleted ? 'Yes' : 'No'}</TableCell>
      <TableCell className="sticky right-0 bg-card text-right sm:static sm:bg-transparent">
        <div className="hidden justify-end sm:flex">
          {actions.map((action) => (
            <Tooltip key={action.label}>
              <TooltipTrigger asChild>
                {'href' in action ? (
                  <Button variant="ghost" size="icon" asChild>
                    <a
                      aria-label={action.label}
                      href={action.href}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <action.icon className="text-black dark:text-white" />
                    </a>
                  </Button>
                ) : (
                  <span className="inline-flex">
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={action.label}
                      disabled={action.disabled}
                      onClick={(event) => action.run(event.currentTarget)}
                    >
                      <action.icon className="text-black dark:text-white" />
                    </Button>
                  </span>
                )}
              </TooltipTrigger>
              <TooltipContent className="bg-black text-white dark:bg-white dark:text-black">
                {action.description}
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
        <div className="sm:hidden">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                size="icon"
                variant="ghost"
                aria-label={`Actions for ${link.title}`}
                ref={menuTrigger}
              >
                <EllipsisIcon />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="max-w-[calc(100vw-1rem)]"
            >
              <DropdownMenuLabel className="wrap-anywhere">
                {link.title}
              </DropdownMenuLabel>
              {actions.map((action) =>
                'href' in action ? (
                  <DropdownMenuItem key={action.label} asChild>
                    <a href={action.href} target="_blank" rel="noreferrer">
                      <action.icon />
                      {action.description}
                    </a>
                  </DropdownMenuItem>
                ) : (
                  <DropdownMenuItem
                    key={action.label}
                    disabled={action.disabled}
                    onSelect={() => {
                      if (menuTrigger.current) action.run(menuTrigger.current);
                    }}
                  >
                    <action.icon />
                    {action.description}
                  </DropdownMenuItem>
                ),
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </TableCell>
    </TableRow>
  );
}
