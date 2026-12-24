import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

import { buttonVariants } from "@/components/ui/button";

/** Big friendly 404 with escapes to the marketing site and the dashboard. */
export function NotFound() {
  const { t } = useTranslation();
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-background px-4 text-center">
      <img src="/favicon-64.png" alt="" className="mb-6 h-10 w-10" />
      <div className="text-7xl font-bold tracking-tighter text-primary/80">404</div>
      <h1 className="mt-3 text-xl font-semibold">{t("public.notFoundTitle")}</h1>
      <p className="mt-1 max-w-md text-sm text-muted-foreground">{t("public.notFoundDesc")}</p>
      <div className="mt-7 flex flex-wrap justify-center gap-3">
        <Link className={buttonVariants()} to="/">{t("public.backHome")}</Link>
        <Link className={buttonVariants({ variant: "outline" })} to="/dashboard">{t("public.goDashboard")}</Link>
      </div>
    </div>
  );
}
