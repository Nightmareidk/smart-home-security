"""Builds room_board.mokxi.json (the file you open in app.mokxi.com) from the repository code.

It joins firmware/plant-node/plant_core.h and .cpp, mic_level.h and room_board_test.ino into one sketch,
and adds the wiring from diagram.json.

    python simulator/mokxi/build.py
"""
import json
import pathlib
import re

HERE = pathlib.Path(__file__).resolve().parent
CORE = HERE.parents[1] / "firmware" / "plant-node"


def read(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


header = read(CORE / "plant_core.h").replace("#pragma once", "")
# the simulated soil sensor has a different range from the real one
header = re.sub(r"(#define SOIL_DRY_ADC\s+)\d+", r"\g<1>3431", header)
header = re.sub(r"(#define SOIL_WET_ADC\s+)\d+", r"\g<1>1709", header)
core = read(CORE / "plant_core.cpp").replace('#include "plant_core.h"', "")

board = json.loads(read(HERE / "diagram.json"))
board["projects"] = {"esp32s3cam1": {"files": {"sketch.ino": "\n".join(
    [header, core, read(HERE / "mic_level.h"), read(HERE / "room_board_test.ino")])}}}
out = HERE / "room_board.mokxi.json"
out.write_text(json.dumps(board, indent=1), encoding="utf-8", newline="\n")
print(f"wrote {out.name}: {len(board['parts'])} parts, {len(board['wires'])} wires")
