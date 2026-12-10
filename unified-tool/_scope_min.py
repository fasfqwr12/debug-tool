"""最小闭环: debug_connect_ble(直接按MAC) -> scope_read_sensor。短超时, 分步。"""
import json, urllib.request, time

def call(m, p=None, t=60):
    b = json.dumps({"method": m, "params": p or []}).encode()
    r = urllib.request.Request("http://127.0.0.1:8766/api/call", data=b, headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(r, timeout=t).read().decode())
    except Exception as e:
        return {"_err": str(e)}

call("debug_disconnect", t=20); time.sleep(4)

print("connect:", call("debug_connect_ble", ["FE:DB:8F:F4:78:EC"], t=80))
time.sleep(1)
print("status:", call("debug_get_status", t=15))

print("\n--- scope_read_sensor x3 ---")
for k in range(3):
    s = call("scope_read_sensor", [], t=15)
    print(f"  #{k+1}:", json.dumps(s, ensure_ascii=False))
    time.sleep(0.5)

call("debug_disconnect", t=20)
print("done")
