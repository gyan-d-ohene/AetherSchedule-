import * as React from "react";
import { addDays, isSameDay, isToday, startOfMonth, startOfWeek } from "date-fns";

import { cn } from "@/lib/utils";

/** A booking as consumed by the shared month grid (dashboard + org calendars). */
export interface CalBooking {
  id: string;
  title: string;
  color?: string | null;
  starts_at: string;
  ends_at?: string | null;
  status?: string | null;
  host_id?: string | null;
}

/** Blocked date range (gray striped cells). */
export interface CalBlockedRange {
  start_at: string;
  end_at: string;
}

const HEX_RE = /^#[0-9a-fA-F]{6}$/;

function dateKey(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function chipStyle(color?: string | null): React.CSSProperties {
  if (color && HEX_RE.test(color)) {
    return { backgroundColor: `${color}24`, color, borderColor: `${color}66` };
  }
  return {};
}

function isBlocked(d: Date, blocked?: CalBlockedRange[]): boolean {
  if (!blocked || blocked.length === 0) return false;
  const key = dateKey(d);
  return blocked.some((b) => {
    const s = new Date(b.start_at);
    const e = new Date(b.end_at);
    if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) return false;
    return dateKey(s) <= key && key <= dateKey(e);
  });
}

/**
 * Shared 6-week month grid used by the user dashboard calendar and the org
 * shared calendar. Renders up to 3 chips per day (+N more), highlights today,
 * and shades blocked date ranges with gray stripes.
 *
 * When `onMoveBooking` is provided, booking chips become HTML5 drag sources and
 * day cells drop targets; dropping a chip on a day asks the parent to move that
 * booking to the same wall-clock time on the new day.
 */
