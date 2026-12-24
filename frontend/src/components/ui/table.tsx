import * as React from "react";

import { cn } from "@/lib/utils";
import { Skeleton } from "@/components/ui/skeleton";

function Table({ className, ...props }: React.HTMLAttributes<HTMLTableElement>) {
  return (
    <div className="w-full overflow-auto scrollbar-thin">
      <table className={cn("w-full caption-bottom text-sm", className)} {...props} />
    </div>
  );
}

function THead({ className, ...props }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <thead className={cn("[&_th]:h-10 [&_th]:sticky [&_th]:top-0 [&_th]:bg-card [&_th]:z-10", className)} {...props} />;
}
function TBody(props: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <tbody {...props} />;
}
function TR({ className, ...props }: React.HTMLAttributes<HTMLTableRowElement>) {
  return <tr className={cn("border-b transition-colors hover:bg-muted/50", className)} {...props} />;
}
function TH({ className, ...props }: React.ThHTMLAttributes<HTMLTableCellElement>) {
  return <th className={cn("px-3 text-left align-middle text-2xs font-semibold uppercase tracking-wide text-muted-foreground", className)} {...props} />;
}
function TD({ className, ...props }: React.TdHTMLAttributes<HTMLTableCellElement>) {
  return <td className={cn("px-3 py-2.5 align-middle", className)} {...props} />;
}

/** Generic table wrapper with loading skeletons, empty state, and pagination. */
function DataTable<T>({
  columns, rows, loading, empty, page, pages, total, onPageChange, rowKey, onRowClick,
}: {
  columns: { key: string; header: React.ReactNode; className?: string; render: (row: T) => React.ReactNode }[];
  rows: T[] | undefined;
  loading?: boolean;
  empty?: React.ReactNode;
  page?: number;
  pages?: number;
  total?: number;
  onPageChange?: (p: number) => void;
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
}) {
  return (
    <div className="rounded-lg border bg-card">
      <Table>
        <THead>
          <tr>
            {columns.map((c) => (
              <TH key={c.key} className={c.className}>{c.header}</TH>
            ))}
          </tr>
        </THead>
        <TBody>
          {loading && Array.from({ length: 5 }).map((_, i) => (
            <tr key={`sk-${i}`}>
              {columns.map((c) => (
                <TD key={c.key}><Skeleton className="h-4 w-full" /></TD>
              ))}
            </tr>
          ))}
          {!loading && rows && rows.length === 0 && (
            <tr>
              <TD colSpan={columns.length} className="py-10 text-center text-sm text-muted-foreground">
                {empty}
              </TD>
            </tr>
          )}
          {!loading && rows && rows.map((row) => (
            <TR
              key={rowKey(row)}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              className={onRowClick ? "cursor-pointer" : undefined}
            >
              {columns.map((c) => (
                <TD key={c.key} className={c.className}>{c.render(row)}</TD>
              ))}
            </TR>
          ))}
        </TBody>
      </Table>
      {pages !== undefined && page !== undefined && pages > 1 && (
        <div className="flex items-center justify-between border-t px-3 py-2 text-2xs text-muted-foreground">
          <span>
            {total ?? 0} results — page {page} of {pages}
          </span>
          <div className="flex gap-1">
            <button
              className="rounded border px-2 py-1 disabled:opacity-40"
              disabled={page <= 1}
              onClick={() => onPageChange?.(page - 1)}
            >
              ‹
            </button>
            <button
              className="rounded border px-2 py-1 disabled:opacity-40"
              disabled={page >= pages}
              onClick={() => onPageChange?.(page + 1)}
            >
              ›
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export { Table, THead, TBody, TR, TH, TD, DataTable };
