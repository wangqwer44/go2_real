"""Export the inference subset from the checkout. Only needed when building a bundle."""
import argparse
import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent / "light_nav"
LIGHTNAV = "__init__ agent data executor model pose questions server vlnce".split()
# Laya v0.4.31 loads the question formatter through train.to_internal and Agent.
LAYA = "__init__ agent _compile calibrate common confidence email hooks lang presets revisions router structured train".split()
WEIGHTS = (
    "lightnav_config.json", "model.safetensors", "encoder/config.json", "vision/config.json",
    "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json", "tokenizer/special_tokens_map.json",
)


def copy(src, dst, files):
    for rel in files:
        path = dst / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src / rel, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=REPO / "runs/F_d3_sig/last")
    args = parser.parse_args()
    dest = HERE / "runtime"
    if dest.exists():
        parser.error("runtime already exists. Move it aside before rebuilding.")
    laya = REPO / "third_party/laya_src"
    meta = json.loads((args.checkpoint / "lightnav_config.json").read_text())
    if meta["num_actions"] != 10 or meta["config"]["num_frames"] != 8 or not meta["config"]["pose"]:
        parser.error("expected an 8-frame pose checkpoint with 10 actions")
    with tempfile.TemporaryDirectory(dir=HERE, prefix=".runtime-") as tmp:
        stage = Path(tmp) / "export"
        copy(REPO / "lightnav", stage / "lightnav", [name + ".py" for name in LIGHTNAV])
        copy(laya / "laya", stage / "laya", [name + ".py" for name in LAYA])
        copy(laya, stage / "laya", ["LICENSE"])
        copy(args.checkpoint, stage / "model", WEIGHTS)
        stage.rename(dest)
    print(f"Exported {args.checkpoint} to {dest}")


if __name__ == "__main__":
    main()