export function CalendarGrid({
  month, bookings, blockedDates, onDayClick, onEventClick, onMoveBooking, selectedDay, weekStartsOn = 0, className,
}: {
  month: Date;
  bookings: CalBooking[];
  blockedDates?: CalBlockedRange[];
  onDayClick?: (d: Date) => void;
  onEventClick?: (b: CalBooking) => void;
  onMoveBooking?: (b: CalBooking, day: Date) => void;
  selectedDay?: Date | null;
  weekStartsOn?: 0 | 1;
  className?: string;
}) {
  const MAX_CHIPS = 3;
  const [dragId, setDragId] = React.useState<string | null>(null);
  const [overKey, setOverKey] = React.useState<string | null>(null);

  const beginDrag = React.useCallback((b: CalBooking) => (e: React.DragEvent) => {
    e.dataTransfer.setData("text/plain", b.id);
    e.dataTransfer.effectAllowed = "move";
    setDragId(b.id);
  }, []);

  const endDrag = React.useCallback(() => {
    setDragId(null);
    setOverKey(null);
  }, []);

  const dropOn = React.useCallback(
    (day: Date) => (e: React.DragEvent) => {
      e.preventDefault();
      setOverKey(null);
      const id = e.dataTransfer.getData("text/plain") || dragId;
      setDragId(null);
      const b = bookings.find((x) => x.id === id);
      if (b && onMoveBooking && !isBlocked(day, blockedDates)) onMoveBooking(b, day);
    },
    [bookings, onMoveBooking, blockedDates, dragId],
  );

  const allowDrop = React.useCallback(
    (key: string) => (e: React.DragEvent) => {
      if (!dragId) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      setOverKey(key);
    },
    [dragId],
  );

  const gridStart = React.useMemo(
    () => startOfWeek(startOfMonth(month), { weekStartsOn }),
    [month, weekStartsOn],
  );

  const byDay = React.useMemo(() => {
    const map = new Map<string, CalBooking[]>();
    for (const b of bookings) {
      const d = new Date(b.starts_at);
      if (Number.isNaN(d.getTime())) continue;
      const k = dateKey(d);
      const arr = map.get(k);
      if (arr) arr.push(b);
      else map.set(k, [b]);
    }
    return map;
  }, [bookings]);

  const weekdayLabels = React.useMemo(() => {
    const fmt = new Intl.DateTimeFormat(undefined, { weekday: "short" });
    const first = startOfWeek(new Date(), { weekStartsOn });
    return Array.from({ length: 7 }, (_, i) => fmt.format(addDays(first, i)));
  }, [weekStartsOn]);

  const monthFmt = new Intl.DateTimeFormat(undefined, { month: "short" });

  return (
    <div className={cn("overflow-hidden rounded-lg border bg-card", className)}>
      <div className="grid grid-cols-7 border-b bg-muted/40">
        {weekdayLabels.map((label) => (
          <div key={label} className="px-2 py-1.5 text-center text-2xs font-semibold uppercase tracking-wide text-muted-foreground">
            {label}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-7">
        {Array.from({ length: 42 }, (_, i) => {
          const day = addDays(gridStart, i);
          const inMonth = day.getMonth() === month.getMonth();
          const dayBookings = byDay.get(dateKey(day)) ?? [];
          const extra = Math.max(0, dayBookings.length - MAX_CHIPS);
          const blocked = isBlocked(day, blockedDates);
          const isSelected = selectedDay ? isSameDay(day, selectedDay) : false;
          return (
            <div
              key={day.toISOString()}
              role={onDayClick ? "button" : undefined}
              tabIndex={onDayClick ? 0 : undefined}
              onClick={onDayClick ? () => onDayClick(day) : undefined}
              onKeyDown={onDayClick ? (e) => e.key === "Enter" && onDayClick(day) : undefined}
              className={cn(
                "min-h-[96px] border-b border-r p-1.5 transition-colors last:border-r-0 md:min-h-[104px]",
                "[&:nth-child(7n)]:border-r-0",
                inMonth ? "bg-card" : "bg-muted/30 text-muted-foreground",
                onDayClick && "cursor-pointer hover:bg-accent/60",
                isSelected && "bg-accent ring-1 ring-inset ring-primary/40",
                overKey === dateKey(day) && "bg-accent ring-2 ring-inset ring-primary",
              )}
              onDragOver={onMoveBooking ? allowDrop(dateKey(day)) : undefined}
              onDragLeave={overKey === dateKey(day) ? () => setOverKey(null) : undefined}
              onDrop={onMoveBooking ? dropOn(day) : undefined}
              style={blocked ? { background: "repeating-linear-gradient(45deg, rgba(120,120,130,0.16) 0 5px, transparent 5px 10px)" } : undefined}
            >
              <div className="mb-1 flex items-center justify-between">
                <span
                  className={cn(
                    "inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-2xs font-medium",
                    isToday(day) && "bg-primary text-primary-foreground",
                    !isToday(day) && !inMonth && "text-muted-foreground/70",
                  )}
                >
                  {day.getDate()}
                </span>
                {inMonth && <span className="text-2xs text-muted-foreground/70">{monthFmt.format(day)}</span>}
              </div>
              <div className="space-y-1">
                {dayBookings.slice(0, MAX_CHIPS).map((b) => (
                  <button
                    key={b.id}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onEventClick?.(b);
                    }}
                    draggable={!!onMoveBooking}
                    onDragStart={onMoveBooking ? beginDrag(b) : undefined}
                    onDragEnd={onMoveBooking ? endDrag : undefined}
                    className={cn(
                      "block w-full truncate rounded border px-1.5 py-0.5 text-left text-2xs font-medium hover:brightness-95",
                      onMoveBooking && "cursor-grab active:cursor-grabbing",
                      dragId === b.id && "opacity-40",
                    )}
                    style={chipStyle(b.color)}
                    title={`${b.title} · ${new Date(b.starts_at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`}
                  >
                    {b.title}
                  </button>
                ))}
                {extra > 0 && (
                  <span className="block text-2xs text-muted-foreground">
                    +{extra}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
