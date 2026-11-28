import os
import platform
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT.parents[1] / 'firmware' / 'esp32s3' / 'acoustic_mvp'
BRIDGE = ROOT / 'bridge.cpp'
SYSTEM = platform.system()
NAME = 'acoustic.dll' if SYSTEM == 'Windows' else ('libacoustic.dylib' if SYSTEM == 'Darwin' else 'libacoustic.so')
LIB = ROOT / NAME

def needs_build():
    return not LIB.exists() or any(p.stat().st_mtime_ns > LIB.stat().st_mtime_ns
        for p in (SRC / 'acoustic.cpp', SRC / 'acoustic.h', BRIDGE, Path(__file__)))

def build():
    flags = ['-shared'] if SYSTEM != 'Darwin' else ['-dynamiclib']
    if SYSTEM != 'Windows':
        flags += ['-fPIC']
    else:
        flags += ['-static-libgcc', '-static-libstdc++']
    cmd = [os.environ.get('CXX', 'g++'), '-std=c++11', '-O2', '-Wall', '-Wextra'] + flags
    cmd += ['-I', str(SRC), str(SRC / 'acoustic.cpp'), str(BRIDGE), '-o', str(LIB)]
    subprocess.run(cmd, check=True)
    print(LIB)

if __name__ == '__main__':
    build()
