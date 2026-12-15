"""Shared 2px line SVG icon factory for crisp, theme-aware controls."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

DEFAULT_ICON_SIZE = 18
DEFAULT_ICON_COLOR = "#334155"

SVG_ICON_PATHS: dict[str, str] = {
    "open_file": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 '
    '2-2V9z"/><path d="M14 3v6h6"/>',
    "open_folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 '
    '1-2 2H5a2 2 0 0 1-2-2z"/>',
    "run_ocr": '<path d="M7 4l13 8-13 8z"/>',
    "select_region": '<rect x="4" y="5" width="16" height="14" rx="1" '
    'stroke-dasharray="3 2.5"/><path d="M9 12h6"/>',
    "pdf_tools": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
    "document_properties": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/>'
    '<path d="M12 7.5v.01"/>',
    "export": '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M4 20h16"/>',
    "zoom_in": '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.4-4.4"/>'
    '<path d="M8 11h6"/><path d="M11 8v6"/>',
    "zoom_out": '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.4-4.4"/>'
    '<path d="M8 11h6"/>',
    "zoom_reset": '<path d="M4 9V4h5"/><path d="M20 9V4h-5"/><path d="M4 15v5h5"/>'
    '<path d="M20 15v5h-5"/>',
    "settings": '<path d="M4 7h9"/><path d="M19 7h1"/><circle cx="16" cy="7" r="2.5"/>'
    '<path d="M4 17h3"/><path d="M13 17h7"/><circle cx="10" cy="17" r="2.5"/>',
    "prev_page": '<path d="M15 6l-6 6 6 6"/>',
    "next_page": '<path d="M9 6l6 6-6 6"/>',
    "rotate_left": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "rotate_right": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "highlight": '<path d="M9 11l-6 6v3h9l3-3"/>'
    '<path d="M22 12l-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>',
    "note": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/>'
    '<path d="M14 3v6h6"/><path d="M8 13h8"/><path d="M8 17h5"/>',
    "stamp": '<path d="M5 20h14"/><path d="M7 16h10l-1-4H8z"/>'
    '<path d="M10 12V7a2 2 0 1 1 4 0v5"/>',
    "redact": '<rect x="4" y="6" width="16" height="12" rx="2"/>'
    '<path d="M8 10h8"/><path d="M8 14h5"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2"/>'
    '<path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "compress": '<path d="M4 14h6v6"/><path d="M20 10h-6V4"/>'
    '<path d="M14 10l7-7"/><path d="M3 21l7-7"/>',
    "trash": '<path d="M4 7h16"/><path d="M10 11v6"/><path d="M14 11v6"/>'
    '<path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/>'
    '<path d="M9 7V4h6v3"/>',
}


def render_svg_icon(
    key: str,
    colour: QColor | str | None = None,
    size: int = DEFAULT_ICON_SIZE,
) -> QIcon:
    """Render a bundled 2px-stroke line icon at 1x and 2x for crisp HiDPI display."""
    body = SVG_ICON_PATHS.get(key)
    if body is None:
        return QIcon()
    if isinstance(colour, str):
        stroke = QColor(colour)
    else:
        stroke = colour or QColor(DEFAULT_ICON_COLOR)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{stroke.name()}" stroke-width="2" stroke-linecap="round" '
        f'stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        return QIcon()
    icon = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(float(scale))
        icon.addPixmap(pixmap)
    return icon


def theme_icon_color() -> QColor:
    """Return the active theme's standard icon stroke color."""
    from src.constants import ICON_COLORS
    from src.gui.styles.style_manager import is_dark_theme

    theme = "dark" if is_dark_theme() else "light"
    return QColor(ICON_COLORS.get(theme, DEFAULT_ICON_COLOR))
