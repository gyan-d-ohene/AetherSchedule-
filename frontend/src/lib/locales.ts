export type Locale = "en" | "zh-hans" | "es" | "fr" | "de" | "ja";

export const LOCALES: { code: Locale; label: string }[] = [
  { code: "en", label: "English" },
  { code: "zh-hans", label: "简体中文" },
  { code: "es", label: "Español" },
  { code: "fr", label: "Français" },
  { code: "de", label: "Deutsch" },
  { code: "ja", label: "日本語" },
];

export function detectLocale(): Locale {
  const stored = localStorage.getItem("aether.locale") as Locale | null;
  if (stored && LOCALES.some((l) => l.code === stored)) return stored;
  const userPref = localStorage.getItem("aether.user_locale") as Locale | null;
  if (userPref && LOCALES.some((l) => l.code === userPref)) return userPref;
  const nav = navigator.language.toLowerCase();
  if (nav.startsWith("zh")) return "zh-hans";
  if (nav.startsWith("es")) return "es";
  if (nav.startsWith("fr")) return "fr";
  if (nav.startsWith("de")) return "de";
  if (nav.startsWith("ja")) return "ja";
  return "en";
}

export function setStoredLocale(code: Locale, userLocale = false) {
  localStorage.setItem(userLocale ? "aether.user_locale" : "aether.locale", code);
}
