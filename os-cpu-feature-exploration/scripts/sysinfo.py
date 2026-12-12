"""Record the measurement environment: CPU, topology, caches, SMT, OS, power plan / governor, huge-page
support, virtualization, compiler, timer, perf availability. Writes <out>/sysinfo.json and sysinfo.txt.

usage: python scripts/sysinfo.py results/<tag>
"""
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import IS_WINDOWS, ROOT, placements, read_text, run_bench, topology, write_text  # noqa: E402


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=isinstance(cmd, str))
        return (p.stdout or p.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return f"unavailable: {e}"


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def powershell(script):
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe:
        return None
    return sh([exe, "-NoProfile", "-Command", script], timeout=60)


def windows_info():
    info = {}
    ps = powershell(
        "$p=Get-CimInstance Win32_Processor; $o=Get-CimInstance Win32_OperatingSystem; "
        "$c=Get-CimInstance Win32_ComputerSystem; "
        "[pscustomobject]@{cpu=$p.Name; cores=$p.NumberOfCores; logical=$p.NumberOfLogicalProcessors; "
        "max_mhz=$p.MaxClockSpeed; l2_kb=$p.L2CacheSize; l3_kb=$p.L3CacheSize; os=$o.Caption; build=$o.BuildNumber; "
        "ram_gb=[math]::Round($c.TotalPhysicalMemory/1GB,1); hypervisor_present=$c.HypervisorPresent} | ConvertTo-Json")
    try:
        info.update(json.loads(ps))
    except Exception:  # noqa: BLE001
        info["cim_error"] = ps
    # Virtualization-based security puts Windows itself under Hyper-V: TLB misses then need two-level
    # (nested) page walks, which makes 4 KiB pages more expensive. Record it.
    vbs = powershell(
        "$d=Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\\Microsoft\\Windows\\DeviceGuard "
        "-ErrorAction SilentlyContinue; if ($d) { [pscustomobject]@{vbs_status=$d.VirtualizationBasedSecurityStatus; "
        "services_running=$d.SecurityServicesRunning} | ConvertTo-Json -Compress }")
    try:
        v = json.loads(vbs) if vbs else {}
        status = {0: "off", 1: "enabled, not running", 2: "running"}.get(v.get("vbs_status"), str(v.get("vbs_status")))
        info["vbs"] = status
        info["vbs_services_running"] = v.get("services_running")
    except Exception:  # noqa: BLE001
        info["vbs"] = vbs or "unknown"
    info["power_plan"] = sh("powercfg /getactivescheme")
    return info


def linux_info():
    info = {}
    cpuinfo = read("/proc/cpuinfo") or ""
    for line in cpuinfo.splitlines():
        if line.startswith("model name"):
            info["cpu"] = line.split(":", 1)[1].strip()
            break
    info["lscpu"] = sh("lscpu")
    info["governor"] = read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor") or "n/a (no cpufreq: VM or fixed)"
    info["boost"] = read("/sys/devices/system/cpu/cpufreq/boost")
    info["smt_control"] = read("/sys/devices/system/cpu/smt/control")
    info["thp_enabled"] = read("/sys/kernel/mm/transparent_hugepage/enabled")
    info["thp_defrag"] = read("/sys/kernel/mm/transparent_hugepage/defrag")
    info["hugetlb_pages"] = read("/proc/sys/vm/nr_hugepages")
    info["perf_event_paranoid"] = read("/proc/sys/kernel/perf_event_paranoid")
    info["numa"] = sh("lscpu | grep -i numa")
    info["hypervisor"] = "yes" if "hypervisor" in cpuinfo else "no"
    mem = read("/proc/meminfo") or ""
    info["mem_total"] = next((l.split(":")[1].strip() for l in mem.splitlines() if l.startswith("MemTotal")), None)
    return info


def perf_status():
    if IS_WINDOWS:
        return "not available on Windows (perf is Linux-only); OS statistics used instead"
    if not shutil.which("perf"):
        return "perf not installed"
    out = sh(["perf", "stat", "-x,", "-e", "cycles,dTLB-load-misses", "true"])
    if "<not supported>" in out or "not counted" in out or "Permission" in out or "Error" in out:
        return "perf present but hardware counters unavailable: " + out.replace("\n", " | ")[:300]
    return "available"


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "results" / "run")
    out.mkdir(parents=True, exist_ok=True)
    topo = topology()
    huge, _, _ = run_bench(["hugecheck"])
    clock, _, _ = run_bench(["clock", "--cpu", placements(topo)["victim"]])
    ncores = len(set(topo["core"]))
    info = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "msystem": os.environ.get("MSYSTEM"),
        "logical_cpus": topo["ncpu"],
        "physical_cores": ncores,
        "smt_active": topo["ncpu"] > ncores,
        "l3_groups": len(set(topo["l3"])),
        "topology": {"core": topo["core"], "l3": topo["l3"]},
        "placements": placements(topo),
        "timer": topo["timer"],
        "huge_page_status": topo["huge_status"],
        "hugecheck": huge,
        "clock_ghz_victim_cpu": clock and clock.get("ghz"),
        "perf": perf_status(),
        "compiler": read_text(ROOT / "build" / "compiler.txt") if (ROOT / "build" / "compiler.txt").exists() else None,
        "priority": "HIGH_PRIORITY_CLASS (Windows); default nice (Linux)",
    }
    info.update(windows_info() if IS_WINDOWS else linux_info())
    write_text(out / "sysinfo.json", json.dumps(info, indent=1))
    lines = [f"{k}: {v}" for k, v in info.items() if k != "lscpu"]
    write_text(out / "sysinfo.txt", "\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
