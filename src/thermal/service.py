from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import qrcode
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageFont
from pydantic import BaseModel, Field, ValidationError
from qrcode.image.svg import SvgPathImage

from . import __version__
from .config import CONFIG_PATH, DATA_DIR, Config
from .darkness import LEVELS, MAX_DARKNESS, MIN_DARKNESS, from_density
from .phone import (
    AccessMiddleware,
    PhoneServer,
    ensure_key,
    is_exposed,
    is_local,
    new_key,
    phone_urls,
)
from .print_queue import PrintQueue, QueuedPrint
from .printer import PrinterManager
from .render import STYLES, PrintRequest, TextStyle, render
from .transports import TransportError

log = logging.getLogger("thermal")

WEB_DIR = Path(__file__).parent / "web"

# Bump this when the web client depends on new renderer fields.  The browser
# uses it to warn when it is talking to an older, already-running daemon.
RENDER_FEATURES = [
    "fonts",
    "typography",
    "orientation",
    "drawings",
    "min_height",
    "auto_footer",
    "photo_mode",
    "darkness",
    "queue",
]


class DrawingShape(BaseModel):
    tool: Literal["pen", "line", "arrow", "rect", "ellipse", "triangle", "text"] = "pen"
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=6000)
    stroke_width: float = Field(default=2.0, ge=0.5, le=24.0)
    fill: bool = False
    text: str | None = Field(default=None, max_length=200)
    font_size: float = Field(default=16.0, ge=6.0, le=72.0)


class PrintPayload(BaseModel):
    message: str = Field(default="", max_length=8000)
    title: str | None = Field(default=None, max_length=200)
    style: Literal["note", "receipt", "quote", "sticker", "task"] = "note"
    footer: str | None = Field(default=None, max_length=500)
    qr: str | None = Field(default=None, max_length=900)
    image_base64: str | None = None
    invert_image: bool = False
    copies: int = Field(default=1, ge=1, le=5)
    dry_run: bool = False
    darkness: int | None = Field(default=None, ge=MIN_DARKNESS, le=MAX_DARKNESS)
    density: int | None = Field(default=None, ge=0, le=2, description="Old name for darkness.")
    feed_dots: int | None = Field(default=None, ge=0, le=255)
    label_mode: bool | None = None
    source: str | None = Field(default="web", max_length=100)
    auto_footer: bool = True
    photo_mode: bool = True

    orientation: Literal["horizontal", "vertical"] = "horizontal"
    font_family: str | None = Field(default=None, max_length=200)
    font_size: int = Field(default=16, ge=8, le=48)
    font_weight: int = Field(default=400, ge=100, le=950)
    font_italic: bool = False
    font_underline: bool = False
    font_uppercase: bool = False
    text_align: Literal["left", "center", "right"] = "left"
    letter_spacing: float = Field(default=0.0, ge=-4.0, le=20.0)
    line_spacing: float = Field(default=1.0, ge=0.6, le=2.5)
    drawings: list[DrawingShape] = Field(default_factory=list, max_length=250)
    min_height: int = Field(default=0, ge=0, le=6000)
    saved_style: bool = Field(
        default=False, description="Fill in text settings that are not given from the web app's."
    )


class ConnectPayload(BaseModel):
    transport: str | None = None
    protocol: str | None = None
    address: str | None = None
    name: str | None = None
    persist: bool = True


class JobPatch(BaseModel):
    saved: bool


class PhonePayload(BaseModel):
    enabled: bool
    reset: bool = False


class ConfigPatch(BaseModel):
    transport: str | None = None
    protocol: str | None = None
    device_name: str | None = None
    device_address: str | None = None
    width_px: int | None = Field(default=None, ge=128, le=832)
    darkness: int | None = Field(default=None, ge=MIN_DARKNESS, le=MAX_DARKNESS)
    feed_dots: int | None = Field(default=None, ge=0, le=255)
    label_mode: bool | None = None
    chunk_size: int | None = Field(default=None, ge=20, le=512)
    chunk_delay_ms: int | None = Field(default=None, ge=0, le=1000)
    service_uuid: str | None = None
    write_uuid: str | None = None
    notify_uuid: str | None = None
    data_uuid: str | None = None
    serial_port: str | None = None
    baudrate: int | None = Field(default=None, ge=1200, le=921600)
    auto_connect: bool | None = None
    web_prefs: dict[str, str | bool | int | float] | None = Field(default=None, max_length=40)


