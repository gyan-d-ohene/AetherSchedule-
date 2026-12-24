/** Group meeting polls — create (host) + magic-link voting (guests). */
import * as React from "react";
import { useParams, Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarPlus, Check, Copy, Users } from "lucide-react";

import { ApiError, get, post } from "@/lib/api";
import { setActiveOrgSlug } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/ui/empty";
import { toast } from "@/components/ui/toast";
import { cn } from "@/lib/utils";

interface PollOption {
  id: string;
  starts_at: string;
  ends_at: string;
  votes: number;
  voters: { name: string; email: string }[];
}

interface Poll {
  id: string;
  title: string;
  status: string;
  timezone: string;
  required_votes: number;
  participants: { name?: string; email: string }[];
  options: PollOption[];
  booking_id: string | null;
}

/* ---------------- host side ---------------- */

export function PollsAdmin() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const orgSlug = useQuery<string>({
    queryKey: ["polls-org-slug"],
    queryFn: authOrgSlug,
    staleTime: 5 * 60_000,
  });
  const polls = useQuery<{ polls: Poll[] }>({
    queryKey: ["polls", orgSlug.data],
    queryFn: () => get<{ polls: Poll[] }>("/polls", { org_slug: orgSlug.data ?? "" }),
    enabled: Boolean(orgSlug.data),
  });
  const [title, setTitle] = React.useState("");
  const [guests, setGuests] = React.useState("");
  const [options, setOptions] = React.useState<string[]>(["", ""]);
  const [shareUrl, setShareUrl] = React.useState<string | null>(null);

  const create = async () => {
    const emails = guests.split(/[,\s]+/).filter((e) => e.includes("@")).slice(0, 10);
    const slug = orgSlug.data ?? (await authOrgSlug());
    const payload = {
      org_slug: slug,
      title,
      participants: emails.map((e) => ({ email: e, name: e.split("@")[0] })),
      options: options.filter(Boolean).map((o) => ({ start: o, end: "" })),
      required_votes: emails.length,
    };
    try {
      const data = await post<{ share_url: string; poll: Poll }>("/polls", payload);
      setShareUrl(data.share_url);
      toast.success(t("polls.created"));
      qc.invalidateQueries({ queryKey: ["polls"] });
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-bold tracking-tight">{t("polls.title")}</h1>
        <p className="mt-1 text-sm text-muted-foreground">{t("polls.subtitle")}</p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><CalendarPlus className="h-4 w-4 text-primary" /> {t("polls.newPoll")}</CardTitle>
          <CardDescription>{t("polls.newPollHint")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Input placeholder={t("polls.titlePlaceholder")} value={title} onChange={(e) => setTitle(e.target.value)} />
          <Input placeholder={t("polls.guestsPlaceholder")} value={guests} onChange={(e) => setGuests(e.target.value)} />
          {options.map((opt, i) => (
            <div key={i} className="flex gap-2">
              <Input type="datetime-local" value={opt} onChange={(e) => setOptions((o) => o.map((x, j) => (j === i ? e.target.value : x)))} />
              {options.length > 2 && i >= 2 && (
                <Button variant="ghost" size="icon" onClick={() => setOptions((o) => o.filter((_, j) => j !== i))}>×</Button>
              )}
            </div>
          ))}
          {options.length < 6 && (
            <Button variant="ghost" size="sm" onClick={() => setOptions((o) => [...o, ""])}>{t("polls.addOption")}</Button>
          )}
          <Button disabled={!title || !guests} onClick={create}>{t("polls.create")}</Button>
          {shareUrl && (
            <div className="flex items-center gap-2 rounded-lg border bg-muted/50 p-2 text-sm">
              <code className="flex-1 truncate text-2xs">{shareUrl}</code>
              <Button size="sm" variant="outline" onClick={() => {
                void navigator.clipboard.writeText(shareUrl);
                toast.success(t("common.copied"));
              }}>
                <Copy className="h-3.5 w-3.5" /> {t("common.copy")}
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      <h2 className="text-lg font-semibold">{t("polls.existing")}</h2>
      {(polls.data?.polls ?? []).length === 0 ? (
        <EmptyState icon={<Users className="h-8 w-8" />} title={t("polls.empty")} />
      ) : (
        <div className="space-y-3">
          {(polls.data?.polls ?? []).map((p) => (
            <Card key={p.id}>
              <CardContent className="flex flex-wrap items-center gap-3 p-4 text-sm">
                <span className="font-medium">{p.title}</span>
                <span className={cn("rounded-full px-2 py-0.5 text-2xs font-semibold",
                  p.status === "open" ? "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-400" : "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-400")}>
                  {p.status}
                </span>
                <span className="text-muted-foreground">
                  {p.options.reduce((acc, o) => Math.max(acc, o.votes), 0)}/{p.required_votes} {t("polls.votesIn")}
                </span>
                {p.booking_id && <span className="text-2xs text-muted-foreground">booking {p.booking_id.slice(0, 8)}…</span>}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

async function authOrgSlug(): Promise<string> {
  // Org slug for the poll payload — taken from the URL when inside /org/:slug,
  // otherwise the persisted active org, otherwise resolved (and re-persisted)
  // by asking /orgs for the user's first membership.
  const match = window.location.pathname.match(/\/org\/([^/]+)/);
  if (match) return decodeURIComponent(match[1]);
  const stored = localStorage.getItem("aether.org_slug");
  if (stored) return stored;
  try {
    const data = await get<{ slug: string }[] | { items?: { slug: string }[] }>("/orgs");
    const items = Array.isArray(data) ? data : (data.items ?? []);
    const slug = items[0]?.slug ?? "";
    if (slug) setActiveOrgSlug(slug);
    return slug;
  } catch {
    return "";
  }
}

/* ---------------- guest side (magic link) ---------------- */

export function PublicPollVote() {
  const { token } = useParams<{ token: string }>();
  const { t } = useTranslation();
  const poll = useQuery<Poll>({
    queryKey: ["public-poll", token],
    queryFn: () => get<Poll>(`/public/polls/${token}`),
    retry: false,
  });
  const [email, setEmail] = React.useState("");
  const [name, setName] = React.useState("");
  const [picked, setPicked] = React.useState<string[]>([]);
  const [done, setDone] = React.useState(false);

  const vote = async () => {
    try {
      await post(`/public/polls/${token}/vote`, { email, name, option_ids: picked });
      setDone(true);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  };

  if (poll.isPending) return <Centered><p className="text-sm text-muted-foreground">{t("common.loading")}</p></Centered>;
  if (poll.isError || !poll.data) {
    return <Centered>
      <h1 className="text-lg font-semibold">{t("polls.notFoundTitle")}</h1>
      <p className="mt-1 text-sm text-muted-foreground">{t("polls.notFoundDesc")}</p>
      <Link to="/" className="mt-3 text-sm text-primary hover:underline">{t("public.backHome")}</Link>
    </Centered>;
  }

  const p = poll.data;
  if (p.status === "booked") {
    return <Centered>
      <Check className="h-8 w-8 text-emerald-500" />
      <h1 className="mt-2 text-lg font-semibold">{t("polls.bookedTitle")}</h1>
      <p className="mt-1 text-sm text-muted-foreground">{t("polls.bookedDesc")}</p>
    </Centered>;
  }

  return (
    <Centered wide>
      <div className="w-full max-w-2xl">
        <div className="mb-6 text-center">
          <h1 className="text-2xl font-bold tracking-tight">{p.title}</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {t("polls.tapWindows")} ({p.required_votes} {t("polls.peopleNeeded")}) · {p.timezone}
          </p>
        </div>
        {done ? (
          <Card>
            <CardContent className="p-8 text-center">
              <Check className="mx-auto h-8 w-8 text-emerald-500" />
              <p className="mt-3 font-medium">{t("polls.voteSaved")}</p>
              <p className="mt-1 text-sm text-muted-foreground">{t("polls.voteSavedDesc")}</p>
            </CardContent>
          </Card>
        ) : (
          <Card>
            <CardContent className="space-y-4 p-5">
              <div className="grid gap-2 md:grid-cols-2">
                <Input placeholder={t("polls.yourName")} value={name} onChange={(e) => setName(e.target.value)} />
                <Input type="email" placeholder={t("common.email")} value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {p.options.map((o) => {
                  const selected = picked.includes(o.id);
                  return (
                    <button key={o.id}
                      onClick={() => setPicked((v) => (selected ? v.filter((x) => x !== o.id) : [...v, o.id]))}
                      className={cn("rounded-xl border p-3 text-left transition-colors",
                        selected ? "border-primary bg-primary/5" : "hover:border-primary/50")}>
                      <div className="text-sm font-medium">{fmtLocal(o.starts_at)}</div>
                      <div className="mt-0.5 text-2xs text-muted-foreground">
                        {o.votes > 0 ? t("polls.nAvailable", { count: o.votes }) : t("polls.noVotesYet")}
                      </div>
                    </button>
                  );
                })}
              </div>
              <Button className="w-full" disabled={!email.includes("@") || picked.length === 0} onClick={vote}>
                {t("polls.submitVotes", { count: picked.length })}
              </Button>
            </CardContent>
          </Card>
        )}
      </div>
    </Centered>
  );
}

function fmtLocal(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function Centered({ children, wide = false }: { children: React.ReactNode; wide?: boolean }) {
  return (
    <div className="flex min-h-[70vh] flex-col items-center justify-center px-4 py-10">
      <div className={cn("w-full", wide ? "max-w-2xl" : "max-w-md")}>{children}</div>
    </div>
  );
}
