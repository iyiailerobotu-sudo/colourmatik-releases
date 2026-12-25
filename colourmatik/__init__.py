"""colourMatik — maximum-accuracy scene-to-scene colour matching.

Match one video/image's colours to a reference with measurable (dE00) accuracy,
fully local, output a 3D .cube LUT for Premiere Lumetri / Resolve / any NLE.
"""
import os as _os
import sys as _sys

# Before NumPy is loaded. On Windows its maths library (OpenBLAS) crashed or hung
# the engine when several of our threads used it at once while it ran threads of
# its own (found on the Windows test machine, 25 Dec 2026). With one thread per
# call it is safe, and scene.py spreads the work over the cores itself. The Mac
# uses Apple's Accelerate, which has no such problem.
if _sys.platform != "darwin":
    _os.environ["OPENBLAS_NUM_THREADS"] = "1"

__version__ = "2.0.1"
