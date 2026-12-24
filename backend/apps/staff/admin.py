from django.contrib import admin

from apps.staff.models import HandoverNote, LeaveRequest, Shift, StaffTask


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "starts_at", "ends_at", "note", "created_by")
    search_fields = ("user__email", "org__name")
    list_filter = ("org",)


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "kind", "start_date", "end_date", "status", "reviewer", "reviewed_at")
    search_fields = ("user__email", "org__name")
    list_filter = ("kind", "status", "org")


@admin.register(StaffTask)
class StaffTaskAdmin(admin.ModelAdmin):
    list_display = ("title", "org", "assigned_to", "priority", "status", "due_at", "completed_at")
    search_fields = ("title", "org__name", "assigned_to__email")
    list_filter = ("priority", "status", "org")


@admin.register(HandoverNote)
class HandoverNoteAdmin(admin.ModelAdmin):
    list_display = ("org", "author", "shift", "created_at")
    search_fields = ("author__email", "org__name")
