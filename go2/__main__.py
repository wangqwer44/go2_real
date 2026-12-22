"""Preview SimpleVLN on images or a Go2. Motion needs --execute and a fresh physical approval."""
import argparse
from contextlib import closing
from http.client import HTTPException
from itertools import count
import json
import os
from pathlib import Path
import signal
import sys
import time

from PIL import Image

from .policy import Policy, SIZE, STEP_NAMES, jpeg_url, messages, rgb


def parse(argv=None):
    p = argparse.ArgumentParser(prog="python -m go2", description=__doc__, allow_abbrev=False)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", nargs="+", type=Path, help="offline frames in chronological order")
    source.add_argument("--backend", choices=("sdk2", "ros2", "unitree_ros2"))
    task = p.add_mutually_exclusive_group(required=True)
    task.add_argument("--instruction", help="navigation task in English")
    task.add_argument("--probe", action="store_true", help="camera and feedback only, without a model")
    task.add_argument("--record", action="store_true", help="save one frame per Enter without a model")
    p.add_argument("--port", type=int, default=22001, help="local vLLM port (default 22001)")
    p.add_argument("--model", default="qwen3vl", help="vLLM served model name")
    p.add_argument("--checkpoint", type=Path, help="expected vLLM model root, required for motion")
    p.add_argument("--save", type=Path, help="new directory for RGB inputs, requests and events")
    p.add_argument("--execute", action="store_true", help="allow hold-to-run steps on live input")
    p.add_argument("--steps", type=int, default=1, help="supervised step limit (1..12, default 1)")
    p.add_argument("--interface", help="Go2 Ethernet device for SDK2")
    ros = p.add_argument_group("ROS 2 bridge")
    ros.add_argument("--camera", help="image topic (default /camera/image_raw)")
    ros.add_argument("--compressed", action="store_true")
    ros.add_argument("--state", help="odometry or sport state topic")
    ros.add_argument("--remote", help="Joy or wireless controller topic")
    ros.add_argument("--cmd", help="velocity or sport request topic")
    ros.add_argument("--enable-button", type=int, help="index of the physical button in Joy.buttons")
    args = p.parse_args(argv)
    if not 1 <= args.port <= 65535 or not args.model.strip():
        p.error("invalid port or model")
    if args.instruction is not None and not args.instruction.strip():
        p.error("empty instruction")
    if args.image and (args.execute or not args.instruction):
        p.error("--image only supports offline previews")
    if args.record and not args.save:
        p.error("--record requires --save")
    if args.execute and (not args.instruction or not args.checkpoint):
        p.error("--execute needs a live instruction and --checkpoint")
    if not 1 <= args.steps <= 12 or (args.steps > 1 and not args.execute):
        p.error("use --execute for multiple steps, up to 12")
    if (args.backend == "sdk2") != bool(args.interface):
        p.error("--interface is required only for SDK2")
    if args.backend not in ("ros2", "unitree_ros2") and any(
            (args.camera, args.compressed, args.state, args.remote, args.cmd)):
        p.error("ROS topics require a ROS backend")
    if args.enable_button is not None and (args.backend != "ros2" or args.enable_button < 0):
        p.error("--enable-button only accepts a nonnegative Joy index for --backend ros2")
    args.camera = args.camera or "/camera/image_raw"
    if args.backend == "ros2" and args.execute and args.enable_button is None:
        p.error("choose a verified physical button via --enable-button")
    return args


def driver(args):
    # These transport modules use sibling imports. Do not import LightNav's model or run.py.
    project = Path(__file__).resolve().parents[1]
    # The deployment repo bundles the controller. The research checkout sits beside it.
    default_root = project if (project / "motion.py").is_file() else project.parent / "go2_real"
    root = Path(os.environ.get("GO2_REAL_ROOT", default_root))
    if not (root / "motion.py").is_file():
        raise RuntimeError("set GO2_REAL_ROOT to the go2_real checkout containing motion.py")
    sys.path.insert(0, str(root.resolve()))
    import motion
    if args.backend == "sdk2":
        from sdk2 import SDK2 as Transport
    else:
        from ros_bridge import ROSBridge as Transport
    return Transport, motion


