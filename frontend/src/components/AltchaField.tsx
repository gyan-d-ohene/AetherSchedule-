/**
 * AltchaField — React wrapper for the open-source ALTCHA proof-of-work widget
 * (https://github.com/altcha-org/altcha, MIT). Cookie-free, GDPR-friendly
 * human verification. The solved payload is posted as the `altcha` field.
 */
import React from "react";
import "altcha";
import { useTranslation } from "react-i18next";

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      "altcha-widget": React.DetailedHTMLProps<React.HTMLAttributes<HTMLElement>, HTMLElement> & {
        challengeurl?: string;
        strings?: string;
        auto?: string;
      };
    }
  }
}

export default function AltchaField({ onChange }: { onChange: (value: string | null) => void }) {
  const { t } = useTranslation();
  const ref = React.useRef<HTMLElement | null>(null);

  React.useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent<{ state: string; payload?: string }>).detail;
      if (detail?.state === "verified" && detail.payload) onChange(detail.payload);
      else if (detail?.state === "error" || detail?.state === "expired") onChange(null);
    };
    el.addEventListener("statechange", handler);
    return () => el.removeEventListener("statechange", handler);
  }, [onChange]);

  return (
    <altcha-widget
      ref={ref as React.RefObject<HTMLElement>}
      challengeurl="/api/v1/captcha/challenge"
      strings={JSON.stringify({
        label: t("captcha.label"),
        verifying: t("captcha.verifying"),
        verified: t("captcha.verified"),
        error: t("captcha.error"),
        expired: t("captcha.expired"),
      })}
    />
  );
}
