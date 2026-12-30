import binascii
import unittest

import tuya_proto as tp
from tests.fake_device import FakeDevice

unhex = binascii.unhexlify


class CryptoTest(unittest.TestCase):
    def test_aes_fips197(self):
        key, plain = unhex("000102030405060708090a0b0c0d0e0f"), unhex("00112233445566778899aabbccddeeff")
        cipher = unhex("69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(tp.aes_ecb_encrypt(plain, key), cipher)
        self.assertEqual(tp.aes_ecb_decrypt(cipher, key), plain)

    def test_gcm_nist_case_4(self):
        key, iv = unhex("feffe9928665731c6d6a8f9467308308"), unhex("cafebabefacedbaddecaf888")
        aad = unhex("feedfacedeadbeeffeedfacedeadbeefabaddad2")
        plain = unhex("d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a72"
                      "1c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b39")
        ct, tag = tp.aes_gcm_encrypt(key, iv, plain, aad)
        self.assertEqual(ct, unhex("42831ec2217774244b7221b784d0d49ce3aa212f2c02a4e035c17e2329aca12e"
                                   "21d514b25466931c7d8f6a5aac84aa051ba30b396a0aac973d58e091"))
        self.assertEqual(tag, unhex("5bc94fbc3221a5db94fae95ae7121a47"))
        self.assertEqual(tp.aes_gcm_decrypt(key, iv, ct, tag, aad), plain)
        with self.assertRaises(tp.TuyaError):
            tp.aes_gcm_decrypt(key, iv, ct, b"\x00" * 16, aad)


class ClientTest(unittest.TestCase):
    def test_status_and_control_in_every_protocol_version(self):
        for version in (3.3, 3.4, 3.5):
            dev = FakeDevice(version=version)
            try:
                client = tp.TuyaClient("dev1", dev.ip, dev.key, version)
                self.assertEqual(client.status()["dps"], dev.dps, version)
                self.assertFalse(client.set_dp("1", False)["dps"]["1"], version)
                self.assertFalse(dev.dps["1"], version)
            finally:
                dev.close()

    def test_energy_mapping(self):
        self.assertEqual(tp.energy_from_dps({"17": 5, "18": 435, "19": 1000, "20": 2300}),
                         {"power_w": 100.0, "voltage_v": 230.0, "current_a": 0.435, "energy_kwh": 0.005})
        self.assertEqual(tp.energy_from_dps({"20": 5, "21": 435, "22": 1000, "23": 2300})["power_w"], 100.0)
