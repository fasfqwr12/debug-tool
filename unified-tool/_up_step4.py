"""上位机连蓝牙保持, COM27长监听, 反复发FE查询, 看主控USART1有无任何反应。"""
import json, urllib.request, time, threading
import serial

def call(m,p=None,t=90):
    b=json.dumps({"method":m,"params":p or []}).encode()
    r=urllib.request.Request("http://127.0.0.1:8766/api/call",data=b,headers={"Content-Type":"application/json"})
    try: return json.loads(urllib.request.urlopen(r,timeout=t).read().decode())
    except Exception as e: return {"_err":str(e)}

logs=[]; stop=False
def listen():
    try:
        s=serial.Serial("COM27",115200,timeout=0.1); s.dtr=False; s.rts=False
        while not stop:
            d=s.read(256)
            if d: logs.append((time.time(),d))
        s.close()
    except Exception as e:
        logs.append((time.time(),b"ERR:"+str(e).encode()))
threading.Thread(target=listen,daemon=True).start()
time.sleep(0.5)

call("debug_disconnect",t=20); time.sleep(4)
print("connect:", call("debug_connect_ble",["FE:DB:8F:F4:78:EC"],t=90).get("success"))
t0=time.time()
call("upgrade_start")
# 反复发FE查询 6次, 间隔1s
for k in range(6):
    call("upgrade_send_fast",["FEFFFFFE02000002EFFFFFEF"])
    time.sleep(1.0)
call("upgrade_end")
time.sleep(0.5); stop=True; time.sleep(0.3)

print("=== COM27 主控日志 (连接+发FE期间) ===")
for ts,d in logs:
    print(f"  [{ts-t0:+.2f}] {d.decode(errors='replace').strip()}")
