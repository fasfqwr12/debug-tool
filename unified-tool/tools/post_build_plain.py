#!/usr/bin/env python3
r"""
Post-Build 脚本 - 更新固件元数据中的 app_size 和 app_crc
用法: python post_build.py <hex_file>

在Keil Options -> User -> After Build 中添加:
python ..\..\tools\post_build.py .\output\#L.hex
"""

import sys
import os
import struct
import binascii
import re

# 路径配置
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BOOT_SDK_DIR = os.path.dirname(SCRIPT_DIR)
PROJECT_DIR = os.path.dirname(BOOT_SDK_DIR)
CONFIG_H = os.path.join(PROJECT_DIR, "config", "config.h")

# 元数据配置
META_OFFSET = 0x200       # 元数据偏移（向量表之后）
APP_SIZE_OFFSET = 0x20    # app_size在元数据中的偏移
APP_CRC_OFFSET = 0x24     # app_crc在元数据中的偏移
META_MAGIC = 0x4649524D   # "FIRM"


def get_app_start_addr():
    """从config.h读取当前boot模式，返回APP起始地址"""
    if not os.path.exists(CONFIG_H):
        print(f"[post_build] 警告: 找不到 {CONFIG_H}，使用默认0x08000000")
        return 0x08000000
    with open(CONFIG_H, 'r', encoding='utf-8', errors='ignore') as f:
        content = f.read()
    m_usb = re.search(r'#define\s+MODE_WITH_USB_BOOT\s+(\d+)', content)
    m_uart = re.search(r'#define\s+MODE_WITH_BOOT\s+(\d+)', content)
    if m_usb and int(m_usb.group(1)):
        return 0x08004000
    elif m_uart and int(m_uart.group(1)):
        return 0x08002000
    else:
        return 0x08000000


FLASH_BASE = get_app_start_addr()


def parse_hex(filepath):
    """解析Intel HEX文件"""
    data_dict = {}
    ext_addr = 0
    
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            if not line.startswith(':'):
                continue
            
            byte_count = int(line[1:3], 16)
            address = int(line[3:7], 16)
            record_type = int(line[7:9], 16)
            
            if record_type == 0:  # 数据记录
                full_addr = ext_addr + address
                for i in range(byte_count):
                    data_dict[full_addr + i] = int(line[9 + i*2:11 + i*2], 16)
            elif record_type == 4:  # 扩展线性地址
                ext_addr = int(line[9:13], 16) << 16
    
    return data_dict


def calc_hex_checksum(line_data):
    """计算HEX行校验和"""
    total = sum(line_data)
    return (~total + 1) & 0xFF


def create_hex_line(address, data, record_type=0):
    """创建Intel HEX行"""
    byte_count = len(data)
    line_data = [byte_count, (address >> 8) & 0xFF, address & 0xFF, record_type] + list(data)
    checksum = calc_hex_checksum(line_data)
    hex_str = ''.join(f'{b:02X}' for b in line_data)
    return f':{hex_str}{checksum:02X}'


def update_hex_file(filepath, updates):
    """
    更新HEX文件中的数据
    updates: {地址: 字节值} 字典
    """
    lines = []
    ext_addr = 0
    
    with open(filepath, 'r') as f:
        original_lines = f.readlines()
    
    for line in original_lines:
        line = line.strip()
        if not line.startswith(':'):
            lines.append(line)
            continue
        
        byte_count = int(line[1:3], 16)
        address = int(line[3:7], 16)
        record_type = int(line[7:9], 16)
        
        if record_type == 4:  # 扩展线性地址
            ext_addr = int(line[9:13], 16) << 16
            lines.append(line)
            continue
        
        if record_type == 0:  # 数据记录
            full_addr = ext_addr + address
            data = []
            modified = False
            
            for i in range(byte_count):
                addr = full_addr + i
                if addr in updates:
                    data.append(updates[addr])
                    modified = True
                else:
                    data.append(int(line[9 + i*2:11 + i*2], 16))
            
            if modified:
                lines.append(create_hex_line(address, data, 0))
            else:
                lines.append(line)
        else:
            lines.append(line)
    
    new_content = '\n'.join(lines) + '\n'
    old_content = ''
    if os.path.exists(filepath):
        with open(filepath, 'r') as f:
            old_content = f.read()
    if new_content != old_content:
        with open(filepath, 'w') as f:
            f.write(new_content)
        print(f"[post_build] {os.path.basename(filepath)} updated")
    else:
        print(f"[post_build] {os.path.basename(filepath)} unchanged, skip write")