def _decode_image(value: str) -> Image.Image:
    raw = value
    if "," in raw and raw.strip().lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid image_base64: {exc}") from exc
    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Image is larger than 12 MB")
    try:
        return Image.open(io.BytesIO(data))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Could not decode image: {exc}") from exc


def _qr_svg(data: str) -> str:
    image = qrcode.make(data, image_factory=SvgPathImage, border=2)
    return image.to_string(encoding="unicode")


# Web app setting -> print request field.
_STYLE_PREFS = {
    "fontFamily": "font_family",
    "fontSize": "font_size",
    "fontWeight": "font_weight",
    "textAlign": "text_align",
    "letterSpacing": "letter_spacing",
    "lineSpacing": "line_spacing",
    "orientation": "orientation",
    "autoFooter": "auto_footer",
    "photoMode": "photo_mode",
}


def _with_saved_style(payload: PrintPayload, config: Config) -> PrintPayload:
    if not payload.saved_style:
        return payload
    values = {
        field: config.web_prefs[pref]
        for pref, field in _STYLE_PREFS.items()
        if config.web_prefs.get(pref) not in (None, "") and field not in payload.model_fields_set
    }
    try:
        return PrintPayload.model_validate({**payload.model_dump(exclude_unset=True), **values})
    except ValidationError:
        return payload  # Stale settings should not stop a print.


def _reusable(payload: PrintPayload) -> dict[str, Any] | None:
    """What to keep so the print can be repeated or edited later."""
    if len(payload.image_base64 or "") > 4 * 1024 * 1024:
        return None
    # Darkness and feed are left out so a reprint uses the current settings.
    return payload.model_dump(
        mode="json",
        exclude={"copies", "dry_run", "min_height", "darkness", "density", "feed_dots", "saved_style"},
    )


def _request_from_payload(payload: PrintPayload, config: Config) -> PrintRequest:
    image = _decode_image(payload.image_base64) if payload.image_base64 else None
    darkness = payload.darkness
    if darkness is None:
        darkness = config.darkness if payload.density is None else from_density(payload.density)
    return PrintRequest(
        message=payload.message,
        title=payload.title,
        style=payload.style,
        footer=payload.footer,
        qr=payload.qr,
        image=image,
        invert_image=payload.invert_image,
        width_px=config.width_px,
        darkness=darkness,
        feed_dots=config.feed_dots if payload.feed_dots is None else payload.feed_dots,
        label_mode=config.label_mode if payload.label_mode is None else payload.label_mode,
        source=payload.source,
        auto_footer=payload.auto_footer,
        photo_mode=payload.photo_mode,
        orientation=payload.orientation,
        text=TextStyle(
            family=payload.font_family or None,
            size=payload.font_size,
            weight=payload.font_weight,
            italic=payload.font_italic,
            underline=payload.font_underline,
            uppercase=payload.font_uppercase,
            letter_spacing=payload.letter_spacing,
            line_spacing=payload.line_spacing,
            align=payload.text_align,
        ),
        drawings=[shape.model_dump() for shape in payload.drawings],
        min_height=payload.min_height,
    )


