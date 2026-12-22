"""Run with python -B -m unittest go2.test_go2. No DDS, ROS, GPU or robot."""
from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from . import __main__ as client
from .audit import audit
from .policy import first_step, messages


class ContractTests(unittest.TestCase):
    def test_history(self):
        def sampled(n):
            parts = messages("Go.", list(range(n)))[1]["content"]
            return [item["image_url"]["url"] for item in parts if item["type"] == "image_url"]
        self.assertEqual(sampled(1), [0, 0])
        self.assertEqual(sampled(9), list(range(9)))
        self.assertEqual(sampled(12), [0, 1, 3, 4, 6, 7, 9, 10, 11])
        self.assertEqual(sampled(220), [20, 48, 77, 105, 133, 161, 190, 218, 219])

    def test_one_step(self):
        for answer, action in [
            ("stop", 0), ("<answer>STOP</answer>", 0),
            ("forward 75 cm, turn left 45 degree, stop", 1),
            ("<think>forward\nstop</think><answer>left 30, right 15</answer>", 2),
            ("Turn right 15 degrees", 3),
        ]:
            with self.subTest(answer=answer):
                self.assertEqual(first_step(answer), action)

    def test_invalid_never_moves(self):
        for answer in (None, "", "forward", "don't turn left 15 degree", "left 0",
                       "forward -25 cm", "forward 100 cm", "forward 25 m", "forward 25, ?",
                       "forward 25, stop, left 15", "stop, right 15", "right 45 cm",
                       "left 15, left 15, left 15, stop", "<think>left 15", "right 15\nstop"):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                first_step(answer)

    def test_cli_gates(self):
        self.assertFalse(client.parse(["--backend", "sdk2", "--interface", "lo", "--probe"]).execute)
        for options in ("--image x --execute", "--backend ros2 --execute",
                        "--backend sdk2 --interface lo --camera /other",
                        "--backend unitree_ros2 --enable-button 3 --execute",
                        "--backend sdk2", "--backend unitree_ros2 --steps 2",
                        "--backend unitree_ros2 --exec", "--backend unitree_ros2 --execute --steps 13"):
            with self.subTest(options=options), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                client.parse(options.split() + ["--instruction", "Go.", "--checkpoint", "/model"])
        for options in ("--backend unitree_ros2 --probe --execute --checkpoint /model",
                        "--backend ros2 --record", "--image x --record --save capture",
                        "--backend unitree_ros2 --record --save shots --execute --checkpoint /model",
                        "--backend unitree_ros2 --execute --instruction Go."):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                client.parse(options.split())


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.output = StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.answer = "forward 75 cm, turn right 15 degree"
        self.reason = "stop"
        self.requests = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, body):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                if self.path != "/v1/models":
                    return self.send_error(404)
                self.respond({"data": [{"id": "qwen3vl", "root": "/model"}]})

            def do_POST(self):
                if self.path != "/v1/chat/completions":
                    return self.send_error(404)
                test.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.respond({"model": "qwen3vl", "choices": [
                    {"finish_reason": test.reason, "message": {"content": test.answer}}]})

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.options = ["--port", str(server.server_port), "--instruction", "Walk to the door.",
                        "--checkpoint", "/model"]
        self.live = ["--backend", "sdk2", "--interface", "lo"] + self.options

    def test_offline_and_capture(self):
        frame = self.tmp / "input.png"
        Image.new("RGBA", (128, 72), "orange").save(frame)
        out = self.tmp / "capture"
        args = ["--image", str(frame), str(frame), "--save", str(out)] + self.options
        with patch.object(client, "driver", side_effect=AssertionError):
            client.main(args)
            with self.assertRaises(FileExistsError):
                client.main(args)
        self.assertEqual(len(self.requests), 2)
        first = self.requests[0]
        self.assertEqual((first["temperature"], first["top_p"], first["model"]), (0, .95, "qwen3vl"))
        items = first["messages"][1]["content"]
        self.assertEqual(items[1], items[3])
        self.assertIn("Walk to the door.", items[4]["text"])
        self.assertEqual(json.loads((out / "requests/000000.json").read_text())["messages"], first["messages"])
        with Image.open(out / "view_000000.png") as view:
            self.assertEqual((view.size, view.mode), ((640, 480), "RGB"))
        self.assertIn('"next_step": "forward 25 cm"', (out / "events.jsonl").read_text())
        self.assertEqual(audit(out / "requests"), {"accepted": 2, "rejected": 0,
                                                 "first_steps": {"forward 25 cm": 2}})
        (out / "requests/bad.json").write_text('{"answer":"forward -1 cm"}')
        with redirect_stderr(StringIO()):
            self.assertEqual(audit(out / "requests")["rejected"], 1)

    def test_wrong_checkpoint_blocks_before_robot(self):
        with patch.object(client, "driver") as driver, self.assertRaisesRegex(ValueError, "mismatch"):
            client.main(self.live[:-1] + ["/another-model", "--execute"])
        driver.assert_not_called()
        self.assertFalse(self.requests)

    def test_probe_without_model_or_motion(self):
        robot, motion = Mock(), Mock()
        robot.frame.return_value = (Image.new("RGB", (64, 48)), 0)
        robot.state = robot.remote = None
        with patch.object(client, "driver", return_value=(lambda args: robot, motion)), \
                patch.object(client, "Policy", side_effect=AssertionError), patch.object(client.time, "sleep"):
            client.main(["--backend", "unitree_ros2", "--probe"])
        motion.step.assert_not_called()
        robot.close.assert_called_once()

    def test_record_and_replay(self):
        robot, motion = Mock(), Mock()
        robot.frame.side_effect = [(Image.new("RGB", (128, 96), color), i)
                                   for i, color in enumerate(["orange", "blue", "green"])]
        out = self.tmp / "frames"
        with patch.object(client, "driver", return_value=(lambda args: robot, motion)), \
                patch.object(client, "Policy", side_effect=AssertionError), \
                patch("builtins.input", side_effect=["", "", "", "q"]):
            client.main(["--backend", "ros2", "--record", "--save", str(out)])
        motion.step.assert_not_called()
        robot.close.assert_called_once()
        paths = sorted(out.glob("view_*.png"))
        self.assertEqual(len(paths), 3)
        client.main(["--image", *map(str, paths)] + self.options)
        self.assertEqual(len(self.requests), 3)
        parts = self.requests[-1]["messages"][1]["content"]
        self.assertEqual(len({p["image_url"]["url"] for p in parts if "image_url" in p}), 3)

    def test_feedback_control(self):
        # Reuse go2_real's virtual clock and odometry simulator, never instantiate SDK2.
        _, motion = client.driver(client.parse(self.live))
        from selftest import Sim

        for issue in ("preview", "stop", "invalid", "truncated", "expired", "held", "release",
                      "disconnect", "freeze", "tilt", "repeat", "no_rearm", "success"):
            with self.subTest(issue=issue):
                robot = Sim(issue)
                robot.close = Mock()
                def frame():
                    color = "orange" if issue == "no_rearm" and robot.stops else "black"
                    return Image.new("RGB", (64, 48), color), -10 if issue == "expired" else robot.t

                robot.frame = frame
                self.answer = {"invalid": "forward -1", "stop": "stop"}.get(issue, "forward 75 cm, left 30")
                self.reason = "length" if issue == "truncated" else "stop"
                args = self.live + ([] if issue == "preview" else ["--execute"])
                if issue in ("repeat", "no_rearm"):
                    args += ["--steps", "2"]
                with patch.object(client, "driver", return_value=(lambda args: robot, motion)), \
                        patch.object(client, "time", robot), patch.object(motion, "time", robot):
                    if issue in ("preview", "stop", "success"):
                        client.main(args)
                    else:
                        with self.assertRaises((RuntimeError, ValueError)):
                            client.main(args)
                robot.close.assert_called_once()
                if issue in ("release", "disconnect", "freeze", "tilt", "success", "repeat", "no_rearm"):
                    self.assertTrue(robot.sent)
                    self.assertEqual(robot.stops, 1)
                    self.assertEqual(robot.cmd, (0, 0, 0))
                else:
                    self.assertFalse(robot.sent)
                if issue in ("success", "repeat", "no_rearm"):
                    self.assertAlmostEqual(robot.x, 0.25, delta=0.02)
                    self.assertEqual(robot.yaw, 0.0)


if __name__ == "__main__":
    unittest.main()