def calc_crc32(data):
    """计算CRC32"""
    return binascii.crc32(bytes(data)) & 0xFFFFFFFF


def main():
    if len(sys.argv) < 2:
        print("用法: python post_build.py <hex_file>")
        sys.exit(1)
    
    hex_file = sys.argv[1]
    
    if not os.path.exists(hex_file):
        print(f"错误: 文件不存在 {hex_file}")
        sys.exit(1)
    
    print(f"[post_build] 处理: {hex_file}")
    
    # 解析HEX
    data_dict = parse_hex(hex_file)
    
    if not data_dict:
        print("错误: HEX文件为空")
        sys.exit(1)
    
    # 获取地址范围
    addrs = sorted(data_dict.keys())
    min_addr = addrs[0]
    max_addr = addrs[-1] + 1
    
    print(f"[post_build] 地址范围: 0x{min_addr:08X} - 0x{max_addr:08X}")
    
    # 检查元数据魔数
    meta_addr = FLASH_BASE + META_OFFSET
    if meta_addr in data_dict:
        magic = (data_dict.get(meta_addr, 0) |
                 (data_dict.get(meta_addr + 1, 0) << 8) |
                 (data_dict.get(meta_addr + 2, 0) << 16) |
                 (data_dict.get(meta_addr + 3, 0) << 24))
        
        if magic != META_MAGIC:
            print(f"警告: 元数据魔数不匹配 (0x{magic:08X} != 0x{META_MAGIC:08X})")
            sys.exit(0)
    else:
        print("警告: 未找到元数据")
        sys.exit(0)
    
    # 计算固件大小
    app_size = max_addr - FLASH_BASE
    print(f"[post_build] 固件大小: {app_size} bytes ({app_size/1024:.2f} KB)")
    
    # 创建完整数据数组 (填充0xFF)
    data = bytearray([0xFF] * app_size)
    for addr, val in data_dict.items():
        offset = addr - FLASH_BASE
        if 0 <= offset < len(data):
            data[offset] = val
    
    # 先将app_size和app_crc位置设为0xFF (不参与CRC计算)
    size_offset = META_OFFSET + APP_SIZE_OFFSET
    crc_offset = META_OFFSET + APP_CRC_OFFSET
    for i in range(4):
        data[size_offset + i] = 0xFF
        data[crc_offset + i] = 0xFF
    
    # 计算CRC
    crc32 = calc_crc32(data)
    print(f"[post_build] CRC32: 0x{crc32:08X}")
    
    # 更新HEX文件
    updates = {}
    
    # app_size (小端序)
    size_addr = FLASH_BASE + size_offset
    updates[size_addr] = app_size & 0xFF
    updates[size_addr + 1] = (app_size >> 8) & 0xFF
    updates[size_addr + 2] = (app_size >> 16) & 0xFF
    updates[size_addr + 3] = (app_size >> 24) & 0xFF
    
    # app_crc (小端序)
    crc_addr = FLASH_BASE + crc_offset
    updates[crc_addr] = crc32 & 0xFF
    updates[crc_addr + 1] = (crc32 >> 8) & 0xFF
    updates[crc_addr + 2] = (crc32 >> 16) & 0xFF
    updates[crc_addr + 3] = (crc32 >> 24) & 0xFF
    
    update_hex_file(hex_file, updates)
    
    # 同时更新AXF文件 (Keil下载用)
    # AXF文件名可能和HEX不同（Keil项目配置），搜索同目录所有AXF文件
    output_dir = os.path.dirname(os.path.abspath(hex_file))
    axf_files = []
    
    # 1. 同名 .axf
    axf_same_name = hex_file.replace('.hex', '.axf')
    if os.path.exists(axf_same_name):
        axf_files.append(axf_same_name)
    
    # 2. 搜索目录中所有 .axf 文件
    for f in os.listdir(output_dir):
        full = os.path.join(output_dir, f)
        if f.lower().endswith('.axf') and full not in axf_files:
            axf_files.append(full)
    
    # 3. 搜索大文件（Keil有时输出无.axf扩展名的ELF文件）
    #    排除已知的 .hex/.o/.crf/.d/.htm/.dep/.lib/.sct 等
    skip_ext = {'.hex','.o','.crf','.d','.htm','.dep','.lib','.sct','.lst','.map','.ini','.txt','.bat','.py'}
    hex_basename = os.path.splitext(os.path.basename(hex_file))[0]  # e.g. "min30_v0"
    for f in os.listdir(output_dir):
        full = os.path.join(output_dir, f)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(f)[1].lower()
        if ext in skip_ext:
            continue
        # 大于50KB且文件名包含HEX基础名的前缀部分，很可能是ELF
        if os.path.getsize(full) > 50000 and full not in axf_files:
            if hex_basename.split('_')[0] in f.lower() or ext == '' or ext not in skip_ext:
                axf_files.append(full)
    
    for axf_file in axf_files:
        update_axf_file(axf_file, app_size, crc32)
    
    print(f"[post_build] 完成! app_size=0x{app_size:08X}, app_crc=0x{crc32:08X}")

    # 自动加密: 如果同目录有 encrypt_firmware.py，自动生成 .enc
    encrypt_script = os.path.join(SCRIPT_DIR, "encrypt_firmware.py")
    if os.path.exists(encrypt_script):
        enc_file = os.path.splitext(hex_file)[0] + ".enc"
        print(f"[post_build] 自动加密: {hex_file} → {enc_file}")
        import subprocess
        ret = subprocess.run(
            [sys.executable, encrypt_script, hex_file, enc_file],
            capture_output=True, text=True
        )
        if ret.stdout: print(ret.stdout.rstrip())
        if ret.returncode != 0:
            print(f"[post_build] 加密失败 (code={ret.returncode})")
            if ret.stderr: print(ret.stderr.rstrip())
        else:
            print(f"[post_build] 加密完成: {enc_file}")


