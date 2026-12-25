/**
 * Pricing — minimalist, data-driven, enterprise-grade (Stripe/Vercel aesthetic).
 *
 * Psychological structure (Directive 6): Free anchors the floor, Growth is
 * the decoy-positioned default ("Most popular"), Dominance is the flagship
 * the page is designed to sell, Enterprise is the MSRP ceiling. Copy leads
 * with ROI, not features.
 */
import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { get, post } from "@/lib/api";
import { buttonVariants } from "@/components/ui/button";

type Tier = {
  tier: string;
  label: string;
  price_usd_month: number;
  ai_tokens_month: number;
  ai_enabled: boolean;
  highlights: string[];
  popular?: boolean;
  flagship?: boolean;
};

type MatrixRow = { feature: string; label: string; values: Record<string, string> };
type MatrixGroup = { group: string; rows: MatrixRow[] };

const fmtTokens = (n: number) =>
  n === -1 ? "Unlimited" : n === 0 ? "—" : n >= 1000 ? `${n / 1000}k tokens/mo` : `${n} tokens/mo`;

export function Pricing() {
  const [tiers, setTiers] = useState<Tier[]>([]);
  const [matrix, setMatrix] = useState<MatrixGroup[]>([]);
  const [topupPrice, setTopupPrice] = useState(0.05);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    get<{ tiers: Tier[]; matrix?: MatrixGroup[]; topup_price_per_1k: number }>("/billing/plans")
      .then((d) => {
        setTiers(d.tiers ?? []);
        setMatrix(d.matrix ?? []);
        setTopupPrice(d.topup_price_per_1k ?? 0.05);
      })
      .catch(() => setNotice("Pricing is temporarily unavailable."));
  }, []);

  const startCheckout = async (tier: string) => {
    setBusy(tier);
    setNotice(null);
    try {
      const d = await post<{ checkout_url?: string; error?: { message: string } }>(
        "/billing/subscribe", { tier });
      if (d.checkout_url) {
        window.location.href = d.checkout_url;
        return;
      }
      setNotice("Checkout could not start. Try again shortly.");
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Checkout failed — sign in first.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="min-h-screen bg-white text-neutral-900">
      <header className="border-b border-neutral-100">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
          <Link to="/" className="text-sm font-semibold tracking-tight">AetherSchedule</Link>
          <Link to="/dashboard" className="text-sm text-neutral-500 hover:text-neutral-900">Sign in</Link>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-20">
        <p className="text-center text-sm font-semibold uppercase tracking-widest text-indigo-600">
          Pricing
        </p>
        <h1 className="mt-4 text-center text-5xl font-bold tracking-tighter">
          Scheduling that pays for itself
        </h1>
        <p className="mx-auto mt-5 max-w-2xl text-center text-lg leading-relaxed text-neutral-500">
          Teams on AetherSchedule recover 6+ staff-hours a week from no-shows and
          phone-tag. Plans start free — scale when the numbers tell you to.
        </p>

        {notice && (
          <div className="mx-auto mt-8 max-w-xl rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-center text-sm text-amber-800">
            {notice}
          </div>
        )}

        <div className="mt-16 grid gap-6 md:grid-cols-2 lg:grid-cols-4">
          {tiers.map((t) => (
            <div
              key={t.tier}
              className={[
                "relative flex flex-col rounded-2xl border p-7",
                t.flagship
                  ? "border-indigo-600 shadow-xl shadow-indigo-100 ring-2 ring-indigo-600"
                  : t.popular
                    ? "border-neutral-300 shadow-lg"
                    : "border-neutral-200",
              ].join(" ")}
            >
              {t.popular && (
                <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full bg-neutral-900 px-3 py-1 text-xs font-semibold text-white">
                  Most popular
                </span>
              )}
              {t.flagship && (
                <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full bg-indigo-600 px-3 py-1 text-xs font-semibold text-white">
                  Best value
                </span>
              )}
              <h2 className="text-sm font-semibold uppercase tracking-widest text-neutral-500">
                {t.label}
              </h2>
              <div className="mt-4 flex items-baseline gap-1">
                <span className="text-4xl font-bold tracking-tight">
                  ${t.price_usd_month}
                </span>
                <span className="text-sm text-neutral-400">/mo</span>
              </div>
              <p className="mt-2 text-sm text-neutral-500">
                {t.tier === "free"
                  ? "Everything you need to take bookings."
                  : t.tier === "enterprise"
                    ? "Custom pricing, SLA and dedicated support."
                    : `AI assistant with ${fmtTokens(t.ai_tokens_month).toLowerCase()}.`}
              </p>
              <ul className="mt-6 flex-1 space-y-2.5 text-sm text-neutral-600">
                {t.highlights.map((h) => (
                  <li key={h} className="flex gap-2">
                    <span className="mt-0.5 text-indigo-600">✓</span>
                    <span>{h}</span>
                  </li>
                ))}
              </ul>
              <button
                disabled={t.tier === "free" || busy === t.tier}
                onClick={() => startCheckout(t.tier)}
                className={[
                  "mt-7 rounded-xl px-4 py-2.5 text-sm font-semibold transition",
                  t.tier === "free"
                    ? "cursor-default border border-neutral-200 text-neutral-400"
                    : t.flagship
                      ? "bg-indigo-600 text-white hover:bg-indigo-700"
                      : "bg-neutral-900 text-white hover:bg-neutral-800",
                ].join(" ")}
              >
                {t.tier === "free"
                  ? "Included"
                  : busy === t.tier
                    ? "Starting checkout…"
                    : "Start 14-day trial"}
              </button>
            </div>
          ))}
        </div>

        <p className="mt-10 text-center text-sm text-neutral-400">
          Ran out of AI credits mid-month? Top up instantly at ${topupPrice.toFixed(2)} per
          1,000 requests — credits expire with the billing cycle, never auto-renew.
        </p>

        {matrix.length > 0 && (
          <section className="mt-20">
            <h2 className="text-center text-2xl font-bold tracking-tight">
              Compare every plan, line by line
            </h2>
            <p className="mx-auto mt-3 max-w-xl text-center text-sm text-neutral-500">
              The complete entitlement matrix — the same contract the platform
              enforces in code. If it is listed, your tier has it.
            </p>
            <div className="mt-10 overflow-x-auto rounded-2xl border border-neutral-200">
              <table className="w-full min-w-3xl border-collapse text-sm">
                <thead>
                  <tr className="bg-neutral-50 text-left">
                    <th className="px-5 py-3 font-semibold text-neutral-500">What you get</th>
                    {tiers.map((t) => (
                      <th key={t.tier} className="px-5 py-3 text-center font-semibold">
                        <span className={t.flagship ? "text-indigo-600" : "text-neutral-900"}>
                          {t.label}
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {matrix.map((g) => (
                    <Fragment key={g.group}>
                      <tr>
                        <td
                          colSpan={tiers.length + 1}
                          className="bg-neutral-50/60 px-5 py-2 text-xs font-semibold uppercase tracking-widest text-neutral-400"
                        >
                          {g.group}
                        </td>
                      </tr>
                      {g.rows.map((r) => (
                        <tr key={r.feature} className="border-t border-neutral-100">
                          <td className="px-5 py-2.5 text-neutral-600">{r.label}</td>
                          {tiers.map((t) => (
                            <td
                              key={t.tier}
                              className={[
                                "px-5 py-2.5 text-center",
                                r.values[t.tier] === "Yes" ? "font-medium text-indigo-600" : "text-neutral-700",
                                r.values[t.tier] === "Unlimited" ? "font-medium text-indigo-600" : "",
                              ].join(" ")}
                            >
                              {r.values[t.tier]}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}

/** Paystack hosted-checkout return: verifies the reference server-side. */
export function BillingCallback() {
  const [state, setState] = useState<"verifying" | "ok" | "failed">("verifying");
  const [message, setMessage] = useState("");

  useEffect(() => {
    const ref = new URLSearchParams(window.location.search).get("reference");
    if (!ref) {
      setState("failed");
      setMessage("Missing payment reference.");
      return;
    }
    get<{ activated?: boolean; error?: { message?: string } }>(`/billing/verify`, { reference: ref })
      .then(() => {
        setState("ok");
        setMessage("Payment verified — your plan is active.");
      })
      .catch((e) => {
        setState("failed");
        setMessage(e instanceof Error ? e.message : "Verification failed.");
      });
  }, []);

  return (
    <div className="flex min-h-screen items-center justify-center bg-white px-6">
      <div className="max-w-md text-center">
        <div className="text-5xl">{state === "verifying" ? "…" : state === "ok" ? "✓" : "✕"}</div>
        <h1 className="mt-4 text-xl font-semibold tracking-tight">
          {state === "ok" ? "You're set" : state === "verifying" ? "Verifying payment" : "Something went wrong"}
        </h1>
        <p className="mt-2 text-sm text-neutral-500">{message}</p>
        <Link to="/dashboard" className={`${buttonVariants()} mt-6 inline-flex`}>
          Go to dashboard
        </Link>
      </div>
    </div>
  );
}
