#!/usr/bin/python3
import subprocess,sys, os
import json
from time import sleep

def etcddel(etcd, *args):
 os.environ['ETCDCTL_API']= '3'
 endpoints='http://'+etcd+':2379'
 if args[-1]=='--prefix':
  pointer=-1
 else:
  pointer=0
 err = 2
 if len(args) > 1:
  cmdline=['etcdctl','--user=root:YN-Password_123','--endpoints='+endpoints,'get',args[0],'--prefix']
  cmdline=['etcdctl','--endpoints='+endpoints,'get',args[0],'--prefix']
 else:
  cmdline=['etcdctl','--user=root:YN-Password_123','--endpoints='+endpoints,'get',args[0]]
  cmdline=['etcdctl','--endpoints='+endpoints,'get',args[0]]
 # test 2979 QX-382 step 1 (F-070d): the text output is one line per key and one per value; a key or value with a newline
 # (old junk such as sync/ntp/HostManualconfigNTP__q098<newline>x/...) shifted every pair after it, so a filtered delete
 # (etcddel <ip> '' <host>) missed the keys it should delete (61 of an evacuated host were left). Read JSON (base64).
 cmdline = cmdline + ['-w','json']
 try:
    result=subprocess.run(cmdline,stdout=subprocess.PIPE, timeout=2)
 except:
    print('no reachable')
    return
 import base64
 try:
  kvs = json.loads(result.stdout.decode() or '{}').get('kvs', [])
 except Exception:
  kvs = []
 pairs = [ (base64.b64decode(kv.get('key','')).decode('utf-8','replace'), base64.b64decode(kv.get('value','')).decode('utf-8','replace')) for kv in kvs ]
 mylist = [ k for k, v in pairs ] or ['']
 zipped = pairs
 if mylist==['']:
  print('-1')
  return '-1'
 if len(args) > 1 and args[1] !='--prefix':
  todel=[]
  args2=args[1:]
  for x in args2:
   for y in zipped:
    if x in str(y):
     todel.append(y[0])
 else:
  todel=mylist
 if todel == []:
  print('-1')
  return (-1)
 count=0
 for key in todel:
  err = 2
  if len(str(key)) < 3:
      continue
  cmdline=['etcdctl','--user=root:YN-Password_123','--endpoints='+endpoints,'del',key]
  cmdline=['etcdctl','--endpoints='+endpoints,'del',key]
  result=subprocess.run(cmdline,stdout=subprocess.PIPE)
  err = result.returncode
  reslist=str(result.stdout)[2:][:-3]
  if '1' in reslist:
   count+=1
 print(count)
 

if __name__=='__main__':
 etcddel(*sys.argv[1:])
