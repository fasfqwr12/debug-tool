"""COM27监听主控USART1日志, 同时上位机蓝牙发FE查询和AA握手, 看主控有无反应。"""
import json, urllib.request, time, threading
import serial

def call(m,p=None,t=90):
    b=json.dumps({"method":m,"params":p or []}).encode()
    r=urllib.request.Request("http://127.0.0.1:8766/api/call",data=b,headers={"Content-Type":"application/json"})
    try: return json.loads(urllib.request.urlopen(r,timeout=t).read().decode())
    except Exception as e: return {"_err":str(e)}

# 后台开 COM27 监听主控日志
logbuf=[]
stop=False
def listen():
    try:
        s=serial.Serial("COM27",115200,timeout=0.1); s.dtr=False; s.rts=False
        while not stop:
            d=s.read(256)
            if d: logbuf.append((time.time(), d))
        s.close()
    except Exception as e:
        logbuf.append((time.time(), b"COM27-ERR:"+str(e).encode()))
t=threading.Thread(target=listen,daemon=True); t.start()
time.sleep(0.5)

print("disconnect:", call("debug_disconnect",t=20))
time.sleep(4)
print("connect:", call("debug_connect_ble",["FE:DB:8F:F4:78:EC"],t=90).get("success"))
time.sleep(1)
call("upgrade_start")

t0=time.time()
print(">> 蓝牙发 FE 显示查询")
call("upgrade_send_fast",["FEFFFFFE02000002EFFFFFEF"])
time.sleep(1.5)
print(">> 蓝牙发 AA 握手")
call("upgrade_send_fast",["AA0100041234567834815500".rstrip("0") if False else "AA010004123456783481"+"55"])
time.sleep(1.5)
call("upgrade_end")
time.sleep(0.5)
stop=True; time.sleep(0.3)

print("\n=== COM27(主控USART1) 在此期间的输出 ===")
for ts,d in logbuf:
    rel=ts-t0
    print(f"  [{rel:+.2f}] {d.decode(errors='replace').strip()}  | {d.hex(' ').upper()}")
