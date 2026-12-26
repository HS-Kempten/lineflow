"""
Tests for the pygame visualization of a line.

Two layers are covered:

* ``TestVisualizationProcess`` is end-to-end. ``Line.run(visualize=True)`` and
  ``LineSimulation(render_mode="human")`` start the real visualization process,
  which renders the line while the simulation runs and shuts down with it. The
  process target is wrapped so that it reports how many frames it drew.
* ``TestHeadlessRendering`` and ``TestInteractionWheel`` drive the rendering
  pipeline in-process. A real line feeds payloads through a ``Communication``
  pair, the real manager draws them onto the display surface, and the tests
  assert on pixels and on the manual actions that come back.

Neither layer needs a display. SDL's "dummy" video and audio drivers are
selected below, which is what makes the tests run in GitHub Actions. To watch
the end-to-end tests on a desktop, override the driver, e.g.
``SDL_VIDEODRIVER=cocoa python -m pytest tests/test_visualization.py``.
"""
import os
import queue
import threading
import time
import unittest
from contextlib import contextmanager
from unittest import mock

import pygame

from lineflow.examples import (
    MultiProcess,
    MultiSourceMultiSink,
    SimpleLine,
    SimplestLineWithReturnForPartCarriers,
)
from lineflow.examples.multi_process import make_greedy_policy
from lineflow.simulation import Line, LineSimulation, Process, Sink, Source, WorkerPool
from lineflow.simulation import line as line_module
from lineflow.simulation import visualization as visu
from lineflow.simulation.connectors import Connector

# SDL reads the drivers when pygame is initialised, in this process and in the
# visualization processes, which inherit the environment.
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


WHITE = pygame.Color("white")
STATION_COLORS = {"working": "green", "waiting": "yellow", "failing": "red"}


def count_pixels(surface, color):
    return pygame.mask.from_threshold(surface, pygame.Color(color), (1, 1, 1, 255)).count()


def count_non_white(surface):
    return surface.get_width() * surface.get_height() - count_pixels(surface, WHITE)


def frame_bytes(surface):
    return pygame.image.tobytes(surface, "RGB")


def expected_station_color(data):
    """Color a station is drawn in, given the data the line sent for it."""
    mode, on = data.state["mode"].to_str(), data.state["on"].to_str()
    return pygame.Color(STATION_COLORS[mode] if on else "gray")


def turn_off(overlay):
    """Cycles the overlay until it is in its ``off`` state."""
    while overlay.state != "off":
        overlay.cycle_state()

def run_visualization_instrumented(connection):
    """
    Runs the visualization and reports the number of frames it drew when it
    ends. While it runs, the channel carries the manual actions, which the
    visualization sends after every frame it has drawn; the tests take the
    first of them as the sign that the line is on screen.
    """
    frames = 0
    flip = pygame.display.flip

    def counting_flip():
        nonlocal frames
        if count_non_white(pygame.display.get_surface()) > 0:
            frames += 1
        flip()

    pygame.display.flip = counting_flip
    try:
        visu.run_visualization(connection)
    finally:
        connection.send({"frames": frames})


class VisualizationAwareAgent:
    def __init__(self, line, policy, halt_after=None, timeout=60):
        self.line = line
        self.policy = policy
        self.halt_after = halt_after
        self.timeout = timeout
        self.ready_at = None
        self.started = time.monotonic()

    @property
    def ready(self):
        return self.ready_at is not None

    def __call__(self, state, env):
        if not self.ready:
            if self.line.connection.receive_latest() is not None:
                self.ready_at = env.now
            elif time.monotonic() - self.started > self.timeout:
                raise AssertionError("The visualization did not draw a frame in time")
            else:
                time.sleep(0.05)
        elif self.halt_after is not None and env.now >= self.ready_at + self.halt_after:
            self.line.connection.halt_event.set()
        return self.policy(state, env)


