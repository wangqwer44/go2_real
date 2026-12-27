"""One robot per local M2_mix server. Only a new first frame can open a drive."""
import json
import zipfile
from http.server import BaseHTTPRequestHandler

from runtime.lightnav.questions import NUM_ACTIONS, answer_index, from_low_level, low_level
from runtime.lightnav.vlnce import decode_request, encode_response

PATH = "/m2_mix/decide"


def headers(moves):
    # Even when the model suggests 75 cm, Go2 completes only 25 cm before it looks again.
    previous = from_low_level(moves[-1], 1) if moves else NUM_ACTIONS
    return {"Go2-Step": str(len(moves)), "Go2-Previous": str(previous)}


class OutOfOrder(ValueError):
    pass


class Drive:
    def __init__(self, agent):
        self.agent = agent
        self.expected = self.state = None

    def decide(self, request, step, previous):
        episode, instruction = request["episode"], request["instruction"]
        frames, slots = request["frames"], request["slots"]
        if not episode or not instruction.strip() or not 0 <= step < 12:
            raise ValueError("Invalid drive, instruction or step")
        if len(frames) != min(step + 1, 8) or slots != list(range(8 - len(frames), 8)):
            raise ValueError("Unexpected camera history")
        if step == 0:
            if previous != NUM_ACTIONS:
                raise ValueError("First step cannot have a previous action")
            self.expected = self.state = None
        elif self.expected != (episode, instruction, step, previous):
            raise OutOfOrder("Drive, instruction, step or completed action mismatch. Restart the drive.")
        answer, probs, ms, state = self.agent.decide_step(
            instruction, frames, slots, request["poses"], previous, self.state)
        action, _ = low_level(answer_index(answer))
        if action and step < 11:
            self.expected = (episode, instruction, step + 1, from_low_level(action, 1))
            self.state = state
        else:
            self.expected = self.state = None
        return encode_response(answer, probs, ms)


def make_handler(agent, info):
    drive = Drive(agent)

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, json.dumps(info).encode())
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != PATH:
                return self.send_error(404, "Use run.py --model m2_mix")
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 8 * 1024 * 1024:
                    raise ValueError("Invalid request size")
                out = drive.decide(decode_request(self.rfile.read(size)), int(self.headers["Go2-Step"]),
                                   int(self.headers["Go2-Previous"]))
            except OutOfOrder as exc:
                return self.reply(409, json.dumps({"error": str(exc)}).encode())
            except (KeyError, TypeError, ValueError, EOFError, zipfile.BadZipFile) as exc:
                return self.reply(400, json.dumps({"error": str(exc)}).encode())
            info["decisions"] += 1
            self.reply(200, out)

        def log_message(self, *args):
            pass

    return Handler
