import json, urllib.request, time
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
    try:
        return json.loads(urllib.request.urlopen(r,timeout=t).read().decode())
    except Exception as e:
        return {"_err": str(e)}
def magic(h):
    b=bytes.fromhex(h.replace(" ","")) if h else b""
    for i in range(len(b)-6):
        if b[i]==0xAA and (b[i+1]&0x80):
            ln=(b[i+2]<<8)|b[i+3]
            if i+4+ln<=len(b) and ln>=4:
                return (b[i+4]<<24|b[i+5]<<16|b[i+6]<<8|b[i+7])&0xFFFFFFFF
    return None

# 先彻底断开释放设备
print("disconnect:", call("debug_disconnect",t=20))
time.sleep(5)
print("connect:", call("debug_connect_ble",["FE:DB:8F:F4:78:EC"],t=90))
time.sleep(1)
call("upgrade_start")
hs=bf(1, bytes.fromhex("12345678"))
# 连发3次握手, 每次看响应
for k in range(3):
    r=call("upgrade_send_and_wait",[hs,2000])
    m=magic(r.get("data","")) if r.get("success") else None
    print(f"  HS#{k+1}: success={r.get('success')} magic={'0x%08X'%m if m else None} data='{r.get('data','')}' err={r.get('error','')}")
    time.sleep(0.3)
# 也发一个 APP 显示协议查询(已知能通)做对照
r2=call("upgrade_send_and_wait",["FEFFFFFE02000002EFFFFFEF",2000])
print(f"  APP-FE查询: success={r2.get('success')} data='{r2.get('data','')}'")
call("upgrade_end")
