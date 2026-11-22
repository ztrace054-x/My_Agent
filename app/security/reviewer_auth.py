"""Authenticate local clients using kernel-supplied Linux peer credentials."""
import socket
import struct


def peer_uid(connection: socket.socket) -> int:
    if connection.family != socket.AF_UNIX or not hasattr(socket, "SO_PEERCRED"):
        raise PermissionError("Linux peer credentials required")
    layout = struct.Struct("iII")
    pid, uid, _ = layout.unpack(
        connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, layout.size)
    )
    if pid <= 0 or uid == 0 or uid == 2**32 - 1:
        raise PermissionError("Invalid reviewer identity")
    return uid
