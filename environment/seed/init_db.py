import sys
from pathlib import Path

# In the image this script and model.py live in the same directory.
services = Path(__file__).resolve().parents[1] / "services"
if services.is_dir():
    sys.path.insert(0, str(services))

from model import init

if __name__ == "__main__":
    init()
