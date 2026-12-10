"""Replaced (Stage 3.1). Face recognition now runs inside the one camera program, which opens the camera once:

    cd ai\\vision
    .venv\\Scripts\\python main.py --source 0

Opening the door by face is switched off: no camera program can unlock the door. Fingerprint and PIN are the ways in.
"""
import sys

if __name__ == "__main__":
    sys.exit(__doc__)