def event(args, kind, **fields):
    line = json.dumps(dict(event=kind, **fields))
    print(line, flush=True)
    if args.save:
        with (args.save / "events.jsonl").open("a") as out:
            print(line, file=out)


def view_of(args, image, index):
    view = rgb(image)
    if args.save:
        view.save(args.save / f"view_{index:06d}.png")
    return jpeg_url(view)


def decide(args, policy, frames, index):
    prompt = messages(args.instruction, frames)
    answer, action, ms = policy.predict(prompt)
    if args.save:
        # Same file format as the evaluator's SVLN_DUMP_DIR.
        path = args.save / "requests" / f"{index:06d}.json"
        path.write_text(json.dumps({"messages": prompt, "answer": answer}))
    event(args, "prediction", frame=index, answer=answer, next_step=STEP_NAMES[action], latency_ms=ms)
    return action


def record(args, robot):
    for index in count():
        choice = input("At rest, press Enter to capture or q to finish. ").strip().lower()
        if choice == "q":
            return
        if choice:
            raise ValueError("expected Enter or q")
        image, captured = robot.frame()
        view_of(args, image, index)
        event(args, "capture", frame=index, source=image.size, captured_monotonic=captured)


def probe(args, robot, motion):
    image, _ = robot.frame()
    view_of(args, image, 0)
    event(args, "camera", source=image.size, model_input=SIZE)
    for _ in range(24):
        state, remote = robot.state, robot.remote
        now = time.monotonic()
        fresh = remote and now - remote.received <= motion.MAX_AGE
        print(f"state={state if state and now - state.received <= motion.MAX_AGE else 'missing/stale'} "
              f"remote={remote.description if fresh else 'missing/stale'} "
              f"enable={bool(fresh and remote.held)}", flush=True)
        time.sleep(0.25)
    robot.checked()
    event(args, "feedback_received", motion=False)


def navigate(args, robot, motion, policy):
    if args.execute:
        deadline = time.monotonic() + 4
        while not (robot.state and robot.remote) and time.monotonic() < deadline:
            time.sleep(0.05)
    frames = []
    for i in range(args.steps):
        if args.execute:
            if i:
                policy.check_model()
            before, _ = robot.checked()
        image, captured = robot.frame()
        frame = view_of(args, image, i)
        if frames and frame == frames[-1]:
            raise RuntimeError("unchanged model image after movement")
        frames.append(frame)
        action = decide(args, policy, frames, i)
        if not args.execute or action == 0:
            event(args, "preview_finished" if not args.execute else "model_stop")
            return
        if not 0 <= time.monotonic() - captured < motion.MAX_VIEW_AGE:
            raise RuntimeError("observation expired during inference")
        # step checks fresh telemetry and release -> hold after this prediction.
        # It calls stop in a finally block before returning or propagating a motion error.
        end = motion.step(robot, action, before, captured)
        event(args, "step_completed", step=i + 1, start_pose=before, end_pose=end)
    event(args, "step_limit", count=args.steps)


def run(args):
    event(args, "start", source=args.backend or "image", execute=args.execute,
          instruction=args.instruction, steps=args.steps)
    if args.instruction:
        policy = Policy(args.port, args.model, args.checkpoint)
        event(args, "server", model=args.model, root=policy.check_model())
    if args.image:
        frames = []
        for index, path in enumerate(args.image):
            with Image.open(path) as image:
                frames.append(view_of(args, image, index))
            frames = frames[-200:]
            decide(args, policy, frames, index)
        return

    Transport, motion = driver(args)
    with closing(Transport(args)) as robot:
        if args.probe:
            probe(args, robot, motion)
        elif args.record:
            record(args, robot)
        else:
            navigate(args, robot, motion, policy)


def main(argv=None):
    args = parse(argv)
    if args.save:
        args.save.mkdir(parents=True, mode=0o700, exist_ok=False)
        if args.instruction:
            (args.save / "requests").mkdir()
    try:
        run(args)
    except (Exception, KeyboardInterrupt) as exc:
        if args.save:
            event(args, "aborted", error=repr(exc))
        raise


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Interrupted. Verify that the robot is stopped.")
    except (ImportError, EOFError, OSError, HTTPException, RuntimeError, ValueError) as exc:
        sys.exit(f"Aborted: {exc}")
