import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDateTime(iso: string, tz?: string, locale = "en"): string {
  const d = new Date(iso);
  return d.toLocaleString(locale === "zh-hans" ? "zh-CN" : locale === "ja" ? "ja-JP" : locale === "de" ? "de-DE" : locale === "fr" ? "fr-FR" : locale === "es" ? "es-ES" : "en-US", {
    timeZone: tz || undefined,
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function formatTime(iso: string, tz?: string, locale = "en"): string {
  const d = new Date(iso);
  return d.toLocaleTimeString(locale === "zh-hans" ? "zh-CN" : "en-US", { timeZone: tz || undefined, hour: "2-digit", minute: "2-digit" });
}

export function formatDate(iso: string, tz?: string, locale = "en"): string {
  const d = new Date(iso);
  return d.toLocaleDateString(locale === "zh-hans" ? "zh-CN" : "en-US", { timeZone: tz || undefined, dateStyle: "medium" });
}

export function initials(name: string | undefined | null): string {
  if (!name) return "?";
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] || "") + (parts[1]?.[0] || "")).toUpperCase() || name.slice(0, 2).toUpperCase();
}

export function toLocalInputValue(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export const BOOKING_STATUS_COLORS: Record<string, string> = {
  confirmed: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
  pending_approval: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  hold: "bg-sky-500/15 text-sky-600 dark:text-sky-400",
  completed: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400",
  cancelled: "bg-red-500/15 text-red-600 dark:text-red-400",
  no_show: "bg-zinc-500/15 text-zinc-600 dark:text-zinc-400",
};

export function downloadFile(filename: string, content: Blob | string, mime = "text/plain") {
  const blob = content instanceof Blob ? content : new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function getParam(name: string): string | null {
  return new URLSearchParams(window.location.search).get(name);
}
