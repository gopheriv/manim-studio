"""Prove that this Linux Docker host enforces the render sandbox limits, not just accepts them.

Each probe starts a throwaway container from the release image with exactly the flags the
sandbox broker uses (sandbox_transport.container_command) and a probe in place of the renderer.

    python3 services/api/scripts/verify_render_limits.py IMAGE_ID --evidence limits.json

A host without swap accounting cannot bound memory plus swap; that is reported as a failure
unless --allow-swap-gap is given for a disposable development host.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from sandbox_transport import ENTRY_LIMITS, container_command  # noqa: E402

PROBE = r"""
import json, os, socket, sys, time
mode = sys.argv[1]
def read(name):
    try:
        return open('/sys/fs/cgroup/' + name).read().strip()
    except FileNotFoundError:
        return None
if mode == 'cgroup':
    print(json.dumps({name: read(name) for name in ('memory.max', 'memory.swap.max', 'pids.max', 'cpu.max')}))
elif mode == 'memory':
    blocks = []
    for _ in range(40):  # Up to 2.5 GiB in 64 MiB steps, each page touched.
        blocks.append(bytearray(64 * 1024 * 1024))
        print(len(blocks) * 64, flush=True)
    # Reached only when the memory limit did not stop the process.
    print(json.dumps({'memoryCurrent': read('memory.current'), 'swapCurrent': read('memory.swap.current'),
                      'events': read('memory.events')}), flush=True)
elif mode == 'pids':
    children = 0
    try:
        while children < 200:
            if os.fork() == 0:
                time.sleep(30)
                os._exit(0)
            children += 1
    except OSError as error:
        print(json.dumps({'children': children, 'error': error.strerror}))
        os._exit(0)
    print(json.dumps({'children': children, 'error': None}))
    os._exit(0)
elif mode == 'cpu':
    def usage():
        return int(dict(line.split() for line in open('/sys/fs/cgroup/cpu.stat'))['usage_usec'])
    start, wall = usage(), time.monotonic()
    workers = []
    for _ in range(4):
        pid = os.fork()
        if pid == 0:
            end = time.monotonic() + 4
            while time.monotonic() < end:
                pass
            os._exit(0)
        workers.append(pid)
    for pid in workers:
        os.waitpid(pid, 0)
    print(json.dumps({'cpus': round((usage() - start) / 1e6 / (time.monotonic() - wall), 2), 'busyProcesses': 4}))
elif mode == 'fsize':
    written = 0
    try:
        with open('/work/large', 'wb') as stream:
            chunk = b'\0' * (1024 * 1024)
            while written < 400 * 1024 * 1024:
                stream.write(chunk)
                stream.flush()
                written += len(chunk)
    except OSError as error:
        print(json.dumps({'written': written, 'error': error.strerror}))
    else:
        print(json.dumps({'written': written, 'error': None}))
elif mode == 'isolation':
    try:
        socket.create_connection(('1.1.1.1', 53), timeout=3).close()
        network = 'reachable'
    except OSError as error:
        network = error.strerror
    try:
        open('/app/probe', 'w').close()
        rootfs = 'writable'
    except OSError as error:
        rootfs = error.strerror
    interfaces = sorted(line.split(':')[0].strip() for line in open('/proc/net/dev').readlines()[2:])
    status = dict(line.split(':', 1) for line in open('/proc/self/status') if ':' in line)
    print(json.dumps({'network': network, 'interfaces': interfaces, 'rootfs': rootfs, 'uid': os.getuid(),
                      'capEff': status['CapEff'].strip(), 'noNewPrivs': status['NoNewPrivs'].strip()}))
