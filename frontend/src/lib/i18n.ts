import i18next, { type Resource, type ResourceLanguage } from "i18next";
import { initReactI18next } from "react-i18next";

import { baseResources } from "@/locales/base";
import { detectLocale } from "@/lib/locales";

// Auto-discover per-feature dictionaries so features never need to touch a
// central registry: any src/features/*/strings.ts exporting { en: {...}, "zh-hans": {...} }
const featureModules = import.meta.glob("@/features/*/strings.ts", { eager: true });

const resources: Resource = {
  en: { ...baseResources.en },
  "zh-hans": { ...(baseResources["zh-hans"] || {}) },
  es: { ...(baseResources.es || {}) },
  fr: { ...(baseResources.fr || {}) },
  de: { ...(baseResources.de || {}) },
  ja: { ...(baseResources.ja || {}) },
};

for (const [path, mod] of Object.entries(featureModules)) {
  // Derive the area name from the folder holding strings.ts — robust to glob
  // keys like "/src/features/booking/strings.ts" (leading slash makes
  // split("/")[2] "features" instead of the actual area name).
  const feature = path.split("/").slice(-2, -1)[0] || "feature";
  const dicts = (mod as Record<string, Record<string, Record<string, string>>>).strings || mod as never;
  for (const [lng, dict] of Object.entries(dicts as Record<string, Record<string, string>>)) {
    resources[lng] = resources[lng] || {};
    // Merge feature dictionaries into the default "translation" namespace so
    // t("<area>.<key>") resolves (e.g. t("booking.pickDate")). Merging is
    // additive per area so base dictionaries (e.g. auth strings) survive.
    const translation = (resources[lng].translation ?? {}) as ResourceLanguage;
    translation[feature] = { ...((translation[feature] as object | undefined) ?? {}), ...dict };
    resources[lng].translation = translation;
    // Also register the standalone namespace so t("<area>:<key>") works too.
    resources[lng][feature] = dict;
  }
}

void i18next.use(initReactI18next).init({
  resources,
  lng: detectLocale(),
  fallbackLng: "en",
  interpolation: { escapeValue: false },
  returnObjects: true,
});

export default i18next;