@contextmanager
def visualization_watchdog(line, timeout):
    """
    Kills a visualization process that is still alive after ``timeout``
    seconds, so that a hang shows up as a failed exit-code assertion instead
    of a stalled CI job.
    """
    def kill():
        process = getattr(line, "visualization_process", None)
        if process is not None and process.is_alive():
            process.kill()

    timer = threading.Timer(timeout, kill)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def run_visualized(line, timeout=120, **kwargs):
    """``line.run(visualize=True)`` guarded by the watchdog; shuts the process down if the run raises."""
    with visualization_watchdog(line, timeout):
        try:
            line.run(visualize=True, show_status=False, **kwargs)
        except BaseException:
            line._close_visualization()
            raise


def wait_until_drawn(line, timeout=60):
    """Blocks until the instrumented visualization has drawn its first frame."""
    deadline = time.monotonic() + timeout
    while line.connection.receive_latest() is None:
        if time.monotonic() > deadline:
            raise AssertionError("The visualization did not draw a frame in time")
        time.sleep(0.05)


def frames_drawn(line, timeout=5):
    """Frame count the instrumented visualization reported when it ended."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = line.connection.receive_latest()
        if isinstance(data, dict) and "frames" in data:
            return data["frames"]
        time.sleep(0.05)
    raise AssertionError("No frame report from the visualization process")


class TestVisualizationProcess(unittest.TestCase):
    """The real visualization process renders a running line and shuts down with it."""

    def setUp(self):
        patcher = mock.patch.object(line_module, "run_visualization", run_visualization_instrumented)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_run_to_the_end(self):
        line = MultiProcess(n_processes=2, alternate=False)
        agent = VisualizationAwareAgent(line, make_greedy_policy(2))

        run_visualized(line, simulation_end=600, agent=agent)

        self.assertTrue(agent.ready)
        self.assertEqual(line.visualization_process.exitcode, 0)
        self.assertTrue(line.connection.stop_event.is_set())
        self.assertGreaterEqual(frames_drawn(line), 1)
        self.assertGreater(line.get_n_parts_produced(), 0)

    def test_halt_event_stops_the_line_early(self):
        line = MultiProcess(n_processes=2, alternate=False)
        agent = VisualizationAwareAgent(line, make_greedy_policy(2), halt_after=50)

        run_visualized(line, simulation_end=5_000, agent=agent)

        self.assertTrue(agent.ready)
        self.assertLess(line.env.now, 5_000)
        self.assertEqual(line.visualization_process.exitcode, 0)
        self.assertGreaterEqual(frames_drawn(line), 1)

    def test_run_without_agent(self):
        line = SimpleLine()

        run_visualized(line, simulation_end=300)

        # Nobody paces the line here, so it may finish before the process has
        # drawn anything. The process still has to start, report and exit cleanly.
        self.assertEqual(line.visualization_process.exitcode, 0)
        self.assertIsInstance(frames_drawn(line), int)

    def test_gym_environment_renders_and_restarts(self):
        env = LineSimulation(MultiProcess(n_processes=2), simulation_end=200, render_mode="human")
        with visualization_watchdog(env.line, timeout=120):
            try:
                for _ in range(2):  # the second reset restarts the visualization process
                    env.reset()
                    wait_until_drawn(env.line)
                    for _ in range(20):
                        env.step(env.action_space.sample())
            finally:
                env.close()

        self.assertEqual(env.line.visualization_process.exitcode, 0)
        self.assertGreaterEqual(frames_drawn(env.line), 1)


# ---------------------------------------------------------------------------
# In-process rendering
# ---------------------------------------------------------------------------

class HeadlessScene:
    """
    The visualization pipeline in one process.

    A line is wired to a ``Communication`` pair built on thread queues (which,
    unlike multiprocessing queues, deliver immediately), and the real manager
    renders the payloads onto the display surface one pass at a time, exactly
    as ``run_visualization`` does.
    """

    def __init__(self, line):
        self.line = line
        to_visu, to_line = queue.Queue(), queue.Queue()
        stop_event, halt_event = threading.Event(), threading.Event()
        line.connection = visu.Communication(to_line, to_visu, stop_event, halt_event)
        self.connection = visu.Communication(to_visu, to_line, stop_event, halt_event)
        for obj in line._objects.values():
            if isinstance(obj, Connector):
                obj.setup_positions()
        line._register_objects_at_env()

        self.screen = pygame.display.set_mode(visu.Window.size)
        self.viewport = visu.Viewport(self.screen)
        self.manager = visu.VisuManager(self.connection, self.viewport)
        self.payload = None

    def advance(self, n_steps):
        """Steps the line and ships one payload per step, as ``Line.run`` does."""
        for _ in range(n_steps):
            self.line.step()
            self.line._send_data_to_visualization()

    def render(self):
        """One pass of the ``run_visualization`` loop: receive, sync the objects, draw."""
        payload = self.connection.receive_latest()
        if payload is not None:
            self.payload = payload
            self.manager.sync(payload)
        if not self.manager.is_initialized:
            self.manager.initialize()
            turn_off(self.manager.tooltip)  # tooltips get their own test
        self.manager.draw_scene()
        return self.screen

    def send_input(self, *events, dt=0.1):
        for event in events:
            pygame.event.post(event)
        self.manager.check_user_input(dt)

    def manual_actions(self):
        """The manual actions the visualization reports to the line after a frame."""
        self.manager.send_actions()
        return self.line.connection.receive_latest()

    def stations(self):
        return [d for d in self.payload if d.type not in ("buffer", "carrier")]

    def carriers(self):
        return [d for d in self.payload if d.type == "carrier"]

    def to_screen(self, position):
        view, window = self.viewport.view, self.viewport.window
        return window.center + (view.offset + pygame.Vector2(position)) / view.z

    def rect(self, position, width, height):
        """Screen rectangle of an object of the given world size centred at ``position``."""
        view, window = self.viewport.view, self.viewport.window
        return pygame.Rect(
            window.center.x + (view.offset.x + position.x - width / 2) / view.z,
            window.center.y + (view.offset.y + position.y - height / 2) / view.z,
            width / view.z,
            height / view.z,
        )


class TestHeadlessRendering(unittest.TestCase):

    def setUp(self):
        pygame.init()
        self.scene = HeadlessScene(MultiProcess(n_processes=2))

    def tearDown(self):
        pygame.quit()

    def test_objects_follow_the_payload(self):
        self.scene.advance(20)
        self.scene.render()
        objects = self.scene.manager.objects
        by_name = {d.name: d for d in self.scene.payload}
        self.assertEqual(set(objects), set(by_name))
        for name, obj in objects.items():
            self.assertIsInstance(obj, visu.VisuManager.object_mapping[by_name[name].type])
        carriers_before = {d.name for d in self.scene.carriers()}
        self.assertTrue(carriers_before)

        self.scene.advance(200)
        self.scene.render()
        carriers_after = {d.name for d in self.scene.carriers()}
        self.assertEqual(set(objects), {d.name for d in self.scene.payload})
        self.assertTrue(carriers_before - carriers_after, "carriers that reached the sink are removed")
        self.assertTrue(carriers_after - carriers_before, "new carriers are added")

    def test_initial_view_centers_the_line_on_screen(self):
        self.scene.advance(1)
        screen = self.scene.render()
        xs = [d.position.x for d in self.scene.payload]
        ys = [d.position.y for d in self.scene.payload]
        line_center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        self.assertEqual(self.scene.to_screen(line_center), visu.Window.center)
        for data in self.scene.stations():
            self.assertTrue(screen.get_rect().contains(self.scene.rect(data.position, 30, 30)), data.name)

    def test_stations_are_drawn_at_their_positions_in_their_state_color(self):
        self.scene.advance(30)
        screen = self.scene.render()
        stations = self.scene.stations()
        self.assertEqual({d.name for d in stations}, {"Source", "SwitchD", "P0", "P1", "SwitchF", "Sink"})
        for data in stations:
            rect = self.scene.rect(data.position, 30, 30)
            for dx in (-6, -3, 0, 3, 6):
                pixel = (rect.centerx + dx, rect.bottom - 3)
                self.assertEqual(screen.get_at(pixel), expected_station_color(data), f"{data.name} at {pixel}")

    def test_carriers_are_drawn_with_their_fill(self):
        self.scene.advance(30)
        screen = self.scene.render()
        carriers = self.scene.carriers()
        self.assertTrue(carriers)
        for data in carriers:
            rect = self.scene.rect(data.position, 30, 10)
            self.assertEqual(screen.get_at((rect.left + 1, rect.centery)), pygame.Color("black"), data.name)
            item_color = "orange" if data.fill > 0 else "black"
            self.assertEqual(screen.get_at(rect.center), pygame.Color(item_color), data.name)

    def test_crosshair_marks_the_window_center(self):
        self.scene.advance(1)
        screen = self.scene.render()
        center = visu.Window.center
        for dx, dy in ((5, 0), (-5, 0), (0, 5), (0, -5)):
            self.assertEqual(screen.get_at((int(center.x + dx), int(center.y + dy))), pygame.Color("red"))

    def test_minimap_is_hidden_until_toggled_with_m(self):
        self.scene.advance(5)
        screen = self.scene.render()
        corner = (int(visu.Window.size.x) - 1, 0)  # inside the minimap frame
        self.assertEqual(screen.get_at(corner), WHITE)

        self.scene.send_input(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_m))
        screen = self.scene.render()
        self.assertEqual(screen.get_at(corner), pygame.Color("red"))

        self.scene.send_input(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_m))
        screen = self.scene.render()
        self.assertEqual(screen.get_at(corner), WHITE)

    def test_help_box_is_shown_in_the_top_left_corner_until_hidden_with_f1(self):
        self.scene.advance(5)
        corner = pygame.Rect(0, 0, 320, 180)  # the line is drawn below
        press_f1 = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F1)
        self.assertGreater(count_non_white(self.scene.render().subsurface(corner)), 0)

        self.scene.send_input(press_f1)
        self.assertEqual(count_non_white(self.scene.render().subsurface(corner)), 0)

        self.scene.send_input(press_f1)
        self.assertGreater(count_non_white(self.scene.render().subsurface(corner)), 0)

    def test_help_box_lists_the_key_of_every_toggle_overlay(self):
        manager = self.scene.manager
        listed = {keys.lower() for keys, _ in manager.help_box.listed_controls}
        toggle_overlays = [overlay for overlay in manager.overlays if isinstance(overlay, visu.ToggleOverlay)]
        self.assertGreaterEqual(len(toggle_overlays), 3)
        for overlay in toggle_overlays:
            self.assertIn(pygame.key.name(overlay.toggle_key), listed, type(overlay).__name__)

    def test_mouse_wheel_zooms(self):
        self.scene.advance(1)
        self.scene.render()
        source = next(d for d in self.scene.payload if d.type == "source")
        zoom = self.scene.viewport.view.z

        self.scene.send_input(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1), dt=0.1)
        self.assertGreater(self.scene.viewport.view.z, zoom)

        screen = self.scene.render()
        rect = self.scene.rect(source.position, 30, 30)
        self.assertLess(rect.width, 30)
        self.assertEqual(screen.get_at((rect.centerx, rect.bottom - 2)), expected_station_color(source))
        self.assertEqual(screen.get_at((rect.centerx, rect.bottom + 3)), WHITE)

    def test_quit_event_sets_the_halt_event_of_the_line(self):
        self.scene.advance(1)
        self.scene.render()
        self.assertFalse(self.scene.line.connection.halt_event.is_set())

        self.scene.send_input(pygame.event.Event(pygame.QUIT))
        self.assertTrue(self.scene.line.connection.halt_event.is_set())

    def test_hovering_a_station_outlines_it(self):
        self.scene.advance(1)
        self.scene.render()
        source = next(d for d in self.scene.payload if d.type == "source")
        rect = self.scene.rect(source.position, 30, 30)
        pixel = (rect.centerx, rect.bottom - 2)

        with mock.patch("pygame.mouse.get_pos", return_value=rect.center):
            self.assertEqual(self.scene.render().get_at(pixel), pygame.Color("blue"))
        self.assertEqual(self.scene.render().get_at(pixel), expected_station_color(source))

    def test_t_cycles_through_the_tooltip_states(self):
        self.scene.advance(30)
        self.scene.render()
        source = next(d for d in self.scene.payload if d.type == "source")
        over_source = mock.patch(
            "pygame.mouse.get_pos", return_value=self.scene.rect(source.position, 30, 30).center
        )
        press_t = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_t)

        turn_off(self.scene.manager.tooltip)
        off = frame_bytes(self.scene.render())
        with over_source:
            off_over_source = frame_bytes(self.scene.render())

        # Per state: is the frame unchanged with the mouse at the origin, and over the source?
        unchanged = {}
        for _ in range(3):
            self.scene.send_input(press_t)
            with over_source:
                over_source_unchanged = frame_bytes(self.scene.render()) == off_over_source
            unchanged[self.scene.manager.tooltip.state] = (
                frame_bytes(self.scene.render()) == off,
                over_source_unchanged,
            )

        self.assertEqual(unchanged["off"], (True, True))
        self.assertEqual(unchanged["hovered"], (True, False), "only the hovered station gets a tooltip")
        self.assertEqual(unchanged["all"], (False, False), "every object gets a tooltip")


class LineWithWorkers(Line):
    """Two processes share a pool of three workers; W0 is twice as skilled at P0."""

    def build(self):
        pool = WorkerPool(name="Pool", n_workers=3, skill_levels={"W0": {"P0": 2.0}})
        source = Source("Source", unlimited_carriers=True, position=(100, 100))
        p0 = Process("P0", worker_pool=pool, position=(250, 100))
        p1 = Process("P1", worker_pool=pool, position=(400, 100))
        sink = Sink("Sink", position=(550, 100))
        source.connect_to_output(p0)
        p0.connect_to_output(p1)
        p1.connect_to_output(sink)


class TestWorkers(unittest.TestCase):
    """Stations with a worker pool show the summed skill of their workers as ``W=``."""

    def setUp(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        self.scene = HeadlessScene(LineWithWorkers())
        self.scene.advance(5)
        self.scene.render()

    def skills(self):
        return {name: getattr(data, "worker_skill", None) for name, data in self.by_name().items()}

    def by_name(self):
        return {data.name: data for data in self.scene.stations()}

    def label_pixels(self, name):
        """Number of black pixels inside the station, where the label is drawn."""
        rect = self.scene.rect(self.by_name()[name].position, 30, 30)
        return count_pixels(self.scene.render().subsurface(rect), "black")

    def test_summed_skill_of_the_assigned_workers_is_sent(self):
        # The pool starts with W0 and W2 at P0 and W1 at P1
        self.assertEqual(self.skills(), {"Source": None, "P0": 3.0, "P1": 1.0, "Sink": None})
        for name, skill in self.skills().items():
            self.assertEqual(self.scene.manager.objects[name].worker_skill, skill)

    def test_skill_follows_the_workers(self):
        self.scene.line.apply({"Pool": {"W0": 1}})  # the skilled worker moves to P1, where its skill is 1
        self.scene.advance(40)
        self.scene.render()
        self.assertEqual(self.skills(), {"Source": None, "P0": 1.0, "P1": 2.0, "Sink": None})

    def test_only_stations_with_workers_are_labeled(self):
        self.assertGreater(self.label_pixels("P0"), 0)
        self.assertGreater(self.label_pixels("P1"), 0)

        self.scene.manager.objects["P0"].worker_skill = None
        self.assertEqual(self.label_pixels("P0"), 0)


class TestInteractionWheel(unittest.TestCase):
    """
    Manual actions are set with the right mouse button: a click selects an
    object, holding the button on one of its state buttons opens the wheel,
    and releasing it applies the choice under the mouse.
    """

    def setUp(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        self.mouse = (0, 0)
        patcher = mock.patch("pygame.mouse.get_pos", side_effect=lambda: self.mouse)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The switch has two actionable states with three choices each
        self.load(MultiSourceMultiSink(alternate=False))
        self.switch = self.position_of("Switch")

    def load(self, line, n_steps=5):
        self.scene = HeadlessScene(line)
        self.scene.advance(n_steps)
        self.scene.render()

    def position_of(self, name):
        return self.scene.to_screen(self.scene.manager.objects[name].position)

    def button(self, position, n=0):
        """Window position of the button of the n-th actionable state of the object at ``position``."""
        return position + pygame.Vector2(100, -100 * n)

    def right_button(self, event_type, position):
        self.mouse = (round(position[0]), round(position[1]))
        self.scene.send_input(pygame.event.Event(event_type, button=3, pos=self.mouse))

    def press(self, position):
        self.right_button(pygame.MOUSEBUTTONDOWN, position)

    def release(self, position):
        self.right_button(pygame.MOUSEBUTTONUP, position)

    def click(self, position):
        self.press(position)
        self.release(position)

    def choose(self, position, n, travel):
        """Selects the object, opens the wheel of its n-th state and releases ``travel`` away from the centre."""
        self.click(position)
        self.press(self.button(position, n))
        self.release(self.button(position, n) + pygame.Vector2(travel))

    def test_releasing_on_a_field_sets_its_choice(self):
        # Fields are numbered counter-clockwise, starting at three o'clock
        for travel, choice in (((0, -60), 0), ((-60, 0), 1), ((0, 60), 2)):
            with self.subTest(travel=travel):
                self.choose(self.switch, 1, travel)
                self.assertEqual(self.scene.manual_actions(), {"Switch": {"index_buffer_out": choice}})

        self.choose(self.switch, 0, (0, 60))
        actions = self.scene.manual_actions()
        self.assertEqual(actions, {"Switch": {"index_buffer_in": 2, "index_buffer_out": 2}})
        self.scene.line.apply(actions)
        self.assertEqual(self.scene.line.state["Switch"]["index_buffer_in"].value, 2)
        self.assertEqual(self.scene.line.state["Switch"]["index_buffer_out"].value, 2)

    def test_releasing_outside_the_wheel_removes_the_manual_action(self):
        self.choose(self.switch, 0, (0, 60))
        self.choose(self.switch, 1, (0, 60))
        self.choose(self.switch, 0, (0, 150))
        self.assertEqual(self.scene.manual_actions(), {"Switch": {"index_buffer_out": 2}})

    def test_releasing_at_the_centre_changes_nothing_and_keeps_the_object_selected(self):
        self.choose(self.switch, 0, (0, 5))
        self.assertEqual(self.scene.manual_actions(), {})

        # The buttons are still there, so the wheel opens without selecting the switch again
        self.press(self.button(self.switch))
        self.release(self.button(self.switch) + (0, -60))
        self.assertEqual(self.scene.manual_actions(), {"Switch": {"index_buffer_in": 0}})

    def test_right_drag_without_a_wheel_sets_nothing(self):
        self.choose(self.switch, 0, (0, 5))
        self.click(self.switch + (300, 220))  # beside the buttons: deselects

        self.press(self.switch)
        self.release(self.switch + (0, -60))
        self.assertEqual(self.scene.manual_actions(), {})

    def test_c_clears_the_manual_actions(self):
        self.choose(self.switch, 0, (0, 60))
        self.assertTrue(self.scene.manual_actions())

        self.scene.send_input(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c))
        self.assertEqual(self.scene.manual_actions(), {})

    def test_wheel_is_drawn_while_the_button_is_held(self):
        center = self.button(self.switch)
        in_field_0 = center + pygame.Vector2(85, 0).rotate(-20)
        in_field_1 = center + pygame.Vector2(85, 0).rotate(-140)

        def pixel(point):
            return self.scene.render().get_at((round(point.x), round(point.y)))

        self.click(self.switch)
        self.press(center)
        self.mouse = (round(in_field_0.x), round(in_field_0.y))
        self.assertEqual(pixel(in_field_0), pygame.Color(255, 214, 153), "the field under the mouse is highlighted")
        self.assertEqual(pixel(in_field_1), WHITE)

        self.release(in_field_0)
        self.mouse = (0, 0)
        self.assertNotEqual(pixel(in_field_0), pygame.Color(255, 214, 153))

    def test_station_with_a_manual_action_is_outlined(self):
        rect = self.scene.rect(self.scene.manager.objects["Switch"].position, 30, 30)
        pixel = (rect.centerx, rect.bottom - 2)
        self.assertNotEqual(self.scene.render().get_at(pixel), pygame.Color("orange"))

        self.choose(self.switch, 0, (0, 60))
        self.mouse = (0, 0)
        self.assertEqual(self.scene.render().get_at(pixel), pygame.Color("orange"))

    def test_states_without_choices_are_not_offered(self):
        # The fill of a magazine is a count, which the wheel cannot set
        self.load(SimplestLineWithReturnForPartCarriers(), n_steps=30)
        magazine = self.position_of("Magazine")
        self.assertTrue(self.scene.manager.objects["Magazine"].actionable_states)
        before = frame_bytes(self.scene.render())

        self.click(magazine)
        self.mouse = (0, 0)
        self.assertEqual(frame_bytes(self.scene.render()), before, "no button appears")

        self.press(self.button(magazine))
        self.assertEqual(frame_bytes(self.scene.render()), before)
        self.assertEqual(self.scene.manual_actions(), {})


class TestOverlays(unittest.TestCase):
    """The minimap and the tooltip layer share the state cycling of `ToggleOverlay`."""

    def test_minimap_starts_off_and_cycles_between_off_and_on(self):
        minimap = visu.MiniMap({})
        self.assertEqual(minimap.states, ("off", "on"))
        self.assertEqual(minimap.state, "off")
        minimap.cycle_state()
        self.assertEqual(minimap.state, "on")
        minimap.cycle_state()
        self.assertEqual(minimap.state, "off")

    def test_tooltip_cycles_and_wraps_around(self):
        tooltip = visu.Tooltip({})
        seen = [tooltip.state]
        for _ in range(3):
            tooltip.cycle_state()
            seen.append(tooltip.state)
        self.assertEqual(seen, ["hovered", "all", "off", "hovered"])


class TestCommunication(unittest.TestCase):

    def test_pair_shares_events_and_delivers_the_latest_payload(self):
        line_end, visu_end = visu.setup_communication_pair()
        self.assertIs(line_end.stop_event, visu_end.stop_event)
        self.assertIs(line_end.halt_event, visu_end.halt_event)

        for i in range(3):
            line_end.send({"i": i})
        deadline = time.monotonic() + 5
        latest = None
        while latest != {"i": 2}:
            self.assertLess(time.monotonic(), deadline, "payloads did not arrive")
            time.sleep(0.01)
            latest = visu_end.receive_latest() or latest
        self.assertIsNone(visu_end.receive_latest(), "the queue is drained")
