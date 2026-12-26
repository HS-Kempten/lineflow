"""
Pygame visualization of a line.

The line runs in the main process and sends, after every step, a list of
`ConnectionData` records (one per station, buffer and carrier) through a
`Communication` channel to a second process running `run_visualization`.
Over there a `VisuManager` keeps one `VisuLineObject` per record and draws
them onto the window, with the `Overlay`s (crosshair, minimap, tooltips,
interaction wheel, help box) on top. All coordinate conversions go through the
`Viewport`. The actions the user sets by hand in the interaction wheel
travel back to the line through the same channel.

To show a new kind of line object, subclass `VisuLineObject` and register
the class in `VisuManager.object_mapping`. To add an overlay, subclass
`Overlay`, add an instance to `VisuManager.overlays` and list its keys in
`controls`, which puts them into the help box.
"""
from __future__ import annotations

from multiprocessing import Event, Queue
from queue import Empty
from typing import Any, NamedTuple

import pygame

from lineflow.simulation.states import BaseState, DiscreteState


class ConnectionData:
    """Attribute bag describing one line object, sent from the line to the visualization."""

    def __init__(self, type: str, **kwargs):
        self.type = type
        self.__dict__.update(kwargs)

    def __getattr__(self, name: str) -> Any:
        # Only reached for fields that were not sent. Declaring it tells type
        # checkers that a record carries arbitrary fields.
        raise AttributeError(name)

    def __repr__(self):
        fields = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items() if k != "type")
        return f"{self.type}({fields})"


class Communication:
    """
    One end of the channel between the line and the visualization process.

    Both ends share the two queues (crosswise) and the two events: `stop_event`
    ends the visualization process, `halt_event` asks the line to stop the
    simulation (it is set when the window is closed). The line sends its
    records, the visualization answers with the manual actions.
    """

    def __init__(self, queue_in, queue_out, stop_event, halt_event):
        self.queue_in = queue_in
        self.queue_out = queue_out
        self.stop_event = stop_event
        self.halt_event = halt_event

    def send(self, data) -> None:
        self.queue_out.put(data)

    def receive_latest(self):
        """Drains the incoming queue and returns the newest item, or None if nothing arrived."""
        latest = None
        while True:
            try:
                latest = self.queue_in.get_nowait()
            except Empty:
                return latest

    def close(self) -> None:
        """
        Lets this process exit although the other end may never consume what
        was sent (otherwise the queue's feeder thread blocks the interpreter).
        """
        self.queue_out.cancel_join_thread()

    def __call__(self, state, env):
        """
        Agent interface of lineflow: on the line's end, the manual actions
        the visualization sent last, as `{object name: {state name: value}}`.
        """
        return self.receive_latest() or {}


def setup_communication_pair():
    """Returns the line's and the visualization's end of a new channel."""
    to_visualization, to_line = Queue(), Queue()
    stop_event, halt_event = Event(), Event()
    line_end = Communication(to_line, to_visualization, stop_event, halt_event)
    visualization_end = Communication(to_visualization, to_line, stop_event, halt_event)
    return line_end, visualization_end


def mouse_position() -> pygame.Vector2:
    return pygame.Vector2(pygame.mouse.get_pos())


def text_image(text, size: float, color="black", antialias: bool = True) -> pygame.Surface:
    """The text rendered in the default font."""
    return pygame.font.SysFont(None, int(size)).render(str(text), antialias, color)


def draw_text(surface: pygame.Surface, text, size: float, color="black", antialias: bool = True, **anchor) -> None:
    """Draws the text; `anchor` places it as in `Surface.get_rect`, e.g. `center=point`."""
    image = text_image(text, size, color, antialias)
    surface.blit(image, image.get_rect(**anchor))


def draw_box(surface: pygame.Surface, rect: pygame.Rect, border_color="black") -> None:
    """Draws a white box with rounded corners, the background of tooltips and of the help."""
    pygame.draw.rect(surface, "white", rect, border_radius=8)
    pygame.draw.rect(surface, border_color, rect, width=1, border_radius=8)


class Window:
    size = pygame.Vector2(1280, 720)
    center = size / 2


class View:
    """
    Camera of the viewport: the world point `-offset` is drawn at the window
    centre, and world lengths are divided by the zoom `z`.
    """

    z_min = 0.5
    z_max = 10

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 1.0):
        self.offset = pygame.Vector2(x, y)
        self.z = z

    def zoom(self, factor: float) -> None:
        self.z = max(self.z_min, min(self.z_max, self.z * factor))


class LineBounds(NamedTuple):
    width: float
    height: float
    center: pygame.Vector2


