import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { QRCodeSVG } from 'qrcode.react';
import { toast } from 'sonner';

import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '@/Shared/ui/accordion';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/Shared/ui/select';
import { cn } from '@/Shared/Lib/Utils';
import { useFeatureFlags } from '@/App/FeatureFlagsContext';
import { FeatureFlags } from '@/App/Types';
import { devLogin } from '@/App/Api';
import { useSession } from '@/App/useSession';

type LoginLink =
  | 'guest'
  | 'user'
  | 'facstaff'
  | 'powerUser'
  | 'admin'
  | 'default';

interface LoginType {
  loginMessage: string;
  devKind?: 'guest' | 'user' | 'facstaff' | 'power' | 'admin';
}

const loginTypes: Record<LoginLink, LoginType> = {
  user: { loginMessage: 'DEV_USER', devKind: 'user' },
  guest: { loginMessage: 'DEV_GUEST', devKind: 'guest' },
  facstaff: { loginMessage: 'DEV_FACSTAFF', devKind: 'facstaff' },
  powerUser: { loginMessage: 'DEV_POWER', devKind: 'power' },
  admin: { loginMessage: 'DEV_ADMIN', devKind: 'admin' },
  default: { loginMessage: 'PROD_SAML' },
};

const DEMO = {
  alias: 'go.rutgers.edu/library-hours',
  destination: 'https://www.libraries.rutgers.edu/visit-study/library-hours',
  title: 'Rutgers Libraries hours',
};
const DEMO_SHORT_URL = `https://${DEMO.alias}`;
const DEMO_QR_URL = `${DEMO_SHORT_URL}?source=qr`;
const SUPPORT = 'oss@oit.rutgers.edu';
const ENDINGS = [
  'commencement',
  'open-house',
  'cs-tutor',
  'blood-drive',
  'finaid-verify',
  'parking',
  'orientation',
  'career-fair',
  'library-hours',
  'move-in',
];
// Example chart data: flyers go up on day 10.
const DAYS = Array.from({ length: 28 }, (_, d) =>
  d < 9
    ? 6 + ((d * 7) % 5)
    : Math.round(120 * Math.exp(-(d - 9) / 6) + 16 + ((d * 11) % 9)),
);
const MAX_DAY = Math.max(...DAYS);

const EASE = 'ease-[cubic-bezier(.2,.7,0,1)]';
const YELLOW_FILL =
  'relative isolate overflow-hidden bg-ru-yellow text-black before:absolute before:inset-0 before:-z-10 before:bg-ru-yellow-light before:transition-transform before:duration-500';

const reducedMotion = () =>
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Fade and rise in once `on` is true. */
const rise = (on: boolean) =>
  cn(
    'transition-[opacity,transform] duration-700',
    EASE,
    on ? 'translate-y-0 opacity-100' : 'translate-y-6 opacity-0',
  );

function useInView<T extends Element>() {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(
    () => reducedMotion() || typeof IntersectionObserver === 'undefined',
  );
  useEffect(() => {
    if (inView || !ref.current) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setInView(true);
          io.disconnect();
        }
      },
      { rootMargin: '0px 0px -8% 0px' },
    );
    io.observe(ref.current);
    return () => io.disconnect();
  }, [inView]);
  return [ref, inView] as const;
}

function CountUp({ to, start }: { to: number; start: boolean }) {
  const [value, setValue] = useState(0);
  useEffect(() => {
    if (!start) return;
    const duration = reducedMotion() ? 0 : 1200;
    const t0 = performance.now();
    let frame = 0;
    const tick = (t: number) => {
      const p = duration ? Math.min(1, (t - t0) / duration) : 1;
      setValue(Math.round(to * (1 - (1 - p) ** 4)));
      if (p < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [to, start]);
  return <>{value.toLocaleString('en-US')}</>;
}

/** Hero choreography: headline, then the card builds a link step by step. */
function useHeroSequence(restoring: boolean) {
  const [step, setStep] = useState(restoring ? 5 : 0);
  const [typed, setTyped] = useState(restoring ? DEMO.alias.length : 0);
  useEffect(() => {
    if (restoring) return;
    const milestones = [120, 770, 1270, 2300, 2800];
    const start = performance.now();
    const skipAnimation = reducedMotion();
    const tick = (now: number) => {
      const elapsed = skipAnimation ? 2800 : now - start;
      const nextStep = milestones.filter((ms) => ms <= elapsed).length;
      const nextTyped = Math.floor((elapsed - milestones[2]) / 28);
      setStep(nextStep);
      setTyped(Math.min(DEMO.alias.length, Math.max(0, nextTyped)));
      if (nextStep < milestones.length) frame = requestAnimationFrame(tick);
    };
    let frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [restoring]);
  return { step, typed };
}

function QrBox({
  value,
  show,
  className,
}: {
  value: string;
  show: boolean;
  className?: string;
}) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'shrink-0 bg-white p-1.5 transition-opacity duration-500',
        show ? 'opacity-100' : 'opacity-0',
        className,
      )}
    >
      <QRCodeSVG value={value} level="M" marginSize={4} className="size-full" />
    </div>
  );
}

