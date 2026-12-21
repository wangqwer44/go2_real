"""Supervised single-step execution shared by both transports. No model or camera work in motion."""
import math
import time
from dataclasses import dataclass

from runtime.lightnav.executor import FORWARD, LEFT, RIGHT, MotionConfig, Segment, wrap

PERIOD = 0.05
MAX_AGE = 0.25
MAX_VIEW_AGE = 6.0
CONFIG = MotionConfig(v_max=0.15, v_min=0.08, w_turn=0.35, w_hold_max=0.15, step_timeout=3.5)


@dataclass(frozen=True)
class State:
    received: float
    stamp: int
    pose: tuple
    tilt: float
    error: int
    mode: str


@dataclass(frozen=True)
class Remote:
    received: float
    held: bool
    neutral: bool
    pressed_at: float
    description: str


class Feedback:
    """Callbacks publish immutable samples. Never refresh a frozen odometry timestamp."""

    def __init__(self):
        self.state = None
        self.remote = None
        self.fault = None

    def odometry(self, stamp, x, y, yaw, roll, pitch, error=0, mode="odom"):
        if self.state and stamp < self.state.stamp:
            self.fault = "odometry clock went backwards"
        if self.state and stamp == self.state.stamp:
            return
        if not all(math.isfinite(v) for v in (x, y, yaw, roll, pitch)):
            self.fault = "invalid odometry"
            return
        self.state = State(time.monotonic(), stamp, (x, y, yaw), max(abs(roll), abs(pitch)), error, str(mode))

    def sport_state(self, msg):
        roll, pitch, yaw = msg.imu_state.rpy
        stamp = msg.stamp.sec * 1_000_000_000 + msg.stamp.nanosec
        self.odometry(stamp, *msg.position[:2], yaw, roll, pitch, msg.error_code, msg.mode)

    def buttons(self, held, neutral, description):
        now = time.monotonic()
        old = self.remote
        continuous = old and old.held and held and now - old.received <= MAX_AGE
        self.remote = Remote(now, held, neutral, old.pressed_at if continuous else now, description)

    def wireless(self, msg):
        centered = all(abs(axis) < 0.15 for axis in (msg.lx, msg.ly, msg.rx, msg.ry))
        self.buttons(centered and msg.keys == 16, centered and msg.keys == 0, f"keys={msg.keys}")

    def checked(self):
        state, remote = self.state, self.remote
        now = time.monotonic()
        if self.fault:
            raise RuntimeError(self.fault)
        if not state or state.stamp <= 0 or now - state.received > MAX_AGE:
            raise RuntimeError("missing, frozen or stale odometry")
        if state.error or state.tilt > math.radians(15):
            raise RuntimeError(f"unsafe posture or state error: {state}")
        if not remote or now - remote.received > MAX_AGE:
            raise RuntimeError("missing or stale operator input")
        return state.pose, remote


def wait_for_press(robot, observed_pose, captured):
    print(f"Release all controls, then hold {robot.enable_label} for ONE step.", flush=True)
    neutral_at = None
    start = time.monotonic()
    while time.monotonic() - captured < MAX_VIEW_AGE:
        pose, remote = robot.checked()
        if math.dist(pose[:2], observed_pose[:2]) > 0.04 or abs(wrap(pose[2] - observed_pose[2])) > 0.07:
            raise RuntimeError("robot moved since capture")
        if remote.neutral and remote.received > start:
            neutral_at = remote.received
        elif neutral_at and remote.held and remote.pressed_at > neutral_at:
            return remote.pressed_at
        elif not remote.held:
            neutral_at = None
        time.sleep(0.02)
    raise RuntimeError("image expired before operator confirmation")


def step(robot, action, observed_pose, captured):
    if action not in (FORWARD, LEFT, RIGHT):
        raise ValueError("invalid motion")
    press = wait_for_press(robot, observed_pose, captured)
    origin, _ = robot.checked()
    segment = Segment(action, 1, origin, CONFIG)
    last = start = time.monotonic()
    progress_time, progress_mark = start, 0.0
    prev = origin
    try:
        while True:
            pose, remote = robot.checked()
            now = time.monotonic()
            if not remote.held or remote.pressed_at != press:
                raise RuntimeError("operator released enable")
            if now - last > MAX_AGE or now - start > CONFIG.step_timeout:
                raise RuntimeError("control deadline exceeded")
            if math.dist(prev[:2], pose[:2]) > 0.07 or abs(wrap(pose[2] - prev[2])) > 0.12:
                raise RuntimeError("odometry jump")
            dx, dy = pose[0] - origin[0], pose[1] - origin[1]
            lateral = -dx * math.sin(origin[2]) + dy * math.cos(origin[2])
            command, _ = segment.update(pose, now - last)
            if segment.blocked:
                raise RuntimeError("blocked step")
            if action == FORWARD:
                if abs(lateral) > 0.07 or abs(segment.turned) > 0.17:
                    raise RuntimeError("forward path drift")
            elif math.hypot(dx, dy) > 0.08:
                raise RuntimeError("position drift during turn")
            if segment.progress() >= progress_mark + 0.12:
                progress_time, progress_mark = now, segment.progress()
            if segment.progress() < -0.12 or now - progress_time > 1.0:
                raise RuntimeError("wrong direction or no progress")
            if segment.finished:
                break
            robot.move(*command)
            prev, last = pose, now
            time.sleep(max(0.0, PERIOD - (time.monotonic() - now)))
    finally:
        robot.stop()
    # Confirm the robot has settled before crediting this step or requesting another image.
    time.sleep(0.25)
    settled, _ = robot.checked()
    time.sleep(0.15)
    end, _ = robot.checked()
    if (math.dist(end[:2], pose[:2]) > 0.06 or abs(wrap(end[2] - pose[2])) > 0.12
            or math.dist(end[:2], settled[:2]) > 0.02 or abs(wrap(end[2] - settled[2])) > 0.04):
        robot.stop()
        raise RuntimeError("motion after stop, check physical stop")
    return end
