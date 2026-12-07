# -*- coding: utf-8 -*-
import base64

# ---------- 第 1 题：base64 ----------
q1 = "flag{welcome_to_ctf_base64}"
c1 = base64.b64encode(q1.encode()).decode()

# ---------- 第 2 题：hex（十六进制） ----------
q2 = "flag{hex_is_not_encryption}"
c2 = q2.encode().hex()

# ---------- 第 3 题：套娃（base64 两次） ----------
q3 = "flag{decode_step_by_step}"
c3_once = base64.b64encode(q3.encode()).decode()
c3 = base64.b64encode(c3_once.encode()).decode()

print("=== 第 1 题 base64 ===")
print("明文   :", q1)
print("密文   :", c1)
print("有填充 =:", c1.endswith("="))
print()

print("=== 第 2 题 hex ===")
print("明文   :", q2)
print("密文   :", c2)
print()

print("=== 第 3 题 套娃 ===")
print("明文     :", q3)
print("解一次   :", c3_once)
print("密文     :", c3)
