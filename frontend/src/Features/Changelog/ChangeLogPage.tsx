import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { getReleaseNotes } from '@/Features/Changelog/Api';
import { PageShell } from '@/Shared/ui/page-shell';
import {
  Note,
  Contributor,
  Release,
  ProductDisplay,
} from '@/Features/Changelog/Types';

function getNotesLength(data: Note[], product: ProductDisplay) {
  return product === 'everything'
    ? data.length
    : data.filter((obj) => obj.product === product).length;
}

function ContributorList({
  contributors,
  warning,
}: {
  contributors: Contributor[];
  warning: boolean;
}) {
  if (contributors.length === 0) return null;

  return (
    <span className={warning ? 'text-destructive!' : 'text-muted-foreground!'}>
      {' '}
      by{' '}
      {contributors.map((contributor, index) => (
        <span key={contributor.firstName + contributor.lastName}>
          {index > 0 ? ', ' : ''}
          <a
            className="underline!"
            href={contributor.href ? contributor.href : undefined}
            target="_blank"
            rel="noreferrer"
          >
            {contributor.firstName} {contributor.lastName}
          </a>
        </span>
      ))}
      .
    </span>
  );
}

const ReleaseSection = ({
  title,
  notes,
  product,
}: {
  title: string;
  notes: Note[];
  product: ProductDisplay;
}) => (
  <section className="mt-6 space-y-2">
    <h3 className="text-2xl font-semibold tracking-tight">{title}</h3>
    <ul className="list-disc space-y-1 pl-6">
      {notes
        .filter((note) => product === 'everything' || product === note.product)
        .map((note: Note) => {
          const warning = note.warning === true;

          return (
            <li key={note.text} className={warning ? 'text-destructive' : ''}>
              {note.text}
              <ContributorList
                contributors={note.contributors}
                warning={warning}
              />
            </li>
          );
        })}
    </ul>
  </section>
);

function normalizeReleases(result: Release[]): Release[] {
  return result.map((release) => ({
    ...release,
    categories: {
      features: release.categories.features.map((note) => ({
        ...note,
        product: note.product ?? 'website',
      })),
      improvements: release.categories.improvements.map((note) => ({
        ...note,
        product: note.product ?? 'website',
      })),
      fixes: release.categories.fixes.map((note) => ({
        ...note,
        product: note.product ?? 'website',
      })),
    },
  }));
}

export default function ChangeLogPage() {
  const [product, setProduct] = useState<ProductDisplay>('everything');

  const releaseNotesQuery = useQuery({
    queryKey: ['release-notes'],
    queryFn: async () => normalizeReleases(await getReleaseNotes()),
  });
  const releaseNotes = releaseNotesQuery.data ?? [];

  const onProductChange = (value: string) => {
    setProduct(value as ProductDisplay);
  };

  return (
    <PageShell className="space-y-6 px-0 py-0 pb-4 wrap-anywhere sm:px-6">
      <h1 className="app-page-heading">Release Notes</h1>
      <div
        role="group"
        aria-label="Filter releases by product"
        className="flex h-auto flex-wrap justify-start gap-1 rounded-lg bg-muted p-1"
      >
        {(
          [
            ['everything', 'Everything'],
            ['website', 'Website'],
            ['ms-office', 'Microsoft Office'],
            ['public-api', 'Developer API'],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            aria-label={label}
            aria-pressed={product === value}
            className="rounded-md px-3 py-1 text-sm font-medium text-foreground data-[active=true]:bg-background data-[active=true]:shadow"
            data-active={product === value}
            onClick={() => onProductChange(value)}
          >
            {label}
          </button>
        ))}
      </div>
      {releaseNotesQuery.isPending ? (
        <p role="status" className="text-muted-foreground">
          Loading releases…
        </p>
      ) : releaseNotesQuery.isError ? (
        <div className="flex items-center gap-3 text-destructive">
          <span>Unable to load releases.</span>
          <button
            type="button"
            className="underline"
            onClick={() => void releaseNotesQuery.refetch()}
          >
            Retry
          </button>
        </div>
      ) : null}
      <div className="space-y-10">
        {!releaseNotesQuery.isPending &&
          !releaseNotesQuery.isError &&
          releaseNotes.map((release: Release) => {
            const featuresCount = getNotesLength(
              release.categories.features,
              product,
            );
            const improvementsCount = getNotesLength(
              release.categories.improvements,
              product,
            );
            const fixesCount = getNotesLength(
              release.categories.fixes,
              product,
            );

            const hasNoNotes =
              featuresCount + improvementsCount + fixesCount === 0;

            if (hasNoNotes) {
              return null;
            }

            return (
              <article
                key={`${release.major}.${release.minor}.${release.patch}`}
                className="space-y-2"
              >
                <h2 className="text-2xl font-bold sm:text-3xl">
                  {release.major}.{release.minor}.{release.patch}
                </h2>
                <p className="text-muted-foreground">{release.description}</p>
                {featuresCount !== 0 && (
                  <ReleaseSection
                    title="New Features"
                    notes={release.categories.features}
                    product={product}
                  />
                )}
                {improvementsCount !== 0 && (
                  <ReleaseSection
                    title="Improvements"
                    notes={release.categories.improvements}
                    product={product}
                  />
                )}
                {fixesCount !== 0 && (
                  <ReleaseSection
                    title="Bug Fixes"
                    notes={release.categories.fixes}
                    product={product}
                  />
                )}
              </article>
            );
          })}
      </div>
    </PageShell>
  );
}
