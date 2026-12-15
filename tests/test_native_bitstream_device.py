"""Device auto-detect from the VERIFY_ID IDCODE (sedga ECP5 builds, #37).

Synthetic bytes only; no vendor bitstream.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import native_bitstream as nb  # noqa: E402

ECP5_12F = 0x21111043


def _stream(idcode, header=True):
    body = (nb.PREAMBLE + b"\xff\xff" + bytes([nb.LSC_RESET_CRC, 0, 0, 0])
            + bytes([nb.VERIFY_ID, 0, 0, 0]) + idcode.to_bytes(4, "big"))
    return (b"\xff\x00meta\x00\xff" if header else b"") + body


@pytest.fixture
def dbroot(tmp_path):
    dj = {"families": {
        "ECP5": {"devices": {"LFE5U-12F": {"idcode": hex(ECP5_12F)}}},
        "MachXO2": {"devices": {"LCMXO2-1200": {"idcode": None}}}}}
    (tmp_path / "devices.json").write_text(json.dumps(dj))
    return str(tmp_path)


@pytest.mark.parametrize("header", [True, False])
def test_idcode_read(header):
    assert nb.bitstream_idcode(_stream(ECP5_12F, header)) == ECP5_12F


def test_device_autodetect(dbroot):
    assert nb.device_for_idcode(ECP5_12F, dbroot) == "LFE5U-12F"
    assert nb.device_for_idcode(0x012ba043, dbroot) == "LCMXO2-1200"


def test_wrong_geometry_is_loud():
    with pytest.raises(nb.ParseError, match="device mismatch"):
        nb.parse(_stream(ECP5_12F, header=False))
