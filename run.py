"""LightNav Go2 client. Read-only unless --execute and an operator presses enable."""
import argparse
import json
import math
import signal
import sys
import time
import uuid
from http.client import HTTPConnection
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / "runtime"
if not (RUNTIME / "lightnav").is_dir():
    raise SystemExit("Missing runtime. Run prepare.py in the checkout or copy the prepared runtime folder.")

from runtime.lightnav.pose import dead_reckoning
from runtime.lightnav.questions import KEYS, answer_index, low_level
from runtime.lightnav.vlnce import decode_response, encode_request
from motion import MAX_AGE, step


def rgb(image):
    return np.array(ImageOps.fit(image.convert("RGB"), (512, 512), method=Image.Resampling.BILINEAR))


def history(frames, moves):
    """Same 8 slots as lightnav.data.frame_slots, without importing torch in ROS."""
    if len(frames) != len(moves) + 1:
        raise ValueError("unaligned camera and motion history")
    n = len(frames)
    if n <= 8:
        indices, slots = list(range(n)), list(range(8 - n, 8))
    else:
        indices, slots = np.linspace(0, n - 1, 8, dtype=int).tolist(), list(range(8))
    return [frames[i] for i in indices], slots, dead_reckoning(moves)[indices]


def decide(port, instruction, frames, moves, episode=None):
    views, slots, poses = history(frames, moves)
    payload = encode_request(instruction, views, slots, episode or "go2", poses)
    path, headers = "/decide", {}
    if episode is not None:
        from m2_mix import protocol
        path, headers = protocol.PATH, protocol.headers(moves)
    conn = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request("POST", path, body=payload, headers=headers)
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError(f"model returned HTTP {res.status}. Check --model on both sides and restart the drive.")
        answer, probs, ms = decode_response(res.read())
    finally:
        conn.close()
    index = answer_index(answer)
    if (len(probs) != 10 or not all(math.isfinite(v) and 0 <= v <= 1 for v in probs)
            or not math.isclose(sum(probs), 1, abs_tol=1e-4) or np.argmax(probs) != index):
        raise RuntimeError("invalid or inconsistent model probabilities")
    print(json.dumps(dict(step=len(moves) + 1, decision=KEYS[index], ms=round(ms, 1),
                          probabilities=dict(zip(KEYS, probs)))), flush=True)
    return low_level(index)[0]


def snapshot(robot, args, index):
    image, captured = robot.frame()
    view = rgb(image)
    if args.save:
        args.save.mkdir(parents=True, exist_ok=True)
        Image.fromarray(view).save(args.save / f"view_{index:03d}.png")
    return view, captured


def probe(robot, args):
    view, _ = snapshot(robot, args, 0)
    print(f"Camera OK. Model input {view.shape}. Monitoring feedback for 6 s.", flush=True)
    for _ in range(24):
        state, remote = robot.state, robot.remote
        now = time.monotonic()
        print(f"state={state if state and now - state.received <= MAX_AGE else 'missing/stale'} "
              f"remote={remote.description if remote and now - remote.received <= MAX_AGE else 'missing/stale'} "
              f"enable={bool(remote and remote.held and now - remote.received <= MAX_AGE)}", flush=True)
        time.sleep(0.25)
    robot.checked()
    print("Recent state and operator stream received. Motion was disabled.")


def navigate(robot, args):
    frames, moves = [], []
    episode = uuid.uuid4().hex if args.model == "m2_mix" else None
    for i in range(args.steps):
        if args.execute:
            before, _ = robot.checked()
        view, captured = snapshot(robot, args, i)
        if frames and np.array_equal(frames[-1], view):
            raise RuntimeError("identical images after motion")
        frames.append(view)
        action = decide(args.port, args.instruction, frames, moves, episode)
        if not args.execute or not action:
            print("Preview finished." if not args.execute else "Model selected STOP.")
            return
        print("Next permitted motion:", ("stop", "forward 25 cm", "left 15 deg", "right 15 deg")[action])
        end = step(robot, action, before, captured)
        moves.append(action)
        print(f"Step {len(moves)} completed at {end}. Release enable.", flush=True)
    print("Step budget reached.")


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path, help="single offline image for a model preview")
    source.add_argument("--backend", choices=("sdk2", "ros2", "unitree_ros2"))
    parser.add_argument("--instruction", help="navigation instruction in English")
    parser.add_argument("--port", type=int, default=8765, help="local inference port")
    parser.add_argument("--model", choices=("f_d3_sig", "m2_mix"), default="f_d3_sig",
                        help="must match serve.py, defaults to f_d3_sig")
    parser.add_argument("--probe", action="store_true", help="read camera, odometry and controls without inference")
    parser.add_argument("--execute", action="store_true", help="permit motion under hold-to-run supervision")
    parser.add_argument("--steps", type=int, default=1, help="maximum number of 25 cm or 15 degree steps (1..12)")
    parser.add_argument("--save", type=Path, help="save model input images in this directory")
    parser.add_argument("--interface", help="SDK2 Ethernet device")
    parser.add_argument("--camera", default="/camera/image_raw", help="ROS image topic")
    parser.add_argument("--compressed", action="store_true", help="ROS CompressedImage instead of Image")
    parser.add_argument("--state", help="ROS odometry or SportModeState topic")
    parser.add_argument("--remote", help="ROS Joy or WirelessController topic")
    parser.add_argument("--cmd", help="ROS Twist or Unitree Request topic")
    parser.add_argument("--enable-button", type=int, help="index in Joy.buttons, required for ros2 motion")
    args = parser.parse_args(argv)
    if not 1 <= args.steps <= 12 or (args.steps > 1 and not args.execute):
        parser.error("choose 1..12 steps, with --execute for multiple steps")
    if (args.probe and (args.execute or args.image)) or (args.image and args.execute):
        parser.error("--probe and --image are read-only. Choose one source.")
    if not args.probe and not (args.instruction or "").strip():
        parser.error("--instruction required")
    if (args.backend == "sdk2") != bool(args.interface):
        parser.error("specify --interface only and always with --backend sdk2")
    if args.backend == "ros2" and args.execute and (args.enable_button is None or args.enable_button < 0):
        parser.error("choose the physical enable button with --enable-button")
    return args


def main():
    args = parse()
    if args.image:
        with Image.open(args.image) as image:
            episode = uuid.uuid4().hex if args.model == "m2_mix" else None
            decide(args.port, args.instruction, [rgb(image)], [], episode)
        return
    if args.backend == "sdk2":
        from sdk2 import SDK2 as Transport
    else:
        from ros_bridge import ROSBridge as Transport

    print("Supervised execution enabled." if args.execute else "READ ONLY. No motion commands.", flush=True)
    robot = Transport(args)
    try:
        if args.probe:
            probe(robot, args)
        else:
            if args.execute:
                deadline = time.monotonic() + 4.0
                while not (robot.state and robot.remote) and time.monotonic() < deadline:
                    time.sleep(0.05)
            navigate(robot, args)
    finally:
        robot.close()


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Interrupted. Verify the robot is stopped.")
    except (ImportError, OSError, RuntimeError, ValueError, KeyError) as exc:
        sys.exit(f"Stopped: {exc}")
