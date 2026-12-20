"""A LightBurn sheet for finding power, speed, and line interval.

Power increases to the right. Speed increases upward, so the top row is the
fastest. On an engrave, each cell is one tall rectangle split into the DPI
bands, coarse at the top of the cell. A picture can be cut into the same
bands, one strip per DPI, so the strips sit in that one grid.

Each speed and interval is one layer with max power 100% and min power 0%.
The number on a column is that patch's Power Scale, which is the percent the
laser runs. Words and the border are a separate line layer, so they can be
turned down without changing the patches. Speed is stored in millimetres per
second, which is what a LightBurn file uses. The labels use the unit chosen
on the page.

The round is a different sheet: one grayscale ring, one speed, and one
interval. The supplied wheel is the tone sample. A black pixel is full power
and a white pixel does not fire. Power, speed, and DPI are drawn in the hole.
"""

from __future__ import annotations

import base64
import math
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Literal
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field, field_validator, model_validator

TestMode = Literal["engrave", "image", "cut", "tone"]
SpeedUnit = Literal["mm/min", "mm/s"]
ImageMode = Literal["stucki", "jarvis", "grayscale", "threshold"]

MAX_TEST_LAYERS = 29
PAD = 4.0
TITLE_H = 4.2
SUB_H = 3.0
TITLE_GAP = 1.2
AFTER_TITLE = 3.0
POWER_H = 4.0
BORDER = 1.2
SUB_LINE = 2.4
SUB_LINE_GAP = 0.4


class MaterialTestSpec(BaseModel):
    """Ranges for one material-test sheet."""

    name: str = "material-test"
    material: str = ""
    mode: TestMode = "engrave"
    power_min: float = Field(20, ge=0, le=100)
    power_max: float = Field(80, ge=0, le=100)
    power_count: int = Field(4, ge=1, le=10)
    speed_min: float = Field(3000, gt=0, le=200_000)
    speed_max: float = Field(9000, gt=0, le=200_000)
    speed_count: int = Field(4, ge=1, le=10)
    speed_unit: SpeedUnit = "mm/min"
    dpis: List[float] = Field(default_factory=lambda: [254.0, 318.0, 423.0])
    cell_w: float = Field(10, ge=4, le=40)
    cell_h: float = Field(3.3, ge=1, le=120)
    gap: float = Field(2, ge=0.4, le=12)
    passes: int = Field(1, ge=1, le=20)
    label_power: float = Field(18, ge=0.1, le=100)
    label_speed: float = Field(2000, gt=0, le=200_000)
    image_mode: ImageMode = "stucki"
    image_split: bool = True
    image_png: str | None = None
    image_strips: List[str] | None = None
    tone_size: float = Field(80, ge=30, le=180)

    @field_validator("name", "material")
    @classmethod
    def _short_text(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) > 80:
            raise ValueError("Use 80 characters or fewer for the name and the material.")
        return value

    @field_validator("dpis")
    @classmethod
    def _dpi_range(cls, value: List[float]) -> List[float]:
        if len(value) > 6:
            raise ValueError("Use at most 6 DPI values on one sheet.")
        for dpi in value:
            if dpi < 50 or dpi > 1200:
                raise ValueError("DPI has to be between 50 and 1200.")
        return value

    @field_validator("image_strips")
    @classmethod
    def _strip_count(cls, value: List[str] | None) -> List[str] | None:
        if value is not None and len(value) > 6:
            raise ValueError("Use at most 6 DPI strips.")
        return value

    @model_validator(mode="after")
    def _layer_budget(self) -> "MaterialTestSpec":
        if self.mode == "tone":
            if not chosen_dpis(self.dpis):
                raise ValueError("Pick a DPI for the round.")
            return self
        dpi_count = 1 if self.mode == "cut" else len(chosen_dpis(self.dpis))
        if self.mode != "cut" and dpi_count < 1:
            raise ValueError("Pick at least one DPI.")
        layers = self.speed_count * dpi_count
        if layers > MAX_TEST_LAYERS:
            raise ValueError(
                f"{layers} test layers is more than LightBurn keeps easy to edit. "
                "Use fewer speeds or fewer DPI values. 29 test layers is the limit."
            )
        return self


def chosen_dpis(values: List[float]) -> List[float]:
    """Unique DPI values, coarse to fine."""
    ordered: List[float] = []
    for dpi in sorted(values):
        if all(abs(dpi - kept) >= 0.05 for kept in ordered):
            ordered.append(float(dpi))
    return ordered


def spread(low: float, high: float, count: int) -> List[float]:
    """`count` values from `low` to `high`, inclusive."""
    low = float(low)
    high = float(high)
    if high < low:
        low, high = high, low
    if count <= 1:
        return [low]
    step = (high - low) / (count - 1)
    return [low + step * index for index in range(count)]


def pretty(value: float) -> str:
    """A short number for a label. Whole numbers stay whole."""
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def interval_mm(dpi: float) -> float:
    return 25.4 / dpi


def safe_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(". ")
    return (cleaned or "material-test")[:80]


def _mm_per_sec(speed: float, unit: SpeedUnit) -> float:
    if unit == "mm/min":
        return speed / 60.0
    return speed


