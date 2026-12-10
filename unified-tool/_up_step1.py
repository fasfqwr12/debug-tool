import json, urllib.request
def crc16(d):
    c=0xFFFF
    for b in d:
        c^=b
        for _ in range(8):
            c=(c>>1)^0xA001 if c&1 else c>>1
            c&=0xFFFF
    return c
def bf(cmd,p=b""):
    body=bytes([cmd,(len(p)>>8)&0xFF,len(p)&0xFF])+p
    c=crc16(body)
    return (bytes([0xAA])+body+bytes([(c>>8)&0xFF,c&0xFF,0x55])).hex()
def call(m,p=None,t=90):
    b=json.dumps({"method":m,"params":p or []}).encode()
    r=urllib.request.Request("http://127.0.0.1:8766/api/call",data=b,headers={"Content-Type":"application/json"})
    return json.loads(urllib.request.urlopen(r,timeout=t).read().decode())
def magic(h):
    b=bytes.fromhex(h.replace(" ","")) if h else b""
    for i in range(len(b)-6):
        if b[i]==0xAA and (b[i+1]&0x80):
            ln=(b[i+2]<<8)|b[i+3]
            if i+4+ln<=len(b) and ln>=4:
                return (b[i+4]<<24|b[i+5]<<16|b[i+6]<<8|b[i+7])&0xFFFFFFFF
    return None

print("connect:", call("debug_connect_ble",["FE:DB:8F:F4:78:EC"]))
call("upgrade_start")
hs=bf(1, bytes.fromhex("12345678"))
r=call("upgrade_send_and_wait",[hs,2000])
m=magic(r.get("data","")) if r.get("success") else None
call("upgrade_end")
print("handshake success=%s magic=%s data=%s" % (r.get("success"), "0x%08X"%m if m else None, r.get("data","")))
print("STATE:", "BOOT" if m==0x87654321 else "APP" if m==0xAA55AA55 else "NO-RESP")
