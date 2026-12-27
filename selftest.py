"""Offline tests using virtual time. No ROS, SDK, GPU, sockets or hardware."""
import contextlib
import io
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import run
import motion
from m2_mix.protocol import Drive, OutOfOrder, headers
from runtime.lightnav.executor import FORWARD, LEFT, RIGHT
from runtime.lightnav.questions import ANSWERS, NUM_ACTIONS
from ros_bridge import image_rgb


class Sim(motion.Feedback):
    def __init__(self, problem=None):
        super().__init__()
        self.problem = problem
        self.t = 1.0
        self.x = self.y = self.yaw = 0.0
        self.cmd = (0, 0, 0)
        self.sent = []
        self.stops = 0
        self.enable_label = "simulated button"
        with patch.object(motion, "time", self):
            self.sleep(0)

    def monotonic(self):
        return self.t

    def sleep(self, dt):
        self.t += dt
        vx, _, wz = self.cmd
        if self.problem != "stall":
            self.x += math.cos(self.yaw) * vx * dt
            self.y += math.sin(self.yaw) * vx * dt
            self.yaw += wz * dt
        fault = self.problem if self.t > 1.3 else None
        if fault != "freeze":
            self.odometry(int(self.t * 1e9), self.x, self.y, self.yaw, 0.5 if fault == "tilt" else 0, 0)
        if fault != "disconnect":
            pressed = self.problem == "held" or (self.t > 1.1 and fault != "release")
            self.buttons(pressed, not pressed, "test")

    def move(self, *cmd):
        self.cmd = cmd
        self.sent.append(cmd)
        if self.problem == "exception":
            raise OSError("transport error")
        if self.problem == "interrupt":
            raise KeyboardInterrupt

    def stop(self):
        self.stops += 1
        self.cmd = (0, 0, 0)


class Checks(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def simulate(self, action, problem=None, captured=1.0):
        sim = self.sim = Sim(problem)
        with patch.object(motion, "time", sim):
            return motion.step(sim, action, (0, 0, 0), captured)

    def test_pose_control(self):
        for action, target in [(FORWARD, (0.25, 0, 0)), (LEFT, (0, 0, math.pi/12)), (RIGHT, (0, 0, -math.pi/12))]:
            end = self.simulate(action)
            self.assertLess(math.dist(end, target), 0.035)
            self.assertEqual(self.sim.stops, 1)
            self.assertTrue(all(0 <= x <= 0.15 and y == 0 and abs(w) <= 0.35 for x, y, w in self.sim.sent))

    def test_failures_stop(self):
        for issue in ("stall", "freeze", "tilt", "disconnect", "release", "exception", "interrupt"):
            with self.subTest(issue=issue):
                with self.assertRaises((RuntimeError, OSError, KeyboardInterrupt)):
                    self.simulate(FORWARD, issue)
                self.assertTrue(self.sim.sent)
                self.assertEqual(self.sim.stops, 1)

    def test_no_permission(self):
        for issue, captured in [("held", 1), (None, -10)]:
            with self.assertRaises(RuntimeError):
                self.simulate(FORWARD, issue, captured)
            self.assertFalse(self.sim.sent)

    def test_no_motion_on_stop_or_preview(self):
        for execute, action in [(True, 0), (False, 1)]:
            robot = Sim()
            robot.frame = lambda: (Image.new("RGB", (80, 40)), 1.0)
            args = SimpleNamespace(execute=execute, steps=1, instruction="Stop.", port=0, save=None, model="f_d3_sig")
            with patch.object(run, "decide", return_value=action), patch.object(run, "step") as step, \
                    patch.object(motion, "time", robot):
                run.navigate(robot, args)
                step.assert_not_called()

    def test_frozen_stamp(self):
        sim = Sim()
        stamp = sim.state.stamp
        with patch.object(motion, "time", sim):
            sim.t += 0.4
            sim.odometry(stamp, 0, 0, 0, 0, 0)
            with self.assertRaisesRegex(RuntimeError, "odometry"):
                sim.checked()

    def test_history(self):
        views, slots, poses = run.history([7], [])
        self.assertEqual((views, slots), ([7], [7]))
        np.testing.assert_array_equal(poses, [[0, 0, 0]])
        views, slots, poses = run.history(range(11), [1] * 10)
        self.assertEqual(views, [0, 1, 2, 4, 5, 7, 8, 10])
        self.assertEqual(slots, list(range(8)))
        np.testing.assert_allclose(poses[:, 0], np.array(views) * 0.25)
        with self.assertRaises(ValueError):
            run.history([0], [1])

    def test_ros_bgr_stride(self):
        msg = SimpleNamespace(width=1, height=2, step=4, encoding="bgr8",
                              data=bytes([0, 1, 2, 0, 3, 4, 5, 0]))
        self.assertEqual(image_rgb(msg).getpixel((0, 1)), (5, 4, 3))

    def test_cli(self):
        self.assertFalse(run.parse(["--backend", "sdk2", "--interface", "lo", "--probe"]).execute)
        image = ["--image", "room.png", "--instruction", "Walk."]
        self.assertEqual(run.parse(image).model, "f_d3_sig")
        self.assertEqual(run.parse(image + ["--model", "m2_mix"]).model, "m2_mix")
        for source in (["--image", "x"], ["--backend", "ros2"], ["--backend", "unitree_ros2", "--probe"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                run.parse(source + ["--execute", "--instruction", "Walk."])


class MemoryChecks(unittest.TestCase):
    def setUp(self):
        self.agent = Mock()
        self.drive = Drive(self.agent)

    def reply(self, index):
        self.agent.decide_step.return_value = (ANSWERS[index], np.eye(NUM_ACTIONS)[index], 1.0, object())

    def send(self, moves, episode="a", instruction="Walk."):
        frames, slots, poses = run.history(range(len(moves) + 1), moves)
        req = dict(episode=episode, instruction=instruction, frames=frames, slots=slots, poses=poses)
        h = headers(moves)
        self.drive.decide(req, int(h["Go2-Step"]), int(h["Go2-Previous"]))
        return self.agent.decide_step.call_args.args[-2:]

    def test_completed_step_and_reset(self):
        for answer, action, previous in [(3, FORWARD, 1), (6, LEFT, 4), (9, RIGHT, 7)]:
            self.reply(answer)
            self.assertEqual(self.send([]), (NUM_ACTIONS, None))
            state = self.agent.decide_step.return_value[-1]
            self.assertEqual(self.send([action]), (previous, state))
            self.assertEqual(self.send([], episode="b"), (NUM_ACTIONS, None))

    def test_drive_isolation_and_stop(self):
        self.reply(3)
        self.send([])
        with self.assertRaises(OutOfOrder):
            self.send([FORWARD], episode="other")
        with self.assertRaises(OutOfOrder):
            self.send([FORWARD], instruction="Other.")
        with self.assertRaises(OutOfOrder):
            self.send([LEFT])
        with self.assertRaises(OutOfOrder):
            self.send([FORWARD, FORWARD])
        self.assertEqual(self.agent.decide_step.call_count, 1)
        self.reply(0)
        self.send([FORWARD])
        self.assertIsNone(self.drive.state)
        with self.assertRaises(OutOfOrder):
            self.send([FORWARD, FORWARD])

    def test_history_window_and_step_limit(self):
        self.reply(1)
        for step in range(12):
            self.send([FORWARD] * step)
        self.assertIsNone(self.drive.state)
        with self.assertRaises(ValueError):
            self.send([FORWARD] * 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
