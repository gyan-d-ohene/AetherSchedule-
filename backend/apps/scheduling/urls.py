"""scheduling.api URL wiring — included from config/urls.py with prefix /api/v1/.

Paths follow docs/CONTRACTS.md "scheduling.api" exactly. Org scope travels in
the query string / JSON body (``?org_slug=``) rather than the path, mirroring
the contract tables. ``bookings/export`` is declared BEFORE
``bookings/<uuid:booking_id>`` so the literal always wins.
"""
from django.urls import path

from apps.scheduling import api

urlpatterns = [
    # --- event types -------------------------------------------------------
    path("event-types", api.event_types_route),
    path("event-types/<uuid:event_type_id>", api.event_type_detail_route),  # GET/PATCH/DELETE
    path("event-types/<uuid:event_type_id>/restore", api.event_type_restore),
    path("event-types/<uuid:event_type_id>/archive", api.event_type_archive),
    path("event-types/<uuid:event_type_id>/duplicate", api.event_type_duplicate),
    path("event-types/<uuid:event_type_id>/transfer", api.event_type_transfer),
    # --- availability -------------------------------------------------------
    path("availability", api.availability_route),  # GET list / POST create
    path("availability/<uuid:schedule_id>", api.availability_update),
    path("availability/<uuid:schedule_id>/default", api.availability_set_default),
    path("availability/<uuid:schedule_id>/overrides", api.availability_add_override),
    path("availability/overrides/<int:override_id>", api.availability_delete_override),
    # --- blocked dates -------------------------------------------------------
    path("blocked-dates", api.blocked_dates_route),  # GET list / POST create
    path("blocked-dates/<int:blocked_id>", api.blocked_date_delete),
    # --- bookings -------------------------------------------------------------
    path("bookings", api.bookings_list),
    path("bookings/export", api.bookings_export),
    path("bookings/<uuid:booking_id>", api.booking_detail),
    path("bookings/<uuid:booking_id>/notes", api.booking_notes),
    path("bookings/<uuid:booking_id>/complete", api.booking_complete),
    path("bookings/<uuid:booking_id>/no-show", api.booking_no_show),
    path("bookings/<uuid:booking_id>/approve", api.booking_approve),
    path("bookings/<uuid:booking_id>/reschedule", api.booking_reschedule),
    path("bookings/<uuid:booking_id>/cancel", api.booking_cancel),
    path("bookings/<uuid:booking_id>/reassign", api.booking_reassign),
    path("bookings/<uuid:booking_id>/resend-confirmation", api.booking_resend_confirmation),
    path("bookings/<uuid:booking_id>/remove-attendee", api.booking_remove_attendee),
    # alias path the dashboard calls — same view, both paths stay registered
    path("bookings/<uuid:booking_id>/attendees/remove", api.booking_remove_attendee),
    path("bookings/<uuid:booking_id>/ics", api.booking_ics_download),
    path("bookings/<uuid:booking_id>/make-series", api.booking_make_series),
    # --- calendar -------------------------------------------------------------
    path("calendar", api.calendar_view),
    # --- waitlist ---------------------------------------------------------------
    path("waitlist", api.waitlist_list),
    path("waitlist/<uuid:entry_id>", api.waitlist_delete),
    path("waitlist/<uuid:entry_id>/promote", api.waitlist_promote),
    # --- series -------------------------------------------------------------------
    path("series", api.series_list),
    path("series/<uuid:series_id>", api.series_delete),
    # --- routing forms -------------------------------------------------------------
    path("routing-forms", api.routing_forms_route),
    path("routing-forms/<uuid:form_id>", api.routing_form_detail_route),  # PATCH/DELETE
    # --- customers -------------------------------------------------------------------
    path("customers", api.customers_list),
    path("customers/<str:email>", api.customer_detail),
    # --- resources -------------------------------------------------------------------
    path("resources", api.resources_route),
    path("resources/<uuid:resource_id>", api.resource_detail_route),  # PATCH/DELETE
    path("resources/<uuid:resource_id>/availability", api.resource_availability),
    path("resources/<uuid:resource_id>/overrides", api.resource_add_override),
    path("resources/<uuid:resource_id>/reservations", api.resource_reservations),
]
