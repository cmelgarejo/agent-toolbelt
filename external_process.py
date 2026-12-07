"""Launch external programs without PyInstaller's bundled-library search path."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import threading


_WINDOWS_DLL_DIRECTORY_LOCK = threading.RLock()


def _is_frozen():
    return bool(getattr(sys, "frozen", False))


def _external_environment(environment=None):
    if not _is_frozen():
        return environment
    clean = dict(os.environ if environment is None else environment)
    if sys.platform == "darwin":
        loader_variables = ("DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH")
    elif sys.platform.startswith("linux"):
        loader_variables = ("LD_LIBRARY_PATH",)
    else:
        loader_variables = ()
    for name in loader_variables:
        original_name = name + "_ORIG"
        if original_name in clean:
            value = clean.pop(original_name)
        elif sys.platform == "darwin":
            value = clean.get(name)
        else:
            value = None
        if sys.platform == "darwin" and value is not None:
            separator = ":"
            value = separator.join(
                entry for entry in value.split(separator)
                if not entry or not _is_bundle_path(entry)
            )
        if value:
            clean[name] = value
        else:
            clean.pop(name, None)
        clean.pop(original_name, None)
    return clean


def _is_bundle_path(value):
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        return False
    root = os.path.realpath(bundle)
    candidate = os.path.realpath(value)
    return candidate == root or candidate.startswith(root + os.sep)


def _windows_kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _get_windows_dll_directory():
    kernel32 = _windows_kernel32()
    get_directory = kernel32.GetDllDirectoryW
    get_directory.argtypes = (wintypes.DWORD, ctypes.POINTER(ctypes.c_wchar))
    get_directory.restype = wintypes.DWORD
    length = get_directory(0, None)
    if not length:
        return None
    buffer = ctypes.create_unicode_buffer(length + 1)
    if not get_directory(len(buffer), buffer):
        return None
    return buffer.value or None


def _set_windows_dll_directory(directory):
    set_directory = _windows_kernel32().SetDllDirectoryW
    set_directory.argtypes = (wintypes.LPCWSTR,)
    set_directory.restype = wintypes.BOOL
    if not set_directory(directory):
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def _windows_external_spawn():
    if not _is_frozen() or sys.platform != "win32":
        yield
        return
    # SetDllDirectoryW is process-wide. Serialize the reset so concurrent
    # launches cannot restore the bundled path before another process starts.
    with _WINDOWS_DLL_DIRECTORY_LOCK:
        previous = _get_windows_dll_directory()
        _set_windows_dll_directory(None)
        try:
            yield
        finally:
            _set_windows_dll_directory(previous)


def run_external(*popenargs, **kwargs):
    """Run a system program with host library lookup restored when frozen."""
    kwargs["env"] = _external_environment(kwargs.get("env"))
    with _windows_external_spawn():
        return subprocess.run(*popenargs, **kwargs)
