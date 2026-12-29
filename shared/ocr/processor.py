# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Secure local CPU receipt validation, PDF rendering, and RapidOCR processor.

Enforces:
- Allowed formats strictly by file signature bytes (JPEG, PNG, WebP, PDF) — never trusts filename or MIME.
- Conservative limits: max 8 MiB upload, max 3 PDF pages, max 4096px edge / 16 MP decoded pixels.
- Rejects empty, corrupt, truncated, unsupported active content (HTML/SVG/XML/JS), and encrypted PDFs.
- Uses private generated temporary files deleted unconditionally on completion/failure/cancellation.
- Bounded concurrency semaphore and CPU-only ONNX Runtime (conserves GPU VRAM for Ollama).
- Image preprocessing retry (grayscale + autocontrast + 90/180/270 rotation) for low-contrast or rotated receipts.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from shared.observability.metrics import get_metrics_registry

MAX_RECEIPT_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_PDF_PAGES = 3
MAX_IMAGE_EDGE = 4096
MAX_IMAGE_PIXELS = 16_000_000
MAX_OCR_TEXT_CHARS = 8000

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_OCR_LOCK = threading.Lock()
_OCR_INSTANCE: Any = None
_OCR_INIT_MS: float = 0.0
_OCR_MAX_WORKERS = max(1, int(os.environ.get("OCR_MAX_WORKERS", "2")))
_OCR_MAX_QUEUED = max(1, int(os.environ.get("OCR_MAX_QUEUED", "4")))
_OCR_SEMAPHORE = threading.BoundedSemaphore(value=_OCR_MAX_WORKERS)
_OCR_WORKER_LOCK = threading.Lock()
_OCR_EXECUTOR: ThreadPoolExecutor | None = None
_OCR_ACTIVE_JOBS = 0
_OCR_QUEUED_JOBS = 0


class ReceiptValidationError(ValueError):
    """Raised when an uploaded receipt fails format, size, signature, or safety checks."""


class OCRBusyError(RuntimeError):
    """Raised when the bounded OCR worker queue is at capacity."""


class OCRCancelledError(RuntimeError):
    """Raised when an OCR job is cancelled due to timeout or shutdown."""


def _get_ocr_executor() -> ThreadPoolExecutor:
    global _OCR_EXECUTOR
    with _OCR_WORKER_LOCK:
        if _OCR_EXECUTOR is None:
            _OCR_EXECUTOR = ThreadPoolExecutor(
                max_workers=_OCR_MAX_WORKERS, thread_name_prefix="finpilot-ocr"
            )
        return _OCR_EXECUTOR


def get_ocr_worker_status() -> dict[str, Any]:
    """Return lightweight bounded OCR worker lifecycle telemetry."""
    with _OCR_WORKER_LOCK:
        active = _OCR_ACTIVE_JOBS
        queued = _OCR_QUEUED_JOBS
        running = _OCR_EXECUTOR is not None
    return {
        "available": True,
        "initialized": _OCR_INSTANCE is not None,
        "executor_running": running,
        "active_jobs": active,
        "queue_depth": queued,
        "max_workers": _OCR_MAX_WORKERS,
        "max_queued": _OCR_MAX_QUEUED,
    }


def shutdown_ocr_worker(*, wait: bool = False) -> None:
    """Shut down the dedicated OCR executor cleanly without leaking threads."""
    global _OCR_EXECUTOR
    with _OCR_WORKER_LOCK:
        ex = _OCR_EXECUTOR
        _OCR_EXECUTOR = None
    if ex is not None:
        ex.shutdown(wait=wait, cancel_futures=True)
    get_metrics_registry().set_gauge("finpilot_ocr_active_jobs", 0.0)
    get_metrics_registry().set_gauge("finpilot_ocr_queue_depth", 0.0)


@dataclass(slots=True)
class OCRResult:
    file_kind: str  # "jpeg" | "png" | "webp" | "pdf"
    page_count: int
    content_sha256: str
    raw_text: str
    lines: list[str]
    rotation_applied_deg: int
    init_ms: float
    processing_ms: float
    warnings: list[str] = field(default_factory=list)


