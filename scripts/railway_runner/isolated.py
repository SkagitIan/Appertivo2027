"""Linux-only entry point for disposable PostgreSQL and unprivileged test processes."""

import ctypes as c
import errno
import os
import resource
import socket
import sys


def restrict():
    # Only Unix sockets are needed for the throwaway PostgreSQL cluster.
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(lib.seccomp_init(0x7FFF0000))
    if not ctx:
        raise RuntimeError("seccomp unavailable")

    class Compare(c.Structure):
        _fields_ = [("arg", c.c_uint), ("op", c.c_int), ("a", c.c_uint64), ("b", c.c_uint64)]

    nonlocal_socket = Compare(0, 1, socket.AF_UNIX, 0)  # SCMP_CMP_NE
    for name in (
        "socket",
        "io_uring_setup",
        "ptrace",
        "process_vm_readv",
        "process_vm_writev",
        "setsid",
        "setpgid",
    ):
        if name in ("setsid", "setpgid") and os.getuid() != 65534:
            continue
        number = lib.seccomp_syscall_resolve_name(name.encode())
        rule = c.byref(nonlocal_socket) if name == "socket" else None
        if number < 0 or lib.seccomp_rule_add_array(
            ctx, 0x50000 | errno.EPERM, number, int(rule is not None), rule
        ):
            raise RuntimeError("cannot prepare filter")
    if lib.seccomp_load(ctx):
        raise RuntimeError("cannot apply filter")
    if os.getuid() == 65534:
        resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
        resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
        resource.setrlimit(resource.RLIMIT_FSIZE, (16777216, 16777216))


if __name__ == "__main__":
    restrict()
    os.execvp(sys.argv[1], sys.argv[1:])
