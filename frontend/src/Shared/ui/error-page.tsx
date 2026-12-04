import { Link } from 'react-router';
import { PageShell } from '@/Shared/ui/page-shell';
import { Button } from '@/Shared/ui/button';

interface IErrorPage {
  title: string;
  description: string;
  action?: { to: string; label: string };
  onRetry?: () => void;
}

export default function ErrorPage({
  title,
  description,
  action,
  onRetry,
}: IErrorPage) {
  return (
    <PageShell className="flex min-h-[45vh] max-w-3xl flex-col items-center justify-center text-center">
      <h1 className="m-0 text-4xl font-bold tracking-tighter text-balance sm:text-6xl">
        {title}
      </h1>
      <p className="mt-4 text-pretty text-muted-foreground">{description}</p>
      {action && (
        <Button asChild className="mt-6">
          <Link to={action.to}>{action.label}</Link>
        </Button>
      )}
      {onRetry ? (
        <Button className="mt-6" onClick={onRetry}>
          Try again
        </Button>
      ) : null}
    </PageShell>
  );
}