def _label_width(text: str, height: float) -> float:
    return max(1, len(text)) * height * 0.58


def _fit_text(text: str, height: float, width: float, floor: float = 2.0) -> float:
    if _label_width(text, height) <= width:
        return height
    return max(floor, width / (max(1, len(text)) * 0.58))


def _wrap_phrases(text: str, height: float, width: float) -> list[str]:
    """Break a description on the dot separators so a narrow sheet can use two lines."""
    parts = [part.strip() for part in text.split(" · ") if part.strip()]
    lines: list[str] = []
    current = ""
    for part in parts:
        trial = part if not current else f"{current} · {part}"
        if _label_width(trial, height) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = part
    if current:
        lines.append(current)
    return lines or [text]


@dataclass
class Patch:
    left: float
    bottom: float
    w: float
    h: float
    power: float
    speed_mm_s: float
    cut_index: int
    strip: int = 0
    tone: float = 0.0


@dataclass
class SheetLabel:
    text: str
    x: float
    y: float
    h: float


@dataclass
class TestLayer:
    index: int
    name: str
    kind: str
    speed_mm_s: float
    min_power: float
    max_power: float
    passes: int
    priority: int
    interval: float | None = None
    dpi: float | None = None
    dither: str | None = None


@dataclass
class Sheet:
    width: float
    height: float
    style: str
    summary: str
    detail: str
    notes: List[str]
    patches: List[Patch] = field(default_factory=list)
    labels: List[SheetLabel] = field(default_factory=list)
    layers: List[TestLayer] = field(default_factory=list)
    border: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    filename: str = "material-test.lbrn2"
    picture: str = ""


