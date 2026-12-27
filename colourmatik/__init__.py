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

# Packages somebody installed for themselves ("pip install --user") come before
# the ones the engine brings along (.venv sees the bundled runtime's packages as
# the system's): another NumPy there, and the engine does not start.
import site as _site
if getattr(_site, "ENABLE_USER_SITE", False):
    _mine = _os.path.realpath(_site.getusersitepackages())
    _sys.path[:] = [_p for _p in _sys.path if _os.path.realpath(_p or ".") != _mine]

__version__ = "2.0.2"
