import time, struct, serial, mockboard
p, port, keep = mockboard.start(3, log=True)
s = serial.Serial(port, 921600, timeout=1)
time.sleep(0.2)
def cmd(c):
    s.write((c+"\n").encode()); return s.readline().decode().strip()
print(s.read(100))
print(cmd("?"))
for c in ["R","CA 34","CA 35","CA 32","CI 17 0","CI 19 0","CT 4","CU 5 18","CC","CO 16","CD 25","CD 26","CP 23 5000 10","CS 13 500 2500","CN 48","CD 27","CX 1"]:
    print(c, "->", cmd(c))
s.write(b"W 1 255 255 0.5 90 10 20 30\n")
time.sleep(0.6)
print(cmd("X"))
# stream
print(cmd("H"))
print(cmd("R")); 
for c in ["CA 34","CI 17 0","CO 16","CD 25","CC"]: print(c, cmd(c))
N=100
pkt = bytes([0xB5,0x5B,N&255,N>>8,1])+bytes(range(0,200,2))
s.write(pkt*2)
s.write(b"G 2000 100\n")
print(s.readline())
t0=time.time(); buf=b""; frames=0
while time.time()-t0<1.0:
    s.write(pkt+b"W 1 0\n")
    buf+=s.read(500)
    while True:
        i=buf.find(b"\xA5\x5A")
        if i<0 or len(buf)<i+10: break
        seq,n,nai,fl,ns,_=struct.unpack_from("<HHBBBB",buf,i+2)
        L=10+n*(nai*2+(4 if fl&1 else 0))+ns*4+1
        if len(buf)<i+L: break
        f=buf[i:i+L]; ck=sum(f[2:L-1])&255
        if ck!=f[-1]: print("bad ck"); buf=buf[i+2:]; continue
        frames+=1
        mv=[struct.unpack_from("<H",f,10+k*6)[0] for k in range(0,n,25)]
        di=struct.unpack_from("<I",f,12)[0]
        slow=struct.unpack_from("<f",f,10+n*6)[0]
        if frames<4 or frames%8==0: print("frame",seq,n,nai,fl,ns,mv,di,slow)
        buf=buf[i+L:]
print("frames in 1s:",frames)
s.write(b"H\n"); time.sleep(0.2); s.reset_input_buffer()
print(cmd("R"))
p.kill()
