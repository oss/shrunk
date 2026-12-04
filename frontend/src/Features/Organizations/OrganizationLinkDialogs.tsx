import BulkTransferModal from '@/Features/Links/BulkTransferModal';
import { LinkSharedWith } from '@/Features/Links/Types';
import { OrganizationLink } from '@/Features/Organizations/Types';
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
import { type RefObject, useState } from 'react';

interface Props {
  transferLink: OrganizationLink | null;
  deleteLink: OrganizationLink | null;
  deleteTrigger: RefObject<HTMLButtonElement | null>;
  onCloseTransfer: () => void;
  onCloseDelete: () => void;
  onTransfer: (owner: LinkSharedWith) => Promise<void>;
  onDelete: () => Promise<void>;
}

export default function OrganizationLinkDialogs({
  transferLink,
  deleteLink,
  deleteTrigger,
  onCloseTransfer,
  onCloseDelete,
  onTransfer,
  onDelete,
}: Props) {
  const [deletePending, setDeletePending] = useState(false);
  const [deleteError, setDeleteError] = useState(false);

  const handleDelete = async () => {
    setDeletePending(true);
    setDeleteError(false);
    try {
      await onDelete();
    } catch {
      setDeleteError(true);
    } finally {
      setDeletePending(false);
    }
  };

  return (
    <>
      <BulkTransferModal
        visible={transferLink !== null}
        selectedCount={1}
        allowOrganizations={false}
        onCancel={onCloseTransfer}
        onOk={onTransfer}
      />
      <AlertDialog
        open={deleteLink !== null}
        onOpenChange={(open) => {
          if (!open && !deletePending) {
            setDeleteError(false);
            onCloseDelete();
          }
        }}
      >
        <AlertDialogContent
          onCloseAutoFocus={(event) => {
            if (
              deleteTrigger.current?.isConnected &&
              !deleteTrigger.current.disabled
            ) {
              event.preventDefault();
              deleteTrigger.current.focus();
            }
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle className="wrap-anywhere">
              {deleteLink?.title
                ? `Delete ${deleteLink.title}?`
                : 'Delete link?'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {deleteError ? (
            <p role="alert" className="text-sm text-destructive">
              Unable to delete link.
            </p>
          ) : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deletePending}>
              Cancel
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={deletePending}
              onClick={(event) => {
                event.preventDefault();
                void handleDelete();
              }}
            >
              {deletePending ? 'Deleting…' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
