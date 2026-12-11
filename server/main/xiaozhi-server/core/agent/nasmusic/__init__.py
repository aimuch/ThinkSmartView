"""[xiaozhi-hub] NAS 曲库的几个模块，来自 fubin0478/thinksmart-view（GPL-3.0，device/system/bin/）：
SMB 共享文件夹（thinksmart_smb_music：纯 Python 的 smbprotocol，带在 thinksmart_smb_vendor.zip 里，不用挂载）、
OpenSubsonic 的歌词（thinksmart_subsonic）、飞牛音乐（thinksmart_fnmusic）。它们互相按顶层名字 import，所以把这个文件夹放进
sys.path；用法见 core/agent/media.py 的 Smb 来源。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.append(HERE)