function HeroCard({ step, typed }: { step: number; typed: number }) {
  const [copyLabel, setCopyLabel] = useState('Copy');
  const { googleSafeBrowsing } = useFeatureFlags();
  const done = typed === DEMO.alias.length;

  return (
    <article
      className={cn(
        'relative w-full max-w-[560px] bg-background text-foreground shadow-[0_30px_60px_-30px_rgba(0,0,0,.6)]',
        rise(step >= 1),
        'delay-200',
      )}
    >
      <div className={cn('border-b px-5 py-4', rise(step >= 2))}>
        <div className="mb-1 flex flex-wrap justify-between gap-x-2 text-xs text-muted-foreground">
          <span>Original URL</span>
          <span>Example</span>
        </div>
        <div className="text-sm wrap-anywhere text-muted-foreground">
          {DEMO.destination}
        </div>
      </div>
      <div
        className={cn(
          'flex flex-col-reverse items-start gap-4 border-b px-5 py-4 sm:flex-row sm:items-center sm:justify-between',
          rise(step >= 3),
        )}
      >
        <div className="min-w-0">
          <div className="mb-1 text-xs text-muted-foreground">Short link</div>
          <div className="min-h-6 text-xl font-semibold wrap-anywhere text-primary dark:text-white dark:underline dark:decoration-primary dark:decoration-[3px] dark:underline-offset-[5px]">
            {DEMO.alias.slice(0, typed)}
            {!done && (
              <span className="ml-px inline-block h-[1em] w-0.5 animate-pulse bg-current align-[-2px]" />
            )}
          </div>
          <div className="mt-1 font-bold">{DEMO.title}</div>
          <button
            type="button"
            className="mt-2.5 border bg-background px-3 py-1 text-sm font-semibold hover:border-muted-foreground"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(DEMO_SHORT_URL);
                setCopyLabel('Copied');
              } catch {
                setCopyLabel('Copy failed');
              }
              setTimeout(() => setCopyLabel('Copy'), 1600);
            }}
          >
            {copyLabel}
          </button>
        </div>
        <QrBox value={DEMO_QR_URL} show={done} className="size-26 border" />
      </div>
      <dl className={cn('m-0 grid grid-cols-3', rise(step >= 4))}>
        {[
          ['Total Visits', 2318],
          ['Unique Visits', 1764],
        ].map(([label, n]) => (
          <div key={label} className="border-r px-3.5 py-3 sm:px-5">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="m-0 mt-0.5 text-2xl font-semibold tabular-nums sm:text-3xl">
              <CountUp to={n as number} start={step >= 4} />
            </dd>
          </div>
        ))}
        <div className="px-3.5 py-3 sm:px-5">
          <dt className="text-xs text-muted-foreground">Expires</dt>
          <dd className="m-0 pt-1.5 font-semibold">Apr 30, 2027</dd>
        </div>
      </dl>
      {googleSafeBrowsing && (
        <div
          className={cn(
            'flex items-center gap-2.5 border-t px-5 py-3 text-sm text-muted-foreground',
            rise(step >= 5),
          )}
        >
          <svg
            viewBox="0 0 20 20"
            aria-hidden="true"
            className="size-5 shrink-0"
          >
            <circle cx="10" cy="10" r="10" className="fill-ru-teal" />
            <path
              d="M5.5 10.5l3 3 6-6.5"
              className={cn(
                'fill-none stroke-white stroke-[2.4] transition-[stroke-dashoffset] delay-150 duration-700 [stroke-dasharray:16] [stroke-linecap:round] [stroke-linejoin:round]',
                step >= 5 ? '[stroke-dashoffset:0]' : '[stroke-dashoffset:16]',
              )}
            />
          </svg>
          Destination checked by Google Safe Browsing
        </div>
      )}
    </article>
  );
}

const tileBase = 'relative flex flex-col gap-2.5 p-6 lg:p-8';