def detect_file_signature(data: bytes) -> str:
    """Identify allowed file format strictly from magic bytes, rejecting active/unknown formats."""
    if not data:
        raise ReceiptValidationError("Uploaded receipt file is empty.")
    if len(data) > MAX_RECEIPT_BYTES:
        raise ReceiptValidationError(
            f"Uploaded file exceeds the {MAX_RECEIPT_BYTES // (1024 * 1024)} MiB limit."
        )
    head_l = data[:128].lstrip().lower()
    if head_l.startswith((b"<svg", b"<?xml", b"<!doctype", b"<html", b"<script")):
        raise ReceiptValidationError("Active document formats (SVG/HTML/XML) are not permitted.")

    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"%PDF-"):
        return "pdf"
    raise ReceiptValidationError(
        "Unsupported file type. Allowed formats are JPEG, PNG, WebP, and unencrypted PDF."
    )


def _get_ocr_engine() -> tuple[Any, float]:
    """Lazily initialize singleton CPU-only RapidOCR instance."""
    global _OCR_INSTANCE, _OCR_INIT_MS
    if _OCR_INSTANCE is None:
        with _OCR_LOCK:
            if _OCR_INSTANCE is None:
                t0 = time.perf_counter()
                from rapidocr_onnxruntime import RapidOCR

                _OCR_INSTANCE = RapidOCR()
                _OCR_INIT_MS = round((time.perf_counter() - t0) * 1000.0, 2)
    return _OCR_INSTANCE, _OCR_INIT_MS


