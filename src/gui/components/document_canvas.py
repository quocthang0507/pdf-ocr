"""Interactive page viewer: free zoom, drag panning, and selectable blocks."""

from __future__ import annotations

import time
from collections.abc import Sequence

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSceneHoverEvent,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from src.constants import BLOCK_TYPE_COLORS, SELECTION_COLOR, BlockType
from src.core.models import BoundingBox, OCRBlock
from src.utils.image_utils import ndarray_to_qimage

MIN_ZOOM = 0.05
MAX_ZOOM = 40.0
ZOOM_STEP = 1.25
_OUTLINE_WIDTH = 2.0
_HOVER_WIDTH = 2.5
_SELECTED_WIDTH = 3.0
_HOVER_ALPHA = 28
_FILL_ALPHA = 42
_REGION_ALPHA = 28
_MIN_REGION_PIXELS = 4.0


class BlockItem(QGraphicsRectItem):
    """One layout block drawn in page pixel coordinates and selectable by click."""

    def __init__(self, index: int, block: OCRBlock) -> None:
        bbox = block.bbox
        super().__init__(
            QRectF(bbox.x1, bbox.y1, bbox.width, bbox.height),
        )
        self.index = index
        self.block = block
        self.block_type = block.block_type
        self._colour = QColor(BLOCK_TYPE_COLORS[block.block_type])
        self._hovered = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(block.text)
        area = max(1.0, bbox.width * bbox.height)
        self.setZValue(1.0 + (1.0 / area))
        self._apply_style(selected=False)

    def is_hovered(self) -> bool:
        return self._hovered

    def set_hovered(self, hovered: bool) -> None:
        self._hovered = bool(hovered)
        self._apply_style(selected=self.isSelected())
        self.update()

    def _apply_style(self, *, selected: bool) -> None:
        colour = QColor(SELECTION_COLOR) if selected else self._colour
        if selected:
            width = _SELECTED_WIDTH
            alpha = _FILL_ALPHA
        elif self._hovered:
            width = _HOVER_WIDTH
            alpha = _HOVER_ALPHA
        else:
            width = _OUTLINE_WIDTH
            alpha = 0
        pen = QPen(colour, width)
        pen.setCosmetic(True)
        self.setPen(pen)
        fill = QColor(colour)
        fill.setAlpha(alpha)
        self.setBrush(QBrush(fill))

    def hoverEnterEvent(  # noqa: N802 - Qt override
        self, event: QGraphicsSceneHoverEvent
    ) -> None:
        self.set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(  # noqa: N802 - Qt override
        self, event: QGraphicsSceneHoverEvent
    ) -> None:
        self.set_hovered(False)
        super().hoverLeaveEvent(event)

    def paint(  # noqa: N802 - Qt override
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: QWidget | None = None,
    ) -> None:
        super().paint(painter, option, widget)
        if not (self.isSelected() or self._hovered) or len(self.block.lines) <= 1:
            return
        painter.save()
        line_pen = QPen(
            QColor(SELECTION_COLOR) if self.isSelected() else self._colour,
            1.0,
            Qt.PenStyle.DashLine,
        )
        line_pen.setCosmetic(True)
        painter.setPen(line_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for line in self.block.lines:
            lb = line.bbox
            painter.drawRect(QRectF(lb.x1, lb.y1, lb.width, lb.height))
        painter.restore()

    def itemChange(  # noqa: N802 - Qt override
        self, change: QGraphicsItem.GraphicsItemChange, value: object
    ) -> object:
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self._apply_style(selected=bool(value))
        return super().itemChange(change, value)

    def outline_color(self) -> QColor:
        return QColor(self._colour)


class DocumentCanvas(QGraphicsView):
    """Stateful page view; geometry always stays in source-image pixel space.

    The view keeps its own zoom factor instead of reading the transform back,
    so clamping stays exact after many wheel steps.
    """

    block_selected = Signal(int)
    block_activated = Signal(int)
    block_context_action = Signal(str, int)
    region_selected = Signal(BoundingBox)
    region_context_action = Signal(str, BoundingBox)
    zoom_changed = Signal(float)
    page_step_requested = Signal(int)
    region_mode_cancelled = Signal()
    open_file_requested = Signal()
    open_folder_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("document_canvas")
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._page_item: QGraphicsPixmapItem | None = None
        self._block_items: list[BlockItem] = []
        self._region_item: QGraphicsRectItem | None = None
        self._region_origin: QPointF | None = None
        self._region_mode = False
        self._blocks_visible = True
        self._zoom = 1.0
        # "page" or "width" while the view should keep fitting the viewport.
        self._fit_mode: str | None = "page"
        self._last_page_step_time = 0.0
        self.scene().selectionChanged.connect(self._publish_selection)
        self._init_empty_state()

    def _init_empty_state(self) -> None:
        self.empty_state_card = QFrame(self.viewport())
        self.empty_state_card.setObjectName("empty_state_card")
        title = QLabel("Kéo & thả tệp PDF hoặc hình ảnh vào đây", self.empty_state_card)
        title.setObjectName("empty_state_title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        hint = QLabel(
            "Nhấn Ctrl+O để mở tệp · Ctrl+Shift+O để mở thư mục\n"
            "Nhấn F5 để chạy OCR · Ctrl+R để chọn vùng nhận diện",
            self.empty_state_card,
        )
        hint.setObjectName("empty_state_hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        self.empty_open_file_btn = QPushButton("Mở tài liệu…", self.empty_state_card)
        self.empty_open_file_btn.setObjectName("empty_open_file_button")
        self.empty_open_file_btn.setDefault(True)
        self.empty_open_folder_btn = QPushButton("Mở thư mục…", self.empty_state_card)
        self.empty_open_folder_btn.setObjectName("empty_open_folder_button")
        self.empty_open_file_btn.clicked.connect(self.open_file_requested)
        self.empty_open_folder_btn.clicked.connect(self.open_folder_requested)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        actions.addWidget(self.empty_open_file_btn)
        actions.addWidget(self.empty_open_folder_btn)
        actions.addStretch(1)
        layout = QVBoxLayout(self.empty_state_card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(actions)
        self._position_empty_state()

    def _position_empty_state(self) -> None:
        vp = self.viewport().rect()
        if vp.width() < 200 or vp.height() < 140:
            self.empty_state_card.setVisible(False)
            return
        self.empty_state_card.setVisible(self._page_item is None)
        if self._page_item is not None:
            return
        card_w = min(440, max(240, vp.width() - 48))
        self.empty_state_card.setFixedWidth(card_w)
        self.empty_state_card.adjustSize()
        card_h = self.empty_state_card.sizeHint().height()
        self.empty_state_card.setGeometry(
            max(0, (vp.width() - card_w) // 2),
            max(0, (vp.height() - card_h) // 2),
            card_w,
            card_h,
        )

    # -- page content -----------------------------------------------------

    def has_page(self) -> bool:
        """Return True when a document page image is currently loaded."""
        return self._page_item is not None

    def set_image(self, image: np.ndarray) -> None:
        """Replace the displayed page; blocks from the previous page are dropped."""
        pixmap = QPixmap.fromImage(ndarray_to_qimage(image))
        self.clear_page()
        self._page_item = self.scene().addPixmap(pixmap)
        self._page_item.setZValue(0)
        self.scene().setSceneRect(QRectF(pixmap.rect()))
        self._position_empty_state()
        self.reset_zoom()
        self.viewport().update()

    def set_blocks(self, blocks: Sequence[OCRBlock]) -> None:
        """Draw layout boxes over the current page, colour coded by block type."""
        if self._page_item is None:
            raise ValueError("Cần nạp trang tài liệu trước khi vẽ khối bố cục.")
        self._remove_block_items()
        for index, block in enumerate(blocks):
            if not isinstance(block, OCRBlock):
                raise ValueError("Danh sách khối phải chứa đối tượng OCRBlock.")
            item = BlockItem(index, block)
            item.setVisible(self._blocks_visible)
            self.scene().addItem(item)
            self._block_items.append(item)

    def set_blocks_visible(self, visible: bool) -> None:
        """Show or hide the layout frames, remembering it for the next page."""
        self._blocks_visible = visible
        for item in self._block_items:
            item.setVisible(visible)

    def blocks_visible(self) -> bool:
        return self._blocks_visible

    def clear_page(self) -> None:
        """Drop every page item so a new document starts from a clean scene."""
        self._remove_block_items()
        self._region_item = None
        self._region_origin = None
        self.scene().clear()
        self._page_item = None
        self.scene().setSceneRect(QRectF())
        self._position_empty_state()
        self.viewport().update()

    def block_items(self) -> list[BlockItem]:
        return list(self._block_items)

    def page_size(self) -> QSizeF:
        if self._page_item is None:
            return QSizeF()
        return self._page_item.boundingRect().size()

    def _remove_block_items(self) -> None:
        for item in self._block_items:
            self.scene().removeItem(item)
        self._block_items.clear()

    def drawBackground(  # noqa: N802 - Qt override
        self, painter: QPainter, rect: QRectF | QRect
    ) -> None:
        super().drawBackground(painter, rect)

    # -- selection --------------------------------------------------------

    def selected_block(self) -> int | None:
        for item in self._block_items:
            if item.isSelected():
                return item.index
        return None

    def select_block(self, index: int) -> None:
        """Select exactly one block; unknown indexes clear the selection."""
        self.scene().clearSelection()
        if 0 <= index < len(self._block_items):
            self._block_items[index].setSelected(True)

    def focus_on_block(self, index: int) -> None:
        """Scroll the selected block into view without changing the zoom factor."""
        if not 0 <= index < len(self._block_items):
            return
        self.select_block(index)
        self.ensureVisible(self._block_items[index], 40, 40)

    def _publish_selection(self) -> None:
        index = self.selected_block()
        if index is not None:
            self.block_selected.emit(index)

    def block_item_at(self, viewport_pos: QPoint) -> BlockItem | None:
        """Return the topmost visible BlockItem at the given viewport position."""
        for item in self.items(viewport_pos):
            if isinstance(item, BlockItem) and item.isVisible():
                return item
        return None

    def trigger_block_action(self, index: int, action_id: str) -> None:
        """Execute or emit a context action for a layout bounding box."""
        if not 0 <= index < len(self._block_items):
            return
        self.select_block(index)
        item = self._block_items[index]
        if action_id == "copy_block_text":
            QApplication.clipboard().setText(item.block.text)
        elif action_id == "copy_block_image" and self._page_item is not None:
            crop_rect = item.rect().toRect()
            cropped = self._page_item.pixmap().copy(crop_rect)
            QApplication.clipboard().setPixmap(cropped)
        self.block_context_action.emit(action_id, index)

    # -- region selection -------------------------------------------------

    def region_mode(self) -> bool:
        return self._region_mode

    def set_region_mode(self, enabled: bool) -> None:
        """Swap panning for rectangle drawing, and clear any previous region."""
        self._region_mode = enabled
        self.setDragMode(
            QGraphicsView.DragMode.NoDrag
            if enabled
            else QGraphicsView.DragMode.ScrollHandDrag
        )
        self.setCursor(
            Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor
        )
        self.clear_region()

    def selected_region(self) -> BoundingBox | None:
        """The drawn rectangle in page pixels, or None when nothing is drawn."""
        if self._region_item is None:
            return None
        rect = self._region_item.rect()
        return BoundingBox(rect.left(), rect.top(), rect.right(), rect.bottom())

    def region_item(self) -> QGraphicsRectItem | None:
        return self._region_item

    def clear_region(self) -> None:
        if self._region_item is not None:
            self.scene().removeItem(self._region_item)
        self._region_item = None
        self._region_origin = None

    def trigger_region_action(self, action_id: str) -> None:
        """Execute or emit a context action for the currently drawn region."""
        region = self.selected_region()
        if region is None:
            return
        if (
            action_id == "copy_region_image"
            and self._page_item is not None
            and self._region_item is not None
        ):
            crop_rect = self._region_item.rect().toRect()
            cropped = self._page_item.pixmap().copy(crop_rect)
            QApplication.clipboard().setPixmap(cropped)
        self.region_context_action.emit(action_id, region)

    def contextMenuEvent(  # noqa: N802 - Qt override
        self, event: QContextMenuEvent
    ) -> None:
        if self._region_item is not None:
            self._show_region_context_menu(event)
            return
        block_item = self.block_item_at(event.pos())
        if block_item is not None:
            self._show_block_context_menu(event, block_item)
            return
        super().contextMenuEvent(event)

    def _show_region_context_menu(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        actions = [
            ("ocr_region", "Nhận dạng lại vùng chọn (OCR)"),
            ("copy_region_image", "Sao chép ảnh vùng chọn"),
            ("highlight_region", "Tô sáng vùng chọn trên PDF"),
            ("redact_region", "Che mật (Redact) vùng chọn trên PDF"),
            ("open_pdf_tools", "Mở Bộ công cụ PDF với vùng chọn…"),
        ]
        for act_id, label in actions:
            act = menu.addAction(label)
            act.triggered.connect(
                lambda _checked=False, a=act_id: self.trigger_region_action(a)
            )
        menu.exec(event.globalPos())
        event.accept()

    def _show_block_context_menu(
        self, event: QContextMenuEvent, item: BlockItem
    ) -> None:
        self.select_block(item.index)
        menu = QMenu(self)
        actions = [
            ("copy_block_text", "Sao chép nội dung văn bản (Ctrl+C)"),
            ("copy_block_image", "Sao chép ảnh vùng khung"),
            ("focus_block_text", "Tô sáng & chỉnh sửa trong bản chép"),
            ("ocr_block", "Nhận dạng lại khung này (OCR)"),
            ("highlight_block", "Tô sáng (Highlight) khung trên PDF"),
            ("redact_block", "Che mật (Redact) khung trên PDF"),
        ]
        if item.block_type == BlockType.TABLE:
            actions.append(("edit_block_table", "Chỉnh sửa bảng biểu…"))
        for act_id, label in actions:
            act = menu.addAction(label)
            act.triggered.connect(
                lambda _checked=False, idx=item.index, a=act_id: (
                    self.trigger_block_action(idx, a)
                )
            )
        menu.exec(event.globalPos())
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._region_mode and event.button() == Qt.MouseButton.LeftButton:
            clicked = self.block_item_at(event.position().toPoint())
            super().mousePressEvent(event)
            if clicked is not None:
                self.select_block(clicked.index)
            return
        if not self._region_mode or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.clear_region()
        self._region_origin = self.mapToScene(event.position().toPoint())
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._region_origin is None:
            super().mouseMoveEvent(event)
            return
        self._draw_region(self.mapToScene(event.position().toPoint()))
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._region_origin is None:
            super().mouseReleaseEvent(event)
            return
        rect = self._draw_region(self.mapToScene(event.position().toPoint()))
        self._region_origin = None
        event.accept()
        if rect.width() < _MIN_REGION_PIXELS or rect.height() < _MIN_REGION_PIXELS:
            self.clear_region()
            return
        region = self.selected_region()
        if region is not None:
            self.region_selected.emit(region)

    def _draw_region(self, corner: QPointF) -> QRectF:
        """Keep the rubber band inside the page, whichever way the user drags."""
        origin = self._region_origin or corner
        rect = QRectF(origin, corner).normalized().intersected(self._page_rect())
        if self._region_item is None:
            self._region_item = self.scene().addRect(rect, *_region_style())
            self._region_item.setZValue(2)
        else:
            self._region_item.setRect(rect)
        return rect

    def _page_rect(self) -> QRectF:
        if self._page_item is None:
            return QRectF()
        return self._page_item.boundingRect()

    # -- zoom and pan -----------------------------------------------------

    def zoom_factor(self) -> float:
        return self._zoom

    def zoom_in(self) -> None:
        self.set_zoom_factor(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom_factor(self._zoom / ZOOM_STEP)

    def set_zoom_factor(self, factor: float) -> None:
        """Zoom to an exact factor; the view stops following the pane size."""
        self._fit_mode = None
        self._apply_zoom(factor)

    def fit_mode(self) -> str | None:
        return self._fit_mode

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 - Qt override
        """Keep a fitted page fitted: the first fit often runs before layout."""
        super().resizeEvent(event)
        self._position_empty_state()
        if self._fit_mode == "width":
            self._fit_width()
        elif self._fit_mode == "page":
            self._fit_page()

    def reset_zoom(self) -> None:
        """Fit the whole page in the viewport, the most useful default view."""
        self._fit_mode = "page"
        self._fit_page()

    def _fit_page(self) -> None:
        if self._page_item is None:
            self._apply_zoom(1.0)
            return
        page = self._page_item.boundingRect()
        viewport = self.viewport().rect()
        if page.isEmpty() or viewport.isEmpty():
            self._apply_zoom(1.0)
            return
        self._apply_zoom(
            min(viewport.width() / page.width(), viewport.height() / page.height())
        )

    def fit_page(self) -> None:
        """Fit the entire page within the viewport."""
        self.reset_zoom()

    def fit_width(self) -> None:
        """Fit the page width to the viewport width for comfortable reading."""
        self._fit_mode = "width"
        self._fit_width()

    def _fit_width(self) -> None:
        if self._page_item is None:
            self._apply_zoom(1.0)
            return
        page = self._page_item.boundingRect()
        viewport = self.viewport().rect()
        if page.isEmpty() or viewport.isEmpty():
            self._apply_zoom(1.0)
            return
        self._apply_zoom(viewport.width() / page.width())

    def _apply_zoom(self, factor: float) -> None:
        self._zoom = min(max(factor, MIN_ZOOM), MAX_ZOOM)
        self.setTransform(QTransform.fromScale(self._zoom, self._zoom))
        self.zoom_changed.emit(self._zoom)

    def mouseDoubleClickEvent(  # noqa: N802 - Qt override
        self, event: QMouseEvent
    ) -> None:
        """A double click asks to work on the block under the cursor."""
        super().mouseDoubleClickEvent(event)
        index = self.selected_block()
        if index is not None:
            self.block_activated.emit(index)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key.Key_Escape and self._region_mode:
            self.set_region_mode(False)
            self.region_mode_cancelled.emit()
            event.accept()
            return
        selected = self.selected_block()
        if selected is not None:
            if event.matches(QKeySequence.StandardKey.Copy):
                self.trigger_block_action(selected, "copy_block_text")
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.trigger_block_action(selected, "focus_block_text")
                event.accept()
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        steps = event.angleDelta().y()
        if steps == 0:
            super().wheelEvent(event)
            return

        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom_factor(self._zoom * (ZOOM_STEP ** (steps / 120)))
            event.accept()
            return

        v_bar = self.verticalScrollBar()
        at_bottom = v_bar.value() >= v_bar.maximum()
        at_top = v_bar.value() <= v_bar.minimum()

        current_time = time.monotonic()
        if current_time - self._last_page_step_time > 0.35:
            if steps < 0 and at_bottom:
                self._last_page_step_time = current_time
                self.page_step_requested.emit(1)
                event.accept()
                return
            if steps > 0 and at_top:
                self._last_page_step_time = current_time
                self.page_step_requested.emit(-1)
                event.accept()
                return

        super().wheelEvent(event)


def _region_style() -> tuple[QPen, QBrush]:
    """Dashed outline with a light wash, so the page stays readable underneath."""
    pen = QPen(QColor(SELECTION_COLOR), _SELECTED_WIDTH)
    pen.setCosmetic(True)
    pen.setStyle(Qt.PenStyle.DashLine)
    fill = QColor(SELECTION_COLOR)
    fill.setAlpha(_REGION_ALPHA)
    return pen, QBrush(fill)
