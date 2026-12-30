"""Udawane gniazdko Tuya (3.3 / 3.4 / 3.5) nasłuchujące na TCP 6668."""
import hashlib
import hmac
import json
import os
import socketserver
import struct
import threading

import tuya_proto as tp


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        dev = self.server.device
        dev.connections += 1
        # Klient dostarcza gotowe ramkowanie; po stronie urządzenia zmienia się tylko kod powrotu.
        peer = tp.TuyaClient("x", "", dev.key, dev.version)
        peer.sock = self.request
        key = peer.key
        try:
            while True:
                cmd, payload = self._receive(peer, key)
                if cmd == tp.CMD_SESS_NEG_START:
                    remote = payload
                    local = os.urandom(16)
                    self._send(peer, tp.CMD_SESS_NEG_RESP,
                               local + hmac.new(peer.key, remote, hashlib.sha256).digest(), key)
                    self._receive(peer, key)
                    mixed = tp._xor(remote, local)
                    if dev.version >= 3.5:
                        key = tp.aes_gcm_encrypt(peer.key, remote[:12], mixed, b"")[0]
                    else:
                        key = tp.aes_ecb_encrypt(mixed, peer.key)
                    continue
                if cmd in (tp.CMD_CONTROL, tp.CMD_CONTROL_NEW):
                    body = json.loads(payload[payload.index(b"{"):].decode("utf-8"))
                    dev.dps.update(body.get("dps") or body["data"]["dps"])
                self._send(peer, cmd, json.dumps({"dps": dev.dps}).encode("utf-8"), key)
        except (tp.TuyaError, OSError):
            pass

    def _receive(self, peer, key):
        if peer.version >= 3.5:
            header = peer._recv_exact(18)
            _, _, _, cmd, length = struct.unpack(">IHIII", header)
            rest = peer._recv_exact(length + 4)
            return cmd, tp.aes_gcm_decrypt(key, rest[:12], rest[12:-20], rest[-20:-4], header[4:])
        _, _, cmd, length = struct.unpack(">4I", peer._recv_exact(16))
        payload = peer._recv_exact(length)[:-(36 if peer.version == 3.4 else 8)]
        if payload.startswith(b"3.3"):
            payload = payload[15:]
        return cmd, peer._decrypt(payload, key)

    def _send(self, peer, cmd, plain, key):
        if peer.version >= 3.5:
            peer._send_frame_35(cmd, b"\x00" * 4 + plain, key)
        else:
            peer._send_frame(cmd, b"\x00" * 4 + peer._encrypt(plain, key),
                             hmac_key=key if peer.version == 3.4 else None)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FakeDevice(object):
    def __init__(self, ip="127.0.0.1", version=3.3, key="0123456789abcdef"):
        self.ip, self.version, self.key = ip, version, key
        self.dps = {"1": True, "18": 435, "19": 1000, "20": 2300, "17": 5}
        self.connections = 0
        self.server = _Server((ip, 6668), _Handler)
        self.server.device = self
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def config(self, dev_id="dev1", **extra):
        return dict({"id": dev_id, "name": dev_id, "ip": self.ip, "key": self.key,
                     "version": str(self.version), "dp": "1"}, **extra)
