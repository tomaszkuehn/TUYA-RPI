#!/usr/bin/env python3
import binascii
import hashlib
import hmac
import json
import os
import socket
import struct
import time
from hashlib import md5

PREFIX = 0x000055AA
SUFFIX = 0x0000AA55
PREFIX_6699 = b"\x00\x00\x66\x99"
SUFFIX_6699 = b"\x00\x00\x99\x66"
PREFIX_6699_INT = 0x00006699
CMD_SESS_NEG_START = 3
CMD_SESS_NEG_RESP = 4
CMD_SESS_NEG_FINISH = 5
CMD_CONTROL = 0x07
CMD_DP_QUERY = 0x0A
CMD_CONTROL_NEW = 0x0D
CMD_DP_QUERY_NEW = 0x10
NO_HEADER_CMDS = (CMD_DP_QUERY, CMD_DP_QUERY_NEW, 0x09, 0x12, 0x40,
                  CMD_SESS_NEG_START, CMD_SESS_NEG_RESP, CMD_SESS_NEG_FINISH)
UDP_KEY = md5(b"yGAdlopoPVldABfn").digest()
UDP_PORTS = (6666, 6667, 7000)


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


def _gmul(a, b):
    p = 0
    while b:
        if b & 1:
            p ^= a
        a = _xtime(a)
        b >>= 1
    return p


def _gf_inv(a):
    if a == 0:
        return 0
    r = 1
    for _ in range(254):
        r = _gmul(r, a)
    return r


def _rotl8(x, n):
    return ((x << n) | (x >> (8 - n))) & 0xFF


SBOX = []
for _x in range(256):
    _inv = _gf_inv(_x)
    SBOX.append(_inv ^ _rotl8(_inv, 1) ^ _rotl8(_inv, 2) ^ _rotl8(_inv, 3) ^ _rotl8(_inv, 4) ^ 0x63)
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i


def _expand_key(key):
    rk = list(key)
    rcon = 1
    for i in range(4, 44):
        t = rk[(i - 1) * 4:i * 4]
        if i % 4 == 0:
            t = [SBOX[t[1]] ^ rcon, SBOX[t[2]], SBOX[t[3]], SBOX[t[0]]]
            rcon = _xtime(rcon)
        rk.extend(rk[(i - 4) * 4 + j] ^ t[j] for j in range(4))
    return [rk[i * 16:(i + 1) * 16] for i in range(11)]