def build_sheet(spec: MaterialTestSpec) -> Sheet:
    """Lay out the sheet in millimetres, origin at the bottom left, Y upward."""
    powers = spread(spec.power_min, spec.power_max, spec.power_count)
    speeds = spread(spec.speed_min, spec.speed_max, spec.speed_count)
    speed_rows = list(reversed(speeds))
    banded = spec.mode != "cut"
    dpis = chosen_dpis(spec.dpis) if banded else []
    bands: List[float | None] = dpis if dpis else [None]
    n_bands = len(bands)
    band_h = spec.cell_h
    cell_h = band_h * n_bands
    n_p = len(powers)
    n_s = len(speed_rows)
    unit = spec.speed_unit
    speed_text_h = min(3.2, cell_h * 0.72)
    speed_col = max(
        _label_width(unit, 2.2),
        max(_label_width(pretty(speed), speed_text_h) for speed in speed_rows),
    ) + 1.2
    if banded:
        dpi_h = min(2.4, band_h * 0.8)
        if band_h >= 2.2:
            dpi_samples = [pretty(dpi) for dpi in dpis]
        else:
            dpi_samples = [" ".join(pretty(dpi) for dpi in dpis)]
        if not dpi_samples:
            dpi_samples = ["DPI"]
        dpi_col = max(
            _label_width("DPI", 2.4),
            max(_label_width(text, dpi_h) for text in dpi_samples),
        ) + 1.2
    else:
        dpi_col = 0.0
    grid_w = speed_col + dpi_col + n_p * spec.cell_w + (n_p - 1) * spec.gap
    grid_h = n_s * cell_h + (n_s - 1) * spec.gap
    title = spec.material or "Material test"
    if spec.mode == "image":
        mode_word = "Split picture" if spec.image_split else "Picture"
    elif spec.mode == "cut":
        mode_word = "Cut"
    else:
        mode_word = "Fill"
    pass_word = "1 pass" if spec.passes == 1 else f"{spec.passes} passes"
    style_name = {
        "stucki": "Stucki dither",
        "jarvis": "Jarvis dither",
        "grayscale": "Grayscale",
        "threshold": "Threshold",
    }[spec.image_mode]
    if spec.mode == "image":
        subtitle = f"{style_name} · {pass_word}"
    elif banded:
        subtitle = f"{mode_word} · {pass_word}"
    else:
        subtitle = f"{mode_word} · {pass_word} · fast on top · low power on the left"
    sub_lines = _wrap_phrases(subtitle, SUB_LINE, grid_w)
    title_block = TITLE_H + TITLE_GAP + len(sub_lines) * SUB_LINE + (len(sub_lines) - 1) * SUB_LINE_GAP
    width = PAD + grid_w + PAD
    height = PAD + title_block + AFTER_TITLE + POWER_H + grid_h + PAD
    title_size = _fit_text(title, TITLE_H, grid_w)
    layers: List[TestLayer] = [
        TestLayer(
            index=0,
            name="Labels",
            kind="cut",
            speed_mm_s=_mm_per_sec(spec.label_speed, unit),
            min_power=0.0,
            max_power=spec.label_power,
            passes=1,
            priority=0,
        )
    ]
    layer_for: dict[tuple[float, float | None], int] = {}
    priority = 1
    next_vector = 1
    next_image = 0
    for dpi in bands:
        for speed in speed_rows:
            key = (speed, dpi)
            if key in layer_for:
                continue
            name = f"{pretty(speed)} {unit}"
            interval = None
            if dpi is not None:
                name = f"{name} · {pretty(dpi)} DPI"
                interval = interval_mm(dpi)
            kind = "image" if spec.mode == "image" else "cut" if spec.mode == "cut" else "scan"
            if kind == "image":
                index = next_image
                next_image += 1
            else:
                index = next_vector
                next_vector += 1
            layers.append(
                TestLayer(
                    index=index,
                    name=name,
                    kind=kind,
                    speed_mm_s=_mm_per_sec(speed, unit),
                    min_power=0.0,
                    max_power=100.0,
                    passes=spec.passes,
                    priority=priority,
                    interval=interval,
                    dpi=dpi,
                    dither=spec.image_mode if kind == "image" else None,
                )
            )
            layer_for[key] = index
            priority += 1

    labels: List[SheetLabel] = []
    patches: List[Patch] = []
    content_mid = PAD + grid_w / 2.0
    y = height - PAD
    labels.append(SheetLabel(title, content_mid, y - TITLE_H / 2.0, title_size))
    y -= TITLE_H + TITLE_GAP
    for line in sub_lines:
        labels.append(SheetLabel(line, content_mid, y - SUB_LINE / 2.0, _fit_text(line, SUB_LINE, grid_w, floor=1.4)))
        y -= SUB_LINE + SUB_LINE_GAP
    y += SUB_LINE_GAP
    y -= AFTER_TITLE

    labels.append(SheetLabel(unit, PAD + speed_col / 2.0, y - POWER_H / 2.0, _fit_text(unit, 2.2, speed_col - 0.6)))
    if banded:
        labels.append(SheetLabel("DPI", PAD + speed_col + dpi_col / 2.0, y - POWER_H / 2.0, _fit_text("DPI", 2.4, dpi_col - 0.6)))
    for column, power in enumerate(powers):
        text = f"{pretty(power)}%"
        left = PAD + speed_col + dpi_col + column * (spec.cell_w + spec.gap)
        labels.append(
            SheetLabel(
                text,
                left + spec.cell_w / 2.0,
                y - POWER_H / 2.0,
                _fit_text(text, 3.2, spec.cell_w - 0.4),
            )
        )
    y -= POWER_H
    grid_top = y
    for row, speed in enumerate(speed_rows):
        row_top = grid_top - row * (cell_h + spec.gap)
        row_bottom = row_top - cell_h
        labels.append(
            SheetLabel(
                pretty(speed),
                PAD + speed_col / 2.0,
                (row_top + row_bottom) / 2.0,
                _fit_text(pretty(speed), speed_text_h, speed_col - 0.6),
            )
        )
        mm_s = _mm_per_sec(speed, unit)
        for band_index, dpi in enumerate(bands):
            band_top = row_top - band_index * band_h
            band_bottom = band_top - band_h
            if dpi is not None and band_h >= 2.2:
                dpi_text = pretty(dpi)
                labels.append(
                    SheetLabel(
                        dpi_text,
                        PAD + speed_col + dpi_col / 2.0,
                        (band_top + band_bottom) / 2.0,
                        _fit_text(dpi_text, min(2.4, band_h * 0.8), dpi_col - 0.6),
                    )
                )
            elif dpi is not None and band_index == 0:
                dpi_text = " ".join(pretty(value) for value in bands if value is not None)
                labels.append(
                    SheetLabel(
                        dpi_text,
                        PAD + speed_col + dpi_col / 2.0,
                        (row_top + row_bottom) / 2.0,
                        _fit_text(dpi_text, min(2.2, cell_h * 0.7), dpi_col - 0.6),
                    )
                )
            cut_index = layer_for[(speed, dpi)]
            for column, power in enumerate(powers):
                left = PAD + speed_col + dpi_col + column * (spec.cell_w + spec.gap)
                patches.append(
                    Patch(
                        left=left,
                        bottom=band_bottom,
                        w=spec.cell_w,
                        h=band_h,
                        power=power,
                        speed_mm_s=mm_s,
                        cut_index=cut_index,
                        strip=band_index,
                    )
                )

    energies = [patch.power / patch.speed_mm_s if patch.speed_mm_s else 0.0 for patch in patches]
    low = min(energies) if energies else 0.0
    high = max(energies) if energies else 1.0
    span = high - low
    for patch, energy in zip(patches, energies):
        patch.tone = 0.55 if span < 1e-9 else (energy - low) / span

    test_layers = len(layers) - 1
    summary = f"{len(patches)} patches · {test_layers} layers · {pretty(width)} × {pretty(height)} mm"
    detail_speeds = ", ".join(pretty(speed) for speed in speed_rows)
    detail_powers = ", ".join(f"{pretty(power)}%" for power in powers)
    if dpis:
        detail_dpi = " · " + ", ".join(f"{pretty(dpi)} DPI" for dpi in dpis)
    else:
        detail_dpi = ""
    detail = f"{detail_powers}  ·  {detail_speeds} {unit}{detail_dpi}"
    notes: List[str] = []
    if width > 390 or height > 390:
        notes.append(
            "This sheet is over about 390 mm on one side. A Genmitsu L8 bed is about 400 mm, so fewer steps or a smaller patch will fit on one scrap."
        )
    if test_layers > 24:
        notes.append(
            f"{test_layers} test layers will open in LightBurn. Fewer speeds or DPI values are easier to edit later."
        )
    style = {"engrave": "fill", "image": "image", "cut": "line"}[spec.mode]
    return Sheet(
        width=width,
        height=height,
        style=style,
        summary=summary,
        detail=detail,
        notes=notes,
        patches=patches,
        labels=labels,
        layers=layers,
        border=(width / 2.0, height / 2.0, width - 2 * BORDER, height - 2 * BORDER),
        filename=f"{safe_filename(spec.name)}.lbrn2",
    )


