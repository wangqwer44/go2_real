"""Inference subset of LoopNav's RecurrentHead and LightNav StudentPolicy."""
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file
from torch import nn

from lightnav.agent import StudentAgent
from lightnav.questions import ANSWERS, NUM_ACTIONS

HERE = Path(__file__).resolve().parent


def verify_files():
    # The training machine also had train_state.pt. Only inference files are needed here.
    for line in (HERE / "sha256sums.txt").read_text().splitlines():
        expected, name = line.split()
        with (HERE.parent / name).open("rb") as f:
            actual = hashlib.file_digest(f, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"Unexpected file for M2_mix: {name}")


class MemoryBlock(nn.Module):
    def __init__(self, width, heads, ffn):
        super().__init__()
        self.self_attn = nn.MultiheadAttention(width, heads, batch_first=True)
        self.cross_attn = nn.MultiheadAttention(width, heads, batch_first=True)
        self.ffn = nn.Sequential(nn.Linear(width, ffn), nn.GELU(), nn.Linear(ffn, width))
        self.norms = nn.ModuleList(nn.LayerNorm(width) for _ in range(3))

    def forward(self, m, x):
        m = self.norms[0](m + self.self_attn(m, m, m, need_weights=False)[0])
        m = self.norms[1](m + self.cross_attn(m, x, x, need_weights=False)[0])
        return self.norms[2](m + self.ffn(m))


class RecurrentHead(nn.Module):
    def __init__(self, hidden, *, slots, width, heads, ffn, loops, carry):
        super().__init__()
        if not carry or loops != 2:
            raise ValueError("Expected M2_mix with two loops and persistent state")
        self.loops = loops
        self.initial = nn.Parameter(torch.empty(slots, width))
        self.project = nn.Sequential(nn.LayerNorm(hidden), nn.Linear(hidden, width))
        self.previous = nn.Embedding(NUM_ACTIONS + 1, width)
        self.block = MemoryBlock(width, heads, ffn)
        self.norm = nn.LayerNorm(hidden)
        self.head = nn.Linear(hidden + width, NUM_ACTIONS)

    def forward(self, z, previous, state):
        m = self.initial.unsqueeze(0) if state is None else state
        x = torch.stack([self.project(z), self.previous(previous)], 1)
        for _ in range(self.loops):
            m = self.block(m, x)
        return self.head(torch.cat([self.norm(z), m.mean(1)], -1)), m


class M2Agent(StudentAgent):
    def __init__(self, device):
        verify_files()
        meta = json.loads((HERE / "memory.json").read_text())
        if (meta["run"], meta["training"]["step"], meta["answers"]) != ("M2_mix", 21740, ANSWERS):
            raise ValueError("Wrong M2_mix checkpoint or action order")
        super().__init__(str(HERE.parent / "runtime/model"), device=device)
        self.config = meta["memory"]
        self.memory = RecurrentHead(meta["hidden"], **self.config)
        self.memory.load_state_dict(load_file(str(HERE / "memory.safetensors")), strict=True)
        self.memory.to(self.device).eval()
        self.params += sum(p.numel() for p in self.memory.parameters())

    @torch.inference_mode()
    def decide_step(self, instruction, frames, slots, poses, previous, state):
        if np.shape(poses) != (len(frames), 3) or not np.isfinite(poses).all():
            raise ValueError("M2_mix requires one finite pose per frame")
        if (previous == NUM_ACTIONS) != (state is None):
            raise ValueError("Previous action and memory state disagree")
        start = time.perf_counter()
        # The training encoder reads the ten answer embeddings just before scoring.
        # Keep the exported student's preprocessing, pose encoding and autocast unchanged.
        seen = []
        hook = self.model.dm.scorer.register_forward_pre_hook(lambda _, args: seen.append(args[0]))
        try:
            super().decide(instruction, frames, slots, poses)
        finally:
            hook.remove()
        h, = seen
        z = h.flatten(1)
        if self.device.type == "cuda":
            z = z.bfloat16()
        logits, new = self.memory(z.float(), torch.tensor([previous], device=self.device), state)
        probs = logits.softmax(-1)[0].cpu().numpy()
        if not np.isfinite(probs).all() or not torch.isfinite(new).all().item():
            raise RuntimeError("Non-finite M2_mix result")
        return ANSWERS[int(probs.argmax())], probs.tolist(), (time.perf_counter() - start) * 1000, new
