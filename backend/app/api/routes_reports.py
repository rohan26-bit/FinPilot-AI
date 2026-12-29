# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Authenticated monthly report preview and PDF/Excel download endpoints."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import AuthenticatedPrincipal, get_current_principal
from backend.app.config.settings import get_settings
from backend.app.security.audit import write_audit_event
from shared.finance.dates import current_ist_date, parse_month_string
from shared.observability.metrics import get_metrics_registry
from shared.reporting import (
    IncompleteReportError,
    build_canonical_monthly_report,
    generate_monthly_pdf_bytes,
    generate_monthly_xlsx_bytes,
)

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _normalize_month(month: str | None) -> str:
    if not month:
        today = current_ist_date()
        return f"{today.year:04d}-{today.month:02d}"
    try:
        y, m = parse_month_string(month.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return f"{y:04d}-{m:02d}"


def _filename_stem(month_str: str) -> str:
    return f"FinPilot_Monthly_Report_{month_str.replace('-', '_')}"


async def _build_report(
    month_str: str,
    principal: AuthenticatedPrincipal,
    services: AppServices,
) -> dict[str, object]:
    try:
        return await build_canonical_monthly_report(
            mcp_manager=services.mcp_manager,
            user_id=principal.user_id,
            session_id=principal.session_id,
            user_full_name=principal.full_name,
            user_email=principal.email,
            month=month_str,
        )
    except IncompleteReportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/canonical")
async def get_canonical_report(
    month: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> Response:
    import json

    month_str = _normalize_month(month)
    report = await _build_report(month_str, principal, services)
    return Response(
        content=json.dumps(report, ensure_ascii=False),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store, private",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/export/pdf")
async def export_monthly_pdf(
    month: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> Response:
    month_str = _normalize_month(month)
    metrics = get_metrics_registry()
    settings = get_settings()
    t0 = time.perf_counter()
    try:
        report = await _build_report(month_str, principal, services)
        pdf_bytes = await asyncio.wait_for(
            asyncio.to_thread(generate_monthly_pdf_bytes, report),
            timeout=settings.report_timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        metrics.inc_counter("finpilot_report_exports_total", format="pdf", outcome="timeout")
        write_audit_event(
            actor_type="user",
            component="reports",
            event_type="report.export_failed",
            outcome="error",
            user_id=principal.user_id,
            session_id=principal.session_id,
            resource_type="report",
            resource_id=month_str,
            details={"month": month_str, "format": "pdf", "reason": "timeout"},
        )
        raise HTTPException(
            status_code=504, detail="PDF report generation timed out; please retry."
        ) from exc
    except HTTPException:
        metrics.inc_counter("finpilot_report_exports_total", format="pdf", outcome="error")
        write_audit_event(
            actor_type="user",
            component="reports",
            event_type="report.export_failed",
            outcome="error",
            user_id=principal.user_id,
            session_id=principal.session_id,
            resource_type="report",
            resource_id=month_str,
            details={"month": month_str, "format": "pdf"},
        )
        raise
    dt_ms = (time.perf_counter() - t0) * 1000.0
    metrics.observe("finpilot_report_generation_duration_ms", dt_ms, format="pdf")
    metrics.inc_counter("finpilot_report_exports_total", format="pdf", outcome="success")
    metrics.record_event(component="reports", event="report.export", outcome="success", duration_ms=dt_ms)
    filename = f"{_filename_stem(month_str)}.pdf"

    write_audit_event(
        actor_type="user",
        component="reports",
        event_type="report.exported_pdf",
        outcome="success",
        user_id=principal.user_id,
        session_id=principal.session_id,
        resource_type="report",
        resource_id=month_str,
        details={"month": month_str, "format": "pdf", "bytes": len(pdf_bytes)},
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/export/xlsx")
async def export_monthly_xlsx(
    month: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> Response:
    month_str = _normalize_month(month)
    metrics = get_metrics_registry()
    settings = get_settings()
    t0 = time.perf_counter()
    try:
        report = await _build_report(month_str, principal, services)
        xlsx_bytes = await asyncio.wait_for(
            asyncio.to_thread(generate_monthly_xlsx_bytes, report),
            timeout=settings.report_timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        metrics.inc_counter("finpilot_report_exports_total", format="xlsx", outcome="timeout")
        write_audit_event(
            actor_type="user",
            component="reports",
            event_type="report.export_failed",
            outcome="error",
            user_id=principal.user_id,
            session_id=principal.session_id,
            resource_type="report",
            resource_id=month_str,
            details={"month": month_str, "format": "xlsx", "reason": "timeout"},
        )
        raise HTTPException(
            status_code=504, detail="Excel report generation timed out; please retry."
        ) from exc
    except HTTPException:
        metrics.inc_counter("finpilot_report_exports_total", format="xlsx", outcome="error")
        write_audit_event(
            actor_type="user",
            component="reports",
            event_type="report.export_failed",
            outcome="error",
            user_id=principal.user_id,
            session_id=principal.session_id,
            resource_type="report",
            resource_id=month_str,
            details={"month": month_str, "format": "xlsx"},
        )
        raise
    dt_ms = (time.perf_counter() - t0) * 1000.0
    metrics.observe("finpilot_report_generation_duration_ms", dt_ms, format="xlsx")
    metrics.inc_counter("finpilot_report_exports_total", format="xlsx", outcome="success")
    metrics.record_event(component="reports", event="report.export", outcome="success", duration_ms=dt_ms)
    filename = f"{_filename_stem(month_str)}.xlsx"

    write_audit_event(
        actor_type="user",
        component="reports",
        event_type="report.exported_xlsx",
        outcome="success",
        user_id=principal.user_id,
        session_id=principal.session_id,
        resource_type="report",
        resource_id=month_str,
        details={"month": month_str, "format": "xlsx", "bytes": len(xlsx_bytes)},
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, private",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
