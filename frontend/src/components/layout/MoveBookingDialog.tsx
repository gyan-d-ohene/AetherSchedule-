import * as React from "react";
import { useTranslation } from "react-i18next";

import { Dialog } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import type { CalBooking } from "@/components/layout/CalendarGrid";

export interface MoveTarget {
  booking: CalBooking;
  day: Date;
}

/** Confirmation dialog shown after a booking chip is dropped on a calendar day.
 *  Confirms the move to the same wall-clock time on the target day. */
export function MoveBookingDialog({ target, pending, onClose, onConfirm }: {
  target: MoveTarget | null;
  pending?: boolean;
  onClose: () => void;
  onConfirm: (t: MoveTarget) => void;
}) {
  const { t } = useTranslation();
  const open = target !== null;

  const dateFmt = new Intl.DateTimeFormat(undefined, {
    weekday: "long", year: "numeric", month: "long", day: "numeric",
  });
  const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });

  return (
    <Dialog open={open} onClose={onClose} className="max-w-sm">
      {target && (
        <div className="space-y-4">
          <div>
            <h2 className="text-base font-semibold">{t("dashboard.moveBookingTitle")}</h2>
            <p className="mt-2 text-sm text-muted-foreground">
              {t("dashboard.moveBookingDesc", {
                title: target.booking.title,
                date: dateFmt.format(target.day),
                time: timeFmt.format(new Date(target.booking.starts_at)),
              })}
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={pending}>
              {t("common.cancel")}
            </Button>
            <Button size="sm" onClick={() => onConfirm(target)} disabled={pending}>
              {t("dashboard.moveBookingConfirm")}
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

/** Compute the new starts_at for a drag-drop move: the dropped day combined
 *  with the original wall-clock time (local timezone). */
export function movedStartsAt(booking: CalBooking, day: Date): string {
  const old = new Date(booking.starts_at);
  const next = new Date(
    day.getFullYear(), day.getMonth(), day.getDate(),
    old.getHours(), old.getMinutes(), old.getSeconds(),
  );
  return next.toISOString();
}
