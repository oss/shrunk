import { useEffect, useId, useRef, useState } from 'react';
import { CirclePlusIcon, PlusCircleIcon } from 'lucide-react';
import { toast } from 'sonner';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getValidAccessTokenPermissions } from '@/Features/AccessTokens/Api';
import AccessTokenCard from '@/Features/AccessTokens/AccessTokenCard';
import { Alert, AlertDescription, AlertTitle } from '@/Shared/ui/alert';
import { Button } from '@/Shared/ui/button';
import { Checkbox } from '@/Shared/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/Shared/ui/dialog';
import { Input } from '@/Shared/ui/input';
import { Label } from '@/Shared/ui/label';
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from '@/Shared/ui/sheet';
import { Textarea } from '@/Shared/ui/textarea';
import { AccessTokenData } from '@/Features/AccessTokens/Types';

interface TokenInput {
  title: string;
  description: string;
  permissions: string[];
}

interface Props {
  heading: string;
  headingLevel?: 1 | 2;
  tokenLabel: string;
  queryKey: unknown[];
  loadTokens: () => Promise<AccessTokenData[]>;
  generateToken: (input: TokenInput) => Promise<string>;
}

export default function AccessTokenManager({
  heading,
  headingLevel = 1,
  tokenLabel,
  queryKey,
  loadTokens,
  generateToken,
}: Props) {
  const titleId = useId();
  const descriptionId = useId();
  const queryClient = useQueryClient();
  const opener = useRef<HTMLButtonElement>(null);
  const titleField = useRef<HTMLInputElement>(null);
  const descriptionField = useRef<HTMLTextAreaElement>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [generatorOpen, setGeneratorOpen] = useState(false);
  const [newToken, setNewToken] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [permissions, setPermissions] = useState<string[]>([]);

  const tokensQuery = useQuery({ queryKey, queryFn: loadTokens });
  const permissionsQuery = useQuery({
    queryKey: ['access-token-permissions'],
    queryFn: getValidAccessTokenPermissions,
  });

  useEffect(() => {
    if (tokensQuery.isError || permissionsQuery.isError) {
      toast.error(`Failed to load ${tokenLabel.toLowerCase()}s`);
    }
  }, [tokensQuery.isError, permissionsQuery.isError, tokenLabel]);

  const generateMutation = useMutation({
    mutationFn: generateToken,
    onSuccess: (token) => {
      setNewToken(token);
      setTitle('');
      setDescription('');
      setPermissions([]);
      setGeneratorOpen(false);
      queryClient.invalidateQueries({ queryKey });
    },
    onError: () =>
      toast.error(`Failed to generate ${tokenLabel.toLowerCase()}`),
  });

  const onGenerate = () => {
    if (!title.trim() || !description.trim()) {
      setShowErrors(true);
      const firstInvalidField = !title.trim() ? titleField : descriptionField;
      firstInvalidField.current?.focus();
      return;
    }

    generateMutation.mutate({ title, description, permissions });
  };

  const copyToken = async () => {
    if (!newToken) return;
    try {
      await navigator.clipboard.writeText(newToken);
      toast.success(`${tokenLabel} copied to clipboard`);
      setNewToken(null);
    } catch {
      toast.error(`Failed to copy ${tokenLabel.toLowerCase()}`);
    }
  };

  const titleInvalid = showErrors && !title.trim();
  const descriptionInvalid = showErrors && !description.trim();
  const Heading = headingLevel === 1 ? 'h1' : 'h2';
  const tokens = tokensQuery.data ?? [];
  const validPermissions = permissionsQuery.data ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Heading
          className={
            headingLevel === 1 ? 'app-page-heading' : 'text-2xl font-bold'
          }
        >
          {heading}
        </Heading>
        <Button
          aria-label={`Generate ${tokenLabel.toLowerCase()}`}
          ref={opener}
          onClick={() => {
            setShowErrors(false);
            setGeneratorOpen(true);
          }}
        >
          <CirclePlusIcon />
          Generate
        </Button>
      </div>

      <div className="space-y-3">
        {tokens.map((token) => (
          <AccessTokenCard key={token.id} accessTokenData={token} />
        ))}
        {tokens.length === 0 && (
          <p className="text-sm text-muted-foreground">No access tokens.</p>
        )}
      </div>

      <Sheet open={generatorOpen} onOpenChange={setGeneratorOpen}>
        <SheetContent
          className="w-full sm:max-w-[720px]"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (!newToken) opener.current?.focus();
          }}
        >
          <SheetHeader>
            <SheetTitle>{tokenLabel}</SheetTitle>
          </SheetHeader>
          <div className="mt-6 space-y-6">
            <Alert>
              <AlertTitle>Secure your data.</AlertTitle>
              <AlertDescription>
                Keep this token private. It is stored securely and cannot be
                retrieved through this website after it is created.
              </AlertDescription>
            </Alert>
            <div className="space-y-2">
              <Label htmlFor={titleId}>Title</Label>
              <Input
                id={titleId}
                ref={titleField}
                required
                aria-invalid={titleInvalid || undefined}
                aria-describedby={titleInvalid ? titleId + '-error' : undefined}
                placeholder="What is the name of your project?"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
              />
              {titleInvalid && (
                <p id={titleId + '-error'} className="text-sm text-destructive">
                  Enter a title.
                </p>
              )}
            </div>
            <div className="space-y-2">
              <Label htmlFor={descriptionId}>Description</Label>
              <Textarea
                id={descriptionId}
                ref={descriptionField}
                required
                aria-invalid={descriptionInvalid || undefined}
                aria-describedby={
                  descriptionInvalid ? descriptionId + '-error' : undefined
                }
                placeholder="What are you using this token for?"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
              />
              {descriptionInvalid && (
                <p
                  id={descriptionId + '-error'}
                  className="text-sm text-destructive"
                >
                  Enter a description.
                </p>
              )}
            </div>
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Permissions</legend>
              <div className="grid gap-3">
                {validPermissions.map((permission) => (
                  <label
                    key={permission}
                    className="flex items-center gap-2 text-sm leading-none font-medium"
                  >
                    <Checkbox
                      aria-label={permission}
                      checked={permissions.includes(permission)}
                      onCheckedChange={(checked) =>
                        setPermissions((current) =>
                          checked
                            ? [...current, permission]
                            : current.filter((item) => item !== permission),
                        )
                      }
                    />
                    {permission}
                  </label>
                ))}
              </div>
            </fieldset>
            <Button onClick={onGenerate} className="w-full">
              <PlusCircleIcon />
              Generate
            </Button>
          </div>
        </SheetContent>
      </Sheet>

      <Dialog
        open={newToken !== null}
        onOpenChange={(open) => !open && setNewToken(null)}
      >
        <DialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            opener.current?.focus();
          }}
        >
          <DialogHeader>
            <DialogTitle>{tokenLabel} Generated</DialogTitle>
            <DialogDescription>
              Copy and store it securely. It cannot be retrieved again through
              this website.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button onClick={copyToken}>Copy to Clipboard</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
