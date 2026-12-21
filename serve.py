"""Serve the exported student over loopback, independently of ROS or DDS."""
import argparse
import os
import sys
from http.server import HTTPServer
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent / "runtime"
sys.path.insert(0, str(RUNTIME))
os.environ["HF_HUB_OFFLINE"] = "1"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device", default="cuda")
    p.add_argument("--port", default=8765, type=int)
    args = p.parse_args()
    if not (RUNTIME / "model/model.safetensors").is_file():
        p.error("Missing runtime/model/model.safetensors. Run bash download_model.sh in the repository.")

    from lightnav.agent import StudentAgent
    from lightnav.server import make_handler

    model = StudentAgent(str(RUNTIME / "model"), device=args.device)
    info = dict(ckpt="runtime/model", params=model.params, device=args.device, tau_stop=None,
                pose=model.cfg.pose, decisions=0)
    with HTTPServer(("127.0.0.1", args.port), make_handler(model, info)) as server:
        print(f"LightNav ready on http://127.0.0.1:{args.port} ({model.params:,} parameters)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