def update_axf_file(axf_path, app_size, app_crc):
    """更新AXF文件中的元数据
    
    AXF是ELF格式，在文件中搜索 FIRM 魔数定位元数据，
    然后无条件更新 app_size 和 app_crc（支持增量编译）。
    通过校验魔数后面的 version 字段是否合理来排除误匹配。
    """
    try:
        with open(axf_path, 'rb') as f:
            data = bytearray(f.read())
        
        magic = struct.pack('<I', META_MAGIC)
        
        pos = 0
        found = False
        while True:
            pos = data.find(magic, pos)
            if pos == -1:
                break
            
            size_pos = pos + APP_SIZE_OFFSET
            crc_pos = pos + APP_CRC_OFFSET
            
            if size_pos + 4 <= len(data) and crc_pos + 4 <= len(data):
                # 校验: 魔数后面的 version 字段应该是合理值 (非0, 非0xFFFFFFFF)
                ver = struct.unpack('<I', data[pos+4:pos+8])[0]
                if ver != 0 and ver != 0xFFFFFFFF:
                    old_size = struct.unpack('<I', data[size_pos:size_pos+4])[0]
                    old_crc = struct.unpack('<I', data[crc_pos:crc_pos+4])[0]
                    # 无条件更新 (支持增量编译，不再要求旧值为0xFFFFFFFF)
                    data[size_pos:size_pos+4] = struct.pack('<I', app_size)
                    data[crc_pos:crc_pos+4] = struct.pack('<I', app_crc)
                    found = True
                    print(f"[post_build] AXF更新位置: 0x{pos:X} (旧size=0x{old_size:08X}, 旧crc=0x{old_crc:08X})")
                    break
            
            pos += 1
        
        if found:
            with open(axf_path, 'wb') as f:
                f.write(data)
            print(f"[post_build] AXF文件已更新: {axf_path}")
        else:
            print(f"[post_build] AXF中未找到元数据 (FIRM魔数)")
            
    except Exception as e:
        print(f"[post_build] AXF更新失败: {e}")


if __name__ == '__main__':
    main()
