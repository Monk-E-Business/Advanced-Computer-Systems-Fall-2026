# Running on Windows 11 (MSYS2 UCRT64)

Everything runs natively on Windows: no WSL, no VM. (Inside WSL2 or any VM, pinning a thread to a vCPU does
not pin it to a physical core, so the placement experiments would be meaningless there.)

## 1. One-time setup

**MSYS2 packages.** If you still have MSYS2 from Project #1 you already have most of these. In the
**MSYS2 UCRT64** shell:

```bash
pacman -S --needed mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-numpy \
  mingw-w64-ucrt-x86_64-python-pandas mingw-w64-ucrt-x86_64-python-matplotlib unzip git
```

**Allow 2 MiB pages ("Lock pages in memory").** Windows only hands out large pages to accounts that hold
`SeLockMemoryPrivilege`.

1. Press Win + R, type `secpol.msc`, press Enter (available on Windows 11 Pro).
2. Go to **Local Policies → User Rights Assignment → Lock pages in memory**.
3. **Add User or Group…**, type your Windows user name, **Check Names**, OK, OK.
4. **Sign out and back in** (or restart). The privilege only appears in new logon sessions.

**Use an elevated shell for the runs.** For an administrator account, Windows removes this privilege from
normal (non-elevated) processes. Start MSYS2 with: Start menu → type "MSYS2 UCRT64" → right-click →
**Run as administrator**.

## 2. Check that huge pages work

In the elevated MSYS2 UCRT64 shell:

```bash
cd ~
unzip os-cpu-feature-exploration.zip      # or: cd to where you unzipped it
cd os-cpu-feature-exploration
bash scripts/build.sh
./build/bench.exe hugecheck
```

You want `"alloc_ok":true ... "huge_frac":1 ... "usable":true`. If you instead see
`SeLockMemoryPrivilege NOT held` or `error 1314`, the privilege is missing: recheck step 1, sign out and in,
and make sure the shell is elevated. `error 1450` means Windows could not find enough contiguous free memory:
close large programs or restart, then try again.

## 3. Run

```bash
bash scripts/run_all.sh --quick --tag smoke     # ~3 min end-to-end smoke test
bash scripts/run_all.sh --tag my-pc             # full run, ~25-35 min
```

While the full run is going:

- Plug in the laptop if it is one, close other programs, and leave the PC alone (no browser, no games).
- Leave the power plan as it is; it is recorded either way. "Balanced" with the default power mode is fine.
- The runs use HIGH priority and spin on specific cores, so the PC may feel sluggish; that is expected.

Results land in `results/my-pc/`: `summary.md` (key numbers and validity checks first), `figures/`,
`processed/` and `raw/`.

## 4. Things specific to Windows

- **No perf.** `perf` is Linux-only. The Windows run records OS statistics instead: page faults
  (`GetProcessMemoryInfo`), which pages really are large (`QueryWorkingSetEx`) and which CPU the thread is on
  (`GetCurrentProcessorNumber`, sampled every 10 ms) to count migrations. AMD uProf could add hardware
  counters, but it is not scripted here.
- **Virtualization-based security.** If Memory Integrity / VBS is on (common on Windows 11), Windows itself
  runs on top of Hyper-V. A TLB miss then walks two sets of page tables (guest and nested), which makes 4 KiB
  pages more expensive and huge pages more useful. `sysinfo.json` records whether VBS is running; mention it
  when you compare against published TLB numbers.
- **Large pages are locked.** Memory taken with large pages cannot be paged out, and the benchmark frees it
  as soon as each job ends.
- **Line endings.** All output files are written with LF line endings on purpose.

## 5. Committing your results

The zip contains this project's Git history (`.git`), which shows that `docs/HYPOTHESIS.md` was committed
before any code or result. Commit from **inside** the project folder:

```bash
git config core.fileMode false          # Windows does not track the executable bit
git add results/my-pc && git commit -m "Results from my PC (Ryzen 5 3600)"
```

To put it on GitHub, create an empty repository there and run
`git remote add origin <url> && git push -u origin main`. If you want it inside another repository instead,
use `git subtree add --prefix=<folder> <path-to-this-repo> main` from that repository, which keeps the history.
