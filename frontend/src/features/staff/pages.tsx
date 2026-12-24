/** Staff workspace (4.1) — shifts, leave, tasks and handover notes, all backed
 * by the real /api/v1/staff/* endpoints. Loading/empty/error states follow the
 * dashboard conventions; every count shown is computed from API responses. */
import * as React from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, CalendarPlus, ClipboardList, MessageSquareText, NotebookPen, Trash2 } from "lucide-react";

import { ApiError, del, get, patch, post, type Page } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input, Field, Select, Textarea } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty";
import { KpiCard } from "@/components/ui/kpi";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";
import { cn } from "@/lib/utils";

interface MemberRow { user_id: string; email: string; full_name: string; display_name: string }
interface StaffUser { id: string | null; name: string; email: string }
interface ShiftRow { id: string; user: StaffUser; starts_at: string; ends_at: string; note: string; created_at: string }
interface LeaveRow {
  id: string; user: StaffUser; kind: string; start_date: string; end_date: string;
  status: string; reason: string; reviewer: StaffUser; review_note: string; reviewed_at: string | null;
}
interface TaskRow {
  id: string; title: string; description: string; assigned_to: StaffUser; booking_id: string | null;
  priority: string; status: string; due_at: string | null; completed_at: string | null; created_at: string;
}
interface NoteRow { id: string; author: StaffUser; shift_id: string | null; body: string; created_at: string }

