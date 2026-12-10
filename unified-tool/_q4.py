import io
p = "tests/test_i2_bias_range_tester.py"
s = io.open(p, encoding="utf-8").read()
orig = s

s = s.replace('''        if req[:3] == b"\\x55\\xAA\\xCE":''',
'''        if req[:3] == b"\\x55\\xAA\\x66":
            buf = bytearray([0x55, 0xAA, 0x66, 0x01, 0xFF, 0xFF, 0x06])
            return bytes(buf + bytes([sum(buf[0:7]) & 0xFF]))
        if req[:3] == b"\\x55\\xAA\\xCE":''')

s = s.replace('''    # 8) TX 日志里应有可核对的十六进制''',
'''    # 8) 0x66 电压标定
    frames, hit = link.transact(tool.build_cal_vol(), lambda f: f.kind == "cal66", 1.0)
    check("0x66 命中", hit, True)
    check("0x66 state/cmd2", (frames[0].state, frames[0].value) if frames else None, (1, 6))

    # 9) TX 日志里应有可核对的十六进制''')

assert s != orig
io.open(p, "w", encoding="utf-8").write(s)
print("test extended")
