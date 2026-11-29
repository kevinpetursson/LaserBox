"""FastAPI web GUI for the box-insert prototype."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel

from insert_gen.kerf_test import export_kerf_dxf, export_kerf_svg
from insert_gen.material_test import MaterialTestSpec, export_material_lbrn2, material_plan
from insert_gen.laser import OpeningReport, build_panels, export_dxf, export_svg, panel_label
from insert_gen.mesh import build_print_parts, export_stl
from insert_gen.model import InsertParams, demo_params
from insert_gen.openings import parse_svg_outline

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"

app = FastAPI(title="Box Inserts Prototype", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


@app.get("/material-test", response_class=HTMLResponse)
def material_test_page() -> HTMLResponse:
    return HTMLResponse((STATIC / "material-test.html").read_text(encoding="utf-8"))


@app.get("/api/defaults")
def defaults() -> dict:
    return demo_params().model_dump()


def _num(value: float) -> float:
    return float(value)


def _poly(points) -> list:
    return [[_num(x), _num(y)] for x, y in points]


@app.post("/api/preview")
def preview(params: InsertParams) -> dict:
    """Assembled triangles for the 3D view and nested panels for the 2D drawing."""
    report = OpeningReport()
    panels = []
    for panel in build_panels(params, report):
        text, _font, anchor = panel_label(panel)
        panels.append(
            {
                "name": panel.name,
                "label": text,
                "label_at": [_num(anchor[0]), _num(anchor[1])],
                "origin": [_num(panel.origin[0]), _num(panel.origin[1])],
                "outline": _poly(panel.outline),
                "holes": [_poly(hole) for hole in panel.holes],
            }
        )
    triangles = []
    parts = []
    for name, tris in build_print_parts(params, report.users):
        parts.append({"name": name, "start": len(triangles), "count": len(tris)})
        for tri in tris:
            triangles.append([[_num(c) for c in vertex] for vertex in tri])
    return {
        "outer_length": params.outer_length,
        "outer_width": params.outer_width,
        "inner_length": params.inner_length,
        "inner_width": params.inner_width,
        "thickness": params.thickness,
        "height": params.height,
        "floor": params.floor,
        "panels": panels,
        "triangles": triangles,
        "parts": parts,
        "frames": report.frames,
        "openings": report.notes,
    }


class SvgBody(BaseModel):
    svg: str


@app.post("/api/opening-svg")
def opening_svg(body: SvgBody) -> dict:
    """Flatten one closed SVG shape into millimetre points around its center."""
    if len(body.svg) > 200_000:
        raise HTTPException(400, "That SVG is too large.")
    try:
        return parse_svg_outline(body.svg)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


ExportFmt = Literal["stl", "svg", "dxf"]


@app.post("/api/export/{fmt}")
def export(fmt: ExportFmt, params: InsertParams) -> Response:
    if fmt not in ("stl", "svg", "dxf"):
        raise HTTPException(400, f"Unknown format: {fmt}")
    suffix = f".{fmt}"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        out = Path(tmp.name)
    try:
        if fmt == "stl":
            export_stl(params, out)
            media = "model/stl"
            filename = "insert.stl"
        elif fmt == "svg":
            export_svg(params, out)
            media = "image/svg+xml"
            filename = "insert.svg"
        else:
            export_dxf(params, out)
            media = "application/dxf"
            filename = "insert.dxf"
        data = out.read_bytes()
    finally:
        out.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


KerfFmt = Literal["svg", "dxf"]


@app.post("/api/kerf-test/{fmt}")
def kerf_test(fmt: KerfFmt, params: InsertParams) -> Response:
    """A 50 mm finger-joint corner at several kerfs, for finding the laser kerf."""
    suffix = f".{fmt}"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        out = Path(tmp.name)
    try:
        if fmt == "svg":
            export_kerf_svg(params, out)
            media = "image/svg+xml"
        else:
            export_kerf_dxf(params, out)
            media = "application/dxf"
        data = out.read_bytes()
    finally:
        out.unlink(missing_ok=True)
    filename = f"kerf-test.{fmt}"
    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/material-test/preview")
def material_test_preview(spec: MaterialTestSpec) -> dict:
    """Sheet layout for the material-test page. The picture is not echoed back."""
    try:
        return material_plan(spec)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/material-test")
def material_test_file(spec: MaterialTestSpec) -> Response:
    """A LightBurn project of power, speed, and DPI patches."""
    try:
        data, filename = export_material_lbrn2(spec)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def main() -> None:
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8765, reload=False)


if __name__ == "__main__":
    main()
