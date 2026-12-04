import { Loader2Icon } from 'lucide-react';

export function RouteFallback() {
  return (
    <div
      role="status"
      className="flex min-h-[50vh] items-center justify-center"
    >
      <span className="sr-only">Loading page</span>
      <Loader2Icon
        className="size-6 animate-spin text-muted-foreground motion-reduce:animate-none"
        aria-hidden="true"
      />
    </div>
  );
}
