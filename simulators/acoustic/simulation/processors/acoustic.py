import ctypes as C
import os
import shutil
from pathlib import Path
import numpy as np
from simulators.acoustic.build import LIB, build, needs_build

_lib = None
_dll_dirs = []

def library():
    global _lib
    if _lib is None:
        if needs_build():
            build()
        if os.name == 'nt':
            compiler = shutil.which(os.environ.get('CXX', 'g++'))
            if compiler:
                _dll_dirs.append(os.add_dll_directory(str(Path(compiler).resolve().parent)))
        dll = C.CDLL(str(LIB))
        signatures = {
            'processor_create': (C.c_void_p, []),
            'processor_destroy': (None, [C.c_void_p]),
            'processor_begin': (C.c_int, [C.c_void_p, C.c_uint32, C.c_uint32]),
            'processor_feed': (C.c_int, [C.c_void_p, C.POINTER(C.c_uint16), C.c_uint16]),
            'processor_finish': (C.c_int, [C.c_void_p, C.POINTER(C.c_uint8)]),
            'processor_size': (C.c_uint32, []),
        }
        for name, (restype, argtypes) in signatures.items():
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = restype, argtypes
        _lib = dll
    return _lib

class AcousticProcessor:
    def __init__(self, config):
        self.dll = library()
        self.ptr = self.dll.processor_create()
        if not self.ptr:
            raise MemoryError('Cannot allocate processor')

    def begin(self, interval_ms, start_ms):
        if not self.dll.processor_begin(self.ptr, interval_ms, start_ms):
            raise ValueError('Unsupported observation interval')

    def feed(self, samples):
        a = np.ascontiguousarray(samples, dtype=np.uint16)
        ptr = a.ctypes.data_as(C.POINTER(C.c_uint16))
        if not self.dll.processor_feed(self.ptr, ptr, len(a)):
            raise ValueError('Invalid sample block')

    def finish(self):
        packet = (C.c_uint8 * 20)()
        if not self.dll.processor_finish(self.ptr, packet):
            raise RuntimeError('Incomplete observation')
        return bytes(packet)

    def close(self):
        if self.ptr:
            self.dll.processor_destroy(self.ptr)
            self.ptr = None