function WhyGo() {
  const { googleSafeBrowsing } = useFeatureFlags();
  const [ref, inView] = useInView<HTMLDivElement>();
  const wipe = (delay = '') =>
    cn(
      'transition-[clip-path] duration-1000',
      EASE,
      delay,
      inView ? '[clip-path:inset(0)]' : '[clip-path:inset(0_100%_0_0)]',
    );

  return (
    <section aria-labelledby="whyTitle" className="py-14 md:py-24">
      <div className="mx-auto max-w-[1240px] px-5 md:px-8">
        <h2
          id="whyTitle"
          className="mb-8 font-serif text-3xl font-bold md:text-4xl"
        >
          What you can do with Go
        </h2>
        <div
          ref={ref}
          className="grid auto-rows-[minmax(230px,auto)] grid-cols-1 sm:grid-cols-2"
        >
          <div className={cn(tileBase, 'bg-black text-white', wipe())}>
            <h3 className="font-serif text-2xl font-bold">
              A QR code for every link
            </h3>
            <p className="m-0 text-white/90">
              Download a QR code for your flyer or slides.
            </p>
            <figure className="m-0 mt-auto">
              <QrBox
                value={DEMO_QR_URL}
                show={inView}
                className="size-32 delay-500"
              />
              <figcaption className="mt-2 text-sm text-white/90">
                {DEMO.title}
              </figcaption>
            </figure>
          </div>
          <div
            className={cn(tileBase, 'bg-primary text-white', wipe('delay-100'))}
          >
            <div className="flex flex-wrap items-baseline gap-x-3">
              <div className="min-w-[3ch] text-8xl leading-[.85] font-semibold tabular-nums">
                <CountUp to={412} start={inView} />
              </div>
              <span className="text-sm text-white/90">Example</span>
            </div>
            <div className="text-xl font-medium tracking-wide uppercase">
              visits via QR code
            </div>
            <p className="m-0 mt-auto text-white/90">
              See how many visits came through your QR code.
            </p>
          </div>

          <div className={cn(tileBase, 'bg-muted', wipe())}>
            <h3 className="font-serif text-2xl font-bold">
              Link visits over time
            </h3>
            <svg
              role="img"
              aria-label="Example: daily visits rise sharply after flyers go up, then taper off."
              viewBox={`0 0 ${DAYS.length} ${MAX_DAY}`}
              preserveAspectRatio="none"
              className="mt-auto h-30 w-full border-b-2 border-foreground"
            >
              {DAYS.map((v, d) => (
                <rect
                  key={d}
                  x={d + 0.1}
                  y={MAX_DAY - v}
                  width={0.8}
                  height={v}
                  className={cn(
                    'origin-bottom transition-transform delay-500 duration-1000 transform-fill',
                    EASE,
                    d < 9 ? 'fill-ru-gray' : 'fill-primary',
                    inView ? 'scale-y-100' : 'scale-y-0',
                  )}
                />
              ))}
            </svg>
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>Before flyers</span>
              <span>Example data</span>
              <span>After flyers</span>
            </div>
          </div>
          {googleSafeBrowsing && (
            <div
              className={cn(
                tileBase,
                'bg-ru-dark-red text-white',
                wipe('delay-100'),
              )}
            >
              <h3 className="font-serif text-2xl font-bold">
                Checked for phishing
              </h3>
              <p className="m-0 text-white/90">
                New links are checked against Google Safe Browsing. Flagged
                destinations wait for an administrator to review them.
              </p>
            </div>
          )}
          <div
            className={cn(
              tileBase,
              'border bg-background',
              googleSafeBrowsing && 'sm:col-span-2',
              wipe('delay-200'),
            )}
          >
            <h3 className="font-serif text-2xl font-bold">
              Manage links with your team
            </h3>
            <p className="m-0">
              You can transfer a link to a colleague when someone changes roles.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}

const faqs = [
  {
    q: 'Can I choose my link’s ending?',
    a: `Yes, with the power-user role, which is open to faculty and staff. Email ${SUPPORT} with your NetID to request it.`,
  },
  {
    q: 'Can students use Go?',
    a: 'Undergraduate student workers can, for links related to their job, once a faculty or staff member requests access for them.',
  },
  {
    q: 'Can my team share links?',
    a: 'Yes. Faculty and staff can create an organization, add members, and share individual links to it.',
  },
];

export default function Login() {
  const featureFlags: FeatureFlags = useFeatureFlags();
  const { refreshSession } = useSession();
  const navigate = useNavigate();
  const [savedY] = useState<number | undefined>(
    () => window.history.state?.landingScrollY,
  );
  const { step, typed } = useHeroSequence(typeof savedY === 'number');
  const [accessRef, accessInView] = useInView<HTMLDivElement>();
  const [faqRef, faqInView] = useInView<HTMLDivElement>();

  const [loginLink, setLoginLink] = useState<LoginLink>(() =>
    new URLSearchParams(window.location.search).get('pa11y') ===
    'smoke-login-admin'
      ? 'admin'
      : 'default',
  );
  const [isLoggingIn, setIsLoggingIn] = useState(false);

  useLayoutEffect(() => {
    if (typeof savedY === 'number') {
      const rememberPosition = () => {
        const entry = window.history.state;
        if (typeof entry?.landingScrollY === 'number') {
          window.history.replaceState(
            { ...entry, landingScrollY: window.scrollY },
            '',
          );
        }
      };
      // Let the browser finish following #access before restoring a saved position.
      let frame: number;
      const restore = () => {
        frame = requestAnimationFrame(() => {
          window.scrollTo({ top: savedY, behavior: 'instant' });
          document.addEventListener('scrollend', rememberPosition);
          window.addEventListener('pagehide', rememberPosition);
        });
      };
      if (document.readyState === 'complete') restore();
      else window.addEventListener('pageshow', restore, { once: true });
      return () => {
        cancelAnimationFrame(frame);
        window.removeEventListener('pageshow', restore);
        document.removeEventListener('scrollend', rememberPosition);
        window.removeEventListener('pagehide', rememberPosition);
      };
    }
    if (window.location.hash === '#access') {
      document.getElementById('access')?.scrollIntoView();
    }
  }, [savedY]);

  const signIn = async () => {
    const { devKind } = loginTypes[loginLink];
    if (!devKind) {
      // Intentional: CAS authentication leaves the SPA.
      window.location.href = '/login';
      return;
    }

    setIsLoggingIn(true);
    try {
      await devLogin(devKind);
      await refreshSession();
      navigate('/app/dash');
    } catch {
      toast.error('Unable to log in.');
    } finally {
      setIsLoggingIn(false);
    }
  };

  const optClass = cn(
    YELLOW_FILL,
    'group block min-h-23 px-4.5 py-4 text-left no-underline before:translate-y-full hover:before:translate-y-0',
  );
  const options = [
    {
      title: 'Faculty & staff',
      body: 'Sign in with your NetID.',
    },
    {
      title: 'Student workers',
      body: 'Ask a faculty or staff member to request access for your work.',
      href: `mailto:${SUPPORT}?subject=Go%20access%20for%20a%20student%20worker`,
    },
  ];

  return (
    <div className="text-[17px] leading-relaxed">
      <section className="grid min-h-[560px] grid-cols-1 bg-primary text-white lg:grid-cols-[minmax(320px,5fr)_minmax(0,7fr)]">
        <div className="flex flex-col justify-center px-6 py-10 md:px-14 md:py-20">
          <h1 className="m-0 font-serif text-4xl leading-[1.12] font-bold lg:text-[3.6rem]">
            {['Short links', 'with a Rutgers', 'address'].map((line, i) => (
              <span key={line} className="block overflow-hidden pb-[.06em]">
                <span
                  className={cn(
                    'block transition-transform duration-900',
                    EASE,
                    ['delay-0', 'delay-[90ms]', 'delay-[180ms]'][i],
                    step >= 1 ? 'translate-y-0' : 'translate-y-[105%]',
                  )}
                >
                  {line}
                </span>
              </span>
            ))}
          </h1>
          <p
            className={cn(
              'mt-5 mb-8 max-w-[30em] text-white/90',
              rise(step >= 1),
              'delay-300',
            )}
          >
            Shorten a URL for sharing, download a QR code, and see how many
            people visit your link.
          </p>
          <div
            className={cn('flex flex-wrap gap-3', rise(step >= 1), 'delay-500')}
          >
            {featureFlags.devLogins && (
              <Select
                value={loginLink}
                onValueChange={(value) => setLoginLink(value as LoginLink)}
              >
                <SelectTrigger
                  aria-label="Login type"
                  className="h-auto min-h-13.5 w-40 rounded-none border-2 border-white bg-transparent text-white"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {Object.entries(loginTypes).map(([key, value]) => (
                    <SelectItem
                      key={key}
                      value={key}
                      id={`pa11y-login-${value.loginMessage}`}
                      data-pa11y-login={value.loginMessage}
                    >
                      {value.loginMessage}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            <button
              id="pa11y-login-submit"
              type="button"
              disabled={isLoggingIn}
              onClick={signIn}
              className={cn(
                YELLOW_FILL,
                'group inline-flex min-h-13.5 items-center gap-3 border-2 border-transparent px-6.5 py-3 font-bold before:origin-left before:scale-x-0 hover:before:scale-x-100 focus-visible:before:scale-x-100 disabled:opacity-70',
              )}
            >
              {isLoggingIn
                ? 'Signing in…'
                : featureFlags.devLogins
                  ? 'Developer Login'
                  : 'Sign in with NetID'}
              <span
                aria-hidden="true"
                className="transition-transform duration-500 group-hover:translate-x-1"
              >
                →
              </span>
            </button>
            <a
              href="#access"
              className="relative isolate inline-flex min-h-13.5 items-center overflow-hidden border-2 border-white px-6.5 py-3 font-bold text-white no-underline before:absolute before:inset-0 before:-z-10 before:origin-left before:scale-x-0 before:bg-white before:transition-transform before:duration-500 hover:text-primary hover:before:scale-x-100"
            >
              Who can use Go
            </a>
          </div>
        </div>

        <div
          aria-label="Example of a link being created in Go"
          className="relative flex flex-col items-center justify-center gap-4 p-7 md:p-14"
        >
          <div
            className={cn(
              'absolute inset-0 origin-bottom bg-ru-dark-red transition-transform duration-1000',
              EASE,
              step >= 1 ? 'scale-y-100' : 'scale-y-0',
            )}
          />
          <HeroCard step={step} typed={typed} />
        </div>
      </section>

      <div
        aria-hidden="true"
        className="group overflow-hidden bg-black text-white"
      >
        <div className="flex w-max animate-ticker group-hover:[animation-play-state:paused]">
          {[...ENDINGS, ...ENDINGS].map((e, i) => (
            <span
              key={i}
              className="py-5.5 text-3xl font-medium whitespace-nowrap after:px-[.7em] after:text-neutral-600 after:content-['/'] md:text-4xl"
            >
              go.rutgers.edu/<i className="text-primary not-italic">{e}</i>
            </span>
          ))}
        </div>
      </div>

      <section
        id="access"
        aria-labelledby="accessTitle"
        className="scroll-mt-[var(--app-header-height)] border-t border-neutral-800 bg-black text-white"
      >
        <div
          ref={accessRef}
          className="mx-auto grid max-w-[1240px] items-center gap-5 px-5 py-8.5 md:px-8 lg:grid-cols-[1fr_2.4fr] lg:gap-8"
        >
          <h2
            id="accessTitle"
            className={cn(
              'm-0 font-serif text-3xl font-bold',
              rise(accessInView),
            )}
          >
            Who can use Go
          </h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {options.map((o, i) => {
              const content = (
                <>
                  <b className="flex justify-between">
                    {o.title}
                    <span
                      aria-hidden="true"
                      className="transition-transform duration-500 group-hover:translate-x-1"
                    >
                      →
                    </span>
                  </b>
                  <span className="mt-0.5 block text-[15px] leading-snug">
                    {o.body}
                  </span>
                </>
              );
              const cls = cn(
                optClass,
                rise(accessInView),
                i === 0 ? 'delay-75' : 'delay-150',
              );
              return o.href ? (
                <a key={o.title} href={o.href} className={cls}>
                  {content}
                </a>
              ) : (
                <button
                  key={o.title}
                  type="button"
                  onClick={signIn}
                  disabled={isLoggingIn}
                  className={cls}
                >
                  {content}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <WhyGo />

      <section aria-labelledby="faqTitle" className="border-t py-12 md:py-18">
        <div
          ref={faqRef}
          className="mx-auto grid max-w-[1240px] gap-5 px-5 md:px-8 lg:grid-cols-[1fr_3fr] lg:gap-8"
        >
          <h2
            id="faqTitle"
            className={cn('m-0 font-serif text-3xl font-bold', rise(faqInView))}
          >
            Common questions
          </h2>
          <div className={cn(rise(faqInView), 'delay-100')}>
            <Accordion
              type="single"
              collapsible
              defaultValue="0"
              className="border-t"
            >
              {faqs.map(({ q, a }, i) => (
                <AccordionItem key={q} value={String(i)}>
                  <AccordionTrigger className="py-4.5 text-lg font-bold hover:no-underline">
                    {q}
                  </AccordionTrigger>
                  <AccordionContent className="max-w-[60ch] text-base text-muted-foreground">
                    {a}
                  </AccordionContent>
                </AccordionItem>
              ))}
            </Accordion>
            <p className="mt-5 mb-0">
              <Link
                to="/app/faq"
                onClick={() =>
                  window.history.replaceState(
                    { ...window.history.state, landingScrollY: window.scrollY },
                    '',
                  )
                }
                className="font-bold text-primary no-underline dark:text-white dark:underline dark:decoration-primary dark:decoration-2 dark:underline-offset-4"
              >
                Read the full FAQ →
              </Link>
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}
