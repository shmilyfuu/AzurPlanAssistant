# Android Debug Bridge for Windows

Platform-Tools 36.0.2 (ADB 1.0.41).

Upstream: https://developer.android.com/tools/releases/platform-tools
Original archive: https://dl.google.com/android/repository/platform-tools_r36.0.2-win.zip

Binary source mirror: https://github.com/awake558/adb-win/tree/b288e305b03e320d75d11f0f0daf591dac9ffb4e/SDK_Platform-Tools_for_Windows/platform-tools_r36.0.2-win/platform-tools/
The upstream notices are in NOTICE.txt.

The parts/adb.000 through parts/adb.009 files contain consecutive, unmodified segments of adb.exe. The application joins them locally and checks the SHA-256 before execution.

SHA-256 of adb.exe: 56656270da132f44e9cb4fb86a12ba965635c80423d43dcdd944d9fec4ab4622
Independent checksum reference: https://github.com/pdychichi/adb-explorer/blob/master/OFFICIAL_ADB_VERSIONS.md

AdbWinApi.dll and AdbWinUsbApi.dll are distributed alongside the executable. Remaining imported system libraries are supplied by Windows 10/11.