const iso = (d: Date) => d.toISOString();
const today = () => new Date();
const in7days = () => new Date(Date.now() + 7 * 86400_000);
const fmt = (s: string) => new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const fmtDay = (s: string) => new Date(`${s}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" });
const listOf = <T,>(data: T[] | { items?: T[] } | null | undefined): T[] =>
  Array.isArray(data) ? data : (data as { items?: T[] })?.items ?? [];

function errText(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message || fallback;
  return fallback;
}

function localIso(dt: Date): string {
  // datetime-local value (minutes precision) from a Date
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

function statusBadgeVariant(status: string): "default" | "secondary" | "outline" | "destructive" | "success" | "warning" {
  switch (status) {
    case "approved": case "done": return "success";
    case "rejected": case "cancelled": return "destructive";
    case "pending": case "in_progress": return "warning";
    case "todo": return "secondary";
    default: return "outline";
  }
}

export function StaffWorkspace() {
  const { t } = useTranslation();
  const qc = useQueryClient();

  const orgs = useQuery({
    queryKey: ["staff-orgs"],
    queryFn: async () => listOf<{ id: string; slug: string; name?: string }>(await get("/orgs")),
  });
  const [orgSlug, setOrgSlug] = React.useState("");

  React.useEffect(() => {
    if (!orgSlug && orgs.data && orgs.data.length > 0) setOrgSlug(orgs.data[0].slug);
  }, [orgs.data, orgSlug]);

  const members = useQuery({
    queryKey: ["staff-members", orgSlug],
    queryFn: async () => {
      const page = await get<Page<MemberRow>>(`/orgs/${orgSlug}/members`, { page: 1, page_size: 100 });
      return page.items;
    },
    enabled: !!orgSlug,
  });

  const shifts = useQuery({
    queryKey: ["staff-shifts", orgSlug],
    queryFn: () => get<Page<ShiftRow>>(`/staff/${orgSlug}/shifts`, { start: iso(today()), end: iso(in7days()), page: 1, page_size: 50 }),
    enabled: !!orgSlug,
  });
  const leave = useQuery({
    queryKey: ["staff-leave", orgSlug],
    queryFn: () => get<Page<LeaveRow>>(`/staff/${orgSlug}/leave`, { page: 1, page_size: 50 }),
    enabled: !!orgSlug,
  });
  const tasks = useQuery({
    queryKey: ["staff-tasks", orgSlug],
    queryFn: () => get<Page<TaskRow>>(`/staff/${orgSlug}/tasks`, { page: 1, page_size: 50 }),
    enabled: !!orgSlug,
  });
  const notes = useQuery({
    queryKey: ["staff-notes", orgSlug],
    queryFn: () => get<Page<NoteRow>>(`/staff/${orgSlug}/handover-notes`, { page: 1, page_size: 30 }),
    enabled: !!orgSlug,
  });

  const apiToast = React.useCallback((err: unknown, fallback: string) => {
    toast.error(errText(err, fallback));
  }, []);

  // --- mutations -----------------------------------------------------------
  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ["staff-shifts", orgSlug] });
    void qc.invalidateQueries({ queryKey: ["staff-leave", orgSlug] });
    void qc.invalidateQueries({ queryKey: ["staff-tasks", orgSlug] });
    void qc.invalidateQueries({ queryKey: ["staff-notes", orgSlug] });
  };

  const [shiftStart, setShiftStart] = React.useState(localIso(new Date(Date.now() + 86400_000)));
  const [shiftEnd, setShiftEnd] = React.useState(localIso(new Date(Date.now() + 86400_000 + 4 * 3600_000)));
  const [shiftUser, setShiftUser] = React.useState("");
  const [shiftNote, setShiftNote] = React.useState("");
  const addShift = useMutationLike(async () => {
    await post(`/staff/${orgSlug}/shifts`, {
      user_id: shiftUser || undefined,
      starts_at: new Date(shiftStart).toISOString(),
      ends_at: new Date(shiftEnd).toISOString(),
      note: shiftNote || undefined,
    });
    setShiftNote("");
  });

  const [leaveKind, setLeaveKind] = React.useState("vacation");
  const [leaveStart, setLeaveStart] = React.useState(new Date().toISOString().slice(0, 10));
  const [leaveEnd, setLeaveEnd] = React.useState(new Date().toISOString().slice(0, 10));
  const [leaveReason, setLeaveReason] = React.useState("");
  const requestLeave = useMutationLike(async () => {
    await post(`/staff/${orgSlug}/leave`, {
      kind: leaveKind, start_date: leaveStart, end_date: leaveEnd, reason: leaveReason || undefined,
    });
    setLeaveReason("");
  });
  const decideLeave = useMutationLike(async (args: { id: string; action: "approve" | "reject" | "cancel"; note?: string }) => {
    await post(`/staff/${orgSlug}/leave/${args.id}/${args.action}`, { review_note: args.note || "" });
    if (args.action === "approve") toast.success(t("staff.leaveApproved"));
    if (args.action === "reject") toast.success(t("staff.leaveRejected"));
    if (args.action === "cancel") toast.success(t("staff.leaveCancelled"));
  });

  const [taskTitle, setTaskTitle] = React.useState("");
  const [taskDesc, setTaskDesc] = React.useState("");
  const [taskAssignee, setTaskAssignee] = React.useState("");
  const [taskPriority, setTaskPriority] = React.useState("normal");
  const [taskDue, setTaskDue] = React.useState("");
  const [mineOnly, setMineOnly] = React.useState(false);
  const addTask = useMutationLike(async () => {
    await post(`/staff/${orgSlug}/tasks`, {
      title: taskTitle,
      description: taskDesc || undefined,
      assigned_to: taskAssignee || undefined,
      priority: taskPriority,
      due_at: taskDue ? new Date(taskDue).toISOString() : undefined,
    });
    setTaskTitle("");
    setTaskDesc("");
    setTaskDue("");
  });
  const setTaskStatus = useMutationLike(async (args: { id: string; status: string }) => {
    await patch(`/staff/${orgSlug}/tasks/${args.id}`, { status: args.status });
  });
  const removeShift = useMutationLike(async (id: string) => {
    await del(`/staff/${orgSlug}/shifts/${id}`);
  });

  const [noteBody, setNoteBody] = React.useState("");
  const postNote = useMutationLike(async () => {
    await post(`/staff/${orgSlug}/handover-notes`, { body: noteBody });
    setNoteBody("");
    toast.success(t("staff.notePosted"));
  });

  const anyError = shifts.error || leave.error || tasks.error || notes.error || members.error;

  // org picker / onboarding states ----------------------------------------
  if (orgs.isLoading) {
    return <div className="space-y-3">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-16" />)}</div>;
  }
  if ((orgs.data ?? []).length === 0) {
    return (
      <EmptyState
        icon={<ClipboardList className="h-8 w-8" />}
        title={t("staff.noOrgs")}
        description={t("staff.noOrgsDesc")}
        action={<Link to="/dashboard/business/new"><Button size="sm">{t("dashboard.newBusiness")}</Button></Link>}
      />
    );
  }

  const shiftRows = shifts.data?.items ?? [];
  const leaveRows = leave.data?.items ?? [];
  const taskRows = (tasks.data?.items ?? []).filter((task) => !mineOnly || task.assigned_to?.id);
  const noteRows = notes.data?.items ?? [];
  const pendingLeave = leaveRows.filter((r) => r.status === "pending").length;
  const openTasks = taskRows.filter((r) => r.status === "todo" || r.status === "in_progress").length;

  return (
    <div>
      {/* header */}
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">{t("staff.title")}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{t("staff.subtitle")}</p>
        </div>
        <div className="w-56">
          <Select aria-label={t("staff.orgLabel")} value={orgSlug} onChange={(e) => setOrgSlug(e.target.value)}>
            {(orgs.data ?? []).map((o) => (
              <option key={o.slug} value={o.slug}>{o.name || o.slug}</option>
            ))}
          </Select>
        </div>
      </div>

      {anyError ? (
        <Card className="border-destructive/50">
          <CardContent className="pt-5 text-sm text-destructive">{errText(anyError, t("common.error"))}</CardContent>
        </Card>
      ) : null}

      {/* KPI row — computed from the loaded lists */}
      <div className="mb-5 grid gap-4 sm:grid-cols-3">
        <KpiCard label={t("staff.kpiShiftsWeek")} value={shiftRows.length} loading={shifts.isLoading} icon={<CalendarClock className="h-4 w-4" />} />
        <KpiCard label={t("staff.kpiPendingLeave")} value={pendingLeave} loading={leave.isLoading} icon={<CalendarPlus className="h-4 w-4" />} />
        <KpiCard label={t("staff.kpiOpenTasks")} value={openTasks} loading={tasks.isLoading} icon={<ClipboardList className="h-4 w-4" />} />
      </div>

      <Tabs defaultValue="shifts">
        <TabsList>
          <TabsTrigger value="shifts">{t("staff.tabShifts")}</TabsTrigger>
          <TabsTrigger value="leave">{t("staff.tabLeave")}</TabsTrigger>
          <TabsTrigger value="tasks">{t("staff.tabTasks")}</TabsTrigger>
          <TabsTrigger value="handover">{t("staff.tabHandover")}</TabsTrigger>
        </TabsList>

        {/* --- shifts -------------------------------------------------------- */}
        <TabsContent value="shifts" className="mt-4 space-y-4">
          <Card>
            <CardContent className="grid gap-3 pt-5 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
              <Field label={t("staff.shiftMember")}>
                <Select value={shiftUser} onChange={(e) => setShiftUser(e.target.value)}>
                  <option value="">{t("staff.taskUnassigned")}</option>
                  {(members.data ?? []).map((mb) => (
                    <option key={mb.user_id} value={mb.user_id}>{mb.full_name || mb.display_name || mb.email}</option>
                  ))}
                </Select>
              </Field>
              <Field label={t("staff.shiftStart")}>
                <Input type="datetime-local" value={shiftStart} onChange={(e) => setShiftStart(e.target.value)} />
              </Field>
              <Field label={t("staff.shiftEnd")}>
                <Input type="datetime-local" value={shiftEnd} onChange={(e) => setShiftEnd(e.target.value)} />
              </Field>
              <Field label={t("staff.shiftNote")}>
                <Input value={shiftNote} onChange={(e) => setShiftNote(e.target.value)} maxLength={300} />
              </Field>
              <Button loading={addShift.pending} onClick={() => addShift.run().catch((err) => apiToast(err, t("common.error")))}>
                {t("staff.newShift")}
              </Button>
            </CardContent>
          </Card>

          {shifts.isLoading ? (
            <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
          ) : shiftRows.length === 0 ? (
            <EmptyState icon={<CalendarClock className="h-8 w-8" />} title={t("staff.shiftsEmpty")} description={t("staff.shiftsEmptyDesc")} />
          ) : (
            <ul className="space-y-2">
              {shiftRows.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 text-sm font-medium">
                      {s.user?.name || s.user?.email}
                      <span className="text-xs text-muted-foreground">{fmt(s.starts_at)} → {fmt(s.ends_at)}</span>
                    </div>
                    {s.note && <div className="mt-0.5 text-xs text-muted-foreground">{s.note}</div>}
                  </div>
                  <Button variant="ghost" size="icon" aria-label={t("staff.shiftDelete")} onClick={() => removeShift.run(s.id).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>

        {/* --- leave --------------------------------------------------------- */}
        <TabsContent value="leave" className="mt-4 space-y-4">
          <Card>
            <CardContent className="grid gap-3 pt-5 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
              <Field label={t("staff.leaveKind")}>
                <Select value={leaveKind} onChange={(e) => setLeaveKind(e.target.value)}>
                  <option value="vacation">{t("staff.kindVacation")}</option>
                  <option value="sick">{t("staff.kindSick")}</option>
                  <option value="personal">{t("staff.kindPersonal")}</option>
                  <option value="training">{t("staff.kindTraining")}</option>
                  <option value="other">{t("staff.kindOther")}</option>
                </Select>
              </Field>
              <Field label={t("staff.leaveStart")}>
                <Input type="date" value={leaveStart} onChange={(e) => setLeaveStart(e.target.value)} />
              </Field>
              <Field label={t("staff.leaveEnd")}>
                <Input type="date" value={leaveEnd} onChange={(e) => setLeaveEnd(e.target.value)} />
              </Field>
              <Field label={t("staff.leaveReason")}>
                <Input value={leaveReason} onChange={(e) => setLeaveReason(e.target.value)} maxLength={500} />
              </Field>
              <Button loading={requestLeave.pending} onClick={() => requestLeave.run().then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>
                {t("staff.newLeave")}
              </Button>
            </CardContent>
          </Card>

          {leave.isLoading ? (
            <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
          ) : leaveRows.length === 0 ? (
            <EmptyState icon={<CalendarPlus className="h-8 w-8" />} title={t("staff.leaveEmpty")} description={t("staff.leaveEmptyDesc")} />
          ) : (
            <ul className="space-y-2">
              {leaveRows.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                      {r.user?.name || r.user?.email}
                      <Badge variant={statusBadgeVariant(r.status)}>{t(`staff.status${r.status.charAt(0).toUpperCase()}${r.status.slice(1)}`)}</Badge>
                      <span className="text-xs text-muted-foreground">{t(`staff.kind${r.kind.charAt(0).toUpperCase()}${r.kind.slice(1)}`)}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-muted-foreground">
                      {fmtDay(r.start_date)} → {fmtDay(r.end_date)}{r.reason ? ` · ${r.reason}` : ""}
                      {r.review_note ? ` · ${r.review_note}` : ""}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {r.status === "pending" && (
                      <>
                        <Button size="sm" loading={decideLeave.pending} onClick={() => decideLeave.run({ id: r.id, action: "approve" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.approve")}</Button>
                        <Button size="sm" variant="outline" onClick={() => decideLeave.run({ id: r.id, action: "reject" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.reject")}</Button>
                      </>
                    )}
                    {(r.status === "pending" || r.status === "approved") && (
                      <Button size="sm" variant="ghost" onClick={() => decideLeave.run({ id: r.id, action: "cancel" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.cancel")}</Button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>

        {/* --- tasks --------------------------------------------------------- */}
        <TabsContent value="tasks" className="mt-4 space-y-4">
          <Card>
            <CardContent className="grid gap-3 pt-5 sm:grid-cols-2 lg:grid-cols-6 lg:items-end">
              <Field label={t("staff.taskTitleLabel")}>
                <Input value={taskTitle} onChange={(e) => setTaskTitle(e.target.value)} maxLength={200} />
              </Field>
              <Field label={t("staff.taskDescLabel")}>
                <Input value={taskDesc} onChange={(e) => setTaskDesc(e.target.value)} />
              </Field>
              <Field label={t("staff.taskAssignee")}>
                <Select value={taskAssignee} onChange={(e) => setTaskAssignee(e.target.value)}>
                  <option value="">{t("staff.taskUnassigned")}</option>
                  {(members.data ?? []).map((mb) => (
                    <option key={mb.user_id} value={mb.user_id}>{mb.full_name || mb.display_name || mb.email}</option>
                  ))}
                </Select>
              </Field>
              <Field label={t("staff.taskPriority")}>
                <Select value={taskPriority} onChange={(e) => setTaskPriority(e.target.value)}>
                  <option value="low">{t("staff.prioLow")}</option>
                  <option value="normal">{t("staff.prioNormal")}</option>
                  <option value="high">{t("staff.prioHigh")}</option>
                </Select>
              </Field>
              <Field label={t("staff.taskDue")}>
                <Input type="datetime-local" value={taskDue} onChange={(e) => setTaskDue(e.target.value)} />
              </Field>
              <Button loading={addTask.pending} disabled={!taskTitle.trim()} onClick={() => addTask.run().then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>
                {t("staff.newTask")}
              </Button>
            </CardContent>
          </Card>

          <div className="flex items-center justify-between">
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              <input type="checkbox" className="h-4 w-4" checked={mineOnly} onChange={(e) => setMineOnly(e.target.checked)} />
              {t("staff.taskMineOnly")}
            </label>
          </div>

          {tasks.isLoading ? (
            <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
          ) : taskRows.length === 0 ? (
            <EmptyState icon={<ClipboardList className="h-8 w-8" />} title={t("staff.tasksEmpty")} description={t("staff.tasksEmptyDesc")} />
          ) : (
            <ul className="space-y-2">
              {taskRows.map((task) => (
                <li key={task.id} className={cn("flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-3", task.status === "done" && "opacity-70")}>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                      {task.title}
                      <Badge variant={statusBadgeVariant(task.status)}>{t(`staff.status${task.status === "in_progress" ? "InProgress" : task.status.charAt(0).toUpperCase() + task.status.slice(1)}`)}</Badge>
                      <Badge variant={task.priority === "high" ? "destructive" : task.priority === "low" ? "secondary" : "outline"}>
                        {t(`staff.prio${task.priority.charAt(0).toUpperCase()}${task.priority.slice(1)}`)}
                      </Badge>
                    </div>
                    <div className="mt-0.5 text-xs text-muted-foreground">
                      {task.assigned_to?.name || t("staff.taskUnassigned")}
                      {task.due_at ? ` · ${t("staff.taskDue")}: ${fmt(task.due_at)}` : ""}
                      {task.description ? ` · ${task.description}` : ""}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    {task.status === "todo" && (
                      <Button size="sm" variant="outline" onClick={() => setTaskStatus.run({ id: task.id, status: "in_progress" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.taskStart")}</Button>
                    )}
                    {(task.status === "todo" || task.status === "in_progress") && (
                      <Button size="sm" onClick={() => setTaskStatus.run({ id: task.id, status: "done" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.taskMarkDone")}</Button>
                    )}
                    {task.status === "done" && (
                      <Button size="sm" variant="ghost" onClick={() => setTaskStatus.run({ id: task.id, status: "todo" }).then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>{t("staff.taskMarkTodo")}</Button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>

        {/* --- handover ------------------------------------------------------ */}
        <TabsContent value="handover" className="mt-4 space-y-4">
          <Card>
            <CardContent className="space-y-3 pt-5">
              <Field label={t("staff.noteBody")}>
                <Textarea rows={3} value={noteBody} onChange={(e) => setNoteBody(e.target.value)} />
              </Field>
              <Button loading={postNote.pending} disabled={!noteBody.trim()} onClick={() => postNote.run().then(invalidateAll).catch((err) => apiToast(err, t("common.error")))}>
                <MessageSquareText className="mr-2 h-4 w-4" />{t("staff.newNote")}
              </Button>
            </CardContent>
          </Card>

          {notes.isLoading ? (
            <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
          ) : noteRows.length === 0 ? (
            <EmptyState icon={<NotebookPen className="h-8 w-8" />} title={t("staff.notesEmpty")} description={t("staff.notesEmptyDesc")} />
          ) : (
            <ul className="space-y-2">
              {noteRows.map((n) => (
                <li key={n.id} className="rounded-md border bg-card p-3">
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    {n.author?.name || n.author?.email} · {fmt(n.created_at)}
                  </div>
                  <div className="mt-1 whitespace-pre-wrap text-sm">{n.body}</div>
                </li>
              ))}
            </ul>
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}

/** Minimal stand-in for useMutation (kept dependency-light): wraps an async
 * function with pending state and error propagation to the caller's catch. */
function useMutationLike<Args = void>(fn: (args: Args) => Promise<void>) {
  const [pending, setPending] = React.useState(false);
  const run = async (args: Args): Promise<void> => {
    setPending(true);
    try {
      await fn(args);
    } finally {
      setPending(false);
    }
  };
  return { run, pending };
}
