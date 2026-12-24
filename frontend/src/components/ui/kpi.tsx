import * as React from "react";
import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";

import { cn } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

function KpiCard({
  label, value, change, loading, icon, children, className,
}: {
  label: string;
  value: React.ReactNode;
  change?: number | null;               // percent vs previous period; null = no baseline
  loading?: boolean;
  icon?: React.ReactNode;
  children?: React.ReactNode;           // sparkline slot
  className?: string;
}) {
  return (
    <Card className={cn("p-4", className)}>
      <div className="flex items-center justify-between">
        <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
        {icon && <span className="text-muted-foreground/70">{icon}</span>}
      </div>
      {loading ? (
        <Skeleton className="mt-2 h-7 w-24" />
      ) : (
        <div className="mt-1 flex items-baseline gap-2">
          <span className="text-2xl font-semibold tabular-nums">{value}</span>
          {change !== undefined && change !== null && (
            <span
              className={cn(
                "flex items-center gap-0.5 text-xs font-medium",
                change > 0 ? "text-emerald-600 dark:text-emerald-400" : change < 0 ? "text-red-600 dark:text-red-400" : "text-muted-foreground",
              )}
            >
              {change > 0 ? <ArrowUpRight className="h-3 w-3" /> : change < 0 ? <ArrowDownRight className="h-3 w-3" /> : <Minus className="h-3 w-3" />}
              {Math.abs(change)}%
            </span>
          )}
        </div>
      )}
      {children && <div className="mt-2 h-10">{children}</div>}
    </Card>
  );
}

export { KpiCard };
