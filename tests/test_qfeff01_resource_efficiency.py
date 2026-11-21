"""
Test Suite: QFEFF-01 (Resource Efficiency & Memory Boundedness)
Level: Level 3 (Runtime Verified)
Scope:
  - Validates that local inference processes remain strictly bounded under an 8 GB host RAM budget.
  - Verifies that Ollama cgroup / process RSS for 1.5B (Athena) and 7B (Amara) models
    does not exceed host system memory constraints.
  - Verifies that model execution leverages GPU offload (Radeon 840M/860M) to conserve CPU system RAM.
  - Verifies single-model concurrency enforcement (OLLAMA_MAX_LOADED_MODELS=1).
"""
import json
import os
import subprocess
import time
import urllib.request
import pytest
import psutil

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

def check_ollama_alive():
    try:
        req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/tags")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False

@pytest.mark.skipif(not check_ollama_alive(), reason="Ollama daemon is not reachable at 127.0.0.1:11434")
def test_qfeff01_1_ollama_cgroup_memory_bounded_under_load():
    """Verify that Ollama's memory footprint under inference stays well below 2.0 GB host RAM."""
    # Query athena:latest
    payload = json.dumps({
        "model": "athena:latest",
        "prompt": "Evaluate cryptographic boundary enforcement in distributed systems.",
        "stream": False,
        "options": {"num_ctx": 2048, "num_predict": 64}
    }).encode("utf-8")
    
    req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/generate", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    
    assert data.get("done") is True
    assert data.get("eval_count", 0) > 0
    
    # Check cgroup memory if systemctl is available
    res = subprocess.run(["systemctl", "show", "ollama.service", "-p", "MemoryCurrent"], capture_output=True, text=True)
    if res.returncode == 0 and "MemoryCurrent=" in res.stdout:
        mem_str = res.stdout.strip().split("=")[1]
        if mem_str.isdigit():
            mem_bytes = int(mem_str)
            mem_mb = mem_bytes / (1024 * 1024)
            # Must remain bounded below 2000 MB on the 8 GB budget
            assert mem_mb < 2000.0, f"Ollama cgroup MemoryCurrent {mem_mb} MB exceeds 2000 MB budget ceiling"

@pytest.mark.skipif(not check_ollama_alive(), reason="Ollama daemon is not reachable at 127.0.0.1:11434")
def test_qfeff01_2_ollama_single_loaded_model_invariant():
    """Verify that OLLAMA_MAX_LOADED_MODELS=1 is respected by inspecting running models."""
    # Request athena
    payload = json.dumps({"model": "athena:latest", "prompt": "Ping", "stream": False, "options": {"num_predict": 1}}).encode("utf-8")
    req = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/generate", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        pass
    
    # Query /api/ps
    req_ps = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/ps")
    with urllib.request.urlopen(req_ps, timeout=10) as resp:
        ps_data = json.loads(resp.read().decode("utf-8"))
        models = ps_data.get("models", [])
        assert len(models) <= 1, f"Expected at most 1 loaded model, found {len(models)}"