def create_app(
    *,
    config: Config | None = None,
    mock: bool = False,
    data_dir: Path | None = None,
) -> FastAPI:
    cfg = config or Config.load()
    if mock:
        cfg.transport = "mock"
    if data_dir:
        # HistoryStore and the font catalog read from module constants; point
        # them at the test/temporary directory.
        import thermal.fonts as fonts_module
        import thermal.history as history_module
        import thermal.transports.mock as mock_module

        history_module.DATA_DIR = data_dir
        fonts_module.DATA_DIR = data_dir
        mock_module.DATA_DIR = data_dir
        fonts_module.clear_catalog_cache()

    font_dir = (data_dir or DATA_DIR) / "fonts"
    manager = PrinterManager(cfg)
    queue = PrintQueue(manager)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.manager = manager
        queue.start()
        if cfg.phone_access or is_exposed(cfg):
            try:
                await phone.start()
            except OSError as exc:
                log.warning("Phone access is unavailable: %s", exc)
        if cfg.transport == "mock" or (cfg.auto_connect and (cfg.device_name or cfg.device_address)):
            async def connect_later() -> None:
                await asyncio.sleep(0.2)
                for attempt in range(3):
                    try:
                        await manager.connect(persist=False)
                        log.info(
                            "Connected to %s",
                            manager.transport.label if manager.transport else "printer",
                        )
                        return
                    except Exception as exc:
                        if attempt == 2:
                            log.warning("Auto-connect failed: %s", exc)
                        else:
                            await asyncio.sleep(1.5)

            app.state.connect_task = asyncio.create_task(connect_later())
        yield
        task = getattr(app.state, "connect_task", None)
        if task:
            task.cancel()
        await phone.stop()
        await queue.stop()
        await manager.close()

    app = FastAPI(
        title="Thermal Printer",
        version=__version__,
        description="Local bridge between coding agents and a tiny BLE thermal printer.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            f"http://{cfg.api_host}:{cfg.api_port}",
            "http://localhost:8787",
            "http://127.0.0.1:8787",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(AccessMiddleware, config=cfg)
    phone = PhoneServer(app, cfg)

    @app.exception_handler(TransportError)
    async def transport_error_handler(_request: Request, exc: TransportError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc), "kind": "printer"})

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "mock": cfg.transport == "mock",
            "features": RENDER_FEATURES,
        }

    @app.get("/api/status")
    async def status(refresh: bool = False) -> dict[str, Any]:
        return await manager.status(refresh=refresh)

    @app.get("/api/devices")
    async def devices(timeout: float = Query(default=8.0, ge=1.0, le=30.0)) -> dict[str, Any]:
        found = await manager.scan(timeout=timeout)
        return {"devices": [d.as_dict() for d in found]}

    @app.post("/api/scan")
    async def scan(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        timeout = float((payload or {}).get("timeout", 8.0))
        found = await manager.scan(timeout=max(1.0, min(30.0, timeout)))
        return {"devices": [d.as_dict() for d in found]}

    @app.post("/api/connect")
    async def connect(payload: ConnectPayload) -> dict[str, Any]:
        result = await manager.connect(
            transport=payload.transport,
            address=payload.address,
            name=payload.name,
            protocol=payload.protocol,
            persist=payload.persist,
        )
        return result

    @app.post("/api/disconnect")
    async def disconnect() -> dict[str, Any]:
        await manager.disconnect()
        return {"ok": True}

    @app.get("/api/config")
    async def get_config(request: Request) -> dict[str, Any]:
        return {
            "config": cfg.public(),
            "config_path": str(CONFIG_PATH),
            "data_dir": str(DATA_DIR),
            "styles": list(STYLES),
            "version": __version__,
            "features": RENDER_FEATURES,
            "darkness_levels": {number: item.name for number, item in LEVELS.items()},
            "local": is_local(request.scope),
        }

    @app.patch("/api/config")
    async def patch_config(payload: ConfigPatch) -> dict[str, Any]:
        values = payload.model_dump(exclude_none=True)
        for key, value in values.items():
            setattr(cfg, key, value)
        try:
            cfg.save_values(values)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail=f"Could not save config: {exc}") from exc
        return {"ok": True, "config": cfg.public(), "config_path": str(CONFIG_PATH)}

    @app.post("/api/preview")
    async def preview(payload: PrintPayload) -> Response:
        request = _request_from_payload(payload, cfg)
        try:
            rendered = render(request)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(
            content=rendered.png_bytes(),
            media_type="image/png",
            headers={
                "X-Print-Width": str(rendered.width),
                "X-Print-Height": str(rendered.height),
                "X-Print-Darkness": str(request.darkness),
                "X-Print-Feed": str(request.feed_dots),
                "X-Print-Mode": "photo" if rendered.image.mode != "1" else "mono",
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/print")
    async def print_job(payload: PrintPayload) -> dict[str, Any]:
        payload = _with_saved_style(payload, cfg)
        request = _request_from_payload(payload, cfg)
        try:
            result = await manager.print_request(
                request,
                dry_run=payload.dry_run,
                copies=payload.copies,
                payload=_reusable(payload),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return result

    def enqueue(payload: PrintPayload) -> dict[str, Any]:
        payload = _with_saved_style(payload, cfg)
        try:
            # Render once now so mistakes are reported straight away.
            render(_request_from_payload(payload, cfg))
            item = queue.add(
                QueuedPrint(
                    title=payload.title or "",
                    make_request=lambda: _request_from_payload(payload, cfg),
                    copies=payload.copies,
                    payload=_reusable(payload),
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return item.as_dict()

    @app.post("/api/queue")
    async def queue_print(payload: PrintPayload) -> dict[str, Any]:
        """Print as soon as the printer is ready, waiting for it if it is asleep."""
        return enqueue(payload)

    @app.get("/api/queue")
    async def list_queue() -> dict[str, Any]:
        return {"items": queue.list()}

    @app.delete("/api/queue/{item_id}")
    async def cancel_queued(item_id: str) -> dict[str, Any]:
        if not queue.cancel(item_id):
            raise HTTPException(status_code=409, detail="That print has already started or finished.")
        return {"ok": True}

    @app.get("/api/history")
    async def history(limit: int = Query(default=24, ge=1, le=200)) -> dict[str, Any]:
        return {"jobs": [record.as_dict() for record in manager.history.list(limit=limit)]}

    @app.get("/api/jobs/{job_id}/preview.png")
    async def job_preview(job_id: str) -> FileResponse:
        found = manager.history.get(job_id)
        if not found:
            raise HTTPException(status_code=404, detail="Job not found")
        _record, path = found
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})

    def stored_payload(job_id: str) -> dict[str, Any]:
        stored = manager.history.payload(job_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="This print can’t be repeated.")
        return stored

    @app.get("/api/jobs/{job_id}/request")
    async def job_request(job_id: str) -> dict[str, Any]:
        return stored_payload(job_id)

    @app.post("/api/jobs/{job_id}/print")
    async def reprint(job_id: str) -> dict[str, Any]:
        return enqueue(PrintPayload.model_validate(stored_payload(job_id)))

    @app.patch("/api/jobs/{job_id}")
    async def patch_job(job_id: str, payload: JobPatch) -> dict[str, Any]:
        record = manager.history.set_saved(job_id, payload.saved)
        if record is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return record.as_dict()

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str) -> dict[str, Any]:
        if not manager.history.delete(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": True}

    @app.get("/api/diagnostics")
    async def diagnostics() -> dict[str, Any]:
        try:
            return await manager.diagnostics()
        except TransportError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/templates")
    async def templates() -> dict[str, Any]:
        return {
            "styles": [
                {"id": "note", "name": "Note", "description": "Clean title + markdown body."},
                {"id": "receipt", "name": "Receipt", "description": "Monospace receipt with two-column lines."},
                {"id": "quote", "name": "Quote", "description": "Centered serif quote with attribution."},
                {"id": "task", "name": "Task list", "description": "Checkbox list with a title and date."},
                {"id": "sticker", "name": "Sticker", "description": "Auto-sized bold text inside a rounded border."},
            ],
            "samples": [
                {
                    "label": "Ship it",
                    "style": "note",
                    "title": "SHIPPED",
                    "message": "The feature is live.\n\n- tests pass\n- docs updated\n- no incidents (yet)",
                    "footer": "nice work",
                },
                {
                    "label": "Nice work",
                    "style": "quote",
                    "title": "A NOTE FROM YOUR AGENT",
                    "message": "Small steps, shipped consistently, beat big plans that never leave the notebook.",
                    "footer": "keep going",
                },
                {
                    "label": "TODO",
                    "style": "task",
                    "title": "TODAY",
                    "message": "[x] review the diff\n[ ] fix the flaky test\n[ ] take a walk",
                    "footer": "",
                },
                {
                    "label": "Big sticker",
                    "style": "sticker",
                    "title": "",
                    "message": "SHIP\nIT",
                    "footer": "",
                },
            ],
        }

    @app.get("/api/fonts")
    def fonts() -> dict[str, Any]:
        from .fonts import get_catalog

        catalog = get_catalog((str(font_dir),))
        families = catalog.payload()
        return {
            "families": families,
            "count": len(families),
            "defaults": [
                {"name": "", "label": "Default for style"},
            ],
        }

    @app.post("/api/fonts/upload")
    async def upload_font(file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        from .fonts import clear_catalog_cache

        original = Path(file.filename or "font.ttf")
        suffix = original.suffix.lower()
        if suffix not in {".ttf", ".otf", ".ttc", ".otc"}:
            raise HTTPException(
                status_code=422,
                detail="Font must be a .ttf, .otf, .ttc, or .otc file",
            )
        data = await file.read()
        if not data:
            raise HTTPException(status_code=422, detail="Font file is empty")
        if len(data) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Font file is larger than 25 MB")
        try:
            probe = ImageFont.truetype(io.BytesIO(data), 12)
            family, _style = probe.getname()
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Could not read font: {exc}") from exc

        try:
            font_dir.mkdir(parents=True, exist_ok=True)
            stem = re.sub(r"[^A-Za-z0-9._-]+", "-", original.stem).strip("-") or "font"
            target = font_dir / f"{stem}{suffix}"
            counter = 1
            while target.exists():
                target = font_dir / f"{stem}-{counter}{suffix}"
                counter += 1
            target.write_bytes(data)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not save font: {exc}") from exc

        clear_catalog_cache()
        return {
            "ok": True,
            "family": (family or stem).strip(),
            "file": target.name,
        }

    def require_local(request: Request) -> None:
        if not is_local(request.scope):
            raise HTTPException(
                status_code=403,
                detail="Phone access can only be changed on the computer running Thermal.",
            )

    def phone_state() -> dict[str, Any]:
        enabled = phone.running or is_exposed(cfg)
        urls = phone_urls(cfg) if enabled else []
        return {"enabled": enabled, "urls": urls, "qr": _qr_svg(urls[0]) if urls else None}

    @app.get("/api/phone")
    async def get_phone(request: Request) -> dict[str, Any]:
        require_local(request)
        return phone_state()

    @app.post("/api/phone")
    async def set_phone(payload: PhonePayload, request: Request) -> dict[str, Any]:
        require_local(request)
        if payload.reset:
            cfg.access_key = new_key()
            cfg.save_values({"access_key": cfg.access_key})
        try:
            if payload.enabled:
                await phone.start()
            else:
                await phone.stop()
        except OSError as exc:
            raise HTTPException(
                status_code=503, detail=f"Could not open the network port: {exc}"
            ) from exc
        cfg.phone_access = payload.enabled
        cfg.save_values({"phone_access": payload.enabled})
        return phone_state()

    @app.get("/manifest.webmanifest")
    async def manifest(request: Request) -> JSONResponse:
        # A Home Screen app on iOS does not share Safari's cookies, so it opens the pairing
        # link itself.  Only devices that already have the key can read this.
        start = "/" if is_local(request.scope) else f"/?key={ensure_key(cfg)}"
        return JSONResponse(
            {
                "name": "Thermal",
                "short_name": "Thermal",
                "start_url": start,
                "scope": "/",
                "display": "standalone",
                "background_color": "#f2f2f7",
                "theme_color": "#f2f2f7",
                "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}],
            },
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-store"},
        )

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    return app