def compute_line_bounds(objects) -> LineBounds:
    """Bounding box of the positions of the given line objects."""
    xs = [obj.position.x for obj in objects]
    ys = [obj.position.y for obj in objects]
    upper_left = pygame.Vector2(min(xs), min(ys))
    size = pygame.Vector2(max(xs), max(ys)) - upper_left
    return LineBounds(size.x, size.y, upper_left + size / 2)


class Viewport:
    """Maps world coordinates of the line to pixels of the window."""

    def __init__(self, screen: pygame.Surface):
        self.window = Window
        self.screen = screen
        self.view = View()  # identity until `set_initial_view` fits the line

    def set_initial_view(self, bounds: LineBounds, margin: int = 100) -> None:
        """Centres the line and zooms out until it fits the window with a margin."""
        scalar = max(
            bounds.width / (self.window.size.x - margin),
            bounds.height / (self.window.size.y - margin),
        )
        z = 1 if scalar < 1 else round(scalar, 1)
        self.view = View(-bounds.center.x, -bounds.center.y, z)

    def to_screen(self, point) -> pygame.Vector2:
        return self.window.center + (self.view.offset + point) / self.view.z

    def px(self, length):
        """World length (or vector) in pixels."""
        return length / self.view.z

    def rect(self, center, width: float, height: float) -> pygame.Rect:
        """Screen rectangle of a world box of the given size centred at `center`."""
        size = pygame.Vector2(width, height)
        return pygame.Rect(self.to_screen(center - size / 2), self.px(size))


class TooltipInfo(NamedTuple):
    value: float
    anchor: pygame.Vector2
    color: str
    history: list[float] | None = None


def by_layer(objects, top_first: bool = False) -> list:
    """The objects sorted by `layer`: in drawing order, or with the topmost first."""
    return sorted(objects, key=lambda obj: obj.layer, reverse=top_first)


class VisuObject:
    """Anything the scene draws. Objects are drawn in ascending `layer` order."""

    layer = 0

    def draw(self, viewport: Viewport) -> None:
        raise NotImplementedError()


class Overlay(VisuObject):
    """
    Drawn on top of the line objects, in window coordinates. The manager
    passes every input event to every overlay.
    """

    controls: tuple[tuple[str, str], ...] = ()  # (input, what it does) pairs, listed in the help box

    def handle_event(self, event: pygame.event.Event, viewport: Viewport) -> None:
        pass


class ToggleOverlay(Overlay):
    """
    An overlay whose `toggle_key` cycles through its `states`. In the `off`
    state it draws nothing.
    """

    states: tuple[str, ...] = ("on", "off")
    toggle_key: int | None = None

    def __init__(self):
        self.state = self.states[0]

    def cycle_state(self) -> None:
        index = self.states.index(self.state)
        self.state = self.states[(index + 1) % len(self.states)]

    def handle_event(self, event: pygame.event.Event, viewport: Viewport) -> None:
        if event.type == pygame.KEYDOWN and event.key == self.toggle_key:
            self.cycle_state()


class Crosshair(Overlay):
    layer = 3
    size = 10
    color = "red"

    def __init__(self, position):
        self.position = pygame.Vector2(position)

    def draw(self, viewport: Viewport) -> None:
        for arm in (pygame.Vector2(self.size, 0), pygame.Vector2(0, self.size)):
            pygame.draw.line(viewport.screen, self.color, self.position + arm, self.position - arm)


