"""SimpleVLN's RGB request format and a strict decoder for supervised trials."""
import base64
from http.client import HTTPConnection
from io import BytesIO
import json
import re
import time

from PIL import Image, ImageOps


SIZE = (640, 480)
STEP_NAMES = ("stop", "forward 25 cm", "turn left 15 degrees", "turn right 15 degrees")


def rgb(image):
    return ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), SIZE,
                        method=Image.Resampling.BILINEAR)


def jpeg_url(view):
    stream = BytesIO()
    view.save(stream, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def messages(instruction, frames):
    """frames contains chronological JPEG data URLs, including the current observation."""
    if not frames or not instruction.strip():
        raise ValueError("need an observation and an instruction")
    history = frames[-200:-1] or frames[-1:]
    if len(history) > 8:
        history = [history[round(i * (len(history) - 1) / 7)] for i in range(8)]

    def image(url):
        return {"type": "image_url", "image_url": {"url": url}}

    def text(value):
        return {"type": "text", "text": value}

    return [
        {"role": "system", "content": [text("You are a visual language navigation model.")]},
        {"role": "user", "content": [
            text("Imagine you are a robot programmed for navigation tasks. "
                 "You have been given a video of historical observations"),
            *map(image, history),
            text(" and an image of the current observation"),
            image(frames[-1]),
            text(f". Your assigned task is: '{instruction}'. Analyze this series of images to "
                 "decide your next move, which could involve turning left or right by a "
                 "specific degree or moving forward a certain distance."),
        ]},
    ]


def first_step(answer):
    """Validate the entire answer. Discard subsequent steps, including repeats."""
    if not isinstance(answer, str):
        raise ValueError("missing text in model response")
    value = re.sub(r"^<think>.*?</think>", "", answer.strip(), count=1, flags=re.S).strip()
    wrapped = re.fullmatch(r"<answer>(.*?)</answer>", value, re.S)
    value = wrapped[1] if wrapped else value
    parts = [part.strip().lower() for part in value.split(",")]
    if len(parts) > 3:
        raise ValueError("too many actions in model response")
    actions = []
    for part in parts:
        if part == "stop":
            actions.append(0)
        elif re.fullmatch(r"(?:move )?forward (?:25|50|75)(?: cm)?", part):
            actions.append(1)
        elif turn := re.fullmatch(r"(?:turn )?(left|right) (?:15|30|45)(?: degrees?)?", part):
            actions.append(2 if turn[1] == "left" else 3)
        else:
            raise ValueError(f"unsupported model action {part!r}")
    if 0 in actions[:-1]:
        raise ValueError("action after STOP")
    return actions[0]


class Policy:
    """Talk only to the local vLLM server. Never retry an old observation."""

    def __init__(self, port, model, checkpoint=None):
        self.port = port
        self.model = model
        self.checkpoint = str(checkpoint.resolve()) if checkpoint else None

    def _request(self, path, data=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            if data is None:
                conn.request("GET", path)
            else:
                conn.request("POST", path, json.dumps(data), {"Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read(65537)
            if response.status != 200:
                raise RuntimeError(f"vLLM {path} HTTP {response.status}: {raw[:300]!r}")
            if len(raw) > 65536:
                raise ValueError("oversized vLLM response")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("unexpected vLLM response")
            return body
        finally:
            conn.close()

    def check_model(self):
        models = self._request("/v1/models").get("data")
        if not isinstance(models, list):
            raise ValueError("missing vLLM model list")
        roots = [m.get("root") for m in models if isinstance(m, dict) and m.get("id") == self.model]
        if len(roots) != 1 or not isinstance(roots[0], str) or not roots[0]:
            raise ValueError(f"expected exactly one {self.model!r} with a root in /v1/models")
        if self.checkpoint and roots[0] != self.checkpoint:
            raise ValueError(f"checkpoint mismatch: expected {self.checkpoint!r}, got {roots[0]!r}")
        return roots[0]

    def predict(self, prompt):
        start = time.monotonic()
        result = self._request("/v1/chat/completions", {
            "model": self.model, "messages": prompt, "temperature": 0,
            "top_p": 0.95, "max_completion_tokens": 64,
        })
        ms = round(1000 * (time.monotonic() - start), 1)
        choices = result.get("choices")
        if (result.get("model") != self.model or not isinstance(choices, list)
                or len(choices) != 1 or not isinstance(choices[0], dict)):
            raise ValueError("unexpected model or choices in response")
        choice = choices[0]
        if choice.get("finish_reason") != "stop" or not isinstance(choice.get("message"), dict):
            raise ValueError("incomplete model response")
        answer = choice["message"].get("content")
        return answer, first_step(answer), ms
