#!/usr/bin/env python3
import binascii
import hashlib
import hmac
import json
import os
import select
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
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
# Tablice mnożenia w GF(2^8) dla MixColumns - wielokrotnie szybsze niż liczenie w locie.
MUL2, MUL3, MUL9, MUL11, MUL13, MUL14 = [
    bytes(bytearray(_gmul(_x, _m) for _x in range(256))) for _m in (2, 3, 9, 11, 13, 14)]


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
                s[i] = MUL2[a0] ^ MUL3[a1] ^ a2 ^ a3
                s[i + 1] = a0 ^ MUL2[a1] ^ MUL3[a2] ^ a3
                s[i + 2] = a0 ^ a1 ^ MUL2[a2] ^ MUL3[a3]
                s[i + 3] = MUL3[a0] ^ a1 ^ a2 ^ MUL2[a3]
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
                s[i] = MUL14[a0] ^ MUL11[a1] ^ MUL13[a2] ^ MUL9[a3]
                s[i + 1] = MUL9[a0] ^ MUL14[a1] ^ MUL11[a2] ^ MUL13[a3]
                s[i + 2] = MUL13[a0] ^ MUL9[a1] ^ MUL14[a2] ^ MUL11[a3]
                s[i + 3] = MUL11[a0] ^ MUL13[a1] ^ MUL9[a2] ^ MUL14[a3]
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


def _xor(a, b):
    return bytes([x ^ y for x, y in zip(a, b)])


def _gcm_ctr(rk, iv, data):
    out = b""
    for i in range(0, len(data), 16):
        out += _xor(data[i:i + 16], _encrypt_block(iv + struct.pack(">I", i // 16 + 2), rk))
    return out


def _gcm_tag(rk, iv, aad, ct):
    h = int.from_bytes(_encrypt_block(b"\x00" * 16, rk), "big")
    return _xor(_ghash(h, aad, ct), _encrypt_block(iv + b"\x00\x00\x00\x01", rk))


def aes_gcm_encrypt(key, iv, plaintext, aad):
    rk = _expand_key(key)
    ct = _gcm_ctr(rk, iv, plaintext)
    return ct, _gcm_tag(rk, iv, aad, ct)


def aes_gcm_decrypt(key, iv, ct, tag, aad):
    rk = _expand_key(key)
    if not hmac.compare_digest(_gcm_tag(rk, iv, aad, ct), tag):
        raise TuyaError("GCM: zły tag uwierzytelniający")
    return _gcm_ctr(rk, iv, ct)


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
        end_len = 36 if hmac_key else 8
        payload = rest[4:length - end_len]
        return cmd, payload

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
                cmd, payload = self._recv_frame(hmac_key=self.key)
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
        xored = _xor(self.local_nonce, self.remote_nonce)
        if self.version >= 3.5:
            self._send_frame_35(CMD_SESS_NEG_FINISH, finish, self.key)
            self.local_key = aes_gcm_encrypt(self.key, self.local_nonce[:12], xored, b"")[0]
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

    def _recv_response(self, tries=4):
        """Pierwsza niepusta odpowiedź urządzenia albo None."""
        for _ in range(tries):
            if self.version >= 3.5:
                payload = self._recv_frame_35(self.local_key)[1]
            else:
                payload = self._recv_frame(hmac_key=self.local_key if self.version == 3.4 else None)[1]
            if payload:
                return self._decode_payload(payload)
        return None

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
            response = self._recv_response()
            if response is None:
                raise TuyaError("brak odpowiedzi z urządzenia")
            return response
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
            try:
                return self._recv_response(tries=3)
            except socket.timeout:
                return None  # nie każde urządzenie potwierdza zmianę
        finally:
            self._close()


def energy_from_dps(dps):
    # Nowsze gniazdka: DP20-23, klasyczne: DP17-20 (energia Wh, prąd mA, moc W*10, napięcie V*10).
    if any(k in dps for k in ("21", "22", "23")):
        total, current, power, voltage = "20", "21", "22", "23"
    else:
        total, current, power, voltage = "17", "18", "19", "20"

    def scaled(key, divisor, digits):
        v = dps.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return round(v / divisor, digits)

    return {
        "power_w": scaled(power, 10.0, 1),
        "voltage_v": scaled(voltage, 10.0, 1),
        "current_a": scaled(current, 1000.0, 3),
        "energy_kwh": scaled(total, 1000.0, 3),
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
    try:
        socket.create_connection((ip, port), timeout).close()
        return True
    except OSError:
        return False


def _open_listeners():
    socks = []
    for port in UDP_PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("", port))
            s.setblocking(False)
            socks.append(s)
        except OSError:
            s.close()
    return socks


def _open_sender(local_ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind((local_ip, 0))
        return s
    except OSError:
        s.close()
        return None


def _new_record(ip):
    return {"ip": ip, "gw_id": None, "version": "", "product_key": "", "name": ""}


def _receive_broadcasts(sock, found):
    while True:
        try:
            data, addr = sock.recvfrom(4096)
        except OSError:
            return
        obj = _decode_udp(data)
        gw = (obj.get("gwId") or obj.get("id")) if isinstance(obj, dict) else None
        if not gw:
            continue
        rec = found.setdefault(addr[0], _new_record(addr[0]))
        rec["gw_id"] = gw
        rec["version"] = str(obj.get("version") or rec["version"])
        rec["product_key"] = obj.get("productKey") or rec["product_key"]
        rec["name"] = obj.get("name") or rec["name"]


def _listen(seconds, local_ip, prefix, found):
    socks = _open_listeners()
    if not socks:
        return
    sender = _open_sender(local_ip) if prefix else None
    request = _build_udp_req_devinfo(local_ip) if sender else None
    end = time.time() + seconds
    next_broadcast = 0.0
    try:
        while time.time() < end:
            if sender and time.time() >= next_broadcast:
                next_broadcast = time.time() + 1.5
                for target in ("255.255.255.255", "%s.255" % prefix):
                    try:
                        sender.sendto(request, (target, 7000))
                    except OSError:
                        pass
            for s in select.select(socks, [], [], 0.2)[0]:
                _receive_broadcasts(s, found)
    finally:
        for s in socks + ([sender] if sender else []):
            s.close()


def discover(seconds=5.0, sweep=True):
    found = {}
    local_ip, prefix = local_ip_and_subnet()
    _listen(seconds, local_ip, prefix, found)
    if sweep and prefix:
        ips = ["%s.%d" % (prefix, i) for i in range(1, 255)]
        ips = [ip for ip in ips if ip != local_ip and ip not in found]
        with ThreadPoolExecutor(max_workers=24) as pool:
            for ip, is_open in zip(ips, pool.map(lambda x: _tcp_open(x, 6668), ips)):
                if is_open:
                    found[ip] = _new_record(ip)
    arp = read_arp()
    out = []
    for ip in sorted(found, key=lambda x: tuple(int(p) if p.isdigit() else 0 for p in x.split("."))):
        out.append(dict(found[ip], mac=arp.get(ip, "")))
    return out
