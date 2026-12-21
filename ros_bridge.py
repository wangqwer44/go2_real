"""ROS 2 adapters for an existing velocity bridge or the official Unitree message packages."""
import io
import json
import math
import threading
import time

from PIL import Image
from motion import Feedback


def image_rgb(msg):
    if not hasattr(msg, "encoding"):
        with Image.open(io.BytesIO(bytes(msg.data))) as image:
            return image.convert("RGB")
    mode = {"rgb8": "RGB", "bgr8": "BGR", "rgba8": "RGBA", "bgra8": "BGRA"}.get(msg.encoding)
    if not mode or msg.step < len(mode) * msg.width:
        raise RuntimeError(f"Unsupported RGB encoding/stride: {msg.encoding}, {msg.step}")
    return Image.frombytes("RGBA" if len(mode) == 4 else "RGB", (msg.width, msg.height),
                           bytes(msg.data), "raw", mode, msg.step, 1).convert("RGB")


def stamp_ns(msg):
    stamp = msg.header.stamp
    return stamp.sec * 1_000_000_000 + stamp.nanosec


class ROSBridge(Feedback):
    def __init__(self, args):
        super().__init__()
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from rclpy.signals import SignalHandlerOptions
        from sensor_msgs.msg import CompressedImage, Image as RawImage, Joy

        self.native = args.backend == "unitree_ros2"
        if self.native:
            from unitree_api.msg import Request
            from unitree_go.msg import SportModeState, WirelessController
            self.command = Request
            state_type, remote_type = SportModeState, WirelessController
            state_cb, remote_cb = self.sport_state, self.wireless
            topics = ("/sportmodestate", "/wirelesscontroller", "/api/sport/request")
            self.enable_label = "R2"
        else:
            from geometry_msgs.msg import Twist
            from nav_msgs.msg import Odometry
            self.command = Twist
            state_type, remote_type = Odometry, Joy
            state_cb, remote_cb = self._odom, self._joy
            topics = ("/odom", "/joy", "/cmd_vel")
            self.button = args.enable_button
            self.joy_stamp = 0
            self.enable_label = f"Joy button {self.button}"

        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        self.node = rclpy.create_node("lightnav_go2")
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.latest = None
        self.node.create_subscription(CompressedImage if args.compressed else RawImage,
                                      args.camera, self._camera, qos)
        self.node.create_subscription(state_type, args.state or topics[0], state_cb, qos)
        self.node.create_subscription(remote_type, args.remote or topics[1], remote_cb, qos)
        self.pub = self.node.create_publisher(self.command, args.cmd or topics[2], 1) if args.execute else None
        self.executor = SingleThreadedExecutor()
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()

    def _camera(self, msg):
        stamp = stamp_ns(msg)
        if not self.latest or stamp > self.latest[1]:
            self.latest = time.monotonic(), stamp, msg

    def frame(self):
        start = time.monotonic()
        while time.monotonic() - start < 3.0:
            sample = self.latest
            if sample and sample[0] > start and sample[1] > 0:
                return image_rgb(sample[2]), sample[0]
            time.sleep(0.01)
        raise RuntimeError("No new timestamped ROS camera frame. Check topic, type, QoS and bridge.")

    def _joy(self, msg):
        stamp = stamp_ns(msg)
        if stamp <= self.joy_stamp:
            return
        self.joy_stamp = stamp
        pressed = [i for i, button in enumerate(msg.buttons) if button]
        self.buttons(pressed == [self.button], not pressed, f"buttons={pressed}")

    def _odom(self, msg):
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        x, y, z, w = q.x, q.y, q.z, q.w
        if not 0.99 < math.hypot(x, y, z, w) < 1.01:
            self.fault = "invalid orientation quaternion"
            return
        roll = math.atan2(2*(w*x + y*z), 1 - 2*(x*x + y*y))
        pitch = math.asin(max(-1, min(1, 2*(w*y - z*x))))
        yaw = math.atan2(2*(w*z + x*y), 1 - 2*(y*y + z*z))
        self.odometry(stamp_ns(msg), p.x, p.y, yaw, roll, pitch)

    def _publish(self, velocity):
        msg = self.command()
        if self.native:
            msg.header.identity.api_id = 1003 if velocity is None else 1008
            if velocity is not None:
                msg.parameter = json.dumps(dict(zip(("x", "y", "z"), velocity)))
        elif velocity is not None:
            msg.linear.x, msg.linear.y, msg.angular.z = velocity
        self.pub.publish(msg)

    def move(self, vx, vy, wz):
        if self.pub.get_subscription_count() < 1:
            raise RuntimeError("no ROS command subscriber")
        self._publish((float(vx), float(vy), float(wz)))

    def stop(self):
        for _ in range(3):
            self._publish(None)
            time.sleep(0.04)

    def close(self):
        import rclpy
        self.executor.shutdown()
        self.thread.join(timeout=1)
        self.node.destroy_node()
        rclpy.try_shutdown()