class InteractionWheel(Overlay):
    """
    Lets the user set the actionable states of a line object by hand.

    A right click on an object selects it and shows one button per state.
    Holding the right mouse button on a button opens a wheel with one field
    per choice of that state. Releasing the mouse button over a field makes
    that choice the manual action of the object, releasing it outside the
    wheel removes the manual action again, and releasing it at the centre
    changes nothing. A right click beside the buttons deselects the object,
    and `c` removes all manual actions.
    """

    layer = 7
    clear_key = pygame.K_c
    controls = (("right click", "set action"), ("c", "clear actions"))
    color = "black"
    accent_color = "orange"  # buttons, and the current value of the state in the wheel
    hover_color = (255, 214, 153)  # light orange
    font_size = 24
    radius = 100
    hub_radius = radius / 3  # the fields lie between the hub and the rim
    label_radius = radius / 3 * 2
    dead_zone = 10  # around the centre, where releasing the mouse button chooses nothing
    button_radius = 20
    button_offset = pygame.Vector2(100, 0)  # from the object to its first button
    button_spacing = pygame.Vector2(0, -100)  # from one button to the next
    max_labeled_choices = 20

    def __init__(self, objects: dict[str, VisuLineObject]):
        self.objects = objects  # the manager's live dict
        self.selected: VisuLineObject | None = None
        # Name of the state of the selected object the wheel is open for, None while it is closed
        self.state_name: str | None = None
        self.center = pygame.Vector2()  # of the open wheel

    @staticmethod
    def states_of(obj: VisuLineObject) -> dict[str, DiscreteState]:
        """The states of the object the wheel can set: the actionable ones with a fixed set of choices."""
        return {name: state for name, state in obj.actionable_states.items() if isinstance(state, DiscreteState)}

    # Input

    def handle_event(self, event: pygame.event.Event, viewport: Viewport) -> None:
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_RIGHT:
            self.press(viewport)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_RIGHT:
            self.release()
        elif event.type == pygame.KEYDOWN and event.key == self.clear_key:
            for obj in self.objects.values():
                obj.manual_actions.clear()

    def press(self, viewport: Viewport) -> None:
        """
        Right mouse button down: selects the object under the mouse or, with
        an object selected, opens the wheel of the button under the mouse.
        """
        if self.selected is None:
            self.selected = self.pick(viewport)
            return
        self.state_name = self.hovered_button(viewport)
        if self.state_name is None:
            self.selected = None  # a click beside the buttons deselects
        else:
            self.center = mouse_position()

    def release(self) -> None:
        """Right mouse button up: closes the wheel and applies what the mouse points at."""
        if self.state_name is None:
            return
        distance = (self.center - mouse_position()).magnitude()
        if distance > self.radius:  # outside the wheel: the agent sets the state again
            self.selected.manual_actions.pop(self.state_name, None)
            self.selected = None
        elif distance >= self.dead_zone:  # on a field
            self.selected.manual_actions[self.state_name] = self.hovered_choice()
            self.selected = None
        self.state_name = None

    def pick(self, viewport: Viewport) -> VisuLineObject | None:
        """The topmost object under the mouse, if the wheel can set one of its states."""
        for obj in by_layer(self.objects.values(), top_first=True):
            if obj.is_hovered(viewport):
                return obj if self.states_of(obj) else None
        return None

    def buttons(self, viewport: Viewport) -> dict[str, pygame.Vector2]:
        """Window position of the button of each state of the selected object."""
        first = viewport.to_screen(self.selected.position) + self.button_offset
        return {name: first + self.button_spacing * n for n, name in enumerate(self.states_of(self.selected))}

    def hovered_button(self, viewport: Viewport) -> str | None:
        for name, position in self.buttons(viewport).items():
            if (mouse_position() - position).magnitude() < self.button_radius:
                return name
        return None

    # Geometry of the open wheel

    @property
    def open_state(self) -> DiscreteState:
        """The state the wheel is open for."""
        return self.selected.state[self.state_name]

    @property
    def n_choices(self) -> int:
        return self.open_state.n_categories

    @property
    def field_angle(self) -> float:
        return 360 / self.n_choices

    def point(self, radius: float, field: float) -> pygame.Vector2:
        """Window position at the radius, `field` fields counter-clockwise from the first spoke."""
        return self.center + pygame.Vector2(radius, 0).rotate(-self.field_angle * field)

    def hovered_choice(self) -> int | None:
        """Choice whose field the mouse is on, None in the dead zone and outside the wheel."""
        to_center = self.center - mouse_position()
        if not self.dead_zone <= to_center.magnitude() <= self.radius:
            return None
        # The angle of the mouse, counter-clockwise on the screen from the first spoke
        angle = to_center.angle_to((-1, 0))
        return int(angle / self.field_angle) % self.n_choices

    # Drawing

    def draw(self, viewport: Viewport) -> None:
        if self.selected is None:
            return
        for name, position in self.buttons(viewport).items():
            pygame.draw.circle(viewport.screen, self.accent_color, position, self.button_radius)
            draw_text(viewport.screen, name, self.font_size, center=position)
        if self.state_name is not None:
            self.draw_wheel(viewport.screen)

    def draw_wheel(self, screen: pygame.Surface) -> None:
        pygame.draw.circle(screen, "white", self.center, self.radius, width=int(self.radius - self.hub_radius))
        hovered = self.hovered_choice()
        if hovered is not None:
            self.draw_field(screen, hovered, self.hover_color)
        for radius in (self.radius, self.hub_radius):
            pygame.draw.circle(screen, self.color, self.center, radius, width=3)
        if self.n_choices > self.max_labeled_choices:
            self.draw_active_choice(screen)
        else:
            self.draw_choices(screen)

    def draw_field(self, screen: pygame.Surface, choice: int, color) -> None:
        """Fills the field of the choice, the ring segment between its spoke and the next one."""
        steps = max(2, int(self.field_angle / 5))  # a corner every 5 degrees keeps the arcs round
        fields = [choice + step / steps for step in range(steps + 1)]
        outline = [self.point(self.radius, field) for field in fields]
        outline += [self.point(self.hub_radius, field) for field in reversed(fields)]
        # pygame truncates floats, which shifts narrow fields off their place
        pygame.draw.polygon(screen, color, [(round(point.x), round(point.y)) for point in outline])

    def draw_spoke(self, screen: pygame.Surface, field: float, color, width: int) -> None:
        pygame.draw.line(screen, color, self.point(self.hub_radius, field), self.point(self.radius, field), width=width)

    def draw_choices(self, screen: pygame.Surface) -> None:
        """A numbered field per choice, with the current value of the state circled."""
        for choice in range(self.n_choices):
            label_position = self.point(self.label_radius, choice + 0.5)
            if choice == self.open_state.value:
                pygame.draw.circle(screen, self.accent_color, label_position, 15, width=3)
            self.draw_spoke(screen, choice, self.color, width=3)
            draw_text(screen, choice, self.font_size, center=label_position)

    def draw_active_choice(self, screen: pygame.Surface) -> None:
        """For wheels with too many choices to label: marks only the current value of the state and prints it."""
        self.draw_spoke(screen, 0, self.color, width=3)
        self.draw_spoke(screen, self.open_state.value + 0.5, self.accent_color, width=2)
        opposite = self.point(self.label_radius, self.n_choices // 2 + 0.5)
        draw_text(screen, self.open_state.to_str(), self.font_size, center=opposite)


class MiniMap(ToggleOverlay):
    """
    Scaled-down drawing of the line objects in the top right corner, with the
    current view outlined. It is hidden until it is toggled on.
    """

    layer = 4
    toggle_key = pygame.K_m
    controls = (("m", "minimap"),)
    states = ("off", "on")
    color = "red"
    border = pygame.Vector2(2, 2)
    margin = pygame.Vector2(10, 10)

    def __init__(self, objects: dict[str, VisuLineObject], scale: float = 0.2):
        super().__init__()
        self.objects = objects  # the manager's live dict
        self.scale = scale
        self.min_size = Window.size * scale + self.margin * 2  # of the line on the map
        self.fit(LineBounds(0, 0, pygame.Vector2()))

    def fit(self, bounds: LineBounds) -> None:
        """
        Scales the line so that it is at least `min_size` wide and high on
        the map, and places the map in the top right corner. A line without
        width or height keeps the current scale.
        """
        if bounds.width and bounds.height:
            self.scale = max(self.min_size.x / bounds.width, self.min_size.y / bounds.height)
        self.size = pygame.Vector2(bounds.width, bounds.height) * self.scale + self.margin * 2
        self.offset = self.size / 2 - bounds.center * self.scale
        self.position = pygame.Vector2(Window.size.x - self.size.x - self.border.x, self.border.y)
        self.surface = pygame.Surface(self.size)

    @property
    def rect(self) -> pygame.Rect:
        return pygame.Rect(self.position - self.border, self.size + self.border * 2)

    def to_map(self, point) -> pygame.Vector2:
        """World point in pixels of the minimap surface."""
        return self.offset + point * self.scale

    def draw_view_outline(self, viewport: Viewport) -> None:
        view = viewport.view
        size = viewport.window.size * self.scale * view.z
        top_left = self.offset - size / 2 - view.offset * self.scale
        pygame.draw.rect(self.surface, self.color, pygame.Rect(top_left, size), width=1)
        pygame.draw.circle(self.surface, self.color, self.offset - view.offset * self.scale, 3, width=1)

    def draw(self, viewport: Viewport) -> None:
        if self.state == "off":
            return
        self.surface.fill("white")
        for obj in by_layer(self.objects.values()):
            obj.draw_simple(self)
        self.draw_view_outline(viewport)
        pygame.draw.rect(viewport.screen, self.color, self.rect)
        viewport.screen.blit(self.surface, self.position)


class Tooltip(ToggleOverlay):
    """
    Tooltip layer. It shows the value of every object (`all`), of the object
    under the mouse (`hovered`), or nothing (`off`).
    """

    layer = 5
    toggle_key = pygame.K_t
    controls = (("t", "tooltips"),)
    states = ("hovered", "all", "off")

    def __init__(self, objects: dict[str, VisuLineObject]):
        super().__init__()
        self.objects = objects  # the manager's live dict

    def draw_number(self, surface, number, pos, text_color="black") -> None:
        text = text_image(number, 20, text_color)
        rect = text.get_rect(left=pos.x - 30, top=pos.y - 20)
        draw_box(surface, rect.inflate(4, 4))
        surface.blit(text, rect)

    def draw_history(self, surface, values, pos, color="blue") -> None:
        """Plots the values, min-max normalised, as a small dot graph."""
        frame = pygame.Rect(pos.x + 10, pos.y - 10, 100, 50)
        draw_box(surface, frame.inflate(8, 8))
        high, low = max(values) * 1.05, min(values) * 0.95
        for i, value in enumerate(values):
            factor = 1 if high == 0 else 1 - (value - low) / (high - low)
            pygame.draw.circle(surface, color, pos + (i + 10, frame.height * factor - 10), 1)

    def draw_info(self, surface, info: TooltipInfo, pos, text_color, history_color) -> None:
        self.draw_number(surface, info.value, pos, text_color)
        if info.history:
            self.draw_history(surface, info.history, pos, history_color)

    def draw(self, viewport: Viewport) -> None:
        if self.state == "off":
            return
        # Top layer first, so that a carrier wins over the buffer below it
        for obj in by_layer(self.objects.values(), top_first=True):
            info = obj.tooltip(viewport)
            if info is None:
                continue
            if self.state == "all":
                self.draw_info(viewport.screen, info, info.anchor, info.color, info.color)
            elif obj.is_hovered(viewport):
                self.draw_info(viewport.screen, info, mouse_position(), "black", "blue")
                return


class HelpBox(ToggleOverlay):
    """Lists the controls of the view and of the overlays in the top left corner."""

    layer = 6
    toggle_key = pygame.K_F1
    controls = (("F1", "help"),)
    position = pygame.Vector2(10, 10)
    padding = 8
    column_gap = 12
    font_size = 18

    def __init__(self, view_controls, overlays: list[Overlay]):
        super().__init__()
        self.view_controls = view_controls
        self.overlays = overlays  # the manager's live list
        self.rows: list[tuple[pygame.Surface, pygame.Surface]] | None = None  # rendered with the first frame

    @property
    def listed_controls(self) -> list[tuple[str, str]]:
        return [*self.view_controls, *(control for overlay in self.overlays for control in overlay.controls)]

    def render_rows(self) -> list[tuple[pygame.Surface, pygame.Surface]]:
        """An image of the input and one of what it does, per control."""
        return [
            (text_image(keys, self.font_size), text_image(effect, self.font_size, "dimgray"))
            for keys, effect in self.listed_controls
        ]

    def draw(self, viewport: Viewport) -> None:
        if self.state == "off":
            return
        if self.rows is None:
            self.rows = self.render_rows()
        row_height = max(keys.get_height() for keys, _ in self.rows)
        keys_width = max(keys.get_width() for keys, _ in self.rows)
        effects_width = max(effect.get_width() for _, effect in self.rows)
        size = pygame.Vector2(keys_width + self.column_gap + effects_width, row_height * len(self.rows))
        padding = pygame.Vector2(self.padding, self.padding)
        draw_box(viewport.screen, pygame.Rect(self.position, size + 2 * padding))
        for n, (keys, effect) in enumerate(self.rows):
            top_left = self.position + padding + (0, n * row_height)
            viewport.screen.blit(keys, top_left)
            viewport.screen.blit(effect, top_left + (keys_width + self.column_gap, 0))


class VisuLineObject(VisuObject):
    """
    Counterpart of a simulation object. `update` applies the data the line
    sent; the constructor applies it for the first time.
    """

    color = "gray"
    width = 0
    height = 0

    def __init__(self, data: ConnectionData):
        self.name = data.name
        # State name -> value the user chose in the interaction wheel; the manager sends these to the line
        self.manual_actions: dict[str, int] = {}
        self.update(data)

    def update(self, data: ConnectionData) -> None:
        self.state = getattr(data, "state", None)  # the states of the simulation object; carriers have none
        self.position = pygame.Vector2(data.position)

    @property
    def is_manual(self) -> bool:
        return bool(self.manual_actions)

    @property
    def actionable_states(self) -> dict[str, BaseState]:
        """The states of the simulation object that an agent, or the user, can set."""
        if self.state is None:
            return {}
        return {name: state for name, state in self.state.states.items() if state.is_actionable}

    def rect(self, viewport: Viewport) -> pygame.Rect:
        return viewport.rect(self.position, self.width, self.height)

    def is_hovered(self, viewport: Viewport) -> bool:
        return self.rect(viewport).collidepoint(mouse_position())

    def tooltip(self, viewport: Viewport) -> TooltipInfo | None:
        """What the tooltip layer shows for this object, or None."""
        return None

    def draw_simple(self, minimap: MiniMap) -> None:
        """Draws the object onto the minimap."""
        raise NotImplementedError()


class VisuStation(VisuLineObject):
    layer = 1
    width = 30
    height = 30
    radius = 8
    mode_colors = {"working": "green", "waiting": "yellow", "failing": "red"}
    history_length = 100
    marker_direction = None  # +1 draws a triangle pointing down, -1 pointing up

    def __init__(self, data: ConnectionData):
        self.processing_times = []
        super().__init__(data)

    def update(self, data: ConnectionData) -> None:
        super().update(data)
        state = data.state
        self.mode = state["mode"].to_str()
        self.on = state["on"].to_str()
        # Summed skill of the workers at the station, None for stations without a worker pool
        self.worker_skill = getattr(data, "worker_skill", None)
        if "processing_time" in state.names:
            self.processing_times.append(round(float(state["processing_time"].value), 1))
        del self.processing_times[:-self.history_length]

    @property
    def station_color(self) -> str:
        return self.mode_colors[self.mode] if self.on else self.color

    def draw_block(self, viewport: Viewport) -> None:
        pygame.draw.rect(
            viewport.screen,
            self.station_color,
            self.rect(viewport),
            border_radius=int(max(1, viewport.px(self.radius))),
        )

    def draw_name(self, viewport: Viewport) -> None:
        center = viewport.to_screen(self.position + (0, -0.7 * self.height))
        draw_text(viewport.screen, self.name, viewport.px(20), center=center)

    def draw_label(self, viewport: Viewport, text: str) -> None:
        draw_text(viewport.screen, text, viewport.px(14), antialias=False, center=self.rect(viewport).center)

    def draw_outline(self, viewport: Viewport, color="blue") -> None:
        pygame.draw.rect(
            viewport.screen,
            color,
            self.rect(viewport),
            width=int(max(1, viewport.px(self.width / 10))),
            border_radius=int(max(1, viewport.px(self.radius))),
        )

    def draw_marker(self, viewport: Viewport, direction: int) -> None:
        center = pygame.Vector2(self.rect(viewport).center)
        corners = (
            pygame.Vector2(0, direction * self.height / 4),
            pygame.Vector2(self.width / 4, -direction * self.height / 5),
            pygame.Vector2(-self.width / 4, -direction * self.height / 5),
        )
        pygame.draw.polygon(viewport.screen, "black", [center + viewport.px(corner) for corner in corners])

    def draw(self, viewport: Viewport) -> None:
        self.draw_block(viewport)
        self.draw_name(viewport)
        if self.worker_skill is not None:
            self.draw_label(viewport, f"W={self.worker_skill:g}")
        if self.marker_direction is not None:
            self.draw_marker(viewport, self.marker_direction)
        if self.is_manual:
            self.draw_outline(viewport, color="orange")
        if self.is_hovered(viewport):
            self.draw_outline(viewport)

    def draw_simple(self, minimap: MiniMap) -> None:
        pygame.draw.circle(
            minimap.surface,
            self.station_color,
            minimap.to_map(self.position),
            int(self.height / 2 * minimap.scale),
        )

    def tooltip(self, viewport: Viewport) -> TooltipInfo | None:
        if not self.processing_times:
            return None
        anchor = pygame.Vector2(self.rect(viewport).topright)
        return TooltipInfo(self.processing_times[-1], anchor, "darkgreen", self.processing_times)


class VisuSwitch(VisuStation):
    connector_color = "gray"

    def update(self, data: ConnectionData) -> None:
        super().update(data)
        self.pos_in, self.pos_out = (pygame.Vector2(pos) for pos in data.pos_in_out)

    def draw_connections(self, viewport: Viewport) -> None:
        center = viewport.to_screen(self.position)
        width = int(viewport.px(10))
        pygame.draw.circle(viewport.screen, self.connector_color, center, viewport.px(self.width / 4))
        pygame.draw.line(viewport.screen, self.connector_color, viewport.to_screen(self.pos_in), center, width=width)
        pygame.draw.line(viewport.screen, self.connector_color, center, viewport.to_screen(self.pos_out), width=width)

    def draw(self, viewport: Viewport) -> None:
        super().draw(viewport)
        self.draw_connections(viewport)


class VisuMagazine(VisuStation):
    def update(self, data: ConnectionData) -> None:
        super().update(data)
        self.magazine = data.magazine

    def draw(self, viewport: Viewport) -> None:
        super().draw(viewport)
        self.draw_label(viewport, f"C={self.magazine}")


class VisuSource(VisuStation):
    marker_direction = -1


class VisuSink(VisuStation):
    marker_direction = 1


class VisuConnector(VisuLineObject):
    layer = 0
    width = 10

    def update(self, data: ConnectionData) -> None:
        super().update(data)
        self.endpoint = pygame.Vector2(data.endpoint)

    def center(self, viewport: Viewport) -> pygame.Vector2:
        return viewport.to_screen((self.position + self.endpoint) / 2)

    def is_hovered(self, viewport: Viewport) -> bool:
        mouse = mouse_position()
        start, end = viewport.to_screen(self.position), viewport.to_screen(self.endpoint)
        half_width = viewport.px(self.width) / 2
        line = end - start
        length_sq = line.magnitude_squared()
        if length_sq == 0:
            return (mouse - start).magnitude() <= half_width
        t = (mouse - start).dot(line) / length_sq
        distance = abs((mouse - start).cross(line)) / length_sq**0.5
        return 0 <= t <= 1 and distance <= half_width

    def draw(self, viewport: Viewport) -> None:
        pygame.draw.line(
            viewport.screen,
            self.color,
            viewport.to_screen(self.position),
            viewport.to_screen(self.endpoint),
            width=int(viewport.px(self.width)),
        )

    def draw_simple(self, minimap: MiniMap) -> None:
        pygame.draw.line(
            minimap.surface,
            self.color,
            minimap.to_map(self.position),
            minimap.to_map(self.endpoint),
            width=int(self.width * minimap.scale),
        )


class VisuBuffer(VisuConnector):
    def update(self, data: ConnectionData) -> None:
        super().update(data)
        self.capacity = data.capacity
        self.fill = round(float(data.state["fill"].value), 2)

    def draw_slots(self, viewport: Viewport) -> None:
        step = (self.endpoint - self.position) / (self.capacity + 1)
        for n in range(1, self.capacity + 1):
            pygame.draw.circle(
                viewport.screen,
                self.color,
                viewport.to_screen(self.position + step * n),
                int(viewport.px(self.width)),
            )

    def draw(self, viewport: Viewport) -> None:
        super().draw(viewport)
        self.draw_slots(viewport)

    def tooltip(self, viewport: Viewport) -> TooltipInfo:
        return TooltipInfo(self.fill, self.center(viewport), "darkgray")


class VisuCarrier(VisuLineObject):
    layer = 2
    color = "black"
    item_color = "orange"
    width = 30
    height = 10
    border = 2

    def update(self, data: ConnectionData) -> None:
        super().update(data)
        self.fill = round(float(data.fill), 2)

    def items_rect(self, viewport: Viewport) -> pygame.Rect:
        """Inner part of the carrier, filled from the left according to `fill`."""
        border = 2 * viewport.px(self.border)
        inner = self.rect(viewport).inflate(-border, -border)
        return pygame.Rect(inner.left, inner.top, inner.width * self.fill, inner.height)

    def draw_name(self, viewport: Viewport) -> None:
        center = viewport.to_screen(self.position + (0, 1.3 * self.height))
        draw_text(viewport.screen, self.name, viewport.px(20), "blue", antialias=False, center=center)

    def draw(self, viewport: Viewport) -> None:
        pygame.draw.rect(viewport.screen, self.color, self.rect(viewport))
        pygame.draw.rect(viewport.screen, self.item_color, self.items_rect(viewport))
        if self.is_hovered(viewport):
            self.draw_name(viewport)

    def draw_simple(self, minimap: MiniMap) -> None:
        pygame.draw.circle(
            minimap.surface,
            self.item_color,
            minimap.to_map(self.position),
            int(self.width / 3 * minimap.scale),
        )

    def tooltip(self, viewport: Viewport) -> TooltipInfo:
        return TooltipInfo(self.fill, pygame.Vector2(self.rect(viewport).midtop), "orange")


class VisuManager:
    """Keeps the visual objects in sync with the data the line sends, draws the scene and handles input."""

    object_mapping = {
        "station": VisuStation,
        "process": VisuStation,
        "source": VisuSource,
        "sink": VisuSink,
        "assembly": VisuStation,
        "magazine": VisuMagazine,
        "switch": VisuSwitch,
        "buffer": VisuBuffer,
        "carrier": VisuCarrier,
    }
    # The inputs `handle_event` and `handle_held_inputs` deal with themselves, for the help box
    controls = (
        ("wasd", "move"),
        ("wheel, q, e", "zoom"),
        ("shift+h", "stop the line"),
    )

    def __init__(self, connection: Communication, viewport: Viewport):
        self.connection = connection
        self.viewport = viewport
        self.objects: dict[str, VisuLineObject] = {}  # shared with the overlays
        self.crosshair = Crosshair(viewport.window.center)
        self.minimap = MiniMap(self.objects)
        self.tooltip = Tooltip(self.objects)
        self.wheel = InteractionWheel(self.objects)
        self.overlays: list[Overlay] = [self.crosshair, self.minimap, self.tooltip, self.wheel]
        self.help_box = HelpBox(self.controls, self.overlays)
        self.overlays.append(self.help_box)
        self.is_initialized = False

    def sync(self, payload) -> None:
        """Updates, creates and removes objects so that they match the records the line sent."""
        incoming = {data.name: data for data in payload}
        for name in list(self.objects):
            if name not in incoming:
                del self.objects[name]
        for name, data in incoming.items():
            if name in self.objects:
                self.objects[name].update(data)
            else:
                self.objects[name] = self.object_mapping[data.type](data)

    def initialize(self) -> None:
        """Fits the view and the minimap to the line; needs at least one object."""
        bounds = compute_line_bounds(self.objects.values())
        self.viewport.set_initial_view(bounds)
        self.minimap.fit(bounds)
        self.is_initialized = True

    def receive(self) -> None:
        """Applies the newest records the line sent, if any, and fits the view to the first ones."""
        payload = self.connection.receive_latest()
        if payload is not None:
            self.sync(payload)
        if not self.is_initialized and self.objects:
            self.initialize()

    @property
    def drawables(self) -> list[VisuObject]:
        """All objects of the scene, background first."""
        return by_layer([*self.objects.values(), *self.overlays])

    def draw_scene(self) -> None:
        self.viewport.screen.fill("white")
        for obj in self.drawables:
            obj.draw(self.viewport)

    def send_actions(self) -> None:
        """Sends the manual actions of all objects to the line, as `{object name: {state name: value}}`."""
        actions = {obj.name: dict(obj.manual_actions) for obj in self.objects.values() if obj.is_manual}
        self.connection.send(actions)

    def run_frame(self, dt: float) -> None:
        """One pass of the visualization loop; `dt` is the time since the last one in seconds."""
        self.receive()
        if not self.is_initialized:
            return  # nothing to show before the line has sent its objects
        self.check_user_input(dt)
        self.draw_scene()
        self.send_actions()

    def check_user_input(self, dt: float) -> None:
        for event in pygame.event.get():
            self.handle_event(event, dt)
        self.handle_held_inputs(dt)

    def handle_event(self, event: pygame.event.Event, dt: float) -> None:
        if event.type == pygame.QUIT:
            self.connection.halt_event.set()
        elif event.type == pygame.MOUSEWHEEL:
            self.viewport.view.zoom(1 + 5 * event.y * dt)
        for overlay in self.overlays:
            overlay.handle_event(event, self.viewport)

    def handle_held_inputs(self, dt: float) -> None:
        """Moves the view while the left mouse button or a view key is held down; Shift+H halts the line."""
        view = self.viewport.view
        mouse_rel = pygame.Vector2(pygame.mouse.get_rel())  # read in every frame, as it adds up otherwise
        if pygame.mouse.get_pressed(num_buttons=3)[0]:
            view.offset += mouse_rel * view.z

        keys = pygame.key.get_pressed()
        pan = 300 * view.z * dt
        if keys[pygame.K_q]:
            view.zoom(1 - 3 * dt)
        if keys[pygame.K_e]:
            view.zoom(1 + 3 * dt)
        if keys[pygame.K_w] or keys[pygame.K_UP]:
            view.offset.y += pan
        if keys[pygame.K_s] or keys[pygame.K_DOWN]:
            view.offset.y -= pan
        if keys[pygame.K_a] or keys[pygame.K_LEFT]:
            view.offset.x += pan
        if keys[pygame.K_d] or keys[pygame.K_RIGHT]:
            view.offset.x -= pan
        if keys[pygame.K_h] and keys[pygame.K_LSHIFT]:
            self.connection.halt_event.set()


def run_visualization(connection: Communication) -> None:
    pygame.init()
    screen = pygame.display.set_mode(Window.size)
    clock = pygame.time.Clock()
    dt = 0
    manager = VisuManager(connection, Viewport(screen))
    try:
        while not connection.stop_event.is_set():
            manager.run_frame(dt)
            if connection.halt_event.is_set():
                screen.fill("white")

            pygame.display.flip()
            dt = clock.tick(60) / 1000
    finally:
        pygame.quit()
        connection.stop_event.set()