"""


def probe(image: str, mode: str, timeout: int = 120) -> tuple[int, str, dict]:
    name = f"manim-limit-probe-{uuid4().hex[:12]}"
    broker = container_command(image, name)
    flags = [flag for flag in broker[:broker.index(image)] if flag not in {"--rm", "--interactive"}]
    try:
        result = subprocess.run([*flags, image, "-c", PROBE, mode], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout)
        state = json.loads(subprocess.check_output(["docker", "inspect", "--format", "{{json .State}}", name], text=True))
        return result.returncode, result.stdout.strip(), state
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", help="the release image ID used by the sandbox broker")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--allow-swap-gap", action="store_true",
                        help="report, rather than fail, a host without swap accounting (disposable hosts only)")
    args = parser.parse_args()
    info = json.loads(subprocess.check_output(["docker", "info", "--format", "{{json .}}"], text=True))
    results: dict = {"image": args.image, "kernel": info.get("KernelVersion"), "cgroupVersion": info.get("CgroupVersion"),
                     "cgroupDriver": info.get("CgroupDriver"), "dockerWarnings": info.get("Warnings") or [],
                     "checks": {}, "gaps": []}
    failures = []

    def check(name: str, passed: bool, details: dict) -> None:
        results["checks"][name] = {"status": "passed" if passed else "failed", **details}
        print(f"{'PASS' if passed else 'FAIL'} {name}: {json.dumps(details)}", flush=True)
        if not passed:
            failures.append(name)

    if info.get("CgroupVersion") != "2":
        check("cgroup_v2", False, {"cgroupVersion": info.get("CgroupVersion")})

    _, output, _ = probe(args.image, "cgroup")
    cgroup = json.loads(output)
    check("cgroup_files", cgroup["memory.max"] == str(2 * 1024 ** 3) and cgroup["pids.max"] == "96"
          and cgroup["cpu.max"] == "200000 100000", cgroup)
    swap_bounded = cgroup["memory.swap.max"] == "0"
    if not swap_bounded:
        gap = f"memory.swap.max is {cgroup['memory.swap.max']!r}: memory plus swap is not bounded on this host."
        results["gaps"].append(gap)
        if not args.allow_swap_gap:
            failures.append("swap_accounting")
        print(f"{'GAP' if args.allow_swap_gap else 'FAIL'} swap_accounting: {gap}", flush=True)

    started = time.monotonic()
    code, output, state = probe(args.image, "memory", timeout=240)
    lines = output.splitlines()
    allocated = [int(line) for line in lines if line.isdecimal()]
    details = {"exitCode": code, "oomKilled": state["OOMKilled"], "lastAllocatedMiB": allocated[-1] if allocated else 0,
               "seconds": round(time.monotonic() - started, 1)}
    if code == 0 and lines and lines[-1].startswith("{"):
        details["unboundedState"] = json.loads(lines[-1])
    killed = code == 137 and state["OOMKilled"] and details["lastAllocatedMiB"] < 2048
    if not killed and not swap_bounded and code == 0 and args.allow_swap_gap:
        # memory.max still caps resident memory; the excess went to swap because swap is not accounted.
        results["gaps"].append(f"A 2.5 GiB allocation completed by swapping: {json.dumps(details)}")
        results["checks"]["memory_limit_enforced"] = {"status": "gap", **details}
        print(f"GAP memory_limit_enforced: {json.dumps(details)}", flush=True)
    else:
        check("memory_limit_enforced", killed, details)

    _, output, _ = probe(args.image, "pids")
    pids = json.loads(output)
    check("pids_limit_enforced", pids["error"] is not None and pids["children"] < 96, pids)

    _, output, _ = probe(args.image, "cpu")
    cpu = json.loads(output)
    check("cpu_limit_enforced", cpu["cpus"] <= 2.2, cpu)

    _, output, _ = probe(args.image, "fsize")
    fsize = json.loads(output)
    check("file_size_limit_enforced", fsize["error"] is not None and fsize["written"] <= ENTRY_LIMITS["output.mp4"], fsize)

    _, output, _ = probe(args.image, "isolation")
    isolation = json.loads(output)
    check("isolation", isolation["network"] != "reachable" and isolation["interfaces"] == ["lo"]
          and isolation["rootfs"] != "writable" and isolation["uid"] == 10001
          and int(isolation["capEff"], 16) == 0 and isolation["noNewPrivs"] == "1", isolation)

    leftovers = subprocess.check_output(["docker", "ps", "-aq", "--filter", "name=manim-limit-probe-"], text=True).split()
    check("probe_cleanup", not leftovers, {"leftovers": leftovers})
    results["status"] = "failed" if failures else ("passed-with-gaps" if results["gaps"] else "passed")
    if args.evidence:
        args.evidence.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
