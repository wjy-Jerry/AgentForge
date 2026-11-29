"""Non-blocking reads and process-tree cleanup for Windows validation commands."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


class WindowsProcess:
    def __init__(self, process):
        import msvcrt

        self.descriptor = process.stdout.fileno()
        self.pipe = wintypes.HANDLE(msvcrt.get_osfhandle(self.descriptor))
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.PeekNamedPipe.argtypes = (
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        )
        self.kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self.kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        job = self.kernel.CreateJobObjectW(None, None)
        self.job = None
        if job:
            if self.kernel.AssignProcessToJobObject(job, wintypes.HANDLE(int(process._handle))):
                self.job = job
            else:
                self.kernel.CloseHandle(job)

    def read(self) -> bytes:
        pending = wintypes.DWORD()
        if self.kernel.PeekNamedPipe(self.pipe, None, 0, None, ctypes.byref(pending), None) and pending.value:
            return os.read(self.descriptor, min(8192, pending.value))
        return b""

    def terminate(self) -> bool:
        return bool(self.job and self.kernel.TerminateJobObject(self.job, 124))

    def close(self) -> None:
        if self.job:
            self.kernel.CloseHandle(self.job)
            self.job = None
