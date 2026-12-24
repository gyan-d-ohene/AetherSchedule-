import * as React from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  Bell, Boxes, CalendarClock, CheckCircle2, Clock, FileText, Hourglass, KeyRound, Languages,
  ListPlus, Puzzle, Quote, ShieldCheck, Users, Webhook, BarChart3,
} from "lucide-react";

import { ApiError, get } from "@/lib/api";
import { ThemeToggle, LocaleSwitcher } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/* ---------------- data types ---------------- */

export interface SiteTestimonial {
  quote?: string;
  body?: string;
  author?: string;
  role?: string;
  company?: string;
}

export interface SiteData {
  name?: string;
  testimonials?: SiteTestimonial[];
}

export interface LegalDoc {
  slug?: string;
  title?: string;
  body_md?: string;
}

export function usePublicSite() {
  return useQuery({ queryKey: ["public-site"], queryFn: () => get<SiteData>("/public/site") });
}

/* ---------------- chrome ---------------- */

function MarketingNav() {
  const { t } = useTranslation();
  const linkCls = "rounded-md px-2 py-1 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground";
  return (
    <header className="sticky top-0 z-40 border-b bg-background/85 backdrop-blur">
      <div className="mx-auto flex h-14 w-full max-w-6xl items-center gap-3 px-4">
        <Link to="/" className="flex items-center gap-2 font-semibold">
          <img src="/favicon-64.png" alt="" className="h-6 w-6" />
          {t("common.appName")}
        </Link>
        <nav className="ml-4 hidden items-center gap-1 md:flex">
          <Link className={linkCls} to="/features">{t("public.navFeatures")}</Link>
          <Badge variant="secondary">{t("public.productBadge")}</Badge>
        </nav>
        <div className="ml-auto flex items-center gap-1">
          <LocaleSwitcher />
          <ThemeToggle />
          <Link className={buttonVariants({ variant: "ghost", size: "sm" })} to="/login">
            {t("auth.signIn")}
          </Link>
          <Link className={buttonVariants({ size: "sm" })} to="/register">
            {t("auth.signUp")}
          </Link>
        </div>
      </div>
    </header>
  );
}

function MarketingFooter() {
  const { t } = useTranslation();
  return (
    <footer className="border-t bg-card">
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-3 px-4 py-8 text-sm text-muted-foreground md:flex-row md:items-center">
        <span>{t("public.footerTagline")}</span>
        <div className="flex gap-4 md:ml-auto">
          <Link to="/legal/tos" className="hover:text-foreground hover:underline">{t("public.navTos")}</Link>
          <Link to="/legal/privacy" className="hover:text-foreground hover:underline">{t("public.navPrivacy")}</Link>
        </div>
        <span className="text-2xs">{t("public.copyright", { year: new Date().getFullYear() })}</span>
      </div>
    </footer>
  );
}

function Page({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <MarketingNav />
      <main className="flex-1">{children}</main>
      <MarketingFooter />
    </div>
  );
}

function Section({
  title, subtitle, children, className,
}: {
  title: string; subtitle?: string; children: React.ReactNode; className?: string;
}) {
  return (
    <section className={cn("mx-auto w-full max-w-6xl px-4 py-14", className)}>
      <h2 className="text-2xl font-bold tracking-tight">{title}</h2>
      {subtitle && <p className="mt-1.5 text-muted-foreground">{subtitle}</p>}
      <div className="mt-7">{children}</div>
    </section>
  );
}

/* ---------------- data ---------------- */

interface FeatureDef {
  icon: React.ComponentType<{ className?: string }>;
  titleKey: string;
  descKey: string;
}

const HOME_FEATURES: FeatureDef[] = [
  { icon: CalendarClock, titleKey: "public.f1Title", descKey: "public.f1Desc" },
  { icon: Clock, titleKey: "public.f2Title", descKey: "public.f2Desc" },
  { icon: Users, titleKey: "public.f3Title", descKey: "public.f3Desc" },
  { icon: Boxes, titleKey: "public.f4Title", descKey: "public.f4Desc" },
  { icon: ListPlus, titleKey: "public.f5Title", descKey: "public.f5Desc" },
  { icon: Bell, titleKey: "public.f6Title", descKey: "public.f6Desc" },
];

const STEPS = [
  { titleKey: "public.step1Title", descKey: "public.step1Desc" },
  { titleKey: "public.step2Title", descKey: "public.step2Desc" },
  { titleKey: "public.step3Title", descKey: "public.step3Desc" },
];

const PAGE_FEATURES: { icon: React.ComponentType<{ className?: string }>; key: string }[] = [
  { icon: CalendarClock, key: "01" },
  { icon: Clock, key: "02" },
  { icon: Users, key: "03" },
  { icon: Boxes, key: "04" },
  { icon: ListPlus, key: "05" },
  { icon: Hourglass, key: "06" },
  { icon: BarChart3, key: "07" },
  { icon: ShieldCheck, key: "08" },
  { icon: KeyRound, key: "09" },
  { icon: Webhook, key: "10" },
  { icon: Languages, key: "11" },
  { icon: Puzzle, key: "12" },
];

