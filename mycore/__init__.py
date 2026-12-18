"""mycore — self-developed kernel scaffold (P4-1a).

Public surface:
    from mycore import run_turn, build_registry, ChatClient, compact
"""
# Bundled portable runtime packages (edge-tts / sherpa-onnx / numpy) live
# under <repo>/runtime; a green build's isolated interpreter does not add that
# site-packages itself. Add it before submodule imports so voice support works
# offline in every packaged folder (car VOICE-5).
def _add_bundled_runtime_packages() -> None:
    import sys
    from pathlib import Path
    runtime = Path(__file__).resolve().parent.parent / "runtime"
    for sub in (runtime / "lib" / "python3.12" / "site-packages",
                runtime / "Lib" / "site-packages"):
        if sub.is_dir() and str(sub) not in sys.path:
            sys.path.append(str(sub))

_add_bundled_runtime_packages()

from .loop import TurnResult, run_turn, run_turn_bounded
from .model import ChatClient, ModelConfig, ModelError
from .tools import ToolError, build_registry
from .compact import compact, measure

__all__ = ["run_turn", "run_turn_bounded", "TurnResult", "ChatClient", "ModelConfig", "ModelError",
           "ToolError", "build_registry", "compact", "measure"]
__version__ = "0.1.0-a1"