def _load_and_validate_image(data: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        img2 = Image.open(io.BytesIO(data))
        img2 = ImageOps.exif_transpose(img2)
        w, h = img2.size
        if w <= 0 or h <= 0:
            raise ReceiptValidationError("Receipt image has invalid dimensions.")
        if w > MAX_IMAGE_EDGE or h > MAX_IMAGE_EDGE or (w * h) > MAX_IMAGE_PIXELS:
            raise ReceiptValidationError(
                f"Receipt image dimensions ({w}x{h}) exceed safety limits "
                f"(max {MAX_IMAGE_EDGE}px edge / {MAX_IMAGE_PIXELS} pixels)."
            )
        return img2.convert("RGB")
    except ReceiptValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ReceiptValidationError(f"Corrupt or unreadable image file: {exc}") from exc


def _render_pdf_pages(pdf_path: Path) -> list[Image.Image]:
    """Render up to MAX_PDF_PAGES from an unencrypted PDF using pypdfium2."""
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        msg = str(exc).lower()
        if "password" in msg or "encrypt" in msg:
            raise ReceiptValidationError(
                "Encrypted or password-protected PDF receipts are not supported."
            ) from exc
        raise ReceiptValidationError(f"Corrupt or unreadable PDF receipt: {exc}") from exc

    try:
        page_count = len(doc)
        if page_count < 1:
            raise ReceiptValidationError("PDF receipt contains no pages.")
        if page_count > MAX_PDF_PAGES:
            raise ReceiptValidationError(
                f"PDF receipt has {page_count} pages, exceeding the maximum of {MAX_PDF_PAGES} pages."
            )
        images: list[Image.Image] = []
        for idx in range(page_count):
            page = doc[idx]
            bitmap = page.render(scale=2.0)
            pil_img = bitmap.to_pil().convert("RGB")
            w, h = pil_img.size
            if w > MAX_IMAGE_EDGE or h > MAX_IMAGE_EDGE:
                pil_img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            images.append(pil_img)
            page.close()
        return images
    finally:
        doc.close()


def _run_rapid_ocr_on_image(engine: Any, img: Image.Image) -> tuple[list[str], float]:
    """Run RapidOCR on a PIL RGB image, returning (lines, avg_score)."""
    import numpy as np

    arr = np.array(img)
    result, _ = engine(arr)
    if not result:
        return [], 0.0
    lines: list[str] = []
    scores: list[float] = []
    for item in result:
        if len(item) >= 3:
            txt = str(item[1] or "").strip()
            if txt:
                lines.append(txt)
                try:
                    scores.append(float(item[2]))
                except (TypeError, ValueError):
                    pass
    avg_score = (sum(scores) / len(scores)) if scores else 0.0
    return lines, avg_score


def _enhance_contrast(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img)
    auto = ImageOps.autocontrast(gray, cutoff=1)
    return auto.convert("RGB")


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OCRCancelledError("OCR processing cancelled.")


def process_receipt_bytes(
    data: bytes,
    *,
    temp_root: Path | None = None,
    timeout_seconds: float = 25.0,
    cancel_event: threading.Event | None = None,
) -> OCRResult:
    """Validate uploaded bytes, run bounded CPU OCR via private temp storage, and always clean up."""
    file_kind = detect_file_signature(data)
    content_sha256 = hashlib.sha256(data).hexdigest()
    _check_cancelled(cancel_event)

    if not _OCR_SEMAPHORE.acquire(timeout=timeout_seconds):
        raise OCRBusyError("OCR processor is busy; please retry shortly.")

    private_dir: Path | None = None
    temp_file: Path | None = None
    t_proc = time.perf_counter()
    warnings: list[str] = []
    rotation_used = 0
    try:
        _check_cancelled(cancel_event)
        base_tmp = temp_root or Path(tempfile.gettempdir()) / "finpilot_receipts_tmp"
        base_tmp.mkdir(parents=True, exist_ok=True)
        private_dir = base_tmp / f"rx_{uuid.uuid4().hex}"
        private_dir.mkdir(parents=True, exist_ok=False)
        temp_file = private_dir / f"upload.{file_kind}"
        temp_file.write_bytes(data)

        if file_kind == "pdf":
            pages = _render_pdf_pages(temp_file)
        else:
            pages = [_load_and_validate_image(data)]

        _check_cancelled(cancel_event)
        engine, init_ms = _get_ocr_engine()
        all_lines: list[str] = []

        for page_idx, page_img in enumerate(pages):
            _check_cancelled(cancel_event)
            lines, score = _run_rapid_ocr_on_image(engine, page_img)

            # Retry with autocontrast if text is sparse or low score
            total_chars = sum(len(ln) for ln in lines)
            if total_chars < 20 or score < 0.65:
                _check_cancelled(cancel_event)
                enhanced = _enhance_contrast(page_img)
                e_lines, e_score = _run_rapid_ocr_on_image(engine, enhanced)
                if (sum(len(ln) for ln in e_lines) > total_chars + 8) or (e_score > score + 0.08 and len(e_lines) >= len(lines)):
                    lines, score = e_lines, e_score
                    total_chars = sum(len(ln) for ln in lines)
                    warnings.append(f"Contrast enhancement applied on page {page_idx + 1}.")

            # Retry rotations (90/180/270) only when page 1 appears very sparse or garbled
            if page_idx == 0 and (total_chars < 18 or score < 0.55):
                best_lines, best_score, best_deg = lines, score, 0
                for deg in (90, 270, 180):
                    _check_cancelled(cancel_event)
                    rot_img = page_img.rotate(deg, expand=True)
                    r_lines, r_score = _run_rapid_ocr_on_image(engine, rot_img)
                    r_chars = sum(len(ln) for ln in r_lines)
                    if r_chars > sum(len(ln) for ln in best_lines) + 10 or (
                        r_score > best_score + 0.12 and r_chars >= 15
                    ):
                        best_lines, best_score, best_deg = r_lines, r_score, deg
                if best_deg != 0:
                    lines = best_lines
                    rotation_used = best_deg
                    warnings.append(f"Rotated image by {best_deg}° during OCR.")

            all_lines.extend(lines)

        raw_text = "\n".join(all_lines)[:MAX_OCR_TEXT_CHARS]
        if not raw_text.strip():
            warnings.append("No readable text detected; please enter receipt details manually.")
        processing_ms = round((time.perf_counter() - t_proc) * 1000.0, 2)
        return OCRResult(
            file_kind=file_kind,
            page_count=len(pages),
            content_sha256=content_sha256,
            raw_text=raw_text,
            lines=all_lines,
            rotation_applied_deg=rotation_used,
            init_ms=init_ms,
            processing_ms=processing_ms,
            warnings=warnings,
        )
    finally:
        # Temp dir lives strictly inside the worker's finally block so it is never deleted
        # prematurely while PDFium/OCR still reads it, and is always cleaned on exit/cancel.
        if temp_file is not None:
            try:
                if temp_file.exists():
                    os.remove(temp_file)
            except OSError:
                pass
        if private_dir is not None and private_dir.exists():
            shutil.rmtree(private_dir, ignore_errors=True)
        _OCR_SEMAPHORE.release()


async def submit_receipt_ocr_async(
    data: bytes,
    *,
    timeout_seconds: float = 35.0,
    temp_root: Path | None = None,
) -> OCRResult:
    """Run receipt OCR on the bounded dedicated executor with cooperative cancellation."""
    global _OCR_ACTIVE_JOBS, _OCR_QUEUED_JOBS
    metrics = get_metrics_registry()
    with _OCR_WORKER_LOCK:
        if _OCR_QUEUED_JOBS >= _OCR_MAX_QUEUED:
            metrics.inc_counter("finpilot_ocr_jobs_total", outcome="rejected")
            raise OCRBusyError("OCR queue is currently full; please retry shortly.")
        _OCR_QUEUED_JOBS += 1
        metrics.set_gauge("finpilot_ocr_queue_depth", float(_OCR_QUEUED_JOBS))

    cancel_event = threading.Event()
    executor = _get_ocr_executor()
    started_in_worker = False
    t0 = time.perf_counter()

    def _run_job() -> OCRResult:
        nonlocal started_in_worker
        global _OCR_ACTIVE_JOBS, _OCR_QUEUED_JOBS
        with _OCR_WORKER_LOCK:
            _OCR_QUEUED_JOBS = max(0, _OCR_QUEUED_JOBS - 1)
            _OCR_ACTIVE_JOBS += 1
            started_in_worker = True
            metrics.set_gauge("finpilot_ocr_queue_depth", float(_OCR_QUEUED_JOBS))
            metrics.set_gauge("finpilot_ocr_active_jobs", float(_OCR_ACTIVE_JOBS))
        try:
            return process_receipt_bytes(
                data,
                temp_root=temp_root,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
            )
        finally:
            with _OCR_WORKER_LOCK:
                _OCR_ACTIVE_JOBS = max(0, _OCR_ACTIVE_JOBS - 1)
                metrics.set_gauge("finpilot_ocr_active_jobs", float(_OCR_ACTIVE_JOBS))

    future: Future[OCRResult] = executor.submit(_run_job)
    wrapped = asyncio.wrap_future(future)
    try:
        res = await asyncio.wait_for(wrapped, timeout=timeout_seconds)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        metrics.observe("finpilot_ocr_processing_duration_ms", dt_ms)
        metrics.inc_counter("finpilot_ocr_jobs_total", outcome="success")
        metrics.record_event(component="ocr", event="receipt.ocr", outcome="success", duration_ms=dt_ms)
        return res
    except asyncio.TimeoutError:
        cancel_event.set()
        if not started_in_worker and future.cancel():
            with _OCR_WORKER_LOCK:
                _OCR_QUEUED_JOBS = max(0, _OCR_QUEUED_JOBS - 1)
                metrics.set_gauge("finpilot_ocr_queue_depth", float(_OCR_QUEUED_JOBS))
        dt_ms = (time.perf_counter() - t0) * 1000.0
        metrics.observe("finpilot_ocr_processing_duration_ms", dt_ms)
        metrics.inc_counter("finpilot_ocr_jobs_total", outcome="timeout")
        metrics.record_event(component="ocr", event="receipt.ocr", outcome="timeout", duration_ms=dt_ms, error_class="TimeoutError")
        raise
    except asyncio.CancelledError:
        cancel_event.set()
        if not started_in_worker and future.cancel():
            with _OCR_WORKER_LOCK:
                _OCR_QUEUED_JOBS = max(0, _OCR_QUEUED_JOBS - 1)
                metrics.set_gauge("finpilot_ocr_queue_depth", float(_OCR_QUEUED_JOBS))
        metrics.inc_counter("finpilot_ocr_jobs_total", outcome="cancelled")
        raise
    except ReceiptValidationError:
        metrics.inc_counter("finpilot_ocr_jobs_total", outcome="rejected")
        raise
    except Exception as exc:
        dt_ms = (time.perf_counter() - t0) * 1000.0
        metrics.observe("finpilot_ocr_processing_duration_ms", dt_ms)
        metrics.inc_counter("finpilot_ocr_jobs_total", outcome="failed")
        metrics.record_event(component="ocr", event="receipt.ocr", outcome="error", duration_ms=dt_ms, error_class=type(exc).__name__)
        raise
