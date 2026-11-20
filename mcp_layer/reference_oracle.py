# mcp_layer/reference_oracle.py
"""
QuantumFlex Reference Oracle Pre-Validator (Milestone v3.4)
===========================================================
Pre-validates agent-generated unit tests against certified reference implementations
BEFORE allowing them to execute against developer agent worktrees.

Core Guarantees:
1. Oracle Certification: Tests must pass against the known-good reference implementation.
2. Defect Directionality: If a test fails against reference code, the TEST is defective.
   Prevents Multi-Step Oscillation where developer code is distorted by invalid test assertions.
3. Sandboxed Isolation: Pre-validation occurs in a pristine, ephemeral temporary directory.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger("qflex.reference_oracle")

DEFAULT_REF_DIR = Path("/home/quant/mycelium/benchmarks/reference_implementations")


@dataclass
class ReferenceValidationResult:
    validated: bool
    passed: bool
    skipped: bool = False
    duration_ms: float = 0.0
    error_summary: str = ""
    stdout: str = ""
    stderr: str = ""
    traceback: str = ""


class ReferenceOracle:
    """
    Executes agent-generated tests against certified reference implementations.
    """

    def __init__(self, reference_dir: Path = DEFAULT_REF_DIR) -> None:
        self.reference_dir = reference_dir.resolve()

    def has_reference(self, module_name: str) -> bool:
        ref_file = self.reference_dir / f"{module_name}.py"
        return ref_file.exists() and ref_file.is_file()

    def pre_validate_test_suite(
        self,
        test_code: str,
        module_name: str,
        target_component_name: str,
        timeout_sec: float = 15.0,
    ) -> ReferenceValidationResult:
        """
        Executes test_code against benchmarks/reference_implementations/<module_name>.py
        inside an ephemeral directory.
        """
        ref_file = self.reference_dir / f"{module_name}.py"
        if not ref_file.exists():
            logger.warning("[REFERENCE-ORACLE] No reference implementation for module '%s' at %s", module_name, ref_file)
            return ReferenceValidationResult(
                validated=True,
                passed=True,
                skipped=True,
                error_summary="No reference implementation available; pre-validation skipped.",
            )

        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="qf_oracle_") as temp_dir_str:
            temp_dir = Path(temp_dir_str)

            # 1. Copy reference implementation into temp dir
            dest_ref = temp_dir / f"{module_name}.py"
            shutil.copy2(ref_file, dest_ref)

            # 2. Prepare test file
            # Ensure sys.path includes temp_dir and module is imported
            prepared_test = test_code
            import_preamble = (
                f"import sys\n"
                f"from pathlib import Path\n"
                f"_ref_dir = str(Path(__file__).parent.resolve())\n"
                f"if _ref_dir not in sys.path:\n"
                f"    sys.path.insert(0, _ref_dir)\n"
                f"from {module_name} import *\n\n"
            )
            if "sys.path.insert" not in prepared_test:
                lines = [l for l in prepared_test.splitlines() if not l.startswith(f"from {module_name} import")]
                prepared_test = import_preamble + "\n".join(lines).strip()

            test_file = temp_dir / f"test_{module_name}.py"
            test_file.write_text(prepared_test, encoding="utf-8")

            # 3. Locate pytest executable
            pytest_bin = Path("/home/quant/mycelium/venv/bin/pytest")
            if not pytest_bin.exists():
                pytest_bin = Path(sys.executable).parent / "pytest"

            cmd = [str(pytest_bin), str(test_file.name), "-v"]
            env = os.environ.copy()
            env["PYTHONPATH"] = f"{temp_dir}:{env.get('PYTHONPATH', '')}"

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(temp_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                )
                dt_ms = round((time.monotonic() - t0) * 1000.0, 2)
                passed = proc.returncode == 0
                stdout = proc.stdout
                stderr = proc.stderr
                combined = f"{stdout}\n{stderr}".strip()

                if passed:
                    logger.info("  ✓ [REFERENCE-ORACLE] Test suite PASSED against reference %s (%.1f ms)", module_name, dt_ms)
                    return ReferenceValidationResult(
                        validated=True,
                        passed=True,
                        skipped=False,
                        duration_ms=dt_ms,
                        stdout=stdout,
                        stderr=stderr,
                    )
                else:
                    logger.warning("  ✗ [REFERENCE-ORACLE] Test suite FAILED against reference %s (Exit %d)", module_name, proc.returncode)
                    # Extract traceback snippet
                    tb_snippet = combined[-1200:] if combined else "Test runner returned non-zero with no output."
                    return ReferenceValidationResult(
                        validated=True,
                        passed=False,
                        skipped=False,
                        duration_ms=dt_ms,
                        error_summary=f"Tests failed against certified reference implementation `{module_name}` (Exit {proc.returncode})",
                        stdout=stdout,
                        stderr=stderr,
                        traceback=tb_snippet,
                    )

            except subprocess.TimeoutExpired as exc:
                dt_ms = round((time.monotonic() - t0) * 1000.0, 2)
                logger.error("[REFERENCE-ORACLE] Pytest execution timed out after %.1f sec against reference %s", timeout_sec, module_name)
                return ReferenceValidationResult(
                    validated=True,
                    passed=False,
                    skipped=False,
                    duration_ms=dt_ms,
                    error_summary=f"Test suite execution timed out after {timeout_sec}s against reference implementation.",
                    traceback=f"TimeoutExpired: {exc}",
                )
            except Exception as exc:
                dt_ms = round((time.monotonic() - t0) * 1000.0, 2)
                logger.error("[REFERENCE-ORACLE] Execution error: %s", exc)
                return ReferenceValidationResult(
                    validated=False,
                    passed=False,
                    skipped=False,
                    duration_ms=dt_ms,
                    error_summary=f"Oracle execution exception: {exc}",
                    traceback=str(exc),
                )


# Global singleton
reference_oracle = ReferenceOracle()
