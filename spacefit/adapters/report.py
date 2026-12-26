from io import BytesIO
from pathlib import Path
from threading import Lock

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from spacefit.domain.model import Status
from spacefit.domain.views import Snapshot
from spacefit.geometry.validator import footprints, sweep
from spacefit.service.errors import Unavailable


class Report:
    def __init__(self, font: str | None = None):
        self.font = font
        self.lock = Lock()

    def render(self, s: Snapshot) -> bytes:
        with self.lock:
            if "SF" not in pdfmetrics.getRegisteredFontNames():
                fonts = [
                    self.font,
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                    "/Library/Fonts/Roboto-Regular.ttf",
                    "/System/Library/Fonts/Supplemental/Arial.ttf",
                ]
                path = next((name for name in fonts if name and Path(name).is_file()), None)
                if not path:
                    raise Unavailable("Укажите шрифт с кириллицей")
                pdfmetrics.registerFont(TTFont("SF", path))
            return self._render(s)

    def _render(self, s: Snapshot) -> bytes:
        stream = BytesIO()
        c = Canvas(stream, pagesize=A4, pageCompression=1)
        c.setTitle("SpaceFit | План расстановки")
        c.setAuthor("SpaceFit")
        page_w, page_h = A4
        dark = "#1E2335"
        muted = "#535E73"
        purple = "#5841D7"
        green = "#087258"

        def text(
            x: float,
            y: float,
            content: str,
            size: float = 10,
            color: str = dark,
            limit: float = 510,
        ) -> None:
            clean = " ".join(content.split())
            if pdfmetrics.stringWidth(clean, "SF", size) > limit:
                while clean and pdfmetrics.stringWidth(clean + "…", "SF", size) > limit:
                    clean = clean[:-1]
                clean += "…"
            c.setFillColor(HexColor(color))
            c.setFont("SF", size)
            c.drawString(x, y, clean)

        def footer(number: int) -> None:
            c.setStrokeColor(HexColor("#D4DAE4"))
            c.setLineWidth(0.7)
            c.line(38, 60, page_w - 38, 60)
            text(
                38,
                39,
                f"SpaceFit    /    {s.created_at:%d.%m.%Y %H:%M %z}    /    версия {s.plan.id}",
                8,
                muted,
                435,
            )
            text(page_w - 62, 39, str(number), 9, muted)

        status = {
            Status.VERIFIED: "Проход подтверждён",
            Status.MEASURE: "Нужен замер",
            Status.CONFLICT: "Есть конфликт",
            Status.UNRESOLVED: "Решение не найдено",
        }[s.status]
        accent = green if s.status == Status.VERIFIED and not s.stale else "#AA4A12"
        text(38, page_h - 53, "SpaceFit", 21, purple)
        text(373, page_h - 50, "ПЛАН РАССТАНОВКИ", 10, muted)
        text(38, page_h - 93, s.plan.title, 23)
        text(38, page_h - 119, ("Архивная версия   /   " if s.stale else "") + status, 13, accent)
        c.setFillColor(HexColor("#F6F7FB"))
        c.roundRect(38, 393, page_w - 76, 309, 14, stroke=0, fill=1)
        objects = [point for room in s.plan.rooms for point in room.outline]
        if objects:
            width = max(x for x, _ in objects)
            height = max(y for _, y in objects)
            k = min((page_w - 186) / width, 226 / height)
            ox = (page_w - width * k) / 2
            oy = 548 - height * k / 2

            def coords(x: float, y: float) -> tuple[float, float]:
                return (ox + x * k, oy + y * k)

            def shape(points, fill: str, border: str, weight: float) -> None:
                outline = c.beginPath()
                outline.moveTo(*coords(*points[0]))
                for xy in points[1:]:
                    outline.lineTo(*coords(*xy))
                outline.close()
                c.setLineWidth(weight)
                c.setFillColor(HexColor(fill))
                c.setStrokeColor(HexColor(border))
                c.drawPath(outline, fill=1, stroke=1)

            for room in s.plan.rooms:
                shape(room.outline, "#FFFFFF", dark, 4)
            for door in s.plan.doors:
                c.setStrokeColor(HexColor("#FFFFFF"))
                c.setLineWidth(5)
                c.line(*coords(*door.start), *coords(*door.end))
                if door.swing:
                    sector, _ = sweep(door)
                    shape(list(sector.exterior.coords), "#FFEEE1", "#C9783C", 0.7)
            for window in s.plan.windows:
                c.setStrokeColor(HexColor("#71B3DF"))
                c.setLineWidth(3)
                c.line(*coords(*window.start), *coords(*window.end))
            for obstacle in s.plan.obstacles:
                shape(obstacle.outline, "#E0E2EB", "#6A7181", 1)
            for index, item in enumerate(s.furniture.items, 1):
                position = next((p for p in s.positions if p.item_id == item.id), None)
                if position:
                    body, zone = footprints(item, position)
                    if item.front_mm:
                        c.setDash(3, 2)
                        shape(list(zone.exterior.coords), "#F1EEFF", "#9185CC", 0.8)
                        c.setDash()
                    shape(list(body.exterior.coords), "#DFD8FF", purple, 1)
                    px, py = coords(body.centroid.x, body.centroid.y)
                    text(px - 3, py - 4, str(index), 10, purple)
            c.setLineWidth(2)
            c.setStrokeColor(HexColor(accent))
            c.setDash(5, 3)
            for a, b in zip(s.trajectory[:-1], s.trajectory[1:], strict=True):
                x, y = coords(*a)
                x2, y2 = coords(*b)
                c.line(
                    max(42, min(page_w - 42, x)),
                    max(398, min(697, y)),
                    max(42, min(page_w - 42, x2)),
                    max(398, min(697, y2)),
                )
            c.setDash()
            text(page_w / 2 - 20, oy + height * k + 13, f"{width / 10:g} см", 10, muted)
            text(ox - 47, 548, f"{height / 10:g} см", 9, muted)
        text(38, 369, "Ширина прохода", 12)
        mm = s.clearance_mm
        for x, title, value in [
            (38, "Требуется", s.route.width_mm),
            (213, "Номинальная", mm.nominal if mm else None),
            (390, "С допусками", mm.lower_bound if mm else None),
        ]:
            text(x, 345, title, 9, muted)
            text(
                x,
                322,
                f"{value / 10:g} см" if value is not None else "Нет расчёта",
                15,
                accent if x == 390 else dark,
            )
        text(
            38,
            298,
            f"Допуск на границу  ±{s.plan.tolerance_mm / 10:g} см     /     Пунктиром показан маршрут и зоны пользования",
            9,
            muted,
        )
        text(38, 268, "Предмет", 10, muted)
        text(233, 268, "Размер, см", 10, muted)
        text(348, 268, "Зона, см", 10, muted)
        text(432, 268, "X, Y, см  /  Угол", 10, muted)
        page = 1
        y = 244
        for index, item in enumerate(s.furniture.items, 1):
            if y < 152:
                footer(page)
                c.showPage()
                page += 1
                text(38, 780, "Расстановка мебели  /  продолжение", 17, purple)
                y = 748
            pos = next((p for p in s.positions if p.item_id == item.id), None)
            text(38, y, f"{index}. {item.name}", 10, dark, 180)
            text(233, y, f"{item.width_mm / 10:g} × {item.depth_mm / 10:g}", 10)
            text(348, y, f"{item.front_mm / 10:g}", 10)
            text(
                432,
                y,
                f"{pos.x / 10:g}, {pos.y / 10:g}  /  {pos.angle}°" if pos else "Нет позиции",
                9,
                dark,
                125,
            )
            y -= 21
        if s.violations:
            text(38, 131, s.violations[0].message, 9, accent)
        text(
            38,
            107,
            "Расчёт выполнен в одной плоскости. Проверьте фактические размеры после отделки,",
            9,
            muted,
        )
        text(38, 92, "высоту, занос через лестницу и условия перепланировки отдельно.", 9, muted)
        text(
            38,
            73,
            f"Решатель {s.versions.solver}    /    Проверка {s.versions.validator}    /    Источник {s.versions.extractor}",
            8,
            muted,
        )
        footer(page)
        c.save()
        return stream.getvalue()
