"""Unitree Go2 SDK2 transport. The preview path never creates a SportClient."""
import io
import os
import socket
import sys
import time
from pathlib import Path

from PIL import Image
from motion import Feedback


class SDK2(Feedback):
    enable_label = "R2"

    def __init__(self, args):
        super().__init__()
        socket.if_nametoindex(args.interface)
        sdk = Path(__file__).resolve().parent / ".sdk"
        if (sdk / "python").is_dir():
            os.environ["CYCLONEDDS_HOME"] = str(sdk / "dds")
            sys.path.insert(0, str(sdk / "python"))
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber
        from unitree_sdk2py.go2.video.video_client import VideoClient
        from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_, WirelessController_

        ChannelFactoryInitialize(0, args.interface)
        self.subs = []
        for topic, typ, callback in (("rt/sportmodestate", SportModeState_, self.sport_state),
                                     ("rt/wirelesscontroller", WirelessController_, self.wireless)):
            sub = ChannelSubscriber(topic, typ)
            sub.Init(callback, 1)
            self.subs.append(sub)
        self.camera = VideoClient()
        self.camera.SetTimeout(2.0)
        self.camera.Init()
        self.sport = None
        if args.execute:
            from unitree_sdk2py.go2.sport.sport_client import SportClient
            self.sport = SportClient()
            self.sport.SetTimeout(0.4)
            self.sport.Init()

    def frame(self):
        requested = time.monotonic()
        code, data = self.camera.GetImageSample()
        if code != 0 or not data:
            raise RuntimeError(f"Go2 camera error {code}")
        with Image.open(io.BytesIO(bytes(data))) as image:
            return image.convert("RGB"), requested

    def move(self, vx, vy, wz):
        code = self.sport.Move(float(vx), float(vy), float(wz))
        if code != 0:
            raise RuntimeError(f"Move failed ({code})")

    def stop(self):
        code = self.sport.StopMove()
        if code != 0:
            retry = self.sport.StopMove()
            raise RuntimeError(f"StopMove failed ({code}), retry returned {retry}. Check physical stop!")

    def close(self):
        for sub in self.subs:
            sub.Close()
