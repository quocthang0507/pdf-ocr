"""Quick-task tool bar bound to the shared application commands."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QImage,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import QStyle, QToolBar, QToolButton, QWidget

from src.gui.components.menu_bar import SEPARATOR
from src.gui.styles.svg_icons import (
    DEFAULT_ICON_COLOR,
    DEFAULT_ICON_SIZE,
    SVG_ICON_PATHS,
    render_svg_icon,
)

TOOL_BAR_KEYS: tuple[str, ...] = (
    "open_file",
    "open_folder",
    SEPARATOR,
    "run_ocr",
    "select_region",
    "pdf_tools",
    "document_properties",
    "export",
    SEPARATOR,
    "zoom_in",
    "zoom_out",
    "zoom_reset",
    SEPARATOR,
    "settings",
)


#: Buttons that drop their label first when the bar is too narrow; the
#: everyday document commands keep theirs longest.
COLLAPSE_ORDER: tuple[str, ...] = (
    "zoom_in",
    "zoom_out",
    "zoom_reset",
    "settings",
    "document_properties",
    "select_region",
    "pdf_tools",
    "open_folder",
    "export",
    "open_file",
    "run_ocr",
)

#: Room kept for the drag handle and the overflow arrow.
_RESERVED_WIDTH = 24


_STANDARD_ICONS: dict[str, QStyle.StandardPixmap] = {
    "open_file": QStyle.StandardPixmap.SP_FileIcon,
    "open_folder": QStyle.StandardPixmap.SP_DirOpenIcon,
    "run_ocr": QStyle.StandardPixmap.SP_MediaPlay,
    "select_region": QStyle.StandardPixmap.SP_FileDialogContentsView,
    "pdf_tools": QStyle.StandardPixmap.SP_FileDialogListView,
    "document_properties": QStyle.StandardPixmap.SP_FileDialogInfoView,
    "export": QStyle.StandardPixmap.SP_DialogSaveButton,
    "zoom_in": QStyle.StandardPixmap.SP_ArrowUp,
    "zoom_out": QStyle.StandardPixmap.SP_ArrowDown,
    "zoom_reset": QStyle.StandardPixmap.SP_BrowserReload,
    "settings": QStyle.StandardPixmap.SP_FileDialogDetailedView,
}


ICON_SIZE = DEFAULT_ICON_SIZE
_SVG_ICONS = SVG_ICON_PATHS


def _svg_icon(key: str, colour: QColor, size: int = ICON_SIZE) -> QIcon:
    """Render a bundled line icon at 1x and 2x so it stays crisp on HiDPI."""
    return render_svg_icon(key, colour, size)


def _tint_pixmap(source: QPixmap, colour: QColor, scale: int) -> QPixmap:
    """Tint a single pixmap with a duotone gradient and tag its device pixel ratio."""
    image = source.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    shadow = colour.darker(280)
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            alpha = pixel.alpha()
            if alpha == 0:
                continue
            luminance = (
                0.299 * pixel.red() + 0.587 * pixel.green() + 0.114 * pixel.blue()
            ) / 255
            mixed = _mix(shadow, colour, luminance)
            mixed.setAlpha(alpha)
            image.setPixelColor(x, y, mixed)
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(float(scale))
    return pixmap


def _tinted(icon: QIcon, colour: QColor, size: int = ICON_SIZE) -> QIcon:
    """Recolour a style icon for a dark tool bar across 1x and 2x HiDPI scales."""
    base = icon.pixmap(QSize(size, size))
    if base.isNull():
        return icon
    result = QIcon()
    for scale in (1, 2):
        scaled = icon.pixmap(QSize(size * scale, size * scale))
        if not scaled.isNull():
            result.addPixmap(_tint_pixmap(scaled, colour, scale))
    return result


def _mix(start: QColor, end: QColor, ratio: float) -> QColor:
    """Linearly blend two colours; ratio 0 is the start, 1 is the end."""
    return QColor(
        round(start.red() + (end.red() - start.red()) * ratio),
        round(start.green() + (end.green() - start.green()) * ratio),
        round(start.blue() + (end.blue() - start.blue()) * ratio),
    )


class ApplicationToolBar(QToolBar):
    """Icon-and-text tool bar; its object name lets Qt restore the layout."""

    def __init__(
        self, actions: Mapping[str, QAction], parent: QWidget | None = None
    ) -> None:
        super().__init__("Thanh công cụ", parent)
        self.setObjectName("main_tool_bar")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setMovable(True)
        self.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self._source_icons: dict[str, QIcon] = {}
        self._actions_by_key: dict[str, QAction] = {}
        for key in TOOL_BAR_KEYS:
            if key == SEPARATOR:
                self.addSeparator()
                continue
            action = actions[key]
            self._apply_icon(action, key)
            self._actions_by_key[key] = action
            self.addAction(action)
        self._fitting = False
        for action in self._actions_by_key.values():
            if not action.toolTip():
                action.setToolTip(action.text().replace("&", ""))

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_labels()

    def fit_labels(self) -> None:
        """Hide labels, least important first, until every button fits.

        Hidden buttons used to slip into the overflow menu behind a tiny
        arrow at the window's right edge, which looked like missing controls.
        """
        if self._fitting or self.orientation() is not Qt.Orientation.Horizontal:
            return
        self._fitting = True
        try:
            available = self.width() - _RESERVED_WIDTH
            for key in COLLAPSE_ORDER:
                self._set_label_shown(key, shown=True)
            for key in COLLAPSE_ORDER:
                if self._content_width() <= available:
                    break
                self._set_label_shown(key, shown=False)
        finally:
            self._fitting = False

    def label_shown(self, key: str) -> bool:
        button = self._button(key)
        return button is not None and (
            button.toolButtonStyle() is not Qt.ToolButtonStyle.ToolButtonIconOnly
        )

    def _button(self, key: str) -> QToolButton | None:
        action = self._actions_by_key.get(key)
        widget = self.widgetForAction(action) if action is not None else None
        return widget if isinstance(widget, QToolButton) else None

    def _set_label_shown(self, key: str, *, shown: bool) -> None:
        button = self._button(key)
        if button is None:
            return
        style = (
            self.toolButtonStyle() if shown else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        if button.toolButtonStyle() is not style:
            button.setToolButtonStyle(style)

    def _content_width(self) -> int:
        layout = self.layout()
        if layout is None:
            return 0
        layout.invalidate()
        return layout.sizeHint().width()

    def _apply_icon(self, action: QAction, key: str) -> None:
        """Prefer the bundled line icon; fall back to the platform style icon."""
        if not action.icon().isNull():
            return
        icon = _svg_icon(key, QColor(DEFAULT_ICON_COLOR))
        if icon.isNull():
            pixmap = _STANDARD_ICONS.get(key)
            if pixmap is None:
                return
            icon = self.style().standardIcon(pixmap)
        self._source_icons[key] = icon
        action.setIcon(icon)

    def apply_icon_color(self, colour: QColor | None) -> None:
        """Re-tint the icons, or restore the originals when None is given.

        Line icons are simply redrawn in the new colour; platform fallback
        icons are re-tinted with a duotone map that keeps their shading.
        """
        for key, action in self._actions_by_key.items():
            source = self._source_icons.get(key)
            if source is None:
                continue
            if key in _SVG_ICONS:
                redrawn = _svg_icon(key, colour or QColor(DEFAULT_ICON_COLOR))
                if not redrawn.isNull():
                    action.setIcon(redrawn)
                    continue
            action.setIcon(source if colour is None else _tinted(source, colour))
