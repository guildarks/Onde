"""Fabrique la liaison du surround (Rust) : .venv\\Scripts\\python outils/fabriquer_surround.py"""
import os
import subprocess
from pathlib import Path

R = Path(__file__).parents[1]
CIBLE = R / "build" / "surround"


def fabriquer():
    # Ni chemin de ce PC dans le fichier, ni DLL à installer.
    options = ["-Ctarget-feature=+crt-static", f"--remap-path-prefix={R}=onde", f"--remap-path-prefix={Path.home()}=~"]
    subprocess.run(["cargo", "build", "--release", "--quiet", "--manifest-path", str(R / "surround" / "Cargo.toml"), "--target-dir", str(CIBLE)],
                   check=True, env={**os.environ, "CARGO_ENCODED_RUSTFLAGS": "\x1f".join(options)})
    return CIBLE / "release" / "onde-surround.exe"


if __name__ == "__main__":
    p = fabriquer()
    print(p, p.stat().st_size // 1024, "Ko")
