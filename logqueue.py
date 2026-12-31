#!/usr/bin/python3
import sys, datetime
from time import time
from etcdput import etcdput as put
from etcdgetlocalpy import etcdget as getlocal
from ast import literal_eval as mtuple
import re
from sendhost import sendhost
# QC-FIX F-040 (test 2939 QX-233 step 2): the debug files and the queue rows held passwords and tokens in clear
SECRETKEYS = re.compile(r'(pass|token|chappas|secret)', re.I)
def masksecrets(obj):
 """a copy of obj (dict/list/tuple/str) with the values of secret-looking keys replaced by '****'"""
 if isinstance(obj, dict):
  return {k: ('****' if SECRETKEYS.search(str(k)) and obj[k] not in ('', None) else masksecrets(obj[k])) for k in obj}
 if isinstance(obj, (list, tuple)):
  return type(obj)(masksecrets(x) for x in obj)
 if isinstance(obj, str):
  return re.sub(r"""(['"]?[A-Za-z_]*(?:pass|token|chappas|secret)[A-Za-z_]*['"]?\s*[:=]\s*)(['"])[^'"]*\2""", r"\1\2****\2", obj, flags=re.I)
 return obj


leaderip = ''
myhost = ''
def initqueue(ldr,host):
    global leaderip, myhost
    leaderip = ldr
    myhost = host


def queuethis(*args):
 global leaderip, myhost
 z=[]
 put(leaderip,'request/'+args[0]+'/'+myhost,args[1])
 dt=datetime.datetime.now().strftime("%m/%d/%Y")
 tm=datetime.datetime.now().strftime("%H:%M:%S")
 z=['/TopStor/logqueue2.sh', dt, tm, myhost ]
 for arg in args:
  z.append(masksecrets(arg))   # QC-FIX F-040: the queue row is a status row, never the secrets
 z.append(int(time()*1000))
 with open('/root/logqueuetmp','w') as f:
  f.write(str(z))
 msg={'req': 'queue', 'reply':z}
 sendhost(leaderip, str(msg),'recvreply',myhost)
 
if __name__=='__main__':
 #queuethis('ddlrt.py','start','system')
 initqueue(getlocal('leaderip')[0], getlocal('clusternode')[0])
 queuethis(*sys.argv[1:])
