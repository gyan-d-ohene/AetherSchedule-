/**
 * AiUsage — real-time AI consumption dashboard (Directive 6).
 *
 * Web twin of the mobile "Business" tab usage banner: current consumption,
 * remaining allowance, projected exhaustion date, 14-day trend and the
 * tiered 75/90/100 warning system with one-click top-ups.
 */
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowUpRight, Zap } from "lucide-react";

import { get, post } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

type Usage = {
  org: string | null;
  tier: string;
  ai_enabled: boolean;
  tokens_month: number;
  used_tokens: number;
  remaining_tokens: number;
  used_pct: number;
  warning_level: string;
  credits_remaining: number;
  projected_exhaustion: string | null;
  period_start: string | null;
  period_end: string | null;
  daily_trend: { date: string; tokens: number; calls: number }[];
  upgrade_url: string;
  message?: string;
  note?: string;
};

const WARN_COLORS: Record<string, string> = {
  none: "#10b981",
  yellow: "#f59e0b",
  orange: "#f97316",
  blocked: "#ef4444",
};

export function AiUsagePage() {
  const { data, isLoading, refetch } = useQuery({
    queryKey: ["ai-usage"],
    queryFn: () => get<{ usage: Usage; calls_this_month: number }>("/billing/ai/usage"),
    refetchInterval: 30_000,
  });

  const buyTopup = async () => {
    const d = await post<{ checkout_url?: string }>("/billing/ai/topup", { requests_1k: 1 });
    if (d.checkout_url) window.location.href = d.checkout_url;
  };

  if (isLoading) return <div className="p-8 text-sm text-neutral-400">Loading usage…</div>;
  const u = data?.usage;
  if (!u) return null;

  const color = WARN_COLORS[u.warning_level] ?? WARN_COLORS.none;
  const pct = Math.round((u.used_pct ?? 0) * 100);
  const unlimited = u.tokens_month === -1;

  return (
    <div className="space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">AI usage</h1>
        <p className="mt-1 text-sm text-neutral-500">
          Live consumption across every AI surface — assistant, Aether X, support bots.
        </p>
      </div>

      {/* tiered warning banner (Directive 6: never silently fail) */}
      {u.warning_level !== "none" && (
        <div
          className="flex items-center gap-3 rounded-xl border px-4 py-3 text-sm"
          style={{ borderColor: color, backgroundColor: `${color}14`, color }}
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span className="flex-1">
            {u.warning_level === "yellow" &&
              `You've used 75%+ of your monthly AI allowance (${pct}%).`}
            {u.warning_level === "orange" &&
              `Only ${u.remaining_tokens.toLocaleString()} tokens remaining this cycle. Upgrade or purchase a top-up.`}
            {u.warning_level === "blocked" &&
              "Monthly AI allowance exhausted. Upgrade your plan or purchase credits to continue."}
            {u.note ? ` ${u.note}` : ""}
          </span>
          {u.warning_level !== "yellow" && (
            <Button size="sm" variant="outline" onClick={buyTopup}>Buy credits</Button>
          )}
          <a href={u.upgrade_url}>
            <Button size="sm">Upgrade <ArrowUpRight className="ml-1 h-3.5 w-3.5" /></Button>
          </a>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Plan</CardDescription>
            <CardTitle className="capitalize">{u.tier}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-neutral-500">
            {u.org ? `Business: ${u.org}` : "No business account yet"}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Used this month</CardDescription>
            <CardTitle>{u.used_tokens.toLocaleString()} tokens</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-neutral-500">
            {unlimited ? "Unlimited allowance" : `${pct}% of ${u.tokens_month.toLocaleString()}`}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Remaining</CardDescription>
            <CardTitle style={{ color }}>
              {unlimited ? "∞" : u.remaining_tokens.toLocaleString()}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-neutral-500">
            {u.credits_remaining > 0
              ? `+ ${u.credits_remaining}k purchased credits`
              : "No top-up credits"}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>Projected exhaustion</CardDescription>
            <CardTitle className="text-base">
              {u.projected_exhaustion
                ? new Date(u.projected_exhaustion).toLocaleDateString()
                : "Not this cycle"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-neutral-500">
            At your current burn rate
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Zap className="h-4 w-4 text-indigo-600" /> Daily consumption — last 14 days
          </CardTitle>
          <CardDescription>Self-regulate before you hit the limit.</CardDescription>
        </CardHeader>
        <CardContent>
          {u.daily_trend.length === 0 ? (
            <div className="py-12 text-center text-sm text-neutral-400">
              No AI usage yet this period.
            </div>
          ) : (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={u.daily_trend}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                  <XAxis dataKey="date" tick={{ fontSize: 11 }} tickFormatter={(d) => d.slice(5)} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Area type="monotone" dataKey="tokens" stroke="#6366f1" fill="#eef2ff" strokeWidth={2} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
