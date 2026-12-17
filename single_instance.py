"""Only one Forever Flip Sync runs at a time: two copies shared the state file and uploaded every scan
twice. A second start asks the running one to show its window, and ends."""

from __future__ import annotations

import os

# Keep the mutex shared with installed copies, which may still be running during an update.
NAME = "ForeverFlipSync"
ALREADY_EXISTS = 183


class Instance:
    """`first`: this is the only copy. `asked()`: another start asked for the window since the last look."""

    def __init__(self, name: str = NAME):
        self.first, self.mutex, self.event, self.kernel = True, None, None, None
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel = kernel
        self.mutex = kernel.CreateMutexW(None, False, f"Local\\{name}.mutex")
        self.first = ctypes.get_last_error() != ALREADY_EXISTS
        self.event = kernel.CreateEventW(None, False, False, f"Local\\{name}.show")  # auto-reset

    def ask_to_show(self) -> None:
        if self.event:
            self.kernel.SetEvent(self.event)

    def asked(self) -> bool:
        return bool(self.event) and self.kernel.WaitForSingleObject(self.event, 0) == 0

    def close(self) -> None:
        for handle in (self.mutex, self.event):
            if handle:
                self.kernel.CloseHandle(handle)
        self.mutex = self.event = None
