"""
Pillow-based composition utilities for RushRank PNM share cards

Instagram portrait spec: 1080x1350 (4:5 ratio)
Modern IG Card Layout:
  - Full-bleed photo background (or gradient + initials if no photo)
  - Bottom gradient overlay (black 70% → transparent)
  - Bottom-left text block: Name + info chips + fun fact
  - Bottom-right branding watermark
"""
from __future__ import annotations

import asyncio
import threading
from io import BytesIO
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps
import httpx

# Canvas dimensions (Instagram portrait 4:5)
W, H = 1080, 1350

# Safe margins
SAFE_LEFT = 64
SAFE_RIGHT = 64
SAFE_BOTTOM = 40

# Colors
WHITE = (255, 255, 255)
WHITE_DIM = (255, 255, 255, int(255 * 0.25))  # 25% for branding
NAVY_BG = (1, 48, 104, int(255 * 0.90))  # Navy with 90% opacity for pills
PILL_BORDER = (255, 255, 255, int(255 * 0.12))  # Subtle white border for pills


def _try_load_font(path: str, size: int) -> Optional[ImageFont.FreeTypeFont]:
    """Try to load a TrueType font from the given path."""
    try:
        return ImageFont.truetype(path, size=size)
    except Exception:
        return None


def _load_fonts() -> Tuple[
    ImageFont.FreeTypeFont,  # name_font (72px bold)
    ImageFont.FreeTypeFont,  # chip_font (32px semibold)
    ImageFont.FreeTypeFont,  # fun_fact_font (28px regular)
    ImageFont.FreeTypeFont,  # brand_font (24px semibold)
]:
    """Load fonts with graceful fallbacks."""
    
    # Font search paths
    bold_paths = [
        "python_server/assets/fonts/Inter-Bold.ttf",
        "assets/fonts/Inter-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    semibold_paths = [
        "python_server/assets/fonts/Inter-SemiBold.ttf",
        "assets/fonts/Inter-SemiBold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    regular_paths = [
        "python_server/assets/fonts/Inter-Regular.ttf",
        "assets/fonts/Inter-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    
    def first_available(paths: List[str], size: int) -> ImageFont.FreeTypeFont:
        for p in paths:
            f = _try_load_font(p, size)
            if f is not None:
                return f
        return ImageFont.load_default()
    
    name_font = first_available(bold_paths, 72)
    chip_font = first_available(semibold_paths, 30)  # Updated to 30px per spec
    fun_fact_font = first_available(regular_paths, 28)
    brand_font = first_available(semibold_paths, 24)
    
    return name_font, chip_font, fun_fact_font, brand_font


def _cover_crop(image: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Crop image to fill target dimensions (cover behavior, top-center crop to preserve faces)."""
    return ImageOps.fit(image, (target_w, target_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.3))


def _fit_text_to_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, 
                       max_width: int, min_size: int = 48) -> Tuple[str, ImageFont.FreeTypeFont]:
    """Scale down font size to fit text in max_width, or truncate if still too large."""
    current_size = getattr(font, 'size', 72) if hasattr(font, 'size') else 72
    current_font = font
    
    # Try to get font path for resizing
    font_path = getattr(font, 'path', None)
    
    while current_size >= min_size:
        bbox = draw.textbbox((0, 0), text, font=current_font)
        text_width = bbox[2] - bbox[0]
        
        if text_width <= max_width:
            return text, current_font
        
        # Reduce font size
        current_size -= 4
        if font_path:
            try:
                current_font = ImageFont.truetype(font_path, current_size)
            except Exception:
                break
        else:
            break
    
    # If still too wide, truncate with ellipsis
    while len(text) > 1:
        text = text[:-1]
        test_text = text.rstrip() + "…"
        bbox = draw.textbbox((0, 0), test_text, font=current_font)
        if bbox[2] - bbox[0] <= max_width:
            return test_text, current_font
    
    return "…", current_font


# Rendering a card is CPU work measured in hundreds of milliseconds. It runs in
# a worker thread so the event loop keeps serving votes and sockets, and one at
# a time so a bulk export cannot take every core or hold many decoded photos.
_render_lock = threading.Lock()


def _decode_photo(data: bytes) -> Image.Image:
    """Decode photo bytes and apply EXIF orientation fix."""
    img = Image.open(BytesIO(data))

    # Fix iPhone/camera rotation by applying EXIF orientation
    # This handles images that were taken in portrait mode but stored rotated
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass  # Ignore if no EXIF data or transpose fails

    return img.convert("RGB")


async def _load_remote_image(url: str) -> Optional[Image.Image]:
    """Load an image from a remote URL and apply EXIF orientation fix."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url)
            resp.raise_for_status()
        return await asyncio.to_thread(_decode_photo, resp.content)
    except Exception:
        return None


def _draw_gradient_overlay(canvas: Image.Image, start_opacity: float = 0.70, 
                           gradient_height_ratio: float = 0.45) -> Image.Image:
    """Draw a bottom-to-top gradient overlay for text readability.
    
    Args:
        canvas: The image to overlay
        start_opacity: Opacity at the bottom (0-1)
        gradient_height_ratio: What fraction of the image height the gradient covers
    """
    gradient = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gradient_draw = ImageDraw.Draw(gradient)
    
    gradient_start_y = int(H * (1 - gradient_height_ratio))  # Where gradient begins (top of gradient zone)
    
    for y in range(gradient_start_y, H):
        # Progress from 0 (top of gradient) to 1 (bottom)
        progress = (y - gradient_start_y) / (H - gradient_start_y)
        # Ease in - start subtle, get darker faster
        alpha = int(255 * start_opacity * (progress ** 1.5))
        gradient_draw.line([(0, y), (W, y)], fill=(0, 0, 0, alpha))
    
    # Composite gradient onto canvas
    if canvas.mode != "RGBA":
        canvas = canvas.convert("RGBA")
    return Image.alpha_composite(canvas, gradient)


def _draw_chip(img: Image.Image, draw: ImageDraw.ImageDraw, text: str, 
               font: ImageFont.FreeTypeFont, x: int, y: int) -> Tuple[int, int]:
    """Draw an info chip (pill) with fixed height and true centered text.
    
    Args:
        img: Image to draw on (RGBA mode)
        draw: ImageDraw object
        text: Text to display in chip
        font: Font to use
        x: X position
        y: Y position
    
    Returns:
        Tuple of (chip_width, chip_height)
    """
    # Fixed dimensions per spec
    PILL_HEIGHT = 44
    PADDING_H = 18
    BORDER_WIDTH = 1
    
    # Calculate text dimensions
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    
    chip_w = text_w + PADDING_H * 2
    chip_h = PILL_HEIGHT
    radius = chip_h // 2  # Fully rounded (999px equivalent)
    
    # Create chip with alpha
    chip_img = Image.new("RGBA", (chip_w, chip_h), (0, 0, 0, 0))
    chip_draw = ImageDraw.Draw(chip_img)
    
    # Draw rounded rectangle with navy background
    chip_draw.rounded_rectangle(
        [(0, 0), (chip_w - 1, chip_h - 1)],
        radius=radius,
        fill=NAVY_BG,
        outline=PILL_BORDER,
        width=BORDER_WIDTH,
    )
    
    # True vertical centering: use font metrics for precise baseline placement
    # Get the ascent and descent for accurate vertical centering
    ascent, descent = font.getmetrics() if hasattr(font, 'getmetrics') else (text_h, 0)
    
    # Calculate vertical center position
    text_x = PADDING_H
    # Center text vertically: (chip_height - text_height) / 2, adjusted for baseline
    text_y = (chip_h - text_h) // 2 - bbox[1]  # Subtract bbox[1] to account for font offset
    
    chip_draw.text((text_x, text_y), text, font=font, fill=WHITE)
    
    # Composite onto main image
    img.paste(chip_img, (x, y), chip_img)
    
    return chip_w, chip_h


async def compose_pnm_card(
    name: str,
    hometown: Optional[str],
    major: Optional[str],
    year: Optional[str],
    fun_fact: Optional[str],
    photo_url: Optional[str],
    tags: Optional[List[str]] = None,
    brand_text: str = "RushRank",
) -> bytes:
    """Generate a 4:5 ratio PNM card image. See `_render_pnm_card` for the layout."""
    photo: Optional[Image.Image] = None
    if photo_url:
        photo = await _load_remote_image(photo_url)
    return await asyncio.to_thread(
        _render_pnm_card, name, hometown, major, year, fun_fact, photo, tags, brand_text
    )


def _render_pnm_card(
    name: str,
    hometown: Optional[str],
    major: Optional[str],
    year: Optional[str],
    fun_fact: Optional[str],
    photo: Optional[Image.Image],
    tags: Optional[List[str]] = None,
    brand_text: str = "RushRank",
) -> bytes:
    """Generate a 4:5 ratio PNM card image (Modern IG Card layout).
    
    Layout:
      - Full-bleed photo background (or gradient + initials if no photo)
      - Bottom gradient overlay for text readability
      - Bottom-left: Name (large) + info chips + fun fact
      - Bottom-right: Brand watermark
    
    Args:
        name: PNM full name
        hometown: Hometown (optional)
        major: Major (optional)
        year: Year (optional)
        fun_fact: Fun fact text (optional)
        photo: Decoded PNM photo (optional)
        tags: List of tag labels (optional, not displayed in this layout)
        brand_text: Brand text for watermark (default: "RushApp")
    
    Returns:
        PNG image bytes
    """
    with _render_lock:
        return _render_pnm_card_locked(
            name, hometown, major, year, fun_fact, photo, tags, brand_text
        )


def _render_pnm_card_locked(
    name: str,
    hometown: Optional[str],
    major: Optional[str],
    year: Optional[str],
    fun_fact: Optional[str],
    photo: Optional[Image.Image],
    tags: Optional[List[str]],
    brand_text: str,
) -> bytes:
    # Load fonts
    name_font, chip_font, fun_fact_font, brand_font = _load_fonts()
    
    # Create base canvas
    canvas = Image.new("RGBA", (W, H), (30, 30, 30, 255))
    
    # =========================================================================
    # 1) BACKGROUND - Load photo or create fallback
    # =========================================================================
    if photo is not None:
        # Cover crop to fill entire canvas (top-center to preserve faces)
        photo_cropped = _cover_crop(photo, W, H)
        canvas.paste(photo_cropped, (0, 0))
    else:
        # Fallback: tasteful dark gradient background with initials
        # One column of the gradient, stretched across the width.
        column = Image.new("RGBA", (1, H))
        for y_pos in range(H):
            ratio = y_pos / H
            # Slate gradient (dark blue-gray tones)
            r = int(30 + (45 - 30) * ratio)
            g = int(35 + (50 - 35) * ratio)
            b = int(45 + (60 - 45) * ratio)
            column.putpixel((0, y_pos), (r, g, b, 255))
        canvas.paste(column.resize((W, H), Image.NEAREST), (0, 0))
        
        # Draw large initials in center
        initials = "".join(word[0].upper() for word in name.split()[:2]) if name else "?"
        # Create a larger font for initials (150px)
        init_font = name_font
        font_path = getattr(name_font, 'path', None)
        if font_path:
            try:
                init_font = ImageFont.truetype(font_path, 150)
            except Exception:
                pass
        
        temp_draw = ImageDraw.Draw(canvas)
        init_bbox = temp_draw.textbbox((0, 0), initials, font=init_font)
        init_w = init_bbox[2] - init_bbox[0]
        init_h = init_bbox[3] - init_bbox[1]
        init_x = (W - init_w) // 2
        init_y = (H - init_h) // 2 - 100  # Slightly above center to make room for text
        temp_draw.text((init_x, init_y), initials, font=init_font, fill=(80, 85, 95, 255))
    
    # =========================================================================
    # 2) BOTTOM GRADIENT OVERLAY
    # =========================================================================
    canvas = _draw_gradient_overlay(canvas, start_opacity=0.75, gradient_height_ratio=0.50)
    
    # =========================================================================
    # 3) TEXT BLOCK - Bottom left
    # =========================================================================
    draw = ImageDraw.Draw(canvas)
    
    # Calculate content area
    content_x = SAFE_LEFT
    max_content_width = W - SAFE_LEFT - SAFE_RIGHT - 100  # Leave room for branding
    
    # Start from bottom and work up
    current_y = H - SAFE_BOTTOM
    
    # Note: fun_fact (celebrity crush) is now displayed as a pill, not as separate text
    
    # Info chips row (Major, Year, Hometown, Crush)
    # Order: Major → Year → Hometown → Crush
    chips_data = []
    if major and major.strip():
        chips_data.append(major.strip())
    if year and year.strip():
        chips_data.append(year.strip())
    if hometown and hometown.strip():
        chips_data.append(hometown.strip())
    # Add celebrity crush as a pill (fun_fact field stores crush data)
    if fun_fact and fun_fact.strip():
        chips_data.append(f"Crush: {fun_fact.strip()}")
    
    if chips_data:
        # Calculate chip layout (may need to wrap)
        chip_gap = 12
        PILL_HEIGHT = 44  # Fixed pill height
        chip_rows: List[List[Tuple[str, int]]] = []  # List of rows, each containing (text, width)
        current_row: List[Tuple[str, int]] = []
        current_row_width = 0
        
        for chip_text in chips_data:
            bbox = draw.textbbox((0, 0), chip_text, font=chip_font)
            chip_w = (bbox[2] - bbox[0]) + 36  # +36 for padding (18px each side)
            
            if current_row and (current_row_width + chip_gap + chip_w > max_content_width):
                # Start new row
                chip_rows.append(current_row)
                current_row = [(chip_text, chip_w)]
                current_row_width = chip_w
            else:
                if current_row:
                    current_row_width += chip_gap
                current_row.append((chip_text, chip_w))
                current_row_width += chip_w
        
        if current_row:
            chip_rows.append(current_row)
        
        # Draw chips from bottom to top with fixed pill height
        for row in reversed(chip_rows):
            current_y -= PILL_HEIGHT
            chip_x = content_x
            for chip_text, chip_w in row:
                _draw_chip(canvas, draw, chip_text, chip_font, chip_x, current_y)
                chip_x += chip_w + chip_gap
            current_y -= chip_gap  # Gap between rows (12px)
        
        # Recreate draw after chip compositing
        draw = ImageDraw.Draw(canvas)
        current_y -= 20  # 20px margin between name and pill row (increased from 10px to move name up)
    
    # Name (large, bold) - topmost text element
    display_name, adjusted_name_font = _fit_text_to_width(
        draw, name, name_font, max_content_width, min_size=48
    )
    name_bbox = draw.textbbox((0, 0), display_name, font=adjusted_name_font)
    name_h = name_bbox[3] - name_bbox[1]
    current_y -= name_h
    draw.text((content_x, current_y), display_name, font=adjusted_name_font, fill=WHITE)
    
    # =========================================================================
    # 4) BRANDING WATERMARK - Bottom right
    # =========================================================================
    if brand_text:
        # Create semi-transparent text
        brand_bbox = draw.textbbox((0, 0), brand_text, font=brand_font)
        brand_w = brand_bbox[2] - brand_bbox[0]
        brand_h = brand_bbox[3] - brand_bbox[1]
        brand_x = W - SAFE_RIGHT - brand_w
        brand_y = H - SAFE_BOTTOM - brand_h
        
        # Draw with low opacity
        brand_layer = Image.new("RGBA", (brand_w + 10, brand_h + 10), (0, 0, 0, 0))
        brand_draw = ImageDraw.Draw(brand_layer)
        brand_draw.text((0, 0), brand_text, font=brand_font, fill=WHITE_DIM)
        canvas.paste(brand_layer, (brand_x, brand_y), brand_layer)
    
    # =========================================================================
    # 5) EXPORT AS PNG
    # =========================================================================
    # Ensure RGB mode for PNG export (remove alpha channel)
    if canvas.mode == "RGBA":
        # Create white background and composite
        rgb_canvas = Image.new("RGB", canvas.size, (0, 0, 0))
        rgb_canvas.paste(canvas, mask=canvas.split()[3] if len(canvas.split()) == 4 else None)
        canvas = rgb_canvas
    
    out = BytesIO()
    # optimize=True tried every zlib strategy at the highest level and took
    # about ten times as long for a file around a fifth smaller. Same pixels.
    canvas.save(out, format="PNG", compress_level=6)
    return out.getvalue()
