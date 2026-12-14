
import sys
from pyocd.core.helpers import ConnectHelper
with ConnectHelper.session_with_chosen_probe(target_override="gd32f303cb") as s:
    t = s.target
    data = t.read_memory_block8(0x08000000, 0x20000)
    open(r"E:\phase1\debug_toll\flash_full.bin","wb").write(bytes(data))
    print("saved", len(data))
