import dayjs from 'dayjs';
import {
  CalendarIcon,
  CircleAlertIcon,
  SaveIcon,
  TrashIcon,
  XIcon,
} from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';
import { toast } from 'sonner';

import {
  deleteLink,
  isValidAlias,
  reverLinkExpirationDate,
} from '@/Features/Links/Api';
import { serverValidateLongUrl } from '@/Shared/Lib/ServerValidators';
import { useLongUrlValidation } from '@/Features/Links/useLongUrlValidation';

import { EditLinkValues, Link } from '@/Features/Links/Types';
import { Button } from '@/Shared/ui/button';
import { Calendar } from '@/Shared/ui/calendar';
import { Input } from '@/Shared/ui/input';
import { Label } from '@/Shared/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/Shared/ui/popover';
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from '@/Shared/ui/sheet';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/Shared/ui/tooltip';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/Shared/ui/alert-dialog';

export interface Props {
  visible: boolean;
  userPrivileges: Set<string>;
  netid: string;
  linkInfo: Link;
  onOk: (values: EditLinkValues) => Promise<void>;
  onCancel: () => void;
  onRestored: () => void;
}

export const EditLinkDrawer: React.FC<Props> = ({
  visible,
  userPrivileges,
  netid,
  linkInfo,
  onOk,
  onCancel,
  onRestored,
}) => {
  const navigate = useNavigate();

  const mayEditOwner =
    (netid === linkInfo.owner._id || userPrivileges.has('admin')) &&
    linkInfo.owner.type !== 'org';

  const isTrackingPixelLink = linkInfo.is_tracking_pixel_link;

  const existingExpiry = linkInfo.expiration_time
    ? dayjs(linkInfo.expiration_time)
    : null;

  const [title, setTitle] = useState(linkInfo.title || '');
  const [longUrl, setLongUrl] = useState(linkInfo.long_url || '');
  const [alias, setAlias] = useState(linkInfo.alias || '');
  const [ownerInput, setOwnerInput] = useState(linkInfo.owner._id || '');
  const [expirationDate, setExpirationDate] = useState<Date | undefined>(
    existingExpiry ? existingExpiry.toDate() : undefined,
  );
  const [expirationTime, setExpirationTime] = useState(
    existingExpiry ? existingExpiry.format('HH:mm') : '',
  );
  const longUrlValidation = useLongUrlValidation(
    longUrl,
    visible && !isTrackingPixelLink,
    linkInfo.long_url,
  );
  const [showOwnerConfirm, setShowOwnerConfirm] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isRestoring, setIsRestoring] = useState(false);
  const isPending = isSaving || isRestoring;

  const currDate = new Date();
  const isExpired =
    linkInfo.expiration_time !== null &&
    new Date(linkInfo.expiration_time) < new Date(currDate.toISOString());
  const isDeleted = linkInfo.deleted;

  const [isRestorable, setIsRestorable] = useState(false);
  useEffect(() => {
    isValidAlias(linkInfo.alias).then((value: boolean) => {
      setIsRestorable(value);
    });
  }, [linkInfo.alias]);

  const handleDelete = async () => {
    try {
      await deleteLink(linkInfo._id);
      toast.success('Link deleted successfully');
      navigate('/app/dash');
    } catch {
      toast.error('Failed to delete link');
    }
  };

  const handleRevert = async () => {
    setIsRestoring(true);
    try {
      await reverLinkExpirationDate(linkInfo._id);
      setExpirationDate(undefined);
      setExpirationTime('');
      onRestored();
      toast.success('Link restored successfully');
    } catch {
      toast.error('Failed to restore link');
    } finally {
      setIsRestoring(false);
    }
  };

  const handleSubmit = async () => {
    if (!alias.trim()) {
      toast.error('Please input an alias.');
      return;
    }
    if (alias.trim().length < 5) {
      toast.error('Aliases may be no shorter than 5 characters.');
      return;
    }

    let expirationValue: dayjs.Dayjs | null = null;
    if (expirationDate) {
      expirationValue = dayjs(
        `${dayjs(expirationDate).format('YYYY-MM-DD')}T${expirationTime || '00:00'}`,
      );
    }

    const values: EditLinkValues = {
      title,
      long_url: isTrackingPixelLink ? linkInfo.long_url : longUrl,
      expiration_time: expirationValue,
      owner: {
        _id: ownerInput,
        type: 'netid',
      },
      alias,
    };

    if (!isTrackingPixelLink && !values.long_url) {
      toast.error('Please input a long URL.');
      return;
    }

    setIsSaving(true);
    try {
      if (!isTrackingPixelLink) {
        try {
          await serverValidateLongUrl(values.long_url);
        } catch {
          toast.error('Invalid URL');
          return;
        }
      }
      await onOk(values);
    } catch {
      // The caller reports the request failure; keep the drawer open.
    } finally {
      setIsSaving(false);
    }
  };

  const onSave = () => {
    if (ownerInput !== linkInfo.owner._id) {
      setShowOwnerConfirm(true);
    } else {
      handleSubmit();
    }
  };

  const originalOwnerLabel =
    linkInfo.owner.type === 'org'
      ? linkInfo.owner.org_name
      : linkInfo.owner._id;

  return (
    <TooltipProvider>
      <Sheet
        open={visible}
        onOpenChange={(open) => {
          if (!open && !isPending) {
            onCancel();
          }
        }}
      >
        <SheetContent
          className="w-full overflow-y-auto overscroll-contain sm:max-w-[720px]"
          showCloseButton={false}
        >
          <SheetHeader className="flex-row flex-wrap items-start justify-between gap-3 space-y-0 text-left">
            <div className="flex min-w-0 items-center gap-2">
              <SheetClose
                disabled={isPending}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-sm opacity-70 transition-opacity hover:opacity-100 focus:outline-none disabled:pointer-events-none data-[state=open]:bg-secondary"
              >
                <XIcon className="h-4 w-4" />
                <span className="sr-only">Close</span>
              </SheetClose>
              <SheetTitle className="min-w-0">Edit link</SheetTitle>
            </div>
            <div className="flex shrink-0 flex-wrap justify-end gap-2">
              {isExpired && !isRestorable && (
                <Button onClick={handleRevert} disabled={isPending}>
                  {isRestoring ? 'Restoring…' : 'Restore'}
                </Button>
              )}
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button
                    variant="outline"
                    className="text-destructive hover:text-destructive"
                    disabled={isDeleted || isExpired || isPending}
                  >
                    <TrashIcon />
                    Delete
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>Delete this link?</AlertDialogTitle>
                    <AlertDialogDescription>
                      Deleting {linkInfo.alias} cannot be undone.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>Cancel</AlertDialogCancel>
                    <AlertDialogAction
                      className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                      onClick={handleDelete}
                    >
                      Delete
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
              <Button
                onClick={onSave}
                disabled={
                  isPending ||
                  (!isTrackingPixelLink &&
                    (longUrlValidation.status === 'validating' ||
                      longUrlValidation.status === 'invalid'))
                }
              >
                <SaveIcon />
                {isSaving ? 'Saving…' : 'Save'}
              </Button>
            </div>
          </SheetHeader>
          <div className="mt-6 space-y-6">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="grid gap-2">
                <Label htmlFor="edit-title">Title</Label>
                <Input
                  id="edit-title"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="grid gap-2">
                <Label htmlFor="edit-alias">Alias</Label>
                <Input
                  id="edit-alias"
                  value={alias}
                  onChange={(e) => setAlias(e.target.value)}
                  disabled={
                    isTrackingPixelLink ||
                    (!userPrivileges.has('admin') &&
                      !userPrivileges.has('power_user'))
                  }
                />
              </div>
            </div>

            {!isTrackingPixelLink && (
              <div className="grid gap-2">
                <Label htmlFor="edit-url">Long URL</Label>
                <Input
                  id="edit-url"
                  value={longUrl}
                  aria-invalid={longUrlValidation.status === 'invalid'}
                  aria-describedby="edit-url-validation"
                  className={
                    longUrlValidation.status === 'invalid'
                      ? 'border-destructive focus-visible:ring-destructive'
                      : undefined
                  }
                  onChange={(e) => setLongUrl(e.target.value)}
                />
                <div id="edit-url-validation" aria-live="polite">
                  {longUrlValidation.status === 'validating' && (
                    <p className="text-sm text-muted-foreground">
                      Checking URL...
                    </p>
                  )}
                  {longUrlValidation.status === 'invalid' && (
                    <p className="text-sm text-destructive">
                      {longUrlValidation.message}
                    </p>
                  )}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="grid gap-2">
                <Label htmlFor="edit-owner">Owner</Label>
                {mayEditOwner ? (
                  <Input
                    id="edit-owner"
                    placeholder="NetID"
                    value={ownerInput}
                    onChange={(e) => setOwnerInput(e.target.value)}
                  />
                ) : (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Input
                        id="edit-owner"
                        placeholder="NetID"
                        value={originalOwnerLabel}
                        disabled
                      />
                    </TooltipTrigger>
                    <TooltipContent>
                      This link is owned by an organization, please go to the
                      organization&rsquo;s dashboard to edit it.
                    </TooltipContent>
                  </Tooltip>
                )}
              </div>
              {!isTrackingPixelLink && (
                <div className="grid gap-2">
                  <Label htmlFor="edit-expiration">Expiration time</Label>
                  <div className="flex flex-wrap gap-2">
                    <Popover>
                      <PopoverTrigger asChild>
                        <Button
                          id="edit-expiration"
                          disabled={isPending}
                          type="button"
                          variant="outline"
                          className="h-9 flex-1 justify-start px-3 text-left text-sm font-normal"
                        >
                          <CalendarIcon className="size-4 shrink-0" />
                          <span
                            className={
                              expirationDate ? '' : 'text-muted-foreground'
                            }
                          >
                            {expirationDate
                              ? dayjs(expirationDate).format('YYYY-MM-DD')
                              : 'Pick a date'}
                          </span>
                        </Button>
                      </PopoverTrigger>
                      <PopoverContent align="start" className="w-auto p-0">
                        <Calendar
                          mode="single"
                          selected={expirationDate}
                          onSelect={setExpirationDate}
                          defaultMonth={expirationDate}
                          disabled={(date: Date) => {
                            const today = new Date();
                            today.setHours(0, 0, 0, 0);
                            return date < today;
                          }}
                        />
                      </PopoverContent>
                    </Popover>
                    <Input
                      aria-label="Expiration time"
                      type="time"
                      value={expirationTime}
                      onChange={(e) => setExpirationTime(e.target.value)}
                      disabled={isPending || !expirationDate}
                      className="h-9 w-28 px-3 text-sm"
                    />
                    {expirationDate && (
                      <Button
                        type="button"
                        size="icon"
                        variant="outline"
                        aria-label="Clear expiration"
                        disabled={isPending}
                        className="h-9 w-9 shrink-0 px-0"
                        onClick={() => {
                          setExpirationDate(undefined);
                          setExpirationTime('');
                        }}
                      >
                        <XIcon className="size-4" />
                      </Button>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>

          <AlertDialog
            open={showOwnerConfirm}
            onOpenChange={setShowOwnerConfirm}
          >
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Link owner modification</AlertDialogTitle>
                <AlertDialogDescription>
                  <CircleAlertIcon className="mr-2 inline h-4 w-4" />
                  You are about to modify the link owner. Do you wish to
                  proceed?
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel onClick={() => setShowOwnerConfirm(false)}>
                  Cancel
                </AlertDialogCancel>
                <AlertDialogAction
                  onClick={() => {
                    setShowOwnerConfirm(false);
                    handleSubmit();
                  }}
                >
                  Yes
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </SheetContent>
      </Sheet>
    </TooltipProvider>
  );
};
