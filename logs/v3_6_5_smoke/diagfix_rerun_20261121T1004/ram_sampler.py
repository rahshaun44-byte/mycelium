"""Read-only RAM sampler for the v3.6.5 diagfix smoke run.

Every 2 s until the watched PID exits, append one CSV row to ram_samples.csv:
system memory from /proc/meminfo, the summed RSS of every `ollama` process (the server and its
model runners, read from /proc/<pid>/status), and the models Ollama reports loaded (/api/ps).
It never signals, throttles or writes to anything else.

usage: python3 ram_sampler.py <pid-to-watch> <out.csv>
"""
import csv
import json
import os
import sys
import time
import urllib.request
from pathlib import Path


def meminfo_kib():
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        out[k] = int(v.split()[0])
    return out


def ollama_rss_kib():
    total, n = 0, 0
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            status = (d / "status").read_text()
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except (OSError, PermissionError):
            continue
        if "ollama" not in cmd.split(" ", 1)[0] and "ollama runner" not in cmd:
            continue
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                total += int(line.split()[1])
                n += 1
    return total, n


def loaded_models():
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as r:
            data = json.load(r)
        return ";".join(f"{m['name']}={m.get('size', 0)}" for m in data.get("models", []))
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}"


def main():
    pid, out = int(sys.argv[1]), Path(sys.argv[2])
    new = not out.exists()
    with out.open("a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["ts", "mem_total_kib", "mem_available_kib", "mem_used_kib", "swap_used_kib",
                        "ollama_rss_kib", "ollama_procs", "ollama_loaded"])
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            m = meminfo_kib()
            rss, n = ollama_rss_kib()
            w.writerow([round(time.time(), 1), m["MemTotal"], m["MemAvailable"], m["MemTotal"] - m["MemAvailable"],
                        m["SwapTotal"] - m["SwapFree"], rss, n, loaded_models()])
            fh.flush()
            time.sleep(2)


if __name__ == "__main__":
    main()
