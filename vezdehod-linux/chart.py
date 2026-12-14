import math
import cairo
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Graphene', '1.0')
from gi.repository import Gdk, GLib, Graphene, Gtk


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


class TrafficChart(Gtk.Widget):
    """Use spare height up to 120 logical pixels; redraw at the allocated size."""

    def __init__(self):
        super().__init__(css_classes=['graph'])
        self.history = ()

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            return 38, 120, -1, -1
        return 0, 0, -1, -1

    def update(self, history, light, downhill):
        self.history = tuple(history)
        self.light, self.downhill = light, downhill
        self.queue_draw()

    def do_snapshot(self, snapshot):
        if len(self.history) < 2:
            return
        width, height = self.get_width(), self.get_height()
        image = texture(self.history, self.light, self.downhill, width, height)
        snapshot.append_texture(image, Graphene.Rect().init(0, 0, width, height))


def texture(history, light, downhill, width, height):
    """Render at 2x for HiDPI, keeping grid and stroke widths independent of height."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * 2, height * 2)
    cr = cairo.Context(surface)
    cr.scale(2, 2)
    cr.set_line_width(.75)
    cr.set_source_rgba(.54, .45, .68, .22)
    for fraction in (.2, .5, .8):
        y = round(height * fraction) + .5
        cr.move_to(0, y)
        cr.line_to(width, y)
    cr.stroke()
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    colors = ((.77, .12, .46), (.42, .27, .84)) if light else ((1, .34, .68), (.69, .53, 1))
    if downhill:
        colors = ((.05, .37, .82), (.78, .32, .08)) if light else ((.33, .77, 1), (1, .62, .32))
    maximum = max([1024] + [max(pair) for pair in history])
    baseline = height - 4
    step = width / 60
    for idx, color in enumerate(colors):
        cr.move_to(0, baseline)
        cr.line_to((60 - len(history)) * step, baseline)
        for i, pair in enumerate(history):
            x = (61 - len(history) + i) * step
            cr.line_to(x, baseline - (height - 8) * math.sqrt(pair[idx] / maximum))
        cr.set_source_rgb(*color)
        cr.set_line_width(1.25)
        cr.stroke_preserve()
        cr.line_to(width, height)
        cr.line_to(0, height)
        fill = cairo.LinearGradient(0, 0, 0, height)
        fill.add_color_stop_rgba(0, *color, .30)
        fill.add_color_stop_rgba(1, *color, 0)
        cr.set_source(fill)
        cr.fill()
    surface.flush()
    return Gdk.MemoryTexture.new(width * 2, height * 2, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                 GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())
