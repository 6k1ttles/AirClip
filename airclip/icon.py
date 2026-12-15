from PIL import Image, ImageChops, ImageDraw


def icon(size=64, *, template=False):
    """Draw the same 64-unit clipboard and bolt at tray and bundle resolutions."""
    scale = max(4, size * 2 // 64)
    side = scale * 64
    outline = Image.new("L", (side, side))
    draw = ImageDraw.Draw(outline)

    def xy(points):
        return tuple(v * scale for v in points)

    def rect(points, r, color=255):
        draw.rounded_rectangle(xy(points), r * scale, fill=color)

    rect((13, 12, 51, 57), 8)
    rect((17, 16, 47, 53), 4, 0)
    rect((20, 7, 44, 21), 6, 0)
    rect((21, 6, 43, 19), 5)
    rect((25, 10, 39, 15), 2, 0)
    draw.polygon(xy((34, 23, 23, 37, 31, 37, 29, 48, 41, 32, 33, 32, 36, 23)), fill=255)
    if template:
        im = Image.new("RGBA", (side, side))
        im.putalpha(outline)
    else:
        mask = Image.new("L", (side, side))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, side - 1, side - 1), 15 * scale, fill=255)
        grad = Image.linear_gradient("L").resize((side, side))
        diagonal = ImageChops.add(grad, grad.transpose(Image.Transpose.ROTATE_90), scale=2)
        im = Image.composite(Image.new("RGB", mask.size, "#4056e6"),
                             Image.new("RGB", mask.size, "#29bcfc"), diagonal)
        im.paste("#ffffff", mask=outline)
        im.putalpha(mask)
    return im.resize((size, size), Image.Resampling.LANCZOS)
