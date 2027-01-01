# The Visual C++ runtime DLL search needs

`usearch` (the vector index behind search) is C++: its compiled module imports `MSVCP140.dll`, which Python does
not bundle and a clean Windows does not ship. Installing the Microsoft redistributable is machine-wide, so it always
opens a Windows permission prompt (UAC). These two files let search work **without installing anything**.

`flow_sdk.rag.runtime.use_app_local_runtime()` registers the folder for this interpreter's architecture with
`os.add_dll_directory` — but only as a fallback, after a normal `import usearch` already failed. A machine that has
the redistributable keeps using its own copy, which Windows Update patches; ours is never loaded there.

| folder | for a Python that is | version | SHA-256 |
|---|---|---|---|
| `win-amd64/msvcp140.dll` | x64 (also x64 under emulation on ARM64) | 14.44.35211.0 | `0f885b509a685d2bbfa652fed26b5fb31d88fbdab0a978c641d1c7b8aa460aa9` |
| `win-arm64/msvcp140.dll` | ARM64 | 14.44.35211.0 | `045faeab0b5710816ae160ea20dae8495ffc11bb51feca15d22aaf7ff3752cb3` |

The hashes are pinned in `flow_sdk/rag/runtime.py`; a file that does not match is never put on the search path.

## Provenance

The bytes are Microsoft's, unmodified. Both files were first taken from the PyPI wheels of
[`msvc-runtime`](https://pypi.org/project/msvc-runtime/) 14.44.35112 (`win_amd64`, `win_arm64`) and checked on Windows
with `Get-AuthenticodeSignature` (`Status: Valid`, signed by Microsoft).

On 2026-12-07 both were compared with Microsoft's own Visual Studio packages and found **byte-identical** to them:

| | x64 | ARM64 |
|---|---|---|
| Microsoft package | `Microsoft.VC.14.44.17.14.CRT.Redist.X64.base` 14.44.35211 | `Microsoft.VC.14.44.17.14.CRT.Redist.ARM64.base` 14.44.35211 |
| Source | `download.visualstudio.microsoft.com`, located through the Visual Studio 2022 channel manifest (`https://aka.ms/vs/17/release/channel` → `VisualStudio.vsman`) | same |
| Package SHA-256 (equal to the manifest's) | `4aaf54db0bfc9435f7c3660e1a00237a4b556042bfeea64bde44c2e0194e6ee5` | `fc8f37250188509818258582758a3b704810c77b6d25845486d583ea99d9aa1f` |
| File in the package | `VC/Redist/MSVC/14.44.35112/x64/Microsoft.VC143.CRT/msvcp140.dll` | `VC/Redist/MSVC/14.44.35112/arm64/Microsoft.VC143.CRT/msvcp140.dll` |
| DLL version, architecture | 14.44.35211.0, x64 (PE32+ AMD64) | 14.44.35211.0, ARM64 (PE32+ ARM64) |
| DLL SHA-256 (equal to ours and to the pin) | `0f885b509a685d2bbfa652fed26b5fb31d88fbdab0a978c641d1c7b8aa460aa9` | `045faeab0b5710816ae160ea20dae8495ffc11bb51feca15d22aaf7ff3752cb3` |
| Authenticode signer | Microsoft Windows Software Compatibility Publisher | Microsoft Corporation |

This verifies that the files are authentic, i.e. that they are what Microsoft ships. It does **not** by itself
establish the right to redistribute them: Microsoft limits redistribution of the Visual C++ runtime files
(`VC\redist`, unmodified, with your program) to licensed Visual Studio users, so that right rests on Langware's
Visual Studio licence, which is tracked separately (FLOWPAD-2345).

To update: download the matching `Microsoft.VC.<ver>.CRT.Redist.{X64,ARM64}.base` packages from the Visual Studio
channel manifest, extract `msvcp140.dll`, check the signature on Windows, replace the files, and update the hashes
here and in `runtime.py` (`tests/unit/test_rag_vcruntime.py` fails until they agree).

## Measured on a machine without the runtime

2026-10-05, Windows 11 ARM64 VM, Python 3.14 x64 (under emulation). The Arm64 Visual C++ Redistributable was
uninstalled (`winget uninstall Microsoft.VCRedist.2015+.arm64`; `C:\Windows\System32\msvcp140.dll` gone):

| | result |
|---|---|
| plain `import usearch.index` (twice, two working directories) | `ImportError: DLL load failed while importing compiled: The specified module could not be found.` |
| `flow_sdk.rag.runtime.import_usearch()` | imports; `msvcp140.dll` was loaded from `flow_sdk\rag\vcruntime\win-amd64\` |
| `runtime.refusal()` | `''` — no question to the person, no permission prompt |

The redistributable was then reinstalled and `import usearch.index` worked again from the system copy. Not
measured: an ARM64 (native) Python, which would load `win-arm64/`; that file was checked for signature, hash and
PE type only. What each locked dependency's Windows wheels import is checked by
`scripts/check_windows_wheel_deps.py` (`.github/workflows/windows-wheel-deps.yml`, weekly).

## What this does NOT do

Windows Update does not patch these copies, so they should be refreshed with the runtime that Flowpad builds against.
`vcruntime140.dll` and `vcruntime140_1.dll`, the other two DLLs `usearch` links, are not shipped here: the Python that
Flowpad installs (uv's python-build-standalone) carries both next to the interpreter.
