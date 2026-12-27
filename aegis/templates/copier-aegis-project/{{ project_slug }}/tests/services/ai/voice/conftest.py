"""What every voice test is collected with."""

from importlib.util import find_spec

# A cascade call's ear runs on numpy, which only a stack with a local
# model installs (onnxruntime brings it).
collect_ignore_glob = [] if find_spec("numpy") else ["test_cascade_*.py"]
