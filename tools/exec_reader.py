"""Minimal JaCoCo .exec reader: {class_name: (probes_hit, probes_total)} for classes with hits.
Usage: python tools/exec_reader.py file.exec ..."""
import struct, sys, glob, os
def read_exec(path):
    """Read a JaCoCo .exec file: {class name: probe array} of the executed classes."""
    d=open(path,'rb').read(); i=0; out={}
    def u16():
        nonlocal i; v=struct.unpack('>H',d[i:i+2])[0]; i+=2; return v
    def utf():
        nonlocal i; n=u16(); s=d[i:i+n].decode('utf-8','replace'); i+=n; return s
    def varint():
        nonlocal i; v=0; sh=0
        while True:
            b=d[i]; i+=1; v|=(b&0x7f)<<sh; sh+=7
            if not b&0x80: return v
    while i<len(d):
        t=d[i]; i+=1
        if t==0x01: i+=4
        elif t==0x10: utf(); i+=16
        elif t==0x11:
            i+=8; name=utf(); n=varint(); nb=(n+7)//8; bits=d[i:i+nb]; i+=nb
            hit=sum(bin(b).count('1') for b in bits)
            if hit: out[name]=(hit,n)
        else: raise ValueError(f"block {t} at {i}")
    return out
for p in sys.argv[1:]:
    r=read_exec(p); 
    print(os.path.basename(p)[:70], "| classes hit:", len(r), "| probes hit:", sum(h for h,_ in r.values()))
    for name,(h,n) in sorted(r.items(), key=lambda x:-x[1][0])[:4]: print("     ", name.split('/')[-1], f"{h}/{n}")
