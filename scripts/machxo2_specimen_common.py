"""Shared specimen writer for the MachXO2 specimen generators (#235): one design directory = src/top.v + placement.lpf + design.toml."""
import os


def write(out, name, verilog, lpf, purpose, profile):
    """lpf: a str, or a list of lines. Returns the design name."""
    d = os.path.join(out, name)
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    with open(os.path.join(d, "src", "top.v"), "w") as fh:
        fh.write(verilog)
    with open(os.path.join(d, "placement.lpf"), "w") as fh:
        fh.write(lpf if isinstance(lpf, str) else "\n".join(lpf) + "\n")
    with open(os.path.join(d, "design.toml"), "w") as fh:
        fh.write(f'top = "top"\npurpose = "{purpose}"\nprofile = "{profile}"\n')
    return name
