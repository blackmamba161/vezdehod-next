import math
import cairo
from gi.repository import Gdk, GLib


def gauge(speed):
    """Logarithmic download scale, from idle to 100 MiB/s."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 308, 308)
    cr = cairo.Context(surface)
    cr.scale(2, 2)
    cr.translate(77, 77)
    level = min(1, math.log1p(speed / 1024) / math.log1p(102400))
    start, span = math.radians(138), math.radians(264)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(3.5)
    cr.set_source_rgb(.14, .21, .3)
    cr.arc(0, 0, 43, start, start + span)
    cr.stroke()
    if level:
        gradient = cairo.LinearGradient(-43, 0, 43, 0)
        gradient.add_color_stop_rgb(0, .13, .52, 1)
        gradient.add_color_stop_rgb(.68, .47, .93, 1)
        gradient.add_color_stop_rgb(1, 1, .55, .19)
        cr.set_source(gradient)
        cr.arc(0, 0, 43, start, start + span * level)
        cr.stroke()
    surface.flush()
    return Gdk.MemoryTexture.new(308, 308, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


def texture(history, light, downhill=False):
    """Two 60-sample curves, drawn offscreen at 2x for HiDPI."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 540, 100)
    cr = cairo.Context(surface)
    cr.scale(2, 2)
    cr.set_line_width(.6)
    cr.set_source_rgba(.54, .45, .68, .22)
    for y in (8, 25, 42):
        cr.move_to(0, y)
        cr.line_to(270, y)
    cr.stroke()
    colors = ((.77, .12, .46), (.42, .27, .84)) if light else ((1, .34, .68), (.69, .53, 1))
    if downhill:
        colors = ((.05, .37, .82), (.78, .32, .08)) if light else ((.33, .77, 1), (1, .62, .32))
    maximum = max([1024] + [max(pair) for pair in history])
    for idx, color in enumerate(colors):
        cr.move_to(0, 46)
        cr.line_to((60 - len(history)) * 4.5, 46)
        for i, pair in enumerate(history):
            x = (61 - len(history) + i) * 4.5
            cr.line_to(x, 46 - 42 * math.sqrt(pair[idx] / maximum))
        cr.set_source_rgb(*color)
        cr.set_line_width(1.25)
        cr.stroke_preserve()
        cr.line_to(270, 50)
        cr.line_to(0, 50)
        fill = cairo.LinearGradient(0, 0, 0, 50)
        fill.add_color_stop_rgba(0, *color, .30)
        fill.add_color_stop_rgba(1, *color, 0)
        cr.set_source(fill)
        cr.fill()
    surface.flush()
    return Gdk.MemoryTexture.new(540, 100, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())