# The top wedge, just clockwise of 12 o'clock, is split: 100% then 0%.
# The other wedges are 5% through 95% in 5% steps, still clockwise.
_WHEEL_LABELS = [(100, 3.5), (0, 12.0)]
_WHEEL_LABELS.extend((percent, 27.0 + 18.0 * index) for index, percent in enumerate(range(5, 100, 5)))

# 5-wide by 7-tall. Bit 4 is the left column.
_GLYPHS = {
    "0": (0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110),
    "1": (0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110),
    "2": (0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111),
    "3": (0b01110, 0b10001, 0b00001, 0b00110, 0b00001, 0b10001, 0b01110),
    "4": (0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010),
    "5": (0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110),
    "6": (0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110),
    "7": (0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000),
    "8": (0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
    "9": (0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100),
    "%": (0b11001, 0b11010, 0b00010, 0b00100, 0b01000, 0b01011, 0b10011),
    " ": (0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000),
    "-": (0b00000, 0b00000, 0b00000, 0b11111, 0b00000, 0b00000, 0b00000),
    ".": (0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b01100, 0b01100),
    "/": (0b00001, 0b00010, 0b00010, 0b00100, 0b01000, 0b01000, 0b10000),
    "D": (0b11110, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b11110),
    "I": (0b01110, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110),
    "P": (0b11110, 0b10001, 0b10001, 0b11110, 0b10000, 0b10000, 0b10000),
    "a": (0b00000, 0b00000, 0b01110, 0b00001, 0b01111, 0b10001, 0b01111),
    "e": (0b00000, 0b00000, 0b01110, 0b10001, 0b11111, 0b10000, 0b01110),
    "i": (0b00100, 0b00000, 0b01100, 0b00100, 0b00100, 0b00100, 0b01110),
    "m": (0b00000, 0b00000, 0b11010, 0b10101, 0b10101, 0b10101, 0b10101),
    "n": (0b00000, 0b00000, 0b10110, 0b11001, 0b10001, 0b10001, 0b10001),
    "o": (0b00000, 0b00000, 0b01110, 0b10001, 0b10001, 0b10001, 0b01110),
    "p": (0b00000, 0b00000, 0b11110, 0b10001, 0b10001, 0b11110, 0b10000),
    "r": (0b00000, 0b00000, 0b10110, 0b11001, 0b10000, 0b10000, 0b10000),
    "s": (0b00000, 0b00000, 0b01111, 0b10000, 0b01110, 0b00001, 0b11110),
    "w": (0b00000, 0b00000, 0b10001, 0b10001, 0b10101, 0b10101, 0b01010),
}


def _text_width(text: str, scale: int) -> int:
    if not text:
        return 0
    return len(text) * (6 * scale) - scale


def _blit(pixels: bytearray, width: int, height: int, text: str, cx: float, cy: float, scale: int) -> None:
    """Draw upright black text. cy is a screen coordinate, top of the image is 0."""
    left = int(round(cx - _text_width(text, scale) / 2))
    top = int(round(cy - (7 * scale) / 2))
    for index, char in enumerate(text):
        glyph = _GLYPHS.get(char, _GLYPHS[" "])
        origin_x = left + index * 6 * scale
        for row, bits in enumerate(glyph):
            for col in range(5):
                if not bits & (1 << (4 - col)):
                    continue
                for sy in range(scale):
                    yy = top + row * scale + sy
                    if yy < 0 or yy >= height:
                        continue
                    for sx in range(scale):
                        xx = origin_x + col * scale + sx
                        if 0 <= xx < width:
                            pixels[yy * width + xx] = 0


def _png_gray(width: int, height: int, pixels: bytes) -> bytes:
    return _png_pack(width, height, 0, b"", _rows_from_gray(width, pixels))


def _rows_from_gray(width: int, pixels: bytes) -> list[bytes]:
    return [bytes(pixels[y * width:(y + 1) * width]) for y in range(len(pixels) // width)]


def _png_pack(width: int, height: int, color: int, extra: bytes, rows: list[bytes]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    for row in rows:
        raw.append(0)
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)
    body = chunk(b"IHDR", ihdr)
    if extra:
        body += extra
    body += chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + body


def _png_unfilter(raw: bytes, width: int, height: int, stride: int) -> list[bytearray]:
    rows: list[bytearray] = []
    previous = bytearray(stride)
    cursor = 0
    for _y in range(height):
        if cursor + 1 + stride > len(raw):
            raise ValueError("That picture could not be read.")
        kind = raw[cursor]
        row = bytearray(raw[cursor + 1 : cursor + 1 + stride])
        cursor += 1 + stride
        if kind == 1:
            for x in range(stride):
                row[x] = (row[x] + (row[x - 1] if x else 0)) & 255
        elif kind == 2:
            for x in range(stride):
                row[x] = (row[x] + previous[x]) & 255
        elif kind == 3:
            for x in range(stride):
                left = row[x - 1] if x else 0
                row[x] = (row[x] + ((left + previous[x]) // 2)) & 255
        elif kind == 4:
            for x in range(stride):
                left = row[x - 1] if x else 0
                up_left = previous[x - 1] if x else 0
                row[x] = (row[x] + _paeth(left, previous[x], up_left)) & 255
        elif kind != 0:
            raise ValueError("That picture could not be read.")
        previous = bytearray(row)
        rows.append(row)
    if width < 1:
        raise ValueError("That picture could not be read.")
    return rows


def _luma(red: int, green: int, blue: int) -> int:
    return (77 * red + 150 * green + 29 * blue + 128) >> 8


def _over_white(gray: int, alpha: int) -> int:
    """A clear pixel does not fire, so it becomes white."""
    return (gray * alpha + 255 * (255 - alpha) + 127) // 255


def _to_gray_rows(rows: list[bytearray], width: int, color: int, palette: bytes, trns: bytes) -> list[bytes]:
    gray_rows: list[bytes] = []
    for row in rows:
        out = bytearray(width)
        if color == 0:
            out[:] = row[:width]
        elif color == 2:
            for x in range(width):
                i = x * 3
                out[x] = _luma(row[i], row[i + 1], row[i + 2])
        elif color == 4:
            for x in range(width):
                i = x * 2
                out[x] = _over_white(row[i], row[i + 1])
        elif color == 6:
            for x in range(width):
                i = x * 4
                out[x] = _over_white(_luma(row[i], row[i + 1], row[i + 2]), row[i + 3])
        else:
            for x in range(width):
                index = row[x]
                if index * 3 + 2 >= len(palette):
                    out[x] = 255
                    continue
                red, green, blue = palette[index * 3 : index * 3 + 3]
                alpha = trns[index] if index < len(trns) else 255
                out[x] = _over_white(_luma(red, green, blue), alpha)
        gray_rows.append(bytes(out))
    return gray_rows


def _flip_png_b64(text: str) -> str:
    """Store a grayscale picture bottom-up, which is how LightBurn reads an embedded image.

    The page sends a normal color PNG, with the first row at the top. LightBurn
    treats a color picture as color, and it reads the first row as the bottom.
    A gray pixel is the tone: 0 is full power and 255 does not fire.
    """
    raw = base64.b64decode(text)
    pos = 8
    width = height = bit = color = interlace = 0
    palette = b""
    trns = b""
    compressed = b""
    while pos + 8 <= len(raw):
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        tag = raw[pos + 4 : pos + 8]
        chunk = raw[pos + 8 : pos + 8 + length]
        if tag == b"IHDR":
            width, height, bit, color = struct.unpack(">IIBB", chunk[:10])
            interlace = chunk[12]
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"tRNS":
            trns = chunk
        elif tag == b"IDAT":
            compressed += chunk
        pos += 12 + length
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if bit != 8 or interlace != 0 or channels is None or width < 1 or height < 1 or not compressed:
        raise ValueError("That picture could not be read. Use a PNG, JPEG, or WebP.")
    try:
        rows = _png_unfilter(zlib.decompress(compressed), width, height, width * channels)
        gray = _to_gray_rows(rows, width, color, palette, trns)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("That picture could not be read.") from exc
    flipped = _png_pack(width, height, 0, b"", list(reversed(gray)))
    return base64.b64encode(flipped).decode("ascii")


def _paeth(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    if abs(estimate - left) <= abs(estimate - up) and abs(estimate - left) <= abs(estimate - up_left):
        return left
    if abs(estimate - up) <= abs(estimate - up_left):
        return up
    return up_left


def _load_tone_wheel() -> tuple[bytearray, int, float, float, float, float]:
    """The attached ring as opaque gray. A transparent pixel does not fire.

    Returns pixels, width, center x, center y, inner radius, and outer radius.
    The outer radius is what the Round size on the page measures.
    """
    raw_png = Path(__file__).with_name("tone_wheel.png").read_bytes()
    pos = 8
    width = height = 0
    palette = b""
    compressed = b""
    while pos < len(raw_png):
        length = struct.unpack(">I", raw_png[pos : pos + 4])[0]
        tag = raw_png[pos + 4 : pos + 8]
        chunk = raw_png[pos + 8 : pos + 8 + length]
        if tag == b"IHDR":
            width, height = struct.unpack(">II", chunk[:8])
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"IDAT":
            compressed += chunk
        pos += 12 + length
    inflated = zlib.decompress(compressed)
    rows: list[bytearray] = []
    previous = bytearray(width)
    cursor = 0
    for _y in range(height):
        kind = inflated[cursor]
        row = bytearray(inflated[cursor + 1 : cursor + 1 + width])
        cursor += 1 + width
        if kind == 1:
            for x in range(width):
                row[x] = (row[x] + (row[x - 1] if x else 0)) & 255
        elif kind == 2:
            for x in range(width):
                row[x] = (row[x] + previous[x]) & 255
        elif kind == 3:
            for x in range(width):
                left = row[x - 1] if x else 0
                row[x] = (row[x] + ((left + previous[x]) // 2)) & 255
        elif kind == 4:
            for x in range(width):
                left = row[x - 1] if x else 0
                up_left = previous[x - 1] if x else 0
                row[x] = (row[x] + _paeth(left, previous[x], up_left)) & 255
        elif kind != 0:
            raise RuntimeError("The round picture could not be read.")
        previous = bytearray(row)
        rows.append(row)
    pixels = bytearray(width * height)
    min_x = min_y = width
    max_x = max_y = 0
    for y, row in enumerate(rows):
        for x, index in enumerate(row):
            if index == 0:
                pixels[y * width + x] = 255
                continue
            pixels[y * width + x] = palette[index * 3]
            if x < min_x:
                min_x = x
            if y < min_y:
                min_y = y
            if x > max_x:
                max_x = x
            if y > max_y:
                max_y = y
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    inner = float(width)
    outer = 0.0
    for y in range(min_y, max_y + 1, 2):
        row = rows[y]
        for x in range(min_x, max_x + 1, 2):
            if row[x] == 0:
                continue
            distance = math.hypot(x - center_x, y - center_y)
            inner = min(inner, distance)
            outer = max(outer, distance)
    return pixels, width, center_x, center_y, inner, outer


_TONE_WHEEL: tuple[bytearray, int, float, float, float, float] | None = None


def _tone_wheel() -> tuple[bytearray, int, float, float, float, float]:
    global _TONE_WHEEL
    if _TONE_WHEEL is None:
        _TONE_WHEEL = _load_tone_wheel()
    return _TONE_WHEEL


def _center_scale(lines: list[str], limit: float) -> int:
    """Largest text scale whose widest line fits inside the hole."""
    for scale in range(6, 1, -1):
        if all(_text_width(line, scale) <= limit for line in lines):
            return scale
    return 2


def tone_png(diameter_mm: float, center_lines: list[str]) -> tuple[bytes, float]:
    """The attached ring, wedge percents outside it, and the settings in the hole.

    Returns the PNG and the width of that square in millimetres. The ring
    itself is `diameter_mm` across. Pixel 0 is 100% power and pixel 255 does
    not fire.
    """
    source, size, center_x, center_y, inner, outer = _tone_wheel()
    pixels = bytearray(source)
    label_r = outer + 42.0
    for percent, degrees in _WHEEL_LABELS:
        angle = math.radians(degrees)
        sine = math.sin(angle)
        cosine = math.cos(angle)
        _blit(
            pixels,
            size,
            size,
            f"{percent}%",
            center_x + sine * label_r,
            center_y - cosine * label_r,
            3,
        )
        for tick in range(int(outer) + 4, int(outer) + 18):
            tx = int(round(center_x + sine * tick))
            ty = int(round(center_y - cosine * tick))
            if 0 <= tx < size and 0 <= ty < size:
                pixels[ty * size + tx] = 0
    scale = _center_scale(center_lines, (inner - 16.0) * 2.0)
    line_h = 7 * scale
    gap = max(2, scale)
    block = len(center_lines) * line_h + max(0, len(center_lines) - 1) * gap
    top = center_y - block / 2.0 + line_h / 2.0
    for index, line in enumerate(center_lines):
        _blit(pixels, size, size, line, center_x, top + index * (line_h + gap), scale)
    image_mm = float(diameter_mm) * size / (2.0 * outer)
    return _png_gray(size, size, bytes(pixels)), image_mm


def build_tone_sheet(spec: MaterialTestSpec) -> Sheet:
    """One grayscale round, one speed, one interval. Percents are in the picture."""
    dpi = chosen_dpis(spec.dpis)[0]
    speed = min(spec.speed_min, spec.speed_max)
    unit = spec.speed_unit
    pass_word = "1 pass" if spec.passes == 1 else f"{spec.passes} passes"
    center_lines = [
        "Power 0-100%",
        f"{pretty(speed)} {unit}",
        f"{pretty(dpi)} DPI",
        pass_word,
    ]
    png, image_mm = tone_png(spec.tone_size, center_lines)
    title = spec.material or "Material test"
    title_size = _fit_text(title, TITLE_H, image_mm)
    width = PAD + image_mm + PAD
    height = PAD + TITLE_H + AFTER_TITLE + image_mm + PAD
    y = height - PAD
    labels = [SheetLabel(title, width / 2.0, y - TITLE_H / 2.0, title_size)]
    y -= TITLE_H + AFTER_TITLE
    image_bottom = y - image_mm
    mm_s = _mm_per_sec(speed, unit)
    interval = interval_mm(dpi)
    layers = [
        TestLayer(
            index=0,
            name="Labels",
            kind="cut",
            speed_mm_s=_mm_per_sec(spec.label_speed, unit),
            min_power=0.0,
            max_power=spec.label_power,
            passes=1,
            priority=0,
        ),
        TestLayer(
            index=0,
            name=f"Round · {pretty(speed)} {unit} · {pretty(dpi)} DPI",
            kind="image",
            speed_mm_s=mm_s,
            min_power=0.0,
            max_power=100.0,
            passes=spec.passes,
            priority=1,
            interval=interval,
            dpi=dpi,
            dither="grayscale",
        ),
    ]
    notes: List[str] = []
    if width > 390 or height > 390:
        notes.append(
            "This sheet is over about 390 mm on one side. A Genmitsu L8 bed is about 400 mm, so a smaller round will fit on one scrap."
        )
    summary = (
        f"{pretty(spec.tone_size)} mm round · {pretty(speed)} {unit} · "
        f"{pretty(dpi)} DPI · {pretty(width)} × {pretty(height)} mm"
    )
    detail = (
        "Grayscale 0% to 100% in steps of 5. The top wedge is 100% then 0%, "
        f"then 5% to 95% clockwise. {pretty(interval)} mm interval"
    )
    return Sheet(
        width=width,
        height=height,
        style="tone",
        summary=summary,
        detail=detail,
        notes=notes,
        patches=[
            Patch(
                left=PAD,
                bottom=image_bottom,
                w=image_mm,
                h=image_mm,
                power=100.0,
                speed_mm_s=mm_s,
                cut_index=0,
            )
        ],
        labels=labels,
        layers=layers,
        border=(width / 2.0, height / 2.0, width - 2 * BORDER, height - 2 * BORDER),
        filename=f"{safe_filename(spec.name)}.lbrn2",
        picture=base64.b64encode(png).decode("ascii"),
    )


def material_plan(spec: MaterialTestSpec) -> dict:
    """JSON the page draws. An uploaded picture stays in the browser."""
    sheet = build_tone_sheet(spec) if spec.mode == "tone" else build_sheet(spec)
    left, bottom, wide, high = _bounds_from_center(*sheet.border)
    plan = {
        "width": sheet.width,
        "height": sheet.height,
        "style": sheet.style,
        "split": spec.mode == "image" and spec.image_split,
        "stripCount": len(chosen_dpis(spec.dpis)) if spec.mode != "cut" else 1,
        "summary": sheet.summary,
        "detail": sheet.detail,
        "notes": sheet.notes,
        "filename": sheet.filename,
        "border": {"left": left, "bottom": bottom, "w": wide, "h": high},
        "patches": [
            {
                "left": patch.left,
                "bottom": patch.bottom,
                "w": patch.w,
                "h": patch.h,
                "tone": round(patch.tone, 4),
                "power": patch.power,
                "strip": patch.strip,
            }
            for patch in sheet.patches
        ],
        "labels": [
            {"text": label.text, "x": label.x, "y": label.y, "h": label.h}
            for label in sheet.labels
        ],
    }
    if sheet.picture:
        plan["picture"] = sheet.picture
    return plan


def _bounds_from_center(cx: float, cy: float, w: float, h: float) -> tuple[float, float, float, float]:
    return cx - w / 2.0, cy - h / 2.0, w, h


def _num(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    if text in ("", "-0"):
        return "0"
    return text


def _attr(value: str) -> str:
    return escape(value, {'"': "&quot;"})


def _png_base64(raw_text: str, missing: str) -> str:
    raw_text = "".join((raw_text or "").split())
    if raw_text.startswith("data:"):
        raw_text = raw_text.split(",", 1)[-1]
    if not raw_text:
        raise ValueError(missing)
    if not re.fullmatch(r"[A-Za-z0-9+/]+=*", raw_text):
        raise ValueError("That picture could not be read. Use a PNG, JPEG, or WebP.")
    try:
        raw = base64.b64decode(raw_text, validate=True)
    except Exception as exc:
        raise ValueError("That picture could not be read. Use a PNG, JPEG, or WebP.") from exc
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("That picture could not be read. Use a PNG, JPEG, or WebP.")
    if len(raw) > 12_000_000:
        raise ValueError("That picture is too large. Choose a smaller one.")
    return raw_text


def _picture_strips(spec: MaterialTestSpec, band_count: int) -> list[str]:
    """One PNG per DPI band, top of the picture first. An unsplit picture is repeated."""
    if not spec.image_split:
        return [_png_base64(spec.image_png or "", "Choose a picture for the image test.")] * band_count
    strips = spec.image_strips or []
    if len(strips) != band_count:
        raise ValueError(f"The picture needs {band_count} strips, one for each DPI.")
    return [
        _png_base64(strip, "One of the picture strips could not be read.")
        for strip in strips
    ]


def _setting_xml(layer: TestLayer) -> str:
    tag = "CutSetting_Img" if layer.kind == "image" else "CutSetting"
    type_name = {"scan": "Scan", "cut": "Cut", "image": "Image"}[layer.kind]
    fields: list[tuple[str, str]] = [
        ("index", str(layer.index)),
        ("name", _attr(layer.name)),
        ("priority", str(layer.priority)),
        ("minPower", _num(layer.min_power)),
        ("maxPower", _num(layer.max_power)),
        ("minPower2", _num(layer.min_power)),
        ("maxPower2", _num(layer.max_power)),
        ("speed", _num(layer.speed_mm_s)),
        ("enableLaser1", "1"),
        ("enableLaser2", "0"),
        ("numPasses", str(layer.passes)),
        ("bidir", "1"),
        ("crossHatch", "0"),
        ("overscan", "1" if layer.kind != "cut" else "0"),
        ("overscanPercent", "5" if layer.kind != "cut" else "0"),
        ("scanOpt", "individual"),
        ("angle", "0"),
        ("hide", "0"),
    ]
    if layer.interval is not None and layer.dpi is not None:
        fields.extend(
            [
                ("interval", _num(layer.interval)),
                ("dpi", _num(layer.dpi)),
                ("linkDPItoInterval", "1"),
            ]
        )
    if layer.kind == "image" and layer.dither:
        fields.extend(
            [
                ("ditherMode", layer.dither),
                ("passThrough", "0"),
            ]
        )
    lines = [f'<{tag} type="{type_name}">']
    lines.extend(f'  <{key} Value="{value}"/>' for key, value in fields)
    lines.append(f"</{tag}>")
    return "\n".join(lines)


def _xform(cx: float, cy: float) -> str:
    return f"<XForm>1 0 0 1 {_num(cx)} {_num(cy)}</XForm>"


def _png_pixels(picture: str) -> tuple[int, int]:
    raw = base64.b64decode(picture)
    return struct.unpack(">II", raw[16:24])


def _bitmap_xform(px_w: int, px_h: int, display_w: float, display_h: float, cx: float, cy: float) -> tuple[str, str, str]:
    """LightBurn keeps a picture at 96 dots per inch and scales it with the transform.

    The shape width is the pixel width at that resolution. Scaling it down to the
    patch afterwards keeps every pixel, instead of resampling the picture to the
    few dots that fit in the patch at 96 per inch.
    """
    native_w = px_w * 25.4 / 96.0
    native_h = px_h * 25.4 / 96.0
    sx = display_w / native_w if native_w else 1.0
    sy = display_h / native_h if native_h else 1.0
    xform = f"<XForm>{_num(sx)} 0 0 {_num(sy)} {_num(cx)} {_num(cy)}</XForm>"
    return _num(native_w), _num(native_h), xform


def render_lbrn2(spec: MaterialTestSpec, sheet: Sheet) -> str:
    """A LightBurn project. A split picture uses a different strip on each DPI band."""
    band_count = max((patch.strip for patch in sheet.patches), default=-1) + 1
    if sheet.style == "tone":
        pictures = [sheet.picture]
    elif spec.mode == "image":
        pictures = _picture_strips(spec, band_count)
    else:
        pictures = []
    pictures = [_flip_png_b64(picture) for picture in pictures]
    picture_px = [_png_pixels(picture) for picture in pictures]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<LightBurnProject AppVersion="1.7.00" FormatVersion="1" MaterialHeight="0" MirrorX="False" MirrorY="False">',
    ]
    parts.extend(_setting_xml(layer) for layer in sheet.layers)
    bcx, bcy, bw, bh = sheet.border
    parts.append(
        f'<Shape Type="Rect" CutIndex="0" W="{_num(bw)}" H="{_num(bh)}" Cr="0" PowerScale="100">'
        f"{_xform(bcx, bcy)}</Shape>"
    )
    for label in sheet.labels:
        parts.append(
            "<Shape Type=\"Text\" CutIndex=\"0\" "
            f'Str="{_attr(label.text)}" Font="Arial" H="{_num(label.h)}" '
            'LS="0" LnS="0" Ah="1" Av="1" PowerScale="100">'
            f"{_xform(label.x, label.y)}</Shape>"
        )
    for patch in sheet.patches:
        cx = patch.left + patch.w / 2.0
        cy = patch.bottom + patch.h / 2.0
        scale = _num(patch.power)
        if pictures:
            px_w, px_h = picture_px[patch.strip]
            native_w, native_h, xform = _bitmap_xform(px_w, px_h, patch.w, patch.h, cx, cy)
            parts.append(
                f'<Shape Type="Bitmap" CutIndex="{patch.cut_index}" '
                f'W="{native_w}" H="{native_h}" PowerScale="{scale}" '
                'Gamma="1" Contrast="0" Brightness="0" EnhanceAmount="0" '
                'EnhanceRadius="0" EnhanceDenoise="0" File="" SourceHash="0" '
                f'Data="{pictures[patch.strip]}">{xform}</Shape>'
            )
        else:
            parts.append(
                f'<Shape Type="Rect" CutIndex="{patch.cut_index}" '
                f'W="{_num(patch.w)}" H="{_num(patch.h)}" Cr="0" PowerScale="{scale}">'
                f"{_xform(cx, cy)}</Shape>"
            )
    parts.append("</LightBurnProject>")
    return "\n".join(parts) + "\n"


def export_material_lbrn2(spec: MaterialTestSpec) -> tuple[bytes, str]:
    sheet = build_tone_sheet(spec) if spec.mode == "tone" else build_sheet(spec)
    if spec.mode == "image":
        band_count = max((patch.strip for patch in sheet.patches), default=0) + 1
        _picture_strips(spec, band_count)
    xml = render_lbrn2(spec, sheet)
    return xml.encode("utf-8"), sheet.filename