def _encrypt_block(block, round_keys):
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for rnd in range(1, 11):
        s = [SBOX[b] for b in s]
        t = s[:]
        for r in range(1, 4):
            for c in range(4):
                s[r + 4 * c] = t[r + 4 * ((c + r) % 4)]
        if rnd < 10:
            for c in range(4):
                i = 4 * c
                a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
                s[i] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
                s[i + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
                s[i + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
                s[i + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
        rk = round_keys[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
    return bytes(s)


def _decrypt_block(block, round_keys):
    s = [block[i] ^ round_keys[10][i] for i in range(16)]
    for rnd in range(9, -1, -1):
        t = s[:]
        for r in range(1, 4):
            for c in range(4):
                s[r + 4 * c] = t[r + 4 * ((c - r) % 4)]
        s = [INV_SBOX[b] for b in s]
        rk = round_keys[rnd]
        s = [s[i] ^ rk[i] for i in range(16)]
        if rnd > 0:
            for c in range(4):
                i = 4 * c
                a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
                s[i] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
                s[i + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
                s[i + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
                s[i + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
    return bytes(s)


def aes_ecb_encrypt(data, key):
    rk = _expand_key(key)
    out = b""
    for i in range(0, len(data), 16):
        out += _encrypt_block(data[i:i + 16], rk)
    return out


def aes_ecb_decrypt(data, key):
    rk = _expand_key(key)
    out = b""
    for i in range(0, len(data), 16):
        out += _decrypt_block(data[i:i + 16], rk)
    return out


def _pkcs7_pad(data):
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def _pkcs7_unpad(data):
    n = data[-1]
    if n < 1 or n > 16:
        raise ValueError("złe wypelnienie")
    return data[:-n]


def _ghash_mul(x, y):
    z = 0
    v = y
    for i in range(128):
        if (x >> (127 - i)) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ 0xE1000000000000000000000000000000
        else:
            v >>= 1
    return z


def _ghash(h, aad, ct):
    y = 0
    for data in (aad, ct):
        for i in range(0, len(data), 16):
            b = data[i:i + 16].ljust(16, b"\x00")
            y = _ghash_mul(y ^ int.from_bytes(b, "big"), h)
    len_block = ((len(aad) * 8) << 64) | (len(ct) * 8)
    y = _ghash_mul(y ^ len_block, h)
    return y.to_bytes(16, "big")


def aes_gcm_encrypt(key, iv, plaintext, aad):
    rk = _expand_key(key)

    def enc_block(b):
        return _encrypt_block(b, rk)

    h = int.from_bytes(enc_block(b"\x00" * 16), "big")
    j0 = iv + b"\x00\x00\x00\x01"
    ct = b""
    counter = 1
    for i in range(0, len(plaintext), 16):
        counter = (counter + 1) & 0xFFFFFFFF
        ks = enc_block(iv + struct.pack(">I", counter))
        chunk = plaintext[i:i + 16]
        ct += bytes([a ^ b for a, b in zip(chunk, ks)])
    tag = bytes([a ^ b for a, b in zip(_ghash(h, aad, ct), enc_block(j0))])
    return ct, tag


def aes_gcm_decrypt(key, iv, ct, tag, aad):
    rk = _expand_key(key)
    h = int.from_bytes(_encrypt_block(b"\x00" * 16, rk), "big")
    j0 = iv + b"\x00\x00\x00\x01"
    expected = bytes([a ^ b for a, b in zip(_ghash(h, aad, ct), _encrypt_block(j0, rk))])
    if not hmac.compare_digest(expected, tag):
        raise TuyaError("GCM: zły tag uwierzytelniający")
    pt = b""
    counter = 1
    for i in range(0, len(ct), 16):
        counter = (counter + 1) & 0xFFFFFFFF
        ks = _encrypt_block(iv + struct.pack(">I", counter), rk)
        chunk = ct[i:i + 16]
        pt += bytes([a ^ b for a, b in zip(chunk, ks)])
    return pt


class TuyaError(Exception):
    pass


class TuyaClient(object):
    def __init__(self, device_id, ip, key, version):
        self.device_id = device_id
        self.ip = ip
        self.key = key.encode("utf-8")
        self.version = version
        self.seqno = 1
        self.sock = None
        self.local_key = self.key
        self.local_nonce = b""
        self.remote_nonce = b""

    def _encrypt(self, raw, key):
        return aes_ecb_encrypt(_pkcs7_pad(raw), key)

    def _decrypt(self, raw, key):
        try:
            return _pkcs7_unpad(aes_ecb_decrypt(raw, key))
        except ValueError:
            raise TuyaError("nie udało się odszyfrować - zły local key?")

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise TuyaError("połączenie zamknięte przez urządzenie")
            buf += chunk
        return buf

    def _send_frame(self, cmd, payload, hmac_key=None):
        end_len = 36 if hmac_key else 8
        data = struct.pack(">4I", PREFIX, self.seqno, cmd, len(payload) + end_len) + payload
        self.seqno += 1
        if hmac_key:
            crc = hmac.new(hmac_key, data, hashlib.sha256).digest()
            data += struct.pack(">32sI", crc, SUFFIX)
        else:
            crc = binascii.crc32(data) & 0xFFFFFFFF
            data += struct.pack(">2I", crc, SUFFIX)
        self.sock.sendall(data)

    def _recv_frame(self, hmac_key=None):
        header = self._recv_exact(16)
        prefix, seqno, cmd, length = struct.unpack(">4I", header)
        if prefix != PREFIX:
            raise TuyaError("zły prefiks ramki: %08X" % prefix)
        rest = self._recv_exact(length)
        if len(rest) < 12:
            raise TuyaError("za krótka ramka")
        retcode = struct.unpack(">I", rest[:4])[0]
        end_len = 36 if hmac_key else 8
        payload = rest[4:length - end_len]
        return cmd, retcode, payload

    def _send_frame_35(self, cmd, payload, key):
        iv = os.urandom(12)
        length = len(payload) + 28
        header = struct.pack(">IHIII", PREFIX_6699_INT, 0, self.seqno, cmd, length)
        self.seqno += 1
        ct, tag = aes_gcm_encrypt(key, iv, payload, header[4:])
        self.sock.sendall(header + iv + ct + tag + SUFFIX_6699)

    def _recv_frame_35(self, key):
        header = self._recv_exact(18)
        prefix, unknown, seqno, cmd, length = struct.unpack(">IHIII", header)
        if prefix != PREFIX_6699_INT:
            raise TuyaError("zły prefiks ramki 3.5: %08X" % prefix)
        rest = self._recv_exact(length + 4)
        if len(rest) < 32:
            raise TuyaError("za krótka ramka 3.5")
        tag = rest[-20:-4]
        body = rest[:-20]
        iv = body[:12]
        ct = body[12:]
        plain = aes_gcm_decrypt(key, iv, ct, tag, header[4:])
        if len(plain) >= 4:
            plain = plain[4:]
        return cmd, plain

    def _send_command(self, cmd, body):
        payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
        if self.version >= 3.5:
            if cmd not in NO_HEADER_CMDS:
                payload = b"3.5" + b"\x00" * 12 + payload
            self._send_frame_35(cmd, payload, self.local_key)
        elif self.version == 3.4:
            if cmd not in NO_HEADER_CMDS:
                payload = b"3.4" + b"\x00" * 12 + payload
            self._send_frame(cmd, self._encrypt(payload, self.local_key), hmac_key=self.local_key)
        else:
            enc = self._encrypt(payload, self.local_key)
            if cmd not in NO_HEADER_CMDS:
                enc = b"3.3" + b"\x00" * 12 + enc
            self._send_frame(cmd, enc)

    def _connect(self):
        try:
            self.sock = socket.create_connection((self.ip, 6668), 5)
        except Exception as e:
            raise TuyaError("brak połączenia z %s:6668 (%s)" % (self.ip, e))
        self.sock.settimeout(4)
        if self.version >= 3.4:
            self._negotiate()

    def _close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def _negotiate(self):
        self.local_nonce = os.urandom(16)
        plain = None
        if self.version >= 3.5:
            self._send_frame_35(CMD_SESS_NEG_START, self.local_nonce, self.key)
            for _ in range(3):
                cmd, payload = self._recv_frame_35(self.key)
                if cmd == CMD_SESS_NEG_RESP and payload:
                    plain = payload
                    break
        else:
            self._send_frame(CMD_SESS_NEG_START, self._encrypt(self.local_nonce, self.key), hmac_key=self.key)
            for _ in range(3):
                cmd, retcode, payload = self._recv_frame(hmac_key=self.key)
                if cmd == CMD_SESS_NEG_RESP and payload:
                    plain = self._decrypt(payload, self.key)
                    break
        if not plain or len(plain) < 48:
            raise TuyaError("handshake: brak poprawnej odpowiedzi")
        self.remote_nonce = plain[:16]
        want = hmac.new(self.key, self.local_nonce, hashlib.sha256).digest()
        if not hmac.compare_digest(want, plain[16:48]):
            raise TuyaError("handshake: zły HMAC (zły local key?)")
        finish = hmac.new(self.key, self.remote_nonce, hashlib.sha256).digest()
        xored = bytes([a ^ b for (a, b) in zip(self.local_nonce, self.remote_nonce)])
        if self.version >= 3.5:
            self._send_frame_35(CMD_SESS_NEG_FINISH, finish, self.key)
            ct, tag = aes_gcm_encrypt(self.key, self.local_nonce[:12], xored, b"")
            self.local_key = ct
        else:
            self._send_frame(CMD_SESS_NEG_FINISH, self._encrypt(finish, self.key), hmac_key=self.key)
            self.local_key = aes_ecb_encrypt(xored, self.key)

    def _decode_payload(self, payload):
        if self.version >= 3.5:
            plain = payload
            if plain.startswith(b"3.5"):
                plain = plain[15:]
        elif self.version == 3.4:
            plain = self._decrypt(payload, self.local_key)
            if plain.startswith(b"3.4"):
                plain = plain[15:]
        else:
            plain = payload
            if plain.startswith(b"3.3"):
                plain = plain[15:]
            plain = self._decrypt(plain, self.local_key)
        text = plain.decode("utf-8", "replace").strip("\x00")
        try:
            obj = json.loads(text)
        except Exception:
            raise TuyaError("nie-JSON w odpowiedzi: %r" % text[:120])
        if isinstance(obj, dict) and "dps" not in obj and isinstance(obj.get("data"), dict) and "dps" in obj["data"]:
            obj["dps"] = obj["data"]["dps"]
        return obj

    def _recv_response(self):
        if self.version >= 3.5:
            for _ in range(4):
                cmd, payload = self._recv_frame_35(self.local_key)
                if not payload:
                    continue
                return self._decode_payload(payload)
            raise TuyaError("brak odpowiedzi z urządzenia")
        hmac_key = self.local_key if self.version == 3.4 else None
        for _ in range(4):
            cmd, retcode, payload = self._recv_frame(hmac_key=hmac_key)
            if not payload:
                continue
            return self._decode_payload(payload)
        raise TuyaError("brak odpowiedzi z urządzenia")

    def status(self):
        self._connect()
        try:
            if self.version >= 3.4:
                self._send_command(CMD_DP_QUERY_NEW, {})
            else:
                self._send_command(CMD_DP_QUERY, {
                    "gwId": self.device_id, "devId": self.device_id,
                    "uid": self.device_id, "t": str(int(time.time())),
                })
            return self._recv_response()
        finally:
            self._close()

    def set_dp(self, dp, value):
        self._connect()
        try:
            if self.version >= 3.4:
                self._send_command(CMD_CONTROL_NEW, {
                    "protocol": 5, "t": int(time.time()),
                    "data": {"dps": {str(dp): value}},
                })
            else:
                self._send_command(CMD_CONTROL, {
                    "devId": self.device_id, "uid": self.device_id,
                    "t": str(int(time.time())), "dps": {str(dp): value},
                })
            result = None
            if self.version >= 3.5:
                for _ in range(3):
                    try:
                        cmd, payload = self._recv_frame_35(self.local_key)
                    except socket.timeout:
                        break
                    if payload:
                        result = self._decode_payload(payload)
                        break
            else:
                hmac_key = self.local_key if self.version == 3.4 else None
                for _ in range(3):
                    try:
                        cmd, retcode, payload = self._recv_frame(hmac_key=hmac_key)
                    except socket.timeout:
                        break
                    if payload:
                        result = self._decode_payload(payload)
                        break
            return result
        finally:
            self._close()


def energy_from_dps(dps):
    def num(key):
        v = dps.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return v
    if any(k in dps for k in ("21", "22", "23")):
        power = num("22")
        voltage = num("23")
        current = num("21")
        total = num("20")
        return {
            "power_w": round(power / 10.0, 1) if power is not None else None,
            "voltage_v": round(voltage / 10.0, 1) if voltage is not None else None,
            "current_a": round(current / 1000.0, 3) if current is not None else None,
            "energy_kwh": round(total / 1000.0, 3) if total is not None else None,
        }
    power = num("19")
    voltage = num("20")
    current = num("18")
    total = num("17")
    return {
        "power_w": round(power / 10.0, 1) if power is not None else None,
        "voltage_v": round(voltage / 10.0, 1) if voltage is not None else None,
        "current_a": round(current / 1000.0, 3) if current is not None else None,
        "energy_kwh": round(total / 1000.0, 3) if total is not None else None,
    }


def _decode_udp(data):
    try:
        if data.startswith(b"\x00\x00U\xaa"):
            prefix, seqno, cmd, length = struct.unpack(">4I", data[:16])
            rest = data[16:16 + length]
            payload = rest[4:length - 8]
            if payload[:1] == b"{" and payload[-1:] == b"}":
                return json.loads(payload.decode("utf-8", "replace"))
            plain = _pkcs7_unpad(aes_ecb_decrypt(payload, UDP_KEY))
            return json.loads(plain.decode("utf-8", "replace"))
        if data.startswith(PREFIX_6699) and len(data) >= 50:
            header = data[:18]
            prefix, unknown, seqno, cmd, length = struct.unpack(">IHIII", header)
            body = data[18:-4]
            if len(body) < 28:
                return None
            tag = body[-16:]
            ivct = body[:-16]
            iv = ivct[:12]
            ct = ivct[12:]
            plain = aes_gcm_decrypt(UDP_KEY, iv, ct, tag, header[4:])
            if plain[:1] != b"{" and plain[4:5] == b"{":
                plain = plain[4:]
            text = plain.decode("utf-8", "replace").rstrip("\x00")
            return json.loads(text)
        plain = _pkcs7_unpad(aes_ecb_decrypt(data, UDP_KEY))
        return json.loads(plain.decode("utf-8", "replace"))
    except Exception:
        return None


def _build_udp_req_devinfo(local_ip):
    payload = json.dumps({"from": "app", "ip": local_ip}, separators=(",", ":")).encode("utf-8")
    iv = os.urandom(12)
    header = struct.pack(">IHIII", PREFIX_6699_INT, 0, 0, 0x25, len(payload) + 28)
    ct, tag = aes_gcm_encrypt(UDP_KEY, iv, payload, header[4:])
    return header + iv + ct + tag + SUFFIX_6699


def local_ip_and_subnet():
    ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        pass
    if not ip:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            return None, None
    prefix = ".".join(ip.split(".")[:3])
    return ip, prefix


def read_arp():
    table = {}
    try:
        with open("/proc/net/arp", "r") as f:
            lines = f.read().splitlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00":
                table[parts[0]] = parts[3]
    except Exception:
        pass
    return table


def _tcp_open(ip, port, timeout=0.35):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((ip, port))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def discover(seconds=5.0, sweep=True):
    found = {}
    socks = []
    for port in UDP_PORTS:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("", port))
            s.setblocking(False)
            socks.append(s)
        except Exception:
            pass
    select = None
    try:
        import select as _select
        select = _select
    except Exception:
        pass
    end = time.time() + seconds
    local_ip, prefix = local_ip_and_subnet()
    broadcast_targets = []
    if prefix:
        broadcast_targets = ["255.255.255.255", "%s.255" % prefix]
    send_sock = None
    req_packet = None
    next_broadcast = 0.0
    if local_ip and broadcast_targets:
        try:
            send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            send_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            send_sock.bind((local_ip, 0))
            req_packet = _build_udp_req_devinfo(local_ip)
        except Exception:
            send_sock = None
    while time.time() < end and socks:
        now = time.time()
        if send_sock and req_packet and now >= next_broadcast:
            for target in broadcast_targets:
                try:
                    send_sock.sendto(req_packet, (target, 7000))
                except Exception:
                    pass
            next_broadcast = now + 1.5
        ready = None
        if select:
            ready = select.select(socks, [], [], 0.2)[0]
        else:
            ready = socks
            time.sleep(0.2)
        for s in ready:
            while True:
                try:
                    data, addr = s.recvfrom(4096)
                except Exception:
                    break
                obj = _decode_udp(data)
                if not isinstance(obj, dict):
                    continue
                gw = obj.get("gwId") or obj.get("id")
                if not gw:
                    continue
                ip = obj.get("ip") if isinstance(obj.get("ip"), str) and obj.get("ip") else addr[0]
                if ip != addr[0]:
                    ip = addr[0]
                rec = found.setdefault(ip, {"ip": ip, "gw_id": None, "version": "", "product_key": "", "name": ""})
                rec["gw_id"] = gw
                if obj.get("version"):
                    rec["version"] = str(obj.get("version"))
                if obj.get("productKey"):
                    rec["product_key"] = obj.get("productKey")
                if obj.get("name"):
                    rec["name"] = obj.get("name")
    if send_sock:
        try:
            send_sock.close()
        except Exception:
            pass
    for s in socks:
        try:
            s.close()
        except Exception:
            pass
    if sweep:
        local_ip, prefix = local_ip_and_subnet()
        if prefix:
            from concurrent.futures import ThreadPoolExecutor
            def probe(i):
                ip = "%s.%d" % (prefix, i)
                if ip == local_ip:
                    return None
                return ip if _tcp_open(ip, 6668) else None
            try:
                with ThreadPoolExecutor(max_workers=24) as ex:
                    for ip in ex.map(probe, range(1, 255)):
                        if ip and ip not in found:
                            found[ip] = {"ip": ip, "gw_id": None, "version": "", "product_key": "", "name": ""}
            except Exception:
                pass
    arp = read_arp()
    out = []
    for ip in sorted(found, key=lambda x: tuple(int(p) if p.isdigit() else 0 for p in x.split("."))):
        rec = found[ip]
        rec["mac"] = arp.get(ip, "")
        out.append(rec)
    return out
