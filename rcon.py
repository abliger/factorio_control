import socket
import struct
import time


class RconError(Exception):
    pass


class RconClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 27015, password: str = "", timeout: float = 5.0):
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self._sock = None
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    @staticmethod
    def _pack(req_id: int, pkt_type: int, body: str) -> bytes:
        body_bytes = body.encode("utf-8")
        payload = struct.pack("<ii", req_id, pkt_type) + body_bytes + b"\x00\x00"
        return struct.pack("<i", len(payload)) + payload

    def _recv_packet(self) -> tuple:
        raw_len = self._recv_all(4)
        if not raw_len:
            raise RconError("RCON connection closed")
        (length,) = struct.unpack("<i", raw_len)
        if length < 10:
            raise RconError(f"Invalid RCON packet length: {length}")
        payload = self._recv_all(length)
        if len(payload) < length:
            raise RconError("Incomplete RCON packet")
        req_id, pkt_type = struct.unpack("<ii", payload[:8])
        body = payload[8:-2].decode("utf-8", errors="replace")
        return req_id, pkt_type, body

    def _recv_all(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self._sock.recv(size - len(data))
            if not chunk:
                return b""
            data += chunk
        return data

    def connect(self):
        self.close()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect((self.host, self.port))
        self._sock = sock

        # send auth
        auth_id = self._next_id()
        self._sock.sendall(self._pack(auth_id, 3, self.password))
        # Some servers send an empty response of type 2 before auth result
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            try:
                req_id, pkt_type, body = self._recv_packet()
            except socket.timeout:
                break
            if req_id == auth_id:
                if req_id < 0:
                    raise RconError("RCON authentication failed")
                break
        else:
            raise RconError("RCON authentication timeout")

    def command(self, cmd: str) -> str:
        if not self._sock:
            raise RconError("RCON not connected")
        req_id = self._next_id()
        self._sock.sendall(self._pack(req_id, 2, cmd))
        _, _, body = self._recv_packet()
        return body

    def close(self):
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *args):
        self.close()