/* Everything that used to be paywalled is included for everyone. */
const PLATFORM_CAPABILITIES: { icon: React.ComponentType<{ className?: string }>; labelKey: string }[] = [
  { icon: CalendarClock, labelKey: "public.capabilityItem1" },
  { icon: Users, labelKey: "public.capabilityItem2" },
  { icon: Boxes, labelKey: "public.capabilityItem3" },
  { icon: BarChart3, labelKey: "public.capabilityItem4" },
  { icon: KeyRound, labelKey: "public.capabilityItem5" },
  { icon: Webhook, labelKey: "public.capabilityItem6" },
  { icon: ShieldCheck, labelKey: "public.capabilityItem7" },
  { icon: Languages, labelKey: "public.capabilityItem8" },
  { icon: Puzzle, labelKey: "public.capabilityItem9" },
];

/* ---------------- home ---------------- */

export function Home() {
  const { t } = useTranslation();
  const site = usePublicSite();
  const testimonials = site.data?.testimonials;

  return (
    <Page>
      {/* hero */}
      <section className="relative overflow-hidden">
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-primary/10 via-transparent to-transparent" />
        <div className="relative mx-auto max-w-6xl px-4 py-20 text-center md:py-28">
          <Badge variant="secondary" className="mb-4">{t("public.heroBadge")}</Badge>
          <h1 className="mx-auto max-w-3xl text-4xl font-bold tracking-tight md:text-5xl">{t("public.heroTitle")}</h1>
          <p className="mx-auto mt-4 max-w-2xl text-base text-muted-foreground md:text-lg">{t("public.heroSubtitle")}</p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link className={buttonVariants({ size: "lg" })} to="/register">{t("public.ctaStart")}</Link>
            <Link className={buttonVariants({ variant: "outline", size: "lg" })} to="/features">{t("public.ctaFeatures")}</Link>
          </div>
          <p className="mt-4 text-sm text-muted-foreground">{t("public.productCapabilityNote")}</p>
        </div>
      </section>

      {/* Product capability overview */}
      <Section
        title={t("public.capabilityTitle")}
        subtitle={t("public.capabilitySubtitle")}
        className="bg-muted/40"
      >
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PLATFORM_CAPABILITIES.map((f, i) => (
            <Card key={i}>
              <CardContent className="flex items-start gap-3 p-5">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-emerald-100 dark:bg-emerald-950">
                  <f.icon className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
                </span>
                <span className="text-sm font-medium leading-snug">{t(f.labelKey)}</span>
              </CardContent>
            </Card>
          ))}
        </div>
        <p className="mt-6 text-center text-sm text-muted-foreground">{t("public.capabilityFootnote")}</p>
      </Section>

      {/* features */}
      <Section title={t("public.featuresTitle")} subtitle={t("public.featuresSubtitle")}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {HOME_FEATURES.map((f) => (
            <Card key={f.titleKey}>
              <CardContent className="p-5">
                <f.icon className="mb-3 h-6 w-6 text-primary" />
                <h3 className="font-semibold">{t(f.titleKey)}</h3>
                <p className="mt-1 text-sm text-muted-foreground">{t(f.descKey)}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      </Section>

      {/* how it works */}
      <Section title={t("public.howTitle")} className="bg-muted/40">
        <div className="grid gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <div key={s.titleKey} className="rounded-lg border bg-card p-5">
              <div className="mb-3 flex h-8 w-8 items-center justify-center rounded-full bg-primary/15 text-sm font-bold text-primary">
                {i + 1}
              </div>
              <h3 className="font-semibold">{t(s.titleKey)}</h3>
              <p className="mt-1 text-sm text-muted-foreground">{t(s.descKey)}</p>
            </div>
          ))}
        </div>
      </Section>

      {/* testimonials */}
      <Section title={t("public.testimonialsTitle")}>
        {site.isPending && !site.data ? (
          <div className="grid gap-4 md:grid-cols-3">
            {[0, 1, 2].map((i) => <Skeleton key={i} className="h-36 rounded-lg" />)}
          </div>
        ) : !testimonials || testimonials.length === 0 ? (
          <Card>
            <CardContent className="p-0">
              <EmptyState
                icon={<Quote className="h-8 w-8" />}
                title={t("public.testimonialPlaceholderTitle")}
                description={t("public.testimonialPlaceholderDesc")}
              />
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 md:grid-cols-3">
            {testimonials.map((tm, i) => (
              <Card key={i}>
                <CardContent className="p-5">
                  <Quote className="mb-2 h-4 w-4 text-primary/60" />
                  <p className="text-sm">{tm.quote ?? tm.body ?? ""}</p>
                  <div className="mt-3 text-sm font-medium">{tm.author ?? tm.company ?? ""}</div>
                  {tm.role && <div className="text-2xs text-muted-foreground">{tm.role}</div>}
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </Section>

      {/* closing CTA */}
      <Section title={t("public.ctaFinalTitle")} subtitle={t("public.ctaFinalSubtitle")}>
        <div className="flex justify-center">
          <Link className={buttonVariants({ size: "lg" })} to="/register">
            {t("public.ctaStart")}
          </Link>
        </div>
      </Section>
    </Page>
  );
}

/* ---------------- features ---------------- */

export function Features() {
  const { t } = useTranslation();
  return (
    <Page>
      <section className="mx-auto w-full max-w-6xl px-4 py-12">
        <h1 className="text-3xl font-bold tracking-tight">{t("public.featuresPageTitle")}</h1>
        <p className="mt-2 max-w-2xl text-muted-foreground">{t("public.featuresPageSubtitle")}</p>
        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PAGE_FEATURES.map((f) => (
            <Card key={f.key}>
              <CardContent className="p-5">
                <f.icon className="mb-3 h-6 w-6 text-primary" />
                <h3 className="font-semibold">{t(`public.feat${f.key}Title`)}</h3>
                <p className="mt-1 text-sm text-muted-foreground">{t(`public.feat${f.key}Desc`)}</p>
              </CardContent>
            </Card>
          ))}
        </div>
        <p className="mt-8 text-sm text-muted-foreground">{t("public.productCapabilityNote")}</p>
        <div className="mt-10 text-center">
          <Link className={buttonVariants({ size: "lg" })} to="/register">{t("public.ctaStart")}</Link>
        </div>
      </section>
    </Page>
  );
}

/* ---------------- legal ---------------- */

/** Minimal markdown-ish renderer: headings (#, ##, ###), list items (-), pre-wrapped paragraphs. */
function Markdownish({ text }: { text: string }) {
  const blocks: React.ReactNode[] = [];
  let list: string[] = [];
  let listKey = 0;

  const flush = (key: number) => {
    if (list.length > 0) {
      const items = [...list];
      blocks.push(
        <ul key={`ul-${key}-${listKey++}`} className="list-disc space-y-1 pl-5">
          {items.map((li, i) => <li key={i}>{li}</li>)}
        </ul>,
      );
      list = [];
    }
  };

  text.split("\n").forEach((raw, idx) => {
    const line = raw.trimEnd();
    if (line.startsWith("### ")) {
      flush(idx);
      blocks.push(<h3 key={idx} className="mt-4 text-base font-semibold">{line.slice(4)}</h3>);
    } else if (line.startsWith("## ")) {
      flush(idx);
      blocks.push(<h2 key={idx} className="mt-5 text-lg font-semibold">{line.slice(3)}</h2>);
    } else if (line.startsWith("# ")) {
      flush(idx);
      blocks.push(<h1 key={idx} className="mt-6 text-xl font-semibold">{line.slice(2)}</h1>);
    } else if (line.startsWith("- ") || line.startsWith("* ")) {
      list.push(line.slice(2));
    } else if (line === "") {
      flush(idx);
    } else {
      flush(idx);
      blocks.push(<p key={idx} className="whitespace-pre-wrap">{line}</p>);
    }
  });
  flush(99999);

  return <div className="space-y-3">{blocks}</div>;
}

export function Legal() {
  const { slug } = useParams<{ slug: string }>();
  const { t } = useTranslation();
  const doc = useQuery({
    queryKey: ["public-legal", slug],
    queryFn: () => get<LegalDoc>(`/public/legal/${slug}`),
    retry: false,
  });
  const is404 = doc.error instanceof ApiError && doc.error.status === 404;

  return (
    <Page>
      <article className="mx-auto w-full max-w-3xl px-4 py-10">
        {doc.isPending ? (
          <div className="space-y-3">
            <Skeleton className="h-8 w-1/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/5" />
          </div>
        ) : doc.isError || !doc.data ? (
          <EmptyState
            icon={<FileText className="h-8 w-8" />}
            title={is404 ? t("public.legalNotFoundTitle") : t("common.error")}
            description={is404 ? t("public.legalNotFoundDesc") : doc.error instanceof Error ? doc.error.message : undefined}
            action={
              <Link className={buttonVariants({ variant: "outline", size: "sm" })} to="/">
                {t("public.backHome")}
              </Link>
            }
          />
        ) : (
          <>
            <h1 className="text-2xl font-bold tracking-tight">{doc.data.title ?? slug}</h1>
            <div className="mt-6 text-sm leading-relaxed text-foreground/90">
              <Markdownish text={doc.data.body_md ?? ""} />
            </div>
          </>
        )}
      </article>
    </Page>
  );
}
